"""지그↔시편 마찰(단계 18 D2) 화면 시험: 두 시험 지그·치수 탭의 마찰 묶음에 실제 키 입력(QTest) → 저장 → 다시 읽기,
DC 칸 활성 규칙(μd가 μs와 다를 때만), 칸 아래 경고, 편집 시 '재확정 필요' 표시."""
from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from ap_pkg_matfit.ui.pages.friction_box import SAME_TEXT, FrictionBox, OptionalCoefSpin
from tests.fixtures.chit_project import make_chit_project

BEND = "bending.3point@1"


def _type(spin, text: str) -> None:
    """실제 키 입력: 칸에 초점 → 전체 선택(Ctrl+A) → 글자 입력(빈 글이면 Backspace로 지움) → Return."""
    spin.setFocus()
    le = spin.lineEdit()
    QTest.keyClick(le, Qt.Key_A, Qt.ControlModifier)
    if text:
        QTest.keyClicks(le, text)
    else:
        QTest.keyClick(le, Qt.Key_Backspace)
    QTest.keyClick(le, Qt.Key_Return)


def _idle(panel, pump) -> None:
    assert pump(lambda: not panel.busy, 60)
    pump(lambda: False, 0.05)


# ---------------------------------------------------------------- 공용 묶음: 키 입력·DC 활성·칸 아래 글

def test_friction_box_keys_dc_rule_and_messages(qapp):
    box = FrictionBox()
    box.show()
    edits = []
    box.edited.connect(lambda: edits.append(1))
    try:
        box.set_values(0.0, None, 0.0)
        assert not edits and box.fd_spin.text() == SAME_TEXT and not box.dc_spin.isEnabled()
        assert box.message.isHidden()
        _type(box.fs_spin, "0.2")
        assert box.values() == (0.2, None, 0.0) and edits and not box.dc_spin.isEnabled()   # μd 비움 = μs
        _type(box.fd_spin, "0.15")
        assert box.values() == (0.2, 0.15, 0.0) and box.dc_spin.isEnabled()
        assert not box.message.isHidden() and "DC = 0" in box.message.text() and "μd" in box.message.text()
        _type(box.dc_spin, "0.004")
        assert box.values() == (0.2, 0.15, 0.004) and box.message.isHidden()
        _type(box.fd_spin, "0.3")                                   # μd > μs: 경고(오류 아님)
        assert "보통 μd ≤ μs" in box.message.text() and not box.message.text().startswith("오류")
        _type(box.fd_spin, "0.2")                                   # μd = μs → DC 끔·0
        assert not box.dc_spin.isEnabled() and box.values() == (0.2, 0.2, 0.0) and box.message.isHidden()
        _type(box.fd_spin, "0.1")
        _type(box.dc_spin, "0.5")
        _type(box.fd_spin, "")                                      # 지우면 비움(= μs) → DC 끔·0
        assert box.fd_spin.optional_value() is None and box.fd_spin.text() == SAME_TEXT
        assert box.values() == (0.2, None, 0.0) and not box.dc_spin.isEnabled()
        _type(box.fs_spin, "1.5")                                   # 범위 밖 글은 칸이 받지 않는다(0~1)
        assert box.values()[0] <= 1.0
    finally:
        box.close()


def test_optional_spin_arrow_keys_cross_empty(qapp):
    sp = OptionalCoefSpin()
    sp.show()
    try:
        assert sp.optional_value() is None
        sp.setFocus()
        QTest.keyClick(sp, Qt.Key_Up)                       # 비움 → 0
        assert sp.optional_value() == 0.0
        QTest.keyClick(sp, Qt.Key_Up)
        assert sp.optional_value() == pytest.approx(0.01)
        QTest.keyClick(sp, Qt.Key_Down)
        QTest.keyClick(sp, Qt.Key_Down)                     # 0 → 비움
        assert sp.optional_value() is None and sp.text() == SAME_TEXT
    finally:
        sp.close()


def test_untouched_values_keep_exact_floats(qapp):
    box = FrictionBox()
    box.set_values(0.12345, 0.0987654, 1.23e-7)
    assert box.values() == (0.12345, 0.0987654, 1.23e-7)   # 표시 정밀도로 깎지 않는다(손대지 않으면 해시 그대로)


# ---------------------------------------------------------------- 굽힘: 지그·치수 탭 키 입력 → 저장 → 다시 읽기 + 재확정

def test_bend_friction_keys_save_reload_and_reconfirm(make_window, project):
    from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO

    app = project.app()
    ps = app.project_service
    bends = ("bend_a_front", "bend_a_rear")
    r = app.bend_recipes.confirm("bend_std", project.recipe_path, bends)
    ps.link_bend_recipe(bends, "bend_std", r.recipe_hash)
    before = (project.root / "project.json").read_bytes()
    win = make_window(app)
    win.resize(1280, 720)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.reload_project()
    mp.sub_tabs.setCurrentIndex(mp.bend_tab_index)
    bend = mp.bend
    bend.show_tab("jig")
    box = bend.jig_editor.friction[BEND]
    assert box.isVisible() and box.title() == "지그↔시편 마찰"
    assert bend.steps.states[2] == DONE and bend.notice.isHidden()
    assert bend.flush_jig_edits("시험")                         # 편집 없음: 저장도 없음(기본 마찰 = 파일 그대로)
    assert (project.root / "project.json").read_bytes() == before

    _type(box.fs_spin, "0.2")
    assert bend.recipe.dirty and not bend.notice.isHidden() and bend.steps.states[2] == REDO
    assert not box.dc_spin.isEnabled()
    _type(box.fd_spin, "0.15")
    assert box.dc_spin.isEnabled() and "DC = 0" in box.message.text()
    _type(box.dc_spin, "0.002")
    assert box.message.isHidden()
    assert bend.flush_jig_edits("시험")
    for cid in bends:
        c = ps.load().case(cid)
        assert (c.friction_static, c.friction_dynamic, c.friction_decay) == (0.2, 0.15, 0.002)
    assert set(app.bend_recipes.stale()) >= set(bends)            # 마찰은 시험 레시피 값 → 확정본과 달라짐

    mp.reload_project()                                            # 다시 읽기: 저장 값이 칸에 그대로
    box = bend.jig_editor.friction[BEND]
    assert box.values() == (0.2, 0.15, 0.002) and box.dc_spin.isEnabled()


# ---------------------------------------------------------------- 소형충격: 지그·치수 탭 키 입력 → 초안 저장 → 다시 읽기 + 재확정

def test_chit_friction_keys_save_reload_and_reconfirm(qapp, tmp_path, pump):
    from ap_pkg_matfit.ui.pages.chit_panel import ChitPanel
    from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO
    from tests.fixtures.chit_project import link_summary_rig

    app = make_chit_project(tmp_path, datasets=False).app()
    r = link_summary_rig(app)
    panel = ChitPanel(app)
    panel.resize(1280, 720)
    panel.show()
    try:
        panel.reload()
        panel.select_recipe(r.recipe_id)
        panel.show_tab("jig")
        box = panel.friction
        assert box.isVisible() and box.values() == (0.0, None, 0.0)
        assert "확정됨" in panel.state_badge.text() and panel.steps.states == [DONE, DONE, DONE]
        _type(box.fs_spin, "0.3")
        assert panel.state_badge.text() == "미확정 변경" and panel.confirm_btn.isEnabled()
        assert panel.steps.states[1:] == [REDO, REDO]
        _type(box.fd_spin, "0.2")
        assert box.dc_spin.isEnabled() and "DC = 0" in box.message.text()
        _type(box.dc_spin, "0.01")
        assert box.message.isHidden()
        assert panel.generate()                                    # [미리보기]가 초안을 저장한다
        _idle(panel, pump)
        co = app.rig_recipes.draft(r.recipe_id).chit.contacts
        assert (co.friction, co.friction_dynamic, co.friction_decay) == (0.3, 0.2, 0.01)

        panel.reload()                                             # 다시 읽기: 저장 값이 칸에 그대로
        panel.select_recipe(r.recipe_id)
        assert panel.friction.values() == (0.3, 0.2, 0.01) and panel.state_badge.text() == "미확정 변경"
        _type(panel.friction.fs_spin, "0")                         # 확정 값(0 · 비움 · 0)으로 되돌리면 확정됨
        _type(panel.friction.fd_spin, "")
        assert panel.friction.values() == (0.0, None, 0.0)
        assert "확정됨" in panel.state_badge.text()
    finally:
        panel.wait()
        panel.close()
