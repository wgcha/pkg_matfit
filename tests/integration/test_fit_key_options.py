"""피팅 키 후보 = PKG 재료 × 재료 모델 전체 파라미터(시험 무관), 재료 모델·재료 키 변경 즉시 갱신, CHIT 자동 연결."""
from __future__ import annotations

from dataclasses import replace

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.ui.fit_keys import identifiability_warning, suggest_keys
from tests.fixtures.chit_project import link_summary_method, make_chit_project


def _opts(app, role="static"):
    return {o.key: o for o in app.project_service.fit_key_options(role)}


def test_all_model_parameters_listed_independent_of_tests(project):
    app = project.app()
    o = _opts(app)
    mats = {la.material for p in app.project_service.load().packages for la in p.layers}
    for m in mats:
        for n in ("static_e", "sigma_y", "etan", "dynamic_e", "rho", "swift_k"):
            assert f"{m}.{n}" in o
    assert o["emc.static_e"].enabled
    assert not o["emc.dynamic_e"].enabled and "동적" in o["emc.dynamic_e"].reason
    assert not o["emc.rho"].enabled and "고정" in o["emc.rho"].reason
    assert _opts(app, "dynamic")["emc.dynamic_e"].enabled


def test_options_follow_material_model_and_key_changes(project):
    app = project.app()
    ps = app.project_service
    pkg = ps.load().packages[0]
    ps.update_package(replace(pkg, layers=tuple(replace(la, material_model="elastic") if la.material == "emc" else la
                                                for la in pkg.layers)))
    assert "탄성" in _opts(app)["emc.static_e"].reason
    pkg = ps.load().packages[0]
    ps.update_package(replace(pkg, layers=tuple(replace(la, material="mold", material_model="plastic")
                                                if la.material == "emc" else la for la in pkg.layers)))
    o = _opts(app)
    assert "emc.static_e" not in o and o["mold.sigma_y"].enabled


def test_suggestion_and_warning_rules(project):
    app = project.app()
    s = suggest_keys("bending.3point@1", app.project_service.fit_key_options("static"))
    assert "emc.static_e" in s and not any(k.endswith(".dynamic_e") for k in s)
    d = suggest_keys("impact.chit@1", app.project_service.fit_key_options("dynamic"))
    assert "emc.dynamic_e" in d
    assert identifiability_warning("bending.3point@1", "emc.dynamic_e")
    assert identifiability_warning("bending.3point@1", "emc.sigma_y")
    assert not identifiability_warning("bending.3point@1", "emc.static_e")
    assert identifiability_warning("impact.chit@1", "emc.swift_k")


def test_chit_confirm_autolinks_unlinked_condition_cases(tmp_path):
    """조합 확정은 그 방법 조건의 미연결 CHIT 케이스를 확정본에 다시 연결한다(방향 = 방법 side)."""
    app = make_chit_project(tmp_path, datasets=False).app()
    r = link_summary_method(app)
    ps = app.project_service
    m = ps.load()
    m2 = replace(m, cases=tuple(replace(c, test_recipe_id=None, test_recipe_hash=None) if c.case_id in pt.CHIT_CASE_IDS
                                else c for c in m.cases))
    ps._mutate(lambda _m: m2)                                                      # noqa: SLF001 - 미연결 상태 만들기
    assert app.rig_recipes.autolink_combo(r) == pt.CHIT_CASE_IDS
    for cid in pt.CHIT_CASE_IDS:
        c = ps.load().case(cid)
        assert (c.test_recipe_id, c.test_recipe_hash, c.orientation) == (r.recipe_id, r.recipe_hash, r.chit.side)
