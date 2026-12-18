"""프로젝트 잠금(단계 20 A2 §9.6.1·§9.6.2): `OsProjectLock` 재진입(바깥 한 번만 OS 잠금)·타임아웃 CONFLICT(실제 시간
0.2 s)·holder 파일·스레드 경합·`NullProjectLock`, `ProjectService.save(expected_hash)`·`_mutate`·`guard`·`hold_lock`
CONFLICT detail(`project_root` 포함)·`last_saved_hash`, `set_case_loads`·`auto_end_time`."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import pytest

from ap_pkg_matfit.application.ports import PROJECT_LOCK_REL, NullProjectLock
from ap_pkg_matfit.application.project_service import LOCK_TIMEOUT_S
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.tests import DT2MS_KEY
from ap_pkg_matfit.infrastructure.files import project_lock as PL
from ap_pkg_matfit.infrastructure.files.project_lock import OsProjectLock
from tests.fixtures.make_project import make_project


class _OsHolder:
    """같은 잠금 파일을 다른 fd로 OS 잠금 — 다른 프로세스가 잡은 것처럼(flock·msvcrt 모두 fd/핸들 단위)."""

    def __init__(self, lock: OsProjectLock, label: str = "gui") -> None:
        lock.file.parent.mkdir(parents=True, exist_ok=True)
        self.fd = os.open(lock.file, os.O_RDWR | os.O_CREAT, 0o644)
        assert PL._try_lock(self.fd)
        lock.holder_file.write_text(json.dumps({"pid": 4242, "label": label, "since_utc": "2026-12-08T09:00:00Z"}),
                                    encoding="utf-8")

    def release(self) -> None:
        PL._unlock(self.fd)
        os.close(self.fd)


def _os_free(lock: OsProjectLock) -> bool:
    fd = os.open(lock.file, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        ok = PL._try_lock(fd)
        if ok:
            PL._unlock(fd)
        return ok
    finally:
        os.close(fd)


def _detail(e: MatfitError) -> dict:
    return dict(e.detail)


# ---------------------------------------------------------------- OsProjectLock

def test_reentrant_hold_takes_os_lock_once_and_writes_holder(tmp_path):
    lock = OsProjectLock(tmp_path, "mcp")
    assert lock.path == PROJECT_LOCK_REL and not lock.held
    with lock.hold(1.0):
        assert lock.held and not _os_free(lock)
        with lock.hold(1.0):                       # 재진입(같은 스레드): 기다리지 않음
            with OsProjectLock(tmp_path, "other").hold(0.1):    # 같은 프로세스의 다른 인스턴스도 같은 상태 공유
                assert lock.held
        assert lock.held and not _os_free(lock)    # 안쪽이 끝나도 바깥이 잡고 있다
        holder = json.loads(lock.holder_file.read_text(encoding="utf-8"))
        assert holder["label"] == "mcp" and holder["pid"] == os.getpid() and holder["since_utc"].endswith("Z")
        assert lock.holder().startswith(f"mcp {os.getpid()} ")
    assert not lock.held and _os_free(lock)
    assert lock.file.is_file() and lock.file == tmp_path / ".runtime" / "project.lock"   # 잠금 파일은 지우지 않는다


def test_timeout_is_retryable_conflict_with_holder(tmp_path):
    lock = OsProjectLock(tmp_path, "cli")
    other = _OsHolder(lock, "gui")
    try:
        t0 = time.monotonic()
        with pytest.raises(MatfitError) as e:
            with lock.hold(0.2):
                pass
        waited = time.monotonic() - t0
    finally:
        other.release()
    assert 0.2 <= waited < 3.0
    err = e.value
    d = _detail(err)
    assert err.code == ErrorCode.CONFLICT and err.retryable
    assert d["reason"] == "lock_timeout" and d["lock_path"] == PROJECT_LOCK_REL and d["holder"].startswith("gui 4242")
    assert float(d["waited_s"]) >= 0.2 and "gui" in err.message
    with lock.hold(0.2):                              # 풀린 뒤에는 잡힌다
        assert lock.held


def test_other_thread_waits_then_times_out(tmp_path):
    lock = OsProjectLock(tmp_path, "gui")
    entered, leave = threading.Event(), threading.Event()

    def worker() -> None:
        with lock.hold(1.0):
            entered.set()
            leave.wait(5.0)

    t = threading.Thread(target=worker)
    t.start()
    assert entered.wait(5.0)
    try:
        with pytest.raises(MatfitError) as e:
            with lock.hold(0.2):
                pass
        assert e.value.code == ErrorCode.CONFLICT and _detail(e.value)["reason"] == "lock_timeout"
    finally:
        leave.set()
        t.join(5.0)
    with lock.hold(1.0):
        assert lock.held


def test_budget_lock_rel_and_bad_rel(tmp_path):
    lock = OsProjectLock(tmp_path, "mcp", "agent/budget.lock")
    with lock.hold(0.5):
        assert (tmp_path / "agent" / "budget.lock").is_file()
    for rel in ("", "../x.lock", "/abs.lock", "a\\b.lock", "C:x.lock"):
        with pytest.raises(MatfitError) as e:
            OsProjectLock(tmp_path, "mcp", rel)
        assert e.value.code == ErrorCode.INVALID_INPUT


def test_null_project_lock():
    lock = NullProjectLock()
    assert lock.path == PROJECT_LOCK_REL
    with lock.hold(0.0):
        with lock.hold(0.0):
            pass


# ---------------------------------------------------------------- ProjectService

@pytest.fixture
def proj(tmp_path):
    fx = make_project(tmp_path)
    return fx, fx.app()


def test_save_with_expected_hash(proj):
    fx, app = proj
    ps = app.project_service
    h0 = ps.manifest_hash()
    m = ps.load()
    ps.save(m, expected_hash=h0)                       # 같음 → 씀
    assert ps.last_saved_hash == ps.manifest_hash() == h0
    m2 = ps.set_case_loads(["bend_a_front"], velocity=150.0)
    h1 = ps.manifest_hash()
    assert h1 != h0 and ps.last_saved_hash == h1
    with pytest.raises(MatfitError) as e:
        ps.save(m, expected_hash=h0)                   # 옛 해시 → CONFLICT, 쓰지 않음
    d = _detail(e.value)
    assert e.value.code == ErrorCode.CONFLICT and not e.value.retryable
    assert d == {"reason": "hash_mismatch", "expected_hash": h0, "current_hash": h1, "path": "project.json",
                 "project_root": str(fx.root.resolve())}
    assert ps.manifest_hash() == h1 and ps.load() == m2
    with pytest.raises(MatfitError) as e:
        ps._mutate(lambda mm: mm, expected_hash=h0)
    assert _detail(e.value)["reason"] == "hash_mismatch"
    ps._mutate(lambda mm: mm, expected_hash=h1)


def test_save_expected_hash_when_file_missing(tmp_path):
    fx = make_project(tmp_path)
    app = fx.app()
    ps = app.project_service
    m = ps.load()
    (fx.root / "project.json").unlink()
    with pytest.raises(MatfitError) as e:
        ps.save(m, expected_hash="0" * 64)
    assert _detail(e.value)["current_hash"] == ""
    ps.save(m, expected_hash="")                       # 파일이 없으면 지금 해시 ""
    assert (fx.root / "project.json").is_file()


def test_guard_holds_lock_for_block_and_reenters(proj):
    fx, app = proj
    ps = app.project_service
    h = ps.manifest_hash()
    with ps.guard(h):
        assert app.project_lock.held
        ps.set_case_loads(["bend_a_rear"], velocity=120.0)       # 블록 안의 저장은 재진입
        assert app.project_lock.held
    assert not app.project_lock.held
    with pytest.raises(MatfitError) as e:
        with ps.guard(h):
            pass
    assert _detail(e.value)["reason"] == "hash_mismatch"


def test_hold_lock_timeout_conflict_has_project_root(proj, monkeypatch):
    fx, app = proj
    monkeypatch.setattr("ap_pkg_matfit.application.project_service.LOCK_TIMEOUT_S", 0.2)
    other = _OsHolder(app.project_lock, "mcp")
    try:
        with pytest.raises(MatfitError) as e:
            app.project_service.save(app.project_service.load())
    finally:
        other.release()
    d = _detail(e.value)
    assert e.value.code == ErrorCode.CONFLICT and e.value.retryable
    assert d["reason"] == "lock_timeout" and d["holder"].startswith("mcp") and d["project_root"] == \
        str(fx.root.resolve())
    assert LOCK_TIMEOUT_S == 5.0


def test_set_case_loads_rules(proj):
    fx, app = proj
    ps = app.project_service
    before = ps.manifest_hash()
    for kw in ({"velocity": 0.0}, {"velocity": float("nan")}, {"mass": -1.0}, {"dt2ms": float("inf")},
               {"dt2ms": 1e-7, "clear_dt2ms": True}):
        with pytest.raises(MatfitError) as e:
            ps.set_case_loads(["impact_a_30"], **kw)
        assert e.value.code == ErrorCode.INVALID_INPUT, kw
    with pytest.raises(MatfitError) as e:
        ps.set_case_loads(["impact_a_30", "nope"], velocity=900.0)     # 하나라도 없으면 아무것도 안 씀
    assert e.value.code == ErrorCode.NOT_FOUND
    assert ps.manifest_hash() == before
    m = ps.set_case_loads(["impact_a_30", "impact_a_44"], velocity=900.0, mass=2e-5, dt2ms=-1e-7)
    for cid in ("impact_a_30", "impact_a_44"):
        load = dict(m.case(cid).load)
        assert load["velocity"] == 900.0 and load["mass"] == 2e-5 and load[DT2MS_KEY] == -1e-7
    m = ps.set_case_loads(["impact_a_30"], clear_dt2ms=True)
    assert DT2MS_KEY not in dict(m.case("impact_a_30").load)
    auto = ps.auto_end_time("impact_a_30")
    assert auto is not None and dict(m.case("impact_a_30").load)["end_time"] == pytest.approx(auto)
    assert ps.auto_end_time("nope") is None
