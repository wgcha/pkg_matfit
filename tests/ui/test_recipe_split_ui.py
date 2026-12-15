"""시험 레시피(방법)·PKG 분리 화면(단계 18 E0·E1, 계약 stage18e-recipe-split-ui.md §1·§2·§7): 실제 키 입력(QTest, offscreen).

굽힘 탭(방법 화면): 방법 새로/복사/삭제(케이스 있으면 거절), 위치 조건 표 콤보 Down·스팬 Enter → method.json·연결 케이스 ⚠,
지그·마찰 입력(DC 활성 규칙) → 그 방법 열만 재확정 필요, 적용 PKG Space 체크·케이스 있는 PKG 빼기 거절·되돌림, 미리보기
통과·실패 행, 확정 → 행렬 확정·③ k/n, PKG 두께 저장 → 그 행만 재확정 필요, 행렬 화살표 + Enter·[선택 조합 확정], 하중 표
조건·PKG 콤보 키 입력·[하중 추가] → condition_id·시편 PKG·자동 연결. PKG 탭: E0 PKG 고르기·복사. 1280×720 가로 스크롤 없음.
값은 모두 예시 값이다."""
from __future__ import annotations

import threading
from dataclasses import replace

import yaml
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractItemView, QAbstractScrollArea, QApplication, QComboBox

from ap_pkg_matfit.application.bend_recipes import method_path
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.ui.pages.case_loads import C_COND, C_PKG, COMBO_COLUMNS, COMBO_HEADS
from ap_pkg_matfit.ui.pages.combo_tabs import A_ON, A_PKG, A_PREVIEW, A_STATE
from ap_pkg_matfit.ui.pages.method_panel import MethodTestPanel
from ap_pkg_matfit.ui.pages.recipe_steps import COMBO_TITLES, DONE, REDO
from ap_pkg_matfit.ui.pages.test_data_page import C_ROLE
from ap_pkg_matfit.ui.pages.test_panel import SETTLE_MS
from tests.fixtures.combo_project import BEND_METHOD, RECIPE_PATH, make_combo_project

BEND = "bending.3point@1"


# ---------------------------------------------------------------- 도우미(실제 키 입력)

def _press(btn) -> None:  # noqa: ANN001
    """버튼에 초점 → Space(누름)."""
    assert btn.isEnabled() and btn.isVisibleTo(btn.window()), btn.text()
    btn.setFocus()
    QTest.keyClick(btn, Qt.Key_Space)


def _keys(edit, text: str) -> None:  # noqa: ANN001
    """글칸: 초점 → 전체 선택 → 글자 입력."""
    edit.setFocus()
    QTest.keyClick(edit, Qt.Key_A, Qt.ControlModifier)
    QTest.keyClick(edit, Qt.Key_Backspace)
    if text:
        QTest.keyClicks(edit, text)


def _spin(spin, text: str) -> None:  # noqa: ANN001
    """숫자 칸: 초점 → Ctrl+A → 입력 → Return."""
    spin.setFocus()
    le = spin.lineEdit()
    QTest.keyClick(le, Qt.Key_A, Qt.ControlModifier)
    QTest.keyClicks(le, text)
    QTest.keyClick(le, Qt.Key_Return)


def _combo_to(cb, data) -> None:  # noqa: ANN001
    """닫힌 콤보: 초점 → 화살표 키로 그 항목까지."""
    cb.setFocus()
    want = cb.findData(data)
    assert want >= 0, (data, [cb.itemData(i) for i in range(cb.count())])
    for _ in range(cb.count() + 1):
        if cb.currentIndex() == want:
            return
        QTest.keyClick(cb, Qt.Key_Down if cb.currentIndex() < want else Qt.Key_Up)
    assert cb.currentIndex() == want, (data, cb.currentData())


def _window(make_window, app, tab: str = "bend"):  # noqa: ANN001
    win = make_window(app)
    win.resize(1280, 720)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.bend_tab_index if tab == "bend" else mp.pkg_tab_index)
    return win, mp, mp.bend


def _combo_app(tmp_path, **kw):  # noqa: ANN001
    return make_combo_project(tmp_path, rig=False, **kw).app()


def _confirm(app, method: str = "bend_std", pkgs=("pkg_a", "pkg_b")) -> None:  # noqa: ANN001
    res = app.recipe_links.confirm_combos("bend", method, list(pkgs))
    assert all(r.error is None for r in res), [r.error for r in res]


def _cell(bend, method: str, pkg: str) -> str:  # noqa: ANN001
    st = bend.matrix.cell(method, pkg)
    return st.state if st is not None else "—"


def _row(table, pkg: str) -> int:  # noqa: ANN001
    return [table.item(r, A_PKG).text() for r in range(table.rowCount())].index(pkg)


def _idle(bend, pump) -> None:  # noqa: ANN001
    assert pump(lambda: not bend.task_busy(), 120), bend.message.text()


def _to_row(view, row: int) -> None:  # noqa: ANN001 - 표: 초점 → 화살표로 그 행
    view.setFocus()
    if view.currentRow() < 0:
        QTest.keyClick(view, Qt.Key_Home)
    for _ in range(view.rowCount() + 2):
        cur = view.currentRow()
        if cur == row:
            return
        QTest.keyClick(view, Qt.Key_Down if cur < row else Qt.Key_Up)
    assert view.currentRow() == row


def _gate(svc, name: str):  # noqa: ANN001, ANN202 - 서비스 함수를 문이 열릴 때까지 배경 스레드에서 멈추게
    """svc.name을 감싸 배경 작업이 그 안에서 멈추게 한다. 반환 = (들어옴, 문)."""
    entered, gate = threading.Event(), threading.Event()
    orig = getattr(svc, name)

    def held(*a, **k):  # noqa: ANN002, ANN003, ANN202
        entered.set()
        assert gate.wait(60)
        return orig(*a, **k)
    setattr(svc, name, held)
    return entered, gate


def _locked(panel) -> list:  # noqa: ANN001 - 작업 중 꺼지는 하위 탭 내용
    return [panel.tabs.widget(i) for i in range(panel.tabs.count())]


# ---------------------------------------------------------------- 틀: 방법 화면, 단계 이름, 탭

def test_bend_tab_is_method_panel_with_combo_tabs(make_window, tmp_path):
    app = _combo_app(tmp_path)
    _win, _mp, bend = _window(make_window, app)
    assert isinstance(bend, MethodTestPanel)
    assert [s.text().split(":")[0][2:] for s in bend.steps.steps] == list(COMBO_TITLES)
    assert [bend.tabs.tabText(i) for i in range(bend.tabs.count())] == [
        "위치 조건", "지그·치수", "케이스별 하중", "적용 PKG", "조합 현황"]
    assert bend.recipe_combo.itemText(0) == "bend_std · 확정 0/2" and bend.state_badge.text() == "미확정"
    assert bend.deck_btn.isHidden()                                  # 굽힘 미리보기는 덱을 만들지 않는다
    heads = [bend.loads.table.horizontalHeaderItem(c).text() for c in range(len(COMBO_COLUMNS))]
    assert tuple(heads) == COMBO_HEADS and tuple(h.replace("\n", " ") for h in heads) == COMBO_COLUMNS


# ---------------------------------------------------------------- 방법 새로/복사/삭제

def test_method_new_copy_and_delete_refused_with_cases(make_window, tmp_path):
    app = _combo_app(tmp_path)
    _win, _mp, bend = _window(make_window, app)
    svc = app.recipe_links.service("bend")
    _keys(bend.new_id_edit, "bad--id")
    _press(bend.new_btn)
    assert "'--'" in bend.message.text() and svc.methods() == ("bend_std",)
    _keys(bend.new_id_edit, "bend_alt")
    _press(bend.new_btn)
    assert svc.methods() == ("bend_alt", "bend_std") and bend.method_id == "bend_alt"
    m = svc.method("bend_alt")
    assert (m.test_id, m.jig_profile_id, m.mesh_id) == (BEND, "jig.3pt.std@1", "aligned_hexa_v1")
    assert [c.key for c in m.conditions] == ["front"] and m.applies_to == ("pkg_a", "pkg_b")
    assert bend.recipe_combo.currentText() == "bend_alt · 확정 0/2"
    # 복사: 방법 콤보를 키로 bend_std → 새 ID로 복사(적용 PKG·조건 그대로)
    _combo_to(bend.recipe_combo, "bend_std")
    assert bend.method_id == "bend_std"
    _keys(bend.new_id_edit, "bend_copy")
    _press(bend.copy_btn)
    assert bend.method_id == "bend_copy"
    assert replace(svc.method("bend_copy"), method_id="bend_std") == svc.method("bend_std")
    # 삭제: 케이스가 쓰는 방법은 거절(사유 그대로), 안 쓰는 방법은 확인 뒤 삭제
    asked: list[str] = []
    bend.confirm_delete = lambda text: asked.append(text) or True
    _combo_to(bend.recipe_combo, "bend_std")
    _press(bend.delete_btn)
    assert "bend_a_front" in bend.message.text() and "bend_std" in svc.methods()
    _combo_to(bend.recipe_combo, "bend_copy")
    _press(bend.delete_btn)
    assert svc.methods() == ("bend_alt", "bend_std") and "bend_copy" in asked[-1]


# ---------------------------------------------------------------- 위치 조건: 콤보 Down·스팬 Enter → 바로 저장

def test_condition_keys_save_method_and_flag_linked_cases(make_window, tmp_path):
    app = _combo_app(tmp_path)
    _confirm(app)
    links = app.recipe_links
    assert links.case_status(app.project_service.load().case("bend_a_front")).startswith("✓")
    _win, _mp, bend = _window(make_window, app)
    bend.show_tab("conditions")
    t = bend.conditions.table
    r = bend.conditions.row_of("rear")
    line = t.cellWidget(r, 2)
    line.setFocus()
    QTest.keyClick(line, Qt.Key_Down)                               # 폭 방향 → 길이 방향(형상 오류 → 그 자리 안내)
    path = app.project_root / method_path("bend_std")
    assert '"along_length"' in path.read_text(encoding="utf-8")
    assert "모델을 만들 수 없습니다" in bend.conditions.message.text()
    QTest.keyClick(t.cellWidget(r, 2), Qt.Key_Up)                   # 되돌림
    _spin(t.cellWidget(r, 3), "0.5")                                # 스팬 이동 입력 + Enter
    m = links.service("bend").method("bend_std")
    assert m.conditions[1].span_offset_mm == 0.5 and m.conditions[1].bend_line == "along_width"
    case = app.project_service.load().case("bend_a_rear")
    assert case.span_offset_mm == 0.5                               # 조건 사본(B1)
    assert links.case_status(case, links.stale_cases("bend")).startswith("⚠ 재확정 필요 bend_std--pkg_a")
    assert _cell(bend, "bend_std", "pkg_a") == "재확정 필요" and bend.steps.states[2] == REDO
    assert not bend.notice.isHidden() and "bend_std--pkg_a" in bend.notice.text()
    assert bend.state_badge.text() == "재확정 필요"


# ---------------------------------------------------------------- 지그·마찰 → 그 방법 열만 재확정 필요

def test_friction_edit_needs_reconfirm_only_for_that_method(make_window, tmp_path):
    app = _combo_app(tmp_path)
    links = app.recipe_links
    links.save_method("bend", replace(BEND_METHOD, method_id="bend_alt",
                                      conditions=(BEND_METHOD.conditions[0],)))
    _confirm(app)
    _confirm(app, "bend_alt")
    _win, mp, bend = _window(make_window, app)
    assert bend.method_id == "bend_alt"                              # 첫 방법(ID 순)
    _combo_to(bend.recipe_combo, "bend_std")
    bend.show_tab("jig")
    box = bend.method_editor.friction
    _spin(box.fs_spin, "0.2")
    assert not box.dc_spin.isEnabled()                              # μd 비움(= μs) → DC 끔
    _spin(box.fd_spin, "0.15")
    assert box.dc_spin.isEnabled()
    _spin(box.dc_spin, "0.002")
    assert bend.state_badge.text() == "미저장" and bend.steps.states[0] == REDO and mp.unsaved
    assert _cell(bend, "bend_std", "pkg_a") == "확정"                # 저장 전: 확정본 그대로
    _combo_to(bend.recipe_combo, "bend_alt")                        # 방법 전환 = 폼 저장
    m = links.service("bend").method("bend_std")
    assert (m.friction_static, m.friction_dynamic, m.friction_decay) == (0.2, 0.15, 0.002)
    assert [_cell(bend, "bend_std", p) for p in ("pkg_a", "pkg_b")] == ["재확정 필요"] * 2
    assert [_cell(bend, "bend_alt", p) for p in ("pkg_a", "pkg_b")] == ["확정"] * 2
    assert bend.state_badge.text() == "확정됨 · 2/2" and not mp.unsaved


def test_condition_own_jig_values_show_warning(make_window, tmp_path):
    """v1에서 옮긴 조건 단위 지그·마찰 값이 있으면 지그·치수 탭에 경고 줄(이 칸보다 우선)."""
    app = _combo_app(tmp_path, cases=False)
    front, rear = BEND_METHOD.conditions
    app.recipe_links.save_method("bend", replace(BEND_METHOD, conditions=(front, replace(rear, friction_static=0.3))))
    _win, _mp, bend = _window(make_window, app)
    bend.show_tab("jig")
    w = bend.method_editor.warn_label
    assert w.isVisible() and "조건 rear" in w.text()
    app.recipe_links.save_method("bend", BEND_METHOD)
    bend.reload_project()
    assert not w.isVisible()


# ---------------------------------------------------------------- 적용 PKG: Space 체크, 케이스 있는 PKG 빼기 거절

def test_applies_space_toggles_and_refuses_pkg_with_cases(make_window, tmp_path):
    app = _combo_app(tmp_path)
    svc = app.recipe_links.service("bend")
    _win, _mp, bend = _window(make_window, app)
    bend.show_tab("applies")
    t = bend.applies.table
    assert t.editTriggers() == QAbstractItemView.NoEditTriggers
    t.setFocus()
    t.setCurrentCell(_row(t, "pkg_b"), A_PKG)
    QTest.keyClick(t, Qt.Key_Space)                                 # pkg_b 빼기(케이스 없음) → 바로 저장
    assert svc.applies_to("bend_std") == ("pkg_a",) and t.item(_row(t, "pkg_b"), A_ON).checkState() == Qt.Unchecked
    assert t.item(_row(t, "pkg_b"), A_STATE).text() == "—" and _cell(bend, "bend_std", "pkg_b") == "—"
    QTest.keyClick(t, Qt.Key_Space)                                 # 다시 켜기(프로젝트 PKG 순서)
    assert svc.applies_to("bend_std") == ("pkg_a", "pkg_b")
    t.setCurrentCell(_row(t, "pkg_a"), A_PKG)
    QTest.keyClick(t, Qt.Key_Space)                                 # 케이스가 있는 pkg_a → 거절·되돌림
    assert svc.applies_to("bend_std") == ("pkg_a", "pkg_b")
    assert t.item(_row(t, "pkg_a"), A_ON).checkState() == Qt.Checked
    assert "bend_a_front" in bend.applies.message.text()


# ---------------------------------------------------------------- 미리보기: 통과·실패 행

def test_preview_pass_and_fail_rows(make_window, tmp_path, pump):
    app = _combo_app(tmp_path)
    ps = app.project_service
    ps.update_package(PackageSpec("pkg_s", 6.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc"))))
    app.recipe_links.set_applies_to("bend", "bend_std", ["pkg_a", "pkg_b", "pkg_s"])
    _win, _mp, bend = _window(make_window, app)
    t = bend.applies.table
    from PySide6.QtGui import QColor

    from ap_pkg_matfit.ui import theme
    assert t.item(_row(t, "pkg_s"), A_PKG).foreground().color() == QColor(theme.FAIL_FG)   # 방법 검사 오류 = 빨간 글
    _press(bend.generate_btn)
    _idle(bend, pump)
    assert t.item(_row(t, "pkg_a"), A_PREVIEW).text() == "통과 2/2"
    assert t.item(_row(t, "pkg_b"), A_PREVIEW).text() == "통과 2/2"
    assert t.item(_row(t, "pkg_s"), A_PREVIEW).text().startswith("실패 · front: ")
    assert "통과 2/3" in bend.message.text() and bend.steps.states[1] == REDO
    assert "실패 1" in bend.steps.text()
    # 실패 PKG 행이 골라져 오른쪽은 그 조합: 조건별 ✕ 모델, 실패 목록
    assert bend.applies.current_package() == "pkg_s"
    assert [bend.model_combo.itemText(i) for i in range(bend.model_combo.count())] == ["✕ front", "✕ rear"]
    assert bend.issue_list.count() == 2 and "지지 스팬" in bend.check_table.item(0, 4).text()
    # 통과 행을 키로 고르면 그 조합의 3D·검사
    t.setFocus()
    t.setCurrentCell(_row(t, "pkg_b"), A_PKG)
    QTest.keyClick(t, Qt.Key_Up)
    assert bend.applies.current_package() == "pkg_a" and bend.model_combo.itemText(0) == "✓ front"
    assert bend.check_summary.text().startswith("검사 ") and "전부 통과" in bend.check_summary.text()
    assert bend.viewer.canvas.faces.shape[0] > 0
    # 방법을 고치면 미리보기 칸은 '변경됨'
    bend.show_tab("jig")
    _spin(bend.method_editor.spins[BEND]["support_radius_mm"], "1.5")
    assert t.item(_row(t, "pkg_a"), A_PREVIEW).text() == "변경됨"


# ---------------------------------------------------------------- 확정 → 행렬 확정·③ k/n, PKG 두께 저장 → 그 행만

def test_confirm_then_pkg_thickness_flags_only_that_row(make_window, tmp_path, pump):
    app = _combo_app(tmp_path)
    win, mp, bend = _window(make_window, app)
    _press(bend.confirm_btn)                                        # 미리보기 없이 눌러도 된다(백엔드 검사)
    _idle(bend, pump)
    assert "✓ bend_std--pkg_a" in bend.message.text() and "✓ bend_std--pkg_b" in bend.message.text()
    assert [_cell(bend, "bend_std", p) for p in ("pkg_a", "pkg_b")] == ["확정", "확정"]
    assert bend.steps.states[2] == DONE and "확정 2/2" in bend.steps.text()
    assert bend.state_badge.text() == "확정됨 · 2/2" and not bend.confirm_btn.isEnabled()
    case = app.project_service.load().case("bend_a_front")
    assert case.bend_recipe_id == "bend_std--pkg_a"                 # 확정 때 자동 연결
    # PKG 탭: pkg_b를 키로 골라 emc 두께를 고치고 [PKG 저장]
    mp.sub_tabs.setCurrentIndex(mp.pkg_tab_index)
    _combo_to(mp.pkg_combo, "pkg_b")
    ed = mp.package_editor
    assert ed.package_id == "pkg_b"
    r = [ed.table.item(i, 1).text() for i in range(ed.table.rowCount())].index("emc")
    ed.table.setFocus()
    ed.table.setCurrentCell(r, 2)
    QTest.keyClick(ed.table, "0")                                    # 첫 키로 편집기를 연다
    assert ed.table.state() == QAbstractItemView.EditingState
    QTest.keyClicks(ed.table.focusWidget(), ".6")
    QTest.keyClick(ed.table.focusWidget(), Qt.Key_Return)
    pump(lambda: mp.unsaved_package(), 2)
    assert mp.unsaved_package() and ed.table.item(r, 2).text() == "0.6"
    _press(mp.pkg_save_btn)
    assert app.project_service.load().package("pkg_b").layers[1].thickness_mm == 0.6
    assert "3점굽힘" in mp.pkg_message.text()
    assert [_cell(bend, "bend_std", p) for p in ("pkg_a", "pkg_b")] == ["확정", "재확정 필요"]
    t = bend.applies.table
    assert t.item(_row(t, "pkg_a"), A_STATE).text().startswith("확정 ")
    assert t.item(_row(t, "pkg_b"), A_STATE).text() == "재확정 필요"
    assert "확정 1/2 (pkg_b 재확정)" in bend.steps.text() and bend.state_badge.text() == "재확정 필요"
    assert "bend_std--pkg_b" in bend.notice.text() and bend.confirm_btn.isEnabled()
    mp.sub_tabs.setCurrentIndex(mp.bend_tab_index)
    _press(bend.confirm_btn)                                        # 확정 아닌 것(pkg_b)만 다시
    _idle(bend, pump)
    assert "bend_std--pkg_a" not in bend.message.text() and "✓ bend_std--pkg_b" in bend.message.text()
    assert [_cell(bend, "bend_std", p) for p in ("pkg_a", "pkg_b")] == ["확정", "확정"]
    assert win is not None


# ---------------------------------------------------------------- 조합 현황: 화살표 + Enter, [선택 조합 확정]

def test_matrix_arrow_enter_opens_cell_and_confirms_selection(make_window, tmp_path, pump):
    app = _combo_app(tmp_path)
    app.recipe_links.save_method("bend", replace(BEND_METHOD, method_id="bend_alt",
                                                 conditions=(BEND_METHOD.conditions[0],)))
    _win, _mp, bend = _window(make_window, app)
    _combo_to(bend.recipe_combo, "bend_std")
    bend.show_tab("matrix")
    mx = bend.matrix
    t = mx.table
    assert mx.methods == ["bend_alt", "bend_std"] and mx.packages == ["pkg_a", "pkg_b"]
    assert t.editTriggers() == QAbstractItemView.NoEditTriggers
    t.setFocus()
    t.setCurrentCell(0, 2)                                          # pkg_a × bend_std
    QTest.keyClick(t, Qt.Key_Left)                                  # → pkg_a × bend_alt
    QTest.keyClick(t, Qt.Key_Down)                                  # → pkg_b × bend_alt
    assert "bend_alt--pkg_b" in mx.reason.text()
    QTest.keyClick(t, Qt.Key_Return)                                # Enter = 그 방법 + 적용 PKG 탭의 그 행
    assert bend.method_id == "bend_alt" and bend.tab_keys()[bend.tabs.currentIndex()] == "applies"
    assert bend.applies.current_package() == "pkg_b"
    # 여러 칸 선택(Shift+화살표) → [선택 조합 확정]
    bend.show_tab("matrix")
    t.setFocus()
    t.setCurrentCell(0, 2)
    QTest.keyClick(t, Qt.Key_Down, Qt.ShiftModifier)                # bend_std × (pkg_a, pkg_b)
    assert sorted(mx.selected_cells()) == [("bend_std", "pkg_a"), ("bend_std", "pkg_b")]
    _press(mx.confirm_sel_btn)
    _idle(bend, pump)
    assert [_cell(bend, "bend_std", p) for p in ("pkg_a", "pkg_b")] == ["확정", "확정"]
    assert [_cell(bend, "bend_alt", p) for p in ("pkg_a", "pkg_b")] == ["미확정", "미확정"]
    _press(mx.confirm_all_btn)                                      # [모두 확정] = 남은 것
    _idle(bend, pump)
    assert {s.state for s in app.recipe_links.combo_table("bend")} == {"확정"}
    assert not mx.confirm_all_btn.isEnabled()


# ---------------------------------------------------------------- 케이스별 하중: 조건·PKG 콤보 키, [하중 추가]

def test_load_table_condition_pkg_keys_and_add_case_autolinks(make_window, tmp_path):
    app = _combo_app(tmp_path)
    _confirm(app)
    ps = app.project_service
    _win, _mp, bend = _window(make_window, app)
    bend.show_tab("loads")
    loads = bend.loads
    r = [c.case_id for c in loads.cases].index("bend_a_rear")
    cond = loads.table.cellWidget(r, C_COND)
    assert cond.currentData() == "bend_std:rear" and cond.currentText() == "rear · bend_std"   # 키가 먼저
    cond.setFocus()
    QTest.keyClick(cond, Qt.Key_Up)                                  # front · bend_std(Enter로 정함)
    QTest.keyClick(cond, Qt.Key_Return)
    c = ps.load().case("bend_a_rear")
    assert (c.condition_id, c.orientation, c.bend_recipe_id) == ("bend_std:front", "front", "bend_std--pkg_a")
    assert "연결했습니다" in bend.load_message.text()
    pkg = loads.table.cellWidget(r, C_PKG)
    pkg.setFocus()
    QTest.keyClick(pkg, Qt.Key_Down)                                 # pkg_b → 그 PKG 시편, 그 조합에 연결
    QTest.keyClick(pkg, Qt.Key_Return)
    c = ps.load().case("bend_a_rear")
    assert (c.specimen_id, c.bend_recipe_id) == ("spec_b", "bend_std--pkg_b")
    assert bend.matrix.cell("bend_std", "pkg_b").cases == ("bend_a_rear",)
    # [하중 추가]: 고른 행 없이 조건·PKG를 키로 → 조건 케이스, 확정된 조합이면 바로 연결
    loads.table.clearSelection()
    loads.table.setCurrentCell(-1, -1)
    _combo_to(loads.new_cond, "bend_std:rear")
    _combo_to(loads.new_pkg, "pkg_b")
    _keys(loads.new_id, "rear_b1")
    _press(loads.add_btn)
    c = ps.load().case("rear_b1")
    assert c is not None and (c.condition_id, c.specimen_id, c.orientation) == ("bend_std:rear", "spec_b", "rear")
    assert c.bend_recipe_id == "bend_std--pkg_b" and "연결했습니다" in bend.load_message.text()
    assert "rear_b1" in [x.case_id for x in loads.cases]
    assert bend.conditions.cases["rear"] == ("rear_b1",)            # 위치 조건 표 케이스 수도 갱신


def test_add_case_for_unconfirmed_combo_says_todo(make_window, tmp_path):
    app = _combo_app(tmp_path, cases=False)
    _win, _mp, bend = _window(make_window, app)
    bend.show_tab("loads")
    loads = bend.loads
    assert loads.new_cond.currentData() == "bend_std:front" and loads.new_pkg.currentData() == "pkg_a"
    _press(loads.add_btn)
    c = app.project_service.load().case("front_pkg_a")
    assert c is not None and c.condition_id == "bend_std:front" and c.bend_recipe_id is None
    assert "조합 bend_std--pkg_a 미확정 — [시험 레시피 확정]" in bend.load_message.text()


# ---------------------------------------------------------------- E0: PKG 고르기·복사

def test_pkg_select_and_copy(make_window, tmp_path):
    app = _combo_app(tmp_path)
    ps = app.project_service
    _win, mp, bend = _window(make_window, app, tab="pkg")
    ed = mp.package_editor
    assert [mp.pkg_combo.itemData(i) for i in range(mp.pkg_combo.count())] == ["pkg_a", "pkg_b"]
    assert ed.package_id == "pkg_a" and mp.pkg_copy_btn.text() == "PKG 복사"
    _combo_to(mp.pkg_combo, "pkg_b")
    assert ed.package_id == "pkg_b" and ed.package() == ps.load().package("pkg_b") and not mp.unsaved
    # 미저장 편집이 있으면 묻는다: 취소 = 그대로, 버림 = 전환
    ed.length_spin.setFocus()
    _spin(ed.length_spin, "15")
    assert mp.unsaved
    mp.confirm_switch = lambda _p: "cancel"
    mp.pkg_combo.setFocus()
    QTest.keyClick(mp.pkg_combo, Qt.Key_Up)                         # pkg_a로 → 취소 = 콤보도 pkg_b로 되돌림
    assert ed.package_id == "pkg_b" and mp.pkg_combo.currentData() == "pkg_b" and mp.unsaved
    mp.confirm_switch = lambda _p: "discard"
    _combo_to(mp.pkg_combo, "pkg_a")
    assert ed.package_id == "pkg_a" and not mp.unsaved and ps.load().package("pkg_b").length_mm == 14.0
    # 복사: 형식·길이·중복은 거절, 맞으면 저장하고 그 PKG를 연다 → 시험 탭 적용 PKG·조합 현황에 바로 보인다
    for bad, why in (("PKG C", "형식"), ("pkg_" + "x" * 20, "21자"), ("pkg_b", "이미 있는")):
        _keys(mp.pkg_new_id, bad)
        _press(mp.pkg_copy_btn)
        assert why in mp.pkg_message.text(), (bad, mp.pkg_message.text())
    _keys(mp.pkg_new_id, "pkg_c")
    _press(mp.pkg_copy_btn)
    new = ps.load().package("pkg_c")
    assert new is not None and replace(new, package_id="pkg_a") == ps.load().package("pkg_a")
    assert ed.package_id == "pkg_c" and mp.pkg_combo.currentData() == "pkg_c" and "pkg_c" in mp.pkg_message.text()
    assert bend.applies.packages == ["pkg_a", "pkg_b", "pkg_c"]
    assert bend.applies.table.item(2, A_ON).checkState() == Qt.Unchecked
    assert bend.matrix.packages == ["pkg_a", "pkg_b", "pkg_c"] and _cell(bend, "bend_std", "pkg_c") == "—"
    # 고른 PKG를 저장하면 그 PKG만 바뀐다(첫 적층 PKG가 아니라)
    _spin(ed.width_spin, "2.5")
    _press(mp.pkg_save_btn)
    assert ps.load().package("pkg_c").width_mm == 2.5 and ps.load().package("pkg_a").width_mm == 2.0


# ---------------------------------------------------------------- 1280×720: 가로 스크롤 없음

def test_bend_tabs_fit_1280x720_without_horizontal_scroll(make_window, tmp_path, pump):
    app = _combo_app(tmp_path)
    win, mp, bend = _window(make_window, app)
    assert win.minimumSizeHint().width() <= 1280 and win.minimumSizeHint().height() <= 720
    for key in bend.tab_keys():
        bend.show_tab(key)
        pump(lambda: False, 0.15)
        areas = [a for a in bend.tabs.currentWidget().findChildren(QAbstractScrollArea) if a.isVisible()]
        assert areas, key
        assert all(a.horizontalScrollBar().maximum() == 0 for a in areas), (
            key, [(type(a).__name__, a.horizontalScrollBar().maximum()) for a in areas])
    mp.sub_tabs.setCurrentIndex(mp.pkg_tab_index)
    pump(lambda: False, 0.15)
    row = mp.pkg_copy_btn
    assert row.mapTo(win, row.rect().topRight()).x() <= win.width()


# ---------------------------------------------------------------- 작업 중: project.json은 UI 스레드에서만, 편집 칸 꺼짐

def test_confirm_links_on_ui_thread_while_other_edit_saves(make_window, tmp_path, pump):
    """[시험 레시피 확정] 배경 작업은 스냅샷만 쓰고 케이스 연결(project.json)은 끝난 뒤 UI 스레드에서 한다. 작업 중에는 하위 탭
    (바로 저장하는 표)이 꺼지고, 그사이 다른 화면(3단계 역할 칸)에서 바로 저장한 편집과 확정 연결이 둘 다 남는다."""
    app = _combo_app(tmp_path)
    ps = app.project_service
    svc = app.recipe_links.service("bend")
    entered, gate = _gate(svc, "confirm_combo")
    on_ui: list[bool] = []
    save = ps.save

    def watched(m):  # noqa: ANN001, ANN202 - project.json 저장 스레드 기록
        on_ui.append(threading.current_thread() is threading.main_thread())
        return save(m)
    ps.save = watched
    win, _mp, bend = _window(make_window, app)
    bend.show_tab("loads")
    pages = _locked(bend)
    try:
        _press(bend.confirm_btn)
        assert pump(entered.is_set, 10) and bend.task_busy()
        assert not any(w.isEnabled() for w in pages)                # 하위 탭 내용(하중 표·적용 PKG·조건 표 …) 꺼짐
        assert not bend.loads.add_btn.isEnabled() and not bend.applies.table.isEnabled()
        assert not bend.copy_btn.isEnabled() and not bend.delete_btn.isEnabled()
        # 작업 중 3단계 역할 칸: 그 행 → 역할 칸 → F2 → Down → Enter = 바로 저장
        data = win.pages["data"]
        win.tabs.setCurrentWidget(data)
        t = data.case_table
        _to_row(t, [t.item(r, 0).text() for r in range(t.rowCount())].index("bend_a_rear"))
        for _ in range(C_ROLE + 1):
            if t.currentColumn() == C_ROLE:
                break
            QTest.keyClick(t, Qt.Key_Right if t.currentColumn() < C_ROLE else Qt.Key_Left)
        QTest.keyClick(t, Qt.Key_F2)
        editor = QApplication.focusWidget()
        assert isinstance(editor, QComboBox) and editor.currentData() == "fit"
        QTest.keyClick(editor, Qt.Key_Down)
        QTest.keyClick(editor, Qt.Key_Return)
        assert pump(lambda: ps.load().case("bend_a_rear").role == "validation", 5)
        assert bend.task_busy()                                     # 배경 작업은 아직 스냅샷 안에서 멈춰 있다
    finally:
        gate.set()
    _idle(bend, pump)
    m = ps.load()
    assert m.case("bend_a_rear").role == "validation"               # 작업 중 편집이 남고
    assert m.case("bend_a_front").bend_recipe_id == "bend_std--pkg_a"   # 확정 연결도 남는다
    assert m.case("bend_a_rear").bend_recipe_id == "bend_std--pkg_a"
    assert "연결 bend_a_front, bend_a_rear" in bend.message.text()
    assert on_ui and all(on_ui)                                      # project.json은 모두 UI 스레드에서 썼다
    assert all(w.isEnabled() for w in pages)                         # 끝나면 다시 켬
    assert _cell(bend, "bend_std", "pkg_a") == "확정"


def test_switching_method_during_task_keeps_copy_delete_off(make_window, tmp_path, pump):
    app = _combo_app(tmp_path)
    links = app.recipe_links
    links.save_method("bend", replace(BEND_METHOD, method_id="bend_alt"))
    svc = links.service("bend")
    _win, _mp, bend = _window(make_window, app)
    assert bend.svc is svc
    entered, gate = _gate(svc, "preview_combo")
    try:
        _press(bend.generate_btn)
        assert pump(entered.is_set, 10) and bend.task_busy()
        assert not bend.copy_btn.isEnabled() and not bend.delete_btn.isEnabled()
        _combo_to(bend.recipe_combo, "bend_alt")                     # 작업 중 방법 전환(키)
        assert bend.method_id == "bend_alt"
        assert not bend.copy_btn.isEnabled() and not bend.delete_btn.isEnabled() and not bend.new_btn.isEnabled()
    finally:
        gate.set()
    _idle(bend, pump)
    assert bend.copy_btn.isEnabled() and bend.delete_btn.isEnabled() and bend.new_btn.isEnabled()


# ---------------------------------------------------------------- 하중 표 칸 콤보: 화살표 두 번 = 두 칸, 저장 한 번

def test_load_cell_arrows_keep_focus_and_save_once(make_window, tmp_path, pump):
    app = _combo_app(tmp_path)
    ps, links = app.project_service, app.recipe_links
    links.save_method("bend", replace(BEND_METHOD, method_id="bend_x"))     # 조건 4개(front·rear × 두 방법)
    calls: list[tuple] = []
    assign = links.assign_case

    def counted(*a):  # noqa: ANN002, ANN202
        calls.append(a)
        return assign(*a)
    links.assign_case = counted
    _win, _mp, bend = _window(make_window, app)
    bend.show_tab("loads")
    pump(lambda: False, 0.2)                                        # 칸 위젯이 보이도록(초점을 받을 수 있게)
    loads = bend.loads
    r = [c.case_id for c in loads.cases].index("bend_a_front")
    cond = loads.table.cellWidget(r, C_COND)
    assert [cond.itemData(i) for i in range(cond.count())] == [
        "bend_std:front", "bend_std:rear", "bend_x:front", "bend_x:rear"]
    cond.setFocus()
    QTest.keyClick(cond, Qt.Key_Down)
    QTest.keyClick(cond, Qt.Key_Down)                               # 두 번째 키도 같은 칸에서 한 칸 더
    assert cond.currentData() == "bend_x:front" and cond.hasFocus()
    assert not calls and ps.load().case("bend_a_front").condition_id == "bend_std:front"   # 옮기는 동안은 저장 안 함
    QTest.keyClick(cond, Qt.Key_Return)                             # Enter = 정함 → 한 번 저장
    assert calls == [("bend_a_front", "bend_x:front", "pkg_a")]
    assert ps.load().case("bend_a_front").condition_id == "bend_x:front"
    w = loads.table.cellWidget(r, C_COND)
    assert w.hasFocus() and w.currentData() == "bend_x:front"     # 저장 뒤에도 그 칸에 초점
    assert "front · bend_x" in bend.load_message.text()
    QTest.keyClick(w, Qt.Key_Up)                                    # 이어서 키로 옮길 수 있다
    assert w.currentData() == "bend_std:rear" and len(calls) == 1
    assert pump(lambda: len(calls) == 2, 5)                         # 멈추면(SETTLE_MS) 한 번 저장
    assert ps.load().case("bend_a_front").condition_id == "bend_std:rear"
    pump(lambda: False, SETTLE_MS / 1000 + 0.3)
    assert len(calls) == 2 and loads.table.cellWidget(r, C_COND).hasFocus()


def test_add_case_copy_rolls_back_when_assign_fails(make_window, tmp_path):
    app = _combo_app(tmp_path)
    ps, links = app.project_service, app.recipe_links
    before = [c.case_id for c in ps.load().cases]
    recipe = (app.project_root / RECIPE_PATH).read_text(encoding="utf-8")

    def fail(*_a):  # noqa: ANN002, ANN202 - 조건·PKG 적용 실패(예시)
        raise MatfitError(ErrorCode.INVALID_INPUT, "예시: 조건을 쓸 수 없음")
    links.assign_case = fail
    _win, _mp, bend = _window(make_window, app)
    bend.show_tab("loads")
    loads = bend.loads
    _to_row(loads.table, [c.case_id for c in loads.cases].index("bend_a_front"))   # 고른 행 = 복사 원본
    _combo_to(loads.new_cond, "bend_std:rear")
    _combo_to(loads.new_pkg, "pkg_b")
    _keys(loads.new_id, "copy_fail")
    _press(loads.add_btn)
    assert ps.load().case("copy_fail") is None                      # 옛 조건·PKG 그대로인 복사본이 남지 않는다
    assert [c.case_id for c in ps.load().cases] == before
    after = (app.project_root / RECIPE_PATH).read_text(encoding="utf-8")
    assert "copy_fail" not in after and yaml.safe_load(after) == yaml.safe_load(recipe)   # 레시피 단계에서도 뺐다
    assert "copy_fail" not in [c.case_id for c in loads.cases]
    assert "하중을 추가하지 않았습니다" in bend.load_message.text() and "예시: 조건을 쓸 수 없음" in bend.load_message.text()


# ---------------------------------------------------------------- 1280×720: 단계 상태 글·조건 키가 보인다

def test_step_status_and_condition_keys_readable_at_1280(make_window, tmp_path, pump):
    app = make_combo_project(tmp_path, chit=True).app()
    _win, mp, bend = _window(make_window, app)
    pump(lambda: False, 0.3)
    s2, s3 = bend.steps.steps[1], bend.steps.steps[2]
    shown = [s.displayed().split("\n") for s in bend.steps.steps]
    assert [x[0][2:] for x in shown] == list(COMBO_TITLES)          # 1줄 = 제목, 2줄 = 상태 글
    assert shown[1][1] == "통과 0/2" and s2.text() == "○ ② 적용 PKG 검사: 통과 0/2"
    assert shown[2][1].startswith("확정 0/2") and s3.text().startswith("○ ③ 조합 확정: 확정 0/2 (")
    mp.test_tabs.enable("impact")                                   # CHIT 탭도 같은 단계 표시줄
    mp.sub_tabs.setCurrentIndex(mp.impact_tab_index)
    pump(lambda: False, 0.3)
    shown = [s.displayed().split("\n") for s in mp.chit.steps.steps]
    assert [x[0][2:] for x in shown] == list(COMBO_TITLES)
    assert shown[1][1] == "통과 0/2" and shown[2][1].startswith("확정 0/2")
    mp.sub_tabs.setCurrentIndex(mp.bend_tab_index)
    bend.show_tab("loads")
    pump(lambda: False, 0.3)
    loads = bend.loads
    r = [c.case_id for c in loads.cases].index("bend_a_front")
    cond = loads.table.cellWidget(r, C_COND)
    assert cond.currentText() == "front · bend_std" and cond.shown_text() == "front · bend_std"   # 키가 먼저, 다 보임
    assert "front · bend_std" in cond.toolTip()
    bend.show_tab("conditions")
    pump(lambda: False, 0.3)
    t = bend.conditions.table
    side, line = t.cellWidget(0, 1), t.cellWidget(0, 2)
    assert side.shown_text() == "전면(패키지)" and side.toolTip().startswith("전면(패키지 쪽 가압)")
    assert line.shown_text() == "폭(W) 방향" and line.currentText().startswith("폭(W) 방향 — ")
