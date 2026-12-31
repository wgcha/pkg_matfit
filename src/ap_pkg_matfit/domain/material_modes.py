"""층 재료 모델(모드)이 쓰는 파라미터와 취성 모델(계약 docs/contracts/stage39-brittle-material.md). 순수 규칙.

취성 모델 `brittle` = 소성 없이 선형 탄성으로 오르다가 최대 주응력이 인장 파단응력(`tens_stress`)에 닿으면 요소를 지운다
(`*MAT_ELASTIC` + `*MAT_ADD_EROSION` SIGP1). 압축 파단압력(`comp_pressure`, MXPRES)은 있을 때만 쓴다. 항복·경화·속도 항과 파단변형률은
재료 표에 남아 있어도 쓰지 않는다: 파손을 정하는 값이 강도 하나여야 한다.
재료 표·재료 추천·피팅 변수 후보·계획 검사·재료 모델이 같은 함수를 쓴다."""
from __future__ import annotations

from collections.abc import Iterable

from .ball_layer import BALL_LAYER, ETA, FILL
from .cohesive import COHESIVE, uses_param

BRITTLE = "brittle"
STRENGTH = "tens_stress"                                                          # 취성 모델의 필수 값(강도)
ELASTIC_PARAMS = ("rho", "nu", "static_e", "dynamic_e")
BRITTLE_PARAMS = (*ELASTIC_PARAMS, STRENGTH, "comp_pressure")
FAILURE_PARAMS = ("tens_stress", "tens_strain", "comp_pressure", "comp_strain")   # 파손(침식) 값
MODE_KO = {"auto": "자동", "elastic": "탄성", BRITTLE: "탄성+파단(취성)", "plastic": "탄소성",
           "plastic_erosion": "탄소성+파단(요소 삭제)", BALL_LAYER: "볼층 등가(방향별)", COHESIVE: "점착 요소"}      # 사용자 글의 재료 모델 이름
BRITTLE_UNUSED = f"{MODE_KO[BRITTLE]} 재료는 이 값을 쓰지 않음(인장 파단응력에 닿으면 깨지는 모델)"
BRITTLE_NEEDS = f"재료 모델 '{MODE_KO[BRITTLE]}'에는 인장 파단응력({STRENGTH})이 필요하다"
BALL_NEEDS = f"재료 모델 '{MODE_KO[BALL_LAYER]}'에는 채움 비율({FILL})이 필요하다"
BALL_FIXED_E = f"{MODE_KO[BALL_LAYER]} 재료의 E는 솔더 본래 값이라 찾지 않음(두께 방향 강성은 {ETA}로 찾음)"


def mode_uses(mode: str, name: str) -> bool:
    """이 재료 모드가 카드에 쓰는 파라미터인가: 탄성 = ρ·ν·E·동적 E, 취성 = 그것과 인장 파단응력·압축 파단압력, 탄소성 = 파손 값을 뺀 것,
    점착 요소 = `coh_*`와 기본 물성, 볼층 등가 = ρ·ν·E와 `ball_*`, 나머지(자동·탄소성+파단) = `coh_*`·`ball_*`를 뺀 모두."""
    if mode == "elastic":
        return name in ELASTIC_PARAMS
    if mode == BRITTLE:
        return name in BRITTLE_PARAMS
    if mode == "plastic" and name in FAILURE_PARAMS:
        return False
    return uses_param(mode, name)


def unsearchable(mode: str, name: str) -> str:
    """그 모드가 쓰지만 찾을 수는 없는 값이면 이유, 아니면 "". 볼층 등가의 E는 채움 비율·두께 방향 효율과 곱으로만 들어간다."""
    return BALL_FIXED_E if mode == BALL_LAYER and name == "static_e" else ""


def failure_keys(keys: Iterable[str]) -> tuple[str, ...]:
    """찾는 변수(`<재료>.<이름>`) 가운데 파손 값."""
    return tuple(k for k in keys if k.partition(".")[2] in FAILURE_PARAMS)


def is_static_strength(mode: str, name: str, test_family: str = "") -> bool:
    """확정값을 받지 않는 단계에서도 찾을 수 있는 파손 값인가: 취성 재료의 강도. 파손 값은 원래 앞 단계의 확정값을 받는 충격 단계에서
    찾지만, 취성 재료의 강도는 속도 항이 없어 3점굽힘의 파손 하중이 바로 정한다. 압축은 인장으로 깨지지 않아 정할 수 없다."""
    return mode == BRITTLE and name == STRENGTH and test_family != "compression"


__all__ = ["BRITTLE", "STRENGTH", "ELASTIC_PARAMS", "BRITTLE_PARAMS", "FAILURE_PARAMS", "MODE_KO", "BRITTLE_UNUSED",
           "BRITTLE_NEEDS", "BALL_NEEDS", "BALL_FIXED_E", "mode_uses", "unsearchable", "failure_keys", "is_static_strength"]
