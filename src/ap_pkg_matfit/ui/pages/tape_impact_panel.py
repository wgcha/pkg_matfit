"""테이프 고속 시험 탭(`TapeImpactPanel`, 계약 stage28-tape-impact §10): 듀폰 프레임 시편의 시험 레시피.

하위 탭: 시험기(`RigBox`, 소형충격과 같은 칸) → 지그·치수(`TapeImpactEditor`) → 케이스별 하중 → 대상 시편 → 시편별 확정 현황.
방법 고르기·저장·미리보기·확정과 시편이 없을 때의 안내는 테이프 정적과 같은 `tape_panel.SpecimenFlow`다. 여기는 시험기 칸과의 연결,
시험기 장면이 있는 3D, 하중 표의 어림 줄만 둔다.

어림 줄은 고른 케이스(없으면 첫 케이스)의 하중을 화면의 시험 조건으로 푼 빠른 계산이다. 칸을 고칠 때마다 `ESTIMATE_MS` 뒤에 한 번
계산하고 같은 값은 다시 풀지 않는다(`tape_impact_model.estimate`).

지그를 세운 전단 시험의 탭(`TapeShearPanel`)은 이 클래스에서 방향(`dupont`), 폼, 도식, 어림 줄의 계산만 바꾼다.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ap_pkg_matfit.application.dupont_layout import NORMAL, DupontLayout
from ap_pkg_matfit.application.plan_builder import DEFAULT_MATERIAL_MODEL
from ap_pkg_matfit.application.recipe_combos import condition_method
from ap_pkg_matfit.domain.dupont_spec import TapeImpactMethod
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.geometry import material_modes
from ap_pkg_matfit.domain.labels import MESH_CHECK_KO
from ap_pkg_matfit.ui import chit_model, combo_model as cm
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.mesh_view import MeshViewer
from ap_pkg_matfit.ui.pages.case_loads import LOAD_LABELS
from ap_pkg_matfit.ui.pages.combo_tabs import ComboLinkState
from ap_pkg_matfit.ui.pages.coupon_editor import FRAME
from ap_pkg_matfit.ui.pages.material_table import column_head
from ap_pkg_matfit.ui.pages.recipe_library_actions import RecipeLibraryActions
from ap_pkg_matfit.ui.pages.recipe_steps import TODO
from ap_pkg_matfit.ui.pages.rig_box import RigBox
from ap_pkg_matfit.ui.pages.tape_impact_editor import TapeImpactEditor
from ap_pkg_matfit.ui.pages.tape_panel import SpecimenFlow
from ap_pkg_matfit.ui.pages.test_panel import PanelContext, TestPanelFrame, say
from ap_pkg_matfit.ui.tape_impact_diagram import TapeImpactDiagram
from ap_pkg_matfit.ui.tape_impact_model import LoadEstimate, estimate, material_fields, missing_values

DESCRIPTION = ("시험기와 듀폰 지그의 조건을 정하고 대상 시편을 고른 뒤 [미리보기]로 시편마다 메쉬를 검사하고 "
               "[시험 레시피 확정]으로 시편별 시험 모델을 확정합니다.")
EMPTY_TEXT = "듀폰 프레임 시편이 없습니다. [듀폰 프레임 만들기]를 누르세요."
NO_RIG = "먼저 시험기를 가져오거나 [내장 표준 시험기 쓰기]를 누르세요."
LOAD_HINT = ("속도는 팁이 때리는 속도이고 질량은 떨어지는 쪽 전체의 질량입니다(시험 레시피와 무관, 다시 확정 불필요). 종료 시간은 시험 "
             "데이터가 있으면 저장할 때 데이터의 끝에 맞추고, 값을 넣으면 그 값으로 고정하며, 비우면 자동으로 돌아갑니다. Time step은 "
             "DT2MS로, 음수면 mass scaling이 걸립니다(비우면 쓰지 않음).")
PANEL_MIN_HEIGHT = 900          # 낮은 창에서도 지그 칸 여러 줄과 도식이 함께 보이게
LEFT_WIDTH = 705                # 왼쪽 카드의 최소 폭: 1280 폭 창에서 시험기 표의 역할 칸과 지그 칸 세 줄이 잘리지 않게
LOAD_CAPS = {0: 104, 1: 120, 2: 112, 3: 72, 4: 60, 5: 96}    # 하중 표의 열 폭 상한(케이스는 남는 폭만큼 더 넓힌다)
ESTIMATE_MS = 250
NO_ESTIMATE = "어림할 수 없습니다"
_MESH = "mesh.metal_size_mm"
FIXES: Mapping[str, tuple[str | None, str | None, str]] = {
    "scaled_jacobian": ("jig", _MESH, "찌그러진 요소가 있습니다 — 지그·치수에서 지그 판·창판의 메쉬 크기를 줄이세요."),
    "aspect_ratio": ("jig", _MESH, "가늘고 긴 요소가 있습니다 — 지그·치수에서 지그 판·창판의 메쉬 크기를 줄이거나 두께를 나누는 "
                                   "요소 수를 줄이세요."),
    "volume": ("jig", _MESH, "메쉬가 치수대로 만들어지지 않았습니다 — 지그·치수에서 메쉬 크기를 줄이세요."),
    "id_range": ("rig", None, "새로 만든 요소의 번호가 시험기의 번호와 겹칩니다 — 시험기 탭에서 시험기 파일을 확인하세요."),
    "tie_gap": ("jig", "supports.thickness_mm", "받침이 스테이지나 지그 판에 닿지 않습니다 — 받침 높이를 확인하세요."),
    "tip_gap": ("jig", "tip.initial_gap_mm", "팁과 창판 사이가 처음 틈과 다릅니다 — 처음 틈과 끝 R을 확인하세요."),
    "penetration": ("jig", "tip.diameter_mm", "부품이 겹친 채 시작합니다 — 팁 지름과 구멍, 위치를 확인하세요."),
    "shared_interface_nodes": ("jig", "mesh.tape_width_elements", "테이프의 절점이 두 판과 맞지 않습니다 — 지그·치수의 메쉬 크기를 "
                                                                  "확인하세요."),
    "rig_clearance": ("rig", None, "새로 만든 부품이 시험기의 파트와 겹칩니다 — 시험기 탭에서 시험기 파일에 남은 옛 지그나 팁의 역할을 "
                                   "'빼기'로 바꾸거나 장착 중심을 확인하세요."),
}
PART_NAMES = {"지그 지지": "받침", "받침판": "듀폰 지그 판", "충격체 팁": "팁"}      # 3D 범례의 소형충격 이름 → 이 시험의 이름


class TapeImpactPanel(RecipeLibraryActions, ComboLinkState, SpecimenFlow, TestPanelFrame):
    """방법·대상 시험 탭(테이프 고속)."""
    noun = "시편"
    applies_empty = EMPTY_TEXT
    design_hint = "시편 설계 탭에서 듀폰 프레임 시편을 만드세요"
    design_kinds = (FRAME,)
    targets_text = "창판이 벗어나지 않은 듀폰 프레임 시편만"     # 새 시험 레시피가 처음에 켜는 시편(`first_targets`)
    form_fields = ("spec",)
    form_paths, specimen_paths = "spec.", "frame."
    check_labels = MESH_CHECK_KO
    fixes = FIXES
    dupont: DupontLayout = NORMAL                                 # 지그의 방향
    editor_type, diagram_type = TapeImpactEditor, TapeImpactDiagram

    def __init__(self, ctx: PanelContext, parent: QWidget | None = None) -> None:
        super().__init__(ctx.label or "시험", DESCRIPTION, parent, titles=cm.step_titles(self.noun))
        self.init_flow(ctx)
        self._rigs: dict[str, tuple[Any, Any]] = {}               # 방법 ID → 그 시험기의 (설정, 파트)
        self._drawn: Any = None                                   # 3D에 지금 그려 둔 미리보기 모델(시험기만 보일 때는 None)
        self.new_btn.setToolTip(f"시험기 탭에서 고른 시험기와 처음 지그 값으로 새 시험 레시피를 만들고 {self.targets_text} 대상으로 켭니다.")
        self.issue_field_btn.setToolTip("이 실패를 고칠 입력 칸(시험기, 지그·치수 또는 시편 설계 탭)으로 이동합니다.")
        self.generate_btn.setToolTip("시편·시험기·지그 편집을 저장하고 대상 시편마다 메쉬를 만들어 검사합니다(덱은 만들지 않습니다).")

        self.rig_box = RigBox(ctx.app, say=self.say, run_task=self._run_rig_task, viewer=self._rig_viewer,
                              snapshots=self._snapshots)
        self.add_tab("rig", self.rig_box)
        self.add_form_tab(self.editor_type())
        self.add_flow_tabs()
        self.loads.hint.setText(LOAD_HINT)
        self.loads.table.set_caps(LOAD_CAPS, grow=0)
        self.estimate_label, self.estimate_warning = QLabel(""), QLabel("")
        lay = self.loads.layout()
        for lab in (self.estimate_label, self.estimate_warning):
            lab.setWordWrap(True)
            lay.insertWidget(lay.indexOf(self.loads.hint), lab)                      # type: ignore[attr-defined]
        self._estimate_timer = QTimer(self)
        self._estimate_timer.setSingleShot(True)
        self._estimate_timer.setInterval(ESTIMATE_MS)
        self._estimate_timer.timeout.connect(self.refresh_estimate)
        self.make_frame_btn = QPushButton("듀폰 프레임 만들기")
        self.make_frame_btn.setToolTip("시편 설계 탭을 열어 듀폰 프레임 시편을 만듭니다.")
        theme.set_role("primary", self.make_frame_btn)
        self.make_frame_btn.clicked.connect(lambda: self.pkg_tab_requested.emit())
        self._empty_row = QWidget()
        row = QHBoxLayout(self._empty_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.make_frame_btn)
        row.addStretch(1)
        applies: QVBoxLayout = self.applies.layout()                                 # type: ignore[assignment]
        applies.insertWidget(1, self._empty_row)

        self.set_diagram(self.diagram_type())
        self.split.widget(0).setMinimumWidth(LEFT_WIDTH)
        self.rig_box.saved.connect(self._rig_saved)
        self.rig_box.imported.connect(self._rig_imported)
        self.tabs.currentChanged.connect(self._tab_changed)
        for signal in (self.method_editor.edited, self.loads.edited, self.loads.table.itemSelectionChanged):
            signal.connect(self._estimate_timer.start)
        self.rig_box.reload()
        self.start_flow()

    # 탭 묶음의 높이는 숨은 탭의 최소 높이도 따른다: 이 탭이 보일 때만 높여 다른 시험의 화면이 길어지지 않게 한다
    def showEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt 이름)
        self.setMinimumHeight(PANEL_MIN_HEIGHT)
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt 이름)
        self.setMinimumHeight(0)
        super().hideEvent(event)

    # ================================================================ 시험기(`RigBox`에 주는 것)
    def _run_rig_task(self, what: str, fn: Callable[[], Any], done: Callable[[Any], None]) -> bool:
        return self.run_task(what, fn, done, buttons=(self.new_btn, self.copy_btn, self.delete_btn))

    def _on_rig_tab(self) -> bool:
        return self.tabs.currentIndex() == self.tab_index("rig")

    def _rig_viewer(self, title: str) -> MeshViewer:
        self._drawn = None
        if title:
            self.view_title.setText(title)
        return self.viewer

    def _snapshots(self) -> list[tuple[str, str]]:
        """확정본(조합 ID, 폴더), 지금 확정인 것부터."""
        return [(st.combo_id, self.dupont.folder.snapshot_dir(st.combo_id, st.recipe_hash))
                for st in sorted((s for s in self._statuses if s.recipe_hash), key=lambda s: s.state != "확정")]

    def _rig_saved(self) -> None:
        """시험기의 역할이나 장착 설정이 바뀌었다: 미리보기와 확정이 달라진다(고치던 지그 칸은 그대로 둔다)."""
        self._read()
        blocked = self.applies.blockSignals(self._on_rig_tab())      # 시험기 탭에서는 3D에 시험기를 그대로 보인다
        self._fill_applies()
        self.applies.blockSignals(blocked)
        self._fill_matrix()
        self.refresh_steps()
        self.refresh_diagram()                                       # 받침이 스테이지 위에 있는지 다시 본다

    def _rig_imported(self) -> None:
        self.reload_project()
        self.show_tab("rig")

    def _tab_changed(self, _i: int) -> None:
        if self._on_rig_tab():
            rec = self.rig_box.current_rig()
            if rec is not None:
                self.rig_box.show_rig(rec)
        elif self.view_title.text().startswith("시험기"):
            self.show_package(self._shown_pkg)
        self.refresh_estimate()

    def reload(self) -> None:
        """시험기 목록과 방법·조합·케이스를 다시 읽는다(선택 유지, 폼 편집은 먼저 저장)."""
        self.rig_box.reload(show=self._on_rig_tab())
        self.reload_project()

    # ================================================================ 대상·새 방법
    def takes(self, package: Any) -> bool:
        return getattr(package, "frame", None) is not None

    def first_targets(self, packages: Sequence[Any]) -> Sequence[Any]:
        """새 시험 레시피에 처음 켤 시편: 창판을 벗어나게 붙인 전단용 시편은 이 시험에 쓸 수 없어 뺀다."""
        return [p for p in packages if not p.frame.panel_shift_b_mm]

    def usable_packages(self) -> Sequence[Any]:
        """켠 시편이 없으면 처음에 켤 만한 시편만 센다: 다른 방향의 시편뿐이면 시편 설계로 보낸다."""
        m = self.method()
        return self._packages if m is not None and m.applies_to else self.first_targets(self._packages)

    def fits(self, package: Any) -> bool:
        return self.takes(package) and bool(self.first_targets([package]))

    def valid_targets(self, method_id: str, packages: Sequence[Any]) -> tuple[str, ...]:
        return super().valid_targets(method_id, self.first_targets(packages))

    def new_method(self) -> str | None:
        """[새 시험 레시피]: 시험기 탭의 시험기가 있어야 한다."""
        self.rig_box.flush_interface()
        if self.rig_box.current_rig() is None:
            self.show_tab("rig")
            self.say(NO_RIG, "warning")
            return None
        return super().new_method()

    def default_method(self, method_id: str) -> TapeImpactMethod:
        """시험기 탭의 시험기와 처음 지그 값, 이 방향에 맞는 시편(`first_targets`)만 적용."""
        return self.svc.new_method(method_id, self.rig_box.current_rig().model.rig_id,
                                   self.valid_targets(method_id, self._packages))

    def after_read(self) -> None:
        """방법의 시험기 설정 사본을 지금 설정으로 본다: 미리보기와 확정은 지금 설정으로 만든다."""
        self._rigs = {}
        for mid, m in self._methods.items():
            rig = self.svc.current_rig_config(m.rig.rig_id)
            if rig is not None and rig != m.rig:
                self._methods[mid] = replace(m, rig=rig)
            if rig is not None:
                self._rigs[mid] = rig, self._app.rigs.get(rig.rig_id).model.parts
        self._empty_row.setVisible(not self.usable_packages())
        self._estimate_timer.start()

    def fill_form(self, method: Any) -> None:
        """지그 폼을 채우고 방법의 시험기를 시험기 탭에서도 고른다."""
        super().fill_form(method)
        combo = self.rig_box.rig_combo
        rid = method.rig.rig_id if method is not None else None
        if rid is not None and combo.currentData() != rid and combo.findData(rid) >= 0:
            self.rig_box.select_rig(rid, show=self._on_rig_tab())
        elif combo.currentData():
            self.rig_box.fill_drops(combo.currentData())          # 조합을 읽은 뒤라야 확정본의 보고를 찾는다

    def flush(self, why: str) -> bool:
        """시험기 칸의 기다리는 저장까지 한다."""
        return self.rig_box.flush_interface() and super().flush(why)

    def task_finished(self) -> None:
        super().task_finished()
        rig = self.rig_box.rig_combo.currentData()
        if rig:
            self.rig_box.fill_drops(rig)

    # ---- 라이브러리(`RecipeLibraryActions`)
    def library_dirty(self) -> bool:
        return self.method_editor.dirty or self.rig_box.interface_pending      # 하중 편집은 시험 레시피 값이 아니다

    def library_rigs(self) -> tuple[list[tuple[str, str]], str]:
        cb = self.rig_box.rig_combo
        return [(cb.itemData(i), cb.itemText(i)) for i in range(cb.count())], str(cb.currentData() or "")

    def show_library_method(self, method_id: str) -> None:
        self._method_id = method_id
        self.reload()                                   # 시험기가 늘었거나 설정이 바뀌었을 수 있어 시험기 목록부터

    # ================================================================ 단계·안내
    def refresh_steps(self) -> None:
        super().refresh_steps()
        if self.method() is None and self.rig_box.current_rig() is None:
            self.steps.set(0, TODO, "시험기 없음", "시험기 탭에서 시험기를 가져오거나 내장 표준 시험기를 쓰세요")
        changed = [f"⚠ {i.message}" for i in self._issues_by if i.severity == "warning" and str(i.path) == "rig"]
        if changed:
            self.show_notice([self.notice.text(), *changed])

    def _step_clicked(self, step: int) -> None:
        """①은 시험 레시피가 있으면 지그·치수, 없으면 시험기 탭. ②·③은 다른 시험과 같다."""
        if step == 1 and self.needs_design():
            self.pkg_tab_requested.emit()
        else:
            self.show_tab(("rig" if self.method() is None else "jig", "applies", "matrix")[step])

    # ================================================================ 3D(시험기 장면 위의 새 부품)
    def preview_summary(self, preview: Any) -> dict[str, Any]:
        return {"axis": preview.assembly.axis, "mesh": chit_model.mesh_arrays(preview.mesh),
                "scene": chit_model.scene_arrays(preview.rig_scene),
                "scene_kind": "경계면" if len(preview.rig_scene.quads) else "외곽 크기(bbox)"}

    def show_package(self, package_id: str | None) -> None:
        """고른 시편의 모델. 칸을 고칠 때마다 대상 표가 다시 부르므로, 이미 그린 모델이면 3D와 돌려 본 시점을 그대로 둔다."""
        entries = self._models.get((self._method_id or "", package_id or ""))
        if entries and entries[0] is self._drawn:
            self.show_warnings(self.package_warnings(package_id or ""))
            return
        self._drawn = None
        super().show_package(package_id)
        if not self._shown:
            self.viewer.info.setText("")
            rec = self.rig_box.current_rig() if self._on_rig_tab() else None
            if rec is not None:                                   # 미리보기 전의 시험기 탭은 시험기를 보인다
                self.rig_box.show_rig(rec)
        if self.diagram is not None:
            self.refresh_diagram()

    def show_model(self, idx: int) -> None:
        super().show_model(idx)
        s = self._shown[idx].summary if 0 <= idx < len(self._shown) else None
        if s is None:
            return
        nodes, elements, part_ids, parts = s["mesh"]
        axis, quads = s["axis"], s["scene"][1]
        self.viewer.set_chit(nodes, elements, part_ids, parts, s["scene"] if len(quads) else None,
                             label=f"새로 만든 요소 {len(elements):,} · 고정 시험기 {s['scene_kind']} {len(quads):,}",
                             home=chit_model.default_view(axis), impact_dir=chit_model.impact_direction(axis),
                             back=chit_model.rear_view(axis))
        names = {f"층 {material}": "창판" if name == "panel" else "테이프" for _p, name, role, material in parts if role == "layer"}
        canvas = self.viewer.canvas
        canvas.legend = [((PART_NAMES | names).get(text, text), color) for text, color in canvas.legend]
        self._drawn = self._shown[idx]

    def pick_fixes(self) -> None:
        super().pick_fixes()
        path, text = self._bad_values.get((self.method_id or "", self.shown_package), ("", ""))
        if path.partition(".")[0] == "rig":
            self.fixes = {**self.fixes, "__error__": ("rig", None, text)}

    def field_of(self, path: str) -> str:
        """재질의 값(`supports.material.e_mpa`)은 재질 칸에서 고친다."""
        head, found, _rest = path.partition(".material.")
        return f"{head}.material" if found else path

    # ================================================================ 변수 도식·어림 줄
    def _frame(self, package_id: str | None) -> Any:
        """시편의 치수. 그 시편이 없으면 None."""
        return next((p.frame for p in self._packages if p.package_id == package_id), None)

    def refresh_diagram(self) -> None:
        """도식과 폼의 검사는 오른쪽에 고른 시편(없으면 첫 시편)으로 한다."""
        shown = self._shown_pkg or next((p.package_id for p in self._packages), "")
        frame = self._frame(shown)
        self.method_editor.set_frame(shown, frame, self._rigs.get(self._method_id or ""))
        if isinstance(self.diagram, TapeImpactDiagram):
            self.diagram.show_setup(self.method_editor.spec(), frame, self.method_editor.values())

    def refresh_estimate(self) -> None:
        """하중 표의 어림 줄을 지금 화면 값으로 다시 쓴다(하중 탭을 볼 때만 계산한다)."""
        self._estimate_timer.stop()
        if self.tabs.currentIndex() != self.tab_index("loads"):
            return
        cases, rows = self.loads.cases, self.loads.selected_rows()
        line = warning = ""
        if cases:
            case = cases[rows[0] if rows else 0]
            line, warning = self._estimate_text(next(
                (c for c in self.loads.changed_cases() if c.case_id == case.case_id), case))
        for lab, text, tone in ((self.estimate_label, line, "neutral"), (self.estimate_warning, warning, "warning")):
            say(lab, text, tone)
            lab.setVisible(bool(text))

    def load_estimate(self, *load: Any) -> LoadEstimate:
        """(배치, 재료 필드, 속도 mm/s, 질량 t, 종료 시간 s) → 어림 줄과 경고."""
        return estimate(*load)

    def _estimate_text(self, case: Any) -> tuple[str, str]:
        """(어림 줄, 경고). 어림할 수 없으면 줄은 비우고 무엇을 고치면 되는지를 경고로."""
        head = f"{case.case_id}: "
        try:
            project = self._app.project_service.load()
            package_id = next((s.package_id for s in project.specimens if s.specimen_id == case.specimen_id), None)
            frame = self._frame(package_id)
            mid = condition_method(case.condition_id) if case.condition_id else None
            method = self._current_method() if mid == self._method_id else self._methods.get(mid or "")
            if frame is None or method is None:
                return "", f"⚠ {head}시험 레시피나 시편이 정해지지 않아 {NO_ESTIMATE} — 표의 조건과 시편 칸을 고르세요"
            missing = missing_values(frame, project.baseline.as_dict(), lambda p: column_head(p).split(" [")[0])
            if missing:
                return "", f"⚠ {head}{missing}"
            load = dict(case.load)                                # 비운 칸은 nan이다
            empty = [LOAD_LABELS[k] for k in ("velocity", "mass", "end_time") if not 0 < load.get(k, 0.0) < math.inf]
            if empty:
                return "", f"⚠ {head}{'·'.join(empty)} 값을 넣으세요(0보다 큰 숫자)"
            package = next(p for p in self._packages if p.package_id == package_id)
            model = self._app.registry.get("material", DEFAULT_MATERIAL_MODEL)
            asm = self.dupont.build_assembly(method.rig, self._app.rigs.get(method.rig.rig_id).model.parts, frame, method.spec)
            out = self.load_estimate(asm, material_fields(model, project.baseline, material_modes(package)),
                                     load["velocity"], load["mass"], load["end_time"])
        except MatfitError as e:
            return "", f"⚠ {head}{NO_ESTIMATE} — {e.issues[0].message if e.issues else e.message}"
        except (KeyError, ValueError, ZeroDivisionError):
            return "", f"⚠ {head}{NO_ESTIMATE} — 속도·질량·종료 시간의 값을 확인하세요"
        return head + out.line, "\n".join(f"⚠ {w}" for w in out.warnings)


__all__ = ["DESCRIPTION", "EMPTY_TEXT", "ESTIMATE_MS", "FIXES", "LOAD_HINT", "NO_RIG", "TapeImpactPanel"]
