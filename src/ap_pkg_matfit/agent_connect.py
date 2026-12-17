"""MCP 클라이언트 원클릭 연결(단계 20 A3 §10.1): `matfit agent connect|disconnect --client gemini`의 파일 일.

병합 규칙은 `agent/client_config.py`(순수 함수)이고, 여기서는 읽기·백업(`settings.json.bak-YYYYmmdd-HHMMSS`)·원자적
쓰기(임시 파일 → 교체)·연결 기록(`<project>/agent/connect_gemini.json`)·`--check`(적힌 명령으로 서버를 띄워 MCP
initialize·tools/list)·Gemini CLI 찾기/열기·같은 창에서 실행(`connect_gemini.bat`의 `--run-client`)을 한다. 사용자
전역 `~/.gemini/settings.json`은 건드리지 않고, 프로젝트 폴더에는 `.gemini/`와 `agent/connect_gemini.json` 밖에 쓰지
않는다. 프로젝트 확인(ProjectService로 읽힘)·프로젝트 고르기는 호출하는 CLI가 한다.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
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
# 저장소 최상위(install.bat 옆) 원클릭 배치(사용자 요청 2026-12-17): 연결 + 실행(최근 프로젝트, 폴더 선택 없음) / 해제
CONNECT_BAT = "connect_gemini.bat"
DISCONNECT_BAT = "disconnect_gemini.bat"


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


def next_steps(project: Path, excluded: Sequence[str], has_gemini: bool) -> list[str]:
    steps = [f"설치 폴더(install.bat 옆)의 {CONNECT_BAT}을 두 번 클릭하세요: 가장 최근 프로젝트를 연결하고 같은 "
             f"창에서 Gemini CLI를 엽니다(폴더 선택 없음, 다른 프로젝트는 {CONNECT_BAT} --pick)",
             f"직접 열려면: {_cd(project)} 다음 gemini",
             "처음 실행하면 폴더 신뢰(Trust folder)를 물을 수 있다: 신뢰해야 이 폴더 설정(.gemini/settings.json)과 "
             "MCP 서버가 켜진다(나중에 바꾸려면 Gemini CLI에서 /permissions)",
             "Gemini CLI에서 /mcp 로 matfit 서버와 도구 목록을 확인한다. 도구를 부를 때마다 확인을 묻는다(trust: false)"]
    if excluded:
        steps.append(f"이 폴더에서는 Gemini 내장 셸·파일 쓰기 도구({', '.join(excluded)})를 껐다"
                     "(켜려면 --allow-shell로 다시 연결)")
    if not has_gemini:
        steps.append(f"gemini 명령을 찾지 못했다: Node.js 설치 후 {GEMINI_INSTALL_CMD} (안내: {GEMINI_INSTALL_URL}). "
                     "설치는 자동으로 하지 않는다")
    steps.append(f'해제: {DISCONNECT_BAT} 또는 matfit agent disconnect --client gemini --project "{project}"')
    return steps


def gemini_command(which: Callable[[str], str | None] = shutil.which) -> str | None:
    return which("gemini")


def recorded_mode(project: Path) -> tuple[Mode | None, bool | None]:
    """연결 기록의 (모드, --allow-shell). 기록이 없거나 값이 이상하면 그 칸은 None(`--keep-mode`가 이어 쓸 값)."""
    record = read_record(Path(os.path.abspath(project))) or {}
    try:
        mode: Mode | None = Mode(record.get("mode"))
    except ValueError:
        mode = None
    shell = record.get("allow_shell")
    return mode, shell if isinstance(shell, bool) else None


# ---------------------------------------------------------------- connect / disconnect

def connect_gemini(project: Path, mode: Mode | str, *, allow_shell: bool = False, dry_run: bool = False,
                   python: str | None = None, now: datetime | None = None,
                   which: Callable[[str], str | None] = shutil.which) -> dict[str, Any]:
    """`<project>/.gemini/settings.json`에 `mcpServers.matfit`를 병합한다. 내용이 같으면 쓰지도 백업하지도 않는다.
    프로젝트 폴더에는 `.gemini/`와 연결 기록(`agent/connect_gemini.json`) 밖에 쓰지 않는다."""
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
    record_new = {"v": RECORD_VERSION, "client": "gemini", "settings_path": GEMINI_SETTINGS_REL,
                  "server_key": SERVER_KEY, "server": entry, "excluded_builtin": list(merged.excluded),
                  "created": list(merged.created), "mode": str(mode), "allow_shell": bool(allow_shell)}
    same_record = record is not None and {k: record.get(k) for k in record_new} == record_new
    if not dry_run:
        if merged.changed:
            if path.is_file():
                backup = _backup(path, when)
            _write_atomic(path, settings_text(merged.settings))
        if merged.changed or not same_record:
            _write_atomic(_record_path(project), json.dumps(
                {**record_new, "time_utc": when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "matfit_version": matfit_version(), "toolset_version": TOOLSET_VERSION},
                ensure_ascii=False, indent=2) + "\n")
    data: dict[str, Any] = {
        "settings_path": str(path), "backup_path": None if backup is None else str(backup),
        "changed": merged.changed, "mode": str(mode), "max_tier": MODE_MAX_TIER[mode].name,
        "excluded_builtin": list(merged.excluded), "check": None, "dry_run": bool(dry_run),
        "server": entry, "next": next_steps(project, merged.excluded, gemini_command(which) is not None)}
    if dry_run:
        data["preview"] = merged.settings
    return data


def disconnect_gemini(project: Path, *, dry_run: bool = False, now: datetime | None = None) -> dict[str, Any]:
    """연결 해제: 기록에 있는 것만 지운다(기록이 없으면 `mcpServers.matfit`만). 기록 파일도 지운다."""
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
    if not dry_run:
        if changed:
            backup = _backup(path, when)
            _write_atomic(path, settings_text(cleaned))
        rp = _record_path(project)
        if rp.is_file():
            rp.unlink()
    return {"settings_path": str(path), "backup_path": None if backup is None else str(backup), "changed": changed,
            "removed_server": had_server, "restored_builtin": restored, "had_record": record is not None,
            "dry_run": bool(dry_run)}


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

def client_command(exe: str, *, windows: bool | None = None, comspec: str | None = None) -> str | list[str]:
    """같은 창에서 클라이언트를 띄울 명령. 인자는 하나도 넘기지 않는다(사용자 데이터가 배치 명령 줄에 들어가지 않음).

    Windows의 npm 설치는 배치 `gemini.cmd`다. CreateProcess에 배치를 바로 주는 것은 문서에 없는 동작이므로 문서대로
    명령 해석기를 띄운다: `"%COMSPEC%" /d /s /c ""<경로>""` — /d는 AutoRun을 끄고, /s는 바깥 따옴표 한 쌍만 벗겨
    공백·한글·괄호가 있는 경로도 따옴표 안에 남는다. 경로는 which가 찾은 파일 경로라 따옴표가 없다(있으면 거부).
    .exe나 Windows가 아닌 곳은 그대로 띄운다. which가 확장자 없는 npm 셸 스크립트(`gemini`)를 돌려준 경우(Python
    3.12.0의 which)에는 같은 폴더의 `gemini.cmd`·`gemini.exe`를 쓴다."""
    win = sys.platform == "win32" if windows is None else windows
    if win and Path(exe).suffix.lower() not in (".exe", ".com", ".cmd", ".bat"):
        exe = next((str(c) for c in (Path(exe + ".cmd"), Path(exe + ".exe")) if c.is_file()), exe)
    if win and Path(exe).suffix.lower() in (".cmd", ".bat"):
        if '"' in exe:
            raise MatfitError(ErrorCode.INVALID_STATE, f"gemini 경로에 따옴표가 있어 실행하지 않는다: {exe}")
        shell = comspec or os.environ.get("COMSPEC") or "cmd.exe"
        return f'"{shell}" /d /s /c ""{exe}""'
    return [exe]


def _ignore_sigint(signum: int, frame: Any) -> None:
    """클라이언트 실행 중 Ctrl+C는 클라이언트 몫(SIG_IGN이 아닌 함수라 POSIX에서 자식에 물려지지 않는다)."""


def run_client(project: Path, command: str | Sequence[str], *, run: Callable[..., Any] | None = None) -> int:
    """클라이언트를 이 창에서(표준 입출력을 물려받아) 프로젝트 폴더를 작업 폴더로 실행하고 종료 코드를 돌려준다.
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
        done = (run or subprocess.run)(command if isinstance(command, str) else list(command), cwd=str(project))
        return int(done.returncode)
    except OSError as e:
        raise MatfitError(ErrorCode.INVALID_STATE, f"Gemini CLI를 실행하지 못했다: {e}") from e
    finally:
        if installed:
            signal.signal(signal.SIGINT, previous if previous is not None else signal.SIG_DFL)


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
        echo(f"나중에 열려면 설치 폴더의 {CONNECT_BAT}을 두 번 클릭한다(또는 {_cd(project)} 다음 gemini)")
        return False
    if sys.platform == "win32":
        subprocess.Popen(["cmd.exe", "/k", "gemini"], cwd=str(project),
                         creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    else:
        echo(f"새 창 열기는 Windows에서만 한다: {_cd(project)} 다음 gemini")
        return False
    echo("Gemini CLI 창을 열었습니다. 처음이면 폴더 신뢰를 묻습니다(신뢰해야 matfit 서버가 켜짐).")
    echo(f"다음부터는 설치 폴더의 {CONNECT_BAT}을 두 번 클릭하면 가장 최근 프로젝트를 연결하고 같은 창에서 바로 엽니다.")
    return True
