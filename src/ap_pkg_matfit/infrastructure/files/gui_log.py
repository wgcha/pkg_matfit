"""창 전용 실행(pythonw·바로가기)의 표준 출력 대체: 설정 폴더의 gui.log."""
from __future__ import annotations

import sys

from ap_pkg_matfit.infrastructure.files.user_settings import default_settings_path


def redirect_missing_stdio() -> None:
    """stdout/stderr가 없을 때만(pythonw) 설정 폴더의 gui.log로 보낸다. 실패하면 그대로 둔다."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        log = default_settings_path().parent / "gui.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        f = open(log, "a", encoding="utf-8", buffering=1)  # noqa: SIM115 - 프로세스 끝까지 연다
    except OSError:
        return
    if sys.stdout is None:
        sys.stdout = f
    if sys.stderr is None:
        sys.stderr = f
