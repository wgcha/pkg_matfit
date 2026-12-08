"""오래 걸리는 서비스 호출을 QThread에서 실행하는 작은 도우미."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QThread, Signal


class BackgroundTask(QThread):
    succeeded = Signal(object)
    failed = Signal(object)          # 예외 객체

    def __init__(self, fn: Callable[[], object], parent=None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:           # 워커 스레드
        try:
            result = self._fn()
        except BaseException as e:   # noqa: BLE001 - 화면으로 전달
            self.failed.emit(e)
        else:
            self.succeeded.emit(result)
