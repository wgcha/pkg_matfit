"""테이프 시편 치수 도식. DCB·ENF(계약 stage27b-coupon-tab §5.4)는 위 = 옆면(두께 과장), 아래 = 위에서 본 면이고, 듀폰
프레임(계약 stage28-tape-impact §10)은 위 = 위에서 본 면, 아래 = 가운데를 자른 단면(두께 과장)이다.

DCB·ENF는 길이 방향만, 프레임은 테이프 바깥과 창판의 가로·세로만 비율대로 그리고 나머지는 알아보기 쉽게 키운다. 시편만 그린다
(지그는 시험 탭의 미리보기가 보인다). 칸 키 = `TapeCoupon`·`TapeFrame`의 필드 이름이고, 창판 치수가 있으면 프레임으로 그린다.
균열이 길이보다 길어도 시편 끝에서 잘라 그린다.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen

from ap_pkg_matfit.ui.variable_diagram import ACCENT, CAPTION_HEIGHT, FAINT, INK, VariableDiagram

ARM_COLOR = QColor("#A3B5C9")
TAPE_COLOR = QColor("#F0A25F")
OPEN_COLOR = QColor("#EEF2F7")           # 붙지 않은 구간(위에서 본 면)
ARM_H, TAPE_H = 40.0, 22.0               # 옆면의 판·테이프 높이[px](두께 과장)
LEFT, RIGHT = 14.0, 104.0                # 시편 그림 왼쪽 여백·오른쪽에 두는 치수 자리[px]
BAND = 16.0                              # 프레임 그림에서 테이프 폭의 최소 크기[px](치수선이 들어가게)

DESCRIPTIONS: Mapping[str, str] = {
    "length_mm": "시편의 길이: 판의 한쪽 끝에서 반대쪽 끝까지입니다.",
    "width_mm": "시편의 폭: 판과 테이프의 폭이 같습니다.",
    "crack_length_mm": "초기 균열 길이: 시편 끝에서 테이프가 시작하는 곳까지, 처음부터 붙어 있지 않은 구간입니다.",
    "arm_thickness_mm": "판 한 장의 두께: 위 판과 아래 판이 같습니다.",
    "arm_material": "판의 재료 이름: 위 판과 아래 판이 같은 재료입니다.",
    "tape_thickness_mm": "테이프의 두께입니다.",
    "tape_material": "테이프의 재료 이름: 판과 다른 이름을 씁니다.",
}
FRAME_DESCRIPTIONS: Mapping[str, str] = {
    "tape_a_mm": "테이프 테두리의 바깥 가로: 왼쪽 바깥 변에서 오른쪽 바깥 변까지입니다.",
    "tape_b_mm": "테이프 테두리의 바깥 세로: 위쪽 바깥 변에서 아래쪽 바깥 변까지입니다.",
    "tape_width_mm": "테이프의 폭: 테두리의 바깥 변에서 안쪽 변까지이고 네 변이 같습니다.",
    "tape_thickness_mm": "테이프의 두께입니다.",
    "tape_material": "테이프의 재료 이름: 창판과 다른 이름을 씁니다.",
    "panel_a_mm": "창판의 가로: 테이프 바깥 가로와 같거나 커야 합니다.",
    "panel_b_mm": "창판의 세로: 테이프 바깥 세로와 같거나 커야 합니다.",
    "panel_thickness_mm": "창판의 두께입니다.",
    "panel_material": "창판의 재료 이름: 테이프와 다른 이름을 씁니다.",
    "panel_shift_b_mm": "창판 벗어남: 테이프 중심에서 창판 중심까지 위로 잰 거리입니다. 노멀 시험은 0입니다.",
}


class CouponDiagram(VariableDiagram):
    """시편 치수 도식. `set_values`(필드 이름 → 값), `set_focus_key`(누른 칸)."""

    titles = ("옆면 (두께 과장)", "위에서 본 면")

    @property
    def _frame(self) -> bool:
        """듀폰 프레임의 값인가."""
        return "panel_a_mm" in self.values

    def set_values(self, values: Mapping[str, Any]) -> None:
        super().set_values(values)
        if self.focus_key not in self.values:         # 시편 종류를 바꿨다: 누른 칸이 이 그림에 없다
            self.set_focus_key("")

    def view_titles(self) -> tuple[str, str]:
        return ("위에서 본 면", "가운데를 자른 단면 (두께 과장)") if self._frame else self.titles

    def describe(self, key: str) -> str:
        return (FRAME_DESCRIPTIONS if self._frame else DESCRIPTIONS).get(key, "")

    def value_text(self, key: str) -> str:
        text = super().value_text(key)
        return f"{text} mm" if text and key.endswith("_mm") else text

    def view_rects(self, w: float, h: float) -> tuple[QRectF, QRectF]:
        """위아래로 놓는다(옆면 54 %, 위에서 본 면 46 %. 프레임은 위에서 본 면이 68 %)."""
        cut = round((h - CAPTION_HEIGHT) * (0.68 if self._frame else 0.54))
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

    def _beside(self, p: QPainter, r: QRectF, x: float, y0: float, y1: float, key: str, name: str, left: bool) -> None:
        """시편 옆의 세로 치수선과 두 줄 글(이름, 값). x = 시편의 그쪽 끝."""
        on = self._is(key)
        at = x - 9 if left else x + 9
        self._dim(p, QPointF(at, y0), QPointF(at, y1), "", on)
        p.setPen(self._pen(on))
        p.setFont(self._small_font(on))
        box = QRectF(r.left(), 0, at - 8 - r.left(), 36) if left else QRectF(at + 8, 0, r.right() - at - 8, 36)
        box.moveTop((y0 + y1) / 2 - 18)
        p.drawText(box, Qt.AlignVCenter | (Qt.AlignRight if left else Qt.AlignLeft), f"{name}\n{self.value_text(key)}")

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
        views = (self._frame_top, self._frame_section) if self._frame else (self._side, self._top)
        for draw, rect in zip(views, (left, right)):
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

    # ---------------------------------------------------------------- 듀폰 프레임
    def _outline(self, p: QPainter, r: QRectF, key: str, color: QColor | None = None) -> None:
        """상자(누른 칸이 key면 빨간 테두리)."""
        p.setPen(self._pen(self._is(key), 1.0))
        p.setBrush(Qt.NoBrush if color is None else color)
        p.drawRect(r)

    def _band(self, outer_px: float, scale: float) -> float:
        """테이프 폭[px]. 좁으면 `BAND`까지 키우고, 테두리가 되지 않는 값이어도 그림은 테두리로 남긴다."""
        return min(max(self._num("tape_width_mm") * scale, BAND), max(outer_px / 2 - 2, 0.0))

    def _frame_top(self, p: QPainter, r: QRectF) -> None:
        panel, tape = ((self._num(f"{who}_a_mm"), self._num(f"{who}_b_mm")) for who in ("panel", "tape"))
        up = self._num("panel_shift_b_mm")                     # 창판 가운데의 높이(테이프 가운데에서)
        high, low = max(tape[1] / 2, up + panel[1] / 2), min(-tape[1] / 2, up - panel[1] / 2)
        room = r.adjusted(RIGHT, 26, -RIGHT, -32)              # 둘레는 치수 자리
        scale = min(room.width() / max(panel[0], tape[0], 1e-9), room.height() / max(high - low, 1e-9))
        c = room.center() + QPointF(0, (high + low) / 2 * scale)          # 테이프의 가운데

        def box(size: tuple[float, float], rise: float = 0.0) -> QRectF:
            w, h = size[0] * scale, size[1] * scale
            return QRectF(c.x() - w / 2, c.y() - rise * scale - h / 2, w, h)
        plate, outer = box(panel, up), box(tape)
        band = self._band(min(outer.width(), outer.height()), scale)
        inner = outer.adjusted(band, band, -band, -band)
        self._outline(p, plate, "panel_material", ARM_COLOR)
        self._outline(p, outer, "tape_material", TAPE_COLOR)
        self._outline(p, inner, "tape_material", ARM_COLOR)
        half = QRectF(inner.left(), inner.top(), inner.width(), inner.height() / 2)
        if up > 0:                                             # 위 절반에는 벗어남의 가운데 선이 있다
            half.setTop(outer.top() + outer.height() * 0.68 + 7)
            half.setBottom(inner.bottom())
        self._inside(p, half, f"창판 · {self.value_text('panel_material')}")
        p.setPen(QPen(FAINT, 1))                               # 바깥 변에서 치수선까지
        for x in (outer.left(), outer.right()):
            p.drawLine(QPointF(x, outer.top()), QPointF(x, room.top() - 9))
        for y in (outer.top(), outer.bottom()):
            p.drawLine(QPointF(outer.left(), y), QPointF(min(plate.left(), outer.left()) - 9, y))
        self._across(p, r, outer.left(), outer.right(), room.top() - 7, "tape_a_mm", "테이프 바깥 가로", above=True)
        self._across(p, r, plate.left(), plate.right(), room.bottom() + 7, "panel_a_mm", "창판 가로", above=False)
        for x, box_, key, name in ((min(plate.left(), outer.left()), outer, "tape_b_mm", "바깥 세로"),
                                   (max(plate.right(), outer.right()), plate, "panel_b_mm", "창판 세로")):
            self._beside(p, r, x, box_.top(), box_.bottom(), key, name, left=box_ is outer)
        on, y = self._is("tape_width_mm"), outer.top() + outer.height() * 0.68
        self._dim(p, QPointF(outer.left(), y), QPointF(inner.left(), y), "", on)
        p.setPen(self._pen(on))
        p.setFont(self._small_font(on))
        p.drawText(QRectF(inner.left() + 6, y - 9, 120, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   f"폭 {self.value_text('tape_width_mm')}")
        if up or self._is("panel_shift_b_mm"):
            self._shift(p, r, plate, outer, inner)

    def _shift(self, p: QPainter, r: QRectF, plate: QRectF, outer: QRectF, inner: QRectF) -> None:
        """창판 벗어남: 테이프의 가운데 선에서 창판의 가운데 선까지. 값은 창판 세로의 글 아래에 적는다."""
        on, x = self._is("panel_shift_b_mm"), inner.right() - 6
        ends = [QPointF(x, box.center().y()) for box in (outer, plate)]
        p.setPen(QPen(ACCENT if on else FAINT, 1, Qt.DashLine))
        start = inner.left() + 6 if ends[1].y() <= ends[0].y() else inner.center().x() + 14     # 아래에는 폭의 글이 있다
        for q in ends:
            p.drawLine(QPointF(start, q.y()), QPointF(q.x() + 4, q.y()))
        if abs(ends[0].y() - ends[1].y()) >= 8:
            self._dim(p, *ends, "", on)
        text = QRectF(max(plate.right(), outer.right()) + 17, plate.center().y() + 22, 0, 18)
        text.setRight(r.right())
        p.setPen(QPen(ACCENT if on else FAINT, 1))
        p.drawLine((ends[0] + ends[1]) / 2, QPointF(text.left() - 3, text.center().y()))
        p.setPen(self._pen(on))
        p.setFont(self._small_font(on))
        p.drawText(text, Qt.AlignLeft | Qt.AlignVCenter, f"벗어남 {self.value_text('panel_shift_b_mm')}")

    def _frame_section(self, p: QPainter, r: QRectF) -> None:
        panel, tape = self._num("panel_a_mm"), self._num("tape_a_mm")
        x0, x1 = r.left() + LEFT, r.right() - RIGHT
        scale, c = (x1 - x0) / max(panel, tape, 1e-9), (x0 + x1) / 2
        y0 = r.center().y() - (ARM_H + TAPE_H) / 2
        half = tape * scale / 2
        band = self._band(2 * half, scale)
        name = f"테이프 · {self.value_text('tape_material')}"
        for x in (c - half, c + half - band):
            self._outline(p, QRectF(x, y0, band, TAPE_H), "tape_material", TAPE_COLOR)
        self._inside(p, QRectF(c - half + band, y0, 2 * (half - band), TAPE_H), name)
        self._part(p, QRectF(c - panel * scale / 2, y0 + TAPE_H, panel * scale, ARM_H), ARM_COLOR,
                   f"창판 · {self.value_text('panel_material')}", self._is("panel_material"))
        self._down(p, r, x1, y0, y0 + TAPE_H, "tape_thickness_mm", "두께", 1)
        self._down(p, r, x1, y0 + TAPE_H, y0 + TAPE_H + ARM_H, "panel_thickness_mm", "두께")


__all__ = ["ARM_COLOR", "DESCRIPTIONS", "FRAME_DESCRIPTIONS", "TAPE_COLOR", "CouponDiagram"]
