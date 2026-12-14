"""앱 아이콘과 Windows 작업 표시줄 식별자(AppUserModelID).

python.exe/pythonw.exe로 실행해도 작업 표시줄에 파이썬 아이콘 대신 앱 아이콘이 보이도록,
QApplication을 만들기 전에 `set_windows_app_id()`를 부르고 `app_icon()`을 창 아이콘으로 쓴다.
"""
from __future__ import annotations

import sys
from importlib import resources
from pathlib import Path

APP_USER_MODEL_ID = "AP.PKG.MatFit.GUI"


def icon_path(name: str = "matfit.ico") -> Path:
    """패키지 리소스의 아이콘 파일 경로(설치·개발 트리·PyInstaller 모두)."""
    return Path(str(resources.files("ap_pkg_matfit") / "resources" / "icons" / name))


def set_windows_app_id(app_id: str = APP_USER_MODEL_ID) -> bool:
    """Windows에서만 프로세스 AppUserModelID를 지정한다. 성공하면 True, 그 밖의 OS·실패는 False."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        return ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id) == 0
    except Exception:  # noqa: BLE001 - 아이콘은 보조 기능: 실패해도 실행은 계속
        return False


def app_icon():
    """다중 크기 QIcon. .ico가 없으면 빈 QIcon."""
    from PySide6.QtGui import QIcon

    p = icon_path()
    return QIcon(str(p)) if p.is_file() else QIcon()
