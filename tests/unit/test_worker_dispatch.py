"""단계 37: 보조 실행 프로세스 띄우기 판단(WorkerRuntime.dispatch_once) — 같은 솔버 실행 설정의 실행 수 < 최대 동시
작업 수일 때만, 띄운 보조 프로세스가 가져갈 때까지 다시 띄우지 않고, 못 가져가면 늦춰 다시."""
from __future__ import annotations

from ap_pkg_matfit.worker import WorkerRuntime


class Store:
    def __init__(self) -> None:
        self.head: str | None = None
        self.active: tuple[str, ...] = ()

    def queue_state(self):
        return self.head, self.active


class Helpers:
    def __init__(self) -> None:
        self.spawned = 0
        self.alive = False

    def spawn(self) -> None:
        self.spawned += 1

    def busy(self) -> bool:
        return self.alive


class Mono:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


PROFILES = {"opt": ("dyna", 2), "verify": ("dyna", 2), "next": ("dyna", 2), "solo": ("dyna1", 1),
            "hpc": ("remote", 1)}


def _rt(store, helpers, mono=None) -> WorkerRuntime:
    rt = WorkerRuntime(store, executor=None, helpers=helpers, run_slots=lambda r: PROFILES[r],  # type: ignore[arg-type]
                       monotonic=mono or Mono(), helper_grace_s=60.0)
    rt._executing = True                                     # 이 worker가 실행 하나를 도는 중
    return rt


def test_spawns_when_same_profile_has_room_and_waits_for_claim():
    store, h, mono = Store(), Helpers(), Mono()
    rt = _rt(store, h, mono)
    store.head, store.active = "opt", ("verify",)            # 가상검증이 도는 중, 최적화 대기
    assert rt.dispatch_once() and h.spawned == 1
    mono.t = 30
    assert not rt.dispatch_once() and h.spawned == 1         # 보조 프로세스가 아직 시작 중
    store.head, store.active = "next", ("verify", "opt")     # 가져갔다: 이제 dyna 실행 2개 = 한도
    assert not rt.dispatch_once() and h.spawned == 1
    store.active = ("opt",)                                  # 가상검증이 끝났다(이 worker는 다음을 도는 중으로 둔다)
    assert rt.dispatch_once() and h.spawned == 2


def test_retries_later_when_helper_never_claims():
    store, h, mono = Store(), Helpers(), Mono()
    rt = _rt(store, h, mono)
    store.head, store.active = "opt", ("verify",)
    assert rt.dispatch_once()
    mono.t = 61
    assert rt.dispatch_once() and h.spawned == 2             # 기다림이 끝났다: 다시
    mono.t = 61 + 100
    assert not rt.dispatch_once()                            # 두 번째는 120초 기다린다
    mono.t = 61 + 121
    assert rt.dispatch_once() and h.spawned == 3


def test_no_spawn_cases():
    store, h = Store(), Helpers()
    rt = _rt(store, h)
    store.head, store.active = None, ("verify",)
    assert not rt.dispatch_once()                            # 대기 실행 없음
    store.head, store.active = "opt", ()
    assert not rt.dispatch_once()                            # 도는 실행 없음: 이 worker의 반복이 직접 가져간다
    store.head, store.active = "solo", ("verify",)
    assert rt.dispatch_once()                                # 다른 설정(dyna1)은 비어 있다
    rt2 = _rt(Store(), Helpers())
    rt2.store.head, rt2.store.active = "opt", ("verify", "next")
    assert not rt2.dispatch_once()                           # dyna 실행이 이미 2개
    rt2._executing = False
    rt2.store.active = ("verify",)
    assert not rt2.dispatch_once()                           # 이 worker가 쉬는 중: 직접 가져간다
    plain = WorkerRuntime(Store(), executor=None)            # type: ignore[arg-type]
    plain._executing = True
    assert not plain.dispatch_once()                         # 보조 실행 미연결


def test_one_slot_profile_never_spawns_for_same_profile():
    store, h = Store(), Helpers()
    rt = _rt(store, h)
    store.head, store.active = "hpc", ("hpc_running",)
    rt._run_slots = lambda r: ("remote", 1)
    assert not rt.dispatch_once() and h.spawned == 0


def test_loop_does_not_idle_out_while_helpers_run():
    class Empty(Store):
        def claim_next(self, worker_id):
            return None

    h = Helpers()
    h.alive = True
    sleeps: list[float] = []

    def sleep(s: float) -> None:
        sleeps.append(s)
        if len(sleeps) == 5:
            h.alive = False                                   # 보조 프로세스가 끝났다

    rt = WorkerRuntime(Empty(), executor=None, sleep=sleep, helpers=h)  # type: ignore[arg-type]
    rt.loop(poll_interval_s=1.0, max_idle_s=2.0)
    assert len(sleeps) == 6                                   # 돌던 동안 5번(쉬는 시간 0으로) + 끝난 뒤 남은 1초
