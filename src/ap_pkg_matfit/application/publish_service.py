"""리포트·CSV·(승인 시) 재료 카드 발행과 발행 매니페스트. 같은 결과 스냅샷이면 같은 바이트(시각은 매니페스트만)."""
from __future__ import annotations

import dataclasses
import json
import logging
import re
from dataclasses import dataclass
from typing import Callable, Literal, Sequence

from ap_pkg_matfit.domain.bend_strength import StageStrength, has_values
from ap_pkg_matfit.domain.curves import (
    AxisKind, CurveBand, CurveSeries, FailureRule, FlexureGeometry, MetricSummary, metric_summary,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import build_geometry, tape_material_of
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.knowledge.plausibility import Grade
from ap_pkg_matfit.domain.materials import LockedMaterialSet
from ap_pkg_matfit.domain.material_modes import mode_uses
from ap_pkg_matfit.domain.objectives import (
    Evaluation, GateDecision, ObjectiveSpec, RankSummary, align_simulated, evaluate,
)
from ap_pkg_matfit.domain.optimization import CandidateEvaluation, SearchSpace
from ap_pkg_matfit.domain.refs import ArtifactRef, RunId, WorkspaceRef
from ap_pkg_matfit.domain.results import SimulationResult, StageResult
from ap_pkg_matfit.domain.specimen_load import SpecimenLoad
from ap_pkg_matfit.domain.specimens import CaseSpec

from . import estimate_check
from ._codec import decode
from ._snapshot import load_plan, run_dir, run_mode
from .approval_service import (
    APPROVED_FILE, FROZEN, REVIEWS_DIR, ApprovalDecision, ApprovedMaterialSet, _latest_decision,
)
from .package_import import package_mesh_loader
from .evaluations import ModelBuilder, _mid_card_context
from .events import TERMINAL, MessageCode, NewEvent, RunStatus
from .example_mark import CARD_NOTE, is_example
from .ports import Archiver, Clock, MatExporter, ProfileCatalog, ProjectFiles, ReportRenderer, RunStore, RunUpdate
from .project_service import EROSION_PARAMS, load_observation
from .recipe_compiler import RunPlan, StagePlan
from .recipe_links import builds_model, shared_card_context
from .registry import Registry
from .solver_check import StageCheck
from .specimen_loads import VALIDATION_CANDIDATE, SpecimenLoads, drawn, specimen_load_csv
from .speed_scope import card_note, speed_scope
from .knowledge_service import PlausibilityReport


_log = logging.getLogger(__name__)


def _card_context(plan: RunPlan, card_solver: str):  # noqa: ANN202
    """발행 카드 MID: 피팅 케이스가 모두 같은 스냅샷 연결(예: chit 시험 레시피)의 같은 확정본이면 그 MID 기저,
    아니면 기본 1..n."""
    cases = [c for st in plan.stages if st.kind == "fit" for c in st.cases]
    return shared_card_context(_mid_card_context(card_solver, plan.package), cases, plan.link_snapshots())


def _given_tape_values(files: ProjectFiles, plan: RunPlan) -> tuple[tuple[str, float], ...]:
    """테이프 시험의 테이프 재료 `coh_*` 가운데 이 실행이 정하지도, 확정값으로 받지도 않은 입력값(키 정렬)."""
    tapes = {tape_material_of(r.package) for r in plan.link_snapshots().values()} - {None}
    found = {k for st in plan.stages if st.search is not None for k in st.search.keys}
    for src in (st.lock_source for st in plan.stages if tapes and st.lock_source is not None):
        if src.kind == "project":
            found |= set(LockedMaterialSet.from_json(json.loads(files.read_bytes(src.ref, src.sha256))).keys)
    return tuple(sorted((k, float(v)) for k, v in plan.baseline.values
                        if k.partition(".")[0] in tapes and k.partition(".")[2].startswith("coh_") and k not in found))


PUBLISH_DIR = "publish"
MANIFEST = "publish/manifest.json"
MATERIAL_CARD = "publish/material.k"
SPECIMEN_LOAD = "publish/specimen_load.csv"
BEND_STRENGTH = "publish/bend_strength.csv"
HISTORY_DIR = "publish/history"
SUPERSEDED_SUFFIX = "approved_material.superseded.json"
_CARD_OUTPUTS = {"lsdyna_mat": "lsdyna@1"}   # publish.outputs 항목 → 카드 솔버


@dataclass(frozen=True, slots=True)
class CurveOverlay:
    case_id: str
    observed: CurveSeries | None
    simulated: CurveSeries | None
    band: CurveBand | None
    compare_until: float | None = None           # 파손 전까지만 견준 단계의 견준 마지막 변위. 그 밖은 None


@dataclass(frozen=True, slots=True)
class StageReport:
    stage_id: str
    gate: GateDecision | None
    best: CandidateEvaluation | None
    candidates: tuple[CandidateEvaluation, ...]
    summaries: tuple[tuple[str, MetricSummary], ...]     # ("<case_id>:observed|simulated", 5대 지표)
    overlays: tuple[CurveOverlay, ...]
    search: SearchSpace | None = None                     # 탐색 범위(초기값·하한·상한·출처, 동결 계획에서)
    search_notes: tuple[str, ...] = ()                    # 탐색 범위 이동 기록(SEARCH_SHIFTED, stage15)
    unscored: tuple[str, ...] = ()                        # 평가하지만 점수에 넣지 않은(가중치 0) 지표
    lowpass_hz: float = 0.0                               # 지표를 재기 전에 곡선을 거른 주파수(0 = 거르지 않음)
    compared: tuple[str, ...] | None = None               # 파손 전까지만 견준 단계가 견준 지표. 그 밖은 None(지표를 모두 견준다)
    unchecked: tuple[str, ...] = ()                       # 그 단계가 확인하지 않은 파손값(카드에 재료 표의 값이 그대로 나감)


@dataclass(frozen=True, slots=True)
class ValidationCase:
    """피팅에 넣지 않은 검증 역할 케이스를 최종 값으로 푼 결과(최종 후보와 같은 정렬·지표)."""

    overlay: CurveOverlay
    evaluation: Evaluation | None                        # 해석이 끝나지 않았거나 같은 시험의 피팅 단계가 없으면 None
    unscored: tuple[str, ...] = ()                       # 같은 시험의 피팅 단계가 점수에 넣지 않은 지표
    lowpass_hz: float = 0.0                              # 그 단계가 지표를 재기 전에 곡선을 거른 주파수


@dataclass(frozen=True, slots=True)
class ReportData:
    run_id: str
    status_label: Literal["approved", "review", "partial"]
    run_status: str
    stages: tuple[StageReport, ...]
    ranks: tuple[RankSummary, ...]
    approval: ApprovalDecision | None
    inputs: tuple[ArtifactRef, ...]
    warnings: tuple[str, ...]
    units: tuple[tuple[str, str], ...] = ()      # 개정: parameters.csv 단위 열
    roles: tuple[tuple[str, str], ...] = ()      # 개정: parameters.csv role 열 (fixed|static|dynamic)
    demo: bool = False                           # Mock 솔버 또는 합성 관측 데이터 → 리포트 상단 '데모 데이터' 띠
    lsdyna_checks: tuple[StageCheck, ...] = ()   # GPU 최적화 확정 카드의 LS-DYNA 검증(고지 전용)
    plausibility: PlausibilityReport | None = None   # 물리 타당성 절(단계 22 K1). 없으면 절 자체가 없다
    given: tuple[tuple[str, float], ...] = ()    # 피팅하지 않고 입력한 테이프 `coh_*` 값(단계 27c). 테이프 시험이 없으면 비어 있다
    validation: tuple[ValidationCase, ...] = ()  # 검증 역할 케이스의 곡선·지표(순위 비교는 `ranks`)
    loads: tuple[SpecimenLoad, ...] = ()         # 소재에 가해진 하중(단계 33). 피팅 단계의 최적 후보와 검증 케이스
    strengths: tuple[StageStrength, ...] = ()    # 굽힘 단계의 층별 강도(단계 38). 강도를 구하는 목표가 아니면 비어 있다


@dataclass(frozen=True, slots=True)
class PublishManifest:
    run_id: str
    status_label: str
    files: tuple[ArtifactRef, ...]
    decision_id: str | None
    result_hash: str
    parents: tuple[ArtifactRef, ...]


def _unchecked(plan: RunPlan, st: StagePlan) -> tuple[str, ...]:
    """파손 전까지만 견준 단계에서, 카드에 재료 표의 값 그대로 나가는 PKG 재료의 파손값 변수(다른 단계가 찾은 것은 뺀다)."""
    if not _before_failure(st.objective):
        return ()
    found = {k for s in plan.stages if s.search is not None for k in s.search.keys}
    materials = {la.material for la in plan.package.layers} - {c.material for c in plan.raw_cards}
    modes = dict(plan.material_modes)
    return tuple(sorted(k for k, v in plan.baseline.values if v and k not in found and (mat := k.partition(".")[0]) in materials
                        and (n := k.partition(".")[2]) in EROSION_PARAMS and mode_uses(modes.get(mat, "auto"), n)))


def _before_failure(spec: ObjectiveSpec | None) -> bool:
    return spec is not None and spec.compare_range == "before_failure"


def _unscored(spec: ObjectiveSpec | None) -> tuple[str, ...]:
    return tuple(m.name for m in spec.metrics if m.weight <= 0) if spec is not None else ()


def _ref(files: ProjectFiles, rel: str, kind: str) -> ArtifactRef | None:
    if not files.exists(rel):
        return None
    sha = sha256_bytes(files.read_bytes(rel))
    return ArtifactRef(f"{kind}-{sha[:12]}", rel, kind, 1, sha)


class PublishService:
    def _builder(self, plan: RunPlan) -> ModelBuilder:
        """플랜별 ModelBuilder(chit 형상·메쉬 캐시). 발행 1회 동안 재사용."""
        cached = getattr(self, "_builder_cache", None)
        if cached is None or cached[0] is not plan:
            cached = (plan, ModelBuilder(self._registry, plan.package, plan.mesh, plan.link_snapshots(),
                                         package_mesh=package_mesh_loader(self._files)))
            self._builder_cache = cached
        return cached[1]

    def _lsdyna_checks(self, run_id: str, plan: RunPlan, frozen: dict) -> tuple[StageCheck, ...]:
        """고정 결과에 묶인 LS-DYNA 검증 파일(해시 확인)."""
        dirs = {st.stage_id: st.result_dir for st in plan.stages}
        out = []
        for item in frozen.get("lsdyna_checks", []) or []:
            rd = dirs.get(str(item.get("stage_id")))
            if rd is None:
                continue
            raw = self._files.read_bytes(f"{run_dir(run_id)}/{rd}/lsdyna_check.json", item.get("sha256"))
            out.append(decode(StageCheck, json.loads(raw)))
        return tuple(out)

    def __init__(self, files: ProjectFiles, store: RunStore, registry: Registry, catalog: ProfileCatalog,
                 clock: Clock, renderer: ReportRenderer, exporter: MatExporter, archiver: Archiver,
                 remove_file: Callable[[str], None] | None = None,
                 save_copy: Callable[[str, bytes], None] | None = None) -> None:
        self._files = files
        self._store = store
        self._registry = registry
        self._catalog = catalog
        self._clock = clock
        self._renderer = renderer
        self._exporter = exporter
        self._archiver = archiver
        self._remove = remove_file
        self._save_copy = save_copy            # (사용자가 고른 절대 경로, 바이트): 프로젝트 밖에 사본 저장
        self._loads = SpecimenLoads(files, store, registry, self._plan)
        self._plausibility: Callable[[str], PlausibilityReport | None] | None = None
        self._strength: Callable[[str], tuple[StageStrength, ...]] | None = None

    def attach_plausibility(self, fn: Callable[[str], PlausibilityReport | None]) -> None:
        """실행 물리 타당성 리포트(지금 근거) 함수(단계 22 K1, bootstrap이 KnowledgeService.report로 연결)."""
        self._plausibility = fn

    def attach_strength(self, fn: Callable[[str], tuple[StageStrength, ...]]) -> None:
        """층별 강도를 읽는 함수(단계 38 §7, bootstrap이 `BendStrengthService.read`로 연결)."""
        self._strength = fn

    def _strengths(self, run_id: str) -> tuple[StageStrength, ...]:
        """층별 강도. 읽지 못해도 리포트와 물성 카드는 나온다."""
        try:
            return self._strength(run_id) if self._strength is not None else ()
        except Exception as e:  # noqa: BLE001 - 발행을 막지 않는다
            _log.warning("층별 강도 %s: %s", run_id, e)
            return ()

    # -------------------------------------------------------------- 리포트 자료

    def _json(self, rel: str) -> object | None:
        return self._files.read_json(rel) if self._files.exists(rel) else None

    def _result(self, run_id: str, st: StagePlan, cand: str, case_id: str,
                jobs: dict[str, object]) -> SimulationResult | None:
        rec = jobs.get(f"{run_id}.{st.stage_id}.{cand}.{case_id}")
        if rec is None or getattr(rec, "state", None) != "finished" or not getattr(rec, "result_path", None):
            return None
        data = self._files.read_bytes(rec.result_path, rec.result_sha256)  # type: ignore[attr-defined]
        return decode(SimulationResult, json.loads(data))

    def _flexure(self, plan: RunPlan, case: CaseSpec) -> FlexureGeometry | None:
        if builds_model(case):   # 스냅샷 연결(예: chit): 형상은 시험 레시피(ModelBuilder 결과)에서
            return self._builder(plan).build(case).geometry.flexure
        test = self._registry.get("test", case.test_id)
        return build_geometry(plan.package, test.setup(case)).flexure  # type: ignore[attr-defined]

    def _stage(self, run_id: str, plan: RunPlan, st: StagePlan, jobs: dict[str, object]) -> StageReport:
        rd = f"{run_dir(run_id)}/{st.result_dir}"
        raw = self._json(f"{rd}/stage_result.json")
        result = decode(StageResult, raw) if raw is not None else None
        g = self._json(f"{rd}/gate.json")
        gate = decode(GateDecision, g) if g is not None else None
        candidates = tuple(sorted(result.candidates, key=lambda c: c.candidate_id)) if result else ()
        best = next((c for c in candidates if result and c.candidate_id == result.best_candidate_id), None)
        curve = st.objective.curve if st.objective is not None else "force_displacement"
        overlays: list[CurveOverlay] = []
        summaries: list[tuple[str, MetricSummary]] = []
        for case, ref in zip(st.cases, st.observations):
            obs = load_observation(self._files, ref.path, ref.sha256, case_id=case.case_id)
            res = self._result(run_id, st, best.candidate_id, case.case_id, jobs) if best else None
            sim = res.curve(curve) if res is not None else None
            if sim is not None and st.objective is not None:   # 평가와 같은 시작점 정렬(이슈 88)
                sim, _ = align_simulated(obs.target, sim, st.objective)
            ev = next((e for e in best.evaluations if e.case_id == case.case_id), None) if best else None
            overlays.append(CurveOverlay(case.case_id, obs.target, sim, obs.band, ev.compare_until if ev is not None else None))
            flexure = self._flexure(plan, case)
            for label, c in (("observed", obs.target), ("simulated", sim)):
                if c is not None and c.x_kind == AxisKind.DISPLACEMENT:
                    rule = st.objective.failure_rule if st.objective else FailureRule()
                    frac = st.objective.stiffness_fraction if st.objective else 0.2
                    summaries.append((f"{case.case_id}:{label}", metric_summary(c, flexure, rule, frac)))
        compared = tuple(m.name for m in st.objective.metrics) if _before_failure(st.objective) else None  # type: ignore[union-attr]
        return StageReport(st.stage_id, gate, best, candidates, tuple(summaries), tuple(overlays), st.search,
                           unscored=_unscored(st.objective), lowpass_hz=st.objective.lowpass_hz if st.objective else 0.0,
                           compared=compared, unchecked=_unchecked(plan, st))

    def _validation(self, run_id: str, plan: RunPlan, jobs: dict[str, object]) -> tuple[ValidationCase, ...]:
        """검증 단계의 케이스마다 시험·해석 곡선과 지표. 지표·정렬은 같은 시험의 피팅 단계(여럿이면 마지막)의 목적함수로 잰다."""
        specs = {st.test_id: st.objective for st in plan.stages if st.kind == "fit" and st.objective is not None}
        out = []
        for st in (s for s in plan.stages if s.kind == "validate"):
            for case, ref in zip(st.cases, st.observations):
                obs = load_observation(self._files, ref.path, ref.sha256, case_id=case.case_id)
                res, spec = self._result(run_id, st, VALIDATION_CANDIDATE, case.case_id, jobs), specs.get(case.test_id)
                sim = res.curve("force_time" if obs.target.x_kind == AxisKind.TIME else "force_displacement") if res else None
                ev = None
                if sim is not None and spec is not None:
                    sim, _ = align_simulated(obs.target, sim, spec)
                    ev = evaluate(obs, res, spec, self._flexure(plan, case))  # type: ignore[arg-type]
                out.append(ValidationCase(CurveOverlay(case.case_id, obs.target, sim, obs.band), ev, _unscored(spec),
                                          spec.lowpass_hz if spec is not None else 0.0))
        return tuple(out)

    def _plan(self, run_id: str) -> RunPlan:
        return load_plan(self._files, self._registry, self._catalog, run_id, self._store.load(run_id).plan_hash)

    # -------------------------------------------------------------- 공개

    def validation_cases(self, run_id: RunId) -> tuple[ValidationCase, ...]:
        """검증 역할 케이스의 곡선과 지표(6번 탭이 쓴다). 리포트의 검증 절과 같은 값이다."""
        state = self._store.load(run_id)
        plan = load_plan(self._files, self._registry, self._catalog, run_id, state.plan_hash)
        return self._validation(run_id, plan, {j.job_id: j for j in state.jobs})

    def specimen_loads(self, run_id: RunId) -> tuple[SpecimenLoad, ...]:
        """케이스마다 소재에 가해진 하중(단계 33). 리포트와 같은 값이고, 이 기능이 없던 때 끝난 실행도 읽는다."""
        plan = self._plan(run_id)
        return self._loads.read(run_id, plan, self._builder(plan).snapshot_for)

    def save_specimen_loads(self, run_id: RunId, path: str) -> int:
        """소재 하중 표(CSV)를 사용자가 고른 곳에 저장하고 담은 케이스 수를 돌려준다. 읽은 하중이 없으면 까닭과 함께 INVALID_STATE."""
        loads = self.specimen_loads(run_id)
        if not drawn(loads):
            why = " ".join(dict.fromkeys(ld.note for ld in loads if ld.note)) or "최적 후보가 정해진 단계가 없습니다."
            raise MatfitError(ErrorCode.INVALID_STATE, f"저장할 소재 하중이 없습니다. {why}")
        if self._save_copy is None:
            raise MatfitError(ErrorCode.INVALID_STATE, "프로젝트 밖에 파일을 저장할 수 없는 구성입니다")
        try:
            self._save_copy(path, specimen_load_csv(loads).encode("utf-8"))
        except OSError as e:
            raise MatfitError(ErrorCode.INVALID_STATE, "파일을 저장하지 못했습니다. 같은 파일이 엑셀에 열려 있거나 쓸 수 없는 폴더인지 "
                                                       f"보세요({e.strerror or e})") from e
        return sum(1 for ld in loads if ld.lines)

    def publish(self, run_id: RunId, archive: bool = False) -> PublishManifest:
        state = self._store.load(run_id)
        if state.status not in TERMINAL:
            raise MatfitError(ErrorCode.INVALID_STATE, f"종료되지 않은 실행은 내보낼 수 없다: {state.status.value}")
        if run_mode(self._files, run_id) == "verify":     # 가상검증(단계 19): 계획을 읽지 못해도 발행 대상 아님
            raise MatfitError(ErrorCode.INVALID_STATE, "가상검증 실행은 내보내기 대상이 아니다")
        plan = load_plan(self._files, self._registry, self._catalog, run_id, state.plan_hash)
        if plan.mode != "recipe":
            raise MatfitError(ErrorCode.INVALID_STATE, "모델 생성만 한 실행은 내보내기 대상이 아니다")
        rd = run_dir(run_id)
        frozen_ref = _ref(self._files, f"{rd}/{FROZEN}", "frozen_result")
        result_hash = frozen_ref.sha256 if frozen_ref else ""
        frozen = self._json(f"{rd}/{FROZEN}") or {}
        decision = _latest_decision(self._files, run_id)
        approved: ApprovedMaterialSet | None = None
        if decision is not None and decision.verdict == "approved" and decision.result_hash == result_hash:
            raw = self._json(f"{rd}/{APPROVED_FILE}")
            if raw is not None:
                cand = decode(ApprovedMaterialSet, raw)
                if cand.decision_id == decision.decision_id and cand.result_hash == result_hash:
                    approved = cand
        # 물리 타당성(단계 22 K1 §5.6): 지금 근거로 비물리면 material.k를 만들지 않는다(승인 뒤 카탈로그가 바뀐 경우 포함)
        pr = self._plausibility(str(run_id)) if self._plausibility is not None else None
        guard_blocked = pr is not None and pr.verdict.worst == Grade.UNPHYSICAL and approved is not None
        if guard_blocked:
            approved = None
        if approved is not None:
            label = "approved"
        elif state.status in (RunStatus.SUCCEEDED, RunStatus.COMPLETED_WITH_WARNINGS):
            label = "review"
        else:
            label = "partial"
        jobs = {j.job_id: j for j in state.jobs}
        notes: dict[str, list[str]] = {}
        for ev in self._store.events(run_id, 0, 100000):
            if ev.message_code == MessageCode.SEARCH_SHIFTED and ev.stage_id:
                notes.setdefault(ev.stage_id, []).append(ev.detail)
        stages = tuple(dataclasses.replace(self._stage(run_id, plan, st, jobs),
                                           search_notes=tuple(notes.get(st.stage_id, ())))
                       for st in plan.stages if st.kind == "fit")
        ranks = tuple(decode(RankSummary, r) for r in frozen.get("rank_summaries", []))  # type: ignore[union-attr]
        warnings: list[str] = []
        for s in stages:
            if s.gate is not None and s.gate.outcome != "passed":
                warnings += [f"gate:{s.stage_id}:{s.gate.outcome}:{r.code}:{r.case_id}" for r in s.gate.reasons]
        if plan.validation_required and (not ranks or any(r.status != "evaluated" for r in ranks)):
            warnings.append("validation:required_not_evaluated")
        if scope := speed_scope(plan):
            warnings.append(scope)
        warnings += estimate_check.run_notes(self._files, run_id, plan)
        if decision is not None and decision.verdict != "approved":
            warnings.append(f"approval:{decision.verdict}:{decision.decision_id}")
        # 원본 재료카드 재료(단계 18)는 고정 재료라 피팅 결과가 아니므로 발행 카드에서 뺀다
        warnings += [f"raw_card:{c.material}:{c.card_id}:발행 카드에서 제외(원본 카드 고정 재료)" for c in plan.raw_cards]
        if pr is not None:
            warnings += [f"plausibility:{x}" for x in pr.verdict.flagged()]
            if pr.verdict.unclassified:
                warnings.append(f"plausibility:unclassified:{','.join(pr.verdict.unclassified)}")
            if pr.verdict.worst == Grade.UNPHYSICAL:
                warnings.append("plausibility:unphysical:material.k를 만들지 않음(물리 한계 밖 값)")
        checks = self._lsdyna_checks(run_id, plan, frozen)
        inputs = sorted({r.path: r for st in plan.stages for r in st.observations}.values(), key=lambda r: r.path)
        demo = is_example(self._files, plan)
        model = self._registry.get("material", plan.material_model_ref)
        roles = {s.name: s.role for s in model.parameters()}  # type: ignore[attr-defined]
        data = ReportData(
            run_id=run_id, status_label=label, run_status=state.status.value,  # type: ignore[arg-type]
            stages=stages, ranks=ranks, approval=decision, inputs=tuple(inputs), warnings=tuple(warnings),
            units=plan.units, roles=tuple(sorted((k, roles.get(k.partition(".")[2], "")) for k, _ in plan.units)),
            demo=demo, lsdyna_checks=checks, plausibility=pr,
            given=_given_tape_values(self._files, plan), validation=self._validation(run_id, plan, jobs),
            loads=self._loads.read(run_id, plan, self._builder(plan).snapshot_for), strengths=self._strengths(run_id))
        target = WorkspaceRef(f"{rd}/{PUBLISH_DIR}")
        written: list[ArtifactRef] = list(self._renderer.render(data, target))
        if not drawn(data.loads) and self._remove is not None:
            self._remove(f"{rd}/{SPECIMEN_LOAD}")   # 전에는 읽었는데 그 뒤 해석 결과 파일을 지운 실행: 리포트와 맞춘다
        if not has_values(data.strengths) and self._remove is not None:
            self._remove(f"{rd}/{BEND_STRENGTH}")
        summ = self._store.summary(run_id)
        self._commit(run_id, MessageCode.REPORT_WRITTEN, label, summ)
        card_rel = f"{rd}/{MATERIAL_CARD}"
        card_solver = next((_CARD_OUTPUTS[o] for o in plan.publish.outputs if o in _CARD_OUTPUTS), None)
        if approved is not None and card_solver is not None:
            ctx = _card_context(plan, card_solver)
            note = "\n".join(filter(None, (CARD_NOTE if demo else "", card_note(plan))))
            written.append(self._exporter.write(approved, ctx, target, note))
        elif self._files.exists(card_rel) and self._remove is not None:
            self._remove(card_rel)   # 승인 철회(보류·반려) 뒤 이전 발행 카드 제거
        if approved is not None:
            written.append(_ref(self._files, f"{rd}/{APPROVED_FILE}", "approved_material"))  # type: ignore[arg-type]
        elif self._files.exists(f"{rd}/{APPROVED_FILE}") and not guard_blocked:
            self._invalidate_approved(rd)
        if decision is not None:
            written.append(_ref(self._files, f"{rd}/{REVIEWS_DIR}/{decision.decision_id}.json",  # type: ignore[arg-type]
                                "approval_decision"))
        for ref in written:   # 모든 파일 기록·해시 확인 뒤 매니페스트
            self._files.read_bytes(ref.path, ref.sha256)
        parents = [r for r in (
            _ref(self._files, f"{rd}/manifest.json", "run_manifest"),
            _ref(self._files, f"{rd}/snapshot/plan.json", "plan"),
            _ref(self._files, f"{rd}/snapshot/recipe_resolved.json", "recipe_resolved"),
            frozen_ref) if r is not None]
        manifest = PublishManifest(run_id, label, tuple(sorted(written, key=lambda r: r.path)),
                                   decision.decision_id if decision else None, result_hash, tuple(parents))
        self._keep_history(rd)
        self._files.write_json_atomic(f"{rd}/{MANIFEST}", {"manifest": manifest,
                                                         "published_utc": self._clock.now_utc()},
                                      kind="publish_manifest")
        self._commit(run_id, MessageCode.PUBLISHED, f"{label} files={len(manifest.files)}", summ)
        if archive:
            ref = self._archiver.write(run_id, f"archives/{run_id}.zip")
            self._commit(run_id, MessageCode.PUBLISHED, f"archive {ref.path} sha256={ref.sha256}", summ)
        return manifest

    def _invalidate_approved(self, rd: str) -> None:
        """무효가 된 승인 물성(반려·보류·결과 변경)을 승인본으로 오인하지 않게 `publish/approved_material.json`에서
        치운다: 바이트 그대로 `publish/reviews/<decision_id>.approved_material.superseded.json`으로 옮긴다(근거 보존)."""
        src = f"{rd}/{APPROVED_FILE}"
        data = self._files.read_bytes(src)
        try:
            did = str(json.loads(data).get("decision_id") or "unknown")
        except (json.JSONDecodeError, AttributeError):
            did = "unknown"
        if not re.match(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}$", did) or ".." in did:
            did = "unknown"   # 파일 이름으로 쓸 수 없는 결정 ID
        dest = f"{rd}/{REVIEWS_DIR}/{did}.{SUPERSEDED_SUFFIX}"
        if self._files.exists(dest) and self._files.read_bytes(dest) != data:
            # 같은 결정 ID의 다른 바이트가 이미 보존돼 있으면 덮어쓰지 않는다(근거 유실 방지)
            dest = f"{rd}/{REVIEWS_DIR}/{did}.{sha256_bytes(data)[:12]}.{SUPERSEDED_SUFFIX}"
        if not (self._files.exists(dest) and self._files.read_bytes(dest) == data):
            self._files.write_bytes_atomic(dest, data, kind="approved_material_superseded")
        self._files.read_bytes(dest, sha256_bytes(data))   # 보존본 확인 뒤에만 원본 제거(중단 시 둘 다 남음)
        if self._remove is not None:
            self._remove(src)

    def _keep_history(self, rd: str) -> None:
        """이전 발행 매니페스트를 `publish/history/<seq>_manifest.json`으로 보존(덮어쓰기 전)."""
        cur = f"{rd}/{MANIFEST}"
        if not self._files.exists(cur):
            return
        data = self._files.read_bytes(cur)
        seq = 1
        while self._files.exists(f"{rd}/{HISTORY_DIR}/{seq:04d}_manifest.json"):
            seq += 1
        last = f"{rd}/{HISTORY_DIR}/{seq - 1:04d}_manifest.json"
        if seq > 1 and self._files.read_bytes(last) == data:
            return   # 이미 보존됨(이력 기록 뒤 매니페스트 쓰기 전에 중단된 재실행): 중복 이력 만들지 않음
        self._files.write_bytes_atomic(f"{rd}/{HISTORY_DIR}/{seq:04d}_manifest.json", data,
                                       kind="publish_manifest_history")

    def _commit(self, run_id: str, code: MessageCode, detail: str, summ) -> None:
        st = self._store.load(run_id)
        self._store.commit(run_id, RunUpdate(st.generation, events=(
            NewEvent(None, None, st.status.value, summ.done_count, summ.planned_count, code, detail),)))
