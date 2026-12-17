"""원클릭 배치(단계 20 A3 §10.1) 정적 검사: 여기서는 실행할 수 없어 형식과 부르는 명령만 확인한다 — install.bat·
run_gui.bat과 같은 인코딩(ASCII)·줄 끝(CRLF), 설치된 가상환경 Python, connect/disconnect 하위 명령, 승인 명령 없음.
연결이 프로젝트 폴더에 쓰는 실행 배치(`matfit_gemini.bat`)도 같은 형식과 괄호 덩어리 구조를 확인한다."""
from __future__ import annotations

from pathlib import Path

import pytest

from ap_pkg_matfit import agent_connect as AC
from ap_pkg_matfit.cli import build_parser

ROOT = Path(__file__).resolve().parents[2]
BATS = ("connect_gemini.bat", "disconnect_gemini.bat")


def _text(name: str) -> str:
    return (ROOT / name).read_bytes().decode("ascii")


@pytest.mark.parametrize("name", BATS)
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


def test_connect_bat_mentions_project_launcher():
    text = _text("connect_gemini.bat")
    assert AC.LAUNCHER_NAME in text and "--open-client" in text


@pytest.mark.parametrize("python", [r"C:\MatFit\.venv\Scripts\python.exe",
                                    r"C:\R&D 100%\Program Files (x86)\.venv\Scripts\python.exe"])
@pytest.mark.parametrize("mode,shell", [("operate", False), ("assist", True)])
def test_generated_launcher_format_and_block(python, mode, shell):
    """연결이 쓰는 실행 배치: ASCII·CRLF, rem 줄에 특수 문자 없음, 연결 명령 뒤는 goto 없는 괄호 한 덩어리
    (실행 중 연결이 이 파일을 다시 써도 cmd는 이미 읽은 덩어리를 실행), 덩어리 안 경로는 따옴표 안에만."""
    raw = AC.launcher_bytes(python, mode, shell)
    text = raw.decode("ascii")
    assert raw.startswith(b"@echo off\r\n") and raw.endswith(b"\r\n") and raw.count(b"\n") == raw.count(b"\r\n")
    lines = text.split("\r\n")
    assert lines[1].startswith(AC.LAUNCHER_MARKER) and lines[7] == "setlocal"
    for ln in lines:
        if ln.lower().startswith("rem"):
            assert not any(c in ln for c in "<>|&"), ln
    assert f'set "PY={python.replace("%", "%%")}"' in lines
    start = lines.index("(")
    end = lines.index(")")
    block = lines[start + 1:end]
    assert "-m ap_pkg_matfit.cli agent connect" in block[0] and block[-1].strip() == "exit /b"
    assert not any("goto" in ln.lower() or ln.lstrip().startswith(":") for ln in block)
    assert sum(ln.count("(") - ln.count(")") for ln in block) == 0
    assert "  call gemini" in block and not any("approve" in ln.lower() for ln in lines)
    assert all(ln.startswith(":") or not ln.strip() or ln.startswith(("echo", "goto", "pause", "exit"))
               for ln in lines[end + 1:])
    for label in ("no_python", "no_folder", "fail"):
        assert f":{label}" in lines
