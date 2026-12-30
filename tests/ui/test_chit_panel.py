"""CHIT GUI: 시험기 가져오기·역할·인터페이스 자동 저장(바로 저장)과 소형충격 시험 레시피(방법)·조합 화면(단계 18 E2, 계약
stage18e-recipe-split-ui.md §2·§7): 방법 새로/복사/케이스 있을 때 삭제 거절, [조건 추가] = 복사 + 타점, 마찰·지그 입력 →
그 방법 열만 재확정 필요, 적용 PKG Space, 미리보기 통과·실패 행, 확정 → 행렬 확정, 하중 표 조건·PKG 키. 실제 키 입력
(QTest, offscreen). 값은 모두 예시 값이다."""
from __future__ import annotations

from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractItemView, QAbstractScrollArea

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.rig import STANDIN_RIG_ID
from ap_pkg_matfit.ui import chit_model as cm
from ap_pkg_matfit.ui.pages.case_loads import C_COND, C_PKG
from ap_pkg_matfit.ui.pages.chit_panel import ChitPanel
from ap_pkg_matfit.ui.pages.combo_tabs import A_ON, A_PKG, A_PREVIEW, A_STATE
from ap_pkg_matfit.ui.pages.recipe_steps import COMBO_TITLES, DONE, REDO
from tests.fixtures.chit_project import FULL_RIG, FULL_RIG_ID, SUMMARY_RIG, make_chit_project
from tests.fixtures.combo_project import CHIT_METHOD_ID, add_chit_method, make_combo_project, thicker

CHIT = "impact.chit@1"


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


def _idle(panel, pump) -> None:  # noqa: ANN001
    assert pump(lambda: not panel.busy, 120), panel.message.text()
    pump(lambda: False, 0.05)          # 완료 시그널(큐 연결) 처리


# ---------------------------------------------------------------- 도우미(실제 키 입력)

def _press(btn) -> None:  # noqa: ANN001
    """버튼에 초점 → Space(누름)."""
    assert btn.isEnabled() and btn.isVisibleTo(btn.window()), btn.text()
    btn.setFocus()
    QTest.keyClick(btn, Qt.Key_Space)


def _keys(edit, text: str) -> None:  # noqa: ANN001
    edit.setFocus()
    QTest.keyClick(edit, Qt.Key_A, Qt.ControlModifier)
    QTest.keyClick(edit, Qt.Key_Backspace)
    if text:
        QTest.keyClicks(edit, text)


def _spin(spin, text: str) -> None:  # noqa: ANN001
    spin.setFocus()
    le = spin.lineEdit()
    QTest.keyClick(le, Qt.Key_A, Qt.ControlModifier)
    QTest.keyClicks(le, text)
    QTest.keyClick(le, Qt.Key_Return)


def _combo_to(cb, data) -> None:  # noqa: ANN001
    cb.setFocus()
    want = cb.findData(data)
    assert want >= 0, (data, [cb.itemData(i) for i in range(cb.count())])
    for _ in range(cb.count() + 1):
        if cb.currentIndex() == want:
            return
        QTest.keyClick(cb, Qt.Key_Down if cb.currentIndex() < want else Qt.Key_Up)
    assert cb.currentIndex() == want, (data, cb.currentData())


def _row(table, pkg: str) -> int:  # noqa: ANN001
    return [table.item(r, A_PKG).text() for r in range(table.rowCount())].index(pkg)


def _cell(p, method: str, pkg: str) -> str:  # noqa: ANN001
    st = p.matrix.cell(method, pkg)
    return st.state if st is not None else "—"


def _combo_panel(tmp_path, **kw):  # noqa: ANN001
    """PKG 2(pkg_a·pkg_b) × CHIT 방법 chit_rear(압축·후면) 프로젝트의 소형충격 패널(굽힘 케이스 없음)."""
    app = make_combo_project(tmp_path, cases=False, chit=True, **kw).app()
    p = ChitPanel(app)
    p.resize(1400, 820)
    p.show()
    return app, p


def _confirm(app, method: str = CHIT_METHOD_ID, pkgs=("pkg_a", "pkg_b")) -> None:  # noqa: ANN001
    res = app.recipe_links.confirm_combos("rig", method, list(pkgs))
    assert all(r.error is None for r in res), [r.error for r in res]


def _chit_case(app, cid: str, method: str = CHIT_METHOD_ID, pkg: str = "pkg_a") -> None:  # noqa: ANN001
    ps = app.project_service
    ps.add_case(app.recipe_links.case_for_condition("rig", method, cid, ps.specimen_for(pkg)), join_stages=False)


# ---------------------------------------------------------------- 시험기(바로 저장)

def test_standin_import_shows_parts_and_default_roles(panel, chit_app, pump):
    panel.use_standin()
    _idle(panel, pump)
    assert panel.rig_combo.currentData() == STANDIN_RIG_ID
    t = panel.part_table
    assert t.rowCount() == 5                  # CHIT 표준 5파트
    roles = dict(chit_app.rigs.get(STANDIN_RIG_ID).config.roles)
    for r in range(t.rowCount()):
        pid = int(t.item(r, 0).text())
        assert panel.role_combo(pid).currentData() == roles[pid]
    assert not panel.standin_badge.isHidden()
    assert panel.mesh_badge.isHidden()


def test_role_combo_change_is_saved(panel, chit_app, pump):
    panel.select_rig(STANDIN_RIG_ID)
    roles = dict(chit_app.rigs.get(STANDIN_RIG_ID).config.roles)
    pid = next(p for p, r in roles.items() if r == "fixed")
    combo = panel.role_combo(pid)
    combo.setCurrentIndex(combo.findData("drop"))
    assert pump(lambda: dict(chit_app.rigs.get(STANDIN_RIG_ID).config.roles)[pid] == "drop")
    assert panel.role_combo(pid).currentData() == "drop"


def test_interface_change_is_saved_automatically(panel, chit_app, pump):
    """인터페이스 칸을 바꾸면 [저장] 없이 잠시 뒤 자동 저장된다."""
    panel.select_rig(STANDIN_RIG_ID)
    assert not hasattr(panel, "iface_btn")
    before = chit_app.rigs.get(STANDIN_RIG_ID).config.interface.mount_center
    panel.center_spins[0].setValue(float(before[0]) + 1.5)
    assert panel.interface_pending
    want = float(before[0]) + 1.5
    assert pump(lambda: abs(chit_app.rigs.get(STANDIN_RIG_ID).config.interface.mount_center[0] - want) < 1e-6, 5)
    assert not panel.interface_pending and "장착·측정 설정 저장" in panel.message.text()


def test_summary_rig_import_shows_no_mesh_badge(panel, chit_app, pump):
    assert panel.import_rig(str(SUMMARY_RIG), "chit_summary")
    _idle(panel, pump)
    assert panel.rig_combo.currentData() == "chit_summary"
    assert not panel.mesh_badge.isHidden()
    assert not chit_app.rigs.get("chit_summary").model.has_mesh


def test_role_change_hides_fixture_fields_without_method(panel, chit_app, pump):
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
    a = chit_app.rigs.scene(STANDIN_RIG_ID)
    assert chit_app.rigs.scene(STANDIN_RIG_ID) is a      # 역할 바꿀 때마다 경계면을 다시 계산하지 않는다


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
    rec = chit_app.rigs.get(STANDIN_RIG_ID)
    pid = next(p for p, r in rec.config.roles if r == "fixed" and p != rec.config.interface.mount_pid)
    panel._set_issues([CheckIssue("rig_clearance", "tip ↔ x", 0.3, None, None, (), (pid,), (), "g", True)])
    assert not panel.issue_drop_btn.isHidden() and "1개" in panel.issue_drop_btn.text()
    assert panel.drop_suggested_parts()
    assert dict(chit_app.rigs.get(STANDIN_RIG_ID).config.roles)[pid] == "drop"


# ---------------------------------------------------------------- 틀: 방법 화면, 단계 이름, 탭

def test_chit_tab_is_method_screen_with_combo_tabs(qapp, tmp_path):
    app, p = _combo_panel(tmp_path)
    try:
        assert [s.text().split(":")[0][2:] for s in p.steps.steps] == list(COMBO_TITLES)
        assert [p.tabs.tabText(i) for i in range(p.tabs.count())] == [
            "시험기", "위치 조건", "지그·치수", "케이스별 하중", "대상 PKG", "PKG별 확정 현황"]
        assert p.recipe_combo.itemText(0) == f"{CHIT_METHOD_ID} · 확정 0/2" and p.state_badge.text() == "미확정"
        assert p.new_btn.text() == "새로 만들기" and not p.copy_btn.isHidden() and not p.delete_btn.isHidden()
        assert not hasattr(p, "package_combo") and not hasattr(p, "confirm_list") and not hasattr(p, "point_del_btn")
        assert p.applies.packages == ["pkg_a", "pkg_b"] and p.matrix.methods == [CHIT_METHOD_ID]
        assert p.loads.combo and p.loads.new_cond.currentData() == CHIT_METHOD_ID
        assert p.steps.states[0] == DONE and not p.unsaved
    finally:
        p.close()


# ---------------------------------------------------------------- 방법 새로/복사/케이스 있을 때 삭제 거절

def test_method_new_copy_and_delete_refused_with_cases(qapp, tmp_path):
    app, p = _combo_panel(tmp_path)
    svc = app.recipe_links.service("rig")
    _chit_case(app, "chit_a1")
    try:
        _keys(p.new_id_edit, "bad--id")
        _press(p.new_btn)
        assert "'--'" in p.message.text() and svc.methods() == (CHIT_METHOD_ID,)
        p.show_tab("conditions")
        _combo_to(p.load_combo, "bending")                         # 하중 조건·방향을 키로 고른 뒤 [새로 만들기]
        _combo_to(p.side_combo, "front")
        _keys(p.new_id_edit, "")
        _press(p.new_btn)                                           # 빈 ID = 하중 조건·방향(bend_front)
        assert p.method_id == "bend_front" and set(svc.methods()) == {CHIT_METHOD_ID, "bend_front"}
        m = svc.method("bend_front")
        assert (m.rig.rig_id, m.chit.load_type, m.chit.side) == (pt.CHIT_RIG_ID, "bending", "front")
        assert m.applies_to == ("pkg_a", "pkg_b") and p.recipe_combo.currentText() == "bend_front · 확정 0/2"
        assert p.load_combo.currentData() == "bending" and not p.unsaved
        # 복사: 방법 콤보를 키로 chit_rear → 빈 ID = <m>_t2
        _combo_to(p.recipe_combo, CHIT_METHOD_ID)
        assert p.method_id == CHIT_METHOD_ID and p.side_combo.currentData() == "rear"
        _press(p.copy_btn)
        assert p.method_id == f"{CHIT_METHOD_ID}_t2"
        assert replace(svc.method(f"{CHIT_METHOD_ID}_t2"), method_id=CHIT_METHOD_ID) == svc.method(CHIT_METHOD_ID)
        # 삭제: 케이스가 쓰는 방법은 거절(사유 그대로), 안 쓰는 방법은 확인 뒤 삭제
        asked: list[str] = []
        p.confirm_delete = lambda text: asked.append(text) or True
        _combo_to(p.recipe_combo, CHIT_METHOD_ID)
        _press(p.delete_btn)
        assert "chit_a1" in p.message.text() and CHIT_METHOD_ID in svc.methods()
        _combo_to(p.recipe_combo, f"{CHIT_METHOD_ID}_t2")
        _press(p.delete_btn)
        assert set(svc.methods()) == {CHIT_METHOD_ID, "bend_front"} and f"{CHIT_METHOD_ID}_t2" in asked[-1]
        p.confirm_delete = lambda _text: False                    # 아니요 → 그대로
        _press(p.delete_btn)
        assert p.method_id in svc.methods()
    finally:
        p.close()


def test_bad_new_id_message_explains_rule(qapp, tmp_path):
    app, p = _combo_panel(tmp_path)
    try:
        _keys(p.new_id_edit, "Comp Front")
        _press(p.new_btn)
        assert "INVALID_INPUT" in p.message.text() and app.recipe_links.service("rig").methods() == (CHIT_METHOD_ID,)
        _keys(p.new_id_edit, CHIT_METHOD_ID)
        _press(p.new_btn)
        assert "이미 있는" in p.message.text()
    finally:
        p.close()


# ---------------------------------------------------------------- 위치 조건: [타점 적용](폼만), [조건 추가] = 복사 + 타점

def test_condition_add_copies_method_and_applies_impact_point(qapp, tmp_path):
    app, p = _combo_panel(tmp_path)
    svc = app.recipe_links.service("rig")
    try:
        p.show_tab("conditions")
        before = p.values()
        tip0 = cm.tip_absolute(before)
        _spin(p.point_a, "1")
        _spin(p.point_b, "-0.5")
        _press(p.point_apply_btn)                                  # 폼만(미저장)
        v = p.values()
        assert cm.tip_absolute(v) == pytest.approx(tip0) and cm.impact_point(v) == pytest.approx((1.0, -0.5))
        for g in ("plate", "pcb", "placement"):                     # 지그·PCB·패키지가 함께 이동
            assert v[f"{g}.offset_a_mm"] - before[f"{g}.offset_a_mm"] == pytest.approx(
                -(1.0 - before["tip.offset_a_mm"]))
        assert p.state_badge.text() == "미저장" and p.steps.states[0] == REDO and p.unsaved
        assert svc.method(CHIT_METHOD_ID).chit.tip.offset_a_mm == before["tip.offset_a_mm"]
        _spin(p.point_a, "-1")
        _spin(p.point_b, "0.5")
        _press(p.point_new_btn)                                    # 지금 방법(폼 먼저 저장)을 복사 + 이 타점
        assert p.method_id == f"{CHIT_METHOD_ID}_t2", p.message.text()
        m0, m2 = svc.method(CHIT_METHOD_ID), svc.method(f"{CHIT_METHOD_ID}_t2")
        assert (m0.chit.tip.offset_a_mm, m0.chit.tip.offset_b_mm) == pytest.approx((1.0, -0.5))   # 앞 폼 저장됨
        assert (m2.chit.tip.offset_a_mm, m2.chit.tip.offset_b_mm) == pytest.approx((-1.0, 0.5))
        assert cm.tip_absolute(cm.to_values(m2)) == pytest.approx(tip0)
        assert m2.applies_to == m0.applies_to and m2.rig == m0.rig
        assert p.recipe_combo.currentText() == f"{CHIT_METHOD_ID}_t2 · 확정 0/2" and not p.unsaved
        assert [p.loads.new_cond.itemData(i) for i in range(p.loads.new_cond.count())] == [
            CHIT_METHOD_ID, f"{CHIT_METHOD_ID}_t2"]                # 하중 표 조건 = 방법 ID
    finally:
        p.close()


def test_impact_point_refused_with_rig_board(qapp, tmp_path, pump):
    app, p = _combo_panel(tmp_path)
    try:
        p.import_rig(str(FULL_RIG), FULL_RIG_ID)
        _idle(p, pump)
        rec = app.rigs.get(FULL_RIG_ID)
        app.rigs.set_roles(FULL_RIG_ID, {q.pid: ("replace" if q.name.upper().startswith("TIP") else "fixed")
                                         for q in rec.model.parts})
        p.select_rig(FULL_RIG_ID)
        p.show_tab("jig")
        p.set_load("compression", "front")
        _keys(p.new_id_edit, "rig_pcb")
        assert p.new_method() == "rig_pcb", p.message.text()
        assert p.groups["pcb"].isHidden() and p.groups["plate"].isHidden()
        assert not p.rig_board_note.isHidden() and "22" in p.rig_board_note.text()
        assert not p.point_box.isEnabled()
        assert not p.apply_impact_point(1.0, 0.0)
        assert p.add_impact_condition(1.0, 0.0) is None
        assert app.recipe_links.service("rig").methods() == (CHIT_METHOD_ID, "rig_pcb")
    finally:
        p.wait()
        p.close()


# ---------------------------------------------------------------- 지그·마찰 입력 → 그 방법 열만 재확정 필요

def test_friction_edit_needs_reconfirm_only_for_that_method(qapp, tmp_path, pump):
    app, p0 = _combo_panel(tmp_path)
    p0.close()
    add_chit_method(app, "chit_front", "front")
    _confirm(app)
    _confirm(app, "chit_front")
    p = ChitPanel(app)
    p.resize(1400, 820)
    p.show()
    svc = app.recipe_links.service("rig")
    try:
        assert p.method_id == "chit_front"                        # 첫 방법(ID 순)
        assert p.state_badge.text() == "확정됨 · 2/2" and not p.confirm_btn.isEnabled()
        _combo_to(p.recipe_combo, CHIT_METHOD_ID)
        p.show_tab("jig")
        box = p.friction
        assert box.isVisible() and box.values() == (0.0, None, 0.0)
        _spin(box.fs_spin, "0.3")
        assert not box.dc_spin.isEnabled()                         # μd 비움(= μs) → DC 끔
        _spin(box.fd_spin, "0.2")
        assert box.dc_spin.isEnabled() and "감쇠 DC" in box.message.text()
        _spin(box.dc_spin, "0.01")
        tip = p.spins["tip.length_mm"]
        _spin(tip, f"{tip.value() + 0.5:g}")                       # 지그·치수 칸도 같은 저장 흐름
        assert p.state_badge.text() == "미저장" and p.steps.states[0] == REDO and p.unsaved
        assert _cell(p, CHIT_METHOD_ID, "pkg_a") == "확정"           # 저장 전: 확정본 그대로
        assert svc.method(CHIT_METHOD_ID).chit.contacts.friction == 0.0
        _combo_to(p.recipe_combo, "chit_front")                    # 방법 전환 = 폼 저장
        co = svc.method(CHIT_METHOD_ID).chit.contacts
        assert (co.friction, co.friction_dynamic, co.friction_decay) == (0.3, 0.2, 0.01)
        assert [_cell(p, CHIT_METHOD_ID, q) for q in ("pkg_a", "pkg_b")] == ["재확정 필요"] * 2
        assert [_cell(p, "chit_front", q) for q in ("pkg_a", "pkg_b")] == ["확정"] * 2
        assert p.state_badge.text() == "확정됨 · 2/2" and not p.unsaved
        _combo_to(p.recipe_combo, CHIT_METHOD_ID)                  # 다시 읽기: 저장 값이 칸에 그대로
        assert p.friction.values() == (0.3, 0.2, 0.01) and p.state_badge.text() == "다시 확정 필요"
        assert f"{CHIT_METHOD_ID}--pkg_a" in p.notice.text() and p.confirm_btn.isEnabled()
    finally:
        p.wait()
        p.close()


def test_plate_material_fields_reach_the_confirmed_deck(qapp, tmp_path, pump):
    """받침판 E·ν·ρ 칸: 고치면 재확정이 필요하고, 확정하면 모델 파일의 받침판 재료 카드가 그 값이다. 지지는 굽힘에서만 보인다."""
    app, p = _combo_panel(tmp_path)
    _confirm(app)
    p.reload_project()
    combo = f"{CHIT_METHOD_ID}--pkg_a"
    try:
        p.show_tab("jig")
        keys = [f"plate.{k}" for k in ("e_mpa", "nu", "rho")]
        assert [p.spins[k].value() for k in keys] == [70000.0, 0.33, 2.7]           # 처음 값(시험기에 재료 카드 없음)
        assert all(p.spins[k].isVisible() for k in keys) and not p.spins["supports.e_mpa"].isVisible()
        assert p.state_badge.text() == "확정됨 · 2/2"
        for key, text in zip(keys, ("200000", "0.3", "7.85")):
            _spin(p.spins[key], text)
        assert p.state_badge.text() == "미저장"
        _press(p.generate_btn)                                      # 미리보기가 저장한다 → 다시 확정 필요
        _idle(p, pump)
        assert p.state_badge.text() == "다시 확정 필요", p.message.text()
        _press(p.confirm_btn)
        _idle(p, pump)
        assert p.state_badge.text() == "확정됨 · 2/2", p.message.text()
        cards = set()
        for f in (f for f in tmp_path.rglob("model.k") if combo in f.parts):        # 앞 확정본과 새 확정본
            lines = f.read_text(encoding="utf-8").splitlines()
            row = lines[lines.index("matfit_bending_jig", lines.index("*MAT_ELASTIC_TITLE")) + 2]
            cards.add(tuple(float(row[k:k + 10]) for k in (10, 20, 30)))
        assert cards == {(2.7e-9, 70000.0, 0.33), (7.85e-9, 200000.0, 0.3)}
        p.set_load("bending", "front")
        assert p.spins["supports.e_mpa"].isVisible() and not p.spins["plate.e_mpa"].isVisible()
    finally:
        p.wait()
        p.close()


# ---------------------------------------------------------------- 적용 PKG: Space 체크, 케이스 있는 PKG 빼기 거절

def test_applies_space_toggles_and_refuses_pkg_with_cases(qapp, tmp_path):
    app, p = _combo_panel(tmp_path)
    svc = app.recipe_links.service("rig")
    _chit_case(app, "chit_a1")
    p.reload_project()
    try:
        p.show_tab("applies")
        t = p.applies.table
        assert t.editTriggers() == QAbstractItemView.NoEditTriggers
        t.setFocus()
        t.setCurrentCell(_row(t, "pkg_b"), A_PKG)
        QTest.keyClick(t, Qt.Key_Space)                             # pkg_b 빼기(케이스 없음) → 바로 저장
        assert svc.applies_to(CHIT_METHOD_ID) == ("pkg_a",)
        assert t.item(_row(t, "pkg_b"), A_ON).checkState() == Qt.Unchecked
        assert t.item(_row(t, "pkg_b"), A_STATE).text() == "—" and _cell(p, CHIT_METHOD_ID, "pkg_b") == "—"
        assert p.recipe_combo.currentText() == f"{CHIT_METHOD_ID} · 확정 0/1"
        QTest.keyClick(t, Qt.Key_Space)                             # 다시 켜기
        assert svc.applies_to(CHIT_METHOD_ID) == ("pkg_a", "pkg_b")
        t.setCurrentCell(_row(t, "pkg_a"), A_PKG)
        QTest.keyClick(t, Qt.Key_Space)                             # 케이스가 있는 pkg_a → 거절·되돌림
        assert svc.applies_to(CHIT_METHOD_ID) == ("pkg_a", "pkg_b")
        assert t.item(_row(t, "pkg_a"), A_ON).checkState() == Qt.Checked
        assert "chit_a1" in p.applies.message.text()
    finally:
        p.close()


# ---------------------------------------------------------------- 미리보기: 통과·실패 행

def test_preview_pass_and_fail_rows(qapp, tmp_path, pump):
    app, p0 = _combo_panel(tmp_path)
    p0.close()
    app.project_service.update_package(PackageSpec("pkg_t", 30.0, 2.0, (Layer("die", 0.2, "die"),
                                                                        Layer("emc", 0.3, "emc"))))
    app.recipe_links.set_applies_to("rig", CHIT_METHOD_ID, ["pkg_a", "pkg_b", "pkg_t"])
    p = ChitPanel(app)
    p.resize(1400, 820)
    p.show()
    try:
        t = p.applies.table
        from PySide6.QtGui import QColor

        from ap_pkg_matfit.ui import theme
        assert t.item(_row(t, "pkg_t"), A_PKG).foreground().color() == QColor(theme.FAIL_FG)   # 방법 검사 오류
        assert "홈 폭" in t.item(_row(t, "pkg_t"), A_PKG).toolTip()
        _press(p.generate_btn)
        _idle(p, pump)
        assert t.item(_row(t, "pkg_a"), A_PREVIEW).text() == "통과 1/1"
        assert t.item(_row(t, "pkg_b"), A_PREVIEW).text() == "통과 1/1"
        assert t.item(_row(t, "pkg_t"), A_PREVIEW).text().startswith(f"실패 · {CHIT_METHOD_ID}: ")
        assert "통과 2/3" in p.message.text() and "pkg_t" in p.message.text()
        assert p.steps.states[1] == REDO and "실패 1" in p.steps.text()
        # 실패 PKG 행이 골라져 오른쪽은 그 조합: 3D 없음, 입력 검사 실패 행
        assert p.applies.current_package() == "pkg_t" and not len(p.viewer.canvas.faces)
        assert p.check_table.item(0, 1).text() == "실패" and "홈 폭" in p.check_table.item(0, 4).text()
        assert p.view_title.text() == f"{CHIT_METHOD_ID}--pkg_t · 미리보기 실패"
        # 통과 행을 키로 고르면 그 조합의 3D(고정 시험기 회색 + 생성 파트)·검사
        t.setFocus()
        t.setCurrentCell(_row(t, "pkg_b"), A_PKG)
        QTest.keyClick(t, Qt.Key_Up)
        assert p.applies.current_package() == "pkg_a" and f"{CHIT_METHOD_ID}--pkg_a" in p.view_title.text()
        cv = p.viewer.canvas
        assert cv.faces is not None and len(cv.faces) and cv.background.any() and (~cv.background).any()
        ct = p.check_table
        assert ct.rowCount() >= 5 and all(ct.item(r, 1).text() == "통과" for r in range(ct.rowCount()))
        # [시험 레시피 확정]: 검사를 통과한 조합만 확정, 실패 조합은 사유 줄(백엔드 거절)
        _press(p.confirm_btn)
        _idle(p, pump)
        msg = p.message.text()
        assert f"✓ {CHIT_METHOD_ID}--pkg_a" in msg and f"✕ {CHIT_METHOD_ID}--pkg_t: " in msg
        assert [_cell(p, CHIT_METHOD_ID, q) for q in ("pkg_a", "pkg_b", "pkg_t")] == ["확정", "확정", "미확정"]
        assert "확정 2/3" in p.steps.text()
        # 폼을 고치면 미리보기 칸은 '변경됨'
        p.show_tab("jig")
        sp = p.spins["tip.length_mm"]
        _spin(sp, f"{sp.value() + 0.5:g}")
        assert t.item(_row(t, "pkg_a"), A_PREVIEW).text() == "변경됨"
    finally:
        p.wait()
        p.close()


# ---------------------------------------------------------------- 확정 → 행렬 확정·③ k/n, PKG 두께 → 그 행만, 행렬 키

def test_confirm_then_pkg_change_flags_only_that_row(qapp, tmp_path, pump):
    app, p = _combo_panel(tmp_path)
    _chit_case(app, "chit_b1", pkg="pkg_b")
    p.reload_project()
    try:
        _press(p.confirm_btn)                                       # 미리보기 없이 눌러도 된다(백엔드 검사)
        _idle(p, pump)
        msg = p.message.text()
        assert f"✓ {CHIT_METHOD_ID}--pkg_a" in msg and f"✓ {CHIT_METHOD_ID}--pkg_b" in msg and "반영 chit_b1" in msg
        assert [_cell(p, CHIT_METHOD_ID, q) for q in ("pkg_a", "pkg_b")] == ["확정", "확정"]
        assert p.steps.states[2] == DONE and "확정 2/2" in p.steps.text()
        assert p.state_badge.text() == "확정됨 · 2/2" and not p.confirm_btn.isEnabled()
        c = app.project_service.load().case("chit_b1")
        assert c.test_recipe_id == f"{CHIT_METHOD_ID}--pkg_b"         # 확정 때 자동 연결
        assert p.deck_btn.isEnabled()                               # 고른 조합 확정본 폴더(model.k)
        thicker(app, "pkg_b")                                       # PKG 형상 저장 → 그 행만 재확정 필요
        assert p.package_saved() == (f"{CHIT_METHOD_ID}--pkg_b",)
        assert [_cell(p, CHIT_METHOD_ID, q) for q in ("pkg_a", "pkg_b")] == ["확정", "재확정 필요"]
        t = p.applies.table
        assert t.item(_row(t, "pkg_a"), A_STATE).text() == "확정"
        assert t.item(_row(t, "pkg_b"), A_STATE).text() == "다시 확정 필요"
        assert "확정 1/2 (pkg_b 다시 확정 필요)" in p.steps.text() and p.state_badge.text() == "다시 확정 필요"
        assert f"{CHIT_METHOD_ID}--pkg_b" in p.notice.text() and p.confirm_btn.isEnabled()
        # 조합 현황: 화살표로 pkg_b 칸 → [선택 조합 확정], Enter = 적용 PKG 탭의 그 행
        p.show_tab("matrix")
        mx = p.matrix
        assert mx.table.editTriggers() == QAbstractItemView.NoEditTriggers
        mx.table.setFocus()
        mx.table.setCurrentCell(0, 1)
        QTest.keyClick(mx.table, Qt.Key_Down)
        assert f"{CHIT_METHOD_ID}--pkg_b" in mx.reason.text() and mx.selected_cells() == [(CHIT_METHOD_ID, "pkg_b")]
        _press(mx.confirm_sel_btn)
        _idle(p, pump)
        assert f"{CHIT_METHOD_ID}--pkg_a" not in p.message.text() and f"✓ {CHIT_METHOD_ID}--pkg_b" in p.message.text()
        assert {s.state for s in app.recipe_links.combo_table("rig")} == {"확정"}
        c2 = app.project_service.load().case("chit_b1")
        assert c2.test_recipe_id == f"{CHIT_METHOD_ID}--pkg_b" and c2.test_recipe_hash != c.test_recipe_hash
        mx.table.setFocus()
        mx.table.setCurrentCell(1, 1)
        QTest.keyClick(mx.table, Qt.Key_Return)
        assert p.tab_keys()[p.tabs.currentIndex()] == "applies" and p.applies.current_package() == "pkg_b"
    finally:
        p.wait()
        p.close()


# ---------------------------------------------------------------- 케이스별 하중: 조건(= 방법)·PKG 콤보 키, [하중 추가]

def test_load_table_condition_pkg_keys_and_add_case_autolinks(qapp, tmp_path):
    app, p0 = _combo_panel(tmp_path)
    p0.close()
    add_chit_method(app, "chit_front", "front", pkgs=("pkg_a",))
    _confirm(app)
    p = ChitPanel(app)
    p.resize(1400, 820)
    p.show()
    ps = app.project_service
    try:
        _combo_to(p.recipe_combo, CHIT_METHOD_ID)
        p.show_tab("loads")
        loads = p.loads
        assert loads.new_cond.currentData() == CHIT_METHOD_ID      # 기본 = 지금 방법
        loads.table.clearSelection()
        loads.table.setCurrentCell(-1, -1)
        _combo_to(loads.new_pkg, "pkg_b")
        _keys(loads.new_id, "rear_b1")
        _press(loads.add_btn)                                       # 조건 케이스 → 확정된 조합이면 바로 연결
        c = ps.load().case("rear_b1")
        assert c is not None and (c.condition_id, c.specimen_id, c.orientation, c.test_id) == (
            CHIT_METHOD_ID, "spec_b", "rear", CHIT)
        assert c.test_recipe_id == f"{CHIT_METHOD_ID}--pkg_b" and "케이스에 반영했습니다" in p.load_message.text()
        assert p.matrix.cell(CHIT_METHOD_ID, "pkg_b").cases == ("rear_b1",)
        r = [x.case_id for x in loads.cases].index("rear_b1")
        pkg = loads.table.cellWidget(r, C_PKG)
        pkg.setFocus()
        QTest.keyClick(pkg, Qt.Key_Up)                              # pkg_a → 그 PKG 시편, 그 조합에 연결(Enter로 정함)
        QTest.keyClick(pkg, Qt.Key_Return)
        c = ps.load().case("rear_b1")
        assert (c.specimen_id, c.test_recipe_id) == ("spec_a", f"{CHIT_METHOD_ID}--pkg_a")
        cond = loads.table.cellWidget([x.case_id for x in loads.cases].index("rear_b1"), C_COND)
        assert cond.currentData() == CHIT_METHOD_ID
        cond.setFocus()
        QTest.keyClick(cond, Qt.Key_Up)                             # chit_front(미확정) → 방향 사본, 연결 풂
        QTest.keyClick(cond, Qt.Key_Return)
        c = ps.load().case("rear_b1")
        assert (c.condition_id, c.orientation, c.test_recipe_id) == ("chit_front", "front", None)
        assert "chit_front--pkg_a 미확정" in p.load_message.text()
        assert app.recipe_links.case_status(c).startswith("미확정 chit_front--pkg_a")
    finally:
        p.close()


# ---------------------------------------------------------------- 시험기 지그·PCB 사용·검사 실패 위치

def _rear_rig_board_preview(p, app, pump):  # noqa: ANN001
    p.import_rig(str(FULL_RIG), FULL_RIG_ID)
    _idle(p, pump)
    rec = app.rigs.get(FULL_RIG_ID)
    app.rigs.set_roles(FULL_RIG_ID, {q.pid: ("replace" if q.name.upper().startswith("TIP") else "fixed")
                                     for q in rec.model.parts})
    p.select_rig(FULL_RIG_ID)
    p.show_tab("jig")
    p.set_load("compression", "rear")
    _keys(p.new_id_edit, "rear_rig")
    assert p.new_method() == "rear_rig", p.message.text()
    assert p.generate(), p.message.text()
    _idle(p, pump)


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
    assert panel.applies.table.item(0, A_PREVIEW).text().startswith("실패 · rear_rig: ")


def test_tip_material_first_and_mass_updates(panel, chit_app, pump):
    from PySide6.QtWidgets import QFormLayout
    panel.show_tab("jig")
    panel.set_load("compression", "front")
    assert panel.new_method(), panel.message.text()
    form = panel.groups["tip"].layout()
    assert isinstance(form, QFormLayout)
    assert [form.itemAt(k, QFormLayout.FieldRole).widget() for k in (0, 1)] == [panel.tip_shape_combo, panel.tip_mat_combo]
    before = panel.tip_mass_label.text()
    assert before.endswith("mm³)")
    panel.spins["tip.length_mm"].setValue(panel.spins["tip.length_mm"].value() * 2)
    assert panel.tip_mass_label.text() != before
    panel.tip_mat_combo.setCurrentIndex(panel.tip_mat_combo.findData("steel"))
    assert panel.tip_mass_label.text().endswith("mm³)")


def test_new_method_tip_mesh_is_smooth_and_summary(panel, chit_app, pump):
    """새 시험 레시피는 팁 곡면 매끄러운 메쉬 기본값, 요약 줄에 분할·요소 수·Δt가 보인다."""
    panel.show_tab("jig")
    panel.set_load("compression", "front")
    assert panel.new_method() == "comp_front", panel.message.text()
    assert panel.spins["mesh.tip_cap_size_mm"].value() == 1.0
    assert panel.spins["mesh.tip_front_size_mm"].value() == 0.25
    txt = panel.tip_mesh_label.text()
    assert "원주 64" in txt and "팁 요소" in txt and "Δt" in txt
    panel.set_value("mesh.tip_cap_size_mm", 0.0)
    panel.set_value("mesh.tip_cap_angle_deg", 0.0)
    assert "원주 16" in panel.tip_mesh_label.text()


def test_tip_shape_switches_fields_and_keeps_each_shapes_values(panel, chit_app, pump):
    """형상을 돌출 핀형으로 바꾸면 핀 칸이 나타나고 바로 쓸 수 있는 값이 들어간다. 원통형으로 되돌리면 그 전 값이 돌아온다."""
    panel.show_tab("jig")
    panel.set_load("compression", "front")
    assert panel.new_method(), panel.message.text()
    form = panel.groups["tip"].layout()
    pins = [panel.spins[k] for k in ("tip.pin_diameter_mm", "tip.pin_length_mm")]

    def names():
        return [form.labelForField(panel.spins[k]).text() for k in ("tip.diameter_mm", "tip.length_mm")]
    assert panel.tip_shape_combo.currentText() == "원통형" and names() == ["지름", "길이"]
    assert not any(form.isRowVisible(w) for w in pins)
    panel.set_value("tip.cap_radius_mm", 80.0)
    before, saved = panel.values(), panel.method()
    mass = panel.tip_mass_label.text()
    panel.set_tip_shape("pin")
    assert names() == ["몸통 지름", "전체 길이"] and all(form.isRowVisible(w) for w in pins)
    v = panel.values()
    assert 0 < v["tip.pin_diameter_mm"] < v["tip.diameter_mm"] and 0 < v["tip.pin_length_mm"] < v["tip.length_mm"]
    assert v["tip.pin_diameter_mm"] / 2 <= v["tip.cap_radius_mm"] < 80.0 and panel._form_problems() == []  # noqa: SLF001
    assert panel.tip_mass_label.text() != mass and "핀 원주" in panel.tip_mesh_label.text()
    assert panel.method() == saved                                            # 저장 전에는 파일이 그대로
    panel.set_value("tip.pin_length_mm", 8.0)
    panel.set_tip_shape("cylinder")
    assert panel.values() == before and panel.tip_mass_label.text() == mass
    panel.set_tip_shape("pin")
    assert panel.values()["tip.pin_length_mm"] == 8.0                         # 핀 값도 기억한다
    # 미리보기가 저장하고 메쉬를 만든다. 다시 열면 핀형으로 보인다
    assert panel.generate()
    _idle(panel, pump)
    ct = panel.check_table
    assert all(ct.item(r, 1).text() == "통과" for r in range(ct.rowCount())), panel.message.text()
    assert panel.method().chit.tip.pin_length_mm == 8.0
    panel.set_values(before)
    assert panel.tip_shape_combo.currentData() == "cylinder" and not form.isRowVisible(pins[0])
    panel._load_form(panel.method())  # noqa: SLF001
    assert panel.tip_shape_combo.currentData() == "pin" and form.isRowVisible(pins[0])


def test_pin_shape_without_sizes_is_not_saved_as_a_cylinder(panel, chit_app, pump):
    """핀형을 골라 놓고 핀 칸을 0으로 두면 원통형으로 저장되지 않고 넣을 칸을 알린다."""
    panel.show_tab("jig")
    panel.set_load("compression", "front")
    assert panel.new_method(), panel.message.text()
    saved = panel.method()
    panel.set_tip_shape("pin")
    panel.set_value("tip.pin_length_mm", 0.0)
    assert "모두 넣고" in panel.message.text()
    panel.set_value("tip.pin_diameter_mm", 0.0)
    assert panel.tip_shape_combo.currentData() == "pin" and "돌출 지름과 돌출 길이를 넣어야" in panel.message.text()
    assert not panel.generate()
    assert "돌출 지름과 돌출 길이를 넣어야" in panel.message.text() and panel.method() == saved
    panel.set_value("tip.pin_diameter_mm", 5.0)
    panel.set_value("tip.pin_length_mm", 4.0)
    panel.set_value("tip.cap_radius_mm", 2.0)
    assert "핀 반지름 2.5 mm 이상" in panel.message.text()


def test_rear_compression_groove_generates_and_diagram(panel, chit_app, pump):
    """후면 압축: 받침판 윗면 홈(관통 아님) + 홈 폭 칸·도식, 미리보기 검사 통과."""
    panel.show_tab("jig")
    panel.set_load("compression", "rear")
    assert panel.new_method(), panel.message.text()
    assert panel.spins["plate.groove_width_mm"].value() == 30.0
    panel._focus_changed(None, panel.spins["plate.groove_width_mm"])
    assert panel.diagram._rear_groove() and panel.diagram.focus_key == "plate.groove_width_mm"  # noqa: SLF001
    panel.diagram.grab()
    assert panel.generate()
    _idle(panel, pump)
    ct = panel.check_table
    assert ct.rowCount() >= 5 and all(ct.item(r, 1).text() == "통과" for r in range(ct.rowCount()))
    panel.viewer.explode_check.setChecked(True)
    panel.viewer.canvas.grab()


def test_groove_offset_field_reaches_the_model(panel, chit_app, pump):
    """음각 오프셋 칸은 후면 압축에서만 켜지고, 넣은 값이 저장·미리보기 모델의 틈이 된다."""
    panel.show_tab("jig")
    spin = panel.spins["plate.groove_offset_mm"]
    panel.set_load("compression", "front")
    assert not spin.isEnabled()
    panel.set_load("compression", "rear")
    assert spin.isEnabled() and panel.new_method(), panel.message.text()
    assert (spin.value(), spin.minimum(), spin.singleStep()) == (0.0, 0.0, 0.01)
    panel.set_value("plate.groove_offset_mm", 0.05)
    assert panel.generate()
    _idle(panel, pump)
    assert panel.method().chit.plate.groove_offset_mm == 0.05
    ct = panel.check_table
    assert all(ct.item(r, 1).text() == "통과" for r in range(ct.rowCount()))
    assert any("홈 바닥 틈=0.05" in ct.item(r, c).text() + ct.item(r, c).toolTip()
               for r in range(ct.rowCount()) for c in range(ct.columnCount()) if ct.item(r, c))


def test_no_method_disables_preview_and_confirm(qapp, tmp_path):
    """CHIT 시험 레시피(방법)가 없으면 [미리보기]·[시험 레시피 확정]·[조건 추가]는 꺼지고 배지 '시험 레시피 없음'
    (굽힘 방법·대역 시험기만 있는 프로젝트)."""
    chit_app = make_combo_project(tmp_path, cases=False).app()
    panel = ChitPanel(chit_app)
    panel.resize(1400, 820)
    panel.show()
    assert chit_app.rig_recipes.methods() == () and panel.recipe_combo.count() == 0
    assert panel.state_badge.text() == "시험 레시피 없음" and "시험 레시피 없음" in panel.steps.text()
    for b in (panel.generate_btn, panel.confirm_btn, panel.copy_btn, panel.delete_btn, panel.point_new_btn):
        assert not b.isEnabled(), b.text()
    assert panel.new_btn.isEnabled()
    panel.wait()
    panel.close()


# ---------------------------------------------------------------- 1280×720: 새 탭은 가로 스크롤 없음

def test_chit_tabs_fit_1280x720(make_window, tmp_path, pump):
    app = make_combo_project(tmp_path, cases=False, chit=True).app()
    app.project_service.enable_test("impact")
    _chit_case(app, "chit_a1")
    win = make_window(app)
    win.resize(1280, 720)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.impact_tab_index)
    ch = mp.chit
    assert isinstance(ch, ChitPanel) and ch.method_id == CHIT_METHOD_ID
    assert win.minimumSizeHint().width() <= 1280 and win.minimumSizeHint().height() <= 720
    for key in ("conditions", "loads", "applies", "matrix"):
        ch.show_tab(key)
        pump(lambda: False, 0.15)
        areas = [a for a in ch.tabs.currentWidget().findChildren(QAbstractScrollArea) if a.isVisible()]
        assert all(a.horizontalScrollBar().maximum() == 0 for a in areas), (
            key, [(type(a).__name__, a.horizontalScrollBar().maximum()) for a in areas])
    row = ch.delete_btn
    assert row.mapTo(win, row.rect().topRight()).x() <= win.width()


# ---------------------------------------------------------------- 직접 부착(단계 35)

def test_direct_mount_from_new_recipe_to_confirmed_model(qapp, tmp_path, pump):
    """하중 조건 '직접 부착' → 지그·PCB 칸이 사라지고 충격면 연결 칸이 보인다 → 접촉만으로 바꿔 확정하면 덱에 TIED가 없다."""
    app, p = _combo_panel(tmp_path)
    svc = app.recipe_links.service("rig")
    try:
        p.show_tab("conditions")
        assert p.contact_combo.isHidden()                                # 다른 하중 조건에는 없는 칸
        _combo_to(p.load_combo, "direct")
        _combo_to(p.side_combo, "front")
        assert not p.contact_combo.isHidden() and "PCB" not in p.side_combo.itemText(1)
        _press(p.new_btn)
        assert p.method_id == "direct_front" and "충격면" in p.message.text(), p.message.text()
        assert svc.method("direct_front").chit.direct_contact == "tied" and not p.unsaved
        assert all(p.groups[g].isHidden() for g in ("supports", "plate", "pcb")) and not p.groups["tip"].isHidden()
        assert p.spins["mesh.pcb_size_mm"].isHidden() and not p.spins["mesh.pkg_size_mm"].isHidden()
        assert "'충격면 연결'" in p.rig_board_note.text() and not p.rig_board_note.isHidden()
        _combo_to(p.contact_combo, "automatic")
        assert p.unsaved and p.diagram.value_text("direct_contact") == "접촉만(닿아 있음)"
        tip0 = cm.tip_absolute(p.values())
        _spin(p.point_a, "1")
        _press(p.point_apply_btn)
        assert cm.tip_absolute(p.values()) == pytest.approx(tip0) and "패키지를 옮겼" in p.message.text()
        assert "PCB" not in p.message.text()
        p.friction.fs_spin.setValue(0.2)
        assert p.confirm()
        _idle(p, pump)
        m = svc.method("direct_front")
        assert (m.chit.load_type, m.chit.direct_contact, m.chit.contacts.friction) == ("direct", "automatic", 0.2)
        deck, = (app.project_root / "test_recipes" / "direct_front--pkg_a").glob("*/model.k")
        text = deck.read_text(encoding="utf-8")
        assert "matfit_package_mount" in text and "*CONTACT_TIED" not in text
        _combo_to(p.recipe_combo, CHIT_METHOD_ID)                         # 다른 레시피로 가면 칸이 돌아온다
        assert p.contact_combo.isHidden() and not p.groups["pcb"].isHidden() and p.rig_board_note.isHidden()
        assert p.side_combo.itemText(1) == cm.SIDE_LABELS["rear"]
    finally:
        p.wait()
        p.close()


def test_direct_mount_with_the_rig_pcb_left_tells_what_to_do(panel, chit_app, pump):
    panel.import_rig(str(FULL_RIG), FULL_RIG_ID)
    _idle(panel, pump)
    rec = chit_app.rigs.get(FULL_RIG_ID)
    pcb = next(p.pid for p in rec.model.parts if p.name.upper().startswith("PCB"))
    assert panel.set_role(pcb, "fixed")
    panel.set_load("direct", "front")
    assert str(pcb) in panel.rig_board_note.text() and "'빼기'" in panel.rig_board_note.text()
    assert panel.set_role(pcb, "drop")
    assert "빼기" not in panel.rig_board_note.text() and not panel.rig_board_note.isHidden()
