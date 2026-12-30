"""작업자 프로세스: 대기 실행을 claim해 RunExecutor로 실행한다. `python -m ap_pkg_matfit.worker --project P`."""
from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import uuid
from typing import Callable, Sequence

from ap_pkg_matfit.application.events import TERMINAL, MessageCode, NewEvent, RunStatus
from ap_pkg_matfit.application.pipeline import RunExecutor
from ap_pkg_matfit.application.ports import RunHelpers, RunStore, RunUpdate, WorkerPresence
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.refs import RunId


class WorkerRuntime:
    def __init__(self, store: RunStore, executor: RunExecutor, worker_id: str | None = None,
                 sleep: Callable[[float], None] = time.sleep,
                 after_run: Callable[[str], None] | None = None, presence: WorkerPresence | None = None,
                 beat_interval_s: float = 2.0, helpers: RunHelpers | None = None,
                 run_slots: Callable[[str], tuple[str, int]] | None = None,
                 monotonic: Callable[[], float] = time.monotonic, helper_grace_s: float = 60.0) -> None:
        """`after_run(run_id)`: 실행이 종료 상태가 된 뒤 호출(사전 승인 평가·검토용 리포트, bootstrap이 조립).
        `presence`: 프로젝트 worker 등록부(세대·heartbeat). `serve`가 등록·heartbeat·해제를 맡는다.
        `helpers`·`run_slots`(단계 37): 이 worker가 실행 하나를 도는 동안 다음 대기 실행의 솔버 실행 설정에 자리가 남으면
        그 실행을 맡을 보조 프로세스를 띄운다. `run_slots(run_id)` = (솔버 실행 설정 ID, 최대 동시 작업 수)."""
        self.store = store
        self.executor = executor
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self._sleep = sleep
        self._after_run = after_run
        self.presence = presence
        self._beat_interval_s = beat_interval_s
        self.helpers = helpers
        self._run_slots = run_slots
        self._mono = monotonic
        self._helper_grace_s = helper_grace_s
        self._executing = False
        self._spawned: tuple[str, float, float] | None = None   # (대기 실행 ID, 띄운 시각, 기다릴 시간)

    def run_once(self) -> RunId | None:
        claim = self.store.claim_next(self.worker_id)
        if claim is None:
            return None
        self._executing = True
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
        finally:
            self._executing = False
        if self._after_run is not None and self.store.load(claim.run_id).status in TERMINAL:
            self._after_run(claim.run_id)
        return RunId(claim.run_id)

    # ---------------------------------------------------------- 보조 실행(단계 37)

    def dispatch_once(self) -> bool:
        """다음 대기 실행을 맡을 보조 프로세스를 띄울지 한 번 판단한다. 띄웠으면 True.

        조건: 이 worker가 실행 하나를 도는 중이고, 대기 실행이 있고, 그 실행의 솔버 실행 설정으로 도는 실행 수가 그 설정의
        최대 동시 작업 수보다 적다. 잡 수 한도는 PC 전체 공유 자리(JobSlots)가 따로 지킨다 — 여기서는 실행 수만 본다.
        띄운 보조 프로세스가 아직 그 실행을 가져가지 않았으면 기다리고(`helper_grace_s`), 끝내 가져가지 못했으면 기다리는
        시간을 두 배씩(최대 10분) 늘려 다시 띄운다."""
        if self.helpers is None or self._run_slots is None or not self._executing:
            return False
        head, active = self.store.queue_state()
        if head is None or not active:
            return False
        now = self._mono()
        if self._spawned is not None:
            run_id, at, wait = self._spawned
            if run_id == head and now - at < wait:
                return False                      # 띄운 보조 프로세스가 아직 시작 중
            if run_id != head:
                self._spawned = None              # 가져갔다(또는 다른 실행이 앞에 왔다)
        key, cap = self._run_slots(head)
        if sum(1 for r in active if self._run_slots(r)[0] == key) >= cap:
            return False
        wait = self._helper_grace_s
        if self._spawned is not None:             # 같은 실행을 못 가져간 채 기다림이 끝났다: 늦춰 다시
            wait = min(self._spawned[2] * 2.0, 600.0)
        self.helpers.spawn()
        self._spawned = (head, now, wait)
        return True

    def _helpers_busy(self) -> bool:
        try:
            return self.helpers is not None and self.helpers.busy()
        except Exception:  # noqa: BLE001
            return False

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
            if self._helpers_busy():
                idle = 0.0                        # 보조 프로세스가 도는 동안은 쉬는 시간으로 치지 않는다
            if max_idle_s is not None and idle >= max_idle_s:
                return
            self._sleep(poll_interval_s)
            idle += poll_interval_s


    def serve(self, poll_interval_s: float = 2.0, max_idle_s: float | None = None,
              generation: int | None = None, stop: Callable[[], bool] = lambda: False) -> bool:
        """장기 실행 worker: 등록부에 등록하고 heartbeat 스레드를 돌리며 `loop`를 수행한다.

        `generation`은 launcher가 예약한 세대. 그 세대가 이미 바뀌었으면 실행하지 않고 False를 돌려준다.
        `generation=None`(수동 실행)은 살아 있는 worker가 없을 때만 등록하고, 있으면 등록 없이 실행한다.
        heartbeat가 세대 변경(대체됨)을 알리면 현재 실행을 마친 뒤 종료한다.
        """
        if self.presence is None:
            self.loop(poll_interval_s, max_idle_s, stop)
            return True
        gen = self.presence.register(generation)
        if gen is None:
            if generation is not None:
                return False
            self.loop(poll_interval_s, max_idle_s, stop)
            return True
        done = threading.Event()
        superseded = threading.Event()
        presence = self.presence

        def beat() -> None:
            while not done.wait(self._beat_interval_s):
                try:
                    if not presence.beat(gen):
                        superseded.set()
                        return
                except Exception:  # noqa: BLE001 - 일시적 DB 잠금 등: 다음 주기에 재시도
                    continue

        def dispatch() -> None:
            while not done.wait(poll_interval_s):
                if stop() or superseded.is_set():
                    continue                      # 업데이트 대기·대체됨: 새 보조 프로세스를 띄우지 않는다
                try:
                    self.dispatch_once()
                except Exception:  # noqa: BLE001 - 일시적 DB 잠금·스냅샷 읽기 실패: 다음 주기에 다시
                    continue

        t = threading.Thread(target=beat, name="matfit-worker-heartbeat", daemon=True)
        t.start()
        d = None
        if self.helpers is not None:
            d = threading.Thread(target=dispatch, name="matfit-worker-dispatch", daemon=True)
            d.start()
        try:
            self.loop(poll_interval_s, max_idle_s, lambda: stop() or superseded.is_set())
        finally:
            done.set()
            t.join(timeout=5.0)
            if d is not None:
                d.join(timeout=5.0)
            if not superseded.is_set():
                try:
                    presence.release(gen)
                except Exception:  # noqa: BLE001
                    pass
        return True


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ap_pkg_matfit.worker")
    parser.add_argument("--project", required=True)
    parser.add_argument("--profile", default=None)
    parser.add_argument("--poll-interval", type=float, default=2.0)
    parser.add_argument("--max-idle", type=float, default=None)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--generation", type=int, default=None, help="실행기 시작 프로그램이 예약한 백그라운드 실행기 세대(내부용)")
    args = parser.parse_args(argv)
    from pathlib import Path

    from ap_pkg_matfit.bootstrap import AppOverrides, build_app  # 진입점만 bootstrap을 import한다

    try:
        app = build_app(Path(args.project), args.profile, AppOverrides(lock_label="worker"))
    except MatfitError as e:
        if e.code is not ErrorCode.MIGRATION_REQUIRED:
            raise
        print(f"{e.code}: {e.message}", file=sys.stderr)  # v1 폴더: .runtime을 만들지 않고 끝낸다(단계 18 D3 §1.3)
        return 5
    if args.once:
        app.worker.run_once()
        return 0
    app.worker.serve(args.poll_interval, args.max_idle, args.generation)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
