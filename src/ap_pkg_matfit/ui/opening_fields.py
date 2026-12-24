"""판에 뚫은 구멍 하나의 입력 칸(`OpeningFields`, 계약 stage28-tape-impact §10): [원형 | 사각], 고른 모양의 치수, 위치 a·b.

고른 모양의 치수 칸만 보인다. 모양을 바꾸면 새 칸은 지금 크기에서 채운다(지름 = 가로·세로 가운데 작은 쪽, 가로 = 세로 = 지름).
손대지 않은 칸은 읽은 값을 그대로 돌려준다. 칸 이름 = `Opening`의 필드 이름이고, 값 검사 글은 쓰는 쪽이 `message`에 보인다.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractSpinBox, QButtonGroup, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QLabel, QSizePolicy, QToolButton, QWidget)

from ap_pkg_matfit.domain.opening import OFFSET_RANGE_MM, OPENING_SIZES, SIZE_RANGE_MM, Opening

SHAPES: tuple[tuple[str, str], ...] = (("circle", "원형"), ("rect", "사각"))
SIZE_LABELS = {"diameter_mm": "지름", "size_a_mm": "가로", "size_b_mm": "세로"}
OFFSET_LABELS = {"offset_a_mm": "위치 a", "offset_b_mm": "위치 b"}
DECIMALS = 3


class OpeningFields(QGroupBox):
    """`set_opening(구멍)`으로 채우고 `opening()`으로 읽는다. 사람이 고치면 `edited`(채우는 동안에는 내지 않는다)."""
    edited = Signal()

    def __init__(self, title: str, field_width: int, parent: QWidget | None = None) -> None:
        super().__init__(title, parent)
        self._loading = False
        self._orig = Opening("circle", 1.0)
        self.shape = "circle"                            # 고른 모양(치수 칸이 보이는 쪽)
        self._shown: dict[str, float] = {}               # 채운 뒤 칸에 보인 값(손대지 않음 판정)
        self.form = QFormLayout(self)
        self.form.setVerticalSpacing(4)
        self.form.setHorizontalSpacing(8)
        self.shape_buttons: dict[str, QToolButton] = {}
        group = QButtonGroup(self)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        for shape, text in SHAPES:
            b = QToolButton()
            b.setText(text)
            b.setCheckable(True)
            b.setProperty("role", "seg")
            b.setFocusPolicy(Qt.StrongFocus)              # 누르면 도식이 구멍 테두리를 강조한다
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.clicked.connect(lambda _c=False, s=shape: self._pick(s))
            group.addButton(b)
            row.addWidget(b)
            self.shape_buttons[shape] = b
        holder = QWidget()
        holder.setLayout(row)
        holder.setMaximumWidth(2 * field_width)
        self.form.addRow(holder)
        self.spins: dict[str, QDoubleSpinBox] = {}
        for labels, limits in ((SIZE_LABELS, SIZE_RANGE_MM), (OFFSET_LABELS, OFFSET_RANGE_MM)):
            for name, label in labels.items():
                sp = QDoubleSpinBox()
                sp.setDecimals(DECIMALS)
                sp.setRange(*limits)
                sp.setKeyboardTracking(False)
                sp.setFixedWidth(field_width)
                sp.valueChanged.connect(lambda _v: self._changed())
                self.form.addRow(label, sp)
                self.spins[name] = sp
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.message.setVisible(False)
        self.form.addRow(self.message)
        self.set_opening(self._orig)

    def set_opening(self, o: Opening) -> None:
        """저장된 구멍을 칸에 채운다(`edited` 없음)."""
        self._loading = True
        try:
            self._orig, self._shown, self.shape = o, {}, o.shape
            for name, sp in self.spins.items():
                v = getattr(o, name)
                if v is not None:
                    sp.setRange(min(sp.minimum(), v), max(sp.maximum(), v))      # 밖에서 넣은 값도 줄이지 않고 보인다
                    sp.setValue(v)
                    self._shown[name] = sp.value()
            self._sync_rows()
        finally:
            self._loading = False

    def opening(self) -> Opening:
        """화면의 구멍. 고른 모양이 쓰지 않는 치수는 비운다."""
        used = {name for name, _label in OPENING_SIZES[self.shape]}
        values = {name: self._value(name) if name in used or name in OFFSET_LABELS else None for name in self.spins}
        return Opening(self.shape, **values)  # type: ignore[arg-type]

    def key_of(self, widget: QWidget) -> str | None:
        """칸 → 필드 이름. 모양 단추는 `shape`."""
        if widget in self.shape_buttons.values():
            return "shape"
        return next((k for k, sp in self.spins.items() if sp is widget), None)

    def focus_key(self, name: str) -> QWidget | None:
        """그 칸에 초점을 준다. 반환 = 칸(없는 이름이면 None)."""
        w = self.shape_buttons[self.shape] if name == "shape" else self.spins.get(name)
        if w is not None:
            w.setFocus()
            if isinstance(w, QAbstractSpinBox):
                w.selectAll()
        return w

    # ---------------------------------------------------------------- 내부
    def _value(self, name: str) -> float:
        v = float(self.spins[name].value())
        return float(getattr(self._orig, name)) if v == self._shown.get(name) else v

    def _pick(self, shape: str) -> None:
        """모양을 바꿨다: 새 모양의 칸을 지금 크기에서 채운다(같은 단추를 다시 누르면 아무것도 하지 않는다)."""
        if shape == self.shape:
            return
        size = min(self._value(name) for name, _label in OPENING_SIZES[self.shape])
        self.shape = shape
        self._loading = True
        try:
            for name, _label in OPENING_SIZES[shape]:
                self.spins[name].setValue(size)
        finally:
            self._loading = False
        self._sync_rows()
        self._changed()

    def _sync_rows(self) -> None:
        self.shape_buttons[self.shape].setChecked(True)
        used = {name for name, _label in OPENING_SIZES[self.shape]}
        for name in SIZE_LABELS:
            self.form.setRowVisible(self.spins[name], name in used)

    def _changed(self) -> None:
        if not self._loading:
            self.edited.emit()


__all__ = ["OFFSET_LABELS", "SHAPES", "SIZE_LABELS", "OpeningFields"]
