"""단계 16 PR B: 블록 PKG CHIT — 시험 레시피 확정·recipe.json 왕복·컴파일 경고·Mock 실행(통합)."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.rig_recipes import load_recipe, snapshot_dir
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Block, Layer, PackageSpec
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from tests.fixtures.chit_project import make_chit_project, register_truth
from tests.fixtures.make_project import submit_and_run

OK = (RunStatus.SUCCEEDED, RunStatus.COMPLETED_WITH_WARNINGS)
# 템플릿 pkg_pop(14×14, die·emc)에 6×6 윗 블록(die·emc)을 올린 2블록 PKG
BLOCK_POP = PackageSpec("pkg_pop", 14.0, 14.0, (
    Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc"),
    Layer("top_die", 0.1, "die", block=1), Layer("top_emc", 0.2, "emc", block=1)),
    blocks=(Block("base", 14.0, 14.0), Block("top", 6.0, 6.0, 0, 1.0, -0.5)))
BLOCK_CHECKS = {"tied_interface", "min_inplane_size"}


def _errors(app, path):
    return [i for i in app.run_service.validate_recipe(path) if i.severity == "error"]


def _front_method(app, method_id, offset_a_mm):
    """앞면(front) CHIT 방법을 팁 a 위치만 바꿔 저장한다(적용 PKG pkg_pop)."""
    svc = app.rig_recipes
    m = svc.new_method(method_id, pt.CHIT_RIG_ID, "compression", "front", applies_to=("pkg_pop",))
    app.recipe_links.save_method("rig", replace(m, chit=replace(m.chit, tip=replace(m.chit.tip,
                                                                                    offset_a_mm=offset_a_mm))))


@pytest.fixture()
def chit_blocks(tmp_path):
    """템플릿 chit_impact(후면 압축형) + 블록 PKG로 재확정 + Mock 참값 데이터셋, 평가 예산 4."""
    fx = make_chit_project(tmp_path, datasets=False)
    app = fx.app()
    app.project_service.update_package(BLOCK_POP)
    res = app.recipe_links.confirm_combos("rig", pt.CHIT_METHOD_ID, [pt.CHIT_PACKAGE.package_id])  # 재확정 + 자동 연결
    assert all(x.error is None for x in res), res
    register_truth(app)
    return fx


def test_rear_confirm_roundtrip_and_mock_run(chit_blocks):
    app = chit_blocks.app()
    r = app.rig_recipes.confirmed(pt.CHIT_COMBO_ID)
    assert r.package == BLOCK_POP
    assert all(c.passed for c in r.mesh_checks)
    assert {c.name for c in r.mesh_checks} >= BLOCK_CHECKS
    raw = json.loads((chit_blocks.root / snapshot_dir(r.recipe_id, r.recipe_hash) / "recipe.json").read_bytes())
    assert [b["name"] for b in raw["package"]["blocks"]] == ["base", "top"]
    assert load_recipe(LocalProjectFiles(chit_blocks.root), r.recipe_id, r.recipe_hash) == r   # 왕복 보존
    assert not _errors(app, chit_blocks.recipe_path)
    run_id = submit_and_run(app, chit_blocks.recipe_path)
    assert app.run_service.status(run_id).status in OK
    jobs = chit_blocks.root / "runs" / run_id / "jobs"
    decks = [json.loads(p.read_bytes()) for p in sorted(jobs.rglob("deck.json"))]
    assert decks and {d["chit"]["recipe_hash"] for d in decks} == {r.recipe_hash}
    for d in decks:
        assert [b["name"] for b in d["chit"]["asm"]["blocks"]] == ["base", "top"]


def test_front_edge_warning_and_model_only(chit_blocks):
    app = chit_blocks.app()
    links, ps = app.recipe_links, app.project_service
    # 팁 축이 윗 블록(a −2 ~ 4) 밖 1 mm: 곡면 팁이 윗 블록 모서리에 먼저 닿는다 → 경고(오류 아님)
    _front_method(app, "blk_front", 5.0)
    (res,) = links.confirm_combos("rig", "blk_front", ["pkg_pop"])
    assert res.error is None
    r = res.snapshot
    for case_id in pt.CHIT_CASE_IDS:            # 템플릿 케이스를 앞면 방법 조건으로(방향 front + 연결)
        links.assign_case(case_id, "blk_front", "pkg_pop")
    assert {ps.load().case(c).test_recipe_hash for c in pt.CHIT_CASE_IDS} == {r.recipe_hash}
    assert all(c.passed for c in r.mesh_checks)
    issues = app.run_service.validate_recipe(chit_blocks.recipe_path)
    assert not [i for i in issues if i.severity == "error"]
    warns = [i for i in issues if i.path == "cases.chit_25.test_recipe.package.blocks[1]"]
    assert len(warns) == 1 and warns[0].severity == "warning" and "모서리에 먼저 닿는다" in warns[0].message
    run_id = submit_and_run(app, chit_blocks.recipe_path, mode="model_only")
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    models = [p for p in (chit_blocks.root / "runs" / run_id / "models").iterdir() if p.is_dir()]
    assert len(models) == 1
    summ = json.loads((models[0] / "model_summary.json").read_bytes())
    assert all(c["passed"] for c in summ["checks"]) and {c["name"] for c in summ["checks"]} >= BLOCK_CHECKS


def test_front_tip_outside_package_rejected(chit_blocks):
    app = chit_blocks.app()
    _front_method(app, "blk_out", 7.5)        # 방법은 PKG 없이 저장되고, PKG 검사는 조합마다 한다
    assert any(i.severity == "error" and i.path.endswith("tip.offset_a_mm") and "PKG 외곽 안" in i.message
               for i in app.rig_recipes.method_issues("blk_out"))
    with pytest.raises(MatfitError) as e:
        app.rig_recipes.confirm_combo("blk_out", "pkg_pop")
    assert e.value.code == ErrorCode.INVALID_INPUT
    assert any(i.path.endswith("tip.offset_a_mm") and "PKG 외곽 안" in i.message for i in e.value.issues)
    (res,) = app.recipe_links.confirm_combos("rig", "blk_out", ["pkg_pop"])
    assert res.snapshot is None and res.error is not None and res.error.code == ErrorCode.INVALID_INPUT
