"""'지그↔시편 마찰' 묶음(단계 18 D2, 두 시험 지그·치수 탭 공용): 정적 μs · 동적 μd(비우면 = μs) · 감쇠 DC + 칸 아래 경고·오류.

값은 시험 레시피(방법) 속성이고 기본은 0 · 비움 · 0이다. 저장은 각 시험의 지그 칸 저장 흐름이 한다(굽힘 = 케이스 지그 칸,
`ProjectService.set_friction`; 소형충격 = 초안 `chit.contacts`). 검사 글은 `domain.friction.friction_issues` 그대로다.
DC 칸은 μd가 μs와 다를 때만 켠다(LS-DYNA μ = FD + (FS − FD)·e^(−DC·|v|): μd = μs면 DC는 쓰이지 않는다).
"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtGui import QValidator
from PySide6.QtWidgets import QDoubleSpinBox, QFormLayout, QGroupBox, QLabel, QWidget

from ap_pkg_matfit.domain.friction import friction_issues
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.pages.test_panel import FIELD_WIDTH

TITLE = "지그↔시편 마찰"
SAME_TEXT = "= μs"                  # 동적 μd 칸이 비었을 때(= 정적 μs) 보이는 글
LABELS = ("정적 μs", "동적 μd", "감쇠 DC [s/mm]")
DECIMALS = (3, 3, 6)
HINT = "μd 비움 = μs · DC는 μd ≠ μs일 때만"         # 좁은 칸(소형충격 2열)에서도 1~2줄
FORMULA = ("LS-DYNA 접촉 마찰 μ = μd + (μs − μd)·e^(−DC·|v|) (FS·FD·DC 칸). 동적 μd를 비우면 μs와 같고, "
           "감쇠 DC는 μd가 μs와 다를 때만 씁니다. 블록 사이 TIED 접촉에는 넣지 않습니다.")


class OptionalCoefSpin(QDoubleSpinBox):
    """0~1 계수 칸 + '비움' 값(최솟값 −1 = None, `SAME_TEXT`로 보임). 글을 지우거나 아래 화살표로 0 밑으로 내리면 비움."""
    NONE = -1.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setRange(self.NONE, 1.0)
        self.setDecimals(DECIMALS[1])
        self.setSingleStep(0.01)
        self.setSpecialValueText(SAME_TEXT)
        self.setKeyboardTracking(False)
        self.setValue(self.NONE)

    def _empty(self, text: str) -> bool:
        t = text.strip()
        return t == "" or t == self.specialValueText()

    def validate(self, text: str, pos: int) -> object:  # noqa: D102 (Qt 재정의)
        if self._empty(text):
            return QValidator.Acceptable, text, pos
        if text.strip().startswith("-"):
            return QValidator.Invalid, text, pos
        return super().validate(text, pos)

    def valueFromText(self, text: str) -> float:  # noqa: N802 (Qt 이름)
        return self.minimum() if self._empty(text) else super().valueFromText(text)

    def stepBy(self, steps: int) -> None:  # noqa: N802 (Qt 이름)
        if self.value() <= self.NONE and steps > 0:
            self.setValue(0.0)
        elif self.value() <= 0.0 and steps < 0:
            self.setValue(self.NONE)
        else:
            super().stepBy(steps)

    def optional_value(self) -> float | None:
        return None if self.value() <= self.NONE else float(self.value())

    def set_optional(self, v: float | None) -> None:
        self.setValue(self.NONE if v is None else float(v))


def _spin(hi: float, decimals: int) -> QDoubleSpinBox:
    sp = QDoubleSpinBox()
    sp.setRange(0.0, hi)
    sp.setDecimals(decimals)
    sp.setSingleStep(10.0 ** -(decimals - 1) if decimals > 1 else 0.1)
    sp.setKeyboardTracking(False)
    return sp


def _close(a: float, b: float, decimals: int) -> bool:
    return abs(float(a) - float(b)) <= 0.5 * 10.0 ** (-decimals) + 1e-12 * max(1.0, abs(float(b)))


class FrictionBox(QGroupBox):
    """정적 μs(0~1) · 동적 μd(비우면 = μs) · 감쇠 DC(≥ 0, μd ≠ μs일 때만 활성) 칸과 그 아래 경고·오류 글.
    `values()`는 표시 정밀도 안에서 읽은 값과 같은 칸은 읽은 원래 값(정확한 float)을 돌려준다(손대지 않으면 해시 그대로).
    사용자가 칸을 고치면 `edited`(값을 채우는 `set_values` 중에는 내지 않는다)."""
    edited = Signal()

    def __init__(self, parent: QWidget | None = None, title: str = TITLE) -> None:
        super().__init__(title, parent)
        self._loading = False
        self._orig: tuple[float, float | None, float] = (0.0, None, 0.0)
        self.fs_spin = _spin(1.0, DECIMALS[0])
        self.fd_spin = OptionalCoefSpin()
        self.dc_spin = _spin(1000.0, DECIMALS[2])
        self.fs_spin.setToolTip("정적 마찰계수 μs(0~1). LS-DYNA 접촉 카드 FS 칸.")
        self.fd_spin.setToolTip("동적 마찰계수 μd(0~1). 비우면(글을 지우거나 0 밑으로) μs와 같습니다. FD 칸.")
        self.dc_spin.setToolTip("지수 감쇠 계수 DC [s/mm](≥ 0, 상대 속도 mm/s 기준). μd가 μs와 다를 때만 씁니다. DC 칸.")
        form = QFormLayout(self)
        form.setVerticalSpacing(4)
        form.setHorizontalSpacing(8)
        for lab, sp in zip(LABELS, (self.fs_spin, self.fd_spin, self.dc_spin)):
            sp.setFixedWidth(FIELD_WIDTH)
            form.addRow(lab, sp)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.message.setVisible(False)
        form.addRow(self.message)
        self.hint = QLabel(HINT)
        self.hint.setWordWrap(True)
        self.hint.setToolTip(FORMULA)
        theme.muted(self.hint)
        form.addRow(self.hint)
        self.setToolTip(FORMULA)
        for sp in (self.fs_spin, self.fd_spin, self.dc_spin):
            sp.valueChanged.connect(self._changed)
        self._refresh()

    # ---------------------------------------------------------------- 값
    def set_values(self, fs: float, fd: float | None, dc: float) -> None:
        """저장된 값을 칸에 채운다(`edited` 없음). 이 값이 `values()`의 '손대지 않음' 기준이다."""
        self._loading = True
        try:
            self._orig = (float(fs), None if fd is None else float(fd), float(dc))
            self.fs_spin.setValue(float(fs))
            self.fd_spin.set_optional(fd)
            self.dc_spin.setValue(float(dc))
        finally:
            self._loading = False
        self._refresh()

    def shown(self) -> tuple[float, float | None, float]:
        """칸에 보이는 값(표시 정밀도)."""
        return float(self.fs_spin.value()), self.fd_spin.optional_value(), float(self.dc_spin.value())

    def values(self) -> tuple[float, float | None, float]:
        """(μs, μd(None = μs), DC). 표시 정밀도 안에서 읽은 값과 같은 칸은 원래 값."""
        fs, fd, dc = self.shown()
        ofs, ofd, odc = self._orig
        if _close(fs, ofs, DECIMALS[0]):
            fs = ofs
        if fd is not None and ofd is not None and _close(fd, ofd, DECIMALS[1]):
            fd = ofd
        if _close(dc, odc, DECIMALS[2]):
            dc = odc
        return fs, fd, dc

    def dc_active(self) -> bool:
        fs, fd, _dc = self.shown()
        return fd is not None and not _close(fd, fs, DECIMALS[1])

    def issues(self) -> tuple:
        return friction_issues(*self.values(), "friction")

    # ---------------------------------------------------------------- 내부
    def _changed(self, *_a: object) -> None:
        if self._loading:
            return
        if not self.dc_active() and self.dc_spin.value() != 0.0:
            self._loading = True        # μd를 비우거나 μs와 같게 하면 DC는 쓰이지 않는다: 0으로(저장 값도 0)
            try:
                self.dc_spin.setValue(0.0)
            finally:
                self._loading = False
        self._refresh()
        self.edited.emit()

    def _refresh(self) -> None:
        self.dc_spin.setEnabled(self.dc_active())
        issues = self.issues()
        errors = [i.message for i in issues if i.severity == "error"]
        warns = [i.message for i in issues if i.severity == "warning"]
        if errors or warns:
            self.message.setText("\n".join([f"오류: {m}" for m in errors] + [f"⚠ {m}" for m in warns]))
            theme.set_tone(self.message, "danger" if errors else "warning")
        else:
            self.message.setText("")
        self.message.setVisible(bool(errors or warns))


__all__ = ["FrictionBox", "OptionalCoefSpin", "TITLE", "SAME_TEXT", "LABELS", "HINT", "FORMULA"]
