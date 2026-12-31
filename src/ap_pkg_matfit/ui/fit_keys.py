"""피팅 키 체크 창의 시험별 기본 체크 제안과 식별 경고(규칙만, Qt 없음).

후보 목록은 시험과 무관하게 PKG 재료 × 재료 모델 파라미터 전체(`ProjectService.fit_key_options`)이고, 그 시험의 곡선에
나타나지 않는 값(`TestKind.unseen_keys`)만 고를 수 없게 막는다(`seen_options`).
여기서는 그중 '이 시험으로 정할 수 있는 것'을 기본 체크로 제안하고(시험 종류 설명서 `TestKind.fit_keys`),
식별이 어려운 조합에 한 줄 경고를 단다(준정적/충격 구분 `TestKind.rate`, 압축은 계열 `TestKind.family`로 글만 다르다).
주의는 세 단계다(`key_caution`): 기본 추천에서 빼고 ⚠(값을 믿기 어려운 데이터가 흔한 키), ⚠만, 말풍선만(정해지지만 조건이 있는 키).
테이프 시험은 단계에 있는 시편 종류로 제안을 고르고,
경고는 여기 규칙이 아니라 곡선 계산(`application/tape_fit.py`·`dupont_fit.py`)이 정한다.
"""
from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal

from ap_pkg_matfit.application.tape_fit import missing_coupon
from ap_pkg_matfit.domain.ball_layer import ETA
from ap_pkg_matfit.domain.material_modes import STRENGTH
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


def suggest_keys(test: str, options: Iterable[Any], coupons: Collection[str] | None = None,
                 steady: Collection[str] = ()) -> tuple[str, ...]:
    """이 시험·이 단계에서 기본으로 체크할 키(탐색 가능한 후보 중). coupons = 단계 케이스의 테이프 시편 종류("dcb"|"enf"|"frame"):
    그 변수를 정할 시편이 없는 키는 뺀다(None = 거르지 않음). 앞 단계 확정값 없이 푸는 충격 단계는 탄성계수가 하나(static_e)라 그것을
    찾는다. steady = 탄성계수가 속도에 따라 변하지 않는 재료: 충격 시험의 탄성계수에서 뺀다(다 빠지면 빼지 않는다)."""
    options = [o for o in options if o.enabled]
    always, if_base = TEST_KINDS.resolve(test).fit_keys
    impact = "dynamic_e" in always
    if impact and not any(_name(o.key) == "dynamic_e" for o in options):
        always = tuple("static_e" if n == "dynamic_e" else n for n in always)
    out = tuple(o.key for o in options
                if (_name(o.key) in always or (_name(o.key) in if_base and o.has_baseline))
                and not (coupons is not None and missing_coupon(o.key, coupons)))
    if not impact:
        return out
    return tuple(k for k in out if not (_name(k) in ("static_e", "dynamic_e") and k.partition(".")[0] in steady)) or out


@dataclass(frozen=True)
class KeyCaution:
    """시험·키 조합의 주의. level: "off" = ⚠ + 기본 추천에서 뺌(체크는 직접 켤 수 있다), "warn" = ⚠, "note" = 말풍선에만."""
    text: str
    level: Literal["off", "warn", "note"] = "warn"


def key_caution(test: str, key: str) -> KeyCaution | None:
    """식별이 어렵거나 조건이 있는 시험·키 조합이면 그 주의, 아니면 None."""
    n, kind = _name(key), TEST_KINDS.resolve(test)
    if kind.family == "tape":
        return None
    if kind.family == "compression":            # 압축: 장비 휨·마찰이 값을 바꾼다(계약 stage29 §9.3·§16.10)
        if kind.rate == "static":
            if n == "static_e":                 # 흔한 크로스헤드 데이터로는 믿기 어려워 기본으로 고르지 않는다
                return KeyCaution("크로스헤드 변위면 장비가 휜 양이 섞여 탄성계수가 작게 나옵니다(신율계 데이터 권장)", "off")
            if n in _RATE_FAIL:
                return KeyCaution("정적 압축으로는 변형률 속도·파손 변수를 정할 수 없음")
            if n in _CURVE_FORM:
                return KeyCaution("경화 곡선 모양 계수는 압축 변형이 충분히 커야 정해지고, 마찰이 크면 경화가 크게 보임")
            if n in _HARDENING:                 # σy·Etan: 압축 시험이 정하려는 값 — 조건만 말풍선으로
                return KeyCaution("압축 하중이 항복을 넘어야 정해지고, 마찰이 크면 경화가 크게 보임", "note")
            return None
        if n == "dynamic_e":
            return KeyCaution("충격 압축의 처음 기울기는 하중계 떨림이 섞여 탄성계수를 정하기 어렵습니다")
    if n == ETA:                                # 볼층 등가
        return (KeyCaution("볼층의 두께 방향 강성은 굽힘 곡선에 거의 나타나지 않습니다", "off") if kind.rate == "static" else
                KeyCaution("볼층이 하중을 두께 방향으로 받는 시험이어야 정해집니다", "note"))
    if kind.rate == "static":
        if n == STRENGTH:                       # 취성 재료(탄성+파단)에서만 고를 수 있다
            return KeyCaution("깨질 때까지 잰 데이터가 있어야 정해지고, 해석은 요소 가운데의 응력으로 깨짐을 판단해 요소 크기가 달라지면 "
                              "값도 달라짐(결과를 쓸 해석과 요소 크기를 맞추세요)")
        if n in _RATE_FAIL:
            return KeyCaution("정적 굽힘으로는 변형률 속도·파손 변수를 정할 수 없음")
        if n in _HARDENING:
            return KeyCaution("굽힘 하중이 항복을 넘어야 정해짐(탄성 범위 시험이면 데이터로 정할 수 없음)")
    else:
        if n in _CURVE_FORM:
            return KeyCaution("충격 곡선만으로는 경화 곡선 계수를 정하기 어려움(정적 시험에서 먼저 맞추길 권장)")
        if n == "static_e":
            return KeyCaution("정적 탄성계수는 정적 시험에서 정하는 것이 안정적")
    return None


def identifiability_warning(test: str, key: str) -> str:
    """⚠를 붙일 시험·키 조합이면 한 줄 사유, 아니면 빈 문자열(말풍선만의 주의는 `identifiability_note`)."""
    c = key_caution(test, key)
    return c.text if c is not None and c.level != "note" else ""


def identifiability_note(test: str, key: str) -> str:
    """⚠ 없이 말풍선에만 적을 주의(정해지지만 조건이 있는 키), 없으면 빈 문자열."""
    c = key_caution(test, key)
    return c.text if c is not None and c.level == "note" else ""


def recommended_keys(test: str, options: Iterable[Any], coupons: Collection[str] | None = None,
                     steady: Collection[str] = ()) -> tuple[str, ...]:
    """체크 창의 기본 체크·[변수 추천] 후보·계획 초안의 변수: `suggest_keys`에서 기본 추천을 뺄 키(주의 "off")를 뺀 것."""
    return tuple(k for k in suggest_keys(test, options, coupons, steady)
                 if (c := key_caution(test, k)) is None or c.level != "off")


def warnings_for(test: str, keys: Sequence[str]) -> dict[str, str]:
    return {k: w for k in keys if (w := identifiability_warning(test, k))}


__all__ = ["KeyCaution", "seen_options", "suggest_keys", "recommended_keys", "key_caution", "identifiability_warning",
           "identifiability_note", "warnings_for"]
