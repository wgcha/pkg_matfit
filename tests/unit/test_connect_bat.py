"""원클릭 배치(단계 20 A3 §10.1) 정적 검사: 여기서는 실행할 수 없어 형식과 부르는 명령만 확인한다 — install.bat·
run_gui.bat과 같은 인코딩(ASCII)·줄 끝(CRLF), 설치된 가상환경 Python, connect/disconnect 하위 명령, 승인 명령 없음.
매일 쓰는 `run_gemini.bat`(최근 프로젝트 연결 + 같은 창에서 gemini)은 gemini를 Python이 띄우므로 배치에 gemini가 없다."""
from __future__ import annotations

from pathlib import Path

import pytest

from ap_pkg_matfit import agent_connect as AC
from ap_pkg_matfit.cli import build_parser

ROOT = Path(__file__).resolve().parents[2]
BATS = ("connect_gemini.bat", "disconnect_gemini.bat")
RUN_BAT = "run_gemini.bat"


def _text(name: str) -> str:
    return (ROOT / name).read_bytes().decode("ascii")


@pytest.mark.parametrize("name", (*BATS, RUN_BAT))
def test_bat_matches_install_bat_encoding_and_line_endings(name):
    raw = (ROOT / name).read_bytes()
    ref = (ROOT / "install.bat").read_bytes()
    raw.decode("ascii")
    ref.decode("ascii")
    assert (b"\r\n" in ref) and raw.count(b"\n") == raw.count(b"\r\n") > 5
    assert raw.startswith(b"@echo off\r\n") and raw.endswith(b"\r\n")


@pytest.mark.parametrize("name", BATS)
def test_bat_uses_installed_venv_python_and_agent_commands(name):
    text = _text(name)
    assert 'set "PY=%~dp0.venv\\Scripts\\python.exe"' in text and 'if not exist "%PY%" goto need_install' in text
    code = [ln for ln in text.splitlines() if not ln.lower().startswith("rem")]
    assert "install.bat" in text and not any("approve" in ln.lower() for ln in code)
    sub = "connect" if name.startswith("connect") else "disconnect"
    line = next(ln for ln in text.splitlines() if "-m ap_pkg_matfit.cli agent" in ln)
    assert f"agent {sub} --client gemini --pick-project" in line
    if sub == "connect":
        assert "--check" in line and "--open-client" in line and "import ap_pkg_matfit, mcp" in text
    for ln in text.splitlines():
        if ln.lower().startswith("rem"):
            assert not any(c in ln for c in "<>|&"), ln


def test_bat_options_exist_in_cli_parser():
    """배치가 넘기는 옵션이 CLI에 있다(오타·이름 변경 방지)."""
    p = build_parser()
    for argv in (["agent", "connect", "--client", "gemini", "--pick-project", "--check", "--open-client",
                  "--mode", "operate", "--allow-shell"],
                 ["agent", "disconnect", "--client", "gemini", "--pick-project"]):
        args = p.parse_args(argv)
        assert args.pick_project and args.client == "gemini"


def _code_lines(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.strip() and not ln.lower().startswith("rem")]


def test_run_gemini_bat_matches_run_gui_bat_conventions():
    """run_gui.bat 짝: 같은 가상환경 Python 줄·설치 폴더로 이동, mcp까지 확인(없으면 connect_gemini.bat과 같은 안내)."""
    text, gui, conn = _text(RUN_BAT), _text("run_gui.bat"), _text("connect_gemini.bat")
    for line in ("setlocal", 'cd /d "%~dp0"', 'set "PY=%~dp0.venv\\Scripts\\python.exe"'):
        assert line in text.splitlines() and line in gui.splitlines()
    assert 'if not exist "%PY%" goto need_install' in text and '"%PY%" -c "import ap_pkg_matfit, mcp" >nul 2>&1' in text
    need = [ln for ln in conn.splitlines() if ln.startswith("echo") and ("install.bat" in ln or "[error]" in ln)]
    assert need and all(ln in text.splitlines() for ln in need)
    for ln in text.splitlines():
        if ln.lower().startswith("rem"):
            assert not any(c in ln for c in "<>|&%"), ln
    assert AC.RUN_BAT == RUN_BAT and RUN_BAT in conn and RUN_BAT in _text("disconnect_gemini.bat")


def test_run_gemini_bat_runs_connect_quietly_then_client_from_python():
    text = _text(RUN_BAT)
    code = _code_lines(text)
    (line,) = [ln for ln in code if "-m ap_pkg_matfit.cli" in ln]
    assert line == ('"%PY%" -m ap_pkg_matfit.cli agent connect --client gemini --recent-project --keep-mode --quiet '
                    '--require-client --run-client %*')
    assert "--check" not in line and "--pick-project" not in line and "--open-client" not in line
    assert not any("gemini" in ln.lower() and "ap_pkg_matfit" not in ln and not ln.startswith("echo") for ln in code)
    assert not any("approve" in ln.lower() for ln in code)
    i = code.index(line)
    assert code[i + 1:i + 3] == ["if errorlevel 1 goto fail", "exit /b 0"]   # 정상 종료면 pause 없음
    fail = code[code.index(":fail"):]
    assert fail == [":fail", "echo.", "pause", "exit /b 1"]


@pytest.mark.parametrize("extra", [[], ["--pick"], ["--project", "D:\\내 프로젝트"], ["--mode", "assist", "--allow-shell"],
                                   ["--no-allow-shell"]])
def test_run_gemini_bat_options_and_passthrough_exist_in_cli_parser(extra):
    line = next(ln for ln in _text(RUN_BAT).splitlines() if "-m ap_pkg_matfit.cli" in ln)
    argv = line.split()[3:-1] + extra                       # "%PY%" -m ap_pkg_matfit.cli … %*
    args = build_parser().parse_args(argv)
    assert (args.recent_project, args.keep_mode, args.quiet, args.require_client, args.run_client) == (True,) * 5
    assert args.pick_project is ("--pick" in extra) and args.check is False
    assert args.mode == (extra[1] if "--mode" in extra else None)
    assert args.allow_shell == ({"--allow-shell": True, "--no-allow-shell": False}.get(extra[-1]) if extra else None)
    assert args.project == (extra[1] if "--project" in extra else None)
