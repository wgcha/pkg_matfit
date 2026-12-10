"""P4: lock_confirmation manual — awaiting_lock에서 멈춤, confirm_lock 뒤 재큐, auto 실행과 결과 동일."""
from __future__ import annotations

import json

import pytest

from ap_pkg_matfit.application.events import MessageCode, RunStatus, TERMINAL
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.cli import main as cli_main
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from tests.fixtures.make_project import make_project, submit_and_run

BUDGETS = (4, 3)
FILES = ("results/stage1/stage_result.json", "results/stage1/locked_material.json",
         "results/stage1/evaluations.json", "results/stage2/stage_result.json",
         "results/validation/rank_summary.json", "results/frozen_result.json")


@pytest.fixture
def manual(tmp_path):
    return make_project(tmp_path / "m", n_cases=1, budgets=BUDGETS, lock_confirmation="manual")


def _await(fx):
    app = fx.app()
    run_id = app.run_service.submit(RunRequest("recipe", fx.recipe_path))
    assert app.worker.run_once() == run_id
    return app, run_id


def test_manual_lock_waits_then_confirm_matches_auto(manual, tmp_path):
    app, run_id = _await(manual)
    st = app.run_service.status(run_id)
    assert st.status == RunStatus.AWAITING_LOCK and RunStatus.AWAITING_LOCK not in TERMINAL
    run = manual.root / "runs" / run_id
    assert (run / "results/stage1/locked_material.json").is_file()
    assert not (run / "results/stage2").exists() and not (run / "results/frozen_result.json").exists()
    state = app.worker.store.load(run_id)
    assert state.owner is None
    # 워커가 더 집지 않는다
    assert app.worker.run_once() is None
    manual.clock.advance(3600)
    assert app.worker.run_once() is None
    lock = json.loads((run / "results/stage1/locked_material.json").read_bytes())
    ev = [e for e in app.run_service.events(run_id, 0) if e.message_code == MessageCode.LOCK_AWAITING]
    assert [(e.stage_id, e.detail) for e in ev] == [("static_fit", lock["lock_id"])]
    # 재개는 거부(확정으로만 진행)
    with pytest.raises(MatfitError) as e:
        app.run_service.resume(run_id)
    assert e.value.code == ErrorCode.INVALID_STATE
    # 잘못된 stage
    with pytest.raises(MatfitError) as e:
        app.run_service.confirm_lock(run_id, "impact_fit", "kim")
    assert e.value.code == ErrorCode.INVALID_INPUT
    assert app.run_service.status(run_id).status == RunStatus.AWAITING_LOCK

    summ = app.run_service.confirm_lock(run_id, "static_fit", "kim", "ok")
    assert summ.status == RunStatus.QUEUED
    conf = json.loads((run / "locks/static_fit.confirmed.json").read_bytes())
    assert conf["lock_id"] == lock["lock_id"] and conf["reviewer"] == "kim" and conf["note"] == "ok"
    codes = [e.message_code for e in app.run_service.events(run_id, 0)]
    assert MessageCode.LOCK_CONFIRMED in codes
    assert app.worker.run_once() == run_id
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    # 확정 뒤 상태 오류
    with pytest.raises(MatfitError) as e:
        app.run_service.confirm_lock(run_id, "static_fit", "kim")
    assert e.value.code == ErrorCode.INVALID_STATE

    auto = make_project(tmp_path / "a", n_cases=1, budgets=BUDGETS)
    ref = submit_and_run(auto.app(), auto.recipe_path)
    for rel in FILES:
        assert (run / rel).read_bytes() == (auto.root / "runs" / ref / rel).read_bytes(), rel


def test_confirm_lock_requires_awaiting_state(manual):
    app = manual.app()
    run_id = app.run_service.submit(RunRequest("recipe", manual.recipe_path))
    with pytest.raises(MatfitError) as e:
        app.run_service.confirm_lock(run_id, "static_fit", "kim")
    assert e.value.code == ErrorCode.INVALID_STATE


def test_cancel_while_awaiting(manual):
    app, run_id = _await(manual)
    app.run_service.cancel(run_id)
    assert app.run_service.status(run_id).status == RunStatus.CANCELLED
    assert app.worker.run_once() is None
    with pytest.raises(MatfitError) as e:
        app.run_service.confirm_lock(run_id, "static_fit", "kim")
    assert e.value.code == ErrorCode.INVALID_STATE


def test_requeue_without_confirmation_waits_again(manual):
    """확인 파일 없이 다시 실행돼도(재큐) 다음 Wave로 가지 않고 다시 awaiting_lock."""
    app, run_id = _await(manual)
    app.worker.store.requeue(run_id)
    assert app.worker.run_once() == run_id
    assert app.run_service.status(run_id).status == RunStatus.AWAITING_LOCK
    assert not (manual.root / "runs" / run_id / "results/stage2").exists()
    app.run_service.confirm_lock(run_id, "static_fit", "lee")
    assert app.worker.run_once() == run_id
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED


def test_cli_confirm_lock_and_status_exit(manual, capsys):
    app, run_id = _await(manual)
    root = str(manual.root)
    assert cli_main(["--project", root, "--profile", "mock_test", "run", "status", run_id]) == 8
    assert cli_main(["--project", root, "--profile", "mock_test", "--json", "run", "confirm-lock", run_id,
                     "--stage", "static_fit", "--reviewer", "kim", "--note", "cli"]) == 0
    out = capsys.readouterr().out.strip().splitlines()[-1]
    assert json.loads(out)["status"] == "queued"
