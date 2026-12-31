"""2. 모델 › 압축 탭(계약 stage29-compression §9.2·§16.10): 지그·치수 폼과 도식, 케이스별 하중의 방식 칸(준정적·충격),
미리보기·확정·다시 확정 안내, 시편이 없을 때 시편 설계 탭으로, 1280 × 720에서 잘리지 않음.

치수·재료 값은 교과서 예시값(알루미늄)이고 솔버는 Mock이다. 프로젝트는 템플릿 `compression_static`(원기둥 시편 하나·확정된
시험 레시피·준정적 케이스(데이터 있음)·충격 케이스(데이터 없음))을 복사해 쓴다."""
from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.compression_mesh import CHECK_NAMES, IMPORTED_CHECK_NAMES
from ap_pkg_matfit.domain.package_import import PartLink
from ap_pkg_matfit.domain.test_kinds import COMPRESSION_IMPACT, COMPRESSION_STATIC, TEST_KINDS
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.compression_diagram import CompressionJigDiagram
from ap_pkg_matfit.ui.pages.case_loads import C_MODE, MODE_HEAD
from ap_pkg_matfit.ui.pages.combo_tabs import A_KIND, A_ON
from ap_pkg_matfit.ui.pages.compression_jig_editor import SIZE_KEY, SIZE_TIP, CompressionJigEditor
from ap_pkg_matfit.ui.pages.compression_panel import (
    CHECK_LABELS, DESIGN_HINT, EMPTY_TEXT, IMPORTED_MOCK_NOTE, LEFT_WIDTH, CompressionPanel,
)
from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO, TODO
from tests.fixtures.make_project import FakeClock, Sleeper
from tests.fixtures.package_models import synthetic_package_bytes

STATIC, IMPACT = COMPRESSION_STATIC.test_id, COMPRESSION_IMPACT.test_id


@pytest.fixture(scope="module")
def made(tmp_path_factory) -> Path:  # noqa: ANN001
    root = tmp_path_factory.mktemp("compression_tab") / "p"
    app = _open(root)
    pt.create_project(app.project_service, "compression_static", "demo", "Demo", "mock_test", links=app.recipe_links)
    return root


def _open(root: Path):  # noqa: ANN202
    return build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))


@pytest.fixture
def comp(made, tmp_path, make_window):  # noqa: ANN001, ANN201
    """(앱, 모델 페이지, 압축 패널): 템플릿 프로젝트를 1280×720 창으로 연 상태."""
    app = _open(Path(shutil.copytree(made, tmp_path / "p", ignore=shutil.ignore_patterns(".runtime"))))
    win = make_window(app)
    win.resize(1280, 720)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.tab_index["compression"])
    return app, mp, mp.test_panels["compression"]


def _run(cp: CompressionPanel, pump, act) -> None:  # noqa: ANN001
    assert act(), cp.message.text()
    assert pump(lambda: not cp.task_busy(), 60), cp.message.text()


def _steps(cp: CompressionPanel) -> list[tuple[str, str]]:
    return [(state, badge.text().partition(": ")[2]) for state, badge in zip(cp.steps.states, cp.steps.steps)]


def _row(cp: CompressionPanel, case_id: str) -> int:
    return next(r for r, c in enumerate(cp.loads.cases) if c.case_id == case_id)


def _mode(cp: CompressionPanel, case_id: str):  # noqa: ANN202
    return cp.loads.table.cellWidget(_row(cp, case_id), C_MODE)


def _cell(cp: CompressionPanel, case_id: str, key: str):  # noqa: ANN202
    return cp.loads.table.item(_row(cp, case_id), cp.loads.col[key])


def _case(app, case_id: str):  # noqa: ANN001, ANN202
    return app.project_service.load().case(case_id)


# ---------------------------------------------------------------- 탭·폼·도식

def test_the_tab_opens_with_the_confirmed_template(comp):
    _app, mp, cp = comp
    assert isinstance(cp, CompressionPanel) and mp.sub_tabs.tabText(mp.tab_index["compression"]) == "압축"
    visible = [mp.sub_tabs.tabText(i) for i in range(mp.sub_tabs.count()) if mp.sub_tabs.isTabVisible(i)]
    assert visible == ["시편 설계", "압축"]                                        # 압축만 있는 프로젝트
    assert [cp.tabs.tabText(i) for i in range(cp.tabs.count())] == ["지그·치수", "케이스별 하중", "대상 시편", "시편별 확정 현황"]
    assert cp.tests == (STATIC, IMPACT) and cp.noun == "시편"
    assert [s for s, _t in _steps(cp)] == [DONE, DONE, DONE] and _steps(cp)[2][1] == "확정 1/1"
    ed = cp.method_editor
    assert isinstance(ed, CompressionJigEditor) and isinstance(cp.diagram, CompressionJigDiagram)
    assert ed.values()["friction_static"] == pytest.approx(0.1) and ed.values()[SIZE_KEY] == pytest.approx(0.5)
    assert cp.split.widget(0).width() >= LEFT_WIDTH
    assert cp.applies.packages == ["cyl_demo"] and cp.applies.table.placeholder == EMPTY_TEXT


def test_the_jig_form_drives_the_diagram_and_the_re_confirm_notice(comp, pump):
    app, _mp, cp = comp
    ed = cp.method_editor
    ed.focus_key("friction_static")
    d = cp.diagram
    assert d.values["friction_static"] == pytest.approx(0.1) and d.values["mesh.size_mm"] == pytest.approx(0.5)
    ed.friction.fs_spin.setValue(0.2)
    assert cp.unsaved and d.values["friction_static"] == pytest.approx(0.2)        # 도식은 칸 값을 바로 그린다
    _run(cp, pump, cp.apply_and_generate)                                          # 저장 → 미리보기
    assert cp.message.text().startswith("미리보기 완료 · 통과 1/1")
    assert [s for s, _t in _steps(cp)][2] == REDO                                   # 다시 확정해야 한다
    assert cp.notice.isVisibleTo(cp)
    _run(cp, pump, cp.confirm)
    assert [s for s, _t in _steps(cp)] == [DONE, DONE, DONE], cp.message.text()
    m = app.recipe_links.service("compression").method("comp_std")
    assert m.jig.friction_static == pytest.approx(0.2)


def test_preview_checks_use_plain_names(comp, pump):
    _app, _mp, cp = comp
    _run(cp, pump, cp.apply_and_generate)
    t = cp.check_table
    names = [t.item(r, 0).text() for r in range(t.rowCount())]
    assert names == [CHECK_LABELS[n] for n in CHECK_NAMES] and all(t.item(r, 1).text() == "통과" for r in range(t.rowCount()))
    assert [n for n, _c in cp.viewer.canvas.legend] == ["시편(al)", "평판(위·아래)"]


def test_a_too_small_element_size_says_why_in_the_viewer_and_paints_the_field(comp, pump):
    _app, _mp, cp = comp
    ed = cp.method_editor
    ed.size_spin.setValue(ed.size_spin.minimum())                                  # 요소 수가 상한을 넘는다
    _run(cp, pump, cp.apply_and_generate)
    canvas = cp.viewer.canvas
    assert canvas.failure.startswith("모델을 만들지 못했습니다\n") and "요소 크기" in canvas.failure   # 빈 뷰어 가운데에 까닭
    assert len(canvas.faces) == 0 and cp.viewer.info.text() == ""
    why = ed.size_spin.property(theme.FIELD_FAIL)
    assert why and why in canvas.failure and ed.size_spin.toolTip().startswith(f"오류: {why}")
    assert ed.size_spin.palette().color(QPalette.Base).name() == theme.FAIL_BG.lower()
    assert not ed.friction.fs_spin.property(theme.FIELD_FAIL)                      # 다른 칸은 그대로
    assert cp.issue_field_btn.isEnabled() and cp.goto_issue_field()
    assert cp.tabs.currentIndex() == cp.tab_index("jig") and ed.size_spin.hasFocus()
    ed.size_spin.setValue(0.5)                                                     # 고치면 빨간 칸·뷰어 글이 풀린다
    assert not ed.size_spin.property(theme.FIELD_FAIL) and ed.size_spin.toolTip() == SIZE_TIP
    assert canvas.failure == ""
    _run(cp, pump, cp.apply_and_generate)
    assert cp.message.text().startswith("미리보기 완료 · 통과 1/1") and len(canvas.faces) > 0


# ---------------------------------------------------------------- 케이스별 하중: 방식 칸

def test_the_case_table_shows_both_modes_side_by_side(comp):
    _app, _mp, cp = comp
    cp.show_tab("loads")
    t = cp.loads.table
    assert t.horizontalHeaderItem(C_MODE).text() == MODE_HEAD
    assert (_mode(cp, "cyl_1").currentText(), _mode(cp, "cyl_1").currentData()) == ("준정적", STATIC)
    assert (_mode(cp, "cyl_impact").currentText(), _mode(cp, "cyl_impact").currentData()) == ("충격", IMPACT)
    assert "준정적 압축" in _mode(cp, "cyl_1").toolTip()                            # 온전한 이름은 말풍선
    assert "바꿀 수 없습니다" in _mode(cp, "cyl_1").toolTip()                        # 데이터가 붙은 케이스
    static_mass, impact_mass = _cell(cp, "cyl_1", "mass"), _cell(cp, "cyl_impact", "mass")
    assert static_mass.text() == "" and not static_mass.flags() & Qt.ItemIsEditable  # 준정적은 질량 칸을 잠근다
    assert impact_mass.text() == "5000" and impact_mass.flags() & Qt.ItemIsEditable  # 충격 = 위 평판 질량(g)
    assert _cell(cp, "cyl_1", "velocity").toolTip() != _cell(cp, "cyl_impact", "velocity").toolTip()
    assert "닿는 순간" in _cell(cp, "cyl_impact", "velocity").toolTip()
    # 8열이 1280 폭 왼쪽 카드에 가로 스크롤 없이
    assert t.horizontalScrollBar().maximum() == 0
    assert sum(t.horizontalHeader().sectionSize(c) for c in range(t.columnCount())) <= t.viewport().width()
    assert cp.loads.new_test.isVisibleTo(cp) and cp.loads.new_test.currentText() == "준정적"


def test_switching_the_mode_changes_the_fields_and_saves(comp):
    app, _mp, cp = comp
    cp.show_tab("loads")
    combo = _mode(cp, "cyl_impact")
    combo.setCurrentIndex(combo.findData(STATIC))
    case = _case(app, "cyl_impact")
    assert case.test_id == STATIC and dict(case.load)["velocity"] == pytest.approx(100.0)
    assert "방식을 준정적 압축(으)로 바꿔 저장했습니다" in cp.load_message.text()
    mass = _cell(cp, "cyl_impact", "mass")
    assert not mass.flags() & Qt.ItemIsEditable and "충격" in mass.toolTip()        # 남은 질량은 흐리게, 까닭은 말풍선
    combo = _mode(cp, "cyl_impact")
    combo.setCurrentIndex(combo.findData(IMPACT))
    assert _case(app, "cyl_impact").test_id == IMPACT and _cell(cp, "cyl_impact", "mass").flags() & Qt.ItemIsEditable


def test_a_case_with_data_keeps_its_mode(comp):
    app, _mp, cp = comp
    cp.show_tab("loads")
    before = _case(app, "cyl_1")
    combo = _mode(cp, "cyl_1")
    combo.setCurrentIndex(combo.findData(IMPACT))
    assert _case(app, "cyl_1") == before                                           # 바꾸지 않는다
    assert _mode(cp, "cyl_1").currentData() == STATIC                              # 칸도 저장값으로
    assert cp.load_message.text() and "데이터" in cp.load_message.text()


def test_a_refused_mode_switch_writes_nothing_even_with_a_typed_edit(comp):
    """데이터가 붙은 케이스의 방식 바꾸기는 저장 안 한 하중 편집이 있어도 아무것도 쓰지 않는다: 서비스와 같은 판정으로 먼저
    거절 글을 보이고 칸만 되돌린다(전에는 편집을 먼저 저장한 뒤 거절돼, 거절됐는데 파일이 바뀌었다). 고치던 글자는 칸에 남는다."""
    app, _mp, cp = comp
    cp.show_tab("loads")
    project_json = app.project_root / "project.json"
    velocity = _cell(cp, "cyl_1", "velocity")
    assert velocity.flags() & Qt.ItemIsEditable and velocity.text() != "123"
    velocity.setText("123")
    assert [c.case_id for c in cp.loads.changed_cases()] == ["cyl_1"]            # 저장 안 한 하중 편집
    before = project_json.read_bytes()
    combo = _mode(cp, "cyl_1")
    combo.setCurrentIndex(combo.findData(IMPACT))
    assert project_json.read_bytes() == before                                   # 거절 전후 프로젝트 파일 바이트가 같다
    assert _mode(cp, "cyl_1").currentData() == STATIC and "데이터" in cp.load_message.text()
    assert _cell(cp, "cyl_1", "velocity").text() == "123"                         # 고치던 글자는 남고
    assert [c.case_id for c in cp.loads.changed_cases()] == ["cyl_1"]            # 여전히 저장 안 한 편집이다


def test_impact_mass_is_required(comp):
    app, _mp, cp = comp
    cp.show_tab("loads")
    _cell(cp, "cyl_impact", "mass").setText("")
    assert not cp.save_loads()
    assert dict(_case(app, "cyl_impact").load)["mass"] == pytest.approx(5.0e-3)    # 저장하지 않았다


@pytest.mark.parametrize("text, why", [
    ("", "비었습니다(이 케이스는 꼭 넣어야 합니다)"), ("0", "0보다 큰 숫자여야 합니다(넣은 값 0)"),
    ("-5", "0보다 큰 숫자여야 합니다(넣은 값 -5)"), ("abc", "숫자여야 합니다(넣은 글 'abc')")])
def test_a_bad_load_names_the_case_and_cell_and_paints_it(comp, text, why):
    """QA 8: 질량 비움·0·음수·글자마다 어느 케이스의 어느 칸인지와 까닭을 말하고 그 칸을 빨갛게 한다(아무것도 쓰지 않음). 고치기
    시작하면 빨간 칸이 풀리고, 고친 값은 저장된다."""
    app, _mp, cp = comp
    cp.show_tab("loads")
    before = (app.project_root / "project.json").read_bytes()
    _cell(cp, "cyl_impact", "mass").setText(text)
    assert not cp.save_loads()
    assert cp.load_message.text().startswith(f"입력 오류: 케이스 cyl_impact의 질량 [g]: {why}"), cp.load_message.text()
    assert (app.project_root / "project.json").read_bytes() == before
    cell = _cell(cp, "cyl_impact", "mass")
    assert list(cp.loads.marked()) == [("cyl_impact", "mass")] and cell.toolTip().startswith(why)
    assert cell.background().color().name().upper() == theme.FAIL_BG and cell.data(theme.FAIL_ROLE)
    assert cp.loads.table.currentItem() is cell                                     # 고칠 칸으로 옮겼다
    cell.setText("7000")
    assert cp.loads.marked() == {} and not cell.data(theme.FAIL_ROLE) and "충격" in cell.toolTip()
    assert cp.save_loads() and dict(_case(app, "cyl_impact").load)["mass"] == pytest.approx(7.0e-3)


def test_two_bad_cases_are_both_painted_and_nothing_is_written(comp):
    app, _mp, cp = comp
    cp.show_tab("loads")
    before = (app.project_root / "project.json").read_bytes()
    _cell(cp, "cyl_1", "velocity").setText("-1")
    _cell(cp, "cyl_impact", "mass").setText("x")
    assert not cp.save_loads()
    msg = cp.load_message.text()
    assert "케이스 cyl_1의 속도 [mm/s]: 0보다 큰 숫자여야 합니다(넣은 값 -1)" in msg
    assert "케이스 cyl_impact의 질량 [g]: 숫자여야 합니다(넣은 글 'x')" in msg
    assert set(cp.loads.marked()) == {("cyl_1", "velocity"), ("cyl_impact", "mass")}
    assert (app.project_root / "project.json").read_bytes() == before


def test_the_save_row_is_on_screen_and_the_mass_column_shows_six_digits(comp, pump):
    """QA 8·9: 1280×720에서 [하중 저장]과 결과 글이 스크롤 없이 보이고(표 위 — 시편 설계의 [시편 저장]과 같은 자리, 모든 시험 탭
    같은 모양), 질량 칸은 100000 g(6자리)까지 잘리지 않으며 표에 가로 스크롤이 없다."""
    _app, mp, cp = comp
    cp.show_tab("loads")
    _cell(cp, "cyl_impact", "mass").setText("100000")
    pump(lambda: False, 0.2)
    win, btn = mp.window(), cp.load_save_btn
    bottom = btn.mapTo(win, btn.rect().bottomLeft()).y()
    assert bottom < 720 - 60 and not btn.visibleRegion().isEmpty(), bottom          # 상태 줄 위에 보인다
    assert cp.load_message.mapTo(win, cp.load_message.rect().topLeft()).y() < bottom
    assert btn.mapTo(win, btn.rect().topLeft()).y() < cp.loads.table.mapTo(win, cp.loads.table.rect().topLeft()).y()
    t = cp.loads.table
    mass = t.horizontalHeader().sectionSize(cp.loads.col["mass"])
    assert mass >= t.fontMetrics().horizontalAdvance("100000") + 16, mass
    assert t.horizontalScrollBar().maximum() == 0


def test_a_new_case_takes_the_chosen_mode(comp):
    app, _mp, cp = comp
    cp.show_tab("loads")
    loads = cp.loads
    loads.select_case("cyl_impact")
    assert loads.new_test.currentData() == IMPACT                                  # 고른 행을 따른다
    loads.select_case("cyl_1")
    loads.new_test.setCurrentIndex(loads.new_test.findData(IMPACT))
    cid = loads.add_load_case()
    assert cid == "cyl_demo_i1"                                                    # 시편 + 방식 기호 + 번호(QA 6)
    case = _case(app, cid)
    assert case.test_id == IMPACT and dict(case.load)["mass"] > 0 and case.dataset_id is None
    assert case.test_recipe_id == "comp_std--cyl_demo"                             # 확정본을 함께 쓴다


def test_new_ids_are_short_and_the_cut_cells_show_them_whole(comp, make_window, project):
    """QA 6: 새로 짓는 압축 ID는 좁은 칸에서도 구분되게 짧다 — 시험 레시피 comp_std, 케이스 = 시편 + 방식 기호(준정적 s·충격 i,
    설명서 `case_tag`) + 1부터 빈 번호. 고른 행을 복사해도 같은 규칙이고, 기존 케이스 ID는 그대로다. 잘리는 칸은 말풍선에 전체 ID."""
    app, _mp, cp = comp
    cp.show_tab("loads")
    loads = cp.loads
    made = []
    for row, mode in (("cyl_1", IMPACT), ("cyl_impact", STATIC), ("cyl_1", IMPACT), (None, STATIC)):
        if row is None:
            loads.table.clearSelection()
        else:
            loads.select_case(row)
        loads.new_test.setCurrentIndex(loads.new_test.findData(mode))
        made.append(loads.add_load_case())
    assert made == ["cyl_demo_i1", "cyl_demo_s1", "cyl_demo_i2", "cyl_demo_s2"]
    assert [_case(app, c).test_id for c in made] == [IMPACT, STATIC, IMPACT, STATIC]
    assert {"cyl_1", "cyl_impact"} <= {c.case_id for c in app.project_service.load().cases}     # 기존 ID는 그대로
    for c in ("cyl_1", *made):
        assert loads.table.item(_row(cp, c), 0).toolTip().splitlines()[0] == c
    cond = loads.table.cellWidget(_row(cp, made[0]), 1)
    assert cond.toolTip().splitlines()[0] == cond.currentText() == "comp_std"
    loads.new_id.setText("my_case")                                                # 직접 넣은 ID는 그대로 쓴다
    assert loads.add_load_case() == "my_case"
    # 빈 프로젝트의 [새로 만들기]: 짧은 레시피 ID, 또 누르면 _2
    empty = make_window(project.app()).pages["model"].test_panels["compression"]
    assert empty.new_method() == "comp_std" and empty.new_method() == "comp_std_2"


def test_a_load_edit_leaves_the_recipe_step_alone(comp):
    """QA 16: 하중은 시험 레시피와 무관하다 — 하중 칸만 고치면 ① 시험 조건·상태 배지는 그대로이고, 하중 쪽 [하중 저장]만 켜져
    강조색이 된다(저장하면 꺼짐). 지그 칸을 고치면 ①이 미저장이 된다. 창 닫기 전 저장(`unsaved`)은 하중 편집도 본다."""
    _app, _mp, cp = comp
    cp.show_tab("loads")
    assert _steps(cp)[0] == (DONE, "저장됨") and cp.load_save_btn.property("role") == "secondary"
    badge = cp.state_badge.text()
    _cell(cp, "cyl_1", "velocity").setText("150")
    assert cp.unsaved and not cp.recipe_unsaved
    assert _steps(cp)[0] == (DONE, "저장됨") and cp.state_badge.text() == badge
    assert cp.load_save_btn.isEnabled() and cp.load_save_btn.property("role") == "primary"
    assert cp.save_loads() and not cp.load_save_btn.isEnabled() and cp.load_save_btn.property("role") == "secondary"
    cp.method_editor.friction.fs_spin.setValue(0.3)
    assert cp.recipe_unsaved and _steps(cp)[0] == (REDO, "미저장")


# ---------------------------------------------------------------- 3. 시험 케이스·데이터

def test_the_data_preview_does_not_call_the_peak_a_failure(comp, tmp_path):
    """QA 11: 압축에는 파손이 없다 — 3번 데이터 미리보기는 충격 압축 곡선의 하중 최고점(위 평판이 되튀기 시작한 곳)을 '파손(피크)'로
    표시하지 않고(설명서 `shows_failure`), 미리보기 줄·등록 글에도 파손을 말하지 않는다. 굽힘 등은 그대로 보인다."""
    app, mp, _cp = comp
    t = np.linspace(0.0, 1.0e-3, 201)
    y = 4000.0 * np.sin(np.pi * t / 1.0e-3)                                       # 닿아서 되튈 때까지(예시 곡선)
    path = tmp_path / "impact.csv"
    path.write_text("Time (s),Load (N)\n" + "".join(f"{a:.6e},{b:.6e}\n" for a, b in zip(t, y)), encoding="utf-8")
    page = mp.window().pages["data"]
    page.select_case("cyl_impact")
    assert page.set_source(str(path)), page.message.text()
    page.x_kind.setCurrentIndex(page.x_kind.findData("time"))
    page._kind_changed()                                                          # noqa: SLF001
    page.set_end(10 ** 9)
    assert page.preview is not None and page.preview.trim.failure_index is not None    # 공용 판정은 급락을 찾는다
    labels = page.figure.axes[0].get_legend_handles_labels()[1]
    assert labels and not any("파손" in t for t in labels) and "파손" not in page.trim_label.text()
    page.import_btn.click()
    assert "완료: cyl_impact" in page.message.text() and "파손" not in page.message.text()
    assert [k.test_id for k in TEST_KINDS.all() if not k.shows_failure] == [STATIC, IMPACT]   # 다른 시험은 그대로


# ---------------------------------------------------------------- 가져온 상세 모델(.k, C4)

def test_imported_model_is_listed_picked_and_previewed(made, tmp_path, make_window, pump):
    """PKG 쪽 '상세 모델 가져오기'로 가져온 PKG가 대상 시편 탭에 '가져온 모델'로 보이고, 켜면 미리보기에서 원본 메쉬 + 평판의
    검사(장착면이 아래 평판에)가 쉬운 말로 보인다. 시편 설계 탭 [압축 시편]의 안내 글은 계약 §8 글이다(합성 모델, 가상 치수)."""
    app = _open(Path(shutil.copytree(made, tmp_path / "p", ignore=shutil.ignore_patterns(".runtime"))))
    pkg = app.packages.import_package(synthetic_package_bytes("a"), "pkg_imp", name="synthetic_a.k")
    app.packages.set_links("pkg_imp", [PartLink(p.pid, "link", {31: "die", 32: "emc"}[p.pid]) if p.pid in (31, 32)
                                       else PartLink(p.pid, "keep", "") for p in pkg.imported.parts])
    win = make_window(app)
    win.resize(1280, 720)
    mp = win.pages["model"]
    win.tabs.setCurrentWidget(mp)
    mp.sub_tabs.setCurrentIndex(mp.tab_index["compression"])
    cp = mp.test_panels["compression"]
    assert cp.applies.packages == ["cyl_demo", "pkg_imp"]
    r = cp.applies.packages.index("pkg_imp")
    assert cp.applies.table.item(r, A_KIND).text() == "가져온 모델"
    assert cp.applies.table.item(r, A_ON).checkState() == Qt.Unchecked
    cp.applies.set_checked("pkg_imp", True)
    assert cp.method().applies_to == ("cyl_demo", "pkg_imp")
    _run(cp, pump, cp.apply_and_generate)
    assert cp.message.text().startswith("미리보기 완료 · 통과 2/2"), cp.message.text()
    cp.applies.select_package("pkg_imp")
    t = cp.check_table
    assert [t.item(i, 0).text() for i in range(t.rowCount())] == [CHECK_LABELS[n] for n in IMPORTED_CHECK_NAMES]
    assert all(t.item(i, 1).text() == "통과" for i in range(t.rowCount()))
    legend = [n for n, _c in cp.viewer.canvas.legend]
    assert {"시편(die)", "시편(emc)", "평판(위·아래)"} <= set(legend)
    assert any(n.startswith("시편(원본 재료 번호(MID) ") for n in legend) and not any("keep:" in n for n in legend)
    assert cp.warn_label.isVisible() and f"⚠ {IMPORTED_MOCK_NOTE}" in cp.warn_label.text().splitlines()
    assert cp.diagram.values["shape"] == "box" and cp.diagram.values["height_mm"] == pytest.approx(pkg.imported.height_mm)
    assert mp.compression_editor.kfile_note.text() == (
        "실물 모델(.k)은 PKG 쪽의 '상세 모델 가져오기'로 가져오면 압축 탭에서 고를 수 있습니다.")
    cp.applies.select_package("cyl_demo")                                      # 압축 시편에는 그 줄이 없다
    assert IMPORTED_MOCK_NOTE not in cp.warn_label.text()


def test_plan_keys_are_checked_against_an_imported_model(made, tmp_path, make_window):
    """QA 다시 써 보기: 가져온 상세 모델은 압축 시험의 대상도 된다 — 4번 탭은 그 재료로 피팅 변수를 검사해, 다른 시편의 재료
    키(al.*)를 저장 전에 빨갛게 표시하고 안내한다(전에는 '종류가 다른 대상'으로 건너뛰어 저장 검사에서야 막혔다)."""
    from ap_pkg_matfit.ui.pages.stage_page import same_kind
    app = _open(Path(shutil.copytree(made, tmp_path / "p", ignore=shutil.ignore_patterns(".runtime"))))
    pkg = app.packages.import_package(synthetic_package_bytes("a"), "pkg_imp", name="synthetic_a.k")
    app.packages.set_links("pkg_imp", [PartLink(p.pid, "link", {31: "die", 32: "emc"}[p.pid]) if p.pid in (31, 32)
                                       else PartLink(p.pid, "keep", "") for p in pkg.imported.parts])
    m = app.project_service.load()
    imported, coupon = m.package("pkg_imp"), m.package("cyl_demo")
    assert same_kind(imported, STATIC) and same_kind(imported, IMPACT) and same_kind(coupon, STATIC)
    assert same_kind(imported, "bending.3pt@1") and not same_kind(coupon, "bending.3pt@1")   # 굽힘 짝은 그대로
    win = make_window(app)
    page = win.pages["stage"]
    win.tabs.setCurrentWidget(page)
    assert page.model.rows and page.model.rows[0].material_keys == ("al.sigma_y", "al.etan")   # 계획 하나: 불러옴
    assert page.key_problems() == {}
    page.model.recipe["project_inputs"]["package"] = "pkg_imp"
    page.mark_unknown_keys()
    assert set(page.key_problems()[0]) == {"al.sigma_y", "al.etan"}
    assert not page.keys_warn.isHidden() and "al.sigma_y" in page.keys_warn.text()
    own = tuple(o.key for o in app.project_service.fit_key_options("static", "pkg_imp", STATIC)
                if o.enabled and o.key.endswith((".sigma_y", ".etan")))
    assert own and not any(k.startswith("al.") for k in own)
    page.model.rows[0] = replace(page.model.rows[0], material_keys=own)
    page.mark_unknown_keys()
    assert page.key_problems() == {} and page.keys_warn.isHidden()


# ---------------------------------------------------------------- 시편이 없을 때

def test_no_specimen_sends_to_the_design_tab(make_window, project):
    app = project.app()
    mp = make_window(app).pages["model"]
    cp = mp.test_panels["compression"]
    assert cp.applies.table.placeholder == EMPTY_TEXT and cp.design_hint == DESIGN_HINT
    assert cp.new_method() and cp.method().applies_to == ()
    assert _steps(cp)[1] == (TODO, "시편 없음") and not cp.generate_btn.isEnabled()
    mp.sub_tabs.setTabVisible(mp.tab_index["compression"], True)
    mp.sub_tabs.setCurrentIndex(mp.tab_index["compression"])
    cp.steps.clicked.emit(1)
    assert mp.sub_tabs.currentIndex() == mp.pkg_tab_index and mp.side_buttons["compression"].isChecked()


def test_the_pkg_side_does_not_show_compression_specimens(comp):
    _app, mp, _cp = comp
    assert mp.bend.applies.packages == [] and mp.chit.applies.packages == []
