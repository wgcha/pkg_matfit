"""5번 탭 실행 패널(QA): 모든 후보 해석이 같은 오류로 실패해 '합격 기준 미달로 멈춤'이 되면 그 오류를 그대로(빨강) 보인다.
끝나기 전이나 성공한 실행에는 보이지 않는다. 이벤트가 끝 상태보다 늦게 와도 같다."""
from __future__ import annotations

from ap_pkg_matfit.application.events import MessageCode, RunEvent, RunStatus
from ap_pkg_matfit.application.ports import RunSummary
from ap_pkg_matfit.ui.pages.run_panel import RunPanel
from tests.fixtures.make_project import make_project

START = "NOT_FOUND attempt=1: 솔버 시작 실패: solver_command가 비어 있다"
CAUSE = "⚠ 후보 해석 2개가 모두 같은 오류로 실패: 솔버 시작 실패: solver_command가 비어 있다 (NOT_FOUND) — 실행이 멈춘 실제 원인입니다."


def _ev(seq: int, code: MessageCode, detail: str = "") -> RunEvent:
    return RunEvent("r1", seq, "2026-01-01T00:00:00Z", "fit", f"j{seq}", "failed", seq, 2, code, detail)


def _summary(status: RunStatus, error: str | None = None) -> RunSummary:
    return RunSummary("r1", status, "none", "fit", 2, 2, 9, error, "2026-01-01T00:00:00Z")


def _panel(tmp_path) -> RunPanel:  # noqa: ANN001
    fx = make_project(tmp_path / "p", budgets=(4, 4), validation=False)
    panel = RunPanel(fx.app().run_service, root=fx.root)
    panel.set_run("r1")
    return panel


def test_a_gate_stop_from_one_start_failure_shows_that_failure(qapp, tmp_path):
    panel = _panel(tmp_path)
    panel.on_event(_ev(1, MessageCode.JOB_FAILED, START))
    panel.on_summary(_summary(RunStatus.RUNNING))
    assert panel.message_label.text() == ""                                      # 아직 도는 중
    panel.on_event(_ev(2, MessageCode.JOB_FAILED, START))
    panel.on_summary(_summary(RunStatus.GATE_BLOCKED, "GATE_FAILED"))
    assert "합격 기준 미달로 멈춤" in panel.status_label.text()
    assert panel.message_label.text() == CAUSE and panel.message_label.property("tone") == "danger"
    panel.set_run("r2")
    assert panel.message_label.text() == "" and panel.message_label.property("tone") == ""


def test_late_events_and_a_finished_candidate(qapp, tmp_path):
    panel = _panel(tmp_path)
    panel.on_summary(_summary(RunStatus.GATE_BLOCKED, "GATE_FAILED"))
    panel.on_event(_ev(1, MessageCode.JOB_FAILED, START))
    panel.on_event(_ev(2, MessageCode.JOB_FAILED, START))
    assert panel.message_label.text() == CAUSE                                   # 끝 상태 뒤에 온 이벤트로도
    other = _panel(tmp_path / "b")
    for ev in (_ev(1, MessageCode.JOB_FAILED, START), _ev(2, MessageCode.JOB_FINISHED)):
        other.on_event(ev)
    other.on_summary(_summary(RunStatus.GATE_BLOCKED, "GATE_FAILED"))
    assert other.message_label.text() == ""                                      # 해석 결과가 있으면 진짜 미달


def test_run_title_shows_seoul_start_time(qapp, tmp_path):
    """실행 ID 속 숫자는 UTC(`Z`)라 제목 앞에 서울 시작 시각을 따로 보인다(2026-12-31 '9시간 느리다'). 시각이 없는 ID는 그대로."""
    panel = _panel(tmp_path)
    assert panel.run_label.text() == "실행 r1" and panel.run_label.toolTip() == "r1"
    panel.set_run("run-20261231T090945Z-ab12cd")
    assert panel.run_label.text() == "실행 12-31 18:09 · run-20261231T090945Z-ab12cd"
    panel.set_run(None)
    assert panel.run_label.text() == "실행 없음" and panel.run_label.toolTip() == ""
