"""시험 레시피 라이브러리 창 3개(단계 25, 계약 docs/contracts/stage25-recipe-library.md §8).

- `RecipeLoadDialog` — 라이브러리에서 여러 개를 골라 불러온다: 레시피 표(버전·구분·숨기기), 시험기, 적용 PKG, 치수 검사,
  시험기 설정이 다를 때 고르기. 고른 것이 바뀔 때만 계획(`plan_load`, 쓰기 없음)을 다시 계산한다.
- `RecipeRegisterDialog` — 지금 시험 레시피를 라이브러리에 등록한다: 있던 레시피 갱신 또는 새 레시피, 바뀐 값 비교.
- `RecipeUpdateDialog` — 지금 시험 레시피 값을 라이브러리의 다른 버전으로 바꾸기 전에 바뀌는 값·재확정할 조합을 확인한다.

표·고르기·등록의 틀은 `library_dialogs.py`에 있다(시편 라이브러리와 함께 쓴다). 창은 서비스(`App.recipe_library`, 계약 §7)만
부르고 시험 종류를 모른다. 글과 값 이름은 `ui/recipe_library_model.py`. `subject` = 시험 대상을 부르는 말(기본 "PKG", 테이프는
"시편"). 고르기·확인 메서드가 공개라 시험은 `exec` 없이 창을 만들어 다룬다. 결과는 `results`·`registered`·`updated`(취소면 비어
있다).
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem,
                               QPushButton, QWidget)

from ap_pkg_matfit.application.recipe_library import LoadPick
from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS
from ap_pkg_matfit.ui import recipe_library_model as rm
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.combo_model import josa
from ap_pkg_matfit.ui.pages.library_dialogs import (L_ID, L_ON, TONE_COLORS, ChangeTable, ChoiceRow, FitDialog, LibraryLoadDialog,
                                                    LibraryRegisterDialog, WrapTable, button_row, dialog_layout, tell, title_label,
                                                    wrapped)
from ap_pkg_matfit.ui.pages.test_panel import ask

LOAD_COLUMNS = ("", "시험 레시피", "시험", "방향", "버전", "구분", "프로젝트에 있음")
L_TEST, L_SIDE, L_REV, L_ORIGIN, L_LOADED = range(2, 7)       # 앞의 두 칸 = L_ON·L_ID
LOAD_CAPS = {L_ON: 40, L_ID: 260, L_TEST: 170, L_SIDE: 80, L_REV: 76, L_ORIGIN: 140}
NOTHING_PICKED = "불러올 시험 레시피를 고르면 치수 검사가 보입니다."
RIG_HINT = "기본 레시피에만 씁니다. 갱신·등록한 레시피는 저장된 시험기를 씁니다."
PKG_ROW = 36                                              # 적용 PKG 칸 한 줄 높이


def _applies_name(subject: str) -> str:
    """적용 대상을 고르는 칸과 하위 탭의 이름."""
    return "적용 PKG" if subject == "PKG" else f"대상 {subject}"


def _affected_subject(service: Any, affected: Sequence[str]) -> str:
    """다시 확정해야 하는 조합의 대상 이름(PKG·시편)."""
    if not affected:
        return "PKG"
    return rm.affected_subject(affected, {p for k in service.kinds() if RECIPE_LINKS.require(k).noun != "PKG"
                                          for p in service.packages(k)})


class RigChoice(ChoiceRow):
    """시험기 설정이 다를 때 고르기: [새 시험기로 추가](기본) / [지금 시험기 설정 바꾸기 — PKG별 시험 모델 n개 다시 확정]. 두 창이 같이
    쓴다. 바꾸기를 고르면 시험기 설정이 함께 바뀌는 다른 시험 레시피와 다시 확정해야 하는 조합을 이름으로 보인다."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__((
            ("add", rm.ADD_RIG, "같은 시험기를 새 이름으로 이 프로젝트에 하나 더 두고 레시피 설정을 씁니다. 지금 시험기와 그 "
                                "시험기를 쓰는 시험 레시피는 그대로입니다."),
            ("replace", rm.replace_rig(()), "지금 시험기의 파트 역할·장착·측정 설정을 레시피 값으로 바꿉니다. 그 시험기를 쓰는 다른 시험 "
                                            "레시피는 다시 확정해야 합니다.")), parent)
        self.add_radio, self.replace_radio = self.radios["add"], self.radios["replace"]

    def show_match(self, match: Any, affected: Sequence[str], choice: str, shared: Sequence[str] = (),
                   subject: str = "PKG") -> None:
        """match = `RigMatch`(conflict), affected = 설정을 바꾸면 재확정이 필요해지는 조합(subject = 그 대상의 이름), shared =
        고른 대로 하면 시험기 설정이 함께 바뀌는 다른 시험 레시피(계획의 `shared`)."""
        more = (rm.shared_text(shared), rm.affected_text(affected, subject)) if choice == "replace" else ()
        self.replace_radio.setText(rm.replace_rig(affected, subject))
        self.show_choice("\n".join([rm.rig_diff_text(match), *filter(None, more)]), choice)


# ---------------------------------------------------------------- 불러오기

class RecipeLoadDialog(LibraryLoadDialog):
    """라이브러리에서 불러오기. `rigs` = 시험기 콤보 항목 [(ID, 글)](시험기를 쓰지 않는 시험은 비운다), `rig_id` = 처음 고를
    시험기(시험기 탭에서 고른 것). 확인하면 `results`에 결과(`LoadResult`)가 있다(취소면 빈 튜플)."""
    NAME = "시험 레시피"
    REV, ORIGIN, LOADED = L_REV, L_ORIGIN, L_LOADED

    def __init__(self, service: Any, kind: str, rigs: Sequence[tuple[str, str]] = (), rig_id: str = "",
                 subject: str = "PKG", parent: QWidget | None = None) -> None:
        super().__init__(service, LOAD_COLUMNS, LOAD_CAPS, "라이브러리에 시험 레시피가 없습니다.", "숨긴 레시피도 보기", parent)
        self.kind = kind
        self.subject = subject
        self.applies_name = _applies_name(subject)
        self._replace_affected: dict[str, tuple[str, ...]] = {}
        self.confirm: Callable[[str], bool] = lambda text: ask(self, "시험기 설정 바꾸기", text)
        self.rig_combo = QComboBox()
        for rid, text in rigs:
            self.rig_combo.addItem(text, rid)
        self.rig_combo.setCurrentIndex(max(0, self.rig_combo.findData(rig_id)))
        self.rig_combo.setMinimumWidth(220)
        self.rig_box = QWidget()
        rl = QHBoxLayout(self.rig_box)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(QLabel("시험기"))
        rl.addWidget(self.rig_combo)
        rl.addWidget(wrapped(RIG_HINT, muted=True), 1)
        self.rig_box.setVisible(self.rig_combo.count() > 0)
        self.package_list = QListWidget()
        self.package_list.setFlow(QListView.LeftToRight)
        self.package_list.setWrapping(True)
        self.package_list.setResizeMode(QListView.Adjust)
        self.package_list.setSpacing(1)
        self.package_list.setSelectionMode(QAbstractItemView.NoSelection)
        self.package_list.setFixedHeight(PKG_ROW)
        self.check_table = WrapTable((f"고른 레시피 × {subject}", "치수 검사"), NOTHING_PICKED)
        self.check_table.setMinimumHeight(100)

        lay = dialog_layout(self)
        lay.addWidget(title_label("라이브러리에서 불러오기"))
        lay.addWidget(wrapped(f"여러 개를 한 번에 고를 수 있습니다. {subject} 형상과 하중은 들어 있지 않습니다. 새 시험 "
                               "레시피로 가져오며 지금 있는 시험 레시피는 바꾸지 않습니다.", muted=True))
        lay.addWidget(self.table, 3)
        lay.addLayout(self.hide_row())
        lay.addWidget(self.rig_box)
        prow = QHBoxLayout()
        plab = QLabel(self.applies_name)
        plab.setContentsMargins(0, 9, 0, 0)              # 첫 줄 글과 높이를 맞춘다
        prow.addWidget(plab, 0, Qt.AlignTop)
        prow.addWidget(self.package_list, 1)
        lay.addLayout(prow)
        lay.addWidget(self.check_table, 4)
        lay.addWidget(self.notes)
        lay.addWidget(self.message)
        lay.addLayout(self.button_row())

        self.rig_combo.currentIndexChanged.connect(lambda _i: self.replan())
        self.package_list.itemChanged.connect(lambda _it: self.replan())
        tell(self.message, "")
        self._fill_packages()
        self.start()

    # ------------------------------------------------------------ 채우기
    def _fill_packages(self) -> None:
        try:
            ids = self._svc.packages(self.kind)
        except Exception as e:  # noqa: BLE001
            ids = ()
            tell(self.message, rm.error_text(e), "danger")
        self.package_list.blockSignals(True)
        for p in ids:
            it = QListWidgetItem(p)
            it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked)
            self.package_list.addItem(it)
        self.package_list.blockSignals(False)
        if not ids:
            it = QListWidgetItem(f"적용할 {josa(self.subject, '이/가')} 없습니다. 불러온 뒤 {self.applies_name} 탭에서 고르세요.")
            it.setFlags(Qt.ItemIsEnabled)
            self.package_list.addItem(it)

    def list_rows(self, include_hidden: bool) -> Sequence[Any]:
        return self._svc.recipes(self.kind, include_hidden=include_hidden)

    def row_texts(self, row: Any) -> dict[int, str]:
        return {L_TEST: row.test, L_SIDE: row.side}

    def row_tip(self, row: Any) -> str:
        return super().row_tip(row) + (f"\n시험기 {row.rig_id}" if row.rig_id else "")

    # ------------------------------------------------------------ 고르기(공개)
    def set_package(self, package_id: str, on: bool) -> None:
        for i in range(self.package_list.count()):
            if self.package_list.item(i).text() == package_id:
                self.package_list.item(i).setCheckState(Qt.Checked if on else Qt.Unchecked)

    def packages(self) -> tuple[str, ...]:
        """고른 적용 PKG."""
        items = (self.package_list.item(i) for i in range(self.package_list.count()))
        return tuple(it.text() for it in items if it.flags() & Qt.ItemIsUserCheckable and it.checkState() == Qt.Checked)

    def set_rig(self, rig_id: str) -> None:
        self.rig_combo.setCurrentIndex(self.rig_combo.findData(rig_id))

    def rig_id(self) -> str | None:
        return self.rig_combo.currentData()

    def rig_choice(self, recipe_id: str) -> RigChoice | None:
        """시험기 설정 고르기 줄(설정이 부딪히지 않으면 None)."""
        return self._choice_widgets.get(recipe_id)

    def set_rig_choice(self, recipe_id: str, choice: str) -> None:
        w = self._choice_widgets.get(recipe_id)
        if w is not None:
            w.radios[choice].setChecked(True)

    # ------------------------------------------------------------ 계획(쓰기 없음)
    def _pick(self, rid: str, choice: str = "") -> LoadPick:
        return LoadPick(rid, rev=self.rev_of(rid), rig_choice=choice or self._choices.get(rid, "add"))  # type: ignore[arg-type]

    def _plan(self, picks: Sequence[LoadPick]) -> dict[str, Any]:
        plans = self._svc.plan_load(self.kind, picks, self.packages(), rig_id=self.rig_id()) if picks else ()
        return {p.pick.recipe_id: p for p in plans}

    def show_plans(self) -> None:
        picks = [self._pick(i) for i in self._picked]
        try:
            self.plans = self._plan(picks)
            clash = [i for i, p in self.plans.items() if p.rig is not None and p.rig.action == "conflict"]
            other = [i for i in clash if self._choices.get(i) != "replace"]
            alt = self._plan([self._pick(i, "replace" if i in other else "") for i in self._picked]) if other else {}
        except Exception as e:  # noqa: BLE001
            self.plans, clash, alt = {}, [], {}
            tell(self.message, rm.error_text(e), "danger")
        self._replace_affected = {i: tuple((alt.get(i) or self.plans[i]).affected) for i in clash}
        self.sync_choices(clash, RigChoice, self._show_choice)
        lines = rm.check_lines(self.plans.values(), self.subject)
        self.check_table.fill([(x.target, x.result) for x in lines], [TONE_COLORS.get(x.tone, "") for x in lines])
        self.rig_combo.setEnabled(not self._picked or any(self._uses_rig(i) for i in self._picked))
        self.show_ready(self._notes())

    def _uses_rig(self, rid: str) -> bool:
        """고른 버전이 기본 레시피라 시험기 콤보를 쓴다."""
        rev = self.rev_of(rid)
        return any(v.rev == rev and v.builtin for v in self.rows[rid].entry.versions)

    def _notes(self) -> list[str]:
        """안내 줄: 확인할 것(시험기 원본·메쉬 설정이 등록 때와 다름, 적용하지 않는 PKG)을 먼저 보인다(줄 수 한도에 밀리지
        않게)."""
        out = [f"{rid}: {w}" for rid, p in self.plans.items() if not p.error for w in p.warnings]
        for rid, p in self.plans.items():
            if p.error:
                continue
            if p.method_id != rid:
                out.append(f"{rid}: 같은 이름이 있어 {p.method_id}(으)로 가져옵니다.")
            if p.rig is not None and p.rig.action == "apply":
                out.append(f"{rid}: {rm.rig_apply_text(p.rig)}.")
        return out

    def _show_choice(self, rid: str, row: RigChoice) -> None:
        affected, plan = self._replace_affected.get(rid, ()), self.plans[rid]
        row.show_match(plan.rig, affected, self._choices.get(rid, "add"), plan.shared, _affected_subject(self._svc, affected))

    # ------------------------------------------------------------ 불러오기
    def affected(self) -> tuple[str, ...]:
        """지금 고른 대로 불러오면 다시 확정해야 하는 조합."""
        return tuple(dict.fromkeys(c for i in self.loadable() for c in self.plans[i].affected))

    def allow_load(self) -> bool:
        """확정한 조합이 재확정 필요가 되면 한 번 더 묻는다."""
        affected = self.affected()
        subject = _affected_subject(self._svc, affected)
        return not affected or self.confirm(f"시험기 설정을 바꾸면 확정한 {subject}별 시험 모델을 다시 확정해야 합니다.\n\n"
                                            f"{rm.affected_text(affected, subject)}\n\n바꾸고 불러올까요?")

    def load_picked(self, ids: Sequence[str]) -> Sequence[Any]:
        return self._svc.load(self.kind, [self._pick(i) for i in ids], self.packages(), rig_id=self.rig_id())

    def summary(self, results: Sequence[Any]) -> str:
        return rm.load_summary(results)[0]

    def resizeEvent(self, event: QEvent) -> None:  # noqa: N802 (Qt 이름)
        self._fit_packages()
        super().resizeEvent(event)

    def _fit_packages(self) -> None:
        """적용 PKG 칸 높이: 한 줄이면 한 줄, 넘치면 두 줄(그 밖은 스크롤)."""
        lst = self.package_list
        width = sum(lst.sizeHintForIndex(lst.model().index(i, 0)).width() + 2 * lst.spacing()
                    for i in range(lst.count()))
        lst.setFixedHeight(PKG_ROW if width <= lst.viewport().width() else 2 * PKG_ROW - 10)


# ---------------------------------------------------------------- 등록

class RecipeRegisterDialog(LibraryRegisterDialog):
    """지금 시험 레시피를 라이브러리에 등록. `ref_id` = 지금 참조하는 라이브러리 레시피(있으면 갱신이 기본)."""
    NAME, SHORT, ID_RULE = "시험 레시피", "레시피", "영문 소문자·숫자·_·-, 40자 이내"

    def __init__(self, service: Any, kind: str, method_id: str, ref_id: str = "",
                 parent: QWidget | None = None, subject: str = "PKG") -> None:
        self._svc = service
        self.kind = kind
        self.method_id = method_id
        super().__init__(method_id, ref_id, f"시험 레시피 {method_id}의 조건을 라이브러리에 넣습니다. {subject} 형상과 하중은 넣지 "
                                            "않습니다.", parent)

    def targets(self) -> Sequence[str]:
        return self._svc.register_targets(self.kind, self.method_id)

    def make_plan(self, recipe_id: str, new: bool) -> Any:
        return self._svc.plan_register(self.kind, self.method_id, recipe_id, new)

    def write(self, plan: Any, note: str) -> Any:
        return self._svc.register(self.kind, self.method_id, plan.recipe_id, plan.is_new, plan.base_rev, note=note)

    def change_lines(self, changes: Sequence[Any]) -> Sequence[rm.ChangeLine]:
        return rm.change_lines(self.kind, changes)


# ---------------------------------------------------------------- 새 버전으로 바꾸기

class RecipeUpdateDialog(FitDialog):
    """시험 레시피 값을 라이브러리 버전으로 바꾸기 전 확인: 바뀌는 값, 다시 확정해야 하는 조합, 시험기 설정 고르기. `rev` None =
    최신 버전. 확인하면 `updated` = `LoadResult`."""

    def __init__(self, service: Any, kind: str, method_id: str, rev: int | None = None,
                 parent: QWidget | None = None, subject: str = "PKG") -> None:
        super().__init__(parent)
        self._svc = service
        self.kind = kind
        self.method_id = method_id
        self.rev = rev
        self.plan: Any = None
        self.updated: Any = None
        self._choice = "add"
        self.setWindowTitle("라이브러리 새 버전으로 바꾸기")
        self.setMinimumWidth(560)
        self.resize(660, 440)
        self.title = title_label("")
        self.table = ChangeTable("")
        self.rig_choice = RigChoice()
        self.rig_note = wrapped(muted=True)
        self.notes = wrapped()                          # 시험기 원본·메쉬 설정이 등록 때와 다르다는 안내
        self.affected_label = wrapped()
        self.message = wrapped()
        self.cancel_btn = QPushButton("취소")
        self.update_btn = QPushButton("바꾸기")
        theme.set_role("primary", self.update_btn)
        lay = dialog_layout(self)
        lay.addWidget(self.title)
        lay.addWidget(wrapped(f"이 시험 레시피의 값을 라이브러리 값으로 바꿉니다. 이름·{_applies_name(subject)}·하중은 그대로 둡니다.",
                               muted=True))
        lay.addWidget(self.table, 1)
        lay.addWidget(self.rig_choice)
        lay.addWidget(self.rig_note)
        lay.addWidget(self.notes)
        lay.addWidget(self.affected_label)
        lay.addWidget(self.message)
        lay.addLayout(button_row(self.cancel_btn, self.update_btn))
        self.rig_choice.changed.connect(self._choice_changed)
        self.cancel_btn.clicked.connect(self.reject)
        self.update_btn.clicked.connect(lambda: self.submit())
        self.cancel_btn.setDefault(True)                 # 값을 덮어쓰는 확인이라 기본은 취소
        self.replan()

    def set_rig_choice(self, choice: str) -> None:
        """시험기 설정이 다를 때: "add"(새 시험기로 추가) | "replace"(지금 시험기 설정 바꾸기)."""
        self.rig_choice.radios[choice].setChecked(True)

    def _choice_changed(self, choice: str) -> None:
        self._choice = choice
        self.replan()

    def replan(self) -> None:
        """바뀌는 값·재확정할 조합을 다시 계산해 보인다(쓰기 없음)."""
        tell(self.message, "")
        alt: Any = None
        try:
            self.plan = self._svc.plan_update(self.kind, self.method_id, rev=self.rev, rig_choice=self._choice)
            rig = self.plan.rig
            clash = rig is not None and rig.action == "conflict"
            if clash and self._choice != "replace":      # 바꾸면 몇 개를 다시 확정해야 하는지 미리 보인다
                alt = self._svc.plan_update(self.kind, self.method_id, rev=self.rev, rig_choice="replace")
        except Exception as e:  # noqa: BLE001
            self.plan, rig, clash = None, None, False
            tell(self.message, rm.error_text(e), "danger")
        p = self.plan
        target = f"v{p.rev}" if p is not None else "새 버전"
        self.title.setText(f"{self.method_id} — 라이브러리 {p.recipe_id} {target}로 바꾸기" if p is not None
                           else self.method_id)
        self.table.show_changes(rm.change_lines(self.kind, p.changes) if p is not None else (), "지금", target,
                                "바뀌는 값이 없습니다.")
        self.rig_choice.setVisible(clash)
        if clash:
            lost = (alt or p).affected
            self.rig_choice.show_match(rig, lost, self._choice, p.shared, _affected_subject(self._svc, lost))
        tell(self.rig_note, f"{rm.rig_apply_text(rig)}." if rig is not None and rig.action == "apply" else "")
        tell(self.notes, "\n".join(p.warnings) if p is not None and not p.error else "", "warning")
        affected = p.affected if p is not None else ()
        tell(self.affected_label, rm.affected_text(affected, _affected_subject(self._svc, affected)), "warning")
        if p is not None and p.error:
            tell(self.message, p.error, "danger")
        self.update_btn.setText(f"{target}로 바꾸기")
        self.update_btn.setEnabled(p is not None and not p.error)
        self.fit_window()

    def submit(self) -> bool:
        """[vN로 바꾸기]: 보인 버전으로 바꾼다. 거절되면(케이스가 쓰는 조건을 지우게 됨 등) 사유를 보이고 창을 닫지 않는다."""
        p = self.plan
        if p is None or p.error:
            return False
        try:
            result = self._svc.update(self.kind, self.method_id, rev=p.rev, rig_choice=self._choice)
            why = result.error
        except Exception as e:  # noqa: BLE001
            result, why = None, rm.error_text(e)
        if why:
            tell(self.message, f"바꾸지 않았습니다: {why}", "danger")
            return False
        self.updated = result
        self.accept()
        return True


__all__ = ["ChangeTable", "LOAD_COLUMNS", "L_ID", "L_LOADED", "L_ON", "L_ORIGIN", "L_REV", "L_SIDE", "L_TEST",
           "NOTHING_PICKED", "RecipeLoadDialog", "RecipeRegisterDialog", "RecipeUpdateDialog", "RigChoice",
           "WrapTable"]
