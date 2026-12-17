"""PKG 탭: 층 순서 위·아래 이동(형상 변경 → 재확정 안내), 재료 계수 초기값(경화식·동적 계수 포함) 편집·저장."""
from __future__ import annotations

from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
from tests.fixtures.chit_project import confirm_chit_method, make_chit_project


def _page(make_window, tmp_path):  # noqa: ANN001
    app = make_chit_project(tmp_path / "c", datasets=False).app()
    win = make_window(app)
    return app, win.pages["model"]


def test_move_layer_swaps_rows_and_keeps_model(make_window, tmp_path) -> None:  # noqa: ANN001
    _app, page = _page(make_window, tmp_path)
    ed = page.package_editor
    if ed.table.rowCount() < 2:
        ed.set_layer_count(2)
    ed.set_mode(1, "elastic")
    before = ed.layers()
    assert ed.move_layer(1, -1)
    after = ed.layers()
    assert after[0] == before[1] and after[1] == before[0]
    assert after[0].material_model == "elastic"
    assert ed.table.currentRow() == 0
    assert not ed.move_layer(0, -1)                     # 맨 위 행은 더 못 올린다
    assert not ed.move_layer(ed.table.rowCount() - 1, +1)


def test_layer_order_change_needs_reconfirm(make_window, tmp_path) -> None:  # noqa: ANN001
    app = make_chit_project(tmp_path / "c", datasets=False).app()
    assert confirm_chit_method(app) == ("pop_rear--pkg_pop",)            # CHIT 방법 × pkg_pop 확정
    page = make_window(app).pages["model"]
    ed = page.package_editor
    ps = app.project_service
    pkg0 = ps.load().packages[0]
    assert len(pkg0.layers) >= 2
    ed.move_layer(0, +1)
    assert page.save_package()
    pkg1 = ps.load().packages[0]
    assert [la.name for la in pkg1.layers][:2] == [la.name for la in pkg0.layers][1::-1]
    assert package_geometry_hash(pkg1) != package_geometry_hash(pkg0)
    assert "다시" in page.pkg_message.text()             # 확정본과 형상이 달라짐 → 재확정 안내
    assert page.chit.matrix.cell("pop_rear", "pkg_pop").state == "재확정 필요"


def test_hardening_coefficients_saved_as_baseline(make_window, tmp_path) -> None:  # noqa: ANN001
    app, page = _page(make_window, tmp_path)
    ed, mt = page.package_editor, page.material_table
    ed.set_mode(0, "plastic")
    mat = ed.layers()[0].material
    for p, v in (("swift_k", "300"), ("swift_e0", "0.01"), ("swift_n", "0.2")):
        mt.set_value(mat, p, v)
    mt.set_value(mat, "dynamic_e", "25000")
    assert not page.save_package()                      # Etan·σy가 남아 있으면 경화식과 충돌
    assert "경화식" in page.pkg_message.text()
    mt.set_value(mat, "etan", "")
    mt.set_value(mat, "sigma_y", "")                     # Swift만: 초기 항복 = K·ε0^n
    assert page.save_package(), page.pkg_message.text()
    base = app.project_service.load().baseline.as_dict()
    assert base[f"{mat}.swift_k"] == 300.0 and base[f"{mat}.swift_n"] == 0.2
    assert base[f"{mat}.dynamic_e"] == 25000.0


def test_extra_columns_toggle(make_window, tmp_path) -> None:  # noqa: ANN001
    _app, page = _page(make_window, tmp_path)
    mt = page.material_table
    from ap_pkg_matfit.ui.pages.material_table import PARAMS
    col = 2 + PARAMS.index("swift_k")
    assert not mt.table.isColumnHidden(col)
    mt.extra_check.setChecked(False)
    assert mt.table.isColumnHidden(col)


def test_material_cell_editable_by_typing(make_window, tmp_path, pump) -> None:  # noqa: ANN001
    """실제 입력 경로: 칸을 고르고 숫자를 치면 편집기가 열리고 값이 바뀐다(읽기 전용 표 회귀 방지)."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QAbstractItemView

    from ap_pkg_matfit.ui.pages.material_table import PARAMS
    _app, page = _page(make_window, tmp_path)
    mt = page.material_table
    t = mt.table
    col = 2 + PARAMS.index("static_e")
    t.setFocus()
    t.setCurrentCell(0, col)
    QTest.keyClick(t, Qt.Key_1)                          # 첫 키로 편집기가 열린다
    assert t.state() == QAbstractItemView.EditingState
    QTest.keyClicks(t.focusWidget(), "2345")
    QTest.keyClick(t.focusWidget(), Qt.Key_Return)
    pump(lambda: False, 0.1)
    assert t.item(0, col).text() == "12345"
    assert not mt.is_default(t.item(0, 0).text(), "static_e")
