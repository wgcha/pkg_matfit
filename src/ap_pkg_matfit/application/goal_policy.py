"""에이전트의 '맞출 목표' 규칙(계약 docs/contracts/stage38-bend-goals.md §9): 계획 초안에서 고를 수 있는 목표와 거절하는 까닭.

합격 기준은 사람만 낮춘다. 에이전트가 고를 수 있는 것은 찾는 변수의 기본 목표, 실행 전 제안(`GoalAdvisor.before`)이 권한 목표, 더 엄한
목표('파손까지')이고, '기울기만'을 고를 수 있으면 합격 기준이 같은 '기울기와 강도'도 고를 수 있다. 같은 시험 데이터의 가장 최근 결과가
'파손까지'로 푼 것이면 기본 목표라도 낮추지 않는다(결과를 보고 기준을 바꾸지 않게). 사람이 화면에서 낮춰 푼 뒤에는 그 목표를 이어 쓴다.

실행 요청은 막지 않고 `GOAL_LOWERED:<단계>`로 알린다(`lowered_flags`). 에이전트 초안을 4번 탭에서 그대로 저장하면 바이트까지 같고 만든 이도
남아(`StageModel.to_recipe`), 그 목표를 사람이 정했는지 계획 파일이나 감사 기록으로 가릴 수 없다. 판정만 하고 아무것도 쓰지 않는다."""
from __future__ import annotations

import json
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from ap_pkg_matfit.domain.digest import GOAL_LOWERED
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.fit_goals import BEND_GOALS, FULL, SLOPE, STRENGTH, FitGoal, goal_of, judges_before_failure
from ap_pkg_matfit.domain.goal_advice import GoalAdvice
from ap_pkg_matfit.domain.materials import LockedMaterialSet

from ._snapshot import run_dir
from .plan_builder import StageRow, goals_of, stage_defaults
from .project_service import dataset_meta_path

if TYPE_CHECKING:
    from .goal_advisor import GoalAdvisor
    from .ports import ProjectFiles
    from .recipe_compiler import RunPlan
    from .run_reader import RunReader

PROJECT_REF = "project:"                  # 계획 파일의 `lock_from`: 프로젝트에 저장된 확정값 파일
ASK_HUMAN = ("목표를 낮춰야 하면 request_human_action(kind change_acceptance)으로 사람에게 4. 해석 계획 탭의 '맞출 목표'를 바꿔 달라고 "
             "부탁하세요")

Advise = Callable[[int], "tuple[GoalAdvice, ...]"]        # 단계 번호 → '파손까지'로 둘 때의 제안
Solved = Callable[[str, "Sequence[str]"], str]            # (시험, 케이스) → 가장 최근 결과인 '파손까지' 실행의 ID, 없으면 ""


@dataclass(frozen=True, slots=True)
class GoalStage:
    """목표를 살피는 피팅 단계 하나: 계획 초안의 행이나 컴파일한 계획의 단계."""
    stage_id: str
    test_id: str
    objective: str
    gate_profile: str
    keys: tuple[str, ...]
    case_ids: tuple[str, ...]
    lock_output: str = ""
    lock_from: str = ""                   # 계획 파일의 `lock_from`과 같은 글

    @property
    def has_goals(self) -> bool:
        return bool(goals_of(self.test_id))

    @property
    def goal(self) -> FitGoal | None:
        return goal_of(goals_of(self.test_id), self.objective, self.gate_profile)

    @property
    def default(self) -> FitGoal | None:
        """이 단계의 찾는 변수에 맞는 기본 목표."""
        return goal_of(goals_of(self.test_id), *stage_defaults(self.test_id, self.keys))


@dataclass(frozen=True, slots=True)
class GoalRefusal:
    """에이전트가 쓸 수 없는 목표. `index` = 단계 번호, `run_id` = 가장 최근의 '파손까지' 실행(RESULT_SEEN일 때만)."""
    index: int
    stage_id: str
    goal: str
    code: Literal["LOWER_GOAL", "RESULT_SEEN"]
    message: str
    run_id: str = ""


def stages_of_rows(rows: Iterable[StageRow]) -> tuple[GoalStage, ...]:
    return tuple(GoalStage(r.stage_id, r.test, r.objective, r.gate_profile, tuple(r.material_keys), tuple(r.cases),
                           r.lock_output, r.lock_from) for r in rows)


def stages_of_plan(plan: "RunPlan") -> tuple[GoalStage, ...]:
    """컴파일한 계획의 피팅 단계(모델 생성·검증 단계는 뺀다)."""
    out = []
    for st in plan.stages:
        if st.kind != "fit" or st.objective is None or st.gate is None:
            continue
        src = st.lock_source
        ref = "" if src is None else src.ref if src.kind == "internal" else f"{PROJECT_REF}{src.ref}#sha256={src.sha256}"
        out.append(GoalStage(st.stage_id, st.test_id, st.objective.objective_id, st.gate.profile_id,
                             tuple(st.search.keys) if st.search is not None else (), tuple(c.case_id for c in st.cases),
                             st.lock_output or "", ref))
    return tuple(out)


def received_keys(files: "ProjectFiles", stages: Sequence[GoalStage], index: int) -> tuple[str, ...]:
    """이 단계가 앞 단계나 프로젝트의 확정값 파일에서 받는 재료 값. 읽지 못하는 파일은 빈 튜플(단계 검사가 알린다)."""
    ref = stages[index].lock_from
    if not ref.startswith(PROJECT_REF):
        return next((s.keys for s in stages[:index] if ref and f"{s.stage_id}.{s.lock_output}" == ref), ())
    rel, _, sha = ref[len(PROJECT_REF):].partition("#sha256=")
    try:
        return tuple(LockedMaterialSet.from_json(json.loads(files.read_bytes(rel, sha))).keys) if files.exists(rel) else ()
    except (MatfitError, OSError, ValueError, KeyError, TypeError, AttributeError):
        return ()


def advise_stage(advisor: "GoalAdvisor", files: "ProjectFiles", stages: Sequence[GoalStage], index: int, package_id: str,
                 goal: FitGoal | None = None) -> tuple[GoalAdvice, ...]:
    """단계 하나의 실행 전 제안(목표가 없는 시험은 빈 튜플). `goal`을 주면 그 목표로 둘 때의 제안."""
    s = stages[index]
    if not s.has_goals:
        return ()
    objective, gate = (s.objective, s.gate_profile) if goal is None else (goal.objective, goal.gate)
    return advisor.before(s.test_id, objective, gate, s.keys, s.case_ids, package_id, received_keys(files, stages, index))


def allowed_goals(default: FitGoal | None, recommended: Collection[str] = ()) -> tuple[FitGoal, ...]:
    """에이전트가 고를 수 있는 목표. `recommended` = 실행 전 제안이 권한 목표의 이름."""
    keys = {FULL.key, *recommended, *(() if default is None else (default.key,))}
    if SLOPE.key in keys:
        keys.add(STRENGTH.key)
    return tuple(g for g in BEND_GOALS if g.key in keys)


def refusals(stages: Sequence[GoalStage], advise: Advise, solved: Solved) -> tuple[GoalRefusal, ...]:
    """에이전트가 쓸 수 없는 목표를 고른 단계(없으면 빈 튜플). 견주는 구간이 파손까지인 목표는 언제나 된다."""
    out = []
    for i, s in enumerate(stages):
        goal = s.goal
        if goal is None or not judges_before_failure(goal):
            continue
        name = f"단계 {s.stage_id}의 맞출 목표 '{goal.label}'({goal.key})"
        if run_id := solved(s.test_id, s.case_ids):
            out.append(GoalRefusal(
                i, s.stage_id, goal.key, "RESULT_SEEN",
                f"{name}: 에이전트가 고를 수 없습니다. 이 시험 데이터의 가장 최근 결과가 '{FULL.label}'로 푼 실행({run_id})이라, 결과를 "
                f"본 뒤에 합격 기준을 낮추는 일이 됩니다. goal: \"{FULL.key}\"로 두면 이전 목표가 그대로입니다. {ASK_HUMAN}", run_id))
        elif goal not in allowed_goals(s.default, [a.recommend for a in advise(i) if a.recommend]):
            out.append(GoalRefusal(
                i, s.stage_id, goal.key, "LOWER_GOAL",
                f"{name}: 에이전트가 고를 수 없습니다. 이 단계의 기본 목표보다 합격 기준이 낮고, 계획 검사가 권한 목표도 아닙니다. goal을 "
                f"비우거나 \"{FULL.key}\"로 두세요. {ASK_HUMAN}"))
    return tuple(out)


def lowered_flags(stages: Sequence[GoalStage], solved: Solved) -> tuple[str, ...]:
    """실행 요청에 붙이는 알림: 가장 최근 결과가 '파손까지'인 케이스를 더 낮은 목표로 맞추는 단계마다 `GOAL_LOWERED:<단계>`."""
    return tuple(f"{GOAL_LOWERED}{s.stage_id}" for s in stages if judges_before_failure(s.goal) and solved(s.test_id, s.case_ids))


def solved_past_failure(reader: "RunReader", test_id: str, case_ids: Sequence[str], datasets: Mapping[str, str | None]) -> str:
    """이 케이스들의 시험 데이터(`_marks`)마다 가장 최근에 나온 피팅 결과를 보고, 하나라도 '파손까지'(파손 뒤의 곡선도
    견주는 목적함수)면 그 실행의 ID, 아니면 "". `datasets` = 케이스 ID → 지금 데이터셋 ID. 그 뒤에 사람이 낮은 목표로 다시 푼 것은 세지 않고,
    에이전트가 `GOAL_LOWERED`를 달고 제출한 단계(스스로 다음 허용의 근거가 되지 않게)는 건너뛴다."""
    left = set().union(*(_marks(reader, c, datasets.get(c)) for c in case_ids))
    rows = [(run_id, st, marks) for run_id, st in reader.fit_results(test_id)
            if (marks := left & _stage_marks(reader, st)) and st.get("stage_id") not in reader.lowered_stages(run_id)]
    rows = [r for _, _, r in sorted(((reader.result_utc(r[0], str(r[1].get("stage_id"))), i, r) for i, r in enumerate(rows)),
                                    key=lambda x: x[:2], reverse=True)]
    strict = [(run_id, marks) for run_id, st, marks in rows if _past_failure(st)]
    for run_id, st, marks in rows:
        if _past_failure(st):
            if marks & left:
                return run_id
        else:                                 # 한 실행이 같은 데이터를 두 목표로 풀었으면 엄한 쪽으로 본다
            left -= marks.difference(*(m for r, m in strict if r == run_id))
    return ""


def frozen_stages(plan: Mapping[str, Any]) -> tuple[tuple[GoalStage, ...], dict[str, str | None]]:
    """실행이 저장한 계획의 피팅 단계와, 그 케이스들의 데이터셋."""
    fits = [st for st in plan.get("stages") or () if isinstance(st, Mapping) and st.get("kind") == "fit"]
    stages = tuple(GoalStage(str(st.get("stage_id")), str(st.get("test_id")), str((st.get("objective") or {}).get("objective_id")),
                             str((st.get("gate") or {}).get("profile_id")), tuple((st.get("search") or {}).get("keys") or ()),
                             tuple(_cases(st))) for st in fits)
    return stages, {c: d for st in fits for c, d in _cases(st).items()}


def _cases(stage: Mapping[str, Any]) -> dict[str, str | None]:
    return {str(c.get("case_id")): c.get("dataset_id") for c in stage.get("cases") or () if isinstance(c, Mapping)}


def _stage_marks(reader: "RunReader", stage: Mapping[str, Any]) -> set[str]:
    return set().union(*(_marks(reader, c, d) for c, d in _cases(stage).items()))


def _marks(reader: "RunReader", case_id: str, dataset_id: str | None, depth: int = 4) -> set[str]:
    """같은 시험 데이터인지 가리는 표시: 데이터셋, 정리한 곡선의 해시, 원본 파일의 해시와 하중 열(파일 하나에 여러 케이스의 열이 있을 수
    있다). 산포에서 만든 대표 케이스는 원본 케이스의 데이터 표시도 갖는다. 데이터셋을 모르면 케이스 ID로 본다. 데이터셋을 알면 케이스 ID는
    보지 않는다: 케이스의 데이터를 바꾸는 것은 사람만 하고, 옛 데이터의 결과는 새 데이터의 결과가 아니다."""
    if not dataset_id:
        return {f"case:{case_id}"}
    out = {f"data:{dataset_id}"}
    meta = reader.read_json(dataset_meta_path(dataset_id))
    if not isinstance(meta, Mapping):
        return out
    if sha := meta.get("curves_sha256"):
        out.add(f"curves:{sha}")
    first = found = meta.get("import")
    while isinstance(found, Mapping):         # 덧붙인 데이터는 앞서 등록한 기록이 `previous_import`에 있다
        if isinstance(mapping := found.get("mapping"), Mapping):
            out |= {f"file:{sha}:{mapping.get('y_column')}" for sha in meta.get("source_hashes") or ()}
        found = found.get("previous_import")
    source = first.get("scatter") if isinstance(first, Mapping) else None
    if isinstance(source, Mapping) and source.get("source_case") and depth:
        out |= _marks(reader, str(source["source_case"]), source.get("source_dataset"), depth - 1)
    return out


def _past_failure(stage: Mapping[str, Any]) -> bool:
    objective = stage.get("objective")
    return isinstance(objective, Mapping) and objective.get("compare_range") != "before_failure"


__all__ = ["GoalStage", "GoalRefusal", "stages_of_rows", "stages_of_plan", "received_keys", "advise_stage", "allowed_goals",
           "refusals", "lowered_flags", "solved_past_failure", "frozen_stages"]
