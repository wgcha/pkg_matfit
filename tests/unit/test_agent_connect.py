"""Gemini CLI 원클릭 연결(단계 20 A3 §10.1·§10.4): 작업 폴더(설치 폴더) `.gemini/settings.json` 병합·백업·멱등·해제
규칙, 서버 args에 `--project` 없음(프로그램 단위), 연결 기록은 사용자 설정 폴더(작업 폴더마다 한 항목), JSON이 아닌 설정
거부, `--allow-shell`, 사용자의 원래 exclude 항목 보존, 공백·한글 경로, 승인 명령 없음, 예전 프로젝트 단위 연결 정리
(기록된 것만), connect_gemini.bat 흐름(설치 폴더·프로젝트 선택 옵션은 받기만·`--keep-mode`·`--run-client` 같은 창
실행·`--quiet` 요약·`--check-if-changed`·`--require-client`), GUI 최근 목록 불변, disconnect_gemini.bat(작업 폴더 해제,
`--project`면 예전 연결도)."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from ap_pkg_matfit import agent_connect as AC
from ap_pkg_matfit.agent.client_config import (
    GEMINI_RECORD_REL, GEMINI_SHELL_WRITE_TOOLS, SERVER_KEY, merge_gemini, parse_settings, record_problem, server_args,
    server_entry, unmerge_gemini,
)
from ap_pkg_matfit.agent.messages import internal_error
from ap_pkg_matfit.cli import main
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

ROOT = Path(__file__).resolve().parents[2]
PY = os.path.abspath("/opt/py/bin/python")     # Windows에서는 드라이브가 붙는다(console_python이 절대 경로로 만든다)
T1 = datetime(2026, 12, 16, 10, 0, 0)
T2 = datetime(2026, 12, 16, 10, 0, 5)
NO_GEMINI = {"which": lambda name: None}
SERVER_ARGS = ["-m", "ap_pkg_matfit.cli", "mcp", "--mode", "assist", "--client-name", "gemini-cli"]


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


@pytest.fixture
def rec_dir(tmp_path) -> Path:
    """사용자 설정 폴더 자리(연결 기록 `agent/connect_gemini.json`)."""
    d = tmp_path / "사용자 설정"
    d.mkdir()
    return d


def _records(rec_dir: Path) -> dict:
    p = AC.record_path(rec_dir)
    return json.loads(p.read_text(encoding="utf-8"))["workspaces"] if p.is_file() else {}


def _connect(root: Path, rec_dir: Path, **kw):
    return AC.connect_gemini(root, kw.pop("mode", "assist"), record_dir=rec_dir, python=PY, now=kw.pop("now", T1),
                             **NO_GEMINI, **kw)


def test_empty_folder_creates_workspace_settings_and_user_record(tmp_path, rec_dir):
    ws = tmp_path / "install"
    ws.mkdir()
    d = _connect(ws, rec_dir)
    s = _read(ws)
    entry = s["mcpServers"][SERVER_KEY]
    assert entry == server_entry(PY, str(ws), "assist")
    assert entry["args"] == SERVER_ARGS and "--project" not in entry["args"]          # 프로그램 단위: 프로젝트 없이 시작
    assert (entry["cwd"], entry["timeout"], entry["trust"]) == (str(ws), 600000, False)
    assert s["tools"]["exclude"] == list(GEMINI_SHELL_WRITE_TOOLS)
    assert d["changed"] is True and d["backup_path"] is None and d["check"] is None and d["mode"] == "assist"
    assert d["workspace"] == str(ws) and d["record_path"] == str(rec_dir / GEMINI_RECORD_REL)
    assert d["legacy_cleaned"] == [] and d["legacy_failed"] == []
    assert sorted(d["excluded_builtin"]) == sorted(GEMINI_SHELL_WRITE_TOOLS) and d["next"]
    (rec,) = _records(rec_dir).values()                                          # 기록은 사용자 설정 폴더
    assert rec["server"] == entry and rec["workspace"] == str(ws) and rec["mode"] == "assist"
    assert sorted(rec["excluded_builtin"]) == sorted(GEMINI_SHELL_WRITE_TOOLS) and rec["allow_shell"] is False
    assert {"time_utc", "matfit_version", "toolset_version", "settings_path", "created"} <= set(rec)
    assert sorted(p.name for p in ws.iterdir()) == [".gemini"]                    # 작업 폴더에는 .gemini/만
    assert not _backups(ws)


def test_existing_file_keeps_other_servers_and_keys_and_backs_up(tmp_path, rec_dir):
    original = {"theme": "GitHub", "mcpServers": {"other": {"command": "node", "args": ["x.js"]}},
                "tools": {"exclude": ["web_fetch"], "core": ["read_file"]}, "general": {"vimMode": True}}
    raw = _write(tmp_path, original)
    d = _connect(tmp_path, rec_dir)
    s = _read(tmp_path)
    assert s["theme"] == "GitHub" and s["general"] == {"vimMode": True}
    assert s["mcpServers"]["other"] == original["mcpServers"]["other"] and SERVER_KEY in s["mcpServers"]
    assert s["tools"]["core"] == ["read_file"]
    assert s["tools"]["exclude"] == ["web_fetch", *GEMINI_SHELL_WRITE_TOOLS]
    (bak,) = _backups(tmp_path)
    assert bak.name == "settings.json.bak-20261216-100000" and bak.read_bytes() == raw
    assert d["backup_path"] == str(bak)


def test_updates_existing_matfit_entry_and_drops_project_argument(tmp_path, rec_dir):
    """예전 프로젝트 단위 항목(--project …)이 있으면 프로젝트 없이 시작하는 항목으로 바꾼다."""
    _write(tmp_path, {"mcpServers": {SERVER_KEY: {"command": "old-python",
                                                  "args": server_args("/old/project", "assist", "gemini-cli")}}})
    d = _connect(tmp_path, rec_dir, mode="operate")
    entry = _read(tmp_path)["mcpServers"][SERVER_KEY]
    assert d["changed"] and entry["command"] == PY and "--project" not in entry["args"]
    assert entry["args"][-3:] == ["operate", "--client-name", "gemini-cli"]
    assert len(_backups(tmp_path)) == 1


def test_second_run_is_idempotent_without_write_or_backup(tmp_path, rec_dir):
    _write(tmp_path, {"mcpServers": {"other": {"command": "x"}}})
    _connect(tmp_path, rec_dir)
    before = _settings(tmp_path).read_bytes()
    rec_before = AC.record_path(rec_dir).read_bytes()
    n_backups = len(_backups(tmp_path))
    d = _connect(tmp_path, rec_dir, now=T2)
    assert d["changed"] is False and d["backup_path"] is None
    assert _settings(tmp_path).read_bytes() == before and len(_backups(tmp_path)) == n_backups == 1
    assert AC.record_path(rec_dir).read_bytes() == rec_before


def test_non_json_settings_is_left_unchanged_with_manual_snippet(tmp_path, rec_dir):
    raw = _write(tmp_path, '{\n  // 주석이 있는 Gemini 설정\n  "theme": "x",\n}\n')
    with pytest.raises(MatfitError) as e:
        _connect(tmp_path, rec_dir)
    assert e.value.code == ErrorCode.INVALID_INPUT
    snippet = json.loads(dict(e.value.detail)["manual_snippet"])
    assert snippet["mcpServers"][SERVER_KEY]["command"] == PY and "--project" not in json.dumps(snippet)
    assert snippet["tools"]["exclude"] == list(GEMINI_SHELL_WRITE_TOOLS)
    assert _settings(tmp_path).read_bytes() == raw and not _backups(tmp_path)
    assert not AC.record_path(rec_dir).exists()
    _write(tmp_path, '["not", "an", "object"]')
    with pytest.raises(MatfitError) as e:
        _connect(tmp_path, rec_dir)
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_allow_shell_adds_no_exclude_and_removes_only_ours(tmp_path, rec_dir):
    d = _connect(tmp_path, rec_dir, allow_shell=True)
    s = _read(tmp_path)
    assert "tools" not in s and d["excluded_builtin"] == []
    other = tmp_path / "other"
    other.mkdir()
    _write(other, {"tools": {"exclude": ["write_file"]}})
    _connect(other, rec_dir)
    assert _read(other)["tools"]["exclude"] == ["write_file", "run_shell_command", "replace"]
    d = _connect(other, rec_dir, allow_shell=True, now=T2)
    assert d["changed"] and _read(other)["tools"]["exclude"] == ["write_file"]   # 사용자 항목은 남는다


def test_disconnect_removes_only_recorded_items_and_its_record(tmp_path, rec_dir):
    original = {"mcpServers": {"other": {"command": "node"}}, "tools": {"exclude": ["write_file"]}, "ui": {"a": 1}}
    _write(tmp_path, original)
    d = _connect(tmp_path, rec_dir)
    assert sorted(d["excluded_builtin"]) == ["replace", "run_shell_command"]   # write_file은 원래 사용자 것
    out = AC.disconnect_gemini(tmp_path, record_dir=rec_dir, now=T2)
    assert out["changed"] and out["removed_server"] and out["had_record"] and out["workspace"] == str(tmp_path)
    assert sorted(out["restored_builtin"]) == ["replace", "run_shell_command"]
    assert _read(tmp_path) == original
    assert not AC.record_path(rec_dir).exists()                                 # 마지막 항목이면 기록 파일도 지움
    assert len(_backups(tmp_path)) == 2
    again = AC.disconnect_gemini(tmp_path, record_dir=rec_dir, now=T2)
    assert again["changed"] is False and again["backup_path"] is None and len(_backups(tmp_path)) == 2


def test_records_are_per_workspace(tmp_path, rec_dir):
    """작업 폴더마다 기록 한 항목: 다른 폴더를 연결·해제해도 서로의 기록(모드·더한 항목)은 그대로."""
    a, b = tmp_path / "설치 A", tmp_path / "설치 B"
    a.mkdir()
    b.mkdir()
    _connect(a, rec_dir, mode="read_only")
    _connect(b, rec_dir, mode="operate", allow_shell=True)
    assert AC.recorded_mode(rec_dir, a) == ("read_only", False) and AC.recorded_mode(rec_dir, b) == ("operate", True)
    AC.disconnect_gemini(b, record_dir=rec_dir, now=T2)
    assert list(_records(rec_dir).values())[0]["workspace"] == str(a) and len(_records(rec_dir)) == 1
    out = AC.disconnect_gemini(a, record_dir=rec_dir, now=T2)
    assert sorted(out["restored_builtin"]) == sorted(GEMINI_SHELL_WRITE_TOOLS) and _read(a) == {}
    AC.record_path(rec_dir).write_text("{깨진", encoding="utf-8")
    assert AC.recorded_mode(rec_dir, a) == (None, None)
    AC.record_path(rec_dir).write_text(json.dumps({"v": 2, "workspaces": {AC._key(a): {"mode": "bogus",
                                                                                        "allow_shell": "yes"}}}),
                                       encoding="utf-8")
    assert AC.recorded_mode(rec_dir, a) == (None, None)


def test_disconnect_after_connect_on_empty_folder_leaves_empty_object(tmp_path, rec_dir):
    _connect(tmp_path, rec_dir)
    AC.disconnect_gemini(tmp_path, record_dir=rec_dir, now=T2)
    assert _read(tmp_path) == {}


def test_disconnect_without_record_removes_only_matfit_server(tmp_path, rec_dir):
    original = {"mcpServers": {SERVER_KEY: {"command": "x"}, "other": {"command": "y"}},
                "tools": {"exclude": ["run_shell_command"]}}
    _write(tmp_path, original)
    out = AC.disconnect_gemini(tmp_path, record_dir=rec_dir, now=T2)
    assert out["changed"] and out["had_record"] is False and out["restored_builtin"] == []
    assert _read(tmp_path) == {"mcpServers": {"other": {"command": "y"}}, "tools": {"exclude": ["run_shell_command"]}}


def test_disconnect_non_json_changes_nothing(tmp_path, rec_dir):
    raw = _write(tmp_path, "{ /* x */ }")
    with pytest.raises(MatfitError) as e:
        AC.disconnect_gemini(tmp_path, record_dir=rec_dir)
    assert e.value.code == ErrorCode.INVALID_INPUT and _settings(tmp_path).read_bytes() == raw


def test_paths_with_spaces_and_korean_characters(tmp_path, rec_dir):
    root = tmp_path / "내 프로그램 폴더" / "AP PKG MatFit (사내)"
    root.mkdir(parents=True)
    py = str(tmp_path / "가상 환경" / "Scripts" / "python.exe")
    AC.connect_gemini(root, "read_only", record_dir=rec_dir, python=py, now=T1, **NO_GEMINI)
    raw = _settings(root).read_text(encoding="utf-8")
    assert "내 프로그램 폴더" in raw   # 한글은 그대로(ensure_ascii=False), UTF-8
    entry = _read(root)["mcpServers"][SERVER_KEY]
    assert entry["command"] == py and entry["cwd"] == str(root) and "--project" not in entry["args"]
    assert AC.connect_gemini(root, "read_only", record_dir=rec_dir, python=py, now=T2, **NO_GEMINI)["changed"] is False


def test_dry_run_writes_nothing(tmp_path, rec_dir):
    proj = _legacy_project(tmp_path / "예전 연결")
    before = _snapshot(proj)
    d = _connect(tmp_path, rec_dir, dry_run=True, legacy_projects=[str(proj)])
    assert d["dry_run"] and d["changed"] and SERVER_KEY in d["preview"]["mcpServers"]
    assert d["legacy_cleaned"] == [str(proj)]                                    # 정리할 곳을 보이기만
    assert not (tmp_path / ".gemini").exists() and not AC.record_path(rec_dir).exists()
    assert _snapshot(proj) == before


def test_utf8_bom_settings_are_read(tmp_path, rec_dir):
    p = _settings(tmp_path)
    p.parent.mkdir(parents=True)
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps({"theme": "x"}).encode("utf-8"))
    _connect(tmp_path, rec_dir)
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
    assert server_args(None, "operate") == ["-m", "ap_pkg_matfit.cli", "mcp", "--mode", "operate"]
    assert server_args("/p", "operate")[3:5] == ["--project", "/p"]               # --print-config --project 호환


def test_console_python_prefers_python_over_pythonw(tmp_path):
    (tmp_path / "python.exe").write_bytes(b"")
    (tmp_path / "pythonw.exe").write_bytes(b"")
    assert AC.console_python(str(tmp_path / "pythonw.exe")) == str(tmp_path / "python.exe")
    assert AC.console_python(str(tmp_path / "python.exe")) == str(tmp_path / "python.exe")


def test_offer_open_and_next_steps_tell_how_to_open_projects(tmp_path):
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
    assert "connect_gemini.bat을 두 번 클릭하세요" in nxt[0] and "프로젝트·폴더 선택 없음" in nxt[0]
    assert "project_recent" in nxt[1] and "project_open" in nxt[1] and "최근 프로젝트 열어 줘" in nxt[1]
    assert nxt[-1].endswith(f'--workspace "{tmp_path}"') and "--pick" not in " ".join(nxt)


def test_cli_agent_commands_and_no_approve(tmp_path, capsys):
    assert main(["agent", "approve"]) == 2
    assert main(["agent", "connect", "--client", "chatgpt", "--workspace", str(tmp_path)]) == 2   # 표에 없는 이름
    missing = tmp_path / "없는 폴더"
    assert main(["agent", "connect", "--client", "gemini", "--workspace", str(missing)]) == 4
    capsys.readouterr()
    assert main(["agent", "connect", "--client", "gemini", "--workspace", str(missing), "--json"]) == 4
    env = json.loads(capsys.readouterr().out.strip())
    assert env["ok"] is False and env["error"]["code"] == "NOT_FOUND" and env["error"]["hint"] == []
    assert not missing.exists()
    assert main(["mcp", "--project", str(tmp_path), "--run-wait-max-s", "301"]) == 2
    capsys.readouterr()
    assert main(["mcp", "--print-config", "--mode", "operate", "--toolset", "core"]) == 0   # 프로젝트 없이(§10.4)
    cap = capsys.readouterr()
    entry = json.loads(cap.out)["mcpServers"][SERVER_KEY]
    assert Path(entry["command"]).is_absolute() and cap.err == ""
    assert entry["args"] == ["-m", "ap_pkg_matfit.cli", "mcp", "--mode", "operate", "--toolset", "core"]
    assert main(["mcp", "--project", str(tmp_path), "--print-config", "--mode", "operate"]) == 0   # 예전 형태 그대로
    cap = capsys.readouterr()
    assert json.loads(cap.out)["mcpServers"][SERVER_KEY]["args"] == [
        "-m", "ap_pkg_matfit.cli", "mcp", "--project", str(tmp_path.resolve()), "--mode", "operate"]
    assert "project.json" in cap.err                                             # 프로젝트 폴더가 아니면 경고만
    assert not (tmp_path / ".gemini").exists()


# ---------------------------------------------------------------- 예전 프로젝트 단위 연결 정리(§10.4)

def _legacy_project(root: Path, user_exclude: tuple[str, ...] = ()) -> Path:
    """예전(§10.1) 프로젝트 단위 연결이 남은 프로젝트: `.gemini/settings.json`(우리 항목 + 사용자 항목)과
    `agent/connect_gemini.json` 기록."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "project.json").write_text("{}", encoding="utf-8")
    entry = {"command": PY, "args": server_args(str(root), "operate", "gemini-cli"), "cwd": str(root)}
    ours = [n for n in GEMINI_SHELL_WRITE_TOOLS if n not in user_exclude]
    _write(root, {"mcpServers": {SERVER_KEY: entry, "other": {"command": "node"}}, "theme": "x",
                  "tools": {"exclude": [*user_exclude, *ours]}})
    rec = root / GEMINI_RECORD_REL
    rec.parent.mkdir(parents=True, exist_ok=True)
    rec.write_text(json.dumps({"v": 1, "client": "gemini", "settings_path": ".gemini/settings.json",
                               "server_key": SERVER_KEY, "server": entry, "excluded_builtin": ours, "created": [],
                               "mode": "operate", "allow_shell": False}), encoding="utf-8")
    return root


def _snapshot(root: Path) -> dict:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_connect_cleans_only_recorded_legacy_project_entries(tmp_path, rec_dir):
    """GUI 최근 목록의 프로젝트 중 예전 기록이 있는 곳만, 그 기록에 있는 것만 지운다(백업). 기록이 없는 프로젝트의
    matfit 항목·사용자 항목·작업 폴더 자신은 그대로. 실패는 연결을 막지 않는다."""
    ws = tmp_path / "install"
    ws.mkdir()
    legacy = _legacy_project(tmp_path / "예전 연결 A", user_exclude=("write_file",))
    no_record = tmp_path / "기록 없음 B"
    no_record.mkdir()
    (no_record / "project.json").write_text("{}", encoding="utf-8")
    _write(no_record, {"mcpServers": {SERVER_KEY: {"command": "mine"}}})
    untouched = _snapshot(no_record)
    broken = _legacy_project(tmp_path / "기록 깨짐 C")
    (broken / GEMINI_RECORD_REL).write_text("{깨진", encoding="utf-8")
    broken_before = _snapshot(broken)
    d = _connect(ws, rec_dir, legacy_projects=[str(legacy), str(no_record), str(tmp_path / "gone"), str(broken),
                                               str(legacy), str(ws)])
    assert d["legacy_cleaned"] == [str(legacy)]
    assert [f["path"] for f in d["legacy_failed"]] == [str(broken)]
    assert _read(legacy) == {"mcpServers": {"other": {"command": "node"}}, "theme": "x",
                             "tools": {"exclude": ["write_file"]}}                 # 사용자 항목은 남는다
    assert not (legacy / GEMINI_RECORD_REL).exists() and len(_backups(legacy)) == 1
    assert _snapshot(no_record) == untouched and _snapshot(broken) == broken_before
    assert SERVER_KEY in _read(ws)["mcpServers"]
    again = _connect(ws, rec_dir, now=T2, legacy_projects=[str(legacy)])
    assert again["legacy_cleaned"] == [] and again["changed"] is False


def test_disconnect_legacy_project_helper(tmp_path):
    proj = _legacy_project(tmp_path / "p")
    out = AC.disconnect_legacy_project(proj, now=T2)
    assert out["changed"] and out["had_record"] and out["project"] == str(proj)
    assert sorted(out["restored_builtin"]) == sorted(GEMINI_SHELL_WRITE_TOOLS)
    assert SERVER_KEY not in _read(proj)["mcpServers"] and not (proj / GEMINI_RECORD_REL).exists()


BAD_RECORD_FIELDS = [{"excluded_builtin": 5}, {"created": [{"a": 1}]}, {"excluded_builtin": [{"x": 1}]},
                     {"created": "tools"}, {"excluded_builtin": None, "created": 3}]


@pytest.mark.parametrize("bad", BAD_RECORD_FIELDS)
def test_connect_survives_legacy_record_with_wrong_field_types(tmp_path, rec_dir, bad):
    """모양이 틀린 예전 기록(목록이어야 할 칸이 숫자·문자열·사전 목록)은 못 읽는 기록으로 보고 그대로 둔다
    (`legacy_failed`, 사유에 칸 이름). 연결과 다른 프로젝트 정리는 계속되고, 다음 연결도 같은 결과로 성공한다."""
    ws = tmp_path / "install"
    ws.mkdir()
    good = _legacy_project(tmp_path / "정상 A")
    broken = _legacy_project(tmp_path / "모양 틀림 B")
    rec = json.loads((broken / GEMINI_RECORD_REL).read_text(encoding="utf-8"))
    (broken / GEMINI_RECORD_REL).write_text(json.dumps({**rec, **bad}), encoding="utf-8")
    before = _snapshot(broken)
    d = _connect(ws, rec_dir, legacy_projects=[str(broken), str(good)])
    assert d["legacy_cleaned"] == [str(good)] and SERVER_KEY in _read(ws)["mcpServers"]
    (failed,) = d["legacy_failed"]
    field = next(k for k, v in bad.items() if v is not None)
    assert failed["path"] == str(broken) and field in failed["reason"] and "그대로 두었다" in failed["reason"]
    assert _snapshot(broken) == before
    again = _connect(ws, rec_dir, now=T2, legacy_projects=[str(broken)])
    assert again["changed"] is False and [f["path"] for f in again["legacy_failed"]] == [str(broken)]
    assert _snapshot(broken) == before


def test_unexpected_error_in_one_legacy_project_does_not_stop_connect(tmp_path, rec_dir, monkeypatch):
    ws = tmp_path / "install"
    ws.mkdir()
    a, b = _legacy_project(tmp_path / "A"), _legacy_project(tmp_path / "B")
    real = AC.disconnect_legacy_project

    def flaky(root, **kw):
        if Path(root) == a:
            raise RuntimeError("뜻밖의 오류")
        return real(root, **kw)

    monkeypatch.setattr(AC, "disconnect_legacy_project", flaky)
    d = _connect(ws, rec_dir, legacy_projects=[str(a), str(b)])
    assert d["legacy_cleaned"] == [str(b)]
    assert d["legacy_failed"] == [{"path": str(a), "reason": "RuntimeError: 뜻밖의 오류"}]
    assert SERVER_KEY in _read(ws)["mcpServers"] and SERVER_KEY in _read(a)["mcpServers"]


@pytest.mark.parametrize("bad", BAD_RECORD_FIELDS)
def test_user_record_with_wrong_field_types_is_treated_as_unreadable(tmp_path, rec_dir, bad):
    """사용자 설정 폴더 기록(v2)의 항목도 같은 모양 검사: 틀리면 없는 것으로 보고 연결·`--keep-mode`·해제가 형식
    오류로 멈추지 않는다(다시 연결하면 맞는 모양으로 다시 쓴다)."""
    ws = tmp_path / "install"
    ws.mkdir()
    _connect(ws, rec_dir)
    (key, rec), = _records(rec_dir).items()
    AC.record_path(rec_dir).write_text(json.dumps({"v": 2, "workspaces": {key: {**rec, **bad}}}), encoding="utf-8")
    assert AC.read_record(rec_dir, ws) is None and AC.recorded_mode(rec_dir, ws) == (None, None)
    d = _connect(ws, rec_dir, now=T2)
    fixed = _records(rec_dir)[key]
    assert record_problem(fixed) is None and fixed["excluded_builtin"] == d["excluded_builtin"]
    AC.record_path(rec_dir).write_text(json.dumps({"v": 2, "workspaces": {key: {**rec, **bad}}}), encoding="utf-8")
    out = AC.disconnect_gemini(ws, record_dir=rec_dir, now=T2)
    assert out["removed_server"] and out["had_record"] is False and SERVER_KEY not in _read(ws).get("mcpServers", {})


def test_record_shape_check_and_tolerant_pure_rules():
    assert record_problem({"excluded_builtin": ["replace"], "created": []}) is None
    assert record_problem({"mode": "bogus"}) is None                           # 모드 값은 recorded_mode가 거른다
    assert record_problem([]) and "excluded_builtin" in record_problem({"excluded_builtin": 5})
    settings = {"mcpServers": {SERVER_KEY: {}, "other": {}}, "tools": {"exclude": ["replace"]}}
    for bad in BAD_RECORD_FIELDS:                                              # 순수 규칙은 모양이 틀려도 멈추지 않음
        cleaned, changed = unmerge_gemini(settings, bad)
        assert changed and cleaned == {"mcpServers": {"other": {}}, "tools": {"exclude": ["replace"]}}
        merged = merge_gemini(settings, server_entry(PY, "/w", "assist"), allow_shell=False, record=bad)
        assert merged.settings["tools"]["exclude"] == ["replace", "run_shell_command", "write_file"]


# ---------------------------------------------------------------- connect_gemini.bat 흐름(설치 폴더·같은 창 실행)

def _project(root: Path, name: str = "") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "project.json").write_text(json.dumps({"name": name} if name else {}), encoding="utf-8")
    return root


def _bat_argv(name: str, install: Path) -> list[str]:
    """배치의 matfit 줄을 cmd가 펼친 argv로("%PY%" -m ap_pkg_matfit.cli … %*의 가운데, `"%~dp0."` → 설치 폴더 + `.`)."""
    text = (ROOT / name).read_bytes().decode("ascii")
    line = next(ln for ln in text.splitlines() if "-m ap_pkg_matfit.cli" in ln)
    return [os.path.join(str(install), ".") if a == '"%~dp0."' else a for a in line.split()[3:-1]]


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    """CLI 시험용: 현재 폴더·배치 위치 = 설치 폴더(프로젝트 아님), 사용자 설정 = 임시 파일(최근 프로젝트 둘), gemini는
    있음, subprocess.run은 가짜(호출 기록·종료 코드 0), 서버 점검도 가짜(호출 기록; 실제 서버는 통합 시험)."""
    install = tmp_path / "AP PKG MatFit 설치"
    install.mkdir()
    (install / "install.bat").write_text("rem", encoding="ascii")
    monkeypatch.chdir(tmp_path)
    proj = _project(tmp_path / "최근 프로젝트 A", "굽힘 시험")
    other = _project(tmp_path / "older")
    settings = tmp_path / "user" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"recent_projects": [str(proj), str(other)], "pinned_projects": [str(other)]}),
                        encoding="utf-8")
    monkeypatch.setenv("AP_PKG_MATFIT_SETTINGS", str(settings))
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
        return {"tools": 17, "toolset_version": "9.9.9", "server": "matfit", "protocol_version": "x"}

    monkeypatch.setattr(AC, "check_server", fake_check)
    return {"install": install, "proj": proj, "other": other, "settings": settings, "user_dir": settings.parent,
            "calls": calls, "run": fake_run, "checks": checks,
            "RUN": _bat_argv("connect_gemini.bat", install), "UNDO": _bat_argv("disconnect_gemini.bat", install)}


def test_bat_lines_use_install_folder_workspace():
    install = Path("/opt/AP PKG MatFit")
    assert _bat_argv("connect_gemini.bat", install) == [
        "agent", "connect", "--client", "gemini", "--workspace", os.path.join(str(install), "."), "--keep-mode",
        "--quiet", "--check-if-changed", "--require-client", "--run-client"]
    assert _bat_argv("disconnect_gemini.bat", install) == [
        "agent", "disconnect", "--client", "gemini", "--workspace", os.path.join(str(install), ".")]


def test_run_flow_connects_install_folder_and_runs_client_there(tmp_path, capsys, cli_env):
    install, proj, other, settings = cli_env["install"], cli_env["proj"], cli_env["other"], cli_env["settings"]
    RUN = cli_env["RUN"]
    recent_before = settings.read_bytes()
    projects_before = (_snapshot(proj), _snapshot(other))
    cli_env["run"].code = 7
    sigint_before = signal.getsignal(signal.SIGINT)
    capsys.readouterr()
    assert main(RUN) == 7                                              # gemini 종료 코드 그대로
    out = capsys.readouterr()
    (call,) = cli_env["calls"]
    assert call["cmd"] == ["/opt/bin/gemini"] and call["cwd"] == str(install) and set(call["kw"]) == {"env"}   # 작업 폴더 = 설치
    assert call["sigint"] is AC._ignore_sigint                         # 실행 중에는 Ctrl+C를 gemini에 맡김
    assert signal.getsignal(signal.SIGINT) is sigint_before           # 끝나면 되돌림
    entry = _read(install)["mcpServers"][SERVER_KEY]
    assert entry["cwd"] == str(install) and "--project" not in entry["args"]
    assert sorted(p.name for p in install.iterdir()) == [".gemini", "install.bat"]
    (rec,) = _records(cli_env["user_dir"]).values()                    # 기록은 사용자 설정 폴더
    assert rec["workspace"] == str(install) and rec["mode"] == "operate"
    lines = out.out.splitlines()                                       # 처음 연결: 짧은 요약 + 점검 + 실행 안내
    assert lines[0] == f"Gemini CLI를 이 폴더에 연결했습니다(프로그램 단위): {install / '.gemini' / 'settings.json'}"
    assert lines[1] == (f"  더한 것: MCP 서버 {SERVER_KEY}(mcpServers.{SERVER_KEY}, 프로젝트 없이 시작), 연결 모드 "
                        "실행까지(operate, 최고 등급 확정·실행 R2)")
    excluded = rec["excluded_builtin"]
    assert sorted(excluded) == sorted(GEMINI_SHELL_WRITE_TOOLS)
    assert lines[2] == f"  끈 Gemini 내장 도구: {', '.join(excluded)}(이 폴더에서만, 켜려면 --allow-shell)"
    assert lines[3] == "  점검: MCP 서버 시작·도구 17개 확인(toolset 9.9.9)"
    assert "project_recent" in lines[4] and "최근 프로젝트 열어 줘" in lines[4]
    assert "폴더 신뢰" in lines[5] and "disconnect_gemini.bat" in lines[6]
    assert lines[7] == f"Gemini CLI를 엽니다 — 작업 폴더: {install}, 연결 모드 실행까지(operate)"
    assert "최근 프로젝트 열어 줘" in lines[8] and "connect_gemini.bat --check" in lines[8] and len(lines) == 9
    assert "--pick" not in out.out and "종료 코드 7" in out.err and "점검합니다" in out.err
    assert cli_env["checks"] == [(entry["command"], entry["args"], entry["cwd"])]
    assert settings.read_bytes() == recent_before                      # GUI 최근 목록 순서·내용 그대로
    assert (_snapshot(proj), _snapshot(other)) == projects_before      # 프로젝트 폴더에는 아무것도 쓰지 않음
    cli_env["run"].code = 0
    assert main(RUN) == 0
    out = capsys.readouterr()
    lines = out.out.splitlines()
    assert len(lines) == 2 and lines[0].startswith("Gemini CLI를 엽니다")  # 바뀐 것이 없으면 요약·점검 없음
    assert len(cli_env["checks"]) == 1 and "점검" not in out.err and out.err == ""
    assert "ap_pkg_matfit.ui.folder_pick" not in sys.modules            # 폴더 선택 창 없음


@pytest.mark.parametrize("extra", [["--pick"], ["--recent-project"], ["--project", "PROJ"], ["--pick-project"]])
def test_project_options_are_accepted_and_ignored(tmp_path, capsys, cli_env, extra):
    """옛 배치·명령 호환: 프로젝트 선택 옵션은 받기만 하고 쓰지 않는다(한 줄 안내). 프로젝트 폴더는 그대로."""
    proj = cli_env["proj"]
    before = _snapshot(proj)
    argv = [*cli_env["RUN"], *[str(proj) if a == "PROJ" else a for a in extra]]
    capsys.readouterr()
    assert main(argv) == 0
    err = capsys.readouterr().err
    note = [ln for ln in err.splitlines() if ln.startswith("참고: 프로젝트 선택 옵션")]
    shown = {"--pick-project": "--pick"}.get(extra[0], extra[0])
    assert len(note) == 1 and shown in note[0] and "project_open" in note[0]
    assert cli_env["calls"][-1]["cwd"] == str(cli_env["install"]) and _snapshot(proj) == before
    assert not (tmp_path / ".gemini").exists()                         # 현재 폴더에도 쓰지 않음(--workspace)
    capsys.readouterr()
    assert main(["agent", "connect", "--client", "gemini", "--workspace", str(cli_env["install"]), "--json",
                 *[str(proj) if a == "PROJ" else a for a in extra]]) == 0
    cap = capsys.readouterr()
    assert json.loads(cap.out)["data"]["ignored_options"] == [shown] and cap.err == ""


def test_run_flow_cleans_legacy_connections_of_recent_projects(tmp_path, capsys, cli_env):
    """처음 연결 안내에 예전 프로젝트별 연결 정리를 한 줄로 알린다. 기록이 없는 최근 프로젝트는 그대로."""
    legacy = _legacy_project(cli_env["proj"])
    other_before = _snapshot(cli_env["other"])
    capsys.readouterr()
    assert main(cli_env["RUN"]) == 0
    out = capsys.readouterr().out
    line = next(ln for ln in out.splitlines() if "예전 프로젝트별 Gemini 연결" in ln)
    assert "1곳을 정리했습니다" in line and str(legacy) in line
    assert SERVER_KEY not in _read(legacy)["mcpServers"] and not (legacy / GEMINI_RECORD_REL).exists()
    assert _snapshot(cli_env["other"]) == other_before
    assert main(cli_env["RUN"]) == 0 and "예전 프로젝트별" not in capsys.readouterr().out


def test_keep_mode_reuses_user_record_unless_overridden(tmp_path, capsys, cli_env):
    RUN, user_dir, install = cli_env["RUN"], cli_env["user_dir"], cli_env["install"]

    def mode_now() -> tuple:
        return AC.recorded_mode(user_dir, install)

    assert main(RUN) == 0 and mode_now() == ("operate", False)         # 기록 없음 → 기본 operate
    assert main([*RUN, "--mode", "assist", "--allow-shell"]) == 0 and mode_now() == ("assist", True)
    capsys.readouterr()
    assert main(RUN) == 0 and mode_now() == ("assist", True)           # 기록 이어 쓰기
    assert "연결 모드 초안까지(assist), Gemini 셸·파일 쓰기 도구 켬" in capsys.readouterr().out
    assert main([*RUN, "--mode", "read_only"]) == 0 and mode_now() == ("read_only", True)
    assert main([*RUN, "--no-allow-shell"]) == 0 and mode_now() == ("read_only", False)
    assert main(["agent", "connect", "--client", "gemini", "--workspace", str(install)]) == 0
    assert mode_now() == ("operate", False)                            # --keep-mode 없으면 기본 그대로
    AC.record_path(user_dir).write_text(json.dumps({"v": 2, "workspaces": {
        AC._key(install): {"mode": "bogus", "allow_shell": "yes"}}}), encoding="utf-8")
    assert mode_now() == (None, None)
    assert main(RUN) == 0 and mode_now() == ("operate", False)


def test_run_flow_missing_gemini_gives_install_guide_and_does_not_run(tmp_path, monkeypatch, capsys, cli_env):
    monkeypatch.setattr(AC, "gemini_command", lambda which=None: None)
    capsys.readouterr()
    assert main(cli_env["RUN"]) == 4
    cap = capsys.readouterr()
    assert cli_env["calls"] == [] and "npm install -g @google/gemini-cli" in cap.err and "NOT_FOUND" in cap.err
    assert "연결 설정은 끝났습니다" in cap.err and _settings(cli_env["install"]).is_file()
    assert "Gemini CLI를 엽니다" not in cap.out


def test_cli_quiet_require_client_and_run_client_guards(tmp_path, monkeypatch, capsys, cli_env):
    install, settings = cli_env["install"], cli_env["settings"]
    before = settings.read_bytes()
    base = ["agent", "connect", "--client", "gemini", "--workspace", str(install), "--mode", "assist"]
    capsys.readouterr()
    assert main([*base, "--quiet", "--require-client"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Gemini CLI를 이 폴더에 연결했습니다") and "점검:" not in out   # 점검은 요청할 때만
    assert main([*base, "--quiet", "--require-client"]) == 0
    assert capsys.readouterr().out == ""                               # 바뀐 것이 없으면 아무것도 출력하지 않음
    assert main(base) == 0
    out = capsys.readouterr().out
    assert "connect_gemini.bat을 두 번 클릭하세요" in out and "프로젝트·폴더 선택 없음" in out and "변경: 없음" in out
    assert f"작업 폴더: {install}" in out and "project_open" in out
    assert cli_env["checks"] == []
    monkeypatch.setattr(AC, "gemini_command", lambda which=None: None)
    assert main([*base, "--require-client", "--json"]) == 4
    env = json.loads(capsys.readouterr().out.strip())
    assert env["ok"] is False and env["error"]["code"] == "NOT_FOUND" and env["error"]["install_guide"]
    assert env["data"]["settings_path"].endswith("settings.json") and env["data"]["workspace"] == str(install)
    for extra in (["--json"], ["--dry-run"]):
        assert main([*base, "--run-client", *extra]) == 3
    assert cli_env["calls"] == [] and settings.read_bytes() == before   # 최근 목록을 쓰지 않음
    assert sorted(p.name for p in install.iterdir()) == [".gemini", "install.bat"]


def test_run_flow_checks_server_only_when_settings_change(tmp_path, monkeypatch, capsys, cli_env):
    """`--check-if-changed`: 처음 연결·모드 변경일 때만 서버 점검(매일 실행은 빠르게), `--check`면 늘. 점검이 실패하면
    gemini를 열지 않고 INVALID_STATE(5)(설정은 이미 썼으므로 다음 실행은 점검 없이 연다)."""
    RUN, checks, calls = cli_env["RUN"], cli_env["checks"], cli_env["calls"]
    assert main(RUN) == 0 and len(checks) == 1                         # 처음 연결
    assert "--project" not in checks[0][1] and checks[0][2] == str(cli_env["install"])
    assert main(RUN) == 0 and len(checks) == 1                         # 바뀐 것 없음 → 점검 없음
    capsys.readouterr()
    assert main([*RUN, "--mode", "assist"]) == 0 and len(checks) == 2  # 모드 변경 → 요약 + 점검
    out = capsys.readouterr().out
    assert "연결했습니다" in out and "연결 모드 초안까지(assist, 최고 등급 초안 쓰기 R1)" in out and "점검: MCP 서버" in out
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
    assert AC.recorded_mode(cli_env["user_dir"], cli_env["install"]) == ("read_only", False)
    assert main(RUN) == 0 and len(calls) == 5                          # 다음 실행: 바뀐 것 없음 → 점검 없이 연다


def test_disconnect_flow_undoes_install_folder_and_optional_legacy_project(tmp_path, capsys, cli_env):
    """disconnect_gemini.bat: 설치 폴더 연결을 해제(기록된 것만)하고 작업 폴더를 보인다. `--project PATH`면 그 프로젝트의
    예전 연결도 해제, `--pick`·`--recent-project`는 받기만 한다. 최근 목록은 바꾸지 않는다."""
    install, settings, UNDO = cli_env["install"], cli_env["settings"], cli_env["UNDO"]
    _write(install, {"mcpServers": {"other": {"command": "node"}}})
    assert main(cli_env["RUN"]) == 0 and SERVER_KEY in _read(install)["mcpServers"]
    before = settings.read_bytes()
    capsys.readouterr()
    assert main(UNDO) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("Gemini CLI 연결 해제: ") and out[1] == f"  작업 폴더: {install}"
    assert out[2].startswith("  변경: 예") and out[-1] == "  다시 연결은 connect_gemini.bat"
    assert _read(install) == {"mcpServers": {"other": {"command": "node"}}}
    assert not AC.record_path(cli_env["user_dir"]).exists() and settings.read_bytes() == before
    legacy = _legacy_project(tmp_path / "예전 프로젝트")
    capsys.readouterr()
    assert main([*UNDO, "--project", str(legacy), "--pick"]) == 0
    cap = capsys.readouterr()
    assert f"  예전 프로젝트 연결: {legacy} — 변경: 예" in cap.out and "변경: 없음(matfit 항목이 없음)" in cap.out
    (note,) = [ln for ln in cap.err.splitlines() if ln.startswith("참고: 프로젝트 선택 옵션")]
    assert "--pick" in note and "--project" not in note                # disconnect의 --project는 예전 연결 해제
    assert SERVER_KEY not in _read(legacy)["mcpServers"] and not (legacy / GEMINI_RECORD_REL).exists()
    assert main([*UNDO, "--project", str(tmp_path / "없음")]) == 4      # 프로젝트가 아니면 아무것도 안 함
    capsys.readouterr()
    assert main([*UNDO, "--json"]) == 0
    d = json.loads(capsys.readouterr().out)["data"]
    assert d["changed"] is False and d["legacy_project"] is None and d["workspace"] == str(install)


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


# ---------------------------------------------------------------- 검증 결함 회귀(D1·D2·D3)

def test_cli_connect_with_bad_legacy_record_in_recent_list_succeeds_every_time(tmp_path, capsys, cli_env):
    """D1: GUI 최근 목록의 예전 기록 모양이 틀려도 `--json` 연결은 성공(`legacy_failed`), 매일 실행도 그대로 연다."""
    proj = _legacy_project(cli_env["proj"])
    (proj / GEMINI_RECORD_REL).write_text(json.dumps({"excluded_builtin": 5}), encoding="utf-8")
    base = ["agent", "connect", "--client", "gemini", "--workspace", str(cli_env["install"]), "--json"]
    capsys.readouterr()
    for _ in range(2):
        assert main(base) == 0
        d = json.loads(capsys.readouterr().out)["data"]
        assert d["legacy_cleaned"] == [] and [f["path"] for f in d["legacy_failed"]] == [str(proj)]
    assert main(cli_env["RUN"]) == 0
    assert "예전 프로젝트별 Gemini 연결을 정리하지 못했습니다" in capsys.readouterr().out
    assert cli_env["calls"][-1]["cwd"] == str(cli_env["install"])


@pytest.mark.parametrize("cmd,target", [("connect", "connect_gemini"), ("disconnect", "disconnect_gemini")])
def test_agent_commands_give_envelope_for_unexpected_errors(tmp_path, monkeypatch, capsys, cli_env, cmd, target):
    """D1: 분류되지 않은 예외도 `--json`이면 §3 봉투(INTERNAL, 종료 1), 사람용이면 표준 오류 한 줄."""
    def boom(*a, **kw):
        raise TypeError("'int' object is not iterable")

    monkeypatch.setattr(AC, target, boom)
    argv = ["agent", cmd, "--client", "gemini", "--workspace", str(cli_env["install"])]
    capsys.readouterr()
    assert main([*argv, "--json"]) == 1
    cap = capsys.readouterr()
    env = json.loads(cap.out)
    assert env["ok"] is False and env["error"]["code"] == "INTERNAL" and cap.err == ""
    assert env["error"]["message"] == internal_error("TypeError: 'int' object is not iterable") and env["toolset_version"]
    assert main(argv) == 1
    cap = capsys.readouterr()
    assert cap.out == "" and cap.err.startswith("프로그램 내부 오류입니다(TypeError") and cap.err.rstrip().endswith("(INTERNAL)")


def test_disconnect_project_failure_is_a_sub_result_with_full_paths(tmp_path, capsys, cli_env):
    """D2: `disconnect --project P`에서 P의 설정이 JSON이 아니어도 작업 폴더 해제는 성공(종료 0)하고 P는
    `legacy_project.error`(전체 경로)로 알린다. P의 파일은 그대로."""
    install, UNDO = cli_env["install"], cli_env["UNDO"]
    broken = _legacy_project(tmp_path / "예전 깨짐")
    raw = _write(broken, "{ // 주석\n}")
    before = _snapshot(broken)
    assert main(cli_env["RUN"]) == 0
    capsys.readouterr()
    assert main([*UNDO, "--project", str(broken), "--json"]) == 0
    d = json.loads(capsys.readouterr().out)["data"]
    assert d["changed"] is True and SERVER_KEY not in _read(install).get("mcpServers", {})   # 작업 폴더는 해제됨
    lp = d["legacy_project"]
    assert lp["path"] == lp["project"] == str(broken) and lp["removed"] is False
    assert lp["error"]["code"] == "INVALID_INPUT" and str(_settings(broken)) in lp["error"]["message"]
    assert _snapshot(broken) == before and _settings(broken).read_bytes() == raw
    assert main([*UNDO, "--project", str(broken)]) == 0
    out = capsys.readouterr().out
    assert f"  예전 프로젝트 연결: {broken} — 해제하지 못했습니다(INVALID_INPUT): " in out
    assert str(_settings(broken)) in out and "  다시 연결은 connect_gemini.bat" in out
    good = _legacy_project(tmp_path / "예전 정상")
    assert main([*UNDO, "--project", str(good), "--json"]) == 0
    lp = json.loads(capsys.readouterr().out)["data"]["legacy_project"]
    assert (lp["path"], lp["removed"], lp["error"], lp["changed"]) == (str(good), True, None, True)
    _write(install, "{ /* x */ }")                                     # 작업 폴더 설정이 JSON이 아니면 전체 실패(3)
    assert main(UNDO) == 3
    assert str(_settings(install)) in capsys.readouterr().err


def test_connect_reads_recent_list_without_touching_corrupt_user_settings(tmp_path, capsys, cli_env):
    """D3: 사용자 설정(GUI 최근 목록)이 깨져 있어도 connect는 이름을 바꾸거나 쓰지 않고 빈 목록으로 본다
    (`settings_note`)."""
    settings = cli_env["settings"]
    settings.write_text("{깨진", encoding="utf-8")
    raw = settings.read_bytes()
    capsys.readouterr()
    assert main(["agent", "connect", "--client", "gemini", "--workspace", str(cli_env["install"]), "--json"]) == 0
    d = json.loads(capsys.readouterr().out)["data"]
    assert d["legacy_cleaned"] == [] and str(settings) in d["settings_note"]
    assert settings.read_bytes() == raw and not settings.with_name("settings.json.bad").exists()
    settings.write_text(json.dumps({"recent_projects": []}), encoding="utf-8")
    assert main(["agent", "connect", "--client", "gemini", "--workspace", str(cli_env["install"]), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["settings_note"] is None
