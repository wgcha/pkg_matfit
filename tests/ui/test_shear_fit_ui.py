"""테이프 고속 전단의 화면(단계 30 B2): 시험이 둘인 계획의 속도 고르기, 전단 시편의 [초기값 추정]과 재료 표의 속도 열, 거른 최대 충격력의 이름."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.application.dupont_fit import NORMAL, SHEAR
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TAPE_SHEAR
from ap_pkg_matfit.ui.pages import stage_page as SP
from ap_pkg_matfit.ui.pages.coupon_editor import FRAME
from ap_pkg_matfit.ui.pages.material_table import COLUMN_OF
from ap_pkg_matfit.ui.run_data import Kpi
from ap_pkg_matfit.ui.widgets import KpiCard
from tests.fixtures import tape_impact as normal
from tests.fixtures.make_project import submit_and_run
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
    return {p for p, c in COLUMN_OF.items() if not table.table.isColumnHidden(c)}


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


def test_a_removed_stage_is_told_only_beside_its_own_test(tmp_path, make_window):
    """시험이 둘이면 고르기 칸 말풍선의 뺀 단계 글은 그 단계를 뺀 시험을 볼 때만 보인다. 시험 이름은 단계 표에서 잘리지 않는다."""
    fx, app = make_flow_project(tmp_path)
    for cid, velocity in NORMAL_CASES.items():
        add_measured_dataset(app, cid, normal.measured(NORMAL_FRAME, velocity))
    win = make_window(app)
    page = win.pages["stage"]
    win.resize(1280, 720)
    win.tabs.setCurrentWidget(page)
    page.picker.choose(write_impact_recipe(fx.root, [
        stage(TAPE_IMPACT, "normal", ["imp_3"], NORMAL_KEYS), stage(TAPE_SHEAR, "low", ["shear_2"], SHEAR_KEYS, lock="static"),
        stage(TAPE_SHEAR, "high", ["shear_3"], SHEAR_RATES[1:], lock_from="low.static")], package=NORMAL_FRAME))
    page.table.selectRow(2)
    names = [page.table.cellWidget(i, SP.C_TEST) for i in range(3)]
    assert [c.currentText() for c in names] == ["테이프 고속", "테이프 고속 전단", "테이프 고속 전단"]
    assert all(c.sizeHint().width() <= c.width() for c in names) and page.table.horizontalScrollBar().maximum() == 0
    _pick(page, "한 속도 카드 · 3 m/s")
    assert [r.stage_id for r in page.model.rows] == ["normal", "high"] and page.message.property("tone") == "warning"
    warned = page.speed_combo.toolTip()
    assert warned.startswith("⚠ ") and "low" in warned and warned.endswith(SP.SPEED_TIP)
    page.table.selectRow(0)
    assert page.speed_combo.toolTip() == SP.SPEED_TIP
    page.table.selectRow(1)
    assert page.speed_combo.toolTip() == warned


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


# ---------------------------------------------------------------- 결과 그래프: 판정에 쓴 거른 곡선

def _lines(overlay) -> dict[str, tuple[float, float]]:
    """범례 이름 → (꼭대기 [N], 선 굵기). 이름이 없는 선(거르지 않은 곡선)은 색으로."""
    return {line.get_color() if line.get_label().startswith("_") else line.get_label():
            (float(max(line.get_ydata())), line.get_linewidth()) for line in overlay.figure.axes[0].lines}


def _legend(overlay) -> list[str]:
    """그림 위에 둔 범례의 글. 그림과 겹치지 않고 폭 안에 든다."""
    overlay.canvas.draw()
    (legend,), axes = overlay.figure.legends, overlay.figure.axes[0]
    box, plot = legend.get_window_extent(), axes.get_window_extent()
    assert axes.get_legend() is None and box.y0 >= plot.y1 and 0 <= box.x0 and box.x1 <= overlay.figure.bbox.width
    assert plot.height > 0.5 * overlay.figure.bbox.height
    return [t.get_text() for t in legend.get_texts()]


def test_the_charts_draw_what_the_judgement_used(tmp_path, make_window, pump):
    """전단 단계만: 거른 시험·해석을 굵게, 거르지 않은 곡선을 옅고 가늘게. 거른 곡선의 꼭대기가 카드의 최대 충격력이다."""
    fx, app = make_flow_project(tmp_path)
    add_measured_dataset(app, "imp_3", normal.measured(NORMAL_FRAME, 3000.0))
    rid = submit_and_run(app, write_impact_recipe(fx.root, [stage(TAPE_SHEAR, "shear", ["shear_2"], SHEAR_KEYS, evaluations=3),
                                                            stage(TAPE_IMPACT, "normal", ["imp_3"], NORMAL_KEYS, evaluations=3)],
                                                  package="shear_a"))
    win = make_window(app)
    page = win.pages["report"]
    page.set_run(rid)
    raw_test, raw_best = "#9CA3AF", "#93C5FD"
    page.stage_combo.setCurrentIndex(page.stage_combo.findText("shear"))
    page._draw_overlay()                                                                           # noqa: SLF001
    row = next(r for r in page._rows if (r["stage_id"], r["metric"]) == ("shear", "peak_force"))   # noqa: SLF001
    drawn = _lines(page.overlay)
    assert set(drawn) == {"시험(판정)", "최적 후보(판정)", raw_test, raw_best}
    assert drawn["시험(판정)"][0] == pytest.approx(float(row["observed"]), rel=1e-6)
    assert drawn["최적 후보(판정)"][0] == pytest.approx(float(row["simulated"]), rel=1e-6)
    assert min(drawn[n][1] for n in ("시험(판정)", "최적 후보(판정)")) > 2 * max(drawn[n][1] for n in (raw_test, raw_best))
    assert drawn[raw_test][0] > 1.01 * drawn["시험(판정)"][0]
    assert [n for n in _legend(page.overlay) if n != "시험 범위"] == ["시험(판정)", "최적 후보(판정)", "거르지 않음"]
    assert "5 kHz로 거른 곡선(판정에 씀)" in page.overlay.canvas.toolTip()
    # 오차 막대: 노멀 케이스가 함께 있으면 거른 케이스만 가리킨다
    other = {k: v for k, v in row.items() if k != "label"} | {"stage_id": "normal", "case_id": "imp_3"}
    for rows, names, foot in ((page._rows, ["shear_2 · 최대 충격력"], LABEL),                      # noqa: SLF001
                              ([*page._rows, other], ["imp_3 · 최대 충격력", "shear_2 · 최대 충격력*"], f"* {LABEL}")):      # noqa: SLF001
        page._plot(rows)                                                                           # noqa: SLF001
        bars = page.figure.axes[0]
        assert sorted(t.get_text() for t in bars.get_yticklabels() if "최대 충격력" in t.get_text()) == names
        assert bars.get_xlabel().split("\n")[1:] == [foot]
    page.stage_combo.setCurrentIndex(page.stage_combo.findText("normal"))
    page._draw_overlay()                                                                           # noqa: SLF001
    assert "시험 평균" in _lines(page.overlay) and "시험(판정)" not in _lines(page.overlay) and not page.overlay.figure.legends
    assert page.overlay.figure.axes[0].get_legend() is not None and page.overlay.canvas.toolTip() == ""

    panel = win.pages["monitor"].panel
    win.pages["monitor"].attach_run(rid)
    panel.stage_combo.setCurrentIndex(panel.stage_combo.findText("shear"))
    pump(lambda: False, 0.3)
    panel.refresh_graphics()
    live = _lines(panel.overlay)
    best = next(n for n in live if n.startswith("최적") and n.endswith("(판정)"))
    assert live[best][0] == pytest.approx(float(row["simulated"]), rel=1e-6)
    assert live["시험(판정)"][0] == pytest.approx(float(row["observed"]), rel=1e-6)
    for width in (380, 900):                                                                       # 창의 크기가 바뀌면 범례를 다시 놓는다
        panel.overlay.canvas.resize(width, 300)
        assert {"시험(판정)", best, "후보 해석", "거르지 않음"} <= set(_legend(panel.overlay))
