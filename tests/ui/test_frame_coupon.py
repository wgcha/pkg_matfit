"""단계 28 B2 시편 설계 탭의 듀폰 프레임(계약 stage28-tape-impact §10 첫 단락): 만들기·저장·다시 열기, 세 종류 바꾸기, 검사 글,
재료 표의 속도 열, 치수 도식, 다른 화면 목록. 치수·재료 값은 모두 예시 값이다."""
from __future__ import annotations

from dataclasses import replace

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtGui import QFocusEvent
from PySide6.QtWidgets import QApplication, QLabel

from ap_pkg_matfit.domain.cohesive import COH_REQUIRED
from ap_pkg_matfit.domain.geometry import frame_package
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from ap_pkg_matfit.domain.tape_frame import new_frame
from ap_pkg_matfit.ui.coupon_diagram import FRAME_DESCRIPTIONS
from ap_pkg_matfit.ui.pages.material_table import COHESIVE_COLUMNS, PARAMS
from ap_pkg_matfit.ui.variable_diagram import ACCENT
from tests.fixtures.specimen_dialogs import confirm_manage

RATE = {"coh_t1": "0.8", "coh_edot_t": "50", "coh_g1c_inf": "1.2", "coh_edot_g1": "200"}       # 속도 값(예시)


def _open(make_window, app):
    """(모델 페이지, 편집기, 재료 표): 테이프 쪽의 [듀폰 프레임]."""
    mp = make_window(app).pages["model"]
    assert mp.show_side("tape")
    mp.coupon_editor.kind_buttons["dupont"].click()
    return mp, mp.coupon_editor, mp.material_table


def _frames(app) -> dict:
    return {p.package_id: p.frame for p in app.project_service.load().packages if p.frame is not None}


def _shown(mt) -> set[str]:
    return {p for i, p in enumerate(PARAMS) if not mt.table.isColumnHidden(2 + i)}


def test_make_save_and_reopen(make_window, project):
    app = project.app()
    mp, ce, mt = _open(make_window, app)
    assert ce.is_frame and ce.note.text() == "듀폰 프레임 시편이 없습니다. [새로 만들기]를 누르세요."
    assert not any(w.isEnabled() for w in ce.fields.values())
    ce.new_btn.click()
    first = new_frame()
    assert ce.coupon_id == "dupont" and _frames(app) == {"dupont": first}                    # 바로 저장
    assert mt._rows == [(first.tape_material, "cohesive"), (first.panel_material, "elastic")]
    # 속도 열은 처음부터 보인다
    assert mt.extra_check.isChecked() and _shown(mt) == {"rho", "nu", "static_e", *COHESIVE_COLUMNS}
    want = replace(first, tape_a_mm=28.0, tape_b_mm=24.0, tape_width_mm=2.5, tape_thickness_mm=0.15, tape_material="tape_x",
                   panel_a_mm=33.0, panel_b_mm=31.0, panel_thickness_mm=2.0, panel_material="glass_x")
    for key, w in ce.fields.items():
        value = getattr(want, key)
        w.setText(value) if key.endswith("material") else w.setValue(value)
    ce.sync_materials()                                                                       # 칸을 떠남
    for param, text in RATE.items():
        mt.set_value("tape_x", param, text)
    assert mp.save_package() and mp.pkg_message.text().startswith("시편 저장됨"), mp.pkg_message.text()
    assert _frames(app) == {"dupont": want}
    # 다시 열기: 저장된 종류·치수·재료 값 그대로, 미저장 아님
    mp = make_window(project.app()).pages["model"]
    ce, mt = mp.coupon_editor, mp.material_table
    assert mp.show_side("tape") and ce.is_frame and ce.package() == frame_package("dupont", want)
    assert {p: float(mt.cell_text("tape_x", p)) for p in RATE} == {p: float(t) for p, t in RATE.items()}
    assert not mp.unsaved_package()


def test_three_kinds(make_window, project):
    app = project.app()
    mp, ce, mt = _open(make_window, app)
    ce.kind_buttons["dcb"].click()
    ce.new_btn.click()
    ce.arm_material_edit.setText("plate_x")
    ce.tape_material_edit.setText("tape_x")
    ce.tape_thickness_spin.setValue(0.3)
    assert mp.save_package(), mp.pkg_message.text()
    assert not mt.extra_check.isChecked()
    # 프레임은 DCB의 테이프 재료 이름만 물려받고, 칸은 자기 것만 보인다
    ce.kind_buttons["dupont"].click()
    ce.new_btn.click()
    assert _frames(app) == {"dupont": new_frame("tape_x", "panel")}
    assert ce.tape_a_spin.isVisibleTo(ce) and not ce.length_spin.isVisibleTo(ce) and mt.extra_check.isChecked()
    # 바꾸기를 취소하면 고친 값이 남고, 버리면 저장본으로 돌아간다
    ce.panel_a_spin.setValue(40.0)
    ce.tape_material_edit.setText("tape_y")
    mp.confirm_switch = lambda _to: "cancel"
    assert not ce.select_kind("dcb") and ce.kind_buttons["dupont"].isChecked()
    assert ce.panel_a_spin.value() == 40.0 and ce.tape_material_edit.text() == "tape_y" and mp.unsaved_package()
    assert ce.copy_coupon() is None and "먼저 [시편 저장]하세요" in ce.note.text()
    mp.confirm_switch = lambda _to: "discard"
    assert ce.select_kind("dcb") and ce.coupon_id == "dcb" and ce.tape_thickness_spin.value() == 0.3
    assert ce.length_spin.isVisibleTo(ce) and not ce.tape_a_spin.isVisibleTo(ce)
    assert not mt.extra_check.isChecked() and _shown(mt) == {"rho", "nu", "static_e", *COH_REQUIRED}
    assert ce.select_kind("dupont") and ce.coupon() is not None and ce.package().frame == new_frame("tape_x", "panel")
    # 체크 칸은 DCB·ENF와 프레임을 따로 기억한다
    mt.extra_check.setChecked(False)
    assert ce.select_kind("enf") and not mt.extra_check.isChecked()
    mt.extra_check.setChecked(True)
    assert ce.select_kind("dupont") and not mt.extra_check.isChecked()
    assert ce.copy_coupon() == "dupont_2" and set(_frames(app)) == {"dupont", "dupont_2"}
    confirm_manage(mp)
    assert ce.delete_coupon() and set(_frames(app)) == {"dupont"} and ce.coupon_id == "dupont"


def test_frame_first_then_dcb_takes_only_the_tape_name(make_window, project):
    app = project.app()
    app.project_service.update_package(frame_package("frame_a", replace(new_frame(), tape_thickness_mm=0.7)))
    _mp, ce, _mt = _open(make_window, app)
    ce.kind_buttons["dcb"].click()
    ce.new_btn.click()
    assert ce.package().tape == replace(default_coupon("dcb"), tape_material="tape", arm_material="arm")


@pytest.mark.parametrize("changes, words", [
    ({"tape_a_mm": 60.0}, "창판"), ({"tape_width_mm": 25.0}, "폭"), ({"panel_thickness_mm": 0.0}, "두께"),
    ({"panel_material": ""}, "재료"), ({"panel_material": "tape"}, "재료")])
def test_errors_block_save(make_window, project, changes, words):
    app = project.app()
    mp, ce, _mt = _open(make_window, app)
    ce.new_btn.click()
    before = _frames(app)
    for key, value in changes.items():
        w = ce.fields[key]
        w.setText(value) if key.endswith("material") else w.setValue(value)
    assert not ce.check_now() and words in ce.note.text() and not mp.pkg_save_btn.isEnabled()
    assert not mp.save_package() and _frames(app) == before


def test_diagram_highlights_every_field(make_window, project):
    mp, ce, _mt = _open(make_window, project.app())
    ce.new_btn.click()
    d = mp.coupon_preview.diagram

    def accent() -> int:
        img = d.grab().toImage()
        return sum(img.pixelColor(x, y) == ACCENT for x in range(img.width()) for y in range(img.height()))
    assert set(FRAME_DESCRIPTIONS) == set(ce.fields) and len(ce.fields) == 10
    plain = accent()
    for key, w in ce.fields.items():
        QApplication.sendEvent(w, QFocusEvent(QEvent.FocusIn))
        assert d.focus_key == key and d.describe(key) and accent() > plain, key
    for changes in ({"tape_a_mm": 90.0}, {"tape_width_mm": 80.0}, {"tape_a_mm": 0.0, "panel_a_mm": 0.0}):      # 틀린 값도 그린다
        d.set_values({**d.values, **changes})
        assert not d.grab().isNull()
    ce.kind_buttons["dcb"].click()                                                            # 없는 칸의 강조는 지운다
    assert d.focus_key == ""


def test_other_screens_leave_frames_out(make_window, project):
    app = project.app()
    app.project_service.update_package(frame_package("frame_a", new_frame()))
    win = make_window(app)
    mp = win.pages["model"]
    assert [mp.pkg_combo.itemData(i) for i in range(mp.pkg_combo.count())] == ["pkg_a"]
    assert mp.bend.new_method() and mp.bend.applies.packages == mp.chit.applies.packages == ["pkg_a"]
    vp = win.pages["verify_plan"]
    vp._read_project()
    assert [p.package_id for p in vp._pkgs] == ["pkg_a"]


def test_fits_1280x720(make_window, project, pump):
    mp, ce, _mt = _open(make_window, project.app())
    win = mp.window()
    win.resize(1280, 720)
    win.tabs.setCurrentWidget(mp)
    ce.new_btn.click()
    pump(lambda: False, 0.3)
    assert win.minimumSizeHint().width() <= 1280 and win.minimumSizeHint().height() <= 720
    note = next(w for w in ce.findChildren(QLabel) if "테이프 고속 탭의 지그·치수에서 고칩니다" in w.text())
    view = win.centralWidget().mapToGlobal(win.centralWidget().rect().bottomRight())
    for w in (*ce.fields.values(), note, mp.coupon_preview.diagram):
        at = w.mapToGlobal(w.rect().bottomRight())
        assert w.isVisible() and at.x() <= view.x() and at.y() <= view.y(), w
