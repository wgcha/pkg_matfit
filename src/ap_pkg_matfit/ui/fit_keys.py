"""피팅 키 체크 창의 시험별 기본 체크 제안과 식별 경고(규칙만, Qt 없음).

후보 목록은 시험과 무관하게 PKG 재료 × 재료 모델 파라미터 전체(`ProjectService.fit_key_options`)이고, 그 시험의 곡선에
나타나지 않는 값(`TestKind.unseen_keys`)만 고를 수 없게 막는다(`seen_options`).
여기서는 그중 '이 시험으로 정할 수 있는 것'을 기본 체크로 제안하고(시험 종류 설명서 `TestKind.fit_keys`),
식별이 어려운 조합에 한 줄 경고를 단다(준정적/충격 구분 `TestKind.rate`, 압축은 계열 `TestKind.family`로 글만 다르다).
테이프 시험은 단계에 있는 시편 종류로 제안을 고르고,
경고는 여기 규칙이 아니라 곡선 계산(`application/tape_fit.py`·`dupont_fit.py`)이 정한다.
"""
from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import replace
from typing import Any

from ap_pkg_matfit.application.tape_fit import missing_coupon
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS

_HARDENING = ("sigma_y", "etan", "swift_k", "swift_e0", "swift_n", "hs_sat", "hs_m", "hs_p", "hs_weight")
_CURVE_FORM = ("swift_k", "swift_e0", "swift_n", "hs_sat", "hs_m", "hs_p", "hs_weight")
_RATE_FAIL = ("dynamic_e", "tens_stress", "tens_strain", "comp_pressure", "comp_strain")


def _name(key: str) -> str:
    return key.partition(".")[2]


def seen_options(test: str, options: Iterable[Any]) -> tuple[Any, ...]:
    """이 시험의 곡선에 나타나지 않는 변수를 이유와 함께 고를 수 없게 바꾼 후보(그런 변수가 없는 시험은 그대로)."""
    kind = TEST_KINDS.resolve(test)
    why = kind.unseen_reason.partition(" — ")[0]
    return tuple(replace(o, reason=why) if o.enabled and _name(o.key) in kind.unseen_keys else o for o in options)


def suggest_keys(test: str, options: Iterable[Any], coupons: Collection[str] | None = None) -> tuple[str, ...]:
    """이 시험·이 단계에서 기본으로 체크할 키(탐색 가능한 후보 중). coupons = 단계 케이스의 테이프 시편 종류("dcb"|"enf"|"frame"):
    그 변수를 정할 시편이 없는 키는 뺀다(None = 거르지 않음)."""
    always, if_base = TEST_KINDS.resolve(test).fit_keys
    out = [o.key for o in options
           if o.enabled and (_name(o.key) in always or (_name(o.key) in if_base and o.has_baseline))
           and not (coupons is not None and missing_coupon(o.key, coupons))]
    return tuple(out)


def identifiability_warning(test: str, key: str) -> str:
    """식별이 어려운 시험·키 조합이면 한 줄 사유, 아니면 빈 문자열."""
    n, kind = _name(key), TEST_KINDS.resolve(test)
    if kind.family == "tape":
        return ""
    if kind.family == "compression":            # 압축: 장비 휨·마찰이 값을 바꾼다(계약 stage29 §9.3·§16.10)
        if kind.rate == "static":
            if n == "static_e":
                return "크로스헤드 변위면 장비가 휜 양이 섞여 탄성계수가 작게 나옵니다(신율계 데이터 권장)"
            if n in _RATE_FAIL:
                return "정적 압축으로는 변형률 속도·파손 변수를 정할 수 없음"
            if n in _HARDENING:
                return "압축 하중이 항복을 넘어야 정해지고, 마찰이 크면 경화가 크게 보임"
            return ""
        if n == "dynamic_e":
            return "충격 압축의 처음 기울기는 하중계 떨림이 섞여 탄성계수를 정하기 어렵습니다"
    if kind.rate == "static":
        if n in _RATE_FAIL:
            return "정적 굽힘으로는 변형률 속도·파손 변수를 정할 수 없음"
        if n in _HARDENING:
            return "굽힘 하중이 항복을 넘어야 정해짐(탄성 범위 시험이면 데이터로 정할 수 없음)"
    else:
        if n in _CURVE_FORM:
            return "충격 곡선만으로는 경화 곡선 계수를 정하기 어려움(정적 시험에서 먼저 맞추길 권장)"
        if n == "static_e":
            return "정적 탄성계수는 정적 시험에서 정하는 것이 안정적"
    return ""


def warnings_for(test: str, keys: Sequence[str]) -> dict[str, str]:
    return {k: w for k in keys if (w := identifiability_warning(test, k))}


__all__ = ["seen_options", "suggest_keys", "identifiability_warning", "warnings_for"]
