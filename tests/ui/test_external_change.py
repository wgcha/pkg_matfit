"""GUI 외부 변경 감지(단계 20 A2 §9.6.3, 최소): 다른 프로세스가 project.json을 바꾸면 상태 표시줄 알림 + [다시 읽기]
(누르면 기존 다시 읽기 훅), 이 창의 저장은 알리지 않는다, 2 s 타이머는 창을 닫으면 멈춘다."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from ap_pkg_matfit.ui.main_window import (EXTERNAL_CHANGE_MESSAGE, EXTERNAL_CHECK_MS, EXTERNAL_RELOAD_HOOKS,
                                          EXTERNAL_RELOADED_MESSAGE)

SRC = str(Path(__file__).resolve().parents[2] / "src")

_CHANGE = """
import sys
from pathlib import Path
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
app = build_app(Path(sys.argv[1]), "mock_test", AppOverrides(launch_worker=False, lock_label="mcp"))
app.project_service.set_case_loads(["bend_a_front"], velocity=float(sys.argv[2]))
"""


def _change_in_other_process(root: Path, velocity: float) -> None:
    env = {**os.environ, "PYTHONPATH": SRC + os.pathsep + os.environ.get("PYTHONPATH", "")}
    subprocess.run([sys.executable, "-c", _CHANGE, str(root), str(velocity)], check=True, env=env, timeout=120)


def test_external_change_shows_reload_and_own_save_does_not(make_window, project, monkeypatch):
    win = make_window()
    assert win._external_timer.isActive() and win._external_timer.interval() == EXTERNAL_CHECK_MS == 2000
    assert not win.check_external_change() and not win.reload_button.isVisible()
    win.app.project_service.set_case_loads(["bend_a_rear"], velocity=111.0)      # 이 창의 저장
    assert not win.check_external_change() and not win.external_changed
    assert win.statusBar().currentMessage() != EXTERNAL_CHANGE_MESSAGE
    _change_in_other_process(project.root, 222.0)
    assert win.check_external_change() and win.external_changed
    assert win.statusBar().currentMessage() == EXTERNAL_CHANGE_MESSAGE and win.reload_button.isVisible()
    assert not win.check_external_change()           # 같은 변경은 한 번만 알린다
    called = []
    for key, name in EXTERNAL_RELOAD_HOOKS:
        monkeypatch.setattr(win.pages[key], name, lambda k=key, n=name: called.append((k, n)))
    win.reload_button.click()
    assert called == list(EXTERNAL_RELOAD_HOOKS)
    assert not win.reload_button.isVisible() and not win.external_changed
    assert win.statusBar().currentMessage() == EXTERNAL_RELOADED_MESSAGE
    assert not win.check_external_change()
    timer = win._external_timer
    win.close()                                      # 닫기 정리(shutdown)가 타이머를 멈춘다
    assert not timer.isActive()


def test_reload_hooks_exist_on_pages(make_window):
    win = make_window()
    for key, name in EXTERNAL_RELOAD_HOOKS:
        assert callable(getattr(win.pages[key], name))
