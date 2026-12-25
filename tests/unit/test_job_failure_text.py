"""5번 탭 실행 상태(QA): 모든 후보 해석이 같은 오류로 실패했으면 그 오류를 그대로 보인다(`common_job_failure`). 끝난 해석이
하나라도 있거나 오류가 서로 다르면 보이지 않는다. 다시 시도할 실패(retry)는 세지 않는다."""
from __future__ import annotations

from ap_pkg_matfit.application.events import MessageCode, RunEvent
from ap_pkg_matfit.ui.view_models import common_job_failure

START = "NOT_FOUND attempt=1: 솔버 시작 실패: solver_command가 비어 있다"


def _ev(seq: int, code: MessageCode, detail: str = "", job: str | None = None) -> RunEvent:
    return RunEvent("r1", seq, "2026-01-01T00:00:00Z", "fit", job or f"j{seq}", "failed", seq, 3, code, detail)


def test_the_same_start_failure_for_every_candidate_is_shown_as_is():
    evs = [_ev(i, MessageCode.JOB_FAILED, START) for i in range(1, 4)]
    assert common_job_failure(evs) == "후보 해석 3개가 모두 같은 오류로 실패: 솔버 시작 실패: solver_command가 비어 있다 (NOT_FOUND)"


def test_retries_do_not_count_and_a_code_without_reason_uses_its_name():
    evs = [_ev(1, MessageCode.JOB_FAILED, "SOLVER_TIMEOUT attempt=1 retry", "a"),
           _ev(2, MessageCode.JOB_FAILED, "OUTPUT_MISSING attempt=2", "a"),
           _ev(3, MessageCode.JOB_FAILED, "OUTPUT_MISSING attempt=1", "b")]
    text = common_job_failure(evs)
    assert text.startswith("후보 해석 2개가 모두 같은 오류로 실패: ") and text.endswith(" (OUTPUT_MISSING)")
    assert "OUTPUT_MISSING:" not in text and "attempt" not in text


def test_nothing_when_a_candidate_finished_or_the_errors_differ():
    failed = [_ev(1, MessageCode.JOB_FAILED, START), _ev(2, MessageCode.JOB_FAILED, START)]
    assert common_job_failure([*failed, _ev(3, MessageCode.JOB_FINISHED)]) == ""
    assert common_job_failure([*failed, _ev(3, MessageCode.JOB_REUSED)]) == ""
    assert common_job_failure([*failed, _ev(3, MessageCode.JOB_FAILED, "NUMERICAL_FAILURE attempt=1")]) == ""
    assert common_job_failure([]) == "" and common_job_failure([_ev(1, MessageCode.JOB_STARTED)]) == ""
