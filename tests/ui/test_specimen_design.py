"""2. 모델 › 시편 설계 탭 고침: 프로젝트나 PKG가 없을 때, 시편이 함께 쓰는 재료, 저장 안 한 편집, 저장 단추 자리, 시험 레시피의 대상.
치수·재료 값은 모두 예시 값이다."""
from __future__ import annotations

from dataclasses import replace

import pytest
from PySide6.QtCore import QCoreApplication, QPoint, QRect
from PySide6.QtGui import QCloseEvent
from PySide6.QtTest import QTest

from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.geometry import Block, is_tape, tape_package
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from ap_pkg_matfit.ui.pages.material_table import PARAMS
from tests.fixtures.combo_project import BEND_METHOD


def _empty(project):
    """PKG도 시편도 없는 프로젝트의 앱."""
    app = project.app()
    app.project_service.save(replace(app.project_service.load(), packages=(), specimens=(), cases=()))
    return app


def _pkgs(app) -> dict:
    return {p.package_id: p for p in app.project_service.load().packages if not is_tape(p)}


# ------------------------------------------------------------------------------ 프로젝트나 PKG가 없을 때
def test_without_a_project_the_buttons_say_what_to_do_first(make_window, project):
    """첫 실행: project.json이 없는 폴더로 연 창. 프로젝트가 생기면 그대로 쓸 수 있다."""
    made = project.root / "project.json"
    away = made.rename(project.root / "away.json")
    app = project.app()
    mp = make_window(app).pages["model"]
    todo = "1. 환경에서 프로젝트를 먼저 만들거나 여세요"
    buttons = (*mp.manage_buttons(), mp.pkg_save_btn)
    assert [b.text() for b in buttons] == ["새로 만들기", "복사", "ID 변경", "삭제", "PKG 저장"]
    for b in buttons:
        assert not b.isEnabled() and todo in b.toolTip()
    assert todo in mp.pkg_message.text()
    assert not mp.coupon_editor.isVisibleTo(mp) and not mp.pkg_preview.isVisibleTo(mp)
    assert not mp.save_package() and todo in mp.pkg_message.text()           # 시험 탭의 저장도 이 길로 온다
    away.rename(made)
    mp.reload_project()
    assert all(b.isEnabled() for b in buttons)
    assert mp.pkg_preview.isVisibleTo(mp) and mp.package_editor.isEnabled()
    assert todo not in mp.pkg_message.text() + "".join(b.toolTip() for b in buttons)


def test_first_pkg_is_made_with_the_button(make_window, project):
    app = _empty(project)
    mp = make_window(app).pages["model"]
    assert [b.isEnabled() for b in mp.manage_buttons()] == [True, False, False, False] and "[새로 만들기]" in mp.pkg_message.text()
    assert not mp.pkg_save_btn.isEnabled() and not mp.package_editor.isEnabled()
    assert not mp.save_package() and _pkgs(app) == {}                 # 예전에는 ID ""로 저장했다
    mp.pkg_new_id.setText("Bad ID")
    mp.pkg_new_btn.click()
    assert _pkgs(app) == {} and "소문자" in mp.pkg_message.text()
    mp.pkg_new_id.clear()
    mp.pkg_new_btn.click()
    assert list(_pkgs(app)) == ["pkg_a"] and len(_pkgs(app)["pkg_a"].layers) == 2
    assert all(b.isEnabled() for b in mp.manage_buttons()) and mp.pkg_combo.currentData() == "pkg_a"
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
    mp.run_manage_dialog = lambda dlg: asked.append("확인창") or dlg.submit()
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


@pytest.mark.parametrize(("tests", "place"), [
    (("tape_impact",), "테이프 고속 탭의"), (("tape_shear",), "테이프 고속 전단 탭의"),
    (("tape_impact", "tape_shear"), "테이프 고속 전단 탭이나 테이프 고속 탭의"), (("chit",), "[+ 시험]에서 켠 테이프 고속 전단 탭이나 테이프 고속 탭의")])
def test_the_frame_note_names_only_the_tabs_of_the_project(make_window, project, tests, place):
    app = project.app()
    app.project_service.project_tests = lambda: tests
    _mp, ce = _tape_side(make_window, app)
    ce.kind_buttons["dupont"].click()
    assert ce.jig_note.text() == f"듀폰 지그 판과 구멍은 {place} 지그·치수에서 고칩니다."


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
        # 숨은 단추는 처음 크기(640×480)를 그대로 갖고 있어 겹침 비교에서 뺀다. 압축 시편이 없는 이 프로젝트에서 숨는 것은 압축 시편 단추뿐
        shown = {k: b for k, b in mp.side_buttons.items() if b.isVisibleTo(mp)}
        assert list(shown) == ["pkg", "tape"] and not mp.side_buttons["compression"].isVisibleTo(mp)
        view, save, said, *sides = (QRect(x.mapToGlobal(QPoint(0, 0)), x.size())
                                    for x in (w, mp.pkg_save_btn, mp.pkg_message, *shown.values()))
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


def _typing(w, tab: int, box, cell: tuple[int, int] | None, text: str) -> None:
    """2. 모델의 `tab`에서 숫자 칸(`cell` = None)이나 표 칸에 값을 치고 Enter·Tab은 누르지 않는다."""
    w.activateWindow()
    QCoreApplication.processEvents()                                          # 창이 앞에 와야 초점이 생긴다
    w.tabs.setCurrentWidget(w.pages["model"])
    w.pages["model"].sub_tabs.setCurrentIndex(tab)
    box.setFocus()
    if cell is None:
        box.selectAll()
    else:
        box.setCurrentCell(*cell)
        box.editItem(box.item(*cell))
    QTest.keyClicks(box.focusWidget() if cell else box, text)


@pytest.mark.parametrize("where, leave", [("length", "close"), ("layer", "close"), ("material", "close"),
                                          ("load", "close"), ("jig", "close"), ("length", "open_other")])
def test_a_value_still_being_typed_is_asked_about(make_window, project, where, leave):
    app = project.app()
    app.recipe_links.service("bend").save_method(replace(BEND_METHOD, applies_to=("pkg_a",)))
    w = make_window(app)
    mp, asked = w.pages["model"], []
    w.ask_unsaved = lambda text: asked.append(text) or "cancel"
    bend, ed = mp.bend, mp.package_editor
    if where in ("load", "jig"):
        bend.show_tab("loads" if where == "load" else "conditions")
        box, cell = ((bend.loads.table, (0, bend.loads.col["velocity"])) if where == "load" else
                     (bend.method_editor.spins[BEND_METHOD.test_id]["support_span_mm"], None))
    else:
        box, cell = {"length": (ed.length_spin, None), "layer": (ed.table, (0, 2)),
                     "material": (mp.material_table.table, (0, 2 + PARAMS.index("static_e")))}[where]
    _typing(w, mp.bend_tab_index if where in ("load", "jig") else mp.pkg_tab_index, box, cell, "7.5")
    assert mp.unsaved_edits() == []                                          # 아직 치는 중
    if leave == "close":
        assert not _user_closes(w)
    else:
        w.pages["env"].project_open_requested.emit("/없는/폴더")
    assert len(asked) == 1 and ("3점굽힘" if where in ("load", "jig") else "PKG pkg_a") in asked[0]


def test_a_pkg_read_as_one_block_is_not_an_edit(make_window, project):
    """블록이 1개로 저장된 PKG는 열기만 해도 저장본과 다르다. 알리기는 하지만, 사람이 고치기 전에는 떠날 때 묻지 않는다."""
    app = project.app()
    ps = app.project_service
    m = ps.load()
    pkg = m.packages[0]
    ps.save(replace(m, packages=(replace(pkg, blocks=(Block("base", pkg.length_mm, pkg.width_mm),)),)))
    w = make_window(app)
    mp, asked = w.pages["model"], []
    w.ask_unsaved = lambda text: asked.append(text) or "cancel"
    assert "블록이 1개인 PKG" in mp.pkg_message.text() and w.confirm_leave("창을 닫기 전에") and asked == []
    mp.package_editor.length_spin.setValue(9.0)
    assert not _user_closes(w) and len(asked) == 1
    mp.confirm_switch = lambda _to: "discard"
    assert mp.show_side("tape") and mp.show_side("pkg")                      # 버리면 다시 묻지 않는다
    assert mp.package_editor.length_spin.value() != 9.0 and _user_closes(w) and len(asked) == 1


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
    new = mp.pkg_new_btn if side == "pkg" else mp.coupon_editor.new_btn
    new.click()
    first = ("pkg_a" if side == "pkg" else "dcb",)
    assert p.method().applies_to == first
    mp.pkg_new_id.setText("pkg_b")
    new.click()                                                              # 대상이 이미 있으면 건드리지 않는다
    assert len(p._packages) == 2 and p.method().applies_to == first          # noqa: SLF001


def _recipes_without_a_target(app) -> tuple[str, str]:
    """PKG가 없는 프로젝트의 굽힘 시험 레시피 둘: 앞의 것은 대상이 지운 PKG뿐이고 그 케이스가 남아 켤 수 없고, 뒤의 것은 비어 있다."""
    ps, svc = app.project_service, app.recipe_links.service("bend")
    m = ps.load()
    svc.save_method(replace(BEND_METHOD, method_id="a_stuck", applies_to=("pkg_a",)))
    svc.save_method(replace(BEND_METHOD, method_id="b_empty", applies_to=()))
    case = next(c for c in m.cases if c.test_id == BEND_METHOD.test_id)
    ps.save(replace(m, packages=(), cases=(replace(case, condition_id=f"a_stuck:{BEND_METHOD.conditions[0].key}"),)))
    return "a_stuck", "b_empty"


def test_one_recipe_that_cannot_take_the_pkg_does_not_stop_the_others(make_window, project):
    app = project.app()
    stuck, empty = _recipes_without_a_target(app)
    mp = make_window(app).pages["model"]
    mp.pkg_new_id.setText("pkg_new")
    mp.pkg_new_btn.click()
    svc = app.recipe_links.service("bend")
    assert (svc.method(stuck).applies_to, svc.method(empty).applies_to) == (("pkg_a",), ("pkg_new",))
    said = mp.pkg_message.text()
    assert f"시험 레시피 {empty}의 대상으로 켰습니다" in said and "대상으로 켜지 못했습니다" in said and stuck in said


def test_saving_a_pkg_under_its_first_id_says_which_recipes_took_it(make_window, project):
    app = project.app()
    ps = app.project_service
    pkg = ps.load().packages[0]
    stuck, empty = _recipes_without_a_target(app)
    ps.save(replace(ps.load(), packages=(replace(pkg, package_id=""),)))
    mp = make_window(app).pages["model"]
    mp.pkg_new_id.setText("pkg_b")
    mp.pkg_save_btn.click()
    said = mp.pkg_message.text()
    assert "PKG 저장됨" in said and f"시험 레시피 {empty}의 대상으로 켰습니다" in said
    assert "대상으로 켜지 못했습니다" in said and stuck in said
    mp.pkg_save_btn.click()
    assert "PKG 저장됨" in mp.pkg_message.text() and "대상으로" not in mp.pkg_message.text()
