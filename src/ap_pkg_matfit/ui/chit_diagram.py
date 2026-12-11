"""CHIT 입력 변수 도식도: 위에서 본 면(a–b)과 옆 단면(n–a)에 각 칸이 무엇인지 표시한다.

축척은 맞추지 않은 설명용 그림이다. 포커스된 칸(예: PCB 오프셋 a)은 강조색 치수선으로 그리고,
아래 설명 줄에 정의와 현재 값을 보인다.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ap_pkg_matfit.ui import theme

ACCENT = QColor("#DC2626")
INK = QColor("#334155")
FAINT = QColor("#94A3B8")
COL = {"fixture": QColor("#CBD5E1"), "pcb": QColor("#86EFAC"), "pkg": QColor("#93C5FD"), "tip": QColor("#FCD34D"),
       "rig": QColor("#E2E8F0")}

# 칸 → 설명(도식 아래 한 줄)
DESCRIPTIONS: Mapping[str, str] = {
    "offset_a_mm": "장착 중심(0, 0)에서 이 부품 중심까지 a 방향 거리. 충격 축이 -x면 a = 전역 Y.",
    "offset_b_mm": "장착 중심(0, 0)에서 이 부품 중심까지 b 방향 거리. 충격 축이 -x면 b = 전역 Z.",
    "supports.thickness_mm": "지그 지지 블록의 n 방향 두께(장착면에서 PCB 밑면까지).",
    "supports.width_mm": "지지 블록 하나의 a 방향 폭.",
    "supports.length_mm": "지지 블록의 b 방향 길이.",
    "supports.span_mm": "두 지지 블록 중심 사이 a 방향 거리.",
    "plate.thickness_mm": "받침판의 n 방향 두께.",
    "plate.size_a_mm": "받침판의 a 방향 크기.", "plate.size_b_mm": "받침판의 b 방향 크기.",
    "plate.groove_width_mm": "후면 압축 받침판 홈의 a 방향 폭(충격 축이 -x면 전역 y). 홈은 패키지 중심에 두고 "
                             "b 방향(전역 z)으로 받침판 끝까지, 깊이는 패키지 높이만큼 판다.",
    "pcb.thickness_mm": "PCB의 n 방향 두께.", "pcb.size_a_mm": "PCB의 a 방향 크기.",
    "pcb.size_b_mm": "PCB의 b 방향 크기.",
    "tip.diameter_mm": "팁 원기둥 지름.", "tip.length_mm": "팁 앞 꼭짓점에서 뒷면까지 n 방향 길이.",
    "tip.cap_radius_mm": "팁 앞면 구면 곡률 반경 R(0 = 평팁).",
    "tip.initial_gap_mm": "팁 앞 꼭짓점과 대상 면(전면: 패키지 윗면, 후면: PCB) 사이 n 방향 간격.",
}
_GROUP = {"supports": "지그 지지", "plate": "받침판", "pcb": "PCB", "placement": "패키지", "tip": "팁"}


def describe(key: str) -> str:
    g, _, f = key.partition(".")
    if f in ("offset_a_mm", "offset_b_mm"):
        return f"{_GROUP.get(g, g)} {DESCRIPTIONS[f]}"
    return DESCRIPTIONS.get(key, "")


class ChitDiagram(QWidget):
    """입력 칸 설명 도식. `set_values`(폼 값), `set_focus_key`(포커스 칸), `set_mode`(하중·시험기 PCB)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(260)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.values: dict[str, Any] = {}
        self.focus_key = ""
        self.load = "compression"
        self.rig_board = False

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

    def set_mode(self, load: str, rig_board: bool) -> None:
        self.load, self.rig_board = load or "compression", bool(rig_board)
        self.update()

    # ---------------------------------------------------------------- 그리기 도구
    def _is(self, *keys: str) -> bool:
        return self.focus_key in keys

    def _v(self, key: str) -> str:
        v = self.values.get(key)
        return "" if v is None else f" = {float(v):g}"

    def _pen(self, on: bool, w: float = 1.2) -> QPen:
        return QPen(ACCENT if on else INK, 2.2 if on else w)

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
        f = QFont(self.font())
        f.setBold(on)
        f.setPointSizeF(max(7.0, f.pointSizeF() - 0.5))
        p.setFont(f)
        mid = (a + b) / 2 + off
        p.drawText(QRectF(mid.x() - 70, mid.y() - 9, 140, 18), Qt.AlignCenter, text)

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
            f = QFont(self.font())
            f.setPointSizeF(max(7.0, f.pointSizeF() - 1))
            p.setFont(f)
            p.drawText(r.adjusted(3, 1, -2, -1), Qt.AlignLeft | Qt.AlignTop, label)

    # ---------------------------------------------------------------- 그림
    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor("#FFFFFF"))
        w, h = self.width(), self.height()
        cap = 40
        left = QRectF(8, 22, w / 2 - 16, h - 22 - cap)
        right = QRectF(w / 2 + 8, 22, w / 2 - 16, h - 22 - cap)
        p.setPen(INK)
        p.drawText(QRectF(8, 2, w / 2 - 16, 18), Qt.AlignLeft, "위에서 본 면 (a–b, 충격 방향으로 봄)")
        p.drawText(QRectF(w / 2 + 8, 2, w / 2 - 16, 18), Qt.AlignLeft,
                   "옆 단면 (n–a, 후면 압축: 받침판 홈)" if self._rear_groove() else "옆 단면 (n–a, 전면 시험)")
        self._top(p, left)
        self._side(p, right)
        # 설명 줄
        p.setPen(QPen(QColor(theme.TEXT_FAINT) if not self.focus_key else ACCENT))
        txt = describe(self.focus_key) if self.focus_key else "입력 칸을 누르면 그 값이 도식에서 빨간 치수선으로 표시됩니다."
        p.setFont(self.font())
        p.drawText(QRectF(8, h - cap + 2, w - 16, cap - 4), Qt.AlignLeft | Qt.TextWordWrap,
                   txt + (f"  (현재 값{self._v(self.focus_key)})" if self._v(self.focus_key) else ""))
        p.end()

    def _rear_groove(self) -> bool:
        return self.load == "compression" and self.values.get("side") == "rear" and not self.rig_board

    def _active_group(self) -> str:
        g = self.focus_key.partition(".")[0]
        if g in ("supports", "plate", "pcb", "placement", "tip"):
            return g
        return "pcb" if not self.rig_board else "placement"

    def _top(self, p: QPainter, r: QRectF) -> None:
        o = QPointF(r.left() + r.width() * 0.30, r.top() + r.height() * 0.70)     # 장착 중심
        # 축
        p.setPen(QPen(FAINT, 1))
        p.drawLine(QPointF(r.left() + 4, o.y()), QPointF(r.right() - 4, o.y()))
        p.drawLine(QPointF(o.x(), r.bottom() - 2), QPointF(o.x(), r.top() + 2))
        p.drawText(QPointF(r.right() - 14, o.y() - 4), "a")
        p.drawText(QPointF(o.x() + 4, r.top() + 12), "b")
        # 부품(축척 없음): 중심 위치를 일부러 원점에서 떼어 오프셋 화살표가 보이게
        cw, ch = r.width(), r.height()
        g = self._active_group()
        fixture = "supports" if self.load == "bending" else "plate"
        centers = {"pcb": QPointF(o.x() + cw * 0.22, o.y() - ch * 0.30),
                   "placement": QPointF(o.x() + cw * 0.26, o.y() - ch * 0.34),
                   "tip": QPointF(o.x() + cw * 0.30, o.y() - ch * 0.38),
                   fixture: QPointF(o.x() + cw * 0.20, o.y() - ch * 0.26)}
        c = centers["pcb"]
        pcb = QRectF(c.x() - cw * 0.30, c.y() - ch * 0.26, cw * 0.60, ch * 0.52)
        fc = centers[fixture]
        if fixture == "supports":
            span = cw * 0.44
            for sx in (-1, 1):
                rr = QRectF(fc.x() + sx * span / 2 - cw * 0.04, fc.y() - ch * 0.28, cw * 0.08, ch * 0.56)
                self._box(p, rr, COL["fixture"], dashed=True, on=self._is("supports.width_mm", "supports.length_mm"))
            on = self._is("supports.span_mm")
            self._dim(p, QPointF(fc.x() - span / 2, fc.y() + ch * 0.31), QPointF(fc.x() + span / 2, fc.y() + ch * 0.31),
                      "간격(중심)" + (self._v("supports.span_mm") if on else ""), on, QPointF(0, 10))
        else:
            rr = QRectF(fc.x() - cw * 0.34, fc.y() - ch * 0.30, cw * 0.68, ch * 0.60)
            self._box(p, rr, COL["fixture"], dashed=True, on=self._is("plate.size_a_mm", "plate.size_b_mm"))
        if self.rig_board:
            self._box(p, pcb, COL["rig"], "시험기 PCB")
        else:
            self._box(p, pcb, COL["pcb"], "PCB", on=self._is("pcb.size_a_mm", "pcb.size_b_mm"))
        pc = centers["placement"]
        pkg = QRectF(pc.x() - cw * 0.11, pc.y() - ch * 0.10, cw * 0.22, ch * 0.20)
        self._box(p, pkg, COL["pkg"], "패키지")
        if fixture == "plate" and self._rear_groove():       # 홈: 패키지 a 중심 ± 폭/2, b 방향 받침판 끝까지
            on = self._is("plate.groove_width_mm")
            gw = cw * 0.15
            p.setPen(QPen(ACCENT if on else INK, 2.0 if on else 1.2, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(pc.x() - gw, rr.top(), 2 * gw, rr.height()))
            p.setPen(self._pen(on))
            p.drawText(QPointF(pc.x() - gw + 3, rr.top() + 13), "홈")
            self._dim(p, QPointF(pc.x() - gw, rr.top() - 6), QPointF(pc.x() + gw, rr.top() - 6),
                      "홈 폭" + (self._v("plate.groove_width_mm") if on else ""), on, QPointF(0, -10))
        tc = centers["tip"]
        rad = min(cw, ch) * 0.06
        p.setPen(self._pen(self._is("tip.diameter_mm")))
        p.setBrush(QBrush(COL["tip"]))
        p.drawEllipse(tc, rad, rad)
        # 원점 표시
        p.setPen(QPen(INK, 1.6))
        p.drawLine(o + QPointF(-6, 0), o + QPointF(6, 0))
        p.drawLine(o + QPointF(0, -6), o + QPointF(0, 6))
        p.drawText(QPointF(o.x() - 40, o.y() + 16), "장착 중심 (0, 0)")
        # 활성 그룹의 오프셋 a·b 치수
        gc = centers.get(g, centers["pcb"])
        on_a, on_b = self._is(f"{g}.offset_a_mm"), self._is(f"{g}.offset_b_mm")
        p.setPen(QPen(FAINT, 1, Qt.DotLine))
        p.drawLine(QPointF(gc.x(), o.y()), gc)
        self._dim(p, QPointF(o.x(), o.y() + 26), QPointF(gc.x(), o.y() + 26),
                  f"{_GROUP[g]} 오프셋 a" + (self._v(f"{g}.offset_a_mm") if on_a else ""), on_a, QPointF(0, 11))
        self._dim(p, QPointF(gc.x() + cw * 0.36 if g != "tip" else gc.x() + 16, o.y()),
                  QPointF(gc.x() + cw * 0.36 if g != "tip" else gc.x() + 16, gc.y()),
                  "오프셋 b" + (self._v(f"{g}.offset_b_mm") if on_b else ""), on_b, QPointF(0, 0))
        p.setPen(QPen(ACCENT if (on_a or on_b) else INK, 1.4))
        p.setBrush(QBrush(ACCENT if (on_a or on_b) else INK))
        p.drawEllipse(gc, 2.6, 2.6)

    def _side(self, p: QPainter, r: QRectF) -> None:
        cw, ch = r.width(), r.height()
        base = r.bottom() - 6
        x0 = r.left() + cw * 0.10
        x1 = r.right() - cw * 0.18
        # 장착면(해칭)
        p.setPen(QPen(INK, 1.6))
        p.drawLine(QPointF(x0 - 6, base), QPointF(x1 + 6, base))
        p.setPen(QPen(FAINT, 1))
        for k in range(int((x1 - x0) / 9) + 2):
            x = x0 - 6 + k * 9
            p.drawLine(QPointF(x, base), QPointF(x - 6, base + 6))
        p.setPen(INK)
        p.drawText(QPointF(x1 - 64, base - 3), "장착면 n=0")
        u = ch / 9.0                                              # n 방향 한 칸
        mid = (x0 + x1) / 2
        # 지그
        tf = 1.6 * u
        colf = COL["rig"] if self.rig_board else COL["fixture"]
        if self.load == "bending":
            span = (x1 - x0) * 0.62
            wa = (x1 - x0) * 0.12
            for sx in (-1, 1):
                self._box(p, QRectF(mid + sx * span / 2 - wa / 2, base - tf, wa, tf), colf,
                          on=self._is("supports.width_mm"))
            tkey, lab = "supports.thickness_mm", "지지 두께"
            self._dim(p, QPointF(mid - span / 2 - wa / 2 - 10, base), QPointF(mid - span / 2 - wa / 2 - 10, base - tf),
                      "", self._is(tkey))
            if not self.rig_board:
                self._dim(p, QPointF(mid - span / 2, base - tf - 2.6 * u - 18),
                          QPointF(mid + span / 2, base - tf - 2.6 * u - 18), "간격(중심)", self._is("supports.span_mm"))
        else:
            self._box(p, QRectF(x0 + 6, base - tf, (x1 - x0) - 12, tf), colf, on=self._is("plate.size_a_mm"))
            tkey, lab = "plate.thickness_mm", "받침판 두께"
        rear = self._rear_groove()
        p.setPen(self._pen(self._is(tkey)))
        p.drawText(QPointF(x1 + 8, base - tf / 2 + 4), lab if not self.rig_board else "시험기 지그")
        # PCB
        tp = 0.9 * u
        pcb_y = base - tf - tp
        self._box(p, QRectF(x0, pcb_y, x1 - x0, tp), COL["rig"] if self.rig_board else COL["pcb"],
                  on=self._is("pcb.size_a_mm"))
        p.setPen(self._pen(self._is("pcb.thickness_mm")))
        p.drawText(QPointF(x1 + 8, pcb_y + tp / 2 + 4), "PCB 두께" if not self.rig_board else "시험기 PCB")
        # 패키지
        pk = 1.0 * u
        pw = (x1 - x0) * 0.34
        if rear:      # 후면 압축: PCB 아래 패키지가 받침판 윗면 홈(깊이 = 패키지 높이)에 들어간다
            gw = pw * 1.5
            on = self._is("plate.groove_width_mm")
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(QColor("#FFFFFF")))
            p.drawRect(QRectF(mid - gw / 2, base - tf, gw, pk))
            p.setPen(self._pen(on))
            p.drawLine(QPointF(mid - gw / 2, base - tf), QPointF(mid - gw / 2, base - tf + pk))
            p.drawLine(QPointF(mid - gw / 2, base - tf + pk), QPointF(mid + gw / 2, base - tf + pk))
            p.drawLine(QPointF(mid + gw / 2, base - tf + pk), QPointF(mid + gw / 2, base - tf))
            self._box(p, QRectF(mid - pw / 2, base - tf, pw, pk), COL["pkg"])
            p.setPen(INK)
            p.drawText(QRectF(r.left() + 8, base - tf + pk - 14, mid - gw / 2 - r.left() - 12, 14),
                       Qt.AlignRight | Qt.AlignVCenter, "홈 깊이 = 패키지 높이")
            pkg_top = pcb_y
        else:
            pkg_top = pcb_y - pk
            self._box(p, QRectF(mid - pw / 2, pkg_top, pw, pk), COL["pkg"])
            p.setPen(INK)
            p.drawText(QPointF(mid + pw / 2 + 6, pkg_top + pk / 2 + 4), "패키지")
        # 초기 간격 + 팁
        gap = 0.8 * u
        apex = pkg_top - gap
        tl = 3.2 * u
        tw = pw * 0.55
        path = QPainterPath()
        path.moveTo(mid - tw / 2, apex - tl)
        path.lineTo(mid - tw / 2, apex - 0.35 * u)
        path.quadTo(QPointF(mid, apex + 0.35 * u), QPointF(mid + tw / 2, apex - 0.35 * u))
        path.lineTo(mid + tw / 2, apex - tl)
        path.closeSubpath()
        p.setPen(self._pen(self._is("tip.cap_radius_mm")))
        p.setBrush(QBrush(COL["tip"]))
        p.drawPath(path)
        p.setPen(self._pen(self._is("tip.cap_radius_mm")))
        p.drawText(QPointF(mid - 8, apex - 0.6 * u), "R")
        self._dim(p, QPointF(mid - pw / 2 - 16, apex), QPointF(mid - pw / 2 - 16, pkg_top), "",
                  self._is("tip.initial_gap_mm"))
        p.setPen(self._pen(self._is("tip.initial_gap_mm")))
        p.drawText(QPointF(x0 - 4, apex + gap / 2 + 4), "초기 간격")
        self._dim(p, QPointF(mid + tw / 2 + 10, apex), QPointF(mid + tw / 2 + 10, apex - tl), "",
                  self._is("tip.length_mm"))
        p.setPen(self._pen(self._is("tip.length_mm")))
        p.drawText(QPointF(mid + tw / 2 + 16, apex - tl / 2 + 4), "팁 길이")
        self._dim(p, QPointF(mid - tw / 2, apex - tl - 8), QPointF(mid + tw / 2, apex - tl - 8), "지름",
                  self._is("tip.diameter_mm"), QPointF(0, -10))
        # n 축
        p.setPen(QPen(FAINT, 1))
        p.drawLine(QPointF(r.left() + 4, base), QPointF(r.left() + 4, r.top() + 4))
        p.drawText(QPointF(r.left() + 8, r.top() + 12), "n (충격 쪽)")
