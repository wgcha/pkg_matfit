"""원클릭 배치(단계 20 A3 §10.1) 정적 검사: 여기서는 실행할 수 없어 형식과 부르는 명령만 확인한다 — install.bat·
run_gui.bat과 같은 인코딩(ASCII)·줄 끝(CRLF), 설치된 가상환경 Python, connect/disconnect 하위 명령, 승인 명령 없음.
매일 쓰는 파일은 `connect_gemini.bat` 하나다(최근 프로젝트 연결 + 같은 창에서 gemini, 폴더 선택 없음; 사용자 의견
2026-12-17 "제미나이 연결배치 하니까 왜 폴더 고르는거야"). gemini는 Python이 띄우므로 배치에 gemini가 없다.
`run_gemini.bat`은 없앴다(두 파일 → 하나)."""
from __future__ import annotations

from pathlib import Path

import pytest

from ap_pkg_matfit import agent_connect as AC
from ap_pkg_matfit.cli import build_parser

ROOT = Path(__file__).resolve().parents[2]
CONNECT, DISCONNECT = "connect_gemini.bat", "disconnect_gemini.bat"
BATS = (CONNECT, DISCONNECT)
CONNECT_LINE = ('"%PY%" -m ap_pkg_matfit.cli agent connect --client gemini --recent-project --keep-mode --quiet '
                '--check-if-changed --require-client --run-client %*')
DISCONNECT_LINE = '"%PY%" -m ap_pkg_matfit.cli agent disconnect --client gemini --recent-project %*'


def _text(name: str) -> str:
    return (ROOT / name).read_bytes().decode("ascii")


def _code_lines(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.strip() and not ln.lower().startswith("rem")]


@pytest.mark.parametrize("name", BATS)
def test_bat_matches_install_bat_encoding_and_line_endings(name):
    raw = (ROOT / name).read_bytes()
    ref = (ROOT / "install.bat").read_bytes()
    raw.decode("ascii")
    ref.decode("ascii")
    assert (b"\r\n" in ref) and raw.count(b"\n") == raw.count(b"\r\n") > 5
    assert raw.startswith(b"@echo off\r\n") and raw.endswith(b"\r\n")


def test_run_gemini_bat_is_gone_and_nothing_points_to_it():
    """한 파일로 합쳤다: run_gemini.bat이 없고, 배치·패키지 안내·README 어디에서도 가리키지 않는다."""
    assert not (ROOT / "run_gemini.bat").exists() and not hasattr(AC, "RUN_BAT")
    for name in (*BATS, "install.bat", "run_gui.bat", "README.md"):
        assert "run_gemini" not in (ROOT / name).read_text(encoding="utf-8"), name
    src = ROOT / "src" / "ap_pkg_matfit"
    assert not [p for p in src.rglob("*.py") if "run_gemini" in p.read_text(encoding="utf-8")]
    assert (AC.CONNECT_BAT, AC.DISCONNECT_BAT) == BATS


@pytest.mark.parametrize("name", BATS)
def test_bat_matches_run_gui_bat_conventions(name):
    """run_gui.bat 짝: 같은 가상환경 Python 줄·설치 폴더로 이동, 설치 확인(없으면 install.bat 안내), 승인 명령 없음,
    rem 줄에 cmd 특수 문자 없음."""
    text, gui = _text(name), _text("run_gui.bat")
    for line in ("setlocal", 'cd /d "%~dp0"', 'set "PY=%~dp0.venv\\Scripts\\python.exe"'):
        assert line in text.splitlines() and line in gui.splitlines()
    assert 'if not exist "%PY%" goto need_install' in text and "install.bat" in text
    imports = "import ap_pkg_matfit, mcp" if name == CONNECT else "import ap_pkg_matfit"
    assert f'"%PY%" -c "{imports}" >nul 2>&1' in text
    code = _code_lines(text)
    assert not any("approve" in ln.lower() for ln in code)
    assert not any("gemini" in ln.lower() and "ap_pkg_matfit" not in ln and not ln.startswith("echo") for ln in code)
    for ln in text.splitlines():
        if ln.lower().startswith("rem"):
            assert not any(c in ln for c in "<>|&%"), ln


def test_connect_bat_connects_recent_project_and_runs_client_without_folder_dialog():
    """매일 쓰는 한 파일: 최근 프로젝트(창 없음)·기록된 모드·조용히(바뀌면 요약 + 점검)·같은 창에서 gemini."""
    code = _code_lines(_text(CONNECT))
    (line,) = [ln for ln in code if "-m ap_pkg_matfit.cli" in ln]
    assert line == CONNECT_LINE
    assert "--pick-project" not in line and "--open-client" not in line and " --check " not in line
    i = code.index(line)
    assert code[i + 1:i + 3] == ["if errorlevel 1 goto fail", "exit /b 0"]   # 정상 종료면 pause 없이 창이 닫힘
    assert code[code.index(":fail"):] == [":fail", "echo.", "pause", "exit /b 1"]


def test_disconnect_bat_uses_same_project_rule_and_pauses():
    code = _code_lines(_text(DISCONNECT))
    (line,) = [ln for ln in code if "-m ap_pkg_matfit.cli" in ln]
    assert line == DISCONNECT_LINE and "--pick-project" not in line
    i = code.index(line)
    assert code[i + 1:i + 5] == ["if errorlevel 1 goto fail", "echo.", "pause", "exit /b 0"]   # 결과를 읽게 멈춤
    assert code[code.index(":fail"):] == [":fail", "echo.", "pause", "exit /b 1"]


def _argv(line: str) -> list[str]:
    head, *rest = line.split()                              # "%PY%" -m ap_pkg_matfit.cli … %*
    assert head == '"%PY%"' and rest[:2] == ["-m", "ap_pkg_matfit.cli"] and rest[-1] == "%*"
    return rest[2:-1]


@pytest.mark.parametrize("extra", [[], ["--pick"], ["--project", "D:\\내 프로젝트"], ["--mode", "assist", "--allow-shell"],
                                   ["--no-allow-shell"], ["--check"]])
def test_connect_bat_options_and_passthrough_exist_in_cli_parser(extra):
    args = build_parser().parse_args(_argv(CONNECT_LINE) + extra)
    assert (args.recent_project, args.keep_mode, args.quiet, args.check_if_changed, args.require_client,
            args.run_client) == (True,) * 6
    assert args.pick_project is ("--pick" in extra) and args.check is ("--check" in extra)
    assert args.open_client is False and args.mode == (extra[1] if "--mode" in extra else None)
    shell = {"--allow-shell": True, "--no-allow-shell": False}
    assert args.allow_shell == (shell.get(extra[-1]) if extra else None)
    assert args.project == (extra[1] if "--project" in extra else None)


@pytest.mark.parametrize("extra", [[], ["--pick"], ["--project", "D:\\내 프로젝트"]])
def test_disconnect_bat_options_and_passthrough_exist_in_cli_parser(extra):
    args = build_parser().parse_args(_argv(DISCONNECT_LINE) + extra)
    assert args.client == "gemini" and args.recent_project is True and args.pick_project is ("--pick" in extra)
    assert args.project == (extra[1] if "--project" in extra else None)


def test_cli_keeps_folder_dialog_and_open_client_flags():
    """배치에서는 더 쓰지 않지만 CLI 옵션은 추가만(§10): --pick-project·--open-client·--check는 그대로 받는다."""
    p = build_parser()
    args = p.parse_args(["agent", "connect", "--client", "gemini", "--pick-project", "--check", "--open-client",
                         "--mode", "operate", "--allow-shell"])
    assert args.pick_project and args.check and args.open_client and not args.check_if_changed
    assert p.parse_args(["agent", "disconnect", "--client", "gemini", "--pick-project"]).pick_project
