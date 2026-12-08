from __future__ import annotations

import pytest

from ap_pkg_matfit.application.events import MessageCode, RunStatus
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.solvers.mock import InjectedCrash, MockOptions
from tests.fixtures.make_project import submissions, submit_and_run

FILES = ("results/stage1/stage_result.json", "results/stage1/locked_material.json",
         "results/stage2/stage_result.json", "results/frozen_result.json", "results/stage1/evaluations.json")


def _same_results(root, a, b):
    for rel in FILES:
        assert (root / "runs" / a / rel).read_bytes() == (root / "runs" / b / rel).read_bytes(), rel


def _no_duplicates(root, run_id):
    subs = submissions(root, run_id)
    assert subs and len(subs) == len(set(subs)), [s for s in subs if subs.count(s) > 1]


def test_crash_resume_reuses_finished_jobs(project):
    ref = submit_and_run(project.app(), project.recipe_path)
    app = project.app(MockOptions(crash_after_jobs=5))
    run_id = app.run_service.submit(RunRequest("recipe", project.recipe_path))
    with pytest.raises(InjectedCrash):
        app.worker.run_once()
    st = app.run_service.status(run_id)
    assert st.status == RunStatus.INTERRUPTED and st.error_code == ErrorCode.INTERNAL
    before = submissions(project.root, run_id)
    assert len(before) == 6
    app.run_service.resume(run_id)
    assert app.run_service.status(run_id).status == RunStatus.QUEUED
    assert app.worker.run_once() == run_id
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    _no_duplicates(project.root, run_id)
    assert submissions(project.root, run_id)[:6] == before
    codes = [e.message_code for e in app.run_service.events(run_id, 0)]
    assert MessageCode.RUN_INTERRUPTED in codes and MessageCode.JOB_REUSED in codes
    _same_results(project.root, ref, run_id)
    with pytest.raises(MatfitError) as e:  # 완료 실행은 재개 불가
        app.run_service.resume(run_id)
    assert e.value.code == ErrorCode.INVALID_STATE


def test_lease_expiry_resume_same_result(project):
    ref = submit_and_run(project.app(), project.recipe_path)
    app = project.app(MockOptions(crash_after_jobs=9))
    run_id = app.run_service.submit(RunRequest("recipe", project.recipe_path))
    claim = app.worker.store.claim_next("dead-worker")
    with pytest.raises(InjectedCrash):  # 작업자가 기록 없이 죽은 경우
        app.worker.executor.execute(claim)
    assert app.run_service.status(run_id).status == RunStatus.RUNNING
    assert app.worker.run_once() is None  # lease 유효 동안은 가져가지 않는다
    project.clock.advance(3600)
    assert app.worker.run_once() == run_id
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    _no_duplicates(project.root, run_id)
    events = list(app.run_service.events(run_id, 0))
    assert any(e.message_code == MessageCode.RUN_INTERRUPTED and "lease" in e.detail for e in events)
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    _same_results(project.root, ref, run_id)
