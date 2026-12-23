"""설치본(PyInstaller exe)에서만 필요한 것들. 소스로 돌 때는 모두 아무 일도 하지 않는다(계약 docs/contracts/deploy-installer.md).

- 설치 폴더에는 exe가 둘이다: `AP_PKG_MatFit.exe`(창 전용)와 `matfit.exe`(콘솔: CLI·worker·MCP 서버).
- 외부 프로그램(솔버·Gemini CLI)을 띄울 때 exe가 자기 DLL을 찾으려고 바꾼 환경(PATH·DLL 폴더·QT_*)을 되돌린다.
- 실행 중 표시(이름 있는 뮤텍스): 설치 프로그램이 이것으로 "창이 열려 있음·계산 중"을 안다.
- 업데이트 때 쉬는 worker 끝내기: 설치 프로그램이 `STOP_FILE`을 만들면 worker는 다음 실행을 가져가기 전에 끝난다.
"""
from __future__ import annotations

import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Mapping

_EXT = ".exe" if os.name == "nt" else ""
GUI_EXE = f"AP_PKG_MatFit{_EXT}"
CLI_EXE = f"matfit{_EXT}"
MUTEX_PREFIX = "AP_PKG_MatFit_running_"             # + gui | worker | mcp | cli (packaging/matfit.iss와 같은 이름)
STOP_FILE = "stop_idle_workers"                     # %LOCALAPPDATA%\ap_pkg_matfit 아래(packaging/matfit.iss와 같은 이름)
_QT_VARS = ("QT_PLUGIN_PATH", "QML2_IMPORT_PATH")
_STARTED = time.time()
_mutex_handles: list[int] = []                      # 프로세스가 끝날 때까지 쥔다


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def local_data_dir() -> Path:
    """지워도 되는 캐시·신호 파일 폴더(`%LOCALAPPDATA%\\ap_pkg_matfit`). 사용자 설정(%APPDATA%)과 다르다."""
    return Path(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")) / "ap_pkg_matfit"


def cli_executable() -> str:
    """worker·MCP 서버를 띄울 콘솔 exe. 단일 exe 빌드처럼 옆에 `matfit.exe`가 없으면 자기 자신."""
    cand = Path(sys.executable).with_name(CLI_EXE)
    return str(cand) if cand.is_file() else sys.executable


def app_executables() -> tuple[Path, ...]:
    """코드 지문에 넣을 exe들. GUI와 worker가 다른 exe로 떠도 같은 목록이어야 지문이 같다."""
    here = Path(sys.executable)
    both = tuple(p for p in (here.with_name(GUI_EXE), here.with_name(CLI_EXE)) if p.is_file())
    return both or (here,)


def _inside(path: str, folder: str) -> bool:
    p, f = (os.path.normcase(os.path.normpath(x)) for x in (path, folder))
    return p == f or p.startswith(f + os.sep)


def external_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """외부 프로그램에 넘길 환경: exe가 넣은 `_internal` 폴더(PATH)와 Qt·PyInstaller 변수를 뺀다."""
    out = dict(os.environ if env is None else env)
    bundle = getattr(sys, "_MEIPASS", None)
    if not is_frozen() or not bundle:
        return out
    for key in [k for k in out if k.startswith("_PYI_") or (k in _QT_VARS and _inside(out[k], bundle))]:
        del out[key]
    for key in [k for k in out if k.upper() == "PATH"]:
        out[key] = os.pathsep.join(p for p in out[key].split(os.pathsep) if p and not _inside(p, bundle))
    return out


@contextmanager
def external_dll_search() -> Iterator[None]:
    """이 블록에서 띄운 자식은 Windows 기본 DLL 검색 순서를 쓴다. exe 시작 코드가 `SetDllDirectoryW(_internal)`을 부르고
    자식이 그것을 물려받으므로, 그대로 두면 솔버가 이 프로그램의 런타임 DLL을 먼저 읽는다(PyInstaller 문서)."""
    bundle = getattr(sys, "_MEIPASS", None)
    if os.name != "nt" or not is_frozen() or not bundle:
        yield
        return
    import ctypes

    k32 = ctypes.windll.kernel32
    k32.SetDllDirectoryW(None)
    try:
        yield
    finally:
        k32.SetDllDirectoryW(ctypes.c_wchar_p(bundle))


def run_kind(args: list[str]) -> str:
    """이 프로세스의 종류(실행 중 표시 이름): 인자 없음·`gui` → gui, `worker`·`mcp` 그대로, 그 밖 → cli."""
    head = args[0] if args else "gui"
    return head if head in ("gui", "worker", "mcp") else "cli"


def mark_running(kind: str) -> None:
    """설치 프로그램이 보는 뮤텍스를 프로세스가 끝날 때까지 쥔다(설치본 Windows만)."""
    if os.name != "nt" or not is_frozen():
        return
    import ctypes
    from ctypes import wintypes

    create = ctypes.windll.kernel32.CreateMutexW
    create.restype = wintypes.HANDLE
    create.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    handle = create(None, False, MUTEX_PREFIX + kind)
    if handle:
        _mutex_handles.append(handle)


def update_waiting() -> bool:
    """설치 프로그램이 쉬는 worker를 끝내 달라고 했는가(이 프로세스가 뜬 뒤에 만든 `STOP_FILE`이 있음). 실행 사이에서만
    보므로 도는 계산은 끊지 않는다. 설치 프로그램은 확인이 끝나면 파일을 지운다."""
    if not is_frozen():
        return False
    try:
        return (local_data_dir() / STOP_FILE).stat().st_mtime >= _STARTED
    except OSError:
        return False
