"""입력 변수 도식 공통 바탕(`VariableDiagram`): 2단계 '위치 조건'·'지그·치수' 탭 아래에 보이는 설명 그림.

3점굽힘(`BendDiagram`)·소형충격(`ChitDiagram`)이 같은 색·같은 치수선·같은 설명 줄을 쓴다. 축척은 맞추지 않은
설명용 그림이다. 포커스된 칸(`set_focus_key`)은 빨간 굵은 치수선으로 그리고, 아래 설명 줄에 정의와 현재 값을 보인다.
시험별 도식은 `describe(key)`(설명)와 `paint_views(p, left, right)`(그림 두 칸)만 채운다. 그림 두 칸은 좌우 반반이고, 다르게
놓을 도식(테이프 시편: 위아래)은 `view_rects(w, h)`를 바꾼다.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ap_pkg_matfit.ui import theme

ACCENT = QColor("#DC2626")
INK = QColor("#334155")
FAINT = QColor("#94A3B8")
COL = {"fixture": QColor("#CBD5E1"), "pcb": QColor("#86EFAC"), "pkg": QColor("#93C5FD"), "tip": QColor("#FCD34D"),
       "rig": QColor("#E2E8F0"), "punch": QColor("#FDBA74")}
EMPTY_CAPTION = "입력 칸을 누르면 그 값이 도식에서 빨간 치수선으로 표시됩니다."
MIN_HEIGHT = 170             # 탭 아래 칸이 좁아도(노트북 화면) 두 그림이 읽히는 높이
CAPTION_HEIGHT = 40


class VariableDiagram(QWidget):
    """입력 칸 설명 도식 바탕. `set_values`(폼 값), `set_focus_key`(포커스 칸)."""

    titles: tuple[str, str] = ("", "")       # 왼쪽·오른쪽 그림 제목(시험별)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(MIN_HEIGHT)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.values: dict[str, Any] = {}
        self.focus_key = ""

    def sizeHint(self):  # noqa: ANN201, N802
        s = super().sizeHint()
        s.setHeight(280)
        return s

    def set_values(self, values: Mapping[str, Any]) -> None:
        self.values = dict(values)
        self.update()

    def set_focus_key(self, key: str) -> None:
        self.focus_key = key or ""
        self.update()

    # ---------------------------------------------------------------- 시험별로 채울 것
    def describe(self, key: str) -> str:
        """칸 → 설명(도식 아래 한 줄)."""
        return ""

    def view_titles(self) -> tuple[str, str]:
        return self.titles

    def value_text(self, key: str) -> str:
        """설명 줄 끝 '(현재 값 = …)'의 값 글. 값이 없으면 빈 글."""
        v = self.values.get(key)
        if v is None or isinstance(v, bool):
            return ""
        try:
            return f"{float(v):g}"
        except (TypeError, ValueError):
            return str(v)

    def paint_views(self, p: QPainter, left: QRectF, right: QRectF) -> None:
        """두 칸에 그림을 그린다."""

    # ---------------------------------------------------------------- 그리기 도구
    def _is(self, *keys: str) -> bool:
        return self.focus_key in keys

    def _v(self, key: str) -> str:
        t = self.value_text(key)
        return f" = {t}" if t else ""

    def _pen(self, on: bool, w: float = 1.2) -> QPen:
        return QPen(ACCENT if on else INK, 2.2 if on else w)

    def _small_font(self, bold: bool = False, smaller: float = 0.5) -> QFont:
        f = QFont(self.font())
        f.setBold(bold)
        f.setPointSizeF(max(7.0, f.pointSizeF() - smaller))
        return f

    def _dim(self, p: QPainter, a: QPointF, b: QPointF, text: str, on: bool, off: QPointF = QPointF(0, 0)) -> None:
        """치수선(양쪽 화살표) + 글자. 강조면 빨강·굵게."""
        p.setPen(self._pen(on))
        p.drawLine(a, b)
        for s, e in ((a, b), (b, a)):
            d = e - s
            n = max((d.x() ** 2 + d.y() ** 2) ** 0.5, 1e-9)
            ux, uy = d.x() / n, d.y() / n
            for sgn in (1, -1):
                p.drawLine(s, QPointF(s.x() + 6 * ux - 3 * sgn * uy, s.y() + 6 * uy + 3 * sgn * ux))
        if text:
            p.setFont(self._small_font(on))
            mid = (a + b) / 2 + off
            p.drawText(QRectF(mid.x() - 130, mid.y() - 9, 260, 18), Qt.AlignCenter, text)

    def _label(self, p: QPainter, at: QPointF, text: str, on: bool = False) -> None:
        p.setPen(self._pen(on))
        p.setFont(self._small_font(on))
        p.drawText(at, text)

    def _box(self, p: QPainter, r: QRectF, color: QColor, label: str = "", dashed: bool = False,
             on: bool = False) -> None:
        pen = QPen(ACCENT if on else INK, 2.0 if on else 1.0)
        if dashed:
            pen.setStyle(Qt.DashLine)
        p.setPen(pen)
        p.setBrush(QBrush(color) if not dashed else Qt.NoBrush)
        p.drawRect(r)
        if label:
            p.setPen(INK)
            p.setFont(self._small_font(smaller=1.0))
            p.drawText(r.adjusted(3, 1, -2, -1), Qt.AlignLeft | Qt.AlignTop, label)

    def _hatch(self, p: QPainter, x0: float, x1: float, y: float) -> None:
        """고정면(해칭) 선."""
        p.setPen(QPen(INK, 1.6))
        p.drawLine(QPointF(x0, y), QPointF(x1, y))
        p.setPen(QPen(FAINT, 1))
        for k in range(int((x1 - x0) / 9) + 1):
            x = x0 + 6 + k * 9
            p.drawLine(QPointF(x, y), QPointF(x - 6, y + 6))

    # ---------------------------------------------------------------- 그림
    def view_rects(self, w: float, h: float) -> tuple[QRectF, QRectF]:
        """그림 두 칸의 자리(기본 = 좌우 반반). 제목은 칸 바로 위 20 px, 설명 줄은 맨 아래 `CAPTION_HEIGHT`에 그린다."""
        top, height = 22, h - 22 - CAPTION_HEIGHT
        return QRectF(8, top, w / 2 - 16, height), QRectF(w / 2 + 8, top, w / 2 - 16, height)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#FFFFFF"))
        w, h = self.width(), self.height()
        cap = CAPTION_HEIGHT
        left, right = self.view_rects(w, h)
        p.setPen(INK)
        p.setFont(self.font())
        for r, title in zip((left, right), self.view_titles()):
            p.drawText(QRectF(r.x(), r.y() - 20, r.width(), 18), Qt.AlignLeft, title)
        p.save()
        self.paint_views(p, left, right)
        p.restore()
        # 설명 줄
        p.setPen(QPen(QColor(theme.TEXT_FAINT) if not self.focus_key else ACCENT))
        txt = self.describe(self.focus_key) if self.focus_key else EMPTY_CAPTION
        p.setFont(self.font())
        p.drawText(QRectF(8, h - cap + 2, w - 16, cap - 4), Qt.AlignLeft | Qt.TextWordWrap,
                   txt + (f"  (현재 값{self._v(self.focus_key)})" if self._v(self.focus_key) else ""))
        p.end()
