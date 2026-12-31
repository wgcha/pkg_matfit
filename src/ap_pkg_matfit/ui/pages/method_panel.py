"""3점굽힘 시험 탭(`MethodTestPanel`, 단계 18 E1): 연결 종류(TestKind.recipe_link)의 서비스가 조합 API(`preview_combo`·
`combo_status`)를 가진 공용 지그 시험 탭(굽힘 3점·4점). 방법 고르기·저장·미리보기·확정 흐름은 `method_flow.MethodFlow`이고
여기는 굽힘에만 있는 것(위치 조건, 굽힘 지그·단면·도식, 블록 PKG 안내, 예전 케이스 단위 지그)만 둔다. 계약: docs/contracts/
stage18e-recipe-split-ui.md §2.

하위 탭: 위치 조건(방법 조건 표, 바꾸면 바로 저장) → 지그·치수(`BendMethodEditor` + 마찰) → 케이스별 하중 → 대상 PKG →
PKG별 확정 현황.

recipe_link가 없거나 조합 API가 없는 시험(예: 시험용 인장)은 예전 `JigTestPanel`을 쓴다(`jig_test_panel`).
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QScrollArea, QVBoxLayout, QWidget

from ap_pkg_matfit.application.bend_recipes import BALL_BEND_WARNING, BLOCK_BEND_WARNING, BendMethod, BendMethodCondition
from ap_pkg_matfit.application.method_fields import clash_note, merge_edits
from ap_pkg_matfit.application.recipe_combos import condition_key, condition_method
from ap_pkg_matfit.domain.geometry import is_layered, is_specimen
from ap_pkg_matfit.domain.pkg_mesh import resolve_mesh
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import combo_model as cm
from ap_pkg_matfit.ui.bend_diagram import BendDiagram
from ap_pkg_matfit.ui.pages.bend_conditions import CELL_KEYS, MethodConditionTable
from ap_pkg_matfit.ui.pages.combo_tabs import ComboLinkState
from ap_pkg_matfit.ui.pages.jig_panel import BEND_JIGS, CHECK_LABELS, FIXES, JigTestPanel, draw_section
from ap_pkg_matfit.ui.pages.method_flow import MethodFlow, ModelEntry
from ap_pkg_matfit.ui.pages.model_editors import BendMethodEditor, JigEditor
from ap_pkg_matfit.ui.pages.recipe_library_actions import RecipeLibraryActions
from ap_pkg_matfit.ui.pages.recipe_steps import COMBO_TITLES
from ap_pkg_matfit.ui.pages.test_panel import PanelContext, TestPanelFrame, say
from ap_pkg_matfit.ui.widgets import make_canvas

DESCRIPTION = ("시험 레시피(시험 방법)의 위치 조건·지그를 정하고 대상 PKG를 고른 뒤 [미리보기]로 PKG마다 메쉬를 검사하고 "
               "[시험 레시피 확정]으로 PKG별 시험 모델을 확정합니다.")
LEGACY_TITLE = "예전 시험(케이스 단위 지그)"


def combo_capable(app: Any, link_kind: str | None) -> bool:
    """이 연결 종류가 방법·조합 화면을 쓰는가(서비스에 `preview_combo`·`combo_status`가 있다)."""
    links = getattr(app, "recipe_links", None)
    if link_kind is None or links is None:
        return False
    try:
        svc = links.service(link_kind)
    except Exception:  # noqa: BLE001
        return False
    return callable(getattr(svc, "preview_combo", None)) and callable(getattr(svc, "combo_status", None))


def jig_test_panel(ctx: PanelContext) -> QWidget:
    """"jig" 시험 탭 패널: 조합 API가 있는 연결(굽힘)이면 `MethodTestPanel`, 아니면 예전 `JigTestPanel`."""
    link = next((k.recipe_link for k in ctx.kinds if k.recipe_link), None)
    return MethodTestPanel(ctx) if combo_capable(ctx.app, link) else JigTestPanel(ctx)


class MethodTestPanel(RecipeLibraryActions, ComboLinkState, MethodFlow, TestPanelFrame):
    """방법·조합 시험 탭(굽힘). `PanelContext.kinds` 중 연결 종류가 같은 시험이 방법의 시험 후보다."""
    form_fields = ("test_id", "jig_profile_id", "jig_overrides", "support_material", "punch_material",
                   "friction_static", "friction_dynamic", "friction_decay", "pkg_mesh", "pkg_element")
    check_labels = CHECK_LABELS
    fixes = {**FIXES,
             "aspect_ratio": ("jig", "min_elements_per_layer",
                              "가늘고 긴 요소가 있습니다 — 지그·치수의 패키지 메쉬 크기에서 층당 최소 요소 수나 평면 크기를 줄이세요. "
                              "얇은 층 때문이면 종횡비 한도를 올리세요."),
             "jacobian_positive": ("pkg", None, "찌그러진 요소가 있습니다 — PKG 층 두께와 지그·치수의 패키지 메쉬 크기를 확인하세요.")}

    def __init__(self, ctx: PanelContext, parent: QWidget | None = None) -> None:
        super().__init__(ctx.label or "시험", DESCRIPTION, parent, titles=COMBO_TITLES)
        app = ctx.app
        self.init_flow(ctx)
        self._diagram_test: str | None = None
        self._diagram_row = 0
        self.new_btn.setToolTip("새 시험 레시피(전면 조건 하나, 적층 PKG 전부 적용)를 만듭니다.")

        # ---------------------------------------------------------- 위치 조건
        self.conditions = MethodConditionTable()
        self.conditions.save = self._save_conditions
        self.conditions.taken = self._condition_keys
        self._condition_clash = ""                      # 다른 곳에서도 바꾼 조건 칸의 안내(저장 글에 붙인다)
        cond_tab = QWidget()
        ctl = QVBoxLayout(cond_tab)
        ctl.setContentsMargins(0, 8, 0, 0)
        ctl.addWidget(self.conditions, 1)
        self.add_tab("conditions", cond_tab)

        # ---------------------------------------------------------- 지그·치수(방법) + 예전 시험(케이스 단위)
        self._jig_defaults = getattr(app.project_service, "jig_defaults", None)
        self.method_editor = BendMethodEditor(self.tests, defaults=self._jig_defaults, targets=self._target_packages,
                                              mesh_of=getattr(getattr(app, "profile_catalog", None), "mesh", None))
        legacy = (lambda tid: self._owns(tid) and getattr(TEST_KINDS.get(tid), "recipe_link", None) != self.link_kind)
        self.jig_editor = JigEditor(owns=legacy, defaults=self._jig_defaults)
        jig_body = QWidget()
        jb = QVBoxLayout(jig_body)
        jb.setContentsMargins(0, 0, 0, 0)
        jb.setSpacing(10)
        jb.addWidget(self.method_editor)
        self.legacy_title = QLabel(LEGACY_TITLE)
        self.legacy_title.setObjectName("cardTitle")
        jb.addWidget(self.legacy_title)
        jb.addWidget(self.jig_editor)
        jb.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(jig_body)
        jig_tab = QWidget()
        jl = QVBoxLayout(jig_tab)
        jl.setContentsMargins(0, 8, 0, 0)
        jl.addWidget(scroll, 1)
        self.add_tab("jig", jig_tab)
        self.add_flow_tabs()

        # ---------------------------------------------------------- 오른쪽: 단면·검사 실패 위치
        self.section_canvas, self.section_fig = make_canvas(6, 3)
        draw_section(self.section_fig, None)
        self.set_side_view(self.section_canvas, "단면")
        self.issue_field_btn.setToolTip("이 실패를 고칠 입력 칸(위치 조건·지그·치수 또는 시편 설계 탭)으로 이동합니다.")
        self.generate_btn.setToolTip("PKG·지그 편집을 저장하고 대상 PKG × 조건마다 메쉬를 만들어 검사합니다(덱은 만들지 "
                                     "않습니다).")

        # ---------------------------------------------------------- 변수 도식(굽힘 지그)
        self._bend_ids = tuple(t for t in self.tests if getattr(TEST_KINDS.get(t), "jig_kind", "") in BEND_JIGS)
        if self._bend_ids:
            self.set_diagram(BendDiagram())
            self.method_editor.edited.connect(self.refresh_diagram)
            self.conditions.changed.connect(self.refresh_diagram)
            self.conditions.table.currentCellChanged.connect(lambda r, *_a: self._diagram_at_row(r))
        self.conditions.changed.connect(self._conditions_saved)
        self.jig_editor.edited.connect(self._form_edited)
        self.start_flow()

    # ================================================================ 대상·새 방법·미리보기 모델
    def takes(self, package: Any) -> bool:
        return not is_specimen(package)

    def default_method(self, method_id: str) -> BendMethod:
        """탭 첫 시험·기본 지그·기본 메쉬, 조건 front 하나, 적층 PKG 전부 적용."""
        tid = self.tests[0]
        kind = TEST_KINDS.get(tid)
        return BendMethod(method_id=method_id, test_id=tid, jig_profile_id=kind.default_jig if kind is not None else "",
                          jig_overrides=(), mesh_id=cm.DEFAULT_MESH_ID,
                          conditions=(BendMethodCondition("front", "front"),),
                          applies_to=self.valid_targets(method_id, self._packages))

    def valid_targets(self, method_id: str, packages: Sequence[Any]) -> tuple[str, ...]:
        """적층 PKG만(가져온 모델은 사람이 켠다)."""
        return super().valid_targets(method_id, [p for p in packages if is_layered(p)])

    def preview_builder(self, method: BendMethod) -> Callable[[Any, str], tuple[Any, dict[str, Any]]]:
        svc = self.svc
        try:
            mesh = resolve_mesh(self._app.profile_catalog.mesh(method.mesh_id), method.pkg_mesh)
        except Exception:  # noqa: BLE001 - 단면 격자선 표시용
            mesh = None

        def build(package: Any, key: str) -> tuple[Any, dict[str, Any]]:
            built = svc.preview_combo(method.method_id, package.package_id, keys=[key])[0]
            return built, cm.built_summary(built, package, mesh)
        return build

    def draw_side(self, summary: dict[str, Any] | None) -> None:
        draw_section(self.section_fig, summary)
        self.section_canvas.draw_idle()

    def package_warnings(self, package_id: str) -> list[str]:
        """방법 검사의 경고(가압선이 블록 모서리에 걸림 등) + 블록 PKG 보 이론 근사."""
        out = super().package_warnings(package_id)
        pkg = next((p for p in self._packages if p.package_id == package_id), None)
        if pkg is not None and len(getattr(pkg, "blocks", ()) or ()) >= 2:
            out.append(BLOCK_BEND_WARNING)
        if getattr(pkg, "balls", None) is not None:
            out.append(BALL_BEND_WARNING)
        return out

    def focus_field(self, tab: str, key: str | None, entry: ModelEntry) -> None:
        """위치 조건이면 그 조건 행의 스팬 이동, 지그·치수면 그 지그 칸(없으면 첫 칸)."""
        if tab == "conditions":
            r = self.conditions.row_of(entry.key)
            if r >= 0:
                self.conditions.table.selectRow(r)
                w = self.conditions.table.cellWidget(r, 3)
                if w is not None:
                    w.setFocus(Qt.OtherFocusReason)
        elif tab == "jig":
            ed = self.method_editor
            group = {**ed.spins.get(ed.current_test(), {}), **ed.mesh_spins}
            sp = group.get(key or "") or next(iter(group.values()), None)
            if sp is not None:
                sp.setFocus(Qt.OtherFocusReason)
                sp.selectAll()

    # ================================================================ 위치 조건·지그 폼
    def condition_ids(self, method: BendMethod) -> list[str]:
        return [f"{method.method_id}:{c.key}" for c in method.conditions]

    def _cases_by_key(self, mid: str | None) -> dict[str, tuple[str, ...]]:
        out: dict[str, list[str]] = {}
        for c in self._cases:
            if c.condition_id and condition_method(c.condition_id) == mid:
                out.setdefault(condition_key(c.condition_id) or "", []).append(c.case_id)
        return {k: tuple(v) for k, v in out.items()}

    def show_conditions(self) -> None:
        self.conditions.load(self.method(), self._cases_by_key(self._method_id))

    def _target_packages(self) -> tuple[Any, ...]:
        m = self.method()
        on = set(m.applies_to) if m is not None else set()
        return tuple(p for p in self._packages if p.package_id in on)

    def targets_shown(self) -> None:
        self.method_editor.refresh_mesh_note()

    def fill_form(self, method: BendMethod | None) -> None:
        has_cases = bool(self._cases_by_key(self._method_id)) or any(st.cases for st in self._mine().values())
        self.method_editor.load(method, has_cases=has_cases)

    def show_form(self, method: BendMethod | None, form: bool) -> None:
        self.show_conditions()
        if form:
            self.fill_form(method)
            self.jig_editor.load(self._cases)
        else:
            self.jig_editor.sync_cases(self._cases)
        has_legacy = any(not box.isHidden() for box in self.jig_editor.groups.values())
        self.legacy_title.setVisible(has_legacy)
        self.jig_editor.setVisible(has_legacy)

    @property
    def unsaved(self) -> bool:
        return super().unsaved or self.jig_editor.jig_touched

    @property
    def recipe_unsaved(self) -> bool:
        return super().recipe_unsaved or self.jig_editor.jig_touched     # 예전 시험 지그 칸도 ①의 "지그" 편집이다

    def library_dirty(self) -> bool:
        return self.method_editor.dirty                 # 하중·예전 시험 지그 편집은 시험 레시피 값이 아니다

    def flush_extra(self) -> list[str]:
        return self.jig_editor.apply(self._app.project_service) if self.jig_editor.jig_touched else []

    def _save_conditions(self, method: Any) -> tuple[str, ...]:
        """위치 조건 표에서 바꾼 조건 칸만 지금 파일의 방법에 얹어 저장한다(지그 폼 미저장 편집은 그대로 둔다)."""
        shown = self.conditions.method
        with self._app.project_service.hold_lock():
            new, clashes = merge_edits(shown, replace(shown, conditions=method.conditions),
                                       self.svc.method(method.method_id))
            synced = self._app.recipe_links.save_method(self.link_kind, new)
        self._condition_clash = clash_note(self.link_kind, clashes)
        return tuple(synced)

    def _condition_keys(self) -> tuple[str, ...]:
        """지금 파일에 있는 조건 키(다른 곳에서 더한 조건과 이름이 겹치지 않게)."""
        return tuple(c.key for c in self.svc.method(self._method_id).conditions) if self._method_id else ()

    def _conditions_saved(self) -> None:
        """위치 조건 저장 뒤: 행이 늘거나 줄었거나 다른 곳에서 바꾼 칸이 있을 때만 표를 다시 그린다(칸 하나를 고친 것은 그 칸
        그대로 — 초점 유지)."""
        self._read()
        m = self.method()
        if m is None or not self.conditions.shows(m):
            self.conditions.load(m, self._cases_by_key(self._method_id))
        else:
            self.conditions.method = m
        note, self._condition_clash = self._condition_clash, ""
        if note:
            say(self.conditions.message, f"{self.conditions.message.text()} ⚠ {note}", "warning")
        errs = [i.message for i in self._issues_by if i.severity == "error" and ".conditions." in str(i.path)]
        if errs:                     # 저장은 했지만 적용 PKG에 맞지 않는 조건(형상 오류): 바로 알린다
            more = f" 외 {len(errs) - 1}건" if len(errs) > 1 else ""
            say(self.conditions.message, f"{self.conditions.message.text()} ⚠ 이 조건으로는 모델을 만들 수 없습니다 — "
                                         f"{errs[0]}{more}", "danger")
        self._after_save()

    # ================================================================ 변수 도식
    def diagram_key(self, widget: QWidget) -> str | None:
        for tid, group in self.method_editor.spins.items():
            for key, sp in group.items():
                if widget is sp:
                    self._diagram_test = tid
                    self.refresh_diagram()
                    return key
        r, c = self.conditions.cell_of(widget)
        if r >= 0:
            self._diagram_at_row(r)
            return CELL_KEYS[c]
        return None

    def _diagram_at_row(self, row: int) -> None:
        if row >= 0:
            self._diagram_row = row
            self.refresh_diagram()

    def refresh_diagram(self) -> None:
        if self.diagram is None or not self._bend_ids:
            return
        tid = self.method_editor.current_test()
        if tid not in self._bend_ids:
            tid = self._bend_ids[0]
        kind = TEST_KINDS.get(tid)
        try:
            dflt = dict(self._jig_defaults(tid)) if self._jig_defaults is not None else {}
        except Exception:  # noqa: BLE001 - 도식은 보조 표시
            dflt = {}
        vals: dict[str, Any] = {"kind": kind.jig_kind if kind is not None else "three_point"}
        used: list[str] = []
        for key, sp in self.method_editor.spins.get(tid, {}).items():
            v = float(sp.value())
            if v <= 0 and key in dflt:
                v = float(dflt[key])
                used.append(key)
            vals[key] = v if v > 0 else None
        vals["defaults"] = tuple(used)
        row = self.conditions.row_values(self._diagram_row) or self.conditions.row_values(0)
        if row:
            vals.update({k: row[k] for k in ("orientation", "bend_line", "span_offset_mm")})
        self.diagram.set_values(vals)


__all__ = ["DESCRIPTION", "MethodTestPanel", "combo_capable", "jig_test_panel"]
