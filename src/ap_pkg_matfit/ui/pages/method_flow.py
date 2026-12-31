"""시험 레시피(방법) × 대상 화면에서 시험 종류와 무관한 흐름(`MethodFlow`, 단계 27 T2-2): 방법 고르기·새로 만들기·복사·삭제·
저장, [미리보기], [시험 레시피 확정], 단계·배지, 케이스별 하중·대상·확정 현황 탭. 3점굽힘(`MethodTestPanel`)과 테이프 정적이 함께
쓴다. 소형충격은 시험기 흐름이 달라 쓰지 않는다. 계약: docs/contracts/stage18e-recipe-split-ui.md §2, stage27c-tape-tab.md §7.

패널은 `class 패널(RecipeLibraryActions, ComboLinkState, MethodFlow, TestPanelFrame)`로 물려받고 `__init__`에서 이 순서로 부른다.

1. `init_flow(ctx)` — 서비스·상태, 시험 레시피 줄.
2. 자기 하위 탭을 `add_tab`으로 채우고 지그 폼을 `self.method_editor`에 둔다. 폼은 `load(방법 | None)`, `method()`(화면 값을 쓴
   방법), `dirty`, `mark_saved(방법 | None)`, 신호 `edited`를 가진다(예: `model_editors.BendMethodEditor`).
3. `add_flow_tabs()` — 케이스별 하중 → 대상 → 확정 현황 탭.
4. 옆 그림(`set_side_view`)·변수 도식(`set_diagram`)·툴팁.
5. `start_flow()` — 신호를 잇고 프로젝트를 처음 읽는다.

시험 종류마다 채우는 것
  꼭: `form_fields`, `takes`(이 화면이 다루는 대상), `default_method`([새로 만들기]의 값), `preview_builder`(모델 만들기),
      `library_dirty`(= 지그 폼 `dirty`. 하중 편집은 시험 레시피 값이 아니다. `RecipeLibraryActions`가 앞이라 여기 둘 수 없다)
  필요하면: `noun`·`applies_empty`(글), `check_labels`·`fixes`(메쉬 검사 이름·고칠 곳), `draw_side`(옆 그림), `focus_field`,
  `condition_ids`·`show_conditions`(위치 조건이 있는 시험), `show_form`·`flush_extra`·`unsaved`(폼이 더 있는 시험),
  `package_warnings`, `refresh_diagram`, `diagram_key`, `after_read`(다시 읽은 뒤 더 할 것), `pick_fixes`(값에 따라 다른 고칠 곳),
  `needs_design`(② 단계가 시편 설계 탭으로 보내는 때)

저장: 방법 저장은 모두 `RecipeLinkService.save_method`(방법 + 적용 대상 케이스의 조건 사본). 폼은 [미리보기]·[시험 레시피 확정]·방법
전환·다시 읽기 때(`flush`), 대상 체크는 바꾸면 바로 저장한다. 어느 쪽이든 사람이 고친 칸만 지금 파일의 값에 얹는다
(`method_fields.merge_edits`, 기준 = 폼을 채운 값 `_form_base`): 도구나 다른 창이 그사이 바꾼 칸은 지킨다. 같은 칸을 양쪽에서
바꿨으면 화면 값을 쓰고 상태 줄에 알린다(`say_done`). 폼에 고친 칸이 없으면 다시 읽을 때 폼을 지금 파일 값으로 맞춘다.
[미리보기] = 시편 설계 탭 저장 → 폼 저장 → 대상 × 조건마다 모델 하나(배경 작업, 덱 없음). 결과는 이번 세션 동안 (방법, 대상)별로
두고, 대상 표의 행을 고르면 오른쪽 3D·옆 그림·메쉬 검사가 그 조합을 보인다.
[시험 레시피 확정] = 확정 아닌 대상에 `confirm_combos`(미리보기 없이 눌러도 된다: 서비스가 검사). 배경 작업은 스냅샷
(`confirm_snapshots`)만, 케이스 조건 사본·자동 연결(`link_combos`, project.json)은 끝난 뒤 UI 스레드에서 한다.

코드의 이름(`package_id`·`_packages`)은 테이프 시편이어도 같다. 화면 글만 `noun`을 쓴다.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QListWidgetItem

from ap_pkg_matfit.application.method_fields import clash_note, merge_edits
from ap_pkg_matfit.application.recipe_combos import check_method_id, condition_key, condition_method
from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.overmold import CLOSE_EDGES
from ap_pkg_matfit.ui import combo_model as cm
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.pages.case_loads import CaseLoadTable, condition_text
from ap_pkg_matfit.ui.pages.combo_tabs import AppliesTable, ComboMatrix
from ap_pkg_matfit.ui.pages.recipe_steps import REDO
from ap_pkg_matfit.ui.pages.test_panel import (CheckRow, PanelContext, ask, fmt_value, load_tab_widgets,
                                               pkg_step_or_todo, say)
from ap_pkg_matfit.ui.view_models import describe_error, quality_text

ID_TIP = "영문 소문자·숫자·_·-, 40자 이내, '--'·앞뒤 '-' 금지(비우면 자동)"


@dataclass(frozen=True)
class ModelEntry:
    """미리보기 모델 하나(조합의 조건 하나): 요약(옆 그림·검사), 3D 배열. 실패면 summary·arrays 없음."""
    package_id: str
    key: str
    result: cm.ConditionPreview
    summary: dict[str, Any] | None = None
    arrays: Any = None


class MethodFlow:
    """`ComboLinkState`·`TestPanelFrame`과 함께 물려받는 믹스인. 쓰는 법과 채울 것은 모듈 설명."""
    form_fields: tuple[str, ...] = ()                    # 지그 폼이 고치는 방법 칸(나머지는 바로 저장되는 칸)
    applies_empty = ""                                   # 대상이 하나도 없을 때 대상 표의 글(비우면 기본 글)
    check_labels: Mapping[str, str] = {}                 # 메쉬 검사 키 → 이름
    # 메쉬 검사 키 → (고칠 곳: 하위 탭 키 | "pkg" = 시편 설계 탭 | None, 칸 키, 안내)
    fixes: Mapping[str, tuple[str | None, str | None, str]] = {}

    # ================================================================ 시험 종류마다 채우는 것
    def takes(self, package: Any) -> bool:
        """이 화면이 다루는 대상인가(PKG와 테이프 시편은 같은 목록에 있다)."""
        raise NotImplementedError

    def default_method(self, method_id: str) -> Any:
        """[새로 만들기]가 저장할 방법(적용 대상은 `valid_targets`로 고른다)."""
        raise NotImplementedError

    def preview_builder(self, method: Any) -> Callable[[Any, str], tuple[Any, dict[str, Any]]]:
        """(대상, 조건 키) → (`BuiltModel`, `draw_side`가 그릴 요약)인 함수를 준다. 요약의 "quality"는 검사 요약 줄에 쓴다.
        이 메서드는 UI 스레드에서, 돌려준 함수는 배경 스레드에서 불린다. 만들 수 없으면 MatfitError."""
        raise NotImplementedError

    def draw_side(self, summary: dict[str, Any] | None) -> None:
        """3D 옆 그림(None = 보일 모델이 없음)."""

    def focus_field(self, tab: str, key: str | None, entry: ModelEntry) -> None:
        """[고칠 칸으로]: 하위 탭 `tab`을 연 뒤 `fixes`의 칸 키에 초점을 준다."""

    def condition_ids(self, method: Any) -> list[str]:
        """방법의 조건 ID(케이스의 `condition_id`). 위치 조건이 없는 시험은 방법 하나가 조건 하나다."""
        return [method.method_id]

    def show_conditions(self) -> None:
        """위치 조건 칸을 저장본과 케이스 수로 다시 채운다(위치 조건이 있는 시험만)."""

    def targets_shown(self) -> None:
        """대상 표를 다시 채운 바로 뒤(대상 PKG·화면 값이 바뀔 때마다). 대상에 따라 달라지는 안내가 있는 시험만."""

    def show_form(self, method: Any, form: bool) -> None:
        """폼을 저장본으로 채운다. form=False면 고치던 화면 값을 그대로 둔다."""
        if form:
            self.fill_form(method)

    def fill_form(self, method: Any) -> None:
        """지그 폼 칸을 방법 값으로 채운다(None = 방법 없음). 폼 말고 더 있는 것은 건드리지 않는다."""
        self.method_editor.load(method)

    def flush_extra(self) -> list[str]:
        """지그 폼·하중 말고 더 저장할 것(저장했으면 한 일의 글)."""
        return []

    def package_warnings(self, package_id: str) -> list[str]:
        """메쉬 검사 카드의 경고 줄(검사 실패는 아님): 방법 검사(`method_issues`)의 그 대상 경고."""
        return [i.message for i in self._issues_by
                if i.severity == "warning" and str(i.path).startswith(f"applies_to.{package_id}.")]

    def refresh_diagram(self) -> None:
        """변수 도식을 화면 값으로 다시 그린다(도식이 있는 시험만)."""

    def after_read(self) -> None:
        """방법·케이스·대상을 디스크에서 다시 읽은 바로 뒤(화면을 채우기 전). 그때마다 새로 구할 글이 있는 시험만."""

    def pick_fixes(self) -> None:
        """오른쪽에 보일 대상의 실패 목록을 채우기 바로 전. 대상에 따라 고칠 곳이 다른 시험은 여기서 `fixes`를 바꾼다."""

    def save_blocked(self, error: MatfitError) -> None:
        """[미리보기]·[시험 레시피 확정]에 앞선 저장이 값 오류로 막혔다(글은 상태 줄에 이미 있다). 고칠 칸을 알려 줄 수 있는 시험만."""

    def usable_packages(self) -> Sequence[Any]:
        """대상으로 켤 수 있는 것. 비면 단계 ②가 시편 설계 탭으로 보낸다. 대상 표에 보이는 것보다 좁은 시험만 바꾼다."""
        return self._packages

    def needs_design(self) -> bool:
        """단계 ②를 누르면 대상 탭 대신 시편 설계 탭으로 보낼 것인가: 쓸 대상이 하나도 없거나 저장 안 한 편집이 있다."""
        return not self.usable_packages() or self._pkg_dirty()

    # ================================================================ 화면 만들기
    def init_flow(self, ctx: PanelContext) -> None:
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
        self._form_base: Any = None                    # 지그 폼을 채운 방법(사람이 고친 칸을 가리는 기준)
        self._statuses: tuple[Any, ...] = ()           # 이 연결 종류의 조합 표(combo_table)
        self._issues_by: tuple[Any, ...] = ()          # 지금 방법 method_issues
        self._cases: tuple[Any, ...] = ()
        self._save_error: MatfitError | None = None    # 마지막 `flush`를 막은 값 오류
        self._flushed = ""                   # 마지막 `flush`가 먼저 저장한 편집([복사]·[새로 만들기]의 끝 글에 붙인다)
        self._packages: tuple[Any, ...] = ()
        self._previews: dict[tuple[str, str], cm.PackagePreview] = {}
        self._models: dict[tuple[str, str], list[ModelEntry]] = {}
        self._shown: list[ModelEntry] = []             # 지금 모델 콤보(고른 조합의 조건들)
        self._shown_pkg: str | None = None
        self._issues: list[tuple[int, str]] = []       # (모델 콤보 번호, 실패 검사 키)
        self._loads_touched = False                    # 하중 표를 고침(아직 [하중 저장] 안 함)
        self.init_link_state()                         # 확정인데 연결 안 된 케이스(`ComboLinkState`)
        self.confirm_delete = lambda text: ask(self, "시험 레시피 삭제", text)

        self.show_method_buttons()
        self.library_subject = self.noun               # 저장소 창의 적용 대상 이름(`RecipeLibraryActions`)
        self.init_library(self.link_kind, getattr(app, "recipe_library", None))
        self.new_id_edit.setToolTip(ID_TIP)
        self.copy_btn.setToolTip("지금 시험 레시피를 새 ID로 복사합니다(비우면 <ID>_2 …).")
        self.delete_btn.setToolTip("지금 시험 레시피를 지웁니다(쓰는 케이스가 있으면 거절).")
        self.recipe_combo.setToolTip(f"시험 레시피(시험 방법) · 대상 {self.noun} 중 확정한 {self.noun} 수")
        self.confirm_btn.setToolTip(self._confirm_tip())
        self.model_combo.setVisible(True)
        self.model_combo.setToolTip(f"고른 {self.noun}의 조건(모델)을 고릅니다.")
        self.deck_btn.setVisible(False)                 # 미리보기는 해석 덱을 만들지 않는다(덱은 실행 때)
        self.issue_clear_btn.setVisible(False)

    def add_flow_tabs(self) -> None:
        """케이스별 하중(조건·대상 칸) → 대상 → 확정 현황 탭."""
        n = self.noun
        link = RECIPE_LINKS.get(self.link_kind)          # 케이스마다 방식을 고르는 연결(압축)이면 방식 칸
        self.loads = CaseLoadTable(lambda c: self._owns(c.test_id), combo=True, noun=n,
                                   modes=bool(link is not None and link.per_case_test))
        self.loads.attach(self._app, self.tests)
        self.loads.attach_combo(self.link_kind, self._condition_items, self._condition_packages,
                                self._default_condition)
        load_tab, self.load_save_btn, self.load_message = load_tab_widgets(self.loads)
        self.example_btn = self.loads.example_btn        # 저장 줄에 있어 도움말이 이 이름으로 찾는다
        self.add_tab("loads", load_tab)
        self.applies = AppliesTable(noun=n, empty=self.applies_empty)
        self.applies.set_applies = self._set_applies
        self.add_tab("applies", self.applies, f"대상 {n}")
        self.matrix = ComboMatrix(noun=n)
        self.add_tab("matrix", self.matrix, f"{n}별 확정 현황")

    def start_flow(self) -> None:
        """신호를 잇고 처음 읽는다."""
        self.recipe_combo.activated.connect(lambda _i: self.select_method(self.recipe_combo.currentData()))
        self.new_btn.clicked.connect(lambda: self.new_method())
        self.copy_btn.clicked.connect(lambda: self.copy_method())
        self.delete_btn.clicked.connect(lambda: self.delete_method())
        self.method_editor.edited.connect(self._form_edited)
        self.loads.edited.connect(self._loads_edited)
        self.loads.cases_changed.connect(lambda _cid="": self._cases_changed(True))
        self.loads.assigned.connect(lambda _cid: self._cases_changed(False))
        self.loads.case_renamed.connect(self.case_renamed)
        if self._ctx.reload_project is not None:
            self.loads.materials_filled.connect(self._ctx.reload_project)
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

    def _confirm_tip(self) -> str:
        return (f"이 시험 레시피의 대상 {self.noun} 중 확정 안 된 {self.noun}별 시험 모델을 확정합니다(검사는 확정 때도 합니다). "
                "확정했는데 확정 모델이 반영 안 된 케이스가 있으면 반영합니다.")

    # ================================================================ 읽기(디스크 → 캐시)
    @property
    def method_id(self) -> str | None:
        return self._method_id

    def method(self) -> Any:
        """지금 방법(저장본). 없으면 None."""
        return self._methods.get(self._method_id or "")

    def _read(self) -> None:
        """방법·조합 표·케이스·대상을 다시 읽는다(화면은 `_show`). 처음 읽을 때 한 번 확정 조합의 연결 안 된 케이스를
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
            self._packages = tuple(p for p in m.packages if self.takes(p))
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
        self.after_read()

    def _mine(self) -> dict[str, Any]:
        """지금 방법의 조합 상태(PKG → ComboStatus)."""
        return {s.package_id: s for s in self._statuses if s.method_id == self._method_id and s.package_id}

    # ---- 하중 표 조건·대상 칸
    def _condition_items(self) -> list[tuple[str, str]]:
        """(조건 ID, 글 — `condition_text`)."""
        return [(cid, condition_text(cid)) for m in self._methods.values() for cid in self.condition_ids(m)]

    def _condition_packages(self, condition_id: str | None) -> tuple[str, ...]:
        m = self._methods.get(condition_method(condition_id)) if condition_id else None
        return tuple(m.applies_to) if m is not None else ()

    def _default_condition(self) -> str | None:
        m = self.method()
        return next(iter(self.condition_ids(m)), None) if m is not None else None

    # ================================================================ 화면 채우기
    def _show(self, form: bool = True) -> None:
        """캐시로 위 줄·탭·표·단계를 다시 채운다. form = 지그 폼도 저장본으로(저장 실패면 False로 화면 값 유지)."""
        self._fill_methods()
        m = self.method()
        on = m is not None
        self.show_form(m, form)
        if form:
            self._form_base = m
        else:
            self._sync_form()
        self._fill_loads()
        self._fill_applies()
        self._fill_matrix()
        for w in (self.copy_btn, self.delete_btn):
            w.setEnabled(on and not self.task_busy())      # 작업 중에는 끈 채로(끝나면 `task_finished`가 켠다)
        self.show_package(self._shown_pkg if self._shown_pkg in (m.applies_to if on else ()) else
                          (m.applies_to[0] if on and m.applies_to else None))
        self.refresh_steps()
        self.refresh_diagram()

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
        self.targets_shown()

    def _fill_matrix(self) -> None:
        self.matrix.load([p.package_id for p in self._packages], list(self._methods), self._statuses, self._unlinked)

    def _current_method(self) -> Any:
        """화면 값을 쓴 방법(지그 폼 미저장 편집 포함). 없으면 None."""
        m = self.method()
        if m is None:
            return None
        return self._merge_edits(m)[0] if self.method_editor.dirty else m

    def _merge_form(self, saved: Any, form: Any) -> Any:
        """저장본에 지그 폼 칸(`form_fields`)만 쓴다(위치 조건·적용 대상은 저장본 그대로: 바로 저장되는 칸)."""
        return replace(saved, **{f: getattr(form, f) for f in self.form_fields})

    def _merge_edits(self, now: Any) -> tuple[Any, tuple[str, ...]]:
        """`now`(저장된 방법)에 지그 폼에서 사람이 고친 칸만 얹는다. (방법, 양쪽에서 바꾼 칸)."""
        form, base = self.method_editor.method(), self._form_base
        if form is None or base is None:
            return now, ()
        return merge_edits(base, self._merge_form(base, form), now)

    def _same_form(self, a: Any, b: Any) -> bool:
        return all(getattr(a, f) == getattr(b, f) for f in self.form_fields)

    def _sync_form(self) -> None:
        """지금 방법이 폼을 채운 값과 다르면(도구나 다른 창이 바꿈) 폼을 지금 값으로 맞춘다. 고치던 칸이 있으면 그대로 둔다
        (저장할 때 고친 칸만 얹는다). 폼의 방법이 지워졌으면 지금 방법으로 채운다."""
        m, base = self.method(), self._form_base
        if m is base:
            return
        if m is None or base is None or m.method_id != base.method_id or (
                not self.method_editor.dirty and not self._same_form(m, base)):
            self.fill_form(m)
            self._form_base = m

    # ================================================================ 2. 모델 페이지와 주고받기
    def run_panels(self) -> list[Any]:
        return []

    @property
    def unsaved(self) -> bool:
        """저장 안 한 편집이 있는가(시험 레시피 폼·하중 모두 — 창 닫기·탭 옮기기 전 저장이 본다)."""
        return self.recipe_unsaved or self._loads_touched

    @property
    def recipe_unsaved(self) -> bool:
        """① 시험 조건 단계·상태 배지가 보는 미저장: 시험 레시피(지그 폼) 편집만. 하중 편집은 시험 레시피와 무관해 하중 탭의
        [하중 저장](켜지면 강조색)으로만 알린다."""
        return self.method_editor.dirty

    def reload_project(self) -> None:
        """지그 폼·하중 편집은 먼저 저장(실패면 화면 값 유지) → 방법·조합·케이스를 다시 읽는다."""
        ok = self.flush("다시 읽기")
        self._read()
        self._show(form=ok)

    def packages_changed(self) -> None:
        self._read()
        self._show(form=False)

    def _fill_loads(self) -> None:
        self.loads.sync_cases(self._cases)
        self._loads_touched = self._loads_touched and bool(self.loads.changed_cases())
        self.load_save_btn.setEnabled(self._loads_touched)

    def sync_loads(self) -> None:
        """다른 탭이 케이스 하중을 다시 계산해 저장했다: 하중 표만 다시 읽는다(고치고 있는 칸의 글은 그대로 둔다)."""
        self._cases = tuple(self._app.project_service.load().cases)
        self._fill_loads()

    def package_saved(self) -> tuple[str, ...]:
        """[PKG 저장]·[시편 저장] 뒤: 재확정 필요 조합(이 탭 모든 방법)."""
        self._read()
        self._show(form=False)
        return tuple(s.combo_id for s in self._statuses if s.state == "재확정 필요")

    # ================================================================ 저장
    def flush(self, why: str) -> bool:
        """저장 안 된 지그 폼·그 밖의 폼(`flush_extra`)·하중 편집을 저장한다. 편집이 없거나 저장했으면 True, 값이 잘못돼 못 하면
        화면 값을 두고 경고한 뒤 False."""
        done: list[str] = []
        self.clash_text = self._flushed = ""
        self._save_error = None
        try:
            m = self.method()
            if m is not None and self.method_editor.dirty:
                if m.method_id not in self.svc.methods():
                    self.say(f"⚠ {why}: {cm.gone_text(m.method_id)}", "danger")
                    return False
                synced = self._save_form(m.method_id)
                done.append(f"시험 레시피 {m.method_id}" + (f"(케이스 {', '.join(synced)})" if synced else ""))
            done += self.flush_extra()
            if self._loads_touched:
                done += self.loads.apply(self._app.project_service)
                self._loads_touched = False
        except Exception as e:  # noqa: BLE001
            self._save_error = e if isinstance(e, MatfitError) else None
            self.say(f"⚠ {why}: 편집을 저장하지 못해 화면 값을 그대로 둡니다 — {describe_error(e)}", "danger")
            return False
        if done:
            note, self._flushed = self.clash_text, " · ".join(done)
            self.say_done(f"{why}: 저장 안 된 편집을 먼저 저장했습니다({' · '.join(done)}).", "warning")
            self.clash_text = note                  # 이어지는 작업의 끝 글에도 붙인다(이 글은 곧 덮인다)
        return True

    def _save_form(self, method_id: str) -> Sequence[str]:
        """지그 폼에서 고친 칸만 지금 파일의 방법에 얹어 저장한다. 다른 곳에서 바꾼 칸이 있으면 폼도 새 값으로 다시 채운다.
        반환 = 조건 사본을 쓴 케이스."""
        with self._app.project_service.hold_lock():
            new, clashes = self._merge_edits(self.svc.method(method_id))
            shown = self._merge_form(new, self.method_editor.method())
            synced = self._app.recipe_links.save_method(self.link_kind, new)
            saved = self.svc.method(method_id)
        self.clash_text = clash_note(self.link_kind, clashes)
        self._methods[method_id] = self._form_base = saved
        if self._same_form(shown, new):
            self.method_editor.mark_saved(saved)
        else:
            self.fill_form(saved)
            self.refresh_diagram()
        return synced

    def _set_applies(self, packages: list[str]) -> Sequence[str]:
        if not self._method_id:
            raise MatfitError(ErrorCode.INVALID_INPUT, "시험 레시피를 먼저 만드세요")
        return self.save_applies(self._app.recipe_links, self.link_kind, self._method_id, packages)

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

    def _applies_saved(self) -> None:
        self._read()
        self._after_save()

    def _after_save(self) -> None:
        """바로 저장한 뒤(위치 조건·적용 대상): 표·단계만 다시(지그 폼 미저장 편집은 그대로)."""
        self._sync_form()
        self._fill_methods()
        self.loads.sync_cases(self._cases)
        self._fill_applies()
        self._fill_matrix()
        self.refresh_steps()

    def _cases_changed(self, added: bool) -> None:
        """하중 탭에서 케이스를 추가·삭제하거나 조건·대상을 바꿈 → 조건 케이스 수·조합 상태를 다시."""
        self._read()
        self.show_conditions()
        self._sync_form()
        self._fill_methods()
        self._fill_applies()
        self._fill_matrix()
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

    def new_method(self) -> str | None:
        """[새로 만들기]: 그 시험의 기본값(`default_method`). ID는 연결의 `new_method_id`(없으면 `<kind>_std`)."""
        if not self.tests or not self.flush("새 시험 레시피"):
            return None
        link = RECIPE_LINKS.get(self.link_kind)              # 짧은 처음 ID를 정한 연결(압축 comp_std), 없으면 "<kind>_std"
        mid = self._new_id(getattr(link, "new_method_id", "") or f"{self.link_kind}_std")
        if mid is None:
            return None
        return self._create(self.default_method(mid), f"새 시험 레시피 {mid}")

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
        saved = f" 저장 안 된 편집을 먼저 저장했습니다({self._flushed})." if self._flushed else ""
        todo = "[미리보기] 뒤 [시험 레시피 확정]" if method.applies_to else f"먼저 대상 {cm.josa(self.noun, '을/를')} 만들거나 켜세요"
        self.say_done(f"{done} — 대상 {self.noun} {', '.join(method.applies_to) or '없음'}. {todo}.{saved}", "success")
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
        self.forget_method()
        self.say(f"삭제: 시험 레시피 {mid}", "success")
        return True

    def forget_method(self) -> None:
        """보던 시험 레시피를 지웠다: 폼의 편집을 버리고(다시 저장하지 않게) 남은 것을 보인다."""
        self.method_editor.mark_saved(None)
        self._form_base = None
        self._method_id = None
        self._read()
        self._show()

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
        dirty = self.recipe_unsaved
        loose = {p: v for p, v in self.pending_links(mine).items() if p in applies}
        steps = cm.combo_steps(method_id=self._method_id, dirty=dirty, issues=self._issues_by,
                               pkg_dirty=self._pkg_dirty(), applies=applies, previews=previews, keys=keys,
                               statuses=mine, unlinked=loose, noun=self.noun,
                               design="" if self.usable_packages() else self.design_hint)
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
        self.confirm_btn.setToolTip(self._confirm_tip() + (f" {cm.relink_hint(sum(map(len, loose.values())))}합니다."
                                                           if loose and not todo else ""))
        self.sync_primary()
        self.sync_library_bar()

    def task_finished(self) -> None:
        """배경 작업이 켜 둔 버튼을 지금 상태로 다시 맞춘다(확정할 것이 없으면 끔)."""
        on = self.method() is not None
        for w in (self.copy_btn, self.delete_btn):
            w.setEnabled(on)
        self.matrix.sync_buttons()
        self.refresh_steps()

    def _step_clicked(self, step: int) -> None:
        if step == 0:
            self.show_tab(self.tab_keys()[0])           # 시험 조건을 넣는 첫 탭
        elif step == 1:
            if self.needs_design():
                self.pkg_tab_requested.emit()
            else:
                self.show_tab("applies")
        else:
            self.show_tab("matrix")

    # ================================================================ 미리보기
    def _prepare(self, what: str) -> bool:
        """[미리보기]·[시험 레시피 확정] 전: 시편 설계 탭 저장 → 폼·하중 저장 → 다시 읽기."""
        try:
            self._ctx.apply_package()
        except Exception as e:  # noqa: BLE001
            self.say(f"{what}: {cm.josa(self.noun, '을/를')} 저장하지 못했습니다 — {describe_error(e)}", "danger")
            return False
        if not self.flush(what):
            if self._save_error is not None:
                self.save_blocked(self._save_error)
            return False
        note = self.clash_text
        if self._ctx.reload_project is not None:
            self._ctx.reload_project()
        else:
            self.reload_project()
        self.clash_text = note
        return self.method() is not None

    def apply_and_generate(self) -> bool:
        """[미리보기]: 적용 대상 × 조건마다 모델을 만든다(`preview_builder`, 배경 작업). 결과는 대상 표·오른쪽."""
        if self.task_busy() or not self._prepare("미리보기"):
            return False
        m = self.method()
        if not m.applies_to:
            self.say_done(f"대상 {cm.josa(self.noun, '이/가')} 없습니다 — 대상 {self.noun} 탭에서 켜세요.", "danger")
            return False
        mid = m.method_id
        keys = [condition_key(c) or "" for c in self.condition_ids(m)]
        pkgs = {p.package_id: p for p in self._packages}
        targets = [p for p in m.applies_to if p in pkgs]
        ckeys = {p: cm.change_key(m, pkgs[p]) for p in targets}
        build = self.preview_builder(m)

        def work() -> list[tuple[cm.PackagePreview, list[ModelEntry]]]:
            out = []
            for p in targets:
                conds: list[cm.ConditionPreview] = []
                entries: list[ModelEntry] = []
                for k in keys:
                    try:
                        built, summary = build(pkgs[p], k)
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
                    entries.append(ModelEntry(p, k, res, summary, cm.preview_arrays(built)))
                out.append((cm.PackagePreview(p, tuple(conds), ckeys[p]), entries))
            return out

        def done(out: list[tuple[cm.PackagePreview, list[ModelEntry]]]) -> None:
            for pv, entries in out:
                self._previews[(mid, pv.package_id)] = pv
                self._models[(mid, pv.package_id)] = entries
            ok = sum(1 for pv, _e in out if pv.passed)
            bad = [pv for pv, _e in out if not pv.passed]
            if bad:
                self.say_done(f"미리보기 완료 · 통과 {ok}/{len(out)} · 실패 "
                              + "; ".join(f"{pv.package_id} {pv.first_fail()}" for pv in bad), "danger")
            else:
                self.say_done(f"미리보기 완료 · 통과 {ok}/{len(out)} — [시험 레시피 확정] 가능", "success")
            self._fill_applies()
            first = bad[0].package_id if bad else (self._shown_pkg if self._shown_pkg in targets else targets[0])
            self.applies.select_package(first)
            self.show_package(first)
            self.refresh_steps()

        return self.run_task("미리보기", work, done, buttons=(self.new_btn, self.copy_btn, self.delete_btn))

    # ---- 오른쪽: 고른 조합의 모델
    def show_package(self, package_id: str | None) -> None:
        """오른쪽 3D·옆 그림·검사·모델 콤보를 (지금 방법, 대상) 조합으로."""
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
            self.model_combo.addItem(f"{'✓' if e.result.passed else '✕'} {e.key or e.package_id}")
        self._set_issues(issues)
        self.show_warnings(self.package_warnings(package_id) if package_id else [])
        if entries:
            self.show_model(0)
            return
        self.draw_side(None)
        self.show_checks(None, ())
        self.viewer.canvas.clear()
        rid = f"{self._method_id}--{package_id}" if self._method_id and package_id else ""
        self.view_title.setText(f"{rid} · 미리보기 없음" if rid else "")

    def show_model(self, idx: int) -> None:
        if not (0 <= idx < len(self._shown)):
            return
        e = self._shown[idx]
        if self.model_combo.currentIndex() != idx:
            self.model_combo.setCurrentIndex(idx)
        rid = f"{self._method_id}--{e.package_id}"
        self.view_title.setText(f"{rid} · {e.key}" if e.key else rid)
        rows = [CheckRow(c.name, self.check_labels.get(c.name, c.name), c.passed, fmt_value(c.value), c.limit, c.detail)
                for c in e.result.checks]
        if e.summary is None:
            if not rows:
                rows = [CheckRow("__error__", "입력 검사", False, "-", "", e.result.error)]
            self.show_checks("모델을 만들지 못했습니다(3D 없음)", rows)
            self.draw_side(None)
            self.viewer.show_failure("\n".join(x for x in ("모델을 만들지 못했습니다", e.result.error) if x))
            return
        q = e.summary.get("quality", {})
        self.show_checks(quality_text(q.get("n_nodes"), q.get("n_elements"), q.get("min_scaled_jacobian"),
                                      q.get("max_aspect_ratio")), rows)
        self.draw_side(e.summary)
        try:
            self.viewer.set_preview(e.arrays)
        except Exception as ex:  # noqa: BLE001 - 3D 보기는 보조 표시
            self.viewer.canvas.clear()
            self.viewer.info.setText(describe_error(ex))

    # ---- 검사 실패 위치·고칠 칸
    def _set_issues(self, issues: list[tuple[int, str]]) -> None:
        self.pick_fixes()
        self._issues = list(issues)
        self.issue_list.blockSignals(True)
        self.issue_list.clear()
        for i, name in self._issues:
            e = self._shown[i]
            label = "입력 검사" if name == "__error__" else self.check_labels.get(name, name)
            it = QListWidgetItem(" · ".join(x for x in (f"✕ {label}", e.package_id, e.key) if x))
            it.setToolTip(self._fix(i, name, e.result.error)[2])
            self.issue_list.addItem(it)
        self.issue_list.setCurrentRow(-1)
        self.issue_list.blockSignals(False)
        on = bool(self._issues)
        self.show_issue_widgets(on)
        self.issue_guide.setText("실패 항목을 누르면 고칠 곳을 알려 줍니다." if on else "")
        theme.set_tone(self.issue_guide, "")
        if on:
            self.select_issue(0)

    def _fix(self, i: int, name: str, other: str) -> tuple[str | None, str | None, str]:
        """모델 i의 실패 검사 → (고칠 곳, 칸 키, 안내). 오버몰드 안에서 엣지·층 경계가 아주 가까운 두 블록이 원인이면 검사 상세를 그대로
        보이고 시편 설계로 보낸다. 모르는 검사면 `other`."""
        detail = next((c.detail for c in self._shown[i].result.checks if c.name == name), "")
        if CLOSE_EDGES in detail:
            return "pkg", None, detail
        return self.fixes.get(name, (None, None, other))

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
        where, _key, guide = self._fix(i, name, self._shown[i].result.error or "입력 값을 확인하세요.")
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
        """[고칠 칸으로]: 실패 검사를 고칠 탭으로 옮기고 그 칸에 초점을 준다(`focus_field`)."""
        row = self.issue_list.currentRow()
        if not (0 <= row < len(self._issues)):
            return False
        i, name = self._issues[row]
        where, key, _guide = self._fix(i, name, "")
        if where == "pkg":
            self.pkg_tab_requested.emit()
            return True
        if where is None or self.tab_index(where) < 0:
            return False
        self.show_tab(where)
        self.focus_field(where, key, self._shown[i])
        return True

    # ================================================================ 확정
    def confirm(self) -> bool:
        """[시험 레시피 확정]: 이 방법 적용 대상 중 확정이 아닌 조합에 `confirm_combos`."""
        if self.task_busy() or not self._prepare("확정"):
            return False
        m = self.method()
        mine = self._mine()
        loose = self.pending_links(mine)
        todo = [p for p in m.applies_to if getattr(mine.get(p), "state", "") != "확정" or p in loose]
        if not todo:
            self.say_done(f"이 시험 레시피의 대상 {cm.josa(self.noun, '은/는')} 모두 확정됐습니다.", "success")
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
            self.say_done("\n".join(lines), "success" if ok == len(results) else ("warning" if ok else "danger"))

        if not groups:                      # 연결만: 스냅샷을 쓰지 않아 배경 작업 없이
            done([])
            return True
        return self.run_task("확정", work, done, buttons=(self.new_btn, self.copy_btn, self.delete_btn,
                                                         self.matrix.confirm_sel_btn, self.matrix.confirm_all_btn))

    def open_cell(self, method_id: str, package_id: str) -> None:
        """조합 현황 Enter·더블클릭: 그 방법을 고르고 대상 탭의 그 행으로."""
        if method_id != self._method_id:
            self.select_method(method_id)
        if method_id != self._method_id:
            return
        self.show_tab("applies")
        self.applies.select_package(package_id)
        self.show_package(package_id)
        self.applies.table.setFocus(Qt.OtherFocusReason)


__all__ = ["ID_TIP", "MethodFlow", "ModelEntry"]
