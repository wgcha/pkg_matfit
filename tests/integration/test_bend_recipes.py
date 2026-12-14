"""굽힘 시험 레시피 확정·연결·컴파일 검사 (단계 13)."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from ap_pkg_matfit.application.bend_recipes import load_bend_recipe, snapshot_path
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from tests.fixtures.make_project import submit_and_run

BENDS = ("bend_a_front", "bend_a_rear")


def _warn_paths(app, recipe_path):
    return [i.path for i in app.run_service.validate_recipe(recipe_path)]


def test_confirm_link_and_run(project):
    app = project.app()
    svc = app.bend_recipes
    assert "bend.recipe_unlinked" in _warn_paths(app, project.recipe_path)   # 미연결 = 경고만(실행 가능)
    r = svc.confirm("bend_std", project.recipe_path, BENDS)
    assert [c.case_id for c in r.conditions] == list(BENDS)
    assert svc.list()[0].latest_hash == r.recipe_hash
    again = svc.confirm("bend_std", project.recipe_path, BENDS)             # 같은 조건 → 같은 해시, 다시 쓰지 않음
    assert again.recipe_hash == r.recipe_hash and len(svc.list()[0].confirmed) == 1
    app.project_service.link_bend_recipe(BENDS, "bend_std")
    case = app.project_service.load().case("bend_a_front")
    assert (case.bend_recipe_id, case.bend_recipe_hash) == ("bend_std", r.recipe_hash)
    assert "bend.recipe_unlinked" not in _warn_paths(app, project.recipe_path)
    run_id = submit_and_run(app, project.recipe_path)
    assert str(app.run_service.status(run_id).status) in ("succeeded", "completed_with_warnings")


def test_hash_ignores_recipe_id_and_changes_with_conditions(project):
    app = project.app()
    svc = app.bend_recipes
    a = svc.confirm("bend_a", project.recipe_path, BENDS)
    b = svc.confirm("bend_b", project.recipe_path, BENDS)
    assert a.recipe_hash == b.recipe_hash
    ps = app.project_service
    c = ps.load().case("bend_a_front")
    ps.update_case(replace(c, span_offset_mm=0.5))
    c2 = svc.confirm("bend_a", project.recipe_path, BENDS)
    assert c2.recipe_hash != a.recipe_hash and len(svc.list()[0].confirmed) == 2


def test_changed_condition_blocks_recipe_run_but_not_model_only(project):
    app = project.app()
    ps = app.project_service
    r = app.bend_recipes.confirm("bend_std", project.recipe_path, BENDS)
    ps.link_bend_recipe(BENDS, "bend_std", r.recipe_hash)
    c = ps.load().case("bend_a_front")
    ps.update_case(replace(c, span_offset_mm=0.5))
    issues = app.run_service.validate_recipe(project.recipe_path)
    bad = [i for i in issues if i.path == "cases.bend_a_front.bend_recipe" and i.severity != "warning"]
    assert bad and "다시 확정" in bad[0].message
    plan = app.run_service.compile_models(project.recipe_path, ("bend_a_front",))   # [모델 생성]은 막지 않는다
    assert plan.mode == "model_only"


def test_tampered_snapshot_and_bad_link(project):
    app = project.app()
    r = app.bend_recipes.confirm("bend_std", project.recipe_path, BENDS)
    with pytest.raises(MatfitError) as e:
        app.project_service.link_bend_recipe(("impact_a_30",), "bend_std")
    assert e.value.code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError) as e:
        app.bend_recipes.confirm("bend_x", project.recipe_path, ("impact_a_30",))
    assert e.value.code == ErrorCode.INVALID_INPUT
    p = project.root / snapshot_path("bend_std", r.recipe_hash)
    data = json.loads(p.read_text(encoding="utf-8"))
    data["mesh_spec_hash"] = "0" * 64
    p.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(MatfitError) as e:
        load_bend_recipe(app.project_service._files, "bend_std", r.recipe_hash)
    assert e.value.code == ErrorCode.HASH_MISMATCH


def test_unlink_and_old_projects_unchanged(project):
    app = project.app()
    ps = app.project_service
    before = (project.root / "project.json").read_bytes() if (project.root / "project.json").exists() else None
    app.bend_recipes.confirm("bend_std", project.recipe_path, BENDS)
    ps.link_bend_recipe(BENDS, "bend_std")
    ps.link_bend_recipe(BENDS, None)
    c = ps.load().case("bend_a_front")
    assert c.bend_recipe_id is None and c.bend_recipe_hash is None
    if before is not None:   # 미연결 케이스는 저장 형식이 예전 그대로(기본값 생략)
        assert b"bend_recipe" not in (project.root / "project.json").read_bytes()
