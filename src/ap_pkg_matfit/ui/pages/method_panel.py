"""시험 레시피(방법)·조합 시험 패널(`MethodTestPanel`, 단계 18 E1): 연결 종류(TestKind.recipe_link)의 서비스가 조합
API(`preview_combo`·`combo_status`)를 가진 공용 지그 시험 탭(굽힘 3점·4점)이 쓴다. 계약: docs/contracts/
stage18e-recipe-split-ui.md §2.

위 줄: [방법 ▾ "bend_std · 확정 2/3"] [새 ID] [새로 만들기] [복사] [삭제], 그 아래 라이브러리 상태 줄(단계 25,
`RecipeLibraryActions`). 하위 탭: 위치 조건(방법 조건 표, 바꾸면 바로
저장) → 지그·치수(`BendMethodEditor` + 마찰, [미리보기]·[시험 레시피 확정]·방법 전환·다시 읽기 때 저장) → 케이스별
하중(조건·PKG 칸) → 적용 PKG(☑ 바꾸면 바로 저장) → 조합 현황(행 PKG × 열 방법). 방법 저장은 모두
`RecipeLinkService.save_method`(방법 + 적용 PKG 케이스 조건 사본).

[미리보기] = PKG 탭 저장 → 폼 저장 → 적용 PKG × 조건마다 `preview_combo(m, p, keys=[k])`(배경 작업, 덱 없음). 결과는 이번
세션 동안 (방법, PKG)별로 두고, 적용 PKG 표 행을 고르면 오른쪽 3D·단면·메쉬 검사가 그 조합(조건별 모델 콤보)을 보인다.
[시험 레시피 확정] = 이 방법 적용 PKG 중 확정 아닌 것에 `confirm_combos`(미리보기 없이 눌러도 된다: 백엔드가 검사) — 배경
작업은 스냅샷(`confirm_snapshots`)만, 케이스 조건 사본·자동 연결(`link_combos`, project.json)은 끝난 뒤 UI 스레드에서. 작업
중에는 하위 탭(바로 저장하는 표·칸)을 끈다(`TestPanelFrame.run_task`).

recipe_link가 없거나 조합 API가 없는 시험(예: 시험용 인장)은 예전 `JigTestPanel`을 쓴다(`jig_test_panel`).
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QListWidgetItem, QScrollArea, QVBoxLayout, QWidget

from ap_pkg_matfit.application.bend_recipes import BLOCK_BEND_WARNING, BendMethod, BendMethodCondition
from ap_pkg_matfit.application.recipe_combos import check_method_id, combo_id, condition_key, condition_method
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import is_layered, is_tape
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import combo_model as cm
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.bend_diagram import BendDiagram
from ap_pkg_matfit.ui.pages.bend_conditions import CELL_KEYS, MethodConditionTable
from ap_pkg_matfit.ui.pages.case_loads import CaseLoadTable, condition_text
from ap_pkg_matfit.ui.pages.combo_tabs import AppliesTable, ComboLinkState, ComboMatrix
from ap_pkg_matfit.ui.pages.jig_panel import BEND_JIGS, CHECK_LABELS, FIXES, JigTestPanel, draw_section
from ap_pkg_matfit.ui.pages.model_editors import BendMethodEditor, JigEditor
from ap_pkg_matfit.ui.pages.recipe_library_actions import RecipeLibraryActions
from ap_pkg_matfit.ui.pages.recipe_steps import COMBO_TITLES, REDO
from ap_pkg_matfit.ui.pages.test_panel import (CheckRow, PanelContext, TestPanelFrame, ask, fmt_value, load_tab_widgets,
                                               pkg_step_or_todo, say)
from ap_pkg_matfit.ui.view_models import describe_error, quality_text
from ap_pkg_matfit.ui.widgets import make_canvas

DESCRIPTION = ("시험 레시피(시험 방법)의 위치 조건·지그를 정하고 대상 PKG를 고른 뒤 [미리보기]로 PKG마다 메쉬를 검사하고 "
               "[시험 레시피 확정]으로 PKG별 시험 모델을 확정합니다.")
ID_TIP = "영문 소문자·숫자·_·-, 40자 이내, '--'·앞뒤 '-' 금지(비우면 자동)"
CONFIRM_TIP = ("이 시험 레시피의 대상 PKG 중 확정 안 된 PKG별 시험 모델을 확정합니다(검사는 확정 때도 합니다). 확정했는데 확정 모델이 반영 안 된 "
               "케이스가 있으면 반영합니다.")
LEGACY_TITLE = "예전 시험(케이스 단위 지그)"


@dataclass(frozen=True)
class ModelEntry:
    """미리보기 모델 하나(조합의 조건 하나): 요약(단면·검사), 3D 배열. 실패면 summary·arrays 없음."""
    package_id: str
    key: str
    result: cm.ConditionPreview
    summary: dict[str, Any] | None = None
    arrays: Any = None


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


class MethodTestPanel(RecipeLibraryActions, ComboLinkState, TestPanelFrame):
    """방법·조합 시험 탭(굽힘). `PanelContext.kinds` 중 연결 종류가 같은 시험이 방법의 시험 후보다."""

    def __init__(self, ctx: PanelContext, parent: QWidget | None = None) -> None:
        super().__init__(ctx.label or "시험", DESCRIPTION, parent, titles=COMBO_TITLES)
        app = ctx.app
        self._app = app
        self._ctx = ctx
        ids = {k.test_id for k in ctx.kinds}
        self._owns = ctx.owns or (lambda tid: tid in ids)
        self.link_kind: str = next(k.recipe_link for k in ctx.kinds if k.recipe_link)
        self.svc: Any = app.recipe_links.service(self.link_kind)
        self.tests = tuple(k.test_id for k in ctx.kinds if k.recipe_link == self.link_kind and not k.legacy)
        self._method_id: str | None = None
        self._methods: dict[str, Any] = {}             # 방법 ID → 저장된 방법(읽을 수 없으면 빠짐)
        self._statuses: tuple[Any, ...] = ()           # 이 연결 종류의 조합 표(combo_table)
        self._issues_by: tuple[Any, ...] = ()          # 지금 방법 method_issues
        self._cases: tuple[Any, ...] = ()
        self._packages: tuple[Any, ...] = ()
        self._previews: dict[tuple[str, str], cm.PackagePreview] = {}
        self._models: dict[tuple[str, str], list[ModelEntry]] = {}
        self._shown: list[ModelEntry] = []             # 지금 모델 콤보(고른 조합의 조건들)
        self._shown_pkg: str | None = None
        self._issues: list[tuple[int, str]] = []       # (모델 콤보 번호, 실패 검사 키)
        self._diagram_test: str | None = None
        self._diagram_row = 0
        self._loads_touched = False                    # 하중 표를 고침(아직 [하중 저장] 안 함)
        self.init_link_state()                         # 확정인데 연결 안 된 케이스(`ComboLinkState`)
        self.confirm_delete = lambda text: ask(self, "시험 레시피 삭제", text)

        # ---------------------------------------------------------- 시험 레시피 줄
        self.show_method_buttons()
        self.init_library(self.link_kind, getattr(app, "recipe_library", None))
        self.new_id_edit.setToolTip(ID_TIP)
        self.new_btn.setToolTip("새 시험 레시피(전면 조건 하나, 적층 PKG 전부 적용)를 만듭니다.")
        self.copy_btn.setToolTip("지금 시험 레시피를 새 ID로 복사합니다(비우면 <ID>_2 …).")
        self.delete_btn.setToolTip("지금 시험 레시피를 지웁니다(쓰는 케이스가 있으면 거절).")
        self.recipe_combo.setToolTip("시험 레시피(시험 방법) · 대상 PKG 중 확정한 PKG 수")

        # ---------------------------------------------------------- 위치 조건
        self.conditions = MethodConditionTable()
        self.conditions.save = self._save_conditions
        cond_tab = QWidget()
        ctl = QVBoxLayout(cond_tab)
        ctl.setContentsMargins(0, 8, 0, 0)
        ctl.addWidget(self.conditions, 1)
        self.add_tab("conditions", cond_tab)

        # ---------------------------------------------------------- 지그·치수(방법) + 예전 시험(케이스 단위)
        self._jig_defaults = getattr(app.project_service, "jig_defaults", None)
        self.method_editor = BendMethodEditor(self.tests, defaults=self._jig_defaults)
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

        # ---------------------------------------------------------- 케이스별 하중(조건·PKG 칸)
        self.loads = CaseLoadTable(lambda c: self._owns(c.test_id), combo=True)
        self.loads.attach(app, self.tests)
        self.loads.attach_combo(self.link_kind, self._condition_items, self._condition_packages,
                                self._default_condition)
        load_tab, self.load_save_btn, self.load_message = load_tab_widgets(self.loads)
        self.add_tab("loads", load_tab)

        # ---------------------------------------------------------- 적용 PKG · 조합 현황
        self.applies = AppliesTable()
        self.applies.set_applies = self._set_applies
        self.add_tab("applies", self.applies)
        self.matrix = ComboMatrix()
        self.add_tab("matrix", self.matrix)

        # ---------------------------------------------------------- 오른쪽: 단면·모델 콤보·검사 실패 위치
        self.section_canvas, self.section_fig = make_canvas(6, 3)
        draw_section(self.section_fig, None)
        self.set_side_view(self.section_canvas, "단면")
        self.model_combo.setVisible(True)
        self.model_combo.setToolTip("고른 PKG의 조건(모델)을 고릅니다.")
        self.deck_btn.setVisible(False)                 # 굽힘 미리보기는 해석 덱을 만들지 않는다(덱은 실행 때)
        self.issue_clear_btn.setVisible(False)
        self.issue_field_btn.setToolTip("이 실패를 고칠 입력 칸(위치 조건·지그·치수 또는 시편 설계 탭)으로 이동합니다.")
        self.generate_btn.setToolTip("PKG·지그 편집을 저장하고 대상 PKG × 조건마다 메쉬를 만들어 검사합니다(덱은 만들지 "
                                     "않습니다).")
        self.confirm_btn.setToolTip(CONFIRM_TIP)

        # ---------------------------------------------------------- 변수 도식(굽힘 지그)
        self._bend_ids = tuple(t for t in self.tests if getattr(TEST_KINDS.get(t), "jig_kind", "") in BEND_JIGS)
        if self._bend_ids:
            self.set_diagram(BendDiagram())
            self.method_editor.edited.connect(self._refresh_diagram)
            self.conditions.changed.connect(self._refresh_diagram)
            self.conditions.table.currentCellChanged.connect(lambda r, *_a: self._diagram_at_row(r))

        # ---------------------------------------------------------- 신호
        self.recipe_combo.activated.connect(lambda _i: self.select_method(self.recipe_combo.currentData()))
        self.new_btn.clicked.connect(lambda: self.new_method())
        self.copy_btn.clicked.connect(lambda: self.copy_method())
        self.delete_btn.clicked.connect(lambda: self.delete_method())
        self.conditions.changed.connect(self._conditions_saved)
        self.method_editor.edited.connect(self._form_edited)
        self.jig_editor.edited.connect(self._form_edited)
        self.loads.edited.connect(self._loads_edited)
        self.loads.cases_changed.connect(lambda _cid="": self._cases_changed(True))
        self.loads.assigned.connect(lambda _cid: self._cases_changed(False))
        self.load_save_btn.clicked.connect(self.save_loads)
        self.applies.changed.connect(self._applies_saved)
        self.applies.package_selected.connect(self.show_package)
        self.matrix.open_cell.connect(self.open_cell)
        self.matrix.confirm_requested.connect(self.confirm_cells)
        self.generate_btn.clicked.connect(self.apply_and_generate)
        self.confirm_btn.clicked.connect(self.confirm)
        self.steps.clicked.connect(self._step_clicked)
        self.model_combo.activated.connect(lambda _i: self.show_model(self.model_combo.currentIndex()))
        self.check_table.cellClicked.connect(self._check_clicked)
        self.issue_list.currentRowChanged.connect(self.select_issue)
        self.issue_field_btn.clicked.connect(self.goto_issue_field)
        self.show_checks(None, ())
        self.reload_project()

    # ================================================================ 읽기(디스크 → 캐시)
    @property
    def method_id(self) -> str | None:
        return self._method_id

    def method(self) -> Any:
        """지금 방법(저장본). 없으면 None."""
        return self._methods.get(self._method_id or "")

    def _read(self) -> None:
        """방법·조합 표·케이스·PKG를 다시 읽는다(화면은 `_show`). 처음 읽을 때 한 번 확정 조합의 연결 안 된 케이스를
        잇는다(`ComboLinkState.recover_links`)."""
        recovered = self.recover_links(self._app.recipe_links, self.link_kind)
        if recovered:
            self.say(recovered, "warning")
        methods: dict[str, Any] = {}
        try:
            ids = self.svc.methods()
        except Exception as e:  # noqa: BLE001
            ids = ()
            self.say(describe_error(e), "danger")
        for mid in ids:
            try:
                methods[mid] = self.svc.method(mid)
            except MatfitError:
                continue                       # 읽을 수 없는 방법은 조합 현황 사유 행으로 보인다
        self._methods = methods
        if self._method_id not in methods:
            self._method_id = next(iter(methods), None)
        try:
            self._statuses = tuple(self._app.recipe_links.combo_table(self.link_kind))
        except Exception:  # noqa: BLE001 - 표시는 보조
            self._statuses = ()
        self.read_unlinked(self._app.recipe_links, self._statuses)
        try:
            m = self._app.project_service.load()
            self._cases = tuple(m.cases)
            self._packages = tuple(p for p in m.packages if not is_tape(p))
            self._methods, self._statuses = cm.keep_known(methods, self._statuses, self._packages)
        except Exception as e:  # noqa: BLE001
            self.say(describe_error(e), "danger")
        self._issues_by = ()
        if self._method_id:
            try:
                self._issues_by = tuple(self.svc.method_issues(self._method_id))
            except MatfitError:
                self._issues_by = ()
        self.read_library()

    def _mine(self) -> dict[str, Any]:
        """지금 방법의 조합 상태(PKG → ComboStatus)."""
        return {s.package_id: s for s in self._statuses if s.method_id == self._method_id and s.package_id}

    def _cases_by_key(self, mid: str | None) -> dict[str, tuple[str, ...]]:
        out: dict[str, list[str]] = {}
        for c in self._cases:
            if c.condition_id and condition_method(c.condition_id) == mid:
                out.setdefault(condition_key(c.condition_id) or "", []).append(c.case_id)
        return {k: tuple(v) for k, v in out.items()}

    # ---- 하중 표 조건·PKG 칸
    def _condition_items(self) -> list[tuple[str, str]]:
        """(조건 ID `m:key`, 글 "key · m" — 좁은 칸에서도 조건 키가 먼저 보이게)."""
        return [(f"{mid}:{c.key}", condition_text(f"{mid}:{c.key}")) for mid, m in self._methods.items()
                for c in m.conditions]

    def _condition_packages(self, condition_id: str | None) -> tuple[str, ...]:
        m = self._methods.get(condition_method(condition_id)) if condition_id else None
        return tuple(m.applies_to) if m is not None else ()

    def _default_condition(self) -> str | None:
        m = self.method()
        return f"{m.method_id}:{m.conditions[0].key}" if m is not None and m.conditions else None

    # ================================================================ 화면 채우기
    def _show(self, form: bool = True) -> None:
        """캐시로 위 줄·탭·표·단계를 다시 채운다. form = 지그 폼도 저장본으로(저장 실패면 False로 화면 값 유지)."""
        self._fill_methods()
        m = self.method()
        on = m is not None
        cases = self._cases_by_key(self._method_id)
        self.conditions.load(m, cases)
        if form:
            self.method_editor.load(m, has_cases=bool(cases) or any(st.cases for st in self._mine().values()))
            self.jig_editor.load(self._cases)
        else:
            self.jig_editor.sync_cases(self._cases)
        has_legacy = any(not box.isHidden() for box in self.jig_editor.groups.values())
        self.legacy_title.setVisible(has_legacy)
        self.jig_editor.setVisible(has_legacy)
        self.loads.sync_cases(self._cases)
        self._loads_touched = self._loads_touched and bool(self.loads.changed_cases())
        self.load_save_btn.setEnabled(self._loads_touched)
        self._fill_applies()
        self.matrix.load([p.package_id for p in self._packages], list(self._methods), self._statuses, self._unlinked)
        for w in (self.copy_btn, self.delete_btn):
            w.setEnabled(on and not self.task_busy())      # 작업 중에는 끈 채로(끝나면 `task_finished`가 켠다)
        self.show_package(self._shown_pkg if self._shown_pkg in (m.applies_to if on else ()) else
                          (m.applies_to[0] if on and m.applies_to else None))
        self.refresh_steps()
        self._refresh_diagram()

    def _fill_methods(self) -> None:
        cb = self.recipe_combo
        cb.blockSignals(True)
        cb.clear()
        for mid in self._methods:
            cb.addItem(cm.method_label(mid, self._statuses), mid)
        if self._method_id:
            cb.setCurrentIndex(cb.findData(self._method_id))
        cb.blockSignals(False)

    def _fill_applies(self) -> None:
        m = self.method()
        mine = self._mine()
        pkgs = {p.package_id: p for p in self._packages}
        current = self._current_method()
        previews = {}
        for p, pkg in pkgs.items():
            pv = self._previews.get((self._method_id or "", p))
            previews[p] = cm.preview_text(pv, cm.change_key(current, pkg) if current is not None else None)
        errors: dict[str, list[str]] = {}
        for i in self._issues_by:
            path = str(i.path)
            if i.severity == "error" and path.startswith("applies_to."):
                p = path.split(".")[1]
                errors.setdefault(p, []).append(i.message)
        cases = {p: st.cases for p, st in mine.items()}
        self.applies.load(self._packages, m.applies_to if m is not None else (), mine, previews, errors, cases,
                          enabled=m is not None)

    def _current_method(self) -> Any:
        """화면 값을 쓴 방법(지그 폼 미저장 편집 포함). 없으면 None."""
        m = self.method()
        if m is None:
            return None
        form = self.method_editor.method()
        if form is None or not self.method_editor.dirty:
            return m
        return self._merge_form(m, form)

    @staticmethod
    def _merge_form(saved: Any, form: Any) -> Any:
        """저장본에 지그 폼 칸만 쓴다(위치 조건·적용 PKG는 저장본 그대로: 바로 저장되는 칸)."""
        return replace(saved, test_id=form.test_id, jig_profile_id=form.jig_profile_id,
                       jig_overrides=form.jig_overrides, support_material=form.support_material,
                       punch_material=form.punch_material, friction_static=form.friction_static,
                       friction_dynamic=form.friction_dynamic, friction_decay=form.friction_decay)

    # ================================================================ 2. 모델 페이지와 주고받기
    def run_panels(self) -> list[Any]:
        return []

    @property
    def unsaved(self) -> bool:
        return self.method_editor.dirty or self.jig_editor.jig_touched or self._loads_touched

    def reload_project(self) -> None:
        """지그 폼·하중 편집은 먼저 저장(실패면 화면 값 유지) → 방법·조합·케이스를 다시 읽는다."""
        ok = self.flush("다시 읽기")
        self._read()
        self._show(form=ok)

    def packages_changed(self) -> None:
        self._read()
        self._show(form=False)

    def package_saved(self) -> tuple[str, ...]:
        """[PKG 저장] 뒤: 재확정 필요 조합(이 탭 모든 방법)."""
        self._read()
        self._show(form=False)
        return tuple(s.combo_id for s in self._statuses if s.state == "재확정 필요")

    # ================================================================ 저장
    def flush(self, why: str) -> bool:
        """저장 안 된 지그 폼·예전 시험 지그·하중 편집을 저장한다. 편집이 없거나 저장했으면 True, 값이 잘못돼 못 하면
        화면 값을 두고 경고한 뒤 False."""
        done: list[str] = []
        try:
            m = self.method()
            if m is not None and self.method_editor.dirty:
                saved = self.svc.method(m.method_id)
                new = self._merge_form(saved, self.method_editor.method())
                synced = self._app.recipe_links.save_method(self.link_kind, new)
                self.method_editor.mark_saved(new)
                done.append(f"시험 레시피 {m.method_id}" + (f"(케이스 {', '.join(synced)})" if synced else ""))
            if self.jig_editor.jig_touched:
                done += self.jig_editor.apply(self._app.project_service)
            if self._loads_touched:
                done += self.loads.apply(self._app.project_service)
                self._loads_touched = False
        except Exception as e:  # noqa: BLE001
            self.say(f"⚠ {why}: 편집을 저장하지 못해 화면 값을 그대로 둡니다 — {describe_error(e)}", "danger")
            return False
        if done:
            self.say(f"{why}: 저장 안 된 편집을 먼저 저장했습니다({' · '.join(done)}).", "warning")
        return True

    def _save_conditions(self, method: Any) -> tuple[str, ...]:
        """위치 조건 표 → 저장본에 조건만 바꿔 저장(지그 폼 미저장 편집은 그대로 둔다)."""
        saved = self.svc.method(method.method_id)
        return tuple(self._app.recipe_links.save_method(self.link_kind, replace(saved, conditions=method.conditions)))

    def _set_applies(self, packages: list[str]) -> Sequence[str]:
        if not self._method_id:
            raise MatfitError(ErrorCode.INVALID_INPUT, "시험 레시피를 먼저 만드세요")
        return self._app.recipe_links.set_applies_to(self.link_kind, self._method_id, packages)

    def save_loads(self) -> bool:
        """[하중 저장]: 바꾼 속도·질량·종료 시간·Time step만 케이스에 저장(시험 레시피와 무관, 재확정 불필요)."""
        svc = self._app.project_service
        try:
            done = self.loads.apply(svc)
        except Exception as e:  # noqa: BLE001
            say(self.load_message, describe_error(e), "danger")
            return False
        self.loads.load(svc.load().cases)
        self._loads_touched = False
        self.load_save_btn.setEnabled(False)
        say(self.load_message, "저장: " + " · ".join(done) if done else "바뀐 값이 없습니다.",
            "success" if done else "neutral")
        self.refresh_steps()
        return bool(done)

    # ================================================================ 편집 신호
    def _form_edited(self) -> None:
        self._fill_applies()            # 미리보기 '변경됨'
        self.refresh_steps()

    def _loads_edited(self) -> None:
        self._loads_touched = True
        self.load_save_btn.setEnabled(True)
        self.refresh_steps()

    def _conditions_saved(self) -> None:
        """위치 조건 저장 뒤: 행이 늘거나 줄었을 때만 표를 다시 그린다(칸 하나를 고친 것은 그 칸 그대로 — 초점 유지)."""
        self._read()
        m = self.method()
        t = self.conditions.table
        shown = [t.item(r, 0).data(Qt.UserRole) if t.item(r, 0) is not None else None for r in range(t.rowCount())]
        if m is None or shown != [c.key for c in m.conditions]:
            self.conditions.load(m, self._cases_by_key(self._method_id))
        else:
            self.conditions.method = m
        errs = [i.message for i in self._issues_by if i.severity == "error" and ".conditions." in str(i.path)]
        if errs:                     # 저장은 했지만 적용 PKG에 맞지 않는 조건(형상 오류): 바로 알린다
            more = f" 외 {len(errs) - 1}건" if len(errs) > 1 else ""
            say(self.conditions.message, f"{self.conditions.message.text()} ⚠ 이 조건으로는 모델을 만들 수 없습니다 — "
                                         f"{errs[0]}{more}", "danger")
        self._after_save()

    def _applies_saved(self) -> None:
        self._read()
        self._after_save()

    def _after_save(self) -> None:
        """바로 저장한 뒤(위치 조건·적용 PKG): 표·단계만 다시(지그 폼 미저장 편집은 그대로)."""
        self._fill_methods()
        self.loads.sync_cases(self._cases)
        self._fill_applies()
        self.matrix.load([p.package_id for p in self._packages], list(self._methods), self._statuses, self._unlinked)
        self.refresh_steps()

    def _cases_changed(self, added: bool) -> None:
        """하중 탭에서 케이스를 추가·삭제하거나 조건·PKG를 바꿈 → 조건 케이스 수·조합 상태를 다시."""
        self._read()
        self.conditions.load(self.method(), self._cases_by_key(self._method_id))
        self._fill_methods()
        self._fill_applies()
        self.matrix.load([p.package_id for p in self._packages], list(self._methods), self._statuses, self._unlinked)
        self.refresh_steps()
        if added:
            self.cases_changed.emit()

    # ================================================================ 방법 만들기·고르기·복사·삭제
    def select_method(self, method_id: str | None) -> bool:
        """방법 전환(지금 폼은 먼저 저장, 실패면 그대로 둔다)."""
        if not method_id or method_id == self._method_id:
            self._fill_methods()
            return False
        if not self.flush("시험 레시피 전환"):
            self._fill_methods()
            return False
        self._method_id = method_id
        self._read()
        self._show()
        return True

    def _new_id(self, base: str) -> str | None:
        """[새 ID] 칸(비우면 base_2 …). 형식·중복 오류면 메시지 후 None."""
        mid = self.new_id_edit.text().strip()
        taken = set(self._methods)
        if not mid:
            n = 2 if base in taken else 0
            mid = base if not n else f"{base}_{n}"
            while mid in taken:
                n += 1
                mid = f"{base}_{n}"
        try:
            check_method_id(mid)
        except MatfitError as e:
            self.say(describe_error(e), "danger")
            return None
        if mid in taken:
            self.say(f"이미 있는 시험 레시피 ID입니다: {mid}", "danger")
            return None
        return mid

    def _default_applies(self, method_id: str) -> tuple[str, ...]:
        out = []
        for p in self._packages:
            if not is_layered(p):
                continue
            try:
                combo_id(method_id, p.package_id)
            except MatfitError:
                continue
            out.append(p.package_id)
        return tuple(out)

    def new_method(self) -> str | None:
        """[새로 만들기]: 탭 첫 시험·기본 지그·기본 메쉬, 조건 front 하나, 적층 PKG 전부 적용."""
        if not self.tests or not self.flush("새 시험 레시피"):
            return None
        mid = self._new_id(f"{self.link_kind}_std")
        if mid is None:
            return None
        tid = self.tests[0]
        kind = TEST_KINDS.get(tid)
        m = BendMethod(method_id=mid, test_id=tid, jig_profile_id=kind.default_jig if kind is not None else "",
                       jig_overrides=(), mesh_id=cm.DEFAULT_MESH_ID,
                       conditions=(BendMethodCondition("front", "front"),), applies_to=self._default_applies(mid))
        return self._create(m, f"새 시험 레시피 {mid}")

    def copy_method(self) -> str | None:
        """[복사]: 지금 방법(폼 먼저 저장)을 새 ID로."""
        m = self.method()
        if m is None or not self.flush("복사"):
            return None
        mid = self._new_id(m.method_id)
        if mid is None:
            return None
        return self._create(replace(self.svc.method(m.method_id), method_id=mid), f"{m.method_id} 복사 → {mid}")

    def _create(self, method: Any, done: str) -> str | None:
        try:
            self._app.recipe_links.save_method(self.link_kind, method)
        except Exception as e:  # noqa: BLE001
            self.say(describe_error(e), "danger")
            return None
        self.new_id_edit.clear()
        self._method_id = method.method_id
        self._read()
        self._show()
        self.say(f"{done} — 대상 PKG {', '.join(method.applies_to) or '없음'}. [미리보기] 뒤 [시험 레시피 확정].",
                 "success")
        return method.method_id

    def delete_method(self) -> bool:
        """[삭제]: 확인창 → `delete_method`(쓰는 케이스가 있으면 거절, 사유 그대로)."""
        mid = self._method_id
        if not mid or not self.confirm_delete(f"시험 레시피 '{mid}'을(를) 삭제할까요?"):
            return False
        try:
            self.svc.delete_method(mid)
        except Exception as e:  # noqa: BLE001
            self.say(describe_error(e), "danger")
            return False
        self.method_editor.mark_saved(None)
        self._method_id = None
        self._read()
        self._show()
        self.say(f"삭제: 시험 레시피 {mid}", "success")
        return True

    # ================================================================ 단계 표시줄·배지·안내 띠
    def _pkg_dirty(self) -> bool:
        st = pkg_step_or_todo(self._ctx)
        return bool(st) and st[0] == REDO

    def refresh_steps(self) -> None:
        m = self.method()
        mine = self._mine()
        applies = tuple(m.applies_to) if m is not None else ()
        cur = self._current_method()
        keys = {}
        pkgs = {p.package_id: p for p in self._packages}
        if cur is not None:
            keys = {p: cm.change_key(cur, pkgs.get(p)) for p in applies}
        previews = {p: pv for (mid, p), pv in self._previews.items() if mid == self._method_id}
        dirty = self.unsaved
        loose = {p: v for p, v in self.pending_links(mine).items() if p in applies}
        steps = cm.combo_steps(method_id=self._method_id, dirty=dirty, issues=self._issues_by,
                               pkg_dirty=self._pkg_dirty(), applies=applies, previews=previews, keys=keys,
                               statuses=mine, unlinked=loose)
        for i, s in enumerate(steps):
            self.steps.set(i, s.state, s.text, s.detail)
        badge, detail = cm.combo_badge(method_id=self._method_id, dirty=dirty, applies=applies, statuses=mine)
        self.state_badge.show_state(badge, detail)
        self.show_notice([cm.redo_notice([mine[p] for p in applies if p in mine]),
                          cm.unlinked_notice({mine[p].combo_id: v for p, v in loose.items()})])
        todo = [p for p in applies if getattr(mine.get(p), "state", "") != "확정"]
        busy = self.task_busy()
        self.generate_btn.setEnabled(m is not None and bool(applies) and not busy)
        self.confirm_btn.setEnabled(m is not None and bool(todo or loose) and not busy)
        self.confirm_btn.setToolTip(CONFIRM_TIP + (f" {cm.relink_hint(sum(map(len, loose.values())))}합니다."
                                                   if loose and not todo else ""))
        self.sync_primary()
        self.sync_library_bar()

    def library_dirty(self) -> bool:
        return self.method_editor.dirty                 # 하중·예전 시험 지그 편집은 시험 레시피 값이 아니다

    def task_finished(self) -> None:
        """배경 작업이 켜 둔 버튼을 지금 상태로 다시 맞춘다(확정할 것이 없으면 끔)."""
        on = self.method() is not None
        for w in (self.copy_btn, self.delete_btn):
            w.setEnabled(on)
        self.matrix.sync_buttons()
        self.refresh_steps()

    def _step_clicked(self, step: int) -> None:
        if step == 0:
            self.show_tab("conditions")
        elif step == 1:
            if self._pkg_dirty():
                self.pkg_tab_requested.emit()
            else:
                self.show_tab("applies")
        else:
            self.show_tab("matrix")

    # ================================================================ 미리보기
    def _prepare(self, what: str) -> bool:
        """[미리보기]·[시험 레시피 확정] 전: PKG 탭 저장 → 폼·하중 저장 → 다시 읽기."""
        try:
            self._ctx.apply_package()
        except Exception as e:  # noqa: BLE001
            self.say(f"{what}: PKG를 저장하지 못했습니다 — {describe_error(e)}", "danger")
            return False
        if not self.flush(what):
            return False
        if self._ctx.reload_project is not None:
            self._ctx.reload_project()
        else:
            self.reload_project()
        return self.method() is not None

    def apply_and_generate(self) -> bool:
        """[미리보기]: 적용 PKG × 조건마다 `preview_combo(m, p, keys=[k])`(배경 작업). 결과는 적용 PKG 표·오른쪽."""
        if self.task_busy() or not self._prepare("미리보기"):
            return False
        m = self.method()
        if not m.applies_to:
            self.say("대상 PKG가 없습니다 — 대상 PKG 탭에서 켜세요.", "danger")
            return False
        svc = self.svc
        mid = m.method_id
        keys = [c.key for c in m.conditions]
        pkgs = {p.package_id: p for p in self._packages}
        targets = [p for p in m.applies_to if p in pkgs]
        ckeys = {p: cm.change_key(m, pkgs[p]) for p in targets}
        try:
            mesh = self._app.profile_catalog.mesh(m.mesh_id)
        except Exception:  # noqa: BLE001 - 단면 격자선 표시용
            mesh = None

        def work() -> list[tuple[cm.PackagePreview, list[ModelEntry]]]:
            out = []
            for p in targets:
                conds: list[cm.ConditionPreview] = []
                entries: list[ModelEntry] = []
                for k in keys:
                    try:
                        built = svc.preview_combo(mid, p, keys=[k])[0]
                    except MatfitError as e:
                        mesh_bad = e.code == ErrorCode.MESH_INVALID
                        lines = cm.error_lines(e.issues) if mesh_bad else ()
                        why = e.message if mesh_bad or not e.issues else e.issues[0].message   # 형상 오류는 첫 사유
                        res = cm.ConditionPreview(k, lines, why)
                        conds.append(res)
                        entries.append(ModelEntry(p, k, res))
                        continue
                    res = cm.ConditionPreview(k, cm.check_lines(built), "", built.model_id)
                    conds.append(res)
                    entries.append(ModelEntry(p, k, res, cm.built_summary(built, pkgs[p], mesh),
                                              cm.preview_arrays(built)))
                out.append((cm.PackagePreview(p, tuple(conds), ckeys[p]), entries))
            return out

        def done(out: list[tuple[cm.PackagePreview, list[ModelEntry]]]) -> None:
            for pv, entries in out:
                self._previews[(mid, pv.package_id)] = pv
                self._models[(mid, pv.package_id)] = entries
            ok = sum(1 for pv, _e in out if pv.passed)
            bad = [pv for pv, _e in out if not pv.passed]
            if bad:
                self.say(f"미리보기 완료 · 통과 {ok}/{len(out)} · 실패 "
                         + "; ".join(f"{pv.package_id} {pv.first_fail()}" for pv in bad), "danger")
            else:
                self.say(f"미리보기 완료 · 통과 {ok}/{len(out)} — [시험 레시피 확정] 가능", "success")
            self._fill_applies()
            first = bad[0].package_id if bad else (self._shown_pkg if self._shown_pkg in targets else targets[0])
            self.applies.select_package(first)
            self.show_package(first)
            self.refresh_steps()

        return self.run_task("미리보기", work, done, buttons=(self.new_btn, self.copy_btn, self.delete_btn))

    # ---- 오른쪽: 고른 조합의 모델
    def show_package(self, package_id: str | None) -> None:
        """오른쪽 3D·단면·검사·모델 콤보를 (지금 방법, PKG) 조합으로."""
        self._shown_pkg = package_id
        entries = list(self._models.get((self._method_id or "", package_id or ""), ())) if package_id else []
        self._shown = entries
        self.model_combo.clear()
        issues: list[tuple[int, str]] = []
        for i, e in enumerate(entries):
            failed = [c.name for c in e.result.checks if not c.passed]
            if e.result.error and not failed:
                failed = ["__error__"]
            issues += [(i, n) for n in failed]
            self.model_combo.addItem(f"{'✓' if e.result.passed else '✕'} {e.key}")
        self._set_issues(issues)
        self.show_warnings(self._combo_warnings(package_id) if package_id else [])
        if entries:
            self.show_model(0)
            return
        draw_section(self.section_fig, None)
        self.section_canvas.draw_idle()
        self.show_checks(None, ())
        self.viewer.canvas.clear()
        rid = f"{self._method_id}--{package_id}" if self._method_id and package_id else ""
        self.view_title.setText(f"{rid} · 미리보기 없음" if rid else "")

    def _combo_warnings(self, package_id: str) -> list[str]:
        """검사 실패가 아닌 형상 경고: 방법 검사의 그 PKG 경고(가압선이 블록 모서리에 걸림 등) + 블록 PKG 보 이론 근사."""
        out = [i.message for i in self._issues_by
               if i.severity == "warning" and str(i.path).startswith(f"applies_to.{package_id}.")]
        pkg = next((p for p in self._packages if p.package_id == package_id), None)
        if pkg is not None and len(getattr(pkg, "blocks", ()) or ()) >= 2:
            out.append(BLOCK_BEND_WARNING)
        return out

    def show_model(self, idx: int) -> None:
        if not (0 <= idx < len(self._shown)):
            return
        e = self._shown[idx]
        if self.model_combo.currentIndex() != idx:
            self.model_combo.setCurrentIndex(idx)
        rid = f"{self._method_id}--{e.package_id}"
        self.view_title.setText(f"{rid} · {e.key}")
        rows = [CheckRow(c.name, CHECK_LABELS.get(c.name, c.name), c.passed, fmt_value(c.value), c.limit, c.detail)
                for c in e.result.checks]
        if e.summary is None:
            if not rows:
                rows = [CheckRow("__error__", "입력 검사", False, "-", "", e.result.error)]
            self.show_checks("모델을 만들지 못했습니다(3D 없음)", rows)
            draw_section(self.section_fig, None)
            self.section_canvas.draw_idle()
            self.viewer.canvas.clear()
            self.viewer.info.setText(e.result.error)
            return
        q = e.summary.get("quality", {})
        self.show_checks(quality_text(q.get("n_nodes"), q.get("n_elements"), q.get("min_scaled_jacobian"),
                                      q.get("max_aspect_ratio")), rows)
        draw_section(self.section_fig, e.summary)
        self.section_canvas.draw_idle()
        try:
            self.viewer.set_preview(e.arrays)
        except Exception as ex:  # noqa: BLE001 - 3D 보기는 보조 표시
            self.viewer.canvas.clear()
            self.viewer.info.setText(describe_error(ex))

    # ---- 검사 실패 위치·고칠 칸
    def _set_issues(self, issues: list[tuple[int, str]]) -> None:
        self._issues = list(issues)
        self.issue_list.blockSignals(True)
        self.issue_list.clear()
        for i, name in self._issues:
            e = self._shown[i]
            label = "입력 검사" if name == "__error__" else CHECK_LABELS.get(name, name)
            it = QListWidgetItem(f"✕ {label} · {e.package_id} · {e.key}")
            it.setToolTip(FIXES.get(name, (None, None, e.result.error))[2])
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
        where, _key, guide = FIXES.get(name, (None, None, self._shown[i].result.error or "입력 값을 확인하세요."))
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
        if where == "pkg":
            self.pkg_tab_requested.emit()
            return True
        if where == "conditions":
            self.show_tab("conditions")
            r = self.conditions.row_of(self._shown[i].key)
            if r >= 0:
                self.conditions.table.selectRow(r)
                w = self.conditions.table.cellWidget(r, 3)
                if w is not None:
                    w.setFocus(Qt.OtherFocusReason)
            return True
        if where == "jig":
            self.show_tab("jig")
            group = self.method_editor.spins.get(self.method_editor.current_test(), {})
            sp = group.get(key or "") or next(iter(group.values()), None)
            if sp is not None:
                sp.setFocus(Qt.OtherFocusReason)
                sp.selectAll()
            return True
        return False

    # ================================================================ 확정
    def confirm(self) -> bool:
        """[시험 레시피 확정]: 이 방법 적용 PKG 중 확정이 아닌 조합에 `confirm_combos`."""
        if self.task_busy() or not self._prepare("확정"):
            return False
        m = self.method()
        mine = self._mine()
        loose = self.pending_links(mine)
        todo = [p for p in m.applies_to if getattr(mine.get(p), "state", "") != "확정" or p in loose]
        if not todo:
            self.say("이 시험 레시피의 대상 PKG는 모두 확정됐습니다.", "success")
            return False
        return self.confirm_cells([(m.method_id, p) for p in todo], prepared=True)

    def confirm_cells(self, cells: Sequence[tuple[str, str]], prepared: bool = False) -> bool:
        """조합 현황 [선택 조합 확정]·[모두 확정]: 방법별로 `confirm_combos`(배경 작업). 이미 확정인 칸(연결 안 된 케이스가
        남음)은 스냅샷 없이 연결만(`relink_combos`, UI 스레드)."""
        if self.task_busy() or not cells:
            return False
        if not prepared and not self._prepare("확정"):
            return False
        cells, relink = cm.split_confirm(cells, self._statuses)
        groups: dict[str, list[str]] = {}
        for mid, p in cells:
            groups.setdefault(mid, []).append(p)
        links = self._app.recipe_links
        kind = self.link_kind

        def work() -> list[Any]:            # 배경: 스냅샷만(project.json은 쓰지 않는다)
            return [r for mid, ps in groups.items() for r in links.confirm_snapshots(kind, mid, ps)]

        def done(results: list[Any]) -> None:
            # UI 스레드: 케이스 조건 사본·자동 연결(project.json) + 이미 확정인 칸의 연결
            results = [*links.link_combos(kind, results), *(links.relink_combos(kind, relink) if relink else ())]
            self.linked_pass(results)
            lines, ok = cm.confirm_lines(results, relinked=relink)
            for r in results:
                if r.error is None:
                    self.recipe_confirmed.emit(r.combo_id, getattr(r.snapshot, "recipe_hash", ""))
            self._read()
            self._show(form=False)
            self.say("\n".join(lines), "success" if ok == len(results) else ("warning" if ok else "danger"))

        if not groups:                      # 연결만: 스냅샷을 쓰지 않아 배경 작업 없이
            done([])
            return True
        return self.run_task("확정", work, done, buttons=(self.new_btn, self.copy_btn, self.delete_btn,
                                                         self.matrix.confirm_sel_btn, self.matrix.confirm_all_btn))

    def open_cell(self, method_id: str, package_id: str) -> None:
        """조합 현황 Enter·더블클릭: 그 방법을 고르고 적용 PKG 탭의 그 행으로."""
        if method_id != self._method_id:
            self.select_method(method_id)
        if method_id != self._method_id:
            return
        self.show_tab("applies")
        self.applies.select_package(package_id)
        self.show_package(package_id)
        self.applies.table.setFocus(Qt.OtherFocusReason)

    # ================================================================ 변수 도식
    def diagram_key(self, widget: QWidget) -> str | None:
        for tid, group in self.method_editor.spins.items():
            for key, sp in group.items():
                if widget is sp:
                    self._diagram_test = tid
                    self._refresh_diagram()
                    return key
        r, c = self.conditions.cell_of(widget)
        if r >= 0:
            self._diagram_at_row(r)
            return CELL_KEYS[c]
        return None

    def _diagram_at_row(self, row: int) -> None:
        if row >= 0:
            self._diagram_row = row
            self._refresh_diagram()

    def _refresh_diagram(self) -> None:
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


__all__ = ["DESCRIPTION", "MethodTestPanel", "ModelEntry", "combo_capable", "jig_test_panel"]
