"""굽힘 시험 레시피 확정·연결·컴파일 검사 (단계 13 → 단계 18 조합 API: 방법 × PKG 확정, 케이스는 방법 조건으로 연결)."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from ap_pkg_matfit.application.bend_recipes import confirmed_hashes, load_bend_recipe, snapshot_path
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from tests.fixtures.combo_project import BEND_METHOD, confirm_bend_method
from tests.fixtures.make_project import submit_and_run

BENDS = ("bend_a_front", "bend_a_rear")
COMBO = "bend_std--pkg_a"


def _warn_paths(app, recipe_path):
    return [i.path for i in app.run_service.validate_recipe(recipe_path)]


def test_confirm_link_and_run(project):
    app = project.app()
    svc, files = app.bend_recipes, app.project_service._files  # noqa: SLF001
    assert "bend.recipe_unlinked" in _warn_paths(app, project.recipe_path)   # 미연결 = 경고만(실행 가능)
    r = confirm_bend_method(app)
    assert (r.recipe_id, r.method_id, r.package_id) == (COMBO, "bend_std", "pkg_a") and len(r.conditions) == 2
    assert svc.combo_status("bend_std", "pkg_a").state == "확정"
    again = svc.confirm_combo("bend_std", "pkg_a")                 # 같은 조건 → 같은 해시, 다시 쓰지 않음
    assert again.recipe_hash == r.recipe_hash and confirmed_hashes(files, COMBO) == (r.recipe_hash,)
    case = app.project_service.load().case("bend_a_front")
    assert (case.bend_recipe_id, case.bend_recipe_hash) == (COMBO, r.recipe_hash)
    assert case.condition_id == "bend_std:front"
    assert "bend.recipe_unlinked" not in _warn_paths(app, project.recipe_path)
    run_id = submit_and_run(app, project.recipe_path)
    assert str(app.run_service.status(run_id).status) in ("succeeded", "completed_with_warnings")


def test_hash_ignores_method_id_and_changes_with_conditions(project):
    app = project.app()
    svc, links, files = app.bend_recipes, app.recipe_links, app.project_service._files  # noqa: SLF001
    for mid in ("bend_a", "bend_b"):
        links.save_method("bend", replace(BEND_METHOD, method_id=mid, applies_to=("pkg_a",)))
    a, b = svc.confirm_combo("bend_a", "pkg_a"), svc.confirm_combo("bend_b", "pkg_a")
    assert a.recipe_hash == b.recipe_hash and a.recipe_id != b.recipe_id
    m = svc.method("bend_a")
    links.save_method("bend", replace(m, conditions=(replace(m.conditions[0], span_offset_mm=0.5),)
                                      + m.conditions[1:]))
    assert svc.combo_status("bend_a", "pkg_a").state == "재확정 필요"
    c2 = svc.confirm_combo("bend_a", "pkg_a")
    assert c2.recipe_hash != a.recipe_hash and confirmed_hashes(files, "bend_a--pkg_a") == (a.recipe_hash,
                                                                                              c2.recipe_hash)


def test_changed_condition_blocks_recipe_run_but_not_model_only(project):
    app = project.app()
    ps = app.project_service
    confirm_bend_method(app)
    c = ps.load().case("bend_a_front")
    ps.update_case(replace(c, span_offset_mm=0.5))
    issues = app.run_service.validate_recipe(project.recipe_path)
    bad = [i for i in issues if i.path == "cases.bend_a_front.bend_recipe" and i.severity != "warning"]
    assert bad and "다시 확정" in bad[0].message
    plan = app.run_service.compile_models(project.recipe_path, ("bend_a_front",))   # [모델 생성]은 막지 않는다
    assert plan.mode == "model_only"


def test_tampered_snapshot_and_bad_link(project):
    app = project.app()
    r = confirm_bend_method(app)
    with pytest.raises(MatfitError) as e:
        app.project_service.link_recipe("bend", ("impact_a_30",), COMBO)
    assert e.value.code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError) as e:
        app.bend_recipes.confirm_combo("bend_x", "pkg_a")
    assert e.value.code == ErrorCode.NOT_FOUND
    p = project.root / snapshot_path(COMBO, r.recipe_hash)
    data = json.loads(p.read_text(encoding="utf-8"))
    data["mesh_spec_hash"] = "0" * 64
    p.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(MatfitError) as e:
        load_bend_recipe(app.project_service._files, COMBO, r.recipe_hash)
    assert e.value.code == ErrorCode.HASH_MISMATCH


def test_loader_rejects_v1_snapshot(project):
    """엄격한 판독(§1.2): method_id 없는 확정본(v1) → INVALID_STATE, 컴파일은 그 케이스를 오류로 막는다."""
    app = project.app()
    r = confirm_bend_method(app)
    files = app.project_service._files  # noqa: SLF001
    p = project.root / snapshot_path(COMBO, r.recipe_hash)
    (p.parent.parent / "confirmed.json").unlink()            # 기록 sha 없이 recipe.json 내용만 본다
    data = json.loads(p.read_text(encoding="utf-8"))
    data.pop("method_id")
    p.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(MatfitError) as e:
        load_bend_recipe(files, COMBO, r.recipe_hash)
    assert e.value.code == ErrorCode.INVALID_STATE and "PKG별 확정 모델이 아니다(v1 확정 모델)" in e.value.message
    bad = [i for i in app.run_service.validate_recipe(project.recipe_path)
           if i.path == "cases.bend_a_front.bend_recipe" and i.severity == "error"]
    assert bad and "v1 확정 모델" in bad[0].message


def test_unlink_and_old_projects_unchanged(project):
    app = project.app()
    ps = app.project_service
    before = (project.root / "project.json").read_bytes() if (project.root / "project.json").exists() else None
    confirm_bend_method(app)
    assert ps.load().case("bend_a_front").bend_recipe_id == COMBO
    ps.link_recipe("bend", BENDS, None)
    c = ps.load().case("bend_a_front")
    assert c.bend_recipe_id is None and c.bend_recipe_hash is None
    if before is not None:   # 미연결 케이스는 저장 형식이 예전 그대로(기본값 생략)
        assert b"bend_recipe" not in (project.root / "project.json").read_bytes()
