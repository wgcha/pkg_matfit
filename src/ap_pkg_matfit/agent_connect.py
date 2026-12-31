"""MCP 클라이언트 원클릭 연결(단계 20 A3 §10.1·§10.4·§10.6): `matfit agent connect|disconnect --client
gemini|codex|claude`의 파일 일.

연결은 프로그램 단위다(§10.4): 작업 폴더(workspace = 설치 폴더, `connect_<client>.bat`이 `--workspace "%~dp0."`로
넘김)의 클라이언트 설정(Gemini `.gemini/settings.json`, Codex `.codex/config.toml`, Claude Code `.mcp.json` +
`.claude/settings.local.json`)에 프로젝트 없이 시작하는 서버(args에 `--project` 없음)를 넣고, 에이전트가 도구
(`project_recent`·`project_open`)로 프로젝트를 연다. 연결 기록은 사용자 설정 폴더 `agent/connect_<client>.json`(작업
폴더마다 한 항목)이다. 사용자 전역 클라이언트 설정(`~/.gemini`·`~/.codex`·`~/.claude*`)은 쓰지 않는다(Codex 폴더
신뢰 점검은 읽기만).

병합 규칙은 `agent/client_config.py`(순수 함수)이고, 여기서는 읽기·백업(`settings.json.bak-YYYYmmdd-HHMMSS`)·원자적
쓰기(임시 파일 → 교체)·연결 기록·예전 프로젝트 단위 연결 정리(`<project>/agent/connect_gemini.json` 기록이 있는 곳만,
기록된 항목만)·`--check`(적힌 명령으로 서버를 띄워 MCP initialize·tools/list)·Gemini CLI 찾기/열기·같은 창에서 실행
(`connect_gemini.bat`의 `--run-client`)을 한다. 사용자 전역 `~/.gemini/settings.json`은 건드리지 않는다. 사용자 설정
폴더 위치·최근 프로젝트 목록은 호출하는 CLI가 넘긴다.
"""
from __future__ import annotations

import json
import ntpath
import os
import posixpath
import shutil
import signal
import subprocess
import sys
import tempfile
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from ap_pkg_matfit import __version__
from ap_pkg_matfit.agent import TOOLSET_VERSION
from ap_pkg_matfit.agent.client_config import (
    CLAUDE_LOCAL_REL, CLAUDE_MCP_REL, CLAUDE_SHELL_WRITE_TOOLS, CLIENT_RECORD_LISTS, CLIENT_SPECS, CODEX_CONFIG_REL,
    CODEX_EXTRAS_ALLOWED, CODEX_REWRITE_HEADER, CODEX_SANDBOX_MODE, CODEX_SHELL_FEATURES, GEMINI_RECORD_REL,
    GEMINI_SETTINGS_REL, GEMINI_SHELL_WRITE_TOOLS, RECORD_NAME_LISTS, SERVER_KEY, claude_server_entry, claude_snippets,
    codex_config_text, codex_extra_keys, codex_file_state, codex_managed_diff, codex_manual_remove, codex_matfit_table,
    codex_parse, codex_server_entry, codex_strip_managed, manual_snippet, mcpjson_disabled, merge_claude_local,
    merge_gemini, merge_mcp_json, parse_settings, record_problem, server_entry, settings_text, sha256_hex, toml_document,
    unmerge_claude_local, unmerge_gemini, unmerge_mcp_json,
)
from ap_pkg_matfit.agent.mcp_server import require_mcp
from ap_pkg_matfit.agent.spec import MODE_MAX_TIER, Mode
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.local_time import now_seoul
from ap_pkg_matfit.infrastructure.execution.frozen_app import cli_executable, external_env, is_frozen

CHECK_TIMEOUT_S = 90.0
GEMINI_INSTALL_URL = CLIENT_SPECS["gemini"].install_url
GEMINI_INSTALL_CMD = CLIENT_SPECS["gemini"].install_cmds[0]
# 저장소 최상위(install.bat 옆) 원클릭 배치(사용자 요청 2026-12-17): 연결 + 실행(설치 폴더, 프로젝트 선택 없음) / 해제
CONNECT_BAT = "connect_gemini.bat"
DISCONNECT_BAT = "disconnect_gemini.bat"
RECORD_FILE_VERSION = 2         # 사용자 설정 폴더 기록 {v, client, workspaces: {키: 항목}}(§10.4)
OPEN_PROJECT_EXAMPLE = "최근 프로젝트 열어 줘"


def matfit_version() -> str:
    return __version__


def console_python(executable: str | None = None) -> str:
    """클라이언트가 띄울 콘솔 Python 절대 경로(pythonw.exe면 같은 폴더의 python.exe). 가상환경 링크는 풀지 않는다.
    설치본이면 콘솔 exe `matfit.exe`."""
    if executable is None and is_frozen():
        return os.path.abspath(cli_executable())
    exe = Path(os.path.abspath(executable or sys.executable))
    if exe.name.lower() == "pythonw.exe":
        cand = exe.with_name("python.exe")
        if cand.is_file():
            return str(cand)
    return str(exe)


def _settings_path(folder: Path, rel: str = GEMINI_SETTINGS_REL) -> Path:
    return folder.joinpath(*rel.split("/"))


def record_path(record_dir: Path, client: str = "gemini") -> Path:
    """연결 기록 파일(사용자 설정 폴더 `agent/connect_<client>.json`)."""
    return Path(record_dir).joinpath(*CLIENT_SPECS[client].record_rel.split("/"))


def _legacy_record_path(project: Path) -> Path:
    """예전 프로젝트 단위 연결(§10.1)의 기록 `<project>/agent/connect_gemini.json`."""
    return project.joinpath(*GEMINI_RECORD_REL.split("/"))


def _read_text(path: Path, where: str = GEMINI_SETTINGS_REL) -> str | None:
    if not path.is_file():
        return None
    try:
        return path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{path}가 UTF-8 글이 아닙니다: {e}",
                          issues=(Issue(ErrorCode.INVALID_INPUT, where, "UTF-8 아님"),)) from e


def _at(e: MatfitError, path: Path, extra: str = "") -> MatfitError:
    """설정 파일 오류 메시지에 그 파일의 전체 경로를 붙인다(여러 폴더를 다루므로 `.gemini/settings.json`만으로는 어느
    파일인지 모른다)."""
    msg = e.message if str(path) in e.message else f"{e.message}: {path}"
    return MatfitError(e.code, msg + extra, retryable=e.retryable, detail=e.detail, issues=e.issues)


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _backup(path: Path, now: datetime) -> Path:
    base = path.with_name(f"{path.name}.bak-{now.strftime('%Y%m%d-%H%M%S')}")
    target, n = base, 1
    while target.exists():
        n += 1
        target = base.with_name(f"{base.name}-{n}")
    shutil.copy2(path, target)
    return target


def _key(folder: Path | str) -> str:
    """작업 폴더 기록 키(정규화, 대소문자 무시 — 최근 프로젝트 목록과 같은 규칙)."""
    return os.path.normcase(os.path.normpath(os.path.abspath(os.fspath(folder)))).lower()


def _read_records(record_dir: Path, client: str = "gemini") -> dict[str, dict[str, Any]]:
    """사용자 설정 폴더 기록의 작업 폴더별 항목(없거나 못 읽으면 빈 사전). 모양이 틀린 항목(`record_problem`)은 못 읽는
    기록으로 보고 뺀다."""
    try:
        data = json.loads(record_path(record_dir, client).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    items = data.get("workspaces") if isinstance(data, dict) else None
    if not isinstance(items, dict):
        return {}
    lists = RECORD_NAME_LISTS if client == "gemini" else CLIENT_RECORD_LISTS
    return {str(k): v for k, v in items.items() if isinstance(v, dict) and record_problem(v, lists) is None}


def _write_records(record_dir: Path, records: Mapping[str, Mapping[str, Any]], client: str = "gemini") -> None:
    path = record_path(record_dir, client)
    if not records:
        if path.is_file():
            path.unlink()
        return
    _write_atomic(path, json.dumps({"v": RECORD_FILE_VERSION, "client": client, "workspaces": dict(records)},
                                   ensure_ascii=False, indent=2) + "\n")


def read_record(record_dir: Path, workspace: Path, client: str = "gemini") -> dict[str, Any] | None:
    """이 작업 폴더의 연결 기록(사용자 설정 폴더). 없으면 None."""
    return _read_records(record_dir, client).get(_key(workspace))


def _legacy_record(project: Path) -> tuple[dict[str, Any] | None, str | None]:
    """예전 프로젝트 단위 연결 기록과 못 읽은 사유: (기록, None) | (None, 사유) | (None, None)(파일 없음)."""
    path = _legacy_record_path(project)
    try:
        if not path.is_file():
            return None, None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, f"{type(e).__name__}: {e}"[:200]
    why = record_problem(data)
    return (data, None) if why is None else (None, why)


def read_legacy_record(project: Path) -> dict[str, Any] | None:
    """예전 프로젝트 단위 연결 기록(`<project>/agent/connect_gemini.json`). 없거나 못 읽거나 모양이 틀리면 None."""
    return _legacy_record(project)[0]


def _with_snippet(e: MatfitError, entry: Mapping[str, Any], exclude: Sequence[str]) -> MatfitError:
    return MatfitError(e.code, e.message, retryable=e.retryable, issues=e.issues,
                       detail=(*e.detail, ("manual_snippet", manual_snippet(entry, exclude))))


def _with_text_snippet(e: MatfitError, snippet: str, where: str) -> MatfitError:
    """Codex·Claude: 수동으로 넣을 조각과 그 파일 이름(사람용 출력 "수동으로 넣을 조각(<파일>)")."""
    return MatfitError(e.code, e.message, retryable=e.retryable, issues=e.issues,
                       detail=(*e.detail, ("manual_snippet", snippet), ("snippet_file", where)))


def _cd(folder: Path) -> str:
    return f'cd /d "{folder}"' if sys.platform == "win32" else f'cd "{folder}"'


def _install_example(cmd: str) -> str:
    return f"Node.js 설치 후 {cmd}" if cmd.startswith("npm ") else cmd


def install_guide_lines(client: str = "gemini") -> list[str]:
    """클라이언트 명령이 없을 때 보이는 설치 안내(설치는 자동으로 하지 않는다)."""
    if client == "gemini":
        return ["Gemini CLI(gemini 명령)를 찾지 못했습니다. 설치는 자동으로 하지 않습니다.",
                f"  설치 안내: {GEMINI_INSTALL_URL}",
                f"  예: Node.js 설치 후 {GEMINI_INSTALL_CMD}  → 새 명령 창에서 이 배치를 다시 실행"]
    spec = CLIENT_SPECS[client]
    first, *more = spec.install_cmds
    return [f"{spec.display}({spec.command} 명령)를 찾지 못했습니다. 설치는 자동으로 하지 않습니다.",
            f"  설치 안내: {spec.install_url}", f"  예: {_install_example(first)}",
            *(f"  또는: {_install_example(c)}" for c in more), "  설치한 뒤 새 명령 창에서 이 배치를 다시 실행하세요"]


def open_project_line(short: str = "Gemini") -> str:
    """프로젝트 여는 법 안내 한 줄(연결은 프로젝트를 고르지 않는다, §10.4)."""
    return (f'프로젝트는 {short}에게 말하세요(예: "{OPEN_PROJECT_EXAMPLE}", "<이름> 프로젝트 열어 줘"): matfit 서버가 '
            "project_recent(GUI 최근 프로젝트 목록)로 찾아 project_open으로 엽니다")


def next_steps(workspace: Path, excluded: Sequence[str], has_gemini: bool) -> list[str]:
    steps = [f"설치 폴더의 {CONNECT_BAT}을 두 번 클릭하세요: 같은 창에서 Gemini CLI를 엽니다"
             "(프로젝트·폴더 선택 없음)",
             open_project_line(),
             f"직접 열려면: {_cd(workspace)} 다음 gemini",
             "처음 실행하면 폴더 신뢰(Trust folder)를 물을 수 있습니다: 신뢰해야 이 폴더 설정(.gemini/settings.json)과 "
             "MCP 서버가 켜집니다(나중에 바꾸려면 Gemini CLI에서 /permissions)",
             "Gemini CLI에서 /mcp 로 matfit 서버와 도구 목록을 확인하세요. 도구를 부를 때마다 확인을 묻습니다(trust: false)"]
    if excluded:
        steps.append(f"이 폴더에서는 Gemini 내장 셸·파일 쓰기 도구({', '.join(excluded)})를 껐습니다"
                     "(켜려면 --allow-shell로 다시 연결하세요)")
    if not has_gemini:
        steps.append(f"gemini 명령을 찾지 못했습니다: Node.js 설치 후 {GEMINI_INSTALL_CMD} (안내: {GEMINI_INSTALL_URL}). "
                     "설치는 자동으로 하지 않습니다")
    steps.append(f'해제: {DISCONNECT_BAT} 또는 matfit agent disconnect --client gemini --workspace "{workspace}"')
    return steps


def gemini_command(which: Callable[[str], str | None] = shutil.which) -> str | None:
    return which("gemini")


def find_client(client: str, which: Callable[[str], str | None] = shutil.which) -> str | None:
    """클라이언트 실행 명령 경로(PATH). Gemini는 `gemini_command`(시험이 바꿔 끼움)."""
    if client == "gemini":
        return gemini_command(which)
    return which(CLIENT_SPECS[client].command)


def recorded_mode(record_dir: Path, workspace: Path, client: str = "gemini") -> tuple[Mode | None, bool | None]:
    """이 작업 폴더 연결 기록의 (모드, --allow-shell). 기록이 없거나 값이 이상하면 그 칸은 None(`--keep-mode`가 이어 쓸
    값)."""
    record = read_record(record_dir, workspace, client) or {}
    try:
        mode: Mode | None = Mode(record.get("mode"))
    except ValueError:
        mode = None
    shell = record.get("allow_shell")
    return mode, shell if isinstance(shell, bool) else None


# ---------------------------------------------------------------- connect / disconnect

def connect_gemini(workspace: Path, mode: Mode | str, *, record_dir: Path, allow_shell: bool = False,
                   dry_run: bool = False, python: str | None = None, now: datetime | None = None,
                   which: Callable[[str], str | None] = shutil.which,
                   legacy_projects: Sequence[str] = ()) -> dict[str, Any]:
    """`<workspace>/.gemini/settings.json`에 `mcpServers.matfit`(프로젝트 없이 시작하는 서버)를 병합한다. 내용이 같으면
    쓰지도 백업하지도 않는다. 기록은 사용자 설정 폴더(`record_dir`)에 둔다. 이어서 `legacy_projects`(GUI 최근·고정
    프로젝트) 중 예전 프로젝트 단위 연결 기록이 있는 곳을 그 기록대로 정리한다(`legacy_cleaned`)."""
    ws = Path(os.path.abspath(workspace))
    mode = Mode(mode)
    when = now or now_seoul()
    entry = server_entry(console_python(python), str(ws), mode, frozen=python is None and is_frozen())
    path = _settings_path(ws)
    records = _read_records(record_dir)
    key = _key(ws)
    record = records.get(key)
    try:
        current = parse_settings(_read_text(path))
        merged = merge_gemini(current, entry, allow_shell=allow_shell, record=record)
    except MatfitError as e:
        raise _with_snippet(_at(e, path), entry, () if allow_shell else GEMINI_SHELL_WRITE_TOOLS) from e
    backup: Path | None = None
    record_new = {"client": "gemini", "workspace": str(ws), "settings_path": str(path), "server_key": SERVER_KEY,
                  "server": entry, "excluded_builtin": list(merged.excluded), "created": list(merged.created),
                  "mode": str(mode), "allow_shell": bool(allow_shell)}
    same_record = record is not None and {k: record.get(k) for k in record_new} == record_new
    if not dry_run:
        if merged.changed:
            if path.is_file():
                backup = _backup(path, when)
            _write_atomic(path, settings_text(merged.settings))
        if merged.changed or not same_record:
            records[key] = {**record_new, "time_utc": when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "matfit_version": matfit_version(), "toolset_version": TOOLSET_VERSION}
            _write_records(record_dir, records)
    cleaned, failed = clean_legacy_projects(legacy_projects, ws, dry_run=dry_run, now=when)
    data: dict[str, Any] = {
        "settings_path": str(path), "backup_path": None if backup is None else str(backup),
        "changed": merged.changed, "mode": str(mode), "max_tier": MODE_MAX_TIER[mode].name,
        "excluded_builtin": list(merged.excluded), "check": None, "dry_run": bool(dry_run),
        "server": entry, "workspace": str(ws), "record_path": str(record_path(record_dir)),
        "legacy_cleaned": cleaned, "legacy_failed": failed,
        "next": next_steps(ws, merged.excluded, gemini_command(which) is not None)}
    if dry_run:
        data["preview"] = merged.settings
    return data


def _unmerge_file(path: Path, record: Mapping[str, Any] | None, *, dry_run: bool, when: datetime
                  ) -> dict[str, Any]:
    """설정 파일에서 기록에 있는 것만 지운다(기록이 없으면 `mcpServers.matfit`만). 바뀌면 백업 후 원자적 쓰기."""
    try:
        current = parse_settings(_read_text(path))
    except MatfitError as e:
        raise _at(e, path, f". 직접 mcpServers.{SERVER_KEY}와 기록된 tools.exclude 항목을 지워 주세요") from e
    cleaned, changed = unmerge_gemini(current, record)
    servers = current.get("mcpServers")
    had_server = isinstance(servers, dict) and SERVER_KEY in servers
    tools = current.get("tools")
    before_ex = tools.get("exclude") if isinstance(tools, dict) and isinstance(tools.get("exclude"), list) else []
    excluded = (record or {}).get("excluded_builtin")
    ours = {n for n in excluded if isinstance(n, str)} if isinstance(excluded, list) else set()
    restored = [n for n in before_ex if isinstance(n, str) and n in ours]
    backup: Path | None = None
    if changed and not dry_run:
        backup = _backup(path, when)
        _write_atomic(path, settings_text(cleaned))
    return {"settings_path": str(path), "backup_path": None if backup is None else str(backup), "changed": changed,
            "removed_server": had_server, "restored_builtin": restored, "had_record": record is not None,
            "dry_run": bool(dry_run)}


def disconnect_gemini(workspace: Path, *, record_dir: Path, dry_run: bool = False, now: datetime | None = None
                      ) -> dict[str, Any]:
    """작업 폴더 연결 해제: 기록에 있는 것만 지운다(기록이 없으면 `mcpServers.matfit`만). 기록 항목도 지운다."""
    ws = Path(os.path.abspath(workspace))
    when = now or now_seoul()
    records = _read_records(record_dir)
    key = _key(ws)
    data = _unmerge_file(_settings_path(ws), records.get(key), dry_run=dry_run, when=when)
    if not dry_run and key in records:
        del records[key]
        _write_records(record_dir, records)
    return {**data, "workspace": str(ws)}


def disconnect_legacy_project(project: Path, *, dry_run: bool = False, now: datetime | None = None
                              ) -> dict[str, Any]:
    """예전 프로젝트 단위 연결(§10.1) 해제: `<project>/.gemini/settings.json`에서 그 프로젝트 기록에 있는 것만 지우고
    (기록이 없으면 `mcpServers.matfit`만) 기록 파일을 지운다(백업은 남는다)."""
    root = Path(os.path.abspath(project))
    when = now or now_seoul()
    data = _unmerge_file(_settings_path(root), read_legacy_record(root), dry_run=dry_run, when=when)
    if not dry_run:
        rp = _legacy_record_path(root)
        if rp.is_file():
            rp.unlink()
    return {**data, "project": str(root)}


def legacy_project_result(project: Path, *, dry_run: bool = False, now: datetime | None = None
                          ) -> dict[str, Any]:
    """`disconnect --project P`의 예전 연결 해제를 부분 결과로(§10.5): 작업 폴더 해제는 이미 끝났으므로 실패해도 전체를
    실패로 만들지 않는다. 성공 = `disconnect_legacy_project` 결과 + `path`·`removed`(지운 것이 있음, dry-run이면 지울
    것)·`error: None`, 실패 = `{path, project, removed: False, changed: False, error: {code, message, issues}}`."""
    root = Path(os.path.abspath(project))
    try:
        data = disconnect_legacy_project(root, dry_run=dry_run, now=now)
    except MatfitError as e:
        err: dict[str, Any] = {"code": str(e.code), "message": e.message,
                               "issues": [{"path": i.path, "message": i.message, "severity": i.severity}
                                          for i in e.issues]}
    except Exception as e:  # noqa: BLE001 - 예전 연결 하나가 해제 전체를 막지 않게
        err = {"code": str(ErrorCode.INTERNAL), "message": f"{type(e).__name__}: {e}"[:300], "issues": []}
    else:
        return {**data, "path": data["project"], "removed": bool(data["changed"]), "error": None}
    return {"path": str(root), "project": str(root), "removed": False, "changed": False, "error": err}


def clean_legacy_projects(projects: Sequence[str], workspace: Path, *, dry_run: bool = False,
                          now: datetime | None = None) -> tuple[list[str], list[dict[str, str]]]:
    """예전 프로젝트 단위 연결 정리(§10.4): `projects` 중 예전 기록(`<project>/agent/connect_gemini.json`)이 읽히고
    모양이 맞는 곳만 그 기록에 있는 것을 지운다(백업). 기록이 없는 프로젝트·작업 폴더 자신은 건드리지 않는다. 실패
    (못 읽는 기록·모양이 틀린 기록·JSON이 아닌 설정·OS 오류·예상하지 못한 오류)는 연결을 막지 않고 프로젝트마다
    (경로, 사유)로 돌려준다."""
    cleaned: list[str] = []
    failed: list[dict[str, str]] = []
    seen = {_key(workspace)}
    for p in projects:
        shown = str(p)
        try:
            root = Path(os.path.abspath(p))
            shown = str(root)
            k = _key(root)
            if k in seen:
                continue
            seen.add(k)
            record, why = _legacy_record(root)
            if why is not None:
                failed.append({"path": str(root), "reason": f"예전 연결 기록을 읽지 못해 그대로 두었다({why})"[:300]})
                continue
            if record is None:
                continue
            disconnect_legacy_project(root, dry_run=dry_run, now=now)
        except Exception as e:  # noqa: BLE001 - 프로젝트 하나의 실패가 연결을 막지 않게
            why = e.message if isinstance(e, MatfitError) else f"{type(e).__name__}: {e}"
            failed.append({"path": shown, "reason": why[:300]})
            continue
        cleaned.append(str(root))
    return cleaned, failed


# ---------------------------------------------------------------- Codex CLI·Claude Code(§10.6)

def _now_utc(when: datetime) -> str:
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _keep_record(records: dict[str, dict[str, Any]], key: str, record: Mapping[str, Any] | None,
                 record_new: Mapping[str, Any], when: datetime, *, changed: bool, record_dir: Path, client: str) -> None:
    """기록 항목을 쓴다: 설정을 바꿨거나 내용(시각 제외)이 다를 때만(Gemini와 같은 규칙)."""
    same = record is not None and {k: record.get(k) for k in record_new} == dict(record_new)
    if changed or not same:
        records[key] = {**record_new, "time_utc": _now_utc(when), "matfit_version": matfit_version(),
                        "toolset_version": TOOLSET_VERSION}
        _write_records(record_dir, records, client)


def _created_files(ws: Path, record: Mapping[str, Any] | None, rels: Sequence[str]) -> list[str]:
    """이 연결이 만든 파일·폴더(작업 폴더 기준 `/` 경로): 지금 없는 것(이번에 만든다) + 전에 만든 것 중 아직 있는 것."""
    before = record.get("created_files") if record else None
    prev = [x for x in before if isinstance(x, str)] if isinstance(before, list) else []
    now = [r for r in rels if not _settings_path(ws, r).exists()]
    return sorted(dict.fromkeys([*[r for r in prev if r in rels and r not in now and _settings_path(ws, r).exists()],
                                 *now]))


def _file_result(path: Path, backup: Path | None, changed: bool) -> dict[str, Any]:
    return {"path": str(path), "backup_path": None if backup is None else str(backup), "changed": bool(changed)}


def client_next_steps(client: str, workspace: Path, excluded: Sequence[str], has_client: bool, *,
                      sandbox_mode: str | None = None, mcpjson_off: bool = False) -> list[str]:
    """Codex·Claude 연결 결과의 `next`(Gemini는 `next_steps`)."""
    spec = CLIENT_SPECS[client]
    steps = [f"설치 폴더의 {spec.connect_bat}을 두 번 클릭하세요: 같은 창에서 {spec.display}를 엽니다(프로젝트·폴더 선택 없음)",
             open_project_line(spec.short),
             f"직접 열려면: {_cd(workspace)} 다음 {spec.command}"]
    if client == "codex":
        steps.append('처음 실행하면 이 폴더를 신뢰할지 묻습니다: "Trust and continue"를 고르세요. "Open restricted"를 고르면 '
                     f"이 폴더 설정({CODEX_CONFIG_REL})을 읽지 않아 matfit 도구가 없습니다")
    else:
        steps.append(f"처음 실행하면 이 폴더를 신뢰할지 묻고, 이어서 {CLAUDE_MCP_REL}의 matfit 서버를 쓸지 물을 수 있습니다: "
                     "둘 다 허용하세요(matfit 사용)")
    steps.append(f"{spec.display}에서 /mcp 로 matfit 서버와 도구 목록을 확인하세요")
    if client == "codex" and (excluded or sandbox_mode):
        steps.append(f"이 폴더에서는 Codex 셸 도구({', '.join(excluded)})를 끄고 샌드박스를 읽기 전용(sandbox_mode = "
                     f'"{sandbox_mode}")으로 했습니다(켜려면 --allow-shell로 다시 연결하세요)')
    elif client == "claude" and excluded:
        steps.append(f"이 폴더에서는 Claude Code 내장 셸·파일 쓰기 도구({', '.join(excluded)})를 껐습니다({CLAUDE_LOCAL_REL}의 "
                     "permissions.deny, 켜려면 --allow-shell로 다시 연결하세요)")
    if mcpjson_off:
        steps.append(f"{CLAUDE_LOCAL_REL}의 disabledMcpjsonServers에 matfit이 있어(전에 '사용 안 함'을 고름) Claude Code가 "
                     "서버를 켜지 않습니다: 그 항목을 지우거나 claude mcp reset-project-choices 뒤 다시 실행하세요")
    if not has_client:
        steps.append(f"{spec.command} 명령을 찾지 못했습니다: {_install_example(spec.install_cmds[0])} "
                     f"(안내: {spec.install_url}). 설치는 자동으로 하지 않습니다")
    steps.append(f'해제: {spec.disconnect_bat} 또는 matfit agent disconnect --client {client} --workspace "{workspace}"')
    return steps


def _client_base(client: str, workspace: Path, record_dir: Path, now: datetime | None
                 ) -> tuple[Path, datetime, dict[str, dict[str, Any]], str]:
    """(작업 폴더 절대 경로, 시각, 이 클라이언트의 작업 폴더별 기록, 이 작업 폴더의 기록 키)."""
    ws = Path(os.path.abspath(workspace))
    return ws, now or now_seoul(), _read_records(record_dir, client), _key(ws)


def connect_codex(workspace: Path, mode: Mode | str, *, record_dir: Path, allow_shell: bool = False,
                  dry_run: bool = False, python: str | None = None, now: datetime | None = None,
                  which: Callable[[str], str | None] = shutil.which) -> dict[str, Any]:
    """`<workspace>/.codex/config.toml`을 이 연결의 고정 틀로 쓴다(§10.6 소유 규칙: 없거나, 기록의 `written_sha256`과
    같거나, 새 글과 같을 때만). 관리 값이 모두 같고 더한 것이 허용 덤(다른 MCP 서버 표·matfit 도구별 승인 설정)뿐이면
    쓰지 않고 그대로 쓴다(`codex_file`: "ours_with_extras"). 사용자 파일·관리 값이 다르거나 허용 덤 밖의 설정이 있는
    고친 파일·읽을 수 없는 파일이면 쓰지 않고 INVALID_STATE + 넣을 조각(어느 값·키인지 issue로). 내용이 같으면 쓰지도
    백업하지도 않는다. 기록은 사용자 설정 폴더 `agent/connect_codex.json`."""
    ws, when, records, key = _client_base("codex", workspace, record_dir, now)
    mode = Mode(mode)
    entry = codex_server_entry(console_python(python), str(ws), mode, frozen=python is None and is_frozen())
    path = _settings_path(ws, CODEX_CONFIG_REL)
    record = records.get(key)
    text = codex_config_text(entry, allow_shell=allow_shell)
    current = path.read_bytes() if path.is_file() else None
    state = codex_file_state(current, text, record, entry=entry, allow_shell=allow_shell)
    if state == "foreign":
        raise _codex_foreign(path, current or b"", entry, text, allow_shell=allow_shell)
    changed = state in ("absent", "ours")
    excluded = [] if allow_shell else list(CODEX_SHELL_FEATURES)
    sandbox = None if allow_shell else CODEX_SANDBOX_MODE
    record_new = {"client": "codex", "workspace": str(ws), "settings_path": str(path), "server_key": SERVER_KEY,
                  "server": entry, "excluded_builtin": excluded, "sandbox_mode": sandbox,
                  "created_files": _created_files(ws, record, (".codex", CODEX_CONFIG_REL)),
                  "written_sha256": sha256_hex(text.encode("utf-8")), "mode": str(mode),
                  "allow_shell": bool(allow_shell)}
    backup: Path | None = None
    if not dry_run:
        if changed:
            if current is not None:
                backup = _backup(path, when)
            _write_atomic(path, text)
        _keep_record(records, key, record, record_new, when, changed=changed, record_dir=record_dir, client="codex")
    data: dict[str, Any] = {
        "client": "codex", "settings_path": str(path), "backup_path": None if backup is None else str(backup),
        "changed": changed, "mode": str(mode), "max_tier": MODE_MAX_TIER[mode].name, "excluded_builtin": excluded,
        "sandbox_mode": sandbox, "check": None, "client_trust": None, "dry_run": bool(dry_run), "server": entry,
        "codex_file": state, "workspace": str(ws), "record_path": str(record_path(record_dir, "codex")),
        "files": [_file_result(path, backup, changed)], "legacy_cleaned": [], "legacy_failed": [],
        "next": client_next_steps("codex", ws, excluded, find_client("codex", which) is not None,
                                  sandbox_mode=sandbox)}
    if dry_run:
        data["preview"] = text
    return data


def _show(value: object) -> str:
    """관리 값 차이 안내의 값(짧게). 없으면 "없음"."""
    return "없음" if value is None else json.dumps(value, ensure_ascii=False, default=str)[:160]   # TOML 날짜·시각은 글로


def _codex_foreign(path: Path, current: bytes, entry: Mapping[str, Any], text: str, *, allow_shell: bool
                   ) -> MatfitError:
    """`.codex/config.toml`을 바꾸지 않는 경우의 INVALID_STATE + 조각. `[mcp_servers.matfit]`이 있는 TOML이면 관리 값 중
    무엇이 다른지(점 경로마다 issue: 지금 값 · 이 연결 값)와 허용 덤 밖의 설정(점 경로마다 issue: 허용 덤 안내 · 지금
    값)을 알린다. 읽을 수 없거나 matfit 항목이 없으면 예전 문구 그대로."""
    msg = (f"{path}는 이 연결이 쓴 파일이 아니거나 그 뒤 고친 파일이라 자동으로 바꾸지 않습니다. 직접 "
           f"[mcp_servers.{SERVER_KEY}]를 넣거나, 이 파일을 다른 이름으로 옮긴 뒤 다시 연결하세요")
    data = codex_parse(current)
    found = bool(data) and codex_matfit_table(data) is not None
    diffs = codex_managed_diff(data, entry, allow_shell=allow_shell) if found else []
    extras = codex_extra_keys(data, entry, allow_shell=allow_shell) if found else []
    if not diffs and not extras:
        issues = (Issue(ErrorCode.INVALID_STATE, CODEX_CONFIG_REL, "이 연결이 쓴 내용과 다름(사용자 파일)"),)
        return _with_text_snippet(MatfitError(ErrorCode.INVALID_STATE, msg, issues=issues), text, CODEX_CONFIG_REL)
    parts = []
    if diffs:
        parts.append(f"이 연결이 관리하는 값이 다시 연결할 값과 다릅니다: {', '.join(k for k, _, _ in diffs)}")
    if extras:
        parts.append(f"이 연결이 쓰지 않는 설정이 있습니다 — {CODEX_EXTRAS_ALLOWED}: {', '.join(k for k, _ in extras)}")
    msg = (f"{path}는 사람이 고친 파일이라 자동으로 바꾸지 않고 이대로 실행하지도 않습니다. {'. '.join(parts)}. "
           + ("모드·설치 위치·--allow-shell을 바꿨다면 그 값만 조각대로 고치고, " if diffs else "")
           + ("덤이 아닌 설정은 지우고, " if extras else "")
           + "아니면 이 파일을 다른 이름으로 옮긴 뒤 다시 연결하세요")
    issues = (*(Issue(ErrorCode.INVALID_STATE, f"{CODEX_CONFIG_REL}:{k}", f"지금 {_show(now)} · 이 연결 값 {_show(want)}")
                for k, now, want in diffs),
              *(Issue(ErrorCode.INVALID_STATE, f"{CODEX_CONFIG_REL}:{k}",
                      f"이 연결이 쓰지 않는 설정 — {CODEX_EXTRAS_ALLOWED} · 지금 {_show(now)}") for k, now in extras))
    return _with_text_snippet(MatfitError(ErrorCode.INVALID_STATE, msg, issues=issues), text, CODEX_CONFIG_REL)


def _write_json(path: Path, settings: Mapping[str, Any], changed: bool, *, backup: bool, dry_run: bool,
                when: datetime) -> Path | None:
    """바뀌었으면 (`backup`이면 지금 파일을 백업한 뒤) 원자적 쓰기. 백업 경로."""
    if not changed or dry_run:
        return None
    saved = _backup(path, when) if backup else None
    _write_atomic(path, settings_text(settings))
    return saved


def _only_ours(rel: str, made: set[str], unmerged: Mapping[str, Any]) -> bool:
    """이 연결이 만든 파일이고 지금 내용이 모두 이 연결이 넣은 것(기록대로 해제하면 `{}`) — 다시 쓸 때 백업하지 않는다
    (잃을 것이 없고, 백업이 남으면 해제가 만든 `.claude/`를 지울 수 없다 — 해제의 `{}` 규칙과 같음)."""
    return rel in made and not unmerged


def connect_claude(workspace: Path, mode: Mode | str, *, record_dir: Path, allow_shell: bool = False,
                   dry_run: bool = False, python: str | None = None, now: datetime | None = None,
                   which: Callable[[str], str | None] = shutil.which) -> dict[str, Any]:
    """`<workspace>/.mcp.json`에 `mcpServers.matfit`(type stdio)을, `.claude/settings.local.json`에 내장 셸·파일 쓰기
    도구 deny와 `enabledMcpjsonServers`의 `matfit`을 병합한다(§10.6). 두 파일을 모두 읽고 병합한 뒤에만 쓰고(하나가
    JSON이 아니면 아무것도 쓰지 않음), deny가 있는 개인 설정을 먼저 쓴다(서버만 켜지고 deny가 빠진 상태를 남기지
    않게). 이 연결이 만든 파일의 내용이 모두 이 연결이 넣은 것이면 다시 쓸 때 백업하지 않는다(`_only_ours`). 기록은
    사용자 설정 폴더 `agent/connect_claude.json`."""
    ws, when, records, key = _client_base("claude", workspace, record_dir, now)
    mode = Mode(mode)
    entry = claude_server_entry(console_python(python), mode, frozen=python is None and is_frozen())
    mcp_path, local_path = _settings_path(ws, CLAUDE_MCP_REL), _settings_path(ws, CLAUDE_LOCAL_REL)
    record = records.get(key)
    want = () if allow_shell else CLAUDE_SHELL_WRITE_TOOLS
    snippet = claude_snippets(entry, want)
    where = f"{CLAUDE_MCP_REL} · {CLAUDE_LOCAL_REL}"
    try:
        mcp_now = parse_settings(_read_text(mcp_path, CLAUDE_MCP_REL), CLAUDE_MCP_REL)
        merged = merge_mcp_json(mcp_now, entry, record)
    except MatfitError as e:
        raise _with_text_snippet(_at(e, mcp_path), snippet, where) from e
    try:
        local_now = parse_settings(_read_text(local_path, CLAUDE_LOCAL_REL), CLAUDE_LOCAL_REL)
        local = merge_claude_local(local_now, allow_shell=allow_shell, record=record)
    except MatfitError as e:
        raise _with_text_snippet(_at(e, local_path), snippet, where) from e
    changed = merged.changed or local.changed
    record_new = {"client": "claude", "workspace": str(ws), "settings_path": str(mcp_path),
                  "local_settings_path": str(local_path), "server_key": SERVER_KEY, "server": entry,
                  "excluded_builtin": list(local.denied), "enabled_mcpjson": local.enabled,
                  "created": list(merged.created), "local_created": list(local.created),
                  "created_files": _created_files(ws, record, (CLAUDE_MCP_REL, ".claude", CLAUDE_LOCAL_REL)),
                  "mode": str(mode), "allow_shell": bool(allow_shell)}
    made = {x for x in (record or {}).get("created_files") or () if isinstance(x, str)}
    local_backup = _write_json(local_path, local.settings, local.changed, dry_run=dry_run, when=when,
                               backup=local_path.is_file() and not _only_ours(
                                   CLAUDE_LOCAL_REL, made, unmerge_claude_local(local_now, record)[0]))
    backup = _write_json(mcp_path, merged.settings, merged.changed, dry_run=dry_run, when=when,
                         backup=mcp_path.is_file() and not _only_ours(CLAUDE_MCP_REL, made,
                                                                      unmerge_mcp_json(mcp_now, record)[0]))
    if not dry_run:
        _keep_record(records, key, record, record_new, when, changed=changed, record_dir=record_dir, client="claude")
    off = mcpjson_disabled(local.settings)
    data: dict[str, Any] = {
        "client": "claude", "settings_path": str(mcp_path), "backup_path": None if backup is None else str(backup),
        "local_settings_path": str(local_path),
        "local_backup_path": None if local_backup is None else str(local_backup), "changed": changed,
        "mode": str(mode), "max_tier": MODE_MAX_TIER[mode].name, "excluded_builtin": list(local.denied),
        "check": None, "client_trust": None, "dry_run": bool(dry_run), "server": entry, "workspace": str(ws),
        "record_path": str(record_path(record_dir, "claude")),
        "files": [_file_result(mcp_path, backup, merged.changed), _file_result(local_path, local_backup, local.changed)],
        "mcpjson_disabled": off, "legacy_cleaned": [], "legacy_failed": [],
        "next": client_next_steps("claude", ws, local.denied, find_client("claude", which) is not None,
                                  mcpjson_off=off)}
    if dry_run:
        data["preview"] = {CLAUDE_MCP_REL: merged.settings, CLAUDE_LOCAL_REL: local.settings}
    return data


def disconnect_codex(workspace: Path, *, record_dir: Path, dry_run: bool = False, now: datetime | None = None
                     ) -> dict[str, Any]:
    """Codex 해제(`codex_file`로 알림): `.codex/config.toml`의 sha256이 기록과 같으면(`ours`) 백업 뒤 지운다(`.codex/`와
    백업은 남김). 다른 설정이 더해졌어도 관리 값이 기록대로면 관리 값만 빼고 다시 쓴다 — 더한 것이 허용 덤뿐이면
    `ours_with_extras`, 허용 덤 밖의 설정도 있으면(연결은 거절하는 파일) `user_edited`(백업 후, 남는 것이 없으면 지움;
    `toml_document`가 되읽기 확인에 실패하면 그대로 두고 `kept`에 그 상태 + `manual_remove`). 기록이 없거나 관리 값을
    사람이 고친 파일이면 지우지 않고 `kept`(`no_record`·`modified`). 기록 항목은 지운다."""
    ws, when, records, key = _client_base("codex", workspace, record_dir, now)
    path = _settings_path(ws, CODEX_CONFIG_REL)
    record = records.get(key)
    current = path.read_bytes() if path.is_file() else None
    kept: str | None = None
    backup: Path | None = None
    removed = rewritten = False
    state = "absent"
    manual: list[str] = []
    if current is not None:
        written = (record or {}).get("written_sha256")
        shell = (record or {}).get("allow_shell") is True
        server = (record or {}).get("server")
        data = codex_parse(current)
        if record is None:
            kept = state = "no_record"
        elif written == sha256_hex(current):
            removed, state = True, "ours"
        elif (data is not None and isinstance(server, dict)
              and not codex_managed_diff(data, server, allow_shell=shell)):
            state = "user_edited" if codex_extra_keys(data, server, allow_shell=shell) else "ours_with_extras"
            rest = codex_strip_managed(data, allow_shell=shell)
            try:
                text = toml_document(rest, CODEX_REWRITE_HEADER) if rest else ""
            except ValueError:
                kept, manual = state, codex_manual_remove(allow_shell=shell)
            else:
                removed, rewritten = not rest, bool(rest)
                if rewritten and not dry_run:
                    backup = _backup(path, when)
                    _write_atomic(path, text)
        else:
            kept = state = "modified"
        if removed and not dry_run:
            backup = _backup(path, when)
            path.unlink()
    if not dry_run and key in records:
        del records[key]
        _write_records(record_dir, records, "codex")
    gone = removed or rewritten
    restored = [n for n in (record or {}).get("excluded_builtin") or () if isinstance(n, str)] if gone else []
    return {"client": "codex", "settings_path": str(path), "backup_path": None if backup is None else str(backup),
            "changed": gone, "removed_server": gone, "restored_builtin": restored,
            "had_record": record is not None, "dry_run": bool(dry_run), "workspace": str(ws),
            "removed_files": [CODEX_CONFIG_REL] if removed else [], "kept": kept, "codex_file": state,
            "manual_remove": manual, "files": [_file_result(path, backup, gone)]}


def _apply_unmerge(path: Path, settings: Mapping[str, Any], changed: bool, *, ours: bool, dry_run: bool,
                   when: datetime) -> tuple[Path | None, bool]:
    """해제 결과 쓰기: 이 연결이 만든 파일이 `{}`가 되면 지운다(내용이 모두 이 연결이 넣은 것이라 백업하지 않음 — 백업이
    남으면 만든 폴더를 지울 수 없다), 아니면 백업 후 원자적 쓰기. (백업, 지움)."""
    if not changed:
        return None, False
    if ours and not settings:
        if not dry_run:
            path.unlink()
        return None, True
    if dry_run:
        return None, False
    backup = _backup(path, when)
    _write_atomic(path, settings_text(settings))
    return backup, False


def disconnect_claude(workspace: Path, *, record_dir: Path, dry_run: bool = False, now: datetime | None = None
                      ) -> dict[str, Any]:
    """Claude 해제: `.mcp.json`의 `mcpServers.matfit`과, 기록에 있는 `.claude/settings.local.json` 항목(우리가 더한 deny
    이름·`enabledMcpjsonServers`의 matfit)만 지운다(기록이 없으면 `mcpServers.matfit`만). 두 파일을 다 읽은 뒤 서버
    파일부터 쓴다. 이 연결이 만든 파일이 `{}`가 되면 지우고, 만든 `.claude/`가 비면 지운다."""
    ws, when, records, key = _client_base("claude", workspace, record_dir, now)
    mcp_path, local_path = _settings_path(ws, CLAUDE_MCP_REL), _settings_path(ws, CLAUDE_LOCAL_REL)
    record = records.get(key)
    made = {x for x in (record or {}).get("created_files") or () if isinstance(x, str)}
    hint = f". 직접 mcpServers.{SERVER_KEY}와 기록된 permissions.deny 항목을 지워 주세요"
    try:
        mcp_now = parse_settings(_read_text(mcp_path, CLAUDE_MCP_REL), CLAUDE_MCP_REL)
    except MatfitError as e:
        raise _at(e, mcp_path, hint) from e
    try:
        local_now = (parse_settings(_read_text(local_path, CLAUDE_LOCAL_REL), CLAUDE_LOCAL_REL) if record is not None
                     else {})
    except MatfitError as e:
        raise _at(e, local_path, hint) from e
    servers = mcp_now.get("mcpServers")
    had_server = isinstance(servers, dict) and SERVER_KEY in servers
    mcp_out, mcp_changed = unmerge_mcp_json(mcp_now, record)
    local_out, local_changed, restored = (unmerge_claude_local(local_now, record) if record is not None
                                          else ({}, False, []))
    backup, mcp_gone = _apply_unmerge(mcp_path, mcp_out, mcp_changed, ours=CLAUDE_MCP_REL in made, dry_run=dry_run,
                                      when=when)
    local_backup, local_gone = _apply_unmerge(local_path, local_out, local_changed, ours=CLAUDE_LOCAL_REL in made,
                                              dry_run=dry_run, when=when)
    removed = [r for r, gone in ((CLAUDE_MCP_REL, mcp_gone), (CLAUDE_LOCAL_REL, local_gone)) if gone]
    folder = local_path.parent
    if ".claude" in made and folder.is_dir() and (local_gone or not local_path.exists()):
        left = [p for p in folder.iterdir() if not (dry_run and p == local_path)]
        if not left:
            if not dry_run:
                folder.rmdir()
            removed.append(".claude")
    if not dry_run and key in records:
        del records[key]
        _write_records(record_dir, records, "claude")
    return {"client": "claude", "settings_path": str(mcp_path), "backup_path": None if backup is None else str(backup),
            "local_settings_path": str(local_path),
            "local_backup_path": None if local_backup is None else str(local_backup),
            "changed": mcp_changed or local_changed, "removed_server": had_server, "restored_builtin": restored,
            "had_record": record is not None, "dry_run": bool(dry_run), "workspace": str(ws),
            "removed_files": removed,
            "files": [_file_result(mcp_path, backup, mcp_changed), _file_result(local_path, local_backup, local_changed)]}


def connect_client(client: str, workspace: Path, mode: Mode | str, *, record_dir: Path, **kw: Any) -> dict[str, Any]:
    """`--client`로 고른 연결(Gemini의 예전 프로젝트 정리 대상은 `legacy_projects`로)."""
    if client == "gemini":
        return connect_gemini(workspace, mode, record_dir=record_dir, **kw)
    kw.pop("legacy_projects", None)
    return (connect_codex if client == "codex" else connect_claude)(workspace, mode, record_dir=record_dir, **kw)


def disconnect_client(client: str, workspace: Path, *, record_dir: Path, dry_run: bool = False,
                      now: datetime | None = None) -> dict[str, Any]:
    fn = {"gemini": disconnect_gemini, "codex": disconnect_codex, "claude": disconnect_claude}[client]
    return fn(workspace, record_dir=record_dir, dry_run=dry_run, now=now)


# ---------------------------------------------------------------- Codex 폴더 신뢰 점검(읽기만)

def codex_home(env: Mapping[str, str] | None = None) -> Path:
    """Codex 사용자 설정 폴더: `CODEX_HOME`, 없으면 `~/.codex`."""
    value = (os.environ if env is None else env).get("CODEX_HOME")
    return Path(value) if value else Path(os.path.expanduser("~")) / ".codex"


def _trust_key(path: str, windows: bool) -> str:
    p = str(path).removeprefix("\\\\?\\")         # Windows 확장 경로 접두어
    return ntpath.normpath(p).lower() if windows else posixpath.normpath(p)


def _worktree_main_root(dot_git: Path) -> Path | None:
    """git worktree의 `.git` 파일(`gitdir: <주 저장소>/.git/worktrees/<이름>`) → 주 저장소 최상위(Codex는 worktree에
    주 저장소의 신뢰를 적용 — 0.180.0 실측). 그 밖(폴더·서브모듈·못 읽음)은 None."""
    try:
        line = dot_git.read_text(encoding="utf-8").strip() if dot_git.is_file() else ""
    except (OSError, UnicodeDecodeError):
        return None
    if not line.startswith("gitdir:"):
        return None
    gitdir = Path(line[len("gitdir:"):].strip())
    gitdir = gitdir if gitdir.is_absolute() else dot_git.parent / gitdir
    return gitdir.parent.parent.parent if gitdir.parent.name == "worktrees" else None


def _trust_candidates(workspace: Path) -> list[Path]:
    """신뢰를 찾을 폴더: 작업 폴더, 그 다음 Codex가 신뢰를 적용하는 git 최상위(`.git`이 있는 가장 가까운 위 폴더,
    git worktree면 주 저장소 최상위)."""
    out = [workspace]
    for folder in (workspace, *workspace.parents):
        if (folder / ".git").exists():
            root = _worktree_main_root(folder / ".git") or folder
            if root != workspace:
                out.append(root)
            break
    return out


def codex_trust(workspace: Path, *, home: Path | None = None, windows: bool | None = None) -> str:
    """Codex가 이 작업 폴더를 신뢰하는가(`$CODEX_HOME/config.toml`의 `[projects."<폴더>"] trust_level`, 읽기만):
    `trusted` · `untrusted` · `unknown`(파일·항목이 없거나 못 읽음 — 처음 실행하면 Codex가 묻는다). Windows는 대소문자
    무시. 파일은 고치지 않는다."""
    win = sys.platform == "win32" if windows is None else windows
    try:
        data = tomllib.loads((home or codex_home()).joinpath("config.toml").read_bytes().decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return "unknown"
    projects = data.get("projects")
    if not isinstance(projects, dict):
        return "unknown"
    table = {_trust_key(k, win): v for k, v in projects.items() if isinstance(v, dict)}
    for folder in _trust_candidates(Path(workspace)):
        level = (table.get(_trust_key(str(folder), win)) or {}).get("trust_level")
        if level in ("trusted", "untrusted"):
            return str(level)
    return "unknown"


# ---------------------------------------------------------------- --check

def check_server(command: str, args: Sequence[str], cwd: str | None, *, timeout_s: float = CHECK_TIMEOUT_S,
                 env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """적힌 명령으로 MCP 서버를 띄워 initialize·tools/list(LLM 없음). 실패하면 서버 표준 오류 끝부분과 함께 INVALID_STATE."""
    require_mcp()
    import anyio
    from mcp import ClientSession, StdioServerParameters, stdio_client

    params = StdioServerParameters(command=command, args=list(args), cwd=cwd,
                                   env=dict(os.environ if env is None else env))

    async def run(errlog: Any) -> dict[str, Any]:
        with anyio.fail_after(timeout_s):
            async with stdio_client(params, errlog=errlog) as (read, write):
                async with ClientSession(read, write) as session:
                    init = await session.initialize()
                    listed = await session.list_tools()
        info = init.server_info
        return {"tools": len(listed.tools), "toolset_version": info.version, "server": info.name,
                "protocol_version": init.protocol_version}

    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as errlog:
        try:
            return anyio.run(run, errlog)
        except Exception as e:  # noqa: BLE001 - 시작 실패·시간 초과·프로토콜 오류 모두 안내로 돌려준다
            errlog.seek(0)
            tail = " ".join(errlog.read().split())[-600:]
            cause = f"{type(e).__name__}: {e}"[:300]
            raise MatfitError(ErrorCode.INVALID_STATE, f"MCP 서버 점검 실패({cause}). 서버 출력: {tail or '-'}") from e


# ---------------------------------------------------------------- 클라이언트 열기(대화형)

def client_command(exe: str, *, windows: bool | None = None, comspec: str | None = None,
                   label: str = "gemini") -> str | list[str]:
    """같은 창에서 클라이언트를 띄울 명령. 인자는 하나도 넘기지 않는다(사용자 데이터가 배치 명령 줄에 들어가지 않음).
    세 클라이언트 공용(`label` = 오류 문구의 명령 이름).

    Windows의 npm 설치는 배치 `gemini.cmd`(`codex.cmd`·`claude.cmd`)다. CreateProcess에 배치를 바로 주는 것은 문서에 없는 동작이므로 문서대로
    명령 해석기를 띄운다: `"%COMSPEC%" /d /s /c ""<경로>""` — /d는 AutoRun을 끄고, /s는 바깥 따옴표 한 쌍만 벗겨
    공백·한글·괄호가 있는 경로도 따옴표 안에 남는다. 경로는 which가 찾은 파일 경로라 따옴표가 없다(있으면 거부).
    .exe나 Windows가 아닌 곳은 그대로 띄운다. which가 확장자 없는 npm 셸 스크립트(`gemini`)를 돌려준 경우(Python
    3.12.0의 which)에는 같은 폴더의 `gemini.cmd`·`gemini.exe`를 쓴다."""
    win = sys.platform == "win32" if windows is None else windows
    if win and Path(exe).suffix.lower() not in (".exe", ".com", ".cmd", ".bat"):
        exe = next((str(c) for c in (Path(exe + ".cmd"), Path(exe + ".exe")) if c.is_file()), exe)
    if win and Path(exe).suffix.lower() in (".cmd", ".bat"):
        if '"' in exe:
            raise MatfitError(ErrorCode.INVALID_STATE, f"{label} 경로에 따옴표가 있어 실행하지 않습니다: {exe}")
        shell = comspec or os.environ.get("COMSPEC") or "cmd.exe"
        return f'"{shell}" /d /s /c ""{exe}""'
    return [exe]


def _ignore_sigint(signum: int, frame: Any) -> None:
    """클라이언트 실행 중 Ctrl+C는 클라이언트 몫(SIG_IGN이 아닌 함수라 POSIX에서 자식에 물려지지 않는다)."""


def _run_here(command: str | list[str], cwd: str) -> subprocess.CompletedProcess:
    return subprocess.run(command, cwd=cwd, env=external_env())


def run_client(folder: Path, command: str | Sequence[str], *, run: Callable[..., Any] | None = None,
               display: str = "Gemini CLI") -> int:
    """클라이언트를 이 창에서(표준 입출력을 물려받아) `folder`(연결한 작업 폴더 = 설치 폴더)를 작업 폴더로 실행하고
    종료 코드를 돌려준다.
    실행 중에는 이 Python이 Ctrl+C로 먼저 끝나지 않게 SIGINT 처리기를 잠시 바꾼다(끝나면 되돌림)."""
    sys.stdout.flush()
    sys.stderr.flush()
    previous: Any = None
    installed = False
    try:
        previous = signal.signal(signal.SIGINT, _ignore_sigint)
        installed = True
    except ValueError:      # 주 스레드가 아니면(시험 등) 처리기를 바꾸지 않는다
        pass
    try:
        done = (run or _run_here)(command if isinstance(command, str) else list(command), cwd=str(folder))
        return int(done.returncode)
    except OSError as e:
        raise MatfitError(ErrorCode.INVALID_STATE, f"{display}를 실행하지 못했습니다: {e}") from e
    finally:
        if installed:
            signal.signal(signal.SIGINT, previous if previous is not None else signal.SIG_DFL)


def offer_open_gemini(folder: Path, *, which: Callable[[str], str | None] = shutil.which,
                      ask: Callable[[str], str] = input, echo: Callable[[str], None] = print) -> bool:
    """gemini가 PATH에 있으면 연결한 작업 폴더에서 새 창으로 열지 묻는다(Windows). 없으면 설치 안내만 보인다."""
    return offer_open_client("gemini", folder, which=which, ask=ask, echo=echo)


def offer_open_client(client: str, folder: Path, *, which: Callable[[str], str | None] = shutil.which,
                      ask: Callable[[str], str] = input, echo: Callable[[str], None] = print) -> bool:
    """`--open-client`: 클라이언트가 PATH에 있으면 연결한 작업 폴더에서 새 창으로 열지 묻는다(Windows). 없으면 설치
    안내만 보인다."""
    spec = CLIENT_SPECS[client]
    exe = find_client(client, which)
    if exe is None:
        for line in install_guide_lines(client):
            echo(line)
        return False
    try:
        answer = ask(f"이 폴더에서 {spec.display}를 새 창으로 열까요? [Y/n] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = "n"
    if answer not in ("", "y", "yes", "예", "ㅛ"):
        echo(f"나중에 열려면 설치 폴더의 {spec.connect_bat}을 두 번 클릭하세요(또는 {_cd(folder)} 다음 {spec.command})")
        return False
    if sys.platform == "win32":
        subprocess.Popen(["cmd.exe", "/k", spec.command], cwd=str(folder), env=external_env(),
                         creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    else:
        echo(f"새 창 열기는 Windows에서만 됩니다: {_cd(folder)} 다음 {spec.command}")
        return False
    first_run = {"gemini": "처음이면 폴더 신뢰를 묻습니다(신뢰해야 matfit 서버가 켜짐).",
                 "codex": '처음이면 폴더 신뢰를 묻습니다("Trust and continue"를 골라야 matfit 서버가 켜짐).',
                 "claude": "처음이면 폴더 신뢰와 matfit 서버 사용을 묻습니다(둘 다 허용해야 matfit 서버가 켜짐)."}[client]
    echo(f"{spec.display} 창을 열었습니다. {first_run}")
    echo(open_project_line(spec.short))
    echo(f"다음부터는 설치 폴더의 {spec.connect_bat}을 두 번 클릭하면 같은 창에서 바로 엽니다.")
    return True
