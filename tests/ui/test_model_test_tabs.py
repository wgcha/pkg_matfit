"""2. 모델 하위 탭 = 프로젝트에 든 시험만(없는 시험은 숨김) + [+ 시험]으로 켜기."""
from __future__ import annotations

import json

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.project_service import infer_tests
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from tests.fixtures.make_project import FakeClock, Sleeper


def _app(tmp_path, template_id):
    app = build_app(tmp_path / template_id, "mock_test",
                    AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    pt.create_project(app.project_service, template_id, "demo", "Demo", profile="mock_test")
    return app


def _visible(page):
    t = page.sub_tabs
    return [t.tabText(i) for i in range(t.count()) if t.isTabVisible(i)]


def test_infer_tests_from_cases_and_recipes(tmp_path):
    m = _app(tmp_path, "bending_3point").project_service.load()
    assert infer_tests(m) == ("bending",)
    assert infer_tests(m, ["stages:\n  - id: x\n    test: impact.chit@1\n"]) == ("bending", "impact")
    empty = type(m).__new__(type(m))
    object.__setattr__(empty, "cases", ())
    object.__setattr__(empty, "enabled_tests", ())
    assert infer_tests(empty) == ("bending", "impact")      # 알 수 없는(빈) 프로젝트는 전부 보인다


def test_template_decides_visible_tabs(tmp_path):
    expect = {"standard_2stage": ("bending", "impact"), "bending_3point": ("bending",),
              "chit_impact": ("impact",)}
    for tid, tests in expect.items():
        assert _app(tmp_path, tid).project_service.project_tests() == tests, tid


def test_bending_project_hides_impact_and_plus_enables_it(tmp_path, make_window):
    app = _app(tmp_path, "bending_3point")
    page = make_window(app).pages["model"]
    assert _visible(page) == ["PKG", "3점굽힘"]
    assert page.test_tabs.button.isVisibleTo(page)
    assert [a.text() for a in page.test_tabs.menu.actions()] == ["소형충격"]
    page.test_tabs.menu.actions()[0].trigger()
    assert _visible(page) == ["PKG", "3점굽힘", "소형충격"]
    assert page.sub_tabs.currentIndex() == page.impact_tab_index
    assert not page.test_tabs.button.isVisibleTo(page)       # 더 켤 시험이 없으면 버튼도 숨김
    assert app.project_service.load().enabled_tests == ("impact",)
    page.reload_project()                                    # 다시 읽어도 유지
    assert _visible(page) == ["PKG", "3점굽힘", "소형충격"]


def test_old_project_without_field_keeps_its_tests(tmp_path, make_window, project):
    """예전 project.json(enabled_tests 없음)은 그대로 읽히고, 든 시험대로 탭이 보인다."""
    app = project.app()
    raw = json.loads((app.project_service._files.root / "project.json").read_text(encoding="utf-8"))
    assert "enabled_tests" not in raw
    page = make_window(app).pages["model"]
    assert set(_visible(page)) >= {"PKG"} and len(_visible(page)) >= 2
