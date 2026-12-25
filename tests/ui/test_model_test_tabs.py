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
    pt.create_project(app.project_service, template_id, "demo", "Demo", profile="mock_test", links=app.recipe_links)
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
    assert infer_tests(empty) == ("bending", "impact", "tape", "tape_impact", "tape_shear", "compression")   # 알 수 없는(빈) 프로젝트는 전부 보인다


def test_template_decides_visible_tabs(tmp_path):
    expect = {"standard_2stage": ("bending", "impact"), "bending_3point": ("bending",),
              "chit_impact": ("impact",), "tape_static": ("tape",), "tape_static_fast": ("tape", "tape_impact"),
              "tape_fast": ("tape_impact",), "tape_fast_shear": ("tape_shear",),
              "compression_static": ("compression",)}
    assert set(expect) == set(pt.TEMPLATE_IDS)
    for tid, tests in expect.items():
        assert _app(tmp_path, tid).project_service.project_tests() == tests, tid


def test_bending_project_hides_impact_and_plus_enables_it(tmp_path, make_window):
    app = _app(tmp_path, "bending_3point")
    page = make_window(app).pages["model"]
    assert _visible(page) == ["시편 설계", "3점굽힘"]
    assert page.test_tabs.button.isVisibleTo(page)
    assert [a.text() for a in page.test_tabs.menu.actions()] == ["소형충격", "테이프 정적", "테이프 고속",
                                                                  "테이프 고속 전단", "압축"]
    page.test_tabs.menu.actions()[0].trigger()
    assert _visible(page) == ["시편 설계", "3점굽힘", "소형충격"]
    assert page.sub_tabs.currentIndex() == page.impact_tab_index
    assert app.project_service.load().enabled_tests == ("impact",)
    page.reload_project()                                    # 다시 읽어도 유지
    assert _visible(page) == ["시편 설계", "3점굽힘", "소형충격"]
    page.test_tabs.menu.actions()[0].trigger()
    page.test_tabs.menu.actions()[0].trigger()
    assert _visible(page) == ["시편 설계", "3점굽힘", "소형충격", "테이프 정적", "테이프 고속"]
    assert [a.text() for a in page.test_tabs.menu.actions()] == ["테이프 고속 전단", "압축"]
    page.test_tabs.menu.actions()[0].trigger()
    page.test_tabs.menu.actions()[0].trigger()
    assert _visible(page) == ["시편 설계", "3점굽힘", "소형충격", "테이프 정적", "테이프 고속", "테이프 고속 전단", "압축"]
    assert not page.test_tabs.button.isVisibleTo(page)       # 더 켤 시험이 없으면 버튼도 숨김


def test_tape_template_opens_with_its_own_tab(tmp_path, make_window):
    win = make_window(_app(tmp_path, "tape_static"))
    page = win.pages["model"]
    assert _visible(page) == ["시편 설계", "테이프 정적"]
    page.sub_tabs.setCurrentIndex(next(i for i in range(page.sub_tabs.count()) if page.sub_tabs.tabText(i) == "테이프 정적"))
    for key in win.pages:                                    # 모든 화면이 테이프뿐인 프로젝트를 읽는다
        getattr(win.pages[key], "reload_project", lambda: None)()


def test_shear_template_opens_with_its_own_tab(tmp_path, make_window, pump):
    """전단만 든 프로젝트에는 전단 탭만, 노멀만 든 프로젝트에는 노멀 탭만 보인다. 3번 표에서 시험 이름이 잘리지 않는다."""
    win = make_window(_app(tmp_path, "tape_fast_shear"))
    assert _visible(win.pages["model"]) == ["시편 설계", "테이프 고속 전단"]
    data = win.pages["data"]
    win.tabs.setCurrentWidget(data)
    win.resize(1280, 720)
    item, table = data.case_table.item(0, 1), data.case_table
    assert item.text() == "테이프 고속 전단"
    assert pump(lambda: table.columnWidth(1) >= table.fontMetrics().horizontalAdvance(item.text()) + 16, 10)
    assert _visible(make_window(_app(tmp_path, "tape_fast")).pages["model"]) == ["시편 설계", "테이프 고속"]


def test_old_project_without_field_keeps_its_tests(tmp_path, make_window, project):
    """예전 project.json(enabled_tests 없음)은 그대로 읽히고, 든 시험대로 탭이 보인다."""
    app = project.app()
    raw = json.loads((app.project_service._files.root / "project.json").read_text(encoding="utf-8"))
    assert "enabled_tests" not in raw
    page = make_window(app).pages["model"]
    assert set(_visible(page)) >= {"시편 설계"} and len(_visible(page)) >= 2


def test_jig_default_hint_comes_from_profile(project):
    """지그 0 = 프로필 기본값 안내: 시험 종류 설명서 칸 + 시험 플러그인 기본 지그 프로필 값(시험마다 다름)."""
    from ap_pkg_matfit.ui.pages.model_editors import JIG_ZERO_HINT, jig_default_hint, jig_groups

    ps = project.app().project_service
    assert ps.jig_defaults("bending.3point@1") == {"support_span_mm": 10.0, "support_radius_mm": 1.0,
                                                   "punch_radius_mm": 1.0}
    assert ps.jig_defaults("impact.chit@1") == {} and ps.jig_defaults("no.such@1") == {}
    groups = jig_groups(lambda t: t == "bending.3point@1")
    assert jig_default_hint(groups, ps.jig_defaults) == \
        "지그 값 0은 솔버 실행 설정 기본값(지지 스팬 10 mm · 지지 R 1 mm · 가압 R 1 mm)입니다."
    impact = jig_groups(lambda t: t == "impact.compact@1")
    text = jig_default_hint(impact, ps.jig_defaults)
    want = ps.jig_defaults("impact.compact@1")
    assert all(f"{v:g}" in text for v in want.values()) and "지지 스팬" in text and "충격체 반경 R" in text
    assert jig_default_hint(groups, None) == JIG_ZERO_HINT
