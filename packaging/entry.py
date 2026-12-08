"""단일 exe 진입 스크립트: 인자가 없으면 GUI, 있으면 CLI(`worker`도 같은 exe 하위명령)."""
from __future__ import annotations

import os
import sys


def _prepare_frozen_environment() -> None:
    """실행 중 쓰기는 프로젝트 폴더와 %LOCALAPPDATA%\ap_pkg_matfit만 쓴다(onefile 임시 압축 해제 폴더 금지)."""
    if not getattr(sys, "frozen", False):
        return
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    cache = os.path.join(base, "ap_pkg_matfit")
    os.makedirs(cache, exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", os.path.join(cache, "matplotlib"))


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    _prepare_frozen_environment()
    if not args:
        from ap_pkg_matfit.ui.__main__ import main as gui_main

        return gui_main([])
    from ap_pkg_matfit.cli import main as cli_main

    return cli_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
