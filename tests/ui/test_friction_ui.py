"""지그↔시편 마찰(단계 18 D2) 화면 시험: 두 시험 지그·치수 탭의 마찰 묶음에 실제 키 입력(QTest) → 저장 → 다시 읽기,
DC 칸 활성 규칙(μd가 μs와 다를 때만), 칸 아래 경고, 편집 시 '재확정 필요' 표시."""
from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from ap_pkg_matfit.ui.pages.friction_box import SAME_TEXT, FrictionBox, OptionalCoefSpin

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


def _msg(box) -> str:
    """칸 아래 글(식의 줄바꿈 없는 공백은 보통 공백으로)."""
    return box.message.text().replace("\u00a0", " ")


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
        assert not box.message.isHidden() and "DC = 0" in _msg(box) and "μd" in _msg(box)
        assert "DC\u00a0>\u00a00" in box.message.text()             # 식은 한 줄에(줄바꿈 없는 공백)
        _type(box.dc_spin, "0.004")
        assert box.values() == (0.2, 0.15, 0.004) and box.message.isHidden()
        _type(box.fd_spin, "0.3")                                   # μd > μs: 경고(오류 아님)
        assert "보통 μd ≤ μs" in _msg(box) and not _msg(box).startswith("오류")
        _type(box.fd_spin, "0.2")                                   # μd = μs → DC 끔·0, 저장 값은 비움(= μs)
        assert not box.dc_spin.isEnabled() and box.values() == (0.2, None, 0.0) and box.message.isHidden()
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
    box.set_values(0.12345, 0.1234, 0.0)                    # 표시(0.123)로만 같은 원래 값끼리도 손대지 않으면 그대로
    assert box.values() == (0.12345, 0.1234, 0.0)


def test_mu_d_typed_equal_to_mu_s_saves_empty(qapp):
    """μd 칸에 μs와 같은 값을 적으면 저장 값은 비움(None) — 해시·재확정 상태가 바뀌지 않는다(μs가 표시보다 정밀해도)."""
    box = FrictionBox()
    box.show()
    try:
        box.set_values(0.12345, None, 0.0)
        _type(box.fd_spin, "0.123")                            # 칸에 보이는 μs와 같은 값
        assert box.fd_spin.optional_value() == pytest.approx(0.123) and not box.dc_spin.isEnabled()
        assert box.values() == (0.12345, None, 0.0)
        box.set_values(0.2, 0.15, 0.002)
        _type(box.fs_spin, "0.15")                             # μs를 μd와 같게 → μd 비움·DC 0
        assert box.values() == (0.15, None, 0.0)
    finally:
        box.close()


def test_hint_wraps_only_between_phrases():
    """칸 아래 안내는 두 구절 사이('· ' 뒤)에서만 접힌다 — 좁은 칸에서 '때만'만 홀로 다음 줄로 넘어가지 않게."""
    from ap_pkg_matfit.ui.pages.friction_box import HINT

    assert HINT.count(" ") == 1 and HINT.split(" ")[1].startswith("DC")
    assert HINT.replace("\u00a0", " ") == "μd 비움 = μs · DC는 μd ≠ μs일 때만"


# ---------------------------------------------------------------- 걸음(화살표·PgDn): 음수 없음

def test_stepping_down_never_goes_negative(qapp):
    """작은 양수에서 ↓·PgDn은 0에서 멈추고(음수 없음), 0에서 한 번 더 내리면 μd는 비움(= μs), μs·DC는 0 그대로."""
    box = FrictionBox()
    box.show()
    try:
        box.set_values(0.2, None, 0.0)
        fd = box.fd_spin
        for start, key in (("0.005", Qt.Key_Down), ("0.05", Qt.Key_PageDown)):
            _type(fd, start)
            QTest.keyClick(fd, key)
            assert fd.optional_value() == 0.0 and fd.value() == 0.0 and fd.text() != SAME_TEXT
            QTest.keyClick(fd, key)                                 # 0에서 내리면 비움(= μs)
            assert fd.optional_value() is None and fd.text() == SAME_TEXT
            assert box.values() == (0.2, None, 0.0)
        QTest.keyClick(fd, Qt.Key_PageDown)                         # 비움에서 더 내려도 비움
        assert fd.optional_value() is None and fd.value() == OptionalCoefSpin.NONE
        QTest.keyClick(fd, Qt.Key_Up)                               # 비움에서 올리면 0
        assert fd.optional_value() == 0.0

        fs = box.fs_spin
        for start, key in (("0.005", Qt.Key_Down), ("0.05", Qt.Key_PageDown)):
            _type(fs, start)
            QTest.keyClick(fs, key)
            assert fs.value() == 0.0
            QTest.keyClick(fs, key)
            assert fs.value() == 0.0 and box.values()[0] == 0.0
        _type(fs, "0.2")
        _type(fd, "0.1")                                            # μd ≠ μs → DC 칸 켜짐
        dc = box.dc_spin
        assert dc.isEnabled()
        for start, key in (("0.000005", Qt.Key_Down), ("0.00005", Qt.Key_PageDown)):
            _type(dc, start)
            QTest.keyClick(dc, key)
            assert dc.value() == 0.0
            QTest.keyClick(dc, key)
            assert dc.value() == 0.0
        assert min(box.shown()[0], box.shown()[2]) >= 0.0 and box.values()[1] == pytest.approx(0.1)
    finally:
        box.close()


# ---------------------------------------------------------------- 굽힘: 지그·치수 탭 키 입력 → 저장 → 다시 읽기 + 재확정

def _combo_bend(make_window, tmp_path, confirm: bool = True):
    """방법만으로 만든 굽힘 프로젝트(bend_std × pkg_a·pkg_b, 확정) → 2. 모델 > 3점굽힘 > 지그·치수 탭(1280×720)."""
    from tests.fixtures.combo_project import make_combo_project

    app = make_combo_project(tmp_path, rig=False).app()
    if confirm:
        res = app.recipe_links.confirm_combos("bend", "bend_std", ["pkg_a", "pkg_b"])
        assert all(r.error is None for r in res)
    win = make_window(app)
    win.resize(1280, 720)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.reload_project()
    mp.sub_tabs.setCurrentIndex(mp.bend_tab_index)
    bend = mp.bend
    bend.show_tab("jig")
    return app, win, mp, bend


def test_bend_friction_keys_save_reload_and_reconfirm(make_window, tmp_path):
    """굽힘 마찰은 시험 레시피(방법) 값: 지그·치수 탭 키 입력 → 미저장 → 저장(방법 + 조건 케이스 사본) → 조합 재확정 필요."""
    from ap_pkg_matfit.application.bend_recipes import method_path
    from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO

    app, _win, mp, bend = _combo_bend(make_window, tmp_path)
    links = app.recipe_links
    path = app.project_root / method_path("bend_std")
    before = path.read_bytes()
    box = bend.method_editor.friction
    assert box.isVisible() and box.title() == "지그↔시편 마찰"
    assert bend.steps.states[2] == DONE and bend.notice.isHidden()
    assert bend.flush("시험")                                     # 편집 없음: 저장도 없음(방법 파일 그대로)
    assert path.read_bytes() == before

    _type(box.fs_spin, "0.2")
    assert bend.unsaved and bend.state_badge.state == "unsaved" and bend.steps.states[0] == REDO
    assert not box.dc_spin.isEnabled()
    _type(box.fd_spin, "0.15")
    assert box.dc_spin.isEnabled() and "DC = 0" in _msg(box)
    _type(box.dc_spin, "0.002")
    assert box.message.isHidden()
    assert bend.flush("시험")
    m = links.service("bend").method("bend_std")
    assert (m.friction_static, m.friction_dynamic, m.friction_decay) == (0.2, 0.15, 0.002)
    for cid in ("bend_a_front", "bend_a_rear"):                   # 조건 케이스 사본(B1)
        c = app.project_service.load().case(cid)
        assert (c.friction_static, c.friction_dynamic, c.friction_decay) == (0.2, 0.15, 0.002)

    mp.reload_project()                                            # 다시 읽기: 저장 값이 칸에 그대로
    assert {s.state for s in links.combo_table("bend")} == {"재확정 필요"}
    assert bend.steps.states[2] == REDO and not bend.notice.isHidden()
    box = bend.method_editor.friction
    assert box.values() == (0.2, 0.15, 0.002) and box.dc_spin.isEnabled()


# ---------------------------------------------------------------- 소형충격: 지그·치수 탭 키 입력 → 초안 저장 → 다시 읽기 + 재확정

def _combo_chit(tmp_path, confirm: bool = True):
    """방법만으로 만든 프로젝트의 CHIT 방법 chit_rear(× pkg_a·pkg_b, 확정) → 소형충격 패널(1280×720) 지그·치수 탭."""
    from ap_pkg_matfit.ui.pages.chit_panel import ChitPanel
    from tests.fixtures.combo_project import CHIT_METHOD_ID, make_combo_project

    app = make_combo_project(tmp_path, cases=False, chit=True).app()
    if confirm:
        assert all(r.error is None for r in app.recipe_links.confirm_combos("rig", CHIT_METHOD_ID, ["pkg_a", "pkg_b"]))
    panel = ChitPanel(app)
    panel.resize(1280, 720)
    panel.show()
    panel.show_tab("jig")
    return app, panel


def test_chit_friction_keys_save_reload_and_reconfirm(qapp, tmp_path, pump):
    from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO

    app, panel = _combo_chit(tmp_path)
    states = lambda: {s.state for s in app.recipe_links.combo_table("rig")}  # noqa: E731
    try:
        box = panel.friction
        assert box.isVisible() and box.values() == (0.0, None, 0.0)
        assert panel.state_badge.text() == "확정됨 · 2/2" and panel.steps.states == [DONE, DONE, DONE]
        _type(box.fs_spin, "0.3")
        assert panel.state_badge.text() == "미저장" and panel.steps.states[0] == REDO
        _type(box.fd_spin, "0.2")
        assert box.dc_spin.isEnabled() and "DC = 0" in _msg(box)
        _type(box.dc_spin, "0.01")
        assert box.message.isHidden()
        assert panel.generate()                                    # [미리보기]가 방법을 먼저 저장한다
        _idle(panel, pump)
        co = app.recipe_links.service("rig").method("chit_rear").chit.contacts
        assert (co.friction, co.friction_dynamic, co.friction_decay) == (0.3, 0.2, 0.01)
        assert states() == {"재확정 필요"} and panel.state_badge.text() == "다시 확정 필요"

        panel.reload_project()                                     # 다시 읽기: 저장 값이 칸에 그대로
        assert panel.friction.values() == (0.3, 0.2, 0.01) and not panel.unsaved
        _type(panel.friction.fs_spin, "0")                         # 확정 값(0 · 비움 · 0)으로 되돌려 저장하면 확정
        _type(panel.friction.fd_spin, "")
        assert panel.friction.values() == (0.0, None, 0.0) and panel.state_badge.text() == "미저장"
        assert panel.flush("시험")
        panel.reload_project()
        assert states() == {"확정"} and panel.state_badge.text() == "확정됨 · 2/2"
    finally:
        panel.wait()
        panel.close()


# ---------------------------------------------------------------- 배치: 굽힘 칸 왼쪽 끝 맞춤, 소형충격 가로 넘침 ≤ main

def test_bend_friction_fields_align_with_jig_fields_and_reachable(make_window, tmp_path):
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QScrollArea

    _app, win, _mp, bend = _combo_bend(make_window, tmp_path, confirm=False)
    QTest.qWait(50)
    ed = bend.method_editor
    box = ed.friction
    jig_spins = list(ed.spins[BEND].values())
    x = {sp.mapTo(win, QPoint(0, 0)).x() for sp in jig_spins}
    x |= {sp.mapTo(win, QPoint(0, 0)).x() for sp in (box.fs_spin, box.fd_spin, box.dc_spin)}
    assert len(x) == 1                                              # 지그 칸과 마찰 칸의 왼쪽 끝이 한 줄
    assert box.mapTo(win, QPoint(0, 0)).x() == ed.groups[BEND].mapTo(win, QPoint(0, 0)).x()
    sc = box.parentWidget()
    while sc is not None and not isinstance(sc, QScrollArea):
        sc = sc.parentWidget()
    assert sc is not None                                           # 첫 화면에 다 안 들어가도 스크롤로 닿는다
    sc.ensureWidgetVisible(box.fs_spin)
    QTest.qWait(20)
    top = box.fs_spin.mapTo(sc.viewport(), QPoint(0, 0)).y()
    assert 0 <= top and top + box.fs_spin.height() <= sc.viewport().height()


def test_chit_jig_tab_overflow_not_wider_than_main(make_window, tmp_path, pump):
    """1280×720 소형충격 지그·치수 탭의 가로 넘침이 main(eaad06a, 마찰 묶음 전)보다 크지 않다: 마찰 묶음은 세 열 아래
    전체 폭이라 열 폭(팁 칸 위치)을 바꾸지 않는다."""
    from tests.fixtures.combo_project import CHIT_METHOD_ID, make_combo_project

    base_overflow = 137     # main eaad06a에서 같은 장면(창 1280×720, 레시피 선택)으로 한 번 잰 가로 스크롤 최댓값(px)
    app = make_combo_project(tmp_path, cases=False, chit=True).app()
    app.project_service.enable_test("impact")
    win = make_window(app)
    win.resize(1280, 720)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.impact_tab_index)
    ch = mp.chit
    assert ch.method_id == CHIT_METHOD_ID
    ch.show_tab("jig")
    _idle(ch, pump)
    hbar = ch.jig_scroll.horizontalScrollBar()
    assert hbar.maximum() <= base_overflow
    holder = ch.jig_scroll.widget()
    fb = ch.friction                                                # 세 열(팁·메쉬 열 포함) 아래, 앞 두 열 폭
    below = max(g.mapTo(holder, g.rect().bottomLeft()).y() for g in ch.groups.values() if not g.isHidden())
    assert fb.mapTo(holder, fb.rect().topLeft()).y() > below
    left = fb.mapTo(holder, fb.rect().topLeft()).x()
    assert left == ch.groups["supports"].mapTo(holder, ch.groups["supports"].rect().topLeft()).x()
    assert left + fb.width() == ch.groups["pcb"].mapTo(holder, ch.groups["pcb"].rect().topRight()).x() + 1
    assert left + fb.width() <= ch.jig_scroll.viewport().width()   # 왼쪽 끝으로 스크롤하면 칸 아래 글 끝까지 보인다
    assert fb.hint.height() < 2 * fb.hint.fontMetrics().height()   # 안내 한 줄


# ---------------------------------------------------------------- μd = μs 저장 = 비움(해시·재확정 그대로), 마찰은 고쳤을 때만 저장

def test_bend_mu_d_equal_mu_s_and_friction_saved_only_when_edited(make_window, tmp_path):
    """지그 칸만 고치면 마찰은 읽은 값 그대로 저장, μd에 μs와 같은 값을 적으면 비움으로 저장(해시·확정 그대로)."""
    import json
    from dataclasses import replace

    from ap_pkg_matfit.application.bend_recipes import method_path
    from tests.fixtures.combo_project import make_combo_project

    app = make_combo_project(tmp_path, rig=False).app()
    links = app.recipe_links
    m0 = links.service("bend").method("bend_std")
    links.save_method("bend", replace(m0, friction_static=0.2))
    assert all(r.error is None for r in links.confirm_combos("bend", "bend_std", ["pkg_a", "pkg_b"]))
    win = make_window(app)
    win.resize(1280, 720)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.bend_tab_index)
    bend = mp.bend
    bend.show_tab("jig")
    ed = bend.method_editor
    box = ed.friction
    assert box.values() == (0.2, None, 0.0)
    first = next(iter(ed.spins[BEND].values()))
    _type(first, "9")                                              # 지그 칸만 고침: 마찰은 읽은 값 그대로
    assert bend.flush("시험")
    m = links.service("bend").method("bend_std")
    assert (m.friction_static, m.friction_dynamic, m.friction_decay) == (0.2, None, 0.0)
    _type(first, "0")                                              # 지그 칸 되돌림(기본)
    assert bend.flush("시험")

    mp.reload_project()
    box = bend.method_editor.friction
    _type(box.fd_spin, "0.2")                                       # μd에 μs와 같은 값 → 비움으로 저장
    assert box.values() == (0.2, None, 0.0)
    assert bend.flush("시험")
    raw = json.loads((app.project_root / method_path("bend_std")).read_text(encoding="utf-8"))
    assert "friction_dynamic" not in raw and raw["friction_static"] == 0.2
    mp.reload_project()
    assert {s.state for s in links.combo_table("bend")} == {"확정"}  # μd = μs: 해시 그대로(확정 유지)
    assert bend.method_editor.friction.fd_spin.text() == SAME_TEXT
    assert not bend.unsaved and bend.state_badge.state == "combo_done"


def test_chit_mu_d_equal_mu_s_keeps_confirmed(qapp, tmp_path, pump):
    from ap_pkg_matfit.application.rig_recipes import method_path

    app, panel = _combo_chit(tmp_path)
    try:
        assert "확정됨" in panel.state_badge.text()
        _type(panel.friction.fd_spin, "0")                         # μs(0)와 같은 μd → 비움 = 확정 값 그대로
        assert panel.friction.values() == (0.0, None, 0.0) and "확정됨" in panel.state_badge.text()
        assert not panel.unsaved
        assert panel.generate()
        _idle(panel, pump)
        co = app.recipe_links.service("rig").method("chit_rear").chit.contacts
        assert co.friction_dynamic is None
        raw = (app.project_root / method_path("chit_rear")).read_text(encoding="utf-8")
        assert "friction_dynamic" not in raw
        assert {s.state for s in app.recipe_links.combo_table("rig")} == {"확정"}
    finally:
        panel.wait()
        panel.close()
