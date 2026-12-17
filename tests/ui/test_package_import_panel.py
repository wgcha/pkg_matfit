"""단계 9 GUI: 가져온 패키지 패널(가져오기·연결 표·장착면·배치·3D 장착면 강조), CHIT 패키지 선택, S9 설계안 패키지.

합성 모델은 가상 치수·가상 물성이다(실제 제품 치수가 아님).
"""
from __future__ import annotations

import json

import pytest

from ap_pkg_matfit.ui.pages.chit_panel import STANDIN_ID, ChitPanel
from ap_pkg_matfit.ui.pages.package_import_panel import KEEP_TEXT, MOUNT_COLOR, PackageImportPanel
from tests.fixtures.chit_project import make_chit_project
from tests.fixtures.package_models import synthetic_package_bytes


@pytest.fixture
def chit_app(tmp_path):
    return make_chit_project(tmp_path, datasets=False).app()


@pytest.fixture
def pkg_file(tmp_path):
    p = tmp_path / "synthetic_a.k"
    p.write_bytes(synthetic_package_bytes("a"))
    return p


def test_import_table_mount_and_apply(qapp, chit_app, pkg_file):
    w = PackageImportPanel(chit_app)
    w.resize(1200, 760)
    w.show()
    assert w.import_file(str(pkg_file), "pkg_imp_a")
    assert w.table.rowCount() == 8
    names = [w.table.item(r, 1).text() for r in range(w.table.rowCount())]
    assert "AP_DIE" in names and "PASSIVE_BOT" in names
    passive = names.index("PASSIVE_BOT")
    assert w.table.cellWidget(passive, 5).currentText() == KEEP_TEXT       # MAT_RIGID → 원본 카드 유지
    assert w.mount_combo.currentData() == "-z" and "자동" in w.mount_combo.currentText()
    canvas = w.viewer.canvas
    assert len(canvas.faces) and any(c.name().upper() == MOUNT_COLOR.upper() for c in canvas._base)
    n_mount = sum(c.name().upper() == MOUNT_COLOR.upper() for c in canvas._base)
    assert n_mount == 9
    # 연결 바꾸기(heat block → keep, die → 새 키), 장착면 +z, 90° 회전
    w.set_link(61, None)
    w.set_link(31, "ap_die")
    w.set_mount("+z")
    w.rot_combo.setCurrentIndex(w.rot_combo.findData(90))
    w.ox_spin.setValue(0.5)
    assert w.apply()
    pkg = chit_app.packages.get("pkg_imp_a")
    by = {lk.pid: lk for lk in pkg.imported.links}
    assert by[61].mode == "keep" and by[31].material == "ap_die"
    assert pkg.imported.mount == "+z" and pkg.imported.placement.rotation_deg == 90
    assert "ap_die" in [la.material for la in pkg.layers]
    w.close()


def test_link_mount_placement_saved_automatically(qapp, chit_app, pkg_file, pump):
    """[적용] 버튼 없이: 표·장착면·배치를 바꾸면 잠시 뒤 자동 저장(연달아 바꾸면 한 번에)."""
    w = PackageImportPanel(chit_app)
    w.show()
    try:
        assert w.import_file(str(pkg_file), "pkg_auto")
        assert not hasattr(w, "apply_btn") and not w.pending
        w.ox_spin.setValue(0.25)
        w.rot_combo.setCurrentIndex(w.rot_combo.findData(90))
        w.set_link(31, "ap_die")
        assert w.pending
        assert pump(lambda: not w.pending, 5)
        imp = chit_app.packages.get("pkg_auto").imported
        assert imp.placement.offset_x_mm == 0.25 and imp.placement.rotation_deg == 90
        assert {lk.pid: lk for lk in imp.links}[31].material == "ap_die"
        assert "저장" in w.message.text()
        w.set_mount("+z")                                        # 다른 패키지로 바꾸기 전 남은 변경은 먼저 저장
        assert w.pending and w.flush() and not w.pending
        assert chit_app.packages.get("pkg_auto").imported.mount == "+z"
    finally:
        w.close()


def test_x_normal_model_auto_mount_and_side_mount_note(qapp, chit_app, tmp_path):
    """두께 방향이 x인 .k: 자동 장착면 = −x(두께 10 × 10 × 1.35). 옆면(−z)을 고르면 경고 띠가 뜨고, 되돌리면 사라진다."""
    f = tmp_path / "synthetic_x.k"
    f.write_bytes(synthetic_package_bytes("a", bottom_face="-x"))
    w = PackageImportPanel(chit_app)
    w.resize(1200, 760)
    w.show()
    try:
        assert w.import_file(str(f), "pkg_x")
        assert w.mount_combo.currentData() == "-x" and "자동" in w.mount_combo.currentText()
        assert w.mount_note.isHidden() and "1.35" in w.summary.text()
        w.set_mount("-z")
        assert w.apply()
        assert not w.mount_note.isHidden() and "옆면" in w.mount_note.text()
        w.set_mount("-x")
        assert w.apply()
        assert w.mount_note.isHidden()
    finally:
        w.close()


def test_import_rejects_shell(qapp, chit_app, tmp_path):
    bad = tmp_path / "shell.k"
    bad.write_bytes(synthetic_package_bytes("b").replace(b"*END", b"*ELEMENT_SHELL\n       1      11       1       2       3       4\n*END"))
    w = PackageImportPanel(chit_app)
    assert not w.import_file(str(bad), "pkg_bad")
    assert "SHELL" in w.message.text() or "고체" in w.message.text()
    w.close()


def test_model_page_kind_switch(make_window, project, pkg_file, pump):
    win = make_window()
    page = win.pages["model"]
    page.kind_combo.setCurrentIndex(page.kind_combo.findData("imported"))
    assert page.pkg_stack.currentWidget() is page.import_panel
    page.kind_combo.setCurrentIndex(page.kind_combo.findData("layered"))
    assert page.pkg_stack.currentWidget() is page.package_editor


def test_chit_panel_previews_imported_package(qapp, chit_app, pkg_file, pump):
    chit_app.packages.import_package(pkg_file, "pkg_imp_a")
    p = ChitPanel(chit_app)
    p.resize(1400, 820)
    p.show()
    try:
        p.show_tab("jig")
        p.select_rig(STANDIN_ID, show=False)
        p.set_load("compression", "rear")
        p.new_id_edit.setText("t_imp")
        assert p.new_method() == "t_imp", p.message.text()
        assert "pkg_imp_a" in chit_app.rig_recipes.method("t_imp").applies_to     # 새 방법 = 가져온 PKG도 적용
        p.show_tab("applies")
        assert p.generate()
        assert pump(lambda: not p.busy, 120)
        pump(lambda: False, 0.05)
        p.applies.select_package("pkg_imp_a")
        p.show_package("pkg_imp_a")
        assert "t_imp--pkg_imp_a" in p.view_title.text()
        assert len(p.viewer.canvas.faces) and p.viewer.canvas.background.any()
        ct = p.check_table
        names = {ct.item(r, 0).text() for r in range(ct.rowCount())}
        assert any("imported_volume" in n or "가져온" in n for n in names) or ct.rowCount() >= 7
    finally:
        p.wait()
        p.close()


def test_study_panel_variant_package_combo(qapp, chit_app, tmp_path, pump):
    from ap_pkg_matfit.ui.pages.library_page import StudyPanel
    from ap_pkg_matfit.domain.package_import import PartLink
    from tests.fixtures.cards import EMC, card_text, write_card_folder

    for pid, var in (("pkg_imp_a", "a"), ("pkg_imp_b", "b")):
        pkg = chit_app.packages.import_package(synthetic_package_bytes(var), pid, name=f"{var}.k")
        chit_app.packages.set_links(pid, [PartLink(q.pid, "link", {31: "die", 32: "emc"}[q.pid])
                                          if q.pid in (31, 32) else PartLink(q.pid, "keep", "")
                                          for q in pkg.imported.parts])
    svc = chit_app.rig_recipes
    svc.save_draft(svc.new_draft("imp_rear", STANDIN_ID, "pkg_imp_a", "compression", "rear"))
    r = svc.confirm("imp_rear")
    chit_app.project_service.link_rig_recipe(["chit_25"], r.recipe_id, r.recipe_hash)
    folder = write_card_folder(tmp_path / "dl" / "emc", card_text(EMC), name="emc", materials={"emc": 1})
    card = chit_app.library.import_folder(str(folder)).card_id
    study = {"study_id": "ui_pkg", "test_id": "impact.chit@1", "case_ids": ["chit_25"], "package_id": "pkg_imp_a",
             "mesh_id": "aligned_hexa_v1", "metrics": ["peak_force", "max_load"], "profile_id": "mock_test",
             "variants": [{"variant_id": "pop_a", "card_ids": [card]}, {"variant_id": "pop_b", "card_ids": [card]}]}
    sp = tmp_path / "study.json"
    sp.write_text(json.dumps(study), encoding="utf-8")
    w = StudyPanel(chit_app)
    w.show()
    w.path_edit.setText(str(sp))
    assert w.load_spec() and w.table.rowCount() == 2
    w.set_variant_package(1, "pkg_imp_b")
    w.run_study()
    assert pump(lambda: w.table.item(0, 1) is not None and w.table.item(0, 1).text() == "ok", 120)
    assert [w.table.item(r, 4).text() for r in range(2)] == ["pkg_imp_a", "pkg_imp_b"]
    assert w.table.item(1, 1).text() == "ok"
    w.wait()
    w.close()
