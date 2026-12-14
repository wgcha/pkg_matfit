from __future__ import annotations

import gc
import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"   # PySide6 import 전에 설정

import time
from typing import Callable

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from tests.fixtures.make_project import make_project  # noqa: E402

BUDGETS = (6, 4)


@pytest.fixture(scope="session")
def qapp():
    from ap_pkg_matfit.ui.theme import apply_theme

    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    yield app


@pytest.fixture(autouse=True)
def _release_test_widgets():
    """시험이 남긴 최상위 위젯(부모 없이 만든 패널 등)을 시험 끝에 지우고, 그 시험의 파이썬 쓰레기를 바로 수거한다.

    위젯이 자기를 잡는 람다를 자식 신호에 연결하면 그 참조는 C++ 연결이 쥐고 있어 파이썬 GC가 순환을 끊지 못한다. 앱에서는
    패널이 창의 자식이라 창과 함께 지워지지만, 시험이 직접 만든 패널은 지우지 않으면 그래프·데이터와 함께 끝까지 남는다.
    그렇게 UI 시험 동안 파이썬 객체가 수백만 개로 늘면 전체 GC 한 번이 1초를 넘고, 그것이 뒤 시험의 측정 구간에 걸리면
    이벤트 루프 응답 시험이 실패했다(전체 실행에서만). 지운 창·패널의 쓰레기도 그 시험 끝에 수거해 뒤 시험에 떠넘기지 않는다.
    끝나지 않은 배경 작업(QThread)을 가진 위젯은 그대로 둔다(실행 중인 스레드를 지우면 Qt가 프로세스를 중단한다)."""
    app = QApplication.instance()
    before = list(app.topLevelWidgets()) if app is not None else []    # 래퍼를 붙잡아 두어 끝에서 같은 객체로 본다
    yield
    if QApplication.instance() is not None:
        _run_deferred_calls()
        _delete_new_top_level_widgets({id(w) for w in before})
        del before
        gc.collect()


def _run_deferred_calls() -> None:
    """시험에는 exec 루프가 없어 마지막 조작 뒤 미룬 호출(0초 타이머: 표 폭 맞춤·그래프 다시 그리기 등)이 아직 돌지 않았다.
    앱처럼 위젯이 살아 있을 때 먼저 돌린다 — 위젯을 지운 뒤에 돌면 지운 객체를 부르고(RuntimeError), 돌 때까지 PySide가 그
    함수(와 위젯·창의 파이썬 객체 전체)를 붙잡아 다음에 이벤트를 처리하는 시험까지 쌓인다."""
    QApplication.processEvents()


def _delete_new_top_level_widgets(old: set[int]) -> None:
    import shiboken6
    from PySide6.QtCore import QCoreApplication, QEvent, QThread

    left = [w for w in QApplication.topLevelWidgets() if id(w) not in old and w.parent() is None]
    for w in left:
        if shiboken6.isValid(w):
            w.close()       # 창(MainWindow)은 닫기 정리부터: 상태 조회 스레드를 멈추고, 배경 작업이 남으면 삭제를 미룬다
    for w in left:
        if shiboken6.isValid(w) and not any(t.isRunning() for t in w.findChildren(QThread)):
            w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.fixture(autouse=True)
def _isolated_user_settings(tmp_path, monkeypatch):
    """사용자 설정(최근 프로젝트 등)을 시험마다 임시 파일로(실제 %APPDATA% 설정을 건드리지 않음)."""
    monkeypatch.setenv("AP_PKG_MATFIT_SETTINGS", str(tmp_path / "user_settings.json"))


@pytest.fixture
def project(tmp_path):
    return make_project(tmp_path, budgets=BUDGETS)


@pytest.fixture
def pump(qapp) -> Callable[..., bool]:
    def _pump(cond: Callable[[], bool], timeout: float = 15.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            qapp.processEvents()
            if cond():
                return True
            time.sleep(0.01)
        qapp.processEvents()
        return cond()
    return _pump


@pytest.fixture
def make_window(qapp, project):
    from ap_pkg_matfit.ui.main_window import MainWindow

    made = []

    def _make(app=None, interval_ms: int = 50):
        w = MainWindow(app or project.app(), poll_interval_ms=interval_ms)
        made.append(w)
        w.show()
        return w

    yield _make
    import shiboken6
    from PySide6.QtCore import QCoreApplication, QEvent

    _run_deferred_calls()
    for w in made:
        if shiboken6.isValid(w):
            w.close()
    # 닫힌 창은 지연 삭제(WA_DeleteOnClose)된다. 앱은 이벤트 루프가 처리하지만 시험에는 exec 루프가 없어 여기서
    # 처리한다 — 안 하면 닫힌 창(페이지·그래프·타이머)이 숨은 채 다음 시험까지 남아 그리기를 계속한다.
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
