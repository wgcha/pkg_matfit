"""단계 28 B4: 테이프 고속 단계의 케이스·피팅 변수 창과 시편 설계 탭의 프레임 [초기값 추정](추정 → 적용 → 저장)."""
from __future__ import annotations

from dataclasses import replace

import pytest
from PySide6.QtCore import Qt

from ap_pkg_matfit.application.dupont_fit import BARELY, EMPTY
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TAPE_STATIC
from ap_pkg_matfit.ui.fit_keys import seen_options
from ap_pkg_matfit.ui.pages.coupon_editor import FRAME as DUPONT
from ap_pkg_matfit.ui.pages.tape_estimate import C_CASES, C_FIT, C_NEW, C_NOW, CHANGED
from ap_pkg_matfit.ui.run_data import FAST_METRICS, TAPE_METRICS, card_metrics
from tests.fixtures.tape_impact import tape_impact_registered
from tests.fixtures.tape_two_step import (
    DCB, FRAME, GROWS, RATE_KEYS, SHRINKS, SPEEDS, STATIC_KEYS, make_two_step_project, write_two_step,
)
from tests.ui.test_tape_estimate import Screen


@pytest.fixture(scope="module", autouse=True)
def _registered():
    with tape_impact_registered():
        yield


# ---------------------------------------------------------------- 케이스·피팅 변수 창

@pytest.fixture
def pick(tmp_path, make_window, pump):
    """(단계 번호, 재료 값, 고속 케이스) → 두 단계 계획의 창. 저장된 변수는 비운다."""
    def open_(row, truth=GROWS, baseline=None, impact=tuple(SPEEDS), change=None, static_test=None):
        fx, app = make_two_step_project(tmp_path, truth, baseline=baseline)
        if change is not None:
            change(app)
        rel = write_two_step(fx.root, impact=impact, **({} if static_test is None else {
            "static_test": static_test, "static": impact, "package": FRAME}))
        page = make_window(app).pages["stage"]
        page.picker.choose(rel)
        page.table.item(row, 3).setText("")
        dlg = page.picker_dialog(row)
        assert pump(lambda: not dlg._judging)
        return page, dlg
    return open_


def _row(dlg, key):
    w = dlg.key_list
    return next(w.item(i) for i in range(w.count()) if w.item(i).data(Qt.UserRole) == key)


def _greyed(dlg, key):
    """두께 방향으로만 당기는 시험이라 고를 수 없는 전단 값인가."""
    row = _row(dlg, key)
    return not row.flags() & Qt.ItemIsEnabled and "두께 방향" in row.text()


def _has(label, text):
    assert text in label.text(), label.text()


def _packages(dlg):
    return {dlg.pkg_filter.itemText(i) for i in range(dlg.pkg_filter.count())}


def test_the_rated_stage_checks_the_rate_values(pick):
    _page, dlg = pick(1)
    assert set(dlg.checked_keys()) == set(RATE_KEYS) and not dlg.judge_line.isVisibleTo(dlg)
    assert not any(_row(dlg, k).text().startswith("⚠") for k in RATE_KEYS)
    for key in ("tape.coh_s1", "tape.coh_g2c_inf"):
        assert _greyed(dlg, key)
    assert any(FRAME in t for t in _packages(dlg)) and not any(DCB in t for t in _packages(dlg))


def test_the_static_stage_does_not_offer_the_frame(pick):
    _page, dlg = pick(0)
    assert set(dlg.checked_keys()) == set(STATIC_KEYS)
    assert any(DCB in t for t in _packages(dlg)) and not any(FRAME in t for t in _packages(dlg))


def test_an_impact_stage_without_a_lock_checks_the_static_values(pick):
    _page, dlg = pick(0, static_test=TAPE_IMPACT.test_id)
    assert set(dlg.checked_keys()) == set(STATIC_KEYS)
    assert "에서만 맞는 것이" not in dlg.judge_line.text()
    assert _greyed(dlg, "tape.coh_s0") and _greyed(dlg, "tape.coh_g2c")


def test_one_speed_level_is_told_until_a_check_case_is_added(pick):
    _page, dlg = pick(1, impact=("imp_3",))
    assert dlg.judge_line.isVisibleTo(dlg) and "/s)에서만 맞는 것이 확인됩니다" in dlg.judge_line.text()


def test_a_check_case_of_another_speed_is_counted(pick):
    def check(app):
        ps = app.project_service
        ps.update_case(replace(ps.load().case("imp_2"), role="validation"))
    _page, dlg = pick(1, impact=("imp_3",), change=check)
    assert "에서만 맞는 것이" not in dlg.judge_line.text()


def test_a_slow_case_unchecks_the_energy_with_the_reason(pick):
    def slow(app):
        ps = app.project_service
        ps.update_case(replace(ps.load().case("imp_2"), load=(("velocity", 1000.0), ("mass", 5.0e-5), ("end_time", 1.0e-3))))
    _page, dlg = pick(1, impact=("imp_2",), change=slow)
    assert dlg.checked_keys() == ("tape.coh_t1",)
    text = _row(dlg, "tape.coh_g1c_inf").text()
    assert text.startswith("⚠ tape.coh_g1c_inf") and "떨어지지 않았고" in text
    assert "체크를 풀었습니다" in dlg.judge_line.text()


def test_an_energy_near_the_limit_keeps_its_check_with_a_caution(pick):
    truth = {**SHRINKS, "tape.coh_g1c_inf": 0.45}
    _page, dlg = pick(1, truth=truth, impact=("imp_2",))
    assert "tape.coh_g1c_inf" in dlg.checked_keys() and "주의: 충격 에너지" in _row(dlg, "tape.coh_g1c_inf").text()


def test_empty_rate_values_point_to_the_estimate(pick):
    _page, dlg = pick(1, baseline={k: v for k, v in GROWS.items() if k not in RATE_KEYS})
    assert EMPTY in _row(dlg, "tape.coh_t1").text()
    assert set(dlg.checked_keys()) == set(RATE_KEYS) and not dlg.warn.isVisibleTo(dlg)      # 정하기 어려운 것이 아니라 빈 것이다


def test_only_the_impact_test_hides_values(project):
    options = project.app().project_service.fit_key_options("static")
    assert seen_options(TAPE_STATIC.test_id, options) == tuple(options) == seen_options("bending.3point@1", options)


def test_the_tape_cards_are_for_the_static_test():
    """흡수 에너지 카드는 정적 시험의 것이고, 고속 시험은 하중–시간 카드다(시험 설명서가 정한다)."""
    assert card_metrics(TAPE_STATIC.test_id) == TAPE_METRICS and card_metrics(TAPE_IMPACT.test_id) == FAST_METRICS


# ---------------------------------------------------------------- 초기값 추정

@pytest.fixture
def screen(tmp_path, make_window, pump):
    def open_(truth=SHRINKS, drop=RATE_KEYS, **kw):
        fx, app = make_two_step_project(tmp_path, truth, baseline={k: v for k, v in truth.items() if k not in drop}, **kw)
        write_two_step(fx.root)                                          # 창은 저장된 계획(속도 항까지)을 따라 열린다
        s = Screen(app, make_window(app), pump)
        assert s.editor.select_kind(DUPONT)
        return s
    return open_


def test_apply_puts_the_rate_values_and_save_keeps_them(screen):
    """추정 → 적용 → 저장. 속도가 오르며 줄어드는 파괴 에너지도 그대로 들어가고 경고가 없다. 빈 기준 속도도 함께 넣는다."""
    s = screen(drop=(*RATE_KEYS, "tape.coh_edot_t", "tape.coh_edot_g1"))
    found = {}

    def look(dlg):
        assert "하중–시간 곡선" in dlg.findChild(type(dlg.status)).text() and "커질 수도 줄 수도" in dlg.measure.text()
        for key in RATE_KEYS:
            row = s.cells(dlg, key)
            assert (row[C_NOW], row[C_FIT]) == ("비어 있음", "예 — 어림값") and row[C_CASES].startswith("imp_2 ")
        assert s.cells(dlg, "tape.coh_edot_t")[C_NEW:] == ["2", "", "예 — 비어 있어 정적 시험의 속도 수준을 제안함"]
        assert not dlg.warn.isVisible() and "재료 표의 값에 고정했습니다" in dlg.notes.text()
        found.update(dlg.selected())
        dlg.apply_btn.click()
    s.estimate(look)
    assert set(found) == {*RATE_KEYS, "tape.coh_edot_t", "tape.coh_edot_g1"}
    assert s.table.cell_text("tape", "coh_g1c_inf") == f"{found['tape.coh_g1c_inf']:g}"
    assert "[시편 저장]" in s.editor.note.text() and s.page.save_package()
    base = s.app.project_service.load().baseline.as_dict()
    assert {k: base[k] for k in found} == found
    assert [base[k] / SHRINKS[k] for k in RATE_KEYS] == pytest.approx([1.0, 1.0], abs=0.05)
    assert base["tape.coh_g1c_inf"] < base["tape.coh_g1c"]


def test_static_values_that_are_still_defaults_are_told_and_can_be_found(screen):
    """재료 표는 빈 정적 값을 기본값으로 채워 보인다: 고정한 값이 기본값임을 알리고, 칸을 비우면 가장 느린 케이스로 찾는다."""
    s = screen(truth=GROWS, drop=(*STATIC_KEYS, *RATE_KEYS))
    s.estimate(lambda dlg: _has(dlg.measure, "수직 강도·파괴에너지 I 칸이 아직 기본값입니다"))
    for name in ("coh_t0", "coh_g1c"):
        s.table.set_value("tape", name, "")

    def look(dlg):
        assert {v.key for v in dlg._rows} == set(STATIC_KEYS) and "기본값" not in dlg.measure.text()
        assert "가장 느린 케이스 imp_2로" in dlg.notes.text()
    s.estimate(look)


def test_a_long_reason_is_shown_in_full(screen, pump):
    s = screen(truth={**GROWS, "tape.coh_t1": 1.75})

    def look(dlg):
        assert s.cells(dlg, "tape.coh_t1")[C_FIT] == f"주의 — {BARELY}"
        assert pump(lambda: dlg.table.rowHeight(0) > 40)                 # 여러 줄로 다 보인다
        assert dlg.table.height() >= sum(dlg.table.rowHeight(r) for r in range(2))
        assert not dlg.selected() and not dlg.apply_btn.isEnabled()
    s.estimate(look)


def test_a_change_during_the_calculation_is_not_applied(screen):
    s = screen()

    def look(dlg):
        s.table.set_value("panel", "static_e", "6.9e4")
        dlg.apply_btn.click()
        assert CHANGED in dlg.warn.text() and dlg.isVisible()
    s.estimate(look)
    assert not s.table.cell_text("tape", "coh_t1")


def test_the_reason_points_to_the_impact_tab(tmp_path, make_window, pump):
    _fx, app = make_two_step_project(tmp_path, GROWS, speeds={})
    s = Screen(app, make_window(app), pump)
    assert s.editor.select_kind(DUPONT) and not s.button.isEnabled()
    assert "테이프 고속 탭" in s.button.toolTip() and "테이프 정적" not in s.button.toolTip()
    assert s.editor.select_kind("dcb") and s.button.isEnabled()
