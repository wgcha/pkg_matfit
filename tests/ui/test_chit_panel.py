"""CHIT GUI(Q6): 시험기 가져오기·역할·인터페이스 자동 저장, 미리보기 생성, 확정(필요하면 생성·검사부터),
최적화 계획 탭 연결, 요약본 배지."""
from __future__ import annotations

import pytest
from PySide6.QtCore import Qt

from ap_pkg_matfit.ui.pages.chit_panel import STANDIN_ID, ChitLinkTable, ChitPanel
from tests.fixtures.chit_project import FULL_RIG, FULL_RIG_ID, SUMMARY_RIG, make_chit_project


@pytest.fixture
def chit_app(tmp_path):
    return make_chit_project(tmp_path, datasets=False).app()


@pytest.fixture
def panel(qapp, chit_app):
    p = ChitPanel(chit_app)
    p.resize(1400, 820)
    p.show()
    yield p
    p.wait()
    p.close()


def _idle(panel, pump) -> None:
    assert pump(lambda: not panel.busy, 60)
    pump(lambda: False, 0.05)          # 완료 시그널(큐 연결) 처리


def test_standin_import_shows_parts_and_default_roles(panel, chit_app, pump):
    panel.use_standin()
    _idle(panel, pump)
    assert panel.rig_combo.currentData() == STANDIN_ID
    t = panel.part_table
    assert t.rowCount() == 5                  # CHIT 표준 5파트
    roles = dict(chit_app.rigs.get(STANDIN_ID).config.roles)
    for r in range(t.rowCount()):
        pid = int(t.item(r, 0).text())
        assert panel.role_combo(pid).currentData() == roles[pid]
    assert not panel.standin_badge.isHidden()
    assert panel.mesh_badge.isHidden()


def test_role_combo_change_is_saved(panel, chit_app, pump):
    panel.select_rig(STANDIN_ID)
    roles = dict(chit_app.rigs.get(STANDIN_ID).config.roles)
    pid = next(p for p, r in roles.items() if r == "fixed")
    combo = panel.role_combo(pid)
    combo.setCurrentIndex(combo.findData("drop"))
    assert pump(lambda: dict(chit_app.rigs.get(STANDIN_ID).config.roles)[pid] == "drop")
    assert panel.role_combo(pid).currentData() == "drop"


def test_generate_and_confirm(panel, chit_app, pump):
    panel.show_tab("jig")
    panel.set_load("bending", "rear")
    assert panel.new_draft("t_bend")
    n_confirmed = panel.confirmed_table.rowCount()
    assert panel.generate()
    _idle(panel, pump)
    canvas = panel.viewer.canvas
    assert canvas.faces is not None and len(canvas.faces)
    assert canvas.background.any() and (~canvas.background).any()     # 회색 시험기 + 생성 파트
    ct = panel.check_table
    assert ct.rowCount() >= 5
    assert all(ct.item(r, 1).text() == "통과" for r in range(ct.rowCount()))
    assert panel.confirm_btn.isEnabled()
    # 값을 바꿔도 확정할 수 있다: [시험 레시피 확정]이 미리보기(생성·검사)를 먼저 다시 만든 뒤 확정한다
    panel.set_value("supports.span_mm", 30.0)
    assert panel.confirm_btn.isEnabled()
    assert panel.confirm()

    def confirmed() -> int:
        return len(next(x for x in chit_app.rig_recipes.list() if x.recipe_id == "t_bend").confirmed)
    assert pump(lambda: confirmed() == 1 and not panel.busy, 60)
    pump(lambda: False, 0.05)
    assert panel._preview_values["supports.span_mm"] == 30.0          # noqa: SLF001 - 새 값으로 생성됨
    assert panel.confirmed_table.rowCount() == n_confirmed + 1
    assert "확정됨" in panel.state_badge.text()
    panel.set_value("supports.thickness_mm", 3.0)
    assert panel.state_badge.text() == "미확정 변경"


def test_confirm_without_preview_generates_then_confirms(panel, chit_app, pump):
    """미리보기 없이 [시험 레시피 확정] → 생성·검사 → 통과면 이어서 확정(한 번 누름)."""
    panel.show_tab("jig")
    panel.set_load("compression", "rear")
    assert panel.new_draft("t_once")
    assert panel._preview is None and panel.confirm_btn.isEnabled()     # noqa: SLF001
    panel.confirm_btn.click()

    def confirmed() -> int:
        return len(next(x for x in chit_app.rig_recipes.list() if x.recipe_id == "t_once").confirmed)
    assert pump(lambda: confirmed() == 1 and not panel.busy, 60), panel.message.text()
    pump(lambda: False, 0.05)
    assert panel.check_table.rowCount() >= 5 and "확정됨" in panel.state_badge.text()
    assert not panel.confirm_btn.isEnabled()                            # 이미 확정된 값
    assert not panel.confirm() and "이미 확정" in panel.message.text()


def test_confirm_refuses_when_checks_fail(panel, chit_app, pump):
    """검사 실패면 확정하지 않고 이유를 보인다."""
    from dataclasses import replace

    class FailingChecks:                 # 첫 검사 항목을 실패로 바꾼 미리보기를 돌려주는 서비스 대역
        def __init__(self, inner) -> None:  # noqa: ANN001
            self._inner = inner

        def __getattr__(self, name: str):  # noqa: ANN204
            return getattr(self._inner, name)

        def generate(self, d):  # noqa: ANN001, ANN201
            pv = self._inner.generate(d)
            return replace(pv, checks=(replace(pv.checks[0], passed=False), *pv.checks[1:]), ok=False)

    panel.show_tab("jig")
    panel.set_load("bending", "rear")
    assert panel.new_draft("t_fail")
    panel.recipes = FailingChecks(chit_app.rig_recipes)
    assert panel.confirm()
    assert pump(lambda: not panel.busy and "확정하지 않았습니다" in panel.message.text(), 60), panel.message.text()
    assert not next(x for x in chit_app.rig_recipes.list() if x.recipe_id == "t_fail").confirmed


def test_interface_change_is_saved_automatically(panel, chit_app, pump):
    """인터페이스 칸을 바꾸면 [저장] 없이 잠시 뒤 자동 저장된다."""
    panel.select_rig(STANDIN_ID)
    assert not hasattr(panel, "iface_btn")
    before = chit_app.rigs.get(STANDIN_ID).config.interface.mount_center
    panel.center_spins[0].setValue(float(before[0]) + 1.5)
    assert panel.interface_pending
    want = float(before[0]) + 1.5
    assert pump(lambda: abs(chit_app.rigs.get(STANDIN_ID).config.interface.mount_center[0] - want) < 1e-6, 5)
    assert not panel.interface_pending and "인터페이스 저장" in panel.message.text()


def test_link_table_sets_case_hash(qapp, chit_app, pump):
    d = chit_app.rig_recipes.new_draft("t_link", STANDIN_ID, "pkg_pop", "compression", "rear")
    chit_app.rig_recipes.save_draft(d)
    r = chit_app.rig_recipes.confirm("t_link")
    w = ChitLinkTable(chit_app)
    w.show()
    w.refresh()
    assert w.table.rowCount() == len(w.chit_cases()) == 2
    sides = {"front": "전면", "rear": "후면"}
    assert [w.table.item(r_, 1).text() for r_ in range(2)] == [sides[c.orientation] for c in w.chit_cases()]
    for row in range(w.table.rowCount()):
        combo = w.table.cellWidget(row, 2)
        i = combo.findData(f"t_link|{r.recipe_hash}")
        assert i >= 0
        combo.setCurrentIndex(i)
        pump(lambda: False, 0.05)
    assert pump(lambda: all(c.test_recipe_id == "t_link" and c.test_recipe_hash == r.recipe_hash
                            for c in w.chit_cases()))
    assert "연결" in w.message.text()
    w.close()


def test_summary_rig_import_shows_no_mesh_badge(panel, chit_app, pump):
    assert panel.import_rig(str(SUMMARY_RIG), "chit_summary")
    _idle(panel, pump)
    assert panel.rig_combo.currentData() == "chit_summary"
    assert not panel.mesh_badge.isHidden()
    assert not chit_app.rigs.get("chit_summary").model.has_mesh


def test_tip_material_first_and_mass_updates(panel, chit_app, pump):
    from PySide6.QtWidgets import QFormLayout
    panel.show_tab("jig")
    panel.set_load("compression", "front")
    assert panel.new_draft("t_mass")
    form = panel.groups["tip"].layout()
    assert isinstance(form, QFormLayout)
    assert form.itemAt(0, QFormLayout.FieldRole).widget() is panel.tip_mat_combo
    before = panel.tip_mass_label.text()
    assert before.endswith("mm³)")
    panel.spins["tip.length_mm"].setValue(panel.spins["tip.length_mm"].value() * 2)
    assert panel.tip_mass_label.text() != before
    panel.tip_mat_combo.setCurrentIndex(panel.tip_mat_combo.findData("steel"))
    assert panel.tip_mass_label.text().endswith("mm³)")


def test_bad_recipe_id_message_explains_rule(panel, chit_app, pump):
    panel.show_tab("jig")
    assert not panel.new_draft("Comp Front")
    assert not panel.new_draft("")


def test_rig_board_mode_hides_fixture_fields(panel, chit_app, pump):
    panel.import_rig(str(FULL_RIG), FULL_RIG_ID)
    _idle(panel, pump)
    rec = chit_app.rigs.get(FULL_RIG_ID)
    chit_app.rigs.set_roles(FULL_RIG_ID, {p.pid: ("replace" if p.name.upper().startswith("TIP") else "fixed")
                                         for p in rec.model.parts})
    panel.select_rig(FULL_RIG_ID)
    panel.show_tab("jig")
    panel.set_load("compression", "front")
    assert panel.new_draft("rig_pcb")
    assert panel.groups["pcb"].isHidden() and panel.groups["plate"].isHidden()
    assert not panel.rig_board_note.isHidden() and "22" in panel.rig_board_note.text()
    assert panel.generate()
    _idle(panel, pump)


def test_generate_without_draft_creates_one(panel, chit_app, pump):
    panel.use_standin()
    _idle(panel, pump)
    panel.show_tab("jig")
    panel.set_load("compression", "front")
    panel._draft = None                               # 시험 레시피가 하나도 없는 새 프로젝트와 같은 상태
    assert panel.current_draft() is None
    assert panel.generate()
    _idle(panel, pump)
    assert panel.recipe_combo.currentData() == "comp_front_01"
    assert panel.suggest_recipe_id() == "comp_front_02"


def test_new_draft_button_with_empty_id_uses_suggestion(panel, chit_app, pump):
    panel.use_standin()
    _idle(panel, pump)
    panel.show_tab("jig")
    panel.set_load("bending", "rear")
    panel.new_id_edit.clear()
    panel.new_btn.click()
    pump(lambda: False, 0.05)
    assert panel.recipe_combo.currentData() == "bend_rear_01"
    assert panel.new_id_edit.text() == ""


def test_role_change_hides_fixture_fields_without_draft(panel, chit_app, pump):
    panel.import_rig(str(FULL_RIG), FULL_RIG_ID)
    _idle(panel, pump)
    rec = chit_app.rigs.get(FULL_RIG_ID)
    pcb = next(p.pid for p in rec.model.parts if p.name.upper().startswith("PCB"))
    panel.show_tab("jig")
    assert not panel.groups["pcb"].isHidden()
    assert panel.set_role(pcb, "fixed")
    assert panel.groups["pcb"].isHidden() and not panel.rig_board_note.isHidden()
    assert panel.set_role(pcb, "replace")          # 다시 대체로 되돌릴 수 있다
    assert not panel.groups["pcb"].isHidden() and panel.rig_board_note.isHidden()


def test_pcb_mount_can_be_reverted_to_replace(panel, chit_app, pump):
    from dataclasses import replace
    panel.import_rig(str(FULL_RIG), FULL_RIG_ID)
    _idle(panel, pump)
    rec = chit_app.rigs.get(FULL_RIG_ID)
    pcb = next(p.pid for p in rec.model.parts if p.name.upper().startswith("PCB"))
    assert panel.set_role(pcb, "fixed")
    rec = chit_app.rigs.get(FULL_RIG_ID)
    chit_app.rigs.set_interface(FULL_RIG_ID, replace(rec.config.interface, mount_pid=pcb))
    panel.select_rig(FULL_RIG_ID)
    assert panel.set_role(pcb, "replace")
    rec = chit_app.rigs.get(FULL_RIG_ID)
    assert dict(rec.config.roles)[pcb] == "replace" and rec.config.interface.mount_pid != pcb
    assert "장착 파트를" in panel.message.text()


def test_role_scene_is_cached(panel, chit_app, pump):
    panel.use_standin()
    _idle(panel, pump)
    a = chit_app.rigs.scene(STANDIN_ID)
    assert chit_app.rigs.scene(STANDIN_ID) is a      # 역할 바꿀 때마다 경계면을 다시 계산하지 않는다


def _rear_rig_board_preview(panel, chit_app, pump):
    panel.import_rig(str(FULL_RIG), FULL_RIG_ID)
    _idle(panel, pump)
    rec = chit_app.rigs.get(FULL_RIG_ID)
    chit_app.rigs.set_roles(FULL_RIG_ID, {p.pid: ("replace" if p.name.upper().startswith("TIP") else "fixed")
                                         for p in rec.model.parts})
    panel.select_rig(FULL_RIG_ID)
    panel.show_tab("jig")
    panel.set_load("compression", "rear")
    assert panel.new_draft("rear_rig")
    assert panel.generate()
    _idle(panel, pump)


def test_failed_check_lists_locations_and_highlights(panel, chit_app, pump):
    _rear_rig_board_preview(panel, chit_app, pump)
    assert panel._issues and not panel.issue_list.isHidden()
    cv = panel.viewer.canvas
    assert cv.highlight_boxes and cv.highlight_rig and cv.fit_box is not None      # 첫 위치가 자동 강조
    assert "mm" in panel.issue_guide.text() and "위치" in panel.issue_guide.text()
    panel.select_issue(-1)
    assert not cv.highlighting and cv.fit_box is None
    row = next(r for r in range(panel.check_table.rowCount())
               if panel.check_table.item(r, 0).data(Qt.UserRole) == "rig_clearance")
    panel._check_clicked(row, 0)
    assert cv.highlighting
    assert panel.goto_issue_field()
    assert panel.tabs.currentIndex() == panel.tab_index("jig") and panel.diagram.focus_key.startswith("placement.")


def test_diagram_follows_focused_field(panel, chit_app, pump):
    panel.show_tab("jig")
    sp = panel.spins["pcb.offset_a_mm"]
    panel._focus_changed(None, sp)
    assert panel.diagram.focus_key == "pcb.offset_a_mm"
    from ap_pkg_matfit.ui.chit_diagram import describe
    assert "a 방향" in describe("pcb.offset_a_mm")
    panel.diagram.grab()                                   # 그리기 오류 없음


def test_viewer_pan_zoom_fit(panel, chit_app, pump):
    from PySide6.QtCore import QPointF
    panel.use_standin()
    _idle(panel, pump)
    cv = panel.viewer.canvas
    cv.pan_by(30, -10)
    cv.zoom_at(2.0, QPointF(10, 10))
    assert cv.zoom == 2.0 and (cv.pan.x(), cv.pan.y()) != (30, -10)
    cv.grab()
    panel.viewer.fit_button.click()
    assert cv.zoom == 1.0 and cv.pan.x() == 0 and cv.pan.y() == 0


def test_drop_suggested_specimen_parts(panel, chit_app, pump):
    from ap_pkg_matfit.domain.chit_diagnose import CheckIssue
    panel.use_standin()
    _idle(panel, pump)
    rec = chit_app.rigs.get(STANDIN_ID)
    pid = next(p for p, r in rec.config.roles if r == "fixed" and p != rec.config.interface.mount_pid)
    panel._set_issues([CheckIssue("rig_clearance", "tip ↔ x", 0.3, None, None, (), (pid,), (), "g", True)])
    assert not panel.issue_drop_btn.isHidden() and "1개" in panel.issue_drop_btn.text()
    assert panel.drop_suggested_parts()
    assert dict(chit_app.rigs.get(STANDIN_ID).config.roles)[pid] == "drop"


def test_impact_point_moves_fixture_pcb_package_keeps_tip(panel, chit_app, pump):
    """소형충격 타점: 시험기·팁 고정, 지그·PCB·패키지를 옮긴다. 조건 추가 = 새 레시피, 생성·검사 통과."""
    from ap_pkg_matfit.ui import chit_model as cm
    panel.show_tab("jig")
    panel.set_load("compression", "front")
    assert panel.new_draft("t_point")
    before = panel.values()
    tip0 = cm.tip_absolute(before)
    assert panel.apply_impact_point(1.0, -0.5)
    v = panel.values()
    assert cm.tip_absolute(v) == pytest.approx(tip0)                  # 팁 축 고정
    assert cm.impact_point(v) == pytest.approx((1.0, -0.5))
    for g in ("plate", "pcb", "placement"):                            # 지그·PCB·패키지가 함께 이동
        assert v[f"{g}.offset_a_mm"] - before[f"{g}.offset_a_mm"] == pytest.approx(-(1.0 - before["tip.offset_a_mm"]))
    assert (panel.point_a.value(), panel.point_b.value()) == pytest.approx((1.0, -0.5))
    rid = panel.add_impact_condition(-1.0, 0.5)
    assert rid == "t_point_t2"
    d = chit_app.rig_recipes.draft(rid)
    assert (d.chit.tip.offset_a_mm, d.chit.tip.offset_b_mm) == pytest.approx((-1.0, 0.5))
    assert cm.tip_absolute(cm.to_values(d)) == pytest.approx(tip0)
    assert panel.generate()
    _idle(panel, pump)
    assert all(panel.check_table.item(r, 1).text() == "통과" for r in range(panel.check_table.rowCount()))


def test_impact_point_refused_with_rig_board(panel, chit_app, pump):
    panel.import_rig(str(FULL_RIG), FULL_RIG_ID)
    _idle(panel, pump)
    rec = chit_app.rigs.get(FULL_RIG_ID)
    chit_app.rigs.set_roles(FULL_RIG_ID, {p.pid: ("replace" if p.name.upper().startswith("TIP") else "fixed")
                                         for p in rec.model.parts})
    panel.select_rig(FULL_RIG_ID)
    panel.show_tab("jig")
    panel.set_load("compression", "front")
    assert panel.new_draft("rig_pcb_pt")
    assert not panel.point_box.isEnabled()
    assert not panel.apply_impact_point(1.0, 0.0)
    assert panel.add_impact_condition(1.0, 0.0) is None


def test_new_draft_tip_mesh_is_smooth_and_summary(panel, chit_app, pump):
    """새 초안은 팁 곡면 매끄러운 메쉬 기본값, 요약 줄에 분할·요소 수·Δt가 보인다."""
    panel.show_tab("jig")
    panel.set_load("compression", "front")
    assert panel.new_draft("t_tip")
    assert panel.spins["mesh.tip_cap_size_mm"].value() == 1.0
    assert panel.spins["mesh.tip_front_size_mm"].value() == 0.25
    txt = panel.tip_mesh_label.text()
    assert "원주 64" in txt and "팁 요소" in txt and "Δt" in txt
    panel.set_value("mesh.tip_cap_size_mm", 0.0)
    panel.set_value("mesh.tip_cap_angle_deg", 0.0)
    assert "원주 16" in panel.tip_mesh_label.text()


def test_rear_compression_groove_generates_and_diagram(panel, chit_app, pump):
    """후면 압축: 받침판 윗면 홈(관통 아님) + 홈 폭 칸·도식, 생성·검사 통과."""
    panel.show_tab("jig")
    panel.set_load("compression", "rear")
    assert panel.new_draft("t_rear")
    assert panel.spins["plate.groove_width_mm"].value() == 30.0
    panel._focus_changed(None, panel.spins["plate.groove_width_mm"])
    assert panel.diagram._rear_groove() and panel.diagram.focus_key == "plate.groove_width_mm"  # noqa: SLF001
    panel.diagram.grab()
    assert panel.generate()
    _idle(panel, pump)
    ct = panel.check_table
    assert all(ct.item(r, 1).text() == "통과" for r in range(ct.rowCount()))
    panel.viewer.explode_check.setChecked(True)
    panel.viewer.canvas.grab()


def test_pkg_change_reenables_confirm_and_relinks(panel, chit_app, pump):
    """PKG 형상 변경 → 배지 'PKG 변경'·안내 띠·확정 버튼 활성·미리보기 다시 만들기 → 재확정이 케이스를 옮긴다."""
    from dataclasses import replace

    from ap_pkg_matfit.application import project_templates as pt
    from tests.fixtures.chit_project import link_summary_rig

    r = link_summary_rig(chit_app)
    panel.reload()
    panel.select_recipe(r.recipe_id)
    assert panel.generate()
    _idle(panel, pump)
    assert not panel.confirm_btn.isEnabled() and panel.notice.isHidden()
    ps = chit_app.project_service
    pkg = ps.load().package(r.package.package_id)
    la = pkg.layers[0]
    ps.update_package(replace(pkg, layers=(replace(la, thickness_mm=la.thickness_mm * 1.5),) + pkg.layers[1:]))
    stale = panel.refresh_pkg_state()
    assert set(pt.CHIT_CASE_IDS) <= set(stale)
    assert "PKG 변경" in panel.state_badge.text()
    assert panel.confirm_btn.isEnabled()
    assert not panel.notice.isHidden() and "이전 PKG" in panel.notice.text()
    assert panel.confirm()                       # 미리보기가 옛 PKG → 새로 만든 뒤 확정
    assert pump(lambda: len(next(x for x in chit_app.rig_recipes.list() if x.recipe_id == r.recipe_id).confirmed) == 2
                and not panel.busy, 60)
    pump(lambda: False, 0.05)
    assert panel.notice.isHidden(), panel.notice.text()
    assert "확정됨" in panel.state_badge.text()
    assert chit_app.rig_recipes.stale_cases() == ()
    assert "연결했습니다" in panel.message.text()


def test_value_change_after_confirm_shows_reconfirm(panel, chit_app, pump):
    """확정 뒤 시험기 변수(팁 길이 등)를 고치면 안내 띠·단계 ②③ ⚠·확정 버튼 활성."""
    from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO
    from tests.fixtures.chit_project import link_summary_rig

    r = link_summary_rig(chit_app)
    panel.reload()
    panel.select_recipe(r.recipe_id)
    assert panel.steps.states == [DONE, DONE, DONE] and not panel.confirm_btn.isEnabled()
    key = next(k for k in panel.spins if k.startswith("tip."))
    panel.set_value(key, panel.spins[key].value() + 0.5)
    assert panel.confirm_btn.isEnabled()
    assert not panel.notice.isHidden() and "시험기 변수" in panel.notice.text()
    assert panel.steps.states[1:] == [REDO, REDO] and f"{r.recipe_id}@" in panel.steps.text()


def test_delete_condition_sits_with_add_and_respects_links(panel, chit_app, pump):
    """[조건 삭제]: 위치 조건 탭 [조건 추가] 옆, 3점굽힘과 같은 확인창(아니요면 그대로). 미확정 초안은 지우고,
    케이스가 연결된 확정 레시피는 사유(연결 케이스)와 함께 거절한다."""
    from ap_pkg_matfit.application import project_templates as pt

    panel.reload()
    panel.show_tab("conditions")
    pump(lambda: False, 0.05)
    new, delete = panel.point_new_btn, panel.point_del_btn
    assert delete.text() == "조건 삭제" and delete.isVisible()
    assert delete.parentWidget() is new.parentWidget() and delete.y() == new.y() and delete.x() > new.x()
    asked: list[str] = []

    def answer(yes: bool):
        def f(text: str) -> bool:
            asked.append(text)
            return yes
        return f

    linked = next(s.recipe_id for s in chit_app.rig_recipes.list()
                  if set(chit_app.rig_recipes.linked_cases(s.recipe_id)) == set(pt.CHIT_CASE_IDS))
    panel.select_recipe(linked)
    panel.confirm_delete = answer(False)                       # 아니요 → 아무것도 하지 않음
    assert not panel.delete_condition() and asked and linked in asked[-1] and "되돌릴 수 없습니다" in asked[-1]
    assert "레시피 폴더에 있는 다른 파일도 함께 지워" in asked[-1]
    assert linked in [s.recipe_id for s in chit_app.rig_recipes.list()]
    panel.confirm_delete = answer(True)                        # 예 → 서비스가 거절(연결 케이스를 사유에)
    assert not panel.delete_condition()
    msg = panel.message.text()
    assert "삭제하지 않았습니다" in msg and all(c in msg for c in pt.CHIT_CASE_IDS), msg
    assert linked in [s.recipe_id for s in chit_app.rig_recipes.list()]
    panel.set_load("compression", "front")
    assert panel.new_draft("t_gone")
    assert panel.delete_condition() and "미확정 초안" in asked[-1]
    assert "t_gone" not in [s.recipe_id for s in chit_app.rig_recipes.list()]
    assert panel.recipe_combo.findData("t_gone") < 0 and "삭제: t_gone" in panel.message.text()
    assert panel._draft is not None and panel._draft.recipe_id != "t_gone"       # noqa: SLF001 - 남은 조건을 고름


def test_confirm_links_only_checked_cases(panel, chit_app, pump):
    """확정 목록 탭 "이번 확정으로 연결될 케이스": 같은 방향 케이스 중 미연결·같은 레시피 옛 확정본 → 기본 체크.
    체크를 푼 케이스는 확정해도 옛 확정본에 그대로 남는다(공통 규칙, 3점굽힘과 같음)."""
    from ap_pkg_matfit.application import project_templates as pt
    from ap_pkg_matfit.ui.pages.recipe_confirm import CONFIRM_COLUMNS, TARGETS_TITLE
    from tests.fixtures.chit_project import link_summary_rig

    a, b = pt.CHIT_CASE_IDS
    r = link_summary_rig(chit_app)
    panel.reload()
    panel.select_recipe(r.recipe_id)
    cl = panel.confirm_list
    assert cl.targets_title.text() == TARGETS_TITLE
    assert [(t.case_id, t.default) for t in cl.targets_list()] == [(a, True), (b, True)]
    assert cl.checked_targets() == [a, b] and f"{r.recipe_id}@" in cl.targets.item(0).text()
    t = panel.confirmed_table
    assert tuple(t.horizontalHeaderItem(c).text() for c in range(t.columnCount())) == CONFIRM_COLUMNS
    row = next(i for i in range(t.rowCount()) if t.item(i, 0).text().startswith(r.recipe_id))
    assert t.item(row, 3).text() == "압축 · 후면" and t.item(row, 4).text() == f"{a}, {b}"
    key = next(k for k in panel.spins if k.startswith("tip."))
    panel.set_value(key, panel.spins[key].value() + 0.5)
    assert cl.set_target(b, False) and cl.checked_targets() == [a]
    cl.refresh()                                                  # 다시 그려도(같은 레시피) 사용자 체크 유지
    assert cl.checked_targets() == [a]
    assert panel.confirm()
    assert pump(lambda: len(next(x for x in chit_app.rig_recipes.list() if x.recipe_id == r.recipe_id).confirmed) == 2
                and not panel.busy, 60)
    pump(lambda: False, 0.05)
    ps = chit_app.project_service
    new = chit_app.rig_recipes.confirmed(r.recipe_id)
    assert new.recipe_hash != r.recipe_hash
    assert ps.load().case(a).test_recipe_hash == new.recipe_hash
    assert ps.load().case(b).test_recipe_hash == r.recipe_hash          # 체크를 푼 케이스는 그대로
    msg = panel.message.text()
    assert f"케이스 {a}에 연결했습니다" in msg and f"체크하지 않은 {b}" in msg, msg
    assert cl.checked_targets() == [a, b]                               # 확정 뒤 기본 규칙으로 다시
