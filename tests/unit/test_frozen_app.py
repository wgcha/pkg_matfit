"""설치본(exe)에서만 다른 동작(계약 deploy-installer): 콘솔 exe 찾기, 외부 프로그램 환경, 업데이트 신호, 코드 지문."""
from __future__ import annotations

import os
import sys

import pytest

from ap_pkg_matfit import agent_connect as AC
from ap_pkg_matfit.agent.client_config import server_args
from ap_pkg_matfit.infrastructure.execution import frozen_app as F
from ap_pkg_matfit.infrastructure.execution import local_worker as LW


@pytest.fixture
def installed(monkeypatch, tmp_path):
    """설치 폴더 흉내: exe 둘과 `_internal`. 지금 프로세스는 GUI exe."""
    app = tmp_path / "app"
    (app / "_internal").mkdir(parents=True)
    for name in (F.GUI_EXE, F.CLI_EXE):
        (app / name).write_bytes(name.encode())
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(app / "_internal"), raising=False)
    monkeypatch.setattr(sys, "executable", str(app / F.GUI_EXE))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    return app


def test_nothing_changes_when_running_from_source(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    stop = F.local_data_dir() / F.STOP_FILE
    stop.parent.mkdir(parents=True)
    stop.write_text("setup", encoding="ascii")
    assert not F.is_frozen() and not F.update_waiting()
    env = {"PATH": "a", "QT_PLUGIN_PATH": "b", "_PYI_X": "c"}
    assert F.external_env(env) == env and F.external_env(env) is not env
    with F.external_dll_search():
        pass
    F.mark_running("gui")
    assert F._mutex_handles == []


def test_gui_and_cli_exe_share_one_code_id(installed, monkeypatch):
    """지문이 다르면 창에서 실행을 낼 때마다 worker를 새로 띄운다."""
    gui = LW.current_code_id()
    monkeypatch.setattr(sys, "executable", str(installed / F.CLI_EXE))
    assert LW.current_code_id() == gui != "unknown"
    (installed / F.CLI_EXE).write_bytes(b"next version")
    assert LW.current_code_id() != gui


def test_external_programs_do_not_see_bundled_libraries(installed):
    internal = str(installed / "_internal")
    env = {"PATH": os.pathsep.join([internal, os.path.join(internal, "PySide6"), "/usr/bin", f"{internal}_other"]),
           "QT_PLUGIN_PATH": os.path.join(internal, "PySide6", "plugins"), "QML2_IMPORT_PATH": "/user/qml",
           "_PYI_ARCHIVE_FILE": "x", "HOME": "/home/u"}
    assert F.external_env(env) == {"PATH": os.pathsep.join(["/usr/bin", f"{internal}_other"]),
                                   "QML2_IMPORT_PATH": "/user/qml", "HOME": "/home/u"}


def test_worker_stops_only_for_a_request_made_after_it_started(installed, monkeypatch):
    stop = F.local_data_dir() / F.STOP_FILE
    assert not F.update_waiting()
    stop.parent.mkdir(parents=True)
    stop.write_text("setup", encoding="ascii")
    os.utime(stop, (F._STARTED + 5, F._STARTED + 5))
    assert F.update_waiting()
    os.utime(stop, (F._STARTED - 5, F._STARTED - 5))     # 지난 설치가 남긴 파일
    assert not F.update_waiting()


@pytest.mark.parametrize("args, kind", [([], "gui"), (["gui", "--project", "p"], "gui"), (["worker", "--once"], "worker"),
                                        (["mcp"], "mcp"), (["run", "status", "R"], "cli"), (["--help"], "cli")])
def test_run_kind(args, kind):
    assert F.run_kind(args) == kind


def test_gemini_entry_uses_the_installed_exe(installed, tmp_path):
    data = AC.connect_gemini(tmp_path, "operate", record_dir=tmp_path / "rec", which=lambda n: None)
    assert data["server"]["command"] == str(installed / F.CLI_EXE)
    assert data["server"]["args"] == ["mcp", "--mode", "operate", "--client-name", "gemini-cli"]
    assert server_args(None, "operate", frozen=True) == ["mcp", "--mode", "operate"]
