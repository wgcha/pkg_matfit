"""테이프 정적 시험 탭(`TapePanel`, 계약 stage27c-tape-tab.md §7): 테이프 시편(DCB·ENF)의 시험 레시피. 테이프 고속 시험 탭
(`TapeImpactPanel`)과 함께 쓰는 흐름 `SpecimenFlow`도 여기 있다.

하위 탭: 지그·치수(`TapeJigEditor`) → 케이스별 하중 → 대상 시편 → 시편별 확정 현황. 방법 고르기·저장·미리보기·확정 흐름은
3점굽힘과 같은 `method_flow.MethodFlow`이고 여기는 테이프에만 있는 것(지그 폼·도식·옆면, 시편이 없을 때의 안내)만 둔다.
위치 조건이 없어 방법 하나가 조건 하나다. 시편 종류는 두 가지지만 지그 칸은 늘 함께 보인다.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from types import SimpleNamespace
from typing import Any

from PySide6.QtWidgets import QScrollArea, QVBoxLayout, QWidget

from ap_pkg_matfit.application.tape_recipes import TapeMethod, missing_arm_text
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.ui import combo_model as cm
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.pages.combo_tabs import ComboLinkState
from ap_pkg_matfit.ui.pages.method_flow import MethodFlow, ModelEntry
from ap_pkg_matfit.ui.pages.recipe_library_actions import RecipeLibraryActions
from ap_pkg_matfit.ui.pages.tape_jig_editor import TapeJigEditor
from ap_pkg_matfit.ui.pages.test_panel import PanelContext, TestPanelFrame, say
from ap_pkg_matfit.ui.tape_jig_diagram import TapeJigDiagram
from ap_pkg_matfit.ui.tape_model import draw_side
from ap_pkg_matfit.ui.widgets import make_canvas

DESCRIPTION = ("시험 레시피(시험 방법)의 지그를 정하고 대상 시편을 고른 뒤 [미리보기]로 시편마다 메쉬를 검사하고 "
               "[시험 레시피 확정]으로 시편별 시험 모델을 확정합니다.")
EMPTY_TEXT = "테이프 시편이 없습니다. 시편 설계 탭에서 DCB나 ENF 시편을 만드세요."
LOAD_HINT = ("속도와 종료 시간은 시험 데이터의 끝 변위까지 당기거나 누르도록 자동으로 계산합니다(시험 레시피와 무관, 다시 확정 "
             "불필요). 종료 시간에 값을 넣으면 그 값으로 고정하고 속도만 다시 계산합니다. 비우면 자동으로 돌아갑니다. Time step은 "
             "DT2MS로, 음수면 mass scaling이 걸립니다(비우면 쓰지 않음).")
PANEL_MIN_HEIGHT = 820          # 낮은 창에서도 지그 칸 5줄과 도식이 다 보이게(PKG 프로젝트의 3점굽힘은 PKG 설계 탭 덕에 이만큼 높다)
LOAD_CAPS = {0: 104, 1: 128, 2: 112, 3: 84, 5: 84}          # 하중 표의 열 폭 상한(케이스 · 조건 · 시편 · 속도 · 종료 시간)
CHECK_LABELS: Mapping[str, str] = {
    "jacobian_positive": "야코비안 > 0(Jacobian)", "aspect_ratio": "종횡비", "shared_interface_nodes": "접합 경계 절점",
    "crack_faces_separate": "균열면 분리", "tape_one_element": "테이프 두께 1요소", "roller_gap": "롤러 간격"}
_MESH_X = "mesh.size_x_mm"
FIXES: Mapping[str, tuple[str | None, str | None, str]] = {
    "jacobian_positive": ("jig", _MESH_X, "찌그러진 요소가 있습니다 — 지그·치수의 메쉬 크기를 줄이세요."),
    "aspect_ratio": ("jig", _MESH_X, "가늘고 긴 요소가 있습니다 — 지그·치수의 메쉬 크기를 줄이거나 판 두께 요소 수를 줄이세요."),
    "shared_interface_nodes": ("jig", _MESH_X, "맞닿은 절점이 맞지 않습니다 — 지그·치수의 메쉬 크기를 확인하세요."),
    "crack_faces_separate": ("pkg", None, "붙지 않아야 할 두 판이 이어졌습니다 — 시편의 초기 균열 길이를 확인하세요."),
    "tape_one_element": ("pkg", None, "테이프의 두께 방향 요소가 하나가 아닙니다 — 시편의 테이프 두께를 확인하세요."),
    "roller_gap": ("jig", "enf.span_mm", "롤러가 시편에 닿지 않습니다 — 지그·치수의 스팬과 롤러 반지름을 확인하세요."),
}
# 값 오류의 경로(`jig.` 뒤) → 칸 이름. 없는 것은 경로가 그대로 칸 이름이다
_FIELD_OF = {"friction": "friction_static"}


class SpecimenFlow(MethodFlow):
    """테이프 시편을 시험하는 두 화면(정적·고속)이 함께 쓰는 흐름: `MethodFlow`에 만들지 못한 시편의 고칠 칸, 고친 뒤 지난 오류
    내리기, 지그 폼과 변수 도식을 더했다.

    패널은 `init_flow` → `add_form_tab(지그 폼)` → `add_flow_tabs` 순서로 부르고 아래를 채운다. 지그 폼에는 `MethodFlow`가 쓰는 것에
    더해 `values`(칸 이름 → 값)·`key_of`(칸 → 이름)·`focus_key`(이름 → 초점)가 있다."""
    design_kinds: tuple[str, ...] = ()        # 이 시험이 쓰는 시편 종류(`coupon_editor.KINDS`). 시편이 없으면 첫 종류를 연다
    form_paths = ""                           # 값 오류 경로의 앞부분: 지그 폼의 칸
    specimen_paths = ""                       # 값 오류 경로의 앞부분: 시편의 칸

    def init_flow(self, ctx: PanelContext) -> None:
        super().init_flow(ctx)
        self._bad_values: dict[tuple[str, str], tuple[str, str]] = {}      # (방법, 시편) → 미리보기를 막은 값의 (경로, 글)

    def add_form_tab(self, form: QWidget) -> None:
        """'지그·치수' 탭에 지그 폼을 스크롤 칸으로 넣는다."""
        self.method_editor = form
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        self.scroll.setWidget(form)
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.addWidget(self.scroll, 1)
        self.add_tab("jig", tab)

    def add_flow_tabs(self) -> None:
        super().add_flow_tabs()
        self.loads.new_cond.set_hint("새 하중 케이스의 시험 레시피")
        self.loads.add_btn.setToolTip("고른 행의 케이스(시험 레시피·시편)를 복사해 새 하중 케이스를 만듭니다. 시험 데이터는 비어 "
                                      "있으니 3. 시험 케이스·데이터에서 할당하세요. 표가 비었으면 기본 하중으로 만듭니다.")
        self.method_editor.edited.connect(self.refresh_diagram)
        self.loads.edited.connect(self._clear_load_error)           # 저장할 때 다시 검사한다

    # ================================================================ 화면마다 채우는 것
    def preview_summary(self, preview: Any) -> dict[str, Any]:
        """만든 미리보기에서 화면이 그릴 때 더 쓸 것(배경 스레드에서 부른다)."""
        raise NotImplementedError

    def field_of(self, path: str) -> str:
        """값 오류의 경로(`form_paths` 뒤) → 폼의 칸 이름."""
        return path

    # ================================================================ 미리보기 모델
    def preview_builder(self, method: Any) -> Callable[[Any, str], tuple[Any, dict[str, Any]]]:
        generate, bad = self.svc.generate, self._bad_values

        def build(package: Any, _key: str) -> tuple[Any, dict[str, Any]]:
            pid = package.package_id
            bad.pop((method.method_id, pid), None)
            try:
                p = generate(method, package)
            except MatfitError as e:
                if e.issues:
                    bad[(method.method_id, pid)] = (str(e.issues[0].path), e.issues[0].message)
                raise
            q = p.mesh.quality
            return SimpleNamespace(model_id=pid, mesh=p.mesh), {
                **self.preview_summary(p),
                "quality": {"n_nodes": q.n_nodes, "n_elements": q.n_elements,
                            "min_scaled_jacobian": q.min_scaled_jacobian, "max_aspect_ratio": q.max_aspect_ratio}}
        return build

    def show_model(self, idx: int) -> None:
        super().show_model(idx)
        if 0 <= idx < len(self._shown):
            self.viewer.info.setWordWrap(self._shown[idx].summary is None)     # 값 오류 글은 길다: 옆의 조작 안내를 밀어내지 않게

    # ---- 값이 틀려 모델을 만들지 못했을 때도 고칠 칸으로 보낸다
    def pick_fixes(self) -> None:
        path, text = self._bad_values.get((self.method_id or "", self.shown_package), ("", ""))
        self.fixes = dict(type(self).fixes)
        if path.startswith(self.form_paths):
            self.fixes["__error__"] = ("jig", self.field_of(path.removeprefix(self.form_paths)), text)
        elif path.startswith(self.specimen_paths):
            self.fixes["__error__"] = ("pkg", None, text)

    def save_blocked(self, error: MatfitError) -> None:
        """저장을 막은 지그·시험기 값도 미리보기 실패처럼 실패 목록과 [고칠 칸으로]에 보인다(고치면 `_drop_fixed_failures`가 내린다)."""
        method, pkgs = self._current_method(), {p.package_id: p for p in self._packages}
        path, text = (str(error.issues[0].path), error.issues[0].message) if error.issues else ("", "")
        targets = [p for p in method.applies_to if p in pkgs] if method is not None else []
        if not targets or not path.startswith((self.form_paths, "rig.")):
            return
        for pid in targets:
            key, failed = (method.method_id, pid), cm.ConditionPreview("", (), text)
            self._bad_values[key] = path, text
            self._models[key] = [ModelEntry(pid, "", failed)]
            self._previews[key] = cm.PackagePreview(pid, (failed,), cm.change_key(method, pkgs[pid]))
        self._fill_applies()
        self.show_package(self._shown_pkg if self._shown_pkg in targets else targets[0])
        self.refresh_steps()

    def focus_field(self, tab: str, key: str | None, entry: ModelEntry) -> None:
        w = self.method_editor.focus_key(key or "")
        if w is not None:
            self.scroll.ensureWidgetVisible(w)

    def show_package(self, package_id: str | None) -> None:
        super().show_package(package_id)
        self._mark_bad_field()

    def _mark_bad_field(self) -> None:
        """오른쪽에 보이는 시편의 모델을 지그 폼 칸 값이 막았으면(요소가 너무 많음 등) 그 칸을 빨갛게, 까닭은 말풍선에. 값을 고치면
        지난 실패가 내려가며(`_drop_fixed_failures`) 함께 풀린다."""
        where, key, text = self.fixes.get("__error__", (None, None, ""))
        failed = where == "jig" and any(name == "__error__" for _i, name in self._issues)
        for k, w in getattr(self.method_editor, "fields", {}).items():
            theme.mark_field(w, text if failed and k == key else "")

    @property
    def shown_package(self) -> str:
        """오른쪽에 보이는 시편 ID(시편 설계 탭으로 갈 때 이 시편을 연다)."""
        return self._shown_pkg or ""

    # ================================================================ 고친 뒤에는 해결된 오류 글을 남기지 않는다
    def _drop_fixed_failures(self) -> None:
        """실패한 미리보기를 보고 지그나 시편을 고쳤으면 그 실패 표시를 내린다(맞게 고쳤는지는 다시 미리보아야 안다)."""
        current, pkgs = self._current_method(), {p.package_id: p for p in self._packages}
        old = [key for key in self._models if key[0] == self.method_id and key[1] in pkgs and current is not None
               and not self._previews[key].passed and self._previews[key].key != cm.change_key(current, pkgs[key[1]])]
        for key in old:
            del self._models[key]
        if not old:
            return
        if self.shown_package in {pid for _mid, pid in old}:
            self.show_package(self.shown_package)
        if self.message.property("tone") == "danger":
            self.say("값을 바꿨습니다 — [미리보기]로 다시 확인하세요.")

    def flush(self, why: str) -> bool:
        ok = super().flush(why)
        if ok:
            self._clear_load_error()
        return ok

    def _clear_load_error(self) -> None:
        if self.load_message.property("tone") == "danger":
            say(self.load_message, "")

    def refresh_steps(self) -> None:
        self._drop_fixed_failures()
        super().refresh_steps()

    # ================================================================ 변수 도식
    def diagram_key(self, widget: QWidget) -> str | None:
        return self.method_editor.key_of(widget)

    def refresh_diagram(self) -> None:
        if self.diagram is not None:
            self.diagram.set_values(self.method_editor.values())


class TapePanel(RecipeLibraryActions, ComboLinkState, SpecimenFlow, TestPanelFrame):
    """방법·대상 시험 탭(테이프 정적)."""
    noun = "시편"
    applies_empty = EMPTY_TEXT
    design_hint = "시편 설계 탭에서 DCB나 ENF 시편을 만드세요"
    design_kinds = ("dcb", "enf")
    form_fields = ("jig",)
    form_paths, specimen_paths = "jig.", "coupon."
    check_labels = CHECK_LABELS
    fixes = FIXES

    def __init__(self, ctx: PanelContext, parent: QWidget | None = None) -> None:
        super().__init__(ctx.label or "시험", DESCRIPTION, parent, titles=cm.step_titles(self.noun))
        self.init_flow(ctx)
        self.new_btn.setToolTip("새 시험 레시피(처음 지그 값, 테이프 시편 전부 적용)를 만듭니다.")
        self.issue_field_btn.setToolTip("이 실패를 고칠 입력 칸(지그·치수 또는 시편 설계 탭)으로 이동합니다.")
        self.generate_btn.setToolTip("시편·지그 편집을 저장하고 대상 시편마다 메쉬를 만들어 검사합니다(덱은 만들지 않습니다).")

        self.add_form_tab(TapeJigEditor())
        self.add_flow_tabs()
        self.loads.hint.setText(LOAD_HINT)
        self.loads.table.setColumnHidden(self.loads.col["mass"], True)     # 충격체가 없다. 그 폭을 시편 이름과 속도에 쓴다
        self.loads.table.set_caps(LOAD_CAPS, grow=0)
        for key in ("velocity", "mass"):                                    # 자동 계산하거나 쓰지 않는 값은 한꺼번에 바꿀 수 없다
            self.loads.bulk_key.removeItem(self.loads.bulk_key.findData(key))
        self.load_save_btn.setToolTip("바꾼 종료 시간·Time step만 케이스에 저장합니다(시험 레시피와 무관, 다시 확정 불필요).")

        self.side_canvas, self.side_fig = make_canvas(6, 3)
        draw_side(self.side_fig, None)
        self.set_side_view(self.side_canvas, "옆면")
        self.set_diagram(TapeJigDiagram())
        self.setMinimumHeight(PANEL_MIN_HEIGHT)
        self.start_flow()

    def after_read(self) -> None:
        self.loads.hint.setText("\n".join([*self._load_gaps(), LOAD_HINT]))

    def _load_gaps(self) -> list[str]:
        """데이터가 있는데 판의 재료 값이 비어 하중을 맞추지 못하는 케이스의 안내(재료마다 한 줄)."""
        try:
            m = self._app.project_service.load()
        except MatfitError:
            return []
        arm_of = {p.package_id: p.tape.arm_material for p in m.packages if p.tape is not None}
        arms = {sp.specimen_id: arm_of[sp.package_id] for sp in m.specimens if sp.package_id in arm_of}
        waiting: dict[str, list[str]] = {}
        for c in m.cases:
            if c.dataset_id and c.specimen_id in arms:
                waiting.setdefault(arms[c.specimen_id], []).append(c.case_id)
        values = m.baseline.as_dict()
        return [f"⚠ {why}. 그때까지 {', '.join(ids)}의 하중은 데이터에 맞추지 못하고 지금 값 그대로입니다."
                for arm, ids in waiting.items() if (why := missing_arm_text(values, arm))]

    # ================================================================ 대상·새 방법·미리보기 모델
    def takes(self, package: Any) -> bool:
        return getattr(package, "tape", None) is not None        # 듀폰 프레임 시편은 테이프 고속 화면이 다룬다

    def default_method(self, method_id: str) -> TapeMethod:
        """처음 지그 값, 테이프 시편 전부 적용."""
        return self.svc.new_method(method_id, self.valid_targets(method_id, self._packages))

    def preview_summary(self, preview: Any) -> dict[str, Any]:
        return {"assembly": preview.assembly, "title": f"옆면 · {preview.package.package_id}"}

    def field_of(self, path: str) -> str:
        return _FIELD_OF.get(path, path)

    def draw_side(self, summary: dict[str, Any] | None) -> None:
        draw_side(self.side_fig, summary)
        self.side_canvas.draw_idle()

    def show_model(self, idx: int) -> None:
        super().show_model(idx)
        if 0 <= idx < len(self._shown) and self._shown[idx].summary is not None:
            self.view_title.setText(f"{self.view_title.text()} · 폭의 절반")

    def library_dirty(self) -> bool:
        return self.method_editor.dirty                 # 하중 편집은 시험 레시피 값이 아니다


__all__ = ["CHECK_LABELS", "DESCRIPTION", "EMPTY_TEXT", "FIXES", "LOAD_HINT", "SpecimenFlow", "TapePanel"]
