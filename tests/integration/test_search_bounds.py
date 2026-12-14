"""stage14: 탐색 범위 = 초기값 기준 자동(사용자 지정 우선), 예전 프로젝트 이관, 계획·리포트 기록."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.recipe_compiler import RecipeCompiler
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.files.recipe_io import load_recipe_text
from tests.fixtures.make_project import SEARCH_BOUNDS, make_project, recipe_text, submit_and_run


def _plan(fx):
    app = fx.app()
    catalog = FileProfileCatalog(fx.root)
    c = RecipeCompiler(app.registry, app.project_service.load(), catalog, LocalProjectFiles(fx.root))
    return c.compile(load_recipe_text(recipe_text(budgets=(4, 3)), "yaml"), catalog.execution("mock_test"),
                     recipe_sha256="0" * 64)


def _search(plan):
    return {k: (lo, hi, x0, src) for st in plan.stages if st.search is not None for k, lo, hi, x0, src in
            zip(st.search.keys, st.search.lower, st.search.upper, st.search.initial, st.search.sources)}


def test_legacy_template_bounds_replaced_by_auto(tmp_path):
    fx = make_project(tmp_path, budgets=(4, 3))
    ps = fx.app().project_service
    ps.save(replace(ps.load(), bounds_auto=False))          # 예전 프로젝트: 템플릿 고정 범위
    assert ps.load().search_bounds == SEARCH_BOUNDS and ps.load().manual_bounds() == {}
    base = ps.load().baseline.as_dict()
    s = _search(_plan(fx))
    assert "emc.dynamic_e" in s and "emc.dynamic_e" not in base
    for k, (lo, hi, x0, src) in s.items():
        e0 = base[k] if k in base else base["emc.static_e"]    # 동적 E가 없으면 모델이 쓰는 정적 E에서
        assert src == "auto" and x0 == e0
        assert (lo, hi) == pytest.approx((e0 / 2, e0 * 2))
    # [PKG 저장](set_search_bounds)이 이관을 끝낸다: 고정 범위는 버리고 사용자 지정만
    m = ps.set_search_bounds([])
    assert m.bounds_auto and m.search_bounds == ()


def test_baseline_edit_moves_bounds_and_manual_is_kept(tmp_path):
    fx = make_project(tmp_path, budgets=(4, 3))
    ps = fx.app().project_service
    ps.set_search_bounds([("die.static_e", 1.0e5, 1.6e5)])
    ps.update_baseline({"emc.static_e": 3.0e4})
    s = _search(_plan(fx))
    assert s["emc.static_e"] == (1.5e4, 6.0e4, 3.0e4, "auto")
    assert s["die.static_e"][:2] == (1.0e5, 1.6e5) and s["die.static_e"][3] == "manual"
    o = {o.key: o for o in ps.fit_key_options("static")}
    assert (o["emc.static_e"].lower, o["emc.static_e"].upper, o["emc.static_e"].bounds_source) == \
        (1.5e4, 6.0e4, "auto")


def test_initial_outside_manual_bounds_blocks_compile(tmp_path):
    fx = make_project(tmp_path, budgets=(4, 3))
    ps = fx.app().project_service
    ps.set_search_bounds([("emc.static_e", 1.0e3, 5.0e3)])
    with pytest.raises(MatfitError) as e:
        _plan(fx)
    assert "초기값" in str(e.value) or any("초기값" in i.message for i in (e.value.issues or ()))


def test_new_template_has_no_fixed_bounds(tmp_path):
    from tests.fixtures.chit_project import make_chit_project
    app = make_chit_project(tmp_path / "c", datasets=False).app()
    m = app.project_service.load()
    assert m.bounds_auto and m.search_bounds == ()
    assert all(not t.search_bounds for t in pt.list_templates())


def test_run_records_and_report_show_bounds(tmp_path):
    fx = make_project(tmp_path, budgets=(4, 3))
    app = fx.app()
    rid = submit_and_run(app, fx.recipe_path)
    plan = json.loads((fx.root / "runs" / rid / "snapshot" / "plan.json").read_bytes())["plan"]
    sp = next(s["search"] for s in plan["stages"] if s.get("search"))
    assert sp["initial"] and sp["sources"] and sp["log_scale"]
    base = app.project_service.load().baseline.as_dict()
    assert sp["initial"] == [base[k] for k in sp["keys"]]
    html = (fx.root / "runs" / rid / "publish" / "report.html").read_text(encoding="utf-8")
    assert "탐색 범위" in html and "사용자 지정" in html
