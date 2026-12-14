"""탐색 범위: 재료 계수 초기값(baseline)에서 자동으로 정하고, 사용자가 고친 범위는 그대로 쓴다.

규칙(계약 stage14-search-bounds)
- 사용자 지정(`manual`)이 있으면 그 범위(출처 "manual").
- 초기값이 없으면 재료 모델 하드 범위(출처 "model").
- `ratio` 계수(E·σ·K·n·ε0·m·p 등): 초기값 × [1/AUTO_RATIO, AUTO_RATIO] = ×0.5~×2, log 눈금(출처 "auto").
  초기값 ≤ 0(예: Etan 0)은 비율을 쓸 수 없어 모델 범위로 둔다.
- `fraction` 계수(0~1 몫, 예: Swift 몫 α): 초기값 ± FRACTION_HALF_WIDTH, 선형 눈금(출처 "auto").
- 자동 범위는 모델 하드 범위(물리 한계, 예: ν ≤ 0.49)로 자른다.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .materials import ParameterSpec

AUTO_RATIO = 2.0
FRACTION_HALF_WIDTH = 0.3
LEGACY_LOG_RATIO = 10.0       # 예전 규칙: lower > 0이고 upper/lower ≥ 10이면 log 눈금

SOURCE_KO = {"auto": "자동", "manual": "사용자 지정", "model": "모델 범위"}


@dataclass(frozen=True, slots=True)
class KeyBounds:
    lower: float
    upper: float
    initial: float | None
    source: str                 # auto | manual | model
    log: bool


def legacy_log(lower: float, upper: float) -> bool:
    return lower > 0 and upper >= LEGACY_LOG_RATIO * lower


def auto_rule_text(spec: ParameterSpec) -> str:
    return f"±{FRACTION_HALF_WIDTH:g}" if spec.bound_rule == "fraction" else f"×{1 / AUTO_RATIO:g}~×{AUTO_RATIO:g}"


def key_bounds(spec: ParameterSpec, initial: float | None,
               manual: tuple[float, float] | None = None) -> KeyBounds:
    """한 계수의 탐색 범위."""
    if manual is not None:
        lo, hi = float(manual[0]), float(manual[1])
        return KeyBounds(lo, hi, initial, "manual", legacy_log(lo, hi))
    hlo, hhi = float(spec.lower), float(spec.upper)
    model = KeyBounds(hlo, hhi, initial, "model", legacy_log(hlo, hhi))
    if initial is None or not math.isfinite(initial):
        return model
    x0 = float(initial)
    if spec.bound_rule == "fraction":
        lo, hi, log = max(hlo, x0 - FRACTION_HALF_WIDTH), min(hhi, x0 + FRACTION_HALF_WIDTH), False
    else:
        if x0 <= 0:
            return model
        lo, hi, log = max(hlo, x0 / AUTO_RATIO), min(hhi, x0 * AUTO_RATIO), True
    if not lo < hi:
        return model
    return KeyBounds(lo, hi, x0, "auto", log and lo > 0)


def check_bounds(key: str, spec: ParameterSpec, b: KeyBounds) -> list[str]:
    """범위 오류(빈 목록 = 정상): 하한 < 상한, 모델 하드 범위 안, 초기값이 범위 안."""
    out = []
    if not (math.isfinite(b.lower) and math.isfinite(b.upper) and b.lower < b.upper):
        out.append(f"{key}: 탐색 범위는 하한 < 상한이어야 합니다 [{b.lower:g}, {b.upper:g}]")
        return out
    if b.lower < spec.lower or b.upper > spec.upper:
        out.append(f"{key}: 탐색 범위 [{b.lower:g}, {b.upper:g}]가 재료 모델 한계 [{spec.lower:g}, {spec.upper:g}]를 "
                   "벗어납니다")
    if b.initial is not None and not b.lower <= b.initial <= b.upper:
        out.append(f"{key}: 초기값 {b.initial:g}이 탐색 범위 [{b.lower:g}, {b.upper:g}] 밖입니다")
    return out
