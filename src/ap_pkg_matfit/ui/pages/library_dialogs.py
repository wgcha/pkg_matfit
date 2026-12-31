"""라이브러리 창(시험 레시피 단계 25, 시편 단계 39)이 같이 쓰는 부분: 표·줄·배치 도우미와 [불러오기]·[라이브러리에 등록] 창의 틀.

- `LibraryLoadDialog` — 여러 개를 골라 불러오는 창의 틀: 고르는 표(체크·버전·숨기기·줄 아래 고르기), 계획 다시 계산, 불러오기.
- `LibraryRegisterDialog` — 등록하는 창의 틀: 있던 것 갱신 또는 새 이름, 최신 버전과 비교, 등록.

무엇을 고르고 등록하는지(서비스 부르기·표의 칸·글)는 이어 받는 창이 정한다(`recipe_library_dialogs.py`·`specimen_library_dialogs.py`).
글은 `ui/recipe_library_model.py`. 고르기·확인 메서드가 공개라 시험은 `exec` 없이 창을 만들어 다룬다. 삭제 기능은 없다(숨기기만).
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QPushButton, QRadioButton, QStyledItemDelegate,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.ui import recipe_library_model as rm
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.combo_model import josa
from ap_pkg_matfit.ui.pages.test_panel import SHORT_ROLE, ElideCombo, FitTable, say

L_ON, L_ID = 0, 1                                        # 고르는 표의 첫 두 칸: 체크, 이름
NOTE_LINES = 4                                           # 안내 줄 수(나머지는 도구 설명)
TONE_COLORS = {"success": theme.SUCCESS, "warning": theme.WARNING, "danger": theme.DANGER}
CHOICE_BG, CHOICE_BORDER = "#FFFBEB", "#FDE68A"
ID_ROLE = Qt.UserRole                                    # 고르는 줄의 라이브러리 ID(고르기 줄은 비어 있다)


def table_item(text: str, tip: str = "", color: str = "") -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
    it.setToolTip(tip or text)
    if color:
        it.setForeground(QColor(color))
    return it


def wrapped(text: str = "", *, muted: bool = False) -> QLabel:
    lab = QLabel(text)
    lab.setWordWrap(True)
    if muted:
        theme.muted(lab)
    return lab


def tell(label: QLabel, text: str, tone: str = "neutral") -> None:
    """메시지·안내 줄: 글이 없으면 자리도 차지하지 않는다."""
    say(label, text, tone)
    label.setVisible(bool(text))


def title_label(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("cardTitle")
    return lab


def dialog_layout(dialog: QDialog) -> QVBoxLayout:
    lay = QVBoxLayout(dialog)
    lay.setContentsMargins(20, 16, 20, 16)
    lay.setSpacing(8)
    return lay


def button_row(*buttons: QPushButton) -> QHBoxLayout:
    """창 아래 오른쪽 단추 줄."""
    row = QHBoxLayout()
    row.addStretch(1)
    for b in buttons:
        row.addWidget(b)
    return row


class FitDialog(QDialog):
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
                it = table_item(text, "", colors[r] if colors and last else "")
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


class ChoiceRow(QFrame):
    """고르는 표의 한 줄 아래에 폭 전체로 들어가는 두 갈래 고르기: 사유 글 + 단추 둘(첫째가 기본). `changed` = 고른 값."""
    changed = Signal(str)

    def __init__(self, options: Sequence[tuple[str, str, str]], parent: QWidget | None = None) -> None:
        """options = 두 갈래의 (값, 글, 도구 설명)."""
        super().__init__(parent)
        self.setObjectName("libraryChoice")
        self.setStyleSheet(f"QFrame#libraryChoice {{ background:{CHOICE_BG}; border:1px solid {CHOICE_BORDER}; }}")
        self.reason = wrapped()
        self.radios: dict[str, QRadioButton] = {}
        self._group = QButtonGroup(self)
        row = QHBoxLayout()
        row.setSpacing(16)
        for value, text, tip in options:
            b = self.radios[value] = QRadioButton(text)
            b.setToolTip(tip)
            self._group.addButton(b)
            row.addWidget(b)
        row.addStretch(1)
        first, second = self.radios.values()
        first.setChecked(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 6, 12, 6)
        lay.setSpacing(4)
        lay.addWidget(self.reason)
        lay.addLayout(row)
        second.toggled.connect(lambda _on: self.changed.emit(self.choice()))

    def choice(self) -> str:
        return next(v for v, b in self.radios.items() if b.isChecked())

    def show_choice(self, reason: str, choice: str) -> None:
        """사유와 고른 값을 신호 없이 보인다."""
        self.reason.setText(reason)
        for b in self.radios.values():
            b.blockSignals(True)
        self.radios[choice].setChecked(True)
        for b in self.radios.values():
            b.blockSignals(False)


class PickTable(FitTable):
    """고르는 표: Space = 지금 줄 고르기, 줄 아래에 폭 전체 고르기 줄을 넣고 뺀다."""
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


# ---------------------------------------------------------------- 불러오기 창의 틀

class LibraryLoadDialog(FitDialog):
    """라이브러리에서 여러 개를 골라 불러오는 창의 틀. 확인하면 `results`에 결과(`LoadResult`)가 있다(취소면 빈 튜플).

    이어 받는 창은 표의 칸 번호(`REV`·`ORIGIN`·`LOADED`)와 이름(`NAME`)을 정하고, `list_rows`·`row_texts`·`show_plans`·`load_picked`·
    `summary`를 채운 뒤 배치가 끝나면 `start()`를 부른다."""
    NAME = ""                                            # 고르는 것의 이름(시험 레시피, 시편)
    REV = ORIGIN = LOADED = -1

    def __init__(self, service: Any, headers: Sequence[str], caps: Mapping[int, int], empty: str, hidden_text: str,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._svc = service
        self.results: tuple[Any, ...] = ()
        self.rows: dict[str, Any] = {}                   # 보이는 ID → 목록 줄(`RecipeRow`·`SpecimenRow`)
        self.plans: dict[str, Any] = {}                  # 고른 ID → LoadPlan
        self._picked: list[str] = []                     # 고른 ID(표 순서)
        self._revs: dict[str, int] = {}
        self._choices: dict[str, str] = {}               # 줄 아래 고르기에서 기본이 아닌 것을 고른 ID → 값
        self._choice_widgets: dict[str, Any] = {}
        self._filling = False
        self.setWindowTitle("라이브러리에서 불러오기")
        self.setMinimumWidth(720)                        # 높이 최솟값은 내용에 맞춘다(`fit_window`)
        self.resize(940, 680)
        self.table = PickTable(headers, empty)
        self.table.set_caps(dict(caps))
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)      # 고르기 줄은 다른 줄보다 높다
        self.table.setMinimumHeight(130)
        self.hide_btn = QPushButton("숨기기")
        self.hidden_check = QCheckBox(hidden_text)
        self.notes = wrapped(muted=True)
        self.message = wrapped()
        self.cancel_btn = QPushButton("취소")
        self.load_btn = QPushButton("불러오기 (0)")
        theme.set_role("primary", self.load_btn)
        self.load_btn.setDefault(True)

    def hide_row(self) -> QHBoxLayout:
        """표 아래 [숨기기]와 숨긴 것 보기."""
        row = QHBoxLayout()
        row.addWidget(self.hide_btn)
        row.addWidget(self.hidden_check)
        row.addStretch(1)
        return row

    def button_row(self) -> QHBoxLayout:
        """창 아래 [취소]·[불러오기]."""
        return button_row(self.cancel_btn, self.load_btn)

    def start(self) -> None:
        """배치가 끝난 뒤 한 번: 신호를 잇고 목록을 읽는다."""
        self.table.itemChanged.connect(self._item_changed)
        self.table.cellClicked.connect(self._cell_clicked)
        self.table.space_pressed.connect(self._toggle_row)
        self.table.currentCellChanged.connect(lambda *_a: self._sync_hide())
        self.hide_btn.clicked.connect(lambda: self.toggle_hidden())
        self.hidden_check.toggled.connect(lambda _on: self.refresh())
        self.cancel_btn.clicked.connect(self.reject)
        self.load_btn.clicked.connect(lambda: self.submit())
        self.refresh()

    # ------------------------------------------------------------ 이어 받는 창이 채우는 것
    def list_rows(self, include_hidden: bool) -> Sequence[Any]:
        """목록 줄(`entry`·`loaded`·`error`)."""
        raise NotImplementedError

    def row_texts(self, row: Any) -> dict[int, str]:
        """한 줄에서 이름·버전·구분·프로젝트에 있음을 뺀 칸 번호 → 글."""
        raise NotImplementedError

    def row_tip(self, row: Any) -> str:
        """이름 칸의 도구 설명."""
        return str(row.entry.recipe_id)

    def show_plans(self) -> None:
        """고른 것의 계획(`plans`)을 다시 계산해 보이고 `show_ready`로 끝낸다."""
        raise NotImplementedError

    def load_picked(self, ids: Sequence[str]) -> Sequence[Any]:
        """고른 것을 불러온다(결과 = `LoadResult`들)."""
        raise NotImplementedError

    def summary(self, results: Sequence[Any]) -> str:
        """하나도 불러오지 못했을 때의 메시지."""
        raise NotImplementedError

    def allow_load(self) -> bool:
        """불러오기 전에 더 물을 것이 있으면 묻는다(False = 그만둔다)."""
        return True

    # ------------------------------------------------------------ 목록·고르기
    def refresh(self, select: str = "") -> None:
        """목록을 다시 읽는다(고른 것·버전은 유지, 목록에서 사라진 것은 뺀다)."""
        keep = select or self.current_recipe()
        try:
            rows = self.list_rows(self.hidden_check.isChecked())
        except Exception as e:  # noqa: BLE001
            rows = ()
            tell(self.message, f"라이브러리를 읽지 못했습니다 — {rm.error_text(e)}", "danger")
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
        self.show_plans()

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
        texts = {**self.row_texts(row), L_ID: rid, self.REV: "", self.LOADED: ", ".join(row.loaded),
                 self.ORIGIN: rm.DAMAGED if err else rm.origin_text(e)}
        for col, text in texts.items():
            t.setItem(r, col, table_item(text, err, theme.DANGER if err and col == self.ORIGIN else color))
        if err:
            return
        t.item(r, L_ID).setToolTip(self.row_tip(row))
        latest = e.versions[-1]
        if len(e.versions) == 1:
            t.item(r, self.REV).setText(f"v{latest.rev}")
            t.item(r, self.REV).setToolTip(rm.version_text(latest))
        else:
            cb = ElideCombo()
            for v in reversed(e.versions):
                cb.addItem(rm.version_text(v), v.rev)
                cb.setItemData(cb.count() - 1, f"v{v.rev}", SHORT_ROLE)
            cb.setCurrentIndex(max(0, cb.findData(self._revs.get(rid, latest.rev))))
            cb.view().setMinimumWidth(cb.view().sizeHintForColumn(0) + 24)
            cb.sync_tip()
            cb.currentIndexChanged.connect(lambda _i, i=rid, c=cb: self._rev_changed(i, c.currentData()))
            t.setCellWidget(r, self.REV, cb)
        self._paint_row(r, rid)

    def _paint_row(self, r: int, rid: str) -> None:
        """고른 줄은 옅은 파란 바탕."""
        on = rid in self._picked
        for c in range(self.table.columnCount()):
            it = self.table.item(r, c)
            if it is not None:
                it.setData(Qt.BackgroundRole, QColor(theme.ACCENT_SOFT) if on else None)

    def recipe_ids(self) -> list[str]:
        """보이는 ID(표 순서)."""
        return list(self.rows)

    def current_recipe(self) -> str:
        """지금 줄의 ID([숨기기]가 쓰는 줄)."""
        return self.table.recipe_at(self.table.currentRow())

    def select_recipe(self, recipe_id: str) -> None:
        r = self.table.row_of(recipe_id)
        if r >= 0:
            self.table.setCurrentCell(r, L_ID)

    def set_picked(self, recipe_id: str, on: bool = True) -> None:
        """고르거나 뺀다(읽을 수 없는 항목은 고를 수 없다)."""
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
        w = self.table.cellWidget(r, self.REV) if r >= 0 else None
        return w if isinstance(w, QComboBox) else None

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
        if col not in (L_ON, self.REV):                  # 이름을 눌러도 고른다(체크 칸은 표가 바꾼다)
            self._toggle_row(row)

    def _toggle_row(self, row: int) -> None:
        rid = self.table.recipe_at(row)
        if rid:
            self.set_picked(rid, rid not in self._picked)

    def _rev_changed(self, rid: str, rev: int) -> None:
        self._revs[rid] = int(rev)
        if rid in self._picked:
            self.replan()

    def _sync_hide(self) -> None:
        row = self.rows.get(self.current_recipe())
        self.hide_btn.setText("다시 보이기" if row is not None and row.entry.hidden else "숨기기")
        self.hide_btn.setEnabled(row is not None and not self._error(row))
        self.hide_btn.setToolTip(f"고른 줄의 {josa(self.NAME, '을/를')} 목록에서 숨깁니다(지우지 않습니다). "
                                 f"'{self.hidden_check.text()}'를 켜면 다시 보입니다.")

    def toggle_hidden(self) -> bool:
        """[숨기기]·[다시 보이기]: 지금 줄을 목록에서 숨기거나 다시 보인다."""
        rid = self.current_recipe()
        row = self.rows.get(rid)
        if row is None:
            return False
        hide = not row.entry.hidden
        try:
            self._svc.set_hidden(rid, hide)
        except Exception as e:  # noqa: BLE001
            tell(self.message, rm.error_text(e), "danger")
            return False
        tell(self.message, f"{rid}: {'목록에서 숨겼습니다' if hide else '다시 보입니다'}.", "success")
        self.refresh()
        return True

    def replan(self) -> None:
        """고른 것이 바뀔 때: 계획을 다시 계산해 보인다(앞 메시지는 지운다)."""
        if not self._filling:
            tell(self.message, "")
            self.show_plans()

    def rev_of(self, recipe_id: str) -> int:
        """고른 버전(고르지 않았으면 최신)."""
        return int(self._revs.get(recipe_id, self.rows[recipe_id].entry.versions[-1].rev))

    def loadable(self) -> list[str]:
        """불러올 수 있는 고른 것(계획에 막히는 사유가 있는 것은 빠진다)."""
        return [i for i in self._picked if i in self.plans and not self.plans[i].error]

    def show_ready(self, notes: Sequence[str]) -> None:
        """안내 줄(`NOTE_LINES`까지, 나머지는 도구 설명)과 [불러오기 (n)]를 지금 계획으로."""
        more = [f"그 밖에 {len(notes) - NOTE_LINES}개"] if len(notes) > NOTE_LINES else []
        tell(self.notes, "\n".join([*notes[:NOTE_LINES], *more]))
        self.notes.setToolTip("\n".join(notes))
        n = len(self.loadable())
        self.load_btn.setText(f"불러오기 ({n})")
        self.load_btn.setEnabled(n > 0)
        self.fit_window()

    def sync_choices(self, ids: Sequence[str], make: Callable[[], ChoiceRow], show: Callable[[str, Any], None]) -> None:
        """고르기가 필요한 줄(`ids`) 아래에 고르기 줄을 넣고, 필요 없어진 줄은 뺀다. show = 그 줄에 글과 고른 값을 보이기."""
        added: ChoiceRow | None = None
        self._filling = True
        try:
            for rid in [i for i in self._choice_widgets if i not in ids]:
                self.table.remove_below(self._choice_widgets.pop(rid))
                self._choices.pop(rid, None)
            for rid in ids:
                w = self._choice_widgets.get(rid)
                if w is None:
                    w = self._choice_widgets[rid] = make()
                    w.changed.connect(lambda choice, i=rid: self._choice_changed(i, choice))
                    self.table.insert_below(rid, w)
                    added = w
                show(rid, w)
            self.table.fit_choice_rows()
            if added is not None:                        # 새로 생긴 고르기 줄은 스크롤 밖에 두지 않는다
                self.table.show_below(added)
        finally:
            self._filling = False

    def _choice_changed(self, rid: str, choice: str) -> None:
        if choice == next(iter(self._choice_widgets[rid].radios)):       # 첫째 = 기본
            self._choices.pop(rid, None)
        else:
            self._choices[rid] = choice
        self.replan()

    # ------------------------------------------------------------ 불러오기
    def submit(self) -> bool:
        """[불러오기]: 하나라도 되면 창을 닫는다(실패 사유는 결과에)."""
        ids = self.loadable()
        if not ids or not self.allow_load():
            return False
        try:
            results = tuple(self.load_picked(ids))
        except Exception as e:  # noqa: BLE001
            tell(self.message, rm.error_text(e), "danger")
            return False
        if all(r.error for r in results):
            self.replan()
            tell(self.message, self.summary(results), "danger")
            return False
        self.results = results
        self.accept()
        return True


# ---------------------------------------------------------------- 등록 창의 틀

class LibraryRegisterDialog(FitDialog):
    """지금 것(`own_id`)을 라이브러리에 등록하는 창의 틀. `ref_id` = 지금 참조하는 라이브러리 항목(있으면 갱신이 기본). 확인하면
    `registered` = 등록·연결한 버전(`LibraryVersion`), `recipe_id` = 그 항목, `linked` = 새 버전 없이 연결만 했는지.

    이어 받는 창은 이름(`NAME`·`SHORT`·`ID_RULE`)을 정하고 `targets`·`make_plan`·`write`·`change_lines`를 채운다."""
    NAME = ""                                            # 등록하는 것의 이름(시험 레시피, 시편)
    SHORT = ""                                           # 짧은 이름([새 레시피로 등록])
    ID_RULE = ""

    def __init__(self, own_id: str, ref_id: str, hint: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.own_id = own_id
        self.plan: Any = None
        self.registered: Any = None
        self.recipe_id = ""
        self.linked = False
        self.setWindowTitle("라이브러리에 등록")
        self.setMinimumWidth(560)
        self.resize(660, 480)
        try:
            targets = tuple(self.targets())
            error = ""
        except Exception as e:  # noqa: BLE001
            targets, error = (), rm.error_text(e)

        self.update_radio = QRadioButton()
        self.target_combo = QComboBox()
        for t in targets:
            self.target_combo.addItem(t, t)
        self.target_combo.setVisible(len(targets) > 1)
        self.update_note = wrapped()
        self.new_radio = QRadioButton(f"새 {josa(self.SHORT, '으로/로')} 등록")
        self.id_edit = QLineEdit()
        self.id_edit.setPlaceholderText("새 이름")
        self.id_edit.setToolTip(self.ID_RULE)
        self.id_edit.setMinimumWidth(200)
        self._group = QButtonGroup(self)
        for b in (self.update_radio, self.new_radio):
            self._group.addButton(b)
        self.table = ChangeTable("")
        self.notes = wrapped()
        self.note_edit = QLineEdit()
        self.note_edit.setPlaceholderText("메모(선택) — 무엇을 왜 바꿨는지")
        self.note_edit.setMaxLength(200)
        self.message = wrapped()
        self.cancel_btn = QPushButton("취소")
        self.register_btn = QPushButton("등록")
        theme.set_role("primary", self.register_btn)
        self.register_btn.setDefault(True)

        lay = dialog_layout(self)
        lay.addWidget(title_label("라이브러리에 등록"))
        lay.addWidget(wrapped(hint, muted=True))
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
        lay.addLayout(button_row(self.cancel_btn, self.register_btn))

        for w in (self.update_radio, self.target_combo, self.update_note):
            w.setEnabled(bool(targets))
        if ref_id in targets:
            self.target_combo.setCurrentIndex(self.target_combo.findData(ref_id))
        has_ref = bool(ref_id) and ref_id in targets
        (self.update_radio if has_ref else self.new_radio).setChecked(True)
        if not has_ref and own_id not in targets:
            self.id_edit.setText(own_id)
        self.update_radio.toggled.connect(lambda _on: self.replan())
        self.target_combo.currentIndexChanged.connect(lambda _i: self._target_picked())
        self.id_edit.textEdited.connect(lambda _t: self.set_new(self.id_edit.text()))
        self.cancel_btn.clicked.connect(self.reject)
        self.register_btn.clicked.connect(lambda: self.submit())
        self.replan()
        if error:
            tell(self.message, error, "danger")

    # ------------------------------------------------------------ 이어 받는 창이 채우는 것
    def targets(self) -> Sequence[str]:
        """갱신할 수 있는 라이브러리 항목."""
        raise NotImplementedError

    def make_plan(self, recipe_id: str, new: bool) -> Any:
        """등록 계획(`RegisterPlan`, 쓰기 없음)."""
        raise NotImplementedError

    def write(self, plan: Any, note: str) -> Any:
        """등록한다(반환 = `LibraryVersion`)."""
        raise NotImplementedError

    def change_lines(self, changes: Sequence[Any]) -> Sequence[rm.ChangeLine]:
        """바뀐 값의 표시 줄."""
        raise NotImplementedError

    # ------------------------------------------------------------ 고르기(공개)
    @property
    def is_new(self) -> bool:
        return self.new_radio.isChecked()

    def set_update(self, recipe_id: str = "") -> None:
        """있던 것 갱신(recipe_id를 주면 그것)."""
        if recipe_id:
            self.target_combo.setCurrentIndex(self.target_combo.findData(recipe_id))
        self.update_radio.setChecked(True)

    def set_new(self, recipe_id: str) -> None:
        """새 이름으로 등록."""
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
        tell(self.message, "")
        rid = self.target()
        if rid:
            try:
                self.plan = self.make_plan(rid, self.is_new)
            except Exception as e:  # noqa: BLE001
                tell(self.message, rm.error_text(e), "danger")
        p = self.plan
        self._show_target(p)
        same = p is not None and p.same and not p.is_new
        lines = self.change_lines(p.changes) if p is not None and not self.is_new else ()
        base = f"v{p.base_rev}" if p is not None and p.base_rev is not None else "라이브러리"
        self.table.show_changes(lines, base, "지금", f"새 {josa(self.SHORT, '이라/라')} 비교할 버전이 없습니다. 지금 값이 v1이 됩니다."
                                if self.is_new else f"{base}과 값이 같습니다." if same else "바뀐 값이 없습니다.")
        tell(self.notes, "\n".join(p.notes) if p is not None else "", "warning")
        if p is not None and p.error:
            tell(self.message, p.error, "danger")
        elif same:
            tell(self.message, f"새 버전을 만들지 않고 {rid} {base}에 연결합니다.")
        self.register_btn.setText("이 버전에 연결" if same else "등록")
        self.register_btn.setEnabled(p is not None and not p.error)
        self.fit_window()

    def _show_target(self, p: Any) -> None:
        many = self.target_combo.count() > 1
        rid = str(self.target_combo.currentData() or "")
        self.update_radio.setText("갱신" if many or not rid else f"{rid} 갱신")
        if not rid:
            text = f"(라이브러리에 갱신할 {josa(self.NAME, '이/가')} 없습니다)"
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
            self.registered = self.write(p, self.note_edit.text().strip())
        except Exception as e:  # noqa: BLE001
            self.replan()
            tell(self.message, rm.register_error_text(e), "danger")
            return False
        self.recipe_id = p.recipe_id
        self.linked = bool(p.same and not p.is_new)
        self.accept()
        return True


__all__ = ["ChangeTable", "ChoiceRow", "FitDialog", "ID_ROLE", "L_ID", "L_ON", "LibraryLoadDialog", "LibraryRegisterDialog", "PickTable",
           "TONE_COLORS", "WrapTable", "button_row", "dialog_layout", "table_item", "tell", "title_label", "wrapped"]
