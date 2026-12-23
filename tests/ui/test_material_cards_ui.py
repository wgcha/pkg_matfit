"""단계 18 L2 재료카드 화면(계약 stage18-material-cards.md §9.5): 1. 환경 › 재료카드 라이브러리, 가져오기 창,
2. 모델 › PKG 재료 표 '재료카드' 칸(값/원본 카드 적용·저장·해제·수정됨, 고르기 창은 할당만 + [라이브러리 열기]),
6번 하위 탭 [최적화 | 가상검증](단계 19 B: 옛 '설계안 비교 카드' 탭 삭제). 합성 카드만."""
from __future__ import annotations

import dataclasses
import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractItemView, QDialog, QPushButton

from ap_pkg_matfit.domain.geometry import Block, Layer, PackageSpec
from ap_pkg_matfit.ui.pages.material_cards_page import (OTHER_UNIT_TEXT, PICK_EMPTY_TEXT, RAW_PICK_NOTE,
                                                        CardImportDialog, CardInfo, CardPickDialog)
from ap_pkg_matfit.ui.pages.material_table import C_CARD, CARD_MODE_TIP, PARAMS, RHO_SCALE
from ap_pkg_matfit.ui.pages.model_editors import PackageEditor
from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO
from tests.fixtures.material_card_files import CURVE_E, ELASTIC_A, ERODING_C, REJECTED_MIDS, library_file


def _src(tmp_path, text: str = library_file(), name: str = "synthetic_cards.k"):
    p = tmp_path / "downloads" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _settle(pump) -> None:  # noqa: ANN001
    pump(lambda: False, 0.05)


def _type_cell(pump, table, row: int, col: int, text: str) -> None:  # noqa: ANN001
    """실제 키 입력: 칸을 고르고 첫 키로 편집기를 연 뒤 나머지를 치고 Return."""
    table.setFocus()
    table.setCurrentCell(row, col)
    QTest.keyClick(table, text[0])
    assert table.state() == QAbstractItemView.EditingState
    if len(text) > 1:
        QTest.keyClicks(table.focusWidget(), text[1:])
    QTest.keyClick(table.focusWidget(), Qt.Key_Return)
    _settle(pump)


def _type_line(pump, edit, text: str) -> None:  # noqa: ANN001
    edit.setFocus()
    edit.selectAll()
    QTest.keyClicks(edit, text)
    QTest.keyClick(edit, Qt.Key_Return)
    _settle(pump)


def _env_panel(make_window, app) -> tuple:  # noqa: ANN001
    win = make_window(app)
    env = win.pages["env"]
    win.tabs.setCurrentWidget(env)
    env.sub_tabs.setCurrentIndex(env.cards_tab_index)
    return win, env, env.material_cards


def _model(make_window, app) -> tuple:  # noqa: ANN001
    win = make_window(app)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.pkg_tab_index)
    return win, mp, mp.material_table


def _picker(card_id: str | None):  # noqa: ANN202
    """`ModelPage.run_pick` 대신: 고르기 창에서 카드를 골라 [적용](None이면 [직접 입력으로])."""
    def run(dlg: CardPickDialog) -> None:
        if card_id is None:
            QTest.mouseClick(dlg.clear_btn, Qt.LeftButton)
        else:
            assert dlg.select(card_id)
            QTest.mouseClick(dlg.apply_btn, Qt.LeftButton)
    return run


# ---------------------------------------------------------------- 1. 환경 › 재료카드 라이브러리

def test_env_sub_tab_exists_and_empty(make_window, project):
    _win, env, panel = _env_panel(make_window, project.app())
    assert env.sub_tabs.count() == 5 and env.sub_tabs.tabText(4) == "재료카드 라이브러리"
    assert env.sub_tabs.widget(4).isEnabled() and panel.available()
    assert panel.import_btn.isEnabled() and panel.table.rowCount() == 0 and "[.k 가져오기…]" in panel.table.placeholder
    assert not panel.reason_label.isVisible() and not panel.detail.isVisible()


def test_panel_disabled_without_library(make_window, project):
    """`app.material_cards`가 None이면 탭은 있되 비활성 + 이유 문구."""
    app = dataclasses.replace(project.app(), material_cards=None)
    _win, env, panel = _env_panel(make_window, app)
    assert env.sub_tabs.tabText(env.cards_tab_index) == "재료카드 라이브러리"
    assert not panel.available() and not panel.import_btn.isEnabled() and not panel.table.isEnabled()
    assert panel.reason_label.isVisible() and "쓸 수 없습니다" in panel.reason_label.text()
    assert "쓸 수 없습니다" in env.sub_tabs.tabToolTip(env.cards_tab_index)
    assert not panel.import_file("x.k")


def test_import_dialog_row_states_and_unit_system(project, tmp_path, pump):
    app = project.app()
    lib = app.material_cards
    src = _src(tmp_path)
    lib.commit(src, picks={101: "elastic_a"})                       # 이미 있음 행
    dlg = CardImportDialog(lib, str(src))
    assert dlg.title.text() == "재료카드 가져오기 — synthetic_cards.k" and dlg.path_edit.text() == str(src)
    assert dlg.unit_system() == "ton-mm-s-N-MPa"
    assert dlg.status(101) == "existing" and not dlg.checkable(101) and not dlg.is_checked(101)
    assert dlg.table.item(dlg.row_of(101), 5).text() == "이미 있음 = elastic_a" and dlg.name_text(101) == "건너뜀"
    assert dlg.status(102) == "value" and dlg.checkable(102) and dlg.is_checked(102)
    assert dlg.table.item(dlg.row_of(102), 5).text() == "값을 읽은 카드 · 이선형"
    assert dlg.table.item(dlg.row_of(104), 5).text() == "값을 읽은 카드 · 경화식"
    assert dlg.status(105) == "raw" and dlg.table.item(dlg.row_of(105), 5).text() == "원본 그대로 넣는 카드"
    assert dlg.table.item(dlg.row_of(105), 4).text() == "DEFINE_CURVE_TITLE 2001"          # 함께 묶는 것
    assert dlg.table.item(dlg.row_of(7001234), 3).text() == "Synthetic_JH1"                # $HMNAME 이름
    for mid in REJECTED_MIDS:
        assert dlg.status(mid) == "rejected" and not dlg.checkable(mid)
        assert dlg.table.item(dlg.row_of(mid), 5).text().startswith("가져올 수 없음: ")
        assert dlg.table.item(dlg.row_of(mid), 5).toolTip()                                # 판정 근거 전체
    assert dlg.table.item(dlg.row_of(109), 5).text() == "가져올 수 없음: 강체 재료"
    assert dlg.summary.text() == "7개 가져옴 · 1개 건너뜀 · 4개 불가"
    assert dlg.import_btn.text() == "가져오기 (7개)" and dlg.import_btn.isEnabled()
    # 이름 칸은 실제 키 입력으로 고친다, 체크를 풀면 건너뜀
    _type_cell(pump, dlg.table, dlg.row_of(102), 6, "Bilinear_X")
    assert dlg.name_text(102) == "Bilinear_X"
    dlg.set_checked(103, False)
    assert dlg.summary.text() == "6개 가져옴 · 2개 건너뜀 · 4개 불가" and dlg.import_btn.text() == "가져오기 (6개)"
    # 다른 단위계: 모든 행 비활성 + 문구, 가져오기 버튼 꺼짐
    dlg.unit_combo.setCurrentIndex(1)
    assert dlg.unit_hint.text() == OTHER_UNIT_TEXT
    assert all(s == "rejected" for _c, s in dlg.rows) and not any(dlg.checkable(c.source_mid) for c, _s in dlg.rows)
    assert not dlg.import_btn.isEnabled() and dlg.summary.text() == "0개 가져옴 · 0개 건너뜀 · 12개 불가"
    assert dlg.table.item(0, 5).text() == "가져올 수 없음: 단위계"
    dlg.unit_combo.setCurrentIndex(0)
    assert dlg.import_btn.isEnabled() and dlg.status(102) == "value"


def test_import_dialog_error_stays_inline(project, tmp_path, pump):
    """잘못된 이름(경로 구분자)은 창 안 문구로 보이고 창은 닫히지 않는다(아무것도 등록하지 않음)."""
    app = project.app()
    dlg = CardImportDialog(app.material_cards, str(_src(tmp_path, ELASTIC_A + CURVE_E)))
    _type_cell(pump, dlg.table, dlg.row_of(101), 6, "a/b")
    assert not dlg.do_import()
    assert "이름" in dlg.message.text() and dlg.result() != QDialog.Accepted
    assert app.material_cards.list() == ()
    missing = CardImportDialog(app.material_cards, str(tmp_path / "none.k"))
    assert missing.table.rowCount() == 0 and "파일 없음" in missing.message.text()
    assert not missing.import_btn.isEnabled()


def test_library_import_rename_notes_hide_filter(make_window, project, tmp_path, pump):
    app = project.app()
    lib = app.material_cards
    src = _src(tmp_path)
    _win, _env, panel = _env_panel(make_window, app)
    panel.pick_file = lambda: str(src)
    panel.run_dialog = lambda dlg: dlg.do_import()
    QTest.mouseClick(panel.import_btn, Qt.LeftButton)
    assert panel.table.rowCount() == 8 and "8개 가져옴" in panel.message.text()
    first = panel.current()
    assert first is not None and first.source_mid == 101 and panel.detail.isVisible()       # 첫 새 항목을 고른다
    assert panel.kind_chip.text() == "값을 읽은 카드 · 탄성" and panel.use_chip.text() == "최적화: 초기값·피팅 가능"
    assert panel.values_table.isVisibleTo(panel) and panel.values_table.rowCount() == 3
    assert {panel.values_table.item(r, 0).text() for r in range(3)} == {"rho", "nu", "static_e"}
    assert "*MAT_ELASTIC_TITLE" in panel.body.toPlainText() and panel.body.isReadOnly()
    # 원본 카드(곡선): 첫 곡선 미리보기 + 함께 보관한 곡선
    raw = next(e for e in panel.rows if e.source_mid == 105)
    assert panel.select(raw.card_id)
    assert panel.kind_chip.text() == "원본 그대로 넣는 카드" and panel.use_chip.text() == "최적화: 고정 재료(피팅 불가)"
    assert not panel.values_table.isVisibleTo(panel) and panel.curve_box.isVisibleTo(panel)
    assert "*DEFINE_CURVE 2001" in panel.mid_label.text() and "LCSS" in panel.reasons_label.text()
    assert panel.curve_fig.axes[0].lines[0].get_xydata().tolist() == [[0.0, 300.0], [0.1, 380.0], [1.0, 450.0]]
    # 이름 바꾸기(Enter) → 라이브러리, 잘못된 이름은 문구 + 되돌림
    _type_line(pump, panel.name_edit, "EMC_B_curve")
    assert lib.get(raw.card_id).name == "EMC_B_curve" and panel.current().name == "EMC_B_curve"
    assert panel.table.item(panel.rows.index(panel.current()), 0).text() == "EMC_B_curve"
    _type_line(pump, panel.name_edit, "../x")
    assert lib.get(raw.card_id).name == "EMC_B_curve" and panel.name_edit.text() == "EMC_B_curve"
    assert "이름" in panel.message.text()
    # 메모
    _type_line(pump, panel.notes_edit, "synthetic note")              # QTest 키 입력은 ASCII만
    assert lib.get(raw.card_id).notes == "synthetic note" and "메모 저장" in panel.message.text()
    # 검색(입력 즉시)·종류 거름
    panel.search_edit.setText("MAT_241")
    assert [e.name for e in panel.rows] == ["Synthetic_JH1"]
    panel.search_edit.setText("")
    panel.kind_combo.setCurrentIndex(panel.kind_combo.findData("raw"))
    assert {e.kind for e in panel.rows} == {"raw"} and len(panel.rows) == 4
    panel.kind_combo.setCurrentIndex(0)
    # 숨기기 → 목록에서 빠짐, '숨긴 카드 보기'로 보이고 [다시 보이기]
    assert panel.select(raw.card_id) and panel.hide_btn.text() == "숨기기"
    QTest.mouseClick(panel.hide_btn, Qt.LeftButton)
    assert lib.get(raw.card_id).hidden and raw.card_id not in [e.card_id for e in panel.rows]
    assert panel.current() is None and not panel.detail.isVisible()
    panel.hidden_check.setChecked(True)
    assert panel.select(raw.card_id) and panel.hide_btn.text() == "다시 보이기"
    assert panel.table.item(panel.rows.index(panel.current()), 0).text() == "EMC_B_curve (숨김)"
    QTest.mouseClick(panel.hide_btn, Qt.LeftButton)
    assert not lib.get(raw.card_id).hidden and panel.hide_btn.text() == "숨기기"


def test_library_shows_project_usage(make_window, project, tmp_path):
    """'이 프로젝트에서 쓰는 재료 키' 열: manifest.material_cards에서 같은 card_id, edited면 (수정됨)."""
    app = project.app()
    ps = app.project_service
    (val,) = app.material_cards.commit(_src(tmp_path, ERODING_C, "c.k"))
    (raw,) = app.material_cards.commit(_src(tmp_path, CURVE_E, "e.k"))
    ps.apply_material_card("emc", val.card_id)
    ps.apply_material_card("die", raw.card_id)
    ps.update_baseline({"emc.static_e": 16000.0})                      # 카드 값과 달라짐 → edited
    _win, _env, panel = _env_panel(make_window, app)
    used = {e.card_id: panel.table.item(r, 5).text() for r, e in enumerate(panel.rows)}
    assert used == {val.card_id: "emc (수정됨)", raw.card_id: "die"}


# ---------------------------------------------------------------- 2. 모델 › PKG 재료 표 '재료카드' 칸

def test_old_project_table_unchanged(make_window, project):
    """연결 없는 예전 프로젝트: 새 열은 '직접 입력'만, 물성 열 번호·값·저장 동작은 그대로."""
    app = project.app()
    _win, mp, mt = _model(make_window, app)
    hh = mt.table.horizontalHeader()
    # 단계 22 K1: 재료 키 다음에 "재료 분류"(논리 열은 맨 끝 — 물성 열 번호 불변)
    assert [mt.table.horizontalHeaderItem(hh.logicalIndex(v)).text() for v in range(4)] == [
        "재료 이름", "재료 종류", "재료카드", "모델"]
    assert mt.table.horizontalHeaderItem(2 + PARAMS.index("static_e")).text() == "E [MPa]"     # 물성 열 번호 불변
    assert [mt.card_text(m) for m in mt.materials()] == ["직접 입력", "직접 입력"]
    assert mt.link_changes() == {} and mt.raw_materials() == []
    assert mp.save_package(), mp.pkg_message.text()
    assert ps_json(project).get("material_cards") is None and app.project_service.load().material_cards == ()


def ps_json(project) -> dict:  # noqa: ANN001
    return json.loads((project.root / "project.json").read_text(encoding="utf-8"))


def test_value_card_apply_fills_values_sets_mode_then_save(make_window, project, tmp_path, pump):
    app = project.app()
    ps = app.project_service
    ps.update_baseline({"emc.dynamic_e": 33000.0})                     # 카드에 없는 키: 적용하면 비움(교체 규칙)
    (card,) = app.material_cards.commit(_src(tmp_path, ERODING_C, "c.k"))
    vals = dict(card.values)
    _win, mp, mt = _model(make_window, app)
    ed = mp.package_editor
    mp.run_pick = _picker(card.card_id)
    QTest.mouseClick(mt.card_button("emc"), Qt.LeftButton)              # 칸 누르기 → 고르기 창 → [적용]
    _settle(pump)
    assert mt.card_text("emc") == "eroding_c · 값"
    assert float(mt.cell_text("emc", "static_e")) == vals["static_e"]
    assert float(mt.cell_text("emc", "rho")) == pytest.approx(vals["rho"] * RHO_SCALE)
    assert mt.cell_text("emc", "dynamic_e") == ""                       # 카드에 없는 칸은 비움
    emc_layer = next(i for i, la in enumerate(ed.layers()) if la.material == "emc")
    assert ed.layers()[emc_layer].material_model == "plastic_erosion"   # 층 표 재료 모델 = 카드 mode
    assert ed.table.cellWidget(emc_layer, 4).toolTip() == CARD_MODE_TIP
    # 표만 바뀐다(PKG 미저장)
    assert ps.load().material_cards == () and mp.unsaved and mt.dirty
    assert mp._pkg_step()[:2] == (REDO, "미저장")                         # noqa: SLF001 - 시험 탭 단계 표시줄의 PKG 상태
    # 사용자 지정 범위는 남는다(계약 §3): 카드 값이 그 범위 밖이면 저장하지 않고 이유 문구(연결도 저장 안 함)
    assert not mp.save_package()
    assert "탐색 범위" in mp.pkg_message.text() and ps.load().material_cards == ()
    for key in [k for k in mt.key_bounds() if k.startswith("emc.") and mt.key_bounds()[k][1].source == "manual"]:
        mt.set_bound(key, "", "")                                       # 두 칸을 비우면 자동(초기값 = 카드 값)
        pump(lambda key=key: mt.key_bounds()[key][1].source == "auto")
    assert mp.save_package(), mp.pkg_message.text()
    m = ps.load()
    lk = m.card_link("emc")
    assert (lk.card_id, lk.kind, lk.mode, lk.edited) == (card.card_id, "value", "plastic_erosion", False)
    assert {k: v for k, v in m.baseline.values if k.startswith("emc.")} == {f"emc.{k}": v for k, v in vals.items()}
    assert next(la for la in m.packages[0].layers if la.material == "emc").material_model == "plastic_erosion"
    assert not mp.unsaved and mp._pkg_step()[0] == DONE                 # noqa: SLF001
    assert mt.card_text("emc") == "eroding_c · 값"                       # 다시 읽어도 연결이 보인다


def test_edited_mark_follows_value_and_saves_flag(make_window, project, tmp_path, pump):
    """값 카드 행을 고치면 바로 '수정됨'(주황), 같게 되돌리면 사라진다. 저장하면 manifest edited."""
    app = project.app()
    ps = app.project_service
    ps.set_search_bounds([])
    (card,) = app.material_cards.commit(_src(tmp_path, ELASTIC_A, "a.k"))
    ps.apply_material_card("die", card.card_id)
    _win, mp, mt = _model(make_window, app)
    _btn, _chip, mark = mt._card_widgets["die"]  # noqa: SLF001
    assert mt.card_text("die") == "elastic_a · 값" and not mark.isVisibleTo(mt)
    r = mt.materials().index("die")
    col = 2 + PARAMS.index("static_e")
    _type_cell(pump, mt.table, r, col, "190000")
    assert mt.card_text("die") == "elastic_a · 값 · 수정됨" and mark.isVisibleTo(mt)
    _type_cell(pump, mt.table, r, col, "210000")
    assert mt.card_text("die") == "elastic_a · 값" and not mark.isVisibleTo(mt)
    _type_cell(pump, mt.table, r, col, "200000")
    assert mp.save_package(), mp.pkg_message.text()
    m = ps.load()
    assert m.card_link("die").edited and m.baseline.get("die.static_e") == 200000.0
    assert mt.card_text("die") == "elastic_a · 값 · 수정됨"


def test_saved_value_card_keeps_exact_values_on_save(make_window, project, tmp_path):
    """연결된 값 카드 행은 표시 자릿수로 반올림해 저장하지 않는다(저장해도 edited가 켜지지 않음)."""
    app = project.app()
    ps = app.project_service
    ps.set_search_bounds([])                                             # 자동 범위(카드 E가 예전 범위 밖)
    text = ELASTIC_A.replace("  210000.0", "  210123.4")                 # 카드 값 7자리, 표시는 6자리("210123")
    (card,) = app.material_cards.commit(_src(tmp_path, text, "p.k"))
    ps.apply_material_card("die", card.card_id)
    _win, mp, mt = _model(make_window, app)
    assert mt.cell_text("die", "static_e") == "210123" and mt.card_text("die") == "elastic_a · 값"
    assert mp.save_package(), mp.pkg_message.text()
    m = ps.load()
    assert m.baseline.get("die.static_e") == 210123.4 and not m.card_link("die").edited


def test_raw_card_locks_row_bounds_and_save(make_window, project, tmp_path, pump):
    app = project.app()
    ps = app.project_service
    saved_bounds = {k: b for k, b in ps.load().manual_bounds().items() if k.startswith("emc.")}
    assert saved_bounds
    (card,) = app.material_cards.commit(_src(tmp_path, CURVE_E, "e.k"))
    _win, mp, mt = _model(make_window, app)
    ed = mp.package_editor
    mp.run_pick = _picker(card.card_id)
    mp.pick_card("emc")
    _settle(pump)
    assert mt.card_text("emc") == "curve_e · 원본"
    assert mt.raw_text("emc") == "카드 원본 사용 · MAT_024 (값 칸 잠금)"
    r = mt.materials().index("emc")
    assert mt.table.item(r, 1).text() == "원본 그대로 넣는 카드" and mt.table.columnSpan(r, 2) == len(PARAMS)
    assert not any(mt.table.item(r, 2 + k).flags() & Qt.ItemIsEditable for k in range(len(PARAMS)))
    vals, clear, errs = mt.values()
    assert not errs and not any(k.startswith("emc.") for k in (*vals, *clear))     # values()에서 빠짐
    assert not any(k.startswith("emc.") for k in mt.key_bounds())
    assert any(t.startswith("emc.* | — 원본 그대로 넣는 카드 고정: 탐색 대상 아님") for t in mt.bound_row_texts())
    emc_layer = next(i for i, la in enumerate(ed.layers()) if la.material == "emc")
    assert ed.layers()[emc_layer].material_model == "auto"            # 층 표 모델은 그대로 + 툴팁
    assert ed.table.cellWidget(emc_layer, 4).toolTip() == CARD_MODE_TIP
    assert ps.load().material_cards == () and mp.unsaved
    assert mp.save_package(), mp.pkg_message.text()
    m = ps.load()
    assert (m.card_link("emc").kind, m.card_link("emc").mode) == ("raw", "card")
    assert not any(k.startswith("emc.") for k in m.baseline.as_dict())
    assert {k: b for k, b in m.manual_bounds().items() if k.startswith("emc.")} == saved_bounds   # 범위 설정은 남김
    assert mt.raw_text("emc").startswith("카드 원본 사용")                  # 다시 읽어도 잠금
    opts = {o.key: o for o in ps.fit_key_options("static")}
    assert "원본 카드 고정(curve_e)" in opts["emc.static_e"].reason


def test_unlink_raw_and_value_cards(make_window, project, tmp_path, pump):
    """[직접 입력으로]: 원본 카드는 값 칸이 열리고(기본값), 값 카드는 값이 남는다. 저장하면 연결이 빠진다."""
    app = project.app()
    ps = app.project_service
    ps.set_search_bounds([])
    (raw,) = app.material_cards.commit(_src(tmp_path, CURVE_E, "e.k"))
    (val,) = app.material_cards.commit(_src(tmp_path, ELASTIC_A, "a.k"))
    ps.apply_material_card("emc", raw.card_id)
    ps.apply_material_card("die", val.card_id)
    _win, mp, mt = _model(make_window, app)
    mp.run_pick = _picker(None)
    for mat in ("emc", "die"):
        mp.pick_card(mat)
    _settle(pump)
    assert mt.card_text("emc") == "직접 입력" and mt.card_text("die") == "직접 입력"
    assert mt.is_default("emc", "static_e")                                # 원본 카드였던 행: 빈 값 → 기본값
    assert float(mt.cell_text("die", "static_e")) == dict(val.values)["static_e"]   # 값 카드였던 행: 값 유지
    assert set(mt.link_changes()) == {"emc", "die"} and ps.load().card_link("emc") is not None
    assert mp.save_package(), mp.pkg_message.text()
    m = ps.load()
    assert m.material_cards == () and m.baseline.get("die.static_e") == dict(val.values)["static_e"]
    assert "material_cards" not in ps_json(project)


def test_pending_card_replaced_then_cleared_reverts(make_window, project, tmp_path, pump):
    """저장 전 적용한 카드를 [직접 입력으로] 풀면 저장본 값으로 돌아가고 저장할 연결 변경이 없다."""
    app = project.app()
    (card,) = app.material_cards.commit(_src(tmp_path, ELASTIC_A, "a.k"))
    _win, mp, mt = _model(make_window, app)
    before = mt.cell_text("die", "static_e")
    mp.apply_card("die", CardInfo.from_entry(card))
    assert mt.cell_text("die", "static_e") == "210000"
    mp.apply_card("die", None)
    assert mt.cell_text("die", "static_e") == before and mt.link_changes() == {}


def test_save_stops_when_card_apply_fails(make_window, project, tmp_path):
    """[PKG 저장] 때 적용이 실패하면(카드 없음 등) 저장을 멈추고 이유 문구(연결·기준값 그대로)."""
    import shutil
    from pathlib import Path

    app = project.app()
    ps = app.project_service
    ps.set_search_bounds([])
    (card,) = app.material_cards.commit(_src(tmp_path, ELASTIC_A, "a.k"))
    _win, mp, mt = _model(make_window, app)
    mp.apply_card("die", CardInfo.from_entry(card))
    before = ps.load().baseline
    shutil.rmtree(Path(app.material_cards._files.root) / "materials" / card.card_id)  # noqa: SLF001
    assert not mp.save_package()
    msg = mp.pkg_message.text()
    assert msg.startswith("die: 재료카드 elastic_a — 라이브러리에 없습니다")           # 카드 이름 + 짧은 이유
    assert "NOT_FOUND" not in msg and card.card_id not in msg                     # 오류 코드·ID 없이
    assert ps.load().material_cards == () and ps.load().baseline == before and mp.unsaved
    assert mt.card_text("die") == "elastic_a · 값"                       # 표의 적용은 남는다(다시 고르면 됨)


def test_save_prevalidates_all_cards_then_unlink(make_window, project, tmp_path):
    """두 재료에 적용 → 뒤 재료(emc) 카드 폴더가 사라짐 → [PKG 저장]: 쓰기 전에 모든 카드를 검사해 앞 재료(die)의 연결·
    기준값도 쓰지 않는다(die.nu 편집도 표에 남음). 둘 다 [직접 입력으로] 돌리고 저장하면 연결이 하나도 없다."""
    import shutil
    from pathlib import Path

    app = project.app()
    ps = app.project_service
    ps.set_search_bounds([])
    (a,) = app.material_cards.commit(_src(tmp_path, ELASTIC_A, "a.k"))
    (c,) = app.material_cards.commit(_src(tmp_path, ERODING_C, "c.k"))
    _win, mp, mt = _model(make_window, app)
    before = ps.load()
    mp.apply_card("die", CardInfo.from_entry(a))                         # 정렬상 먼저 쓰는 재료
    mp.apply_card("emc", CardInfo.from_entry(c))
    mt.set_value("die", "nu", "0.2468")                                  # 적용 뒤 사용자 편집
    shutil.rmtree(Path(app.material_cards._files.root) / "materials" / c.card_id)  # noqa: SLF001
    assert not mp.save_package()
    msg = mp.pkg_message.text()
    assert msg.startswith("emc: 재료카드 eroding_c — 라이브러리에 없습니다") and "NOT_FOUND" not in msg
    m = ps.load()
    assert m.material_cards == () and m.baseline == before.baseline       # die 연결·기준값도 쓰지 않음
    assert mt.cell_text("die", "nu") == "0.2468" and mt.card_text("die") == "elastic_a · 값 · 수정됨"
    mp.apply_card("die", None)
    mp.apply_card("emc", None)
    assert mt.card_text("die") == "직접 입력" and mt.card_text("emc") == "직접 입력" and mt.link_changes() == {}
    assert mp.save_package(), mp.pkg_message.text()
    assert ps.load().material_cards == () and "material_cards" not in ps_json(project)
    assert mt.card_text("die") == "직접 입력" and mt.card_text("emc") == "직접 입력"


def test_link_write_failure_midway_resyncs_saved_cards(make_window, project, tmp_path, monkeypatch):
    """검사를 지나고도 쓰는 도중 실패하면(앞 재료 die 연결은 이미 씀) 표의 저장 상태를 프로젝트에서 다시 읽는다:
    그 뒤 die를 [직접 입력으로] 돌려 저장하면 manifest에서 die 연결이 빠진다(표와 같음)."""
    from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

    app = project.app()
    ps = app.project_service
    ps.set_search_bounds([])
    (a,) = app.material_cards.commit(_src(tmp_path, ELASTIC_A, "a.k"))
    (c,) = app.material_cards.commit(_src(tmp_path, ERODING_C, "c.k"))
    _win, mp, mt = _model(make_window, app)
    mp.apply_card("die", CardInfo.from_entry(a))
    mp.apply_card("emc", CardInfo.from_entry(c))
    mt.set_value("die", "nu", "0.2468")
    real = ps.apply_material_card

    def flaky(material: str, card_id: str):  # noqa: ANN202
        if material == "emc":
            raise MatfitError(ErrorCode.INVALID_STATE, "디스크 쓰기 실패(시험)")
        return real(material, card_id)

    monkeypatch.setattr(ps, "apply_material_card", flaky)
    assert not mp.save_package()
    msg = mp.pkg_message.text()
    assert msg.startswith("emc: 재료카드 eroding_c — 적용하지 못했습니다(디스크 쓰기 실패(시험))")
    assert "INVALID_STATE" not in msg
    assert [lk.material for lk in ps.load().material_cards] == ["die"]   # 앞 연결은 이미 씀
    assert mt.cell_text("die", "nu") == "0.2468" and mp.unsaved          # 편집은 남는다
    assert set(mt.link_changes()) == {"die", "emc"}                        # 다시 저장하면 같은 변경(적용은 멱등)
    mp.apply_card("die", None)
    mp.apply_card("emc", None)
    assert mt.link_changes() == {"die": None}                              # 이미 쓴 die 연결을 푸는 변경
    monkeypatch.undo()
    assert mp.save_package(), mp.pkg_message.text()
    assert ps.load().material_cards == () and mt.card_text("die") == "직접 입력"
    assert mt.card_text("emc") == "직접 입력" and "material_cards" not in ps_json(project)


def test_released_pending_card_restores_layer_modes(make_window, project, tmp_path):
    """저장 전 적용한 값 카드를 [직접 입력으로] 풀면 층 표 재료 모델이 첫 [적용] 전 모드로 돌아간다(다른 카드로 바꿔
    끼워도 되돌릴 곳은 첫 모드). 저장한 뒤 연결을 풀면 층 모드는 그대로(카드 mode)."""
    app = project.app()
    ps = app.project_service
    ps.set_search_bounds([])
    (a,) = app.material_cards.commit(_src(tmp_path, ELASTIC_A, "a.k"))
    (c,) = app.material_cards.commit(_src(tmp_path, ERODING_C, "c.k"))
    (raw,) = app.material_cards.commit(_src(tmp_path, CURVE_E, "e.k"))
    _win, mp, mt = _model(make_window, app)
    ed = mp.package_editor
    m0 = ed.material_modes("emc")
    assert m0 and set(m0) != {"plastic_erosion"} and set(m0) != {"elastic"}
    mp.apply_card("emc", CardInfo.from_entry(c))
    assert set(ed.material_modes("emc")) == {"plastic_erosion"}
    mp.apply_card("emc", CardInfo.from_entry(a))                          # 바꿔 끼움
    mp.apply_card("emc", CardInfo.from_entry(raw))                        # 원본 카드는 층 모드를 안 바꿈
    assert set(ed.material_modes("emc")) == {"elastic"}
    mp.apply_card("emc", None)
    assert ed.material_modes("emc") == m0 and mt.link_changes() == {}
    assert mt.card_text("emc") == "직접 입력"
    # 저장한 연결을 풀면 층 모드는 그대로
    mp.apply_card("emc", CardInfo.from_entry(c))
    assert mp.save_package(), mp.pkg_message.text()
    mp.apply_card("emc", None)
    assert set(ed.material_modes("emc")) == {"plastic_erosion"} and mt.link_changes() == {"emc": None}


def test_pkg_switch_discards_pending_card_modes(make_window, project, tmp_path):
    """E0 PKG 고르기 × 재료카드: 저장 전 카드를 [적용]한 PKG를 버리고 다른 PKG로 바꾸면, 그 PKG에서 카드를 적용했다 풀 때
    앞 PKG 층 모드가 아니라 이 PKG 층 모드로 돌아간다."""
    app = project.app()
    ps = app.project_service
    ps.set_search_bounds([])
    pkg_a = ps.load().packages[0]
    ps.update_package(dataclasses.replace(pkg_a, package_id="pkg_b", layers=tuple(
        dataclasses.replace(la, material_model="elastic") if la.material == "emc" else la for la in pkg_a.layers)))
    (c,) = app.material_cards.commit(_src(tmp_path, ERODING_C, "c.k"))
    _win, mp, mt = _model(make_window, app)
    ed = mp.package_editor
    assert ed.package_id == pkg_a.package_id and set(ed.material_modes("emc")) != {"elastic"}
    mp.apply_card("emc", CardInfo.from_entry(c))                          # pkg_a: 저장 전 적용
    assert mp.unsaved_package()
    mp.confirm_switch = lambda _p: "discard"
    mp.pkg_combo.setFocus()
    QTest.keyClick(mp.pkg_combo, Qt.Key_Down)                             # pkg_b로(편집 버림)
    assert ed.package_id == "pkg_b" and not mp.unsaved_package() and mt.link_changes() == {}
    m_b = ed.material_modes("emc")
    assert set(m_b) == {"elastic"} and mt.card_text("emc") == "직접 입력"
    mp.apply_card("emc", CardInfo.from_entry(c))
    assert set(ed.material_modes("emc")) == {"plastic_erosion"}
    mp.apply_card("emc", None)                                            # 풀면 pkg_b의 층 모드로
    assert ed.material_modes("emc") == m_b and mt.link_changes() == {}
    assert ps.load().package(pkg_a.package_id) == pkg_a                   # 버린 편집은 저장되지 않았다


def test_restore_material_modes_per_layer(qapp):
    """층마다 다른 모드(블록 모드 포함)는 층별로 되돌린다. 층 수가 바뀌면 첫 모드로 전부."""
    ed = PackageEditor()
    ed.load(PackageSpec("pkg_a", 14.0, 4.0, (
        Layer("sub", 0.2, "die"), Layer("emc1", 0.2, "emc", material_model="plastic"),
        Layer("top_emc", 0.2, "emc", material_model="elastic", block=1)),
        blocks=(Block("base", 14.0, 4.0), Block("top", 6.0, 2.0, 0, 0.5, 0.5))))
    before = ed.material_modes("emc")
    assert before == ("plastic", "elastic")
    assert ed.set_material_mode("emc", "plastic_erosion")
    assert ed.restore_material_modes("emc", before)
    assert [la.material_model for la in ed.layers()] == ["auto", "plastic", "elastic"]
    assert not ed.restore_material_modes("emc", before)                   # 이미 같음
    assert ed.restore_material_modes("emc", ("auto",))                     # 층 수 다름 → 첫 모드로 전부
    assert ed.material_modes("emc") == ("auto", "auto")


def test_library_rename_updates_pkg_table_names(make_window, project, tmp_path, pump):
    """1. 환경에서 카드 이름을 바꾸면 PKG 표의 카드 이름이 바로 바뀐다(저장된 연결·저장 전 적용 둘 다). 저장 전 값·
    적용·미저장 상태는 그대로, 다시 읽어도 라이브러리 이름."""
    app = project.app()
    ps = app.project_service
    ps.set_search_bounds([])
    (a,) = app.material_cards.commit(_src(tmp_path, ELASTIC_A, "a.k"))
    (c,) = app.material_cards.commit(_src(tmp_path, ERODING_C, "c.k"))
    ps.apply_material_card("die", a.card_id)                              # 저장된 연결
    win, mp, mt = _model(make_window, app)
    mp.apply_card("emc", CardInfo.from_entry(c))                          # 저장 전 적용
    mt.set_value("die", "nu", "0.2468")
    env = win.pages["env"]
    panel = env.material_cards
    win.tabs.setCurrentWidget(env)
    env.sub_tabs.setCurrentIndex(env.cards_tab_index)
    assert panel.select(a.card_id)
    _type_line(pump, panel.name_edit, "die_card_v2")
    assert panel.select(c.card_id)
    _type_line(pump, panel.name_edit, "emc_card_v2")
    assert mt.card_text("die") == "die_card_v2 · 값 · 수정됨" and mt.card_text("emc") == "emc_card_v2 · 값"
    assert mt.card_button("die").text() == "die_card_v2 ▸" and mt.card_button("emc").text() == "emc_card_v2 ▸"
    assert mt.cell_text("die", "nu") == "0.2468" and float(mt.cell_text("emc", "static_e")) == 15000.0
    assert mt.dirty and mp.unsaved and set(mt.link_changes()) == {"emc"}
    assert ps.load().card_link("emc") is None                             # 저장하지 않았다
    mp.refresh_materials()                                                 # 다시 읽어도(층 변경 등) 라이브러리 이름
    assert mt.card_text("die").startswith("die_card_v2 · 값") and mt.card_text("emc") == "emc_card_v2 · 값"


def test_pick_dialog_lists_visible_cards_and_search_no_import(project, tmp_path):
    """고르기 창은 할당만: 가져오기 버튼·경로가 없고(관리는 1. 환경 한 곳, B안) 빈 목록은 [라이브러리 열기]를 가리킨다."""
    app = project.app()
    lib = app.material_cards
    empty = CardPickDialog(lib, "emc")
    assert empty.rows == [] and empty.table.placeholder == PICK_EMPTY_TEXT and "[라이브러리 열기]" in PICK_EMPTY_TEXT
    (a,) = lib.commit(_src(tmp_path, ELASTIC_A, "a.k"))
    (b,) = lib.commit(_src(tmp_path, CURVE_E, "e.k"))
    (c,) = lib.commit(_src(tmp_path, ERODING_C, "c.k"))
    lib.hide(a.card_id)
    dlg = CardPickDialog(lib, "emc")
    texts = [btn.text() for btn in dlg.findChildren(QPushButton)]
    assert sorted(texts) == sorted(["라이브러리 열기", "직접 입력으로", "취소", "적용"])
    assert not hasattr(dlg, "import_btn") and not hasattr(dlg, "import_file")
    assert dlg.library_btn.isEnabled()
    assert {e.card_id for e in dlg.rows} == {b.card_id, c.card_id}         # 숨긴 카드 제외
    assert not dlg.apply_btn.isEnabled() and not dlg.clear_btn.isEnabled()
    assert dlg.select(b.card_id) and dlg.apply_btn.isEnabled()
    assert RAW_PICK_NOTE in dlg.desc.text() and "emc" in dlg.desc.text()
    dlg.search_edit.setText("zzz")
    assert dlg.rows == []
    dlg.search_edit.setText("eroding")
    assert [e.card_id for e in dlg.rows] == [c.card_id]
    assert dlg.select(c.card_id)
    assert dlg.choose_apply() and dlg.action == "apply" and dlg.choice.source_mid == 103
    linked = CardPickDialog(lib, "emc", b.card_id)
    assert linked.selected().card_id == b.card_id and linked.clear_btn.isEnabled()
    linked.choose_clear()
    assert linked.action == "clear" and linked.choice is None


def test_pick_dialog_library_button_opens_env_library_keeps_edits(make_window, project, tmp_path, pump):
    """[라이브러리 열기]: 아무것도 적용하지 않고 닫힌 뒤 창이 1. 환경 › 재료카드 라이브러리로 간다.
    PKG 표의 저장 전 편집(카드 적용·값)은 그대로다(위젯을 다시 만들지 않음) → 돌아와 저장하면 들어간다."""
    app = project.app()
    ps = app.project_service
    ps.set_search_bounds([])
    (a,) = app.material_cards.commit(_src(tmp_path, ELASTIC_A, "a.k"))
    (c,) = app.material_cards.commit(_src(tmp_path, ERODING_C, "c.k"))
    win, mp, mt = _model(make_window, app)
    env = win.pages["env"]
    assert env.sub_tabs.currentIndex() != env.cards_tab_index
    mp.apply_card("die", CardInfo.from_entry(a))                            # 저장 전 카드 적용
    col = 2 + PARAMS.index("static_e")
    _type_cell(pump, mt.table, mt.materials().index("emc"), col, "12345")   # 저장 전 값 편집
    table, btn, editor = mt.table, mt.card_button("emc"), mp.package_editor
    seen: list[CardPickDialog] = []
    requested: list[bool] = []
    mp.card_library_requested.connect(lambda: requested.append(True))

    def run(dlg: CardPickDialog) -> None:
        seen.append(dlg)
        assert dlg.select(c.card_id)                                        # 골라 둬도 적용하지 않는다
        QTest.mouseClick(dlg.library_btn, Qt.LeftButton)

    mp.run_pick = run
    QTest.mouseClick(btn, Qt.LeftButton)
    _settle(pump)
    assert requested == [True]
    assert seen[0].action == "library" and seen[0].choice is None and seen[0].result() == QDialog.Rejected
    assert win.tabs.currentWidget() is env and env.sub_tabs.currentIndex() == env.cards_tab_index
    assert env.material_cards.isVisible() and len(env.material_cards.rows) == 2
    # 아무것도 적용 안 됨 + 저장 전 편집 유지(같은 위젯)
    assert mt.card_text("emc") == "직접 입력" and mt.card_text("die") == "elastic_a · 값"
    assert mt.cell_text("emc", "static_e") == "12345"
    assert mp.unsaved and mt.dirty and ps.load().material_cards == ()
    assert mt.table is table and mt.card_button("emc") is btn and mp.package_editor is editor
    win.tabs.setCurrentWidget(mp)
    _settle(pump)
    assert mt.cell_text("emc", "static_e") == "12345" and mt.card_text("die") == "elastic_a · 값" and mp.unsaved
    assert mp.save_package(), mp.pkg_message.text()
    m = ps.load()
    assert m.baseline.get("emc.static_e") == 12345.0 and m.card_link("die").card_id == a.card_id
    assert m.card_link("emc") is None


def test_block_mode_material_mode_for_all_blocks(qapp):
    """값 카드 [적용]의 층 모델 바꾸기: 블록 모드면 다른 블록의 같은 재료 키 층도 바꾼다."""
    ed = PackageEditor()
    ed.load(PackageSpec("pkg_a", 14.0, 4.0, (
        Layer("sub", 0.2, "die"), Layer("emc1", 0.2, "emc"), Layer("top_emc", 0.2, "emc", block=1)),
        blocks=(Block("base", 14.0, 4.0), Block("top", 6.0, 2.0, 0, 0.5, 0.5))))
    assert ed.block_mode
    assert ed.set_material_mode("emc", "plastic")
    assert [la.material_model for la in ed.layers()] == ["auto", "plastic", "plastic"]
    assert not ed.set_material_mode("emc", "plastic")
    ed.set_card_notes({"emc": CARD_MODE_TIP})
    assert ed.table.cellWidget(1, 4).toolTip() == CARD_MODE_TIP and ed.table.cellWidget(0, 4).toolTip() == ""


def test_laptop_window_fits(make_window, project, tmp_path, pump):
    """1280×720: 라이브러리 표·상세와 PKG 재료카드 칸이 잘리지 않는다(스크롤 허용)."""
    app = project.app()
    lib = app.material_cards
    lib.commit(_src(tmp_path))
    win, _env, panel = _env_panel(make_window, app)
    win.resize(1280, 720)
    panel.refresh()
    panel.select(next(e.card_id for e in panel.rows if e.source_mid == 105))
    pump(lambda: False, 0.2)
    assert panel.table.viewport().height() >= 150 and panel.detail_scroll.width() >= 300
    hh = panel.table.horizontalHeader()
    assert hh.sectionViewportPosition(5) + 40 <= panel.table.viewport().width()   # 마지막 열 머리가 보인다
    assert panel.name_edit.width() >= 150 and panel.body.height() >= 150
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.pkg_tab_index)
    mt = mp.material_table
    (card,) = [e for e in lib.list() if e.source_mid == 105]
    mp.apply_card("emc", CardInfo.from_entry(card))
    pump(lambda: False, 0.2)
    for mat in mt.materials():
        btn, chip, _mark = mt._card_widgets[mat]  # noqa: SLF001
        assert btn.width() >= btn.sizeHint().width() and (chip.isHidden() or chip.width() >= chip.sizeHint().width())
    assert mt.table.columnWidth(C_CARD) >= mt._card_widgets["emc"][0].sizeHint().width()  # noqa: SLF001


# ---------------------------------------------------------------- 6. 결과·리포트

def test_report_sub_tabs_are_modes(make_window, project):
    """6번 하위 탭은 [최적화 | 가상검증]뿐이다(옛 '설계안 비교 카드'·'설계안 비교' 탭 삭제, 19b §5.3)."""
    rep = make_window(project.app()).pages["report"]
    tabs = rep.mode_tabs
    assert [tabs.tabText(i) for i in range(tabs.count())] == ["최적화", "가상검증"]
    assert not hasattr(rep, "library") and not hasattr(rep, "study") and not hasattr(rep, "tabs")
