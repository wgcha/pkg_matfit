"""MCP 클라이언트 원클릭 연결(단계 20 A3 §10.1): `matfit agent connect|disconnect --client gemini`의 파일 일.

병합 규칙은 `agent/client_config.py`(순수 함수)이고, 여기서는 읽기·백업(`settings.json.bak-YYYYmmdd-HHMMSS`)·원자적
쓰기(임시 파일 → 교체)·연결 기록(`<project>/agent/connect_gemini.json`)·`--check`(적힌 명령으로 서버를 띄워 MCP
initialize·tools/list)·Gemini CLI 찾기/열기·프로젝트 폴더 실행 배치(`<project>/matfit_gemini.bat`)를 한다. 사용자
전역 `~/.gemini/settings.json`은 건드리지 않는다. 프로젝트 확인(ProjectService로 읽힘)은 호출하는 CLI가 한다.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from ap_pkg_matfit.agent import TOOLSET_VERSION
from ap_pkg_matfit.agent.client_config import (
    GEMINI_RECORD_REL, GEMINI_SETTINGS_REL, GEMINI_SHELL_WRITE_TOOLS, RECORD_VERSION, SERVER_KEY, manual_snippet,
    merge_gemini, parse_settings, server_entry, settings_text, unmerge_gemini,
)
from ap_pkg_matfit.agent.mcp_server import require_mcp
from ap_pkg_matfit.agent.spec import MODE_MAX_TIER, Mode
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError

CHECK_TIMEOUT_S = 90.0
GEMINI_INSTALL_URL = "https://geminicli.com/docs/get-started/installation"
GEMINI_INSTALL_CMD = "npm install -g @google/gemini-cli"
# 프로젝트 폴더 실행 배치(사용자 요청 2026-12-17 "프로젝트 메인폴더에 연결 실행 원클릭 배치파일"). 이름은 고정이다:
# 기록의 경로 값은 믿지 않는다(기록을 고쳐 다른 파일을 지우게 하는 길을 막음).
LAUNCHER_NAME = "matfit_gemini.bat"
LAUNCHER_MARKER = "rem matfit-launcher: gemini"     # 우리가 쓴 파일 표시(둘째 줄). 판정은 기록의 sha256로 한다
LAUNCHER_VERSION = 1


def matfit_version() -> str:
    try:
        from importlib.metadata import version

        return version("ap-pkg-matfit")
    except Exception:  # noqa: BLE001 - 설치 정보가 없으면(소스 실행) 모름
        return "unknown"


def console_python(executable: str | None = None) -> str:
    """클라이언트가 띄울 콘솔 Python 절대 경로(pythonw.exe면 같은 폴더의 python.exe). 가상환경 링크는 풀지 않는다."""
    exe = Path(os.path.abspath(executable or sys.executable))
    if exe.name.lower() == "pythonw.exe":
        cand = exe.with_name("python.exe")
        if cand.is_file():
            return str(cand)
    return str(exe)


def _settings_path(project: Path) -> Path:
    return project.joinpath(*GEMINI_SETTINGS_REL.split("/"))


def _record_path(project: Path) -> Path:
    return project.joinpath(*GEMINI_RECORD_REL.split("/"))


def _read_text(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        return path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"{path.name}가 UTF-8 글이 아니다: {e}",
                          issues=(Issue(ErrorCode.INVALID_INPUT, GEMINI_SETTINGS_REL, "UTF-8 아님"),)) from e


def _write_atomic(path: Path, text: str) -> None:
    _write_bytes_atomic(path, text.encode("utf-8"))


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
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


def read_record(project: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(_record_path(project).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _with_snippet(e: MatfitError, entry: Mapping[str, Any], exclude: Sequence[str]) -> MatfitError:
    return MatfitError(e.code, e.message, retryable=e.retryable, issues=e.issues,
                       detail=(*e.detail, ("manual_snippet", manual_snippet(entry, exclude))))


def _cd(project: Path) -> str:
    return f'cd /d "{project}"' if sys.platform == "win32" else f'cd "{project}"'


def install_guide_lines() -> list[str]:
    """gemini 명령이 없을 때 보이는 설치 안내(설치는 자동으로 하지 않는다)."""
    return ["Gemini CLI(gemini 명령)를 찾지 못했습니다. 설치는 자동으로 하지 않습니다.",
            f"  설치 안내: {GEMINI_INSTALL_URL}",
            f"  예: Node.js 설치 후 {GEMINI_INSTALL_CMD}  → 새 명령 창에서 이 배치를 다시 실행"]


def next_steps(project: Path, excluded: Sequence[str], has_gemini: bool, launcher: Path | None = None,
               launcher_note: str | None = None) -> list[str]:
    steps: list[str] = []
    if launcher is not None:
        steps.append(f"다음부터는 프로젝트 폴더의 {launcher.name}을 두 번 클릭하세요(연결을 다시 맞추고 그 폴더에서 "
                     f"Gemini CLI를 엽니다): {launcher}")
    elif launcher_note:
        steps.append(f"프로젝트 폴더 실행 배치: {launcher_note}")
    steps += [f"Gemini CLI는 프로젝트 폴더에서 실행한다: {_cd(project)} 다음 gemini",
              "처음 실행하면 폴더 신뢰(Trust folder)를 물을 수 있다: 신뢰해야 이 폴더 설정(.gemini/settings.json)과 "
              "MCP 서버가 켜진다(나중에 바꾸려면 Gemini CLI에서 /permissions)",
              "Gemini CLI에서 /mcp 로 matfit 서버와 도구 목록을 확인한다. 도구를 부를 때마다 확인을 묻는다(trust: false)"]
    if excluded:
        steps.append(f"이 폴더에서는 Gemini 내장 셸·파일 쓰기 도구({', '.join(excluded)})를 껐다"
                     "(켜려면 --allow-shell로 다시 연결)")
    if not has_gemini:
        steps.append(f"gemini 명령을 찾지 못했다: Node.js 설치 후 {GEMINI_INSTALL_CMD} (안내: {GEMINI_INSTALL_URL}). "
                     "설치는 자동으로 하지 않는다")
    steps.append(f'해제: disconnect_gemini.bat 또는 matfit agent disconnect --client gemini --project "{project}"')
    return steps


def gemini_command(which: Callable[[str], str | None] = shutil.which) -> str | None:
    return which("gemini")


# ---------------------------------------------------------------- 프로젝트 폴더 실행 배치(matfit_gemini.bat)

def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def bat_encoding() -> str:
    """cmd.exe가 .bat을 읽는 코드 페이지(새 콘솔의 OEM 코드 페이지, 예 cp949). Windows가 아니면 utf-8."""
    if sys.platform == "win32":
        import ctypes

        return f"cp{ctypes.windll.kernel32.GetOEMCP()}"
    return "utf-8"


def launcher_text(python: str, mode: Mode | str, allow_shell: bool) -> str:
    """`matfit_gemini.bat` 내용(CRLF, 같은 입력이면 같은 글). 프로젝트 경로는 넣지 않는다(`%~dp0` = 이 파일 폴더).

    연결 명령 뒤는 괄호 한 덩어리다: cmd는 덩어리를 통째로 읽고 실행하므로 그 연결이 이 파일을 다시 써도(서식 판 변경)
    안전하다. 덩어리 안에는 goto가 없고(goto는 파일을 다시 읽음) `exit /b`로 끝난다. gemini는 npm의 gemini.cmd라
    `call`로 부른다(없으면 돌아오지 않음)."""
    mode = Mode(mode)
    shell = "on, --allow-shell" if allow_shell else "off"
    cmd = (f'"%PY%" -m ap_pkg_matfit.cli agent connect --client gemini --project "%~dp0." --mode {mode}'
           f'{" --allow-shell" if allow_shell else ""} --quiet --require-client')
    lines = [
        "@echo off",
        f"{LAUNCHER_MARKER} v{LAUNCHER_VERSION}. Written by matfit agent connect, deleted by matfit agent disconnect.",
        "rem AP PKG MatFit: open Gemini CLI in this project folder. Double-click this file.",
        "rem Each run first refreshes the matfit connection of this folder, quietly and without a folder dialog,",
        f"rem then runs gemini here in this window. Mode: {mode}. Gemini shell and file-write tools: {shell}.",
        "rem If MatFit was moved or reinstalled, run connect_gemini.bat in the install folder again.",
        "rem If you edit this file, connect will not overwrite it and disconnect will not delete it.",
        "setlocal",
        'cd /d "%~dp0" || goto no_folder',
        f'set "PY={python.replace("%", "%%")}"',
        'if not exist "%PY%" goto no_python',
        "rem The block below is read whole before it runs, so connect may rewrite this file safely.",
        "(",
        f"  {cmd}",
        "  if errorlevel 1 (",
        "    echo.",
        "    pause",
        "    exit /b 1",
        "  )",
        "  call gemini",
        "  if errorlevel 1 (",
        "    echo.",
        "    echo [error] gemini ended with an error. See the message above.",
        "    pause",
        "  )",
        "  exit /b",
        ")",
        "",
        ":no_python",
        "echo [error] MatFit is not at the path saved in this file:",
        'echo         "%PY%"',
        "echo         It was moved or reinstalled. Run connect_gemini.bat in the MatFit",
        "echo         install folder again and pick this project folder. That rewrites this file.",
        "goto fail",
        "",
        ":no_folder",
        "echo [error] Could not change to the folder of this file.",
        "goto fail",
        "",
        ":fail",
        "echo.",
        "pause",
        "exit /b 1",
    ]
    return "\r\n".join(lines) + "\r\n"


def launcher_bytes(python: str, mode: Mode | str, allow_shell: bool, encoding: str | None = None) -> bytes:
    """ASCII로 쓴다. Python 경로에 ASCII 밖 글자(한글 폴더 등)가 있으면 cmd가 읽는 코드 페이지로 쓴다.
    그 코드 페이지로 쓸 수 없으면 ValueError(UnicodeEncodeError 포함)."""
    if any(c in python for c in '"\r\n'):
        raise ValueError("Python 경로에 배치 파일에 쓸 수 없는 글자(따옴표·줄바꿈)가 있다")
    text = launcher_text(python, mode, allow_shell)
    try:
        return text.encode("ascii")
    except UnicodeEncodeError:
        enc = encoding or bat_encoding()
        try:
            return text.encode(enc)
        except LookupError as e:
            raise ValueError(f"코드 페이지 {enc}를 모른다") from e


def _recorded_launcher(record: Mapping[str, Any] | None) -> str | None:
    """기록에 있는 우리 실행 배치의 sha256(이름이 고정 이름일 때만)."""
    item = (record or {}).get("launcher")
    if isinstance(item, dict) and item.get("path") == LAUNCHER_NAME and isinstance(item.get("sha256"), str):
        return item["sha256"]
    return None


def _launcher_skip(path: Path, reason: str, existing: bytes | None = None, error: str = "") -> dict[str, Any]:
    """쓰지 않은(지우지 않은) 까닭. reason: foreign·edited·encoding·write_failed·remove_failed."""
    if reason in ("foreign", "edited") and existing is not None:
        reason = "edited" if LAUNCHER_MARKER.encode("ascii") in existing else "foreign"
    message = {
        "foreign": f"{path.name}이 이미 있고 matfit이 쓴 파일이 아니어서 그대로 두었다",
        "edited": f"{path.name}이 matfit이 쓴 뒤 고쳐져 있어(또는 연결 기록에 없어) 그대로 두었다. "
                  "새로 쓰게 하려면 그 파일을 지우고 다시 연결한다",
        "encoding": f"설치 경로를 실행 배치에 쓸 수 없어 {path.name}을 쓰지 않았다({error}). "
                    "설치 폴더를 영문 경로로 옮기면 쓸 수 있다",
        "write_failed": f"{path.name}을 쓰지 못했다: {error}",
        "remove_failed": f"{path.name}을 지우지 못했다: {error}",
    }[reason]
    return {"path": str(path), "reason": reason, "message": message}


def _plan_launcher(project: Path, python: str, mode: Mode, allow_shell: bool, record: Mapping[str, Any] | None,
                   dry_run: bool, encoding: str | None) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """실행 배치 쓰기: 없으면 쓴다, 우리 것(기록의 sha256와 같음)이면 내용이 바뀔 때만 다시 쓴다, 아니면 두고 까닭을 낸다.
    돌려줌 = (결과 data 조각, 기록 항목 또는 None)."""
    path = project / LAUNCHER_NAME
    recorded = _recorded_launcher(record)
    existing: bytes | None = None
    if path.exists() or path.is_symlink():
        try:
            existing = path.read_bytes() if path.is_file() and not path.is_symlink() else b""
        except OSError:
            existing = b""
    ours = existing is not None and recorded is not None and _sha256(existing) == recorded
    keep_rec = {"path": LAUNCHER_NAME, "sha256": recorded} if ours else None

    def result(launcher: Path | None, changed: bool, skip: dict[str, Any] | None) -> dict[str, Any]:
        return {"launcher_path": None if launcher is None else str(launcher), "launcher_changed": changed,
                "launcher_skip": skip}

    try:
        want = launcher_bytes(python, mode, allow_shell, encoding)
    except ValueError as e:
        return result(None, False, _launcher_skip(path, "encoding", error=str(e))), keep_rec
    rec = {"path": LAUNCHER_NAME, "sha256": _sha256(want)}
    if existing == want:
        return result(path, False, None), rec
    if existing is not None and not ours:
        return result(None, False, _launcher_skip(path, "foreign", existing)), None
    if not dry_run:
        try:
            _write_bytes_atomic(path, want)
        except OSError as e:
            return result(None, False, _launcher_skip(path, "write_failed", error=str(e))), keep_rec
    return result(path, True, None), rec


def _remove_launcher(project: Path, record: Mapping[str, Any] | None, dry_run: bool) -> dict[str, Any]:
    """해제: 실행 배치가 기록된 sha256와 같을 때만 지운다(고쳤으면 두고 까닭을 낸다)."""
    path = project / LAUNCHER_NAME
    recorded = _recorded_launcher(record)
    if not path.is_file() or path.is_symlink():
        return {"launcher_removed": False, "launcher_kept": None}
    try:
        existing = path.read_bytes()
    except OSError as e:
        return {"launcher_removed": False, "launcher_kept": _launcher_skip(path, "remove_failed", error=str(e))}
    if recorded is None or _sha256(existing) != recorded:
        return {"launcher_removed": False, "launcher_kept": _launcher_skip(path, "foreign", existing)}
    if not dry_run:
        try:
            path.unlink()
        except OSError as e:
            return {"launcher_removed": False, "launcher_kept": _launcher_skip(path, "remove_failed", error=str(e))}
    return {"launcher_removed": True, "launcher_kept": None}


# ---------------------------------------------------------------- connect / disconnect

def connect_gemini(project: Path, mode: Mode | str, *, allow_shell: bool = False, dry_run: bool = False,
                   python: str | None = None, now: datetime | None = None,
                   which: Callable[[str], str | None] = shutil.which,
                   launcher_encoding: str | None = None) -> dict[str, Any]:
    """`<project>/.gemini/settings.json`에 `mcpServers.matfit`를 병합하고 프로젝트 폴더 실행 배치(`matfit_gemini.bat`)를
    쓴다. 내용이 같으면 쓰지도 백업하지도 않는다. 같은 이름의 남의(또는 고친) 파일은 덮어쓰지 않는다."""
    project = Path(os.path.abspath(project))
    mode = Mode(mode)
    when = now or datetime.now()
    entry = server_entry(console_python(python), str(project), mode)
    path = _settings_path(project)
    record = read_record(project)
    try:
        current = parse_settings(_read_text(path))
        merged = merge_gemini(current, entry, allow_shell=allow_shell, record=record)
    except MatfitError as e:
        raise _with_snippet(e, entry, () if allow_shell else GEMINI_SHELL_WRITE_TOOLS) from e
    backup: Path | None = None
    if not dry_run and merged.changed:
        if path.is_file():
            backup = _backup(path, when)
        _write_atomic(path, settings_text(merged.settings))
    launcher, launcher_rec = _plan_launcher(project, entry["command"], mode, allow_shell, record, dry_run,
                                            launcher_encoding)
    record_new = {"v": RECORD_VERSION, "client": "gemini", "settings_path": GEMINI_SETTINGS_REL,
                  "server_key": SERVER_KEY, "server": entry, "excluded_builtin": list(merged.excluded),
                  "created": list(merged.created), "mode": str(mode), "allow_shell": bool(allow_shell),
                  "launcher": launcher_rec}
    same_record = record is not None and {k: record.get(k) for k in record_new} == record_new
    if not dry_run:
        if merged.changed or not same_record:
            _write_atomic(_record_path(project), json.dumps(
                {**record_new, "time_utc": when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "matfit_version": matfit_version(), "toolset_version": TOOLSET_VERSION},
                ensure_ascii=False, indent=2) + "\n")
    data: dict[str, Any] = {
        "settings_path": str(path), "backup_path": None if backup is None else str(backup),
        "changed": merged.changed, "mode": str(mode), "max_tier": MODE_MAX_TIER[mode].name,
        "excluded_builtin": list(merged.excluded), "check": None, "dry_run": bool(dry_run),
        "server": entry, **launcher,
        "next": next_steps(project, merged.excluded, gemini_command(which) is not None,
                           None if launcher["launcher_path"] is None else Path(launcher["launcher_path"]),
                           (launcher["launcher_skip"] or {}).get("message"))}
    if dry_run:
        data["preview"] = merged.settings
    return data


def disconnect_gemini(project: Path, *, dry_run: bool = False, now: datetime | None = None) -> dict[str, Any]:
    """연결 해제: 기록에 있는 것만 지운다(기록이 없으면 `mcpServers.matfit`만). 실행 배치는 기록된 sha256와 같을 때만
    지운다. 기록 파일도 지운다."""
    project = Path(os.path.abspath(project))
    when = now or datetime.now()
    path = _settings_path(project)
    record = read_record(project)
    try:
        current = parse_settings(_read_text(path))
    except MatfitError as e:
        raise MatfitError(e.code, f"{e.message}. 직접 mcpServers.{SERVER_KEY}와 기록된 tools.exclude 항목을 지워 주세요",
                          retryable=e.retryable, detail=e.detail, issues=e.issues) from e
    cleaned, changed = unmerge_gemini(current, record)
    servers = current.get("mcpServers")
    had_server = isinstance(servers, dict) and SERVER_KEY in servers
    tools = current.get("tools")
    before_ex = tools.get("exclude") if isinstance(tools, dict) and isinstance(tools.get("exclude"), list) else []
    ours = set((record or {}).get("excluded_builtin") or [])
    restored = [n for n in before_ex if n in ours]
    backup: Path | None = None
    if not dry_run and changed:
        backup = _backup(path, when)
        _write_atomic(path, settings_text(cleaned))
    launcher = _remove_launcher(project, record, dry_run)
    if not dry_run:
        rp = _record_path(project)
        if rp.is_file():
            rp.unlink()
    return {"settings_path": str(path), "backup_path": None if backup is None else str(backup), "changed": changed,
            "removed_server": had_server, "restored_builtin": restored, "had_record": record is not None,
            "dry_run": bool(dry_run), **launcher}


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


# ---------------------------------------------------------------- Gemini CLI 열기(대화형)

def offer_open_gemini(project: Path, *, which: Callable[[str], str | None] = shutil.which,
                      ask: Callable[[str], str] = input, echo: Callable[[str], None] = print) -> bool:
    """gemini가 PATH에 있으면 이 프로젝트 폴더에서 새 창으로 열지 묻는다(Windows). 없으면 설치 안내만 보인다."""
    exe = gemini_command(which)
    if exe is None:
        for line in install_guide_lines():
            echo(line)
        return False
    try:
        answer = ask("이 프로젝트 폴더에서 Gemini CLI를 새 창으로 열까요? [Y/n] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = "n"
    if answer not in ("", "y", "yes", "예", "ㅛ"):
        echo(f"나중에 열려면: {_cd(project)} 다음 gemini")
        return False
    if sys.platform == "win32":
        subprocess.Popen(["cmd.exe", "/k", "gemini"], cwd=str(project),
                         creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    else:
        echo(f"새 창 열기는 Windows에서만 한다: {_cd(project)} 다음 gemini")
        return False
    echo("Gemini CLI 창을 열었습니다. 처음이면 폴더 신뢰를 묻습니다(신뢰해야 matfit 서버가 켜짐).")
    return True
