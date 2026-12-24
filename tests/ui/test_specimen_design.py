"""2. 모델 › 시편 설계 탭 고침: PKG가 없는 프로젝트, 시편이 함께 쓰는 재료, 저장 안 한 편집, 저장 단추 자리, 시험 레시피의 대상.
치수·재료 값은 모두 예시 값이다."""
from __future__ import annotations

from dataclasses import replace

import pytest
from PySide6.QtCore import QCoreApplication, QPoint, QRect
from PySide6.QtGui import QCloseEvent

from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.geometry import is_tape, tape_package
from ap_pkg_matfit.domain.tape_coupon import default_coupon


def _empty(project):
    """PKG도 시편도 없는 프로젝트의 앱."""
    app = project.app()
    app.project_service.save(replace(app.project_service.load(), packages=(), specimens=(), cases=()))
    return app


def _pkgs(app) -> dict:
    return {p.package_id: p for p in app.project_service.load().packages if not is_tape(p)}


# ------------------------------------------------------------------------------ PKG가 없는 프로젝트
def test_first_pkg_is_made_with_the_button(make_window, project):
    app = _empty(project)
    mp = make_window(app).pages["model"]
    assert mp.pkg_copy_btn.text() == "새로 만들기" and "[새로 만들기]" in mp.pkg_message.text()
    assert not mp.pkg_save_btn.isEnabled() and not mp.package_editor.isEnabled()
    assert not mp.save_package() and _pkgs(app) == {}                 # 예전에는 ID ""로 저장했다
    mp.pkg_new_id.setText("Bad ID")
    mp.pkg_copy_btn.click()
    assert _pkgs(app) == {} and "소문자" in mp.pkg_message.text()
    mp.pkg_new_id.clear()
    mp.pkg_copy_btn.click()
    assert list(_pkgs(app)) == ["pkg_a"] and len(_pkgs(app)["pkg_a"].layers) == 2
    assert mp.pkg_copy_btn.text() == "PKG 복사" and mp.pkg_combo.currentData() == "pkg_a"
    mp.package_editor.length_spin.setValue(9.0)
    mp.pkg_save_btn.click()
    assert _pkgs(app)["pkg_a"].length_mm == 9.0, mp.pkg_message.text()


def test_pkg_saved_without_an_id_gets_one(make_window, project):
    """예전에 ID ""로 저장된 프로젝트: 열리고, ID를 정해 저장하면 그 PKG를 대신한다(시편 연결도)."""
    app = project.app()
    ps = app.project_service
    m = ps.load()
    ps.save(replace(m, packages=(replace(m.packages[0], package_id="", length_mm=8.0),),
                    specimens=tuple(replace(s, package_id="") for s in m.specimens)))
    mp = make_window(project.app()).pages["model"]
    assert mp.package_editor.length_spin.value() == 8.0 and "ID가 없습니다" in mp.pkg_message.text()
    mp.pkg_save_btn.click()
    assert list(_pkgs(app)) == [""] and "'새 PKG ID' 칸" in mp.pkg_message.text()
    mp.pkg_new_id.setText("pkg_b")
    mp.pkg_save_btn.click()
    assert list(_pkgs(app)) == ["pkg_b"] and _pkgs(app)["pkg_b"].length_mm == 8.0, mp.pkg_message.text()
    assert {s.package_id for s in ps.load().specimens} == {"pkg_b"} and mp.pkg_combo.currentText() == "pkg_b"


def test_service_refuses_an_empty_id(project):
    ps = project.app().project_service
    pkg = ps.load().packages[0]
    for bad in ("", "  "):
        with pytest.raises(MatfitError, match="PKG ID가 비어 있습니다"):
            ps.update_package(replace(pkg, package_id=bad))


# ------------------------------------------------------------------------------ 테이프 시편
def _tape_side(make_window, app, *coupons: str):
    """DCB·ENF 시편을 저장하고 테이프 쪽을 연 (모델 페이지, 시편 편집기)."""
    for kind in coupons:
        app.project_service.update_package(tape_package(f"{kind}_demo", default_coupon(kind)))
    mp = make_window(app).pages["model"]
    assert mp.show_side("tape")
    return mp, mp.coupon_editor


def test_frame_panel_is_not_the_coupon_arm(make_window, project):
    """새 듀폰 프레임은 테이프 이름만 물려받는다. 재료를 다른 시편과 함께 쓰면 이름 칸 아래에 알린다."""
    app = project.app()
    mp, ce = _tape_side(make_window, app, "dcb", "enf")
    assert ce.shared_labels["arm_material"].text() == "시편 enf_demo도 이 재료를 씁니다."
    ce.kind_buttons["dupont"].click()
    ce.new_btn.click()
    assert (ce.tape_material_edit.text(), ce.panel_material_edit.text()) == ("tape", "panel")
    assert ce.shared_labels["tape_material"].text() == "시편 dcb_demo, enf_demo도 이 재료를 씁니다."
    assert not ce.shared_labels["panel_material"].isVisibleTo(ce)
    ce.panel_material_edit.setText("arm")
    assert ce.check_now() and ce.shared_labels["panel_material"].text() == "시편 dcb_demo, enf_demo도 이 재료를 씁니다."


def test_delete_asks_about_unsaved_material_values_first(make_window, project):
    app = project.app()
    mp, ce = _tape_side(make_window, app, "dcb")
    mt, asked = mp.material_table, []
    mt.set_value("tape", "coh_t0", "0.77")
    ce.confirm_delete = lambda _text: asked.append("확인창") or True
    mp.confirm_switch = lambda to: asked.append(to) or "cancel"
    ce.delete_btn.click()
    assert asked == ["삭제"] and ce.coupon_id == "dcb_demo" and mt.cell_text("tape", "coh_t0") == "0.77"
    mp.confirm_switch = lambda _to: "save"
    ce.delete_btn.click()
    assert ce.coupon_id == "" and app.project_service.load().baseline.as_dict()["tape.coh_t0"] == 0.77


def test_enf_says_where_the_overhang_is_set(make_window, project):
    _mp, ce = _tape_side(make_window, project.app(), "dcb", "enf")
    assert not ce.jig_note.isVisibleTo(ce)
    ce.kind_buttons["enf"].click()
    assert ce.jig_note.isVisibleTo(ce) and "돌출" in ce.jig_note.text() and "테이프 정적 탭의 지그·치수" in ce.jig_note.text()


# ------------------------------------------------------------------------------ 저장 단추와 결과 글의 자리
@pytest.mark.parametrize("size", [(1600, 900), (1280, 800)])
def test_save_and_its_result_are_on_the_first_screen(make_window, project, qapp, size):
    w = make_window(project.app())
    w.resize(*size)
    w.tabs.setCurrentWidget(w.pages["model"])
    mp, ce = w.pages["model"], w.pages["model"].coupon_editor
    mp.show_side("tape")
    ce.new_btn.click()
    for side in ("tape", "pkg"):
        mp.side_buttons[side].click()
        mp.pkg_save_btn.click()
        qapp.processEvents()
        view, save, said, *sides = (QRect(x.mapToGlobal(QPoint(0, 0)), x.size())
                                    for x in (w, mp.pkg_save_btn, mp.pkg_message, *mp.side_buttons.values()))
        assert "저장됨" in mp.pkg_message.text() and view.contains(save) and view.contains(said)
        assert not any(save.intersects(b) for b in sides) and said.top() - save.bottom() < 20


# ------------------------------------------------------------------------------ 창을 닫을 때
def _user_closes(w) -> bool:
    """제목 줄의 ×를 누른 것과 같은 닫기(프로그램의 `close()`와 달리 운영체제가 보낸 것). 닫혔으면 True."""
    QCoreApplication.sendEvent(w.windowHandle(), QCloseEvent())
    return not w.isVisible()


def test_closing_asks_once_about_unsaved_edits(make_window, project):
    app = project.app()
    w = make_window(app)
    mp, stage, asked = w.pages["model"], w.pages["stage"], []
    mp.package_editor.length_spin.setValue(9.0)
    stage.add_btn.click()
    plan = stage.target_path()
    w.ask_unsaved = lambda text: asked.append(text) or "cancel"
    assert not _user_closes(w) and len(asked) == 1 and "PKG pkg_a" in asked[0] and plan in asked[0]
    w.pages["env"].project_open_requested.emit("/없는/폴더")                # 다른 프로젝트를 열 때도 같은 물음
    assert len(asked) == 2 and "다른 프로젝트" in asked[1]
    w.ask_unsaved = lambda _text: "save"
    mp.package_editor.table.item(0, 2).setText("0")                          # 저장하지 못하면 닫지 않는다
    assert not _user_closes(w) and w.tabs.currentWidget() is mp and _pkgs(app)["pkg_a"].length_mm != 9.0
    mp.package_editor.table.item(0, 2).setText("0.2")
    assert _user_closes(w) and _pkgs(app)["pkg_a"].length_mm == 9.0 and (project.root / plan).is_file()


def test_closing_without_edits_or_by_the_program_does_not_ask(make_window, project):
    app = project.app()
    for edit, close in ((False, _user_closes), (True, lambda w: w.close())):
        w = make_window(app)
        w.ask_unsaved = lambda _text: pytest.fail("묻지 않아야 한다")
        if edit:
            w.pages["model"].package_editor.length_spin.setValue(9.0)
        assert close(w)


# ------------------------------------------------------------------------------ 시험 탭과 오가기
@pytest.mark.parametrize("key, side", [("bending", "pkg"), ("impact", "pkg"), ("tape", "tape")])
def test_step_two_leads_to_the_design_tab_and_the_first_specimen_becomes_the_target(make_window, project, key, side):
    """대상이 없는 채 만든 시험 레시피: ②는 시편 설계 탭으로 보내고, 처음 만든 시편이 대상으로 켜진다."""
    mp = make_window(_empty(project)).pages["model"]
    p = mp.test_panels[key]
    p.new_btn.click()
    mp.sub_tabs.setCurrentIndex(mp.tab_index[key])
    noun = "PKG" if side == "pkg" else "시편"
    assert p.method().applies_to == () and p.steps.steps[1].text().endswith(f": {noun} 없음")
    p.steps.clicked.emit(1)
    assert mp.sub_tabs.currentIndex() == mp.pkg_tab_index and mp._tape_side() == (side == "tape")     # noqa: SLF001
    new = mp.pkg_copy_btn if side == "pkg" else mp.coupon_editor.new_btn
    new.click()
    first = ("pkg_a" if side == "pkg" else "dcb",)
    assert p.method().applies_to == first
    mp.pkg_new_id.setText("pkg_b")
    new.click()                                                              # 대상이 이미 있으면 건드리지 않는다
    assert len(p._packages) == 2 and p.method().applies_to == first          # noqa: SLF001
