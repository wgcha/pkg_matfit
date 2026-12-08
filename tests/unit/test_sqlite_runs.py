from __future__ import annotations

import sqlite3

import pytest

from ap_pkg_matfit.application.events import MessageCode, NewEvent, RunStatus
from ap_pkg_matfit.application.ports import CheckpointPointer, JobRecord, JobState, RunUpdate
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.storage.sqlite_runs import SqliteRunStore
from tests.fixtures.make_project import FakeClock


def _ev(code=MessageCode.JOB_STARTED, detail=""):
    return NewEvent("s1", None, "running", 0, None, code, detail)


@pytest.fixture
def store(tmp_path):
    clock = FakeClock()
    return SqliteRunStore(tmp_path / "runs.sqlite3", clock, lease_s=60.0), clock


def test_event_seq_contiguous_per_run(store, tmp_path):
    s, _ = store
    s.create_run("r1", "h", "f", None)
    s.create_run("r2", "h", "f", None)
    c = s.claim_next("w")
    assert c.run_id == "r1" and c.generation == 1
    for i in range(3):
        s.commit("r1", RunUpdate(c.generation, events=(_ev(), _ev())))
    seqs = [e.seq for e in s.events("r1", 0)]
    assert seqs == list(range(1, 8))
    assert [e.seq for e in s.events("r2", 0)] == [1]
    assert [e.seq for e in s.events("r1", 5)] == [6, 7]
    con = sqlite3.connect(tmp_path / "runs.sqlite3")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO events VALUES('r1', 3, 't', NULL, NULL, 's', 0, NULL, 'X', '')")
    assert s.summary("r1").last_seq == 7


def test_stale_generation_rejected_and_rolled_back(store):
    s, _ = store
    s.create_run("r1", "h", "f", None)
    c = s.claim_next("w")
    with pytest.raises(MatfitError) as e:
        s.commit("r1", RunUpdate(c.generation + 1, status=RunStatus.SUCCEEDED, events=(_ev(),)))
    assert e.value.code == ErrorCode.STALE_WORKER
    assert s.load("r1").status == RunStatus.RUNNING
    assert len(s.events("r1", 0)) == 1


def test_lease_expiry_claim_interrupts_and_bumps_generation(store):
    s, clock = store
    s.create_run("r1", "h", "f", None)
    c1 = s.claim_next("w1")
    assert s.claim_next("w2") is None
    clock.advance(61)
    c2 = s.claim_next("w2")
    assert c2 is not None and c2.run_id == "r1" and c2.generation == c1.generation + 1
    codes = [e.message_code for e in s.events("r1", 0)]
    assert codes == [MessageCode.RUN_QUEUED, MessageCode.RUN_INTERRUPTED]
    assert s.load("r1").owner == "w2"
    with pytest.raises(MatfitError) as e:
        s.commit("r1", RunUpdate(c1.generation, events=(_ev(),)))
    assert e.value.code == ErrorCode.STALE_WORKER
    with pytest.raises(MatfitError):
        s.heartbeat(c1)


def test_heartbeat_and_commit_extend_lease(store):
    s, clock = store
    s.create_run("r1", "h", "f", None)
    c = s.claim_next("w1")
    clock.advance(50)
    s.heartbeat(c)
    clock.advance(50)
    assert s.claim_next("w2") is None
    s.commit("r1", RunUpdate(c.generation, events=(_ev(),)))
    clock.advance(50)
    assert s.claim_next("w2") is None


def test_checkpoint_pointer_and_jobs(store):
    s, _ = store
    s.create_run("r1", "h", "f", None)
    c = s.claim_next("w")
    job = JobRecord("r1.s.c0001.a", "s", "c0001", "a", JobState.STARTING, 1, "fp", None, None, None, None)
    s.commit("r1", RunUpdate(c.generation, jobs=(job,), checkpoint=CheckpointPointer(1, "runs/r1/c/1.json", "a" * 64)))
    done = JobRecord("r1.s.c0001.a", "s", "c0001", "a", JobState.FINISHED, 1, "fp", None, "p.json", "b" * 64, None)
    s.commit("r1", RunUpdate(c.generation, jobs=(done,), checkpoint=CheckpointPointer(2, "runs/r1/c/2.json", "c" * 64)))
    st = s.load("r1")
    assert st.last_checkpoint == CheckpointPointer(2, "runs/r1/c/2.json", "c" * 64)
    assert st.jobs == (done,)


def test_terminal_commit_releases_owner_and_cancel(store):
    s, _ = store
    s.create_run("r1", "h", "f", None)
    assert s.request_cancel("r1") == RunStatus.CANCELLED
    assert s.events("r1", 0)[-1].message_code == MessageCode.RUN_CANCELLED
    s.create_run("r2", "h", "f", None)
    c = s.claim_next("w")
    assert s.request_cancel("r2") == RunStatus.RUNNING and s.load("r2").cancel_requested
    s.commit("r2", RunUpdate(c.generation, status=RunStatus.CANCELLED))
    assert s.load("r2").owner is None
    with pytest.raises(MatfitError) as e:
        s.load("ghost")
    assert e.value.code == ErrorCode.NOT_FOUND


def test_requeue_bumps_generation(store):
    s, _ = store
    s.create_run("r1", "h", "f", None)
    c = s.claim_next("w")
    s.commit("r1", RunUpdate(c.generation, status=RunStatus.INTERRUPTED))
    s.requeue("r1")
    c2 = s.claim_next("w")
    assert c2.generation == c.generation + 2 and s.load("r1").status == RunStatus.RUNNING


def test_concurrent_commits_keep_seq_unique_and_contiguous(store):
    import threading

    s, _ = store
    s.create_run("r1", "h", "f", None)
    c = s.claim_next("w")
    errors: list[BaseException] = []

    def writer() -> None:
        try:
            for _ in range(25):
                s.commit("r1", RunUpdate(c.generation, events=(_ev(), _ev())))
        except BaseException as e:  # pragma: no cover - 실패 시 보고
            errors.append(e)
        finally:
            s.close()

    threads = [threading.Thread(target=writer) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    seqs = [e.seq for e in s.events("r1", 0, limit=10_000)]
    assert seqs == list(range(1, 1 + 1 + 4 * 25 * 2))