"""굽힘 단계의 '맞출 목표' 제안(계약 docs/contracts/stage38-bend-goals.md §5). 읽기만 한다. 해석을 내지 않는다.

- `before`: 실행하기 전. 계획 검사와 같은 규칙(`domain/goal_advice.advise_before`)을 지금 프로젝트의 재료 값·시험 데이터에 댄다.
- `after`: 실행이 끝난 뒤. '파손까지'로 맞춘 단계에서 이미 푼 후보를 모두 기울기로 다시 재어, 다시 고르기로 해결되는지 새로 실행해야
  하는지 알린다. 결과 파일을 모두 읽으므로 화면에서는 배경 작업으로 부른다. 끝난 실행은 한 번만 계산한다."""
from __future__ import annotations

import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from ap_pkg_matfit.domain.curves import CurveSeries
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.fit_goals import FULL, SLOPE, STRENGTH, goal_of
from ap_pkg_matfit.domain.goal_advice import GoalAdvice, advise_before, used_material_names
from ap_pkg_matfit.domain.material_cards import effective_material_modes
from ap_pkg_matfit.domain.material_modes import failure_keys
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS

from . import repick
from ._snapshot import load_plan
from .events import RunStatus
from .pipeline import stage_origin_run
from .ports import ProfileCatalog, ProjectFiles, RunStore
from .project_service import ProjectManifest, ProjectService
from .recipe_combos import specimen_package
from .registry import Registry
from .repick import PickedCandidate

REPICK, RERUN_SLOPE = "REPICK", "RERUN_SLOPE"
_FINISHED = (RunStatus.SUCCEEDED, RunStatus.COMPLETED_WITH_WARNINGS, RunStatus.GATE_BLOCKED)


@dataclass(frozen=True, slots=True)
class RunAdvice:
    """끝난 실행의 단계 하나에 대한 제안. 기울기 오차는 케이스 가운데 가장 큰 값이다."""
    code: Literal["REPICK", "RERUN_SLOPE"]
    stage_id: str
    message: str
    goal: str                        # 권하는 목표의 이름: 다시 고르기는 "slope_strength", 새 실행은 "slope"
    limit_pct: float                 # 기울기 합격 기준 [%]
    current: PickedCandidate | None  # 지금 최적 후보(없던 단계면 None)
    better: PickedCandidate | None   # 다시 고르면 뽑히는 후보(기울기를 계산한 후보가 없으면 None)
    used: int                        # 다시 잰 후보 수
    skipped: int                     # 해석 결과가 없거나 읽을 수 없어 뺀 후보 수


class GoalAdvisor:
    def __init__(self, files: ProjectFiles, registry: Registry, store: RunStore, catalog: ProfileCatalog,
                 projects: ProjectService) -> None:
        self._files, self._registry, self._store, self._catalog = files, registry, store, catalog
        self._projects = projects
        self._done: dict[tuple[str, str], RunAdvice | None] = {}
        self._lock = threading.Lock()

    # -------------------------------------------------------------- 실행 전

    def before(self, test_id: str, objective: str, gate_profile: str, keys: Sequence[str], case_ids: Sequence[str],
               package_id: str = "", received_keys: Iterable[str] = ()) -> tuple[GoalAdvice, ...]:
        """단계 하나의 제안(중요한 것부터, 없으면 빈 튜플). `package_id`가 비면 케이스의 시편에서 찾고, `received_keys`는 앞 단계의
        확정값으로 받는 재료 값이다. 읽지 못한 데이터는 건너뛴다."""
        kind = TEST_KINDS.match(test_id)
        if kind is None or not kind.goals:
            return ()
        project = self._projects.load()
        curves: dict[str, CurveSeries] = {}
        for cid in case_ids:
            try:
                curves[cid] = self._projects.observation(cid).target
            except MatfitError:
                continue
        return advise_before(kind, goal_of(kind.goals, objective, gate_profile), tuple(keys),
                             self._used_names(project, package_id, case_ids, (*keys, *received_keys)), curves)

    @staticmethod
    def _used_names(project: ProjectManifest, package_id: str, case_ids: Sequence[str],
                    keys: Sequence[str]) -> frozenset[str] | None:
        """PKG 재료에서 쓰이는 값의 이름. PKG를 모르거나 원본 카드를 쓰는 재료가 있으면 None(값을 알 수 없다)."""
        ids = [package_id] if package_id else [specimen_package(project, c) for cid in case_ids
                                               if (c := project.case(cid)) is not None]
        packages = [p for i in dict.fromkeys(ids) if i and (p := project.package(i)) is not None]
        materials = {la.material for p in packages for la in p.layers}
        if not materials or any(lk.kind == "raw" and lk.material in materials for lk in project.material_cards):
            return None
        modes: dict[str, str] = {}
        try:
            for p in packages:
                modes.update(effective_material_modes(p, project.material_cards))
        except MatfitError:
            return None
        return used_material_names(materials, modes, (*project.baseline.as_dict(), *keys))

    # -------------------------------------------------------------- 실행 뒤

    def after(self, run_id: str, stage_id: str) -> RunAdvice | None:
        """끝난 실행의 '파손까지' 단계에서 지금 최적 후보의 기울기 오차가 기준을 넘거나 최적 후보가 없을 때의 제안. 다시 고르면 뽑히는
        후보(손실이 가장 작은 후보)가 기준 안이면 `REPICK`, 아니면 `RERUN_SLOPE`. 그 밖은 None. 파손값도 찾은 단계(취성 재료의 강도)는
        기울기만 견주면 그 값이 정해지지 않아 제안하지 않는다."""
        key = (str(run_id), stage_id)
        with self._lock:
            if key in self._done:
                return self._done[key]
        state = self._store.load(key[0])
        if state.status not in _FINISHED:
            return None
        advice = self._judge(key[0], stage_id, state.plan_hash)
        with self._lock:
            self._done[key] = advice
        return advice

    def _judge(self, run_id: str, stage_id: str, plan_hash: str) -> RunAdvice | None:
        try:
            plan = load_plan(self._files, self._registry, self._catalog, run_id, plan_hash)
        except MatfitError:              # 가상검증 실행 등 최적화 계획이 없는 실행
            return None
        st = next((s for s in plan.stages if s.stage_id == stage_id and s.kind == "fit"), None)
        kind = TEST_KINDS.match(st.test_id) if st is not None else None
        if st is None or kind is None or st.objective is None or st.gate is None or st.search is None \
                or failure_keys(st.search.keys) \
                or goal_of(kind.goals, st.objective.objective_id, st.gate.profile_id) != FULL:
            return None
        origin = stage_origin_run(self._files, self._store, run_id, stage_id) or run_id
        past = repick.past_stage(self._files, self._store, run_id, origin, st)
        if past is None or not past.candidates:         # 풀린 해석이 없다: 목표를 바꿔도 나아질지 알 수 없다
            return None
        scored = repick.rescore(self._files, st, past, self._catalog.objective(SLOPE.objective))
        limit = float(self._catalog.gate(SLOPE.gate, "stop").max_rel_error_pct)

        def fits(p: PickedCandidate | None) -> bool:
            return p is not None and p.error_pct is not None and p.error_pct <= limit + 1e-9
        current = repick.picked(next((e for e in scored if e.candidate_id == past.best_id), None))
        if fits(current):
            return None
        better = repick.picked(repick.best_of(scored))
        now = "점수를 낸 후보가 없습니다" if past.best_id is None else \
            "지금 최적 후보는 기울기를 계산하지 못했습니다(해석 하중이 중간에 크게 떨어지거나 떨리면 그렇습니다)" \
            if current is None or current.error_pct is None else \
            f"지금 최적 후보의 기울기 오차가 {current.error_pct:.0f} %입니다(기준 {limit:g} %)"
        if fits(better):
            assert better is not None
            return RunAdvice(REPICK, stage_id,
                             f"'파손까지'로 맞춘 결과, {now}. 이미 푼 후보 {better.candidate_id}의 기울기 오차는 {better.error_pct:.1f} %라 "
                             "해석을 다시 하지 않고 고를 수 있습니다", STRENGTH.key, limit, current, better, len(past.candidates), past.skipped)
        return RunAdvice(RERUN_SLOPE, stage_id,
                         f"'파손까지'로 맞춘 결과, {now}. 이미 푼 후보 {len(past.candidates)}개에도 기울기가 맞는 것이 없습니다 — 4. 해석 "
                         "계획에서 '맞출 목표'를 '기울기만'으로 바꿔 새로 실행하세요", SLOPE.key, limit, current, better,
                         len(past.candidates), past.skipped)


__all__ = ["GoalAdvisor", "RunAdvice", "PickedCandidate", "REPICK", "RERUN_SLOPE"]
