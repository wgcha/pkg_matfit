"""볼층 등가 재료(방향별): 솔더 볼이 띄엄띄엄 놓인 층을 육면체 층 하나로 바꾼 값(계약 docs/contracts/ball-layer.md). 순수 계산.

재료 표에는 솔더 본래 값(ρ·E)과 채움 비율 f를 적고, 해석에는 방향마다 다른 등가 강성을 넣는다. 볼끼리는 이어지지 않아 두께 방향으로만
단단하고 옆 방향 강성은 거의 없다. 등방으로 낮춘 E를 넣으면 옆 방향까지 단단해져 굽힘 강성이 실제보다 커진다.
빈 곳은 공기로 본다(언더필이 채운 층에는 쓰지 않는다)."""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

BALL_LAYER = "ball_layer"          # 재료 모드 이름
FILL, ETA = "ball_fill", "ball_eta"
BALL_ONLY = (FILL, ETA)            # 이 모드에만 쓰는 파라미터
BALL_PARAMS = ("rho", "nu", "static_e", *BALL_ONLY)
ETA_DEFAULT = 0.9
# 볼 하나를 3차원으로 푼 단위 셀 계산에서 정한 비율(계약 §2). 볼 치수를 바꿔도 거의 같았다
SHEAR_RATIO = 0.23                 # 두께를 가로지르는 전단 G ÷ 두께 방향 E
PLANE_RATIO = 0.04                 # 옆 방향 E ÷ (f · 솔더 E): 층이 굽힘 강성에 더하는 몫을 맞춘 값
# 등가로 낮춘 E를 솔더 본래 값 자리에 적으면 채움 비율이 두 번 걸린다. 솔더 합금의 E는 이보다 크다
MIN_SOLDER_E = 2.0e4


@dataclass(frozen=True, slots=True)
class BallEffective:
    """등가 층의 값(MPa, t/mm³)."""
    rho: float
    e_thick: float                 # 두께 방향 E
    e_plane: float                 # 옆 방향 E(두 방향 같음)
    g_thick: float                 # 두께를 가로지르는 전단(두 면 같음)
    g_plane: float                 # 층 면 안 전단


def fill_ratio(diameter: float, pitch: float, height: float) -> float:
    """정사각 배열 볼의 채움 비율 f = (π/6)·D³ ÷ (P²·H). D = 붙이기 전 볼 지름(눌려도 부피는 같다)."""
    for name, v in (("볼 지름", diameter), ("볼 간격", pitch), ("층 두께", height)):
        if not (math.isfinite(v) and v > 0):
            raise ValueError(f"{name}은 0보다 커야 합니다")
    f = math.pi / 6.0 * diameter**3 / (pitch**2 * height)
    if f >= 1.0:
        raise ValueError("볼 부피가 층 부피보다 큽니다. 볼 지름·간격·층 두께를 확인하세요")
    return f


def effective(rho: float, e: float, fill: float, eta: float = ETA_DEFAULT) -> BallEffective:
    ez = eta * fill * e
    ex = PLANE_RATIO * fill * e
    return BallEffective(fill * rho, ez, ex, SHEAR_RATIO * ez, ex / 2.0)


def plane_modulus(values: Mapping[str, float]) -> float | None:
    """굽힘 단면 계산에 쓰는 옆 방향 E. `values` = 재료 하나의 {이름: 값}. 값이 모자라면 None."""
    if "static_e" not in values or FILL not in values:
        return None
    return effective(1.0, float(values["static_e"]), float(values[FILL])).e_plane


__all__ = ["BALL_LAYER", "BALL_ONLY", "BALL_PARAMS", "ETA", "ETA_DEFAULT", "FILL", "MIN_SOLDER_E", "PLANE_RATIO",
           "SHEAR_RATIO", "BallEffective", "effective", "fill_ratio", "plane_modulus"]
