"""테이프 시편(DCB·ENF) 치수 도식: 위 = 옆면(두께 과장), 아래 = 위에서 본 면(계약 stage27b-coupon-tab §5.4).

길이 방향만 비율대로 그리고 두께는 알아보기 쉽게 키운다. 시편만 그린다(지그는 시험 탭의 미리보기가 보인다). 칸 키 =
`TapeCoupon`의 필드 이름. 균열이 길이보다 길어도 시편 끝에서 잘라 그린다.
"""
from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen

from ap_pkg_matfit.ui.variable_diagram import ACCENT, CAPTION_HEIGHT, INK, VariableDiagram

ARM_COLOR = QColor("#A3B5C9")
TAPE_COLOR = QColor("#F0A25F")
OPEN_COLOR = QColor("#EEF2F7")           # 붙지 않은 구간(위에서 본 면)
ARM_H, TAPE_H = 40.0, 22.0               # 옆면의 판·테이프 높이[px](두께 과장)
LEFT, RIGHT = 14.0, 104.0                # 시편 그림 왼쪽 여백·오른쪽에 두는 치수 자리[px]

DESCRIPTIONS: Mapping[str, str] = {
    "length_mm": "시편의 길이: 판의 한쪽 끝에서 반대쪽 끝까지입니다.",
    "width_mm": "시편의 폭: 판과 테이프의 폭이 같습니다.",
    "crack_length_mm": "초기 균열 길이: 시편 끝에서 테이프가 시작하는 곳까지, 처음부터 붙어 있지 않은 구간입니다.",
    "arm_thickness_mm": "판 한 장의 두께: 위 판과 아래 판이 같습니다.",
    "arm_material": "판의 재료 이름: 위 판과 아래 판이 같은 재료입니다.",
    "tape_thickness_mm": "테이프의 두께입니다.",
    "tape_material": "테이프의 재료 이름: 판과 다른 이름을 씁니다.",
}


class CouponDiagram(VariableDiagram):
    """시편 치수 도식. `set_values`(필드 이름 → 값), `set_focus_key`(누른 칸)."""

    titles = ("옆면 (두께 과장)", "위에서 본 면")

    def describe(self, key: str) -> str:
        return DESCRIPTIONS.get(key, "")

    def value_text(self, key: str) -> str:
        text = super().value_text(key)
        return f"{text} mm" if text and key.endswith("_mm") else text

    def view_rects(self, w: float, h: float) -> tuple[QRectF, QRectF]:
        """위아래로 놓는다(옆면 54 %, 위에서 본 면 46 %)."""
        cut = round((h - CAPTION_HEIGHT) * 0.54)
        return QRectF(8, 22, w - 16, cut - 22), QRectF(8, cut + 22, w - 16, h - CAPTION_HEIGHT - cut - 22)

    # ---------------------------------------------------------------- 도구
    def _num(self, key: str) -> float:
        try:
            return float(self.values.get(key) or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def _ends(self, r: QRectF) -> tuple[float, float, float]:
        """(왼쪽 끝, 테이프가 시작하는 곳, 오른쪽 끝)의 x[px]."""
        x0, x1 = r.left() + LEFT, r.right() - RIGHT
        length, crack = self._num("length_mm"), self._num("crack_length_mm")
        part = min(max(crack / length, 0.0), 1.0) if length > 0 else 0.0
        return x0, x0 + part * (x1 - x0), x1

    def _across(self, p: QPainter, r: QRectF, x0: float, x1: float, y: float, key: str, name: str, above: bool) -> None:
        """가로 치수선. 글은 선 위나 아래에 두고 그림 칸 밖으로 나가지 않게 민다."""
        on = self._is(key)
        if x1 - x0 >= 1:
            self._dim(p, QPointF(x0, y), QPointF(x1, y), "", on)
        text = f"{name} {self.value_text(key)}"
        p.setPen(self._pen(on))
        p.setFont(self._small_font(on))
        w = QFontMetricsF(p.font()).horizontalAdvance(text) + 4
        left = min(max((x0 + x1) / 2 - w / 2, r.left()), r.right() - w)
        p.drawText(QRectF(left, y - 20 if above else y + 3, w, 17), Qt.AlignCenter, text)

    def _down(self, p: QPainter, r: QRectF, x1: float, y0: float, y1: float, key: str, name: str, step: int = 0) -> None:
        """시편 오른쪽의 세로 치수선과 글. step = 치수선을 한 칸 더 오른쪽에(이웃 치수선과 화살촉이 겹치지 않게)."""
        x, left = x1 + 9 + 10 * step, x1 + 27
        on = self._is(key)
        self._dim(p, QPointF(x, y0), QPointF(x, y1), "", on)
        p.setPen(self._pen(on))
        p.setFont(self._small_font(on))
        p.drawText(QRectF(left, (y0 + y1) / 2 - 9, r.right() - left, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   f"{name} {self.value_text(key)}")

    def _part(self, p: QPainter, r: QRectF, color: QColor, text: str, on: bool = False) -> None:
        """색칠한 상자와 가운데 글(좁으면 글을 뺀다)."""
        if r.width() < 0.5:
            return
        p.setPen(QPen(ACCENT if on else INK, 2.2 if on else 1.0))
        p.setBrush(color)
        p.drawRect(r)
        self._inside(p, r, text)

    def _inside(self, p: QPainter, r: QRectF, text: str, color: QColor = INK) -> None:
        p.setPen(color)
        p.setFont(self._small_font(smaller=1.0))
        if QFontMetricsF(p.font()).horizontalAdvance(text) + 8 <= r.width():
            p.drawText(r, Qt.AlignCenter, text)

    # ---------------------------------------------------------------- 그림
    def paint_views(self, p: QPainter, left: QRectF, right: QRectF) -> None:
        for draw, rect in ((self._side, left), (self._top, right)):
            p.save()
            draw(p, rect)
            p.restore()

    def _side(self, p: QPainter, r: QRectF) -> None:
        x0, xc, x1 = self._ends(r)
        y0 = r.center().y() - ARM_H - TAPE_H / 2
        y1, y2, y3 = y0 + ARM_H, y0 + ARM_H + TAPE_H, y0 + 2 * ARM_H + TAPE_H
        arm, tape = self.value_text("arm_material"), self.value_text("tape_material")
        on = self._is("arm_material")
        self._part(p, QRectF(x0, y0, x1 - x0, ARM_H), ARM_COLOR, f"위 판 · {arm}", on)
        self._part(p, QRectF(x0, y2, x1 - x0, ARM_H), ARM_COLOR, f"아래 판 · {arm}", on)
        self._inside(p, QRectF(x0, y1, xc - x0, TAPE_H), "붙지 않은 구간")
        self._part(p, QRectF(xc, y1, x1 - xc, TAPE_H), TAPE_COLOR, f"테이프 · {tape}", self._is("tape_material"))
        self._across(p, r, x0, xc, y0 - 9, "crack_length_mm", "초기 균열", above=True)
        self._across(p, r, x0, x1, y3 + 11, "length_mm", "길이", above=False)
        for a, b, key, step in ((y0, y1, "arm_thickness_mm", 0), (y1, y2, "tape_thickness_mm", 1),
                                (y2, y3, "arm_thickness_mm", 0)):
            self._down(p, r, x1, a, b, key, "두께", step)

    def _top(self, p: QPainter, r: QRectF) -> None:
        x0, xc, x1 = self._ends(r)
        h = min(r.height() - 30, 96.0)
        y0 = r.center().y() - h / 2
        on = self._is("tape_material")
        bonded = self._num("length_mm") - self._num("crack_length_mm")
        self._part(p, QRectF(x0, y0, xc - x0, h), OPEN_COLOR, "붙지 않은 구간")
        self._part(p, QRectF(xc, y0, x1 - xc, h), TAPE_COLOR, f"붙은 구간 {bonded:g} mm", on)
        p.setPen(QPen(ACCENT if self._is("arm_material") else INK, 2.2 if self._is("arm_material") else 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRectF(x0, y0, x1 - x0, h))
        if self._is("crack_length_mm") and x0 < xc < x1:           # 균열 칸: 테이프가 시작하는 선
            p.setPen(QPen(ACCENT, 2.2))
            p.drawLine(QPointF(xc, y0), QPointF(xc, y0 + h))
        self._down(p, r, x1, y0, y0 + h, "width_mm", "폭")


__all__ = ["ARM_COLOR", "DESCRIPTIONS", "TAPE_COLOR", "CouponDiagram"]
