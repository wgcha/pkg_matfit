"""adaptive_lhs@3 파이프라인(stage15): 초기값이 2.5배 틀린 자동 범위에서 초기점 → 확인 평가로 재중심하고,
모니터에 "탐색 범위" 이벤트를 남기며, 재실행·중단 후 재개 결과가 같다."""
from __future__ import annotations

import dataclasses
import json

import pytest

from ap_pkg_matfit.application.events import MessageCode, RunStatus
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.infrastructure.solvers.mock import InjectedCrash, MockOptions
from tests.fixtures.make_project import BASELINE, make_project, submit_and_run

F = 2.5
TRUTH = {"die.static_e": BASELINE["die.static_e"] * F, "emc.static_e": BASELINE["emc.static_e"] * F,
         "emc.dynamic_e": BASELINE["emc.static_e"] * F}
FILES = ("results/stage1/stage_result.json", "results/stage2/stage_result.json", "results/frozen_result.json")


def _project(tmp_path):
    fx = make_project(tmp_path, true_params=TRUTH, n_cases=1, budgets=(16, 12), validation=False,
                      optimizer="adaptive_lhs@3")
    ps = fx.app().project_service
    ps.save(dataclasses.replace(ps.load(), search_bounds=()))          # 자동 범위(초기값 ×0.5~×2)
    return fx


def _read(fx, run_id, rel):
    return (fx.root / "runs" / run_id / rel).read_bytes()


def test_recenter_runs_end_to_end_and_reports_events(tmp_path):
    fx = _project(tmp_path)
    app = fx.app()
    run_id = submit_and_run(app, fx.recipe_path)
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    s1 = json.loads(_read(fx, run_id, "results/stage1/stage_result.json"))
    cands = {c["candidate_id"]: dict(c["parameters"]["values"]) for c in s1["candidates"]}
    assert cands["c0001"]["die.static_e"] == pytest.approx(BASELINE["die.static_e"])     # 초기점
    assert cands["c0002"]["die.static_e"] == pytest.approx(TRUTH["die.static_e"], rel=0.02)  # 재중심 확인점
    best = dict(s1["best_parameters"]["values"])
    assert best["emc.static_e"] == pytest.approx(TRUTH["emc.static_e"], rel=0.05)
    notes = [e for e in app.run_service.events(run_id, 0) if e.message_code == MessageCode.SEARCH_SHIFTED]
    assert notes and notes[0].stage_id == "static_fit" and "범위 이동 1단계" in notes[0].detail
    assert any(e.stage_id == "impact_fit" for e in notes)
    html = (fx.root / "runs" / run_id / "publish" / "report.html").read_text(encoding="utf-8")
    assert "탐색 범위 이동" in html and "범위 이동 1단계" in html                     # 리포트 단계 카드
    again = submit_and_run(app, fx.recipe_path)
    for rel in FILES:
        assert _read(fx, run_id, rel) == _read(fx, again, rel), rel


@pytest.mark.parametrize("crash_after", [1, 2, 5, 18])   # 초기점 뒤 / 확인 평가 뒤 / DOE 중 / 충격 재중심 중
def test_recenter_resume_after_crash_matches(tmp_path, crash_after):
    fx = _project(tmp_path)
    ref = submit_and_run(fx.app(), fx.recipe_path)
    app = fx.app(MockOptions(crash_after_jobs=crash_after))
    run_id = app.run_service.submit(RunRequest("recipe", fx.recipe_path))
    with pytest.raises(InjectedCrash):
        app.worker.run_once()
    app.run_service.resume(run_id)
    assert app.worker.run_once() == run_id
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    for rel in FILES:
        assert _read(fx, ref, rel) == _read(fx, run_id, rel), rel
