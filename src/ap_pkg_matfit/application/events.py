"""실행 상태·이벤트 DTO."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_LICENSE = "waiting_license"
    INTERRUPTED = "interrupted"
    SUCCEEDED = "succeeded"
    COMPLETED_WITH_WARNINGS = "completed_with_warnings"
    GATE_BLOCKED = "gate_blocked"
    FAILED = "failed"
    CANCELLED = "cancelled"
    AWAITING_LOCK = "awaiting_lock"   # manual Lock 확정 대기(비종료)


TERMINAL = frozenset({RunStatus.SUCCEEDED, RunStatus.COMPLETED_WITH_WARNINGS,
                      RunStatus.GATE_BLOCKED, RunStatus.FAILED, RunStatus.CANCELLED})


class MessageCode(StrEnum):
    RUN_QUEUED = "RUN_QUEUED"
    RUN_STARTED = "RUN_STARTED"
    MODEL_WRITTEN = "MODEL_WRITTEN"
    STAGE_STARTED = "STAGE_STARTED"
    BATCH_PROPOSED = "BATCH_PROPOSED"
    JOB_STARTED = "JOB_STARTED"
    JOB_REUSED = "JOB_REUSED"
    JOB_FINISHED = "JOB_FINISHED"
    JOB_FAILED = "JOB_FAILED"
    LICENSE_WAIT = "LICENSE_WAIT"
    CHECKPOINT_COMMITTED = "CHECKPOINT_COMMITTED"
    GATE_DECIDED = "GATE_DECIDED"
    LOCK_WRITTEN = "LOCK_WRITTEN"
    STAGE_FINISHED = "STAGE_FINISHED"
    VALIDATION_FINISHED = "VALIDATION_FINISHED"
    RUN_FINISHED = "RUN_FINISHED"
    RUN_CANCELLED = "RUN_CANCELLED"
    RUN_INTERRUPTED = "RUN_INTERRUPTED"
    REPORT_WRITTEN = "REPORT_WRITTEN"
    APPROVAL_RECORDED = "APPROVAL_RECORDED"
    PUBLISHED = "PUBLISHED"
    LOCK_AWAITING = "LOCK_AWAITING"
    LOCK_CONFIRMED = "LOCK_CONFIRMED"
    LSDYNA_CHECK_STARTED = "LSDYNA_CHECK_STARTED"      # GPU 최적화 확정 카드 LS-DYNA 검증 시작
    LSDYNA_CHECK_FINISHED = "LSDYNA_CHECK_FINISHED"    # 검증 끝: detail = GPU 대비 차이 한 줄(고지 전용)
    SEARCH_SHIFTED = "SEARCH_SHIFTED"                  # 탐색 범위 이동·유지·멈춤·제안 한 줄(adaptive_lhs@3, stage15)
    PLAUSIBILITY_CHECKED = "PLAUSIBILITY_CHECKED"      # Stage 끝 물리 타당성 판정(단계 22 K1): worst=… findings=… lock=…
    METRIC_MISSING = "METRIC_MISSING"                  # 해석은 끝났는데 비교할 값을 계산하지 못함: detail = 이유(테이프 정적)
    REMOTE_WATCH = "REMOTE_WATCH"                      # 원격 HPC 감시 메모(단계 23): 등록 확인·재제출·진척·대기 한 줄


@dataclass(frozen=True, slots=True)
class RunEvent:
    run_id: str
    seq: int
    time_utc: str
    stage_id: str | None
    job_id: str | None
    state: str
    done_count: int
    planned_count: int | None
    message_code: MessageCode
    detail: str


@dataclass(frozen=True, slots=True)
class NewEvent:
    stage_id: str | None
    job_id: str | None
    state: str
    done_count: int
    planned_count: int | None
    message_code: MessageCode
    detail: str = ""
