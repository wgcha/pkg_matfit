"""굽힘 단계의 '맞출 목표'를 실행 전에 살피는 규칙(계약 docs/contracts/stage38-bend-goals.md §5). 순수 계산.

계획 검사(컴파일 경고)·4번 탭·에이전트가 같은 함수를 부른다. 사람이 정하는 값은 바꾸지 않고 제안만 한다."""
from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .curves import CurveSeries, FailureRule
from .first_failure import bend_ratio, first_failure
from .fit_goals import FULL, SLOPE, FitGoal
from .hardening import HARDENING_KEYS
from .material_modes import FAILURE_PARAMS, mode_uses

if TYPE_CHECKING:
    from .test_kinds import TestKind

FAILURE_NOT_SEARCHED, CURVE_BENDS, NO_FAILURE_IN_DATA = "FAILURE_NOT_SEARCHED", "CURVE_BENDS", "NO_FAILURE_IN_DATA"
BEND_LIMIT = 0.9                 # 첫 파손 전 `bend_ratio`가 이보다 작으면 탄성만으로는 그 휨을 만들 수 없다
YIELD_NAMES = ("sigma_y", *HARDENING_KEYS)                                    # 항복·경화
FAILURE_NAMES = FAILURE_PARAMS                                                # 파손(침식)
SLOPE_HINT = "파손이 필요 없으면 '맞출 목표'를 '기울기만'으로 바꾸세요"


@dataclass(frozen=True, slots=True)
class GoalAdvice:
    """제안 하나. `recommend` = 먼저 권하는 목표의 이름(`FitGoal.key`), 목표를 바꾸는 일이 아니면 None. `others` = 다른 방법(글)."""
    code: str
    message: str
    recommend: str | None
    others: tuple[str, ...] = ()


def used_material_names(materials: Iterable[str], modes: Mapping[str, str], keys: Iterable[str]) -> frozenset[str]:
    """`materials`에서 해석에 실제로 쓰이는 값의 이름. `keys` = 값이 있거나 찾는 `<재료>.<이름>`. 탄성 모델은 항복·파손 값을,
    탄소성 모델은 파손 값을, 취성 모델은 항복·파단변형률을 쓰지 않는다(`mode_uses`)."""
    wanted = set(materials)
    pairs = (k.partition(".") for k in keys)
    return frozenset(n for m, _, n in pairs if m in wanted and mode_uses(modes.get(m, "auto"), n))


def _names(cases: Sequence[str]) -> str:
    return ", ".join(cases)


def advise_before(kind: "TestKind", goal: FitGoal | None, keys: Sequence[str], material_names: Collection[str] | None,
                  curves: Mapping[str, CurveSeries]) -> tuple[GoalAdvice, ...]:
    """실행하기 전의 제안, 앞에 있는 것부터 중요하다. 제안이 없으면 빈 튜플.

    `material_names` = 이 PKG 재료에서 쓰이는 값의 이름(`used_material_names`; 모르면 None — 원본 카드 등), `curves` = 케이스마다
    피팅에 쓰는 시험 곡선. 목표가 없는 시험이면 빈 튜플이다."""
    if not kind.goals:
        return ()
    out: list[GoalAdvice] = []
    searched = {k.partition(".")[2] for k in keys}
    if goal == FULL:
        # '파손까지'가 점수를 내는 강하(50 %)가 있는가. 점 하나가 튄 것은 파손으로 보지 않는다(`first_failure`)
        no_drop = [cid for cid, c in curves.items() if not first_failure(c, FailureRule().drop_fraction).dropped]
        broken = [cid for cid, c in curves.items() if cid not in no_drop and not c.synthetic]
        if broken and searched.isdisjoint(FAILURE_NAMES):
            out.append(GoalAdvice(
                FAILURE_NOT_SEARCHED,
                f"케이스 {_names(broken)}의 시험 하중이 파손으로 떨어지는데 이 단계는 파손값을 찾지 않습니다 — 해석이 깨지는 시점이 시험과 "
                "다르면 기울기가 오르는 하중과 떨어진 하중 사이로 치우칩니다. '맞출 목표'를 '기울기만'으로 바꾸세요", SLOPE.key,
                ("강도도 필요하면 '기울기와 강도'",
                 "파손까지 맞추려면 재료 표의 인장 파단변형률을 해석이 시험의 파손 변위에서 깨지게 맞추기",
                 "소성 없이 깨지는 재료면 2. 모델 > 시편 설계에서 모델을 탄성+파단(취성)으로 바꾸고 인장 파단응력(tens_stress)을 "
                 "탄성계수와 함께 찾기")))
        if no_drop:
            out.append(GoalAdvice(
                NO_FAILURE_IN_DATA,
                f"케이스 {_names(no_drop)} 데이터에 파손(하중이 뚝 떨어지는 곳)이 없어 '파손까지'로는 점수를 내지 못합니다 — '맞출 목표'를 "
                "'기울기만'으로 바꾸세요", SLOPE.key, ("하중이 뚝 떨어지는 곳까지 잰 데이터를 3. 시험 케이스·데이터에서 등록하기",)))
    if material_names is not None and not {*material_names, *searched} & set(YIELD_NAMES):
        bent = [cid for cid, c in curves.items() if _bends(c)]
        if bent:
            out.append(GoalAdvice(
                CURVE_BENDS,
                f"케이스 {_names(bent)}의 시험 하중이 파손 전에 눕는데 재료에 항복 응력이 없어 해석은 곧게 오릅니다 — 기울기는 "
                "시작 부분에 맞지만 곡선은 맞지 않습니다", None,
                ("2. 모델 > 시편 설계에서 눕는 재료의 모델을 탄소성으로 바꾸고 항복 응력(sigma_y)을 넣거나 찾기",)))
    return tuple(out)


def _bends(curve: CurveSeries) -> bool:
    ratio = bend_ratio(curve, first_failure(curve).x)
    return ratio is not None and ratio < BEND_LIMIT


__all__ = ["GoalAdvice", "advise_before", "used_material_names", "FAILURE_NOT_SEARCHED", "CURVE_BENDS",
           "NO_FAILURE_IN_DATA", "BEND_LIMIT", "YIELD_NAMES", "FAILURE_NAMES", "SLOPE_HINT"]
