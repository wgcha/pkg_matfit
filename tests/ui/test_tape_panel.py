"""2. 모델 › 테이프 정적 탭(계약 stage27c-tape-tab §7): 지그 폼·도식·미리보기·확정, 시편 설계 탭과 오가기, PKG 화면 불변.

치수·재료 값은 일반 예시값이고 솔버는 Mock이다. 프로젝트는 템플릿 `tape_static`(시편 2개·확정된 시험 레시피·케이스)을 복사해 쓴다."""
from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QAbstractScrollArea, QLabel, QListWidget, QTableWidget

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.tape_static import TapeStaticJig, jig_issues
from ap_pkg_matfit.ui.pages import recipe_library_dialogs as rd
from ap_pkg_matfit.ui.pages.combo_tabs import A_PKG, A_PREVIEW
from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO, TODO
from ap_pkg_matfit.ui.pages.tape_jig_editor import HINGE_NOTE, TapeJigEditor
from ap_pkg_matfit.ui.pages.tape_panel import EMPTY_TEXT, LOAD_HINT, TapePanel
from ap_pkg_matfit.ui.tape_jig_diagram import PLAN_KEYS, TapeJigDiagram
from tests.fixtures.make_project import FakeClock, Sleeper
from tests.fixtures.tape_static import BASELINE, add_line_dataset

SPAN, BLOCK = "enf.span_mm", "dcb.block_length_mm"


@pytest.fixture(scope="module")
def made(tmp_path_factory) -> Path:  # noqa: ANN001
    root = tmp_path_factory.mktemp("tape_tab") / "p"
    app = _open(root)
    pt.create_project(app.project_service, "tape_static", "demo", "Demo", "mock_test", links=app.recipe_links)
    return root


def _open(root: Path):  # noqa: ANN202
    return build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))


@pytest.fixture
def tape(made, tmp_path, make_window):  # noqa: ANN001, ANN201
    """(앱, 모델 페이지, 테이프 패널): 템플릿 프로젝트를 1280×720 창으로 연 상태."""
    app = _open(Path(shutil.copytree(made, tmp_path / "p", ignore=shutil.ignore_patterns(".runtime"))))
    win = make_window(app)
    win.resize(1280, 720)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.tab_index["tape"])
    return app, mp, mp.test_panels["tape"]


def _run(tp: TapePanel, pump, act) -> None:  # noqa: ANN001
    assert act(), tp.message.text()
    assert pump(lambda: not tp.task_busy(), 60), tp.message.text()


def _steps(tp: TapePanel) -> list[tuple[str, str]]:
    return [(state, badge.text().partition(": ")[2]) for state, badge in zip(tp.steps.states, tp.steps.steps)]


def _states(tp: TapePanel) -> dict[str, str]:
    return {k: s.state for k, s in tp._mine().items()}                                              # noqa: SLF001


def _checks(tp: TapePanel) -> list[tuple[str, str]]:
    t = tp.check_table
    return [(t.item(r, 0).text(), t.item(r, 1).text()) for r in range(t.rowCount())]


def _texts(w) -> str:  # noqa: ANN001
    """창에 보이는 글(이름표·표 머리글·칸·목록)."""
    out = [x.text() for x in w.findChildren(QLabel)]
    for t in w.findChildren(QTableWidget):
        out += [t.horizontalHeaderItem(c).text() for c in range(t.columnCount()) if t.horizontalHeaderItem(c)]
        out += [t.item(r, c).text() for r in range(t.rowCount()) for c in range(t.columnCount()) if t.item(r, c)]
    for lst in w.findChildren(QListWidget):
        out += [lst.item(i).text() for i in range(lst.count())]
    return "\n".join(out)


def _overlaps(tp: TapePanel, *more) -> list[str]:  # noqa: ANN002
    """왼쪽 카드에서 도식·실행 단추(와 more)의 자리가 서로 겹치면 그 이름들."""
    rects = [(type(w).__name__, QRect(w.mapTo(tp, QPoint(0, 0)), w.size())) for w in (tp.diagram_box, tp.generate_btn, *more)]
    return [f"{a} × {b}" for i, (a, ra) in enumerate(rects) for b, rb in rects[i + 1:] if ra.intersects(rb)]


# ---------------------------------------------------------------- 화면

def test_opens_with_four_tabs_and_fits_a_small_screen(tape, qapp, pump):
    _app, mp, tp = tape
    assert isinstance(tp, TapePanel) and tp.method_id == "tape_std"
    assert [tp.tabs.tabText(i) for i in range(tp.tabs.count())] == ["지그·치수", "케이스별 하중", "대상 시편", "시편별 확정 현황"]
    assert _steps(tp) == [(DONE, "저장됨"), (DONE, "통과 2/2"), (DONE, "확정 2/2")]
    win = mp.window()
    for key in tp.tab_keys():
        tp.show_tab(key)
        pump(lambda: False, 0.2)
        assert win.minimumSizeHint().width() <= 1280 and win.minimumSizeHint().height() <= 720
        wide = [a for a in tp.findChildren(QAbstractScrollArea) if a.isVisible() and a.horizontalScrollBar().maximum() > 0]
        assert not wide, (key, wide)
    tp.show_tab("jig")
    pump(lambda: False, 0.2)
    assert not _overlaps(tp) and tp.scroll.viewport().height() >= 200                       # 지그 칸 5줄과 도식이 겹치지 않고 보인다
    # 하중 표: 충격체가 없어 질량 열이 없고, 속도는 자동 계산이라 한꺼번에 바꾸기에 없다
    loads = tp.loads
    assert loads.table.isColumnHidden(loads.col["mass"])
    assert [loads.bulk_key.itemData(i) for i in range(loads.bulk_key.count())] == ["end_time", "dt2ms"]


def test_preview_shows_both_kinds(tape, pump):
    _app, _mp, tp = tape
    _run(tp, pump, tp.apply_and_generate)
    assert tp.message.text().startswith("미리보기 완료 · 통과 2/2")
    for pid, parts, note in (("dcb_demo", ["판", "테이프", "하중 블록"], "하중점에서 균열 끝까지 50 mm"),
                             ("enf_demo", ["판", "테이프", "삽입 필름", "롤러"], "받침에서 균열 끝까지 35 mm")):
        tp.show_package(pid)
        assert [n for n, _c in tp.viewer.canvas.legend] and {n for n, _c in tp.viewer.canvas.legend} == set(parts)
        ax = tp.side_fig.axes[0]
        assert ax.get_title(loc="left") + ax.get_title() == f"옆면 · {pid}"
        assert {t.get_text() for t in ax.get_legend().get_texts()} == set(parts)
        assert note in [t.get_text() for t in ax.texts] and tp.view_title.text() == f"tape_std--{pid} · 폭의 절반"
        assert _checks(tp) and all(r == "통과" for _n, r in _checks(tp))
        assert not any(n in _texts(tp.check_table.parentWidget()) for n in ("roller_gap", "tape_one_element"))
    assert _states(tp) == {"dcb_demo": "확정", "enf_demo": "확정"}                         # 미리보기는 확정을 건드리지 않는다


def test_enf_edit_keeps_the_dcb_preview(tape, pump):
    """DCB가 쓰지 않는 값을 고치면 DCB의 미리보기 결과는 그대로 남는다."""
    _app, _mp, tp = tape
    _run(tp, pump, tp.apply_and_generate)
    t = tp.applies.table

    def shown() -> list[tuple[str, str]]:
        return [(t.item(r, A_PKG).text(), t.item(r, A_PREVIEW).text()) for r in range(t.rowCount())]
    assert shown() == [("dcb_demo", "통과 1/1"), ("enf_demo", "통과 1/1")]
    tp.method_editor.fields[SPAN].setValue(90.0)
    assert shown() == [("dcb_demo", "통과 1/1"), ("enf_demo", "변경됨")]


# ---------------------------------------------------------------- 지그 폼

def test_form_gives_back_what_was_not_touched(qapp):
    from ap_pkg_matfit.application.tape_recipes import TapeMethod

    base = TapeStaticJig()
    odd = replace(base, dcb=replace(base.dcb, block_length_mm=20.12345), enf=replace(base.enf, span_mm=1500.0),
                  mesh=replace(base.mesh, arm_elements=3), friction_static=0.1234567, crack_friction=0.05)
    ed, seen = TapeJigEditor(), []
    ed.edited.connect(lambda: seen.append(1))
    assert not ed.isEnabled() and ed.method() is None
    m = TapeMethod("m", odd)
    ed.load(m)
    assert ed.isEnabled() and not ed.dirty and not seen and ed.method() is m
    assert ed.jig() == odd and ed.fields[SPAN].value() == 1500.0                     # 범위 밖 저장값도 줄이지 않는다
    ed.fields["enf.load_radius_mm"].setValue(6.0)
    assert ed.dirty and seen and ed.method().jig == replace(odd, enf=replace(odd.enf, load_radius_mm=6.0))
    ed.mark_saved(ed.method())
    assert not ed.dirty and ed.jig().enf.load_radius_mm == 6.0


def test_errors_show_below_their_group_and_hinge_explains_its_fields(tape):
    _app, _mp, tp = tape
    ed = tp.method_editor
    assert all(m.isHidden() for m in ed.messages.values()) and ed.hinge_note.isHidden()
    ed.fields["dcb.pin_height_mm"].setValue(13.0)
    assert ed.messages["dcb"].text() == f"오류: {jig_issues(ed.jig())[0].message}" and ed.messages["enf"].isHidden()
    ed.fields["dcb.pin_height_mm"].setValue(6.0)
    ed.fields[SPAN].setValue(8.0)
    assert "롤러가 겹칩니다" in ed.messages["enf"].text() and ed.messages["dcb"].isHidden()
    ed.fields[SPAN].setValue(100.0)
    mode = ed.fields["dcb.load_mode"]
    mode.setCurrentIndex(mode.findData("hinge"))
    assert not ed.hinge_note.isHidden() and ed.hinge_note.text() == HINGE_NOTE
    assert ed.jig().dcb.load_mode == "hinge" and all(ed.fields[k].isEnabled() for k in ed.fields if k.startswith("dcb."))
    assert _steps(tp)[0] == (REDO, "미저장")


def test_diagram_follows_the_focused_field(tape, pump):
    _app, mp, tp = tape
    ed, d = tp.method_editor, tp.diagram
    mp.window().activateWindow()
    for key, w in ed.fields.items():
        if not w.isEnabled():                                   # 감쇠 DC: μd가 μs와 다를 때만 켠다
            continue
        assert ed.focus_key(key) is w and tp.diagram_key(w) == key
        d.set_focus_key(key)
        assert d.describe(key) and d.value_text(key) or key == "friction_dynamic", key
        assert not d.grab().isNull()
    ed.fields[SPAN].setValue(90.0)
    assert d.values[SPAN] == 90.0


@pytest.mark.parametrize("key", ["", "dcb.pin_height_mm", "enf.specimen_offset_mm", *PLAN_KEYS])
def test_diagram_stays_inside_its_views(qapp, key):
    """가장 낮은 높이에서도 그림이 자기 칸을 벗어나지 않는다(칸 밖을 다른 색으로 칠해 보고 그대로인지 확인)."""
    d = TapeJigDiagram()
    d.set_values(TapeJigEditor().values() | {"enf.specimen_offset_mm": -3.0})
    d.set_focus_key(key)
    pm = QPixmap(700, 300)
    pm.fill(Qt.white)
    left, right = QRectF(100, 90, 240, 108), QRectF(360, 90, 240, 108)
    p = QPainter(pm)
    d.paint_views(p, left, right)
    p.end()
    img = pm.toImage()
    outside = [(x, y) for x in range(0, 700, 2) for y in range(0, 300, 2)
               if not any(r.adjusted(-4, -4, 4, 4).contains(QPointF(x, y)) for r in (left, right))
               and img.pixelColor(x, y).name() != "#ffffff"]
    assert not outside, (key, outside[:5])
    assert d.view_titles()[1] == ("ENF 위에서 본 면" if key in PLAN_KEYS else "ENF 옆면")


# ---------------------------------------------------------------- 값 오류 → 고칠 칸

def test_bad_value_names_the_field_and_leads_to_it(tape, pump):
    _app, mp, tp = tape
    tp.method_editor.fields[SPAN].setValue(200.0)                       # 시편보다 긴 스팬: 미리보기 때 알 수 있다
    _run(tp, pump, tp.apply_and_generate)
    assert "enf_demo" in tp.message.text() and "받침이 시편 밖에 있습니다" in tp.message.text()
    assert _checks(tp) == [("입력 검사", "실패")] and "받침이 시편 밖에 있습니다" in tp.issue_guide.text()
    assert [s for s, _t in _steps(tp)] == [DONE, REDO, REDO] and _states(tp)["dcb_demo"] == "확정"      # DCB는 그대로다
    tp.show_tab("applies")
    mp.window().activateWindow()
    assert tp.issue_field_btn.isEnabled() and tp.goto_issue_field()
    assert tp.tabs.currentIndex() == tp.tab_index("jig") and mp.window().focusWidget() is tp.method_editor.fields[SPAN]
    pump(lambda: False, 0.2)
    assert tp.notice.isVisible() and not _overlaps(tp, tp.notice, tp.message)                # 안내가 늘어도 도식을 덮지 않는다
    tp.method_editor.fields[SPAN].setValue(100.0)
    _run(tp, pump, tp.apply_and_generate)
    assert _steps(tp) == [(DONE, "저장됨"), (DONE, "통과 2/2"), (DONE, "확정 2/2")]


def test_bad_coupon_value_leads_to_the_design_tab(tape, pump):
    app, mp, tp = tape
    ps = app.project_service
    enf = ps.load().package("enf_demo")
    ps.update_package(replace(enf, tape=replace(enf.tape, crack_length_mm=70.0)))            # 균열 끝이 누름 롤러를 지난다
    _run(tp, pump, tp.apply_and_generate)
    assert "균열 끝은 왼쪽 받침과 누름 롤러 사이" in tp.issue_guide.text() and tp.goto_issue_field()
    assert mp.sub_tabs.currentIndex() == mp.pkg_tab_index and mp.coupon_editor.coupon_id == "enf_demo"


# ---------------------------------------------------------------- 만들기 → 확정 → 케이스 → 데이터

@pytest.mark.parametrize("kinds", [("enf",), ("dcb", "enf")])
def test_from_pkg_project_to_case_with_data(make_window, project, pump, kinds):
    """PKG 프로젝트에서 시편을 만들고 시험을 켜 케이스까지. 시편이 한 종류여도 지그 칸은 둘 다 보인다."""
    app = project.app()
    mp = make_window(app).pages["model"]
    mp.show_side("tape")
    for k in kinds:
        assert mp.coupon_editor.select_kind(k) or mp.coupon_editor.kind == k
        assert mp.coupon_editor.new_coupon() == k
    mp.test_tabs.enable("tape")
    tp = mp.test_panels["tape"]
    assert mp.sub_tabs.currentIndex() == mp.tab_index["tape"] and tp.method_id == "tape_static_std"    # 표준 시험 레시피
    app.recipe_links.service("tape").delete_method("tape_static_std")                                   # 손으로 새로 만드는 길
    mp.reload_project()
    assert tp.method_id is None
    assert [tp.applies.table.item(r, 1).text() for r in range(tp.applies.table.rowCount())] == list(kinds)
    assert not tp.method_editor.isEnabled() and tp.new_method() == "tape_std"
    assert tp.method_editor.isEnabled() and {k.split(".")[0] for k in tp.method_editor.fields} >= {"dcb", "enf", "mesh"}
    assert tuple(tp.method().applies_to) == kinds and _steps(tp)[2] == (TODO, _steps(tp)[2][1])
    _run(tp, pump, tp.confirm)
    assert set(_states(tp).values()) == {"확정"}
    tp.show_tab("loads")
    tp.loads.new_pkg.setCurrentIndex(tp.loads.new_pkg.findData("enf"))
    cid = tp.loads.add_load_case()
    assert cid and app.project_service.load().case(cid).test_recipe_id == "tape_std--enf"             # 만들자마자 연결된다

    def shown() -> tuple[float, float]:
        t, r = tp.loads.table, [c.case_id for c in tp.loads.cases].index(cid)
        return tuple(float(t.item(r, tp.loads.col[k]).text()) for k in ("velocity", "end_time"))   # type: ignore[return-value]
    ps = app.project_service
    add_line_dataset(app, cid, 2.0)
    mp.reload_project()
    first = tp.loads.hint.text().partition("\n")[0]                          # 판의 재료 값이 없어 하중을 맞추지 못한 이유
    assert first.startswith("⚠ 판 재료 'arm'의 ") and first.endswith(f"그때까지 {cid}의 하중은 데이터에 맞추지 못하고 지금 값 그대로입니다.")
    ps.update_baseline(BASELINE)                                                                      # 판·테이프의 재료 값
    assert ps.refresh_auto_end_times([cid]) == (cid,)
    mp.reload_project()
    v, end = shown()
    assert 0.95 * v * end == pytest.approx(2.0, rel=1e-3) and tp.loads.hint.text() == LOAD_HINT
    velocity = tp.loads.table.item(0, tp.loads.col["velocity"])
    assert not velocity.flags() & Qt.ItemIsEditable
    # 종료 시간을 넣으면 그 값으로 두고 속도만 다시 계산한다
    tp.loads.table.item([c.case_id for c in tp.loads.cases].index(cid), tp.loads.col["end_time"]).setText("0.05")
    assert tp.save_loads(), tp.load_message.text()
    assert shown()[1] == 0.05 and 0.95 * shown()[0] * 0.05 == pytest.approx(2.0, rel=1e-3)
    assert set(_states(tp).values()) == {"확정"}


# ---------------------------------------------------------------- 시편 설계 탭과 오가기

def test_no_coupon_sends_to_the_design_tab(make_window, project):
    app = project.app()
    mp = make_window(app).pages["model"]
    tp = mp.test_panels["tape"]
    assert tp.applies.table.placeholder == EMPTY_TEXT
    assert tp.new_method() == "tape_std" and tp.method().applies_to == ()
    assert _steps(tp)[1] == (TODO, "시편 없음") and not tp.generate_btn.isEnabled() and not tp.confirm_btn.isEnabled()
    mp.sub_tabs.setCurrentIndex(mp.tab_index["tape"])
    tp.steps.clicked.emit(1)
    assert mp.sub_tabs.currentIndex() == mp.pkg_tab_index and mp.side_buttons["tape"].isChecked()
    assert mp.coupon_editor.new_coupon() == "dcb"
    assert [p.package_id for p in tp._packages] == ["dcb"] and _steps(tp)[1] == (TODO, "통과 0/1")          # noqa: SLF001
    assert tp.method().applies_to == ("dcb",)                                      # 먼저 만든 시험 레시피의 대상이 된다
    tp.steps.clicked.emit(1)
    assert tp.tabs.currentIndex() == tp.tab_index("applies")


def test_changed_coupon_asks_for_confirming_again(tape, pump):
    _app, mp, tp = tape
    tp.show_package("enf_demo")
    tp.pkg_tab_requested.emit()
    ce = mp.coupon_editor
    assert mp.sub_tabs.currentIndex() == mp.pkg_tab_index and ce.coupon_id == "enf_demo"              # 보던 시편을 연다
    assert mp.save_package() and mp.pkg_message.text() == "시편 저장됨"                                # 바뀐 것이 없다
    ce.width_spin.setValue(ce.width_spin.value() - 1.0)
    assert _steps(tp)[1] == (REDO, "시편 미저장") and _steps(mp.bend)[1][1] != "PKG 미저장"
    tp.show_package("dcb_demo")
    tp.steps.clicked.emit(1)                                                       # 저장 전이면 고치던 시편 그대로
    assert ce.coupon_id == "enf_demo" and mp.unsaved_package()
    assert mp.save_package()
    assert mp.pkg_message.text().startswith("시편 저장됨 — 확정된 시험 레시피와 형상이 달라졌습니다. 테이프 정적: [미리보기]로 새 시편을")
    assert _states(tp) == {"dcb_demo": "확정", "enf_demo": "재확정 필요"}
    assert [s for s, _t in _steps(tp)] == [DONE, TODO, REDO] and tp.notice.isVisibleTo(tp)
    # 저장하지 않은 치수도 [시험 레시피 확정]이 먼저 저장한다
    ce.width_spin.setValue(ce.width_spin.value() - 1.0)
    _run(tp, pump, tp.confirm)
    assert not mp.unsaved_package() and set(_states(tp).values()) == {"확정"}
    assert _app.project_service.load().package("enf_demo").tape.width_mm == ce.width_spin.value()


def test_unsaved_values_survive_moving_around(tape):
    app, mp, tp = tape
    ed = tp.method_editor
    ed.fields[BLOCK].setValue(18.0)
    mp.sub_tabs.setCurrentIndex(mp.pkg_tab_index)
    mp.sub_tabs.setCurrentIndex(mp.tab_index["tape"])
    tp.show_tab("matrix")
    assert ed.dirty and mp.unsaved and tp.copy_method() == "tape_std_2"                       # 복사 전에 원본을 저장한다
    assert app.recipe_links.service("tape").method("tape_std").jig.dcb.block_length_mm == 18.0 and not ed.dirty
    ed.fields[BLOCK].setValue(16.0)
    assert tp.select_method("tape_std") and ed.fields[BLOCK].value() == 18.0                  # 방법을 바꿔도 저장한다
    assert app.recipe_links.service("tape").method("tape_std_2").jig.dcb.block_length_mm == 16.0
    ed.fields["dcb.pin_height_mm"].setValue(30.0)                                             # 저장할 수 없는 값은 화면에 둔다
    assert not tp.select_method("tape_std_2") and tp.method_id == "tape_std" and ed.dirty
    mp.reload_project()
    assert ed.fields["dcb.pin_height_mm"].value() == 30.0 and "저장하지 못해" in tp.message.text()


# ---------------------------------------------------------------- PKG 화면 불변 · [+ 시험] · 라이브러리 글

def test_pkg_side_does_not_mention_the_tape_test(make_window, project):
    mp = make_window(project.app()).pages["model"]
    assert mp.card_hint.text().endswith("저장한 PKG는 3점굽힘·소형충격에서 조건별로 안착해 씁니다.")
    mp.sub_tabs.setTabVisible(mp.tab_index["tape"], True)
    assert mp.save_package() and mp.pkg_message.text() == "PKG 저장됨 — 3점굽힘·소형충격에서 씁니다."
    # 테이프 쪽 미저장 편집은 PKG 시험의 단계·저장에 영향을 주지 않고, 반대도 같다
    mp.package_editor.length_spin.setValue(mp.package_editor.length_spin.value() + 1.0)
    assert _steps(mp.bend)[1][1] == "PKG 미저장" or mp.bend.method_id is None
    assert mp._coupon_step()[0] != REDO                                                            # noqa: SLF001


def test_pkg_save_reaches_the_tape_test_through_shared_materials(tape):
    """PKG가 시편의 판과 같은 재료를 쓰면 [PKG 저장]도 판의 값을 바꾼다: 테이프 탭의 하중 안내가 그 값을 따라간다. 시편은 그대로라
    다시 확정할 것은 없다."""
    app, mp, tp = tape
    ps = app.project_service
    dcb = ps.load().package("dcb_demo").tape
    ps.update_package(PackageSpec("pkg_t", 14.0, 2.0, (Layer("plate", 0.5, dcb.arm_material),)))
    add_line_dataset(app, next(c.case_id for c in ps.load().cases), 5.0)
    ps.update_baseline({}, clear=[f"{dcb.arm_material}.static_e"])
    mp.reload_project()
    assert tp.loads.hint.text().startswith("⚠") and "탄성계수" in tp.loads.hint.text()
    assert mp.show_side("pkg") and mp.pkg_combo.currentData() == "pkg_t"
    mp.material_table.set_value(dcb.arm_material, "static_e", "70000")
    assert mp.save_package(), mp.pkg_message.text()
    assert ps.load().baseline.as_dict()[f"{dcb.arm_material}.static_e"] == 7.0e4
    assert tp.loads.hint.text() == LOAD_HINT
    assert _states(tp) == {"dcb_demo": "확정", "enf_demo": "확정"} and "테이프" not in mp.pkg_message.text()


def test_plus_button_turns_the_test_on(tape, make_window, project):
    app = project.app()
    mp = make_window(app).pages["model"]
    i = mp.tab_index["tape"]
    assert not mp.sub_tabs.isTabVisible(i)
    next(a for a in mp.test_tabs.menu.actions() if a.text() == "테이프 정적").trigger()
    assert mp.sub_tabs.isTabVisible(i) and mp.sub_tabs.currentIndex() == i and "tape" in app.project_service.load().enabled_tests


def test_library_texts_say_coupon(tape, monkeypatch):
    app, _mp, tp = tape
    shown: list[str] = []
    monkeypatch.setattr(tp, "run_library_dialog", lambda dlg: shown.append(_texts(dlg)))
    assert not tp.library_bar.isHidden() and tp.library_bar.register_btn.isEnabled()
    tp.register_to_library()
    tp.load_from_library()
    assert "시편 형상과 하중은 넣지 않습니다" in shown[0] and "대상 시편" in shown[1]
    assert not any("PKG" in t for t in shown)
    monkeypatch.setattr(app.recipe_library, "packages", lambda *_a: ())
    empty = {s: _texts(rd.RecipeLoadDialog(app.recipe_library, "tape", subject=s)) for s in ("시편", "PKG")}
    assert "적용할 시편이 없습니다. 불러온 뒤 대상 시편 탭에서 고르세요." in empty["시편"]
    assert "적용할 PKG가 없습니다. 불러온 뒤 적용 PKG 탭에서 고르세요." in empty["PKG"]


def test_part_colors_of_other_tests_stay(qapp):
    from ap_pkg_matfit.ui.mesh_view import part_colors

    bend = part_colors([(1, "die", "layer", "die"), (2, "support_left", "jig", None), (3, "punch", "jig", None)])
    assert [n for _c, n in bend.values()] == ["층 die", "지지 지그", "가압 지그"]
    tape_parts = part_colors([(1, "arm_lower", "layer", "arm"), (2, "tape", "layer", "tape"), (3, "arm_upper", "layer", "arm"),
                              (4, "insert", "fixture", None), (5, "punch", "jig", None)])
    assert [n for _c, n in tape_parts.values()] == ["판", "테이프", "판", "삽입 필름", "롤러"]
    assert len({c for c, _n in tape_parts.values()}) == 4 and np.all([c.startswith("#") for c, _n in tape_parts.values()])
