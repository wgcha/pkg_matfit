"""PKG 형상 변경 → 조합 확정본 불일치 감지(stale_cases) · 조합 재확정 · 케이스 이전. 옛 스냅샷은 불변(단계 18 조합 API)."""
from __future__ import annotations

from dataclasses import replace

from ap_pkg_matfit.application import project_templates as pt
from tests.fixtures.chit_project import link_summary_method, make_chit_project
from tests.fixtures.combo_project import confirm_bend_method

BENDS = ("bend_a_front", "bend_a_rear")
COMBO = "bend_std--pkg_a"


def _thicker(app):
    ps = app.project_service
    pkg = ps.load().packages[0]
    la = pkg.layers[0]
    ps.update_package(replace(pkg, layers=(replace(la, thickness_mm=la.thickness_mm * 1.5),) + pkg.layers[1:]))


def _linked(app, case_ids):
    return {(c.bend_recipe_id or c.test_recipe_id, c.bend_recipe_hash or c.test_recipe_hash)
            for c in app.project_service.load().cases if c.case_id in case_ids}


def test_bend_stale_after_pkg_change_and_reconfirm(project):
    app = project.app()
    svc, links = app.bend_recipes, app.recipe_links
    r = confirm_bend_method(app)
    assert links.stale_cases() == ()
    _thicker(app)
    assert set(links.stale_cases()) == set(BENDS)
    assert links.combo_status("bend", "bend_std", "pkg_a").state == "재확정 필요"
    (res,) = links.confirm_combos("bend", "bend_std", ["pkg_a"])
    assert res.error is None and res.snapshot.recipe_hash != r.recipe_hash and set(res.linked) == set(BENDS)
    assert links.stale_cases() == () and _linked(app, BENDS) == {(COMBO, res.snapshot.recipe_hash)}
    assert svc.confirmed(COMBO, r.recipe_hash).recipe_hash == r.recipe_hash      # 옛 확정본 그대로


def test_baseline_only_change_is_not_stale(project):
    app = project.app()
    ps = app.project_service
    confirm_bend_method(app)
    base = ps.load().baseline.as_dict()
    k = next(iter(base))
    ps.update_baseline({k: base[k] * 1.1}, ())
    assert app.recipe_links.stale_cases() == ()
    assert app.recipe_links.combo_status("bend", "bend_std", "pkg_a").state == "확정"


def test_chit_stale_and_relink(tmp_path):
    app = make_chit_project(tmp_path, datasets=False).app()
    r = link_summary_method(app)
    rr, links = app.rig_recipes, app.recipe_links
    assert links.stale_cases("rig") == () and not rr.package_changed(r)
    _thicker(app)
    assert set(links.stale_cases("rig")) == set(pt.CHIT_CASE_IDS) and rr.package_changed(r)
    assert rr.autolink_combo(r) == ()                       # 옛 확정본으로는 옮기지 않는다
    (res,) = links.confirm_combos("rig", r.method_id, ["pkg_pop"])
    assert res.error is None and res.snapshot.recipe_hash != r.recipe_hash
    r2 = rr.confirmed(r.recipe_id, res.snapshot.recipe_hash)
    assert not rr.package_changed(r2) and set(res.linked) == set(pt.CHIT_CASE_IDS)
    assert links.stale_cases("rig") == ()
    assert _linked(app, pt.CHIT_CASE_IDS) == {(r.recipe_id, r2.recipe_hash)}
    assert rr.confirmed(r.recipe_id, r.recipe_hash).recipe_hash == r.recipe_hash


def test_bend_condition_change_is_stale(project):
    app = project.app()
    ps = app.project_service
    confirm_bend_method(app)
    c = ps.load().case("bend_a_front")
    ps.update_case(replace(c, span_offset_mm=0.5))
    stale = app.recipe_links.stale("bend")
    assert set(stale) == {"bend_a_front"} and "조건" in stale["bend_a_front"]


def test_chit_value_change_reconfirm_relinks(tmp_path):
    app = make_chit_project(tmp_path, datasets=False).app()
    r = link_summary_method(app)
    rr, links = app.rig_recipes, app.recipe_links
    m = rr.method(r.method_id)
    tip = m.chit.tip
    links.save_method("rig", replace(m, chit=replace(m.chit, tip=replace(tip, length_mm=tip.length_mm + 1.0))))
    assert links.combo_status("rig", r.method_id, "pkg_pop").state == "재확정 필요"
    (res,) = links.confirm_combos("rig", r.method_id, ["pkg_pop"])
    assert res.error is None and res.snapshot.recipe_hash != r.recipe_hash
    assert set(res.linked) == set(pt.CHIT_CASE_IDS)
    assert _linked(app, pt.CHIT_CASE_IDS) == {(r.recipe_id, res.snapshot.recipe_hash)}


def test_bend_plan_package_differs_from_recipe_package_issue76(project):
    """이슈 76(굽힘): 계획 PKG가 조합 PKG와 다른 ID면 '재확정'이 아니라 계획 PKG를 바꾸라고 안내한다."""
    app = project.app()
    ps = app.project_service
    confirm_bend_method(app)
    pkg = ps.load().packages[0]
    la = pkg.layers[0]
    ps.update_package(replace(pkg, package_id="pkg_b",
                              layers=(replace(la, thickness_mm=la.thickness_mm * 1.5),) + pkg.layers[1:]))
    text = (project.root / project.recipe_path).read_text(encoding="utf-8")
    assert f"package: {pkg.package_id}" in text
    rel = "recipes/plan_pkg_b.yaml"
    (project.root / rel).write_text(text.replace(f"package: {pkg.package_id}", "package: pkg_b"),
                                    encoding="utf-8", newline="\n")
    errs = {i.path: i.message for i in app.run_service.validate_recipe(rel, None)
            if i.severity == "error" and i.path.endswith(".bend_recipe")}
    assert set(errs) == {f"cases.{c}.bend_recipe" for c in BENDS}
    for m in errs.values():
        assert f"{pkg.package_id}로 확정" in m and "pkg_b" in m and "다시 확정" not in m
    assert app.recipe_links.plan_package(BENDS).package_id == pkg.package_id
