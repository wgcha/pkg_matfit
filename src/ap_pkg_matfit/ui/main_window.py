"""메인 창: 6탭(환경·모델(PKG·3점굽힘·소형충격)·시험 데이터·해석 계획·실행·진행 상황·결과 리포트)과 EventBridge 연결.
4·5·6번 탭은 같은 하위 탭 [최적화 | 가상검증]을 갖고 함께 바뀐다(`MainWindow.mode`)."""
from __future__ import annotations

import atexit
from functools import partial
from pathlib import Path
from typing import Callable

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QCloseEvent, QKeySequence
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMainWindow, QMenu, QPushButton, QScrollArea, QTabWidget,
                               QToolButton, QVBoxLayout, QWidget)

from ap_pkg_matfit import __version__
from ap_pkg_matfit.application.events import MessageCode
from ap_pkg_matfit.domain.units import UNIT_SYSTEM_LABEL
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.event_bridge import EventBridge
from ap_pkg_matfit.ui.help_tips import HelpTips
from ap_pkg_matfit.ui.help_window import FEATURES, GUIDE, PAGE_TITLES, HelpWindow
from ap_pkg_matfit.ui.modes import MODES
from ap_pkg_matfit.ui.pages.auto_page import AutoPage
from ap_pkg_matfit.ui.pages.env_page import EnvPage
from ap_pkg_matfit.ui.pages.model_page import ModelPage
from ap_pkg_matfit.ui.pages.monitor_page import MonitorPage
from ap_pkg_matfit.ui.pages.report_page import ReportPage
from ap_pkg_matfit.ui.pages.stage_page import StagePage
from ap_pkg_matfit.ui.pages.test_data_page import TestDataPage
from ap_pkg_matfit.ui.pages.test_panel import ask_save
from ap_pkg_matfit.ui.view_models import format_summary, is_terminal

_REFRESH_ON = (MessageCode.REPORT_WRITTEN, MessageCode.PUBLISHED, MessageCode.APPROVAL_RECORDED)
# 외부 변경 감지(단계 20 A2 §9.6.3, 최소): 다른 프로그램(에이전트 서버·CLI·다른 창)이 project.json을 바꾸면 알린다.
EXTERNAL_CHECK_MS = 2000
EXTERNAL_CHANGE_MESSAGE = "다른 프로그램이 프로젝트를 바꿨습니다 — [다시 읽기]를 누르면 화면을 새로 읽습니다"
EXTERNAL_RELOADED_MESSAGE = "프로젝트를 다시 읽었습니다"
# [다시 읽기]가 부르는 기존 훅(페이지, 메서드). 자동으로 부르지 않는다(편집 중 값 보존).
EXTERNAL_RELOAD_HOOKS = (("model", "reload_project"), ("data", "refresh_cases"), ("stage", "cases_changed"))
TABS = (("env", "1. 환경"), ("model", "2. 모델(PKG·시험)"), ("data", "3. 시험 케이스·데이터"),
        ("stage", "4. 해석 계획"), ("monitor", "5. 실행·진행 상황"), ("report", "6. 결과·리포트"))

# 닫혔지만 배경 작업(QThread)이 아직 돌고 있어 삭제를 미룬 창. 참조를 붙잡아 두어(파이썬이 먼저 지우지 않게) 작업이
# 모두 끝나면 UI 스레드에서 지우고(deleteLater), 실제로 지워질 때(destroyed) 놓는다.
_DEFERRED: dict[int, "MainWindow"] = {}
# 하위 탭 [최적화 | 가상검증]이 있는 탭(4·5·6번). 한 곳에서 바꾸면 셋이 함께 바뀐다.
MODE_PAGES = ("stage", "monitor", "report")


def _forget_deferred(key: int, *_destroyed: object) -> None:
    _DEFERRED.pop(key, None)


@atexit.register
def wait_deferred_windows() -> None:
    """이벤트 루프가 끝난 뒤(`ui.__main__`이 `exec()` 다음에 부르고, 프로세스 끝(atexit)에 한 번 더): 삭제를 미룬 창의
    배경 작업이 끝나기를 기다리고 그 결과 처리(작업·패널로 큐에 쌓인 호출 — 확정 뒤 케이스 연결 `link_combos` 등)를 지금
    처리한다. 마지막 창을 닫으면 이벤트 루프가 끝나 결과 처리가 돌 곳이 없다: 그대로 두면 확정 스냅샷만 쓰이고 케이스는
    미연결로 남는다. 결과 처리가 새 작업을 이어 시작하면 그것도 기다린다. 실행 중인 QThread가 종료 정리에서 지워지면 Qt가
    프로세스를 중단하므로("QThread: Destroyed while thread is still running") 작업은 끝까지 기다린다. 앱 객체가 이미
    없으면(종료 정리 뒤) 기다리기만 한다."""
    settle = QCoreApplication.instance() is not None
    for w in list(_DEFERRED.values()):
        while shiboken6.isValid(w):
            for t in w.background_threads():
                t.wait()
            if not settle:
                break
            w.settle_threads()     # 끝난 작업의 결과 처리(새 작업을 시작할 수 있다 → 다시 기다린다)
            if not w.background_threads():
                break


class PageTabs(QTabWidget):
    """탭 페이지를 스크롤 영역에 넣는다. 페이지 최소 크기가 화면보다 커도 창을 화면에 맞게 줄일 수 있고(노트북 화면에서
    5번 탭 오른쪽 아래 파라미터 카드 등이 화면 밖으로 밀리지 않음), 넘치는 부분만 스크롤한다.
    `setCurrentWidget`·`currentWidget`·`indexOf`·`widget`은 스크롤 영역이 아니라 페이지 기준으로 그대로 쓴다."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._outer: dict[QWidget, QScrollArea] = {}

    def add_page(self, page: QWidget, title: str) -> int:
        sa = QScrollArea()
        sa.setObjectName("pageScroll")
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.NoFrame)
        sa.setWidget(page)
        self._outer[page] = sa
        return self.addTab(sa, title)

    def _inner(self, w: QWidget | None) -> QWidget | None:
        return w.widget() if isinstance(w, QScrollArea) and w.widget() in self._outer else w

    def setCurrentWidget(self, w: QWidget) -> None:  # noqa: N802 (Qt 이름)
        super().setCurrentWidget(self._outer.get(w, w))

    def currentWidget(self) -> QWidget | None:  # noqa: N802
        return self._inner(super().currentWidget())

    def indexOf(self, w: QWidget) -> int:  # noqa: N802
        return super().indexOf(self._outer.get(w, w))

    def widget(self, i: int) -> QWidget | None:
        return self._inner(super().widget(i))


class MainWindow(QMainWindow):
    project_open_requested = Signal(str)

    def __init__(self, app: AppLike, poll_interval_ms: int = 500,
                 app_factory: Callable[[Path], AppLike] | None = None) -> None:
        super().__init__()
        # 닫으면 창을 지운다(지연 삭제, UI 스레드): 프로젝트를 바꿔 새 창을 열 때 옛 창의 페이지·그래프·타이머가
        # 숨은 채 남아 계속 다시 그리거나, 나중에 가비지 수집이 다른 스레드에서 Qt 객체를 지우지 않게 한다.
        self.setAttribute(Qt.WA_DeleteOnClose)
        self._release_timer = QTimer(self)      # 삭제를 미룬 뒤 배경 작업이 끝났는지 보는 타이머(UI 스레드)
        self._release_timer.setInterval(300)
        self._release_timer.timeout.connect(self._release_when_idle)
        self.app = app
        self.ask_unsaved: Callable[[str], str] = lambda text: ask_save(self, "저장하지 않은 편집", text)
        self.setWindowTitle(f"AP PKG MatFit {__version__} - {app.project_root}")
        self.resize(1280, 820)
        # 상태 조회 브리지는 창의 자식: 창과 함께 지워진다. 부모가 없으면 창을 지운 뒤에도 브리지가 남고, 거기 연결된
        # 람다(창을 잡음)를 C++ 연결이 쥐고 있어 파이썬 GC가 순환을 끊지 못한다 — 닫은 창마다 페이지·그래프·앱 서비스의
        # 파이썬 객체(수만 개)가 프로세스 끝까지 남아 전체 GC가 점점 길어진다(이벤트 루프가 1초 넘게 멈춤).
        self.event_bridge = EventBridge(app.run_service, poll_interval_ms, self)
        env = EnvPage(app, app_factory=app_factory)
        auto = AutoPage(app)
        self.pages = {
            "env": env, "model": ModelPage(app), "data": TestDataPage(app),
            "stage": StagePage(app, adaptive_default=env.adaptive_default()),
            "monitor": MonitorPage(app, auto), "report": ReportPage(app), "auto": auto,
        }
        # 하위 탭 가상검증 패널(4 › 계획, 5 › 실행, 6 › 결과)
        self.pages.update(verify_plan=self.pages["stage"].verify, verify_runs=self.pages["monitor"].verify,
                          verify_result=self.pages["report"].verify)
        self.mode = MODES[0]
        self._seen_seq: dict[str, int] = {}     # 실행별로 이미 받은 이벤트 번호(감시를 옮겼다 돌아올 때 로그 중복 방지)
        self.tab_keys = tuple(k for k, _ in TABS)
        self.tabs = PageTabs()
        self.tabs.setObjectName("mainTabs")
        self.tabs.setDocumentMode(True)
        for key, title in TABS:
            self.pages[key].setObjectName(f"page_{key}")
            self.tabs.add_page(self.pages[key], title)
        body = QWidget()
        body.setObjectName("appBody")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)
        bl.addWidget(self._header(app))
        bl.addWidget(self.tabs, 1)
        self.setCentralWidget(body)
        self._panels = [*self.pages["model"].run_panels(), self.pages["auto"].panel]
        self.pages["model"].run_submitted.connect(self.watch_run)
        self.pages["stage"].plan_submitted.connect(self.show_run)
        self.pages["stage"].loads_changed.connect(self.pages["model"].sync_loads)
        for k in MODE_PAGES:
            self.pages[k].mode_tabs.mode_changed.connect(self.set_mode)
        self.pages["verify_plan"].combo_requested.connect(self.show_combo)
        self.pages["verify_plan"].library_requested.connect(self.open_card_library)
        self.pages["verify_runs"].run_selected.connect(lambda rid: self.attach_run(rid, 0))
        self.pages["auto"].run_selected.connect(lambda rid: self.attach_run(rid, 0))
        self.pages["auto"].panel.continued.connect(self._continued)
        self.pages["env"].project_open_requested.connect(self._open_other)
        self.pages["env"].adaptive_changed.connect(self.pages["stage"].adaptive_check.setChecked)
        self.pages["env"].profile_changed.connect(self.pages["stage"].project_profile_changed)
        self.pages["data"].project_changed.connect(self.pages["model"].reload_project)
        self.pages["data"].project_changed.connect(self.pages["stage"].cases_changed)
        self.pages["model"].recipe_confirmed.connect(lambda *_a: self.pages["data"].refresh_cases())
        # 3단계 [2단계에서 확정] → 2. 모델 › 그 시험 탭 › 조합 현황의 그 칸(단계 18 E3)
        self.pages["data"].combo_requested.connect(self.show_combo)
        # 2단계 케이스별 하중에서 케이스를 추가·삭제 → 3단계 목록(데이터 할당)·4단계 계획 케이스
        self.pages["model"].cases_changed.connect(lambda: (self.pages["data"].refresh_cases(),
                                                           self.pages["stage"].cases_changed()))
        # 2단계에서 PKG·시편 ID나 케이스 이름을 바꿈 → 4단계의 저장 안 한 계획도 새 이름으로(목록 갱신은 뒤따르는 cases_changed)
        self.pages["model"].names_changed.connect(self.pages["stage"].names_changed)
        # 2단계 [+ 시험]이 함께 만든 시편(추가한 시험 탭이 보이므로 상태 줄에 알린다)
        self.pages["model"].test_added.connect(lambda text: self.statusBar().showMessage(text, 15000))
        # 재료카드 관리는 1. 환경 한 곳: 2단계 카드 고르기 창 [라이브러리 열기] → 그 하위 탭(PKG 편집은 그대로)
        self.pages["model"].card_library_requested.connect(self.open_card_library)
        # 라이브러리에서 이름·숨김·가져오기가 바뀜 → PKG 재료 표의 카드 이름만 다시 읽음(저장 전 편집 그대로)
        self.pages["env"].material_cards.changed.connect(self.pages["model"].refresh_card_names)
        # 6 › 최적화 [재료카드 라이브러리에 등록] → 1번 목록·2번 PKG 표 카드 이름(재시작 없이)
        self.pages["report"].cards_registered.connect(self._cards_registered)
        self.event_bridge.event_received.connect(self._on_event)
        self.event_bridge.summary_changed.connect(self._on_summary)
        self.event_bridge.poll_failed.connect(lambda m: self.statusBar().showMessage(f"상태 조회 실패(재시도): {m}", 5000))
        self.statusBar().showMessage("준비됨")
        # 외부 변경 감지: 2 s마다 project.json과 시험 레시피(방법) 파일의 해시를 본다. 마지막으로 본 값과 다르고 이 창이 쓴
        # 값도 아니면 알림 + [다시 읽기]. 이 창의 저장이 잠금 대기 초과(CONFLICT)면 각 화면의 오류 메시지에 잡은 곳(holder)이 나온다.
        self._seen_hash = self._manifest_hash()
        self._seen_methods = self._method_files()
        self.reload_button = QPushButton("다시 읽기")
        self.reload_button.setObjectName("externalReload")
        self.reload_button.setVisible(False)
        self.reload_button.clicked.connect(self.reload_external)
        self.statusBar().addPermanentWidget(self.reload_button)
        self.external_changed = False
        self._external_timer = QTimer(self)
        self._external_timer.setInterval(EXTERNAL_CHECK_MS)
        self._external_timer.timeout.connect(self.check_external_change)
        self._external_timer.start()
        self.help_window: HelpWindow | None = None           # 처음 열 때 만든다
        self.help_tips = HelpTips(self)                      # 말풍선 설명(기능 설명과 같은 자료)
        if not self.pages["model"].test_tabs.shown:          # 시험이 없는 새 프로젝트: 어떤 시험을 할지 묻는 자리에서 시작한다
            self.tabs.setCurrentWidget(self.pages["model"])

    # ---------------------------------------------------------------- 외부 변경 감지(단계 20 A2 §9.6.3)

    def _manifest_hash(self) -> str | None:
        fn = getattr(self.app.project_service, "manifest_hash", None)
        if fn is None:
            return None
        try:
            return str(fn())
        except Exception:  # noqa: BLE001 - 파일이 잠시 없거나 쓰는 중: 다음 주기에 다시 본다
            return None

    def _method_files(self) -> dict[str, str] | None:
        """방법 파일 → 해시(`RecipeLinkService.method_files`). 읽을 수 없으면 None(다음 주기에 다시 본다)."""
        try:
            return self.app.recipe_links.method_files()
        except Exception:  # noqa: BLE001 - 파일이 잠시 없거나 쓰는 중, 또는 연결 서비스가 없는 조립
            return None

    def _manifest_changed(self) -> bool:
        """project.json이 마지막으로 본 값과 다르고 이 창(ProjectService.last_saved_hash)이 쓴 것이 아닌가."""
        h = self._manifest_hash()
        if h is None or h == self._seen_hash:
            return False
        self._seen_hash = h
        return h != getattr(self.app.project_service, "last_saved_hash", None)

    def _methods_changed(self) -> bool:
        """방법 파일이 마지막으로 본 것과 다르고(바뀜·생김·지워짐) 이 창이 쓴 것이 아닌가."""
        now, seen = self._method_files(), self._seen_methods or {}
        if now is None or now == self._seen_methods:
            return False
        first, self._seen_methods = self._seen_methods is None, now
        return not first and any(not self.app.recipe_links.written_here(rel, now.get(rel, ""))
                                 for rel in {*now, *seen} if now.get(rel, "") != seen.get(rel, ""))

    def check_external_change(self) -> bool:
        """project.json이나 시험 레시피 파일을 다른 곳에서 바꿨으면 알린다(이 창의 저장은 알리지 않는다)."""
        manifest, methods = self._manifest_changed(), self._methods_changed()
        if not (manifest or methods):
            return False
        self.external_changed = True
        self.reload_button.setVisible(True)
        self.statusBar().showMessage(EXTERNAL_CHANGE_MESSAGE)
        return True

    def reload_external(self) -> None:
        """[다시 읽기]: 기존 다시 읽기 훅을 부르고 알림을 지운다."""
        self.reload_button.setVisible(False)
        self.external_changed = False
        self._seen_methods = self._method_files()        # 다시 읽는 사이에 또 바뀌면 다음 주기에 알린다
        for key, name in EXTERNAL_RELOAD_HOOKS:
            fn = getattr(self.pages.get(key), name, None)
            if fn is not None:
                fn()
        self._seen_hash = self._manifest_hash()
        self.statusBar().showMessage(EXTERNAL_RELOADED_MESSAGE, 3000)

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
        lay.addSpacing(8)
        self.help_button = QToolButton()
        self.help_button.setObjectName("helpButton")
        self.help_button.setText("도움말")
        self.help_button.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self.help_button)
        menu.setObjectName("helpMenu")
        self.help_actions = [menu.addAction(t, partial(self.show_help, k)) for k, t in enumerate(PAGE_TITLES)]
        self.help_actions[FEATURES].setText(f"{PAGE_TITLES[FEATURES]}(지금 탭)")
        self.help_actions[FEATURES].setShortcut(QKeySequence("F1"))
        self.addAction(self.help_actions[FEATURES])          # 메뉴를 열지 않아도 F1이 듣게
        self.help_button.setMenu(menu)
        lay.addWidget(self.help_button)
        return bar

    # ---- 도움말
    def show_help(self, page: int = GUIDE) -> None:
        """도움말 창을 연다. 기능 설명은 지금 보고 있는 탭의 설명부터 보인다(F1)."""
        if self.help_window is None:
            self.help_window = HelpWindow(self)
            self.help_window.tab_requested.connect(self._show_tab)
        key = next((k for k in self.tab_keys if self.pages[k] is self.tabs.currentWidget()), "")
        self.help_window.open_page(page, key)

    def _show_tab(self, key: str) -> None:
        if key in self.tab_keys:
            self.tabs.setCurrentWidget(self.pages[key])
            self.activateWindow()

    # ---- 하위 탭 [최적화 | 가상검증]
    def set_mode(self, mode: str) -> None:
        """4·5·6번 탭의 하위 탭을 함께 바꾼다. 그 모드에서 고른 실행이 있으면 이벤트 감시를 그 실행으로 옮긴다."""
        if mode not in MODES:
            raise ValueError(f"알 수 없는 모드: {mode}")
        for k in MODE_PAGES:
            self.pages[k].mode_tabs.set_mode(mode)
        if mode == self.mode:
            return
        self.mode = mode
        rid = self.pages["monitor"].selected_run(mode)
        if rid and rid != self.event_bridge.run_id:
            self._watch(rid, self._seen_seq.get(rid, 0))
        if mode == "verify":
            self.pages["verify_runs"].refresh_grid()

    def _run_mode(self, run_id: str) -> str:
        fn = getattr(self.app.run_service, "run_mode", None)
        try:
            return "verify" if fn is not None and fn(run_id) == "verify" else "optimize"
        except Exception:  # noqa: BLE001 - 모르는 실행: 최적화 화면으로 본다
            return "optimize"

    # ---- 실행 감시
    def _watch(self, run_id: str, after_seq: int = 0) -> None:
        """이벤트 감시를 그 실행으로 옮긴다. 지금 보던 실행의 마지막 이벤트 번호는 기억해 둔다."""
        cur = self.event_bridge.run_id
        if cur is not None and cur != run_id:
            self._seen_seq[cur] = max(self._seen_seq.get(cur, 0), int(self.event_bridge.last_seq))
        self.event_bridge.watch(run_id, after_seq)

    def watch_run(self, run_id: str, after_seq: int = 0) -> None:
        self._watch(run_id, after_seq)
        if self._run_mode(run_id) == "verify":
            self.pages["verify_result"].refresh_runs()
            self.pages["verify_result"].set_run(run_id)
            return
        self.pages["report"].refresh_runs()
        self.pages["report"].set_run(run_id)

    def attach_run(self, run_id: str, after_seq: int = 0) -> None:
        """실행에 접속한다: UI를 닫았다 다시 연 뒤 재접속(`after_seq` 이후 이벤트부터) 또는 5번 탭 실행 목록 선택(0부터).
        가상검증 실행은 5 › 가상검증 격자에, 나머지는 5 › 최적화 실행 패널에 연결한다."""
        if self._run_mode(run_id) == "verify":
            self.pages["verify_runs"].attach_run(run_id)
        else:
            self.pages["monitor"].attach_run(run_id)
        self.watch_run(run_id, after_seq)

    def _continued(self, run_id: str) -> None:
        """[추가 탐색…]·[기울기로 다시 고르기]로 낸 새 실행: 실행 목록을 다시 읽고 그 실행을 보여 준다."""
        self.pages["auto"].refresh_runs()
        self.show_run(run_id)

    def show_run(self, run_id: str) -> None:
        """'4. 해석 계획'에서 제출된 실행 → 그 실행의 모드로 하위 탭을 바꾸고 5번 탭으로 옮겨 그 실행을 보여 준다."""
        self.set_mode(self._run_mode(run_id))
        self.attach_run(run_id, 0)
        self.tabs.setCurrentWidget(self.pages["monitor"])

    def show_combo(self, test_id: str, method_id: str, package_id: str) -> bool:
        """3단계 [2단계에서 확정]: 2. 모델로 옮겨 그 시험 탭의 조합 현황에서 (방법, PKG) 칸을 고른다."""
        model = self.pages["model"]
        self.tabs.setCurrentWidget(model)
        return model.show_combo(test_id, method_id, package_id)

    def _cards_registered(self) -> None:
        self.pages["env"].material_cards.refresh()
        self.pages["model"].refresh_card_names()

    def open_card_library(self) -> None:
        """1. 환경 › 재료카드 라이브러리로 간다. 페이지를 다시 만들지 않아 다른 탭의 저장 전 편집은 남는다."""
        env = self.pages["env"]
        env.show_material_cards()
        self.tabs.setCurrentWidget(env)

    def _on_event(self, ev) -> None:
        for p in self._panels:
            p.on_event(ev)
        self.pages["monitor"].on_event(ev)
        self.pages["verify_runs"].on_event(ev)
        if ev.message_code in _REFRESH_ON and ev.run_id == self.pages["report"].run_id:
            self.pages["report"].refresh()

    def _on_summary(self, s) -> None:
        for p in self._panels:
            p.on_summary(s)
        self.pages["monitor"].on_summary(s)
        self.pages["verify_runs"].on_summary(s)
        verify = s.run_id in self.pages["verify_runs"].run_ids()
        self.statusBar().showMessage(self.pages["verify_runs"].summary_text(s) if verify
                                     else f"{s.run_id}: {format_summary(s)}")
        if is_terminal(str(s.status)):
            if verify:
                self.pages["verify_result"].refresh_runs()
            else:
                self.pages["report"].refresh_runs()

    def _open_other(self, path: str) -> None:
        """1. 환경에서 다른 프로젝트를 열려 한다. 열면 이 창은 프로그램이 닫으므로(다시 묻지 않는다) 여기서 묻는다."""
        if self.confirm_leave("다른 프로젝트를 열기 전에"):
            self.project_open_requested.emit(path)

    def confirm_leave(self, before: str) -> bool:
        """저장 안 한 편집(2. 모델의 PKG·시편과 시험 레시피, 4. 해석 계획)이 있으면 한 번 묻는다. 떠나도 되면 True. 취소했거나
        저장하지 못하면 False이고, 저장하지 못한 화면을 보인다. '버림'은 편집을 지우지 않는다(다른 프로젝트를 열지 못하면
        이 창을 계속 쓴다)."""
        typing = self.focusWidget()
        if typing is not None:          # 치던 칸을 끝내 그 값도 편집으로 센다(제목 줄의 ×는 초점을 옮기지 않는다)
            typing.clearFocus()
        edits = [(key, what, save) for key in ("model", "stage") for what, save in self.pages[key].unsaved_edits()]
        if not edits:
            return True
        names = "\n".join(f"· {what}" for _key, what, _save in edits)
        ans = self.ask_unsaved(f"저장하지 않은 편집이 있습니다. {before} 저장할까요?\n\n{names}")
        for key, _what, save in edits if ans == "save" else ():
            if not save():
                self.tabs.setCurrentWidget(self.pages[key])
                return False
        return ans != "cancel"

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (Qt 이름)
        if event.spontaneous() and not self.confirm_leave("창을 닫기 전에"):      # 사람이 닫을 때만 묻는다(`close()`는 아니다)
            event.ignore()
            return
        self.shutdown()
        super().closeEvent(event)

    def shutdown(self) -> None:
        """닫기 전 정리: 상태 조회 스레드를 멈춘다. 배경 작업(가상검증 미리보기·시험 패널 생성/확정 등 페이지의 QThread)이 아직
        돌고 있으면 창 삭제를 작업이 모두 끝날 때까지 미룬다 — 실행 중인 QThread를 창과 함께 지우면 Qt가 프로세스를
        중단한다. 기다리느라 UI를 막지 않고, 작업 결과 처리(예: 확정 뒤 케이스 연결)는 숨은 창에서 그대로 마친다: 다른 창이
        남아 있으면(프로젝트 전환) 이벤트 루프가, 마지막 창이라 루프가 끝나면 `wait_deferred_windows`가 처리한다.
        그 전에 4 › 가상검증의 아직 저장 안 된 편집(자동 저장 디바운스·미리보기 대기 중)을 바로 저장한다(계약 §13-2)."""
        self.pages["verify_plan"].shutdown()
        self._external_timer.stop()
        if self.help_window is not None:
            self.help_window.close()
        self.event_bridge.stop()
        self.settle_threads()
        if self.background_threads():
            self.setAttribute(Qt.WA_DeleteOnClose, False)      # closeEvent 뒤 Qt의 지연 삭제를 막는다
            if id(self) not in _DEFERRED:
                _DEFERRED[id(self)] = self
                self.destroyed.connect(partial(_forget_deferred, id(self)))
            self._release_timer.start()

    def background_threads(self) -> list[QThread]:
        """아직 실행 중인 이 창의 스레드: 페이지·패널의 배경 작업과 상태 조회 스레드."""
        threads = [t for t in self.findChildren(QThread) if t.isRunning()]
        if self.event_bridge.is_running:
            threads.append(self.event_bridge.poll_thread)
        return threads

    def settle_threads(self) -> None:
        """막 끝난 배경 작업의 결과 처리(그 작업과 작업을 가진 패널로 큐에 쌓인 호출)를 지금 처리한다. 결과 처리가 새 작업을
        이어 시작할 수 있어(미리보기 → 확정) 그것까지 보고 창 삭제를 정한다 — 삭제 뒤에 시작되면 실행 중인 채 지워진다."""
        seen: set[int] = set()
        while done := [t for t in self.findChildren(QThread) if id(t) not in seen and not t.isRunning()]:
            for t in done:          # 처리하다 새로 시작돼 곧바로 끝난 작업도 다음 바퀴에서 본다
                seen.add(id(t))
                t.wait()    # isRunning이 False여도 아직 finished를 내보내는 중일 수 있다(그 사이 큐 호출이 쌓인다)
                for receiver in (t, t.parent()):
                    if receiver is not None:
                        QCoreApplication.sendPostedEvents(receiver, QEvent.MetaCall)

    def _release_when_idle(self) -> None:
        """(삭제를 미룬 창) 배경 작업이 모두 끝났으면 창을 지운다(UI 스레드의 지연 삭제)."""
        self.settle_threads()
        if not self.background_threads():
            self._release_timer.stop()
            self.deleteLater()
