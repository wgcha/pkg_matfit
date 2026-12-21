"""3점굽힘(4점굽힘) 입력 변수 도식: 옆 단면(스팬 방향)과 위에서 본 면(굽힘선·지그 길이)에 각 칸이 무엇인지 표시한다.

소형충격(`ChitDiagram`)과 같은 바탕(`VariableDiagram`): 축척은 맞추지 않은 설명용 그림이고, 포커스된 칸은 빨간
치수선, 아래 설명 줄에 정의와 현재 값(지그 값 0 = 프로필 기본값이면 그 값)을 보인다.

값(`set_values`): kind(three_point·four_point), 지그 칸(support_span_mm·support_radius_mm·punch_radius_mm·
load_span_mm·jig_length_mm, 실제 쓰일 값), defaults(프로필 기본값을 쓰는 칸 이름들), 위치 조건(orientation·
bend_line·span_offset_mm).
"""
from __future__ import annotations

import math
from collections.abc import Mapping

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QPainter, QPen

from ap_pkg_matfit.ui.variable_diagram import ACCENT, COL, FAINT, INK, VariableDiagram

DESCRIPTIONS: Mapping[str, str] = {
    "support_span_mm": "두 지지 지그(원통) 중심 사이 거리(스팬). 0이면 솔버 실행 설정 기본값.",
    "support_radius_mm": "지지 지그 원통의 반경 R. 0이면 솔버 실행 설정 기본값.",
    "punch_radius_mm": "가압 지그 원통의 반경 R. 0이면 솔버 실행 설정 기본값.",
    "load_span_mm": "4점 굽힘 두 가압 지그 중심 사이 거리. 0이면 솔버 실행 설정 기본값.",
    "jig_length_mm": "지그 원통의 굽힘선 방향 길이(시편 폭보다 길게 둡니다). 0이면 솔버 실행 설정 기본값.",
    "orientation": "전면/후면: 전면은 가압 지그가 패키지 쪽을, 후면은 PCB 쪽을 누릅니다.",
    "bend_line": "굽힘선(지그 원통 축) 방향: 폭(W) 방향이면 스팬이 길이(L) 방향, 길이(L) 방향이면 스팬이 폭(W) 방향.",
    "span_offset_mm": "스팬 이동: 패키지 중심에서 스팬 중심까지 스팬 방향 거리. 지지·가압 지그를 함께 옮깁니다.",
}
JIG_KEYS = ("support_span_mm", "support_radius_mm", "punch_radius_mm", "load_span_mm", "jig_length_mm")
_SIDE = {"front": "전면", "rear": "후면"}
_LINE = {"along_width": "폭(W) 방향", "along_length": "길이(L) 방향"}
PUNCH_LINE = COL["punch"].darker(115)                   # 위에서 본 면의 가압선


class BendDiagram(VariableDiagram):
    """굽힘 입력 칸 설명 도식(위치 조건·지그·치수 탭 아래)."""

    def describe(self, key: str) -> str:
        return DESCRIPTIONS.get(key, "")

    def view_titles(self) -> tuple[str, str]:
        line = _LINE.get(str(self.values.get("bend_line")), _LINE["along_width"])
        return "옆 단면 (스팬 방향, 굽힘선에 수직)", f"위에서 본 면 (굽힘선 = {line})"

    def value_text(self, key: str) -> str:
        v = self.values.get(key)
        if key == "orientation":
            return _SIDE.get(str(v), "")
        if key == "bend_line":
            return _LINE.get(str(v), "")
        t = super().value_text(key)
        if t and key in set(self.values.get("defaults") or ()):
            return f"기본(솔버 실행 설정) {t}"
        return t

    @property
    def four_point(self) -> bool:
        return self.values.get("kind") == "four_point"

    def _shift(self, unit: float) -> float:
        """스팬 이동(그림 위치): 값의 부호만 따르고 크기는 고정(설명용). 0이면 포커스일 때만 떼어 보인다."""
        off = float(self.values.get("span_offset_mm") or 0.0)
        if off:
            return unit if off > 0 else -unit
        return unit if self._is("span_offset_mm") else 0.0

    def paint_views(self, p: QPainter, left: QRectF, right: QRectF) -> None:
        for draw, rect in ((self._side, left), (self._top, right)):
            p.save()                        # 강조 글꼴(굵게)이 다음 그림으로 넘어가지 않게
            draw(p, rect)
            p.restore()

    # ---------------------------------------------------------------- 옆 단면
    def _side(self, p: QPainter, r: QRectF) -> None:
        cw, ch = r.width(), r.height()
        x0, x1 = r.left() + cw * 0.03, r.right() - cw * 0.03
        pkc = (x0 + x1) / 2                                  # 패키지 중심
        t = max(ch * 0.20, 24.0)
        y_top = r.top() + ch * 0.36
        y_bot = y_top + t
        rear = self.values.get("orientation") == "rear"
        on_side = self._is("orientation")
        bands = (("PCB 쪽", COL["pcb"]), ("패키지 쪽", COL["pkg"])) if rear else \
            (("패키지 쪽", COL["pkg"]), ("PCB 쪽", COL["pcb"]))
        for k, (lab, color) in enumerate(bands):
            band = QRectF(x0, y_top + k * t / 2, x1 - x0, t / 2)
            self._box(p, band, color, on=on_side)
            p.setPen(ACCENT if on_side else INK)
            p.setFont(self._small_font(on_side, 1.5))
            p.drawText(band.adjusted(4, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, lab)
        # 스팬 중심(지지·가압 지그 함께 이동)
        sc = pkc + self._shift(cw * 0.08)
        span = (x1 - x0) * 0.68
        rs = rp = max(min(ch * 0.07, 13.0), 6.0)
        on_sr, on_pr = self._is("support_radius_mm"), self._is("punch_radius_mm")
        on_span = self._is("support_span_mm")
        for sx in (-1, 1):
            c = QPointF(sc + sx * span / 2, y_bot + rs)
            p.setPen(self._pen(on_sr or on_span))
            p.setBrush(QBrush(COL["fixture"]))
            p.drawEllipse(c, rs, rs)
            self._hatch(p, c.x() - rs - 4, c.x() + rs + 4, y_bot + 2 * rs + 1)
        cr = QPointF(sc + span / 2, y_bot + rs)              # 지지 R: 오른쪽 원통 반경선
        self._dim_radius(p, cr, rs, -45.0, on_sr)
        self._label(p, QPointF(cr.x() + rs + 4, cr.y() + 4), "지지 R", on_sr)
        ys = y_bot + 2 * rs + 14
        self._dim(p, QPointF(sc - span / 2, ys), QPointF(sc + span / 2, ys),
                  "지지 스팬" + (self._v("support_span_mm") if on_span else ""), on_span, QPointF(0, 11))
        # 가압 지그(3점: 가운데 하나, 4점: 가압 스팬 양쪽 둘)
        on_ls = self._is("load_span_mm")
        lspan = span * 0.40
        px = (sc - lspan / 2, sc + lspan / 2) if self.four_point else (sc,)
        for x in px:
            c = QPointF(x, y_top - rp)
            p.setPen(self._pen(on_pr or on_ls))
            p.setBrush(QBrush(COL["punch"]))
            p.drawEllipse(c, rp, rp)
        cp = QPointF(px[-1], y_top - rp)
        self._dim_radius(p, cp, rp, 45.0, on_pr)
        self._label(p, QPointF(cp.x() + rp + 4, cp.y() + 2), "가압 R", on_pr)
        ya = y_top - 2 * rp - 3                               # 하중 화살표
        p.setPen(QPen(INK, 1.4))
        for x in px:
            p.drawLine(QPointF(x, ya - 16), QPointF(x, ya))
            p.drawLine(QPointF(x, ya), QPointF(x - 4, ya - 6))
            p.drawLine(QPointF(x, ya), QPointF(x + 4, ya - 6))
        if self.four_point:
            self._dim(p, QPointF(px[0], ya - 20), QPointF(px[1], ya - 20),
                      "가압 스팬" + (self._v("load_span_mm") if on_ls else ""), on_ls, QPointF(0, -10))
        else:
            self._label(p, QPointF(sc + 6, ya - 6), "가압")
        # 패키지 중심선·스팬 이동: 글은 시편 띠 안(위 띠 = 패키지 중심, 아래 띠 = 스팬 이동), 이동 반대쪽
        on_off = self._is("span_offset_mm")
        p.setPen(QPen(INK, 1, Qt.DashDotLine))
        p.drawLine(QPointF(pkc, y_top - 6), QPointF(pkc, y_bot + 2 * rs + 4))
        away = -1.0 if sc > pkc else 1.0
        texts = [("패키지 중심", False)]
        if sc != pkc:
            p.setPen(QPen(ACCENT if on_off else INK, 1, Qt.DashDotLine))
            p.drawLine(QPointF(sc, y_top - 2 * rp), QPointF(sc, y_bot + 2 * rs + 4))
            self._dim(p, QPointF(pkc, y_top + t / 2), QPointF(sc, y_top + t / 2), "", on_off)
            texts.append(("스팬 이동" + (self._v("span_offset_mm") if on_off else ""), on_off))
        for k, (text, on) in enumerate(texts):
            p.setPen(self._pen(on))
            p.setFont(self._small_font(on, 1.5))
            band = QRectF(pkc - 164, y_top + k * t / 2, 160, t / 2) if away < 0 else \
                QRectF(pkc + 4, y_top + k * t / 2, 160, t / 2)
            p.drawText(band, (Qt.AlignRight if away < 0 else Qt.AlignLeft) | Qt.AlignVCenter, text)

    def _dim_radius(self, p: QPainter, c: QPointF, rad: float, deg: float, on: bool) -> None:
        """원 중심에서 둘레까지 반경선."""
        a = math.radians(deg)
        e = QPointF(c.x() + rad * math.cos(a), c.y() - rad * math.sin(a))
        p.setPen(self._pen(on))
        p.drawLine(c, e)
        p.setBrush(QBrush(ACCENT if on else INK))
        p.drawEllipse(c, 1.6, 1.6)

    # ---------------------------------------------------------------- 위에서 본 면
    def _top(self, p: QPainter, r: QRectF) -> None:
        cw, ch = r.width(), r.height()
        c = QPointF(r.left() + cw * 0.58, r.top() + ch * 0.50)
        lw, ww = cw * 0.56, ch * 0.44                         # 패키지 길이(L)·폭(W) 그림 크기
        pkg = QRectF(c.x() - lw / 2, c.y() - ww / 2, lw, ww)
        self._box(p, pkg, COL["pkg"], "패키지")
        # 방향 표시(왼쪽): L →, W ↑
        o = QPointF(r.left() + 8, c.y() + ww / 2)
        p.setPen(QPen(FAINT, 1.2))
        p.setFont(self._small_font(smaller=1.0))
        for e in (QPointF(o.x() + 26, o.y()), QPointF(o.x(), o.y() - 26)):
            p.drawLine(o, e)
            d = e - o
            ux, uy = d.x() / 26, d.y() / 26
            for sgn in (1, -1):
                p.drawLine(e, QPointF(e.x() - 6 * ux - 3 * sgn * uy, e.y() - 6 * uy + 3 * sgn * ux))
        p.drawText(QPointF(o.x() + 29, o.y() + 4), "L(길이)")
        p.drawText(QPointF(o.x() - 2, o.y() - 30), "W(폭)")
        along_length = self.values.get("bend_line") == "along_length"
        on_line, on_len = self._is("bend_line"), self._is("jig_length_mm")
        on_span = self._is("support_span_mm")
        if along_length:                                     # 굽힘선 = L 방향, 스팬 = W 방향
            span, jl = ww * 0.80, lw * 1.18
            sc = c.y() + self._shift(ch * 0.05)
        else:                                                # 굽힘선 = W 방향, 스팬 = L 방향
            span, jl = lw * 0.70, ww * 1.50
            sc = c.x() + self._shift(cw * 0.05)
        lspan = span * 0.40
        pos = (sc - span / 2, sc + span / 2)
        ppos = (sc - lspan / 2, sc + lspan / 2) if self.four_point else (sc,)

        def seg(v: float) -> tuple[QPointF, QPointF]:
            if along_length:
                return QPointF(c.x() - jl / 2, v), QPointF(c.x() + jl / 2, v)
            return QPointF(v, c.y() - jl / 2), QPointF(v, c.y() + jl / 2)

        for v in pos:                                        # 지지 지그(아래쪽, 점선)
            p.setPen(QPen(ACCENT if (on_span or on_len) else FAINT, 4.0 if on_span else 3.0, Qt.DashLine))
            p.drawLine(*seg(v))
        for v in ppos:                                       # 가압 지그(위쪽) = 굽힘선
            p.setPen(QPen(ACCENT if (on_line or on_len) else PUNCH_LINE, 5.0))
            p.drawLine(*seg(v))
        a, b = seg(ppos[0])
        line_text = "굽힘선(가압)" + (self._v("bend_line") if on_line else "")
        if along_length:                                     # 가압선 오른쪽 끝 위, 지그 길이는 맨 위 지지선 위
            p.setPen(self._pen(on_line))
            p.setFont(self._small_font(on_line))
            p.drawText(QRectF(b.x() - 200, b.y() - 17, 200, 14), Qt.AlignRight | Qt.AlignBottom, line_text)
            yd = min(pos) - 8
            self._dim(p, QPointF(c.x() - jl / 2, yd), QPointF(c.x() + jl / 2, yd),
                      "지그 길이" + (self._v("jig_length_mm") if on_len else ""), on_len, QPointF(0, -10))
        else:                                                # 가압선 위 끝 위 가운데, 지그 길이는 오른쪽 지지선 밖
            p.setPen(self._pen(on_line))
            p.setFont(self._small_font(on_line))
            p.drawText(QRectF(a.x() - 90, a.y() - 16, 180, 14), Qt.AlignCenter | Qt.AlignBottom, line_text)
            xd = max(pos) + 12
            self._dim(p, QPointF(xd, c.y() - jl / 2), QPointF(xd, c.y() + jl / 2), "", on_len)
            self._label(p, QPointF(min(xd + 4, r.right() - 52), c.y() + jl / 2 + 12),
                        "지그 길이" + (self._v("jig_length_mm") if on_len else ""), on_len)
        # 범례
        p.setFont(self._small_font(smaller=1.0))
        y = r.bottom() - 2
        p.setPen(QPen(FAINT, 3.0, Qt.DashLine))
        p.drawLine(QPointF(r.left() + 4, y - 4), QPointF(r.left() + 22, y - 4))
        p.setPen(INK)
        p.drawText(QPointF(r.left() + 26, y), "지지 지그(아래)")
        p.setPen(QPen(PUNCH_LINE, 5.0))
        p.drawLine(QPointF(r.left() + 120, y - 4), QPointF(r.left() + 138, y - 4))
        p.setPen(INK)
        p.drawText(QPointF(r.left() + 142, y), "가압 지그(위)")
