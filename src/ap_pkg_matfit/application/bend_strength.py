"""끝난 실행의 굽힘 단계에서 층별 강도를 모은다(단계 38 §7, 계약 docs/contracts/stage38-bend-goals.md).

목적함수의 `strength`가 참인 피팅 단계만 본다. 케이스의 반복 시험마다 원래 곡선에서 첫 파손 하중을 구하고(평균 곡선의 최대 하중은
반복마다 파손 시점이 달라 낮아진다), 그 단계까지 정한 탄성계수로 `domain/bend_strength`가 단면 계산을 한다. 해석 결과는 쓰지 않고, 결과·
확정값·계획에는 아무것도 더하지 않는다. 파손한 층은 시험을 본 사람이 고르며 `runs/<id>/strength_choice.json`에만 남는다.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping
from typing import Any

from ap_pkg_matfit.domain.ball_layer import BALL_LAYER, plane_modulus
from ap_pkg_matfit.domain.bend_strength import (
    UNKNOWN_STACK, BeamStress, BreakLoad, CaseStrength, StageStrength, beam_stress, case_strength,
)
from ap_pkg_matfit.domain.curves import CurveSeries
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.first_failure import bend_ratio, first_failure
from ap_pkg_matfit.domain.geometry import build_geometry, is_layered
from ap_pkg_matfit.domain.knowledge.catalog import KnowledgeBasis
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.refs import ArtifactRef
from ap_pkg_matfit.domain.specimens import CaseSpec

from ._codec import decode
from ._snapshot import load_plan, run_dir
from .knowledge_service import KnowledgeService, stage_values
from .ports import ProfileCatalog, ProjectFiles, RunStore
from .project_service import load_observation, load_replicates
from .recipe_compiler import RunPlan, StagePlan
from .registry import Registry

_log = logging.getLogger(__name__)
CHOICE_FILE = "strength_choice.json"
MODULUS, TENSILE = "static_e", "tens_stress"
AVERAGE_LABEL = "평균 곡선"

NO_BEST = "이 단계에서 최적 후보를 정하지 못해 탄성계수가 없습니다. 그래서 계산하지 않았습니다."
NO_LOCK = "앞 단계에서 확정한 값을 읽지 못해 계산하지 않았습니다."
NO_DATA = "시험 데이터를 읽지 못해 계산하지 않았습니다."
NO_LOAD = "시험 곡선에 하중이 없어 계산하지 않았습니다."
UNREADABLE = "이 단계의 결과 파일을 읽지 못해 계산하지 않았습니다."
FAILED = "계산하지 못했습니다. 프로그램 기록(로그)에 까닭이 있습니다."
AVERAGED = ("반복 시험의 원래 곡선을 읽지 못해 평균 곡선으로 구한 참고값입니다. 반복마다 파손 시점이 달라 평균 곡선의 최대 하중은 "
            "실제보다 낮습니다.")
SCATTER_CURVE = "이 케이스의 데이터는 산포 분석이 만든 대표 곡선입니다. 실제 반복 시험의 값이 아닙니다."


def choice_path(run_id: str) -> str:
    return f"{run_dir(run_id)}/{CHOICE_FILE}"


def _break_load(name: str, curve: CurveSeries, drop: float) -> BreakLoad:
    f = first_failure(curve, drop)
    return BreakLoad(name, float(f.load), float(f.x), bool(f.dropped), bend_ratio(curve, f.x))


class BendStrengthService:
    """`read`는 어떤 단계나 케이스에서 실패해도 까닭만 남기고 나머지를 돌려준다(강도가 없어도 리포트와 물성 카드는 나온다)."""

    def __init__(self, files: ProjectFiles, store: RunStore, registry: Registry, catalog: ProfileCatalog,
                 knowledge: KnowledgeService) -> None:
        self._files = files
        self._store = store
        self._registry = registry
        self._catalog = catalog
        self._knowledge = knowledge

    def read(self, run_id: str) -> tuple[StageStrength, ...]:
        """강도를 구하는 단계와 케이스(계획 순서). 결과가 아직 없는 단계는 빠지고, 그런 단계가 없는 실행은 빈 묶음."""
        plan = load_plan(self._files, self._registry, self._catalog, run_id, self._store.load(run_id).plan_hash)
        stages = [st for st in plan.stages if st.kind == "fit" and st.objective is not None and st.objective.strength]
        if not stages:
            return ()
        chosen, ranges = self._choices(run_id), self._ranges(plan)
        out = []
        for st in stages:
            rel = f"{run_dir(run_id)}/{st.result_dir}/stage_result.json"
            if not self._files.exists(rel):
                continue
            try:
                out.append(self._stage(run_id, plan, st, self._files.read_json(rel), chosen.get(st.stage_id, {}), ranges))
            except Exception as e:  # noqa: BLE001 - 결과 파일이 깨진 단계만 비우고 다른 단계는 보인다
                _log.warning("층별 강도 %s/%s: %s", run_id, st.stage_id, e)
                out.append(StageStrength(st.stage_id, tuple(CaseStrength(c.case_id, reason=UNREADABLE) for c in st.cases)))
        return tuple(out)

    def choose(self, run_id: str, stage_id: str, case_id: str, layer: int | None) -> None:
        """이 케이스에서 파손한 층(`PackageSpec.layers`의 순서, 0부터)을 적는다. None이면 고르지 않은 것으로 돌린다."""
        case = next((c for st in self.read(run_id) if st.stage_id == stage_id for c in st.cases if c.case_id == case_id), None)
        if case is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"강도를 구하는 케이스가 아닙니다: {stage_id} · {case_id}")
        if layer is not None and layer not in {x.layer for x in case.choices()}:
            raise MatfitError(ErrorCode.INVALID_INPUT, "인장응력을 구한 층만 파손한 층으로 고를 수 있습니다")
        data = self._choices(run_id)
        mine = {**data.get(stage_id, {}), case_id: layer}
        data[stage_id] = {k: v for k, v in mine.items() if v is not None}
        self._files.write_json_atomic(choice_path(run_id), {k: v for k, v in data.items() if v}, kind="strength_choice")

    # -------------------------------------------------------------- 단계·케이스

    def _stage(self, run_id: str, plan: RunPlan, st: StagePlan, result: Any, chosen: Mapping[str, int],
               ranges: Mapping[str, tuple[float, float]]) -> StageStrength:
        moduli, reason = self._moduli(run_id, plan, st, result)
        gate = f"{run_dir(run_id)}/{st.result_dir}/gate.json"
        passed = not self._files.exists(gate) or self._files.read_json(gate).get("outcome") == "passed"
        cases = []
        for case, ref in zip(st.cases, st.observations):
            try:
                got = CaseStrength(case.case_id, reason=reason) if reason else self._case(
                    plan, st, case, ref, moduli, chosen.get(case.case_id), ranges, passed)
            except Exception as e:  # noqa: BLE001 - 한 케이스를 못 읽어도 나머지와 리포트는 나와야 한다
                _log.warning("층별 강도 %s/%s/%s: %s", run_id, st.stage_id, case.case_id, e)
                got = CaseStrength(case.case_id, reason=FAILED)
            cases.append(got)
        return StageStrength(st.stage_id, tuple(cases))

    def _moduli(self, run_id: str, plan: RunPlan, st: StagePlan, result: Any) -> tuple[dict[str, float], str]:
        """재료 → 이 단계가 끝났을 때의 탄성계수(기준값 ← 앞 단계의 확정값 ← 이 단계의 최적값), 또는 까닭. 원본 재료카드를 쓰는 재료의
        기준값은 해석에 쓰이지 않으므로 뺀다. 볼층 등가 재료는 굽힘을 받는 옆 방향 등가 E다."""
        best = result.get("best_parameters") if isinstance(result, dict) else None
        if not best:
            return {}, NO_BEST
        lock, why = self._knowledge.received_values(run_id, st.stage_id)
        if why:
            _log.warning("층별 강도 %s/%s: %s", run_id, st.stage_id, why)
            return {}, NO_LOCK
        raw = {c.material for c in plan.raw_cards}
        values = stage_values(plan.baseline, lock, decode(ParameterSet, best)).as_dict()
        out = {m: float(values[k]) for k in values if (m := k.partition(".")[0]) not in raw and k == f"{m}.{MODULUS}"}
        for m in (m for m, mode in plan.material_modes if mode == BALL_LAYER and m in out):
            if (e := plane_modulus({k.partition(".")[2]: v for k, v in values.items() if k.startswith(f"{m}.")})) is not None:
                out[m] = e
        return out, ""

    def _case(self, plan: RunPlan, st: StagePlan, case: CaseSpec, ref: ArtifactRef, moduli: Mapping[str, float],
              chosen: int | None, ranges: Mapping[str, tuple[float, float]], passed: bool) -> CaseStrength:
        if not is_layered(plan.package):
            beam = BeamStress(reason=UNKNOWN_STACK)
        else:
            test = self._registry.get("test", case.test_id)
            beam = beam_stress(build_geometry(plan.package, test.setup(case)), moduli)  # type: ignore[attr-defined]
        if beam.reason:
            return CaseStrength(case.case_id, reason=beam.reason)
        assert st.objective is not None
        drop, notes, averaged = st.objective.failure_rule.drop_fraction, (), False
        try:
            loads = [_break_load(c.label, c, drop) for c in load_replicates(self._files, ref.path, ref.sha256)]
        except (MatfitError, OSError, ValueError, KeyError, TypeError) as e:
            _log.warning("층별 강도 %s: 반복 곡선 %s: %s", case.case_id, ref.path, e)
            loads, notes, averaged = [], (AVERAGED,), True
        if not loads:
            try:
                target = load_observation(self._files, ref.path, ref.sha256).target
            except (MatfitError, OSError, ValueError, KeyError, TypeError):
                return CaseStrength(case.case_id, reason=NO_DATA)
            loads, notes, averaged = [_break_load(AVERAGE_LABEL, target, drop)], (AVERAGED,), True
        elif self._from_scatter(ref):
            notes = (SCATTER_CURVE,)
        loads = [ld for ld in loads if ld.force_n > 0]
        if not loads:
            return CaseStrength(case.case_id, reason=NO_LOAD)
        return case_strength(case.case_id, beam, loads, chosen=chosen, references=ranges, gate_passed=passed, averaged=averaged,
                             notes=notes)

    def _from_scatter(self, ref: ArtifactRef) -> bool:
        meta = json.loads(self._files.read_bytes(ref.path, ref.sha256))
        return isinstance(meta.get("import"), dict) and meta["import"].get("scatter") is not None

    # -------------------------------------------------------------- 참고값·고른 층

    def _ranges(self, plan: RunPlan) -> dict[str, tuple[float, float]]:
        """재료 → 참고값표의 인장강도 범위[MPa]. 계획에 얼린 근거가 먼저고, 실행한 뒤에 분류한 재료는 지금 근거에서 읽는다."""
        materials = {la.material for la in plan.package.layers}
        now: KnowledgeBasis | None = None
        try:
            now = self._knowledge.basis_for(None, materials)
        except (MatfitError, OSError, ValueError) as e:
            _log.warning("층별 강도: 참고값표를 읽지 못함: %s", e)
        return {**_ranges_of(now, materials), **_ranges_of(plan.knowledge, materials)}

    def _choices(self, run_id: str) -> dict[str, dict[str, int]]:
        """{단계: {케이스: 고른 층}}. 파일이 없거나 상했으면 고르지 않은 것으로 본다."""
        rel = choice_path(run_id)
        try:
            raw = self._files.read_json(rel) if self._files.exists(rel) else {}
        except (MatfitError, OSError, ValueError) as e:
            _log.warning("고른 층 %s: %s", rel, e)
            return {}
        if not isinstance(raw, dict):
            return {}
        return {str(st): {str(c): i for c, i in cases.items() if isinstance(i, int) and not isinstance(i, bool)}
                for st, cases in raw.items() if isinstance(cases, dict)}


def _ranges_of(basis: KnowledgeBasis | None, materials: Iterable[str]) -> dict[str, tuple[float, float]]:
    entries = {m: basis.entry(f"{m}.{TENSILE}") for m in materials} if basis is not None else {}
    return {m: (float(e.range[0]), float(e.range[1])) for m, e in entries.items() if e is not None and not e.ratio_to}


__all__ = ["AVERAGED", "CHOICE_FILE", "NO_BEST", "NO_DATA", "NO_LOCK", "SCATTER_CURVE", "UNREADABLE", "BendStrengthService",
           "choice_path"]
