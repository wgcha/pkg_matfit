"""PKG 탭 재료 물성 표: 기본값 표시 → 사용자 수정 → [PKG 저장]이 기준값으로 저장, 모델별 필수 칸."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.ui.pages.material_table import MaterialTable, applicable, default_props


def test_table_defaults_edit_and_save(make_window, project):
    app = project.app()
    win = make_window(app)
    page = win.pages["model"]
    ed, mt = page.package_editor, page.material_table
    mats = [m for m, _md in ed.material_rows()]
    assert "die" in mats and "emc" in mats
    # 기준값이 있는 칸은 그 값, 탄소성으로 바꾸면 σy가 기본값(기울임)으로 채워진다
    base = app.project_service.load().baseline.as_dict()
    assert float(mt.cell_text("die", "static_e")) == pytest.approx(base["die.static_e"])
    row = next(i for i, la in enumerate(ed.layers()) if la.material == "die")
    ed.set_mode(row, "plastic")
    assert mt.is_default("die", "sigma_y")
    assert float(mt.cell_text("die", "sigma_y")) == default_props("die")["sigma_y"]
    mt.set_value("die", "sigma_y", "850")
    assert not mt.is_default("die", "sigma_y")
    assert page.save_package(), page.pkg_message.text()
    b = app.project_service.load().baseline.as_dict()
    assert b["die.sigma_y"] == 850.0 and "die.etan" in b
    m = app.project_service.load()
    assert next(la for la in m.packages[0].layers if la.material == "die").material_model == "plastic"


def test_required_cell_blocks_save(make_window, project):
    win = make_window(project.app())
    page = win.pages["model"]
    ed, mt = page.package_editor, page.material_table
    row = next(i for i, la in enumerate(ed.layers()) if la.material == "die")
    ed.set_mode(row, "plastic")
    mt.set_value("die", "sigma_y", "")
    assert not page.save_package()
    assert "σy" in page.pkg_message.text()


def test_mode_columns():
    assert not applicable("elastic", "sigma_y") and applicable("plastic", "etan")
    assert not applicable("plastic", "tens_strain") and applicable("plastic_erosion", "tens_strain")
    t = MaterialTable()
    t.set_rows([("emc", "plastic_erosion")], {})
    vals, clear, errs = t.values()
    assert not errs and vals["emc.tens_strain"] == default_props("emc")["tens_strain"]
    assert vals["emc.rho"] == pytest.approx(2.0e-9)


def test_bounds_follow_initial_manual_and_save(make_window, project, pump):
    """초기값을 고치면 자동 범위가 따라 바뀌고, 하한·상한을 고치면 사용자 지정으로 저장된다(stage14)."""
    app = project.app()
    ps = app.project_service
    ps.save(__import__("dataclasses").replace(ps.load(), bounds_auto=False))   # 예전 프로젝트(템플릿 고정 범위)
    win = make_window(app)
    page = win.pages["model"]
    page.refresh_materials()
    mt = page.material_table
    kb = mt.key_bounds()
    assert "emc.rho" not in kb and "emc.nu" not in kb                 # 고정 물성은 탐색 범위 표에 없다
    assert kb["emc.dynamic_e"][1].initial == float(mt.cell_text("emc", "static_e"))   # 빈 동적 E ← 정적 E
    e0 = float(mt.cell_text("emc", "static_e"))
    assert (kb["emc.static_e"][1].lower, kb["emc.static_e"][1].upper) == pytest.approx((e0 / 2, e0 * 2))
    mt.set_value("emc", "static_e", "30000")
    pump(lambda: mt.key_bounds()["emc.static_e"][1].upper == 60000.0)
    mt.set_bound("die.static_e", "100000", "160000")
    pump(lambda: mt.key_bounds()["die.static_e"][1].source == "manual")
    assert page.save_package(), page.pkg_message.text()
    m = ps.load()
    assert m.bounds_auto and m.manual_bounds() == {"die.static_e": (1.0e5, 1.6e5)}
    # 두 칸을 비우면 자동으로
    page.refresh_materials()
    mt.set_bound("die.static_e", "", "")
    pump(lambda: mt.key_bounds()["die.static_e"][1].source == "auto")
    assert page.save_package() and ps.load().manual_bounds() == {}


def test_bounds_initial_outside_manual_blocks_save(make_window, project, pump):
    app = project.app()
    win = make_window(app)
    page = win.pages["model"]
    mt = page.material_table
    mt.set_bound("emc.static_e", "1000", "5000")
    pump(lambda: mt.key_bounds()["emc.static_e"][1].source == "manual")
    assert not page.save_package()
    assert "탐색 범위" in page.pkg_message.text() and "초기값" in page.pkg_message.text()
