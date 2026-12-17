"""Gemini CLI 원클릭 연결(단계 20 A3 §10.1): `<project>/.gemini/settings.json` 병합·백업·멱등·해제 규칙,
JSON이 아닌 설정 거부, `--allow-shell`, 사용자의 원래 exclude 항목 보존, 공백·한글 경로, 승인 명령 없음,
connect_gemini.bat 흐름(최근 프로젝트·폴더 선택 대체·`--keep-mode`·`--run-client` 같은 창 실행·`--quiet` 요약·
`--check-if-changed`·`--require-client`), disconnect_gemini.bat(같은 프로젝트 규칙·해제한 프로젝트 표시),
프로젝트 폴더에는 `.gemini/`·`agent/` 밖에 쓰지 않음."""
from __future__ import annotations

import json
import signal
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from ap_pkg_matfit import agent_connect as AC
from ap_pkg_matfit.agent.client_config import (
    GEMINI_RECORD_REL, GEMINI_SHELL_WRITE_TOOLS, SERVER_KEY, merge_gemini, parse_settings, server_entry,
    unmerge_gemini,
)
from ap_pkg_matfit.cli import main
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

ROOT = Path(__file__).resolve().parents[2]
PY = "/opt/py/bin/python"
T1 = datetime(2026, 12, 16, 10, 0, 0)
T2 = datetime(2026, 12, 16, 10, 0, 5)
NO_GEMINI = {"which": lambda name: None}


def _settings(root: Path) -> Path:
    return root / ".gemini" / "settings.json"


def _read(root: Path) -> dict:
    return json.loads(_settings(root).read_text(encoding="utf-8"))


def _write(root: Path, data: object) -> bytes:
    p = _settings(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    raw = (data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2)).encode("utf-8")
    p.write_bytes(raw)
    return raw


def _backups(root: Path) -> list[Path]:
    return sorted(_settings(root).parent.glob("settings.json.bak-*"))


def _connect(root: Path, **kw):
    return AC.connect_gemini(root, kw.pop("mode", "assist"), python=PY, now=kw.pop("now", T1), **NO_GEMINI, **kw)


def test_empty_folder_creates_project_settings_and_record(tmp_path):
    d = _connect(tmp_path)
    s = _read(tmp_path)
    entry = s["mcpServers"][SERVER_KEY]
    assert entry == server_entry(PY, str(tmp_path), "assist")
    assert entry["args"] == ["-m", "ap_pkg_matfit.cli", "mcp", "--project", str(tmp_path), "--mode", "assist",
                             "--client-name", "gemini-cli"]
    assert (entry["cwd"], entry["timeout"], entry["trust"]) == (str(tmp_path), 600000, False)
    assert s["tools"]["exclude"] == list(GEMINI_SHELL_WRITE_TOOLS)
    assert d["changed"] is True and d["backup_path"] is None and d["check"] is None and d["mode"] == "assist"
    assert sorted(d["excluded_builtin"]) == sorted(GEMINI_SHELL_WRITE_TOOLS) and d["next"]
    rec = json.loads((tmp_path / GEMINI_RECORD_REL).read_text(encoding="utf-8"))
    assert rec["server"] == entry and sorted(rec["excluded_builtin"]) == sorted(GEMINI_SHELL_WRITE_TOOLS)
    assert {"time_utc", "matfit_version", "toolset_version", "mode"} <= set(rec)
    assert not _backups(tmp_path)


def test_existing_file_keeps_other_servers_and_keys_and_backs_up(tmp_path):
    original = {"theme": "GitHub", "mcpServers": {"other": {"command": "node", "args": ["x.js"]}},
                "tools": {"exclude": ["web_fetch"], "core": ["read_file"]}, "general": {"vimMode": True}}
    raw = _write(tmp_path, original)
    d = _connect(tmp_path)
    s = _read(tmp_path)
    assert s["theme"] == "GitHub" and s["general"] == {"vimMode": True}
    assert s["mcpServers"]["other"] == original["mcpServers"]["other"] and SERVER_KEY in s["mcpServers"]
    assert s["tools"]["core"] == ["read_file"]
    assert s["tools"]["exclude"] == ["web_fetch", *GEMINI_SHELL_WRITE_TOOLS]
    (bak,) = _backups(tmp_path)
    assert bak.name == "settings.json.bak-20261216-100000" and bak.read_bytes() == raw
    assert d["backup_path"] == str(bak)


def test_updates_existing_matfit_entry(tmp_path):
    _write(tmp_path, {"mcpServers": {SERVER_KEY: {"command": "old-python", "args": ["old"]}}})
    d = _connect(tmp_path, mode="operate")
    entry = _read(tmp_path)["mcpServers"][SERVER_KEY]
    assert d["changed"] and entry["command"] == PY and entry["args"][-3:] == ["operate", "--client-name", "gemini-cli"]
    assert len(_backups(tmp_path)) == 1


def test_second_run_is_idempotent_without_write_or_backup(tmp_path):
    _write(tmp_path, {"mcpServers": {"other": {"command": "x"}}})
    _connect(tmp_path)
    before = _settings(tmp_path).read_bytes()
    rec_before = (tmp_path / GEMINI_RECORD_REL).read_bytes()
    n_backups = len(_backups(tmp_path))
    d = _connect(tmp_path, now=T2)
    assert d["changed"] is False and d["backup_path"] is None
    assert _settings(tmp_path).read_bytes() == before and len(_backups(tmp_path)) == n_backups == 1
    assert (tmp_path / GEMINI_RECORD_REL).read_bytes() == rec_before


def test_non_json_settings_is_left_unchanged_with_manual_snippet(tmp_path):
    raw = _write(tmp_path, '{\n  // 주석이 있는 Gemini 설정\n  "theme": "x",\n}\n')
    with pytest.raises(MatfitError) as e:
        _connect(tmp_path)
    assert e.value.code == ErrorCode.INVALID_INPUT
    snippet = json.loads(dict(e.value.detail)["manual_snippet"])
    assert snippet["mcpServers"][SERVER_KEY]["command"] == PY
    assert snippet["tools"]["exclude"] == list(GEMINI_SHELL_WRITE_TOOLS)
    assert _settings(tmp_path).read_bytes() == raw and not _backups(tmp_path)
    assert not (tmp_path / GEMINI_RECORD_REL).exists()
    _write(tmp_path, '["not", "an", "object"]')
    with pytest.raises(MatfitError) as e:
        _connect(tmp_path)
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_allow_shell_adds_no_exclude_and_removes_only_ours(tmp_path):
    d = _connect(tmp_path, allow_shell=True)
    s = _read(tmp_path)
    assert "tools" not in s and d["excluded_builtin"] == []
    other = tmp_path / "other"
    other.mkdir()
    _write(other, {"tools": {"exclude": ["write_file"]}})
    _connect(other)
    assert _read(other)["tools"]["exclude"] == ["write_file", "run_shell_command", "replace"]
    d = _connect(other, allow_shell=True, now=T2)
    assert d["changed"] and _read(other)["tools"]["exclude"] == ["write_file"]   # 사용자 항목은 남는다


def test_disconnect_removes_only_recorded_items(tmp_path):
    original = {"mcpServers": {"other": {"command": "node"}}, "tools": {"exclude": ["write_file"]}, "ui": {"a": 1}}
    _write(tmp_path, original)
    d = _connect(tmp_path)
    assert sorted(d["excluded_builtin"]) == ["replace", "run_shell_command"]   # write_file은 원래 사용자 것
    out = AC.disconnect_gemini(tmp_path, now=T2)
    assert out["changed"] and out["removed_server"] and sorted(out["restored_builtin"]) == ["replace",
                                                                                            "run_shell_command"]
    assert _read(tmp_path) == original
    assert not (tmp_path / GEMINI_RECORD_REL).exists()
    assert len(_backups(tmp_path)) == 2
    again = AC.disconnect_gemini(tmp_path, now=T2)
    assert again["changed"] is False and again["backup_path"] is None and len(_backups(tmp_path)) == 2


def test_disconnect_after_connect_on_empty_folder_leaves_empty_object(tmp_path):
    _connect(tmp_path)
    AC.disconnect_gemini(tmp_path, now=T2)
    assert _read(tmp_path) == {}


def test_disconnect_without_record_removes_only_matfit_server(tmp_path):
    original = {"mcpServers": {SERVER_KEY: {"command": "x"}, "other": {"command": "y"}},
                "tools": {"exclude": ["run_shell_command"]}}
    _write(tmp_path, original)
    out = AC.disconnect_gemini(tmp_path, now=T2)
    assert out["changed"] and out["had_record"] is False and out["restored_builtin"] == []
    assert _read(tmp_path) == {"mcpServers": {"other": {"command": "y"}}, "tools": {"exclude": ["run_shell_command"]}}


def test_disconnect_non_json_changes_nothing(tmp_path):
    raw = _write(tmp_path, "{ /* x */ }")
    with pytest.raises(MatfitError) as e:
        AC.disconnect_gemini(tmp_path)
    assert e.value.code == ErrorCode.INVALID_INPUT and _settings(tmp_path).read_bytes() == raw


def test_paths_with_spaces_and_korean_characters(tmp_path):
    root = tmp_path / "내 프로젝트 폴더" / "굽힘 시험 A"
    root.mkdir(parents=True)
    py = str(tmp_path / "가상 환경" / "Scripts" / "python.exe")
    AC.connect_gemini(root, "read_only", python=py, now=T1, **NO_GEMINI)
    raw = _settings(root).read_text(encoding="utf-8")
    assert "내 프로젝트 폴더" in raw   # 한글은 그대로(ensure_ascii=False), UTF-8
    entry = _read(root)["mcpServers"][SERVER_KEY]
    assert entry["command"] == py and entry["cwd"] == str(root)
    assert entry["args"][entry["args"].index("--project") + 1] == str(root)
    assert AC.connect_gemini(root, "read_only", python=py, now=T2, **NO_GEMINI)["changed"] is False


def test_dry_run_writes_nothing(tmp_path):
    d = _connect(tmp_path, dry_run=True)
    assert d["dry_run"] and d["changed"] and SERVER_KEY in d["preview"]["mcpServers"]
    assert not (tmp_path / ".gemini").exists() and not (tmp_path / "agent").exists()


def test_utf8_bom_settings_are_read(tmp_path):
    p = _settings(tmp_path)
    p.parent.mkdir(parents=True)
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps({"theme": "x"}).encode("utf-8"))
    _connect(tmp_path)
    assert _read(tmp_path)["theme"] == "x"


def test_merge_rejects_wrong_container_types():
    entry = server_entry(PY, "/p", "assist")
    for bad in ({"mcpServers": []}, {"tools": "x"}, {"tools": {"exclude": "run_shell_command"}}):
        with pytest.raises(MatfitError) as e:
            merge_gemini(bad, entry, allow_shell=False)
        assert e.value.code == ErrorCode.INVALID_INPUT
    assert parse_settings(None) == {} and parse_settings("  ") == {}
    merged = merge_gemini({}, entry, allow_shell=False)
    assert merged.created == ("mcpServers", "tools", "tools.exclude")
    cleaned, changed = unmerge_gemini(merged.settings, {"excluded_builtin": list(merged.excluded),
                                                        "created": list(merged.created)})
    assert changed and cleaned == {}


def test_console_python_prefers_python_over_pythonw(tmp_path):
    (tmp_path / "python.exe").write_bytes(b"")
    (tmp_path / "pythonw.exe").write_bytes(b"")
    assert AC.console_python(str(tmp_path / "pythonw.exe")) == str(tmp_path / "python.exe")
    assert AC.console_python(str(tmp_path / "python.exe")) == str(tmp_path / "python.exe")


def test_offer_open_shows_install_guidance_when_gemini_missing(tmp_path):
    said: list[str] = []
    asked: list[str] = []
    assert AC.offer_open_gemini(tmp_path, which=lambda n: None, ask=asked.append, echo=said.append) is False
    assert asked == [] and any("npm install -g @google/gemini-cli" in s for s in said)
    said.clear()
    assert AC.offer_open_gemini(tmp_path, which=lambda n: "/usr/bin/gemini", ask=lambda q: "n",
                                echo=said.append) is False
    assert said and "gemini" in said[0]
    nxt = AC.next_steps(tmp_path, GEMINI_SHELL_WRITE_TOOLS, has_gemini=False)
    assert any("geminicli.com" in s for s in nxt) and any("/permissions" in s for s in nxt)


def test_cli_agent_commands_and_no_approve(tmp_path, capsys):
    assert main(["agent", "approve"]) == 2
    assert main(["agent", "connect", "--client", "claude", "--project", str(tmp_path)]) == 2
    assert main(["agent", "connect", "--client", "gemini", "--project", str(tmp_path)]) == 4   # project.json 없음
    capsys.readouterr()
    assert main(["agent", "connect", "--client", "gemini", "--project", str(tmp_path), "--json"]) == 4
    env = json.loads(capsys.readouterr().out.strip())
    assert env["ok"] is False and env["error"]["code"] == "NOT_FOUND" and env["error"]["hint"] == []
    assert not (tmp_path / ".gemini").exists()
    assert main(["mcp", "--project", str(tmp_path), "--run-wait-max-s", "301"]) == 2
    capsys.readouterr()
    assert main(["mcp", "--project", str(tmp_path), "--print-config", "--mode", "operate", "--toolset", "core"]) == 0
    cfg = json.loads(capsys.readouterr().out)
    entry = cfg["mcpServers"][SERVER_KEY]
    assert Path(entry["command"]).is_absolute()
    assert entry["args"] == ["-m", "ap_pkg_matfit.cli", "mcp", "--project", str(tmp_path.resolve()), "--mode",
                             "operate", "--toolset", "core"]
    assert not (tmp_path / ".gemini").exists()


def test_pick_project_starts_at_most_recent_project_and_cancel_changes_nothing(tmp_path, monkeypatch, capsys):
    """`--pick-project`: 폴더 선택 창 시작 폴더 = 최근 프로젝트 중 남아 있는 첫 항목, 취소 → 3, 아무것도 안 씀."""
    import ap_pkg_matfit.ui.folder_pick as fp

    gone, proj = tmp_path / "gone", tmp_path / "최근 프로젝트"
    proj.mkdir()
    (proj / "project.json").write_text("{}", encoding="utf-8")
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"recent_projects": [str(gone), str(proj)]}), encoding="utf-8")
    monkeypatch.setenv("AP_PKG_MATFIT_SETTINGS", str(settings))
    monkeypatch.chdir(tmp_path)
    seen: list[tuple[str, str]] = []
    monkeypatch.setattr(fp, "pick_folder", lambda title, start: seen.append((title, start)) or None)
    assert main(["agent", "connect", "--client", "gemini", "--pick-project"]) == 3
    assert seen and seen[0][1] == str(proj) and "연결" in seen[0][0]
    assert not (proj / ".gemini").exists()
    other = tmp_path / "not a project"
    other.mkdir()
    monkeypatch.setattr(fp, "pick_folder", lambda title, start: str(other))
    assert main(["agent", "disconnect", "--client", "gemini", "--pick-project"]) == 4
    assert not (other / ".gemini").exists()


# ---------------------------------------------------------------- connect_gemini.bat 흐름(최근 프로젝트·같은 창 실행)

def _project(root: Path, name: str = "") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "project.json").write_text(json.dumps({"name": name} if name else {}), encoding="utf-8")
    return root


def _settings_with_recent(tmp_path: Path, monkeypatch, recent: list) -> Path:
    settings = tmp_path / "user_settings.json"
    settings.write_text(json.dumps({"recent_projects": [str(p) for p in recent]}), encoding="utf-8")
    monkeypatch.setenv("AP_PKG_MATFIT_SETTINGS", str(settings))
    return settings


def _recent(settings: Path) -> list:
    return json.loads(settings.read_text(encoding="utf-8"))["recent_projects"]


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    """CLI 시험용: 프로젝트 읽기는 건너뛰고(통합 시험이 확인), 현재 폴더는 프로젝트가 아닌 곳(배치의 설치 폴더 자리),
    폴더 선택 창은 부르면 실패, gemini는 있음, subprocess.run은 가짜(호출 기록·종료 코드 0), 서버 점검도 가짜
    (호출 기록; 실제 서버는 통합 시험)."""
    import ap_pkg_matfit.cli as cli
    import ap_pkg_matfit.ui.folder_pick as fp

    monkeypatch.setattr(cli, "_load_project", lambda root, profile: None)
    install = tmp_path / "install"
    install.mkdir()
    monkeypatch.chdir(install)
    picks: list = []

    def no_pick(title, start):
        picks.append((title, start))
        raise AssertionError("폴더 선택 창을 열면 안 된다")

    monkeypatch.setattr(fp, "pick_folder", no_pick)
    monkeypatch.setattr(AC, "gemini_command", lambda which=None: "/opt/bin/gemini")
    calls: list = []

    def fake_run(cmd, cwd=None, **kw):
        calls.append({"cmd": cmd, "cwd": cwd, "kw": kw, "sigint": signal.getsignal(signal.SIGINT)})
        return subprocess.CompletedProcess(cmd, fake_run.code)

    fake_run.code = 0
    monkeypatch.setattr(subprocess, "run", fake_run)
    checks: list = []

    def fake_check(command, args, cwd, **kw):
        checks.append((command, list(args), cwd))
        return {"tools": 15, "toolset_version": "9.9.9", "server": "matfit", "protocol_version": "x"}

    monkeypatch.setattr(AC, "check_server", fake_check)
    return {"fp": fp, "picks": picks, "calls": calls, "run": fake_run, "checks": checks}


def _bat_argv(name: str) -> list[str]:
    """배치의 matfit 줄 그대로("%PY%" -m ap_pkg_matfit.cli … %*의 가운데)."""
    text = (ROOT / name).read_bytes().decode("ascii")
    line = next(ln for ln in text.splitlines() if "-m ap_pkg_matfit.cli" in ln)
    return line.split()[3:-1]


RUN = _bat_argv("connect_gemini.bat")
UNDO = _bat_argv("disconnect_gemini.bat")
assert RUN == ["agent", "connect", "--client", "gemini", "--recent-project", "--keep-mode", "--quiet",
               "--check-if-changed", "--require-client", "--run-client"]
assert UNDO == ["agent", "disconnect", "--client", "gemini", "--recent-project"]


def test_run_flow_uses_most_recent_project_and_runs_client_there(tmp_path, monkeypatch, capsys, cli_env):
    proj = _project(tmp_path / "최근 프로젝트 A", "굽힘 시험")
    other = _project(tmp_path / "older")
    settings = _settings_with_recent(tmp_path, monkeypatch, [proj, other])
    cli_env["run"].code = 7
    sigint_before = signal.getsignal(signal.SIGINT)
    capsys.readouterr()
    assert main(RUN) == 7                                              # gemini 종료 코드 그대로
    out = capsys.readouterr()
    (call,) = cli_env["calls"]
    assert call["cmd"] == ["/opt/bin/gemini"] and call["cwd"] == str(proj) and not call["kw"]
    assert call["sigint"] is AC._ignore_sigint                         # 실행 중에는 Ctrl+C를 gemini에 맡김
    assert signal.getsignal(signal.SIGINT) is sigint_before           # 끝나면 되돌림
    assert cli_env["picks"] == [] and (proj / ".gemini" / "settings.json").is_file()
    assert not (other / ".gemini").exists()
    lines = out.out.splitlines()                                       # 처음 연결: 짧은 요약 + 점검 + 실행 안내
    assert lines[0] == f"Gemini CLI를 이 프로젝트에 연결했습니다: {proj / '.gemini' / 'settings.json'}"
    assert lines[1] == f"  더한 것: MCP 서버 {SERVER_KEY}(mcpServers.{SERVER_KEY}), 모드 operate(최고 등급 R2)"
    excluded = _record_json(proj)["excluded_builtin"]
    assert sorted(excluded) == sorted(GEMINI_SHELL_WRITE_TOOLS)
    assert lines[2] == f"  끈 Gemini 내장 도구: {', '.join(excluded)}(이 폴더에서만, 켜려면 --allow-shell)"
    assert lines[3] == "  점검: MCP 서버 시작·도구 15개 확인(toolset 9.9.9)"
    assert "폴더 신뢰" in lines[4] and "disconnect_gemini.bat" in lines[5]
    assert lines[6] == f"Gemini CLI를 엽니다 — 프로젝트: {proj}, 모드 operate"
    assert lines[7].startswith("  다른 프로젝트는 connect_gemini.bat --pick(폴더 선택)")
    assert "connect_gemini.bat --check" in lines[7] and "disconnect_gemini.bat" in lines[7] and len(lines) == 8
    assert "run_gemini" not in out.out + out.err
    assert "종료 코드 7" in out.err and "점검합니다" in out.err
    srv = _read(proj)["mcpServers"][SERVER_KEY]
    assert cli_env["checks"] == [(srv["command"], srv["args"], srv["cwd"])]
    assert _recent(settings) == [str(proj), str(other)]                # 이미 맨 앞이면 그대로
    cli_env["run"].code = 0
    assert main(RUN) == 0
    out = capsys.readouterr()
    lines = out.out.splitlines()
    assert len(lines) == 2 and lines[0].startswith("Gemini CLI를 엽니다")  # 바뀐 것이 없으면 요약·점검 없음
    assert len(cli_env["checks"]) == 1 and "점검" not in out.err
    assert sorted(p.name for p in proj.iterdir()) == [".gemini", "agent", "project.json"]


@pytest.mark.parametrize("recent", ["none", "gone", "not_project"])
def test_run_flow_falls_back_to_folder_chooser(tmp_path, monkeypatch, capsys, cli_env, recent):
    """최근 프로젝트가 없거나 지워졌거나 프로젝트가 아니면 폴더 선택 창(시작 = 남아 있는 첫 최근 프로젝트)."""
    valid = _project(tmp_path / "valid")
    plain = tmp_path / "plain"
    plain.mkdir()
    first = {"none": [], "gone": [tmp_path / "gone", valid], "not_project": [plain, valid]}[recent]
    settings = _settings_with_recent(tmp_path, monkeypatch, first)
    chosen = _project(tmp_path / "고른 프로젝트")
    seen: list = []
    monkeypatch.setattr(cli_env["fp"], "pick_folder", lambda title, start: seen.append((title, start)) or str(chosen))
    capsys.readouterr()
    assert main(RUN) == 0
    err = capsys.readouterr().err
    assert seen and "연결·실행" in seen[0][0] and "폴더 선택 창을 엽니다" in err
    assert seen[0][1] == (str(Path.cwd().resolve()) if recent == "none" else str(valid))
    assert cli_env["calls"][0]["cwd"] == str(chosen) and (chosen / ".gemini").is_dir()
    assert _recent(settings)[0] == str(chosen)                         # 다음 connect_gemini.bat은 이 프로젝트
    assert not (valid / ".gemini").exists() and not (plain / ".gemini").exists()


def test_run_flow_chooser_cancel_changes_nothing(tmp_path, monkeypatch, capsys, cli_env):
    settings = _settings_with_recent(tmp_path, monkeypatch, [tmp_path / "gone"])
    monkeypatch.setattr(cli_env["fp"], "pick_folder", lambda title, start: None)
    assert main(RUN) == 3
    assert cli_env["calls"] == [] and _recent(settings) == [str(tmp_path / "gone")]


def test_run_flow_explicit_project_and_pick(tmp_path, monkeypatch, capsys, cli_env):
    recent = _project(tmp_path / "recent")
    there = _project(tmp_path / "명시 프로젝트")
    settings = _settings_with_recent(tmp_path, monkeypatch, [recent])
    assert main([*RUN, "--project", str(there)]) == 0                  # --project면 그 폴더, 창 없음
    assert cli_env["calls"][-1]["cwd"] == str(there) and cli_env["picks"] == []
    assert _recent(settings) == [str(there), str(recent)]
    picked = _project(tmp_path / "picked")
    seen: list = []
    monkeypatch.setattr(cli_env["fp"], "pick_folder", lambda title, start: seen.append(start) or str(picked))
    assert main([*RUN, "--pick"]) == 0                                 # --pick = 폴더 선택 창(시작 = 최근 프로젝트)
    assert seen == [str(there)] and cli_env["calls"][-1]["cwd"] == str(picked)
    assert _recent(settings)[0] == str(picked)


def test_keep_mode_reuses_record_unless_overridden(tmp_path, monkeypatch, capsys, cli_env):
    proj = _project(tmp_path / "p")
    _settings_with_recent(tmp_path, monkeypatch, [proj])

    def mode_now() -> tuple:
        rec = json.loads((proj / GEMINI_RECORD_REL).read_text(encoding="utf-8"))
        return rec["mode"], rec["allow_shell"]

    assert main(RUN) == 0 and mode_now() == ("operate", False)         # 기록 없음 → 기본 operate
    assert main([*RUN, "--mode", "assist", "--allow-shell"]) == 0 and mode_now() == ("assist", True)
    capsys.readouterr()
    assert main(RUN) == 0 and mode_now() == ("assist", True)           # 기록 이어 쓰기
    assert "모드 assist, Gemini 셸·파일 쓰기 도구 켬" in capsys.readouterr().out
    assert main([*RUN, "--mode", "read_only"]) == 0 and mode_now() == ("read_only", True)
    assert main([*RUN, "--no-allow-shell"]) == 0 and mode_now() == ("read_only", False)
    assert main(["agent", "connect", "--client", "gemini", "--project", str(proj)]) == 0
    assert mode_now() == ("operate", False)                            # --keep-mode 없으면 기본 그대로
    (proj / GEMINI_RECORD_REL).write_text(json.dumps({"mode": "bogus", "allow_shell": "yes"}), encoding="utf-8")
    assert AC.recorded_mode(proj) == (None, None)
    assert main(RUN) == 0 and mode_now() == ("operate", False)


def test_run_flow_missing_gemini_gives_install_guide_and_does_not_run(tmp_path, monkeypatch, capsys, cli_env):
    proj = _project(tmp_path / "p")
    _settings_with_recent(tmp_path, monkeypatch, [proj])
    monkeypatch.setattr(AC, "gemini_command", lambda which=None: None)
    capsys.readouterr()
    assert main(RUN) == 4
    cap = capsys.readouterr()
    assert cli_env["calls"] == [] and "npm install -g @google/gemini-cli" in cap.err and "NOT_FOUND" in cap.err
    assert "연결 설정은 끝났다" in cap.err and (proj / ".gemini" / "settings.json").is_file()
    assert "Gemini CLI를 엽니다" not in cap.out


def test_cli_quiet_require_client_and_run_client_guards(tmp_path, monkeypatch, capsys, cli_env):
    proj = _project(tmp_path / "p")
    base = ["agent", "connect", "--client", "gemini", "--project", str(proj), "--mode", "assist"]
    capsys.readouterr()
    assert main([*base, "--quiet", "--require-client"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Gemini CLI를 이 프로젝트에 연결했습니다") and "점검:" not in out   # 점검은 요청할 때만
    assert main([*base, "--quiet", "--require-client"]) == 0
    assert capsys.readouterr().out == ""                               # 바뀐 것이 없으면 아무것도 출력하지 않음
    assert main(base) == 0
    out = capsys.readouterr().out
    assert "connect_gemini.bat을 두 번 클릭하세요" in out and "폴더 선택 없음" in out and "변경: 없음" in out
    assert cli_env["checks"] == []
    monkeypatch.setattr(AC, "gemini_command", lambda which=None: None)
    assert main([*base, "--require-client", "--json"]) == 4
    env = json.loads(capsys.readouterr().out.strip())
    assert env["ok"] is False and env["error"]["code"] == "NOT_FOUND" and env["error"]["install_guide"]
    assert env["data"]["settings_path"].endswith("settings.json") and "launcher_path" not in env["data"]
    for extra in (["--json"], ["--dry-run"]):
        assert main([*base, "--run-client", *extra]) == 3
    from ap_pkg_matfit.infrastructure.files.user_settings import default_settings_path

    assert cli_env["calls"] == [] and not default_settings_path().exists()   # --project만이면 최근 목록을 안 씀
    assert sorted(p.name for p in proj.iterdir()) == [".gemini", "agent", "project.json"]


def test_run_flow_checks_server_only_when_settings_change(tmp_path, monkeypatch, capsys, cli_env):
    """`--check-if-changed`: 처음 연결·모드 변경일 때만 서버 점검(매일 실행은 빠르게), `--check`면 늘. 점검이 실패하면
    gemini를 열지 않고 INVALID_STATE(5)(설정은 이미 썼으므로 다음 실행은 점검 없이 연다)."""
    proj = _project(tmp_path / "p")
    _settings_with_recent(tmp_path, monkeypatch, [proj])
    checks, calls = cli_env["checks"], cli_env["calls"]
    assert main(RUN) == 0 and len(checks) == 1                         # 처음 연결
    assert main(RUN) == 0 and len(checks) == 1                         # 바뀐 것 없음 → 점검 없음
    capsys.readouterr()
    assert main([*RUN, "--mode", "assist"]) == 0 and len(checks) == 2  # 모드 변경 → 요약 + 점검
    out = capsys.readouterr().out
    assert "연결했습니다" in out and "모드 assist(최고 등급 R1)" in out and "점검: MCP 서버" in out
    assert main([*RUN, "--check"]) == 0 and len(checks) == 3           # --check면 바뀐 것이 없어도
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 2 and out[0].startswith("Gemini CLI를 엽니다")    # 요약은 설정을 바꿨을 때만
    assert len(calls) == 4

    def broken(command, args, cwd, **kw):
        raise MatfitError(ErrorCode.INVALID_STATE, "MCP 서버 점검 실패(시험)")

    monkeypatch.setattr(AC, "check_server", broken)
    assert main([*RUN, "--mode", "read_only"]) == 5
    cap = capsys.readouterr()
    assert len(calls) == 4 and "MCP 서버 점검 실패(시험)" in cap.err and "Gemini CLI를 엽니다" not in cap.out
    assert AC.recorded_mode(proj) == ("read_only", False)
    assert main(RUN) == 0 and len(calls) == 5                          # 다음 실행: 바뀐 것 없음 → 점검 없이 연다


def test_disconnect_flow_uses_same_recent_project_and_shows_it(tmp_path, monkeypatch, capsys, cli_env):
    """disconnect_gemini.bat: connect_gemini.bat과 같은 프로젝트(최근 프로젝트, 창 없음)를 해제하고 어느 프로젝트인지
    보인다. `--pick`은 폴더 선택 창, 최근 프로젝트가 없거나 쓸 수 없으면 창. 최근 목록은 바꾸지 않는다."""
    proj = _project(tmp_path / "연결된 프로젝트")
    other = _project(tmp_path / "다른 프로젝트")
    settings = _settings_with_recent(tmp_path, monkeypatch, [proj, other])
    assert main(RUN) == 0 and _settings(proj).is_file()
    assert main([*RUN, "--project", str(other)]) == 0                  # other가 맨 앞 → 다음 해제는 other
    assert _recent(settings) == [str(other), str(proj)]
    capsys.readouterr()
    assert main(UNDO) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("Gemini CLI 연결 해제: ") and out[1] == f"  프로젝트: {other}"
    assert out[2].startswith("  변경: 예") and "disconnect_gemini.bat --pick" in out[-1]
    assert SERVER_KEY not in _read(other).get("mcpServers", {}) and SERVER_KEY in _read(proj)["mcpServers"]
    assert cli_env["picks"] == [] and _recent(settings) == [str(other), str(proj)]
    seen: list = []
    monkeypatch.setattr(cli_env["fp"], "pick_folder", lambda title, start: seen.append((title, start)) or str(proj))
    assert main([*UNDO, "--pick"]) == 0                                # --pick = 폴더 선택 창(시작 = 최근 프로젝트)
    assert seen == [("pkg_matfit 프로젝트 폴더 선택 — Gemini CLI 해제", str(other))]
    assert f"  프로젝트: {proj}" in capsys.readouterr().out and SERVER_KEY not in _read(proj).get("mcpServers", {})
    assert _recent(settings) == [str(other), str(proj)]
    _settings_with_recent(tmp_path, monkeypatch, [tmp_path / "gone"])
    seen.clear()
    assert main(UNDO) == 0 and len(seen) == 1                          # 최근 프로젝트가 없으면 창
    assert "폴더 선택 창을 엽니다" in capsys.readouterr().err
    monkeypatch.setattr(cli_env["fp"], "pick_folder", lambda title, start: None)
    assert main(UNDO) == 3                                             # 취소 → 아무것도 안 함


def test_connect_writes_only_gemini_settings_and_record_in_project_root(tmp_path):
    _project(tmp_path)
    before = {p.name for p in tmp_path.iterdir()}
    d = _connect(tmp_path, mode="operate", allow_shell=True)
    assert {p.name for p in tmp_path.iterdir()} - before == {".gemini", "agent"}
    assert sorted(p.name for p in (tmp_path / "agent").iterdir()) == ["connect_gemini.json"]
    assert sorted(p.name for p in (tmp_path / ".gemini").iterdir()) == ["settings.json"]
    assert not any(k.startswith("launcher") for k in d) and "launcher" not in _record_json(tmp_path)
    out = AC.disconnect_gemini(tmp_path, now=T2)
    assert set(out) == {"settings_path", "backup_path", "changed", "removed_server", "restored_builtin", "had_record",
                        "dry_run"}
    assert not list(tmp_path.glob("*.bat"))
    assert "connect_gemini.bat" in d["next"][0] and "--pick" in d["next"][0] and "run_gemini" not in str(d["next"])


def _record_json(root: Path) -> dict:
    return json.loads((root / GEMINI_RECORD_REL).read_text(encoding="utf-8"))


def test_client_command_runs_npm_cmd_shim_through_cmd_exe_without_arguments(tmp_path):
    shim = r"C:\Users\Kim Lee (R&D)\AppData\Roaming\npm\gemini.CMD"
    cmd = AC.client_command(shim, windows=True, comspec=r"C:\Windows\system32\cmd.exe")
    assert cmd == f'"C:\\Windows\\system32\\cmd.exe" /d /s /c ""{shim}""'
    assert AC.client_command(r"C:\tools\gemini.exe", windows=True) == [r"C:\tools\gemini.exe"]
    assert AC.client_command("/usr/local/bin/gemini", windows=False) == ["/usr/local/bin/gemini"]
    with pytest.raises(MatfitError):
        AC.client_command('C:\\a"b\\gemini.cmd', windows=True)
    npm = tmp_path / "npm dir"                                         # 확장자 없는 셸 스크립트를 받으면 .cmd
    npm.mkdir()
    for name in ("gemini", "gemini.cmd", "gemini.ps1"):
        (npm / name).write_text("x", encoding="ascii")
    assert AC.client_command(str(npm / "gemini"), windows=True, comspec="cmd.exe") == \
        f'"cmd.exe" /d /s /c ""{npm / "gemini.cmd"}""'


def test_run_client_restores_sigint_and_reports_start_failure(tmp_path):
    seen: list = []

    def ok(cmd, cwd=None):
        seen.append((cmd, cwd, signal.getsignal(signal.SIGINT)))
        return subprocess.CompletedProcess(cmd, 3)

    before = signal.getsignal(signal.SIGINT)
    assert AC.run_client(tmp_path, ["gemini"], run=ok) == 3
    assert seen == [(["gemini"], str(tmp_path), AC._ignore_sigint)] and signal.getsignal(signal.SIGINT) is before

    def boom(cmd, cwd=None):
        raise FileNotFoundError("no gemini")

    with pytest.raises(MatfitError) as e:
        AC.run_client(tmp_path, ["gemini"], run=boom)
    assert e.value.code == ErrorCode.INVALID_STATE and signal.getsignal(signal.SIGINT) is before
