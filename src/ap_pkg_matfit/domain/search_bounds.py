"""탐색 범위: 재료 계수 초기값(baseline)에서 자동으로 정하고, 사용자가 고친 범위는 그대로 쓴다.

규칙(계약 stage14-search-bounds)
- 사용자 지정(`manual`)이 있으면 그 범위(출처 "manual").
- 초기값이 없으면 재료 모델 하드 범위(출처 "model").
- `ratio` 계수(E·σ·K·n·ε0·m·p 등): 초기값 × [1/AUTO_RATIO, AUTO_RATIO] = ×0.5~×2, log 눈금(출처 "auto").
  초기값 ≤ 0(예: Etan 0)은 비율을 쓸 수 없어 모델 범위로 둔다.
- `fraction` 계수(0~1 몫, 예: Swift 몫 α): 초기값 ± FRACTION_HALF_WIDTH, 선형 눈금(출처 "auto").
- 자동 범위는 유효 한계로 자른다. 유효 한계 = 모델 하드 범위(물리 한계, 예: ν ≤ 0.49) ∩ 사용자 절대 한계(stage17).
- 절대 한계(`limit`, 한쪽만 줄 수 있음)는 최적화기가 상자를 옮기거나 넓혀도 절대 넘지 않는 선이다(SearchSpace.hard_*).
  초기값이 없고 절대 한계가 있으면 범위 = 유효 한계(출처 "limit").
- 기본 절대 한계(`default_limit`, 단계 22 K1): 재료 분류가 있으면 카탈로그 물리 한계. 쪽(하한·상한)마다 사용자 한계가
  있으면 그것, 없으면 기본 한계(`KeyBounds.limit_origin` = 쪽마다 "" | "user" | "catalog").
  쪽별 병합이 뒤집히면(사용자 상한 ≤ 카탈로그 하한, 사용자 하한 ≥ 카탈로그 상한) 병합 규칙은 그대로 두고 오류 문구가
  원인을 말한다(`limit_conflict`). 그때 자동 범위·유효 한계는 사용자 한계만으로 자른다(사용자 한계를 넘지 않음).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .materials import ParameterSpec

AUTO_RATIO = 2.0
FRACTION_HALF_WIDTH = 0.3
LEGACY_LOG_RATIO = 10.0       # 예전 규칙: lower > 0이고 upper/lower ≥ 10이면 log 눈금

SOURCE_KO = {"auto": "자동", "manual": "사용자 지정", "model": "모델 범위", "limit": "절대 한계", "continued": "추가 탐색",
             "reference": "참고값표 추정"}      # reference = 속도 항 키의 시작값·범위를 참고값표 추정 항목에서(계약 stage29 §17)

Limit = tuple[float | None, float | None]     # 사용자 절대 (하한, 상한), None = 그쪽 한계 없음(모델 한계)
NO_LIMIT: Limit = (None, None)


@dataclass(frozen=True, slots=True)
class KeyBounds:
    lower: float
    upper: float
    initial: float | None
    source: str                 # auto | manual | model | limit
    log: bool
    # 유효 한계 = 모델 하드 범위 ∩ 사용자 절대 한계(stage17). 최적화기 SearchSpace.hard_*. key_bounds가 채운다.
    hard_lower: float = -math.inf
    hard_upper: float = math.inf
    limit: Limit = NO_LIMIT     # 절대 한계(쪽마다 사용자 한계, 없으면 기본 한계)
    limit_origin: tuple[str, str] = ("", "")   # 쪽마다 "" | "user" | "catalog"(단계 22 K1)

    @property
    def limited(self) -> bool:
        """사용자 절대 한계가 있다(한쪽이라도)."""
        return self.limit != NO_LIMIT


def norm_limit(limit: "Limit | None") -> Limit:
    if limit is None:
        return NO_LIMIT
    lo, hi = limit
    return (None if lo is None else float(lo), None if hi is None else float(hi))


def model_lower(spec: ParameterSpec, limit: "Limit | None" = None, initial: float | None = None) -> float:
    """모델 하드 하한. 연질 하한(`spec.soft_lower`)이 있는 파라미터(E·인장 응력)는 초기값이 `lower`보다 작거나, 절대 한계가
    통째로 `lower` 아래이거나, 초기값이 없고 절대 하한이 `lower` 아래일 때 연질 하한을 쓴다(점접착제·테이프). 그 밖의 재료는
    예전과 같은 `lower`(계획 해시 불변)."""
    if spec.soft_lower is None:
        return float(spec.lower)
    lo, hi = norm_limit(limit)
    has_x0 = initial is not None and math.isfinite(initial)
    soft = (has_x0 and float(initial) < spec.lower) or (hi is not None and hi <= spec.lower) \
        or (not has_x0 and lo is not None and lo < spec.lower)
    return float(spec.soft_lower if soft else spec.lower)


def effective_limits(spec: ParameterSpec, limit: "Limit | None" = None,
                     initial: float | None = None) -> tuple[float, float]:
    """유효 한계 (하한, 상한) = 모델 하드 범위 ∩ 절대 한계. 겹치지 않거나 뒤집히면 모델 범위(오류는 check_bounds).
    모델 하한은 `model_lower`(연질 재료면 연질 하한)."""
    lo_l, hi_l = norm_limit(limit)
    m_lo = model_lower(spec, limit, initial)
    lo = m_lo if lo_l is None or not math.isfinite(lo_l) else max(m_lo, lo_l)
    hi = float(spec.upper) if hi_l is None or not math.isfinite(hi_l) else min(float(spec.upper), hi_l)
    if not lo < hi:
        return m_lo, float(spec.upper)
    return lo, hi


def limit_side(spec: ParameterSpec, b: KeyBounds) -> str:
    """사용자 절대 한계가 모델 한계를 실제로 좁힌 쪽: "" | "lower" | "upper" | "both"(SearchSpace.limited)."""
    lo = b.limited and b.limit[0] is not None and b.hard_lower > model_lower(spec, b.limit, b.initial)
    hi = b.limited and b.limit[1] is not None and b.hard_upper < spec.upper
    return "both" if lo and hi else "lower" if lo else "upper" if hi else ""


def limit_text(limit: Limit) -> str:
    lo, hi = limit
    return f"{'-' if lo is None else f'{lo:g}'} ~ {'-' if hi is None else f'{hi:g}'}"


def legacy_log(lower: float, upper: float) -> bool:
    return lower > 0 and upper >= LEGACY_LOG_RATIO * lower


def auto_rule_text(spec: ParameterSpec) -> str:
    return f"±{FRACTION_HALF_WIDTH:g}" if spec.bound_rule == "fraction" else f"×{1 / AUTO_RATIO:g}~×{AUTO_RATIO:g}"


def merge_limit(limit: "Limit | None", default_limit: "Limit | None" = None,
                default_origin: str = "catalog") -> tuple[Limit, tuple[str, str]]:
    """쪽마다 사용자 한계가 있으면 그것, 없으면 기본 한계 → (절대 한계, 쪽마다 출처)."""
    user, dflt = norm_limit(limit), norm_limit(default_limit)
    out: list[float | None] = []
    origin: list[str] = []
    for u, d in zip(user, dflt):
        out.append(u if u is not None else d)
        origin.append("user" if u is not None else default_origin if d is not None else "")
    return (out[0], out[1]), (origin[0], origin[1])


LIMIT_CONFLICT_GUIDE = ("반대쪽 한계도 직접 넣거나, 내 참고값표의 한계를 근거와 함께 바꾸세요. "
                        "참고값표 범위 밖 값은 확정값·승인에서 물리적으로 불가능한 값으로 막힙니다")


def limit_conflict(limit: "Limit | None", origin: tuple[str, str], src: str = "") -> str:
    """쪽별 병합(`merge_limit`, 사용자 쪽이 이김)으로 절대 한계가 뒤집힌(하한 ≥ 상한) 까닭(키 없는 문구). 한쪽이
    사용자 한계이고 다른 쪽이 기본(카탈로그) 한계일 때만, 아니면 "". `src` = 기본 한계 출처 id(괄호로 붙임)."""
    lo, hi = norm_limit(limit)
    if lo is None or hi is None or lo < hi or origin[0] == origin[1] or "user" not in origin or "" in origin:
        return ""
    if any(not math.isfinite(v) for v in (lo, hi)):
        return ""
    other = "참고값표" if "catalog" in origin else "기본"
    s = f"({src})" if src else ""
    if origin[1] == "user":
        cmp = "보다 낮음" if hi < lo else "보다 높지 않음"
        head = f"사용자 상한 {hi:g}이 {other} 하한 {lo:g}{s}{cmp}"
    else:
        cmp = "보다 높음" if lo > hi else "보다 낮지 않음"
        head = f"사용자 하한 {lo:g}이 {other} 상한 {hi:g}{s}{cmp}"
    return f"{head} → {LIMIT_CONFLICT_GUIDE}"


def key_bounds(spec: ParameterSpec, initial: float | None,
               manual: tuple[float, float] | None = None, limit: "Limit | None" = None,
               default_limit: "Limit | None" = None) -> KeyBounds:
    """한 계수의 탐색 범위. `limit`: 사용자 절대 한계(유효 한계로 자르고 최적화기 hard 경계가 된다).
    `default_limit`: 사용자 한계가 없는 쪽에 쓰는 기본 절대 한계(카탈로그 물리 한계)."""
    lim, origin = merge_limit(limit, default_limit)
    # 쪽별 병합이 뒤집히면 자동 범위·유효 한계는 사용자 한계만으로 자른다(오류는 check_limit이 원인 문구로)
    hlo, hhi = effective_limits(spec, norm_limit(limit) if limit_conflict(lim, origin) else lim, initial)
    extra = {"hard_lower": hlo, "hard_upper": hhi, "limit": lim, "limit_origin": origin}
    if manual is not None:
        lo, hi = float(manual[0]), float(manual[1])
        return KeyBounds(lo, hi, initial, "manual", legacy_log(lo, hi), **extra)
    model = KeyBounds(hlo, hhi, initial, "limit" if lim != NO_LIMIT else "model", legacy_log(hlo, hhi), **extra)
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
    return KeyBounds(lo, hi, x0, "auto", log and lo > 0, **extra)


def check_limit(key: str, spec: ParameterSpec, limit: "Limit | None", origin: tuple[str, str] = ("", ""),
                src: str = "") -> list[str]:
    """절대 한계 오류(빈 목록 = 정상): 유한, 하한 < 상한(사용자·카탈로그 쪽별 병합이 뒤집혔으면 그 원인 문구 —
    `limit_conflict`, `src` = 카탈로그 한계 출처 id), 모델 한계와 겹침."""
    lo, hi = norm_limit(limit)
    if lo is None and hi is None:
        return []
    if any(v is not None and not math.isfinite(v) for v in (lo, hi)):
        return [f"{key}: 절대 한계는 유한한 수여야 합니다 [{limit_text((lo, hi))}]"]
    conflict = limit_conflict((lo, hi), origin, src)
    if conflict:
        return [f"{key}: {conflict}"]
    if lo is not None and hi is not None and not lo < hi:
        return [f"{key}: 절대 한계는 하한 < 상한이어야 합니다 [{limit_text((lo, hi))}]"]
    if (lo is not None and lo >= spec.upper) or (hi is not None and hi <= spec.floor):
        return [f"{key}: 절대 한계 [{limit_text((lo, hi))}]가 재료 모델 한계 [{spec.floor:g}, {spec.upper:g}]와 "
                "겹치지 않습니다"]
    return []


def check_bounds(key: str, spec: ParameterSpec, b: KeyBounds, src: str = "") -> list[str]:
    """범위 오류(빈 목록 = 정상): 절대 한계 형식, 하한 < 상한, 모델 하드 범위·절대 한계 안, 초기값이 한계·범위 안.
    `src` = 카탈로그 한계 출처 id(쪽별 병합이 뒤집혔을 때 원인 문구에 붙임)."""
    out = check_limit(key, spec, b.limit, b.limit_origin, src)
    if not (math.isfinite(b.lower) and math.isfinite(b.upper) and b.lower < b.upper):
        out.append(f"{key}: 탐색 범위는 하한 < 상한이어야 합니다 [{b.lower:g}, {b.upper:g}]")
        return out
    m_lo = model_lower(spec, b.limit, b.initial)
    if b.lower < m_lo or b.upper > spec.upper:
        out.append(f"{key}: 탐색 범위 [{b.lower:g}, {b.upper:g}]가 재료 모델 한계 [{m_lo:g}, {spec.upper:g}]를 "
                   "벗어납니다")
    elif b.limited and not out and (b.lower < b.hard_lower or b.upper > b.hard_upper):
        out.append(f"{key}: 탐색 범위 [{b.lower:g}, {b.upper:g}]가 절대 한계 [{limit_text(b.limit)}]를 벗어납니다")
    if b.initial is not None and b.limited and not out and not b.hard_lower <= b.initial <= b.hard_upper:
        out.append(f"{key}: 초기값 {b.initial:g}이 절대 한계 [{limit_text(b.limit)}] 밖입니다")
    elif b.initial is not None and not b.lower <= b.initial <= b.upper:
        out.append(f"{key}: 초기값 {b.initial:g}이 탐색 범위 [{b.lower:g}, {b.upper:g}] 밖입니다")
    return out
