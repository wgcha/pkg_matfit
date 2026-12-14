"""피팅 키 체크 창의 시험별 기본 체크 제안과 식별 경고(규칙만, Qt 없음).

후보 목록은 시험과 무관하게 PKG 재료 × 재료 모델 파라미터 전체(`ProjectService.fit_key_options`).
여기서는 그중 '이 시험으로 정할 수 있는 것'을 기본 체크로 제안하고, 식별이 어려운 조합에 한 줄 경고를 단다.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

_HARDENING = ("sigma_y", "etan", "swift_k", "swift_e0", "swift_n", "hs_sat", "hs_m", "hs_p", "hs_weight")
_CURVE_FORM = ("swift_k", "swift_e0", "swift_n", "hs_sat", "hs_m", "hs_p", "hs_weight")
_RATE_FAIL = ("dynamic_e", "tens_stress", "tens_strain", "comp_pressure", "comp_strain")

# 시험 → (항상 제안, 기준값이 있으면 제안)
_SUGGEST = {
    "bending": (("static_e",), ("sigma_y", "etan")),
    "impact": (("dynamic_e",), ("tens_stress", "tens_strain", "comp_pressure", "comp_strain")),
}


def _kind(test: str) -> str:
    return "impact" if test.startswith("impact") else "bending"


def _name(key: str) -> str:
    return key.partition(".")[2]


def suggest_keys(test: str, options: Iterable[Any]) -> tuple[str, ...]:
    """이 시험·이 단계에서 기본으로 체크할 키(탐색 가능한 후보 중)."""
    always, if_base = _SUGGEST[_kind(test)]
    out = [o.key for o in options
           if o.enabled and (_name(o.key) in always or (_name(o.key) in if_base and o.has_baseline))]
    return tuple(out)


def identifiability_warning(test: str, key: str) -> str:
    """식별이 어려운 시험·키 조합이면 한 줄 사유, 아니면 빈 문자열."""
    n = _name(key)
    if _kind(test) == "bending":
        if n in _RATE_FAIL:
            return "정적 굽힘으로는 변형률 속도·파손 변수를 정할 수 없음"
        if n in _HARDENING:
            return "굽힘 하중이 항복을 넘어야 정해짐(탄성 범위 시험이면 식별 안 됨)"
    else:
        if n in _CURVE_FORM:
            return "충격 곡선만으로는 경화 곡선 계수 식별이 약함(정적 시험에서 먼저 맞추길 권장)"
        if n == "static_e":
            return "정적 탄성계수는 정적 시험에서 정하는 것이 안정적"
    return ""


def warnings_for(test: str, keys: Sequence[str]) -> dict[str, str]:
    return {k: w for k in keys if (w := identifiability_warning(test, k))}


__all__ = ["suggest_keys", "identifiability_warning", "warnings_for"]
