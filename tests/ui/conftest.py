from __future__ import annotations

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

    for w in made:
        if shiboken6.isValid(w):
            w.close()
    # 닫힌 창은 지연 삭제(WA_DeleteOnClose)된다. 앱은 이벤트 루프가 처리하지만 시험에는 exec 루프가 없어 여기서
    # 처리한다 — 안 하면 닫힌 창(페이지·그래프·타이머)이 숨은 채 다음 시험까지 남아 그리기를 계속한다.
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
