"""Gemini CLI 원클릭 연결(단계 20 A3 §10.1): `<project>/.gemini/settings.json` 병합·백업·멱등·해제 규칙,
JSON이 아닌 설정 거부, `--allow-shell`, 사용자의 원래 exclude 항목 보존, 공백·한글 경로, 승인 명령 없음."""
from __future__ import annotations

import json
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
