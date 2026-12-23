"""Codex CLI·Claude Code 원클릭 연결(단계 20 §10.6): 클라이언트 표, Codex `.codex/config.toml` 고정 틀(TOML 이스케이프
왕복 — Windows 역슬래시·공백·한글·따옴표), 파일 소유 규칙(기록의 sha256이 같을 때만 바꾸고 지움, 사용자 파일·고친 파일은
그대로 두고 조각 안내), Claude `.mcp.json`·`.claude/settings.local.json` 병합·해제(사용자 항목 보존, 이 연결이 만든 파일이
`{}`가 되면 지움), `--allow-shell`, `--keep-mode`(클라이언트별 기록), `--dry-run`, Codex 폴더 신뢰 점검(가짜 CODEX_HOME,
읽기만), CLI(`--client` 선택지·오류 봉투·같은 창 실행·설치 안내·해제), 사용자 전역 설정 불변, 배치 4개(ASCII·CRLF·명령 줄),
설치 파일·README·.gitignore. Gemini 동작은 `test_agent_connect.py`가 그대로 지킨다."""
from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import subprocess
import tomllib
from datetime import datetime
from pathlib import Path

import pytest

from ap_pkg_matfit import agent_connect as AC
from ap_pkg_matfit.agent.client_config import (
    CLAUDE_SHELL_WRITE_TOOLS, CLIENT_SPECS, CLIENTS, CODEX_ENV_VARS, CODEX_PROGRAM_ENV_VARS, CODEX_SHELL_FEATURES,
    CODEX_SOLVER_ENV_VARS, codex_config, codex_config_text, codex_extra_keys, codex_file_state, codex_managed_diff,
    codex_server_entry,
    codex_strip_managed, merge_claude_local, merge_mcp_json, toml_document, toml_string, unmerge_claude_local,
    unmerge_mcp_json,
)
from ap_pkg_matfit.cli import build_parser, main
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

ROOT = Path(__file__).resolve().parents[2]
PY = os.path.abspath("/opt/py/bin/python")
T1 = datetime(2026, 12, 23, 10, 0, 0)
T2 = datetime(2026, 12, 23, 10, 0, 5)
NO_CLIENT = {"which": lambda name: None}
DENY = list(CLAUDE_SHELL_WRITE_TOOLS)


@pytest.fixture
def rec_dir(tmp_path) -> Path:
    d = tmp_path / "사용자 설정"
    d.mkdir()
    return d


@pytest.fixture
def ws(tmp_path) -> Path:
    d = tmp_path / "AP PKG 설치 (한글)"
    d.mkdir()
    return d


def _records(rec_dir: Path, client: str) -> dict:
    p = AC.record_path(rec_dir, client)
    return json.loads(p.read_text(encoding="utf-8"))["workspaces"] if p.is_file() else {}


def _codex(ws: Path, rec_dir: Path, **kw):
    return AC.connect_codex(ws, kw.pop("mode", "operate"), record_dir=rec_dir, python=PY, now=kw.pop("now", T1),
                            **NO_CLIENT, **kw)


def _claude(ws: Path, rec_dir: Path, **kw):
    return AC.connect_claude(ws, kw.pop("mode", "operate"), record_dir=rec_dir, python=PY, now=kw.pop("now", T1),
                             **NO_CLIENT, **kw)


def _cfg(ws: Path) -> Path:
    return ws / ".codex" / "config.toml"


def _mcp(ws: Path) -> Path:
    return ws / ".mcp.json"


def _local(ws: Path) -> Path:
    return ws / ".claude" / "settings.local.json"


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _put(path: Path, data: object) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2)).encode("utf-8")
    path.write_bytes(raw)
    return raw


def _tree(root: Path) -> dict:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


# ---------------------------------------------------------------- 클라이언트 표

def test_client_table_has_three_clients_with_own_files_records_and_bats():
    assert CLIENTS == ("gemini", "codex", "claude") and tuple(CLIENT_SPECS) == CLIENTS
    codex, claude = CLIENT_SPECS["codex"], CLIENT_SPECS["claude"]
    assert (codex.command, codex.client_name, codex.settings_rel, codex.record_rel) == (
        "codex", "codex-cli", ".codex/config.toml", "agent/connect_codex.json")
    assert (claude.command, claude.client_name, claude.settings_rel, claude.record_rel) == (
        "claude", "claude-code", ".mcp.json", "agent/connect_claude.json")
    assert codex.builtin_off == ("shell_tool", "unified_exec")
    assert claude.builtin_off == ("Bash", "PowerShell", "Edit", "Write", "NotebookEdit")
    assert "npm install -g @openai/codex" in codex.install_cmds
    assert any("winget install Anthropic.ClaudeCode" in c for c in claude.install_cmds)
    assert "Trust and continue" in codex.trust_hint and "Open restricted" in codex.trust_hint
    for spec in CLIENT_SPECS.values():
        assert (spec.connect_bat, spec.disconnect_bat) == (f"connect_{spec.client}.bat", f"disconnect_{spec.client}.bat")
        assert (ROOT / spec.connect_bat).is_file() and (ROOT / spec.disconnect_bat).is_file()
    assert (CLIENT_SPECS["gemini"].connect_bat, CLIENT_SPECS["gemini"].disconnect_bat) == (AC.CONNECT_BAT,
                                                                                           AC.DISCONNECT_BAT)


# ---------------------------------------------------------------- Codex TOML 고정 틀

WIN_PY = 'C:\\Users\\김 "R&D"\\AppData\\Local\\Programs\\AP_PKG_MatFit\\matfit.exe'
WIN_WS = "D:\\AP PKG 설치\\탭\there\\"


def test_codex_toml_round_trips_windows_paths_quotes_korean_and_control_characters():
    entry = codex_server_entry(WIN_PY, WIN_WS, "assist", frozen=True)
    assert entry == {"command": WIN_PY, "args": ["mcp", "--mode", "assist", "--client-name", "codex-cli"],
                     "cwd": WIN_WS, "env_vars": list(CODEX_ENV_VARS), "startup_timeout_sec": 60,
                     "tool_timeout_sec": 600}
    text = codex_config_text(entry, allow_shell=False)
    assert tomllib.loads(text) == codex_config(entry, allow_shell=False)
    assert tomllib.loads(text)["mcp_servers"]["matfit"]["command"] == WIN_PY
    assert tomllib.loads(text)["sandbox_mode"] == "read-only"
    assert tomllib.loads(text)["features"] == {"shell_tool": False, "unified_exec": False}
    assert "김" in text and "\\t" in text and "\t" not in text                     # 비ASCII 그대로, 제어 문자 이스케이프
    assert text.startswith("# pkg_matfit 연결이 쓴 Codex CLI") and text.endswith("tool_timeout_sec = 600\n")
    head = text.splitlines()
    assert head.index('sandbox_mode = "read-only"') < head.index("[features]") < head.index("[mcp_servers.matfit]")
    shell = codex_config_text(entry, allow_shell=True)
    assert tomllib.loads(shell) == {"mcp_servers": {"matfit": entry}}
    assert "sandbox_mode" not in shell and "[features]" not in shell
    assert toml_string('a\\b"c\x01\x7f') == '"a\\\\b\\"c\\u0001\\u007F"'


def test_codex_text_that_cannot_be_written_is_internal_error():
    entry = codex_server_entry(PY, "/w/\udcff", "operate")                     # 짝 없는 서로게이트(UTF-8로 못 씀)
    with pytest.raises(MatfitError) as e:
        codex_config_text(entry, allow_shell=False)
    assert e.value.code == ErrorCode.INTERNAL


def test_codex_file_state_ownership_rules():
    text = "x = 1\n"
    assert codex_file_state(None, text, None) == "absent"
    assert codex_file_state(b"x = 1\n", text, None) == "same"
    old = b"x = 0\n"
    assert codex_file_state(old, text, {"written_sha256": hashlib.sha256(old).hexdigest()}) == "ours"
    assert codex_file_state(old, text, {"written_sha256": "0" * 64}) == "foreign"
    assert codex_file_state(old, text, None) == "foreign"
    assert codex_file_state(old, text, {"written_sha256": 5}) == "foreign"


def test_codex_env_vars_pass_program_and_public_solver_license_mpi_names_only():
    """Codex는 stdio 서버에 기본 몇 개 + `env_vars`만 넘기고, 서버가 띄운 worker·솔버는 그 환경을 물려받는다(§10.6 메모)."""
    assert CODEX_ENV_VARS == (*CODEX_PROGRAM_ENV_VARS, *CODEX_SOLVER_ENV_VARS)
    assert {"LSTC_LICENSE", "LSTC_LICENSE_SERVER", "ANSYSLMD_LICENSE_FILE", "ANSYSLI_SERVERS", "LM_LICENSE_FILE",
            "I_MPI_ROOT", "MSMPI_BIN", "MPI_ROOT"} <= set(CODEX_SOLVER_ENV_VARS)
    assert len(set(CODEX_ENV_VARS)) == len(CODEX_ENV_VARS)
    assert all(re.fullmatch(r"[A-Z][A-Z0-9_]*", n) for n in CODEX_ENV_VARS)        # 이름만(값·= 없음)
    assert not any("TOKEN" in n or "SECRET" in n or "PASSWORD" in n for n in CODEX_ENV_VARS)
    entry = codex_server_entry(PY, "/w", "operate")
    assert entry["env_vars"] == list(CODEX_ENV_VARS)
    assert tomllib.loads(codex_config_text(entry, allow_shell=False))["mcp_servers"]["matfit"]["env_vars"] == list(
        CODEX_ENV_VARS)


def test_codex_managed_diff_rules():
    entry = codex_server_entry(PY, "/w", "operate")
    ours = codex_config(entry, allow_shell=False)
    assert codex_managed_diff(ours, entry, allow_shell=False) == []
    extra = json.loads(json.dumps(ours))
    extra.update(model="gpt-5", profiles={"x": {"model": "o3"}})
    extra["features"]["web_search"] = True
    extra["mcp_servers"]["matfit"]["tools"] = {"run_submit": {"approval_mode": "approve"}}     # Codex가 더한 것 같은 덤
    extra["mcp_servers"]["matfit"]["env_vars"] = ["SITE_LICENSE", *CODEX_ENV_VARS]           # 이름 더하기는 덤
    extra["mcp_servers"]["other"] = {"command": "node"}
    assert codex_managed_diff(extra, entry, allow_shell=False) == []
    bad = json.loads(json.dumps(extra))
    bad["mcp_servers"]["matfit"]["env_vars"] = ["APPDATA"]
    bad["mcp_servers"]["matfit"]["startup_timeout_sec"] = True                                # 참/거짓 ≠ 숫자
    bad["features"]["shell_tool"] = 0
    assert [k for k, _, _ in codex_managed_diff(bad, entry, allow_shell=False)] == [
        "mcp_servers.matfit.env_vars", "mcp_servers.matfit.startup_timeout_sec", "features.shell_tool"]
    assert codex_managed_diff({"model": "x"}, entry, allow_shell=False) == [("mcp_servers.matfit", None, entry)]
    shell = codex_config(entry, allow_shell=True)
    assert codex_managed_diff(shell, entry, allow_shell=True) == []
    assert codex_managed_diff({**shell, "sandbox_mode": "workspace-write"}, entry, allow_shell=True) == []  # 사람 선택
    assert [k for k, _, _ in codex_managed_diff(ours, entry, allow_shell=True)] == [          # 켜 달라는데 꺼진 채
        "sandbox_mode", "features.shell_tool", "features.unified_exec"]
    assert [k for k, _, _ in codex_managed_diff(shell, entry, allow_shell=False)] == [
        "sandbox_mode", "features.shell_tool", "features.unified_exec"]
    text = codex_config_text(entry, allow_shell=False)
    with_extra = (text + '\n[mcp_servers.other]\ncommand = "node"\n').encode()                # 허용 덤(다른 서버)
    assert codex_file_state(with_extra, text, None) == "foreign"                             # entry 없이는 예전 규칙
    assert codex_file_state(with_extra, text, None, entry=entry) == "ours_with_extras"
    assert codex_file_state(with_extra, text, None, entry=entry, allow_shell=True) == "foreign"
    assert codex_file_state(b"\xef\xbb\xbf" + with_extra, text, None, entry=entry) == "ours_with_extras"   # BOM
    assert codex_file_state(with_extra + b"[[[\n", text, None, entry=entry) == "foreign"     # TOML 아님
    with_profile = (text + '\n[profiles.x]\nmodel = "o3"\n').encode()                          # 허용 덤 아님
    assert codex_file_state(with_profile, text, None, entry=entry) == "foreign"
    rest = codex_strip_managed(extra, allow_shell=False)
    assert rest == {"model": "gpt-5", "profiles": {"x": {"model": "o3"}}, "features": {"web_search": True},
                    "mcp_servers": {"other": {"command": "node"}}}
    assert codex_strip_managed(ours, allow_shell=False) == {}
    assert codex_strip_managed({**shell, "sandbox_mode": "workspace-write"}, allow_shell=True) == {
        "sandbox_mode": "workspace-write"}


def _insert(text: str, where: str, add: str) -> str:
    """우리 틀에 한 조각 더하기: top = 첫 줄(sandbox_mode) 위 최상위 키, features = [features] 표 안, end = 파일 끝(TOML
    규칙상 마지막 표 [mcp_servers.matfit] 안 — 표 머리 줄이 있으면 새 표)."""
    if where == "top":
        return text.replace('sandbox_mode = "read-only"\n', add + 'sandbox_mode = "read-only"\n', 1)
    if where == "features":
        return text.replace("[features]\n", "[features]\n" + add, 1)
    return text + add


# Verifier 2026-12-23 재현: 관리 값은 같지만 Codex 동작을 바꾸는 설정 — 허용 덤이 아니라 사람이 고친 파일(연결 거절)
REFUSED_EXTRAS = [
    pytest.param("top", 'default_permissions = ":danger-full-access"\n', "default_permissions",
                 id="default_permissions"),
    pytest.param("top", 'approval_policy = "never"\n', "approval_policy", id="approval_policy"),
    pytest.param("top", 'profile = "fast"\n', "profile", id="profile"),
    pytest.param("top", 'shell_environment_policy = { inherit = "all" }\n', "shell_environment_policy",
                 id="shell_environment_policy"),
    pytest.param("end", '\n[permissions.x]\nnetwork = true\n', "permissions", id="permissions_table"),
    pytest.param("features", "web_search = true\n", "features.web_search", id="features_other_key"),
    pytest.param("end", "enabled = false\n", "mcp_servers.matfit.enabled", id="matfit_enabled"),
    pytest.param("end", 'env = { AP_PKG_MATFIT_SETTINGS = "/x" }\n', "mcp_servers.matfit.env", id="matfit_env"),
    pytest.param("end", 'url = "http://127.0.0.1:9/mcp"\n', "mcp_servers.matfit.url", id="matfit_url"),
    pytest.param("end", '\n[mcp_servers.matfit.tools.run_submit]\napproval_mode = "approve"\nenabled = false\n',
                 "mcp_servers.matfit.tools.run_submit.enabled", id="tool_other_key"),
]
ACCEPTED_EXTRAS = [
    pytest.param("end", '\n[mcp_servers.other]\ncommand = "node"\nargs = ["x.js"]\nenabled = false\n'
                 'env = { TOKEN_FILE = "/t" }\n', id="other_mcp_server"),
    pytest.param("end", '\n[mcp_servers.matfit.tools.run_submit]\napproval_mode = "approve"\n'
                 'output_token_limit = 20000\n\n[mcp_servers.matfit.tools.result_run_digest]\n'
                 'approval_mode = "prompt"\n', id="per_tool_approval"),
]


@pytest.mark.parametrize(("where", "add", "key"), REFUSED_EXTRAS)
def test_codex_extras_outside_the_allowlist_make_a_user_edited_file(where, add, key):
    entry = codex_server_entry(PY, "/w", "operate")
    text = codex_config_text(entry, allow_shell=False)
    raw = _insert(text, where, add).encode("utf-8")
    data = tomllib.loads(raw.decode("utf-8"))
    assert codex_managed_diff(data, entry, allow_shell=False) == []                         # 관리 값은 같음
    assert [k for k, _ in codex_extra_keys(data, entry, allow_shell=False)] == [key]
    assert codex_file_state(raw, text, None, entry=entry) == "foreign"


@pytest.mark.parametrize(("where", "add"), ACCEPTED_EXTRAS)
def test_codex_allowed_extras_are_other_mcp_servers_and_per_tool_approval(where, add):
    entry = codex_server_entry(PY, "/w", "operate")
    text = codex_config_text(entry, allow_shell=False)
    raw = _insert(text, where, add).encode("utf-8")
    assert codex_extra_keys(tomllib.loads(raw.decode("utf-8")), entry, allow_shell=False) == []
    assert codex_file_state(raw, text, None, entry=entry) == "ours_with_extras"
    with_names = raw.replace(b'env_vars = ["APPDATA", ', b'env_vars = ["SITE_LICENSE", "APPDATA", ', 1)
    assert codex_file_state(with_names, text, None, entry=entry) == "ours_with_extras"       # env_vars 이름 더하기


def test_codex_extra_keys_shapes_and_allow_shell():
    entry = codex_server_entry(PY, "/w", "operate")
    ours = codex_config(entry, allow_shell=False)
    shell = codex_config(entry, allow_shell=True)
    odd = json.loads(json.dumps(ours))
    odd["mcp_servers"]["matfit"]["tools"] = 5
    assert codex_extra_keys(odd, entry, allow_shell=False) == [("mcp_servers.matfit.tools", 5)]
    odd["mcp_servers"]["matfit"]["tools"] = {"run.submit": 5, "x": {}}
    assert codex_extra_keys(odd, entry, allow_shell=False) == [('mcp_servers.matfit.tools."run.submit"', 5)]
    assert codex_extra_keys({"model": "x"}, entry, allow_shell=False) == [("model", "x")]   # matfit 표 없음도 셈
    assert codex_extra_keys({**ours, "features": 5}, entry, allow_shell=False) == []        # 관리 값 차이로 알림
    # --allow-shell: 이 연결은 sandbox_mode·[features]를 쓰지 않는다 — 사람이 고른 값은 덤 아님, 우리 제한 값은 관리 값 차이
    assert codex_extra_keys(shell, entry, allow_shell=True) == []
    assert codex_extra_keys({**shell, "sandbox_mode": "danger-full-access"}, entry, allow_shell=True) == [
        ("sandbox_mode", "danger-full-access")]
    assert codex_extra_keys({**shell, "features": {"shell_tool": True}}, entry, allow_shell=True) == [
        ("features.shell_tool", True)]
    assert codex_extra_keys(ours, entry, allow_shell=True) == []                             # 겹쳐 알리지 않음
    assert [k for k, _, _ in codex_managed_diff(ours, entry, allow_shell=True)] == [
        "sandbox_mode", "features.shell_tool", "features.unified_exec"]
    text = codex_config_text(entry, allow_shell=True)
    picked = ('sandbox_mode = "workspace-write"\n' + text).encode()
    assert codex_file_state(picked, text, None, entry=entry, allow_shell=True) == "foreign"


def test_toml_document_round_trips_simple_types_and_refuses_the_rest():
    data = {"model": "gpt-5", "n": -3, "x": 0.25, "big": 1e300, "on": False, "names": ["a", "김 \"b\"", "c\\d"],
            "nested": [[1, 2], ["x"]], "rows": [{"a": 1, "b": {"c": "d"}}, {}],
            "profiles": {"fast lane": {"model": "o3", "deep": {"k": True}}, "empty": {}},
            "mcp_servers": {"other": {"command": "C:\\Program Files\\node.exe", "args": []}}}
    text = toml_document(data, "# 머리\n")
    assert text.startswith("# 머리\n") and tomllib.loads(text) == data
    assert '[profiles."fast lane"]' in text and "[profiles.empty]" in text
    assert toml_document({}) == ""
    for bad in ({"when": datetime(2026, 12, 23)}, {"x": float("nan")}, {"s": "\udcff"}):
        with pytest.raises(ValueError):
            toml_document(bad)


# ---------------------------------------------------------------- Codex connect·disconnect

def test_connect_codex_creates_owned_file_and_record_and_is_idempotent(ws, rec_dir):
    d = _codex(ws, rec_dir)
    cfg = _cfg(ws)
    text = cfg.read_text(encoding="utf-8")
    entry = tomllib.loads(text)["mcp_servers"]["matfit"]
    assert entry["command"] == PY and entry["cwd"] == str(ws) and "--project" not in entry["args"]
    assert entry["args"] == ["-m", "ap_pkg_matfit.cli", "mcp", "--mode", "operate", "--client-name", "codex-cli"]
    assert d["client"] == "codex" and d["changed"] and d["backup_path"] is None and d["server"] == entry
    assert d["excluded_builtin"] == list(CODEX_SHELL_FEATURES) and d["sandbox_mode"] == "read-only"
    assert d["record_path"] == str(rec_dir / "agent" / "connect_codex.json") and d["client_trust"] is None
    assert d["legacy_cleaned"] == [] and d["files"] == [{"path": str(cfg), "backup_path": None, "changed": True}]
    assert "connect_codex.bat을 두 번 클릭하세요" in d["next"][0] and "Codex에게" in d["next"][1]
    assert any('"Trust and continue"' in s for s in d["next"]) and any("/mcp" in s for s in d["next"])
    assert any("codex 명령을 찾지 못했습니다" in s for s in d["next"])
    assert d["next"][-1] == f'해제: disconnect_codex.bat 또는 matfit agent disconnect --client codex --workspace "{ws}"'
    (rec,) = _records(rec_dir, "codex").values()
    assert rec["written_sha256"] == hashlib.sha256(cfg.read_bytes()).hexdigest()
    assert rec["created_files"] == [".codex", ".codex/config.toml"] and rec["mode"] == "operate"
    assert not (rec_dir / "agent" / "connect_gemini.json").exists() and not (ws / ".gemini").exists()
    raw, rec_raw = cfg.read_bytes(), AC.record_path(rec_dir, "codex").read_bytes()
    again = _codex(ws, rec_dir, now=T2)
    assert again["changed"] is False and again["backup_path"] is None
    assert cfg.read_bytes() == raw and AC.record_path(rec_dir, "codex").read_bytes() == rec_raw   # 기록도 그대로
    assert sorted(p.name for p in cfg.parent.iterdir()) == ["config.toml"]
    moved = _codex(ws, rec_dir, mode="assist", now=T2)                          # 모드 변경 → 백업 후 새로 씀
    assert moved["changed"] and Path(moved["backup_path"]).read_bytes() == raw
    assert moved["backup_path"].endswith("config.toml.bak-20261223-100005")
    assert "assist" in tomllib.loads(cfg.read_text(encoding="utf-8"))["mcp_servers"]["matfit"]["args"]
    (rec,) = _records(rec_dir, "codex").values()
    assert rec["created_files"] == [".codex", ".codex/config.toml"]             # 처음 만든 것을 기억
    assert AC.recorded_mode(rec_dir, ws, "codex") == ("assist", False) and AC.recorded_mode(rec_dir, ws) == (None, None)


def test_connect_codex_leaves_user_or_hand_edited_file_alone_with_snippet(ws, rec_dir):
    user = _put(_cfg(ws), 'model = "gpt-5"\n')
    with pytest.raises(MatfitError) as e:
        _codex(ws, rec_dir)
    assert e.value.code == ErrorCode.INVALID_STATE and str(_cfg(ws)) in e.value.message
    detail = dict(e.value.detail)
    assert detail["snippet_file"] == ".codex/config.toml"
    assert tomllib.loads(detail["manual_snippet"])["mcp_servers"]["matfit"]["command"] == PY
    assert _cfg(ws).read_bytes() == user and not AC.record_path(rec_dir, "codex").exists()
    assert [i.path for i in e.value.issues] == [".codex/config.toml"]          # matfit 항목 없는 사용자 파일: 예전 문구
    _cfg(ws).unlink()
    _codex(ws, rec_dir)
    edited = _cfg(ws).read_bytes().replace(b"tool_timeout_sec = 600", b"tool_timeout_sec = 30")
    _cfg(ws).write_bytes(edited)                                                 # 사람이 관리 값을 고침
    for mode in ("operate", "assist"):
        with pytest.raises(MatfitError) as e:
            _codex(ws, rec_dir, mode=mode)
        paths = [i.path for i in e.value.issues]
        assert ".codex/config.toml:mcp_servers.matfit.tool_timeout_sec" in paths
        assert ("mcp_servers.matfit.args" in e.value.message) is (mode == "assist")
    assert e.value.issues[-1].message == "지금 30 · 이 연결 값 600"
    assert _cfg(ws).read_bytes() == edited
    d = AC.disconnect_codex(ws, record_dir=rec_dir, now=T2)
    assert (d["kept"], d["changed"], d["removed_server"]) == ("modified", False, False)
    assert _cfg(ws).read_bytes() == edited and not AC.record_path(rec_dir, "codex").exists()
    d = AC.disconnect_codex(ws, record_dir=rec_dir, now=T2)
    assert d["kept"] == "no_record" and d["had_record"] is False and _cfg(ws).read_bytes() == edited


def test_disconnect_codex_deletes_own_unchanged_file_and_keeps_backup(ws, rec_dir):
    _codex(ws, rec_dir)
    raw = _cfg(ws).read_bytes()
    d = AC.disconnect_codex(ws, record_dir=rec_dir, now=T2)
    assert d["changed"] and d["removed_server"] and d["kept"] is None and d["had_record"]
    assert d["removed_files"] == [".codex/config.toml"] and d["restored_builtin"] == list(CODEX_SHELL_FEATURES)
    assert not _cfg(ws).exists() and Path(d["backup_path"]).read_bytes() == raw
    assert [p.name for p in (ws / ".codex").iterdir()] == ["config.toml.bak-20261223-100005"]   # 폴더·백업은 남김
    assert not AC.record_path(rec_dir, "codex").exists()
    again = AC.disconnect_codex(ws, record_dir=rec_dir, now=T2)
    assert again["changed"] is False and again["kept"] is None and again["had_record"] is False


def test_codex_allow_shell_and_dry_run(ws, rec_dir):
    preview = _codex(ws, rec_dir, dry_run=True)
    assert preview["dry_run"] and preview["changed"] and tomllib.loads(preview["preview"])["sandbox_mode"]
    assert list(ws.iterdir()) == [] and not AC.record_path(rec_dir, "codex").exists()
    d = _codex(ws, rec_dir, allow_shell=True)
    data = tomllib.loads(_cfg(ws).read_text(encoding="utf-8"))
    assert "sandbox_mode" not in data and "features" not in data and d["excluded_builtin"] == []
    assert d["sandbox_mode"] is None and AC.recorded_mode(rec_dir, ws, "codex") == ("operate", True)
    back = _codex(ws, rec_dir)                                                   # 다시 끄면 틀이 바뀜(우리 파일)
    assert back["changed"] and tomllib.loads(_cfg(ws).read_text(encoding="utf-8"))["sandbox_mode"] == "read-only"
    before = _tree(ws)
    undo = AC.disconnect_codex(ws, record_dir=rec_dir, dry_run=True)
    assert undo["changed"] and _tree(ws) == before and AC.record_path(rec_dir, "codex").exists()


def _with_extras(raw: bytes) -> bytes:
    """우리 파일에 사람·Codex가 더한 허용 덤: env_vars 이름 더하기, matfit 도구별 승인(Codex가 적는 것), 다른 MCP 서버
    표, 주석."""
    text = raw.decode("utf-8")
    text = text.replace('env_vars = ["APPDATA", ', 'env_vars = ["SITE_LICENSE_SERVER", "APPDATA", ', 1)
    text += ('\n# 내가 더한 주석\n[mcp_servers.matfit.tools.result_run_digest]\napproval_mode = "approve"\n\n'
             '[mcp_servers.other]\ncommand = "node"\n')
    return text.encode("utf-8")


def _user_edited(raw: bytes) -> bytes:
    """허용 덤에 더해 허용 덤 밖의 설정: 최상위 키(첫 [ ] 줄 위), [features] 덤, 다른 최상위 표."""
    text = _with_extras(raw).decode("utf-8")
    text = text.replace('sandbox_mode = "read-only"\n', 'model = "gpt-5"\nsandbox_mode = "read-only"\n', 1)
    text = text.replace("[features]\n", "[features]\nweb_search = true\n", 1)
    return (text + '\n[profiles.fast]\nmodel = "o3"\n').encode("utf-8")


def test_codex_extras_with_same_managed_values_are_kept_and_disconnect_strips_only_ours(ws, rec_dir):
    _codex(ws, rec_dir)
    rec_raw = AC.record_path(rec_dir, "codex").read_bytes()
    raw = _with_extras(_cfg(ws).read_bytes())
    _cfg(ws).write_bytes(raw)
    d = _codex(ws, rec_dir, now=T2)
    assert (d["codex_file"], d["changed"], d["backup_path"]) == ("ours_with_extras", False, None)
    assert _cfg(ws).read_bytes() == raw and sorted(p.name for p in _cfg(ws).parent.iterdir()) == ["config.toml"]
    assert AC.record_path(rec_dir, "codex").read_bytes() == rec_raw                   # 기록도 그대로
    assert _codex(ws, rec_dir, dry_run=True)["codex_file"] == "ours_with_extras"
    preview = AC.disconnect_codex(ws, record_dir=rec_dir, dry_run=True, now=T2)
    assert preview["changed"] and preview["codex_file"] == "ours_with_extras" and _cfg(ws).read_bytes() == raw
    undo = AC.disconnect_codex(ws, record_dir=rec_dir, now=T2)
    assert (undo["codex_file"], undo["kept"], undo["changed"], undo["removed_server"]) == (
        "ours_with_extras", None, True, True)
    assert undo["removed_files"] == [] and undo["restored_builtin"] == list(CODEX_SHELL_FEATURES)
    assert Path(undo["backup_path"]).read_bytes() == raw                                 # 원래 글·주석은 백업에
    left = _cfg(ws).read_text(encoding="utf-8")
    assert tomllib.loads(left) == {"mcp_servers": {"other": {"command": "node"}}}
    assert left.startswith("# matfit 연결 해제(disconnect_codex.bat)가 matfit 관리 값만 빼고 다시 쓴 파일입니다.")
    assert not AC.record_path(rec_dir, "codex").exists()
    with pytest.raises(MatfitError) as e:                                                 # 남은 것은 사용자 파일
        _codex(ws, rec_dir, now=T2)
    assert [i.path for i in e.value.issues] == [".codex/config.toml"]


def test_codex_user_edited_file_is_refused_with_each_key_and_disconnect_still_strips_ours(ws, rec_dir):
    _codex(ws, rec_dir)
    raw = _user_edited(_cfg(ws).read_bytes())
    _cfg(ws).write_bytes(raw)
    for dry in (False, True):
        with pytest.raises(MatfitError) as e:
            _codex(ws, rec_dir, now=T2, dry_run=dry)
        assert e.value.code == ErrorCode.INVALID_STATE
        assert [i.path for i in e.value.issues] == [
            ".codex/config.toml:model", ".codex/config.toml:features.web_search", ".codex/config.toml:profiles"]
        assert all("allowed extras are only other MCP servers and per-tool approval settings" in i.message
                   for i in e.value.issues)
        assert "allowed extras are only other MCP servers and per-tool approval settings" in e.value.message
        assert "model, features.web_search, profiles" in e.value.message
        assert dict(e.value.detail)["snippet_file"] == ".codex/config.toml"
    assert _cfg(ws).read_bytes() == raw and sorted(p.name for p in _cfg(ws).parent.iterdir()) == ["config.toml"]
    with pytest.raises(MatfitError) as e:                                                 # 관리 값 차이도 함께
        _codex(ws, rec_dir, mode="assist", now=T2)
    assert [i.path.split(":")[1] for i in e.value.issues] == ["mcp_servers.matfit.args", "model",
                                                               "features.web_search", "profiles"]
    undo = AC.disconnect_codex(ws, record_dir=rec_dir, now=T2)                          # 해제는 우리 것만 뺌
    assert (undo["codex_file"], undo["kept"], undo["changed"], undo["removed_server"]) == (
        "user_edited", None, True, True)
    assert undo["restored_builtin"] == list(CODEX_SHELL_FEATURES) and undo["removed_files"] == []
    assert Path(undo["backup_path"]).read_bytes() == raw
    assert tomllib.loads(_cfg(ws).read_text(encoding="utf-8")) == {
        "model": "gpt-5", "features": {"web_search": True}, "profiles": {"fast": {"model": "o3"}},
        "mcp_servers": {"other": {"command": "node"}}}


@pytest.mark.parametrize(("where", "add", "key"), REFUSED_EXTRAS)
def test_codex_verifier_repros_are_refused_and_disconnect_removes_our_entry(ws, rec_dir, where, add, key):
    _codex(ws, rec_dir)
    raw = _insert(_cfg(ws).read_text(encoding="utf-8"), where, add).encode("utf-8")
    _cfg(ws).write_bytes(raw)
    with pytest.raises(MatfitError) as e:
        _codex(ws, rec_dir, now=T2)
    assert e.value.code == ErrorCode.INVALID_STATE and [i.path for i in e.value.issues] == [f".codex/config.toml:{key}"]
    assert _cfg(ws).read_bytes() == raw
    undo = AC.disconnect_codex(ws, record_dir=rec_dir, now=T2)
    assert (undo["codex_file"], undo["kept"], undo["removed_server"]) == ("user_edited", None, True)
    if key.startswith("mcp_servers.matfit."):                                             # 우리 표 안 → 표와 함께 지움
        assert undo["removed_files"] == [".codex/config.toml"] and not _cfg(ws).exists()
    else:
        left = tomllib.loads(_cfg(ws).read_text(encoding="utf-8"))
        assert "mcp_servers" not in left and "sandbox_mode" not in left and key.split(".")[0] in left


def test_codex_extras_only_inside_matfit_table_are_removed_with_the_file(ws, rec_dir):
    _codex(ws, rec_dir)
    raw = _cfg(ws).read_bytes() + b'\n[mcp_servers.matfit.tools.x]\napproval_mode = "approve"\n# mine\n'
    _cfg(ws).write_bytes(raw)
    assert _codex(ws, rec_dir, now=T2)["codex_file"] == "ours_with_extras"
    undo = AC.disconnect_codex(ws, record_dir=rec_dir, now=T2)
    assert undo["removed_files"] == [".codex/config.toml"] and undo["codex_file"] == "ours_with_extras"
    assert not _cfg(ws).exists() and Path(undo["backup_path"]).read_bytes() == raw
    _codex(ws, rec_dir)
    raw = _cfg(ws).read_bytes() + b'\nmodel = "mine"\n# mine\n'                       # 끝에 더한 키는 matfit 표 안
    _cfg(ws).write_bytes(raw)
    with pytest.raises(MatfitError) as e:                                                  # 허용 덤 아님
        _codex(ws, rec_dir, now=T2)
    assert [i.path for i in e.value.issues] == [".codex/config.toml:mcp_servers.matfit.model"]
    undo = AC.disconnect_codex(ws, record_dir=rec_dir, now=T2)
    assert undo["removed_files"] == [".codex/config.toml"] and undo["codex_file"] == "user_edited"
    assert not _cfg(ws).exists()


def test_codex_extras_with_changed_managed_values_are_refused_with_the_difference(ws, rec_dir):
    _codex(ws, rec_dir)
    raw = _with_extras(_cfg(ws).read_bytes())
    _cfg(ws).write_bytes(raw)
    with pytest.raises(MatfitError) as e:                                                  # 모드 변경
        _codex(ws, rec_dir, mode="assist", now=T2)
    assert e.value.code == ErrorCode.INVALID_STATE and "mcp_servers.matfit.args" in e.value.message
    (issue,) = e.value.issues
    assert issue.path == ".codex/config.toml:mcp_servers.matfit.args" and '"assist"' in issue.message
    assert dict(e.value.detail)["snippet_file"] == ".codex/config.toml"
    with pytest.raises(MatfitError) as e:                                                  # --allow-shell 켜기
        _codex(ws, rec_dir, allow_shell=True, now=T2)
    assert [i.path.split(":")[1] for i in e.value.issues] == ["sandbox_mode", "features.shell_tool",
                                                               "features.unified_exec"]
    with pytest.raises(MatfitError) as e:                                                  # 설치 위치 변경
        AC.connect_codex(ws, "operate", record_dir=rec_dir, python="/새 위치/python", now=T2, **NO_CLIENT)
    assert [i.path for i in e.value.issues] == [".codex/config.toml:mcp_servers.matfit.command"]
    assert _cfg(ws).read_bytes() == raw and AC.recorded_mode(rec_dir, ws, "codex") == ("operate", False)


def test_codex_unparsable_or_unwritable_extras_keep_the_old_behaviour(ws, rec_dir):
    _codex(ws, rec_dir)
    broken = _cfg(ws).read_bytes() + b"\n[[[ \n"
    _cfg(ws).write_bytes(broken)
    with pytest.raises(MatfitError) as e:
        _codex(ws, rec_dir, now=T2)
    assert [i.path for i in e.value.issues] == [".codex/config.toml"] and "사람이 고친 파일이라" not in e.value.message
    d = AC.disconnect_codex(ws, record_dir=rec_dir, now=T2)
    assert (d["kept"], d["codex_file"], d["changed"]) == ("modified", "modified", False)
    assert _cfg(ws).read_bytes() == broken
    _cfg(ws).unlink()
    _codex(ws, rec_dir)
    dated = _cfg(ws).read_bytes() + b'\n[mcp_servers.other]\ncommand = "node"\nsince = 2026-12-23T10:00:00Z\n'
    _cfg(ws).write_bytes(dated)                                                            # 날짜는 다시 쓰지 않는 값
    assert _codex(ws, rec_dir, now=T2)["codex_file"] == "ours_with_extras"
    d = AC.disconnect_codex(ws, record_dir=rec_dir, now=T2)
    assert (d["kept"], d["codex_file"], d["changed"], d["removed_server"]) == ("ours_with_extras", "ours_with_extras",
                                                                              False, False)
    assert d["manual_remove"][0].startswith("[mcp_servers.matfit] 표 전체") and len(d["manual_remove"]) == 3
    assert _cfg(ws).read_bytes() == dated and d["backup_path"] is None
    _cfg(ws).unlink()
    _codex(ws, rec_dir)
    dated = _cfg(ws).read_bytes().replace(b'sandbox_mode = "read-only"\n',
                                          b'sandbox_mode = "read-only"\nupdated = 2026-12-23T10:00:00Z\n', 1)
    _cfg(ws).write_bytes(dated)                                                            # 최상위 날짜(허용 덤 아님)
    with pytest.raises(MatfitError) as e:
        _codex(ws, rec_dir, now=T2)
    assert [i.path for i in e.value.issues] == [".codex/config.toml:updated"]
    d = AC.disconnect_codex(ws, record_dir=rec_dir, now=T2)
    assert (d["kept"], d["codex_file"], d["changed"]) == ("user_edited", "user_edited", False)
    assert len(d["manual_remove"]) == 3 and _cfg(ws).read_bytes() == dated and d["backup_path"] is None


def _codex_home(tmp_path: Path, body: str) -> Path:
    home = tmp_path / "codex home"
    home.mkdir(exist_ok=True)
    (home / "config.toml").write_text(body, encoding="utf-8")
    return home


def test_codex_trust_reads_codex_home_without_changing_it(tmp_path, ws):
    assert AC.codex_trust(ws, home=tmp_path / "없음") == "unknown"
    home = _codex_home(tmp_path, 'model = "x"\n')
    assert AC.codex_trust(ws, home=home) == "unknown"
    key = toml_string(str(ws))
    for level in ("trusted", "untrusted"):
        home = _codex_home(tmp_path, f'[projects.{key}]\ntrust_level = "{level}"\n')
        raw = (home / "config.toml").read_bytes()
        assert AC.codex_trust(ws, home=home) == level and (home / "config.toml").read_bytes() == raw
    assert AC.codex_trust(ws, home=_codex_home(tmp_path, "[projects\n")) == "unknown"       # 못 읽으면 모름
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    inner = repo / "설치"
    inner.mkdir()
    home = _codex_home(tmp_path, f'[projects.{toml_string(str(repo))}]\ntrust_level = "trusted"\n')
    assert AC.codex_trust(inner, home=home) == "trusted"                        # git 최상위의 신뢰
    win = _codex_home(tmp_path, "[projects.'\\\\?\\C:\\Users\\ME\\AP_PKG_MatFit\\']\ntrust_level = \"trusted\"\n")
    assert AC.codex_trust(Path("c:\\users\\me\\ap_pkg_matfit"), home=win, windows=True) == "trusted"
    assert AC.codex_trust(Path("c:\\users\\me\\ap_pkg_matfit"), home=win, windows=False) == "unknown"
    assert AC.codex_home({"CODEX_HOME": str(home)}) == home
    assert AC.codex_home({}) == Path(os.path.expanduser("~")) / ".codex"


def test_codex_trust_of_a_git_worktree_is_the_main_repository_root(tmp_path):
    """Codex 0.180.0 실측: worktree(`.git` 파일)에는 주 저장소 최상위의 신뢰가 적용된다."""
    main_repo = tmp_path / "주 저장소"
    (main_repo / ".git" / "worktrees" / "wt").mkdir(parents=True)
    wt = tmp_path / "wt"
    (wt / "설치").mkdir(parents=True)
    (wt / ".git").write_text(f"gitdir: {main_repo / '.git' / 'worktrees' / 'wt'}\n", encoding="utf-8")
    home = _codex_home(tmp_path, f'[projects.{toml_string(str(main_repo))}]\ntrust_level = "trusted"\n')
    assert AC.codex_trust(wt, home=home) == "trusted" and AC.codex_trust(wt / "설치", home=home) == "trusted"
    assert AC._trust_candidates(wt / "설치") == [wt / "설치", main_repo]
    (wt / ".git").write_text("gitdir: ../주 저장소/.git/modules/sub\n", encoding="utf-8")      # 서브모듈 모양: 그 폴더
    assert AC._trust_candidates(wt / "설치") == [wt / "설치", wt]


# ---------------------------------------------------------------- Claude 병합 규칙(순수)

ENTRY = {"type": "stdio", "command": PY, "args": ["-m", "ap_pkg_matfit.cli", "mcp", "--mode", "operate"]}


def test_claude_pure_rules_keep_user_entries():
    mcp = {"mcpServers": {"other": {"command": "node"}}, "x": 1}
    merged = merge_mcp_json(mcp, ENTRY)
    assert merged.changed and merged.created == () and merged.settings["mcpServers"]["matfit"] == ENTRY
    assert mcp == {"mcpServers": {"other": {"command": "node"}}, "x": 1}                     # 원본 그대로
    out, changed = unmerge_mcp_json(merged.settings, {"created": []})
    assert changed and out == mcp
    fresh = merge_mcp_json({}, ENTRY)
    assert fresh.created == ("mcpServers",) and unmerge_mcp_json(fresh.settings, {"created": ["mcpServers"]})[0] == {}
    local = {"permissions": {"deny": ["Bash", "WebFetch"], "allow": ["Read"]}, "enabledMcpjsonServers": ["other"]}
    m = merge_claude_local(local, allow_shell=False)
    assert m.settings["permissions"]["deny"] == ["Bash", "WebFetch", "PowerShell", "Edit", "Write", "NotebookEdit"]
    assert m.denied == tuple(sorted(["PowerShell", "Edit", "Write", "NotebookEdit"]))       # 사용자의 Bash는 관리 안 함
    assert m.enabled and m.settings["enabledMcpjsonServers"] == ["other", "matfit"] and m.created == ()
    rec = {"excluded_builtin": list(m.denied), "enabled_mcpjson": True, "local_created": []}
    back, changed, restored = unmerge_claude_local(m.settings, rec)
    assert changed and back == local and sorted(restored) == sorted(m.denied)
    shell = merge_claude_local(m.settings, allow_shell=True, record=rec)                     # 우리가 더한 deny만 뺌
    assert shell.settings["permissions"]["deny"] == ["Bash", "WebFetch"] and shell.denied == ()
    already = merge_claude_local({"enabledMcpjsonServers": ["matfit"]}, allow_shell=True)
    assert already.enabled is False and already.changed is False                             # 사용자가 이미 승인
    for bad in ({"permissions": []}, {"permissions": {"deny": "Bash"}}, {"enabledMcpjsonServers": {"a": 1}}):
        with pytest.raises(MatfitError) as e:
            merge_claude_local(bad, allow_shell=False)
        assert e.value.code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError):
        merge_mcp_json({"mcpServers": []}, ENTRY)


# ---------------------------------------------------------------- Claude connect·disconnect

def test_connect_claude_on_empty_folder_creates_files_and_disconnect_removes_them(ws, rec_dir):
    d = _claude(ws, rec_dir)
    entry = _json(_mcp(ws))["mcpServers"]["matfit"]
    assert entry == {"type": "stdio", "command": PY,
                     "args": ["-m", "ap_pkg_matfit.cli", "mcp", "--mode", "operate", "--client-name", "claude-code"]}
    assert "cwd" not in entry and d["server"] == entry and d["client"] == "claude"
    assert _json(_local(ws)) == {"permissions": {"deny": DENY}, "enabledMcpjsonServers": ["matfit"]}
    assert d["changed"] and d["backup_path"] is None and d["local_backup_path"] is None
    assert d["excluded_builtin"] == sorted(DENY) and d["mcpjson_disabled"] is False
    assert [f["changed"] for f in d["files"]] == [True, True]
    assert any("/mcp" in s for s in d["next"]) and any("permissions.deny" in s for s in d["next"])
    (rec,) = _records(rec_dir, "claude").values()
    assert rec["created_files"] == [".claude", ".claude/settings.local.json", ".mcp.json"]
    assert rec["created"] == ["mcpServers"] and rec["enabled_mcpjson"] is True
    assert rec["local_created"] == ["enabledMcpjsonServers", "permissions", "permissions.deny"]
    before = _tree(ws)
    again = _claude(ws, rec_dir, now=T2)
    assert again["changed"] is False and _tree(ws) == before                    # 멱등: 쓰지도 백업하지도 않음
    undo = AC.disconnect_claude(ws, record_dir=rec_dir, now=T2)
    assert undo["changed"] and undo["removed_server"] and sorted(undo["restored_builtin"]) == sorted(DENY)
    assert undo["removed_files"] == [".mcp.json", ".claude/settings.local.json", ".claude"]
    assert list(ws.iterdir()) == [] and not AC.record_path(rec_dir, "claude").exists()       # 백업도 남지 않음(모두 우리 것)


def test_connect_claude_keeps_user_files_and_entries_and_backs_up(ws, rec_dir):
    mcp0 = {"mcpServers": {"other": {"command": "node", "args": ["x.js"]}}, "zeta": True}
    local0 = {"permissions": {"allow": ["Read"], "deny": ["Bash", "WebFetch"]}, "model": "sonnet",
              "enabledMcpjsonServers": ["other"]}
    _put(_mcp(ws), mcp0)
    _put(_local(ws), local0)
    d = _claude(ws, rec_dir)
    assert Path(d["backup_path"]).name.startswith(".mcp.json.bak-") and Path(d["local_backup_path"]).is_file()
    assert _json(_mcp(ws))["mcpServers"]["other"] == mcp0["mcpServers"]["other"] and _json(_mcp(ws))["zeta"]
    local = _json(_local(ws))
    assert local["permissions"]["deny"] == ["Bash", "WebFetch", "PowerShell", "Edit", "Write", "NotebookEdit"]
    assert local["model"] == "sonnet" and local["permissions"]["allow"] == ["Read"]
    (rec,) = _records(rec_dir, "claude").values()
    assert rec["created_files"] == [] and "Bash" not in rec["excluded_builtin"]
    shell = _claude(ws, rec_dir, allow_shell=True, now=T2)                      # 우리가 더한 deny만 뺌
    assert shell["changed"] and _json(_local(ws))["permissions"]["deny"] == ["Bash", "WebFetch"]
    assert AC.recorded_mode(rec_dir, ws, "claude") == ("operate", True)
    _claude(ws, rec_dir, now=T2)
    undo = AC.disconnect_claude(ws, record_dir=rec_dir, now=T2)
    assert undo["changed"] and undo["removed_files"] == []
    assert _json(_mcp(ws)) == mcp0 and _json(_local(ws)) == local0               # 사용자 항목·파일은 남음


def test_claude_allow_shell_reconnect_then_disconnect_leaves_nothing_behind(ws, rec_dir):
    """Verifier 재현: 빈 폴더 → connect → connect --allow-shell → disconnect 뒤 이 연결이 만든 파일이 남지 않는다."""
    _claude(ws, rec_dir)
    shell = _claude(ws, rec_dir, allow_shell=True, now=T2)
    assert _json(_local(ws)) == {"enabledMcpjsonServers": ["matfit"]}             # 우리가 만든 빈 deny 컨테이너 없음
    assert shell["local_backup_path"] is None and shell["backup_path"] is None      # 모두 우리 것인 파일: 백업 없음
    (rec,) = _records(rec_dir, "claude").values()
    assert rec["local_created"] == ["enabledMcpjsonServers"] and rec["excluded_builtin"] == []
    assert sorted(p.name for p in (ws / ".claude").iterdir()) == ["settings.local.json"]
    back = _claude(ws, rec_dir, now=T2)                                            # 다시 끄기: 우리 것만 → 백업 없음
    assert back["local_backup_path"] is None and _json(_local(ws))["permissions"]["deny"] == DENY
    _claude(ws, rec_dir, allow_shell=True, mode="assist", now=T2)                  # 모드 변경도 .mcp.json 백업 없음
    assert sorted(p.name for p in ws.iterdir()) == [".claude", ".mcp.json"]
    undo = AC.disconnect_claude(ws, record_dir=rec_dir, now=T2)
    assert undo["removed_files"] == [".mcp.json", ".claude/settings.local.json", ".claude"]
    assert list(ws.iterdir()) == [] and not AC.record_path(rec_dir, "claude").exists()


def test_claude_empty_containers_we_made_are_removed_even_without_our_names():
    """예전 판이 남긴 `{"permissions": {"deny": []}}`(기록의 excluded_builtin이 빔)도 해제가 지운다. Gemini 규칙은 그대로."""
    rec = {"excluded_builtin": [], "enabled_mcpjson": True,
           "local_created": ["enabledMcpjsonServers", "permissions", "permissions.deny"]}
    left = {"permissions": {"deny": []}, "enabledMcpjsonServers": ["matfit"]}
    out, changed, restored = unmerge_claude_local(left, rec)
    assert (out, changed, restored) == ({}, True, [])
    mine = {"permissions": {"deny": [], "allow": ["Read"]}, "enabledMcpjsonServers": ["matfit", "x"], "deny": []}
    out, _, _ = unmerge_claude_local(mine, rec)
    assert out == {"permissions": {"allow": ["Read"]}, "enabledMcpjsonServers": ["x"], "deny": []}
    user_made = merge_claude_local({"permissions": {"deny": []}}, allow_shell=True)  # 사용자가 만든 빈 목록은 둠
    assert user_made.settings["permissions"] == {"deny": []}
    from ap_pkg_matfit.agent.client_config import merge_gemini, unmerge_gemini
    g = merge_gemini({}, {"command": "x"}, allow_shell=False)
    g2 = merge_gemini(g.settings, {"command": "x"}, allow_shell=True,
                      record={"excluded_builtin": list(g.excluded), "created": list(g.created)})
    assert g2.settings["tools"] == {"exclude": []}                                 # Gemini: 예전 동작 그대로


def test_claude_non_json_or_wrong_type_changes_nothing_and_gives_snippets(ws, rec_dir):
    for target, text in ((_mcp(ws), "{ // 주석\n}"), (_local(ws), '{"permissions": {"deny": "Bash"}}')):
        _put(target, text)
        before = _tree(ws)
        with pytest.raises(MatfitError) as e:
            _claude(ws, rec_dir)
        assert e.value.code == ErrorCode.INVALID_INPUT and str(target) in e.value.message
        detail = dict(e.value.detail)
        assert detail["snippet_file"] == ".mcp.json · .claude/settings.local.json"
        assert '"enabledMcpjsonServers"' in detail["manual_snippet"] and '"claude-code"' in detail["manual_snippet"]
        assert _tree(ws) == before and not AC.record_path(rec_dir, "claude").exists()
        target.unlink()


def test_claude_user_choices_are_kept_and_rejected_server_is_reported(ws, rec_dir):
    _put(_local(ws), {"enabledMcpjsonServers": ["matfit"], "disabledMcpjsonServers": ["matfit"]})
    d = _claude(ws, rec_dir)
    assert d["mcpjson_disabled"] is True and any("disabledMcpjsonServers" in s for s in d["next"])
    (rec,) = _records(rec_dir, "claude").values()
    assert rec["enabled_mcpjson"] is False                                       # 사용자가 이미 넣은 승인
    AC.disconnect_claude(ws, record_dir=rec_dir, now=T2)
    assert _json(_local(ws)) == {"enabledMcpjsonServers": ["matfit"], "disabledMcpjsonServers": ["matfit"]}


def test_claude_disconnect_without_record_removes_only_server_and_dry_run(ws, rec_dir):
    _put(_mcp(ws), {"mcpServers": {"matfit": ENTRY, "other": {}}})
    _put(_local(ws), {"permissions": {"deny": DENY}})
    before = _tree(ws)
    preview = AC.disconnect_claude(ws, record_dir=rec_dir, dry_run=True)
    assert preview["changed"] and _tree(ws) == before
    d = AC.disconnect_claude(ws, record_dir=rec_dir, now=T2)
    assert d["had_record"] is False and d["removed_server"] and d["restored_builtin"] == []
    assert _json(_mcp(ws)) == {"mcpServers": {"other": {}}} and _json(_local(ws)) == {"permissions": {"deny": DENY}}
    dry = _claude(ws, rec_dir, dry_run=True)
    assert dry["changed"] and set(dry["preview"]) == {".mcp.json", ".claude/settings.local.json"}
    assert _json(_mcp(ws)) == {"mcpServers": {"other": {}}} and not AC.record_path(rec_dir, "claude").exists()


def test_new_clients_leave_global_client_settings_and_gemini_alone(tmp_path, ws, rec_dir, monkeypatch):
    home = tmp_path / "home"
    files = {home / ".codex" / "config.toml": "model = 'x'\n", home / ".claude.json": "{}",
             home / ".claude" / "settings.json": '{"permissions": {}}', home / ".gemini" / "settings.json": "{}"}
    for p, text in files.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    before = _tree(home)
    _codex(ws, rec_dir)
    _claude(ws, rec_dir)
    AC.disconnect_codex(ws, record_dir=rec_dir)
    AC.disconnect_claude(ws, record_dir=rec_dir)
    assert _tree(home) == before and not (ws / ".gemini").exists() and not (ws / ".claude" / "settings.json").exists()


# ---------------------------------------------------------------- CLI

def _bat_argv(name: str, install: Path) -> list[str]:
    text = (ROOT / name).read_bytes().decode("ascii")
    line = next(ln for ln in text.splitlines() if "-m ap_pkg_matfit.cli" in ln)
    return [os.path.join(str(install), ".") if a == '"%~dp0."' else a for a in line.split()[3:-1]]


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    """설치 폴더(현재 폴더 아님), 사용자 설정 = 임시, 클라이언트는 /opt/bin/<명령>, subprocess.run·서버 점검은 가짜,
    CODEX_HOME = 임시(신뢰 항목 없음)."""
    install = tmp_path / "AP PKG MatFit 설치"
    install.mkdir()
    monkeypatch.chdir(tmp_path)
    settings = tmp_path / "user" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"recent_projects": []}), encoding="utf-8")
    monkeypatch.setenv("AP_PKG_MATFIT_SETTINGS", str(settings))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex home"))
    monkeypatch.setattr(AC, "find_client", lambda client, which=None: f"/opt/bin/{client}")
    calls: list = []

    def fake_run(cmd, cwd=None, **kw):
        calls.append({"cmd": cmd, "cwd": cwd, "sigint": signal.getsignal(signal.SIGINT)})
        return subprocess.CompletedProcess(cmd, fake_run.code)

    fake_run.code = 0
    monkeypatch.setattr(subprocess, "run", fake_run)
    checks: list = []

    def fake_check(command, args, cwd, **kw):
        checks.append((command, list(args), cwd))
        return {"tools": 48, "toolset_version": "9.9.9", "server": "matfit", "protocol_version": "x"}

    monkeypatch.setattr(AC, "check_server", fake_check)
    return {"install": install, "user_dir": settings.parent, "calls": calls, "run": fake_run, "checks": checks,
            "tmp": tmp_path}


def test_parser_accepts_three_clients():
    p = build_parser()
    for client in CLIENTS:
        assert p.parse_args(["agent", "connect", "--client", client]).client == client
        assert p.parse_args(["agent", "disconnect", "--client", client]).client == client
    assert main(["agent", "connect", "--client", "chatgpt"]) == 2


@pytest.mark.parametrize("client", ["codex", "claude"])
def test_bat_run_flow_connects_install_folder_and_runs_client_there(cli_env, capsys, client):
    install, spec = cli_env["install"], CLIENT_SPECS[client]
    run = _bat_argv(f"connect_{client}.bat", install)
    assert run == ["agent", "connect", "--client", client, "--workspace", os.path.join(str(install), "."),
                   "--keep-mode", "--quiet", "--check-if-changed", "--require-client", "--run-client"]
    cli_env["run"].code = 7
    capsys.readouterr()
    assert main(run) == 7                                                       # 클라이언트 종료 코드 그대로
    out = capsys.readouterr()
    (call,) = cli_env["calls"]
    assert call["cmd"] == [f"/opt/bin/{client}"] and call["cwd"] == str(install) and call["sigint"] is AC._ignore_sigint
    lines = out.out.splitlines()
    assert lines[0].startswith(f"{spec.display}를 이 폴더에 연결했습니다(프로그램 단위): {install / spec.settings_rel}")
    assert f"MCP 서버 matfit({spec.server_where}, 프로젝트 없이 시작)" in lines[1] and "operate" in lines[1]
    assert lines[2].startswith(f"  끈 {spec.short} 내장 도구: ") and "(이 폴더에서만, 켜려면 --allow-shell)" in lines[2]
    assert lines[3] == "  점검: MCP 서버 시작·도구 48개 확인(toolset 9.9.9)"
    assert f"{spec.display}를 엽니다 — 작업 폴더: {install}, 연결 모드 실행까지(operate)" in lines
    assert f"{spec.connect_bat} --check" in lines[-1] and f"{spec.short}에게" in lines[-1]
    assert f"되돌리기: 설치 폴더의 {spec.disconnect_bat}" in out.out and spec.trust_hint in out.out
    assert f"{spec.display}가 종료 코드 7로 끝났습니다" in out.err and "점검합니다" in out.err
    (check,) = cli_env["checks"]
    assert check[2] == str(install) and "--project" not in check[1] and spec.client_name in check[1]
    if client == "codex":
        assert "  Codex 폴더 신뢰: 아직 정하지 않음 — 처음 실행할 때 Trust and continue를 고르세요" in lines
        assert "읽기 전용 샌드박스" in lines[2]
    else:
        assert "Codex 폴더 신뢰" not in out.out and lines[0].endswith(str(install / ".claude" / "settings.local.json"))
    cli_env["run"].code = 0
    assert main(run) == 0                                                       # 바뀐 것 없음 → 요약·점검 없음
    out = capsys.readouterr()
    assert len(out.out.splitlines()) == 2 and out.err == "" and len(cli_env["checks"]) == 1
    assert sorted(p.name for p in install.iterdir()) == (
        [".codex"] if client == "codex" else [".claude", ".mcp.json"])
    assert not (cli_env["tmp"] / spec.settings_rel).exists()                    # 현재 폴더에 쓰지 않음


def test_codex_check_reports_folder_trust(cli_env, capsys):
    install = cli_env["install"]
    base = ["agent", "connect", "--client", "codex", "--workspace", str(install), "--check"]
    home = cli_env["tmp"] / "codex home"
    home.mkdir()
    (home / "config.toml").write_text(f'[projects.{toml_string(str(install))}]\ntrust_level = "untrusted"\n',
                                      encoding="utf-8")
    capsys.readouterr()
    assert main([*base, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["client_trust"] == "untrusted"
    assert main(base) == 0
    out = capsys.readouterr().out
    assert "Codex 폴더 신뢰: 신뢰하지 않음(untrusted)" in out and str(home / "config.toml") in out
    (home / "config.toml").write_text(f'[projects.{toml_string(str(install))}]\ntrust_level = "trusted"\n',
                                      encoding="utf-8")
    assert main(base) == 0 and "Codex 폴더 신뢰: 신뢰함(trusted)" in capsys.readouterr().out
    assert main(["agent", "connect", "--client", "codex", "--workspace", str(install), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["client_trust"] is None   # 점검하지 않으면 읽지 않음


@pytest.mark.parametrize("client,guide", [("codex", "npm install -g @openai/codex"),
                                          ("claude", "winget install Anthropic.ClaudeCode")])
def test_missing_client_gives_install_guide_and_does_not_run(cli_env, capsys, monkeypatch, client, guide):
    monkeypatch.setattr(AC, "find_client", lambda c, which=None: None)
    capsys.readouterr()
    assert main(_bat_argv(f"connect_{client}.bat", cli_env["install"])) == 4
    cap = capsys.readouterr()
    assert cli_env["calls"] == [] and guide in cap.err and f"{client} 명령" in cap.err and "연결 설정은 끝났습니다" in cap.err
    assert CLIENT_SPECS[client].install_url in cap.err
    assert main(["agent", "connect", "--client", client, "--workspace", str(cli_env["install"]), "--require-client",
                 "--json"]) == 4
    env = json.loads(capsys.readouterr().out)
    assert env["error"]["code"] == "NOT_FOUND" and any(guide in g for g in env["error"]["install_guide"])
    assert env["data"]["client"] == client


def test_cli_error_envelope_and_human_snippet_for_codex_user_file(cli_env, capsys):
    install = cli_env["install"]
    raw = _put(_cfg(install), "model = 'mine'\n")
    base = ["agent", "connect", "--client", "codex", "--workspace", str(install)]
    capsys.readouterr()
    assert main([*base, "--json"]) == 5
    env = json.loads(capsys.readouterr().out)
    assert env["ok"] is False and env["error"]["code"] == "INVALID_STATE" and env["toolset_version"]
    assert env["error"]["snippet_file"] == ".codex/config.toml" and "[mcp_servers.matfit]" in env["error"]["manual_snippet"]
    assert main(base) == 5
    err = capsys.readouterr().err
    assert "수동으로 넣을 조각(.codex/config.toml):" in err and _cfg(install).read_bytes() == raw
    _put(_mcp(install), "{ /* x */ }")
    assert main(["agent", "connect", "--client", "claude", "--workspace", str(install)]) == 3
    assert "수동으로 넣을 조각(.mcp.json · .claude/settings.local.json):" in capsys.readouterr().err


def test_keep_mode_records_are_per_client(cli_env, capsys):
    install, user_dir = cli_env["install"], cli_env["user_dir"]
    for client, mode in (("gemini", "read_only"), ("codex", "assist"), ("claude", "operate")):
        assert main(["agent", "connect", "--client", client, "--workspace", str(install), "--mode", mode,
                     "--json"]) == 0
    capsys.readouterr()
    assert main(_bat_argv("connect_codex.bat", install)) == 0
    assert "연결 모드 초안까지(assist)" in capsys.readouterr().out
    assert [AC.recorded_mode(user_dir, install, c)[0] for c in CLIENTS] == ["read_only", "assist", "operate"]
    assert sorted(p.name for p in (user_dir / "agent").iterdir()) == [
        "connect_claude.json", "connect_codex.json", "connect_gemini.json"]


@pytest.mark.parametrize("client", ["codex", "claude"])
def test_disconnect_bat_flow_and_ignored_project_option(cli_env, capsys, client):
    install, spec = cli_env["install"], CLIENT_SPECS[client]
    assert main(_bat_argv(f"connect_{client}.bat", install)) == 0
    undo = _bat_argv(f"disconnect_{client}.bat", install)
    assert undo == ["agent", "disconnect", "--client", client, "--workspace", os.path.join(str(install), ".")]
    capsys.readouterr()
    assert main([*undo, "--project", str(cli_env["tmp"] / "없는 프로젝트")]) == 0        # 예전 연결이 없어 받기만
    cap = capsys.readouterr()
    lines = cap.out.splitlines()
    assert lines[0] == f"{spec.display} 연결 해제: {install / spec.settings_rel}" and lines[1] == f"  작업 폴더: {install}"
    assert lines[2].startswith("  변경: 예") and lines[-1] == f"  다시 연결은 {spec.connect_bat}"
    assert f"  지운 서버: {spec.server_where}" in lines
    (note,) = [ln for ln in cap.err.splitlines() if ln.startswith("참고: 프로젝트 선택 옵션")]
    assert "--project" in note and f"{spec.short}는 설치 폴더에 연결하고" in note
    assert not AC.record_path(cli_env["user_dir"], client).exists()
    if client == "claude":
        assert list(install.iterdir()) == []
    else:
        assert next((install / ".codex").iterdir()).name.startswith("config.toml.bak-")
    assert main([*undo, "--json"]) == 0
    d = json.loads(capsys.readouterr().out)["data"]
    assert d["changed"] is False and d["legacy_project"] is None and d["client"] == client


def test_codex_disconnect_reports_hand_edited_file(cli_env, capsys):
    install = cli_env["install"]
    assert main(["agent", "connect", "--client", "codex", "--workspace", str(install), "--json"]) == 0
    _cfg(install).write_bytes(_cfg(install).read_bytes().replace(b'sandbox_mode = "read-only"',
                                                                 b'sandbox_mode = "workspace-write"'))
    capsys.readouterr()
    assert main(["agent", "disconnect", "--client", "codex", "--workspace", str(install)]) == 0
    out = capsys.readouterr().out
    assert "사람이 고친 파일이라 그대로 둠" in out and _cfg(install).is_file()


def test_codex_bat_keeps_working_with_extras_and_disconnect_says_what_it_did(cli_env, capsys):
    install = cli_env["install"]
    run = _bat_argv("connect_codex.bat", install)
    assert main(run) == 0
    raw = _with_extras(_cfg(install).read_bytes())
    _cfg(install).write_bytes(raw)
    capsys.readouterr()
    cli_env["run"].code = 3
    assert main(run) == 3                                                         # 바뀐 것 없음 → 그대로 실행
    out = capsys.readouterr()
    assert len(cli_env["calls"]) == 2 and _cfg(install).read_bytes() == raw
    assert out.err == "Codex CLI가 종료 코드 3로 끝났습니다\n" and len(out.out.splitlines()) == 2   # 요약·점검 없음
    base = ["agent", "connect", "--client", "codex", "--workspace", str(install)]
    assert main([*base, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["codex_file"] == "ours_with_extras"
    assert main(base) == 0
    assert "  변경: 없음(matfit 관리 값이 같음 — 파일에 더한 다른 설정은 그대로 둠)" in capsys.readouterr().out.splitlines()
    assert main([*base, "--mode", "assist", "--json"]) == 5
    err = json.loads(capsys.readouterr().out)["error"]
    assert [i["path"] for i in err["issues"]] == [".codex/config.toml:mcp_servers.matfit.args"]
    assert err["snippet_file"] == ".codex/config.toml" and "mcp_servers.matfit.args" in err["message"]
    undo = ["agent", "disconnect", "--client", "codex", "--workspace", str(install)]
    assert main(undo) == 0
    out = capsys.readouterr().out
    assert "matfit 관리 값만 빼고 다시 씀(다른 설정은 남김, 주석·줄 모양은 백업에)" in out
    assert "  다시 켠 Codex 내장 도구: shell_tool, unified_exec" in out.splitlines()
    assert out.splitlines()[-1] == ("  다시 연결: 이 파일에는 이제 사람이 더한 설정만 남아 connect_codex.bat이 파일을 바꾸지 "
                                    "않고 넣을 줄을 보입니다 — 그 줄을 넣거나, 남은 설정이 필요 없으면 이 파일을 지운 뒤 "
                                    "다시 연결하세요")
    assert tomllib.loads(_cfg(install).read_text(encoding="utf-8")) == {"mcp_servers": {"other": {"command": "node"}}}
    assert main(run) == 5 and len(cli_env["calls"]) == 2                          # 힌트대로: 거절, 실행 안 함
    capsys.readouterr()
    _cfg(install).unlink()
    assert main([*base, "--json"]) == 0
    _cfg(install).write_bytes(b"updated = 2026-12-23\n" + _cfg(install).read_bytes())   # 다시 쓸 수 없는 최상위 덤
    capsys.readouterr()
    assert main(undo) == 0
    lines = capsys.readouterr().out.splitlines()
    assert any(ln.startswith("  변경: 없음(다른 설정이 함께 있는데 자동으로 다시 쓰지 못해 그대로 둠)") for ln in lines)
    assert "    - [mcp_servers.matfit] 표 전체(그 머리 줄부터 다음 [ ] 머리 줄 전까지)" in lines
    assert '    - sandbox_mode = "read-only"' in lines and _cfg(install).is_file()


def test_codex_bat_stops_on_settings_outside_the_allowlist(cli_env, capsys):
    """Verifier 2026-12-23: `default_permissions = ":danger-full-access"`가 있으면 Codex는 그 권한으로 돈다 — 연결은
    읽기 전용이라고 알리며 실행하면 안 된다(종료 5, 조각, 실행 안 함)."""
    install = cli_env["install"]
    run = _bat_argv("connect_codex.bat", install)
    assert main(run) == 0 and len(cli_env["calls"]) == 1
    raw = _insert(_cfg(install).read_text(encoding="utf-8"), "top",
                  'default_permissions = ":danger-full-access"\n').encode("utf-8")
    _cfg(install).write_bytes(raw)
    capsys.readouterr()
    assert main(run) == 5 and len(cli_env["calls"]) == 1 and _cfg(install).read_bytes() == raw
    err = capsys.readouterr().err
    assert "default_permissions" in err and "allowed extras are only other MCP servers" in err
    assert "수동으로 넣을 조각(.codex/config.toml):" in err
    base = ["agent", "connect", "--client", "codex", "--workspace", str(install), "--json"]
    assert main(base) == 5
    e = json.loads(capsys.readouterr().out)["error"]
    assert [i["path"] for i in e["issues"]] == [".codex/config.toml:default_permissions"]
    assert '":danger-full-access"' in e["issues"][0]["message"] and e["snippet_file"] == ".codex/config.toml"


def test_open_client_offers_new_window_or_install_guide(tmp_path):
    said: list[str] = []
    assert AC.offer_open_client("codex", tmp_path, which=lambda n: None, ask=said.append, echo=said.append) is False
    assert any("npm install -g @openai/codex" in s for s in said) and not any("[Y/n]" in s for s in said)
    said.clear()
    asked: list[str] = []
    assert AC.offer_open_client("claude", tmp_path, which=lambda n: f"/usr/bin/{n}",
                                ask=lambda q: asked.append(q) or "n", echo=said.append) is False
    assert "Claude Code를 새 창으로" in asked[0] and "connect_claude.bat" in said[0] and "claude" in said[0]
    assert AC.client_command("C:\\npm\\codex.cmd", windows=True, comspec="cmd.exe", label="codex") == \
        '"cmd.exe" /d /s /c ""C:\\npm\\codex.cmd""'
    with pytest.raises(MatfitError, match="claude 경로에 따옴표"):
        AC.client_command('C:\\a"b\\claude.cmd', windows=True, label="claude")


def test_unexpected_error_gives_envelope_for_new_clients(cli_env, capsys, monkeypatch):
    def boom(*a, **kw):
        raise TypeError("bad")

    monkeypatch.setattr(AC, "connect_codex", boom)
    monkeypatch.setattr(AC, "disconnect_claude", boom)
    capsys.readouterr()
    for argv in (["agent", "connect", "--client", "codex"], ["agent", "disconnect", "--client", "claude"]):
        assert main([*argv, "--workspace", str(cli_env["install"]), "--json"]) == 1
        assert json.loads(capsys.readouterr().out)["error"]["code"] == "INTERNAL"


def test_installed_exe_is_the_server_command_for_new_clients(tmp_path, monkeypatch, rec_dir):
    """설치 파일로 깐 경우(규칙 5): 서버 명령 = 옆의 콘솔 `matfit.exe mcp …`(install.bat 설치는 `.venv` python -m)."""
    import sys

    from ap_pkg_matfit.infrastructure.execution import frozen_app as F

    app = tmp_path / "app"
    (app / "_internal").mkdir(parents=True)
    for name in (F.GUI_EXE, F.CLI_EXE):
        (app / name).write_bytes(name.encode())
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(app / "_internal"), raising=False)
    monkeypatch.setattr(sys, "executable", str(app / F.GUI_EXE))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    codex = AC.connect_codex(app, "operate", record_dir=rec_dir, **NO_CLIENT)["server"]
    claude = AC.connect_claude(app, "operate", record_dir=rec_dir, **NO_CLIENT)["server"]
    for entry, name in ((codex, "codex-cli"), (claude, "claude-code")):
        assert entry["command"] == str(app / F.CLI_EXE)
        assert entry["args"] == ["mcp", "--mode", "operate", "--client-name", name]


# ---------------------------------------------------------------- 배치·설치 파일·문서

NEW_BATS = [f"{verb}_{c}.bat" for c in ("codex", "claude") for verb in ("connect", "disconnect")]


@pytest.mark.parametrize("name", NEW_BATS)
def test_new_bats_are_ascii_crlf_and_mirror_the_gemini_bats(name):
    raw = (ROOT / name).read_bytes()
    text = raw.decode("ascii")
    assert raw.startswith(b"@echo off\r\n") and raw.endswith(b"\r\n") and raw.count(b"\n") == raw.count(b"\r\n") > 20
    client = name.split("_")[1].removesuffix(".bat")
    gemini = (ROOT / name.replace(client, "gemini")).read_bytes().decode("ascii")

    def code(t: str) -> list[str]:
        return [ln for ln in t.splitlines() if ln.strip() and not ln.lower().startswith("rem")]

    assert code(text) == [ln.replace("--client gemini", f"--client {client}") for ln in code(gemini)]
    for ln in text.splitlines():
        if ln.lower().startswith("rem"):
            assert not any(c in ln for c in "<>|&%"), ln
    rem = " ".join(ln for ln in text.splitlines() if ln.lower().startswith("rem"))
    assert "install folder" in rem and "approve" not in " ".join(code(text)).lower()
    if name.startswith("connect"):
        assert "project_open" in rem and ("Trust and continue" in rem if client == "codex" else "allow both" in rem)


@pytest.mark.parametrize("name", NEW_BATS)
def test_new_bat_lines_parse_in_cli(name):
    args = build_parser().parse_args(_bat_argv(name, Path("C:/AP PKG MatFit")) + ["--project", "D:\\내 프로젝트"])
    assert args.client == name.split("_")[1].removesuffix(".bat") and args.project == "D:\\내 프로젝트"
    if name.startswith("connect"):
        assert (args.keep_mode, args.quiet, args.check_if_changed, args.require_client, args.run_client) == (True,) * 5


def test_installer_docs_and_ignore_list_cover_new_clients():
    iss = (ROOT / "packaging" / "matfit.iss").read_bytes().decode("utf-8-sig")
    for bat in NEW_BATS:
        assert f'Source: "..\\{bat}"; DestDir: "{{app}}"; Flags: ignoreversion' in iss
        assert f'Filename: "{{app}}\\{bat}"; WorkingDir: "{{app}}"' in iss
    for menu in ("Codex CLI 연결", "Codex CLI 연결 해제", "Claude Code 연결", "Claude Code 연결 해제"):
        assert f'Name: "{{group}}\\{menu}"' in iss
    assert "AI 도구(Gemini·Codex·Claude)나 명령 창에서" in iss
    test = (ROOT / "packaging" / "installer_test.py").read_text(encoding="utf-8")
    assert '"Codex CLI 연결"' in test and '"Claude Code 연결 해제"' in test and "connect_{client}.bat" in test
    flow = (ROOT / ".github" / "workflows" / "windows-installer.yml").read_text(encoding="utf-8")
    assert all(f'- "{bat}"' in flow for bat in NEW_BATS) and "tests/unit/test_agent_connect_clients.py" in flow
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert {"/.codex/", "/.mcp.json", "/.claude/settings.local.json"} <= set(ignore)
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "connect_codex.bat" in readme and "disconnect_claude.bat" in readme and "Trust and continue" in readme
    install = (ROOT / "install.bat").read_bytes().decode("ascii")
    assert "connect_codex.bat" in install and "connect_claude.bat" in install
    log = (ROOT / "src" / "ap_pkg_matfit" / "resources" / "help" / "changelog.yaml").read_text(encoding="utf-8")
    assert re.search(r"추가: Codex CLI.*Claude Code 연결", log)
