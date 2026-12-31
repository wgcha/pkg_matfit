"""단계 27 T2-1 ② 시편 설계 탭(계약 stage27b-coupon-tab §8 ②): [PKG | 테이프 시편] 전환, 테이프 시편 편집기, 재료 표의 점착 요소
열, 시험 화면 목록에서 테이프 시편 제외, 치수 도식. 치수·재료 값은 모두 예시 값이다."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest
from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QFocusEvent
from PySide6.QtWidgets import QApplication

from ap_pkg_matfit.application.project_service import without_package
from ap_pkg_matfit.domain.ball_layer import BALL_ONLY
from ap_pkg_matfit.domain.cohesive import COH_REQUIRED
from ap_pkg_matfit.domain.geometry import is_tape, tape_package
from ap_pkg_matfit.domain.tape_coupon import ARM_DEFAULTS, default_coupon
from ap_pkg_matfit.domain.verify import VerifyStudy, VerifyVariant
from ap_pkg_matfit.ui import help_content
from ap_pkg_matfit.ui.coupon_diagram import DESCRIPTIONS, CouponDiagram
from ap_pkg_matfit.ui.pages.coupon_editor import CHECK_MS
from ap_pkg_matfit.ui.pages.material_cards_page import CardInfo
from ap_pkg_matfit.ui.pages.material_table import C_CARD, C_FAM, COHESIVE_COLUMNS, COLUMNS, PARAMS
from ap_pkg_matfit.ui.pages.verify_plan import V_PKG
from ap_pkg_matfit.ui.variable_diagram import ACCENT, CAPTION_HEIGHT, VariableDiagram
from tests.fixtures.material_card_files import CURVE_E, ERODING_C
from tests.fixtures.package_models import synthetic_package_bytes
from tests.fixtures.specimen_dialogs import cancel_manage, confirm_manage
from tests.fixtures.tape_static import make_tape_project


def _files(root) -> dict[str, bytes]:
    """저장한 파일(잠금 표시 `.runtime`은 시각이 적혀 빼고)."""
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and ".runtime" not in p.parts}


def _coupons(app) -> dict:
    return {p.package_id: p.tape for p in app.project_service.load().packages if is_tape(p)}


def _shown(mt) -> set[str]:
    return {p for i, p in enumerate(PARAMS) if not mt.table.isColumnHidden(2 + i)}


def _buttons(mp) -> dict[str, bool]:
    """PKG·테이프 시편 쪽 단추가 보이는가. 압축 시편 단추(단계 29 C3부터 있음)는 압축 시편이 없는 이 프로젝트들에서 늘 숨는다."""
    shown = {k: b.isVisibleTo(mp) for k, b in mp.side_buttons.items()}
    assert not shown.pop("compression", False)
    return shown


@pytest.fixture
def tape(make_window, project):
    """(앱, 모델 페이지, 편집기, 재료 표): 테이프 쪽에 DCB 시편 `dcb`를 막 만든 상태."""
    app = project.app()
    mp = make_window(app).pages["model"]
    mp.kind_combo.setCurrentIndex(mp.kind_combo.findData("tape"))
    assert mp.coupon_editor.new_coupon() == "dcb"
    return app, mp, mp.coupon_editor, mp.material_table


# ------------------------------------------------------------------------------ PKG만 있는 프로젝트
def test_pkg_only_project_looks_and_saves_as_before(make_window, project):
    app = project.app()
    mp = make_window(app).pages["model"]
    assert _buttons(mp) == {"pkg": False, "tape": False} and mp.card_title.text() == "PKG"
    assert mp.pkg_save_btn.text() == "PKG 저장" and not mp.coupon_editor.isVisibleTo(mp)
    assert mp.pkg_split.widget(1) is mp.pkg_preview
    mt = mp.material_table
    assert _shown(mt) == set(PARAMS) - {*COHESIVE_COLUMNS, *BALL_ONLY} and mt.split.orientation() == Qt.Horizontal
    assert mt.extra_check.text() == "경화식·동적 계수 열 보기" and mt.extra_check.isChecked()
    assert mp.save_package(), mp.pkg_message.text()
    assert mp.pkg_message.text() == "PKG 저장됨 — 3점굽힘·소형충격에서 씁니다."
    saved = _files(project.root)
    text = (project.root / "project.json").read_text(encoding="utf-8")
    assert "coh_" not in text and all("tape" not in p for p in json.loads(text)["packages"])
    # 테이프 쪽을 열어 보기만 하면 아무것도 쓰지 않고, 돌아와 저장해도 바이트까지 같다
    assert mp.show_side("tape") and mp.show_side("pkg")
    assert _files(project.root) == saved
    assert _shown(mt) == set(PARAMS) - {*COHESIVE_COLUMNS, *BALL_ONLY} and mt.split.orientation() == Qt.Horizontal
    assert mp.save_package(), mp.pkg_message.text()
    assert _files(project.root) == saved
    assert _buttons(mp) == {"pkg": False, "tape": False} and mp.card_title.text() == "PKG"


def test_pkg_table_comes_back_as_it_was(make_window, project, pump):
    """테이프 쪽의 열 순서·머리글·폭은 PKG 쪽에 남지 않는다."""
    mp = make_window(project.app()).pages["model"]
    t = mp.material_table.table

    def look():
        pump(lambda: False, 0.2)
        hh = t.horizontalHeader()
        return ([hh.logicalIndex(v) for v in range(hh.count())], [t.horizontalHeaderItem(c).text() for c in range(hh.count())],
                [hh.isSectionHidden(c) for c in range(hh.count())], [hh.sectionSize(c) for c in range(hh.count())], hh.height(),
                [t.item(r, 0).toolTip() for r in range(t.rowCount())])
    before = look()
    assert before[0][:4] == [0, C_FAM, C_CARD, 1]
    assert mp.show_side("tape") and look()[0][:3] == [0, 1, 2] and mp.show_side("pkg")
    assert look() == before


# ------------------------------------------------------------------------------ 만들기·저장·다시 열기
def test_make_save_and_reopen(make_window, project):
    app = project.app()
    mp = make_window(app).pages["model"]
    ce, mt = mp.coupon_editor, mp.material_table
    mp.kind_combo.setCurrentIndex(mp.kind_combo.findData("tape"))              # 단추가 숨은 프로젝트의 입구
    assert mp.kind_combo.currentData() == "layered"                            # 콤보는 앞 값으로 돌아간다
    assert _buttons(mp) == {"pkg": True, "tape": True} and mp.card_title.text() == "시편 설계"
    assert mp.side_buttons["tape"].isChecked() and not mp.pkg_stack.isVisibleTo(mp)
    assert ce.note.text() == "DCB 시편이 없습니다. [새로 만들기]를 누르세요."
    assert not any(w.isEnabled() for w in (*ce.fields.values(), ce.copy_btn, ce.delete_btn, mp.pkg_save_btn))
    ce.new_btn.click()
    assert ce.coupon_id == "dcb" and _coupons(app)["dcb"] == default_coupon("dcb")      # 바로 저장
    # 재료 표: 판(탄성)·테이프(점착 요소) 두 줄과 기본값
    assert mt._rows == [("arm", "elastic"), ("tape", "cohesive")]
    assert _shown(mt) == {"rho", "nu", "static_e", *COH_REQUIRED} and mt.split.orientation() == Qt.Vertical
    mt.extra_check.setChecked(True)
    assert _shown(mt) == {"rho", "nu", "static_e", *COHESIVE_COLUMNS}
    assert float(mt.cell_text("arm", "static_e")) == ARM_DEFAULTS["static_e"] and mt.is_default("arm", "static_e")
    assert mt.cell_text("arm", "coh_t0") == "" and mt.cell_text("tape", "coh_g2c") == ""
    defaults = app.knowledge.coupon_defaults(default_coupon("dcb"))["tape"]
    assert float(mt.cell_text("tape", "coh_t0")) == pytest.approx(defaults["coh_t0"])
    # 치수·재료 이름·재료 값을 고쳐 저장
    ce.length_spin.setValue(160.0)
    ce.width_spin.setValue(20.0)
    ce.crack_spin.setValue(55.0)
    ce.arm_thickness_spin.setValue(4.0)
    ce.tape_thickness_spin.setValue(0.15)
    ce.tape_material_edit.setText("tape_x")
    ce.sync_materials()                                                         # 칸을 떠남
    assert mt._rows == [("arm", "elastic"), ("tape_x", "cohesive")]
    mt.set_value("tape_x", "coh_g2c", "1.5")
    mt.set_value("tape_x", "coh_fg1", "0.2")
    assert mp.save_package() and mp.pkg_message.text() == "시편 저장됨"
    want = replace(default_coupon("dcb"), length_mm=160.0, width_mm=20.0, crack_length_mm=55.0, arm_thickness_mm=4.0,
                   tape_thickness_mm=0.15, tape_material="tape_x")
    base = app.project_service.load().baseline.as_dict()
    assert _coupons(app) == {"dcb": want}
    assert base["tape_x.coh_g2c"] == 1.5 and base["tape_x.coh_fg1"] == 0.2 and base["arm.static_e"] == 7.0e4
    # ENF는 폭·두께·재료 이름을 이어받고 길이·균열은 자기 처음 값
    assert ce.select_kind("enf") and ce.coupon_id == "" and not ce.length_spin.isEnabled()
    assert ce.new_coupon() == "enf"
    enf = _coupons(app)["enf"]
    assert (enf.kind, enf.width_mm, enf.arm_thickness_mm, enf.tape_material) == ("enf", 20.0, 4.0, "tape_x")
    assert (enf.length_mm, enf.crack_length_mm) == (default_coupon("enf").length_mm, default_coupon("enf").crack_length_mm)
    assert mt.cell_text("tape_x", "coh_g2c") == "1.5"                           # 값은 이름으로 함께 쓴다
    # 다시 열기: PKG 쪽부터 보이고 시편은 저장한 그대로
    app2 = project.app()
    mp2 = make_window(app2).pages["model"]
    ce2 = mp2.coupon_editor
    assert _buttons(mp2) == {"pkg": True, "tape": True} and mp2.side_buttons["pkg"].isChecked()
    mp2.side_buttons["tape"].click()
    assert ce2.coupon_id == "dcb" and ce2.coupon() == want and ce2.tape_material_edit.text() == "tape_x"
    assert mp2.material_table.cell_text("tape_x", "coh_g2c") == "1.5" and not mp2.unsaved_package()
    ce2.kind_buttons["enf"].click()
    assert ce2.coupon() == enf
    # DCB 단추로 돌아와도 저장된 시편의 종류는 그대로
    ce2.kind_buttons["dcb"].click()
    assert {k: c.kind for k, c in _coupons(app2).items()} == {"dcb": "dcb", "enf": "enf"}


def test_new_copy_delete_ids(tape):
    app, mp, ce, _mt = tape
    assert ce.new_coupon() == "dcb_2"                                           # 비우면 자동 이름
    for bad, why in (("Bad", "소문자"), ("dcb", "이미 있는 시편"), ("pkg_a", "이미 PKG가 쓰는 ID"), ("x" * 22, "21자")):
        ce.new_id_edit.setText(bad)
        assert ce.new_coupon() is None and why in ce.note.text(), (bad, ce.note.text())
    ce.new_id_edit.setText("dcb_thin")
    ce.tape_thickness_spin.setValue(0.1)
    assert ce.copy_coupon() is None and "먼저 [시편 저장]" in ce.note.text()      # 복사는 저장본 기준
    assert mp.save_package()
    assert ce.copy_coupon() == "dcb_thin" and _coupons(app)["dcb_thin"].tape_thickness_mm == 0.1
    asked = cancel_manage(mp)
    assert not ce.delete_coupon() and asked[0].windowTitle() == "시편 삭제" and len(_coupons(app)) == 3
    # 쓸 수 없는 새 ID(PKG와 겹침 포함)는 편집을 버릴지 묻기 전에 거절한다
    ce.crack_spin.setValue(1.0)
    mp.confirm_switch = lambda _t: pytest.fail("ID를 검사하기 전에 물었다")
    ce.new_id_edit.setText("pkg_a")
    assert ce.new_coupon() is None and "이미 PKG가 쓰는 ID" in ce.note.text() and ce.crack_spin.value() == 1.0
    ce.new_id_edit.clear()
    confirm_manage(mp)
    mp.confirm_switch = lambda _t: "discard"                                    # 저장 안 한 편집은 먼저 묻는다
    ce.crack_spin.setValue(1.0)
    assert ce.delete_coupon() and ce.coupon_id == "dcb" and not mp.unsaved_package()
    assert set(_coupons(app)) == {"dcb", "dcb_2"} and "삭제했습니다" in ce.note.text()


def test_a_coupon_used_by_a_case_is_deleted_only_with_its_cases(make_window, tmp_path):
    """케이스가 쓰는 테이프 시편: 케이스도 함께 지운다고 체크해야 [삭제]가 켜진다. 저장 안 한 편집은 먼저 묻는다."""
    _fx, app = make_tape_project(tmp_path, datasets=False)
    mp = make_window(app).pages["model"]
    mp.sub_tabs.setCurrentIndex(mp.pkg_tab_index)
    mp.show_side("tape")
    ce = mp.coupon_editor
    gone = ce.coupon_id
    cases = app.specimens.usage(gone).cases
    ce.crack_spin.setValue(ce.crack_spin.value() + 1.0)
    mp.confirm_switch = lambda _t: "cancel"
    mp.run_manage_dialog = lambda _dlg: pytest.fail("편집을 어떻게 할지 정하기 전에 삭제 창이 떴다")
    assert not ce.delete_coupon() and mp.unsaved_package() and gone in _coupons(app)
    mp.confirm_switch = lambda _t: "discard"

    def without_cases(dlg) -> None:  # noqa: ANN001
        assert not dlg.ok_btn.isEnabled() and not dlg.submit()
        assert f"케이스 {len(cases)}개" in dlg.cases_check.text() and cases[0] in dlg.cases_note.text()
    mp.run_manage_dialog = without_cases
    assert not ce.delete_coupon() and gone in _coupons(app) and not mp.unsaved_package()
    confirm_manage(mp)
    assert ce.delete_coupon() and gone not in _coupons(app) and ce.coupon_id != gone
    assert not set(cases) & {c.case_id for c in app.project_service.load().cases}
    assert f"케이스 {len(cases)}개도 함께 지웠습니다" in ce.note.text()


# ------------------------------------------------------------------------------ PKG와 재료 이름을 함께 쓸 때
def _ranges(app) -> tuple[dict, list]:
    m = app.project_service.load()
    return m.manual_bounds(), sorted(m.search_limits)


def _set_ranges(app, bounds: dict, limits: list) -> tuple[dict, list]:
    ps = app.project_service
    ps.set_search_bounds([(k, lo, hi) for k, (lo, hi) in {**ps.load().manual_bounds(), **bounds}.items()])
    ps.set_search_limits(limits)
    return _ranges(app)


def test_shared_material_keeps_ranges_of_the_other_side(tape):
    """시편과 PKG가 같은 재료 이름을 쓰면, 한쪽을 저장해도 다른 쪽에만 필요한 키의 탐색 범위·절대 한계가 남는다."""
    app, mp, ce, mt = tape
    ps = app.project_service
    ps.update_package(replace(ps.load().package("pkg_a"), package_id="pkg_t",
                              layers=(replace(ps.load().package("pkg_a").layers[0], material="tape"),)))
    exact = 2222.222222
    ps.update_baseline({"tape.static_e": 2000.0, "tape.dynamic_e": exact, "tape.sigma_y": 30.0, "tape.coh_g2c": 1.5})
    bounds, limits = _set_ranges(app, {"tape.sigma_y": (10.0, 50.0), "tape.coh_t0": (0.3, 0.8), "tape.coh_g2c": (1.0, 3.0)},
                                 [("tape.sigma_y", 1.0, 100.0), ("tape.coh_t0", 0.1, 2.0)])
    mp.reload_project()
    assert mp.save_package(), mp.pkg_message.text()                              # 시편 저장: 소성 키는 PKG가 쓴다
    after, lims = _ranges(app)
    assert {k: after.get(k) for k in bounds} == bounds and lims == limits
    assert ps.load().baseline.as_dict()["tape.dynamic_e"] == exact               # 고치지 않은 값의 자릿수도 그대로
    assert mp.show_side("pkg") and mp.select_package("pkg_t")
    assert mp.save_package(), mp.pkg_message.text()                              # PKG 저장: 점착 요소 키는 시편이 쓴다
    after, lims = _ranges(app)
    assert {k: after.get(k) for k in bounds} == bounds and lims == limits


def test_unshared_material_is_tidied_as_before(make_window, project):
    """다른 PKG·시편이 쓰지 않는 재료는 예전처럼 정리한다: 모델을 탄성으로 바꿔 저장하면 소성 키의 범위·한계가 빠진다."""
    app = project.app()
    ps = app.project_service
    die = ps.load().package("pkg_a").layers[0].material
    ps.update_baseline({f"{die}.sigma_y": 50.0})
    _set_ranges(app, {f"{die}.sigma_y": (20.0, 90.0)}, [(f"{die}.sigma_y", 10.0, 200.0)])
    mp = make_window(app).pages["model"]
    mt = mp.material_table
    assert mp.save_package() and f"{die}.sigma_y" in _ranges(app)[0]
    ps.update_package(replace(ps.load().package("pkg_a"), layers=tuple(
        replace(la, material_model="elastic") if la.material == die else la for la in ps.load().package("pkg_a").layers)))
    mp.reload_project()
    assert dict(mt._rows)[die] == "elastic"
    assert mp.save_package(), mp.pkg_message.text()
    after, lims = _ranges(app)
    assert f"{die}.sigma_y" not in after and lims == []


@pytest.mark.parametrize("panel", ["bend", "chit"])
def test_leftover_targets_do_not_block_the_steps(make_window, project, panel):
    """시험 레시피 파일의 대상에 테이프 시편·지운 시편이 남아 있어도 ③과 대상 표는 화면의 PKG만 센다. 대상을 다시 저장하면
    파일에서도 빠진다."""
    app = project.app()
    for i in ("dcb", "gone"):
        app.project_service.update_package(tape_package(i, default_coupon("dcb")))
    mp = make_window(app).pages["model"]
    p = getattr(mp, panel)
    mid = p.new_method()
    kind = "bend" if panel == "bend" else "rig"
    app.recipe_links.set_applies_to(kind, mid, ["pkg_a", "dcb", "gone"])
    ps = app.project_service
    ps.save(without_package(ps.load(), "gone"))                    # 대상은 그대로 두고 project.json에서만 뺀다
    mp.reload_project()
    assert p.method().applies_to == ("pkg_a",) and set(p._mine()) == {"pkg_a"}
    assert app.recipe_links.confirm_combos(kind, mid, ["pkg_a"])[0].error is None
    mp.reload_project()
    assert "확정 1/1" in p.recipe_combo.currentText()
    p._set_applies(["pkg_a"])
    assert tuple(app.recipe_links.service(kind).applies_to(mid)) == ("pkg_a",)


# ------------------------------------------------------------------------------ 전환(저장·버림·취소)
def test_switch_asks_when_unsaved(tape):
    app, mp, ce, mt = tape
    asked: list[str] = []

    def answer(what: str):
        mp.confirm_switch = lambda target: asked.append(target) or what
    ce.crack_spin.setValue(50.0)
    mt.set_value("tape", "coh_g2c", "2")
    answer("cancel")
    assert not mp.show_side("pkg") and asked == ["PKG"]
    assert mp.side_buttons["tape"].isChecked() and ce.crack_spin.value() == 50.0 and mp.unsaved_package()
    assert not ce.select_kind("enf") and asked[-1] == "ENF" and ce.kind_buttons["dcb"].isChecked()
    answer("discard")
    assert mp.show_side("pkg") and not mp.unsaved_package() and _coupons(app)["dcb"].crack_length_mm == 60.0
    assert mp.show_side("tape") and ce.crack_spin.value() == 60.0 and mt.cell_text("tape", "coh_g2c") == ""
    ce.crack_spin.setValue(50.0)
    answer("save")
    assert mp.show_side("pkg") and _coupons(app)["dcb"].crack_length_mm == 50.0
    # 저장할 수 없는 값이면 저장이 거절되고 테이프 쪽에 남는다
    assert mp.show_side("tape")
    ce.crack_spin.setValue(500.0)
    assert not mp.show_side("pkg") and mp.side_buttons["tape"].isChecked() and "균열" in ce.note.text()
    ce.crack_spin.setValue(50.0)
    # 반대쪽: PKG 편집도 같은 물음
    mp._discard()
    assert mp.show_side("pkg")
    mp.package_editor.length_spin.setValue(20.0)
    answer("cancel")
    asked.clear()
    mp.side_buttons["tape"].click()
    assert asked == ["테이프 시편"] and mp.side_buttons["pkg"].isChecked() and mp.package_editor.length_spin.value() == 20.0
    answer("discard")
    assert mp.show_side("tape") and mp.show_side("pkg") and mp.package_editor.length_spin.value() == 14.0


def test_test_panels_ignore_coupon_edits(tape):
    """① PKG 단계·[미리보기] 전 저장은 PKG 쪽만 본다. 시험 패널에서 오면 PKG 쪽을 연다."""
    app, mp, ce, _mt = tape
    assert mp._pkg_step() == ("done", "저장됨")
    ce.crack_spin.setValue(50.0)
    assert mp.unsaved_package() and mp._pkg_step() == ("done", "저장됨")
    assert mp.bend.new_method() == "bend_std"
    assert mp.bend._prepare("미리보기")
    assert _coupons(app)["dcb"].crack_length_mm == 60.0                          # 시편을 저장하지 않았다
    assert ce.crack_spin.value() == 50.0 and mp.unsaved_package()                # 화면의 편집도 그대로
    assert "시편 편집이 아직 저장되지 않았습니다" in mp.pkg_message.text()
    mp.sub_tabs.setCurrentIndex(mp.bend_tab_index)
    mp.confirm_switch = lambda _t: "discard"
    mp.bend.pkg_tab_requested.emit()
    assert mp.sub_tabs.currentIndex() == mp.pkg_tab_index and mp.side_buttons["pkg"].isChecked()


def test_coupon_removed_outside_drops_the_edit(tape):
    app, mp, ce, _mt = tape
    ce.crack_spin.setValue(50.0)
    app.specimens.delete("dcb")
    mp.reload_project()
    assert ce.coupon_id == "" and not mp.unsaved_package() and "시편이 없습니다" in ce.note.text()


def test_saving_does_not_bring_back_a_removed_coupon(tape):
    app, mp, ce, _mt = tape
    ce.crack_spin.setValue(50.0)
    app.specimens.delete("dcb")                                    # 다른 창·도구에서 지웠다
    assert not mp.save_package() and _coupons(app) == {}
    assert "시편 dcb이(가) 프로젝트에 없습니다" in mp.pkg_message.text() and "[새로 만들기]" in mp.pkg_message.text()
    assert ce.crack_spin.value() == 50.0 and mp.unsaved_package()                # 화면 값은 남는다
    mp.confirm_switch = lambda _t: "discard"
    assert ce.new_coupon() == "dcb" and set(_coupons(app)) == {"dcb"} and mp.save_package()


def test_project_with_only_coupons_opens_tape_side(make_window, project):
    app = project.app()
    m = app.project_service.load()
    app.project_service.save(replace(m, packages=(tape_package("enf_a", default_coupon("enf")),), specimens=(), cases=()))
    mp = make_window(app).pages["model"]
    assert _buttons(mp) == {"pkg": True, "tape": True} and mp.card_title.text() == "시편 설계"
    assert mp.coupon_editor.coupon_id == "enf_a" and mp.coupon_editor.kind_buttons["enf"].isChecked()
    assert mp._pkg_step()[0] == "todo"
    mp.side_buttons["pkg"].click()                                               # PKG를 만들러 갔다 올 수 있다
    assert mp.package_editor.isVisibleTo(mp) and _buttons(mp) == {"pkg": True, "tape": True}
    mp.side_buttons["tape"].click()
    assert mp.coupon_editor.coupon_id == "enf_a"


def test_tape_side_always_has_the_way_back(make_window, project):
    """저장된 PKG도 시편도 없는 프로젝트: 테이프 쪽을 열면 쪽 단추가 보이고, 돌아오면 예전 화면 그대로다."""
    app = project.app()
    app.project_service.save(replace(app.project_service.load(), packages=(), specimens=(), cases=()))
    mp = make_window(app).pages["model"]
    assert _buttons(mp) == {"pkg": False, "tape": False} and mp.card_title.text() == "PKG"
    assert mp.show_side("tape") and _buttons(mp) == {"pkg": True, "tape": True}
    mp.side_buttons["pkg"].click()
    assert _buttons(mp) == {"pkg": False, "tape": False} and mp.package_editor.isVisibleTo(mp)


# ------------------------------------------------------------------------------ 손으로 고친 파일·칸이 줄이는 값
def _patch_file(project, **changes) -> None:
    """project.json의 시편 `dcb`를 바로 고친다(tape=None이면 정보를 지운다)."""
    path = project.root / "project.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    row = next(p for p in doc["packages"] if p["package_id"] == "dcb")
    if changes.get("tape", 0) is None:
        row["tape"] = None
    else:
        row["tape"].update(changes)
    path.write_text(json.dumps(doc), encoding="utf-8")


def test_coupon_without_information_can_be_deleted(make_window, project):
    app = project.app()
    app.project_service.update_package(tape_package("dcb", default_coupon("dcb")))
    _patch_file(project, tape=None)
    mp = make_window(project.app()).pages["model"]
    ce = mp.coupon_editor
    assert mp.show_side("tape")
    for kind in ("dcb", "enf"):                                                  # 종류를 알 수 없어 어느 쪽에서나 보인다
        assert ce.select_kind(kind) and ce.coupon_id == "dcb" and ce.coupon_combo.currentText() == "dcb (정보 없음)"
        assert "시편 dcb에 치수와 재료 정보가 없습니다. [삭제]한 뒤 새로 만드세요." in ce.note.text()
        assert ce.coupon() is None and not mp.save_package()
        assert ce.delete_btn.isEnabled() and ce.coupon_combo.isEnabled()
        assert not any(w.isEnabled() for w in (*ce.fields.values(), ce.copy_btn, mp.pkg_save_btn))
    assert "정보 없음" in mp.coupon_preview.status.text()
    assert ce.copy_coupon() is None and ce.new_coupon() == "enf" and ce.ids("enf") == ["enf", "dcb"]
    assert ce.select_coupon("dcb") and not mp.unsaved_package()
    confirm_manage(mp)
    assert ce.delete_coupon() and set(_coupons(mp._app)) == {"enf"} and ce.coupon_id == "enf"


def test_fields_do_not_change_what_was_not_edited(make_window, project):
    """고치지 않은 칸은 저장값 그대로(칸의 자릿수·최댓값으로 줄이지 않는다), NaN은 새 값을 넣으면 고쳐진다."""
    app = project.app()
    app.project_service.update_package(tape_package("dcb", replace(
        default_coupon("dcb"), length_mm=12000.0, width_mm=25.12345, tape_thickness_mm=0.01234)))
    mp = make_window(app).pages["model"]
    ce = mp.coupon_editor
    assert mp.show_side("tape") and ce.length_spin.value() == 12000.0
    ce.crack_spin.setValue(50.0)
    assert mp.save_package(), mp.pkg_message.text()
    c = _coupons(app)["dcb"]
    assert (c.length_mm, c.width_mm, c.crack_length_mm, c.tape_thickness_mm) == (12000.0, 25.12345, 50.0, 0.01234)
    ce.tape_thickness_spin.setValue(0.0125)                                      # 얇은 테이프: 소수 4자리
    assert mp.save_package() and _coupons(app)["dcb"].tape_thickness_mm == 0.0125
    _patch_file(project, width_mm=float("nan"))
    mp.reload_project()
    assert ce.width_spin.value() == 0.0 and ce.errors and not mp.save_package()
    ce.width_spin.setValue(20.0)
    assert ce.check_now() and mp.save_package() and _coupons(app)["dcb"].width_mm == 20.0


# ------------------------------------------------------------------------------ 재료 이름 바꾸기
def test_renaming_a_material_carries_its_values(tape):
    app, mp, ce, mt = tape
    ps = app.project_service
    ps.set_material_families({"tape": "polymer.psa"})
    ps.update_baseline({"tape.coh_g2c": 1.5})
    _set_ranges(app, {"tape.coh_g2c": (1.0, 3.0)}, [("tape.coh_g2c", 0.5, 9.0)])
    mp.reload_project()
    exact = 0.1234567891
    ps.update_baseline({"tape.coh_g1c": exact})
    mp.reload_project()
    mt.set_value("tape", "coh_t0", "0.7")                                        # 저장 전 편집

    def rename(name: str) -> None:
        ce.tape_material_edit.setText(name)
        ce.tape_material_edit.editingFinished.emit()
    for half in ("", "arm"):                                                     # 고치는 도중에는 표가 그대로
        rename(half)
        assert mt.materials() == ["arm", "tape"] and mt.cell_text("tape", "coh_t0") == "0.7"
    rename("glue")
    assert mt._rows == [("arm", "elastic"), ("glue", "cohesive")]
    assert (mt.cell_text("glue", "coh_t0"), mt.cell_text("glue", "coh_g2c")) == ("0.7", "1.5")
    assert mt.family_of("glue") == "polymer.psa" and mt.is_default("glue", "coh_s0")
    rename("glue_b")                                                             # 다시 바꿔도 따라간다
    mt.set_value("glue_b", "coh_g2c", "")
    rename("tape")                                                               # 처음 이름으로 되돌리면 편집도 함께
    assert mt.cell_text("tape", "coh_t0") == "0.7" and mt.cell_text("tape", "coh_g2c") == ""
    mt.set_value("tape", "coh_g2c", "1.5")
    rename("glue")
    assert mp.save_package(), mp.pkg_message.text()
    base = ps.load().baseline.as_dict()
    assert (base["glue.coh_t0"], base["glue.coh_g2c"], base["glue.coh_g1c"]) == (0.7, 1.5, exact)
    assert "tape.coh_t0" not in base and base["tape.coh_g2c"] == 1.5             # 옛 이름의 저장값은 그대로
    bounds, limits = _ranges(app)
    assert bounds["glue.coh_g2c"] == bounds["tape.coh_g2c"] == (1.0, 3.0)
    assert ("glue.coh_g2c", 0.5, 9.0) in limits and ("tape.coh_g2c", 0.5, 9.0) in limits
    assert {f.material: f.family_id for f in ps.load().material_families} == {"tape": "polymer.psa", "glue": "polymer.psa"}
    # 이미 있는 재료 이름이면 그 재료의 값이 보인다
    mt.set_value("glue", "coh_t0", "0.9")
    ce.arm_material_edit.setText("die")
    ce.arm_material_edit.editingFinished.emit()
    assert float(mt.cell_text("die", "static_e")) == pytest.approx(base["die.static_e"])
    assert mt.cell_text("glue", "coh_t0") == "0.9"
    rename("tape")
    assert mt.cell_text("tape", "coh_g2c") == "1.5" and mt.is_default("tape", "coh_t0")
    # 버리면 저장본으로 돌아가고, 옮긴 값이 남지 않는다
    mp.confirm_switch = lambda _t: "discard"
    assert mp.show_side("pkg") and mp.show_side("tape")
    assert mt.materials() == ["arm", "glue"] and mt.cell_text("glue", "coh_t0") == "0.7" and not mp.unsaved_package()


# ------------------------------------------------------------------------------ 오류·경고
def test_errors_block_save_and_warning_does_not(tape, pump):
    app, mp, ce, _mt = tape
    ce.crack_spin.setValue(160.0)
    assert ce.note.text() != "" and mp.pkg_save_btn.isEnabled()                  # 입력을 멈춘 뒤에 바뀐다
    assert pump(lambda: not mp.pkg_save_btn.isEnabled(), 5 * CHECK_MS / 1000 + 2)
    assert "160 mm는 시편 길이 150 mm보다 짧아야" in ce.note.text() and "오류" in mp.coupon_preview.status.text()
    assert not mp.save_package() and _coupons(app)["dcb"].crack_length_mm == 60.0
    ce.tape_material_edit.setText("arm")
    assert not ce.check_now() and "외 1건" in ce.note.text()                      # 첫 문구 + 남은 수
    ce.tape_material_edit.setText("tape")
    ce.crack_spin.setValue(135.0)
    assert ce.check_now() and mp.pkg_save_btn.isEnabled() and "15 mm로 20 mm보다 짧아" in ce.note.text()
    assert mp.save_package() and _coupons(app)["dcb"].crack_length_mm == 135.0
    text = mp.pkg_message.text()                                                 # 경고 + 비어 있는 파괴에너지 II
    assert text.startswith("시편 저장됨 — 붙은 길이가 15 mm") and "테이프의 파괴에너지 II가 비어 있습니다" in text


def test_tape_material_has_no_card_and_shared_name_is_told(tape):
    app, mp, ce, mt = tape
    btn = mt._card_widgets["tape"][0]
    assert not btn.isEnabled() and "재료카드를 쓸 수 없습니다" in btn.toolTip() and mt._card_widgets["arm"][0].isEnabled()
    clicked = []
    mp.pick_card = lambda *a: clicked.append(a)
    mt._card_cell_clicked(mt.materials().index("tape"))
    assert clicked == []
    ce.arm_material_edit.setText("die")
    ce.check_now()
    assert ce.shared_labels["arm_material"].text() == "PKG pkg_a도 이 재료를 씁니다."
    ce.sync_materials()
    base = app.project_service.load().baseline.as_dict()                         # PKG와 함께 쓰는 값이 보인다
    assert float(mt.cell_text("die", "static_e")) == pytest.approx(base["die.static_e"])


def test_plate_takes_value_card_but_not_raw_card(tape, tmp_path):
    app, mp, _ce, mt = tape
    cards = []
    for name, text in (("e.k", CURVE_E), ("c.k", ERODING_C)):
        (tmp_path / name).write_text(text, encoding="utf-8")
        cards += app.material_cards.commit(tmp_path / name)
    raw, val = (CardInfo.from_entry(c) for c in cards)
    assert (raw.kind, val.kind) == ("raw", "value")
    mp.apply_card("arm", raw)
    assert "원본 카드를 쓸 수 없습니다" in mp.pkg_message.text() and mt.card_of("arm") is None and not mp.unsaved_package()
    mp.apply_card("arm", val)
    assert mt.card_of("arm") is not None and "[시편 저장]을 누르면" in mp.pkg_message.text()
    assert mp.save_package(), mp.pkg_message.text()
    assert app.project_service.load().card_link("arm").kind == "value"


def test_propose_window_uses_coupon_materials(tape):
    """[재료 추천]: 테이프는 이름으로 점접착제 제안이 뜨고 [적용] → [시편 저장]으로 종류가 저장된다. 안내 글도 [시편 저장]."""
    app, mp, _ce, mt = tape
    seen = []

    def run(dlg) -> None:
        seen.append((dlg.proposal("tape").family_id, dlg.head.text()))
        dlg.apply()
    mp.run_propose = run
    mt.propose_btn.click()
    assert seen[0][0] == "polymer.psa" and "[시편 저장]" in seen[0][1] and "PKG 저장" not in seen[0][1]
    assert "적층" not in seen[0][1] and "층 이름" not in seen[0][1]                 # 시편 문장(층·적층 위치 없음)
    assert mt.families()["tape"] == "polymer.psa" and "[시편 저장]을 누르면" in mp.pkg_message.text()
    assert mp.save_package(), mp.pkg_message.text()
    assert {f.material: f.family_id for f in app.project_service.load().material_families}["tape"] == "polymer.psa"


# ------------------------------------------------------------------------------ 시험 화면 목록
def test_test_screens_leave_coupons_out(make_window, project, tmp_path):
    app = project.app()
    win = make_window(app)
    mp = win.pages["model"]
    k = tmp_path / "a.k"
    k.write_bytes(synthetic_package_bytes("a"))
    assert mp.import_panel.import_file(str(k), "pkg_imp")
    app.project_service.update_package(tape_package("dcb", default_coupon("dcb")))
    mp.reload_project()
    want = ["pkg_a", "pkg_imp"]                                                  # 가져온 모델은 그대로 보인다
    assert [mp.pkg_combo.itemData(i) for i in range(mp.pkg_combo.count())] == want
    assert mp.bend.new_method() and mp.chit.applies.packages == want
    assert mp.bend.applies.packages == want
    page = win.pages["stage"]
    page.picker.choose(project.recipe_path)
    dlg = page.picker_dialog(0)
    ids = [dlg.pkg_filter.itemData(i) for i in range(dlg.pkg_filter.count())]
    dlg.close()
    assert "dcb" not in ids and set(want) <= set(ids)
    vp = win.pages["verify_plan"]
    vp._read_project()
    assert [p.package_id for p in vp._pkgs] == want


def test_verify_plan_tells_a_coupon_from_a_missing_package(make_window, project):
    """저장된 가상검증 설계안이 테이프 시편을 가리키면 "없음"이 아니라 쓸 수 없다고 알린다."""
    app = project.app()
    app.project_service.update_package(tape_package("dcb", default_coupon("dcb")))
    case = app.project_service.load().cases[0].case_id
    app.verify.save_study(VerifyStudy(tuple(VerifyVariant(v, v, "pkg_a") for v in ("v1", "v2", "v3")), (case,)))
    path = project.root / "verify" / "study.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    for row, pid in zip(doc["variants"], ("dcb", "gone", "pkg_a")):
        row["package_id"] = pid
    path.write_text(json.dumps(doc), encoding="utf-8")
    vp = make_window(app).pages["verify_plan"]
    vp.reload()
    combos = [vp.variant_table.cellWidget(r, V_PKG) for r in range(3)]
    assert [c.currentText() for c in combos] == ["dcb (테이프 시편: 쓸 수 없음)", "gone (없음)", "pkg_a"]
    assert "테이프 시편이라 가상검증에 쓸 수 없습니다" in combos[0].toolTip() and "없습니다" in combos[1].toolTip()


# ------------------------------------------------------------------------------ 치수 도식·도움말
def _accent(d) -> int:
    img = d.grab().toImage()
    return sum(img.pixelColor(x, y) == ACCENT for x in range(img.width()) for y in range(img.height()))


def test_diagram_highlights_every_field(tape):
    _app, mp, ce, _mt = tape
    d = mp.coupon_preview.diagram
    assert set(DESCRIPTIONS) == set(ce.fields) and len(ce.fields) == 7
    d.set_focus_key("")
    plain = _accent(d)
    for key, w in ce.fields.items():
        QApplication.sendEvent(w, QFocusEvent(QEvent.FocusIn))
        assert d.focus_key == key and d.describe(key) and _accent(d) > plain, key
    # 균열이 길이보다 길어도, 칸이 0이어도 그린다
    for values in ({"length_mm": 100.0, "crack_length_mm": 300.0}, {"length_mm": 0.0, "crack_length_mm": 0.0}, {}):
        d.set_values(values)
        assert not d.grab().isNull()


def test_other_diagrams_keep_their_two_columns(qapp):
    """새 메서드의 기본값 = 예전 자리 식(좌우 반반): 3점굽힘·소형충격 도식의 자리가 그대로다."""
    d = VariableDiagram()
    left, right = d.view_rects(600.0, 300.0)
    assert (left.top(), right.top()) == (22.0, 22.0) and left.height() == right.height() == 300.0 - CAPTION_HEIGHT - 22.0
    assert left.width() == right.width() and left.right() <= 300.0 <= right.left()
    c = CouponDiagram()
    up, down = c.view_rects(600.0, 440.0)
    assert up.bottom() < down.top() and QRectF(0, 0, 600, 440).contains(up.united(down))


def test_new_widgets_and_columns_have_help():
    ids = help_content.items_by_id()
    for name in ("ModelPage.side_buttons.pkg", "ModelPage.side_buttons.tape",
                 *(f"CouponEditor.kind_buttons.{k}" for k in ("dcb", "enf", "dupont")),
                 *(f"CouponEditor.{k}" for k in ("coupon_combo", "new_id_edit", "new_btn", "copy_btn", "rename_btn", "delete_btn",
                                                 "length_spin", "width_spin", "crack_spin", "arm_thickness_spin",
                                                 "arm_material_edit", "tape_thickness_spin", "tape_material_edit"))):
        assert ids[name].text and ids[name].example, name
    cols = ids["MaterialTable.table"].cols
    assert all(h.split(" [")[0] in cols for p, h, _s in COLUMNS if p in COHESIVE_COLUMNS)


# ------------------------------------------------------------------------------ 1280×720
def test_tape_side_fits_1280x720(make_window, project, pump):
    app = project.app()
    win = make_window(app)
    win.resize(1280, 720)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.show_side("tape")
    assert mp.coupon_editor.new_coupon() == "dcb"
    pump(lambda: False, 0.3)
    assert win.minimumSizeHint().width() <= 1280 and win.minimumSizeHint().height() <= 720
    page = mp.sub_tabs.widget(mp.pkg_tab_index)
    assert page.minimumSizeHint().width() <= 1280 - 40
    left, right = mp.pkg_split.sizes()
    assert 0.57 <= left / (left + right) <= 0.63
    # 재료 표: 가로로 밀지 않아도 값 열(파괴에너지 II까지)이 글자가 잘리지 않고 보인다
    mt = mp.material_table
    hh = mt.table.horizontalHeader()
    assert mt.table.horizontalScrollBar().value() == 0 and mt.table.isColumnHidden(1)
    for p in ("rho", "nu", "static_e", *COH_REQUIRED):
        c = 2 + PARAMS.index(p)
        assert 0 <= hh.sectionViewportPosition(c) and (
            hh.sectionViewportPosition(c) + hh.sectionSize(c) <= mt.table.viewport().width()), p
        assert hh.sectionSize(c) >= max(hh.sectionSizeHint(c), mt.table.sizeHintForColumn(c)), p
        assert help_content.caption(mt.table.horizontalHeaderItem(c).text()) in help_content.items_by_id()[
            "MaterialTable.table"].cols, p                                       # 두 줄 머리글에도 설명이 뜬다
    assert mt.table.item(1, 0).toolTip() == "tape · 모델: 점착 요소(cohesive)"
    fam = mt.table.item(1, C_FAM)                                                # 긴 제안 글은 줄이고 말풍선에 전체를
    assert hh.sectionSize(C_FAM) <= 150 and fam.toolTip().startswith(fam.text()) and "확인 필요" in fam.text()
    # 첫 화면에 테이프 줄까지와 그림 전체
    view = win.centralWidget().mapToGlobal(win.centralWidget().rect().bottomLeft()).y()
    for w in (mp.coupon_editor.tape_material_edit, mp.coupon_preview.diagram):
        assert w.mapToGlobal(w.rect().bottomLeft()).y() <= view, w
