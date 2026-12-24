"""시험 레시피 라이브러리 창 3개(단계 25, 계약 docs/contracts/stage25-recipe-library.md §8).

- `RecipeLoadDialog` — 라이브러리에서 여러 개를 골라 불러온다: 레시피 표(버전·구분·숨기기), 시험기, 적용 PKG, 치수 검사,
  시험기 설정이 다를 때 고르기. 고른 것이 바뀔 때만 계획(`plan_load`, 쓰기 없음)을 다시 계산한다.
- `RecipeRegisterDialog` — 지금 시험 레시피를 라이브러리에 등록한다: 있던 레시피 갱신 또는 새 레시피, 바뀐 값 비교.
- `RecipeUpdateDialog` — 지금 시험 레시피 값을 라이브러리의 다른 버전으로 바꾸기 전에 바뀌는 값·재확정할 조합을 확인한다.

창은 서비스(`App.recipe_library`, 계약 §7)만 부르고 시험 종류를 모른다. 글과 값 이름은 `ui/recipe_library_model.py`. 고르기·확인
`subject` = 시험 대상을 부르는 말(기본 "PKG", 테이프는 "시편"). 메서드가 공개라 시험은 `exec` 없이 창을 만들어 다룬다. 결과는
`results`·`registered`·`updated`(취소면 비어 있다). 삭제 기능은 없다(숨기기만).
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QPushButton,
                               QRadioButton, QStyledItemDelegate, QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.recipe_library import LoadPick
from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS
from ap_pkg_matfit.ui import recipe_library_model as rm
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.combo_model import josa
from ap_pkg_matfit.ui.pages.test_panel import SHORT_ROLE, ElideCombo, FitTable, ask, say

LOAD_COLUMNS = ("", "시험 레시피", "시험", "방향", "버전", "구분", "프로젝트에 있음")
L_ON, L_ID, L_TEST, L_SIDE, L_REV, L_ORIGIN, L_LOADED = range(7)
LOAD_CAPS = {L_ON: 40, L_ID: 260, L_TEST: 170, L_SIDE: 80, L_REV: 76, L_ORIGIN: 140}
NOTHING_PICKED = "불러올 시험 레시피를 고르면 치수 검사가 보입니다."
RIG_HINT = "기본 레시피에만 씁니다. 갱신·등록한 레시피는 저장된 시험기를 씁니다."
NOTE_LINES = 4                                            # 안내 줄 수(나머지는 도구 설명)
PKG_ROW = 36                                              # 적용 PKG 칸 한 줄 높이
TONE_COLORS = {"success": theme.SUCCESS, "warning": theme.WARNING, "danger": theme.DANGER}
CHOICE_BG, CHOICE_BORDER = "#FFFBEB", "#FDE68A"
ID_ROLE = Qt.UserRole                                    # 레시피 줄의 ID(고르기 줄은 비어 있다)


def _item(text: str, tip: str = "", color: str = "") -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
    it.setToolTip(tip or text)
    if color:
        it.setForeground(QColor(color))
    return it


def _wrapped(text: str = "", *, muted: bool = False) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    if muted:
        theme.muted(lab)
    return lab


def _tell(label: QLabel, text: str, tone: str = "neutral") -> None:
    """메시지·안내 줄: 글이 없으면 자리도 차지하지 않는다."""
    say(label, text, tone)
    label.setVisible(bool(text))


def _title(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("cardTitle")
    return lab


def _dialog_layout(dialog: QDialog) -> QVBoxLayout:
    lay = QVBoxLayout(dialog)
    lay.setContentsMargins(20, 16, 20, 16)
    lay.setSpacing(8)
    return lay


class _FitDialog(QDialog):
    """높이 최솟값을 지금 폭에서 다 보이는 높이로 맞추는 창(안내·줄바꿈이 늘어도 칸이 겹치지 않게). 내용이 바뀌면
    `fit_window`를 부른다."""

    def fit_window(self) -> None:
        lay = self.layout()
        if lay is not None:
            self.setMinimumHeight(lay.totalMinimumHeightForWidth(self.width()))

    def resizeEvent(self, event: QEvent) -> None:  # noqa: N802 (Qt 이름)
        super().resizeEvent(event)
        self.fit_window()


class WrapTable(theme.Table):
    """마지막 열의 긴 글을 줄바꿈해 다 보이는 읽기 전용 표(치수 검사 사유·바뀐 값). 행 높이는 내용과 폭에 맞춘다."""

    def __init__(self, headers: Sequence[str], placeholder: str) -> None:
        super().__init__(headers, placeholder)
        self.setWordWrap(True)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setFocusPolicy(Qt.NoFocus)
        self.verticalHeader().setMinimumSectionSize(28)
        self.horizontalHeader().sectionResized.connect(lambda *_a: self._queue_heights())     # 열 폭이 정해진 뒤 높이를
        self._heights_queued = False

    def fill(self, rows: Sequence[Sequence[str]], colors: Sequence[str] = ()) -> None:
        """행을 채운다. colors = 행마다 마지막 열 글자색("" = 기본색)."""
        self.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, text in enumerate(row):
                last = c == len(row) - 1
                it = _item(text, "", colors[r] if colors and last else "")
                it.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                self.setItem(r, c, it)
        self._queue_heights()

    def texts(self) -> list[tuple[str, ...]]:
        """보이는 글(행마다)."""
        return [tuple(self.item(r, c).text() for c in range(self.columnCount())) for r in range(self.rowCount())]

    def _queue_heights(self) -> None:
        if not self._heights_queued:
            self._heights_queued = True
            QTimer.singleShot(0, self, self._fit_heights)

    def _fit_heights(self) -> None:
        self._heights_queued = False
        self.resizeRowsToContents()

    def resizeEvent(self, event: QEvent) -> None:  # noqa: N802 (Qt 이름)
        super().resizeEvent(event)
        self._queue_heights()


class ChangeTable(WrapTable):
    """바뀐 값 표(값 · 앞 · 뒤). 값은 숫자여도 왼쪽 맞춤(글과 섞여 있어 같은 자리에서 읽힌다)."""

    def __init__(self, placeholder: str) -> None:
        super().__init__(("바뀐 값", "앞", "뒤"), placeholder)
        self.setMinimumHeight(120)
        self.setItemDelegate(QStyledItemDelegate(self))      # 테마 표의 숫자 오른쪽 맞춤을 쓰지 않는다
        self.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)      # 앞·뒤 값은 같은 폭
        self.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)

    def show_changes(self, lines: Sequence[rm.ChangeLine], old: str, new: str, empty: str = "") -> None:
        self.setHorizontalHeaderLabels(["바뀐 값", old, new])
        self.placeholder = empty or self.placeholder
        self.fill([(x.label, x.old, x.new) for x in lines])
        self.viewport().update()


def _applies_name(subject: str) -> str:
    """적용 대상을 고르는 칸과 하위 탭의 이름."""
    return "적용 PKG" if subject == "PKG" else f"대상 {subject}"


def _affected_subject(service: Any, affected: Sequence[str]) -> str:
    """다시 확정해야 하는 조합의 대상 이름(PKG·시편)."""
    if not affected:
        return "PKG"
    return rm.affected_subject(affected, {p for k in service.kinds() if RECIPE_LINKS.require(k).noun != "PKG"
                                          for p in service.packages(k)})


class RigChoice(QFrame):
    """시험기 설정이 다를 때 고르기: [새 시험기로 추가](기본) / [지금 시험기 설정 바꾸기 — PKG별 시험 모델 n개 다시 확정]. 두 창이 같이
    쓴다. 바꾸기를 고르면 시험기 설정이 함께 바뀌는 다른 시험 레시피와 다시 확정해야 하는 조합을 이름으로 보인다."""
    changed = Signal(str)                                # "add" | "replace"

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("rigChoice")
        self.setStyleSheet(f"QFrame#rigChoice {{ background:{CHOICE_BG}; border:1px solid {CHOICE_BORDER}; }}")
        self.reason = _wrapped()
        self.add_radio = QRadioButton(rm.ADD_RIG)
        self.replace_radio = QRadioButton(rm.replace_rig(()))
        self.add_radio.setToolTip("같은 시험기를 새 이름으로 이 프로젝트에 하나 더 두고 레시피 설정을 씁니다. 지금 시험기와 그 "
                                  "시험기를 쓰는 시험 레시피는 그대로입니다.")
        self.replace_radio.setToolTip("지금 시험기의 파트 역할·장착·측정 설정을 레시피 값으로 바꿉니다. 그 시험기를 쓰는 다른 시험 "
                                      "레시피는 다시 확정해야 합니다.")
        self.add_radio.setChecked(True)
        self._group = QButtonGroup(self)
        for b in (self.add_radio, self.replace_radio):
            self._group.addButton(b)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 6, 12, 6)
        lay.setSpacing(4)
        lay.addWidget(self.reason)
        row = QHBoxLayout()
        row.setSpacing(16)
        row.addWidget(self.add_radio)
        row.addWidget(self.replace_radio)
        row.addStretch(1)
        lay.addLayout(row)
        self.replace_radio.toggled.connect(lambda _on: self.changed.emit(self.choice()))

    def choice(self) -> str:
        return "replace" if self.replace_radio.isChecked() else "add"

    def show_match(self, match: Any, affected: Sequence[str], choice: str, shared: Sequence[str] = (),
                   subject: str = "PKG") -> None:
        """match = `RigMatch`(conflict), affected = 설정을 바꾸면 재확정이 필요해지는 조합(subject = 그 대상의 이름), shared =
        고른 대로 하면 시험기 설정이 함께 바뀌는 다른 시험 레시피(계획의 `shared`)."""
        more = (rm.shared_text(shared), rm.affected_text(affected, subject)) if choice == "replace" else ()
        self.reason.setText("\n".join([rm.rig_diff_text(match), *filter(None, more)]))
        self.replace_radio.setText(rm.replace_rig(affected, subject))
        for b in (self.add_radio, self.replace_radio):
            b.blockSignals(True)
        (self.replace_radio if choice == "replace" else self.add_radio).setChecked(True)
        for b in (self.add_radio, self.replace_radio):
            b.blockSignals(False)


class _PickTable(FitTable):
    """레시피 표: Space = 지금 줄 고르기, 줄 아래에 폭 전체 고르기 줄을 넣고 뺀다."""
    space_pressed = Signal(int)

    def keyPressEvent(self, event: Any) -> None:  # noqa: N802 (Qt 이름)
        if event.key() == Qt.Key_Space and self.currentRow() >= 0:
            self.space_pressed.emit(self.currentRow())
            event.accept()
            return
        super().keyPressEvent(event)

    def recipe_at(self, row: int) -> str:
        it = self.item(row, L_ON) if row >= 0 else None
        return str(it.data(ID_ROLE) or "") if it is not None else ""

    def row_of(self, recipe_id: str) -> int:
        return next((r for r in range(self.rowCount()) if self.recipe_at(r) == recipe_id), -1)

    def insert_below(self, recipe_id: str, widget: QWidget) -> None:
        r = self.row_of(recipe_id) + 1
        self.insertRow(r)
        blank = QTableWidgetItem("")
        blank.setFlags(Qt.NoItemFlags)
        self.setItem(r, 0, blank)
        self.setSpan(r, 0, 1, self.columnCount())
        self.setCellWidget(r, 0, widget)

    def show_below(self, widget: QWidget) -> None:
        """고르기 줄이 보이게 스크롤한다(줄 높이가 정해진 뒤)."""
        def scroll() -> None:
            r = next((i for i in range(self.rowCount()) if self.cellWidget(i, 0) is widget), -1)
            if r >= 0:
                self.updateGeometries()                  # 새 줄 높이만큼 스크롤 범위를 먼저 늘린다
                self.scrollTo(self.model().index(r, 0))
        QTimer.singleShot(0, self, scroll)

    def remove_below(self, widget: QWidget) -> None:
        r = next((i for i in range(self.rowCount()) if self.cellWidget(i, 0) is widget), -1)
        if r >= 0:
            self.setSpan(r, 0, 1, 1)
            self.removeRow(r)

    def resizeEvent(self, event: QEvent) -> None:  # noqa: N802 (Qt 이름)
        super().resizeEvent(event)
        self.fit_choice_rows()

    def fit_choice_rows(self) -> None:
        for r in range(self.rowCount()):
            w = self.cellWidget(r, 0)
            if w is not None:
                width = self.viewport().width()
                self.setRowHeight(r, max(w.heightForWidth(width), w.minimumSizeHint().height()))


# ---------------------------------------------------------------- 불러오기

class RecipeLoadDialog(_FitDialog):
    """라이브러리에서 불러오기. `rigs` = 시험기 콤보 항목 [(ID, 글)](시험기를 쓰지 않는 시험은 비운다), `rig_id` = 처음 고를
    시험기(시험기 탭에서 고른 것). 확인하면 `results`에 결과(`LoadResult`)가 있다(취소면 빈 튜플)."""

    def __init__(self, service: Any, kind: str, rigs: Sequence[tuple[str, str]] = (), rig_id: str = "",
                 subject: str = "PKG", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._svc = service
        self.kind = kind
        self.subject = subject
        self.applies_name = _applies_name(subject)
        self.results: tuple[Any, ...] = ()
        self.rows: dict[str, Any] = {}                   # 보이는 레시피 ID → RecipeRow
        self.plans: dict[str, Any] = {}                  # 고른 레시피 ID → LoadPlan
        self._picked: list[str] = []                     # 고른 ID(표 순서)
        self._revs: dict[str, int] = {}
        self._choices: dict[str, str] = {}               # 시험기 설정 고르기("replace"만 남긴다)
        self._replace_affected: dict[str, tuple[str, ...]] = {}
        self._choice_widgets: dict[str, RigChoice] = {}
        self._filling = False
        self.confirm: Callable[[str], bool] = lambda text: ask(self, "시험기 설정 바꾸기", text)
        self.setWindowTitle("라이브러리에서 불러오기")
        self.setMinimumWidth(720)                        # 높이 최솟값은 내용에 맞춘다(`fit_window`)
        self.resize(940, 680)

        self.table = _PickTable(LOAD_COLUMNS, "라이브러리에 시험 레시피가 없습니다.")
        self.table.set_caps(LOAD_CAPS)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)      # 고르기 줄은 다른 줄보다 높다
        self.table.setMinimumHeight(130)
        self.hide_btn = QPushButton("숨기기")
        self.hidden_check = QCheckBox("숨긴 레시피도 보기")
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
        rl.addWidget(_wrapped(RIG_HINT, muted=True), 1)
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
        self.notes = _wrapped(muted=True)
        self.message = _wrapped()
        self.cancel_btn = QPushButton("취소")
        self.load_btn = QPushButton("불러오기 (0)")
        theme.set_role("primary", self.load_btn)
        self.load_btn.setDefault(True)

        lay = _dialog_layout(self)
        lay.addWidget(_title("라이브러리에서 불러오기"))
        lay.addWidget(_wrapped(f"여러 개를 한 번에 고를 수 있습니다. {subject} 형상과 하중은 들어 있지 않습니다. 새 시험 "
                               "레시피로 가져오며 지금 있는 시험 레시피는 바꾸지 않습니다.", muted=True))
        lay.addWidget(self.table, 3)
        row = QHBoxLayout()
        row.addWidget(self.hide_btn)
        row.addWidget(self.hidden_check)
        row.addStretch(1)
        lay.addLayout(row)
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
        brow = QHBoxLayout()
        brow.addStretch(1)
        brow.addWidget(self.cancel_btn)
        brow.addWidget(self.load_btn)
        lay.addLayout(brow)

        self.table.itemChanged.connect(self._item_changed)
        self.table.cellClicked.connect(self._cell_clicked)
        self.table.space_pressed.connect(self._toggle_row)
        self.table.currentCellChanged.connect(lambda *_a: self._sync_hide())
        self.hide_btn.clicked.connect(lambda: self.toggle_hidden())
        self.hidden_check.toggled.connect(lambda _on: self.refresh())
        self.rig_combo.currentIndexChanged.connect(lambda _i: self.replan())
        self.package_list.itemChanged.connect(lambda _it: self.replan())
        self.cancel_btn.clicked.connect(self.reject)
        self.load_btn.clicked.connect(lambda: self.submit())
        _tell(self.message, "")
        self._fill_packages()
        self.refresh()

    # ------------------------------------------------------------ 채우기
    def _fill_packages(self) -> None:
        try:
            ids = self._svc.packages(self.kind)
        except Exception as e:  # noqa: BLE001
            ids = ()
            _tell(self.message, rm.error_text(e), "danger")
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

    def refresh(self, select: str = "") -> None:
        """레시피 목록을 다시 읽는다(고른 것·버전은 유지, 목록에서 사라진 것은 뺀다)."""
        keep = select or self.current_recipe()
        try:
            rows = self._svc.recipes(self.kind, include_hidden=self.hidden_check.isChecked())
        except Exception as e:  # noqa: BLE001
            rows = ()
            _tell(self.message, f"라이브러리를 읽지 못했습니다 — {rm.error_text(e)}", "danger")
        self.rows = {r.entry.recipe_id: r for r in rows}
        self._picked = [i for i, r in self.rows.items() if i in self._picked and not self._error(r)]
        self._choice_widgets = {}
        self._filling = True
        try:
            t = self.table
            t.clearSpans()
            t.setRowCount(0)
            t.setRowCount(len(self.rows))
            for r, (rid, row) in enumerate(self.rows.items()):
                self._fill_row(r, rid, row)
        finally:
            self._filling = False
        r = self.table.row_of(keep) if keep else -1
        if r >= 0:
            self.table.setCurrentCell(r, L_ID)
        self._sync_hide()
        self._show_plans()

    @staticmethod
    def _error(row: Any) -> str:
        return str(row.error or row.entry.error or "")

    def _fill_row(self, r: int, rid: str, row: Any) -> None:
        t, e, err = self.table, row.entry, self._error(row)
        chk = QTableWidgetItem("")
        chk.setData(ID_ROLE, rid)
        chk.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled | (Qt.NoItemFlags if err else Qt.ItemIsUserCheckable))
        if not err:
            chk.setCheckState(Qt.Checked if rid in self._picked else Qt.Unchecked)
        t.setItem(r, L_ON, chk)
        color = theme.TEXT_FAINT if err else ""
        loaded = ", ".join(row.loaded)
        for col, text in ((L_ID, rid), (L_TEST, row.test), (L_SIDE, row.side), (L_REV, ""),
                          (L_ORIGIN, rm.DAMAGED if err else rm.origin_text(e)), (L_LOADED, loaded)):
            t.setItem(r, col, _item(text, err, theme.DANGER if err and col == L_ORIGIN else color))
        if row.rig_id and not err:
            t.item(r, L_ID).setToolTip(f"{rid}\n시험기 {row.rig_id}")
        if err:
            return
        latest = e.versions[-1]
        if len(e.versions) == 1:
            t.item(r, L_REV).setText(f"v{latest.rev}")
            t.item(r, L_REV).setToolTip(rm.version_text(latest))
        else:
            cb = ElideCombo()
            for v in reversed(e.versions):
                cb.addItem(rm.version_text(v), v.rev)
                cb.setItemData(cb.count() - 1, f"v{v.rev}", SHORT_ROLE)
            cb.setCurrentIndex(max(0, cb.findData(self._revs.get(rid, latest.rev))))
            cb.view().setMinimumWidth(cb.view().sizeHintForColumn(0) + 24)
            cb.sync_tip()
            cb.currentIndexChanged.connect(lambda _i, i=rid, c=cb: self._rev_changed(i, c.currentData()))
            t.setCellWidget(r, L_REV, cb)
        self._paint_row(r, rid)

    def _paint_row(self, r: int, rid: str) -> None:
        """고른 줄은 옅은 파란 바탕."""
        on = rid in self._picked
        for c in range(self.table.columnCount()):
            it = self.table.item(r, c)
            if it is not None:
                it.setData(Qt.BackgroundRole, QColor(theme.ACCENT_SOFT) if on else None)

    # ------------------------------------------------------------ 고르기(공개)
    def recipe_ids(self) -> list[str]:
        """보이는 레시피 ID(표 순서)."""
        return list(self.rows)

    def current_recipe(self) -> str:
        """지금 줄의 레시피 ID([숨기기]가 쓰는 줄)."""
        return self.table.recipe_at(self.table.currentRow())

    def select_recipe(self, recipe_id: str) -> None:
        r = self.table.row_of(recipe_id)
        if r >= 0:
            self.table.setCurrentCell(r, L_ID)

    def set_picked(self, recipe_id: str, on: bool = True) -> None:
        """레시피를 고르거나 뺀다(읽을 수 없는 항목은 고를 수 없다)."""
        r = self.table.row_of(recipe_id)
        it = self.table.item(r, L_ON) if r >= 0 else None
        if it is not None and it.flags() & Qt.ItemIsUserCheckable:
            it.setCheckState(Qt.Checked if on else Qt.Unchecked)

    def picked(self) -> list[str]:
        return list(self._picked)

    def set_rev(self, recipe_id: str, rev: int) -> None:
        cb = self.version_combo(recipe_id)
        if cb is not None:
            cb.setCurrentIndex(cb.findData(rev))

    def version_combo(self, recipe_id: str) -> QComboBox | None:
        """버전 콤보(버전이 하나면 None)."""
        r = self.table.row_of(recipe_id)
        w = self.table.cellWidget(r, L_REV) if r >= 0 else None
        return w if isinstance(w, QComboBox) else None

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
            (w.replace_radio if choice == "replace" else w.add_radio).setChecked(True)

    # ------------------------------------------------------------ 신호
    def _item_changed(self, it: QTableWidgetItem) -> None:
        if self._filling or it.column() != L_ON:
            return
        rid = str(it.data(ID_ROLE) or "")
        on = it.checkState() == Qt.Checked
        if not rid or on == (rid in self._picked):
            return
        picked = {*self._picked, rid} if on else {i for i in self._picked if i != rid}
        self._picked = [i for i in self.rows if i in picked]
        self._filling = True
        try:
            self._paint_row(it.row(), rid)
        finally:
            self._filling = False
        self.replan()

    def _cell_clicked(self, row: int, col: int) -> None:
        if col not in (L_ON, L_REV):                     # 이름을 눌러도 고른다(체크 칸은 표가 바꾼다)
            self._toggle_row(row)

    def _toggle_row(self, row: int) -> None:
        rid = self.table.recipe_at(row)
        if rid:
            self.set_picked(rid, rid not in self._picked)

    def _rev_changed(self, rid: str, rev: int) -> None:
        self._revs[rid] = int(rev)
        if rid in self._picked:
            self.replan()

    def _choice_changed(self, rid: str, choice: str) -> None:
        if choice == "replace":
            self._choices[rid] = choice
        else:
            self._choices.pop(rid, None)
        self.replan()

    # ------------------------------------------------------------ 숨기기
    def _sync_hide(self) -> None:
        row = self.rows.get(self.current_recipe())
        self.hide_btn.setText("다시 보이기" if row is not None and row.entry.hidden else "숨기기")
        self.hide_btn.setEnabled(row is not None and not self._error(row))
        self.hide_btn.setToolTip("고른 줄의 시험 레시피를 목록에서 숨깁니다(지우지 않습니다). '숨긴 레시피도 보기'를 켜면 다시 "
                                 "보입니다.")

    def toggle_hidden(self) -> bool:
        """[숨기기]·[다시 보이기]: 지금 줄의 레시피를 목록에서 숨기거나 다시 보인다."""
        rid = self.current_recipe()
        row = self.rows.get(rid)
        if row is None:
            return False
        hide = not row.entry.hidden
        try:
            self._svc.set_hidden(rid, hide)
        except Exception as e:  # noqa: BLE001
            _tell(self.message, rm.error_text(e), "danger")
            return False
        _tell(self.message, f"{rid}: {'목록에서 숨겼습니다' if hide else '다시 보입니다'}.", "success")
        self.refresh()
        return True

    # ------------------------------------------------------------ 계획(쓰기 없음)
    def _pick(self, rid: str, choice: str = "") -> LoadPick:
        rev = self._revs.get(rid, self.rows[rid].entry.versions[-1].rev)
        return LoadPick(rid, rev=rev, rig_choice=choice or self._choices.get(rid, "add"))  # type: ignore[arg-type]

    def _plan(self, picks: Sequence[LoadPick]) -> dict[str, Any]:
        plans = self._svc.plan_load(self.kind, picks, self.packages(), rig_id=self.rig_id()) if picks else ()
        return {p.pick.recipe_id: p for p in plans}

    def replan(self) -> None:
        """고른 것이 바뀔 때: 치수 검사·시험기 설정·새 이름을 다시 계산해 보인다(앞 메시지는 지운다)."""
        if not self._filling:
            _tell(self.message, "")
            self._show_plans()

    def _show_plans(self) -> None:
        picks = [self._pick(i) for i in self._picked]
        try:
            self.plans = self._plan(picks)
            clash = [i for i, p in self.plans.items() if p.rig is not None and p.rig.action == "conflict"]
            other = [i for i in clash if self._choices.get(i) != "replace"]
            alt = self._plan([self._pick(i, "replace" if i in other else "") for i in self._picked]) if other else {}
        except Exception as e:  # noqa: BLE001
            self.plans, clash, alt = {}, [], {}
            _tell(self.message, rm.error_text(e), "danger")
        self._replace_affected = {i: tuple((alt.get(i) or self.plans[i]).affected) for i in clash}
        self._sync_choices(clash)
        lines = rm.check_lines(self.plans.values(), self.subject)
        self.check_table.fill([(x.target, x.result) for x in lines], [TONE_COLORS.get(x.tone, "") for x in lines])
        notes = self._notes()
        more = [f"그 밖에 {len(notes) - NOTE_LINES}개"] if len(notes) > NOTE_LINES else []
        _tell(self.notes, "\n".join([*notes[:NOTE_LINES], *more]))
        self.notes.setToolTip("\n".join(notes))
        self.rig_combo.setEnabled(not self._picked or any(self._uses_rig(i) for i in self._picked))
        n = len(self.loadable())
        self.load_btn.setText(f"불러오기 ({n})")
        self.load_btn.setEnabled(n > 0)
        self.fit_window()

    def _uses_rig(self, rid: str) -> bool:
        """고른 버전이 기본 레시피라 시험기 콤보를 쓴다."""
        rev = self._pick(rid).rev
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

    def _sync_choices(self, clash: Sequence[str]) -> None:
        """시험기 설정이 부딪히는 레시피 줄 아래에 고르기 줄을 넣고, 부딪히지 않게 된 줄은 뺀다."""
        added: RigChoice | None = None
        self._filling = True
        try:
            for rid in [i for i in self._choice_widgets if i not in clash]:
                self.table.remove_below(self._choice_widgets.pop(rid))
                self._choices.pop(rid, None)
            for rid in clash:
                w = self._choice_widgets.get(rid)
                if w is None:
                    w = self._choice_widgets[rid] = RigChoice()
                    w.changed.connect(lambda choice, i=rid: self._choice_changed(i, choice))
                    self.table.insert_below(rid, w)
                    added = w
                affected = self._replace_affected.get(rid, ())
                w.show_match(self.plans[rid].rig, affected, self._choices.get(rid, "add"), self.plans[rid].shared,
                             _affected_subject(self._svc, affected))
            self.table.fit_choice_rows()
            if added is not None:                        # 새로 생긴 고르기 줄은 스크롤 밖에 두지 않는다
                self.table.show_below(added)
        finally:
            self._filling = False

    def loadable(self) -> list[str]:
        """불러올 수 있는 고른 레시피(시험기 없음 등으로 막힌 것은 빠진다)."""
        return [i for i in self._picked if i in self.plans and not self.plans[i].error]

    # ------------------------------------------------------------ 불러오기
    def affected(self) -> tuple[str, ...]:
        """지금 고른 대로 불러오면 다시 확정해야 하는 조합."""
        return tuple(dict.fromkeys(c for i in self.loadable() for c in self.plans[i].affected))

    def submit(self) -> bool:
        """[불러오기]: 확정한 조합이 재확정 필요가 되면 한 번 더 묻고 불러온다. 하나라도 되면 창을 닫는다(실패 사유는 결과에)."""
        ids = self.loadable()
        if not ids:
            return False
        affected = self.affected()
        subject = _affected_subject(self._svc, affected)
        if affected and not self.confirm(f"시험기 설정을 바꾸면 확정한 {subject}별 시험 모델을 다시 확정해야 합니다.\n\n"
                                         f"{rm.affected_text(affected, subject)}\n\n바꾸고 불러올까요?"):
            return False
        try:
            results = tuple(self._svc.load(self.kind, [self._pick(i) for i in ids], self.packages(),
                                           rig_id=self.rig_id()))
        except Exception as e:  # noqa: BLE001
            _tell(self.message, rm.error_text(e), "danger")
            return False
        if not any(not r.error for r in results):
            self.replan()
            _tell(self.message, rm.load_summary(results)[0], "danger")
            return False
        self.results = results
        self.accept()
        return True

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

class RecipeRegisterDialog(_FitDialog):
    """지금 시험 레시피를 라이브러리에 등록. `ref_id` = 지금 참조하는 라이브러리 레시피(있으면 갱신이 기본). 확인하면
    `registered` = 등록·연결한 버전(`LibraryVersion`), `recipe_id` = 그 레시피, `linked` = 새 버전 없이 연결만 했는지."""

    def __init__(self, service: Any, kind: str, method_id: str, ref_id: str = "",
                 parent: QWidget | None = None, subject: str = "PKG") -> None:
        super().__init__(parent)
        self._svc = service
        self.kind = kind
        self.method_id = method_id
        self.plan: Any = None
        self.registered: Any = None
        self.recipe_id = ""
        self.linked = False
        self.setWindowTitle("라이브러리에 등록")
        self.setMinimumWidth(560)
        self.resize(660, 480)
        try:
            targets = tuple(service.register_targets(kind, method_id))
            error = ""
        except Exception as e:  # noqa: BLE001
            targets, error = (), rm.error_text(e)

        self.update_radio = QRadioButton()
        self.target_combo = QComboBox()
        for t in targets:
            self.target_combo.addItem(t, t)
        self.target_combo.setVisible(len(targets) > 1)
        self.update_note = _wrapped()
        self.new_radio = QRadioButton("새 레시피로 등록")
        self.id_edit = QLineEdit()
        self.id_edit.setPlaceholderText("새 이름")
        self.id_edit.setToolTip("영문 소문자·숫자·_·-, 40자 이내")
        self.id_edit.setMinimumWidth(200)
        self._group = QButtonGroup(self)
        for b in (self.update_radio, self.new_radio):
            self._group.addButton(b)
        self.table = ChangeTable("")
        self.notes = _wrapped()
        self.note_edit = QLineEdit()
        self.note_edit.setPlaceholderText("메모(선택) — 무엇을 왜 바꿨는지")
        self.note_edit.setMaxLength(200)
        self.message = _wrapped()
        self.cancel_btn = QPushButton("취소")
        self.register_btn = QPushButton("등록")
        theme.set_role("primary", self.register_btn)
        self.register_btn.setDefault(True)

        lay = _dialog_layout(self)
        lay.addWidget(_title("라이브러리에 등록"))
        lay.addWidget(_wrapped(f"시험 레시피 {method_id}의 조건을 라이브러리에 넣습니다. {subject} 형상과 하중은 넣지 않습니다.",
                               muted=True))
        urow = QHBoxLayout()
        urow.setSpacing(6)
        urow.addWidget(self.update_radio)
        urow.addWidget(self.target_combo)
        urow.addWidget(self.update_note, 1)
        lay.addLayout(urow)
        nrow = QHBoxLayout()
        nrow.setSpacing(6)
        nrow.addWidget(self.new_radio)
        nrow.addWidget(self.id_edit)
        nrow.addStretch(1)
        lay.addLayout(nrow)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.notes)
        lay.addWidget(self.note_edit)
        lay.addWidget(self.message)
        brow = QHBoxLayout()
        brow.addStretch(1)
        brow.addWidget(self.cancel_btn)
        brow.addWidget(self.register_btn)
        lay.addLayout(brow)

        for w in (self.update_radio, self.target_combo, self.update_note):
            w.setEnabled(bool(targets))
        if ref_id in targets:
            self.target_combo.setCurrentIndex(self.target_combo.findData(ref_id))
        has_ref = bool(ref_id) and ref_id in targets
        (self.update_radio if has_ref else self.new_radio).setChecked(True)
        if not has_ref and method_id not in targets:
            self.id_edit.setText(method_id)
        self.update_radio.toggled.connect(lambda _on: self.replan())
        self.target_combo.currentIndexChanged.connect(lambda _i: self._target_picked())
        self.id_edit.textEdited.connect(lambda _t: self.set_new(self.id_edit.text()))
        self.cancel_btn.clicked.connect(self.reject)
        self.register_btn.clicked.connect(lambda: self.submit())
        self.replan()
        if error:
            _tell(self.message, error, "danger")

    # ------------------------------------------------------------ 고르기(공개)
    @property
    def is_new(self) -> bool:
        return self.new_radio.isChecked()

    def set_update(self, recipe_id: str = "") -> None:
        """있던 레시피 갱신(recipe_id를 주면 그 레시피)."""
        if recipe_id:
            self.target_combo.setCurrentIndex(self.target_combo.findData(recipe_id))
        self.update_radio.setChecked(True)

    def set_new(self, recipe_id: str) -> None:
        """새 레시피로 등록(ID)."""
        if self.id_edit.text() != recipe_id:
            self.id_edit.setText(recipe_id)
        self.new_radio.setChecked(True)
        self.replan()

    def _target_picked(self) -> None:
        self.update_radio.setChecked(True)
        self.replan()

    def target(self) -> str:
        return self.id_edit.text().strip() if self.is_new else str(self.target_combo.currentData() or "")

    # ------------------------------------------------------------ 비교(쓰기 없음)
    def replan(self) -> None:
        """고른 등록 방법으로 비교를 다시 계산해 보인다."""
        self.plan = None
        _tell(self.message, "")
        rid = self.target()
        if rid:
            try:
                self.plan = self._svc.plan_register(self.kind, self.method_id, rid, self.is_new)
            except Exception as e:  # noqa: BLE001
                _tell(self.message, rm.error_text(e), "danger")
        p = self.plan
        self._show_target(p)
        same = p is not None and p.same and not p.is_new
        lines = rm.change_lines(self.kind, p.changes) if p is not None and not self.is_new else ()
        base = f"v{p.base_rev}" if p is not None and p.base_rev is not None else "라이브러리"
        self.table.show_changes(lines, base, "지금", "새 레시피라 비교할 버전이 없습니다. 지금 값이 v1이 됩니다."
                                if self.is_new else f"{base}과 값이 같습니다." if same else "바뀐 값이 없습니다.")
        _tell(self.notes, "\n".join(p.notes) if p is not None else "", "warning")
        if p is not None and p.error:
            _tell(self.message, p.error, "danger")
        elif same:
            _tell(self.message, f"새 버전을 만들지 않고 {rid} {base}에 연결합니다.")
        self.register_btn.setText("이 버전에 연결" if same else "등록")
        self.register_btn.setEnabled(p is not None and not p.error)
        self.fit_window()

    def _show_target(self, p: Any) -> None:
        many = self.target_combo.count() > 1
        rid = str(self.target_combo.currentData() or "")
        self.update_radio.setText("갱신" if many or not rid else f"{rid} 갱신")
        if not rid:
            text = "(라이브러리에 갱신할 시험 레시피가 없습니다)"
        elif p is None or p.is_new or self.is_new:
            text = ""
        elif p.same:
            text = f"(v{p.base_rev}과 같음)"
        else:
            text = f"(v{p.base_rev} → v{p.next_rev}, v{p.base_rev}는 이력에 남음)"
        self.update_note.setText(text)

    # ------------------------------------------------------------ 등록
    def submit(self) -> bool:
        """[등록]·[이 버전에 연결]. 그 사이 다른 곳에서 새 버전이 등록됐으면 창을 닫지 않고 비교를 다시 계산해 보인다."""
        p = self.plan
        if p is None or p.error:
            return False
        try:
            self.registered = self._svc.register(self.kind, self.method_id, p.recipe_id, p.is_new, p.base_rev,
                                                 note=self.note_edit.text().strip())
        except Exception as e:  # noqa: BLE001
            self.replan()
            _tell(self.message, rm.register_error_text(e), "danger")
            return False
        self.recipe_id = p.recipe_id
        self.linked = bool(p.same and not p.is_new)
        self.accept()
        return True


# ---------------------------------------------------------------- 새 버전으로 바꾸기

class RecipeUpdateDialog(_FitDialog):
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
        self.title = _title("")
        self.table = ChangeTable("")
        self.rig_choice = RigChoice()
        self.rig_note = _wrapped(muted=True)
        self.notes = _wrapped()                          # 시험기 원본·메쉬 설정이 등록 때와 다르다는 안내
        self.affected_label = _wrapped()
        self.message = _wrapped()
        self.cancel_btn = QPushButton("취소")
        self.update_btn = QPushButton("바꾸기")
        theme.set_role("primary", self.update_btn)
        lay = _dialog_layout(self)
        lay.addWidget(self.title)
        lay.addWidget(_wrapped(f"이 시험 레시피의 값을 라이브러리 값으로 바꿉니다. 이름·{_applies_name(subject)}·하중은 그대로 둡니다.",
                               muted=True))
        lay.addWidget(self.table, 1)
        lay.addWidget(self.rig_choice)
        lay.addWidget(self.rig_note)
        lay.addWidget(self.notes)
        lay.addWidget(self.affected_label)
        lay.addWidget(self.message)
        brow = QHBoxLayout()
        brow.addStretch(1)
        brow.addWidget(self.cancel_btn)
        brow.addWidget(self.update_btn)
        lay.addLayout(brow)
        self.rig_choice.changed.connect(self._choice_changed)
        self.cancel_btn.clicked.connect(self.reject)
        self.update_btn.clicked.connect(lambda: self.submit())
        self.cancel_btn.setDefault(True)                 # 값을 덮어쓰는 확인이라 기본은 취소
        self.replan()

    def set_rig_choice(self, choice: str) -> None:
        """시험기 설정이 다를 때: "add"(새 시험기로 추가) | "replace"(지금 시험기 설정 바꾸기)."""
        r = self.rig_choice
        (r.replace_radio if choice == "replace" else r.add_radio).setChecked(True)

    def _choice_changed(self, choice: str) -> None:
        self._choice = choice
        self.replan()

    def replan(self) -> None:
        """바뀌는 값·재확정할 조합을 다시 계산해 보인다(쓰기 없음)."""
        _tell(self.message, "")
        alt: Any = None
        try:
            self.plan = self._svc.plan_update(self.kind, self.method_id, rev=self.rev, rig_choice=self._choice)
            rig = self.plan.rig
            clash = rig is not None and rig.action == "conflict"
            if clash and self._choice != "replace":      # 바꾸면 몇 개를 다시 확정해야 하는지 미리 보인다
                alt = self._svc.plan_update(self.kind, self.method_id, rev=self.rev, rig_choice="replace")
        except Exception as e:  # noqa: BLE001
            self.plan, rig, clash = None, None, False
            _tell(self.message, rm.error_text(e), "danger")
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
        _tell(self.rig_note, f"{rm.rig_apply_text(rig)}." if rig is not None and rig.action == "apply" else "")
        _tell(self.notes, "\n".join(p.warnings) if p is not None and not p.error else "", "warning")
        affected = p.affected if p is not None else ()
        _tell(self.affected_label, rm.affected_text(affected, _affected_subject(self._svc, affected)), "warning")
        if p is not None and p.error:
            _tell(self.message, p.error, "danger")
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
            _tell(self.message, f"바꾸지 않았습니다: {why}", "danger")
            return False
        self.updated = result
        self.accept()
        return True


__all__ = ["ChangeTable", "LOAD_COLUMNS", "L_ID", "L_LOADED", "L_ON", "L_ORIGIN", "L_REV", "L_SIDE", "L_TEST",
           "NOTHING_PICKED", "RecipeLoadDialog", "RecipeRegisterDialog", "RecipeUpdateDialog", "RigChoice",
           "WrapTable"]
