"""에이전트 도구가 사람에게 보여 주는 공통 문장(코드·키는 바꾸지 않는다, 단계 23 §4)."""
from __future__ import annotations

from ap_pkg_matfit.domain.labels import internal_error  # noqa: F401  (기존 import 호환)


# 연결 모드·도구 등급의 화면 표현(코드 값은 그대로 두고 문장에서만 쓴다)
MODE_KO = {"read_only": "읽기만", "assist": "초안까지", "operate": "실행까지"}
TIER_KO = {"R0": "읽기", "R1": "초안 쓰기", "R2": "확정·실행", "R3": "사람 전용"}


def mode_ko(mode: object) -> str:
    return MODE_KO.get(str(mode), str(mode))


def tier_ko(tier: object) -> str:
    return TIER_KO.get(str(tier), str(tier))
