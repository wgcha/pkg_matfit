"""시편 라이브러리 화면(단계 39 계약 §6): 시편 설계 탭의 상태 줄, 불러오기·등록·새 버전으로 바꾸기 창. 서비스는 실제
`App.specimen_library`(라이브러리는 시험마다 임시 폴더), 창은 exec 없이 만들어 다룬다. 값은 모두 예시 값이다."""
from __future__ import annotations

from dataclasses import replace

import pytest
from PySide6.QtCore import QPoint, Qt

from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.compression_spec import default_specimen
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import compression_package, tape_package
from ap_pkg_matfit.domain.specimen_library import shape_values
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from ap_pkg_matfit.ui.pages import specimen_library_dialogs as sd
from ap_pkg_matfit.ui.pages.material_table import COLUMNS
from ap_pkg_matfit.ui.pages.model_page import ModelPage
from ap_pkg_matfit.ui.recipe_library_model import find_label
from ap_pkg_matfit.ui.specimen_library_model import value_labels
from tests.fixtures.combo_project import BEND_METHOD
from tests.fixtures.package_models import synthetic_package_bytes
from tests.fixtures.specimen_library import BLOCKS, PKG, VALUES, Pc, load, project_of, register

LABELS = value_labels(COLUMNS)
DCB = tape_package("dcb", replace(default_coupon("dcb"), width_mm=20.0))


@pytest.fixture()
def pc(tmp_path, qapp) -> Pc:  # noqa: ANN001
    return Pc(tmp_path)


def open_page(app) -> ModelPage:  # noqa: ANN001
    page = ModelPage(app)
    page.resize(1280, 720)
    page.show()
    page.confirm_switch = lambda _t: pytest.fail("묻지 않아야 한다")
    return page


def run_with(page: ModelPage, act) -> list:  # noqa: ANN001
    """창을 띄우는 대신 act(창)을 부른다. 반환 = 다룬 창들의 종류."""
    seen = []

    def run(dlg) -> None:  # noqa: ANN001
        seen.append(type(dlg))
        act(dlg)
    page.run_library_dialog = run
    return seen


def bar(page: ModelPage) -> tuple[str, str | None, bool, bool]:
    """(글, 바탕, [바꾸기]가 보이는가, [등록]이 켜졌는가)."""
    b = page.library_bar
    return b.text, b.tone, not b.update_btn.isHidden(), b.register_btn.isEnabled()


# ---------------------------------------------------------------- 상태 줄

def test_bar_from_registering_to_a_new_version(pc):
    a = pc.project("a", PKG, values=VALUES)
    page = open_page(a)
    assert bar(page) == ("라이브러리에 없는 PKG", "", False, True)
    page.package_editor.width_spin.setValue(3.0)
    assert not bar(page)[3] and "[PKG 저장]" in page.library_bar.register_btn.toolTip()
    assert page.save_package() and bar(page)[3]
    # 등록하면 그 버전에 연결된다
    seen = run_with(page, lambda d: (d.set_new("std"), d.submit()))
    page.library_bar.register_btn.click()
    assert seen == [sd.SpecimenRegisterDialog] and bar(page) == ("라이브러리 std v1", "", False, True)
    assert "std v1을(를) 등록했습니다" in page.pkg_message.text()
    # 고쳐서 저장하면 바뀐 값, 재료 값만 바꾸면 도구 설명에만
    page.package_editor.length_spin.setValue(15.0)
    assert page.save_package() and bar(page)[:2] == ("라이브러리 std v1 · 바뀐 값 1개", "info")
    assert "길이 L [mm]: 14 → 15" in page.library_bar.label.toolTip()
    a.project_service.update_baseline({"emc.static_e": 2.5e4})
    page.reload_project()
    assert bar(page)[0].endswith("바뀐 값 1개") and "emc E [MPa]: 20000 → 25000" in page.library_bar.label.toolTip()
    # 다른 프로젝트에는 새 버전이 보인다
    b = pc.project("b")
    load(b, "std")
    other = open_page(b)
    assert bar(other) == ("라이브러리 std v1", "", False, True)
    run_with(page, lambda d: d.submit())
    page.register_to_library()
    other.reload_project()
    assert bar(other) == ("라이브러리 std v1 · 새 버전 v2 있음", "warning", True, True)
    assert other.library_bar.update_btn.text() == "v2로 바꾸기"


def test_bar_follows_the_side_and_the_open_specimen(pc):
    a = pc.project("a", PKG, replace(PKG, package_id="mine"), DCB, compression_package("cyl", default_specimen("cylinder")))
    register(a, "mine")
    register(a, "dcb", "dcb_std")
    page = open_page(a)
    assert bar(page)[0] == "라이브러리에 없는 PKG"
    assert page.select_package("mine") and bar(page)[0] == "라이브러리 mine v1"
    page.show_side("tape")
    assert bar(page)[0] == "라이브러리 dcb_std v1"
    page.show_side("compression")
    assert bar(page)[0] == "라이브러리에 없는 시편" and page.library_bar.register_btn.isEnabled()


def test_bar_without_a_project_or_a_library(pc, tmp_path, monkeypatch):
    page = open_page(build_app(tmp_path / "none", "mock_test", AppOverrides(launch_worker=False, library_root=pc.lib)))
    assert not page.library_bar.load_btn.isEnabled() and not page.library_bar.register_btn.isEnabled()
    assert "프로젝트가 없습니다" in page.library_bar.load_btn.toolTip() and page.load_from_library() is False
    a = pc.project("a", PKG)
    monkeypatch.setattr(a.specimen_library, "status", lambda _pid: (_ for _ in ()).throw(
        MatfitError(ErrorCode.INVALID_STATE, "폴더를 열 수 없습니다")))
    assert bar(open_page(a))[:2] == ("라이브러리를 읽지 못했습니다 — 폴더를 열 수 없습니다", "warning")
    page = open_page(replace(a, specimen_library=None))                 # 라이브러리가 없는 조립
    assert page.library_bar.isHidden() and page.pkg_save_btn.isEnabled()


# ---------------------------------------------------------------- 불러오기

def test_load_several_and_open_the_one_of_this_side(pc):
    a = pc.project("a", PKG, DCB, values={**VALUES, "tape.coh_t0": 10.0})
    register(a, "pkg_a", "std")
    register(a, "dcb", "dcb_std")
    b = pc.project("b")
    page = open_page(b)
    assert bar(page) == ("라이브러리에서 표준 PKG를 불러올 수 있습니다.", "", False, False)

    def act(d) -> None:  # noqa: ANN001
        assert d.side_combo.currentData() == "pkg" and d.recipe_ids() == ["pkg_2layer", "std"]      # 보던 쪽의 종류부터
        assert not d.load_btn.isEnabled()
        d.set_picked("std")
        d.set_side("tape")
        assert "std" in d.recipe_ids() and d.picked() == ["std"]                         # 이미 고른 것은 남는다
        d.set_picked("dcb_std")
        d.set_picked("enf_basic")
        assert d.load_btn.text() == "불러오기 (3)"
        assert d.material_table.texts() == [
            ("enf_basic · arm, tape", "이름만 넣음 → 불러온 뒤 재료 표에서 초기값을 확인하세요"),
            ("dcb_std · arm", "이 프로젝트의 재료를 함께 씀"),
            ("dcb_std · tape", "초기값과 함께 새로 넣음"), ("std · die, emc", "초기값과 함께 새로 넣음")]
        assert d.submit()
    run_with(page, act)
    assert page.load_from_library()
    assert [p.package_id for p in project_of(b).packages] == ["enf_basic", "dcb_std", "std"]
    assert page._side == "pkg" and page._open_id == "std" and bar(page)[0] == "라이브러리 std v1"
    assert page.pkg_message.text().startswith("라이브러리에서 불러옴: enf_basic, dcb_std, std")
    assert not page.side_buttons["tape"].isHidden() and page.package_editor.package() == project_of(b).package("std")


def test_load_keeps_unsaved_edits_and_the_open_specimen(pc):
    a = pc.project("a", PKG, values=VALUES)
    register(a, "pkg_a", "std")
    page = open_page(a)
    page.package_editor.length_spin.setValue(15.0)
    run_with(page, lambda d: (d.set_picked("std"), d.submit()))
    assert page.load_from_library()
    assert page._open_id == "pkg_a" and page.package_editor.length_spin.value() == 15.0 and page.unsaved_package()
    assert "고치던 편집을 저장한 뒤" in page.pkg_message.text()
    assert page.pkg_combo.findData("std") >= 0 and page.save_package()


def test_load_aims_a_recipe_without_targets(pc):
    a = pc.project("a", PKG, values=VALUES)
    register(a, "pkg_a", "std")
    b = pc.project("b")
    b.recipe_links.save_method("bend", replace(BEND_METHOD, applies_to=()))
    page = open_page(b)
    run_with(page, lambda d: (d.set_picked("std"), d.submit()))
    assert page.load_from_library() and "bend_std의 대상으로 켰습니다" in page.pkg_message.text()
    assert b.recipe_links.service("bend").method("bend_std").applies_to == ("std",)


def test_cancelled_load_changes_nothing(pc):
    a = pc.project("a", PKG)
    page, before = open_page(a), pc.files(pc.tmp)
    run_with(page, lambda d: (d.set_picked("pkg_2layer"), d.reject()))
    assert page.load_from_library() is False and pc.files(pc.tmp) == before


@pytest.fixture()
def clash(pc):  # noqa: ANN201
    """emc 값이 다른 프로젝트와 라이브러리(std)."""
    register(pc.project("a", PKG, values=VALUES), "pkg_a", "std")
    return pc.project("b", replace(PKG, package_id="mine"), values={**VALUES, "emc.static_e": 2.5e4})


def test_choice_row_when_material_values_differ(clash):
    dlg = sd.SpecimenLoadDialog(clash.specimen_library, LABELS, (("pkg", "PKG"),), "pkg")
    dlg.show()
    dlg.set_picked("std")
    row = dlg.material_choice("std")
    assert row is not None and "emc(E [MPa]: 25000 → 20000)" in row.reason.text()
    assert dlg.material_table.texts() == [("std · die", "이 프로젝트의 재료를 함께 씀"),
                                          ("std · emc", "이 프로젝트 값을 씀(라이브러리와 1개 다름)")]
    dlg.set_material_choice("std", "rename")
    assert dlg.material_table.texts()[1] == ("std · emc", "emc_2(으)로 가져옴")
    assert dlg.material_choice("std") is row and "25000 → 20000" in row.reason.text()      # 고르기 줄은 그대로 남는다
    dlg.set_material_choice("std", "keep")
    assert "이 프로젝트 값을 씀" in dlg.material_table.texts()[1][1]
    dlg.set_picked("std", False)
    assert dlg.material_choice("std") is None and dlg.table.rowCount() == 2 and not dlg.load_btn.isEnabled()
    dlg.set_picked("std")
    assert dlg.material_choice("std").choice() == "keep"                 # 뺐다 다시 고르면 기본으로
    dlg.set_material_choice("std", "rename")
    assert dlg.submit() and project_of(clash).package("std").layers[1].material == "emc_2"


def test_table_versions_hiding_and_damage(pc):
    a = pc.project("a", PKG, values=VALUES)
    register(a, "pkg_a", "std")
    a.project_service.update_package(replace(PKG, width_mm=3.0))
    register(a, "pkg_a", "std", new=False, note="폭 3 mm")
    register(a, "pkg_a", "bad")
    f = pc.lib / "specimens" / "bad" / "v0001.json"
    f.write_bytes(f.read_bytes()[:-20])
    dlg = sd.SpecimenLoadDialog(a.specimen_library, LABELS, (("pkg", "PKG"),))
    dlg.show()
    t = dlg.table
    r = t.row_of("std")
    assert [t.item(r, c).text() for c in (sd.L_KIND, sd.L_SIZE, sd.L_MATERIALS, sd.L_ORIGIN, sd.L_LOADED)] == [
        "PKG", "14 × 3 × 0.5 · 2층", "die, emc", "등록", ""]
    combo = dlg.version_combo("std")
    assert combo.count() == 2 and "폭 3 mm" in combo.itemText(0) and combo.currentData() == 2
    bad = t.row_of("bad")
    assert t.item(bad, sd.L_ORIGIN).text() == "읽을 수 없음" and not t.item(bad, sd.L_ON).flags() & Qt.ItemIsUserCheckable
    dlg.set_picked("std")
    dlg.set_rev("std", 1)
    assert dlg.submit() and project_of(a).package("std").width_mm == 2.0
    dlg = sd.SpecimenLoadDialog(a.specimen_library, LABELS, (("pkg", "PKG"),))
    dlg.select_recipe("pkg_2layer")
    assert dlg.toggle_hidden() and "pkg_2layer" not in dlg.recipe_ids()
    dlg.hidden_check.setChecked(True)
    assert "pkg_2layer" in dlg.recipe_ids() and dlg.table.item(dlg.table.row_of("std"), sd.L_LOADED).text() == "std"


# ---------------------------------------------------------------- 등록

def test_register_dialog_defaults_and_refusals(pc):
    a = pc.project("a", PKG, values=VALUES)
    dlg = sd.SpecimenRegisterDialog(a.specimen_library, LABELS, "pkg_a", what="PKG")
    assert dlg.is_new and dlg.id_edit.text() == "pkg_a" and dlg.register_btn.isEnabled()
    dlg.set_new("Pkg")
    assert not dlg.register_btn.isEnabled() and "형식" in dlg.message.text()
    dlg.set_new("pkg_2layer")
    assert "이미 있는" in dlg.message.text()
    dlg.set_update("pkg_2layer")                                         # 기본 시편을 내 버전으로 갱신
    assert "v1 → v2" in dlg.update_note.text() and dlg.table.rowCount() > 0
    dlg.set_new("std")
    assert dlg.submit() and dlg.registered.rev == 1
    # 이미 연결된 것은 갱신이 기본이고, 값이 같으면 연결만 한다
    dlg = sd.SpecimenRegisterDialog(a.specimen_library, LABELS, "pkg_a", "std", "PKG")
    assert not dlg.is_new and dlg.target() == "std" and dlg.register_btn.text() == "이 버전에 연결"
    a.project_service.update_baseline({"emc.rho": 2.0e-9})
    dlg.replan()
    assert dlg.table.texts() == [("emc ρ [g/cm³]", "1.9", "2")] and dlg.register_btn.text() == "등록"
    # 그 사이 새 버전이 생기면 창을 닫지 않고 다시 견준다
    register(a, "pkg_a", "std", new=False)
    a.project_service.update_baseline({"emc.rho": 2.1e-9})
    assert dlg.submit() is False and "다시 비교했습니다" in dlg.message.text() and "v2 → v3" in dlg.update_note.text()
    assert dlg.submit() and dlg.registered.rev == 3


# ---------------------------------------------------------------- 새 버전으로 바꾸기

def _two_versions(pc, name: str = "b", **values):  # noqa: ANN001, ANN003, ANN202
    a = pc.project("a", PKG, values=VALUES)
    register(a, "pkg_a", "std")
    b = pc.project(name, values=VALUES)
    load(b, "std")
    a.project_service.update_package(replace(PKG, width_mm=3.0))
    a.project_service.update_baseline({"emc.static_e": 2.2e4})
    register(a, "pkg_a", "std", new=False)
    return b


def test_update_shows_what_changes_and_what_to_confirm_again(pc):
    b = _two_versions(pc)
    b.recipe_links.save_method("bend", replace(BEND_METHOD, applies_to=("std",)))
    assert [r.error for r in b.recipe_links.confirm_combos("bend", "bend_std", ("std",))] == [None]
    page = open_page(b)

    def act(d) -> None:  # noqa: ANN001
        assert d.title.text() == "std — 라이브러리 std v2로 바꾸기" and d.cancel_btn.isDefault()
        assert d.table.texts() == [("폭 W [mm]", "2", "3")]
        assert d.values_check.text() == "재료 초기값도 바꾸기(1개 다름)" and not d.values_check.isChecked()
        assert "bend_std × std" in d.affected_label.text()
        d.values_check.setChecked(True)
        assert d.table.texts()[1] == ("emc E [MPa]", "20000", "22000") and d.shared_label.isHidden()
        assert d.submit()
    run_with(page, act)
    page.library_bar.update_btn.click()
    m = project_of(b)
    assert m.package("std").width_mm == 3.0 and m.baseline.as_dict()["emc.static_e"] == 2.2e4
    assert page.package_editor.width_spin.value() == 3.0 and bar(page)[0] == "라이브러리 std v2"
    text = page.pkg_message.text()
    assert "std v2 값으로 바꿨습니다" in text and "[시험 레시피 확정]을 다시 누르세요" in text


def test_update_asks_about_unsaved_edits_first(pc):
    b = _two_versions(pc)
    page, asked = open_page(b), []
    seen = run_with(page, lambda d: d.submit())
    page.package_editor.length_spin.setValue(15.0)
    page.confirm_switch = lambda t: asked.append(t) or "cancel"
    assert page.update_from_library() is False and asked == ["라이브러리 std v2"] and not seen
    page.confirm_switch = lambda t: "discard"
    assert page.update_from_library() and project_of(b).package("std").length_mm == 14.0
    assert page.package_editor.length_spin.value() == 14.0 and not page.unsaved_package()


def test_imported_package_loads_into_the_import_panel(pc):
    a = pc.project("a")
    a.packages.import_package(synthetic_package_bytes("a"), "imp", name="synthetic_a.k")
    register(a, "imp")
    b = pc.project("b")
    page = open_page(b)
    run_with(page, lambda d: (d.set_picked("imp"), d.submit()))
    assert page.load_from_library() and page.kind_combo.currentData() == "imported"
    assert page.pkg_combo.currentData() == "imp" and bar(page)[0] == "라이브러리 imp v1"
    # 배치를 고치면(바로 저장) 상태 줄도 따라 바뀐다
    page.import_panel.rot_combo.setCurrentIndex(1)
    assert page.import_panel.pending                                     # 잠시 뒤 자동 저장된다: 동작 전에 먼저 저장한다
    run_with(page, lambda d: d.reject())
    assert page.load_from_library() is False and "바뀐 값 1개" in bar(page)[0]
    page.kind_combo.setCurrentIndex(page.kind_combo.findData("layered"))
    assert bar(page)[0] == "라이브러리에서 표준 PKG를 불러올 수 있습니다."      # 화면의 새 적층 PKG는 아직 저장한 적이 없다


# ---------------------------------------------------------------- 배치

def test_bar_keeps_the_first_screen(pc):
    """1280 × 720 첫 화면: 상태 줄이 카드 폭 안에 들고 저장 단추·PKG 고르기와 겹치지 않는다."""
    b = _two_versions(pc)
    page = open_page(b)
    page.window().grab()
    b_ = page.library_bar
    assert all(not x.isHidden() and x.width() >= x.sizeHint().width() for x in b_.buttons())
    assert b_.height() <= 60
    top = b_.mapTo(page, QPoint(0, 0)).y()
    assert page.pkg_save_btn.mapTo(page, QPoint(0, page.pkg_save_btn.height())).y() <= top
    assert top + b_.height() <= page.pkg_combo.mapTo(page, QPoint(0, 0)).y()


def test_every_changed_value_has_a_name(pc):
    """화면에 경로가 그대로 보이는 값이 없다(기본 시편 전부, 블록 PKG, 가져온 PKG)."""
    a = pc.project("a", BLOCKS)
    a.packages.import_package(synthetic_package_bytes("a"), "imp", name="synthetic_a.k")
    packages = [*project_of(a).packages, *(r.specimen.package for r in a.specimen_library.specimens())]
    assert len(packages) == 10
    assert [(p.package_id, path) for p in packages for path in shape_values(p) if find_label(LABELS, path) is None] == []
