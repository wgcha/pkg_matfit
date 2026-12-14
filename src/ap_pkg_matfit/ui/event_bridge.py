"""RunService.events 폴링 → Qt 시그널. 폴링은 별도 QThread의 QTimer에서, 시그널은 main thread로 전달한다."""
from __future__ import annotations

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot

from ap_pkg_matfit.application.run_service import RunService


class _Poller(QObject):
    """워커 스레드에 살면서 주기마다 events/status를 조회한다."""

    event_received = Signal(object)
    summary_changed = Signal(object)
    poll_failed = Signal(str)

    def __init__(self, run_service: RunService, interval_ms: int) -> None:
        super().__init__()
        self._svc = run_service
        self._interval = interval_ms
        self._timer: QTimer | None = None
        self._run_id: str | None = None
        self._last_seq = 0
        self._last_summary: object | None = None

    @Slot()
    def setup(self) -> None:          # 워커 스레드에서 실행(타이머 소속 스레드를 맞춘다)
        self._timer = QTimer(self)
        self._timer.setInterval(self._interval)
        self._timer.timeout.connect(self.poll)

    @Slot(str, int)
    def start_watch(self, run_id: str, after_seq: int) -> None:
        self._run_id, self._last_seq, self._last_summary = run_id, after_seq, None
        if self._timer is not None:
            self._timer.start()
        self.poll()

    @Slot()
    def poll(self) -> None:
        run_id = self._run_id
        if run_id is None:
            return
        try:
            for ev in list(self._svc.events(run_id, self._last_seq)):  # type: ignore[arg-type]
                self._last_seq = max(self._last_seq, ev.seq)
                self.event_received.emit(ev)
            summary = self._svc.status(run_id)  # type: ignore[arg-type]
            if summary != self._last_summary:
                self._last_summary = summary
                self.summary_changed.emit(summary)
        except Exception as e:  # noqa: BLE001 - 다음 주기에 다시 조회한다
            self.poll_failed.emit(f"{type(e).__name__}: {e}")

    @Slot()
    def shutdown(self) -> None:
        self._run_id = None
        if self._timer is not None:
            self._timer.stop()
            self._timer.deleteLater()
            self._timer = None


class EventBridge(QObject):
    event_received = Signal(object)     # RunEvent
    summary_changed = Signal(object)    # RunSummary
    poll_failed = Signal(str)

    _watch_requested = Signal(str, int)
    _shutdown_requested = Signal()

    def __init__(self, run_service: RunService, interval_ms: int = 500, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._run_id: str | None = None
        self._last_seq = 0
        self._stopped = False
        self._thread = QThread(self)
        self._poller = _Poller(run_service, interval_ms)
        self._poller.moveToThread(self._thread)
        self._thread.started.connect(self._poller.setup)
        # 스레드가 끝나기 직전(그 스레드 안에서) 타이머를 멈추고 poller를 지운다: stop()의 큐 호출 shutdown이 quit보다
        # 늦게 처리되면 끝난 스레드에 살아 있는 타이머가 남아, 나중에 다른 스레드에서 지울 때 Qt가 경고한다.
        self._thread.finished.connect(self._poller.shutdown)
        self._thread.finished.connect(self._poller.deleteLater)
        self._poller.event_received.connect(self._on_event)
        self._poller.summary_changed.connect(self._on_summary)
        self._poller.poll_failed.connect(self._on_failed)
        self._watch_requested.connect(self._poller.start_watch)
        self._shutdown_requested.connect(self._poller.shutdown)
        self._thread.start()

    @property
    def run_id(self) -> str | None:
        return self._run_id

    @property
    def last_seq(self) -> int:
        """main thread에 전달한 마지막 이벤트 seq(재접속 때 `watch(run_id, last_seq)`)."""
        return self._last_seq

    @property
    def is_running(self) -> bool:
        return self._thread.isRunning()

    @property
    def poll_thread(self) -> QThread:
        return self._thread

    def watch(self, run_id: str, after_seq: int = 0) -> None:
        if self._stopped:
            return
        self._run_id, self._last_seq = run_id, after_seq
        self._watch_requested.emit(run_id, after_seq)

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._shutdown_requested.emit()
        self._thread.quit()
        self._thread.wait(5000)

    @Slot(object)
    def _on_event(self, ev: object) -> None:
        if getattr(ev, "run_id", None) != self._run_id:      # 이전 감시 대상의 늦은 이벤트
            return
        self._last_seq = max(self._last_seq, ev.seq)  # type: ignore[attr-defined]
        self.event_received.emit(ev)

    @Slot(object)
    def _on_summary(self, summary: object) -> None:
        if getattr(summary, "run_id", None) == self._run_id:
            self.summary_changed.emit(summary)

    @Slot(str)
    def _on_failed(self, msg: str) -> None:
        self.poll_failed.emit(msg)
