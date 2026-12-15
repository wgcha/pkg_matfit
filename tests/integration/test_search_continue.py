"""단계 17 B — 추가 탐색(미수렴 뒤 이어서 실행): 새 범위, 첫 후보 = 이전 최선(해석 재사용), 앞 단계 결과·Lock 가져오기,
재실행·중단 후 재개 동일, 제출 조건."""
from __future__ import annotations

import dataclasses
import json

import pytest

from ap_pkg_matfit.application.events import MessageCode, RunStatus
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.infrastructure.solvers.mock import InjectedCrash, MockOptions
from tests.fixtures.make_project import BASELINE, make_project, submissions

F = 2.5          # 정답 = 초기값 × 2.5: 자동 범위(×0.5~×2) 밖이라 적응 없는 LHS는 못 찾는다


def _project(tmp_path, truth, budgets=(8, 8)):
    fx = make_project(tmp_path, true_params=truth, n_cases=1, budgets=budgets, validation=False,
                      optimizer="lhs_search@1")
    ps = fx.app().project_service
    ps.save(dataclasses.replace(ps.load(), search_bounds=()))          # 자동 범위(초기값 ×0.5~×2)
    return fx


def _run(app, run_id):
    assert app.worker.run_once() == run_id
    return app.run_service.status(run_id).status


def _submit(app, recipe_path):
    from ap_pkg_matfit.application.run_service import RunRequest
    rid = app.run_service.submit(RunRequest("recipe", recipe_path))
    _run(app, rid)
    return rid


def _result(fx, rid, stage_dir):
    return json.loads((fx.root / "runs" / rid / stage_dir / "stage_result.json").read_bytes())


def _best_loss(res):
    return min(c["loss"] for c in res["candidates"] if c["loss"] is not None)


STATIC_OFF = {"die.static_e": BASELINE["die.static_e"] * F, "emc.static_e": BASELINE["emc.static_e"] * F,
              "emc.dynamic_e": BASELINE["emc.static_e"] * F}
IMPACT_OFF = {"die.static_e": BASELINE["die.static_e"], "emc.static_e": BASELINE["emc.static_e"],
              "emc.dynamic_e": BASELINE["emc.static_e"] * 4.0}     # 충격 첨두는 E에 약하게(≈E^0.45) 반응: 4배


def test_continue_first_stage_moves_box_and_reuses_best(tmp_path):
    fx = _project(tmp_path, STATIC_OFF)
    app = fx.app()
    parent = _submit(app, fx.recipe_path)
    assert app.run_service.status(parent).status == RunStatus.GATE_BLOCKED            # 굽힘에서 미수렴
    stages = app.run_service.continue_stages(parent)
    assert [s.stage_id for s in stages] == ["static_fit"] and stages[0].gate == "stop"
    pv = app.run_service.preview_continue(parent, "static_fit")
    assert pv.budget == 8 and pv.carried == ()
    rows = {k.key: k for k in pv.box.keys}
    emc = rows["emc.static_e"]                                                     # 강성에 지배적인 키
    assert emc.status == "edge" and emc.direction == 1
    assert emc.lower < STATIC_OFF["emc.static_e"] < emc.upper                      # 새 범위가 정답을 포함
    assert all(k.lower <= k.best <= k.upper for k in pv.box.keys)
    p_res = _result(fx, parent, "results/stage1")
    child = app.run_service.continue_run(parent, "static_fit", budget=10)
    status = _run(app, child)
    res = _result(fx, child, "results/stage1")
    c1 = next(c for c in res["candidates"] if c["candidate_id"] == "c0001")
    assert c1["parameters"] == p_res["best_parameters"]                               # 첫 후보 = 이전 최선
    assert res["budget_max"] == 10
    assert _best_loss(res) <= _best_loss(p_res)
    subs = submissions(fx.root, child)
    assert not any(".static_fit.c0001." in j for j in subs)                           # 이전 해석 결과 재사용
    ev = list(app.run_service.events(child, 0))
    assert any(e.message_code == MessageCode.JOB_REUSED and "이전 실행" in e.detail for e in ev)
    notes = [e.detail for e in ev if e.message_code == MessageCode.SEARCH_SHIFTED]
    assert notes[0].startswith("추가 탐색: 이전 실행") and any("↑" in n for n in notes)
    man = json.loads((fx.root / "runs" / child / "manifest.json").read_bytes())
    assert man["parent_run_id"] == parent
    plan = json.loads((fx.root / "runs" / child / "snapshot" / "plan.json").read_bytes())["plan"]
    sp = plan["stages"][0]["search"]
    assert sp["sources"] == ["continued", "continued"] and plan["continuation"]["stage_id"] == "static_fit"
    assert status in (RunStatus.SUCCEEDED, RunStatus.COMPLETED_WITH_WARNINGS, RunStatus.GATE_BLOCKED)


def test_continue_second_stage_carries_first_stage_and_lock(tmp_path):
    fx = _project(tmp_path, IMPACT_OFF)
    app = fx.app()
    parent = _submit(app, fx.recipe_path)
    assert app.run_service.status(parent).status == RunStatus.GATE_BLOCKED            # 충격에서 미수렴
    assert [s.stage_id for s in app.run_service.continue_stages(parent)] == ["static_fit", "impact_fit"]
    pv = app.run_service.preview_continue(parent, "impact_fit")
    assert pv.carried == ("static_fit",)
    child = app.run_service.continue_run(parent, "impact_fit")
    _run(app, child)
    rp, rc = fx.root / "runs" / parent, fx.root / "runs" / child
    for name in ("stage_result.json", "gate.json", "locked_material.json", "evaluations.json"):
        assert (rc / "results/stage1" / name).read_bytes() == (rp / "results/stage1" / name).read_bytes(), name
    subs = submissions(fx.root, child)
    assert subs and not any(".static_fit." in j for j in subs)                        # 굽힘은 다시 풀지 않음
    assert not any(".impact_fit.c0001." in j for j in subs)
    frozen = json.loads((rc / "results/frozen_result.json").read_bytes())
    assert [r["stage_id"] for r in frozen["stage_results"]] == ["static_fit", "impact_fit"]
    assert frozen["locks"] and frozen["locks"][0]["output"] == "static_fit.static_properties"
    ev = list(app.run_service.events(child, 0))
    assert any(e.message_code == MessageCode.STAGE_FINISHED and e.stage_id == "static_fit"
               and "carried" in e.detail for e in ev)
    assert _best_loss(_result(fx, child, "results/stage2")) <= _best_loss(_result(fx, parent, "results/stage2"))
    # 같은 추가 탐색을 다시 해도 결과가 같다
    again = app.run_service.continue_run(parent, "impact_fit")
    _run(app, again)
    for rel in ("results/stage1/stage_result.json", "results/stage2/stage_result.json"):
        assert (rc / rel).read_bytes() == (fx.root / "runs" / again / rel).read_bytes(), rel


@pytest.mark.parametrize("crash_after", [1, 3])
def test_continue_resume_after_crash_matches(tmp_path, crash_after):
    fx = _project(tmp_path, IMPACT_OFF)
    parent = _submit(fx.app(), fx.recipe_path)
    ref = fx.app().run_service.continue_run(parent, "impact_fit")
    _run(fx.app(), ref)
    app = fx.app(MockOptions(crash_after_jobs=crash_after))
    child = app.run_service.continue_run(parent, "impact_fit")
    with pytest.raises(InjectedCrash):
        app.worker.run_once()
    app2 = fx.app()
    app2.run_service.resume(child)
    _run(app2, child)
    for rel in ("results/stage1/stage_result.json", "results/stage2/stage_result.json",
                "results/frozen_result.json"):
        assert (fx.root / "runs" / ref / rel).read_bytes() == (fx.root / "runs" / child / rel).read_bytes(), rel


def test_continue_requires_finished_run_and_known_stage(tmp_path):
    from ap_pkg_matfit.application.run_service import RunRequest
    fx = _project(tmp_path, STATIC_OFF)
    app = fx.app()
    queued = app.run_service.submit(RunRequest("recipe", fx.recipe_path))
    with pytest.raises(MatfitError):
        app.run_service.continue_stages(queued)                                       # 아직 안 끝남
    _run(app, queued)
    with pytest.raises(MatfitError):
        app.run_service.preview_continue(queued, "impact_fit")                       # 결과 없는 단계
    with pytest.raises(MatfitError):
        app.run_service.preview_continue(queued, "nope")
    with pytest.raises(MatfitError):
        app.run_service.continue_run(queued, "static_fit", budget=0)
