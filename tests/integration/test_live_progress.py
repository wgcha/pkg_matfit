"""라운드 안 후보 단위 갱신: 후보의 케이스가 다 끝나면 파이프라인이 live/<stage>.json에 평가를 바로 남기고,
모니터 데이터(stage_live)가 라운드 끝(tell) 전에 그 후보의 loss·곡선을 읽는다. 결과 파일은 그대로다."""
from __future__ import annotations

import json

import pytest

from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.infrastructure.solvers.mock import InjectedCrash, MockOptions
from ap_pkg_matfit.ui import run_data as rd
from tests.fixtures.make_project import make_project, submit_and_run


def test_live_file_matches_told_evaluations(tmp_path):
    fx = make_project(tmp_path, n_cases=2, budgets=(6, 4), validation=False, optimizer="adaptive_lhs@3")
    app = fx.app()
    run_id = submit_and_run(app, fx.recipe_path)
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    run = fx.root / "runs" / run_id
    told = {e["candidate_id"]: e for e in json.loads((run / "results/stage1/evaluations.json").read_text("utf-8"))}
    live = json.loads((run / "live/static_fit.json").read_text("utf-8"))
    assert live and all(told[e["candidate_id"]] == e for e in live)          # 같은 계산 = 같은 loss


def test_candidate_shows_before_round_is_told(tmp_path):
    """후보 2개 × 케이스 2개 라운드에서 첫 후보의 두 케이스만 끝난 시점: loss가 있는 후보 1 + 해석 중 후보 1."""
    fx = make_project(tmp_path, n_cases=2, budgets=(6, 4), validation=False)   # lhs_search@1, 라운드 = 후보 2
    app = fx.app(MockOptions(crash_after_jobs=2))
    run_id = app.run_service.submit(RunRequest("recipe", fx.recipe_path))
    with pytest.raises(InjectedCrash):
        app.worker.run_once()
    plan = rd.load_plan(fx.root, run_id)
    stage = rd.plan_stage(plan, "static_fit")
    live = rd.stage_live(fx.root, run_id, stage)
    assert [c.candidate_id for c in live.cands] == ["c0001"] and live.cands[0].loss == live.cands[0].loss  # 유한
    assert [c.candidate_id for c in live.pending] == ["c0002"] and live.used == 1
    jid = live.cands[0].job_ids[0]
    assert rd.job_curve(fx.root, run_id, jid) is not None                    # 곡선도 바로 읽힌다
    # 재개 후 결과는 중단 없는 실행과 같다(표시용 파일은 결과에 영향 없음)
    ref = submit_and_run(fx.app(), fx.recipe_path)
    app2 = fx.app()
    app2.run_service.resume(run_id)
    assert app2.worker.run_once() == run_id
    for rel in ("results/stage1/stage_result.json", "results/stage2/stage_result.json"):
        assert (fx.root / "runs" / ref / rel).read_bytes() == (fx.root / "runs" / run_id / rel).read_bytes()
