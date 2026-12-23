"""오래 걸리는 서비스 호출을 QThread에서 실행하는 작은 도우미."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QObject, QThread, Signal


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


def start_task(fn: Callable[[], object], owner: QObject, done: Callable[[object], None],
               failed: Callable[[object], None]) -> BackgroundTask:
    """`fn`을 배경에서 돌리고 결과를 `done`·`failed`로 알린다(둘은 화면 객체의 메서드여야 화면 스레드에서 불린다). 작업은 `owner`의
    자식이다: 결과를 받을 대화상자가 먼저 닫혀도 실행 중인 스레드가 지워지지 않게 대화상자보다 오래 사는 화면을 넘긴다."""
    task = BackgroundTask(fn, owner)
    task.succeeded.connect(done)
    task.failed.connect(failed)
    task.finished.connect(task.deleteLater)
    task.start()
    return task
