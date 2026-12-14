"""PKG 형상 변경 → 확정 레시피 불일치 감지(stale_cases) · 재확정 · 케이스 이전(relink_stale). 옛 스냅샷은 불변."""
from __future__ import annotations

from dataclasses import replace

from ap_pkg_matfit.application import project_templates as pt
from tests.fixtures.chit_project import link_summary_rig, make_chit_project

BENDS = ("bend_a_front", "bend_a_rear")


def _thicker(app):
    ps = app.project_service
    pkg = ps.load().packages[0]
    la = pkg.layers[0]
    ps.update_package(replace(pkg, layers=(replace(la, thickness_mm=la.thickness_mm * 1.5),) + pkg.layers[1:]))


def test_bend_stale_after_pkg_change_and_reconfirm(project):
    app = project.app()
    svc, ps = app.bend_recipes, app.project_service
    r = svc.confirm("bend_std", project.recipe_path, BENDS)
    ps.link_bend_recipe(BENDS, "bend_std", r.recipe_hash)
    assert svc.stale_cases() == ()
    _thicker(app)
    assert set(svc.stale_cases()) == set(BENDS)
    r2 = svc.confirm("bend_std", project.recipe_path, BENDS)
    assert r2.recipe_hash != r.recipe_hash
    ps.link_bend_recipe(BENDS, "bend_std", r2.recipe_hash)
    assert svc.stale_cases() == ()
    assert svc.confirmed("bend_std", r.recipe_hash).recipe_hash == r.recipe_hash      # 옛 확정본 그대로


def test_baseline_only_change_is_not_stale(project):
    app = project.app()
    svc, ps = app.bend_recipes, app.project_service
    r = svc.confirm("bend_std", project.recipe_path, BENDS)
    ps.link_bend_recipe(BENDS, "bend_std", r.recipe_hash)
    base = ps.load().baseline.as_dict()
    k = next(iter(base))
    ps.update_baseline({k: base[k] * 1.1}, ())
    assert svc.stale_cases() == ()


def test_chit_stale_and_relink(tmp_path):
    app = make_chit_project(tmp_path, datasets=False).app()
    r = link_summary_rig(app)
    rr = app.rig_recipes
    assert rr.stale_cases() == () and not rr.package_changed(r)
    _thicker(app)
    assert set(rr.stale_cases()) == set(pt.CHIT_CASE_IDS) and rr.package_changed(r)
    assert rr.relink_to(r) == ()                       # 옛 확정본으로는 옮기지 않는다
    r2 = rr.confirm(r.recipe_id)
    assert r2.recipe_hash != r.recipe_hash and not rr.package_changed(r2)
    assert set(rr.relink_to(r2)) == set(pt.CHIT_CASE_IDS)
    assert rr.stale_cases() == ()
    for c in app.project_service.load().cases:
        if c.case_id in pt.CHIT_CASE_IDS:
            assert c.test_recipe_hash == r2.recipe_hash
    assert rr.confirmed(r.recipe_id, r.recipe_hash).recipe_hash == r.recipe_hash


def test_bend_condition_change_is_stale(project):
    app = project.app()
    svc, ps = app.bend_recipes, app.project_service
    r = svc.confirm("bend_std", project.recipe_path, BENDS)
    ps.link_bend_recipe(BENDS, "bend_std", r.recipe_hash)
    c = ps.load().case("bend_a_front")
    ps.update_case(replace(c, span_offset_mm=0.5))
    assert set(svc.stale()) == {"bend_a_front"} and "조건" in svc.stale()["bend_a_front"]


def test_chit_value_change_reconfirm_relinks(tmp_path):
    app = make_chit_project(tmp_path, datasets=False).app()
    r = link_summary_rig(app)
    rr = app.rig_recipes
    from ap_pkg_matfit.domain.chit_spec import RigRecipeDraft
    try:
        d = rr.draft(r.recipe_id)
    except Exception:  # noqa: BLE001
        d = RigRecipeDraft(r.recipe_id, r.rig, r.package.package_id, r.chit)
    tip = d.chit.tip
    rr.save_draft(replace(d, chit=replace(d.chit, tip=replace(tip, length_mm=tip.length_mm + 1.0))))
    r2 = rr.confirm(r.recipe_id)
    assert r2.recipe_hash != r.recipe_hash
    assert set(rr.relink_to(r2)) == set(pt.CHIT_CASE_IDS)
