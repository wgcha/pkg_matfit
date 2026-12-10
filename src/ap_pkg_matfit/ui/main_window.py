"""메인 창: 6탭(환경·PKG·지그 모델·시험 데이터·절차·실행 모니터·결과 리포트)과 EventBridge 연결."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMainWindow, QMenu, QTabWidget, QToolButton, QVBoxLayout,
                               QWidget)

from ap_pkg_matfit.application.events import MessageCode
from ap_pkg_matfit.domain.units import UNIT_SYSTEM_LABEL
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.event_bridge import EventBridge
from ap_pkg_matfit.ui.pages.auto_page import AutoPage
from ap_pkg_matfit.ui.pages.env_page import EnvPage
from ap_pkg_matfit.ui.pages.fit_page import FitPage
from ap_pkg_matfit.ui.pages.model_page import ModelPage
from ap_pkg_matfit.ui.pages.monitor_page import MonitorPage
from ap_pkg_matfit.ui.pages.report_page import ReportPage
from ap_pkg_matfit.ui.pages.stage_page import StagePage
from ap_pkg_matfit.ui.pages.test_data_page import TestDataPage
from ap_pkg_matfit.ui.recent_projects import list_entries
from ap_pkg_matfit.ui.view_models import format_summary, is_terminal

_REFRESH_ON = (MessageCode.REPORT_WRITTEN, MessageCode.PUBLISHED, MessageCode.APPROVAL_RECORDED)
TABS = (("env", "1. 환경"), ("model", "2. PKG·지그 모델"), ("data", "3. 시험 케이스·데이터"),
        ("stage", "4. 절차(Stage)"), ("monitor", "5. 실행·모니터"), ("report", "6. 결과·리포트"))


class MainWindow(QMainWindow):
    project_open_requested = Signal(str)

    def __init__(self, app: AppLike, poll_interval_ms: int = 500,
                 app_factory: Callable[[Path], AppLike] | None = None) -> None:
        super().__init__()
        self.app = app
        self.setWindowTitle(f"AP PKG MatFit - {app.project_root}")
        self.resize(1280, 820)
        self.event_bridge = EventBridge(app.run_service, poll_interval_ms)
        env = EnvPage(app, app_factory=app_factory)
        fit, auto = FitPage(app), AutoPage(app)
        self.pages = {
            "env": env, "model": ModelPage(app), "data": TestDataPage(app),
            "stage": StagePage(app, fit, adaptive_default=env.adaptive_default()),
            "monitor": MonitorPage(app, auto), "report": ReportPage(app), "fit": fit, "auto": auto,
        }
        self.tab_keys = tuple(k for k, _ in TABS)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("mainTabs")
        self.tabs.setDocumentMode(True)
        for key, title in TABS:
            self.pages[key].setObjectName(f"page_{key}")
            self.tabs.addTab(self.pages[key], title)
        body = QWidget()
        body.setObjectName("appBody")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)
        bl.addWidget(self._header(app))
        bl.addWidget(self.tabs, 1)
        self.setCentralWidget(body)
        self._panels = [self.pages[k].panel for k in ("model", "fit", "auto")]
        for k in ("model", "stage", "monitor"):
            src = self.pages["monitor"].auto if k == "monitor" else self.pages[k]
            src.run_submitted.connect(self.watch_run)
        self.pages["env"].project_open_requested.connect(self.project_open_requested)
        self.pages["env"].adaptive_changed.connect(self.pages["stage"].adaptive_check.setChecked)
        self.pages["data"].project_changed.connect(self.pages["model"].reload_project)
        self.pages["model"].chit.recipe_confirmed.connect(lambda *_a: self.pages["stage"].refresh_chit())
        self.event_bridge.event_received.connect(self._on_event)
        self.event_bridge.summary_changed.connect(self._on_summary)
        self.event_bridge.poll_failed.connect(lambda m: self.statusBar().showMessage(f"상태 조회 실패(재시도): {m}", 5000))
        self.statusBar().showMessage("준비됨")

    def _header(self, app: AppLike) -> QFrame:
        """창 상단 헤더 바: 앱 이름·단위계·최근 프로젝트 메뉴·프로젝트 이름·폴더."""
        bar = QFrame()
        bar.setObjectName("appHeader")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(16, 10, 16, 10)
        lay.setSpacing(10)
        mark = QLabel("MF")
        mark.setObjectName("appMark")
        title = QLabel("AP PKG MatFit")
        title.setObjectName("appTitle")
        sub = QLabel("재료계수 피팅 워크벤치")
        sub.setObjectName("appPath")
        try:
            m = app.project_service.load()
            name = f"{m.name}  ·  {m.project_id}"
        except Exception:  # noqa: BLE001 - 헤더는 표시 보조
            name = "프로젝트"
        proj = QLabel(name)
        proj.setObjectName("appProject")
        path = QLabel(str(app.project_root))
        path.setObjectName("appPath")
        lay.addWidget(mark)
        lay.addWidget(title)
        lay.addWidget(sub)
        lay.addStretch(1)
        unit = QLabel(f"단위계 {UNIT_SYSTEM_LABEL}")
        unit.setObjectName("unitBadge")
        unit.setToolTip("길이 mm · 질량 ton · 시간 s · 힘 N · 응력 MPa · 에너지 mJ")
        theme.set_badge(unit, "info")
        self.unit_label = unit
        lay.addWidget(unit)
        self.recent_menu = QMenu(self)
        self.recent_menu.setObjectName("recentMenu")
        self.recent_menu.aboutToShow.connect(self.rebuild_recent_menu)
        self.recent_button = QToolButton()
        self.recent_button.setObjectName("headerRecent")
        self.recent_button.setText("최근 프로젝트")
        self.recent_button.setToolTip("고정·최근 프로젝트를 바로 엽니다")
        self.recent_button.setPopupMode(QToolButton.InstantPopup)
        self.recent_button.setMenu(self.recent_menu)
        self.recent_button.setCursor(Qt.PointingHandCursor)
        lay.addWidget(self.recent_button)
        lay.addSpacing(8)
        right = QVBoxLayout()
        right.setSpacing(0)
        right.addWidget(proj, 0, Qt.AlignRight)
        right.addWidget(path, 0, Qt.AlignRight)
        lay.addLayout(right)
        return bar

    def rebuild_recent_menu(self) -> None:
        """헤더 '최근 프로젝트' 메뉴: 고정 → 구분선 → 최근. 없는 경로는 비활성, 클릭하면 바로 연다."""
        menu = self.recent_menu
        menu.clear()
        pinned, recent = list_entries(getattr(self.app, "user_settings", None))
        for group in (pinned, recent):
            if group is recent and pinned and recent:
                menu.addSeparator()
            for e in group:
                label = f"{'고정 · ' if e.pinned else ''}{e.name}{'' if e.exists else '  (없음)'}   —   {e.path}"
                act = menu.addAction("&&".join(label.split("&")))   # '&'는 단축키 표시로 해석되지 않게
                act.setData(e.path)
                act.setToolTip(e.path)
                act.setEnabled(e.exists)
                if e.pinned:
                    f = act.font()
                    f.setBold(True)
                    act.setFont(f)
                act.triggered.connect(lambda _c=False, p=e.path: self.project_open_requested.emit(p))
        if not pinned and not recent:
            menu.addAction("(없음)").setEnabled(False)

    # ---- 실행 감시
    def watch_run(self, run_id: str, after_seq: int = 0) -> None:
        self.event_bridge.watch(run_id, after_seq)
        self.pages["report"].refresh_runs()
        self.pages["report"].set_run(run_id)

    def attach_run(self, run_id: str, after_seq: int = 0) -> None:
        """UI를 닫았다 다시 연 뒤 같은 실행에 재접속한다(`after_seq` 이후 이벤트부터 수신)."""
        self.pages["monitor"].attach_run(run_id)
        self.watch_run(run_id, after_seq)

    def _on_event(self, ev) -> None:
        for p in self._panels:
            p.on_event(ev)
        self.pages["monitor"].on_event(ev)
        if ev.message_code in _REFRESH_ON and ev.run_id == self.pages["report"].run_id:
            self.pages["report"].refresh()

    def _on_summary(self, s) -> None:
        for p in self._panels:
            p.on_summary(s)
        self.pages["monitor"].on_summary(s)
        self.statusBar().showMessage(f"{s.run_id}: {format_summary(s)}")
        if is_terminal(str(s.status)):
            self.pages["report"].refresh_runs()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (Qt 이름)
        self.shutdown()
        super().closeEvent(event)

    def shutdown(self) -> None:
        self.event_bridge.stop()
        self.pages["report"].study.wait()
