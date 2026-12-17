"""원클릭 배치(단계 20 A3 §10.1) 정적 검사: 여기서는 실행할 수 없어 형식과 부르는 명령만 확인한다 — install.bat·
run_gui.bat과 같은 인코딩(ASCII)·줄 끝(CRLF), 설치된 가상환경 Python, connect/disconnect 하위 명령, 승인 명령 없음."""
from __future__ import annotations

from pathlib import Path

import pytest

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
