"""폴더 선택 창 하나만 띄우는 도우미(원클릭 배치 `connect_gemini.bat`·`disconnect_gemini.bat`의 `matfit agent …
--pick-project`·`--recent-project` — 최근 프로젝트가 없거나 쓸 수 없을 때, 또는 `--pick`). CLI가 이 경우에만 지연
import한다(그 밖의 CLI 경로는 Qt를 import하지 않는다)."""
from __future__ import annotations

import sys


def pick_folder(title: str, start: str) -> str | None:
    """폴더 선택 창(맨 위). 고른 폴더 절대 경로, 취소하면 None."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QFileDialog, QWidget

    app = QApplication.instance() or QApplication(sys.argv[:1])
    owner = QWidget()
    owner.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)   # 콘솔 창 뒤에 숨지 않게
    try:
        path = QFileDialog.getExistingDirectory(owner, title, start)
    finally:
        owner.deleteLater()
        app.processEvents()
    return path or None
