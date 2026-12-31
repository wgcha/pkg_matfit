"""볼 배열(계약 ball-array): 저장·읽기 → 시험 레시피 확정 → 가상 솔버로 끝까지(3점굽힘 전면·후면, 소형충격), 다른 시험 거절, GPU 알림,
에이전트 읽기. 값은 모두 지어낸 값이다."""
from __future__ import annotations

import json
from dataclasses import replace

from ap_pkg_matfit.agent.tools.model import _package_detail
from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.rig_recipes import load_recipe
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.ball_array import BallArray, BallMask
from ap_pkg_matfit.domain.curves import BandSpec, CurveSeries
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec, package_balls
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from tests.fixtures.chit_project import make_chit_project, register_truth
from tests.fixtures.make_project import FakeClock, Sleeper, submissions, submit_and_run, truth_curve

RECIPE = "recipes/bending_3point.yaml"
OK = (RunStatus.SUCCEEDED, RunStatus.COMPLETED_WITH_WARNINGS)


def package(pid: str, width: float) -> PackageSpec:
    return PackageSpec(pid, 14.0, width, (Layer("ball", 0.2, "die"), Layer("sub", 0.3, "die"), Layer("mold", 0.4, "emc")),
                       balls=BallArray(0.3, 0.8, (BallMask(3.0, 1.5), BallMask(2.0, 1.0, -5.0, 1.0))))


def test_bending_front_and_rear_run_to_the_end(tmp_path):
    root, pkg = tmp_path / "proj", package("pkg_a", 4.0)
    app = build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    ps = app.project_service
    m = pt.create_project(ps, "bending_3point", "demo", "Demo", profile="mock_test", links=app.recipe_links)
    ps.update_package(pkg)
    assert ps.load().package("pkg_a") == pkg
    truth = ParameterSet.of(dict(m.baseline.as_dict(), **{"die.static_e": 1.25e5, "emc.static_e": 2.1e4}))
    for case in m.cases:
        c = truth_curve(app, pkg, case, truth)
        reps = [CurveSeries(c.x, c.y * s, c.x_kind, c.y_kind, c.x_unit, c.y_unit, source_sha256=None, synthetic=True,
                            label=f"r{i + 1:02d}") for i, s in enumerate((0.99, 1.01))]
        ps._register_dataset(case.case_id, reps, BandSpec())                                  # noqa: SLF001
    text = (root / RECIPE).read_text(encoding="utf-8").replace("max_evaluations: 30", "max_evaluations: 4")
    ps.save_recipe(RECIPE, text)
    run_id = submit_and_run(app, RECIPE, mode="model_only", case_ids=("bend_a_front", "bend_a_rear"))
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    models = sorted((root / "runs" / run_id / "models").iterdir())
    assert len(models) == 2
    for mdir in models:
        summary = json.loads((mdir / "model_summary.json").read_bytes())
        assert all(c["passed"] for c in summary["checks"]), summary["checks"]
        assert [bool(b.get("balls")) for b in summary["blocks"]] == [True, False]
    run_id = submit_and_run(app, RECIPE)
    st = app.run_service.status(run_id)
    assert st.status == RunStatus.SUCCEEDED and st.done_count == 4, st
    assert len(submissions(root, run_id)) == 8                  # 평가 4 × 케이스 2(전면·후면)


def test_chit_confirm_roundtrip_run_and_reconfirm_when_a_mask_changes(tmp_path):
    fx = make_chit_project(tmp_path, datasets=False)
    app, pkg = fx.app(), package("pkg_pop", 14.0)
    app.project_service.update_package(pkg)
    res = app.recipe_links.confirm_combos("rig", pt.CHIT_METHOD_ID, ["pkg_pop"])
    assert all(x.error is None for x in res), res
    register_truth(app)
    r = app.rig_recipes.confirmed(pt.CHIT_COMBO_ID)
    assert r.package == pkg and all(c.passed for c in r.mesh_checks)
    assert load_recipe(LocalProjectFiles(fx.root), r.recipe_id, r.recipe_hash) == r
    run_id = submit_and_run(app, fx.recipe_path)
    assert app.run_service.status(run_id).status in OK
    app.project_service.update_package(replace(pkg, balls=replace(pkg.balls, masks=pkg.balls.masks[:1])))
    res = app.recipe_links.confirm_combos("rig", pt.CHIT_METHOD_ID, ["pkg_pop"])
    assert all(x.error is None for x in res), res
    assert app.rig_recipes.confirmed(pt.CHIT_COMBO_ID).recipe_hash != r.recipe_hash


def test_agent_reads_balls_only_when_used():
    pkg = package("pkg_a", 4.0)
    got = _package_detail(pkg, [])["balls"]
    assert (got["diameter_mm"], got["pitch_mm"], got["count"]) == (0.3, 0.8, package_balls(pkg).count)
    assert got["masks"][1] == {"length_mm": 2.0, "width_mm": 1.0, "offset_x_mm": -5.0, "offset_y_mm": 1.0}
    assert "balls" not in _package_detail(replace(pkg, balls=None), [])
