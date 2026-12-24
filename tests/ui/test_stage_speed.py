"""4. 해석 계획의 속도 고르기 칸(단계 28 §9.1): 고르면 단계 표가 바뀌고, 표를 고치면 칸이 따라가고, 뺀 단계는 되돌아온다. 자료는
템플릿 `tape_static_fast`의 예시 값이다."""
from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.speed_plan import NEED_SPEEDS, OWN_SPEED_NOTE
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TEST_KINDS
from ap_pkg_matfit.ui.pages import stage_page as SP
from tests.fixtures.make_project import FakeClock, Sleeper

PLAN = "recipes/tape_static_fast.yaml"
STATIC_KEYS, RATE_KEYS = ("tape.coh_t0", "tape.coh_g1c"), ("tape.coh_t1", "tape.coh_g1c_inf")
ONE_SPEED_NOTE = "이 속도의 곡선만으로 수직 강도와 파괴 에너지 값을 정합니다(속도 항 없음)"
RATES_NOTE = "앞 단계의 정적 값은 그대로 두고 속도에 따른 강도·파괴 에너지만 더 찾습니다"


def _open(root: Path):
    return build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    root = tmp_path_factory.mktemp("stage_speed") / "p"
    app = _open(root)
    pt.create_project(app.project_service, "tape_static_fast", "demo", "Demo", "mock_test", links=app.recipe_links)
    return root


@pytest.fixture
def app(made, tmp_path):
    return _open(Path(shutil.copytree(made, tmp_path / "p")))


def _loaded(make_window, app):
    win = make_window(app)
    page = win.pages["stage"]
    win.tabs.setCurrentWidget(page)
    page.picker.choose(PLAN)
    return win, page


def _pick(page, text):
    i = page.speed_combo.findText(text, Qt.MatchStartsWith)
    page.speed_combo.setCurrentIndex(i)
    page.speed_combo.activated.emit(i)
    assert page.speed_combo.currentText().startswith(text)


def _change_cases(app, change):
    ps = app.project_service
    m = ps.load()
    ps.save(replace(m, cases=tuple(change(c) for c in m.cases)))


def test_a_choice_rewrites_the_table_and_comes_back(app, make_window, pump):
    win, page = _loaded(make_window, app)
    before = page.model.to_recipe()
    assert page.speed_row.isVisible() and page.speed_combo.currentText() == "속도 항까지 · 2, 3 m/s"
    assert page.speed_note.text() == RATES_NOTE and page.verdict.text() == "검사 통과"
    win.resize(1280, 800)
    pump(lambda: False, 0.2)
    assert page.table.horizontalScrollBar().maximum() == page.table.verticalScrollBar().maximum() == 0       # 두 단계가 다 보인다
    _pick(page, "한 속도 카드 · 3 m/s")
    row, = page.model.rows
    assert (row.stage_id, row.cases, row.material_keys, row.lock_from) == ("fast_fit", ("frame_3",), STATIC_KEYS, "")
    assert page.table.rowCount() == 1 and page.table.item(0, SP.C_CASES).text() == "frame_3"
    assert page.message.text().startswith("계획에서 뺀 정적 단계: tape_fit. ") and page.verdict.text() == "저장 안 된 변경"
    assert page.speed_note.text() == ONE_SPEED_NOTE
    _pick(page, "한 속도 카드 · 2 m/s")
    _pick(page, "속도 항까지")
    assert page.model.to_recipe() == before and page.message.text().startswith("계획에 되돌린 정적 단계: tape_fit · 계획 대상")
    pump(lambda: False, 0.1)
    assert page.table.horizontalScrollBar().maximum() == 0


def test_the_combo_follows_the_table(app, make_window):
    _win, page = _loaded(make_window, app)
    page.set_lock_from(1, "")
    assert page.speed_combo.currentIndex() == -1 and page.speed_note.text() == OWN_SPEED_NOTE
    page.set_lock_from(1, "tape_fit.tape_properties")
    assert page.speed_combo.currentText().startswith("속도 항까지")
    page.table.selectRow(0)
    page.remove_stage()
    page.set_lock_from(0, "")
    assert page.speed_combo.currentIndex() == -1                                        # 두 속도를 한 단계에 섞었다
    page.apply_pick(0, ("frame_2",), STATIC_KEYS)
    assert page.speed_combo.currentText() == "한 속도 카드 · 2 m/s"


def test_after_a_save_the_static_stage_is_made_again(app, make_window):
    _win, page = _loaded(make_window, app)
    _pick(page, "한 속도 카드 · 3 m/s")
    assert page.save_and_validate(), page.result_label.text()
    _pick(page, "속도 항까지")
    base, fast = page.model.rows
    assert base.stage_id != "tape_fit" and (base.test, base.cases) == ("tape.static@1", ("dcb_1", "enf_1"))
    assert set(base.material_keys) == {*STATIC_KEYS, "tape.coh_s0", "tape.coh_g2c"} and base.max_evaluations == 40
    assert (fast.cases, fast.material_keys) == (("frame_2", "frame_3"), RATE_KEYS)
    assert page.save_and_validate(), page.result_label.text()


def test_without_static_data_the_slowest_speed_is_the_base(app, make_window):
    _change_cases(app, lambda c: replace(c, dataset_id=None) if c.test_id == "tape.static@1" else replace(c, role="fit"))
    _win, page = _loaded(make_window, app)
    _pick(page, "한 속도 카드 · 3 m/s")
    page._speed_removed = ()                                                            # noqa: SLF001 - 정적 단계가 없던 계획처럼
    start = page.model.to_recipe()
    _pick(page, "속도 항까지 · 1, 2, 3 m/s")
    base, fast = page.model.rows
    assert (base.test, base.cases, base.material_keys) == ("tape.impact@1", ("frame_1",), STATIC_KEYS)
    assert (fast.cases, fast.material_keys, fast.lock_from) == (("frame_2", "frame_3"), RATE_KEYS, f"{base.stage_id}.{base.lock_output}")
    _pick(page, "한 속도 카드 · 3 m/s")
    assert page.model.to_recipe() == start


def test_empty_start_values_point_to_the_estimate(app, make_window):
    app.project_service.update_baseline({}, clear=RATE_KEYS[:1])
    _win, page = _loaded(make_window, app)
    _pick(page, "한 속도 카드 · 3 m/s")
    assert SP.ESTIMATE_FIRST not in page.message.text()                                 # 한 속도 카드가 찾는 값은 들어 있다
    _pick(page, "속도 항까지")
    assert page.message.text().endswith(f" · {SP.ESTIMATE_FIRST}")


def test_another_test_gets_the_same_row(app, make_window):
    """압축 시험도 설명서의 칸만 채우면 같은 줄이 나온다. 글에서 달라지는 것은 찾는 값의 이름뿐이다."""
    kind = replace(TAPE_IMPACT, test_id="compression.impact@1", speed_values=("초기 강성과 항복 응력", "속도에 따른 항복 응력"))
    TEST_KINDS.register(kind)
    try:
        _change_cases(app, lambda c: replace(c, test_id=kind.test_id, condition_id=None) if c.test_id == TAPE_IMPACT.test_id else c)
        path = app.project_root / PLAN
        path.write_text(path.read_text(encoding="utf-8").replace(TAPE_IMPACT.test_id, kind.test_id), encoding="utf-8")
        _win, page = _loaded(make_window, app)
        assert page.speed_row.isVisible() and page.speed_combo.currentText() == "속도 항까지 · 2, 3 m/s"
        assert page.speed_note.text() == "앞 단계의 정적 값은 그대로 두고 속도에 따른 항복 응력만 더 찾습니다"
        _pick(page, "한 속도 카드 · 3 m/s")
        assert page.speed_note.text() == "이 속도의 곡선만으로 초기 강성과 항복 응력 값을 정합니다(속도 항 없음)"
        assert (page.model.rows[-1].cases, page.model.rows[-1].lock_from) == (("frame_3",), "")
    finally:
        TEST_KINDS.unregister(kind.test_id)


def test_what_cannot_be_chosen_tells_why(app, make_window):
    _change_cases(app, lambda c: c if c.case_id == "frame_3" else replace(c, dataset_id=None))
    _win, page = _loaded(make_window, app)
    combo = page.speed_combo
    last = combo.count() - 1
    assert combo.itemText(0) == "한 속도 카드 · 2 m/s · 데이터 없음" and combo.model().item(0).isEnabled()
    assert not combo.model().item(last).isEnabled() and combo.itemData(last, Qt.ToolTipRole) == NEED_SPEEDS


def test_a_new_stage_starts_with_one_speed(app, make_window):
    win = make_window(app)
    page = win.pages["stage"]
    page.add_stage()
    assert page.speed_row.isHidden()                                                    # 정적 단계만 있다
    combo = page.table.cellWidget(0, SP.C_TEST)
    combo.setCurrentIndex(combo.findData("tape.impact@1"))
    assert page.model.rows[0].cases == ("frame_3",) and page.speed_combo.currentText() == "한 속도 카드 · 3 m/s"


def test_a_package_plan_has_no_speed_row(project, make_window):
    win = make_window(project.app())
    page = win.pages["stage"]
    page.picker.choose(project.recipe_path)
    assert page.model.rows and page.speed_row.isHidden() and not page._table_hint.isHidden()      # noqa: SLF001
