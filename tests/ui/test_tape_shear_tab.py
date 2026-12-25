"""2. 모델 › 테이프 고속 전단 탭과 시편 설계의 "창판 벗어남" 칸(계약 stage30-tape-shear §8): 전단용 시편 만들기 → 시험 조건 → 미리보기 →
확정 → 케이스 → 재확정 안내, 노멀 탭과 같은 칸과 순서, 칸 옆의 고칠 값, 도식.

치수·재료 값은 일반 예시값이고 내장 대역 시험기와 Mock 솔버를 쓴다."""
from __future__ import annotations

import re
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QAbstractScrollArea, QLabel

from ap_pkg_matfit.domain.dupont_shear_geometry import MAKE_FRAME
from ap_pkg_matfit.domain.dupont_shear_spec import TapeShearMethod, default_shear_spec
from ap_pkg_matfit.domain.geometry import frame_package
from ap_pkg_matfit.domain.opening import Opening
from ap_pkg_matfit.domain.rig import STANDIN_RIG_ID
from ap_pkg_matfit.domain.tape_frame import new_frame
from ap_pkg_matfit.ui.coupon_diagram import CouponDiagram
from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO
from ap_pkg_matfit.ui.pages.tape_impact_editor import TapeImpactEditor
from ap_pkg_matfit.ui.pages.tape_shear_editor import FIXED, TapeShearEditor
from ap_pkg_matfit.ui.pages.tape_shear_panel import TapeShearPanel
from ap_pkg_matfit.ui.tape_impact_diagram import HOLE_KEYS
from ap_pkg_matfit.ui.tape_shear_diagram import DESCRIPTIONS, TapeShearDiagram
from ap_pkg_matfit.ui.tape_shear_model import place
from tests.fixtures.tape_impact import ImpactProject, make_impact_project, tape_impact_registered
from tests.fixtures.tape_shear import (BASELINE, METHOD, NORMAL_FRAME, SHEAR_A, SHEAR_B, SHEAR_CASES, make_shear_project,
                                       shear_frames, tape_shear_registered)

KEY, SHIFT = "tape_shear", "panel_shift_b_mm"
FRAME = shear_frames()[SHEAR_A]
RECT = Opening("rect", None, 16.0, 14.0, 1.0, 0.5)


@pytest.fixture(scope="module", autouse=True)
def _registered():
    with tape_impact_registered(), tape_shear_registered():
        yield


@pytest.fixture(scope="module")
def made(tmp_path_factory, _registered) -> Path:  # noqa: ANN001
    return make_shear_project(tmp_path_factory.mktemp("shear_tab"))[0].root


def _show(mp, key: str = KEY):  # noqa: ANN001, ANN202
    mp.sub_tabs.setTabVisible(mp.tab_index[key], True)
    mp.sub_tabs.setCurrentIndex(mp.tab_index[key])
    return mp.test_panels[key]


@pytest.fixture
def tab(made, tmp_path, make_window):  # noqa: ANN001, ANN201
    """(앱, 모델 페이지, 패널): 노멀·전단 케이스를 확정까지 마친 프로젝트를 1280×720 창으로 연 상태."""
    root = Path(shutil.copytree(made, tmp_path / "p", ignore=shutil.ignore_patterns(".runtime")))
    app = ImpactProject(root).app()
    win = make_window(app)
    win.resize(1280, 720)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    return app, mp, _show(mp)


@pytest.fixture
def ed(qapp) -> TapeShearEditor:  # noqa: ANN001
    w = TapeShearEditor()
    w.load(TapeShearMethod("m", None, default_shear_spec()))  # type: ignore[arg-type]
    w.set_frame(SHEAR_A, FRAME)
    return w


def _run(tp, pump, act) -> None:  # noqa: ANN001
    assert act() is not False, tp.message.text()
    assert pump(lambda: not tp.task_busy(), 60), tp.message.text()


def _states(tp) -> dict[str, str]:  # noqa: ANN001
    return {k: s.state for k, s in tp._mine().items()}                                              # noqa: SLF001


def _steps(tp) -> list[str]:  # noqa: ANN001
    return list(tp.steps.states)


# ---------------------------------------------------------------- 시편 설계의 칸

def _frame(app, package_id: str):  # noqa: ANN001, ANN202
    return app.project_service.load().package(package_id).frame


def _pick(mp, package_id: str):  # noqa: ANN001, ANN202
    assert mp.show_side("tape")
    ce = mp.coupon_editor
    ce.kind_buttons["dupont"].click()
    assert ce.coupon_id == package_id or ce.select_coupon(package_id) is not False
    assert ce.coupon_id == package_id
    return ce


def test_shift_is_kept_when_a_specimen_is_saved_again(tab, make_window):
    """노멀 시편은 0, 전단 시편은 넣은 값 그대로: 다른 칸만 고쳐 다시 저장해도 남는다."""
    app, mp, _tp = tab
    for package_id, shift in ((NORMAL_FRAME, 0.0), (SHEAR_A, 5.0)):
        before, ce = _frame(app, package_id), _pick(mp, package_id)
        assert ce.fields[SHIFT] is ce.panel_shift_spin and ce.panel_shift_spin.value() == before.panel_shift_b_mm == shift
        ce.fields["panel_thickness_mm"].setValue(2.5)
        assert mp.save_package(), mp.pkg_message.text()
        assert _frame(app, package_id) == replace(before, panel_thickness_mm=2.5)
    ce.panel_shift_spin.setValue(-1.25)                                                       # 아래로도 벗어난다
    assert mp.save_package() and _frame(app, SHEAR_A).panel_shift_b_mm == -1.25
    ce = _pick(make_window(app).pages["model"], SHEAR_A)
    assert ce.panel_shift_spin.value() == -1.25 and ce.package() == frame_package(SHEAR_A, _frame(app, SHEAR_A))


def test_shift_cell_is_named_and_only_for_the_frame(tab):
    _app, mp, _tp = tab
    ce = _pick(mp, SHEAR_A)
    label = next(w for w in ce.findChildren(QLabel) if w.text() == "창판 벗어남(위로) [mm]")
    assert label.isVisibleTo(ce) and ce.panel_shift_spin.toolTip() == "고속 전단에서 창판을 지그 위로 내미는 거리입니다. 노멀 시험은 0입니다."
    assert label.sizeHint().width() <= label.width() or not label.isVisible()
    ce.kind_buttons["dcb"].click()
    assert not label.isVisibleTo(ce) and not ce.panel_shift_spin.isVisibleTo(ce)


def test_specimen_diagram_shows_the_shift(qapp):
    d = CouponDiagram()
    d.resize(444, 440)

    def drawn(shift: float, key: str = ""):  # noqa: ANN202
        d.set_values({k: getattr(FRAME, k) for k in ("tape_a_mm", "tape_b_mm", "tape_width_mm", "tape_thickness_mm", "tape_material",
                                                     "panel_a_mm", "panel_b_mm", "panel_thickness_mm", "panel_material")}
                     | {SHIFT: shift})
        d.set_focus_key(key)
        return d.grab().toImage()
    assert drawn(0.0) != drawn(5.0) != drawn(-3.0) and d.value_text(SHIFT) == "-3 mm"
    assert drawn(5.0) != drawn(5.0, SHIFT) and d.describe(SHIFT).startswith("창판 벗어남:")


# ---------------------------------------------------------------- 만들기에서 케이스까지

def test_from_a_new_specimen_to_a_case(tmp_path, make_window, pump):
    app = ImpactProject(tmp_path / "p").app()
    ps = app.project_service
    ps.init_project("shear_demo", "Shear demo")
    ps.update_baseline(BASELINE, clear=[])
    win = make_window(app)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    tp = _show(mp)
    assert isinstance(tp, TapeShearPanel) and mp.sub_tabs.tabText(mp.tab_index[KEY]) == "테이프 고속 전단"
    tp.show_tab("applies")
    mp.coupon_editor.new_id_edit.setText("frame_s")
    tp.make_frame_btn.click()                                                                # 시편이 없으면 시편 설계로
    assert mp.save_package(), mp.pkg_message.text()
    assert _frame(app, "frame_s") == FRAME
    mp.sub_tabs.setCurrentIndex(mp.tab_index[KEY])
    tp.new_btn.click()
    assert tp.method_id == "tape_shear_std" and tp.method().applies_to == ("frame_s",)
    assert tp.method().rig.rig_id == STANDIN_RIG_ID and tp.method().spec == default_shear_spec()
    ed = tp.method_editor
    ed.fields["tip.diameter_mm"].setValue(16.0)
    ed.fields["tip.cap_radius_mm"].setValue(30.0)
    _run(tp, pump, tp.apply_and_generate)
    assert tp.message.text().startswith("미리보기 완료 · 통과 1/1"), tp.message.text()
    assert {n for n, _c in tp.viewer.canvas.legend} >= {"받침", "듀폰 지그 판", "창판", "테이프", "팁"}
    _run(tp, pump, tp.confirm)
    assert _states(tp) == {"frame_s": "확정"} and _steps(tp) == [DONE] * 3
    tp.show_tab("loads")
    cid = tp.loads.add_load_case()
    case = ps.load().case(cid)
    assert cid == "frame_s" and case.test_id == "tape.shear@1" and case.test_recipe_id == "tape_shear_std--frame_s"
    tip = app.recipe_links.service(KEY).method("tape_shear_std").spec.tip
    assert (tip.diameter_mm, tip.cap_radius_mm) == (16.0, 30.0)
    ed.fields["jig_plate.thickness_mm"].setValue(4.5)                                         # 칸을 바꾸면 다시 확정한다
    _run(tp, pump, tp.apply_and_generate)
    assert _states(tp) == {"frame_s": "재확정 필요"} and _steps(tp)[2] == REDO
    assert tp.notice.isVisibleTo(tp) and "다시 확정 필요" in tp.notice.text()


def test_new_recipe_starts_with_its_own_specimens(tab):
    """전단 탭은 벗어나게 붙인 시편만, 노멀 탭은 벗어나지 않은 시편만 처음에 켠다."""
    _app, mp, tp = tab
    assert tp.method_id == METHOD and set(_states(tp).values()) == {"확정"}
    tp.new_btn.click()
    assert tp.method().applies_to == (SHEAR_A, SHEAR_B)
    normal = _show(mp, "tape_impact")
    normal.new_btn.click()
    assert normal.method().applies_to == (NORMAL_FRAME,)


def test_a_normal_project_is_sent_to_the_specimen_design(tmp_path, make_window, pump):
    """노멀 시편뿐인 프로젝트에서 새 전단 레시피는 아무 시편도 켜지 않고 시편 설계로 보낸다. 노멀 시편이 아니라 전단용 치수의 새 시편이
    저장 전 상태로 열리고, 저장하면 저절로 켜진다. 노멀의 시편과 확정은 그대로다."""
    fx, app = make_impact_project(tmp_path)
    win = make_window(app)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    normal, before = mp.test_panels["tape_impact"], app.project_service.load()
    confirmed = _states(normal)
    assert set(confirmed.values()) == {"확정"}
    tp = _show(mp)
    assert "벗어나지 않은 듀폰 프레임 시편만" in normal.new_btn.toolTip() and "지그 위로 3 mm 이상" in tp.new_btn.toolTip()
    tp.new_btn.click()
    assert tp.message.text().endswith("대상 시편 없음. 먼저 대상 시편을 만들거나 켜세요."), tp.message.text()
    assert tp.method().applies_to == () and MAKE_FRAME in tp.notice.text() and tp.notice.isVisibleTo(tp)
    assert tp.needs_design() and tp._empty_row.isVisibleTo(tp) is False                            # noqa: SLF001 - 시험 조건 탭이 열려 있다
    tp.show_tab("applies")
    assert tp.make_frame_btn.isVisibleTo(tp) and tp.steps.steps[1].text().endswith("전단용 시편 없음")
    tp.make_frame_btn.click()
    ce = mp.coupon_editor
    assert mp.sub_tabs.currentIndex() not in mp.tab_index.values() and ce.isVisibleTo(mp)
    made = "dupont_shear"
    assert (ce.coupon_id, ce.draft) == (made, made) and mp.unsaved_package() and app.project_service.load() == before
    assert mp.save_package(), mp.pkg_message.text()
    assert _frame(app, made) == replace(_frame(app, NORMAL_FRAME), tape_a_mm=23.0, tape_b_mm=23.0, panel_shift_b_mm=5.0)
    assert tp.method().applies_to == (made,) and ce.draft == "" and not mp.unsaved_package()
    assert app.project_service.load().package(NORMAL_FRAME) == before.package(NORMAL_FRAME) and _states(normal) == confirmed
    mp.sub_tabs.setCurrentIndex(mp.tab_index[KEY])
    assert MAKE_FRAME not in tp.notice.text() and not tp.needs_design()
    low, text = tp.method_editor, "창판이 지그 위로 0.5 mm만 나와 팁이 지그 판을 먼저 때릴 수 있습니다"
    low.fields["specimen_offset_b_mm"].setValue(-3.5)
    low.opening.spins["offset_b_mm"].setValue(-3.5)
    assert any(text in m.text() and not m.isHidden() for m in low.messages.values())               # 넣는 즉시 칸 옆에
    _run(tp, pump, tp.apply_and_generate)
    assert text in tp.notice.text() and tp.notice.isVisibleTo(tp)                                  # 확정하기 전에 안내 띠에
    svc = app.recipe_links.service("tape_impact")
    assert all(made not in svc.method(k).applies_to for k in svc.methods())


def test_the_new_specimen_is_only_a_draft_until_saved(tmp_path, make_window):
    """고치던 시편이 있으면 먼저 묻고, 저장하기 전에 버리면 남는 것이 없다. 그사이 다른 곳에서 같은 ID를 만들었으면 덮어쓰지 않는다."""
    _fx, app = make_impact_project(tmp_path)
    ps = app.project_service
    win = make_window(app)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    tp, ce, asked, answer = _show(mp), mp.coupon_editor, [], ["cancel"]
    mp.confirm_switch = lambda target: asked.append(target) or answer[0]
    tp.new_btn.click()
    before = ps.load()
    mp.show_side("tape")
    ce.select_kind("dupont")
    assert ce.coupon_id == NORMAL_FRAME
    ce.fields["tape_a_mm"].setValue(30.0)
    tp.make_frame_btn.click()
    assert asked == ["새 시편"] and (ce.coupon_id, ce.draft, ce.fields["tape_a_mm"].value()) == (NORMAL_FRAME, "", 30.0)
    answer[0] = "discard"
    tp.make_frame_btn.click()
    assert len(asked) == 2 and ce.draft == "dupont_shear" and ce.coupon_combo.currentText() == "dupont_shear (저장 전)"
    ce.fields[SHIFT].setValue(6.0)
    _show(mp)
    tp.make_frame_btn.click()                                                                 # 다시 가도 고치던 새 시편 그대로
    mp.reload_project()
    assert len(asked) == 2 and ce.draft and ce.fields[SHIFT].value() == 6.0
    ce.delete_btn.click()
    assert len(asked) == 3 and ce.draft == "" and ce.coupon_id == NORMAL_FRAME and ps.load() == before
    assert not mp.unsaved_package() and ce.fields["tape_a_mm"].value() == before.package(NORMAL_FRAME).frame.tape_a_mm
    tp.make_frame_btn.click()
    other = frame_package("dupont_shear", replace(FRAME, tape_width_mm=1.5))
    ps.update_package(other)
    assert mp.save_package(), mp.pkg_message.text()
    assert ps.load().package("dupont_shear") == other and _frame(app, "dupont_shear_2").tape_width_mm == 2.0
    assert ce.coupon_id == "dupont_shear_2" and ce.draft == ""


@pytest.fixture
def draft(tmp_path, make_window):  # noqa: ANN001, ANN201
    """(앱, 모델 페이지, 전단 패널): 노멀 프로젝트에서 전단 레시피와 저장 전 새 시편을 연 상태."""
    _fx, app = make_impact_project(tmp_path)
    win = make_window(app)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    tp = _show(mp)
    tp.new_btn.click()
    tp.make_frame_btn.click()
    assert mp.coupon_editor.draft == "dupont_shear" and tp.method().applies_to == ()
    return app, mp, tp


@pytest.mark.parametrize("size", [23.0, 40.0])
def test_other_tabs_do_not_save_the_new_specimen(draft, pump, size):
    """저장 전 새 시편을 둔 채 노멀·전단 탭의 단추를 눌러도 저장하지 않는다(치수가 틀려도 노멀은 막히지 않는다). [시편 저장]을 눌러야
    저장되고 대상으로 켜진다."""
    app, mp, tp = draft
    ce, before = mp.coupon_editor, app.project_service.load()

    def nothing_saved() -> bool:
        now = app.project_service.load()
        return (now.packages, now.baseline) == (before.packages, before.baseline) and tp.method().applies_to == ()
    ce.fields["tape_a_mm"].setValue(size)
    normal = _show(mp, "tape_impact")
    normal.method_editor.fields["tip.initial_gap_mm"].setValue(0.02)
    _run(normal, pump, normal.apply_and_generate)
    assert normal.message.text().startswith("미리보기 완료 · 통과 2/2"), normal.message.text()
    _run(normal, pump, normal.confirm)
    assert _show(mp).apply_and_generate() is False and "대상 시편이 없습니다" in tp.message.text()
    assert nothing_saved()
    assert ce.draft == ce.coupon_id == "dupont_shear" and ce.fields["tape_a_mm"].value() == size
    assert mp.unsaved_package() and normal.steps.steps[1].text().endswith("시편 미저장")                 # 남아 있다는 표시
    ce.fields["tape_a_mm"].setValue(23.0)
    assert mp.save_package(), mp.pkg_message.text()
    assert tp.method().applies_to == ("dupont_shear",) and ce.draft == ""


def test_a_new_specimen_saved_again_after_a_failure_is_switched_on(draft, monkeypatch):
    """시편을 쓴 뒤 재료 값에서 실패하면 새 시편으로 남는다: 그사이 화면을 다시 읽어도, 다시 저장하면 같은 ID로 저장되고 대상으로 켜진다."""
    app, mp, tp = draft
    ps, ce = app.project_service, mp.coupon_editor
    before = ps.load().packages

    def full(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise OSError("디스크가 가득 찼습니다")
    with monkeypatch.context() as patch:
        patch.setattr(type(ps), "update_baseline", full)
        assert not mp.save_package() and "가득" in mp.pkg_message.text()
    assert ce.draft == "dupont_shear" and tp.method().applies_to == ()
    ce.fields[SHIFT].setValue(6.0)
    mp.reload_project()
    assert (ce.coupon_id, ce.fields[SHIFT].value()) == ("dupont_shear", 6.0)
    assert mp.save_package(), mp.pkg_message.text()
    assert tp.method().applies_to == ("dupont_shear",) and ce.draft == "" and _frame(app, "dupont_shear").panel_shift_b_mm == 6.0
    assert ps.load().packages == (*before, ps.load().package("dupont_shear"))


def test_a_support_to_lower_is_told_before_confirming(tab, pump):
    """받침을 벌릴 수 없는 배치: 낮출 높이가 칸 옆에도, 미리보기 뒤의 안내 띠에도 보인다."""
    _app, _mp, tp = tab
    low, text = tp.method_editor, "팁이 받침을 때립니다. 받침 높이를 57 mm 이하로 낮추세요"
    for key, value in (("supports.span_mm", 30.0), ("supports.thickness_mm", 70.0), ("jig_plate.size_a_mm", 25.0),
                       ("tip.diameter_mm", 30.0)):
        low.fields[key].setValue(value)
    low.opening.spins["diameter_mm"].setValue(11.0)
    assert text in low.messages["supports"].text()
    _run(tp, pump, tp.apply_and_generate)
    assert text in tp.notice.text() and tp.notice.isVisibleTo(tp)
    low.fields["supports.thickness_mm"].setValue(57.0)
    _run(tp, pump, tp.apply_and_generate)
    assert tp.message.text().startswith("미리보기 완료 · 통과") and "낮추세요" not in tp.notice.text(), tp.message.text()


def test_shear_tab_fits_a_small_screen(tab, pump):
    _app, mp, tp = tab
    win = mp.window()
    for key in tp.tab_keys():
        tp.show_tab(key)
        pump(lambda: False, 0.2)
        assert win.minimumSizeHint().width() <= 1280 and win.minimumSizeHint().height() <= 720
        wide = [a for a in tp.findChildren(QAbstractScrollArea) if a.isVisible() and a.horizontalScrollBar().maximum() > 0
                and a is not tp.check_table]
        assert not wide, (key, wide)
    tp.show_tab("jig")
    pump(lambda: False, 0.2)
    rects = [QRect(w.mapTo(tp, QPoint(0, 0)), w.size()) for w in (tp.scroll, tp.diagram_box, tp.generate_btn)]
    assert not rects[0].intersects(rects[1]) and not rects[1].intersects(rects[2]) and rects[0].height() >= 200


def test_estimate_line_of_the_shear_load(tab, pump):
    _app, _mp, tp = tab
    tp.show_tab("loads")
    cid = next(iter(SHEAR_CASES))
    tp.loads.select_case(cid)
    assert pump(lambda: tp.estimate_label.text().startswith(f"{cid}: 충격 에너지 400 mJ / 필요한 에너지 "), 5), tp.estimate_label.text()
    assert "ms에 떨어짐" in tp.estimate_label.text()
    tp.loads.table.item(tp.loads.table.currentRow(), tp.loads.col["velocity"]).setText("300")
    assert pump(lambda: "떨어지지 않음" in tp.estimate_label.text(), 5) and tp.estimate_warning.isVisible()
    tp.loads.table.item(tp.loads.table.currentRow(), tp.loads.col["velocity"]).setText("")
    assert pump(lambda: tp.estimate_warning.text() == f"⚠ {cid}: 속도 값을 넣으세요(0보다 큰 숫자)", 5), tp.estimate_warning.text()


# ---------------------------------------------------------------- 지그·치수 폼

def _form(w: TapeImpactEditor) -> list[tuple[str, list[str]]]:
    """(묶음, 보이는 칸들)을 화면의 순서로."""
    return [(part, [key for key, *_ in rows]) for part, (_title, rows) in w.groups.items()]


def test_fields_are_the_normal_ones_in_the_same_order(ed):
    normal = TapeImpactEditor()
    assert [k for k in normal.fields if k not in FIXED] == list(ed.fields) and len(normal.fields) == len(ed.fields) + len(FIXED)
    assert [(part, [k for k in keys if k not in FIXED]) for part, keys in _form(normal)] == _form(ed)
    assert list(ed.opening.spins) == list(normal.opening.spins) and set(ed.opening.shape_buttons) == {"circle", "rect"}
    names = {k: label for _t, rows in ed.groups.values() for k, label, _c in rows}
    old = {k: label for _t, rows in normal.groups.values() for k, label, _c in rows}
    assert {k: v for k, v in names.items() if v != old[k]} == {
        "supports.length_mm": "깊이", "jig_plate.offset_b_mm": "높이 위치", "specimen_offset_b_mm": "높이 위치"}
    assert [names[f"tip.{k}"] for k in ("diameter_mm", "length_mm", "cap_radius_mm")] == ["지름", "길이", "끝 R"]


def test_form_gives_back_the_hidden_values(ed):
    """화면에 없는 네 값과 고치지 않은 값은 읽은 그대로 돌려준다."""
    spec = default_shear_spec()
    spec = replace(spec, supports=replace(spec.supports, thickness_mm=37.12345), jig_plate=replace(spec.jig_plate, opening=RECT))
    method = TapeShearMethod("m", None, spec, applies_to=(SHEAR_A,))  # type: ignore[arg-type]
    ed.load(method)
    assert ed.method() is method and not ed.dirty
    ed.fields["tip.length_mm"].setValue(18.0)
    out = ed.method()
    assert type(out) is TapeShearMethod and out == replace(method, spec=replace(spec, tip=replace(spec.tip, length_mm=18.0)))


@pytest.mark.parametrize("values, key, unit", [
    ({"tip.cap_radius_mm": 10.0}, "tip.cap_radius_mm", "R을"),
    ({"tip.diameter_mm": 3.0, "tip.cap_radius_mm": 3.0}, "tip.cap_radius_mm", "R을"),
    ({"tip.cap_radius_mm": 12.0, "tip.length_mm": 5.0}, "tip.length_mm", "길이를")])
def test_tip_that_can_not_be_meshed_names_the_value_to_use(ed, values, key, unit):
    """메쉬를 만들 수 없는 팁은 팁 칸 아래에 고칠 값을 적고, 그 값을 넣으면 글이 없어진다."""
    note = ed.messages["tip"]
    assert note.isHidden()
    for k, value in values.items():
        ed.fields[k].setValue(value)
    assert note.text().startswith("오류: 팁 ") and not note.isHidden(), note.text()
    found = re.search(rf"{unit} ([\d.]+) mm 이상으로", note.text())
    assert found, note.text()
    ed.fields[key].setValue(float(found.group(1)))
    assert note.isHidden(), note.text()


def test_errors_use_the_names_of_the_cells(ed):
    ed.fields["specimen_offset_b_mm"].setValue(20.0)                                          # 테이프가 지그 판의 위로 나간다
    assert "시편을 붙이는 높이 위치를 줄이세요" in ed.messages["jig_plate"].text()
    ed.fields["specimen_offset_b_mm"].setValue(-6.0)                                          # 창판이 지그 윗변보다 낮다
    assert "지그 판보다 2 mm 낮아 팁이 지그를 때립니다" in ed.messages["specimen"].text()
    assert not any("위치 b" in m.text() for m in ed.messages.values())


def test_bad_tip_leads_to_its_field(tab, pump):
    _app, _mp, tp = tab
    ed = tp.method_editor
    ed.fields["tip.cap_radius_mm"].setValue(10.0)
    tp.generate_btn.click()
    pump(lambda: not tp.task_busy(), 60)
    assert "팁 끝 R" in tp.message.text() and ed.dirty
    tp.show_tab("applies")
    assert tp.goto_issue_field() and tp.tabs.currentIndex() == tp.tab_index("jig")
    assert ed.fields["tip.cap_radius_mm"].lineEdit().selectedText()


# ---------------------------------------------------------------- 도식

def _diagram(ed: TapeShearEditor, frame=FRAME) -> TapeShearDiagram:  # noqa: ANN001
    d = TapeShearDiagram()
    d.show_setup(ed.spec(), frame, ed.values())
    return d


def test_drawing_uses_the_assembled_layout(tab):
    """도식의 배치는 미리보기의 조립과 같다."""
    app, _mp, tp = tab
    spec = default_shear_spec()
    spec = replace(spec, supports=replace(spec.supports, offset_a_mm=1.0),
                   jig_plate=replace(spec.jig_plate, offset_a_mm=0.5, offset_b_mm=1.5, opening=RECT), specimen_offset_a_mm=-0.5,
                   specimen_offset_b_mm=2.0, tip=replace(spec.tip, offset_a_mm=0.25, cap_radius_mm=30.0))
    rig = tp.method().rig
    asm = tp.dupont.build_assembly(rig, app.rigs.get(rig.rig_id).model.parts, FRAME, spec)
    at = place(spec, FRAME)

    def spans(box) -> list[float]:  # noqa: ANN001
        (n0, a0, _b0), (n1, a1, _b1) = box
        return [a0, a1, n0, n1]
    for mine, box in ((at.supports[0], asm.supports[0]), (at.supports[1], asm.supports[1]), (at.plate, asm.plate),
                      (at.tape, asm.tape_outer), (at.inner, asm.tape_inner), (at.panel, asm.panel)):
        assert [*mine.span_a, *mine.span_b] == pytest.approx(spans(box))
    for mine, box in ((at.support_side, asm.supports[0]), (at.plate_side, asm.plate), (at.tape_side, asm.tape_outer),
                      (at.panel_side, asm.panel)):
        assert mine == pytest.approx((box[0][2], box[1][2]))
    assert (at.hole.a, at.hole.b) == pytest.approx(asm.hole_center)
    assert (at.tip_low, at.tip.a, at.cap_radius) == pytest.approx((asm.tip.apex_n, asm.tip.center_a, asm.tip.cap_radius))


def test_diagram_follows_the_tip_and_the_hole(tab, pump):
    _app, mp, tp = tab
    ed, d = tp.method_editor, tp.diagram
    tp.show_tab("jig")
    mp.window().activateWindow()
    ed.fields["tip.diameter_mm"].setValue(14.0)
    ed.fields["tip.length_mm"].setValue(17.0)
    ed.fields["tip.cap_radius_mm"].setValue(9.0)
    assert (d.place.tip.size_a, d.place.tip.size_b, d.place.cap_radius) == (14.0, 17.0, 9.0)
    ed.opening.shape_buttons["rect"].click()
    ed.opening.spins["size_a_mm"].setValue(15.0)
    ed.opening.spins["offset_b_mm"].setValue(0.5)
    assert not d.place.round_hole and (d.place.hole.size_a, d.place.hole.b) == (15.0, d.place.plate.b + 0.5)
    ed.focus_key("tip.cap_radius_mm")
    assert pump(lambda: d.focus_key == "tip.cap_radius_mm", 3)


def test_standing_dimensions(ed):
    at = place(ed.spec(), FRAME)
    assert (at.standout, at.room, at.lever) == pytest.approx((10.5, 15.0, 1.55))
    d = _diagram(ed)
    assert d._standing_texts() == ["지그 위로 10.5 mm", "아래 여유 15 mm"]                      # noqa: SLF001
    low = place(replace(ed.spec(), specimen_offset_b_mm=-14.0), new_frame())
    assert low.standout is not None and low.standout < 0
    assert _diagram(ed, None).place.standout is None
    for height, shift in ((1.0, 0.0), (1.1, -0.1), (0.7, 0.3)):                                  # 계산의 끝자리가 "-0 mm"로 보이지 않는다
        ed.fields["specimen_offset_b_mm"].setValue(height)
        level = _diagram(ed, replace(FRAME, panel_shift_b_mm=shift))
        assert level._standing_texts()[0] == "지그와 같은 높이"                                    # noqa: SLF001


def _red(d: TapeShearDiagram, key: str) -> frozenset[tuple[int, int]]:
    d.set_focus_key(key)
    d.resize(680, 240)
    img = d.grab().toImage()
    return frozenset((x, y) for x in range(0, img.width(), 2) for y in range(0, int(img.height() * 0.8), 2)
                     if (c := img.pixelColor(x, y)).red() - max(c.green(), c.blue()) > 90)


@pytest.mark.parametrize("opening", [None, RECT])
def test_every_field_changes_the_highlight(ed, opening):
    if opening is not None:
        spec = ed.spec()
        ed.load(TapeShearMethod("m", None, replace(                                        # type: ignore[arg-type]
            spec, jig_plate=replace(spec.jig_plate, opening=opening), tip=replace(spec.tip, cap_radius_mm=10.5))))
    d = _diagram(ed)
    keys = [k for k in ed.values() if k in DESCRIPTIONS and not (k in HOLE_KEYS and ed.values()[k] is None)]
    assert set(ed.fields) <= set(DESCRIPTIONS) and not set(FIXED) & set(DESCRIPTIONS)
    assert not _red(d, "")
    marks = {k: _red(d, k) for k in keys}
    assert all(marks.values()), [k for k, m in marks.items() if not m]
    assert all(d.describe(k) and d.value_text(k) for k in keys)


@pytest.mark.parametrize("key", ["", "supports.span_mm", "supports.length_mm", "jig_plate.size_b_mm", "jig_plate.opening.size_b_mm",
                                 "tip.diameter_mm", "tip.cap_radius_mm", "tip.initial_gap_mm", "specimen_offset_b_mm"])
@pytest.mark.parametrize("width", [330, 420])
def test_diagram_stays_inside_its_views(ed, key, width):
    d = _diagram(ed)
    d.set_focus_key(key)
    pm = QPixmap(2 * width + 100, 320)
    pm.fill(Qt.white)
    views = (QRectF(20, 70, width, 150), QRectF(width + 70, 70, width, 150))
    p = QPainter(pm)
    d.paint_views(p, *views)
    p.end()
    img = pm.toImage()
    outside = [(x, y) for x in range(0, img.width(), 2) for y in range(0, 320, 2)
               if not any(r.adjusted(-7, -3, 7, 3).contains(QPointF(x, y)) for r in views) and img.pixelColor(x, y).name() != "#ffffff"]
    assert not outside, (key, outside[:5])
