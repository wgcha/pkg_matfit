"""테이프 고속 전단의 화면(단계 30 B2): 시험이 둘인 계획의 속도 고르기, 전단 시편의 [초기값 추정]과 재료 표의 속도 열, 거른 최대 충격력의 이름."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.application.dupont_fit import NORMAL, SHEAR
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TAPE_SHEAR
from ap_pkg_matfit.ui.pages import stage_page as SP
from ap_pkg_matfit.ui.pages.coupon_editor import FRAME
from ap_pkg_matfit.ui.pages.material_table import PARAMS
from ap_pkg_matfit.ui.run_data import Kpi
from ap_pkg_matfit.ui.widgets import KpiCard
from tests.fixtures import tape_impact as normal
from tests.fixtures.shear_flow import OWN_RATES, TRUTH, make_flow_project
from tests.fixtures.tape_impact import add_measured_dataset, tape_impact_registered, write_impact_recipe
from tests.fixtures.tape_shear import (
    NORMAL_CASES, NORMAL_FRAME, NORMAL_KEYS, NORMAL_METHOD, SHEAR_KEYS, SHEAR_RATES, stage, tape_shear_registered,
)
from tests.ui.test_stage_speed import _pick
from tests.ui.test_tape_estimate import Screen

LABEL = "최대 충격력(5 kHz로 거른 값)"


@pytest.fixture(scope="module", autouse=True)
def _registered():
    with tape_impact_registered(), tape_shear_registered():
        yield


def _shown(table) -> set[str]:
    return {p for i, p in enumerate(PARAMS) if not table.table.isColumnHidden(2 + i)}


def test_the_speed_choice_follows_the_selected_row(tmp_path, make_window, pump):
    fx, app = make_flow_project(tmp_path)
    for cid, velocity in NORMAL_CASES.items():
        add_measured_dataset(app, cid, normal.measured(NORMAL_FRAME, velocity))
    both = [stage(TAPE_IMPACT, "normal", ["imp_3"], NORMAL_KEYS), stage(TAPE_SHEAR, "shear", ["shear_3"], SHEAR_KEYS)]
    rel = write_impact_recipe(fx.root, both, package=NORMAL_FRAME)
    win = make_window(app)
    page = win.pages["stage"]
    win.resize(1280, 800)
    win.tabs.setCurrentWidget(page)
    page.picker.choose(rel)
    page.table.clearSelection()
    page.table.setCurrentCell(-1, -1)
    pump(lambda: False, 0.2)

    def seen():
        return page.speed_label.text(), page.speed_combo.currentText()
    assert seen() == ("테이프 고속 · 속도", "한 속도 카드 · 3 m/s")                     # 고른 줄이 없으면 첫 시험
    page.table.selectRow(1)
    assert seen() == ("테이프 고속 전단 · 속도", "한 속도 카드 · 3 m/s")
    _pick(page, "한 속도 카드 · 2 m/s")
    assert [(r.stage_id, r.cases) for r in page.model.rows] == [("normal", ("imp_3",)), ("shear", ("shear_2",))]
    assert seen() == ("테이프 고속 전단 · 속도", "한 속도 카드 · 2 m/s")                     # 고른 뒤에도 같은 시험을 보인다
    page.table.selectRow(0)
    assert seen() == ("테이프 고속 · 속도", "한 속도 카드 · 3 m/s")
    _pick(page, "한 속도 카드 · 2 m/s")
    assert [r.cases for r in page.model.rows] == [("imp_2",), ("shear_2",)]
    page.table.selectRow(1)
    pump(lambda: False, 0.2)
    win.grab().save(str(tmp_path / "two_tests_speed.png"))
    page.picker.choose(write_impact_recipe(fx.root, both[1:], package="shear_a"))
    assert seen() == ("속도", "한 속도 카드 · 3 m/s") and page.table.item(0, SP.C_CASES).text() == "shear_3"      # 시험이 하나면 이름 없음


def test_the_shear_frame_estimates_applies_and_saves(tmp_path, make_window, pump):
    _fx, app = make_flow_project(tmp_path)
    s = Screen(app, make_window(app), pump)
    assert s.editor.select_kind(FRAME)
    assert s.editor.select_coupon("shear_a")
    s.table.extra_check.setChecked(True)
    assert SHEAR.rates <= _shown(s.table) and not NORMAL.rates & _shown(s.table)
    got = {}

    def look(dlg):
        got.update(dlg.selected())
        dlg.apply_btn.click()
    s.estimate(look)
    assert set(got) == set(SHEAR_KEYS) and got["tape.coh_g2c"] == pytest.approx(TRUTH["tape.coh_g2c_inf"], rel=0.03)
    assert s.page.save_package()
    values = app.project_service.load().baseline.as_dict()
    assert {k: values[k] for k in got} == pytest.approx(got) and not {*SHEAR_RATES, *OWN_RATES} & set(values)


def test_a_filtered_force_card_shows_its_name(qapp):
    card = KpiCard("peak_force")
    before = card.name.text()
    card.set_kpi(Kpi("peak_force", "N", 100.0, 99.0, 1.0, "f_1", label=LABEL))
    assert card.name.text() == LABEL
    card.set_kpi(Kpi("peak_force", "N", 100.0, 99.0, 1.0, "f_1"))
    assert card.name.text() == before
