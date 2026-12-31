"""시편 라이브러리 창 3개(단계 40, 계약 docs/contracts/stage40-specimen-library.md §7). 표·고르기·등록의 틀은 시험 레시피 라이브러리와
같다(`library_dialogs.py`).

- `SpecimenLoadDialog` — 여러 개를 골라 불러온다: 시편 표(종류 거르기·버전·숨기기), 재료를 어떻게 넣는지, 초기값이 다를 때 고르기.
- `SpecimenRegisterDialog` — 저장된 PKG·시편을 등록한다: 있던 시편 갱신 또는 새 시편, 바뀐 값 비교.
- `SpecimenUpdateDialog` — 새 버전으로 바꾸기 전에 바뀌는 값과 다시 확정할 조합을 확인한다.

창은 서비스(`App.specimen_library`)만 부른다. `labels` = 값 이름표(`specimen_library_model.value_labels`). 결과는 `results`·`registered`·
`updated`(취소면 비어 있다).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QWidget

from ap_pkg_matfit.application.specimen_library import SpecimenPick
from ap_pkg_matfit.domain.specimen_library import KIND_KO, SIDE_KINDS, size_text
from ap_pkg_matfit.ui import recipe_library_model as rm
from ap_pkg_matfit.ui import specimen_library_model as sm
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.pages.library_dialogs import (L_ID, L_ON, TONE_COLORS, ChangeTable, ChoiceRow, FitDialog, LibraryLoadDialog,
                                                    LibraryRegisterDialog, WrapTable, button_row, dialog_layout, tell, title_label,
                                                    wrapped)

LOAD_COLUMNS = ("", "시편", "종류", "치수 [mm]", "재료", "버전", "구분", "프로젝트에 있음")
L_KIND, L_SIZE, L_MATERIALS, L_REV, L_ORIGIN, L_LOADED = range(2, 8)      # 앞의 두 칸 = L_ON·L_ID
LOAD_CAPS = {L_ON: 40, L_ID: 200, L_KIND: 100, L_SIZE: 260, L_MATERIALS: 140, L_REV: 76, L_ORIGIN: 110}
NOTHING_PICKED = "불러올 시편을 고르면 재료를 어떻게 넣는지 보입니다."


class MaterialChoice(ChoiceRow):
    """이 프로젝트에 같은 이름의 재료가 있고 초기값이 다를 때 고르기: [이 프로젝트 값 쓰기](기본) / [새 재료 이름으로 가져오기]."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__((
            (sm.KEEP, sm.KEEP_TEXT, "재료 이름을 함께 씁니다. 초기값은 이 프로젝트의 값 그대로입니다."),
            (sm.RENAME, sm.RENAME_TEXT, "값이 다른 재료를 emc_2처럼 새 이름으로 넣고 라이브러리의 초기값을 씁니다. 지금 있는 재료는 "
                                        "그대로입니다.")), parent)


class SpecimenLoadDialog(LibraryLoadDialog):
    """라이브러리에서 불러오기. `sides` = 시편 설계 탭의 쪽 (키, 이름), `side` = 처음 보일 쪽(그 종류만 보인다, "" = 모두)."""
    NAME = "시편"
    REV, ORIGIN, LOADED = L_REV, L_ORIGIN, L_LOADED

    def __init__(self, service: Any, labels: Mapping[str, rm.ValueLabel], sides: Sequence[tuple[str, str]] = (), side: str = "",
                 parent: QWidget | None = None) -> None:
        super().__init__(service, LOAD_COLUMNS, LOAD_CAPS, "이 종류의 시편이 라이브러리에 없습니다.", "숨긴 시편도 보기", parent)
        self._labels = labels
        self._kinds = {key: SIDE_KINDS[key] for key, _text in sides}
        self.side_combo = QComboBox()
        self.side_combo.addItem("모두", "")
        for key, text in sides:
            self.side_combo.addItem(text, key)
        self.side_combo.setCurrentIndex(max(0, self.side_combo.findData(side)))
        self.side_combo.setMinimumWidth(160)
        self.material_table = WrapTable(("고른 시편 · 재료", "재료 초기값"), NOTHING_PICKED)
        self.material_table.setMinimumHeight(100)
        lay = dialog_layout(self)
        lay.addWidget(title_label("라이브러리에서 불러오기"))
        lay.addWidget(wrapped("여러 개를 한 번에 고를 수 있습니다. 새 PKG나 시편으로 가져오며 지금 있는 것은 바꾸지 않습니다. 시험 레시피와 "
                              "하중은 들어 있지 않습니다.", muted=True))
        srow = QHBoxLayout()
        srow.addWidget(QLabel("종류"))
        srow.addWidget(self.side_combo)
        srow.addStretch(1)
        lay.addLayout(srow)
        lay.addWidget(self.table, 5)
        lay.addLayout(self.hide_row())
        lay.addWidget(self.material_table, 3)
        lay.addWidget(self.notes)
        lay.addWidget(self.message)
        lay.addLayout(self.button_row())
        self.side_combo.currentIndexChanged.connect(lambda _i: self.refresh())
        tell(self.message, "")
        self.start()

    def list_rows(self, include_hidden: bool) -> Sequence[Any]:
        """고른 쪽의 시편. 이미 고른 것은 다른 쪽이어도 남겨 보인다(보이지 않는 것을 불러오지 않게)."""
        kinds = self._kinds.get(self.side_combo.currentData() or "") or [k for ks in self._kinds.values() for k in ks]
        return [r for r in self._svc.specimens(None, include_hidden=include_hidden)
                if r.entry.kind in ("", *kinds) or r.entry.recipe_id in self._picked]

    def row_texts(self, row: Any) -> dict[int, str]:
        pkg = row.specimen.package if row.specimen is not None else None
        return {L_KIND: KIND_KO.get(row.entry.kind, row.entry.kind), L_SIZE: size_text(pkg) if pkg is not None else "",
                L_MATERIALS: sm.row_materials(row.specimen)}

    def set_side(self, side: str) -> None:
        """종류 거르기("" = 모두)."""
        self.side_combo.setCurrentIndex(self.side_combo.findData(side))

    def material_choice(self, recipe_id: str) -> MaterialChoice | None:
        """초기값이 다를 때 고르기 줄(다르지 않으면 None)."""
        return self._choice_widgets.get(recipe_id)

    def set_material_choice(self, recipe_id: str, choice: str) -> None:
        self._choice_widgets[recipe_id].radios[choice].setChecked(True)

    # ------------------------------------------------------------ 계획(쓰기 없음)
    def _plan(self, picks: Sequence[SpecimenPick]) -> dict[str, Any]:
        return {p.pick.recipe_id: p for p in self._svc.plan_load(picks)} if picks else {}

    def _pick(self, rid: str) -> SpecimenPick:
        return SpecimenPick(rid, self.rev_of(rid), self._choices.get(rid) == sm.RENAME)

    def show_plans(self) -> None:
        try:
            self.plans = self._plan([self._pick(i) for i in self._picked])
            as_is = self._plan([SpecimenPick(i, self.rev_of(i)) for i in self._picked]) if self._choices else self.plans
        except Exception as e:  # noqa: BLE001
            self.plans, as_is = {}, {}
            tell(self.message, rm.error_text(e), "danger")
        self.sync_choices([i for i, p in as_is.items() if any(x.action == "keep" for x in p.materials)], MaterialChoice,
                          lambda rid, row: row.show_choice(sm.choice_text(as_is[rid], self._labels), self._choices.get(rid, sm.KEEP)))
        lines = sm.material_lines(self.plans.values())
        self.material_table.fill([(x.target, x.result) for x in lines], [TONE_COLORS.get(x.tone, "") for x in lines])
        self.show_ready(sm.load_notes(self.plans.values()))

    def load_picked(self, ids: Sequence[str]) -> Sequence[Any]:
        return self._svc.load([self._pick(i) for i in ids])

    def summary(self, results: Sequence[Any]) -> str:
        return sm.load_summary(results)[0]


class SpecimenRegisterDialog(LibraryRegisterDialog):
    """저장된 PKG·시편을 라이브러리에 등록. `ref_id` = 지금 참조하는 라이브러리 시편(있으면 갱신이 기본)."""
    NAME, SHORT, ID_RULE = "시편", "시편", "영문 소문자·숫자·_·-, 21자 이내"

    def __init__(self, service: Any, labels: Mapping[str, rm.ValueLabel], package_id: str, ref_id: str = "", what: str = "시편",
                 parent: QWidget | None = None) -> None:
        self._svc = service
        self._labels = labels
        super().__init__(package_id, ref_id, f"{what} {package_id}: {sm.CONTENTS}", parent)

    def targets(self) -> Sequence[str]:
        return self._svc.register_targets(self.own_id)

    def make_plan(self, recipe_id: str, new: bool) -> Any:
        return self._svc.plan_register(self.own_id, recipe_id, new)

    def write(self, plan: Any, note: str) -> Any:
        return self._svc.register(self.own_id, plan.recipe_id, plan.is_new, plan.base_rev, note=note)

    def change_lines(self, changes: Sequence[Any]) -> Sequence[rm.ChangeLine]:
        return rm.change_lines(self._labels, changes)


class SpecimenUpdateDialog(FitDialog):
    """PKG·시편을 라이브러리 버전으로 바꾸기 전 확인: 바뀌는 값, 재료 초기값도 바꿀지, 다시 확정해야 하는 조합. `rev` None = 최신
    버전. 확인하면 `updated` = `LoadResult`."""

    def __init__(self, service: Any, labels: Mapping[str, rm.ValueLabel], package_id: str, rev: int | None = None, what: str = "시편",
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._svc = service
        self._labels = labels
        self.package_id = package_id
        self.what = what
        self.rev = rev
        self.plan: Any = None
        self.updated: Any = None
        self.setWindowTitle("라이브러리 새 버전으로 바꾸기")
        self.setMinimumWidth(560)
        self.resize(660, 440)
        self.title = title_label("")
        self.table = ChangeTable("")
        self.values_check = QCheckBox()                  # 재료 초기값은 이 프로젝트에서 맞춘 값일 수 있어 끈 채 시작한다
        self.values_check.setToolTip("끄면 치수와 재료 이름만 바꾸고 재료 초기값은 이 프로젝트의 값을 그대로 씁니다.")
        self.shared_label = wrapped()
        self.notes = wrapped()
        self.affected_label = wrapped()
        self.message = wrapped()
        self.cancel_btn = QPushButton("취소")
        self.update_btn = QPushButton("바꾸기")
        theme.set_role("primary", self.update_btn)
        lay = dialog_layout(self)
        lay.addWidget(self.title)
        lay.addWidget(wrapped(f"이 {what}의 값을 라이브러리 값으로 바꿉니다. ID·시험 레시피·하중은 그대로 둡니다.", muted=True))
        lay.addWidget(self.table, 1)
        for w in (self.values_check, self.shared_label, self.notes, self.affected_label, self.message):
            lay.addWidget(w)
        lay.addLayout(button_row(self.cancel_btn, self.update_btn))
        self.values_check.toggled.connect(lambda _on: self.replan())
        self.cancel_btn.clicked.connect(self.reject)
        self.update_btn.clicked.connect(lambda: self.submit())
        self.cancel_btn.setDefault(True)                 # 값을 덮어쓰는 확인이라 기본은 취소
        self.replan()

    def replan(self) -> None:
        """바뀌는 값·다시 확정할 조합을 다시 계산해 보인다(쓰기 없음)."""
        tell(self.message, "")
        with_values = self.values_check.isChecked()
        try:
            self.plan = self._svc.plan_update(self.package_id, self.rev, with_values)
        except Exception as e:  # noqa: BLE001
            self.plan = None
            tell(self.message, rm.error_text(e), "danger")
        p = self.plan
        ok = p is not None and not p.error
        target = f"v{p.rev}" if p is not None else "새 버전"
        self.title.setText(f"{self.package_id} — 라이브러리 {p.recipe_id} {target}로 바꾸기" if p is not None else self.package_id)
        self.table.show_changes(sm.update_lines(p, with_values, self._labels) if ok else (), "지금", target,
                                "치수와 재료 이름은 바뀌지 않습니다.")
        differ = len(p.material_changes) if ok else 0
        self.values_check.setText(f"재료 초기값도 바꾸기({differ}개 다름)")
        self.values_check.setVisible(differ > 0)
        tell(self.shared_label, sm.shared_text(p.shared) if ok and with_values else "", "warning")
        tell(self.notes, "\n".join(p.warnings) if ok else "", "warning")
        tell(self.affected_label, rm.affected_text(p.affected, self.what) if ok else "", "warning")
        if p is not None and p.error:
            tell(self.message, p.error, "danger")
        self.update_btn.setText(f"{target}로 바꾸기")
        self.update_btn.setEnabled(ok)
        self.fit_window()

    def submit(self) -> bool:
        """[vN로 바꾸기]: 보인 버전으로 바꾼다. 거절되면 사유를 보이고 창을 닫지 않는다."""
        p = self.plan
        if p is None or p.error:
            return False
        try:
            result = self._svc.update(self.package_id, p.rev, self.values_check.isChecked())
            why = result.error
        except Exception as e:  # noqa: BLE001
            result, why = None, rm.error_text(e)
        if why:
            tell(self.message, f"바꾸지 않았습니다: {why}", "danger")
            return False
        self.updated = result
        self.accept()
        return True


__all__ = ["LOAD_COLUMNS", "L_ID", "L_KIND", "L_LOADED", "L_MATERIALS", "L_ON", "L_ORIGIN", "L_REV", "L_SIZE", "MaterialChoice",
           "SpecimenLoadDialog", "SpecimenRegisterDialog", "SpecimenUpdateDialog"]
