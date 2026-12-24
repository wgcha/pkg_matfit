"""2. 모델 › 테이프 고속 탭(계약 stage28-tape-impact §10): 만들기 → 미리보기 → 확정 → 케이스, 도식·어림 줄, 시편·시험기가 없을 때의
안내, 다시 확정할 범위, 소형충격 탭과 시험기 설정 맞추기.

치수·재료 값은 일반 예시값이고 시험기는 내장 대역, 솔버는 Mock이다."""
from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QAbstractScrollArea

from ap_pkg_matfit.domain.rig import STANDIN_RIG_ID
from ap_pkg_matfit.ui.pages.combo_tabs import package_makeup
from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO, TODO
from ap_pkg_matfit.ui.pages.tape_impact_panel import EMPTY_TEXT, LOAD_HINT, NO_RIG, TapeImpactPanel
from tests.fixtures.tape_impact import (CASES, FRAME_A, FRAME_B, METHOD, ImpactProject, make_impact_project,
                                        tape_impact_registered)

KEY = "tape_impact"
DIAMETER = "jig_plate.opening.diameter_mm"


@pytest.fixture(scope="module", autouse=True)
def _registered():
    with tape_impact_registered():
        yield


@pytest.fixture(scope="module")
def made(tmp_path_factory, _registered) -> Path:  # noqa: ANN001
    return make_impact_project(tmp_path_factory.mktemp("impact_tab"))[0].root


@pytest.fixture
def open_tab(made, tmp_path, make_window):  # noqa: ANN001, ANN201
    """(앱 고치기) → (앱, 모델 페이지, 패널): 확정까지 마친 프로젝트를 1280×720 창으로 연 상태."""
    def open_(before=lambda _app: None):  # noqa: ANN001, ANN202
        root = Path(shutil.copytree(made, tmp_path / "p", ignore=shutil.ignore_patterns(".runtime")))
        app = ImpactProject(root).app()
        before(app)
        win = make_window(app)
        win.resize(1280, 720)
        mp = win.pages["model"]
        win.tabs.setCurrentWidget(mp)
        mp.sub_tabs.setTabVisible(mp.tab_index[KEY], True)
        mp.sub_tabs.setCurrentIndex(mp.tab_index[KEY])
        return app, mp, mp.test_panels[KEY]
    return open_


@pytest.fixture
def tab(open_tab):  # noqa: ANN001, ANN201
    return open_tab()


def _bare(app) -> None:  # noqa: ANN001
    """케이스와 시험 레시피가 없는 프로젝트로 만든다."""
    for cid in CASES:
        app.project_service.delete_case(cid)
    app.recipe_links.service(KEY).delete_method(METHOD)


def _no_specimen(app) -> None:  # noqa: ANN001
    _bare(app)
    m = app.project_service.load()
    app.project_service.save(replace(m, packages=m.packages[:1], specimens=m.specimens[:1]))


def _run(tp, pump, act) -> None:  # noqa: ANN001
    assert act() is not False, tp.message.text()
    assert pump(lambda: not tp.task_busy(), 60), tp.message.text()


def _steps(tp) -> list[tuple[str, str]]:  # noqa: ANN001
    return [(state, badge.text().partition(": ")[2]) for state, badge in zip(tp.steps.states, tp.steps.steps)]


def _states(tp) -> dict[str, str]:  # noqa: ANN001
    return {k: s.state for k, s in tp._mine().items()}                                              # noqa: SLF001


def _checks(tp) -> list[tuple[str, str]]:  # noqa: ANN001
    t = tp.check_table
    return [(t.item(r, 0).text(), t.item(r, 1).text()) for r in range(t.rowCount())]


# ---------------------------------------------------------------- 화면

def test_tabs_fit_a_small_screen(tab, pump):
    _app, mp, tp = tab
    assert isinstance(tp, TapeImpactPanel) and mp.sub_tabs.tabText(mp.tab_index[KEY]) == "테이프 고속"
    assert [tp.tabs.tabText(i) for i in range(tp.tabs.count())] == ["시험기", "지그·치수", "케이스별 하중", "대상 시편", "시편별 확정 현황"]
    assert tp.method_id == METHOD and _steps(tp) == [(DONE, "저장됨"), (DONE, "통과 2/2"), (DONE, "확정 2/2")]
    assert {package_makeup(p) for p in tp._packages} == {"듀폰 프레임"}                                # noqa: SLF001
    win = mp.window()
    for key in tp.tab_keys():
        tp.show_tab(key)
        pump(lambda: False, 0.2)
        assert win.minimumSizeHint().width() <= 1280 and win.minimumSizeHint().height() <= 720
        wide = [a for a in tp.findChildren(QAbstractScrollArea) if a.isVisible() and a.horizontalScrollBar().maximum() > 0
                and a is not tp.check_table]
        assert not wide and win.tabs._outer[mp].horizontalScrollBar().maximum() == 0, (key, wide)     # noqa: SLF001
    tp.show_tab("jig")
    pump(lambda: False, 0.2)
    rects = [QRect(w.mapTo(tp, QPoint(0, 0)), w.size()) for w in (tp.scroll, tp.diagram_box, tp.generate_btn)]
    assert not rects[0].intersects(rects[1]) and not rects[1].intersects(rects[2]) and rects[0].height() >= 200


def test_from_new_recipe_to_a_case(open_tab, pump):
    app, _mp, tp = open_tab(_bare)
    assert _steps(tp)[0][0] == TODO and not tp.method_editor.isEnabled() and not tp.generate_btn.isEnabled()
    tp.new_btn.click()
    assert tp.method_id == "tape_impact_std" and tp.method().rig.rig_id == STANDIN_RIG_ID
    assert tp.method().applies_to == (FRAME_A, FRAME_B) and tp.method_editor.isEnabled()
    _run(tp, pump, tp.apply_and_generate)
    assert tp.message.text().startswith("미리보기 완료 · 통과 2/2") and _checks(tp) and {r for _n, r in _checks(tp)} == {"통과"}
    assert {n for n, _c in tp.viewer.canvas.legend} >= {"받침", "듀폰 지그 판", "창판", "테이프", "팁"}
    assert "확정" not in _states(tp).values()                                                # 미리보기는 확정하지 않는다
    _run(tp, pump, tp.confirm)
    assert set(_states(tp).values()) == {"확정"} and _steps(tp)[2] == (DONE, "확정 2/2")
    tp.show_tab("loads")
    tp.loads.new_pkg.setCurrentIndex(tp.loads.new_pkg.findData(FRAME_B))
    cid = tp.loads.add_load_case()
    case = app.project_service.load().case(cid)
    assert cid == FRAME_B and cid in tp.loads.table.item(0, 0).text()                         # 짧은 이름(조건은 옆 칸에)
    assert case.test_id == "tape.impact@1" and case.test_recipe_id == f"tape_impact_std--{FRAME_B}"
    tp.loads.table.item(0, tp.loads.col["velocity"]).setText("2500")
    assert tp.save_loads(), tp.load_message.text()
    assert dict(app.project_service.load().case(cid).load)["velocity"] == 2500.0 and tp.loads.hint.text() == LOAD_HINT


def test_shape_and_focus_change_the_diagram(tab, pump):
    _app, mp, tp = tab
    ed, d = tp.method_editor, tp.diagram
    tp.show_tab("jig")
    mp.window().activateWindow()
    assert tp.diagram_key(ed.opening.spins["diameter_mm"]) == DIAMETER and tp.diagram_key(ed.fields["tip.diameter_mm"]) == "tip.diameter_mm"
    ed.opening.shape_buttons["rect"].click()
    assert not d.place.round_hole and d.values["jig_plate.opening.shape"] == "rect" and ed.dirty
    ed.opening.spins["size_b_mm"].setValue(22.0)
    ed.opening.spins["offset_b_mm"].setValue(0.5)
    assert (d.place.hole.size_b, d.place.hole.b) == (22.0, 0.5)
    ed.focus_key("jig_plate.opening.size_b_mm")
    assert pump(lambda: d.focus_key == "jig_plate.opening.size_b_mm", 3)
    ed.focus_key("supports.span_mm")
    assert pump(lambda: d.focus_key == "supports.span_mm", 3)
    assert _steps(tp)[0] == (REDO, "미저장") and tp.unsaved


def test_other_screens_name_the_specimen(tab):
    _app, mp, _tp = tab
    page = mp.window().pages["data"]
    page.refresh_cases()
    tips = {page.case_table.item(r, 0).text(): page.case_table.item(r, 0).toolTip() for r in range(page.case_table.rowCount())}
    assert set(tips) == set(CASES) and all(f"시편 {CASES[c][0]} (듀폰 프레임)" in t for c, t in tips.items())


def test_3d_view_stays_while_editing(tab, pump):
    """칸을 고쳐도 이미 그린 모델은 다시 그리지 않고(돌려 본 시점 유지), 시험기 탭에서 고치면 시험기를 계속 보인다."""
    _app, _mp, tp = tab
    tp.show_tab("jig")
    _run(tp, pump, tp.apply_and_generate)
    canvas, drawn = tp.viewer.canvas, []
    real = canvas.set_mesh
    canvas.set_mesh = lambda *a, **k: drawn.append(1) or real(*a, **k)
    tp.method_editor.fields["tip.length_mm"].setValue(18.0)
    tp.method_editor.opening.shape_buttons["rect"].click()
    assert not drawn and tp.view_title.text() == f"{METHOD}--{FRAME_A}"
    tp.show_package(FRAME_B)
    assert drawn and tp.view_title.text() == f"{METHOD}--{FRAME_B}"
    tp.show_tab("rig")
    assert tp.view_title.text().startswith("시험기 ")
    drawn.clear()
    tp.rig_box.center_spins[2].setValue(tp.rig_box.center_spins[2].value() + 0.5)
    assert tp.rig_box.flush_interface() and not drawn and tp.view_title.text().startswith("시험기 ")
    tp.show_tab("jig")
    assert drawn and tp.view_title.text() == f"{METHOD}--{FRAME_B}"


# ---------------------------------------------------------------- 하중의 어림 줄

def test_estimate_line_follows_the_load(tab, pump):
    app, _mp, tp = tab
    tp.show_tab("loads")
    first = tp.estimate_label.text()
    assert first.startswith("imp_a: 충격 에너지 100 mJ / 필요한 에너지 ") and "ms에 떨어짐" in first
    assert not tp.estimate_warning.isVisible()
    tp.loads.table.item(0, tp.loads.col["velocity"]).setText("300")                          # 저장하지 않은 값으로 본다
    assert pump(lambda: "떨어지지 않음" in tp.estimate_label.text(), 5) and tp.estimate_warning.isVisible()
    tp.loads.select_case("imp_b")
    assert pump(lambda: tp.estimate_label.text().startswith("imp_b: "), 5)
    app.project_service.update_baseline({}, clear=["tape.coh_t0"])
    tp.reload_project()
    assert pump(lambda: not tp.estimate_label.isVisible(), 5)
    text = tp.estimate_warning.text()
    assert text.startswith("⚠ imp_b: 테이프(tape)의 ") and text.endswith("값이 없어 어림할 수 없습니다 — 시편 설계 탭의 재료 표에 넣으세요")


def test_estimate_is_only_solved_on_its_tab(tab, pump, monkeypatch):
    from ap_pkg_matfit.ui.pages import tape_impact_panel as mod

    _app, _mp, tp = tab
    calls: list[int] = []
    real = mod.estimate
    monkeypatch.setattr(mod, "estimate", lambda *a: calls.append(1) or real(*a))
    tp.show_tab("jig")
    for v in (18.0, 17.0, 16.0):
        tp.method_editor.fields["tip.diameter_mm"].setValue(v)
    pump(lambda: False, 0.5)
    assert not calls
    tp.show_tab("loads")
    assert len(calls) == 1
    for v in ("2100", "2200", "2300"):
        tp.loads.table.item(0, tp.loads.col["velocity"]).setText(v)
    assert pump(lambda: len(calls) == 2, 3) and not pump(lambda: len(calls) > 2, 0.5)         # 이어서 고치면 한 번만


# ---------------------------------------------------------------- 없는 것·틀린 값의 안내

def test_no_specimen_leads_to_the_design_tab(open_tab):
    _app, mp, tp = open_tab(_no_specimen)
    assert tp.applies.table.placeholder == EMPTY_TEXT
    tp.new_btn.click()
    assert tp.method().applies_to == () and _steps(tp)[1] == (TODO, "시편 없음")
    assert not tp.generate_btn.isEnabled() and not tp.confirm_btn.isEnabled()
    tp.show_tab("applies")
    assert tp.make_frame_btn.isVisible()
    tp.make_frame_btn.click()
    assert mp.sub_tabs.currentIndex() == mp.pkg_tab_index and mp.side_buttons["tape"].isChecked() and mp.coupon_editor.is_frame
    mp.coupon_editor.new_btn.click()
    mp.sub_tabs.setCurrentIndex(mp.tab_index[KEY])
    assert [p.package_id for p in tp._packages] == ["dupont"] and not tp.make_frame_btn.isVisible()       # noqa: SLF001
    assert _steps(tp)[1] == (TODO, "통과 0/1") and tp.method().applies_to == ("dupont",)


def test_no_rig_leads_to_the_rig_tab(open_tab, monkeypatch):
    found = {}

    def empty(app) -> None:  # noqa: ANN001
        _bare(app)
        found["entries"] = app.rigs.library.entries
        monkeypatch.setattr(app.rigs.library, "entries", lambda _kind: ())                    # 내장 시험기도 없는 설치
    app, _mp, tp = open_tab(empty)
    assert tp.rig_box.current_rig() is None and _steps(tp)[0] == (TODO, "시험기 없음")
    tp.show_tab("jig")
    tp.new_btn.click()
    assert tp.method_id is None and tp.message.text() == NO_RIG and tp.tabs.currentIndex() == tp.tab_index("rig")
    monkeypatch.setattr(app.rigs.library, "entries", found["entries"])
    tp.reload()                                                                              # 시험기가 생겼다
    assert tp.rig_box.current_rig().model.rig_id == STANDIN_RIG_ID
    tp.new_btn.click()
    assert tp.method_id == "tape_impact_std" and _steps(tp)[0][0] == DONE


def test_bad_value_leads_to_its_field(tab, pump):
    _app, mp, tp = tab
    ed = tp.method_editor
    ed.fields["tip.diameter_mm"].setValue(27.0)                                              # 구멍보다 큰 팁은 저장하지 않는다
    tp.generate_btn.click()
    pump(lambda: not tp.task_busy(), 60)
    assert "구멍 가장자리에" in tp.message.text() and ed.dirty
    tp.show_tab("applies")
    assert tp.goto_issue_field() and tp.tabs.currentIndex() == tp.tab_index("jig")            # 저장을 막은 값도 고칠 칸으로 간다
    assert ed.fields["tip.diameter_mm"].lineEdit().selectedText()
    ed.fields["tip.diameter_mm"].setValue(20.0)
    mp.sub_tabs.setCurrentIndex(mp.pkg_tab_index)
    mp.sub_tabs.setCurrentIndex(mp.tab_index[KEY])
    assert ed.fields["tip.diameter_mm"].value() == 20.0


def test_support_out_of_the_stage_is_told_at_its_field(tab):
    ed = tab[2].method_editor
    assert not ed.messages["supports"].text()
    ed.fields["supports.offset_a_mm"].setValue(200.0)
    assert "스테이지" in ed.messages["supports"].text()


def test_specimen_that_does_not_fit_leads_to_the_span(tab, pump):
    app, mp, tp = tab
    ps = app.project_service
    b = ps.load().package(FRAME_B)
    ps.update_package(replace(b, frame=replace(b.frame, panel_a_mm=45.0)))                   # 받침 안쪽 간격보다 큰 창판
    mp.reload_project()
    _run(tp, pump, tp.apply_and_generate)
    assert FRAME_B in tp.message.text() and _checks(tp) == [("입력 검사", "실패")]
    assert _states(tp)[FRAME_A] == "확정"                                                    # 맞는 시편은 그대로다
    tp.show_tab("applies")
    assert tp.goto_issue_field()
    assert "받침 사이(40 mm)에 들어가지 않습니다" in tp.issue_guide.text() and tp.tabs.currentIndex() == tp.tab_index("jig")
    assert tp.method_editor.fields["supports.span_mm"].lineEdit().selectedText()


# ---------------------------------------------------------------- 저장하지 않은 값·다시 확정

def test_unsaved_values_are_kept_and_saved_first(tab, pump):
    app, mp, tp = tab
    ed, svc = tp.method_editor, app.recipe_links.service(KEY)
    ed.fields["tip.length_mm"].setValue(18.0)
    assert mp.unsaved and tp.unsaved and _steps(tp)[0] == (REDO, "미저장")
    mp.sub_tabs.setCurrentIndex(mp.pkg_tab_index)
    mp.sub_tabs.setCurrentIndex(mp.tab_index[KEY])
    assert ed.dirty and tp.copy_method() == f"{METHOD}_2"                                    # 복사 전에 원본을 저장한다
    assert svc.method(METHOD).spec.tip.length_mm == 18.0 and not ed.dirty
    ed.fields["tip.length_mm"].setValue(16.0)
    _run(tp, pump, tp.confirm)
    assert svc.method(f"{METHOD}_2").spec.tip.length_mm == 16.0 and not mp.unsaved


def test_changed_specimen_or_jig_decides_what_to_confirm_again(tab, pump):
    _app, mp, tp = tab
    tp.show_package(FRAME_B)
    tp.pkg_tab_requested.emit()
    ce = mp.coupon_editor
    assert ce.coupon_id == FRAME_B and ce.is_frame                                           # 보던 시편을 연다
    ce.fields["tape_width_mm"].setValue(2.5)
    assert _steps(tp)[1] == (REDO, "시편 미저장") and mp.save_package(), mp.pkg_message.text()
    assert _states(tp) == {FRAME_A: "확정", FRAME_B: "재확정 필요"} and "테이프 고속" in mp.pkg_message.text()
    mp.sub_tabs.setCurrentIndex(mp.tab_index[KEY])
    _run(tp, pump, tp.confirm)
    assert set(_states(tp).values()) == {"확정"}
    tp.method_editor.fields["jig_plate.thickness_mm"].setValue(4.5)                           # 지그 판은 모든 시편이 쓴다
    _run(tp, pump, tp.apply_and_generate)
    assert set(_states(tp).values()) == {"재확정 필요"} and _steps(tp)[2][0] == REDO
    assert tp.notice.isVisibleTo(tp) and "다시 확정 필요" in tp.notice.text()


# ---------------------------------------------------------------- 소형충격 탭과 시험기 설정 맞추기

def test_rig_settings_are_the_same_in_both_tabs(tab, pump):
    app, mp, tp = tab
    chit = mp.test_panels["impact"]
    mp.sub_tabs.setTabVisible(mp.tab_index["impact"], True)
    tp.show_tab("rig")
    z = tp.rig_box.center_spins[2].value()
    # 소형충격에서 바꾼 설정(saved)이 이 탭의 칸과 확정 상태에 온다. 고치던 지그 칸은 그대로다
    tp.method_editor.fields["tip.length_mm"].setValue(18.0)
    mp.sub_tabs.setCurrentIndex(mp.tab_index["impact"])
    chit.rig_box.select_rig(STANDIN_RIG_ID)
    chit.rig_box.center_spins[2].setValue(z + 0.5)
    assert chit.rig_box.flush_interface()
    mp.sub_tabs.setCurrentIndex(mp.tab_index[KEY])
    assert tp.rig_box.center_spins[2].value() == pytest.approx(z + 0.5)
    assert set(_states(tp).values()) == {"재확정 필요"} and tp.method_editor.fields["tip.length_mm"].value() == 18.0
    # 반대쪽(saved)
    tp.rig_box.center_spins[2].setValue(z)
    assert tp.rig_box.flush_interface()
    mp.sub_tabs.setCurrentIndex(mp.tab_index["impact"])
    assert chit.rig_box.center_spins[2].value() == pytest.approx(z)
    # 새로 가져온 시험기(imported)도 두 탭에 있다
    for me, other in ((chit, tp), (tp, chit)):
        rid = f"rig_{'chit' if me is chit else 'tape'}"
        mp.sub_tabs.setCurrentWidget(me)
        _run(me, pump, lambda box=me.rig_box, r=rid: box.import_rig(str(app.standin_rig), r))
        mp.sub_tabs.setCurrentWidget(other)
        assert other.rig_box.rig_combo.findData(rid) >= 0
    assert tp.method_id == METHOD
