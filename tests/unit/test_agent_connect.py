"""Gemini CLI 원클릭 연결(단계 20 A3 §10.1): `<project>/.gemini/settings.json` 병합·백업·멱등·해제 규칙,
JSON이 아닌 설정 거부, `--allow-shell`, 사용자의 원래 exclude 항목 보존, 공백·한글 경로, 승인 명령 없음,
프로젝트 폴더 실행 배치 `matfit_gemini.bat`(쓰기·멱등·남의 파일 보존·해제 때 우리 것만 지움, `--quiet`·`--require-client`)."""
from __future__ import annotations

import hashlib
import json
import shlex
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


def _launcher(root: Path) -> Path:
    return root / AC.LAUNCHER_NAME


def _record(root: Path) -> dict:
    return json.loads((root / GEMINI_RECORD_REL).read_text(encoding="utf-8"))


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
    assert d["launcher_path"] == str(_launcher(tmp_path)) and d["launcher_changed"] is True   # 쓸 예정만 알림
    assert not _launcher(tmp_path).exists()
    _connect(tmp_path)
    assert AC.disconnect_gemini(tmp_path, dry_run=True)["launcher_removed"] is True
    assert _launcher(tmp_path).is_file() and (tmp_path / GEMINI_RECORD_REL).is_file()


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


# ---------------------------------------------------------------- 프로젝트 폴더 실행 배치(matfit_gemini.bat)

def _connect_line(text: str) -> str:
    return next(ln.strip() for ln in text.splitlines() if "-m ap_pkg_matfit.cli agent connect" in ln)


def test_connect_writes_launcher_with_baked_python_mode_and_shell(tmp_path):
    d = _connect(tmp_path)
    path = _launcher(tmp_path)
    raw = path.read_bytes()
    text = raw.decode("ascii")
    assert raw.count(b"\n") == raw.count(b"\r\n") > 20 and raw.startswith(b"@echo off\r\n") and raw.endswith(b"\r\n")
    assert text.splitlines()[1].startswith(AC.LAUNCHER_MARKER)
    assert f'set "PY={PY}"' in text and 'if not exist "%PY%" goto no_python' in text
    line = _connect_line(text)
    assert line == ('"%PY%" -m ap_pkg_matfit.cli agent connect --client gemini --project "%~dp0." --mode assist '
                    '--quiet --require-client')
    assert "--pick-project" not in text and "--check" not in text and "call gemini" in text
    assert 'cd /d "%~dp0"' in text and "connect_gemini.bat" in text
    assert (d["launcher_path"], d["launcher_changed"], d["launcher_skip"]) == (str(path), True, None)
    assert _record(tmp_path)["launcher"] == {"path": AC.LAUNCHER_NAME, "sha256": hashlib.sha256(raw).hexdigest()}
    assert "matfit_gemini.bat을 두 번 클릭하세요" in d["next"][0]
    d2 = _connect(tmp_path, mode="operate", allow_shell=True, now=T2)
    text2 = path.read_bytes().decode("ascii")
    assert d2["launcher_changed"] is True and _connect_line(text2).endswith("--mode operate --allow-shell --quiet "
                                                                            "--require-client")
    assert _record(tmp_path)["launcher"]["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert AC.launcher_bytes(PY, "assist", False) == raw   # 같은 입력이면 같은 바이트


def test_launcher_second_connect_is_unchanged_and_not_rewritten(tmp_path):
    _connect(tmp_path)
    st = _launcher(tmp_path).stat()
    rec = (tmp_path / GEMINI_RECORD_REL).read_bytes()
    d = _connect(tmp_path, now=T2)
    st2 = _launcher(tmp_path).stat()
    assert d["launcher_changed"] is False and d["launcher_path"] == str(_launcher(tmp_path))
    assert (st2.st_ino, st2.st_mtime_ns) == (st.st_ino, st.st_mtime_ns)   # 교체(쓰기) 안 함
    assert (tmp_path / GEMINI_RECORD_REL).read_bytes() == rec


def test_foreign_file_with_launcher_name_is_not_overwritten(tmp_path):
    mine = b"@echo off\r\necho my own launcher\r\n"
    _launcher(tmp_path).write_bytes(mine)
    d = _connect(tmp_path)
    assert d["launcher_path"] is None and d["launcher_changed"] is False
    assert d["launcher_skip"]["reason"] == "foreign" and d["launcher_skip"]["path"] == str(_launcher(tmp_path))
    assert _launcher(tmp_path).read_bytes() == mine and d["changed"] is True   # 설정 연결은 그대로 한다
    assert _record(tmp_path)["launcher"] is None
    assert any(AC.LAUNCHER_NAME in s and "그대로 두었다" in s for s in d["next"])
    out = AC.disconnect_gemini(tmp_path, now=T2)
    assert out["launcher_removed"] is False and out["launcher_kept"]["reason"] == "foreign"
    assert _launcher(tmp_path).read_bytes() == mine


def test_user_edited_launcher_is_kept_on_connect_and_disconnect(tmp_path):
    _connect(tmp_path)
    edited = _launcher(tmp_path).read_bytes() + b"rem my note\r\n"
    _launcher(tmp_path).write_bytes(edited)
    d = _connect(tmp_path, mode="operate", now=T2)
    assert d["launcher_path"] is None and d["launcher_skip"]["reason"] == "edited"
    assert _launcher(tmp_path).read_bytes() == edited and _record(tmp_path)["launcher"] is None
    out = AC.disconnect_gemini(tmp_path, now=T2)
    assert out["launcher_removed"] is False and out["launcher_kept"]["reason"] == "edited"
    assert _launcher(tmp_path).read_bytes() == edited and not (tmp_path / GEMINI_RECORD_REL).exists()
    _launcher(tmp_path).unlink()                    # 지우고 다시 연결하면 새로 쓴다
    assert _connect(tmp_path, now=T2)["launcher_changed"] is True and _launcher(tmp_path).is_file()


def test_disconnect_removes_our_launcher(tmp_path):
    _connect(tmp_path)
    out = AC.disconnect_gemini(tmp_path, now=T2)
    assert out["launcher_removed"] is True and out["launcher_kept"] is None
    assert not _launcher(tmp_path).exists()
    again = AC.disconnect_gemini(tmp_path, now=T2)
    assert again["launcher_removed"] is False and again["launcher_kept"] is None


def test_launcher_identical_content_is_adopted_without_record(tmp_path):
    """기록이 없어도 내용이 우리가 쓸 것과 똑같으면 우리 것으로 기록한다(쓰지 않음)."""
    _launcher(tmp_path).write_bytes(AC.launcher_bytes(PY, "assist", False))
    d = _connect(tmp_path)
    assert d["launcher_path"] == str(_launcher(tmp_path)) and d["launcher_changed"] is False
    assert _record(tmp_path)["launcher"]["sha256"] == hashlib.sha256(_launcher(tmp_path).read_bytes()).hexdigest()


def test_tampered_record_path_cannot_point_disconnect_elsewhere(tmp_path):
    _connect(tmp_path)
    other = tmp_path / "keep.txt"
    other.write_bytes(b"data")
    rec = _record(tmp_path)
    rec["launcher"] = {"path": "keep.txt", "sha256": hashlib.sha256(b"data").hexdigest()}
    (tmp_path / GEMINI_RECORD_REL).write_text(json.dumps(rec), encoding="utf-8")
    out = AC.disconnect_gemini(tmp_path, now=T2)
    assert other.read_bytes() == b"data" and out["launcher_removed"] is False
    assert _launcher(tmp_path).is_file() and out["launcher_kept"]["reason"] == "edited"


def test_launcher_paths_with_spaces_korean_and_percent(tmp_path):
    root = tmp_path / "내 프로젝트 (복사본)" / "굽힘 시험 A&B"
    root.mkdir(parents=True)
    d = AC.connect_gemini(root, "operate", python=PY, now=T1, **NO_GEMINI)
    text = _launcher(root).read_bytes().decode("ascii")   # 프로젝트 경로는 넣지 않는다(%~dp0)
    assert str(root) not in text and d["launcher_path"] == str(_launcher(root))
    assert '--project "%~dp0."' in _connect_line(text)   # 끝 \" 이스케이프를 피하는 "%~dp0."
    py = str(tmp_path / "설치 폴더 100%" / ".venv" / "Scripts" / "python.exe")
    other = tmp_path / "p2"
    other.mkdir()
    d = AC.connect_gemini(other, "operate", python=py, now=T1, launcher_encoding="cp949", **NO_GEMINI)
    raw = _launcher(other).read_bytes()
    assert d["launcher_path"] and raw.decode("cp949").count(f'set "PY={py.replace("%", "%%")}"') == 1
    with pytest.raises(UnicodeDecodeError):
        raw.decode("ascii")
    third = tmp_path / "p3"
    third.mkdir()
    d = AC.connect_gemini(third, "operate", python=py, now=T1, launcher_encoding="ascii", **NO_GEMINI)
    assert d["launcher_path"] is None and d["launcher_skip"]["reason"] == "encoding" and d["changed"] is True
    assert not _launcher(third).exists() and _record(third)["launcher"] is None


def _fake_project(root: Path, monkeypatch) -> None:
    """CLI 시험용: project.json만 두고 프로젝트 읽기는 건너뛴다(읽기는 통합 시험이 확인)."""
    import ap_pkg_matfit.cli as cli

    (root / "project.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(cli, "_load_project", lambda root, profile: None)


def test_cli_quiet_and_require_client(tmp_path, monkeypatch, capsys):
    _fake_project(tmp_path, monkeypatch)
    monkeypatch.setattr(AC, "gemini_command", lambda which=None: "/usr/bin/gemini")
    base = ["agent", "connect", "--client", "gemini", "--project", str(tmp_path), "--mode", "assist"]
    capsys.readouterr()
    assert main([*base, "--quiet", "--require-client"]) == 0
    first = capsys.readouterr().out.splitlines()
    assert len(first) == 2 and "다시 맞췄다" in first[0] and AC.LAUNCHER_NAME in first[1]
    assert main([*base, "--quiet", "--require-client"]) == 0
    assert capsys.readouterr().out == ""            # 바뀐 것이 없으면 아무것도 출력하지 않음
    assert main(base) == 0
    out = capsys.readouterr().out
    assert f"실행 배치: {_launcher(tmp_path)} (그대로)" in out and "두 번 클릭하세요" in out
    monkeypatch.setattr(AC, "gemini_command", lambda which=None: None)
    assert main([*base, "--quiet", "--require-client"]) == 4
    cap = capsys.readouterr()
    assert cap.out == "" and "npm install -g @google/gemini-cli" in cap.err and "NOT_FOUND" in cap.err
    assert main([*base, "--require-client", "--json"]) == 4
    env = json.loads(capsys.readouterr().out.strip())
    assert env["ok"] is False and env["error"]["code"] == "NOT_FOUND" and env["error"]["install_guide"]
    assert env["data"]["launcher_path"] == str(_launcher(tmp_path))
    assert main(["agent", "disconnect", "--client", "gemini", "--project", str(tmp_path)]) == 0
    assert "지운 실행 배치: matfit_gemini.bat" in capsys.readouterr().out and not _launcher(tmp_path).exists()


def test_launcher_connect_line_parses_with_cli_parser():
    """실행 배치가 넘기는 옵션이 CLI에 있다(오타·이름 변경 방지)."""
    from ap_pkg_matfit.cli import build_parser

    for mode, shell in (("operate", False), ("read_only", True)):
        line = _connect_line(AC.launcher_text(PY, mode, shell))
        argv = shlex.split(line.replace('"%PY%"', "py").replace("%~dp0.", "/p/."))[3:]
        args = build_parser().parse_args(argv)
        assert (args.mode, args.allow_shell, args.quiet, args.require_client) == (mode, shell, True, True)
        assert args.project == "/p/." and not args.pick_project and not args.check and not args.open_client
