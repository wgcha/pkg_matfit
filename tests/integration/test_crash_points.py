"""여러 지점 장애 주입 → resume: 중복 제출 없음·tell 1회·결과 바이트 동일 (ARCHITECTURE §7 멱등성)."""
from __future__ import annotations

import json

import pytest

from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.solvers.mock import MockExecutor
from ap_pkg_matfit.infrastructure.storage.sqlite_runs import SqliteRunStore
from ap_pkg_matfit.plugins.optimizers.lhs_search import LhsSearch
from tests.fixtures.make_project import submissions, submit_and_run

FILES = ("results/stage1/stage_result.json", "results/stage1/locked_material.json",
         "results/stage1/evaluations.json", "results/stage2/stage_result.json",
         "results/validation/rank_summary.json", "results/frozen_result.json")


class Boom(RuntimeError):
    pass


def _crash_then_resume(project, monkeypatch, patch):
    ref = submit_and_run(project.app(), project.recipe_path)
    app = project.app()
    run_id = app.run_service.submit(RunRequest("recipe", project.recipe_path))
    undo = patch(monkeypatch)
    with pytest.raises(Boom):
        app.worker.run_once()
    undo()
    assert app.run_service.status(run_id).status == RunStatus.INTERRUPTED
    app.run_service.resume(run_id)
    assert app.worker.run_once() == run_id
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    subs = submissions(project.root, run_id)
    assert len(subs) == len(set(subs)), [s for s in subs if subs.count(s) > 1]
    run, base = project.root / "runs" / run_id, project.root / "runs" / ref
    for rel in FILES:
        assert (run / rel).read_bytes() == (base / rel).read_bytes(), rel
    events = list(app.run_service.events(run_id, 0))
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    return run_id, run


def _nth(n, original, after=True):
    count = {"n": 0}

    def wrapper(self, *a, **k):
        if not after:
            count["n"] += 1
            if count["n"] == n:
                raise Boom(f"call {n}")
        out = original(self, *a, **k)
        if after:
            count["n"] += 1
            if count["n"] == n:
                raise Boom(f"call {n}")
        return out
    return wrapper


def test_crash_right_after_submit_does_not_resubmit(project, monkeypatch):
    """제출 직후(RUNNING 기록 전) 장애: 시도 폴더의 완료 결과를 채택하고 다시 제출하지 않는다."""
    def patch(mp):
        mp.setattr(MockExecutor, "submit", _nth(3, MockExecutor.submit))
        return mp.undo
    run_id, run = _crash_then_resume(project, monkeypatch, patch)
    # 시도 폴더는 재사용되지 않고(새 시도 없음) 첫 시도 결과가 그대로 쓰인다
    assert not list((run / "jobs").glob("*/attempt-0002"))


def test_crash_after_tell_reapplies_same_batch_once(project, monkeypatch):
    orig = LhsSearch.tell

    def patch(mp):
        mp.setattr(LhsSearch, "tell", _nth(2, orig))
        return mp.undo

    run_id, run = _crash_then_resume(project, monkeypatch, patch)
    # 마지막 Stage 1 체크포인트의 told 목록에 중복 없음
    cps = sorted((run / "checkpoints").glob("*.json"))
    for p in cps:
        state = json.loads(p.read_bytes())["optimizer_state"]
        if state:
            t = json.loads(state["payload_json"])["told"]
            assert len(t) == len(set(t)), p.name


# 첫 proposed, 첫 told, Stage 1 stage_done(Lock 기록 뒤). 몇 번째 체크포인트인지는 한 번에 받는 후보 수에 따라 달라서
# (단계 36 빈 칸 채우기) 단계(phase)로 고른다.
@pytest.mark.parametrize("which", ["proposed", "told", "stage_done"])
def test_crash_after_checkpoint_file_before_db_commit(project, monkeypatch, which):
    orig = SqliteRunStore.commit
    hit = {"done": False}

    def commit(self, run_id, update):
        cp = update.checkpoint
        if cp is not None and not hit["done"]:
            if json.loads((project.root / cp.path).read_bytes()).get("phase") == which:
                hit["done"] = True
                raise Boom("checkpoint file written, DB commit lost")
        return orig(self, run_id, update)

    def patch(mp):
        mp.setattr(SqliteRunStore, "commit", commit)
        return mp.undo

    _crash_then_resume(project, monkeypatch, patch)


def test_stale_worker_cannot_write_after_lease_takeover(project):
    app = project.app()
    run_id = app.run_service.submit(RunRequest("recipe", project.recipe_path))
    store = app.worker.store
    old = store.claim_next("old")
    project.clock.advance(3600)
    new = store.claim_next("new")
    assert new.generation == old.generation + 1
    with pytest.raises(MatfitError) as e:
        app.worker.executor.execute(old)
    assert e.value.code == ErrorCode.STALE_WORKER
    assert submissions(project.root, run_id) == []


def test_heartbeat_after_wait_sleeps(project, monkeypatch):
    """대기(sleep) 뒤마다 heartbeat로 lease를 연장한다(커밋 없는 긴 폴링 대비)."""
    from ap_pkg_matfit.infrastructure.solvers.mock import MockOptions

    beats: list[int] = []
    orig = SqliteRunStore.heartbeat
    monkeypatch.setattr(SqliteRunStore, "heartbeat", lambda self, c: (beats.append(c.generation), orig(self, c)))
    app = project.app(MockOptions(license_busy_polls=2))
    submit_and_run(app, project.recipe_path)
    assert len(beats) == len(project.sleeper.calls) >= 2