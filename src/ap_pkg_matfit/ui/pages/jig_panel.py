"""공용 지그 시험 패널(`JigTestPanel`): `TestKind.input_panel == "jig"`인 시험 탭(3점굽힘, 새 인장·압축 등)이
2단계 공통 틀(`TestPanelFrame`)을 그대로 쓴다. 설명서(TestKind)만 등록하면 이 패널이 따라온다(model_page 수정 없음).

칸(채울 것이 있는 것만): 위치 조건(굽힘선·스팬 이동을 쓰는 시험, `TestKind.placement`) → 지그·치수
(`TestKind.jig_fields`, `JigEditor`) → 케이스별 하중(`CaseLoadTable` + [하중 저장]) → 확정 목록
(`RecipeConfirmPanel`, 연결 종류 = `TestKind.recipe_link`). 3D 옆 보조 보기 = 단면(xz). 굽힘 지그(3점·4점)면
위치 조건·지그·치수 탭 아래에 변수 도식(`BendDiagram`, 공통 틀 `set_diagram`: 칸을 누르면 그 변수를 빨간 치수선으로).
[미리보기] = PKG·지그·하중을 자동 저장 → model_only 실행(미리보기 대상·진행 로그는 버튼 아래 접힘) → 메쉬·검사.
[시험 레시피 확정] = 미리보기가 최신·통과면 바로, 아니면 미리보기부터 돌리고 통과하면 확정.

편집 값 검사는 `ProjectService.set_jig_overrides`/`set_impactor`/`update_case`가 한다.
"""
from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QListWidgetItem, QScrollArea, QVBoxLayout, QWidget

from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import _files, theme
from ap_pkg_matfit.ui.bend_diagram import BendDiagram
from ap_pkg_matfit.ui.mesh_view import JIG_COLORS, LAYER_COLORS
from ap_pkg_matfit.ui.pages._recipe_picker import RecipePicker, case_list, checked
from ap_pkg_matfit.ui.pages.bend_conditions import CELL_KEYS, BendConditionTable, has_placement
from ap_pkg_matfit.ui.pages.model_editors import JigEditor
from ap_pkg_matfit.ui.pages.recipe_confirm import RecipeConfirmPanel
from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO, TODO
from ap_pkg_matfit.ui.pages.run_panel import RunPanel
from ap_pkg_matfit.ui.pages.test_panel import (CheckRow, PanelContext, TestPanelFrame, fmt_value, load_tab_widgets,
                                               pkg_step_or_todo, say)
from ap_pkg_matfit.ui.view_models import describe_error, quality_text, to_project_relative
from ap_pkg_matfit.ui.widgets import empty_axes, make_canvas

def panel_description(kinds: Any) -> str:
    """패널 설명(시험 종류 설명서에서): 위치 조건은 굽힘선·스팬 이동을 쓰는 시험(TestKind.placement)일 때만 적는다."""
    what = "위치 조건·지그·하중" if any(k.placement for k in kinds) else "지그·하중"
    return (f"{what}을 정하고 [미리보기]로 PKG와 함께 해석 모델을 만들어 검사한 뒤 "
            "[시험 레시피 확정]으로 고정합니다.")
BEND_JIGS = ("three_point", "four_point")     # 변수 도식(`BendDiagram`)이 있는 지그 종류(TestKind.jig_kind)
CHECK_LABELS = {"unit_system": "단위계", "unique_ids": "ID 중복", "jacobian_positive": "야코비안 > 0(Jacobian)",
                "aspect_ratio": "종횡비", "shared_interface_nodes": "접합 경계 절점", "span_symmetry": "스팬 대칭",
                "mid_span_gap": "가압 간극", "initial_penetration": "초기 관통", "contact_sets": "접촉 세트",
                "tied_interface": "블록 TIED 면", "min_inplane_size": "면내 최소 요소 폭"}
# 검사 실패 → (고칠 칸이 있는 곳: 하위 탭 키 / "pkg" = PKG 탭 / None, 지그 덮어쓰기 키, 안내)
FIXES: dict[str, tuple[str | None, str | None, str]] = {
    "span_symmetry": ("conditions", None, "지지 지그가 스팬 이동 중심에 대칭이 아닙니다 — 위치 조건의 스팬 이동과 "
                                          "지그·치수의 지지 스팬을 확인하세요."),
    "mid_span_gap": ("jig", "punch_radius_mm", "가압 지그와 시편 사이 간격이 기준과 다릅니다 — 지그·치수의 가압 R을 "
                                              "확인하세요."),
    "initial_penetration": ("jig", "support_radius_mm", "지그가 처음부터 시편을 파고듭니다 — 지그·치수의 지지 R·"
                                                       "지지 스팬과 위치 조건의 스팬 이동을 확인하세요."),
    "contact_sets": ("jig", None, "접촉 면 세트가 비었습니다 — 지그가 시편 밖에 있는지 지그·치수를 확인하세요."),
    "jacobian_positive": ("pkg", None, "찌그러진 요소가 있습니다 — PKG 층 두께(또는 레시피 메쉬 크기)를 확인하세요."),
    "aspect_ratio": ("pkg", None, "가늘고 긴 요소가 있습니다 — PKG 층 두께(또는 레시피 메쉬 크기)를 확인하세요."),
    "shared_interface_nodes": ("pkg", None, "층 경계 절점이 맞지 않습니다 — PKG 층 접합 설정을 확인하세요."),
    "unique_ids": (None, None, "ID가 겹치거나 없는 절점을 가리킵니다 — 진행 로그를 확인하세요."),
    "unit_system": (None, None, "단위계가 맞지 않습니다 — 1. 환경의 해석 프로필 단위계를 확인하세요."),
    "tied_interface": ("pkg", None, "블록 사이 TIED 면이 맞지 않습니다 — PKG 탭 블록 크기·dx·dy 확인"),
    "min_inplane_size": ("conditions", None, "블록 엣지와 지그 선이 가까워 얇은 요소 — PKG dx·dy 또는 스팬 이동 조정"),
}
# 미리보기 제출 뒤 보이는 컴파일 경고: 경로에 이 글이 든 것(블록 PKG 보 이론 근사, 가압선이 블록 모서리에 걸림)
WARN_PATH = "package.blocks"


def draw_section(fig, s: dict[str, Any] | None) -> None:
    """xz 단면: 층별 색, 지지·가압 원통, 스팬·간극 치수 주석, 메쉬 격자선. 요약에 blocks가 있으면 블록 경로."""
    fig.clear()
    ax = fig.add_subplot(111)
    if not s:
        empty_axes(ax, "[미리보기]를 누르면 단면이 표시됩니다.")
        return
    if s.get("blocks"):
        _draw_block_section(ax, s)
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
        ax.text((sup[0] + sup[-1]) / 2, zb - 0.08, f"스팬 {sup[-1] - sup[0]:g} mm", ha="center", va="top",
                fontsize=8.5, color="#111827")
    punch = next((j for j in s.get("jigs") or [] if j.get("role") == "punch"), None)
    if punch is not None:
        gap = float(punch["center_z"]) - float(punch["radius"]) - zs[-1]
        px = float(punch["center_x"])
        ax.annotate(f"간극 {gap:.2g} mm", xy=(px, zs[-1] + gap / 2), xytext=(px + 2.2, zs[-1] + 1.3),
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


def _draw_jigs(ax, s: dict[str, Any], zs0: float, ztop: float, gap: float | None, gap_note: str = "") -> float:  # noqa: ANN001
    """지지·가압 원통과 스팬·간극 주석(두 경로 같은 모양). 반환: 아래 주석 z(축 범위용)."""
    from matplotlib.patches import Circle

    labeled: set[str] = set()
    for j in s.get("jigs") or []:
        role = "punch" if j.get("role") == "punch" else "support"
        lab = "가압 지그" if role == "punch" else "지지 지그"
        ax.add_patch(Circle((float(j["center_x"]), float(j["center_z"])), float(j["radius"]),
                            facecolor=JIG_COLORS[role], edgecolor="#374151", linewidth=0.8, alpha=0.9,
                            label=None if lab in labeled else lab))
        labeled.add(lab)
    sup = sorted(float(j["center_x"]) for j in s.get("jigs") or [] if j.get("role") == "support")
    zb = min([float(j["center_z"]) - float(j["radius"]) for j in s.get("jigs") or []] + [zs0]) - 0.35
    if len(sup) >= 2:
        ax.annotate("", xy=(sup[0], zb), xytext=(sup[-1], zb),
                    arrowprops=dict(arrowstyle="<->", color="#374151", linewidth=1.0))
        ax.text((sup[0] + sup[-1]) / 2, zb - 0.08, f"스팬 {sup[-1] - sup[0]:g} mm", ha="center", va="top",
                fontsize=8.5, color="#111827")
    punch = next((j for j in s.get("jigs") or [] if j.get("role") == "punch"), None)
    if punch is not None and gap is not None:
        px = float(punch["center_x"])
        ax.annotate(f"간극 {gap:.2g} mm{gap_note}", xy=(px, ztop + gap / 2), xytext=(px + 2.2, ztop + 1.3),
                    fontsize=8.5, color="#92400E",
                    arrowprops=dict(arrowstyle="->", color="#92400E", linewidth=0.9))
    return zb


def _punch_gap(s: dict[str, Any]) -> tuple[float, float] | None:
    """블록 경로 가압 간극: 가압 원호와 블록 윗면의 실제 최소 간격(가압선 아래 최고 윗면 기준), 그 윗면 z."""
    punch = next((j for j in s.get("jigs") or [] if j.get("role") == "punch"), None)
    if punch is None:
        return None
    px, cz, r = float(punch["center_x"]), float(punch["center_z"]), float(punch["radius"])
    best = None
    for b in s.get("blocks") or []:
        x0, x1 = float(b["x0"]), float(b["x1"])
        if x1 < px - r - 1e-9 or x0 > px + r + 1e-9:
            continue
        d = 0.0 if x0 <= px <= x1 else min(abs(px - x0), abs(px - x1))
        top = max(float(z) for z in b["layer_z"])
        val = top + math.sqrt(max(r * r - d * d, 0.0))
        if best is None or val > best[0]:
            best = (val, top)
    if best is None:
        return None
    return cz - best[0], best[1]


def _draw_block_section(ax, s: dict[str, Any]) -> None:  # noqa: ANN001
    """블록 경로 xz 단면: 블록별 층 사각형(재료 색), 메쉬 격자선, 블록 사이 TIED 빨간 점선, t = 총 높이,
    간극 = 가압선 아래 최고 윗면 기준."""
    from matplotlib.lines import Line2D
    from matplotlib.patches import Rectangle

    blocks = list(s.get("blocks") or [])
    spec = s.get("mesh_spec") or {}
    dx = float(spec.get("target_size_x_mm", 0.25))
    dz_max = float(spec.get("max_size_z_mm", 0.1))
    nmin = int(spec.get("min_elements_per_layer", 2))
    colors: dict[str, str] = {}
    for b in blocks:
        for la in b.get("layers") or []:
            colors.setdefault(str(la.get("material", "")), LAYER_COLORS[len(colors) % len(LAYER_COLORS)])
    labeled: set[str] = set()
    zlo, zhi = math.inf, -math.inf
    for b in blocks:
        x0, x1 = float(b["x0"]), float(b["x1"])
        zs = [float(z) for z in b.get("layer_z") or [0.0]]
        layers = list(b.get("layers") or [])
        zlo, zhi = min(zlo, zs[0], zs[-1]), max(zhi, zs[0], zs[-1])
        for i, (a, c) in enumerate(zip(zs, zs[1:])):
            mat = str(layers[i].get("material", "")) if i < len(layers) else ""
            lab = f"재료 {mat}"
            ax.add_patch(Rectangle((x0, a), x1 - x0, c - a, facecolor=colors.get(mat, LAYER_COLORS[0]),
                                   edgecolor="#1F2937", linewidth=0.7, alpha=0.9,
                                   label=None if lab in labeled else lab))
            labeled.add(lab)
            nz = max(nmin, math.ceil((c - a) / dz_max - 1e-9))
            for k in range(1, nz):
                z = a + (c - a) * k / nz
                ax.plot([x0, x1], [z, z], color="white", linewidth=0.35, alpha=0.8)
        nx = max(1, round((x1 - x0) / dx))
        for k in range(1, nx):
            x = x0 + (x1 - x0) * k / nx
            ax.plot([x, x], [zs[0], zs[-1]], color="white", linewidth=0.35, alpha=0.8)
    by_index = {int(b.get("index", i)): b for i, b in enumerate(blocks)}
    tied = False
    for b in blocks:
        p = by_index.get(int(b.get("on_block", -1)))
        if p is None:
            continue
        zs, pz = [float(z) for z in b["layer_z"]], [float(z) for z in p["layer_z"]]
        z = zs[0] if abs(zs[0] - max(pz)) <= abs(zs[-1] - min(pz)) else zs[-1]   # 놓이는 블록과 맞닿은 면
        ax.plot([float(b["x0"]), float(b["x1"])], [z, z], color="#DC2626", linestyle=(0, (3, 2)), linewidth=1.4)
        tied = True
    gp = _punch_gap(s)
    zb = _draw_jigs(ax, s, zlo, gp[1] if gp else zhi, gp[0] if gp else None, " (가압선 아래 최고 윗면 기준)")
    xs = [float(b["x0"]) for b in blocks] + [float(b["x1"]) for b in blocks]
    ax.text(max(xs), zhi + 0.08, f"t = {zhi - zlo:g} mm", fontsize=8, color="#374151", va="bottom", ha="right")
    ax.set_aspect("equal")
    ax.set_xlim(min(xs) - 0.8, max(xs) + 0.8)
    top = max([float(j["center_z"]) + float(j["radius"]) for j in s.get("jigs") or []] + [zhi])
    ax.set_ylim(zb - 0.6, top + 0.3)
    theme.style_axes(ax, grid_axis="both")
    ax.set_xlabel("x [mm]")
    ax.set_ylabel("z [mm]")
    ax.set_title(f"xz 단면(블록 {len(blocks)}개) · {(s.get('case') or {}).get('case_id', '')}")
    handles, labels = ax.get_legend_handles_labels()
    if tied:
        handles.append(Line2D([], [], color="#DC2626", linestyle=(0, (3, 2)), label="TIED(블록 사이)"))
    ax.legend(handles=handles, loc="upper left", ncol=2, fontsize=7.5)


class JigTestPanel(TestPanelFrame):
    """공용 지그 시험 탭(3점굽힘 등). `PanelContext.kinds`의 시험, `owns`가 가리키는 시험의 지그·하중을 편집한다."""

    def __init__(self, ctx: PanelContext, parent: QWidget | None = None) -> None:
        super().__init__(ctx.label or "시험", panel_description(ctx.kinds), parent)
        app = ctx.app
        self._app = app
        self._ctx = ctx
        ids = {k.test_id for k in ctx.kinds}
        self._owns = ctx.owns or (lambda tid: tid in ids)
        self.link_kind = next((k.recipe_link for k in ctx.kinds if k.recipe_link), None)
        self._summaries: list[dict[str, Any]] = []
        self._run_id: str | None = None
        self._issues: list[tuple[int, str]] = []   # (모델 번호, 실패 검사 키)
        self._confirm_after = False            # [시험 레시피 확정]이 미리보기를 먼저 돌리는 중
        self._preview_failed = False
        self._jig_dirty = False                # 지그·하중 편집이 아직 프로젝트에 저장되지 않음

        # ---------------------------------------------------------- 미리보기 대상·진행 로그(버튼 아래 접힘)
        self.picker = RecipePicker(app.project_root, stacked=True)
        self.cases = case_list([c.case_id for c in self._own_cases()])
        self._case_ids = tuple(c.case_id for c in self._own_cases())
        self.cases.setMaximumHeight(110)
        self.panel = RunPanel(app.run_service, root=app.project_root)
        log = QWidget()
        gl = QVBoxLayout(log)
        gl.setContentsMargins(0, 4, 0, 0)
        gl.setSpacing(6)
        lab = QLabel("레시피(프로젝트 입력·메쉬 크기 출처)")
        lab.setToolTip("미리보기·확정은 이 최적화 레시피의 프로젝트 입력(메쉬 크기 등)으로 모델을 만듭니다.")
        gl.addWidget(lab)
        gl.addWidget(self.picker)
        gl.addWidget(QLabel("미리보기·확정할 케이스(비우면 미리보기는 첫 케이스)"))
        gl.addWidget(self.cases)
        gl.addWidget(self.panel, 1)
        self.set_log(log, "미리보기 대상·진행 로그")
        if not self.picker.path() and self.picker.combo.count() > 1:
            self.picker.set_path(self.picker.combo.itemText(1))

        # ---------------------------------------------------------- 칸: 위치 조건·지그·치수·케이스별 하중·확정 목록
        self.jig_editor = JigEditor(owns=self._owns, defaults=getattr(app.project_service, "jig_defaults", None))
        self.conditions: BendConditionTable | None = None
        if any(k.placement for k in ctx.kinds):
            self.conditions = BendConditionTable(app.project_service,
                                                 keep=lambda c: self._owns(c.test_id) and has_placement(c))
            self.conditions.changed.connect(self._conditions_changed)
            cond_tab = QWidget()
            ctl = QVBoxLayout(cond_tab)
            ctl.setContentsMargins(0, 8, 0, 0)
            ctl.addWidget(self.conditions, 1)
            self.add_tab("conditions", cond_tab)
        if self.jig_editor.groups:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.NoFrame)
            scroll.setWidget(self.jig_editor)
            jig_tab = QWidget()
            jl = QVBoxLayout(jig_tab)
            jl.setContentsMargins(0, 8, 0, 0)
            jl.addWidget(scroll, 1)
            self.add_tab("jig", jig_tab)
        load_tab, self.load_save_btn, self.load_message = load_tab_widgets(self.jig_editor.loads)
        self.add_tab("loads", load_tab)
        self.load_save_btn.clicked.connect(self.save_loads)
        # 케이스(하중) 추가·삭제는 이 탭에서(3단계는 데이터 할당만). 새 케이스 시험 = 이 탭의 시험(예전 시험 제외)
        self.jig_editor.loads.attach(app, tuple(k.test_id for k in ctx.kinds
                                                if not k.legacy and k.input_panel == "jig" and self._owns(k.test_id)))
        self.jig_editor.loads.cases_changed.connect(self._load_cases_changed)
        self.recipe: RecipeConfirmPanel | None = None
        if self.link_kind is not None:
            self.recipe = RecipeConfirmPanel(app, self.link_kind, self,
                                             lambda: to_project_relative(app.project_root, self.picker.path()),
                                             lambda: checked(self.cases))
            self.add_tab("confirmed", self.recipe)
            self.recipe.refresh()
            self.recipe.refresh_ids()
            self.recipe.on_confirm_click = self.confirm
            self.recipe.confirmed.connect(lambda rid, h: (self.refresh_steps(), self.recipe_confirmed.emit(rid, h)))
            self.cases.itemChanged.connect(lambda _it: self.recipe.refresh_targets())   # 미리보기 대상 = 연결 후보
            self.new_btn.setToolTip("새 레시피 ID를 만듭니다. 지금 위치 조건·지그로 확정하면 이 이름으로 남습니다.")
            self.new_btn.clicked.connect(lambda: self._new_recipe())
            self.recipe_combo.activated.connect(lambda _i: (self.recipe.refresh_targets(), self.refresh_steps()))
        else:
            for w in (self.recipe_combo, self.new_id_edit, self.new_btn):
                w.setEnabled(False)
            self.confirm_btn.setToolTip("이 시험에는 시험 레시피 연결(TestKind.recipe_link)이 없습니다.")
        self.generate_btn.setToolTip("고친 위치 조건·지그·하중(가져온 패키지면 연결·장착면·배치)을 프로젝트에 저장하고 "
                                     "해석 모델(model_only)을 만들어 검사합니다. 확정은 [시험 레시피 확정]에서 합니다.")

        # ---------------------------------------------------------- 3D 옆 단면, 모델 고르기, 검사 실패 위치
        self.section_canvas, self.section_fig = make_canvas(6, 3)
        draw_section(self.section_fig, None)
        self.set_side_view(self.section_canvas, "단면")
        self.model_combo.setVisible(True)
        self.model_combo.setToolTip("미리보기한 케이스(모델)를 고릅니다.")
        self.issue_clear_btn.setVisible(False)          # 굽힘 미리보기는 3D 위치 강조가 없다
        self.issue_field_btn.setToolTip("이 실패를 고칠 입력 칸(위치 조건·지그·치수 또는 PKG 탭)으로 이동합니다.")

        # ---------------------------------------------------------- 변수 도식(굽힘 지그만, 위치 조건·지그·치수 탭 아래)
        self._jig_defaults = getattr(app.project_service, "jig_defaults", None)
        self._bend_ids = tuple(k.test_id for k in ctx.kinds if k.jig_kind in BEND_JIGS)
        self._diagram_test: str | None = None          # 마지막으로 누른 지그 칸의 시험(3점·4점)
        self._diagram_row = 0                          # 마지막으로 누른 위치 조건 행
        if self._bend_ids:
            self.set_diagram(BendDiagram())
            self.jig_editor.edited.connect(self._refresh_diagram)
            if self.conditions is not None:
                self.conditions.changed.connect(self._refresh_diagram)
                self.conditions.table.currentCellChanged.connect(lambda r, *_a: self._diagram_at_row(r))

        self.steps.clicked.connect(self._step_clicked)
        self.jig_editor.edited.connect(self._jig_edited)
        self.generate_btn.clicked.connect(self.apply_and_generate)
        self.panel.finished.connect(self._on_finished)
        self.model_combo.activated.connect(lambda _i: self.show_model(self.model_combo.currentIndex()))
        self.check_table.cellClicked.connect(self._check_clicked)
        self.issue_list.currentRowChanged.connect(self.select_issue)
        self.issue_field_btn.clicked.connect(self.goto_issue_field)
        self.show_checks(None, ())

    # ================================================================ 2. 모델 페이지와 주고받기
    def _own_cases(self) -> list[Any]:
        try:
            return [c for c in self._app.project_service.load().cases if self._owns(c.test_id)]
        except Exception:  # noqa: BLE001
            return []

    def run_panels(self) -> list[Any]:
        return [self.panel]

    @property
    def unsaved(self) -> bool:
        return self._jig_dirty

    def reload_project(self) -> None:
        """지그·하중 편집은 먼저 저장(실패면 화면 값 유지) → 편집기·조건 표·케이스 목록·재확정 상태를 다시 읽는다."""
        jig_ok = self.flush_jig_edits("다시 읽기")
        try:
            m = self._app.project_service.load()
        except Exception as e:  # noqa: BLE001
            self.say(describe_error(e), "danger")
            return
        if jig_ok:
            self.jig_editor.load(m.cases)
        if self.conditions is not None:
            self.conditions.load(m.cases)
        self._fill_cases(m.cases)
        self.load_save_btn.setEnabled(False)
        if self.recipe is not None:
            self.recipe.refresh()
            self.recipe.refresh_ids()
            self.recipe.refresh_stale()
        self.refresh_steps()
        self._refresh_diagram()

    def package_saved(self) -> tuple[str, ...]:
        stale = self.recipe.refresh_stale() if self.recipe is not None else ()
        self.refresh_steps()
        return tuple(stale)

    def _fill_cases(self, cases: Any) -> None:
        keep = set(checked(self.cases))
        self.cases.clear()
        for c in cases:
            if not self._owns(c.test_id):
                continue
            it = QListWidgetItem(c.case_id)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if c.case_id in keep else Qt.Unchecked)
            self.cases.addItem(it)

    def preview_case_ids(self) -> tuple[str, ...]:
        """미리보기 대상: 체크한 케이스, 없으면 이 탭의 첫 케이스."""
        ids = checked(self.cases)
        if ids:
            return ids
        return (self.cases.item(0).text(),) if self.cases.count() else ()

    # ================================================================ 편집
    def _conditions_changed(self) -> None:
        """조건 추가·삭제·변경 → 케이스 목록(미리보기 대상)과 지그 편집기를 다시 읽는다."""
        if self.recipe is not None:
            self.recipe.set_ready(False)       # 조건이 바뀌면 [미리보기]부터 다시
        try:
            m = self._app.project_service.load()
        except Exception:  # noqa: BLE001
            return
        if self.flush_jig_edits("조건 변경"):
            self.jig_editor.load(self._app.project_service.load().cases)
        self._fill_cases(m.cases)
        if self.recipe is not None:
            self.recipe.refresh_stale()
        self.refresh_steps()
        self._notify_cases(m.cases)

    def _notify_cases(self, cases: Any) -> None:
        """이 탭 케이스 목록(ID)이 바뀌었으면 3·4단계에 알린다(`cases_changed`)."""
        ids = tuple(c.case_id for c in cases if self._owns(c.test_id))
        if ids != self._case_ids:
            self._case_ids = ids
            self.cases_changed.emit()

    def _load_cases_changed(self, case_id: str = "") -> None:
        """케이스별 하중 탭 [하중 추가]·[하중 삭제] → 위치 조건 표·미리보기 대상·재확정 상태를 다시 읽는다."""
        try:
            cases = self._app.project_service.load().cases
        except Exception:  # noqa: BLE001
            return
        if self.conditions is not None:
            self.conditions.load(cases)
        self._conditions_changed()
        if case_id:
            self.jig_editor.loads.select_case(case_id)

    # ---- 변수 도식
    def diagram_key(self, widget: QWidget) -> str | None:
        """입력 칸 → 변수 도식 키: 굽힘 지그 칸(지지 스팬·R 등), 위치 조건 행의 전면/후면·굽힘선·스팬 이동.
        누른 칸의 시험(3점·4점)·조건 행으로 도식 값도 바꾼다."""
        for tid, group in self.jig_editor.spins.items():
            for key, sp in group.items():
                if widget is sp:
                    if tid not in self._bend_ids:
                        return None
                    self._diagram_test = tid
                    self._refresh_diagram()
                    return key
        if self.conditions is not None:
            r, c = self.conditions.cell_of(widget)
            if r >= 0:
                self._diagram_at_row(r)
                return CELL_KEYS[c]
        return None

    def _diagram_at_row(self, row: int) -> None:
        if row >= 0:
            self._diagram_row = row
            self._refresh_diagram()

    def _diagram_kind(self) -> str:
        """도식에 보일 굽힘 시험: 마지막으로 누른 지그 칸의 시험, 없으면 케이스가 있는(보이는) 첫 굽힘 지그."""
        if self._diagram_test in self._bend_ids:
            return self._diagram_test  # type: ignore[return-value]
        groups = self.jig_editor.groups
        return next((t for t in self._bend_ids if t in groups and not groups[t].isHidden()), self._bend_ids[0])

    def _refresh_diagram(self) -> None:
        """변수 도식 값: 지그 칸(0 = 프로필 기본값이면 그 값), 고른 위치 조건 행(전면/후면·굽힘선·스팬 이동)."""
        if self.diagram is None or not self._bend_ids:
            return
        tid = self._diagram_kind()
        kind = TEST_KINDS.get(tid)
        try:
            dflt = dict(self._jig_defaults(tid)) if self._jig_defaults is not None else {}
        except Exception:  # noqa: BLE001 - 도식은 보조 표시
            dflt = {}
        vals: dict[str, Any] = {"kind": kind.jig_kind if kind is not None else "three_point"}
        used: list[str] = []
        for key, sp in self.jig_editor.spins.get(tid, {}).items():
            v = float(sp.value())
            if v <= 0 and key in dflt:
                v = float(dflt[key])
                used.append(key)
            vals[key] = v if v > 0 else None
        vals["defaults"] = tuple(used)
        if self.conditions is not None:
            row = self.conditions.row_values(self._diagram_row) or self.conditions.row_values(0)
            if row:
                vals.update({k: row[k] for k in ("orientation", "bend_line", "span_offset_mm")})
        self.diagram.set_values(vals)

    def flush_jig_edits(self, why: str) -> bool:
        """저장 안 된 지그·하중 편집을 먼저 저장한다. 저장했거나 편집이 없으면 True(다시 읽어도 됨),
        값이 잘못돼 저장하지 못하면 화면 값을 그대로 두고 경고한 뒤 False."""
        if not self._jig_dirty:
            return True
        try:
            done = self.jig_editor.apply(self._app.project_service)
        except Exception as e:  # noqa: BLE001
            self.say(f"⚠ {why}: 지그·하중 편집을 저장하지 못해 화면 값을 그대로 둡니다 — {describe_error(e)}. "
                     "값을 고친 뒤 [미리보기]로 저장하세요.", "danger")
            return False
        self._jig_dirty = False
        self.say(f"{why}: 저장 안 된 지그·하중 편집을 먼저 저장했습니다" + (f"({' · '.join(done)})" if done else "") + ".",
                 "warning")
        return True

    def _jig_edited(self) -> None:
        self._jig_dirty = True
        self.load_save_btn.setEnabled(bool(self.jig_editor.loads.changed_cases()))
        if self.recipe is not None:
            self.recipe.set_ready(False)
            # 하중(속도·질량)은 시험 레시피와 무관 → 지그 치수·재질을 고쳤을 때만 재확정 안내
            self.recipe.set_dirty(self.jig_editor.jig_edited_for(self.link_kind))
        self.refresh_steps()

    def save_loads(self) -> bool:
        """[하중 저장]: 바꾼 속도·질량·종료 시간만 케이스에 저장(시험 레시피와 무관해 재확정 불필요)."""
        svc = self._app.project_service
        try:
            done = self.jig_editor.loads.apply(svc)
        except Exception as e:  # noqa: BLE001
            say(self.load_message, describe_error(e), "danger")
            return False
        self.jig_editor.loads.load(svc.load().cases)
        self.load_save_btn.setEnabled(False)
        if not self.jig_editor.jig_touched:
            self._jig_dirty = False
        say(self.load_message, "저장: " + " · ".join(done) if done else "바뀐 값이 없습니다.",
            "success" if done else "neutral")
        self.refresh_steps()
        return bool(done)

    def _new_recipe(self) -> None:
        if self.recipe is not None and self.recipe.new_recipe(self.new_id_edit.text()):
            self.new_id_edit.clear()
            self.refresh_steps()

    # ================================================================ 단계 표시줄·배지
    def refresh_steps(self) -> None:
        st = self.steps
        st.set(0, *(pkg_step_or_todo(self._ctx) or (DONE, "저장됨")))
        br = self.recipe
        if br is None:
            ok = bool(self._summaries) and not self._preview_failed
            st.set(1, DONE if ok else TODO, "통과" if ok else "[미리보기]")
            st.set(2, TODO, "연결 없음", "이 시험에는 시험 레시피 연결이 없습니다")
            self.state_badge.show_state("unsaved" if self._jig_dirty else "none")
            return
        stale = br.stale()
        linked = br.linked()
        old = ", ".join(sorted(set(linked.values())))
        redo = bool(stale) or (br.dirty and bool(linked))
        if br.ready and not br.dirty:
            st.set(1, DONE, "통과")
        elif self._jig_dirty:
            st.set(1, REDO, "미저장", "지그·하중 편집이 아직 저장되지 않았습니다([미리보기] 때 저장)")
        elif self._preview_failed and not br.dirty:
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
        # 배지: 고른 레시피 기준(공통 글: 확정됨 · hash / 미확정 변경 / 재확정 필요 / 미확정 초안 / 미저장)
        rid = br.recipe_id()
        mine = any(v.partition("@")[0] == rid for v in linked.values())
        h = br.latest_hash(rid)
        if stale and mine:
            self.state_badge.show_state("redo")
        elif br.dirty and mine:
            self.state_badge.show_state("changed")
        elif self._jig_dirty:
            self.state_badge.show_state("unsaved")
        elif h is not None:
            self.state_badge.show_state("confirmed", h[:12])
        else:
            self.state_badge.show_state("draft")

    def _step_clicked(self, step: int) -> None:
        if step == 0:
            self.pkg_tab_requested.emit()
        elif step == 1:
            self.generate_btn.setFocus()
        else:
            self.confirm_btn.setFocus()

    # ================================================================ 미리보기·확정
    def confirm(self) -> bool:
        """[시험 레시피 확정]: 미리보기가 최신·통과면 바로 확정, 아니면 미리보기부터 돌리고 통과하면 확정."""
        br = self.recipe
        if br is None:
            return False
        if br.ready and not br.dirty:
            ok = br.confirm()
            self.refresh_steps()
            return ok
        self._confirm_after = True
        if not self.apply_and_generate():
            self._confirm_after = False
            return False
        self.say("미리보기·검사부터 합니다 — 통과하면 이어서 확정합니다.")
        return True

    def apply_and_generate(self) -> bool:
        """[미리보기]: PKG → 지그·충격체·하중을 자동 저장한 뒤 model_only 제출."""
        svc = self._app.project_service
        try:
            self._ctx.apply_package()
            done = self.jig_editor.apply(svc)
        except Exception as e:  # noqa: BLE001
            self.say(describe_error(e), "danger")
            return False
        self._jig_dirty = False
        (self._ctx.reload_project or self.reload_project)()
        if self.recipe is not None:
            self.recipe.set_dirty(False)
        run_id = self.submit()
        if run_id is None:
            return False
        self.say("저장: 패키지" + (" · " + " · ".join(done) if done else "") + f" → 미리보기 제출({run_id})", "success")
        return True

    def compile_warnings(self) -> list[str]:
        """방금 제출한 미리보기 컴파일 경고 중 블록 PKG 것(경로에 "package.blocks"): 보 이론 근사, 가압선 모서리."""
        try:
            warns = tuple(self._app.run_service.last_warnings)
        except Exception:  # noqa: BLE001 - 경고 표시는 보조
            return []
        return [i.message for i in warns if getattr(i, "severity", "") == "warning" and WARN_PATH in str(i.path)]

    def submit(self) -> str | None:
        self.show_warnings([])                 # 새 미리보기 제출 때 지난 경고를 지운다
        try:
            req = RunRequest("model_only", to_project_relative(self._app.project_root, self.picker.path()),
                             case_ids=self.preview_case_ids())
            run_id = str(self._app.run_service.submit(req))
            self._app.run_service.ensure_worker()
        except Exception as e:  # noqa: BLE001
            self.say(describe_error(e), "danger")
            return None
        if self.recipe is not None:
            self.recipe.set_ready(False)
        self._summaries = []
        self.model_combo.clear()
        self.show_checks(None, ())
        self._set_issues([])
        self.show_warnings(self.compile_warnings())
        self.panel.set_run(run_id)
        self.set_busy(True)
        self.run_submitted.emit(run_id)
        return run_id

    def _on_finished(self, run_id: str, status: str) -> None:
        self.set_busy(False)
        self.show_results(run_id)
        passed = bool(self._summaries) and all(c.get("passed") for s in self._summaries for c in s.get("checks", []))
        ok = status == "succeeded" and passed
        if self.recipe is not None:
            self.recipe.set_ready(ok)
        self._preview_failed = not ok
        if status != "succeeded":
            self.say(f"미리보기가 {status}로 끝났습니다. 아래 진행 로그를 확인하세요.", "danger")
            if self.log_section is not None:
                self.log_section.set_expanded(True)
        elif not passed:
            self.say("미리보기 완료 · 메쉬 검사 실패 — 오른쪽 실패 위치에서 [고칠 칸으로].", "danger")
        else:
            self.say("미리보기 완료 · 검사 전부 통과 — [시험 레시피 확정] 가능", "success")
        if self._confirm_after:          # [시험 레시피 확정]이 돌린 미리보기 → 통과하면 이어서 확정
            self._confirm_after = False
            if ok and self.recipe is not None:
                self.recipe.confirm()
            else:
                self.say("확정하지 않았습니다: 미리보기·메쉬 검사를 통과하지 못했습니다. 값을 고친 뒤 다시.", "danger")
        self.refresh_steps()

    def show_results(self, run_id: str) -> None:
        summaries = _files.read_model_summaries(self._app.project_root, run_id)
        self._run_id = run_id
        self._summaries = summaries
        self.model_combo.clear()
        issues: list[tuple[int, str]] = []
        for i, s in enumerate(summaries):
            failed = [c["name"] for c in s.get("checks", []) if not c.get("passed")]
            issues += [(i, n) for n in failed]
            self.model_combo.addItem(f"{'✓' if not failed else '✕'} {s.get('case', {}).get('case_id', '')} · "
                                     f"{s['model_id']}")
        if summaries:
            self.show_model(0)
        else:
            self.set_deck_dir(None)
        self._set_issues(issues)

    def show_model(self, idx: int) -> None:
        if not (0 <= idx < len(self._summaries)) or self._run_id is None:
            return
        s = self._summaries[idx]
        if self.model_combo.currentIndex() != idx:
            self.model_combo.setCurrentIndex(idx)
        draw_section(self.section_fig, s)
        self.section_canvas.draw_idle()
        q = s.get("quality", {})
        self.show_checks(quality_text(q.get("n_nodes"), q.get("n_elements"), q.get("min_scaled_jacobian"),
                                      q.get("max_aspect_ratio")),
                         [CheckRow(c["name"], CHECK_LABELS.get(c["name"], c["name"]), bool(c.get("passed")),
                                   fmt_value(c.get("value")), str(c.get("limit", "")), str(c.get("detail", "")))
                          for c in s.get("checks", [])])
        self.view_title.setText(f"{s.get('case', {}).get('case_id', '')} · {s['model_id']}")
        self.set_deck_dir(_files.run_path(self._app.project_root, self._run_id) / "models" / s["model_id"])
        try:
            self.viewer.set_preview(self._app.run_service.model_preview(self._run_id, s["model_id"]))
        except Exception as e:  # noqa: BLE001 - 3D 보기는 보조 표시
            self.viewer.canvas.clear()
            self.viewer.info.setText(describe_error(e))

    # ================================================================ 검사 실패 위치·고칠 칸
    def _set_issues(self, issues: list[tuple[int, str]]) -> None:
        self._issues = list(issues)
        self.issue_list.blockSignals(True)
        self.issue_list.clear()
        for i, name in self._issues:
            case = self._summaries[i].get("case", {}).get("case_id", "") if i < len(self._summaries) else ""
            it = QListWidgetItem(f"✕ {CHECK_LABELS.get(name, name)} · {case}")
            it.setToolTip(FIXES.get(name, (None, None, ""))[2])
            self.issue_list.addItem(it)
        self.issue_list.setCurrentRow(-1)
        self.issue_list.blockSignals(False)
        on = bool(self._issues)
        self.show_issue_widgets(on)
        self.issue_guide.setText("실패 항목을 누르면 고칠 곳을 알려 줍니다." if on else "")
        theme.set_tone(self.issue_guide, "")
        if on:
            self.select_issue(0)

    def select_issue(self, row: int) -> None:
        if not (0 <= row < len(self._issues)):
            self.issue_field_btn.setEnabled(False)
            return
        if self.issue_list.currentRow() != row:
            self.issue_list.blockSignals(True)
            self.issue_list.setCurrentRow(row)
            self.issue_list.blockSignals(False)
        i, name = self._issues[row]
        if self.model_combo.currentIndex() != i:
            self.show_model(i)
        where, _key, guide = FIXES.get(name, (None, None, "진행 로그를 확인하세요."))
        say(self.issue_guide, guide, "danger")
        self.issue_field_btn.setEnabled(where == "pkg" or self.tab_index(where or "") >= 0)

    def _check_clicked(self, row: int, _col: int) -> None:
        it = self.check_table.item(row, 0)
        name = it.data(Qt.UserRole) if it is not None else None
        cur = self.model_combo.currentIndex()
        k = next((n for n, (i, c) in enumerate(self._issues) if c == name and i == cur), -1)
        if k >= 0:
            self.select_issue(k)

    def goto_issue_field(self) -> bool:
        """[고칠 칸으로]: 실패 검사를 고칠 탭으로 옮기고 그 칸(지그 치수·스팬 이동)에 초점을 준다."""
        row = self.issue_list.currentRow()
        if not (0 <= row < len(self._issues)):
            return False
        i, name = self._issues[row]
        where, key, _guide = FIXES.get(name, (None, None, ""))
        case = self._summaries[i].get("case", {}) if i < len(self._summaries) else {}
        if where == "pkg":
            self.pkg_tab_requested.emit()
            return True
        if where == "conditions" and self.conditions is not None:
            self.show_tab("conditions")
            r = self.conditions.row_of(case.get("case_id", ""))
            if r >= 0:
                self.conditions.table.selectRow(r)
                w = self.conditions.table.cellWidget(r, 3)
                if w is not None:
                    w.setFocus(Qt.OtherFocusReason)
            return True
        if where == "jig" and self.tab_index("jig") >= 0:
            self.show_tab("jig")
            group = self.jig_editor.spins.get(case.get("test_id", ""), {}) or next(iter(self.jig_editor.spins.values()),
                                                                                   {})
            sp = group.get(key or "") or next(iter(group.values()), None)
            if sp is not None:
                sp.setFocus(Qt.OtherFocusReason)
                sp.selectAll()
            return True
        return False


__all__ = ["CHECK_LABELS", "FIXES", "JigTestPanel", "WARN_PATH", "draw_section", "panel_description"]
