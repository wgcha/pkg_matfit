"""압축 시편 치수 도식(계약 stage29-compression §9.1): 위 = 옆에서 본 면, 아래 = 위에서 본 면.

두 그림은 같은 배율로 시편의 실제 비율대로 그린다(너무 가늘거나 납작하면 알아볼 만큼 키운다). 시편만 그린다(평판은 압축 탭의
미리보기가 보인다). 칸 키 = `CompressionSpecimen`의 필드 이름(`shape`·`height_mm`·`diameter_mm`·`top_diameter_mm`·`length_mm`·
`width_mm`·`material`)이고, 누른 칸의 치수선이 빨갛다. 원뿔대는 윗면이 넓어도 그대로 그린다.

`CompressionJigDiagram`은 압축 탭 '지그·치수'의 도식이다(§9.2): 같은 시편 그림에 두 평판(아래 고정·위 내려옴)과 닿는 두 면의
마찰, 요소 크기 격자, 위 평판의 속도·질량(케이스별 하중)을 더한다. 칸 키 = `CompressionJigEditor`의 칸 이름(`friction_static`·
`friction_dynamic`·`friction_decay`·`mesh.size_mm`). 시편 치수는 오른쪽에 고른 시편(없으면 처음 원기둥)으로 그린다.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen, QPolygonF

from ap_pkg_matfit.domain.compression_spec import PLATEN_SCALE, SHAPE_LABELS
from ap_pkg_matfit.ui.variable_diagram import ACCENT, CAPTION_HEIGHT, COL, FAINT, INK, VariableDiagram

BODY_COLOR = QColor("#A3B5C9")           # 시편(금속)
TOP_COLOR = QColor("#C9D6E3")            # 위에서 본 면의 윗면(원뿔대)
SIDE_ROOM = (96.0, 30.0)                 # 옆면 그림의 (왼쪽 높이 치수 자리, 위·아래 지름 치수 자리)[px]
TOP_ROOM = (28.0, 92.0)                  # 위에서 본 면의 (위·아래 치수 자리, 오른쪽 폭 치수 자리)[px]
MIN_PX = 14.0                            # 가장 짧은 치수의 최소 크기[px](치수선과 화살촉이 들어가게)

DESCRIPTIONS: Mapping[str, str] = {
    "shape": "시편 모양: 원기둥·직육면체·원뿔대 중 하나입니다. 모양을 바꾸면 그 모양의 치수 칸만 보입니다.",
    "height_mm": "높이: 아랫면(아래 평판에 닿는 면)에서 윗면(위 평판에 닿는 면)까지, 누르는 방향의 길이입니다.",
    "diameter_mm": "지름: 원기둥 단면의 지름입니다.",
    "top_diameter_mm": "윗면 지름: 위 평판에 닿는 면의 지름입니다. 아랫면보다 커도 됩니다.",
    "length_mm": "길이: 직육면체 바닥의 가로 길이입니다.",
    "width_mm": "폭: 직육면체 바닥의 세로 길이입니다.",
    "material": "재료 이름: 아래 재료 물성 표의 줄 이름입니다. 시편 전체가 한 재료입니다.",
}
FRUSTUM_BOTTOM = "아랫면 지름: 아래 평판에 닿는 면의 지름입니다."


class CompressionDiagram(VariableDiagram):
    """압축 시편 치수 도식. `set_values`(필드 이름 → 값), `set_focus_key`(누른 칸)."""

    titles = ("옆에서 본 면", "위에서 본 면")

    @property
    def shape(self) -> str:
        return str(self.values.get("shape") or "cylinder")

    def set_values(self, values: Mapping[str, Any]) -> None:
        super().set_values(values)
        if self.focus_key and self.focus_key not in self.values:     # 모양을 바꿨다: 누른 칸이 이 그림에 없다
            self.set_focus_key("")

    def describe(self, key: str) -> str:
        if key == "diameter_mm" and self.shape == "frustum":
            return FRUSTUM_BOTTOM
        return DESCRIPTIONS.get(key, "")

    def value_text(self, key: str) -> str:
        if key == "shape":                                   # 그림 아래 설명 칸은 두 줄: 짧은 이름만
            return SHAPE_LABELS.get(self.shape, self.shape).split("(")[0]
        text = super().value_text(key)
        return f"{text} mm" if text and key.endswith("_mm") else text

    def view_rects(self, w: float, h: float) -> tuple[QRectF, QRectF]:
        """위아래로 놓는다(옆에서 본 면 52 %, 위에서 본 면 48 %)."""
        cut = round((h - CAPTION_HEIGHT) * 0.52)
        return QRectF(8, 22, w - 16, cut - 22), QRectF(8, cut + 22, w - 16, h - CAPTION_HEIGHT - cut - 22)

    # ---------------------------------------------------------------- 치수
    def _num(self, key: str) -> float:
        try:
            v = float(self.values.get(key) or 0.0)
        except (TypeError, ValueError):
            return 0.0
        return v if v > 0 and v == v else 0.0          # 0·음수·NaN은 그릴 수 없다(칸 검사가 알린다)

    def _sizes(self) -> tuple[float, float, float, float, float]:
        """(높이, 아랫면 가로, 윗면 가로, 바닥 x, 바닥 y) mm. 직육면체의 옆면 가로는 길이다."""
        h = self._num("height_mm")
        if self.shape == "box":
            length, width = self._num("length_mm"), self._num("width_mm")
            return h, length, length, length, width
        bottom = self._num("diameter_mm")
        top = self._num("top_diameter_mm") if self.shape == "frustum" else bottom
        big = max(bottom, top)
        return h, bottom, top, big, big

    def _scale(self, side: QRectF, top: QRectF) -> float:
        """두 그림이 함께 쓰는 배율[px/mm]."""
        h, bottom, top_w, fx, fy = self._sizes()
        fits = ((side.width() - 2 * SIDE_ROOM[0], max(bottom, top_w)), (side.height() - 2 * SIDE_ROOM[1], h),
                (top.width() - 2 * TOP_ROOM[1], fx), (top.height() - 2 * TOP_ROOM[0], fy))
        return max(min(room / mm for room, mm in fits if mm > 0) if any(mm > 0 for _r, mm in fits) else 1.0, 1e-9)

    def _px(self, mm: float, scale: float) -> float:
        return max(mm * scale, MIN_PX) if mm > 0 else MIN_PX

    # ---------------------------------------------------------------- 도구
    def _text(self, p: QPainter, r: QRectF, text: str, on: bool, align: Qt.AlignmentFlag) -> None:
        p.setPen(self._pen(on))
        p.setFont(self._small_font(on))
        p.drawText(r, align, text)

    def _across(self, p: QPainter, bound: QRectF, x0: float, x1: float, y: float, key: str, name: str,
                above: bool) -> None:
        """가로 치수선과 글(선 위나 아래, 그림 칸 밖으로 나가지 않게 민다)."""
        on = self._is(key)
        self._dim(p, QPointF(x0, y), QPointF(x1, y), "", on)
        text = f"{name} {self.value_text(key)}"
        p.setFont(self._small_font(on))
        w = QFontMetricsF(p.font()).horizontalAdvance(text) + 6
        left = min(max((x0 + x1) / 2 - w / 2, bound.left()), bound.right() - w)
        self._text(p, QRectF(left, y - 19 if above else y + 2, w, 17), text, on, Qt.AlignCenter)

    def _outline(self, p: QPainter, key_on: bool) -> None:
        p.setPen(QPen(ACCENT if key_on else INK, 2.2 if key_on else 1.0))

    # ---------------------------------------------------------------- 그림
    def paint_views(self, p: QPainter, left: QRectF, right: QRectF) -> None:
        scale = self._scale(left, right)
        for draw, rect in ((self._side, left), (self._top, right)):
            p.save()
            draw(p, rect, scale)
            p.restore()

    def _side(self, p: QPainter, r: QRectF, scale: float) -> None:
        h, bottom, top, _fx, _fy = self._sizes()
        hp, bp, tp = self._px(h, scale), self._px(bottom, scale), self._px(top, scale)
        c = r.center()
        y0, y1 = c.y() - hp / 2, c.y() + hp / 2                      # 윗면, 아랫면
        body = QPolygonF([QPointF(c.x() - tp / 2, y0), QPointF(c.x() + tp / 2, y0),
                          QPointF(c.x() + bp / 2, y1), QPointF(c.x() - bp / 2, y1)])
        self._outline(p, self._is("shape", "material"))
        p.setBrush(BODY_COLOR)
        p.drawPolygon(body)
        if self.shape != "box":                                       # 둥근 시편의 가운데 축
            pen = QPen(FAINT, 1)
            pen.setStyle(Qt.DashDotLine)
            p.setPen(pen)
            p.drawLine(QPointF(c.x(), y0 - 6), QPointF(c.x(), y1 + 6))
        name = self.value_text("material")
        p.setPen(INK)
        p.setFont(self._small_font(self._is("material"), smaller=1.0))
        inner = min(bp, tp)
        if name and QFontMetricsF(p.font()).horizontalAdvance(name) + 8 <= inner and hp >= 18:
            p.drawText(QRectF(c.x() - inner / 2, y0, inner, hp), Qt.AlignCenter, name)
        # 높이: 왼쪽 세로 치수선, 지름(길이): 아래, 원뿔대 윗면 지름: 위
        x_left = c.x() - max(bp, tp) / 2 - 12
        on = self._is("height_mm")
        self._dim(p, QPointF(x_left, y0), QPointF(x_left, y1), "", on)
        self._text(p, QRectF(r.left(), c.y() - 18, x_left - 6 - r.left(), 36), f"높이\n{self.value_text('height_mm')}",
                   on, Qt.AlignRight | Qt.AlignVCenter)
        p.setPen(QPen(FAINT, 1))                                      # 시편 모서리에서 치수선까지
        p.drawLine(QPointF(c.x() - max(bp, tp) / 2 - 4, y0), QPointF(x_left - 4, y0))
        p.drawLine(QPointF(c.x() - max(bp, tp) / 2 - 4, y1), QPointF(x_left - 4, y1))
        if self.shape == "box":
            self._across(p, r, c.x() - bp / 2, c.x() + bp / 2, y1 + 10, "length_mm", "길이", above=False)
            return
        label = "아랫면 지름" if self.shape == "frustum" else "지름"
        self._across(p, r, c.x() - bp / 2, c.x() + bp / 2, y1 + 10, "diameter_mm", label, above=False)
        if self.shape == "frustum":
            self._across(p, r, c.x() - tp / 2, c.x() + tp / 2, y0 - 10, "top_diameter_mm", "윗면 지름", above=True)

    def _top(self, p: QPainter, r: QRectF, scale: float) -> None:
        _h, bottom, top, fx, fy = self._sizes()
        c = r.center()
        if self.shape == "box":
            w, d = self._px(fx, scale), self._px(fy, scale)
            box = QRectF(c.x() - w / 2, c.y() - d / 2, w, d)
            self._outline(p, self._is("shape", "material"))
            p.setBrush(BODY_COLOR)
            p.drawRect(box)
            self._across(p, r, box.left(), box.right(), box.bottom() + 8, "length_mm", "길이", above=False)
            on = self._is("width_mm")
            x = box.right() + 10
            self._dim(p, QPointF(x, box.top()), QPointF(x, box.bottom()), "", on)
            self._text(p, QRectF(x + 8, c.y() - 9, r.right() - x - 8, 18), f"폭 {self.value_text('width_mm')}", on,
                       Qt.AlignLeft | Qt.AlignVCenter)
            return
        bp, tp = self._px(bottom, scale), self._px(top, scale)
        on = self._is("shape", "material")
        if self.shape == "cylinder":
            self._outline(p, on)
            p.setBrush(BODY_COLOR)
            p.drawEllipse(c, bp / 2, bp / 2)
            # 지름 치수는 원 아래(글이 원·치수선과 겹치지 않게, 직육면체·원뿔대와 같은 자리)
            self._across(p, r, c.x() - bp / 2, c.x() + bp / 2, c.y() + bp / 2 + 8, "diameter_mm", "지름", above=False)
            return
        # 원뿔대: 위에서는 윗면(옅은 색)이 보이고, 아랫면이 더 넓으면 그 둘레에 옆면이 보인다. 아랫면이 좁으면 가려져 점선
        if bp > tp:
            self._outline(p, on)
            p.setBrush(BODY_COLOR)
            p.drawEllipse(c, bp / 2, bp / 2)
        self._outline(p, on)
        p.setBrush(TOP_COLOR)
        p.drawEllipse(c, tp / 2, tp / 2)
        if bp <= tp:
            pen = QPen(ACCENT if self._is("diameter_mm") else INK, 1.6 if self._is("diameter_mm") else 1.0)
            pen.setStyle(Qt.DashLine)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(c, bp / 2, bp / 2)
        # 윗면 지름은 원 위, 아랫면 지름은 원 아래(글이 원과 겹치지 않게)
        big = max(bp, tp)
        self._across(p, r, c.x() - tp / 2, c.x() + tp / 2, c.y() - big / 2 - 10, "top_diameter_mm", "윗면 지름", above=True)
        self._across(p, r, c.x() - bp / 2, c.x() + bp / 2, c.y() + big / 2 + 10, "diameter_mm", "아랫면 지름", above=False)


JIG_DESCRIPTIONS: Mapping[str, str] = {
    "friction_static": "정적 마찰 μs: 위·아래 평판이 시편에 닿는 두 면(굵은 선)에 같은 값을 씁니다. 크면 옆면이 불룩해지고 하중이 "
                       "커집니다.",
    "friction_dynamic": "동적 마찰 μd: 두 면이 미끄러지는 동안의 마찰입니다. 비우면 정적 μs와 같습니다.",
    "friction_decay": "감쇠 DC: 미끄러지는 속도에 따라 μs에서 μd로 바뀌는 빠르기입니다. μd가 μs와 다를 때만 씁니다.",
    "mesh.size_mm": "요소 크기: 시편 요소 한 변의 크기입니다(격자). 평판 면의 요소도 같은 크기입니다.",
}
PLATEN_NOTE = f"평판: 시편의 {PLATEN_SCALE:g}배, 자동"
LOAD_NOTE = "속도 v · 질량 m (케이스별 하중)"
PLATEN_PX = 9.0                          # 평판 두께[px](설명용, 실제 두께와 무관)


class CompressionJigDiagram(CompressionDiagram):
    """압축 지그 도식: 왼쪽 = 옆에서 본 평판·시편·마찰·위 평판 하중, 오른쪽 = 위에서 본 평판과 시편 바닥. `set_values`에는
    시편 칸(`CompressionSpecimen` 필드)과 지그 칸을 함께 준다."""

    titles = ("옆에서 본 평판·시편", "위에서 본 평판")

    def describe(self, key: str) -> str:
        return JIG_DESCRIPTIONS.get(key, "") or super().describe(key)

    def value_text(self, key: str) -> str:
        if key == "friction_dynamic" and self.values.get(key) is None:
            return "= μs"
        if key == "mesh.size_mm":
            text = VariableDiagram.value_text(self, key)
            return f"{text} mm" if text else ""
        return super().value_text(key)

    def view_rects(self, w: float, h: float) -> tuple[QRectF, QRectF]:
        """좌우로 놓는다(옆면 58 %, 위에서 본 면 42 %)."""
        top, height = 22, h - 22 - CAPTION_HEIGHT
        cut = round(w * 0.58)
        return QRectF(8, top, cut - 16, height), QRectF(cut + 8, top, w - cut - 16, height)

    def _jig_scale(self, side: QRectF, top: QRectF) -> float:
        h, bottom, top_w, fx, fy = self._sizes()
        plate = PLATEN_SCALE * max(fx, fy)
        fits = ((side.width() - 150.0, max(bottom, top_w)), (side.height() - 2 * PLATEN_PX - 44.0, h),
                (top.width() - 24.0, plate), (top.height() - 34.0, plate))
        return max(min((room / mm for room, mm in fits if mm > 0), default=1.0), 1e-9)

    def paint_views(self, p: QPainter, left: QRectF, right: QRectF) -> None:
        scale = self._jig_scale(left, right)
        for draw, rect in ((self._jig_side, left), (self._jig_top, right)):
            p.save()
            draw(p, rect, scale)
            p.restore()

    def _jig_side(self, p: QPainter, r: QRectF, scale: float) -> None:
        h, bottom, top, fx, fy = self._sizes()
        hp, bp, tp = self._px(h, scale), self._px(bottom, scale), self._px(top, scale)
        plate = min(PLATEN_SCALE * max(fx, fy) * scale, r.width() - 150.0)
        cx = r.left() + 30.0 + max(plate, max(bp, tp)) / 2
        cy = r.top() + 30.0 + PLATEN_PX + hp / 2
        y0, y1 = cy - hp / 2, cy + hp / 2                              # 시편 윗면·아랫면 = 평판 면
        body = QPolygonF([QPointF(cx - tp / 2, y0), QPointF(cx + tp / 2, y0),
                          QPointF(cx + bp / 2, y1), QPointF(cx - bp / 2, y1)])
        p.setPen(QPen(INK, 1.0))
        p.setBrush(BODY_COLOR)
        p.drawPolygon(body)
        size = self._num("mesh.size_mm")                              # 요소 격자(가로줄: 층, 세로줄: 단면 칸)
        on = self._is("mesh.size_mm")
        step = size * scale
        if step >= 3.0:
            pen = QPen(ACCENT if on else FAINT, 1.0 if on else 0.6)
            p.setPen(pen)
            n = int(hp / step)
            for k in range(1, n + 1):
                y = y1 - k * step
                if y <= y0 + 0.5:
                    break
                half = (bp + (tp - bp) * (y1 - y) / max(hp, 1e-9)) / 2
                p.drawLine(QPointF(cx - half, y), QPointF(cx + half, y))
        self._dim(p, QPointF(cx + max(bp, tp) / 2 + 6, y1), QPointF(cx + max(bp, tp) / 2 + 6, y1 - max(step, 6.0)), "", on)
        self._text(p, QRectF(cx + max(bp, tp) / 2 + 12, y1 - 18, 120, 17), f"요소 {self.value_text('mesh.size_mm')}", on,
                   Qt.AlignLeft | Qt.AlignVCenter)
        # 두 평판: 아래는 고정(해칭), 위는 내려온다(화살표)
        for y, fixed in ((y1, True), (y0 - PLATEN_PX, False)):
            p.setPen(QPen(INK, 1.0))
            p.setBrush(COL["fixture"])
            p.drawRect(QRectF(cx - plate / 2, y, plate, PLATEN_PX))
            if fixed:
                self._hatch(p, cx - plate / 2, cx + plate / 2, y + PLATEN_PX)
        # 닿는 두 면의 마찰(굵은 선)과 이름
        f_on = self._is("friction_static", "friction_dynamic", "friction_decay")
        p.setPen(QPen(ACCENT if f_on else INK, 3.0 if f_on else 1.8))
        p.drawLine(QPointF(cx - tp / 2, y0), QPointF(cx + tp / 2, y0))
        p.drawLine(QPointF(cx - bp / 2, y1), QPointF(cx + bp / 2, y1))
        mu = f"μs {self.value_text('friction_static')}"
        if self.values.get("friction_dynamic") is not None:
            mu += f" · μd {self.value_text('friction_dynamic')}"
        x_text = cx + plate / 2 + 8
        for y in (y0 - PLATEN_PX / 2, y1 + PLATEN_PX / 2):
            self._text(p, QRectF(x_text, y - 9, r.right() - x_text, 18), mu, f_on, Qt.AlignLeft | Qt.AlignVCenter)
        # 위 평판의 하중(속도·질량은 케이스마다)
        ya = y0 - PLATEN_PX
        p.setPen(QPen(INK, 1.6))
        p.drawLine(QPointF(cx, ya - 22), QPointF(cx, ya - 2))
        p.drawLine(QPointF(cx, ya - 2), QPointF(cx - 4, ya - 9))
        p.drawLine(QPointF(cx, ya - 2), QPointF(cx + 4, ya - 9))
        self._text(p, QRectF(cx + 8, ya - 26, r.right() - cx - 8, 18), LOAD_NOTE, False, Qt.AlignLeft | Qt.AlignVCenter)

    def _jig_top(self, p: QPainter, r: QRectF, scale: float) -> None:
        _h, bottom, top, fx, fy = self._sizes()
        plate = PLATEN_SCALE * max(fx, fy) * scale
        c = QPointF(r.center().x(), r.top() + 4 + plate / 2)
        p.setPen(QPen(INK, 1.0))
        p.setBrush(COL["fixture"])
        p.drawRect(QRectF(c.x() - plate / 2, c.y() - plate / 2, plate, plate))
        p.setBrush(BODY_COLOR)
        if self.shape == "box":
            w, d = self._px(fx, scale), self._px(fy, scale)
            p.drawRect(QRectF(c.x() - w / 2, c.y() - d / 2, w, d))
        else:
            big = self._px(max(bottom, top), scale)
            p.drawEllipse(c, big / 2, big / 2)
        self._text(p, QRectF(r.left(), c.y() + plate / 2 + 4, r.width(), 18), PLATEN_NOTE, False, Qt.AlignCenter)


__all__ = ["BODY_COLOR", "DESCRIPTIONS", "JIG_DESCRIPTIONS", "PLATEN_NOTE", "CompressionDiagram", "CompressionJigDiagram"]
