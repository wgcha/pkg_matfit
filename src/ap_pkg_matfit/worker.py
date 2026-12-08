"""작업자 프로세스: 대기 실행을 claim해 RunExecutor로 실행한다. `python -m ap_pkg_matfit.worker --project P`."""
from __future__ import annotations

import argparse
import os
import socket
import time
import uuid
from typing import Callable, Sequence

from ap_pkg_matfit.application.events import TERMINAL, MessageCode, NewEvent, RunStatus
from ap_pkg_matfit.application.pipeline import RunExecutor
from ap_pkg_matfit.application.ports import RunStore, RunUpdate
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.refs import RunId


class WorkerRuntime:
    def __init__(self, store: RunStore, executor: RunExecutor, worker_id: str | None = None,
                 sleep: Callable[[float], None] = time.sleep,
                 after_run: Callable[[str], None] | None = None) -> None:
        """`after_run(run_id)`: 실행이 종료 상태가 된 뒤 호출(사전 승인 평가·검토용 리포트, bootstrap이 조립)."""
        self.store = store
        self.executor = executor
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self._sleep = sleep
        self._after_run = after_run

    def run_once(self) -> RunId | None:
        claim = self.store.claim_next(self.worker_id)
        if claim is None:
            return None
        try:
            self.executor.execute(claim)
        except BaseException as e:
            try:
                self.store.commit(claim.run_id, RunUpdate(
                    claim.generation, status=RunStatus.INTERRUPTED, error_code=str(ErrorCode.INTERNAL),
                    events=(NewEvent(None, None, RunStatus.INTERRUPTED.value, 0, None,
                                     MessageCode.RUN_INTERRUPTED, f"{type(e).__name__}: {e}"),)))
            except MatfitError:
                pass  # 이미 다른 작업자가 가져간 실행(STALE_WORKER)
            raise
        if self._after_run is not None and self.store.load(claim.run_id).status in TERMINAL:
            self._after_run(claim.run_id)
        return RunId(claim.run_id)

    def loop(self, poll_interval_s: float = 2.0, max_idle_s: float | None = None,
             stop: Callable[[], bool] = lambda: False) -> None:
        idle = 0.0
        while not stop():
            try:
                ran = self.run_once()
            except Exception:
                ran = None  # 실행은 interrupted로 기록됨; 다음 실행으로 넘어간다
                idle = 0.0
                continue
            if ran is not None:
                idle = 0.0
                continue
            if max_idle_s is not None and idle >= max_idle_s:
                return
            self._sleep(poll_interval_s)
            idle += poll_interval_s


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ap_pkg_matfit.worker")
    parser.add_argument("--project", required=True)
    parser.add_argument("--profile", default=None)
    parser.add_argument("--poll-interval", type=float, default=2.0)
    parser.add_argument("--max-idle", type=float, default=None)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)
    from pathlib import Path

    from ap_pkg_matfit.bootstrap import build_app  # 진입점만 bootstrap을 import한다

    app = build_app(Path(args.project), args.profile)
    if args.once:
        app.worker.run_once()
        return 0
    app.worker.loop(args.poll_interval, args.max_idle)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
