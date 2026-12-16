"""오류 코드·Issue·MatfitError."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal


class ErrorCode(StrEnum):
    INVALID_INPUT = "INVALID_INPUT"
    NOT_FOUND = "NOT_FOUND"
    REGISTRY_CONFLICT = "REGISTRY_CONFLICT"
    INVALID_STATE = "INVALID_STATE"
    MESH_INVALID = "MESH_INVALID"
    KEY_OVERLAP = "KEY_OVERLAP"
    LOCK_MISMATCH = "LOCK_MISMATCH"
    HASH_MISMATCH = "HASH_MISMATCH"
    CARD_INVALID = "CARD_INVALID"
    LICENSE_UNAVAILABLE = "LICENSE_UNAVAILABLE"
    SOLVER_TIMEOUT = "SOLVER_TIMEOUT"
    NUMERICAL_FAILURE = "NUMERICAL_FAILURE"
    OUTPUT_MISSING = "OUTPUT_MISSING"
    GATE_FAILED = "GATE_FAILED"
    APPROVAL_DENIED = "APPROVAL_DENIED"
    STALE_WORKER = "STALE_WORKER"
    OFFLINE_CACHE_MISS = "OFFLINE_CACHE_MISS"
    CANCELLED = "CANCELLED"
    INTERNAL = "INTERNAL"
    MIGRATION_REQUIRED = "MIGRATION_REQUIRED"     # v1 프로젝트: v2 복사본으로 변환해야 연다(단계 18 D3)
    # 단계 20 에이전트 도구: 동시 편집 충돌(A2), 모드·등급 정책 거부, 사람 승인 필요(A2)
    CONFLICT = "CONFLICT"
    POLICY_DENIED = "POLICY_DENIED"
    NEEDS_APPROVAL = "NEEDS_APPROVAL"


_RETRYABLE = frozenset({ErrorCode.LICENSE_UNAVAILABLE, ErrorCode.SOLVER_TIMEOUT})


@dataclass(frozen=True, slots=True)
class Issue:
    code: ErrorCode
    path: str
    message: str
    severity: Literal["error", "warning"] = "error"


class MatfitError(Exception):
    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        retryable: bool | None = None,
        detail: tuple[tuple[str, str], ...] = (),
        issues: tuple[Issue, ...] = (),
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = (code in _RETRYABLE) if retryable is None else retryable
        self.detail = tuple(detail)
        self.issues = tuple(issues)

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"
