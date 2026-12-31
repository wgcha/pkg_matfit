"""패키지 메쉬 크기 칸(계약 pkg-mesh-size §4): 두 시험의 지그·치수 탭에서 실제 키 입력(QTest) → 요소 수 안내 → 저장 → 재확정 필요.
치수는 모두 예시 값이다."""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.pkg_mesh import DEFAULT_PKG_MESH, PkgMesh
from ap_pkg_matfit.ui.pages.chit_panel import ChitPanel
from tests.fixtures.combo_project import CHIT_METHOD_ID, make_combo_project
from tests.ui.test_friction_ui import _combo_bend, _type

THIN = tuple(Layer(f"l{i}", t, "die") for i, t in enumerate((0.1, 0.03, 0.05, 0.03, 0.05, 0.03, 0.05, 0.45)))


def _bend_panel(make_window, tmp_path, **kw):
    app, _win, _mp, panel = _combo_bend(make_window, tmp_path, **kw)
    return app, panel, panel.method_editor


def test_bend_size_is_typed_saved_and_asks_for_reconfirm(make_window, tmp_path):
    app, panel, ed = _bend_panel(make_window, tmp_path)
    svc = app.bend_recipes
    assert [sp.value() for sp in ed.mesh_spins.values()] == [0.25, 0.5, 0.1, 2, 20.0]        # 처음 값 = 메쉬 설정
    assert ed.mesh_box.isEnabled() and "pkg_a: 요소 약 1,120개 · 두께 5줄" in ed.mesh_note.text()
    assert not panel.unsaved and panel.state_badge.text().startswith("확정됨")

    _type(ed.mesh_spins["target_size_x_mm"], "0.5")
    _type(ed.mesh_spins["target_size_y_mm"], "1")
    note = ed.mesh_note.text()
    assert "pkg_a: 요소 약 280개(처음 크기면 1,120개)" in note and "⚠" not in note, note
    assert panel.unsaved and svc.method("bend_std").pkg_mesh == DEFAULT_PKG_MESH             # 저장 전
    assert panel.flush("시험")
    assert svc.method("bend_std").pkg_mesh == PkgMesh(target_size_x_mm=0.5, target_size_y_mm=1.0)
    assert {s.state for s in app.recipe_links.combo_table("bend")} == {"재확정 필요"}

    _type(ed.mesh_spins["min_elements_per_layer"], "1")
    _type(ed.mesh_spins["max_size_z_mm"], "0.5")
    assert "굽힘강성이 처음 크기보다" not in ed.mesh_note.text()        # 완전 적분 요소는 1줄이어도 굽힘을 푼다
    ed.element_combo.setCurrentIndex(ed.element_combo.findData("one_point"))
    assert "굽힘강성이 처음 크기보다" in ed.mesh_note.text()
    ed.element_combo.setCurrentIndex(ed.element_combo.findData("full"))
    _type(ed.mesh_spins["max_aspect_ratio"], "2")
    assert "종횡비가 한도 2을 넘어" in ed.mesh_note.text()
    for key, text in (("target_size_x_mm", "0.25"), ("target_size_y_mm", "0.5"), ("max_size_z_mm", "0.1"),
                      ("min_elements_per_layer", "2"), ("max_aspect_ratio", "20")):
        _type(ed.mesh_spins[key], text)
    assert panel.flush("시험") and svc.method("bend_std").pkg_mesh == DEFAULT_PKG_MESH       # 되돌리면 저장 값도 비움
    assert {s.state for s in app.recipe_links.combo_table("bend")} == {"확정"}


def test_element_choice_is_saved_and_asks_for_reconfirm(make_window, tmp_path):
    app, panel, ed = _bend_panel(make_window, tmp_path)
    svc = app.bend_recipes
    assert ed.element_combo.currentText() == "완전 적분(ELFORM -1)" and not panel.unsaved
    ed.element_combo.setFocus()
    QTest.keyClick(ed.element_combo, Qt.Key_Down)
    assert ed.element_combo.currentData() == "one_point" and panel.unsaved
    assert panel.flush("시험") and svc.method("bend_std").pkg_element == "one_point"
    assert {s.state for s in app.recipe_links.combo_table("bend")} == {"재확정 필요"}
    panel.method_editor.load(svc.method("bend_std"))
    assert ed.element_combo.currentData() == "one_point"
    QTest.keyClick(ed.element_combo, Qt.Key_Up)
    assert panel.flush("시험") and {s.state for s in app.recipe_links.combo_table("bend")} == {"확정"}


def test_bend_untouched_values_stay_exact(make_window, tmp_path):
    """칸 자릿수보다 자세한 저장 값은 손대지 않으면 그대로다(다른 칸만 고쳤을 때 해시가 따로 바뀌지 않게)."""
    app, panel, ed = _bend_panel(make_window, tmp_path, confirm=False)
    m = app.bend_recipes.method("bend_std")
    ed.load(replace(m, pkg_mesh=PkgMesh(target_size_x_mm=0.33333, max_aspect_ratio=33.3333)))
    _type(ed.mesh_spins["target_size_y_mm"], "0.75")
    assert ed.method().pkg_mesh == PkgMesh(target_size_x_mm=0.33333, target_size_y_mm=0.75, max_aspect_ratio=33.3333)


def test_no_method_turns_the_fields_off(make_window, tmp_path):
    _app, _panel, ed = _bend_panel(make_window, tmp_path, confirm=False)
    ed.load(None)
    assert not ed.mesh_box.isEnabled() and ed.mesh_note.text() == ""


def test_chit_fields_count_and_save(qapp, tmp_path):
    app = make_combo_project(tmp_path, cases=False, chit=True).app()
    app.project_service.update_package(PackageSpec("pkg_a", 14.0, 14.0, THIN))
    p = ChitPanel(app)
    p.resize(1280, 720)
    p.show()
    try:
        p.show_tab("jig")
        least, aspect = p.spins["mesh.min_elements_per_layer"], p.spins["mesh.max_aspect_ratio"]
        assert (least.value(), aspect.value()) == (2, 20.0)
        first = p.pkg_mesh_label.text()
        assert "pkg_a: 요소 약" in first and "종횡비" in first and "⚠" not in first
        _type(p.spins["mesh.pkg_size_mm"], "0.5")                    # 평면만 키우면 얇은 층이 납작해진다
        assert "⚠ 종횡비가 한도 20을 넘어" in p.pkg_mesh_label.text() and "(처음 크기면 " in p.pkg_mesh_label.text()
        assert p.pkg_mesh_label.property("tone") == "warning"
        _type(least, "1")
        assert "⚠" not in p.pkg_mesh_label.text() and p.pkg_mesh_label.property("tone") == ""
        _type(aspect, "40")
        assert p.flush("시험")
        mesh = app.recipe_links.service("rig").method(CHIT_METHOD_ID).chit.mesh
        assert (mesh.pkg_size_mm, mesh.min_elements_per_layer, mesh.max_aspect_ratio) == (0.5, 1, 40.0)
    finally:
        p.wait()
        p.close()
