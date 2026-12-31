"""[볼 치수로 계산] 창(계약 docs/contracts/ball-layer.md §5): 볼 지름·간격·층 두께로 볼층 등가 재료의 채움 비율을 정한다.

- 결과 줄: 채움 비율과, 재료 표에 적힌 솔더 본래 값으로 계산한 등가 층의 강성·밀도(해석에 들어가는 값).
- [넣기] → `fill`(채움 비율). 재료 표에 넣는 일은 창을 연 화면이 한다.
"""
from __future__ import annotations

import math
from collections.abc import Mapping

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QLabel, QVBoxLayout, QWidget

from ap_pkg_matfit.domain.ball_layer import ETA, ETA_DEFAULT, effective, fill_ratio
from ap_pkg_matfit.ui import theme

EMPTY = "볼 지름, 볼 간격, 층 두께를 모두 넣으세요."
FIELDS = (("diameter", "볼 지름 [mm]", "붙이기 전 볼의 지름입니다. 눌려도 부피는 같습니다."),
          ("pitch", "볼 간격 [mm]", "이웃한 볼 가운데끼리의 거리입니다. 가로·세로가 같은 배열로 봅니다."),
          ("height", "층 두께 [mm]", "층 표에 적은 두께입니다. 볼이 붙은 뒤의 높이와 같아야 합니다."))


def _short(v: float) -> str:
    """유효 숫자 세 자리(14000처럼 지수 없이)."""
    return f"{float(format(v, '.3g')):g}"


def effective_text(rho: float, e: float, fill: float, eta: float = ETA_DEFAULT) -> str:
    """해석에 들어가는 등가 값 두 줄(재료 표의 말풍선도 쓴다)."""
    b = effective(rho, e, fill, eta)
    return (f"두께 방향 E {_short(b.e_thick)} MPa · 옆 방향 E {_short(b.e_plane)} MPa\n"
            f"두께를 가로지르는 전단 G {_short(b.g_thick)} MPa · 밀도 {_short(b.rho * 1e9)} g/cm³")


class BallLayerDialog(QDialog):
    def __init__(self, material: str, values: Mapping[str, float], sizes: Mapping[str, float],
                 parent: QWidget | None = None) -> None:
        """values = 재료 표의 이 재료 값(rho·static_e·ball_eta, 있는 것만). sizes = 처음 치수(diameter·pitch·height, 없으면 0)."""
        super().__init__(parent)
        self.setWindowTitle(f"볼 치수로 채움 비율 계산: {material}")
        self.setMinimumWidth(460)
        self._values = dict(values)
        self.fill: float | None = None
        intro = QLabel("볼이 띄엄띄엄 놓인 층을 육면체 층 하나로 바꿀 때 쓰는 채움 비율(볼 부피 ÷ 층 부피)을 계산합니다. 빈 곳은 공기로 "
                       "봅니다. 언더필이 채운 층에는 쓰지 마세요.")
        intro.setWordWrap(True)
        theme.muted(intro)
        self.spins: dict[str, QDoubleSpinBox] = {}
        form = QFormLayout()
        for key, label, tip in FIELDS:
            sp = QDoubleSpinBox()
            sp.setDecimals(4)
            sp.setRange(0.0, 100.0)
            sp.setSingleStep(0.01)
            start = float(sizes.get(key, 0.0))
            sp.setValue(start if math.isfinite(start) else 0.0)     # 층 표에 숫자가 아닌 두께를 적었으면 비운다
            sp.setToolTip(tip)
            sp.valueChanged.connect(lambda _v: self._refresh())
            self.spins[key] = sp
            form.addRow(label, sp)
        self.result = QLabel("")
        self.result.setWordWrap(True)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.apply_btn = self.buttons.button(QDialogButtonBox.Ok)
        self.apply_btn.setText("넣기")
        self.buttons.button(QDialogButtonBox.Cancel).setText("닫기")
        theme.set_role("primary", self.apply_btn)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)
        lay.addWidget(intro)
        lay.addLayout(form)
        lay.addWidget(self.result)
        lay.addStretch(1)
        lay.addWidget(self.buttons)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self._refresh()

    def sizes(self) -> dict[str, float]:
        return {k: sp.value() for k, sp in self.spins.items()}

    def _refresh(self) -> None:
        s, tone = self.sizes(), "neutral"
        self.fill = None
        if not all(s.values()):
            text = EMPTY
        elif s["diameter"] > s["pitch"]:
            text, tone = "볼 지름이 간격보다 커서 이웃한 볼과 겹칩니다.", "danger"
        else:
            try:
                self.fill = float(f"{fill_ratio(**s):.4g}")          # 표에 보이는 값과 저장하는 값이 같게
                text = f"채움 비율 {self.fill:g}"
                if {"rho", "static_e"} <= self._values.keys():
                    text += "\n" + effective_text(self._values["rho"], self._values["static_e"], self.fill,
                                                  self._values.get(ETA, ETA_DEFAULT))
            except ValueError as e:
                text, tone = str(e), "danger"
        self.result.setText(text)
        theme.set_tone(self.result, tone)
        self.apply_btn.setEnabled(self.fill is not None)


__all__ = ["BallLayerDialog", "effective_text"]
