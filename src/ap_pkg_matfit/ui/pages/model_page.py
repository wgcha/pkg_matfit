"""2. 모델 탭: 하위 탭 PKG(파라미터 적층 또는 상세 .k 가져오기) / 3점굽힘 / 소형충격(CHIT).

3점굽힘: 시험 종류별 지그 치수·충격체·하중 조건 편집,
[미리보기](고친 치수를 자동 저장한 뒤 model_only 제출 → 메쉬·검사) → [시험 레시피 확정].
두 시험 탭 위 단계 표시줄: ① PKG → ② 미리보기·검사 → ③ 시험 레시피 확정, 3D 메쉬 뷰어·xz 단면 그림, 메쉬 검사 결과(배지·표).

편집 값 검사는 `ProjectService.update_package`/`set_jig_overrides`/`set_impactor`/`update_case`가 한다."""
from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QGridLayout, QHBoxLayout, QLabel, QListWidgetItem, QPushButton, QSplitter,
                               QStackedWidget, QTabWidget, QTableWidgetItem, QWidget)

from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import _files, theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.mesh_view import JIG_COLORS, LAYER_COLORS, MeshViewer
from ap_pkg_matfit.ui.pages._recipe_picker import RecipePicker, case_list, checked
from ap_pkg_matfit.ui.pages.material_table import MaterialTable
from ap_pkg_matfit.ui.pages.bend_conditions import BendConditionTable
from ap_pkg_matfit.ui.pages.bend_recipe_panel import BendRecipePanel
from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO, TODO, RecipeSteps
from ap_pkg_matfit.ui.pages.chit_panel import ChitPanel
from ap_pkg_matfit.ui.pages.model_editors import JigEditor, PackageEditor
from ap_pkg_matfit.ui.pages.package_import_panel import PackageImportPanel
from ap_pkg_matfit.ui.pages.run_panel import RunPanel
from ap_pkg_matfit.ui.pages.test_tabs import TestTabs
from ap_pkg_matfit.ui.view_models import describe_error, to_project_relative
from ap_pkg_matfit.ui.widgets import empty_axes, make_canvas

_CHECK_KO = {"unit_system": "단위계", "unique_ids": "ID 중복", "jacobian_positive": "Jacobian > 0",
             "aspect_ratio": "종횡비", "shared_interface_nodes": "접합 경계 절점", "span_symmetry": "스팬 대칭",
             "mid_span_gap": "가압 간극", "initial_penetration": "초기 관통", "contact_sets": "접촉 세트"}


def _pending_panel(label: str) -> QWidget:
    """전용 입력 화면이 아직 없는 시험의 2. 모델 하위 탭 자리."""
    w = QWidget()
    lay = theme.page_layout(w)
    msg = QLabel(f"{label} 시험의 모델 입력 화면은 아직 없습니다. 케이스·하중 조건은 '3. 시험 케이스·데이터'에서 "
                 "편집합니다.")
    msg.setWordWrap(True)
    theme.muted(msg)
    lay.addWidget(msg)
    lay.addStretch(1)
    return w


def draw_section(fig, s: dict[str, Any] | None) -> None:
    """xz 단면: 층별 색, 지지·가압 원통, span·gap 치수 주석, 메쉬 격자선."""
    fig.clear()
    ax = fig.add_subplot(111)
    if not s:
        empty_axes(ax, "[미리보기]를 실행하면 단면이 표시됩니다.")
        return
    from matplotlib.patches import Circle, Rectangle

    pkg = s.get("package") or {}
    length = float(pkg.get("length_mm", 10.0))
    zs = [float(z) for z in s.get("layer_z") or [0.0]]
    layers = list(pkg.get("layers") or [])
    th = [round(b - a, 9) for a, b in zip(zs, zs[1:])]
    if [round(float(lay["thickness_mm"]), 9) for lay in reversed(layers)] == th:
        layers = list(reversed(layers))
    x0 = -length / 2
    spec = s.get("mesh_spec") or {}
    dx = float(spec.get("target_size_x_mm", 0.25))
    dz_max = float(spec.get("max_size_z_mm", 0.1))
    nmin = int(spec.get("min_elements_per_layer", 2))
    for i, (a, b) in enumerate(zip(zs, zs[1:])):
        name = layers[i]["name"] if i < len(layers) else f"layer{i}"
        ax.add_patch(Rectangle((x0, a), length, b - a, facecolor=LAYER_COLORS[i % len(LAYER_COLORS)],
                               edgecolor="#1F2937", linewidth=0.8, alpha=0.9, label=f"층 {name}"))
        nz = max(nmin, math.ceil((b - a) / dz_max - 1e-9))
        for k in range(1, nz):
            z = a + (b - a) * k / nz
            ax.plot([x0, -x0], [z, z], color="white", linewidth=0.35, alpha=0.8)
    nx = max(1, round(length / dx))
    for k in range(1, nx):
        x = x0 + length * k / nx
        ax.plot([x, x], [zs[0], zs[-1]], color="white", linewidth=0.35, alpha=0.8)
    labeled: set[str] = set()
    for j in s.get("jigs") or []:
        role = "punch" if j.get("role") == "punch" else "support"
        lab = "가압 지그" if role == "punch" else "지지 지그"
        ax.add_patch(Circle((float(j["center_x"]), float(j["center_z"])), float(j["radius"]),
                            facecolor=JIG_COLORS[role], edgecolor="#374151", linewidth=0.8, alpha=0.9,
                            label=None if lab in labeled else lab))
        labeled.add(lab)
    sup = sorted(float(j["center_x"]) for j in s.get("jigs") or [] if j.get("role") == "support")
    zb = min([float(j["center_z"]) - float(j["radius"]) for j in s.get("jigs") or []] + [zs[0]]) - 0.35
    if len(sup) >= 2:
        ax.annotate("", xy=(sup[0], zb), xytext=(sup[-1], zb),
                    arrowprops=dict(arrowstyle="<->", color="#374151", linewidth=1.0))
        ax.text((sup[0] + sup[-1]) / 2, zb - 0.08, f"span {sup[-1] - sup[0]:g} mm", ha="center", va="top",
                fontsize=8.5, color="#111827")
    punch = next((j for j in s.get("jigs") or [] if j.get("role") == "punch"), None)
    if punch is not None:
        gap = float(punch["center_z"]) - float(punch["radius"]) - zs[-1]
        px = float(punch["center_x"])
        ax.annotate(f"gap {gap:.2g} mm", xy=(px, zs[-1] + gap / 2), xytext=(px + 2.2, zs[-1] + 1.3),
                    fontsize=8.5, color="#92400E",
                    arrowprops=dict(arrowstyle="->", color="#92400E", linewidth=0.9))
    ax.text(-x0, zs[-1] + 0.08, f"t = {zs[-1] - zs[0]:g} mm", fontsize=8, color="#374151", va="bottom", ha="right")
    ax.set_aspect("equal")
    ax.set_xlim(x0 - 0.8, -x0 + 0.8)
    top = max([float(j["center_z"]) + float(j["radius"]) for j in s.get("jigs") or []] + [zs[-1]])
    ax.set_ylim(zb - 0.6, top + 0.3)
    theme.style_axes(ax, grid_axis="both")
    ax.set_xlabel("x [mm]")
    ax.set_ylabel("z [mm]")
    ax.set_title(f"xz 단면 · {(s.get('case') or {}).get('case_id', '')}")
    ax.legend(loc="upper left", ncol=2, fontsize=7.5)


def _same_geometry(a: Any, b: Any) -> bool:
    """편집기 PKG와 저장본 형상이 같은가(표 표시 자릿수 차이는 무시: 상대 1e-6)."""
    def close(x: float, y: float) -> bool:
        return math.isclose(float(x), float(y), rel_tol=1e-6, abs_tol=1e-9)
    return (close(a.length_mm, b.length_mm) and close(a.width_mm, b.width_mm) and len(a.layers) == len(b.layers)
            and all(la.name == lb.name and la.material == lb.material and close(la.thickness_mm, lb.thickness_mm)
                    for la, lb in zip(a.layers, b.layers)))


class ModelPage(QWidget):
    run_submitted = Signal(str)

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self._summaries: list[dict[str, Any]] = []
        self._run_id: str | None = None
        self.picker = RecipePicker(app.project_root, stacked=True)
        try:
            cases = [c.case_id for c in app.project_service.load().cases]
        except Exception:  # noqa: BLE001
            cases = []
        self.cases = case_list(cases)
        self.cases.setMaximumHeight(110)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        self.panel = RunPanel(app.run_service, root=app.project_root)
        self.table = theme.Table(["모델", "케이스", "노드", "요소", "최소 Jacobian", "최대 종횡비", "검사"],
                                 "모델을 생성하면 메쉬 품질이 표시됩니다.")
        self.model_combo = QComboBox()
        self.deck_btn = QPushButton("덱 폴더 열기")
        self.deck_btn.setEnabled(False)
        self.viewer = MeshViewer()
        self.section_canvas, self.section_fig = make_canvas(6, 3)
        draw_section(self.section_fig, None)
        self.view_tabs = QTabWidget()
        self.view_tabs.addTab(self.viewer, "3D 메쉬")
        self.view_tabs.addTab(self.section_canvas, "xz 단면")
        self.checks_box = QWidget()
        self.checks_grid = QGridLayout(self.checks_box)
        self.checks_grid.setContentsMargins(0, 0, 0, 0)
        self.checks_grid.setHorizontalSpacing(6)
        self.checks_grid.setVerticalSpacing(6)

        self.package_editor = PackageEditor()
        self.jig_editor = JigEditor()
        self.generate_btn = QPushButton("미리보기")
        theme.set_role("primary", self.generate_btn)
        self.generate_btn.setToolTip("고친 치수·층·지그·하중(가져온 패키지면 연결·장착면·배치)을 프로젝트에 저장하고 "
                                     "해석 모델(model_only)을 만들어 검사합니다. 확정은 [시험 레시피 확정]에서 합니다.")
        self._bend_confirm_after = False       # [시험 레시피 확정]이 미리보기를 먼저 돌리는 중
        self._bend_preview_failed = False
        self._jig_dirty = False                # 지그·하중 편집이 아직 프로젝트에 저장되지 않음
        self._pkg_dirty = False                # PKG 칸 편집이 아직 [PKG 저장]되지 않음
        self._pkg_loading = False
        self.apply_message = QLabel("")
        self.apply_message.setWordWrap(True)
        theme.muted(self.apply_message)
        gen = QWidget()
        gl = theme.page_layout(gen)
        gl.setContentsMargins(0, 8, 0, 0)
        gl.addWidget(QLabel("레시피(프로젝트 입력·메쉬 설정 출처)"))
        gl.addWidget(self.picker)
        gl.addWidget(QLabel("케이스 선택(비우면 첫 케이스)"))
        gl.addWidget(self.cases)
        gl.addWidget(self.message)
        gl.addWidget(self.panel, 1)
        # ---- 2단계 하위 탭: PKG / 3점굽힘 / 소형충격. PKG는 한 번 만들어 두 시험이 같이 쓴다.
        # PKG: 파라미터 적층(층 두께·재료) 또는 상세 .k 가져오기 중 택1
        self.kind_combo = QComboBox()
        self.kind_combo.addItem("파라미터 적층(층 두께·재료)", "layered")
        self.kind_combo.addItem("상세 모델 가져오기(패키지 .k)", "imported")
        self.import_panel = PackageImportPanel(app)
        self.pkg_stack = QStackedWidget()
        self.pkg_stack.addWidget(self.package_editor)
        self.pkg_stack.addWidget(self.import_panel)
        self.pkg_save_btn = QPushButton("PKG 저장")
        theme.set_role("primary", self.pkg_save_btn)
        self.pkg_message = QLabel("")
        self.pkg_message.setWordWrap(True)
        theme.muted(self.pkg_message)
        pkg_card, pl = theme.card("PKG", "파라미터로 층을 쌓거나 상세 패키지 .k를 가져옵니다. 저장한 PKG는 "
                                         "3점굽힘과 소형충격에서 조건별로 안착해 씁니다.", spacing=8)
        krow = QHBoxLayout()
        krow.addWidget(QLabel("만드는 방법"))
        krow.addWidget(self.kind_combo)
        krow.addStretch(1)
        pl.addLayout(krow)
        pl.addWidget(self.pkg_stack, 1)
        mat_title = QLabel("재료 물성(기준값)")
        mat_title.setObjectName("cardTitle")
        pl.addWidget(mat_title)
        self.material_table = MaterialTable()
        self.material_table.setMinimumHeight(150)
        pl.addWidget(self.material_table)
        self.package_editor.layers_changed.connect(self.refresh_materials)
        self.package_editor.layers_changed.connect(lambda: self._pkg_edited())
        self.package_editor.table.itemChanged.connect(lambda _it: self._pkg_edited())
        for sp in (self.package_editor.length_spin, self.package_editor.width_spin):
            sp.valueChanged.connect(lambda _v: self._pkg_edited())
        prow = QHBoxLayout()
        prow.addWidget(self.pkg_save_btn)
        prow.addWidget(self.pkg_message, 1)
        pl.addLayout(prow)
        pkg_page = QWidget()
        ppl = theme.page_layout(pkg_page)
        ppl.addWidget(pkg_card, 1)
        self.kind_combo.currentIndexChanged.connect(lambda _i: self._kind_changed())
        self.pkg_save_btn.clicked.connect(self.save_package)

        # 3점굽힘: 지그·하중 + 모델 생성(가운데) / 모델 보기·메쉬 검사(오른쪽)
        jig_tab = QWidget()
        jl = theme.page_layout(jig_tab)
        jl.setContentsMargins(0, 8, 0, 0)
        jl.addWidget(self.jig_editor, 1)
        self.bend_conditions = BendConditionTable(app.project_service)
        cond_tab = QWidget()
        ctl = theme.page_layout(cond_tab)
        ctl.setContentsMargins(0, 8, 0, 0)
        ctl.addWidget(self.bend_conditions, 1)
        self.bend_conditions.changed.connect(self._conditions_changed)
        self.edit_tabs = QTabWidget()
        self.edit_tabs.addTab(cond_tab, "위치 조건")
        self.edit_tabs.addTab(jig_tab, "지그·하중")
        self.edit_tabs.addTab(gen, "미리보기·진행")
        self.bend_recipe = BendRecipePanel(app, lambda: to_project_relative(app.project_root, self.picker.path()),
                                           lambda: checked(self.cases))
        self.edit_tabs.addTab(self.bend_recipe, "시험 레시피")
        setup, sl = theme.card("3점굽힘 모델", "지그·하중을 고친 뒤 [미리보기]를 누르면 PKG와 함께 프로젝트에 "
                                            "저장하고 해석 모델을 만들어 검사합니다. 통과하면 [시험 레시피 확정].",
                               spacing=8)
        self.bend_steps = RecipeSteps()
        self.bend_steps.clicked.connect(self._bend_step_clicked)
        sl.insertWidget(0, self.bend_steps)
        self.bend_recipe.on_confirm_click = self.confirm_bend
        self.jig_editor.edited.connect(self._jig_edited)
        self.bend_recipe.confirmed.connect(lambda *_a: self.refresh_steps())
        sl.addWidget(self.edit_tabs, 1)
        sl.addWidget(self.bend_recipe.stale_label)
        arow = QHBoxLayout()
        arow.addWidget(self.generate_btn)
        arow.addWidget(self.bend_recipe.confirm_btn)
        arow.addWidget(self.apply_message, 1)
        sl.addLayout(arow)
        view, vl = theme.card(spacing=8)
        vh = QHBoxLayout()
        t = QLabel("모델 보기")
        t.setObjectName("cardTitle")
        vh.addWidget(t)
        vh.addStretch(1)
        vh.addWidget(self.model_combo, 1)
        vh.addWidget(self.deck_btn)
        vl.addLayout(vh)
        vl.addWidget(self.view_tabs, 1)
        checks, cl = theme.card("메쉬 검사", spacing=8)
        cl.addWidget(self.checks_box)
        cl.addWidget(self.table, 1)
        right = QSplitter(Qt.Vertical)
        right.setChildrenCollapsible(False)
        right.addWidget(view)
        right.addWidget(checks)
        right.setSizes([520, 260])
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(setup)
        split.addWidget(right)
        split.setSizes([560, 720])
        self._model_view = right
        lay = theme.page_layout(self)
        # 소형충격: 시험기(CHIT) — 라이브러리 시험기 + PKG(PCB TIED) 레시피
        self.chit = ChitPanel(app)
        self.chit.pkg_tab_requested.connect(lambda: self.sub_tabs.setCurrentIndex(self.pkg_tab_index))
        self.chit.steps.clicked.connect(lambda _i: self.refresh_steps())
        self.import_panel.on_changed = lambda: (self.chit.reload_packages(), self.refresh_materials())
        self.sub_tabs = QTabWidget()
        self.pkg_tab_index = self.sub_tabs.addTab(pkg_page, "PKG")
        # 시험 탭 목록·이름 = 시험 종류 설명서(TEST_KINDS.model_tabs). 탭 내용은 키별 패널, 전용 패널이 아직 없는
        # 시험은 안내 자리 탭(케이스·하중은 3번 탭에서 편집).
        panels: dict[str, QWidget] = {"bending": split, "impact": self.chit}
        tab_index: dict[str, int] = {}
        for key, label in TEST_KINDS.model_tabs(include_legacy=True):
            tab_index[key] = self.sub_tabs.addTab(panels.get(key) or _pending_panel(label), label)
        self.bend_tab_index = tab_index["bending"]
        self.impact_tab_index = tab_index["impact"]
        # 프로젝트에 든 시험 탭만 보이고, 없는 시험은 탭 줄 끝 [+ 시험]으로 켠다(reload_project가 맞춘다)
        self.test_tabs = TestTabs(self.sub_tabs, app.project_service, tab_index)
        lay.addWidget(self.sub_tabs, 1)
        self._set_checks(None)
        if not self.picker.path() and self.picker.combo.count() > 1:
            self.picker.set_path(self.picker.combo.itemText(1))
        self.reload_project()
        self.generate_btn.clicked.connect(self.apply_and_generate)
        self.panel.finished.connect(self._on_finished)
        self.model_combo.activated.connect(lambda _i: self.show_model(self.model_combo.currentIndex()))
        self.deck_btn.clicked.connect(self._open_deck)

    def _conditions_changed(self) -> None:
        """조건 추가·삭제·변경 → 케이스 목록(모델 생성 대상)과 지그 편집기를 다시 읽는다."""
        self.bend_recipe.set_ready(False)      # 조건이 바뀌면 [미리보기]부터 다시
        try:
            m = self._app.project_service.load()
        except Exception:  # noqa: BLE001
            return
        if self.flush_jig_edits("조건 변경"):
            self.jig_editor.load(self._app.project_service.load().cases)
        keep = set(checked(self.cases))
        self.cases.clear()
        for c in m.cases:
            it = QListWidgetItem(c.case_id)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if c.case_id in keep else Qt.Unchecked)
            self.cases.addItem(it)
        self.bend_recipe.refresh_stale()
        self.refresh_steps()

    # ---- 저장 안 된 편집(다시 읽기 전에 지그·하중은 자동 저장, PKG는 화면 값 유지)
    def _pkg_edited(self) -> None:
        if not self._pkg_loading:
            self._pkg_dirty = True
        self.refresh_steps()

    @property
    def unsaved(self) -> bool:
        return self._jig_dirty or self._pkg_dirty

    def flush_jig_edits(self, why: str) -> bool:
        """저장 안 된 지그·하중 편집을 먼저 저장한다. 저장했거나 편집이 없으면 True(다시 읽어도 됨),
        값이 잘못돼 저장하지 못하면 화면 값을 그대로 두고 경고한 뒤 False."""
        if not self._jig_dirty:
            return True
        try:
            done = self.jig_editor.apply(self._app.project_service)
        except Exception as e:  # noqa: BLE001
            self.apply_message.setText(f"⚠ {why}: 지그·하중 편집을 저장하지 못해 화면 값을 그대로 둡니다 — "
                                       f"{describe_error(e)}. 값을 고친 뒤 [미리보기]로 저장하세요.")
            theme.set_tone(self.apply_message, "danger")
            return False
        self._jig_dirty = False
        self.apply_message.setText(f"{why}: 저장 안 된 지그·하중 편집을 먼저 저장했습니다"
                                   + (f"({' · '.join(done)})" if done else "") + ".")
        theme.set_tone(self.apply_message, "warning")
        return True

    # ---- 단계 표시줄(① PKG → ② 미리보기·검사 → ③ 시험 레시피 확정)
    def _pkg_step(self) -> tuple[str, ...]:
        """PKG 탭 편집값이 저장본과 같은가(적층만 비교, 가져온 모델은 바꾸면 바로 저장된다)."""
        try:
            m = self._app.project_service.load()
        except Exception:  # noqa: BLE001
            return TODO, "PKG 탭에서 저장"
        if not m.packages:
            return TODO, "PKG 탭에서 저장"
        if self.kind_combo.currentData() == "imported":
            return DONE, "저장됨"
        layered = [p for p in m.packages if getattr(p, "kind", "layered") == "layered"]
        try:
            same = bool(layered) and _same_geometry(self.package_editor.package(), layered[0])
        except Exception:  # noqa: BLE001 - 칸이 비었거나 숫자가 아니면 '저장 안 됨'
            same = False
        return (DONE, "저장됨") if same else (REDO, "저장 안 됨", "PKG 탭에서 [PKG 저장]")

    def refresh_steps(self) -> None:
        if not hasattr(self, "bend_steps"):
            return
        pkg = self._pkg_step()
        st = self.bend_steps
        st.set(0, *pkg)
        br = self.bend_recipe
        stale = br.stale()
        linked = br.linked()
        old = ", ".join(sorted(set(linked.values())))
        redo = bool(stale) or (br.dirty and bool(linked))
        if br.ready and not br.dirty:
            st.set(1, DONE, "통과")
        elif self._jig_dirty:
            st.set(1, REDO, "미저장", "지그·하중 편집이 아직 저장되지 않았습니다([미리보기] 때 저장)")
        elif self._bend_preview_failed and not br.dirty:
            st.set(1, REDO, "검사 실패", "값을 고친 뒤 다시 [미리보기]")
        elif redo:
            st.set(1, REDO, "변경됨·다시 필요")
        elif linked:
            st.set(1, DONE, "통과(확정 때)")
        else:
            st.set(1, TODO, "[미리보기]")
        if redo:
            st.set(2, REDO, "재확정 필요", f"예전 레시피: {old}")
        elif linked:
            st.set(2, DONE, f"확정됨 {old}")
        else:
            st.set(2, TODO, "미확정")
        if hasattr(self, "chit") and pkg[0] == REDO:
            self.chit.steps.set(0, *pkg)

    def _bend_step_clicked(self, step: int) -> None:
        if step == 0:
            self.sub_tabs.setCurrentIndex(self.pkg_tab_index)
        elif step == 1:
            self.generate_btn.setFocus()
        else:
            self.bend_recipe.confirm_btn.setFocus()

    def _jig_edited(self) -> None:
        self._jig_dirty = True
        self.bend_recipe.set_ready(False)
        # 하중(속도·질량)은 시험 레시피와 무관 → 지그 치수·재질을 고쳤을 때만 재확정 안내
        self.bend_recipe.set_dirty(self.jig_editor.bend_jig_edited)
        self.refresh_steps()

    def confirm_bend(self) -> bool:
        """[시험 레시피 확정](3점굽힘): 미리보기가 최신·통과면 바로 확정, 아니면 미리보기부터 돌리고 통과하면 확정."""
        br = self.bend_recipe
        if br.ready and not br.dirty:
            ok = br.confirm()
            self.refresh_steps()
            return ok
        self._bend_confirm_after = True
        if not self.apply_and_generate():
            self._bend_confirm_after = False
            return False
        self.apply_message.setText("미리보기·검사부터 합니다 — 통과하면 이어서 확정합니다.")
        return True

    def _kind_changed(self) -> None:
        imported = self.kind_combo.currentData() == "imported"
        self.pkg_stack.setCurrentIndex(1 if imported else 0)
        self.refresh_materials()

    def _apply_package(self) -> None:
        """PKG 탭의 현재 값을 프로젝트에 저장(적층 = 매니페스트 패키지, 가져온 모델 = 연결·장착면·배치)."""
        if self.kind_combo.currentData() == "imported":
            if not self.import_panel.apply():
                raise ValueError(self.import_panel.message.text() or "가져온 패키지 적용 실패")
        else:
            self._app.project_service.update_package(self.package_editor.package())
        vals, clear, errs = self.material_table.values()
        if errs:
            raise ValueError("재료 물성: " + " / ".join(errs[:3]))
        bounds, berrs = self.material_table.manual_bounds()
        if berrs:
            raise ValueError("탐색 범위: " + " / ".join(berrs[:3]))
        ps = self._app.project_service
        ps.update_baseline(vals, clear)
        # 사용자 지정 범위: 이 표의 재료는 표 기준으로 바꾸고, 다른 재료(다른 패키지)의 지정은 그대로 둔다
        shown = set(self.material_table.materials())
        keep = {k: b for k, b in ps.load().manual_bounds().items() if k.partition(".")[0] not in shown}
        keep.update(bounds)
        ps.set_search_bounds([(k, lo, hi) for k, (lo, hi) in sorted(keep.items())])
        self._pkg_dirty = False

    def save_package(self) -> bool:
        """[PKG 저장]: PKG만 저장하고 소형충격 패키지 목록을 갱신한다."""
        try:
            self._apply_package()
        except Exception as e:  # noqa: BLE001
            # 표 입력 오류(ValueError)는 내용만 보여 준다("INTERNAL: ValueError:" 접두 없이)
            self.pkg_message.setText(str(e) if type(e) is ValueError else describe_error(e))
            theme.set_tone(self.pkg_message, "danger")
            return False
        self.reload_project()
        self.chit.reload_packages()
        stale = list(self.bend_recipe.refresh_stale()) + list(self.chit.refresh_pkg_state())
        if stale:
            self.pkg_message.setText(
                "PKG 저장됨 — 확정된 시험 레시피와 형상이 달라졌습니다. 3점굽힘: [시험 레시피 확정]을 다시, "
                "소형충격: [미리보기]로 새 PKG를 확인한 뒤 [시험 레시피 확정]을 다시 누르세요.")
            theme.set_tone(self.pkg_message, "warning")
        else:
            self.pkg_message.setText("PKG 저장됨 — 3점굽힘·소형충격에서 씁니다.")
            theme.set_tone(self.pkg_message, "success")
        return True

    def refresh_materials(self) -> None:
        """재료 물성 표 행: 적층 = 층 표 재료 키·모델, 가져온 모델 = 연결한 재료 키(모델 자동)."""
        if not hasattr(self, "material_table"):
            return
        if self.kind_combo.currentData() == "imported":
            keys = sorted({lk.material for lk in self.import_panel.links() if lk.mode == "link" and lk.material})
            rows = [(k, "auto") for k in keys]
        else:
            rows = self.package_editor.material_rows()
        try:
            m = self._app.project_service.load()
            base = m.baseline.as_dict()
            self.material_table.set_bounds_context(self._app.project_service.material_specs(), m.manual_bounds())
        except Exception:  # noqa: BLE001
            base = {}
        self.material_table.set_rows(rows, base)

    def reload_project(self) -> None:
        """프로젝트 매니페스트에서 패키지·지그·케이스 목록을 다시 읽는다(체크 상태 유지)."""
        try:
            m = self._app.project_service.load()
        except Exception as e:  # noqa: BLE001
            self.apply_message.setText(describe_error(e))
            return
        jig_ok = self.flush_jig_edits("다시 읽기")
        if jig_ok:
            m = self._app.project_service.load()
        layered = [p for p in m.packages if getattr(p, "kind", "layered") == "layered"]
        if self._pkg_dirty:                  # [PKG 저장] 전 편집은 덮어쓰지 않는다(단계 ① '저장 안 됨' 유지)
            self.pkg_message.setText("⚠ PKG 편집이 아직 저장되지 않았습니다 — 화면 값을 그대로 둡니다. [PKG 저장]을 누르세요.")
            theme.set_tone(self.pkg_message, "warning")
        else:
            self._pkg_loading = True
            try:
                self.package_editor.load(layered[0] if layered else None)
            finally:
                self._pkg_loading = False
        self.import_panel.reload()
        self.refresh_materials()
        if jig_ok:
            self.jig_editor.load(m.cases)
        self.bend_conditions.load(m.cases)
        keep = set(checked(self.cases))
        self.cases.clear()
        for c in m.cases:
            it = QListWidgetItem(c.case_id)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if c.case_id in keep else Qt.Unchecked)
            self.cases.addItem(it)
        if hasattr(self, "test_tabs"):
            self.test_tabs.sync()
        if hasattr(self, "chit"):
            self.chit.reload_loads()
        if hasattr(self, "bend_recipe"):
            self.bend_recipe.refresh_stale()
            self.refresh_steps()

    def apply_and_generate(self) -> bool:
        """[모델 생성]: 패키지 → 지그·충격체·하중을 자동 저장한 뒤 model_only 제출."""
        svc = self._app.project_service
        try:
            self._apply_package()
            done = self.jig_editor.apply(svc)
        except Exception as e:  # noqa: BLE001
            self.apply_message.setText(describe_error(e))
            theme.set_tone(self.apply_message, "danger")
            return False
        self._jig_dirty = False
        self.reload_project()
        self.bend_recipe.set_dirty(False)
        self.apply_message.setText("저장: 패키지" + (" · " + " · ".join(done) if done else "") + " → 미리보기 제출")
        theme.set_tone(self.apply_message, "success")
        self.submit()
        return self.panel.run_id is not None

    def submit(self) -> None:
        try:
            req = RunRequest("model_only", to_project_relative(self._app.project_root, self.picker.path()),
                             case_ids=checked(self.cases))
            run_id = str(self._app.run_service.submit(req))
            self._app.run_service.ensure_worker()
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            return
        self.message.setText(f"제출됨: {run_id}")
        self.bend_recipe.set_ready(False)
        self.table.setRowCount(0)
        self.panel.set_run(run_id)
        self.run_submitted.emit(run_id)

    def _on_finished(self, run_id: str, status: str) -> None:
        self.show_results(run_id)
        passed = bool(self._summaries) and all(c.get("passed") for s in self._summaries for c in s.get("checks", []))
        ok = status == "succeeded" and passed
        self.bend_recipe.set_ready(ok)
        self._bend_preview_failed = not ok
        if status != "succeeded":
            self.message.setText(f"미리보기가 {status}로 끝났습니다. 아래 이벤트 로그를 확인하세요.")
        if self._bend_confirm_after:          # [시험 레시피 확정]이 돌린 미리보기 → 통과하면 이어서 확정
            self._bend_confirm_after = False
            if ok:
                done = self.bend_recipe.confirm()
                self.apply_message.setText(self.bend_recipe.message.text())
                theme.set_tone(self.apply_message, "success" if done else "danger")
            else:
                self.apply_message.setText("확정하지 않았습니다: 미리보기·메쉬 검사를 통과하지 못했습니다. 값을 고친 뒤 다시.")
                theme.set_tone(self.apply_message, "danger")
        self.refresh_steps()

    def show_results(self, run_id: str) -> None:
        summaries = _files.read_model_summaries(self._app.project_root, run_id)
        self._run_id = run_id
        self._summaries = summaries
        self.table.setRowCount(len(summaries))
        for r, s in enumerate(summaries):
            checks = s.get("checks", [])
            failed = [c["name"] for c in checks if not c.get("passed")]
            q = s.get("quality", {})
            vals = (s["model_id"], s.get("case", {}).get("case_id", ""), q.get("n_nodes", ""),
                    q.get("n_elements", ""), f"{q.get('min_scaled_jacobian', float('nan')):.3f}",
                    f"{q.get('max_aspect_ratio', float('nan')):.2f}",
                    "통과" if not failed else "실패: " + ", ".join(failed))
            for c, v in enumerate(vals):
                self.table.setItem(r, c, QTableWidgetItem(str(v)))
        self.model_combo.clear()
        for s in summaries:
            self.model_combo.addItem(f"{s.get('case', {}).get('case_id', '')} · {s['model_id']}")
        self.deck_btn.setEnabled(bool(summaries))
        if summaries:
            self.show_model(0)

    def show_model(self, idx: int) -> None:
        if not (0 <= idx < len(self._summaries)) or self._run_id is None:
            return
        s = self._summaries[idx]
        draw_section(self.section_fig, s)
        self.section_canvas.draw_idle()
        self._set_checks(s.get("checks", []))
        try:
            self.viewer.set_preview(self._app.run_service.model_preview(self._run_id, s["model_id"]))
        except Exception as e:  # noqa: BLE001 - 3D 보기는 보조 표시
            self.viewer.canvas.clear()
            self.viewer.info.setText(describe_error(e))

    def _set_checks(self, checks: list[dict[str, Any]] | None) -> None:
        while self.checks_grid.count():
            w = self.checks_grid.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        if not checks:
            hint = QLabel("검사 결과 없음")
            theme.muted(hint)
            self.checks_grid.addWidget(hint, 0, 0)
            return
        for i, c in enumerate(checks):
            ok = bool(c.get("passed"))
            lab = QLabel(f"{'✓' if ok else '✕'}  {_CHECK_KO.get(c['name'], c['name'])}")
            lab.setToolTip(f"{c['name']}: 값 {c.get('value')} · 기준 {c.get('limit')} {c.get('detail', '')}")
            theme.set_badge(lab, "success" if ok else "danger")
            self.checks_grid.addWidget(lab, i // 5, i % 5)

    def _open_deck(self) -> None:
        i = self.model_combo.currentIndex()
        if self._run_id is None or not (0 <= i < len(self._summaries)):
            return
        d = _files.run_path(self._app.project_root, self._run_id) / "models" / self._summaries[i]["model_id"]
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))


__all__ = ["ModelPage", "draw_section"]
