"""4번 탭 단계 표의 화면 용어: 열 이름과 콤보 값은 쉬운 말로 보이고, 저장 값(auto/manual 등)은 그대로."""
from __future__ import annotations

from PySide6.QtWidgets import QComboBox

from ap_pkg_matfit.ui.pages.stage_page import C_CONFIRM, C_EXEC, C_GATE, COLUMNS


def test_stage_table_shows_plain_terms_and_keeps_stored_values(make_window, project):
    app = project.app()
    win = make_window(app)
    page = win.pages["stage"]
    page.picker.choose(project.recipe_path)
    heads = [page.table.horizontalHeaderItem(c).text() for c in range(page.table.columnCount())]
    assert heads == list(COLUMNS) == ["ID", "시험", "케이스", "피팅 변수", "시도 횟수", "기준 미달 시", "실행 순서",
                                      "넘길 값 이름", "앞 단계 확정값 받기", "결과 확정"]
    confirm: QComboBox = page.table.cellWidget(0, C_CONFIRM)
    shown = [confirm.itemText(i) for i in range(confirm.count())]
    assert shown == ["자동", "검토 후 확정"]
    assert [confirm.itemData(i) for i in range(confirm.count())] == ["auto", "manual"]
    gate: QComboBox = page.table.cellWidget(0, C_GATE)
    assert [gate.itemText(i) for i in range(gate.count())] == ["멈춤", "경고만 하고 계속"]
    assert [gate.itemData(i) for i in range(gate.count())] == ["stop", "continue_with_warning"]
    ex: QComboBox = page.table.cellWidget(1, C_EXEC)
    assert [ex.itemText(i) for i in range(ex.count())] == ["앞 단계 다음", "앞 단계와 동시에"]
    # 검토 후 확정을 고르면 저장 값은 manual
    confirm.setCurrentIndex(1)
    page.sync_from_table()
    assert page.model.rows[0].lock_confirmation == "manual"
    assert any(st.get("lock_confirmation") == "manual" for st in page.model.to_recipe()["stages"])
    assert page.add_btn.text() == "+ 단계 추가"
    assert [page.mode_tabs.tabText(i) for i in range(page.mode_tabs.count())] == ["최적화", "가상검증"]
    assert page.run_stage_btn.text() == "선택 단계만 실행"
