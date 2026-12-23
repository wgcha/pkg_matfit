"""시험 레시피(방법)·PKG 분리 화면 E3(계약 stage18e-recipe-split-ui.md §3·§7): 3·4단계, 실제 키 입력(QTest, offscreen).

3단계: 시험 레시피 열 = `case_status`(미확정 m--p / ✓ m--p@h8 / ⚠ 재확정 필요 m--p@h8), 역할 칸 = 피팅/검증 콤보(키로 바꾸면
저장), 고른 케이스가 미확정·재확정 필요면 [2단계에서 확정] → 2. 모델 › 그 시험 탭 › 조합 현황의 그 칸. CHIT 연결 표는 없다.
4단계: 고르기 창 행 글에 PKG·조합 상태, 위 [PKG ▾](기본 = 계획 PKG, "모든 PKG") 거름, 골라 둔 다른 PKG 케이스는 "⚠ 다른 PKG",
고른 케이스의 조합 PKG로 계획 PKG 자동 맞춤. 값은 모두 예시 값이다."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox

from ap_pkg_matfit.ui.pages.stage_pick import ALL_PKGS, OTHER_PKG
from ap_pkg_matfit.ui.pages.test_data_page import C_ROLE, JUMP_TEXT
from tests.fixtures.combo_project import CHIT_METHOD_ID, RECIPE_PATH, make_combo_project, thicker


def _press(btn) -> None:  # noqa: ANN001
    assert btn.isEnabled() and btn.isVisibleTo(btn.window()), btn.text()
    btn.setFocus()
    QTest.keyClick(btn, Qt.Key_Space)


def _to_row(view, row: int) -> None:  # noqa: ANN001 - 표·목록: 초점 → 화살표로 그 행
    view.setFocus()
    cur = view.currentRow() if hasattr(view, "currentRow") else view.currentIndex().row()
    if cur < 0:
        QTest.keyClick(view, Qt.Key_Home)
    for _ in range(view.model().rowCount() + 2):
        cur = view.currentRow()
        if cur == row:
            return
        QTest.keyClick(view, Qt.Key_Down if cur < row else Qt.Key_Up)
    assert view.currentRow() == row


def _select_case(data, case_id: str) -> None:  # noqa: ANN001
    t = data.case_table
    _to_row(t, [t.item(r, 0).text() for r in range(t.rowCount())].index(case_id))
    assert data.case_id() == case_id


def _combo_to(cb, data) -> None:  # noqa: ANN001
    cb.setFocus()
    want = cb.findData(data)
    assert want >= 0
    for _ in range(cb.count() + 1):
        if cb.currentIndex() == want:
            return
        QTest.keyClick(cb, Qt.Key_Down if cb.currentIndex() < want else Qt.Key_Up)
    assert cb.currentIndex() == want


def _window(make_window, app):  # noqa: ANN001
    win = make_window(app)
    win.resize(1280, 720)
    return win


def _idle(panel, pump) -> None:  # noqa: ANN001
    busy = getattr(panel, "task_busy", None) or (lambda: panel.busy)
    assert pump(lambda: not busy(), 120), panel.message.text()


def _matrix_cell(panel) -> tuple[str, str]:  # noqa: ANN001 - (방법, PKG) 지금 칸
    m = panel.matrix
    ix = m.table.currentIndex()
    return m.methods[ix.column() - 1], m.packages[ix.row()]


# ---------------------------------------------------------------- 3단계

def test_stage3_status_role_combo_and_jump_to_combo_cell(make_window, tmp_path, pump):
    fx = make_combo_project(tmp_path, chit=True)
    app = fx.app()
    links, ps = app.recipe_links, app.project_service
    ps.add_case(links.case_for_condition("rig", CHIT_METHOD_ID, "chit_b", ps.specimen_for("pkg_b")), join_stages=False)
    win = _window(make_window, app)
    data, mp = win.pages["data"], win.pages["model"]
    win.tabs.setCurrentWidget(data)
    assert not hasattr(data, "chit_links")                        # 연결은 조건·PKG로 자동(연결 표 없음)
    assert data.status_text("bend_a_front") == "미확정 bend_std--pkg_a"
    assert data.status_text("chit_b") == "미확정 chit_rear--pkg_b"
    pump(lambda: False, 0.2)
    assert data.case_table.horizontalScrollBar().maximum() == 0     # 1280 창: 상태 열까지 가로 스크롤 없음
    page_scroll = data.parentWidget().parentWidget()
    assert page_scroll.horizontalScrollBar().maximum() == 0
    # 미확정 케이스를 키로 고르면 상태 줄 + [2단계에서 확정] → 굽힘 탭 조합 현황 그 칸(표에 초점)
    _select_case(data, "bend_a_rear")
    assert "미확정 bend_std--pkg_a" in data.status_label.text() and data.jump_btn.text() == JUMP_TEXT
    _press(data.jump_btn)
    bend = mp.bend
    assert win.tabs.currentWidget() is mp and mp.sub_tabs.currentIndex() == mp.bend_tab_index
    assert bend.tabs.currentIndex() == bend.tab_index("matrix")
    assert _matrix_cell(bend) == ("bend_std", "pkg_a") and QApplication.focusWidget() is bend.matrix.table
    assert bend.matrix.reason.text().startswith("bend_std--pkg_a: 미확정")
    # 거기서 [선택 조합 확정] → 3단계 상태 ✓(자동 연결), 버튼 숨김
    _press(bend.matrix.confirm_sel_btn)
    _idle(bend, pump)
    win.tabs.setCurrentWidget(data)
    assert data.status_text("bend_a_front").startswith("✓ bend_std--pkg_a@")
    _select_case(data, "bend_a_front")
    assert data.jump_btn.isHidden()
    # CHIT 케이스 → 소형충격 탭의 그 칸
    _select_case(data, "chit_b")
    _press(data.jump_btn)
    assert mp.sub_tabs.currentIndex() == mp.impact_tab_index
    assert _matrix_cell(mp.chit) == (CHIT_METHOD_ID, "pkg_b")
    # 역할 칸: 그 행 → 오른쪽 화살표로 역할 칸 → F2(콤보) → Down → Enter = 검증 저장(4단계 자동 채움에서 빠짐)
    win.tabs.setCurrentWidget(data)
    t = data.case_table
    _select_case(data, "bend_a_rear")
    row = t.currentRow()
    assert t.item(row, C_ROLE).text() == "피팅" and not (t.item(row, 0).flags() & Qt.ItemIsEditable)
    for _ in range(C_ROLE + 1):
        if t.currentColumn() == C_ROLE:
            break
        QTest.keyClick(t, Qt.Key_Right if t.currentColumn() < C_ROLE else Qt.Key_Left)
    assert t.currentColumn() == C_ROLE
    QTest.keyClick(t, Qt.Key_F2)
    editor = QApplication.focusWidget()
    assert isinstance(editor, QComboBox) and editor.currentData() == "fit"
    QTest.keyClick(editor, Qt.Key_Down)
    QTest.keyClick(editor, Qt.Key_Return)                           # 대리자가 다음 이벤트 때 반영(큐 호출)
    assert pump(lambda: ps.load().case("bend_a_rear").role == "validation", 5)
    assert "검증" in data.case_message.text()
    assert t.item(row, C_ROLE).text() == "검증"
    assert "bend_a_rear" not in win.pages["stage"].cases_for("bending.3point@1")
    # PKG 형상 변경 → 연결 케이스 ⚠ 재확정 필요(stale 전달) → [2단계에서 확정] → 재확정 필요 칸
    thicker(app, "pkg_a")
    win.tabs.setCurrentWidget(mp)
    win.tabs.setCurrentWidget(data)                                 # 탭을 열면 상태를 다시 읽는다
    assert data.status_text("bend_a_front").startswith("⚠ 재확정 필요 bend_std--pkg_a@")
    _select_case(data, "bend_a_front")
    assert not data.jump_btn.isHidden()
    _press(data.jump_btn)
    assert mp.sub_tabs.currentIndex() == mp.bend_tab_index and _matrix_cell(bend) == ("bend_std", "pkg_a")
    assert bend.matrix.cell("bend_std", "pkg_a").state == "재확정 필요"


# ---------------------------------------------------------------- 4단계

def test_stage4_pick_dialog_pkg_filter_status_and_plan_package(make_window, tmp_path):
    fx = make_combo_project(tmp_path, rig=False)
    app = fx.app()
    links, ps = app.recipe_links, app.project_service
    assert all(r.error is None for r in links.confirm_combos("bend", "bend_std", ["pkg_a", "pkg_b"]))
    ps.add_case(links.case_for_condition("bend", "bend_std:front", "bend_b_front", ps.specimen_for("pkg_b")),
                join_stages=False)
    assert "케이스에 반영했습니다" in links.autolink_new_case("bend_b_front")
    win = _window(make_window, app)
    st = win.pages["stage"]
    win.tabs.setCurrentWidget(st)
    st.picker.choose(RECIPE_PATH)
    assert st.recipe_package() == "pkg_a"
    dlg = st.picker_dialog(0)
    dlg.show()
    try:
        f = dlg.pkg_filter
        assert [f.itemText(i) for i in range(f.count())] == ["pkg_a", "pkg_b", ALL_PKGS]
        assert f.currentData() == "pkg_a"                              # 기본 = 계획 PKG
        assert dlg.visible_cases() == ("bend_a_front", "bend_a_rear")
        text = dlg.case_text("bend_a_front")
        assert "  ·  pkg_a  ·  " in text and "시험 레시피 ✓ bend_std--pkg_a" in text
        # [PKG ▾] 키로 pkg_b: 골라 둔 pkg_a 케이스는 보이되 "⚠ 다른 PKG"
        _combo_to(f, "pkg_b")
        assert dlg.visible_cases() == ("bend_a_front", "bend_a_rear", "bend_b_front")
        assert OTHER_PKG in dlg.case_text("bend_a_front") and OTHER_PKG not in dlg.case_text("bend_b_front")
        assert "시험 레시피 ✓ bend_std--pkg_b" in dlg.case_text("bend_b_front")
        # 목록 키 입력: pkg_b 케이스 Space 체크, pkg_a 케이스 Space 해제(행은 그대로 보이고 표시만 빠짐)
        ids = list(dlg.case_ids())
        for cid in ("bend_b_front", "bend_a_front", "bend_a_rear"):
            _to_row(dlg.case_list, ids.index(cid))
            QTest.keyClick(dlg.case_list, Qt.Key_Space)
        assert dlg.checked_cases() == ("bend_b_front",)
        assert "bend_a_front" in dlg.visible_cases() and OTHER_PKG not in dlg.case_text("bend_a_front")
        _combo_to(f, None)                                             # 모든 PKG
        assert dlg.visible_cases() == ("bend_a_front", "bend_a_rear", "bend_b_front")
        _combo_to(f, "pkg_b")                                          # 다시 거르면 해제한 pkg_a 케이스는 숨김
        assert dlg.visible_cases() == ("bend_b_front",)
        assert st.apply_pick(0, dlg.checked_cases(), dlg.checked_keys())
    finally:
        dlg.close()
    assert st.recipe_package() == "pkg_b"                               # 계획 PKG 자동 맞춤(sync_package)
    assert "pkg_b로 맞췄습니다(이전 pkg_a)" in st.message.text()
    # 형상이 바뀌면 새로 연 창의 상태 = ⚠ 재확정 필요(연결 케이스, stale 전달)
    thicker(app, "pkg_b")
    dlg = st.picker_dialog(0)
    try:
        assert dlg.pkg_filter.currentData() == "pkg_b"
        assert "시험 레시피 ⚠ 다시 확정 필요 bend_std--pkg_b" in dlg.case_text("bend_b_front")
    finally:
        dlg.close()
