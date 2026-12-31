"""6번 탭의 '강도' 카드와, 파손 전까지만 견준 단계의 겹쳐 보기·지표 카드(계약 docs/contracts/stage38-bend-goals.md §3 끝, §8)."""
from __future__ import annotations

import json

import numpy as np
import pytest

from ap_pkg_matfit.domain.bend_strength import SURFACE_NOTE
from ap_pkg_matfit.ui.pages.strength_card import NOT_PICKED, PICK_HINT, PICKED_NOTE
from ap_pkg_matfit.ui.run_data import Kpi, Observation
from ap_pkg_matfit.ui.widgets import UNTIL_TEXT, KpiCard, OverlayChart
from tests.fixtures.make_project import submit_and_run
from tests.fixtures.strength_project import strength_project

STAGE, FRONT, REAR = "static_fit", "bend_a_front", "bend_a_rear"


@pytest.fixture
def opened(make_window, tmp_path, pump):
    """강도를 구하는 실행을 6번 탭에서 연 상태: (프로젝트, 실행 ID, 페이지)."""
    fx = strength_project(tmp_path / "strength", budgets=(6, 2))
    app = fx.app()
    run = submit_and_run(app, fx.recipe_path)
    win = make_window(app)
    win.resize(1280, 720)
    page = win.pages["report"]
    win.tabs.setCurrentWidget(page)
    page.set_run(run)
    assert pump(lambda: page.strength._task is None and page.strength.isVisible())
    return fx, run, page


def _texts(table) -> list[list[str]]:  # noqa: ANN001
    return [[table.item(r, c).text() for c in range(table.columnCount())] for r in range(table.rowCount())]


def _pick(combo, text: str) -> None:  # noqa: ANN001
    """사용자가 고른 것과 같다."""
    i = combo.findText(text)
    assert i >= 0, text
    combo.setCurrentIndex(i)
    combo.activated.emit(i)


def test_card_shows_each_layer_and_keeps_the_broken_one(opened, pump):
    fx, run, page = opened
    card = page.strength
    assert [card.case_combo.itemText(i) for i in range(card.case_combo.count())] == [FRONT, REAR]
    assert [card.layer_combo.itemText(i) for i in range(card.layer_combo.count())] == [NOT_PICKED, "1 die"]     # 압축인 층은 없다
    rows = _texts(card.table)
    assert [(r[0], r[1], r[4]) for r in rows] == [("1 die", "die", "최대 하중 때의 응력"), ("2 emc", "emc", "압축")]
    assert " ± " in rows[0][2] and rows[1][2] == "-" and rows[1][3] == "100 ~ 147"
    assert "반복 시험 3개의 첫 파손 하중" in card.note.text() and PICK_HINT in card.note.text() and SURFACE_NOTE in card.note.text()

    _pick(card.case_combo, REAR)
    assert card.layer_combo.count() == 3 and _texts(card.table)[0][0] == "2 emc"
    _pick(card.layer_combo, "2 emc")
    assert pump(lambda: card._task is None)
    assert [r[4] for r in _texts(card.table)] == ["강도", "이 응력까지 견딤"] and PICKED_NOTE in card.note.text()
    assert card.case_combo.currentText() == REAR and card.layer_combo.currentText() == "2 emc"
    choice = fx.root / "runs" / run / "strength_choice.json"
    assert json.loads(choice.read_text(encoding="utf-8")) == {STAGE: {REAR: 1}}

    page.refresh()                                                      # 다시 읽어도 보던 케이스와 고른 층이 남는다
    assert card.isVisible() and pump(lambda: card._task is None)
    assert (card.case_combo.currentText(), card.layer_combo.currentText()) == (REAR, "2 emc")
    _pick(card.layer_combo, "1 die")                                    # 저장하는 동안 또 고르면 마지막 것이 남는다
    _pick(card.layer_combo, NOT_PICKED)
    assert pump(lambda: card._task is None and not card._picks)
    assert card.layer_combo.currentText() == NOT_PICKED and json.loads(choice.read_text(encoding="utf-8")) == {}


def test_card_fits_and_says_why_when_it_cannot_save_or_calculate(opened, pump):
    fx, run, page = opened
    card = page.strength
    scroll = page.parentWidget().parentWidget()
    assert scroll.horizontalScrollBar().maximum() == 0                  # 1280 폭에서 가로 스크롤 없음
    assert card.table.horizontalScrollBar().maximum() == 0 and card.table.verticalScrollBar().maximum() == 0
    choice = fx.root / "runs" / run / "strength_choice.json"
    choice.mkdir()                                                      # 파일을 쓸 수 없는 자리
    _pick(card.layer_combo, "1 die")
    assert pump(lambda: card._task is None and not card._saving)
    assert "고른 층을 저장하지 못했습니다" in card.warning.text() and card.layer_combo.currentText() == NOT_PICKED
    choice.rmdir()

    result = next(p for p in (fx.root / "runs" / run / "results").rglob("stage_result.json") if STAGE in p.read_text(encoding="utf-8"))
    result.write_text(json.dumps({**json.loads(result.read_text(encoding="utf-8")), "best_parameters": None}), encoding="utf-8")
    page.refresh()
    assert pump(lambda: card._task is None)
    assert card.isVisible() and card.table.rowCount() == 0 and "계산하지 않았습니다" in card.table.placeholder
    assert not card.layer_combo.isEnabled() and card.note.text() == ""


def test_card_is_hidden_for_other_runs(opened, pump):
    fx, run, page = opened
    page.set_run(None)
    assert not page.strength.isVisible()
    page.set_run(run)
    page.set_run(None)                                                  # 읽는 동안 실행이 바뀌면 앞 실행의 결과는 버린다
    assert pump(lambda: page.strength._task is None) and not page.strength.isVisible()

    recipe = fx.root / fx.recipe_path
    recipe.write_text(recipe.read_text(encoding="utf-8").replace("bending_slope_strength_v1", "bending_slope_v1"), encoding="utf-8")
    slope = submit_and_run(page._app, fx.recipe_path)
    page.set_run(slope)
    assert pump(lambda: page.strength._task is None) and not page.strength.isVisible()
    page.set_run(run)
    assert pump(lambda: page.strength._task is None and page.strength.isVisible())


def test_uncompared_metrics_are_not_shown_as_missed(opened):
    _fx, _run, page = opened
    cards = {c.metric_key: c for c in page.kpi_cards}
    assert cards["stiffness"].badge.text().endswith("%")
    for name in ("max_load", "failure_energy", "failure_stress", "failure_displacement"):
        assert cards[name].badge.text() in ("참고", "-") and cards[name].badge.property("badge") != "danger"
    labels = [t.get_text() for t in page.figure.axes[0].get_yticklabels()]
    assert labels and all("강성" in t for t in labels if "bend_" in t)        # 견주지 않은 지표의 오차 막대는 없다


def _until(chart: OverlayChart) -> list[str]:
    return [t.get_text() for t in chart.figure.axes[0].texts if t.get_text() == UNTIL_TEXT]


def test_overlay_marks_the_last_compared_displacement(qapp):
    x = np.linspace(0.0, 1.0, 11)
    obs = Observation("a", "displacement", "mm", "N", x, 10 * x, 9 * x, 11 * x, False, (x, 10 * x))
    chart = OverlayChart()
    chart.draw(obs, {"후보": (x, 9.5 * x)}, "후보", None)
    lines = len(chart.figure.axes[0].lines)
    assert _until(chart) == []
    for until, side in ((0.8, "right"), (0.1, "left")):                 # 글은 곡선 아래, 왼쪽 끝이면 점선 오른쪽
        chart.draw(obs, {"후보": (x, 9.5 * x)}, "후보", None, until=until)
        ax = chart.figure.axes[0]
        assert len(ax.lines) == lines + 1 and _until(chart) == [UNTIL_TEXT]
        assert next(t for t in ax.texts if t.get_text() == UNTIL_TEXT).get_ha() == side
        assert UNTIL_TEXT not in [t.get_text() for t in ax.get_legend().get_texts()]


def test_kpi_card_of_an_uncompared_metric(qapp):
    card = KpiCard("max_load")
    card.set_kpi(Kpi("max_load", "N", 10.0, 16.0, 60.0, compared=False))
    assert card.badge.text() == "참고" and "견주지 않은" in card.badge.toolTip() and card.value.text() == "16 N"
    card.set_kpi(Kpi("max_load", "N", 10.0, 16.0, 60.0))
    assert card.badge.text() == "60.0%" and card.badge.toolTip() == ""
    nan = float("nan")                                                  # 해석을 거기까지 풀지 않아 값이 없는 지표
    card.set_kpi(Kpi("max_load", "N", 10.0, nan, nan, compared=False))
    assert (card.value.text(), card.sub.text(), card.badge.text()) == ("-", "견주지 않음", "-")
