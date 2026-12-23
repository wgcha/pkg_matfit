"""단계 20 §10.6: `matfit agent connect --client codex|claude --workspace <설치 폴더>`가 쓴 설정 그대로 MCP 서버를 띄운다.

- Codex `.codex/config.toml`(tomllib로 읽은 command·args·cwd)·Claude `.mcp.json`(command·args, 작업 폴더 = 설치 폴더)로
  서버를 subprocess로 띄워 공식 SDK 클라이언트로 initialize·tools/list·`server_info`(client 이름)·`project_recent`(GUI
  최근 목록) 호출. `--check`(실제 서버 점검)·Codex 폴더 신뢰 점검(가짜 CODEX_HOME).
- `connect_codex.bat`·`connect_claude.bat`의 연결 줄을 그대로 subprocess 실행(cmd.exe 없이): 설치 폴더 연결 → 처음이면
  요약 + 실제 서버 점검(`--check-if-changed`) → 가짜 클라이언트를 설치 폴더에서 실행 → 종료 코드 전달, 프로젝트 폴더·
  GUI 최근 목록 불변.
- 실제 클라이언트 점검(선택, `MATFIT_REAL_CLIENTS=1`이고 PATH에 `codex`·`claude`가 있을 때만): 연결 뒤 `codex mcp list
  --json`(가짜 CODEX_HOME에 신뢰 항목)·`claude mcp get matfit`(가짜 HOME·CLAUDE_CONFIG_DIR)에 matfit 서버가 적힌 명령대로
  보인다. Codex 덤 허용 목록: 다른 MCP 서버·도구별 승인은 Codex가 읽고 연결도 받아들이며, `default_permissions`가 있으면
  Codex가 danger-full-access로 돌아 연결이 거절한다. CI에는 넣지 않는다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from ap_pkg_matfit.agent import TOOLSET_VERSION
from ap_pkg_matfit.agent.client_config import CLIENT_SPECS, toml_string
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.cli import main
from tests.fixtures.make_project import make_project, submit_and_run

pytest.importorskip("mcp")

import anyio  # noqa: E402
from mcp import ClientSession, StdioServerParameters, stdio_client  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
FULL = build_toolset()


@pytest.fixture(scope="module")
def setup(tmp_path_factory):
    """Mock 실행이 끝난 프로젝트 하나 + 설치 폴더 자리 + 사용자 설정(GUI 최근 목록 [a])."""
    base = tmp_path_factory.mktemp("codex claude 연결")             # 경로에 공백·한글
    fa = make_project(base / "프로젝트 A", budgets=(6, 4))
    run_a = submit_and_run(fa.app(), fa.recipe_path)
    install = base / "AP PKG MatFit 설치"
    install.mkdir()
    settings = base / "사용자 설정" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"recent_projects": [str(fa.root)]}, ensure_ascii=False), encoding="utf-8")
    env = {"APPDATA": str(base / "_appdata"), "AP_PKG_MATFIT_SETTINGS": str(settings),
           **{k: os.environ[k] for k in ("PYTHONPATH",) if k in os.environ}}
    return {"a": fa.root, "run_a": run_a, "install": install, "settings": settings, "user_dir": settings.parent,
            "env": env, "base": base}


@pytest.fixture
def cx(setup, monkeypatch):
    for k in ("APPDATA", "AP_PKG_MATFIT_SETTINGS"):
        monkeypatch.setenv(k, setup["env"][k])
    monkeypatch.setenv("CODEX_HOME", str(setup["base"] / "codex home"))
    return setup


def _connect_json(capsys, client, ws, *extra) -> dict:
    capsys.readouterr()
    code = main(["agent", "connect", "--client", client, "--workspace", str(ws), "--json", *extra])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert code == 0, out
    return out["data"]


def _entry(client: str, ws: Path) -> dict:
    if client == "codex":
        return tomllib.loads((ws / ".codex" / "config.toml").read_text(encoding="utf-8"))["mcp_servers"]["matfit"]
    return json.loads((ws / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["matfit"]


def _serve(entry: dict, cwd: str, env: dict, body):
    params = StdioServerParameters(command=entry["command"], args=list(entry["args"]), cwd=cwd, env=env)

    async def run():
        with anyio.fail_after(120):
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    init = await session.initialize()
                    return await body(session, init)

    return anyio.run(run)


async def _call(session, name, args=None) -> dict:
    res = await session.call_tool(name, args or {})
    (content,) = res.content
    env = json.loads(content.text)
    assert env["ok"] is (not res.is_error) and env["tool"] == name, env
    return env


@pytest.mark.parametrize("client", ["codex", "claude"])
def test_written_config_starts_program_wide_server(cx, capsys, client):
    ws, spec = cx["install"], CLIENT_SPECS[client]
    assert main(["agent", "disconnect", "--client", client, "--workspace", str(ws)]) == 0   # 시험 순서와 무관하게
    d = _connect_json(capsys, client, ws, "--check")
    assert d["check"] == {"tools": len(FULL), "toolset_version": TOOLSET_VERSION, "server": "matfit",
                          "protocol_version": d["check"]["protocol_version"]}
    assert d["changed"] is True and d["mode"] == "operate" and d["client"] == client
    assert d["client_trust"] == ("unknown" if client == "codex" else None)
    entry = _entry(client, ws)
    assert entry == d["server"] and "--project" not in entry["args"]
    assert Path(d["record_path"]) == cx["user_dir"] / "agent" / f"connect_{client}.json"
    cwd = entry.get("cwd", str(ws))                                             # Claude Code는 작업 폴더에서 띄운다
    assert cwd == str(ws)

    async def body(session, init):
        assert init.server_info.name == "matfit" and init.server_info.version == TOOLSET_VERSION
        listed = await session.list_tools()
        info = await _call(session, "server_info")
        recent = await _call(session, "project_recent")
        opened = await _call(session, "project_open", {"path": str(cx["a"])})
        digest = await _call(session, "result_run_digest", {"run_id": cx["run_a"]})
        return len(listed.tools), info["data"], recent["data"], opened["data"], digest["data"]

    n, info, recent, opened, digest = _serve(entry, cwd, cx["env"], body)
    assert n == len(FULL) and (info["client"], info["mode"], info["project_root"]) == (spec.client_name, "operate", None)
    assert [r["path"] for r in recent["projects"]] == [str(cx["a"])]
    assert opened["project_root"] == str(cx["a"]) and digest["run_id"] == cx["run_a"]
    assert json.loads(cx["settings"].read_text(encoding="utf-8"))["recent_projects"] == [str(cx["a"])]
    again = _connect_json(capsys, client, ws)
    assert again["changed"] is False and again["backup_path"] is None


def test_codex_check_reads_trust_from_codex_home(cx, capsys):
    ws = cx["install"]
    home = cx["base"] / "codex home"
    home.mkdir(exist_ok=True)
    cfg = home / "config.toml"
    cfg.write_text(f'[projects.{toml_string(str(ws))}]\ntrust_level = "trusted"\n', encoding="utf-8")
    raw = cfg.read_bytes()
    try:
        assert _connect_json(capsys, "codex", ws, "--check")["client_trust"] == "trusted"
        assert cfg.read_bytes() == raw                                          # 사용자 Codex 설정은 읽기만
    finally:
        cfg.unlink()


def _bat_argv(name: str, install: Path) -> list[str]:
    """배치의 연결 줄을 이 OS의 argv로("%PY%" → 이 Python, `"%~dp0."` → 설치 폴더 + `.`, 끝의 %*는 뺌)."""
    text = (ROOT / name).read_bytes().decode("ascii")
    line = next(ln.strip() for ln in text.splitlines() if "-m ap_pkg_matfit.cli" in ln)
    head, *rest = line.split()
    assert head == '"%PY%"' and rest[-1] == "%*" and '"%~dp0."' in rest
    return [sys.executable, *(os.path.join(str(install), ".") if a == '"%~dp0."' else a for a in rest[:-1])]


def _fake_client(bin_dir: Path, command: str) -> None:
    """가짜 클라이언트: 작업 폴더를 MATFIT_FAKE_OUT 파일에 쓰고 종료 코드 7. Windows는 npm처럼 .cmd."""
    bin_dir.mkdir(exist_ok=True)
    code = "import os; open(os.environ['MATFIT_FAKE_OUT'], 'w', encoding='utf-8').write(os.getcwd())"
    if os.name == "nt":
        (bin_dir / f"{command}.cmd").write_bytes(f'@"%MATFIT_FAKE_PY%" -c "{code}"\r\n@exit /b 7\r\n'.encode("ascii"))
    else:
        exe = bin_dir / command
        exe.write_text(f'#!/bin/sh\n"$MATFIT_FAKE_PY" -c "{code}"\nexit 7\n', encoding="utf-8")
        exe.chmod(0o755)


def _tree(root: Path) -> dict:
    return {str(p.relative_to(root)): p.stat().st_size for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.mark.parametrize("client", ["codex", "claude"])
def test_connect_bat_flow_runs_client_in_install_folder(cx, capsys, tmp_path, client):
    ws, spec = cx["install"], CLIENT_SPECS[client]
    _connect_json(capsys, client, ws, "--mode", "assist")
    _fake_client(tmp_path / "bin", client)
    out_file = tmp_path / "cwd.txt"
    run_env = {**os.environ, **cx["env"], "PATH": str(tmp_path / "bin"), "MATFIT_FAKE_PY": sys.executable,
               "MATFIT_FAKE_OUT": str(out_file), "PYTHONIOENCODING": "utf-8", "CODEX_HOME": str(tmp_path / "ch"),
               "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), str(ROOT)])}
    recent_before = cx["settings"].read_bytes()
    project_before = _tree(cx["a"])
    argv = _bat_argv(spec.connect_bat, ws)
    first = subprocess.run([*argv, "--mode", "read_only"], cwd=ws, env=run_env, capture_output=True, text=True,
                           encoding="utf-8", timeout=240)                  # 모드 변경 → 요약 + 실제 서버 점검
    assert first.returncode == 7, first.stderr
    lines = first.stdout.splitlines()
    assert lines[0].startswith(f"{spec.display}를 이 폴더에 연결했습니다(프로그램 단위): "), first.stdout
    assert "연결 모드 읽기만(read_only, 최고 등급 읽기 R0)" in lines[1]
    assert lines[3] == f"  점검: MCP 서버 시작·도구 {len(FULL)}개 확인(toolset {TOOLSET_VERSION})"
    assert f"{spec.display}를 엽니다 — 작업 폴더: {ws}, 연결 모드 읽기만(read_only)" in lines
    assert "점검합니다" in first.stderr and "종료 코드 7" in first.stderr
    assert os.path.samefile(out_file.read_text(encoding="utf-8"), ws)        # 작업 폴더 = 설치 폴더
    out_file.unlink()
    done = subprocess.run(argv, cwd=tmp_path, env=run_env, capture_output=True, text=True, encoding="utf-8",
                          timeout=180)                                      # 바뀐 것 없음 → 요약·점검 없음
    assert done.returncode == 7 and len(done.stdout.splitlines()) == 2, done.stdout
    assert "점검" not in done.stderr and os.path.samefile(out_file.read_text(encoding="utf-8"), ws)
    assert _entry(client, ws)["args"][4] == "read_only"
    assert cx["settings"].read_bytes() == recent_before and _tree(cx["a"]) == project_before
    assert not (tmp_path / spec.settings_rel).exists()
    empty = tmp_path / "empty"
    empty.mkdir()
    out_file.unlink()
    miss = subprocess.run(argv, cwd=ws, env={**run_env, "PATH": str(empty)}, capture_output=True, text=True,
                          encoding="utf-8", timeout=180)
    assert miss.returncode == 4 and spec.install_url in miss.stderr and miss.stdout == ""
    assert not out_file.exists()


# ---------------------------------------------------------------- 실제 클라이언트(선택)

REAL = os.environ.get("MATFIT_REAL_CLIENTS") == "1"


def _real(command: str) -> str:
    if not REAL:
        pytest.skip("실제 클라이언트 점검은 MATFIT_REAL_CLIENTS=1일 때만")
    exe = shutil.which(command)
    if exe is None:
        pytest.skip(f"{command}가 PATH에 없음")
    return exe


def _quiet_env(home: Path, cx: dict) -> dict:
    return {**os.environ, **cx["env"], "HOME": str(home), "USERPROFILE": str(home),
            "DISABLE_AUTOUPDATER": "1", "DISABLE_TELEMETRY": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}


def test_real_codex_lists_matfit_server_as_written(cx, capsys, tmp_path):
    exe = _real("codex")
    ws = cx["install"]
    _connect_json(capsys, "codex", ws, "--mode", "operate")
    entry = _entry("codex", ws)
    home = tmp_path / "home"
    codex_home = home / ".codex"
    codex_home.mkdir(parents=True)
    env = {**_quiet_env(home, cx), "CODEX_HOME": str(codex_home)}
    listed = subprocess.run([exe, "mcp", "list", "--json"], cwd=ws, env=env, capture_output=True, text=True,
                            encoding="utf-8", timeout=120)
    assert listed.returncode == 0, listed.stderr
    assert all(s["name"] != "matfit" for s in json.loads(listed.stdout))      # 신뢰 전에는 작업 폴더 설정을 읽지 않음
    (codex_home / "config.toml").write_text(f'[projects.{toml_string(str(ws))}]\ntrust_level = "trusted"\n',
                                            encoding="utf-8")
    listed = subprocess.run([exe, "mcp", "list", "--json"], cwd=ws, env=env, capture_output=True, text=True,
                            encoding="utf-8", timeout=120)
    assert listed.returncode == 0, listed.stderr
    (server,) = [s for s in json.loads(listed.stdout) if s["name"] == "matfit"]
    t = server["transport"]
    assert (t["type"], t["command"], t["args"], t["cwd"]) == ("stdio", entry["command"], entry["args"], entry["cwd"])
    assert server["enabled"] is True and server["startup_timeout_sec"] == 60 and server["tool_timeout_sec"] == 600
    assert t["env_vars"] == entry["env_vars"]
    capsys.readouterr()
    assert main(["agent", "connect", "--client", "codex", "--workspace", str(ws), "--check", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["client_trust"] == "unknown"   # 이 시험의 CODEX_HOME은 따로


def test_real_codex_reads_allowed_extras_and_connect_refuses_the_rest(cx, capsys, tmp_path):
    """덤 허용 목록(§10.6 메모 보완 2026-12-23): 다른 MCP 서버·도구별 승인은 Codex가 읽고 연결도 받아들인다; 최상위
    `default_permissions = ":danger-full-access"`는 Codex가 실제로 그 샌드박스로 돌게 하므로 연결이 거절한다(종료 5)."""
    exe = _real("codex")
    ws = cx["install"]
    _connect_json(capsys, "codex", ws, "--mode", "operate")
    cfg = ws / ".codex" / "config.toml"
    original = cfg.read_bytes()
    home = tmp_path / "home"
    codex_home = home / ".codex"
    codex_home.mkdir(parents=True)
    (codex_home / "config.toml").write_text(f'[projects.{toml_string(str(ws))}]\ntrust_level = "trusted"\n',
                                            encoding="utf-8")
    env = {**_quiet_env(home, cx), "CODEX_HOME": str(codex_home)}
    try:
        cfg.write_bytes(original + b'\n[mcp_servers.matfit.tools.result_run_digest]\napproval_mode = "approve"\n'
                        b'output_token_limit = 20000\n\n[mcp_servers.other]\ncommand = "node"\nargs = ["x.js"]\n')
        assert _connect_json(capsys, "codex", ws, "--mode", "operate")["codex_file"] == "ours_with_extras"
        listed = subprocess.run([exe, "mcp", "list", "--json"], cwd=ws, env=env, capture_output=True, text=True,
                                encoding="utf-8", timeout=120)
        assert listed.returncode == 0, listed.stderr
        assert sorted(s["name"] for s in json.loads(listed.stdout)) == ["matfit", "other"]
        text = original.decode("utf-8").replace(
            'sandbox_mode = "read-only"\n', 'default_permissions = ":danger-full-access"\nsandbox_mode = "read-only"\n')
        cfg.write_text(text, encoding="utf-8")
        shown = subprocess.run([exe, "debug", "prompt-input", "hi"], cwd=ws, env=env, capture_output=True, text=True,
                               encoding="utf-8", timeout=180)
        assert shown.returncode == 0, shown.stderr
        assert "`sandbox_mode` is `danger-full-access`" in shown.stdout                  # Codex는 그 권한으로 돎
        capsys.readouterr()
        assert main(["agent", "connect", "--client", "codex", "--workspace", str(ws), "--json"]) == 5
        err = json.loads(capsys.readouterr().out)["error"]
        assert [i["path"] for i in err["issues"]] == [".codex/config.toml:default_permissions"]
    finally:
        cfg.write_bytes(original)


def test_real_claude_shows_matfit_project_server_as_written(cx, capsys, tmp_path):
    exe = _real("claude")
    ws = cx["install"]
    _connect_json(capsys, "claude", ws, "--mode", "operate")
    entry = _entry("claude", ws)
    home = tmp_path / "home"
    home.mkdir()
    env = {**_quiet_env(home, cx), "CLAUDE_CONFIG_DIR": str(home / ".claude")}
    got = subprocess.run([exe, "mcp", "get", "matfit"], cwd=ws, env=env, capture_output=True, text=True,
                         encoding="utf-8", timeout=180)
    assert got.returncode == 0, got.stderr
    text = got.stdout
    assert "Project config" in text and "stdio" in text, text
    assert f"Command: {entry['command']}" in text and f"Args: {' '.join(entry['args'])}" in text
