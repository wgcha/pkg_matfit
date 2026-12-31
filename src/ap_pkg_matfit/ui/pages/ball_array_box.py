"""층 표 아래의 '솔더 볼 배열' 칸(계약 docs/contracts/ball-array.md §6): 맨 아래 층을 볼 하나 = 요소 하나로 만든다.

켜면 볼 지름·볼 간격과 마스킹 표가 나온다. 마스킹 = PKG 밑면에서 볼을 놓지 않을 직사각형이고, 남은 곳에 등간격으로 볼을 놓는다.
값 검사는 `validate_package`가 하고, 이 칸은 넘겨받은 결과를 보이기만 한다(`show_state`).
"""
from __future__ import annotations

import re
from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ap_pkg_matfit.domain.ball_array import MAX_MASKS, BallArray, BallMask, BallPlan
from ap_pkg_matfit.domain.errors import Issue
from ap_pkg_matfit.ui import theme

CHECK_TEXT = "맨 아래 층을 솔더 볼 배열로"
CHECK_TIP = ("켜면 층 1의 두께 안에 볼을 하나씩 만듭니다(볼 하나 = 요소 하나, 부피가 같은 사각 기둥). 볼 윗면은 위 층 밑면에 TIED로 "
             "묶습니다. 재료는 솔더 본래 값을 씁니다. 볼을 만들지 않고 층 하나로 두려면 끄고 재료 모델 '볼층 등가(방향별)'를 고르세요.")
DIAMETER_TIP = "붙이기 전 볼의 지름입니다. 눌려도 부피는 같습니다. 붙은 뒤 높이는 층 1의 두께입니다."
PITCH_TIP = "이웃한 볼 가운데끼리의 거리입니다. 가로와 세로가 같고, PKG 가운데에 맞춰 들어가는 만큼 놓습니다."
MASK_HINT = "마스킹 = 밑면에서 볼을 놓지 않을 직사각형. 남은 곳이 볼 영역이고, 마스킹에 걸친 볼은 뺍니다."
COLUMNS = ("마스킹", "길이 [mm]", "폭 [mm]", "가운데 x [mm]", "가운데 y [mm]")
FIELDS = ("length_mm", "width_mm", "offset_x_mm", "offset_y_mm")
_MASK_PATH = re.compile(r"^package\.balls\.masks\[(\d+)\]\.(\w+)$")
_ROW_H, _MAX_ROWS = 32, 5


def _num(text: str) -> float:
    try:
        return float(text.replace("−", "-"))
    except ValueError:
        return float("nan")


class BallArrayBox(QWidget):
    changed = Signal()               # 사람이 켜고 끄거나 값을 고침(load 중에는 내지 않음)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._base = (0.0, 0.0)          # PKG 길이·폭: 새 마스킹의 처음 크기
        self._quiet = False
        self.check = QCheckBox(CHECK_TEXT)
        self.check.setToolTip(CHECK_TIP)
        self.summary = QLabel("")
        theme.muted(self.summary)
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(self.check)
        head.addWidget(self.summary, 1)
        self.diameter = self._spin(DIAMETER_TIP)
        self.pitch = self._spin(PITCH_TIP)
        sizes = QHBoxLayout()
        sizes.setSpacing(8)
        for text, sp in (("볼 지름 [mm]", self.diameter), ("볼 간격 [mm]", self.pitch)):
            sizes.addWidget(QLabel(text))
            sizes.addWidget(sp)
        self.add_btn = QPushButton("+ 마스킹")
        self.add_btn.setToolTip(MASK_HINT)
        self.del_btn = QPushButton("고른 마스킹 삭제")
        sizes.addStretch(1)
        sizes.addWidget(self.add_btn)
        sizes.addWidget(self.del_btn)
        self.hint = QLabel(MASK_HINT)
        self.hint.setWordWrap(True)
        theme.muted(self.hint)
        self.table = theme.Table(list(COLUMNS), "")
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                   | QAbstractItemView.AnyKeyPressed)
        self.table.verticalHeader().setDefaultSectionSize(_ROW_H)
        self.error = QLabel("")
        self.error.setWordWrap(True)
        theme.set_tone(self.error, "danger")
        self.body = QWidget()
        bl = QVBoxLayout(self.body)
        bl.setContentsMargins(22, 0, 0, 0)
        bl.setSpacing(6)
        bl.addLayout(sizes)
        bl.addWidget(self.hint)
        bl.addWidget(self.table)
        bl.addWidget(self.error)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        lay.addLayout(head)
        lay.addWidget(self.body)
        self.check.toggled.connect(self._changed)
        self.diameter.valueChanged.connect(self._changed)
        self.pitch.valueChanged.connect(self._changed)
        self.table.itemChanged.connect(self._changed)
        self.table.itemSelectionChanged.connect(self._sync)
        self.add_btn.clicked.connect(lambda: self.add_mask())
        self.del_btn.clicked.connect(self.delete_selected)
        self._sync()

    @staticmethod
    def _spin(tip: str) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setDecimals(4)
        sp.setRange(0.0, 100.0)
        sp.setSingleStep(0.01)
        sp.setKeyboardTracking(False)
        sp.setToolTip(tip)
        sp.setMaximumWidth(110)
        return sp

    # ---------------------------------------------------------- 값
    def load(self, balls: BallArray | None) -> None:
        self._quiet = True
        try:
            self.check.setChecked(balls is not None)
            self.diameter.setValue(balls.diameter_mm if balls is not None else 0.0)
            self.pitch.setValue(balls.pitch_mm if balls is not None else 0.0)
            self.table.setRowCount(0)
            for m in balls.masks if balls is not None else ():
                self._append(m)
        finally:
            self._quiet = False
        self._sync()

    def value(self) -> BallArray | None:
        if not self.check.isChecked():
            return None
        return BallArray(float(self.diameter.value()), float(self.pitch.value()), self.masks())

    def masks(self) -> tuple[BallMask, ...]:
        def cell(r: int, c: int) -> float:
            it = self.table.item(r, c)
            return _num(it.text()) if it is not None else float("nan")
        return tuple(BallMask(*(cell(r, c) for c in range(1, 5))) for r in range(self.table.rowCount()))

    def set_base(self, length: float, width: float) -> None:
        self._base = (length, width)

    def _append(self, m: BallMask) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        no = QTableWidgetItem(str(r + 1))
        no.setFlags(no.flags() & ~Qt.ItemIsEditable)
        self.table.setItem(r, 0, no)
        for c, name in enumerate(FIELDS, 1):
            self.table.setItem(r, c, QTableWidgetItem(f"{getattr(m, name):.10g}"))

    def add_mask(self, mask: BallMask | None = None) -> None:
        """마스킹 한 줄을 더한다. 처음 값 = 밑면 가운데, PKG 길이·폭의 1/3."""
        if self.table.rowCount() >= MAX_MASKS:
            return
        self._quiet = True
        try:
            self._append(mask or BallMask(*(float(f"{v / 3:.2g}") for v in self._base)))
        finally:
            self._quiet = False
        self.table.selectRow(self.table.rowCount() - 1)
        self._changed()

    def delete_selected(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        if not rows:
            return
        self._quiet = True
        try:
            for r in rows:
                self.table.removeRow(r)
            for r in range(self.table.rowCount()):
                self.table.item(r, 0).setText(str(r + 1))
        finally:
            self._quiet = False
        self._changed()

    def _changed(self, *_a: object) -> None:
        if self._quiet:
            return
        self._sync()
        self.changed.emit()

    # ---------------------------------------------------------- 표시
    def _sync(self) -> None:
        on, n = self.check.isChecked(), self.table.rowCount()
        self.body.setVisible(on)
        self.summary.setVisible(on)
        self.table.setVisible(n > 0)
        self.hint.setVisible(n > 0)
        self.del_btn.setVisible(n > 0)
        self.del_btn.setEnabled(bool(self.table.selectedIndexes()))
        self.add_btn.setEnabled(n < MAX_MASKS)
        self.table.setFixedHeight(self.table.horizontalHeader().sizeHint().height() + _ROW_H * min(n, _MAX_ROWS) + 4)

    def show_state(self, issues: Sequence[Issue], plan: BallPlan | None) -> None:
        """검사 결과(볼 배열 것만 고른다)와 놓인 볼 수."""
        mine = [i for i in issues if i.path.startswith("package.balls") or i.path == "package.layers[0].material_model"]
        bad = {(int(m[1]), FIELDS.index(m[2]) + 1): i.message for i in mine
               if (m := _MASK_PATH.match(i.path)) and m[2] in FIELDS}
        self.table.blockSignals(True)
        try:
            for r in range(self.table.rowCount()):
                for c in range(1, 5):
                    it, msg = self.table.item(r, c), bad.get((r, c))
                    it.setData(Qt.BackgroundRole, QColor(theme.FAIL_BG) if msg else None)
                    it.setData(Qt.ForegroundRole, QColor(theme.FAIL_FG) if msg else None)
                    it.setData(theme.FAIL_ROLE, True if msg else None)
                    it.setToolTip(msg or "")
        finally:
            self.table.blockSignals(False)
        self.error.setText("\n".join(dict.fromkeys(i.message for i in mine)))
        self.error.setVisible(bool(mine))
        text = ""
        if plan is not None:
            whole = plan.nu * plan.nv
            text = f"볼 {plan.count:,}개({plan.nu} × {plan.nv}" + (f"에서 {whole - plan.count:,}개 뺌)" if plan.masks else ")")
            text += f" · 한 변 {plan.side_mm:.3g} mm 사각 기둥"
        self.summary.setText(text)


__all__ = ["CHECK_TEXT", "BallArrayBox"]
