"""단계 34 오버몰드: 저장·읽기 → 시험 레시피 확정 → 가상 솔버로 끝까지(3점굽힘 전면·후면, 소형충격), 에이전트 읽기(계약 §7·§8)."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from ap_pkg_matfit.agent.tools.model import _package_detail
from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.rig_recipes import load_recipe
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.curves import BandSpec, CurveSeries
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Block, Layer, PackageSpec
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from tests.fixtures.chit_project import make_chit_project, register_truth
from tests.fixtures.make_project import FakeClock, Sleeper, submissions, submit_and_run, truth_curve

RECIPE = "recipes/bending_3point.yaml"
OK = (RunStatus.SUCCEEDED, RunStatus.COMPLETED_WITH_WARNINGS)


def package(pid: str, width: float) -> PackageSpec:
    """기판 위 다이 하나와 기판을 모두 덮는 몰딩."""
    return PackageSpec(pid, 14.0, width, (
        Layer("sub", 0.2, "die"), Layer("die", 0.2, "die", block=1), Layer("mold", 0.45, "emc", block=2)),
        blocks=(Block("sub", 14.0, width), Block("die", 6.0, width / 2, 0, 0.5), Block("mold", 14.0, width, 0, overmold=True)))


def test_bending_front_and_rear_run_to_the_end(tmp_path):
    root, pkg = tmp_path / "proj", package("pkg_a", 4.0)
    app = build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    ps = app.project_service
    m = pt.create_project(ps, "bending_3point", "demo", "Demo", profile="mock_test", links=app.recipe_links)
    ps.update_package(pkg)
    raw = json.loads((root / "project.json").read_bytes())["packages"][0]["blocks"]
    assert [b.get("overmold") for b in raw] == [None, None, True]
    assert ps.load().package("pkg_a") == pkg
    with pytest.raises(MatfitError) as e:                       # 몰딩이 다이보다 낮으면 저장하지 않는다
        ps.update_package(replace(pkg, layers=(*pkg.layers[:2], replace(pkg.layers[2], thickness_mm=0.1))))
    assert e.value.code == ErrorCode.INVALID_INPUT and ps.load().package("pkg_a") == pkg
    truth = ParameterSet.of(dict(m.baseline.as_dict(), **{"die.static_e": 1.25e5, "emc.static_e": 2.1e4}))
    for case in m.cases:
        c = truth_curve(app, pkg, case, truth)
        reps = [CurveSeries(c.x, c.y * s, c.x_kind, c.y_kind, c.x_unit, c.y_unit, source_sha256=None, synthetic=True,
                            label=f"r{i + 1:02d}") for i, s in enumerate((0.99, 1.01))]
        ps._register_dataset(case.case_id, reps, BandSpec())
    text = (root / RECIPE).read_text(encoding="utf-8").replace("max_evaluations: 30", "max_evaluations: 4")
    ps.save_recipe(RECIPE, text)
    run_id = submit_and_run(app, RECIPE, mode="model_only", case_ids=("bend_a_front", "bend_a_rear"))
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    models = sorted((root / "runs" / run_id / "models").iterdir())
    assert len(models) == 2
    for mdir in models:
        summary = json.loads((mdir / "model_summary.json").read_bytes())
        assert all(c["passed"] for c in summary["checks"]), summary["checks"]
        assert [b.get("mold", -1) for b in summary["blocks"]] == [-1, 2, -1]
    run_id = submit_and_run(app, RECIPE)
    st = app.run_service.status(run_id)
    assert st.status == RunStatus.SUCCEEDED and st.done_count == 4, st
    assert len(submissions(root, run_id)) == 8                  # 평가 4 × 케이스 2(전면·후면)


def five_blocks(pid: str, width: float) -> PackageSpec:
    """솔더 볼층 위 기판, 그 위에 쌓은 다이 둘과 그 둘을 감싸는 몰딩."""
    return PackageSpec(pid, 14.0, width, (
        Layer("ball", 0.2, "emc"), Layer("sub", 0.2, "die", block=1), Layer("d1", 0.15, "die", block=2),
        Layer("d2", 0.1, "die", block=3), Layer("mold", 0.45, "emc", block=4)),
        blocks=(Block("ball", 14.0, width), Block("sub", 14.0, width, 0), Block("d1", 6.0, width / 2, 1, 0.5),
                Block("d2", 4.0, width / 4, 2), Block("mold", 14.0, width, 1, overmold=True)))


@pytest.mark.parametrize("make", [package, five_blocks])
def test_chit_confirm_roundtrip_run_and_reconfirm_when_turned_off(tmp_path, make):
    fx = make_chit_project(tmp_path, datasets=False)
    app, pkg = fx.app(), make("pkg_pop", 14.0)
    app.project_service.update_package(pkg)
    res = app.recipe_links.confirm_combos("rig", pt.CHIT_METHOD_ID, ["pkg_pop"])
    assert all(x.error is None for x in res), res
    register_truth(app)
    r = app.rig_recipes.confirmed(pt.CHIT_COMBO_ID)
    assert r.package == pkg and all(c.passed for c in r.mesh_checks)
    assert load_recipe(LocalProjectFiles(fx.root), r.recipe_id, r.recipe_hash) == r
    run_id = submit_and_run(app, fx.recipe_path)
    assert app.run_service.status(run_id).status in OK
    # 몰딩을 다이 위로 되돌리면(오버몰드 끔) 형상이 달라져 다시 확정해야 한다
    top = len(pkg.blocks) - 2
    stacked = replace(pkg, blocks=(*pkg.blocks[:-1], Block("mold", 4.0, 3.5, top)))
    app.project_service.update_package(stacked)
    res = app.recipe_links.confirm_combos("rig", pt.CHIT_METHOD_ID, ["pkg_pop"])
    assert all(x.error is None for x in res), res
    assert app.rig_recipes.confirmed(pt.CHIT_COMBO_ID).recipe_hash != r.recipe_hash


def test_bending_five_blocks_model_checks_pass(tmp_path):
    root, pkg = tmp_path / "proj", five_blocks("pkg_a", 4.0)
    app = build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    ps = app.project_service
    m = pt.create_project(ps, "bending_3point", "demo", "Demo", profile="mock_test", links=app.recipe_links)
    ps.update_package(pkg)
    assert ps.load().package("pkg_a") == pkg
    for case in m.cases:
        c = truth_curve(app, pkg, case, ParameterSet.of(dict(m.baseline.as_dict())))
        reps = [CurveSeries(c.x, c.y * s, c.x_kind, c.y_kind, c.x_unit, c.y_unit, source_sha256=None, synthetic=True,
                            label=f"r{i + 1:02d}") for i, s in enumerate((0.99, 1.01))]
        ps._register_dataset(case.case_id, reps, BandSpec())
    run_id = submit_and_run(app, RECIPE, mode="model_only", case_ids=("bend_a_front", "bend_a_rear"))
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    for mdir in (root / "runs" / run_id / "models").iterdir():
        summary = json.loads((mdir / "model_summary.json").read_bytes())
        assert all(c["passed"] for c in summary["checks"]), summary["checks"]
        assert [b.get("mold", -1) for b in summary["blocks"]] == [-1, -1, 4, 4, -1]


def test_agent_sees_overmold_flag():
    rows = _package_detail(package("pkg_a", 4.0), [])["blocks"]
    assert [b["overmold"] for b in rows] == [False, False, True]
