"""'지그↔시편 마찰' 묶음(단계 18 D2, 두 시험 지그·치수 탭 공용): 정적 μs · 동적 μd(비우면 = μs) · 감쇠 DC + 칸 아래 경고·오류.

값은 시험 레시피(방법) 속성이고 기본은 0 · 비움 · 0이다. 저장은 각 시험의 지그 칸 저장 흐름이 한다(굽힘 = 방법 화면
`BendMethodEditor` → `BendMethod.friction_*`, 단계 18 E1; 소형충격 = 초안 `chit.contacts`). 검사 글은 `domain.friction.friction_issues` 그대로다.
DC 칸은 μd가 μs와 다를 때만 켠다(LS-DYNA μ = FD + (FS − FD)·e^(−DC·|v|): μd = μs면 DC는 쓰이지 않는다).
"""
from __future__ import annotations

import re

from PySide6.QtCore import Signal
from PySide6.QtGui import QValidator
from PySide6.QtWidgets import QDoubleSpinBox, QFormLayout, QGroupBox, QLabel, QWidget

from ap_pkg_matfit.application.method_fields import FRICTION_LIMITS
from ap_pkg_matfit.domain.friction import friction_issues
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.pages.test_panel import FIELD_WIDTH

TITLE = "지그↔시편 마찰"
SAME_TEXT = "= μs"                  # 동적 μd 칸이 비었을 때(= 정적 μs) 보이는 글
LABELS = ("정적 μs", "동적 μd", "감쇠 DC [s/mm]")
DECIMALS = (3, 3, 6)
# 칸 아래 안내. 두 구절 안은 줄바꿈 없는 공백(U+00A0)으로 이어 좁은 칸에서도 '· ' 뒤에서만 접힌다('때만'만 홀로 넘어가지
# 않게). 보이는 글은 "μd 비움 = μs · DC는 μd ≠ μs일 때만"
HINT = "μd\u00a0비움\u00a0=\u00a0μs\u00a0· DC는\u00a0μd\u00a0≠\u00a0μs일\u00a0때만"
FORMULA = ("LS-DYNA 접촉 마찰 μ = μd + (μs − μd)·e^(−DC·|v|) (FS·FD·DC 칸). 동적 μd를 비우면 μs와 같고, "
           "감쇠 DC는 μd가 μs와 다를 때만 씁니다. 블록 사이 TIED 접촉에는 넣지 않습니다.")


class OptionalCoefSpin(QDoubleSpinBox):
    """0~1 계수 칸 + '비움' 값(최솟값 −1 = None, `SAME_TEXT`로 보임). 글을 지우거나 0에서 아래 화살표로 내리면 비움.
    비움(−1)과 0 사이 값은 없다(입력은 '-'를 받지 않고, 걸음은 0에서 멈춘다)."""
    NONE = -1.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setRange(self.NONE, FRICTION_LIMITS["friction_dynamic"][1])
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
        """화살표·PgUp/PgDn·휠: 비움에서 올리면 0, 0에서 내리면 비움. 0 밑으로 내려갈 걸음은 0에서 멈춘다(음수 계수 없음:
        0.005에서 ↓, 0.05에서 PgDn → 0, 한 번 더 내리면 비움)."""
        v = self.value()
        if steps > 0 and v <= self.NONE:
            self.setValue(0.0)
        elif steps < 0 and v <= 0.0:
            self.setValue(self.NONE)
        elif steps < 0 and v + steps * self.singleStep() < 0.0:
            self.setValue(0.0)
        else:
            super().stepBy(steps)

    def optional_value(self) -> float | None:
        return None if self.value() <= self.NONE else float(self.value())

    def set_optional(self, v: float | None) -> None:
        self.setValue(self.NONE if v is None else float(v))


def _spin(key: str, decimals: int) -> QDoubleSpinBox:
    sp = QDoubleSpinBox()
    sp.setRange(*FRICTION_LIMITS[key])
    sp.setDecimals(decimals)
    sp.setSingleStep(10.0 ** -(decimals - 1) if decimals > 1 else 0.1)
    sp.setKeyboardTracking(False)
    return sp


_OP_SPACES = re.compile(r" ([=<>≤≥≠]) ")     # 칸 아래 글: 식의 연산자 양옆 공백은 줄바꿈 없는 공백으로


def align_form_labels(labels: list[QLabel]) -> int:
    """여러 묶음(QFormLayout)의 이름 글 폭을 가장 넓은 것에 맞춘다: 고정 폭 칸들의 왼쪽 끝이 한 줄에 선다. 맞춘 폭."""
    width = max((lab.sizeHint().width() for lab in labels), default=0)
    for lab in labels:
        lab.setMinimumWidth(width)
    return width


def in_range(sp: QDoubleSpinBox, v: float) -> float:
    """칸이 `v` 대신 보이는 값(범위 밖이면 끝 값). 손대지 않은 칸을 가릴 때 원래 값 대신 견준다: 범위 밖 저장 값을 끝 값으로
    고쳐 쓰지 않게."""
    return min(max(float(v), sp.minimum()), sp.maximum())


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
        self.fs_spin = _spin("friction_static", DECIMALS[0])
        self.fd_spin = OptionalCoefSpin()
        self.dc_spin = _spin("friction_decay", DECIMALS[2])
        self.fs_spin.setToolTip("정적 마찰계수 μs(0~1). LS-DYNA 접촉 카드 FS 칸.")
        self.fd_spin.setToolTip("동적 마찰계수 μd(0~1). 비우면(글을 지우거나 0 밑으로) μs와 같습니다. FD 칸.")
        self.dc_spin.setToolTip("지수 감쇠 계수 DC [s/mm](≥ 0, 상대 속도 mm/s 기준). μd가 μs와 다를 때만 씁니다. DC 칸.")
        form = QFormLayout(self)
        form.setVerticalSpacing(4)
        form.setHorizontalSpacing(8)
        self.form = form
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
        """(μs, μd(None = μs), DC) — 저장할 값. 표시 정밀도 안에서 읽은 값과 같은 칸은 원래 값. 동적 μd가 정적 μs와
        같으면(칸에 같은 값을 적음) 비움(None): 같은 값을 적어도 해시가 바뀌거나 재확정이 필요해지지 않는다. 두 칸 모두
        손대지 않았으면 원래 값끼리 정확히 같을 때만 비운다(표시 정밀도로만 같은 원래 값은 그대로 — 해시 보존)."""
        fs, fd, dc = self.shown()
        same_shown = fd is not None and _close(fd, fs, DECIMALS[1])
        ofs, ofd, odc = self._orig
        keep_fs = _close(fs, in_range(self.fs_spin, ofs), DECIMALS[0])
        keep_fd = fd is not None and ofd is not None and _close(fd, in_range(self.fd_spin, ofd), DECIMALS[1])
        if keep_fs:
            fs = ofs
        if keep_fd:
            fd = ofd
        if _close(dc, in_range(self.dc_spin, odc), DECIMALS[2]):
            dc = odc
        if fd is not None and (fd == fs or (same_shown and not (keep_fs and keep_fd))):
            fd = None
        return fs, fd, dc

    def labels(self) -> list[QLabel]:
        """세 칸의 이름 글(정적 μs · 동적 μd · 감쇠 DC) — 옆 지그 묶음과 칸 왼쪽 끝을 맞출 때 폭을 같게 한다."""
        out = []
        for sp in (self.fs_spin, self.fd_spin, self.dc_spin):
            lab = self.form.labelForField(sp)
            if isinstance(lab, QLabel):
                out.append(lab)
        return out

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
            text = "\n".join([f"오류: {m}" for m in errors] + [f"⚠ {m}" for m in warns])
            self.message.setText(_OP_SPACES.sub("\u00a0\\1\u00a0", text))    # "DC > 0" 같은 식은 한 줄에('0'만 넘어가지 않게)
            theme.set_tone(self.message, "danger" if errors else "warning")
        else:
            self.message.setText("")
        self.message.setVisible(bool(errors or warns))


__all__ = ["FrictionBox", "OptionalCoefSpin", "TITLE", "SAME_TEXT", "LABELS", "HINT", "FORMULA", "align_form_labels",
           "in_range"]
