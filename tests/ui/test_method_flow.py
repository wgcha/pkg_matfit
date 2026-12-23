"""시험 레시피 화면 공용 흐름(`MethodFlow`, 단계 27 T2-2 묶음 2-가, 계약 stage27c-tape-tab.md §7): 3점굽힘이 아닌 시험도 물려받아
쓸 수 있다. 시험 안에서만 등록하는 가짜 종류("strip": 테이프 시편 × 방법, 위치 조건·지그 프로필·단면 그림 없음, 메모리 서비스)의
패널이 만들기 → 저장 → 미리보기(실패·통과) → 확정 → 케이스까지 실제 버튼·키 입력으로 돈다.

부르는 말(`noun`): 기본 "PKG"의 글은 바뀌지 않고 "시편"은 조사가 맞는다. 하중 표: 속도를 어댑터가 계산하는 시험은 속도 칸이
읽기 전용이다. 치수·하중은 모두 예시 값이다."""
from __future__ import annotations

from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from PySide6.QtCore import Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDoubleSpinBox, QLabel, QTableWidget, QVBoxLayout, QWidget

from ap_pkg_matfit.application.recipe_combos import (
    COMBO_SEP,
    ComboStatus,
    check_applies_to,
    combo_cases,
    method_cases,
    sync_targets,
)
from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS, RecipeLink, link_for
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import is_tape, tape_package
from ap_pkg_matfit.domain.hashing import content_hash
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS, TestKind, end_time_by_displacement
from ap_pkg_matfit.ui import combo_model as cm
from ap_pkg_matfit.ui.pages.case_loads import (
    C_PKG,
    COMBO_COL,
    COMBO_HEADS,
    VELOCITY_AUTO_TIP,
    CaseLoadTable,
)
from ap_pkg_matfit.ui.pages.combo_tabs import (
    A_CASES,
    A_KIND,
    A_ON,
    A_PKG,
    A_PREVIEW,
    A_STATE,
    AppliesTable,
    ComboLinkState,
    ComboMatrix,
)
from ap_pkg_matfit.ui.pages.method_flow import MethodFlow, ModelEntry
from ap_pkg_matfit.ui.pages.recipe_library_actions import RecipeLibraryActions
from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO, TODO
from ap_pkg_matfit.ui.pages.test_panel import PanelContext, TestPanelFrame
from tests.fixtures.combo_project import make_combo_project

STRIP = TestKind(
    test_id="strip.open@1", label="띠 벌리기", model_tab="strip", model_tab_label="띠",
    jig_kind="strip_open", default_jig="", x_axis="displacement", rate="static",
    load_defaults=(("end_time", 0.02), ("velocity", 80.0)), end_time=end_time_by_displacement,
    curve_label="띠 F–δ", fit_keys=(("static_e",), ()), objective="bending_stiffness_v1",
    gate_profile="bending_qualification_v1", role_metric="max_load", input_panel="strip", recipe_link="strip",
    mass_scaling=True)
MAX_ELEMENT = 2.0            # 가짜 메쉬 검사: 요소가 이보다 크면 실패


# ---------------------------------------------------------------- 가짜 종류: 방법·어댑터·서비스(메모리)

@dataclass(frozen=True)
class StripMethod:
    method_id: str
    test_id: str
    element_mm: float = 1.0
    applies_to: tuple[str, ...] = ()
    note: str = ""


class StripLink(RecipeLink):
    kind = "strip"
    label = "띠 시험 레시피"
    case_label = "띠 케이스"
    id_field = "test_recipe_id"
    hash_field = "test_recipe_hash"


class AutoStripLink(StripLink):
    """속도를 어댑터가 계산하는 연결(계약 §4.1 `auto_load`)."""
    auto_velocity = True

    def auto_load(self, files, project, case, end_mm):  # noqa: ANN001, ANN201
        return {"end_time": 0.02, "velocity": 80.0}


class StripService:
    """메모리에 방법·확정본을 두는 조합 서비스(`recipe_combos.ComboSource`). 케이스는 진짜 프로젝트에 쓴다."""

    def __init__(self, link: RecipeLink, projects: Any) -> None:
        self.link, self.projects = link, projects
        self.saved: dict[str, StripMethod] = {}
        self.snapshots: dict[str, Any] = {}              # 조합 ID → 마지막 확정본

    def methods(self) -> tuple[str, ...]:
        return tuple(sorted(self.saved))

    def method(self, method_id: str) -> StripMethod:
        if method_id not in self.saved:
            raise MatfitError(ErrorCode.NOT_FOUND, f"없는 방법: {method_id}")
        return self.saved[method_id]

    def save_method(self, method: StripMethod) -> None:
        old = self.saved.get(method.method_id)
        applies = check_applies_to(self.link, self.projects.load(), method.method_id,
                                   old.applies_to if old else (), method.applies_to)
        self.saved[method.method_id] = replace(method, applies_to=applies)

    def delete_method(self, method_id: str) -> None:
        used = method_cases(self.link, self.projects.load(), method_id)
        if used:
            raise MatfitError(ErrorCode.INVALID_STATE, f"케이스가 쓰고 있다: {', '.join(used)}")
        del self.saved[method_id]

    def applies_to(self, method_id: str) -> tuple[str, ...]:
        return self.method(method_id).applies_to

    def set_applies_to(self, method_id: str, package_ids: Any) -> tuple[str, ...]:
        self.save_method(replace(self.method(method_id), applies_to=tuple(package_ids)))
        return self.applies_to(method_id)

    def method_issues(self, method_id: str) -> tuple[Issue, ...]:
        m = self.method(method_id)
        return tuple(Issue(ErrorCode.INVALID_INPUT, f"applies_to.{p}.element_mm", "요소가 커서 결과가 거칩니다", "warning")
                     for p in m.applies_to if m.element_mm > 1.5)

    def _hash(self, m: StripMethod, package_id: str) -> str:
        return content_hash((m.element_mm, self.projects.load().package(package_id)))

    def combo_status(self, method_id: str, package_id: str, method: Any = None) -> ComboStatus:
        rid = f"{method_id}{COMBO_SEP}{package_id}"
        snap = self.snapshots.get(rid)
        want = self._hash(self.method(method_id), package_id)
        state = "미확정" if snap is None else "확정" if snap.recipe_hash == want else "재확정 필요"
        return ComboStatus("strip", method_id, package_id, rid, state, "" if state == "확정" else state,
                           snap.recipe_hash if snap else None,
                           combo_cases(self.link, self.projects.load(), method_id, package_id))

    def build(self, m: StripMethod, package: Any) -> Any:
        """요소 하나짜리 가짜 모델. 요소가 크면 메쉬 검사 실패."""
        if m.element_mm > MAX_ELEMENT:
            raise MatfitError(ErrorCode.MESH_INVALID, "메쉬 검사 실패", issues=(
                Issue(ErrorCode.MESH_INVALID, "element_size", f"요소 {m.element_mm:g} mm (한도 {MAX_ELEMENT:g})"),))
        c = package.tape
        x, y, z = c.length_mm, c.width_mm, 1.0
        nodes = np.array([(i, j, k) for k in (0, z) for i, j in ((0, 0), (x, 0), (x, y), (0, y))], float)
        mesh = SimpleNamespace(
            checks=(SimpleNamespace(name="element_size", passed=True, value=m.element_mm, limit=f"≤ {MAX_ELEMENT:g}",
                                    detail=""),),
            node_ids=np.arange(1, 9), nodes=nodes, elements=np.arange(1, 9).reshape(1, 8),
            element_part_ids=np.array([1]), parts=(SimpleNamespace(part_id=1, name="arm", role="layer", material="arm"),))
        return SimpleNamespace(model_id=f"{m.method_id}-{package.package_id}", mesh=mesh)

    def confirm_combo(self, method_id: str, package_id: str) -> Any:
        m = self.method(method_id)
        self.build(m, self.projects.load().package(package_id))
        rid = f"{method_id}{COMBO_SEP}{package_id}"
        self.snapshots[rid] = SimpleNamespace(recipe_id=rid, recipe_hash=self._hash(m, package_id),
                                              package_id=package_id, method_id=method_id)
        return self.snapshots[rid]

    def confirmed(self, recipe_id: str, recipe_hash: str) -> Any:
        return self.snapshots[recipe_id]

    def sync_cases(self, method_id: str, package_id: str) -> tuple[str, ...]:
        return ()                                        # 케이스에 복사할 조건 값이 없다

    def autolink_combo(self, snap: Any) -> tuple[str, ...]:
        done = []
        for c in sync_targets(self.link, self.projects.load(), snap.method_id, snap.package_id):
            self.projects.update_case(self.link.link_case(c, snap))
            done.append(c.case_id)
        return tuple(done)

    def case_for_condition(self, condition_id: str, case_id: str, specimen_id: str) -> CaseSpec:
        return CaseSpec(case_id, specimen_id, STRIP.test_id, "", "front", None, "fit", STRIP.load_defaults,
                        condition_id=condition_id)


# ---------------------------------------------------------------- 가짜 종류: 화면(3-가의 테이프 패널과 같은 모양)

class StripForm(QWidget):
    edited = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._method: StripMethod | None = None
        self.dirty = False
        self.element = QDoubleSpinBox()
        self.element.setRange(0.1, 99.0)
        QVBoxLayout(self).addWidget(self.element)
        self.element.valueChanged.connect(self._changed)

    def _changed(self) -> None:
        self.dirty = True
        self.edited.emit()

    def load(self, method: StripMethod | None) -> None:
        self.mark_saved(method)
        self.element.blockSignals(True)
        self.element.setValue(method.element_mm if method is not None else 1.0)
        self.element.blockSignals(False)
        self.setEnabled(method is not None)

    def mark_saved(self, method: StripMethod | None) -> None:
        self._method, self.dirty = method, False

    def method(self) -> StripMethod | None:
        return replace(self._method, element_mm=self.element.value()) if self._method is not None else None


class StripPanel(RecipeLibraryActions, ComboLinkState, MethodFlow, TestPanelFrame):
    __test__ = False
    noun = "시편"
    applies_empty = "띠 시편이 없습니다. 시편 설계 탭에서 만드세요."
    form_fields = ("element_mm",)
    check_labels = {"element_size": "요소 크기"}
    fixes = {"element_size": ("jig", "element_mm", "요소가 너무 큽니다 — 요소 크기를 줄이세요.")}

    def __init__(self, ctx: PanelContext) -> None:
        super().__init__(ctx.label, "띠 시편을 벌리는 시험입니다.", None, titles=cm.step_titles(self.noun))
        self.init_flow(ctx)
        self.method_editor = StripForm()
        self.add_tab("jig", self.method_editor, "지그·메쉬")
        self.add_flow_tabs()
        self.side = QLabel("")
        self.set_side_view(self.side, "옆면")
        self.start_flow()

    def takes(self, package: Any) -> bool:
        return is_tape(package)

    def default_method(self, method_id: str) -> StripMethod:
        return StripMethod(method_id, self.tests[0], applies_to=self.valid_targets(method_id, self._packages))

    def preview_builder(self, method: StripMethod):  # noqa: ANN201
        return lambda package, _key: (self.svc.build(method, package), {
            "quality": {"n_nodes": 8, "n_elements": 1, "min_scaled_jacobian": 1.0, "max_aspect_ratio": 1.0},
            "side": f"{package.package_id} 옆면"})

    def draw_side(self, summary: dict[str, Any] | None) -> None:
        self.side.setText(summary["side"] if summary else "")

    def focus_field(self, tab: str, key: str | None, entry: ModelEntry) -> None:
        self.method_editor.element.setFocus(Qt.OtherFocusReason)

    def library_dirty(self) -> bool:
        return self.method_editor.dirty


# ---------------------------------------------------------------- 도우미

@pytest.fixture
def register():
    """연결 어댑터를 등록하는 함수(시험이 끝나면 지운다)."""
    TEST_KINDS.register(STRIP)

    def add(link: RecipeLink) -> RecipeLink:
        RECIPE_LINKS.register(link)
        return link
    yield add
    RECIPE_LINKS.unregister("strip")
    TEST_KINDS.unregister(STRIP.test_id)


def _app(tmp_path, link: RecipeLink, coupons: tuple[str, ...] = ("dcb", "enf")):  # noqa: ANN001, ANN202
    """적층 PKG 2개(굽힘 방법·케이스 포함) + 테이프 시편 프로젝트. 시험 레시피 저장소는 쓰지 않는다."""
    app = make_combo_project(tmp_path, rig=False).app()
    for kind in coupons:
        app.project_service.update_package(tape_package(f"{kind}_a", default_coupon(kind)))      # type: ignore[arg-type]
    svc = StripService(link, app.project_service)
    app.recipe_links.attach("strip", svc)
    return SimpleNamespace(project_service=app.project_service, recipe_links=app.recipe_links, recipe_library=None), svc


def _panel(app: Any) -> StripPanel:
    panel = StripPanel(PanelContext(app, tab="strip", label="띠", kinds=(STRIP,)))
    panel.resize(1280, 720)
    panel.show()
    return panel


def _press(btn) -> None:  # noqa: ANN001
    assert btn.isEnabled() and btn.isVisibleTo(btn.window()), btn.text()
    btn.setFocus()
    QTest.keyClick(btn, Qt.Key_Space)


def _run(panel: StripPanel, btn, pump) -> None:  # noqa: ANN001
    _press(btn)
    assert pump(lambda: not panel.task_busy(), 60), panel.message.text()


def _spin(spin, text: str) -> None:  # noqa: ANN001
    spin.setFocus()
    QTest.keyClick(spin.lineEdit(), Qt.Key_A, Qt.ControlModifier)
    QTest.keyClicks(spin.lineEdit(), text)
    QTest.keyClick(spin.lineEdit(), Qt.Key_Return)


def _col(table: QTableWidget, col: int) -> list[str]:
    return [table.item(r, col).text() for r in range(table.rowCount())]


def _texts(w: QWidget) -> str:
    """위젯과 자식의 글·툴팁·표 머리글을 모두 이은 글."""
    out = []
    for x in [w, *w.findChildren(QWidget)]:
        out.append(x.toolTip())
        text = getattr(x, "text", None)
        if callable(text):
            out.append(str(text()))
        if isinstance(x, QTableWidget):
            out += [x.horizontalHeaderItem(c).text() for c in range(x.columnCount()) if x.horizontalHeaderItem(c)]
    return "\n".join(t for t in out if t)


# ---------------------------------------------------------------- 만들기 → 저장 → 미리보기 → 확정 → 케이스

def test_other_kind_runs_the_whole_flow(qapp, tmp_path, pump, register):
    app, svc = _app(tmp_path, register(StripLink()))
    ps = app.project_service
    bend = app.recipe_links.service("bend")
    bend_before = bend.method("bend_std")
    panel = _panel(app)
    assert [panel.tabs.tabText(i) for i in range(panel.tabs.count())] == [
        "지그·메쉬", "케이스별 하중", "대상 시편", "시편별 확정 현황"]
    assert [s.text().split(":")[0][2:] for s in panel.steps.steps] == ["① 시험 조건", "② 대상 시편 검사", "③ 시편별 확정"]
    assert panel.method_id is None and not panel.generate_btn.isEnabled()

    # 만들기: 이 화면이 다루는 시편만 대상(적층 PKG는 목록에도 없다)
    _press(panel.new_btn)
    assert svc.methods() == ("strip_std",) and svc.applies_to("strip_std") == ("dcb_a", "enf_a")
    assert "대상 시편 dcb_a, enf_a" in panel.message.text()
    t = panel.applies.table
    assert _col(t, A_PKG) == ["dcb_a", "enf_a"] and _col(t, A_KIND) == ["DCB", "ENF"]
    assert panel.recipe_combo.currentText() == "strip_std · 확정 0/2" and panel.steps.states[1] == TODO

    # 폼 편집 → [미리보기]가 먼저 저장, 메쉬 검사 실패 → 고칠 칸으로
    _spin(panel.method_editor.element, "5")
    assert panel.unsaved and panel.library_dirty() and svc.method("strip_std").element_mm == 1.0
    _run(panel, panel.generate_btn, pump)
    assert svc.method("strip_std").element_mm == 5.0 and not panel.unsaved
    assert all(x.startswith("실패 · element_size") for x in _col(t, A_PREVIEW)) and panel.steps.states[1] == REDO
    assert panel.issue_list.item(0).text() == "✕ 요소 크기 · dcb_a"         # 위치 조건이 없는 시험은 조건 글도 없다
    assert "요소가 커서" in panel.warn_label.text() and panel.side.text() == ""
    panel.show_tab("applies")
    _press(panel.issue_field_btn)
    assert panel.tabs.currentWidget() is panel.method_editor and panel.method_editor.element.hasFocus()

    # 고쳐서 통과 → 3D·옆 그림
    _spin(panel.method_editor.element, "1.2")
    assert _col(t, A_PREVIEW) == ["변경됨", "변경됨"]
    _run(panel, panel.generate_btn, pump)
    assert _col(t, A_PREVIEW) == ["통과 1/1", "통과 1/1"] and panel.steps.states[1] == DONE
    assert panel.side.text() == "dcb_a 옆면" and panel.view_title.text() == "strip_std--dcb_a"
    assert panel.model_combo.itemText(0) == "✓ dcb_a" and panel.viewer.canvas.faces.shape[0] > 0

    # 확정 전에 만든 케이스는 확정하면 확정 모델이 반영되고, 확정 뒤에 만든 케이스는 바로 반영된다
    panel.show_tab("loads")
    _press(panel.loads.add_btn)
    case = ps.load().case("strip_std_dcb_a")
    assert case is not None and case.condition_id == "strip_std" and case.test_recipe_id is None
    _run(panel, panel.confirm_btn, pump)
    assert _col(t, A_STATE) == ["확정", "확정"] and _col(t, A_CASES)[0] == "1"
    assert list(panel.steps.states) == [DONE, DONE, DONE]
    assert panel.state_badge.text() == "확정됨 · 2/2" and not panel.confirm_btn.isEnabled()
    assert ps.load().case("strip_std_dcb_a").test_recipe_id == "strip_std--dcb_a"
    panel.show_tab("loads")
    panel.loads.table.clearSelection()
    panel.loads.new_pkg.setCurrentIndex(panel.loads.new_pkg.findData("enf_a"))
    _press(panel.loads.add_btn)
    assert ps.load().case("strip_std_enf_a").test_recipe_id == "strip_std--enf_a"

    # 복사·전환·삭제(쓰는 케이스가 있으면 거절), 폼을 고치면 다시 확정
    panel.confirm_delete = lambda _t: True
    _press(panel.delete_btn)
    assert "strip_std_dcb_a" in panel.message.text() and "strip_std" in svc.methods()
    _press(panel.copy_btn)
    assert panel.method_id == "strip_std_2" and svc.method("strip_std_2").element_mm == 1.2
    _press(panel.delete_btn)
    assert svc.methods() == ("strip_std",) and panel.method_id == "strip_std"
    _spin(panel.method_editor.element, "1")
    assert panel.flush("시험")
    panel.reload_project()
    assert _col(t, A_STATE) == ["다시 확정 필요"] * 2 and "다시 확정" in panel.notice.text()

    # 굽힘 방법·케이스는 그대로
    assert bend.method("bend_std") == bend_before
    assert ps.load().case("bend_a_front").bend_recipe_id is None


def test_other_kind_without_targets(qapp, tmp_path, register):
    app, svc = _app(tmp_path, register(StripLink()), coupons=())
    panel = _panel(app)
    assert panel.applies.table.rowCount() == 0
    assert panel.applies.table.placeholder == StripPanel.applies_empty
    _press(panel.new_btn)
    assert svc.applies_to("strip_std") == () and not panel.generate_btn.isEnabled()
    assert not panel.apply_and_generate()
    assert panel.message.text() == "대상 시편이 없습니다 — 대상 시편 탭에서 켜세요."


# ---------------------------------------------------------------- 부르는 말

@pytest.mark.parametrize(("word", "pair", "want"), [
    ("PKG", "을/를", "PKG를"), ("PKG", "이/가", "PKG가"), ("PKG", "은/는", "PKG는"),
    ("시편", "을/를", "시편을"), ("시편", "이/가", "시편이"), ("시편", "은/는", "시편은"), ("시료", "이/가", "시료가")])
def test_josa(word, pair, want):
    assert cm.josa(word, pair) == want


def test_default_noun_texts_stay_and_coupon_texts_read_well(qapp):
    assert cm.step_titles() == ("① 시험 조건", "② 대상 PKG 검사", "③ PKG별 확정")
    applies, matrix, loads = AppliesTable(), ComboMatrix(), CaseLoadTable(combo=True)
    assert applies.table.placeholder == "프로젝트에 PKG가 없습니다. 시편 설계 탭에서 만드세요."
    assert "☑ = 이 시험 레시피를 그 PKG에 적용(바꾸면 바로 저장). 케이스가 있는 PKG는 뺄 수 없습니다." in _texts(applies)
    assert [loads.table.horizontalHeaderItem(c).text() for c in range(7)] == list(COMBO_HEADS)
    for w in (AppliesTable(noun="시편"), ComboMatrix(noun="시편"), CaseLoadTable(combo=True, noun="시편")):
        text = _texts(w)
        assert "PKG" not in text and "시편 시편" not in text, text
        assert not any(bad in text for bad in ("시편를", "시편가", "시편는")), text
    assert "시편은 뺄 수 없습니다" in _texts(AppliesTable(noun="시편"))
    assert AppliesTable(noun="시편").table.placeholder == "프로젝트에 시편이 없습니다. 시편 설계 탭에서 만드세요."
    assert matrix.table is not None


def test_panel_texts_use_the_noun(qapp, tmp_path, pump, register):
    app, _svc = _app(tmp_path, register(StripLink()))
    panel = _panel(app)
    _press(panel.new_btn)
    tip = panel.confirm_btn.toolTip()
    assert "대상 시편 중 확정 안 된 시편별 시험 모델" in tip
    _run(panel, panel.confirm_btn, pump)
    panel.show_tab("loads")
    _press(panel.loads.add_btn)
    panel.confirm()
    assert panel.message.text() == "이 시험 레시피의 대상 시편은 모두 확정됐습니다."
    text = _texts(panel)
    assert not any(bad in text for bad in ("시편를", "시편가", "시편는", "시편 시편"))
    # 하중 추가 안내에 붙는 확정 모델 글은 `application/recipe_links`가 만든다(부르는 말을 모른다)
    left = [x for x in text.splitlines() if "PKG" in x.replace("PKG별 시험 모델 strip_std--", "")]
    assert not left, left
    assert panel.loads.table.cellWidget(0, C_PKG).currentData() == "dcb_a"


def test_other_kind_saves_only_the_edited_values(qapp, tmp_path, pump, register):
    """`MethodFlow`를 물려받기만 하면 고친 칸만 저장하고, 안 고친 폼은 지금 값으로 맞춘다(시험 종류의 코드가 더 필요 없다)."""
    app, svc = _app(tmp_path, register(StripLink()))
    panel = _panel(app)
    _press(panel.new_btn)
    _spin(panel.method_editor.element, "1.2")
    svc.save_method(replace(svc.method("strip_std"), note="밖에서"))           # 폼에 없는 칸을 도구나 다른 창이 바꿨다
    _run(panel, panel.generate_btn, pump)
    assert (svc.method("strip_std").element_mm, svc.method("strip_std").note) == (1.2, "밖에서")
    svc.save_method(replace(svc.method("strip_std"), element_mm=0.8))
    _run(panel, panel.confirm_btn, pump)
    assert svc.method("strip_std").element_mm == panel.method_editor.element.value() == 0.8
    _spin(panel.method_editor.element, "0.9")
    svc.save_method(replace(svc.method("strip_std"), element_mm=1.1))
    _run(panel, panel.generate_btn, pump)
    assert svc.method("strip_std").element_mm == 0.9
    assert "다른 곳에서도 바꾼 값은 화면 값으로 저장했습니다: element_mm" in panel.message.text()


# ---------------------------------------------------------------- 속도를 계산하는 시험

def test_velocity_is_read_only_when_the_link_computes_it(qapp, tmp_path, register):
    app, svc = _app(tmp_path, register(AutoStripLink()))
    ps = app.project_service
    panel = _panel(app)
    _press(panel.new_btn)
    panel.show_tab("loads")
    _press(panel.loads.add_btn)
    t, cid = panel.loads.table, "strip_std_dcb_a"
    vel, ts = t.item(0, COMBO_COL["velocity"]), t.item(0, COMBO_COL["dt2ms"])
    assert vel.text() == "80" and vel.toolTip() == VELOCITY_AUTO_TIP and not vel.flags() & Qt.ItemIsEditable
    assert ts.flags() & Qt.ItemIsEditable
    assert panel.loads.bulk_apply("velocity", "5") == 0                     # 일괄 편집도 건너뛴다
    # 그사이 다시 계산된 속도는 다른 칸을 저장해도 표의 옛 값으로 돌아가지 않는다
    case = ps.load().case(cid)
    ps.update_case(replace(case, load=tuple(sorted({**dict(case.load), "velocity": 95.0}.items()))))
    ts.setText("-1e-7")
    _press(panel.load_save_btn)
    assert dict(ps.load().case(cid).load) == {"dt2ms": -1e-7, "end_time": 0.02, "velocity": 95.0}
    assert panel.loads.table.item(0, COMBO_COL["velocity"]).text() == "95"


@pytest.mark.parametrize("base_has_hook", [False, True])
def test_velocity_stays_editable_for_other_kinds(qapp, tmp_path, monkeypatch, register, base_has_hook):
    """기본형에 `auto_load`(None)가 있든 없든 다시 정의하지 않은 연결·연결 없는 시험은 지금처럼 고칠 수 있다."""
    if base_has_hook:
        monkeypatch.setattr(RecipeLink, "auto_load", lambda *_a: None, raising=False)
    app, _svc = _app(tmp_path, register(StripLink()))
    bend = app.project_service.load().case("bend_a_front")
    unlinked = replace(bend, case_id="other", test_id="unknown.test@1")
    assert link_for(unlinked) is None
    table = CaseLoadTable()
    table.load([bend, unlinked, replace(bend, case_id="strip", test_id=STRIP.test_id)])
    for r in range(3):
        it = table.table.item(r, table.col["velocity"])
        assert it.flags() & Qt.ItemIsEditable and it.toolTip() == ""
    assert QApplication.instance() is qapp


def test_applies_check_uses_the_space_key(qapp, tmp_path, register):
    app, svc = _app(tmp_path, register(StripLink()))
    panel = _panel(app)
    _press(panel.new_btn)
    panel.show_tab("applies")
    t = panel.applies.table
    t.setFocus()
    t.setCurrentCell(1, A_PKG)
    QTest.keyClick(t, Qt.Key_Space)
    assert svc.applies_to("strip_std") == ("dcb_a",) and t.item(1, A_ON).checkState() == Qt.Unchecked
    assert panel.recipe_combo.currentText() == "strip_std · 확정 0/1"
