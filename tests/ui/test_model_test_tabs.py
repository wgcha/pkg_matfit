"""2. 모델 하위 탭 = 프로젝트에 든 시험만(없는 시험은 숨김) + [+ 시험]으로 켜기(쓸 시편이 없으면 처음 시편도 함께)."""
from __future__ import annotations

import json

import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.project_service import infer_tests
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.ui.pages.model_page import SIDES
from tests.fixtures.make_project import FakeClock, Sleeper


def _app(tmp_path, template_id):
    app = build_app(tmp_path / template_id, "mock_test",
                    AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    pt.create_project(app.project_service, template_id, "demo", "Demo", profile="mock_test", links=app.recipe_links)
    return app


def _visible(page):
    t = page.sub_tabs
    return [t.tabText(i) for i in range(t.count()) if t.isTabVisible(i)]


def _offers(page) -> list[str]:
    """[+ 시험] 메뉴의 항목(더할 시험, 뺄 시험. 구분선 제외)."""
    return [a.text() for a in page.test_tabs.menu.actions() if not a.isSeparator()]


def test_infer_tests_from_cases_and_recipes(tmp_path):
    m = _app(tmp_path, "bending_3point").project_service.load()
    assert infer_tests(m) == ("bending",)
    assert infer_tests(m, ["stages:\n  - id: x\n    test: impact.chit@1\n"]) == ("bending", "impact")
    empty = type(m).__new__(type(m))
    object.__setattr__(empty, "cases", ())
    object.__setattr__(empty, "enabled_tests", ())
    assert infer_tests(empty) == ()                          # 새 프로젝트: 화면이 어떤 시험을 할지 묻는다
    assert infer_tests(empty, recipe_tabs=("impact",)) == ("impact",)                       # 시험 레시피만 있어도 그 시험은 보인다
    unknown = infer_tests(empty, ["stages:\n  - id: x\n    test: foo@1\n"])
    assert unknown == ("bending", "impact", "tape", "tape_impact", "tape_shear", "compression")   # 모르는 시험뿐이면 전부 보인다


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
    assert _offers(page) == ["소형충격", "테이프 정적", "테이프 고속", "테이프 고속 전단", "압축"]     # 케이스가 있는 굽힘은 뺄 수 없다
    page.test_tabs.menu.actions()[0].trigger()
    assert _visible(page) == ["시편 설계", "3점굽힘", "소형충격"]
    assert page.sub_tabs.currentIndex() == page.impact_tab_index
    assert app.project_service.load().enabled_tests == ("impact",)
    page.reload_project()                                    # 다시 읽어도 유지
    assert _visible(page) == ["시편 설계", "3점굽힘", "소형충격"]
    page.test_tabs.menu.actions()[0].trigger()
    page.test_tabs.menu.actions()[0].trigger()
    assert _visible(page) == ["시편 설계", "3점굽힘", "소형충격", "테이프 정적", "테이프 고속"]
    assert _offers(page) == ["테이프 고속 전단", "압축", "소형충격 빼기", "테이프 정적 빼기", "테이프 고속 빼기"]
    page.test_tabs.menu.actions()[0].trigger()
    page.test_tabs.menu.actions()[0].trigger()
    assert _visible(page) == ["시편 설계", "3점굽힘", "소형충격", "테이프 정적", "테이프 고속", "테이프 고속 전단", "압축"]
    assert _offers(page) == ["소형충격 빼기", "테이프 정적 빼기", "테이프 고속 빼기", "테이프 고속 전단 빼기", "압축 빼기"]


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


# ------------------------------------------------------------------------------ [+ 시험]이 함께 만드는 처음 시편
ADDED = {"tape": ("tape", ["dcb", "enf"]), "tape_impact": ("tape", ["dupont"]), "tape_shear": ("tape", ["dupont_shear"]),
         "compression": ("compression", ["cyl"])}


def _ids(app):
    return [p.package_id for p in app.project_service.load().packages]


def _shown_sides(page):
    return [b.text() for b in page.side_buttons.values() if b.isVisibleTo(page)]


@pytest.mark.parametrize("key", list(ADDED))
def test_adding_a_test_adds_its_specimen(tmp_path, make_window, key):
    """PKG만 있는 프로젝트에 시험을 추가: 그 시험의 시편이 저장되고 시편 설계 탭에 열린다. 바로 시험 레시피의 대상이 된다."""
    app = _app(tmp_path, "bending_3point")
    win = make_window(app)
    page, (side, made) = win.pages["model"], ADDED[key]
    pkg = app.project_service.load().packages[0]
    assert _shown_sides(page) == []
    page.test_tabs.enable(key)
    assert page.sub_tabs.currentIndex() == page.tab_index[key]
    assert _ids(app) == [pkg.package_id, *made] and app.project_service.load().packages[0] == pkg
    assert ", ".join(made) in win.statusBar().currentMessage() and "[시편 저장]" in page.pkg_message.text()
    page.sub_tabs.setCurrentIndex(page.pkg_tab_index)
    assert _shown_sides(page) == ["PKG", SIDES[side]] and page.side_buttons[side].isChecked()
    editor = page.coupon_editor if side == "tape" else page.compression_editor
    assert editor.coupon_id == made[0] and not page.unsaved_package() and page.pkg_save_btn.isEnabled()
    panel = page.test_panels[key]
    panel.new_btn.click()
    assert list(panel.method().applies_to) == made, panel.message.text()
    assert page.save_package(), page.pkg_message.text()                  # 처음 재료 값은 사람이 저장할 때 들어간다
    assert _ids(app) == [pkg.package_id, *made]


def test_adding_a_pkg_test_to_a_specimen_project_adds_a_pkg(tmp_path, make_window):
    app = _app(tmp_path, "compression_static")
    page = make_window(app).pages["model"]
    page.test_tabs.enable("bending")
    assert _ids(app) == ["cyl_demo", "pkg_a"] and "PKG pkg_a" in page.pkg_message.text()
    assert page.side_buttons["pkg"].isChecked() and page.package_editor.package_id == "pkg_a"
    page.test_tabs.enable("impact")                                      # 이미 있는 PKG를 쓴다
    assert _ids(app) == ["cyl_demo", "pkg_a"]


def test_an_unsaved_edit_survives_adding_a_test(tmp_path, make_window):
    """저장 안 한 PKG 편집이 있으면 묻지도 버리지도 않는다. 만든 시편은 단추로 연다."""
    app = _app(tmp_path, "bending_3point")
    win = make_window(app)
    page = win.pages["model"]
    page.confirm_switch = lambda _to: pytest.fail("시험을 추가할 때는 묻지 않는다")
    page.package_editor.length_spin.setValue(9.0)
    page.test_tabs.enable("compression")
    assert _ids(app) == ["pkg_a", "cyl"] and "시편 cyl" in win.statusBar().currentMessage()
    page.sub_tabs.setCurrentIndex(page.pkg_tab_index)
    assert page.side_buttons["pkg"].isChecked() and page.unsaved_package() and page.package_editor.length_spin.value() == 9.0
    assert _shown_sides(page) == ["PKG", "압축 시편"]
    assert app.project_service.load().package("pkg_a").length_mm != 9.0
    assert page.save_package() and app.project_service.load().package("pkg_a").length_mm == 9.0


def test_a_project_that_already_added_the_test_can_reach_the_specimen(tmp_path, make_window):
    """시편을 만들지 않던 버전에서 시험만 추가해 둔 프로젝트: 열 때 아무것도 쓰지 않고, 시편 단추가 보여 만들 수 있다."""
    app = _app(tmp_path, "bending_3point")
    app.project_service.enable_test("compression")
    page = make_window(app).pages["model"]
    assert _ids(app) == ["pkg_a"] and _shown_sides(page) == ["PKG", "압축 시편"]
    page.side_buttons["compression"].click()
    page.compression_editor.new_btn.click()
    assert _ids(app) == ["pkg_a", "cyl"]


def test_a_specimen_that_can_not_be_saved_is_told(tmp_path, make_window, monkeypatch):
    """시편 저장이 거절돼도 시험은 켜지고 까닭을 알린다. 시험을 켜지 못하면 지금 탭에 그대로 있다."""
    app = _app(tmp_path, "bending_3point")
    win = make_window(app)
    page, ps = win.pages["model"], app.project_service

    def refuse(*_a, **_k):
        raise MatfitError(ErrorCode.CONFLICT, "다른 창이 저장하는 중입니다")
    monkeypatch.setattr(ps, "update_package", refuse)
    page.test_tabs.enable("compression")
    assert page.sub_tabs.currentIndex() == page.tab_index["compression"] and _ids(app) == ["pkg_a"]
    for text in (page.pkg_message.text(), win.statusBar().currentMessage()):
        assert "압축 시험에 쓸 시편을 만들지 못했습니다" in text and "다른 창이 저장하는 중입니다" in text
    monkeypatch.setattr(ps, "enable_test", refuse)
    page.test_tabs.enable("tape")
    assert page.sub_tabs.currentIndex() == page.tab_index["compression"] and "테이프 정적" not in _visible(page)
    assert "테이프 정적 시험을 추가하지 못했습니다" in win.statusBar().currentMessage()
