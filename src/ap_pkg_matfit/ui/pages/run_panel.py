"""실행 진행 표시와 취소·재개 제어(모델·피팅·자동 페이지 공용). 실행 제어는 RunService로만 한다."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.events import RunEvent
from ap_pkg_matfit.application.ports import RunSummary
from ap_pkg_matfit.application.run_service import RunService
from ap_pkg_matfit.ui.view_models import describe_error, format_event, format_summary, is_terminal


class RunPanel(QWidget):
    finished = Signal(str, str)        # run_id, status

    def __init__(self, run_service: RunService, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._svc = run_service
        self.run_id: str | None = None
        self._finished_sent = False
        self.run_label = QLabel("실행 없음")
        self.status_label = QLabel("-")
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.cancel_btn = QPushButton("취소")
        self.resume_btn = QPushButton("재개")
        self.message_label = QLabel("")
        self.message_label.setWordWrap(True)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        top = QHBoxLayout()
        for w in (self.run_label, self.status_label):
            top.addWidget(w)
        top.addStretch(1)
        top.addWidget(self.cancel_btn)
        top.addWidget(self.resume_btn)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(top)
        lay.addWidget(self.progress)
        lay.addWidget(self.message_label)
        lay.addWidget(self.log, 1)
        self.cancel_btn.clicked.connect(self.cancel)
        self.resume_btn.clicked.connect(self.resume)
        self._sync_buttons(None)

    # ---- 상태
    def set_run(self, run_id: str | None) -> None:
        self.run_id = run_id
        self._finished_sent = False
        self.log.clear()
        self.message_label.setText("")
        self.run_label.setText(f"실행 {run_id}" if run_id else "실행 없음")
        self.status_label.setText("제출됨" if run_id else "-")
        self.progress.setRange(0, 0 if run_id else 1)
        self._sync_buttons(None)

    def _sync_buttons(self, status: str | None) -> None:
        active = self.run_id is not None and (status is None or not is_terminal(status))
        self.cancel_btn.setEnabled(active)
        self.resume_btn.setEnabled(status in ("interrupted", "failed"))

    def on_event(self, ev: RunEvent) -> None:
        if ev.run_id == self.run_id:
            self.log.appendPlainText(format_event(ev))

    def on_summary(self, s: RunSummary) -> None:
        if s.run_id != self.run_id:
            return
        st = str(s.status)
        self.status_label.setText(format_summary(s))
        if s.planned_count:
            self.progress.setRange(0, s.planned_count)
            self.progress.setValue(min(s.done_count, s.planned_count))
        else:
            self.progress.setRange(0, 0 if not is_terminal(st) else 1)
        self._sync_buttons(st)
        if is_terminal(st):
            if s.planned_count is None:
                self.progress.setRange(0, 1)
                self.progress.setValue(1)
            if not self._finished_sent:
                self._finished_sent = True
                self.finished.emit(s.run_id, st)

    # ---- 제어 (RunService로만)
    def cancel(self) -> None:
        if self.run_id is None:
            return
        try:
            self._svc.cancel(self.run_id)  # type: ignore[arg-type]
            self.message_label.setText("취소를 요청했습니다.")
        except Exception as e:  # noqa: BLE001
            self.message_label.setText(describe_error(e))

    def resume(self) -> None:
        if self.run_id is None:
            return
        try:
            self._svc.resume(self.run_id)  # type: ignore[arg-type]
            self._svc.ensure_worker()
            self._finished_sent = False
            self.message_label.setText("재개를 요청했습니다.")
        except Exception as e:  # noqa: BLE001
            self.message_label.setText(describe_error(e))
