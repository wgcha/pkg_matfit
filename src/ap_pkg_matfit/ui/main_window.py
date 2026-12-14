"""메인 창: 6탭(환경·모델(PKG·3점굽힘·소형충격)·시험 데이터·최적화 계획·실행·진행 상황·결과 리포트)과 EventBridge 연결."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMainWindow, QTabWidget, QVBoxLayout, QWidget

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
from ap_pkg_matfit.ui.view_models import format_summary, is_terminal

_REFRESH_ON = (MessageCode.REPORT_WRITTEN, MessageCode.PUBLISHED, MessageCode.APPROVAL_RECORDED)
TABS = (("env", "1. 환경"), ("model", "2. 모델(PKG·시험)"), ("data", "3. 시험 케이스·데이터"),
        ("stage", "4. 최적화 계획"), ("monitor", "5. 실행·진행 상황"), ("report", "6. 결과·리포트"))


class MainWindow(QMainWindow):
    project_open_requested = Signal(str)

    def __init__(self, app: AppLike, poll_interval_ms: int = 500,
                 app_factory: Callable[[Path], AppLike] | None = None) -> None:
        super().__init__()
        # 닫으면 창을 지운다(지연 삭제, UI 스레드): 프로젝트를 바꿔 새 창을 열 때 옛 창의 페이지·그래프·타이머가
        # 숨은 채 남아 계속 다시 그리거나, 나중에 가비지 수집이 다른 스레드에서 Qt 객체를 지우지 않게 한다.
        self.setAttribute(Qt.WA_DeleteOnClose)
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
        self._panels = [*self.pages["model"].run_panels(), *(self.pages[k].panel for k in ("fit", "auto"))]
        for k in ("model", "stage"):
            self.pages[k].run_submitted.connect(self.watch_run)
        self.pages["stage"].plan_submitted.connect(self.show_run)
        self.pages["auto"].run_selected.connect(lambda rid: self.attach_run(rid, 0))
        self.pages["env"].project_open_requested.connect(self.project_open_requested)
        self.pages["env"].adaptive_changed.connect(self.pages["stage"].adaptive_check.setChecked)
        self.pages["env"].profile_changed.connect(self.pages["stage"].project_profile_changed)
        self.pages["data"].project_changed.connect(self.pages["model"].reload_project)
        self.pages["data"].project_changed.connect(self.pages["stage"].cases_changed)
        self.pages["model"].recipe_confirmed.connect(lambda *_a: self.pages["data"].refresh_cases())
        self.event_bridge.event_received.connect(self._on_event)
        self.event_bridge.summary_changed.connect(self._on_summary)
        self.event_bridge.poll_failed.connect(lambda m: self.statusBar().showMessage(f"상태 조회 실패(재시도): {m}", 5000))
        self.statusBar().showMessage("준비됨")

    def _header(self, app: AppLike) -> QFrame:
        """창 상단 헤더 바: 앱 이름·단위계·프로젝트 이름·폴더."""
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
        lay.addSpacing(8)
        right = QVBoxLayout()
        right.setSpacing(0)
        right.addWidget(proj, 0, Qt.AlignRight)
        right.addWidget(path, 0, Qt.AlignRight)
        lay.addLayout(right)
        return bar

    # ---- 실행 감시
    def watch_run(self, run_id: str, after_seq: int = 0) -> None:
        self.event_bridge.watch(run_id, after_seq)
        self.pages["report"].refresh_runs()
        self.pages["report"].set_run(run_id)

    def attach_run(self, run_id: str, after_seq: int = 0) -> None:
        """실행에 접속한다: UI를 닫았다 다시 연 뒤 재접속(`after_seq` 이후 이벤트부터) 또는 5번 탭 실행 목록 선택(0부터)."""
        self.pages["monitor"].attach_run(run_id)
        self.watch_run(run_id, after_seq)

    def show_run(self, run_id: str) -> None:
        """'4. 최적화 계획'의 [이 계획으로 실행]으로 제출된 실행 → 5번 탭으로 옮겨 그 실행을 보여 준다."""
        self.attach_run(run_id, 0)
        self.tabs.setCurrentWidget(self.pages["monitor"])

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
        """닫기 전 정리: 상태 조회 스레드를 멈추고, 창과 함께 지워질 배경 작업(설계안 비교·시험 패널 생성/확정)이
        끝나기를 기다린다(실행 중인 QThread를 지우지 않게)."""
        self.event_bridge.stop()
        self.pages["report"].study.wait()
        for panel in getattr(self.pages["model"], "test_panels", {}).values():
            wait = getattr(panel, "wait", None)
            if callable(wait):
                wait()
