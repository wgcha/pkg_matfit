"""에이전트 도구가 사람에게 보여 주는 공통 문장(코드·키는 바꾸지 않는다, 단계 23 §4)."""
from __future__ import annotations


def internal_error(detail: str) -> str:
    """사용자가 고칠 수 없는 내부 오류 문구(원문은 괄호에 남긴다)."""
    return f"프로그램 내부 오류입니다({detail}). 프로그램을 다시 시작하고, 계속되면 진행 로그와 함께 알려 주세요."


# 연결 모드·도구 등급의 화면 표현(코드 값은 그대로 두고 문장에서만 쓴다)
MODE_KO = {"read_only": "읽기만", "assist": "초안까지", "operate": "실행까지"}
TIER_KO = {"R0": "읽기", "R1": "초안 쓰기", "R2": "확정·실행", "R3": "사람 전용"}


def mode_ko(mode: object) -> str:
    return MODE_KO.get(str(mode), str(mode))


def tier_ko(tier: object) -> str:
    return TIER_KO.get(str(tier), str(tier))
