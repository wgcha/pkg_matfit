"""굽힘 시험에서 맞출 목표(계약 docs/contracts/stage38-bend-goals.md §1): 기울기만 · 기울기와 강도 · 파손까지.

목표 = (목적함수, 합격 기준)의 이름 있는 짝이다. 따로 저장하지 않는다: 계획 파일의 `objective`와 `gate.profile`이 곧 목표이고,
`goal_of`가 그 짝에서 이름을 찾는다. 목표가 있는 시험은 `TestKind.goals`에 적는다(3점·4점굽힘). 다른 시험은 비어 있다.
화면·에이전트·컴파일 검사가 이 순수 함수들로 같은 답을 얻는다."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

SLOPE_KEY_NAME = "static_e"          # 기울기(강성)만으로 정해지는 재료 값: 준정적 탄성계수


@dataclass(frozen=True, slots=True)
class FitGoal:
    """맞출 목표 하나. `tip`은 고를 때 보이는 설명 한 줄(사용자 글)."""
    key: str
    label: str
    objective: str        # 목적함수 프로필 ID
    gate: str             # 합격 기준 프로필 ID
    tip: str


SLOPE = FitGoal(
    "slope", "기울기만", "bending_slope_v1", "bending_slope_qualification_v1",
    "시험이 파손하기 전까지의 기울기(탄성계수)만 맞춥니다. 파손 뒤의 하중은 견주지 않습니다")
STRENGTH = FitGoal(
    "slope_strength", "기울기와 강도", "bending_slope_strength_v1", "bending_slope_qualification_v1",
    "기울기를 맞추고, 시험의 최대 하중에서 층마다의 응력(강도)을 계산해 결과에 적습니다. 해석 횟수는 '기울기만'과 같습니다")
FULL = FitGoal(
    "full", "파손까지", "bending_stiffness_v1", "bending_qualification_v1",
    "기울기·최대 하중·파손 변위와 곡선 전체를 맞춥니다. 재료 표의 파손값이 시험의 파손 시점과 맞거나 파손값도 함께 찾을 때 쓰세요")
BEND_GOALS: tuple[FitGoal, ...] = (SLOPE, STRENGTH, FULL)


def goal_of(goals: Sequence[FitGoal], objective_id: str, gate_id: str) -> FitGoal | None:
    """목적함수와 합격 기준이 모두 같은 목표. 직접 고친 계획(짝이 어긋남)과 목표가 없는 시험은 None."""
    return next((g for g in goals if g.objective == objective_id and g.gate == gate_id), None)


def goal_by_key(goals: Sequence[FitGoal], key: str) -> FitGoal | None:
    """이름(`slope`·`slope_strength`·`full`)으로 찾은 목표. 없으면 None."""
    return next((g for g in goals if g.key == key), None)


def only_slope_keys(keys: Iterable[str]) -> bool:
    """찾는 변수(`<재료>.<이름>`)가 모두 준정적 탄성계수인가. 하나도 없으면 거짓."""
    names = [str(k).partition(".")[2] for k in keys]
    return bool(names) and all(n == SLOPE_KEY_NAME for n in names)


def default_goal(goals: Sequence[FitGoal], keys: Iterable[str], fallback_objective: str) -> FitGoal | None:
    """찾는 변수에 맞는 기본 목표: 모두 `static_e`면 '기울기만'(탄성계수로는 파손 시점을 옮길 수 없다), 아니면
    `fallback_objective`(= `TestKind.objective`)를 쓰는 목표. 목표가 없는 시험은 None."""
    if only_slope_keys(keys) and SLOPE in goals:
        return SLOPE
    return next((g for g in goals if g.objective == fallback_objective), None)


def judges_before_failure(goal: FitGoal | None) -> bool:
    """시험이 파손하기 전까지만 견주는 목표인가('기울기만'·'기울기와 강도')."""
    return goal is not None and goal.key in (SLOPE.key, STRENGTH.key)


__all__ = ["FitGoal", "SLOPE", "STRENGTH", "FULL", "BEND_GOALS", "SLOPE_KEY_NAME", "goal_of", "goal_by_key",
           "only_slope_keys", "default_goal", "judges_before_failure"]
