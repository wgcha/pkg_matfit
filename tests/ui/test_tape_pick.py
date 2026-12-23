"""단계 27 T2-2: 테이프 단계의 케이스·피팅 변수 창(기본 체크, 정하기 어려운 변수의 이유, 시편 말)과 4번 검사 표."""
from __future__ import annotations

import threading
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton

from ap_pkg_matfit.application import tape_fit
from ap_pkg_matfit.ui.pages.stage_pick import JUDGING, START_VALUE_HINT
from tests.fixtures.tape_static import CASES, TRUTH, add_measured_dataset, make_tape_project, write_tape_recipe
from tests.integration.test_tape_fit import SOFT

DCB_KEYS, ENF_KEYS = {"tape.coh_t0", "tape.coh_g1c"}, {"tape.coh_s0", "tape.coh_g2c"}


def _row(dlg, key):
    w = dlg.key_list
    return next(w.item(i) for i in range(w.count()) if w.item(i).data(Qt.UserRole) == key)


@pytest.fixture
def tape(tmp_path, make_window, pump):
    """(값, 계획의 변수) → 테이프 단계의 창을 연다."""
    _fx, app = make_tape_project(tmp_path, datasets=False)
    for cid, (kind, end) in CASES.items():
        add_measured_dataset(app, cid, end, kind)

    def open_(values=None, keys=(), wait=True, cases=tuple(CASES)):
        if values:
            app.project_service.update_baseline(values)
        rel = write_tape_recipe(app.project_root, cases, keys=keys or tuple(TRUTH))
        win = make_window(app)
        page = win.pages["stage"]
        page.picker.choose(rel)
        page.table.item(0, 3).setText(", ".join(keys))
        dlg = page.picker_dialog(0)
        if wait:
            assert pump(lambda: not dlg._judging)
        return page, dlg
    open_.app = app
    return open_


def test_both_coupons_fit_all_four_values(tape):
    _page, dlg = tape()
    assert set(dlg.checked_keys()) == DCB_KEYS | ENF_KEYS
    assert not dlg.judge_line.isVisibleTo(dlg) and not dlg.warn.isVisibleTo(dlg)
    assert START_VALUE_HINT in dlg.key_hint.text()
    assert dlg.case_hint.text().startswith("테이프 정적의 케이스(")          # 시험 번호 대신 이름
    assert len(dlg.findChildren(QPushButton)) == 4                      # 단추는 늘지 않는다


def test_a_missing_coupon_leaves_its_values_out_at_once(tape):
    """시편 종류는 계산 없이 안다: 창을 열자마자 빠져 있다. 케이스를 더 고르면 따라온다."""
    _page, dlg = tape(cases=("dcb_1",), wait=False)
    assert set(dlg.checked_keys()) == DCB_KEYS
    assert "ENF 시편 케이스가 있어야 정할 수 있음" in _row(dlg, "tape.coh_s0").text()
    dlg.set_checked("cases", "enf_1", True)
    assert set(dlg.checked_keys()) == DCB_KEYS | ENF_KEYS
    assert "ENF 시편" not in _row(dlg, "tape.coh_s0").text()


def test_soft_adhesive_enf_values_are_unchecked_with_the_reason(tape):
    _page, dlg = tape(SOFT)
    assert set(dlg.checked_keys()) == DCB_KEYS
    row = _row(dlg, "tape.coh_s0")
    assert row.text().startswith("⚠ tape.coh_s0") and "ENF로 정하기 어려움: 곡선이 거의 바뀌지 않음" in row.text()
    assert dlg.judge_line.text().startswith("정하기 어려운 변수 2개의 체크를 풀었습니다")
    assert "굽힘" not in row.text() + row.toolTip()
    dlg.set_checked("keys", "tape.coh_s0", True)                         # 막지 않는다. 고르면 아래에 알린다
    assert "tape.coh_s0" in dlg.checked_keys() and "tape.coh_s0: ENF로 정하기 어려움" in dlg.warn.text()


def test_the_window_opens_before_the_calculation_ends(tape, monkeypatch, pump):
    """계산하는 동안에도 창을 쓸 수 있고, 그사이 사람이 손댄 칸은 결과가 와도 그대로다."""
    go, real = threading.Event(), tape_fit.identify
    monkeypatch.setattr(tape_fit, "identify", lambda *a: (go.wait(20), real(*a))[1])
    tape_fit._senses.cache_clear()
    _page, dlg = tape(SOFT, wait=False)
    assert dlg.judge_line.text() == JUDGING and not dlg.suggest_btn.isEnabled()
    dlg.set_checked("keys", "tape.coh_s0", False)
    dlg.set_checked("keys", "tape.coh_s0", True)
    go.set()
    assert pump(lambda: not dlg._judging)
    assert dlg.suggest_btn.isEnabled()
    assert set(dlg.checked_keys()) == DCB_KEYS | {"tape.coh_s0"}
    assert "1개의 체크를 풀었습니다" in dlg.judge_line.text()


def test_saved_values_keep_their_checks(tape):
    _page, dlg = tape(SOFT, keys=("tape.coh_s0", "tape.coh_g2c"))
    assert set(dlg.checked_keys()) == ENF_KEYS
    assert "정하기 어려움" in _row(dlg, "tape.coh_s0").text() and not dlg.judge_line.isVisibleTo(dlg)
    assert "정하기 어려움" in dlg.warn.text()


def test_a_case_without_data_is_told_and_keeps_its_checks(tape):
    ps = tape.app.project_service
    ps.update_case(replace(ps.load().case("enf_1"), dataset_id=None))
    _page, dlg = tape()
    assert set(dlg.checked_keys()) == DCB_KEYS | ENF_KEYS
    assert dlg.judge_line.text() == "enf_1: 정할 수 있는 변수를 계산하지 못했습니다 — 시험 데이터가 없습니다"


def test_a_failed_calculation_is_told_once(tape, monkeypatch, pump):
    calls = []

    def broken(self, ids, values=None):
        calls.append(ids)
        raise RuntimeError("계산 실패")
    monkeypatch.setattr(tape_fit.TapeFit, "judge", broken)
    _page, dlg = tape()
    assert "계산 실패" in dlg.judge_line.text() and len(calls) == 1
    assert set(dlg.checked_keys()) == DCB_KEYS | ENF_KEYS and dlg.suggest_btn.isEnabled()


def test_closing_during_the_calculation_is_safe(tape, monkeypatch, pump):
    go, real = threading.Event(), tape_fit.identify
    monkeypatch.setattr(tape_fit, "identify", lambda *a: (go.wait(20), real(*a))[1])
    tape_fit._senses.cache_clear()
    page, dlg = tape(wait=False)
    dlg.reject()
    dlg.deleteLater()
    del dlg
    from PySide6.QtCore import QThread
    assert pump(lambda: True) and any(t.isRunning() for t in page.findChildren(QThread))
    go.set()
    assert pump(lambda: not any(t.isRunning() for t in page.findChildren(QThread)))


def test_the_window_speaks_of_coupons(tape):
    """PKG가 아니라 시편으로 말하고, PKG는 고를 수 없다. 두 시편을 함께 쓰므로 처음에는 모두 보인다."""
    _page, dlg = tape()
    box = dlg.pkg_filter
    assert [box.itemText(i) for i in range(box.count())] == ["dcb", "enf", "모든 시편"] and box.currentText() == "모든 시편"
    assert dlg.case_text("enf_1").startswith("enf_1  ·  enf (ENF)") and dlg.visible_cases() == ("dcb_1", "enf_1")
    box.setCurrentIndex(0)
    assert "다른" not in dlg.case_text("enf_1") and dlg.filter_note.text().endswith("시편 dcb")
    texts = [dlg.key_hint.text(), dlg.case_text("dcb_1"), *(dlg.case_list.item(i).toolTip() for i in range(2)),
             *(dlg.key_list.item(i).text() + dlg.key_list.item(i).toolTip() for i in range(dlg.key_list.count()))]
    assert not any("PKG" in t for t in texts)


def test_a_pkg_stage_does_not_offer_coupons(tape, make_window, tmp_path, project):
    from ap_pkg_matfit.domain.geometry import tape_package
    from ap_pkg_matfit.domain.tape_coupon import default_coupon

    app = project.app()
    app.project_service.update_package(tape_package("dcb_x", default_coupon("dcb")))
    page = make_window(app).pages["stage"]
    page.picker.choose(project.recipe_path)
    dlg = page.picker_dialog(0)
    assert [dlg.pkg_filter.itemText(i) for i in range(dlg.pkg_filter.count())] == ["pkg_a", "모든 PKG"]
    assert dlg.warn.text() == "" or "시편" not in dlg.warn.text()
    assert not dlg.judge_line.isVisibleTo(dlg) and "PKG 재료 × 재료 모델" in dlg.key_hint.text()


def test_different_material_names_are_told_in_coupon_words(tape):
    app = tape.app
    pkg = app.project_service.load().package("enf")
    app.project_service.update_package(replace(pkg, layers=tuple(replace(la, material="glue" if la.material == "tape" else la.material)
                                                                for la in pkg.layers), tape=replace(pkg.tape, tape_material="glue")))
    app.recipe_links.confirm_combos("tape", "tape_std", ("enf",))
    page, _dlg = tape(wait=False)
    note = page.sync_package()
    assert note.startswith("⚠ 단계의 시편들이 서로 다른 재료 이름을 씁니다") and "PKG" not in note


def test_the_yield_reminder_is_one_line_for_one_plate(tape):
    page, _dlg = tape(wait=False)
    rows = [page.issue_table.item(r, 1).text() for r in range(page.issue_table.rowCount())]
    told = [t for t in rows if "항복 응력보다 낮은지" in t]
    assert len(told) == 1 and told[0].startswith("케이스 dcb_1, enf_1: 판의 최대 응력이 약"), rows


def test_a_new_tape_stage_offers_the_tape_values(tape):
    """계획 대상이 아직 PKG인 새 단계에서도 시편의 변수를 고를 수 있고, 확인하면 계획 대상이 시편이 된다."""
    page, _dlg = tape(wait=False)
    page.model.recipe["project_inputs"]["package"] = "pkg_a"
    dlg = page.picker_dialog(0)
    assert set(dlg.checked_keys()) == DCB_KEYS | ENF_KEYS
    page.apply_pick(0, dlg.checked_cases(), dlg.checked_keys())
    assert page.recipe_package() == "dcb" and page.message.text().startswith("계획 대상을 확정한 시편 dcb(으)로 맞췄습니다(이전 pkg_a)")


def test_the_recommend_button_uses_the_same_judgement(tape):
    """[변수 추천]도 같은 계산을 쓴다: "수치 근거 없음"이나 참고값표 규칙이라고 하지 않는다."""
    _page, dlg = tape(SOFT)
    dlg.suggest_btn.click()
    assert set(dlg.checked_keys()) == DCB_KEYS
    text = dlg.advice_line.text()
    assert text.startswith("추천: 변수 2개(시편의 하중 곡선을 계산한 기준)") and "정하기 어려움 2개" in text
    assert "근거: 시편 곡선 계산, 추정" in text and "수치 근거 없음" not in text and "규칙" not in text
    row = _row(dlg, "tape.coh_s0")
    assert row.text().count("정하기 어려움") == 1 and "선택 추천" in row.text()
    assert "거의 바뀌지 않음" in row.toolTip() and "고정값 0.4 (기준값)" in row.toolTip()
