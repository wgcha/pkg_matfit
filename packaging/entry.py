"""설치본 진입 스크립트. 같은 스크립트로 exe 둘을 만든다(matfit_onedir.spec).

`AP_PKG_MatFit.exe`(창 전용)는 인자가 없으면 GUI, 있으면 CLI(`gui --project ...`). `matfit.exe`(콘솔)는 늘 CLI이고
worker·MCP 서버도 이 exe의 하위 명령이다.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def _prepare_frozen_environment() -> None:
    """실행 중 쓰기는 프로젝트 폴더와 %LOCALAPPDATA%\\ap_pkg_matfit만 쓴다(설치 폴더·임시 압축 해제 폴더 금지)."""
    if not getattr(sys, "frozen", False):
        return
    from ap_pkg_matfit.infrastructure.execution.frozen_app import local_data_dir

    cache = local_data_dir()
    cache.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", str(cache / "matplotlib"))


def main(argv: list[str] | None = None) -> int:
    from ap_pkg_matfit.infrastructure.execution.frozen_app import CLI_EXE, mark_running, run_kind

    args = list(sys.argv[1:] if argv is None else argv)
    if not args and Path(sys.executable).name.lower() == CLI_EXE:
        args = ["--help"]
    _prepare_frozen_environment()
    mark_running(run_kind(args))
    if not args:
        from ap_pkg_matfit.ui.__main__ import main as gui_main

        return gui_main([])
    from ap_pkg_matfit.cli import main as cli_main

    return cli_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
