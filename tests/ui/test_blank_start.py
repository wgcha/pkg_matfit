"""빈 프로젝트에서 시작하기: 2번 탭의 시험 고르기 칸·[+ 시험]이 시편과 표준 시험 레시피를 함께 만들고, 바로 확정할 수 있다. 잘못 더한
시험은 같은 메뉴에서 뺀다."""
from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path

import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui.main_window import MainWindow
from tests.fixtures.chit_project import chit_truth_curve
from tests.fixtures.make_project import FakeClock, Sleeper, truth_curve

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


def _go(win, key):  # noqa: ANN001, ANN202
    win.tabs.setCurrentWidget(win.pages[key])
    return win.pages[key]


def _confirm_and_load(page, key, pump):  # noqa: ANN001
    panel = page.test_panels[key]
    panel.confirm_btn.click()
    assert pump(lambda: not panel.task_busy(), 60), panel.message.text()
    panel.show_tab("loads")
    panel.loads.add_btn.click()


def test_from_a_blank_project_to_a_finished_run(tmp_path, make_window, pump):
    """이름과 위치만으로 만든 프로젝트를 화면의 단추만으로 3점굽힘 → 소형충격 두 단계 실행까지 끝낸다.
    파손 값을 빠뜨리면 실행 전 검사가 알려 준다."""
    start = MainWindow(_open(tmp_path / "start"), poll_interval_ms=50, app_factory=_open)
    env = start.pages["env"]
    env.new_location.setText(str(tmp_path / "work"))
    env.new_id.setText("demo_pkg")
    env.profile_combo.setCurrentText("mock_test")
    root = env.create_project()
    assert root is not None, env.new_message.text()
    start.close()

    app = _open(Path(root))
    ps = app.project_service
    win = make_window(app)
    page = win.pages["model"]
    assert win.tabs.currentWidget() is page            # 할 일이 있는 2번 탭에서 연다

    # 2번 탭: 시험을 더하고 → 확정 → 하중, 재료 값
    page.test_tabs.choices["bending"].click()
    _confirm_and_load(page, "bending", pump)
    _pick(page, LABELS["impact"])
    _confirm_and_load(page, "impact", pump)
    table = page.material_table
    for (mat, param), text in {("die", "rho"): "2.33", ("die", "nu"): "0.28", ("die", "static_e"): "130000",
                               ("emc", "rho"): "2", ("emc", "nu"): "0.3", ("emc", "static_e"): "20000"}.items():
        table.set_value(mat, param, text)
    assert page.save_package(), page.pkg_message.text()

    # 3번 탭: Mock 참값으로 만든 CSV 등록
    m = ps.load()
    bend, chit = m.cases
    static = m.baseline.merged(ParameterSet.of({"emc.tens_strain": 0.03, "die.static_e": 1.4e5, "emc.static_e": 2.2e4}))
    rig = app.rig_recipes.confirmed(chit.test_recipe_id, chit.test_recipe_hash)
    curves = {bend.case_id: ("displacement (mm)", truth_curve(app, m.packages[0], replace(bend, bend_recipe_id=None, bend_recipe_hash=None), static)),
              chit.case_id: ("time (s)", chit_truth_curve(app, chit, rig, static.merged(ParameterSet.of({"emc.dynamic_e": 3e4}))))}
    data = _go(win, "data")
    for case_id, (x_head, c) in curves.items():
        csv = tmp_path / f"{case_id}.csv"
        csv.write_text(f"{x_head},force (N)\n" + "".join(f"{x:.9g},{y:.9g}\n" for x, y in zip(c.x, c.y)), encoding="utf-8")
        data.select_case(case_id)
        data.path_edit.setText(str(csv))
        data.path_edit.editingFinished.emit()
        data.import_btn.click()
        assert ps.load().case(case_id).dataset_id, data.message.text()

    # 4번 탭: 단추 하나로 두 단계가 이어진다
    stage = _go(win, "stage")
    stage.add_btn.click()
    first, second = stage.model.rows
    assert (first.test, first.cases, first.material_keys) == ("bending.3point@1", (bend.case_id,), ("die.static_e", "emc.static_e"))
    assert (second.test, second.cases, second.material_keys) == ("impact.chit@1", (chit.case_id,), ("emc.dynamic_e",))
    assert second.lock_from == f"{first.stage_id}.{first.lock_output}"
    stage.save_btn.click()
    assert first.goal.key == "slope"                                  # 탄성계수만 찾으면 기울기만 견준다 — 파손값이 없어도 점수가 나온다
    assert stage.issue_table.rowCount() == 0, stage.issue_table.item(0, 1).text()
    first.set_goal("full")
    stage.save_btn.click()
    notes = [stage.issue_table.item(r, 1).text() for r in range(stage.issue_table.rowCount())]
    assert len(notes) == 1 and "인장 파단변형률" in notes[0]          # 파손까지 맞추려면 이대로는 모든 후보가 계산 못 함으로 끝난다
    first.set_goal("slope")
    table.set_value("emc", "tens_strain", "0.03")
    assert page.save_package(), page.pkg_message.text()
    stage.save_btn.click()
    assert stage.issue_table.rowCount() == 0, stage.issue_table.item(0, 1).text()

    # 5번 탭
    stage.run_btn.click()
    run_id = win.pages["auto"].panel.run_id
    assert run_id, stage.message.text()
    worker = threading.Thread(target=app.worker.run_once, daemon=True)
    worker.start()
    assert pump(lambda: not worker.is_alive(), 100)
    assert app.run_service.status(run_id).status == "succeeded"


@pytest.mark.parametrize("key", TABS)
def test_example_loads_lead_to_a_checked_plan(blank, make_window, pump, key):
    """시험 파일이 없어도: 시험을 더하고 확정한 뒤 [예제 하중 추가], 4번 탭 [+ 단계 추가]와 [저장]이면 검사를 통과한 계획이 된다."""
    win = make_window(blank)
    page = win.pages["model"]
    page.test_tabs.choices[key].click()
    panel = page.test_panels[key]
    panel.confirm_btn.click()
    assert pump(lambda: not panel.task_busy(), 60), panel.message.text()
    panel.show_tab("loads")
    panel.loads.example_btn.click()
    assert blank.project_service.load().cases, panel.load_message.text()
    stage = _go(win, "stage")
    stage.add_btn.click()
    assert stage.model.rows and all(r.cases and r.material_keys for r in stage.model.rows), stage.message.text()
    stage.profile_combo.setCurrentIndex(stage.profile_combo.findData("mock_test"))        # 가상 데이터는 가상 솔버로만 맞춘다
    stage.save_btn.click()
    notes = [stage.issue_table.item(r, 1).text() for r in range(stage.issue_table.rowCount())]
    assert stage.verdict.text() == "검사 통과", notes
    assert not [n for n in notes if "점수를 내지 못하고" in n]
