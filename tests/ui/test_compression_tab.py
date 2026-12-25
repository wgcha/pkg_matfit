"""단계 29 C2 시편 설계 탭의 압축 시편(계약 stage29-compression §9.1): 숨김(압축 시험이 등록되기 전), 들어가는 길, 모양 바꾸기 →
치수 칸, 만들기·저장·복사·삭제·다시 열기, 검사 글과 저장 막기, 재료 표 보기, 치수 도식, 다른 화면 목록, 1280×720.
치수·재료 값은 모두 교과서 예시값(알루미늄)이다. 압축 시험은 등록 고정 장치(`compression`)로 이 시험 동안만 켠다."""
from __future__ import annotations

from dataclasses import replace

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QFocusEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from ap_pkg_matfit.domain.compression_spec import SHAPE_SIZES, SHAPES, CompressionSpecimen, default_specimen
from ap_pkg_matfit.domain.geometry import compression_package, is_compression
from ap_pkg_matfit.domain.hardening import RATE_KEYS, RATE_WHERE
from ap_pkg_matfit.ui import help_content
from ap_pkg_matfit.ui.compression_diagram import DESCRIPTIONS
from ap_pkg_matfit.ui.pages.combo_tabs import package_makeup
from ap_pkg_matfit.ui.pages.compression_editor import KFILE_NOTE, METAL_DEFAULTS
from ap_pkg_matfit.ui.pages.coupon_editor import CHECK_MS
from ap_pkg_matfit.ui.pages.material_propose import C_EVIDENCE, C_LAYERS, SPECIMEN_HEAD_TEXT
from ap_pkg_matfit.ui.pages.material_table import HARDENING, PARAMS
from ap_pkg_matfit.ui.variable_diagram import ACCENT
from tests.fixtures.compression import attach_compression, compression_unregistered

SIZES = ("height_mm", "diameter_mm", "top_diameter_mm", "length_mm", "width_mm")


def _specimens(app) -> dict:
    return {p.package_id: p.compression for p in app.project_service.load().packages if is_compression(p)}


def _shown(mt) -> set[str]:
    return {p for i, p in enumerate(PARAMS) if not mt.table.isColumnHidden(2 + i)}


def _visible_sizes(ce, mp) -> set[str]:
    return {k for k, w in ce.size_fields.items() if w.isVisibleTo(mp)}


def _buttons(mp) -> dict[str, bool]:
    return {k: b.isVisibleTo(mp) for k, b in mp.side_buttons.items()}


@pytest.fixture
def comp(make_window, project, compression):
    """(앱, 모델 페이지, 편집기, 재료 표): 압축 시험을 켠 PKG만 있는 프로젝트의 창, 아직 시편 설계 탭의 PKG 쪽."""
    app = project.app()
    attach_compression(app)
    mp = make_window(app).pages["model"]
    return app, mp, mp.compression_editor, mp.material_table


def _cylinder(comp):
    """압축 쪽에 원기둥 `cyl`을 막 만든 상태."""
    app, mp, ce, mt = comp
    mp.kind_combo.setCurrentIndex(mp.kind_combo.findData("compression"))
    assert ce.new_coupon() == "cyl"
    return app, mp, ce, mt


# ------------------------------------------------------------------------------ 숨김
def test_hidden_when_no_compression_test_is_registered(make_window, project):
    """압축 시험이 등록되지 않은 프로그램(C1·C2만 병합): 압축 시편을 받는 시험이 없으면 단추·콤보 항목·편집기가 없고 화면은
    그대로다. 파일에 압축 시편이 있어도 PKG 목록·3점굽힘·소형충격 대상에 섞이지 않는다. C3부터는 기본 등록이라 잠깐 뺀다."""
    with compression_unregistered():
        app = project.app()
        app.project_service.update_package(compression_package("cyl", default_specimen("cylinder")))
        mp = make_window(app).pages["model"]
    assert mp.compression_editor is None and set(mp.side_buttons) == {"pkg", "tape"}
    assert [mp.kind_combo.itemData(i) for i in range(mp.kind_combo.count())] == ["layered", "imported", "tape"]
    assert _buttons(mp) == {"pkg": False, "tape": False} and mp.card_title.text() == "PKG"
    assert [mp.pkg_combo.itemData(i) for i in range(mp.pkg_combo.count())] == ["pkg_a"]
    assert mp.bend.new_method() and mp.bend.applies.packages == mp.chit.applies.packages == ["pkg_a"]
    assert "압축" not in mp.card_hint.text()


# ------------------------------------------------------------------------------ 들어가는 길·모양
def test_kind_combo_opens_the_compression_side(comp):
    app, mp, ce, mt = comp
    assert _buttons(mp) == {"pkg": False, "tape": False, "compression": False}      # PKG만: 줄이 없다(지금과 같음)
    assert mp.kind_combo.itemText(mp.kind_combo.findData("compression")) == "압축 시편(원기둥·직육면체·원뿔대)"
    mp.kind_combo.setCurrentIndex(mp.kind_combo.findData("compression"))
    assert mp.kind_combo.currentData() == "layered"                                 # 콤보는 앞 값으로 돌아간다
    assert _buttons(mp) == {"pkg": True, "tape": False, "compression": True} and mp.card_title.text() == "시편 설계"
    assert mp.card_hint.text() == "원기둥·직육면체·원뿔대 시편의 치수와 재료를 정합니다."
    assert mp.side_buttons["compression"].isChecked() and not mp.pkg_stack.isVisibleTo(mp)
    assert ce.isVisibleTo(mp) and not mp.coupon_editor.isVisibleTo(mp)
    assert mp.pkg_split.widget(1) is mp.compression_preview and mp.pkg_save_btn.text() == "시편 저장"
    assert ce.note.text() == "압축 시편이 없습니다. 모양을 고르고 [새로 만들기]를 누르세요."
    assert ce.kfile_note.text() == KFILE_NOTE and ce.kfile_note.isVisibleTo(mp)
    assert ce.shape_combo.isEnabled()                                              # 만들 모양은 고를 수 있다
    assert not any(w.isEnabled() for w in (*ce.size_fields.values(), ce.material_edit, ce.copy_btn, ce.delete_btn,
                                           mp.pkg_save_btn))
    ce.shape_combo.setCurrentIndex(ce.shape_combo.findData("box"))                 # 시편이 없으면 편집이 아니다
    assert not mp.unsaved_package() and _visible_sizes(ce, mp) == set(SHAPE_SIZES["box"])
    assert mp.compression_preview.diagram.values["shape"] == "box"
    assert ce.new_coupon() == "box" and _specimens(app) == {"box": default_specimen("box")}
    assert mp.show_side("pkg") and _buttons(mp) == {"pkg": True, "tape": False, "compression": True}
    assert app.project_service.load().package("box") is not None and mp.pkg_combo.findData("box") < 0


def test_shape_switch_shows_its_fields_and_remembers_the_others(comp):
    app, mp, ce, mt = _cylinder(comp)
    assert _visible_sizes(ce, mp) == {"height_mm", "diameter_mm"} and ce.size_labels["diameter_mm"].text() == "지름 D [mm]"
    ce.diameter_spin.setValue(12.0)
    for shape in SHAPES:
        ce.shape_combo.setCurrentIndex(ce.shape_combo.findData(shape))
        assert _visible_sizes(ce, mp) == set(SHAPE_SIZES[shape]), shape
        assert {k for k, lab in ce.size_labels.items() if lab.isVisibleTo(mp)} == set(SHAPE_SIZES[shape])
        assert set(mp.compression_preview.diagram.values) == {"shape", *SHAPE_SIZES[shape], "material"}
    assert ce.size_labels["diameter_mm"].text() == "아랫면 지름 [mm]" and ce.diameter_spin.value() == 12.0
    assert mp.unsaved_package() and mt._rows == [("metal", "plastic")]
    ce.shape_combo.setCurrentIndex(ce.shape_combo.findData("box"))
    ce.length_spin.setValue(12.0)
    ce.width_spin.setValue(8.0)
    assert mp.save_package() and mp.pkg_message.text() == "시편 저장됨"
    # 저장하면 그 모양이 쓰는 칸만 남는다(지름은 처음 값으로)
    assert _specimens(app) == {"cyl": CompressionSpecimen("box", 10.0, length_mm=12.0, width_mm=8.0)}
    ce.shape_combo.setCurrentIndex(ce.shape_combo.findData("cylinder"))
    assert ce.diameter_spin.value() == 10.0 and mp.unsaved_package()               # 저장하면 칸은 저장본(지름은 처음 값)
    mp.confirm_switch = lambda _t: "discard"
    assert mp.show_side("pkg") and mp.show_side("compression")
    assert ce.shape == "box" and ce.length_spin.value() == 12.0 and not mp.unsaved_package()     # 버리면 저장본


# ------------------------------------------------------------------------------ 만들기·저장·복사·삭제·다시 열기
def test_make_save_copy_delete_and_reopen(comp, make_window):
    app, mp, ce, mt = _cylinder(comp)
    assert ce.note.text().startswith("시편 cyl을(를) 만들었습니다.") and mp.pkg_save_btn.isEnabled()
    assert _specimens(app) == {"cyl": default_specimen("cylinder")}
    # 재료 표: 시편 재료 한 줄(탄소성)과 교과서 알루미늄 처음 값
    assert mt._rows == [("metal", "plastic")] and mt.view == "compression"
    assert float(mt.cell_text("metal", "static_e")) == METAL_DEFAULTS["static_e"] and mt.is_default("metal", "sigma_y")
    ce.height_spin.setValue(15.0)
    ce.diameter_spin.setValue(10.0)
    ce.material_edit.setText("al")
    ce.sync_materials()                                                            # 칸을 떠남
    assert mt._rows == [("al", "plastic")] and float(mt.cell_text("al", "sigma_y")) == 250.0
    mt.set_value("al", "sigma_y", "240")
    assert mp.save_package() and mp.pkg_message.text() == "시편 저장됨"
    base = app.project_service.load().baseline.as_dict()
    assert _specimens(app) == {"cyl": CompressionSpecimen("cylinder", 15.0, 10.0, material="al")}
    assert base["al.sigma_y"] == 240.0 and base["al.static_e"] == 7.0e4 and "metal.static_e" not in base
    # 복사·새로 만들기는 재료 이름을 이어받고, 함께 쓰는 시편을 알린다
    assert ce.copy_coupon() == "cyl_2" and ce.coupon_id == "cyl_2"
    assert ce.note.text() == "시편 복사: cyl → cyl_2(저장됨)."
    assert ce.shared_label.text() == "시편 cyl도 이 재료를 씁니다."
    ce.new_id_edit.setText("cyl_3")
    assert ce.new_coupon() == "cyl_3" and _specimens(app)["cyl_3"].material == "al"
    assert [ce.coupon_combo.itemData(i) for i in range(ce.coupon_combo.count())] == ["cyl", "cyl_2", "cyl_3"]
    # 삭제: 확인창 → 지움(재료 값은 남는다). 취소하면 그대로
    ce.confirm_delete = lambda _text: False
    assert not ce.delete_coupon() and "cyl_3" in _specimens(app)
    ce.confirm_delete = lambda _text: True
    assert ce.delete_coupon() and ce.note.text() == "시편 cyl_3을(를) 삭제했습니다."
    assert set(_specimens(app)) == {"cyl", "cyl_2"} and ce.coupon_id == "cyl"
    assert app.project_service.load().baseline.as_dict()["al.sigma_y"] == 240.0
    # 압축 시험 레시피가 대상으로 켠 시편은 서비스가 거절한다(글을 그대로 보인다)
    svc = attach_compression(app)
    svc.save_method(svc.new_method("comp_std", ("cyl",)))
    mp.reload_project()
    assert not ce.delete_coupon() and "대상으로 켠 시험 레시피가 있어 지울 수 없습니다" in ce.note.text()
    assert "cyl" in _specimens(app)
    # 다시 열기: 시편만 바뀐 프로젝트가 아니므로 PKG 쪽부터, 압축 쪽은 첫 시편
    mp2 = make_window(app).pages["model"]
    assert mp2._side == "pkg" and _buttons(mp2) == {"pkg": True, "tape": False, "compression": True}
    assert mp2.show_side("compression")
    ce2 = mp2.compression_editor
    assert ce2.coupon_id == "cyl" and ce2.height_spin.value() == 15.0 and ce2.material_edit.text() == "al"
    assert float(mp2.material_table.cell_text("al", "sigma_y")) == 240.0


def test_a_specimen_in_use_is_refused_before_any_question(comp):
    """시험 레시피가 대상으로 켠 시편: '삭제할까요?'·저장 여부를 묻기 전에 서비스와 같은 검사(`check_delete_package`)로 거절한다."""
    app, mp, ce, _mt = _cylinder(comp)
    svc = attach_compression(app)
    svc.save_method(svc.new_method("comp_std", ("cyl",)))
    mp.reload_project()
    ce.height_spin.setValue(16.0)                                                  # 저장 안 한 편집도 그대로 둔다
    ce.confirm_delete = lambda _t: pytest.fail("지울 수 없는 시편인데 '삭제할까요?'를 물었다")
    mp.confirm_switch = lambda _t: pytest.fail("지울 수 없는 시편인데 편집을 저장할지 물었다")
    assert not ce.delete_coupon()
    assert ce.note.text().startswith("입력 오류: 시편 cyl를 대상으로 켠 시험 레시피가 있어 지울 수 없습니다: comp_std. 압축 탭")
    assert ce.height_spin.value() == 16.0 and mp.unsaved_package() and "cyl" in _specimens(app)
    assert mp.save_package()


def test_propose_reads_typed_values_before_saving_and_speaks_of_the_specimen(comp):
    """[재료 추천]: 보인 처음 값과 같은 값을 쳐 넣어도 입력한 값이라 저장 전에도 값 근거다. 창 글은 시편 말(층·적층 없음)이고
    층 이름 칸은 숨긴다. 읽기만 한다 — [닫기]면 저장 파일·표가 그대로."""
    app, mp, _ce, mt = _cylinder(comp)
    r, c = mt._rows.index(("metal", "plastic")), 2 + PARAMS.index("rho")
    it = mt.table.item(r, c)
    assert mt.is_default("metal", "rho") and "metal.rho" not in mt.entered_values()
    mt.table.setCurrentItem(it)
    mt.table.editItem(it)
    editor = mt.table.indexWidget(mt.table.indexFromItem(it))
    assert isinstance(editor, QLineEdit)
    editor.setText(it.text())                                                      # 보인 처음 값 그대로 친다
    QTest.keyClick(editor, Qt.Key_Return)
    QApplication.processEvents()                                                   # 표 대리자는 커밋을 이벤트로 미룬다
    assert not mt.is_default("metal", "rho") and "metal.rho" in mt.entered_values()
    disk, table = app.project_service.manifest_hash(), mt.values()
    seen = []

    def run(dlg) -> None:
        seen.append((dlg.head.text(), dlg.table.isColumnHidden(C_LAYERS), dlg.table.item(0, C_EVIDENCE).text()))
    mp.run_propose = run
    mt.propose_btn.click()
    head, layers_hidden, evidence = seen[0]
    assert head == SPECIMEN_HEAD_TEXT.replace("PKG 저장", "시편 저장")
    assert "층" not in head and "적층" not in head and layers_hidden
    assert "값 1/1" in evidence                                                    # 저장 전 입력 값이 근거다
    assert app.project_service.manifest_hash() == disk and mt.values() == table     # 닫으면 아무것도 안 바뀐다


def test_project_with_only_compression_specimens_opens_their_side(make_window, project, compression):
    app = project.app()
    attach_compression(app)
    m = app.project_service.load()
    app.project_service.save(replace(m, packages=(compression_package("fru", CompressionSpecimen("frustum", 10.0, 10.0, 14.0)),),
                                     specimens=(), cases=()))
    mp = make_window(app).pages["model"]
    assert mp._side == "compression" and mp.compression_editor.coupon_id == "fru"
    assert mp.compression_editor.shape == "frustum" and mp.compression_editor.top_diameter_spin.value() == 14.0
    assert _buttons(mp) == {"pkg": True, "tape": False, "compression": True}


def test_leaving_unsaved_edits_asks_and_follows_the_answer(comp):
    app, mp, ce, _mt = _cylinder(comp)
    ce.height_spin.setValue(18.0)
    asked = []
    mp.confirm_switch = lambda target: asked.append(target) or "cancel"
    assert not mp.show_side("pkg") and mp._side == "compression" and ce.height_spin.value() == 18.0
    mp.confirm_switch = lambda target: asked.append(target) or "discard"
    assert mp.show_side("pkg") and _specimens(app)["cyl"].height_mm == 10.0
    assert mp.show_side("compression") and ce.height_spin.value() == 10.0 and not mp.unsaved_package()
    ce.height_spin.setValue(18.0)
    mp.confirm_switch = lambda target: asked.append(target) or "save"
    assert mp.show_side("pkg") and _specimens(app)["cyl"].height_mm == 18.0
    assert asked == ["PKG", "PKG", "PKG"]
    # 모양만 바꾼 뒤 [새로 만들기]도 묻는다(버리면 연 시편은 그대로, 새 시편은 고른 모양)
    assert mp.show_side("compression")
    ce.shape_combo.setCurrentIndex(ce.shape_combo.findData("frustum"))
    mp.confirm_switch = lambda target: asked.append(target) or "discard"
    assert ce.new_coupon() == "frustum" and asked[-1] == "새 시편"
    assert _specimens(app)["cyl"].shape == "cylinder" and _specimens(app)["frustum"] == default_specimen("frustum")


# ------------------------------------------------------------------------------ 검사
def test_errors_block_save_and_warnings_do_not(comp, pump):
    app, mp, ce, _mt = _cylinder(comp)
    ce.height_spin.setValue(0.0)
    assert pump(lambda: not mp.pkg_save_btn.isEnabled(), 5 * CHECK_MS / 1000 + 2)    # 입력을 멈춘 뒤에 바뀐다
    assert "높이 값은 0보다 큰 수여야" in ce.note.text() and "오류" in mp.compression_preview.status.text()
    assert not mp.save_package() and _specimens(app)["cyl"].height_mm == 10.0
    ce.material_edit.setText("Al!")
    assert not ce.check_now() and "외 1건" in ce.note.text()                          # 첫 문구 + 남은 수
    ce.material_edit.setText("metal")
    ce.height_spin.setValue(25.0)                                                    # 높이/지름 2.5: 저장은 되고 경고
    assert ce.check_now() and mp.pkg_save_btn.isEnabled() and "좌굴" in ce.note.text()
    assert mp.save_package() and mp.pkg_message.text().startswith("시편 저장됨 — 높이가 지름의 2배를 넘으면")
    # 원뿔대: 작은 지름이 큰 지름의 0.1배보다 작으면 오류, 같으면 경고, 윗면이 넓은 것은 그대로 저장
    ce.shape_combo.setCurrentIndex(ce.shape_combo.findData("frustum"))
    ce.height_spin.setValue(10.0)
    ce.top_diameter_spin.setValue(0.5)
    assert not ce.check_now() and "한쪽 지름이 너무 작아" in ce.note.text()
    ce.top_diameter_spin.setValue(10.0)
    assert ce.check_now() and "원기둥을 고르세요" in ce.note.text()
    ce.top_diameter_spin.setValue(14.0)
    assert ce.check_now() and ce.note.text() == "" and mp.save_package()
    assert _specimens(app)["cyl"] == CompressionSpecimen("frustum", 10.0, 10.0, 14.0)


# ------------------------------------------------------------------------------ 재료 표·도식·다른 화면
def test_material_table_view_and_back_to_pkg(comp):
    _app, mp, _ce, mt = _cylinder(comp)
    assert _shown(mt) == {"rho", "nu", "static_e", "sigma_y", "etan"} and mt.table.isColumnHidden(1)
    assert mt.extra_check.text() == "경화식·동적 계수 열 보기" and not mt.extra_check.isChecked()
    mt.extra_check.setChecked(True)
    assert _shown(mt) == {"rho", "nu", "static_e", "sigma_y", "etan", "dynamic_e", "cs_c", "cs_p", *HARDENING}
    assert mt.note.text().startswith("칸을 두 번 눌러 초기값(기준값)을 고치고 [시편 저장]을 누르면")
    assert mt.table.item(0, 0).toolTip() == "metal · 모델: 탄소성"
    assert mp.show_side("pkg") and mt.view == "pkg" and not mt.table.isColumnHidden(1)
    assert "tens_stress" in _shown(mt)
    assert mp.show_side("compression") and mt.extra_check.isChecked()               # 보기마다 기억한다


def test_rate_term_columns_are_where_the_guidance_points(comp):
    """QA 3: 4번 검사 글·[재료 추천]이 속도 항 C·p 시작값을 넣으라는 곳(`RATE_WHERE`)이 압축 보기의 재료 표·탐색 범위 표에 있다.
    비우면 기준값에 없고(카드 C·P는 0 그대로), 하나만 넣으면 저장하지 않고, 둘 다 넣으면 기준값·탐색 범위에 들어간다."""
    app, mp, _ce, mt = _cylinder(comp)
    mt.extra_check.setChecked(True)
    heads = [mt.table.horizontalHeaderItem(2 + PARAMS.index(p)).text() for p in RATE_KEYS]
    assert heads == ["속도 항 C\n[1/s]", "속도 항 p"] and "속도 항 C·p" in RATE_WHERE and mt.extra_check.text() in RATE_WHERE
    assert "속도 항 C·p에 시작값을 둘 다" in mt.note.text()
    assert mp.save_package()
    assert not {"metal.cs_c", "metal.cs_p"} & set(app.project_service.load().baseline.as_dict())
    assert "metal.cs_c" not in mt._bound_keys
    mt.set_value("metal", "cs_c", "1.3e6")
    assert not mp.save_package() and "metal 속도 항: C와 p는 함께 넣어야 합니다" in mp.pkg_message.text()
    mt.set_value("metal", "cs_p", "4")
    assert {"metal.cs_c", "metal.cs_p"} <= set(mt._bound_keys)
    r = mt._bound_keys.index("metal.cs_c")
    assert mt.bounds.item(r, 0).text() == "metal 속도 항 C [1/s]" and mt.bounds.item(r, 1).text() == "1.3e+06"
    assert mp.save_package(), mp.pkg_message.text()
    base = app.project_service.load().baseline.as_dict()
    assert (base["metal.cs_c"], base["metal.cs_p"]) == (1.3e6, 4.0)


def test_diagram_highlights_every_field_of_each_shape(comp):
    _app, mp, ce, _mt = _cylinder(comp)
    d = mp.compression_preview.diagram

    def accent() -> int:
        img = d.grab().toImage()
        return sum(img.pixelColor(x, y) == ACCENT for x in range(0, img.width(), 2) for y in range(0, img.height(), 2))
    assert set(DESCRIPTIONS) == set(ce.fields)
    for shape in SHAPES:
        ce.shape_combo.setCurrentIndex(ce.shape_combo.findData(shape))
        QApplication.sendEvent(ce.material_edit, QFocusEvent(QEvent.FocusOut))
        d.set_focus_key("")
        plain = accent()
        for key in SHAPE_SIZES[shape]:
            QApplication.sendEvent(ce.size_fields[key], QFocusEvent(QEvent.FocusIn))
            assert d.focus_key == key and d.describe(key) and accent() > plain, (shape, key)
        QApplication.sendEvent(ce.shape_combo, QFocusEvent(QEvent.FocusIn))
        assert d.focus_key == "shape" and d.value_text("shape").startswith(("원기둥", "직육면체", "원뿔대"))
    assert d.describe("diameter_mm").startswith("아랫면 지름")                       # 원뿔대의 지름은 아랫면
    QApplication.sendEvent(ce.top_diameter_spin, QFocusEvent(QEvent.FocusIn))
    ce.shape_combo.setCurrentIndex(ce.shape_combo.findData("box"))                 # 없는 칸의 강조는 지운다
    assert d.focus_key == ""
    for changes in ({"height_mm": 0.0}, {"height_mm": 900.0, "length_mm": 0.5}, {"width_mm": float("nan")}):
        d.set_values({**d.values, **changes})                                      # 틀린 값도 그린다
        assert not d.grab().isNull()


def test_other_lists_show_the_shape(comp):
    app, mp, ce, _mt = _cylinder(comp)
    assert package_makeup(app.project_service.load().package("cyl")) == "원기둥"
    assert package_makeup(compression_package("f", default_specimen("frustum"))) == "원뿔대"
    assert mp.bend.new_method() and mp.bend.applies.packages == mp.chit.applies.packages == ["pkg_a"]
    assert [mp.pkg_combo.itemData(i) for i in range(mp.pkg_combo.count())] == ["pkg_a"]


def test_new_widgets_have_help():
    ids = help_content.items_by_id()
    for name in ("ModelPage.side_buttons.compression",
                 *(f"CompressionEditor.{k}" for k in ("coupon_combo", "new_id_edit", "new_btn", "copy_btn", "delete_btn",
                                                      "shape_combo", "height_spin", "diameter_spin", "top_diameter_spin",
                                                      "length_spin", "width_spin", "material_edit"))):
        assert ids[name].text and ids[name].example, name


def test_every_compression_widget_has_help(comp):
    """도움말 시험(test_help)은 압축 시험이 없는 창을 본다: 압축 쪽 위젯의 설명은 여기서 확인한다."""
    from PySide6.QtWidgets import QAbstractButton, QAbstractSpinBox, QComboBox, QLineEdit, QWidget

    from ap_pkg_matfit.ui import help_tips
    _app, mp, ce, _mt = comp
    widgets = [w for w in ce.findChildren(QWidget) if isinstance(w, (QAbstractButton, QComboBox, QLineEdit, QAbstractSpinBox))
               and not isinstance(w.parentWidget(), (QAbstractSpinBox, QComboBox))]
    assert len(widgets) == 12
    assert [w for w in (*widgets, mp.side_buttons["compression"]) if help_tips.item_for(w) is None] == []


# ------------------------------------------------------------------------------ 1280×720
@pytest.mark.parametrize("shape", SHAPES)
def test_fits_1280x720(comp, pump, shape):
    _app, mp, ce, mt = comp
    win = mp.window()
    win.resize(1280, 720)
    win.tabs.setCurrentWidget(mp)
    mp.show_side("compression")
    ce.shape_combo.setCurrentIndex(ce.shape_combo.findData(shape))
    assert ce.new_coupon()
    pump(lambda: False, 0.3)
    assert win.minimumSizeHint().width() <= 1280 and win.minimumSizeHint().height() <= 720
    page = mp.sub_tabs.widget(mp.pkg_tab_index)
    assert page.minimumSizeHint().width() <= 1280 - 40
    left, right = mp.pkg_split.sizes()
    assert 0.57 <= left / (left + right) <= 0.63
    # 첫 화면에 모든 칸과 .k 안내, 그림 전체
    view = win.centralWidget().mapToGlobal(win.centralWidget().rect().bottomRight())
    for w in (*(ce.fields[k] for k in ce.shown_keys), ce.kfile_note, mp.compression_preview.diagram):
        at = w.mapToGlobal(w.rect().bottomRight())
        assert w.isVisible() and at.x() <= view.x() and at.y() <= view.y(), w
    # 재료 표: 가로로 밀지 않아도 값 열이 글자가 잘리지 않고 보인다(테이프 시편과 같은 기준)
    hh = mt.table.horizontalHeader()
    assert mt.table.horizontalScrollBar().value() == 0
    for p in ("rho", "nu", "static_e", "sigma_y", "etan"):
        c = 2 + PARAMS.index(p)
        assert 0 <= hh.sectionViewportPosition(c) and (
            hh.sectionViewportPosition(c) + hh.sectionSize(c) <= mt.table.viewport().width()), p
        assert hh.sectionSize(c) >= max(hh.sectionSizeHint(c), mt.table.sizeHintForColumn(c)), p
