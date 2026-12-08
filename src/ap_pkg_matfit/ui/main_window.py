"""메인 창: 페이지 탭과 EventBridge 연결."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QMainWindow, QTabWidget

from ap_pkg_matfit.application.events import MessageCode
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.event_bridge import EventBridge
from ap_pkg_matfit.ui.pages.auto_page import AutoPage
from ap_pkg_matfit.ui.pages.env_page import EnvPage
from ap_pkg_matfit.ui.pages.fit_page import FitPage
from ap_pkg_matfit.ui.pages.model_page import ModelPage
from ap_pkg_matfit.ui.pages.report_page import ReportPage
from ap_pkg_matfit.ui.view_models import format_summary, is_terminal

_REFRESH_ON = (MessageCode.REPORT_WRITTEN, MessageCode.PUBLISHED, MessageCode.APPROVAL_RECORDED)


class MainWindow(QMainWindow):
    project_open_requested = Signal(str)

    def __init__(self, app: AppLike, poll_interval_ms: int = 500) -> None:
        super().__init__()
        self.app = app
        self.setWindowTitle(f"AP PKG MatFit - {app.project_root}")
        self.resize(1100, 760)
        self.event_bridge = EventBridge(app.run_service, poll_interval_ms)
        self.pages = {
            "env": EnvPage(app), "model": ModelPage(app), "fit": FitPage(app), "auto": AutoPage(app),
            "report": ReportPage(app),
        }
        self.tabs = QTabWidget()
        for key, title in (("env", "환경"), ("model", "모델"), ("fit", "피팅"), ("auto", "자동"),
                           ("report", "리포트")):
            self.pages[key].setObjectName(f"page_{key}")
            self.tabs.addTab(self.pages[key], title)
        self.setCentralWidget(self.tabs)
        self._panels = [self.pages[k].panel for k in ("model", "fit", "auto")]
        for k in ("model", "fit", "auto"):
            self.pages[k].run_submitted.connect(self.watch_run)
        self.pages["env"].project_open_requested.connect(self.project_open_requested)
        self.event_bridge.event_received.connect(self._on_event)
        self.event_bridge.summary_changed.connect(self._on_summary)
        self.event_bridge.poll_failed.connect(lambda m: self.statusBar().showMessage(f"상태 조회 실패(재시도): {m}", 5000))
        self.statusBar().showMessage("준비됨")

    # ---- 실행 감시
    def watch_run(self, run_id: str, after_seq: int = 0) -> None:
        self.event_bridge.watch(run_id, after_seq)
        self.pages["report"].refresh_runs()
        self.pages["report"].set_run(run_id)

    def attach_run(self, run_id: str, after_seq: int = 0) -> None:
        """UI를 닫았다 다시 연 뒤 같은 실행에 재접속한다(`after_seq` 이후 이벤트부터 수신)."""
        self.pages["auto"].attach_run(run_id)
        self.watch_run(run_id, after_seq)

    def _on_event(self, ev) -> None:
        for p in self._panels:
            p.on_event(ev)
        if ev.message_code in _REFRESH_ON and ev.run_id == self.pages["report"].run_id:
            self.pages["report"].refresh()

    def _on_summary(self, s) -> None:
        for p in self._panels:
            p.on_summary(s)
        self.statusBar().showMessage(f"{s.run_id}: {format_summary(s)}")
        if is_terminal(str(s.status)):
            self.pages["report"].refresh_runs()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (Qt 이름)
        self.shutdown()
        super().closeEvent(event)

    def shutdown(self) -> None:
        self.event_bridge.stop()
        self.pages["report"].study.wait()
