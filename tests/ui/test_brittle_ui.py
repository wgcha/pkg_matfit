"""단계 39 화면: 층 표에서 '탄성+파단(취성)'을 고르면 재료 표가 강도만 받고, 굽힘 단계에서 그 강도를 고를 수 있다. 값은 모두 지어낸 값."""
from __future__ import annotations

from PySide6.QtCore import Qt

from ap_pkg_matfit.domain.fit_goals import FULL, SLOPE
from ap_pkg_matfit.ui.pages.material_table import COLUMN_OF, default_props
from ap_pkg_matfit.ui.pages.model_editors import MODE_LABELS
from tests.fixtures.broken_bend import broken_project
from tests.ui.test_bend_goals_ui import _open

E, STRENGTH = "emc.static_e", "emc.tens_stress"


def _make_brittle(page, material: str = "emc") -> None:
    ed = page.package_editor
    ed.set_mode(next(i for i, la in enumerate(ed.layers()) if la.material == material), "brittle")


def _enabled(mt, param: str, material: str = "emc") -> bool:
    row = next(r for r in range(mt.table.rowCount()) if mt.table.item(r, 0).text() == material)
    return bool(mt.table.item(row, COLUMN_OF[param]).flags() & Qt.ItemIsEnabled)


def test_material_table_takes_only_the_strength(make_window, project) -> None:
    app = project.app()
    page = make_window(app).pages["model"]
    mt = page.material_table
    assert list(MODE_LABELS)[1:3] == ["elastic", "brittle"] and MODE_LABELS["brittle"] == "탄성+파단(취성)"
    assert mt.cell_text("emc", "tens_strain") == "0.03"                              # 전에 넣은 파단변형률
    _make_brittle(page)
    assert [_enabled(mt, p) for p in ("static_e", "tens_stress", "comp_pressure")] == [True] * 3
    assert not any(_enabled(mt, p) for p in ("sigma_y", "etan", "tens_strain", "comp_strain"))
    assert mt.is_default("emc", "tens_stress")
    assert float(mt.cell_text("emc", "tens_stress")) == default_props("emc")["tens_stress"]
    mt.set_value("emc", "tens_stress", "")
    assert not page.save_package() and "인장 파단응력" in page.pkg_message.text()
    mt.set_value("emc", "tens_stress", "95")
    assert page.save_package(), page.pkg_message.text()
    m = app.project_service.load()
    assert next(la for la in m.packages[0].layers if la.material == "emc").material_model == "brittle"
    base = m.baseline.as_dict()
    assert base[STRENGTH] == 95.0 and base["emc.tens_strain"] == 0.03                 # 모델을 되돌리면 다시 쓴다
    assert STRENGTH in mt.key_bounds() and "emc.tens_strain" not in mt.key_bounds()


def test_bending_stage_offers_the_strength_and_the_goal_follows(make_window, tmp_path, pump) -> None:
    fx = broken_project(tmp_path / "plan", goal=SLOPE.key)
    win = make_window(fx.app())
    page = win.pages["model"]
    _make_brittle(page)
    page.material_table.set_value("emc", "tens_stress", "95")
    assert page.save_package(), page.pkg_message.text()
    stage = _open(win, pump)
    assert stage.goal_combo.currentText() == SLOPE.label
    dlg = stage.picker_dialog(0)
    assert dlg.checked_keys() == (E,)                                                 # 사람이 고른다
    can = {str(it.data(Qt.UserRole)): bool(it.flags() & Qt.ItemIsEnabled)
           for it in (dlg.key_list.item(i) for i in range(dlg.key_list.count()))}
    assert can[STRENGTH] and not can["emc.tens_strain"] and not can["die.tens_stress"]
    dlg.set_checked("keys", STRENGTH, True)
    assert set(dlg.checked_keys()) == {E, STRENGTH}
    dlg.deleteLater()
    stage.apply_pick(0, stage.model.rows[0].cases, (E, STRENGTH))
    assert stage.goal_combo.currentText() == FULL.label and stage.goal_note.property("tone") == ""
    assert stage.save_and_validate(), stage.verdict.text()
    stage.goal_combo.setCurrentIndex(0)
    stage.goal_combo.activated.emit(0)                                                # 기울기만으로는 강도를 찾을 수 없다
    assert not stage.save_and_validate()
    assert any("찾을 변수에서 빼세요" in stage.issue_table.item(r, 1).text() for r in range(stage.issue_table.rowCount()))
