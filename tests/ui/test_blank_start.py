"""빈 프로젝트에서 시작하기: 2번 탭의 시험 고르기 칸·[+ 시험]이 시편과 표준 시험 레시피를 함께 만들고, 바로 확정할 수 있다. 잘못 더한
시험은 같은 메뉴에서 뺀다."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from tests.fixtures.make_project import FakeClock, Sleeper

TABS = [key for key, _label in TEST_KINDS.model_tabs()]
LABELS = dict(TEST_KINDS.model_tabs())
# 시험 탭 → (만드는 시험 레시피, 처음 켜는 대상)
MADE = {"bending": ("bend3_std", ("pkg_a",)), "impact": ("comp_rear", ("pkg_a",)),
        "tape": ("tape_static_std", ("dcb", "enf")), "tape_impact": ("tape_impact_std", ("dupont",)),
        "tape_shear": ("tape_shear_std", ("dupont_shear",)), "compression": ("compression_std", ("cyl",))}


def _open(root):  # noqa: ANN001, ANN202
    return build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))


@pytest.fixture
def blank(tmp_path):
    app = _open(tmp_path / "blank")
    app.project_service.init_project("blank", "Blank")
    return app


def _visible(page):
    t = page.sub_tabs
    return [t.tabText(i) for i in range(t.count()) if t.isTabVisible(i)]


def _menu(page):
    return [a.text() for a in page.test_tabs.menu.actions() if not a.isSeparator()]


def _pick(page, text):
    next(a for a in page.test_tabs.menu.actions() if a.text() == text).trigger()


def _kind(key):
    return TEST_KINDS.first_recipe(key).recipe_link


def test_a_blank_project_asks_which_test(blank, make_window):
    page = make_window(blank).pages["model"]
    assert _visible(page) == ["시편 설계"] and page.test_tabs.chooser.isVisibleTo(page)
    assert [b.text() for b in page.test_tabs.choices.values()] == list(LABELS.values()) == _menu(page)
    page.test_tabs.choices["bending"].click()
    assert _visible(page) == ["시편 설계", "3점굽힘"] and page.sub_tabs.currentIndex() == page.tab_index["bending"]
    assert not page.test_tabs.chooser.isVisibleTo(page)


@pytest.mark.parametrize("key", TABS)
def test_a_new_test_can_be_confirmed_right_away(blank, make_window, pump, key):
    """빈 프로젝트에 시험 하나를 더하면 시편과 시험 레시피가 있고, [시험 레시피 확정]이 바로 된다. 케이스는 사람이 만든다."""
    page = make_window(blank).pages["model"]
    page.test_tabs.choices[key].click()
    panel, (recipe, targets) = page.test_panels[key], MADE[key]
    assert (panel.method_id, tuple(panel.method().applies_to)) == (recipe, targets), panel.message.text()
    assert recipe in panel.message.text() and "[시험 레시피 확정]" in panel.message.text()
    assert not blank.project_service.load().cases
    assert panel.confirm_btn.isEnabled()
    panel.confirm_btn.click()
    assert pump(lambda: not panel.task_busy(), 60)
    states = {st.package_id: st.state for st in blank.recipe_links.combo_table(_kind(key))}
    assert states == dict.fromkeys(targets, "확정"), panel.message.text()


@pytest.mark.parametrize("template,key", [("bending_3point", "bending"), ("chit_impact", "impact")])
def test_the_first_recipe_is_the_template_recipe(tmp_path, blank, make_window, template, key):
    """[+ 시험]이 만드는 시험 레시피의 값 = 예전 출발점 템플릿의 시험 레시피."""
    page = make_window(blank).pages["model"]
    page.test_tabs.enable(key)
    old = _open(tmp_path / template)
    pt.create_project(old.project_service, template, "demo", "Demo", profile="mock_test", links=old.recipe_links)
    service = old.recipe_links.service(_kind(key))
    (method,) = [service.method(mid) for mid in service.methods()]
    new = page.test_panels[key].method()
    for name in type(new).__slots__ if hasattr(type(new), "__slots__") else vars(new):
        if name not in ("method_id", "applies_to", "library_ref", "note"):
            assert getattr(new, name) == getattr(method, name), name


def test_a_test_with_a_recipe_keeps_it(tmp_path, make_window):
    """시험 레시피가 이미 있으면 더하지 않는다. 시험 레시피만 있는 시험의 탭은 그대로 보인다."""
    app = _open(tmp_path / "p")
    app.project_service.init_project("p", "P")
    page = make_window(app).pages["model"]
    page.test_tabs.enable("compression")
    app.project_service.disable_test("compression")                       # 시험 레시피만 남은 프로젝트
    page.reload_project()
    assert _visible(page) == ["시편 설계", "압축"]
    page.test_tabs.enable("compression")
    assert app.recipe_links.service("compression").methods() == ("compression_std",)


def test_a_test_added_by_mistake_can_be_removed(blank, make_window):
    win = make_window(blank)
    page = win.pages["model"]
    page.test_tabs.enable("bending")
    page.test_tabs.enable("compression")
    assert _menu(page)[-2:] == ["3점굽힘 빼기", "압축 빼기"]
    asked = []
    page.confirm_remove = lambda text: asked.append(text) or False
    _pick(page, "압축 빼기")
    assert "compression_std" in asked[0] and "시편은 남습니다" in asked[0] and "압축" in _visible(page)     # 아니요
    page.confirm_remove = lambda _text: True
    page.test_panels["compression"].method_editor.edited.emit()            # 고치던 폼이 지운 시험 레시피를 되살리지 않는다
    _pick(page, "압축 빼기")
    m = blank.project_service.load()
    assert _visible(page) == ["시편 설계", "3점굽힘"] and m.enabled_tests == ("bending",)
    assert blank.recipe_links.service("compression").methods() == ()
    assert [p.package_id for p in m.packages] == ["pkg_a", "cyl"] and "뺐습니다" in win.statusBar().currentMessage()
    page.test_tabs.enable("compression")                                   # 다시 더하면 남은 시편을 쓴다
    assert tuple(page.test_panels["compression"].method().applies_to) == ("cyl",)
    assert [p.package_id for p in blank.project_service.load().packages] == ["pkg_a", "cyl"]
    _pick(page, "압축 빼기")
    _pick(page, "3점굽힘 빼기")
    assert _visible(page) == ["시편 설계"] and page.test_tabs.chooser.isVisibleTo(page)


def test_a_test_with_cases_or_stages_stays(tmp_path, make_window):
    app = _open(tmp_path / "p")
    pt.create_project(app.project_service, "bending_3point", "demo", "Demo", profile="mock_test", links=app.recipe_links)
    page = make_window(app).pages["model"]
    assert not [t for t in _menu(page) if t.endswith("빼기")]
    page.confirm_remove = lambda _text: True
    page.test_tabs.disable("bending")                                      # 메뉴가 열린 사이 케이스가 생겼을 때
    assert "3점굽힘" in _visible(page) and app.recipe_links.service("bend").methods() == ("bend_std",)
    case_ids = [c.case_id for c in app.project_service.load().cases]
    for cid in case_ids:
        app.project_service.delete_case(cid)
    page.reload_project()
    assert not [t for t in _menu(page) if t.endswith("빼기")]              # 계획 파일의 단계가 아직 쓴다


def test_a_recipe_that_can_not_be_made_is_told(blank, make_window, monkeypatch):
    page = make_window(blank).pages["model"]

    def refuse(*_a, **_k):  # noqa: ANN202
        raise OSError("disk")
    monkeypatch.setattr(blank.recipe_library, "load", refuse)
    page.test_tabs.enable("bending")
    panel = page.test_panels["bending"]
    assert "만들지 못했습니다" in panel.message.text() and panel.method_id is None and panel.new_btn.isEnabled()
    assert _visible(page) == ["시편 설계", "3점굽힘"]
