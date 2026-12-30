"""CHIT 입력 변수 도식도: 위에서 본 면(a–b)과 옆 단면(n–a)에 각 칸이 무엇인지 표시한다.

축척은 맞추지 않은 설명용 그림이다. 포커스된 칸(예: PCB 오프셋 a)은 강조색 치수선으로 그리고,
아래 설명 줄에 정의와 현재 값을 보인다. 색·치수선·설명 줄은 3점굽힘 도식과 같은 바탕(`VariableDiagram`).
"""
from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from ap_pkg_matfit.domain.labels import DIRECT_CONTACT_KO, DIRECT_NAME
from ap_pkg_matfit.ui.chit_model import PIN, tip_shape
from ap_pkg_matfit.ui.variable_diagram import ACCENT, COL, FAINT, INK, VariableDiagram

__all__ = ["ACCENT", "COL", "DESCRIPTIONS", "FAINT", "INK", "ChitDiagram", "describe"]

_POINT = "타점 {0}: 패키지 중심에서 팁 축까지 {0} 방향 거리. 시험기·팁은 그대로 두고 {1}를 옮깁니다."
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
                             "b 방향(전역 z)으로 받침판 끝까지, 깊이는 패키지 높이 + 음각 오프셋만큼 판다.",
    "plate.groove_offset_mm": "후면 압축 받침판 홈을 패키지 높이보다 더 판 깊이 = 처음에 패키지 윗면과 홈 바닥 사이의 틈. "
                              "0 = 닿은 채 시작.",
    "pcb.thickness_mm": "PCB의 n 방향 두께.", "pcb.size_a_mm": "PCB의 a 방향 크기.",
    "pcb.size_b_mm": "PCB의 b 방향 크기.",
    "tip.diameter_mm": "팁 원기둥 지름(돌출 핀형이면 몸통 지름).",
    "tip.length_mm": "팁 앞 꼭짓점에서 뒷면까지 n 방향 길이(돌출 핀형이면 돌출 길이를 포함).",
    "tip.pin_diameter_mm": "몸통 충격면 가운데에 튀어나온 원기둥(핀)의 지름.",
    "tip.pin_length_mm": "몸통 앞면에서 핀 끝 꼭짓점까지 n 방향 길이(둥근 끝을 포함).",
    "tip.cap_radius_mm": "때리는 끝의 구면 곡률 반경 R(0 = 평팁). 돌출 핀형이면 핀 끝의 R이고, 핀 반지름과 같으면 반구.",
    "tip.initial_gap_mm": "팁 앞 꼭짓점과 대상 면(전면: 패키지 윗면, 후면: PCB) 사이 n 방향 간격.",
    # 위치 조건 탭
    "load": "하중 조건: 압축 = 받침판 위의 PCB·패키지를 팁이 누릅니다, 굽힘 = 두 지지 블록 사이의 PCB를 팁이 칩니다, "
            f"{DIRECT_NAME} = 지그·PCB 없이 시험기 충격면에 놓은 패키지를 팁이 칩니다.",
    "side": "방향: 전면 = 팁이 패키지 쪽(패키지 윗면)을, 후면 = PCB 쪽을 칩니다.",
    "direct_contact": "충격면 연결: TIED = 패키지를 충격면에 붙입니다, 접촉만 = 닿아 있기만 해서 미끄러지거나 떨어질 수 "
                      "있습니다(마찰은 '지그·치수' 탭).",
    "point.a": _POINT.format("a", "지그·PCB·패키지"),
    "point.b": _POINT.format("b", "지그·PCB·패키지"),
}
_GROUP = {"supports": "지그 지지", "plate": "받침판", "pcb": "PCB", "placement": "패키지", "tip": "팁"}


# 탄성 재료 칸(지지·받침판·PCB) → 설명
_ELASTIC: Mapping[str, str] = {"e_mpa": "재료의 탄성계수 E [MPa].", "nu": "재료의 포아송비 ν(0 이상 0.5 미만).",
                               "rho": "재료의 밀도 ρ [g/cm³]."}


# 직접 부착에서 말이 다른 칸(PCB·지그가 없다)
_DIRECT: Mapping[str, str] = {
    "side": "방향: 전면 = 팁이 패키지 윗면을 칩니다, 후면 = 패키지를 뒤집어 놓고 밑면을 칩니다.",
    "tip.initial_gap_mm": "팁 앞 꼭짓점과 팁이 치는 패키지 면 사이 n 방향 간격.",
    "point.a": _POINT.format("a", "패키지"), "point.b": _POINT.format("b", "패키지"),
}


def describe(key: str, load: str = "") -> str:
    if load == "direct" and key in _DIRECT:
        return _DIRECT[key]
    g, _, f = key.partition(".")
    if f in ("offset_a_mm", "offset_b_mm"):
        return f"{_GROUP.get(g, g)} {DESCRIPTIONS[f]}"
    if f in _ELASTIC:
        return f"{_GROUP.get(g, g)} {_ELASTIC[f]}"
    return DESCRIPTIONS.get(key, "")


class ChitDiagram(VariableDiagram):
    """CHIT 입력 칸 설명 도식. `set_values`(폼 값 + side·타점), `set_focus_key`(포커스 칸), `set_mode`(하중·시험기 PCB)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.load = "compression"
        self.rig_board = False

    def set_mode(self, load: str, rig_board: bool) -> None:
        self.load, self.rig_board = load or "compression", bool(rig_board)
        self.update()

    def describe(self, key: str) -> str:
        return describe(key, self.load)

    def value_text(self, key: str) -> str:
        if key == "direct_contact":
            return DIRECT_CONTACT_KO.get(str(self.values.get(key)), "")
        if key in ("load", "side"):
            return ""                       # 설명 줄이 이미 둘 다 설명한다
        return super().value_text(key)

    def view_titles(self) -> tuple[str, str]:
        rear = self.values.get("side") == "rear"
        side = (f"옆 단면 (n–a, {DIRECT_NAME} {'후면: 뒤집은 패키지' if rear else '전면'})" if self.load == "direct"
                else "옆 단면 (n–a, 후면 압축: 받침판 홈)" if self._rear_groove()
                else "옆 단면 (n–a, 후면 굽힘: 팁이 PCB 쪽)" if self._rear_bend()
                else "옆 단면 (n–a, 전면 시험)")
        return "위에서 본 면 (a–b, 충격 방향으로 봄)", side

    def paint_views(self, p: QPainter, left: QRectF, right: QRectF) -> None:
        for draw, rect in ((self._top, left), (self._side, right)):
            p.save()                        # 강조 글꼴(굵게)이 다음 그림으로 넘어가지 않게
            draw(p, rect)
            p.restore()

    def _rear_groove(self) -> bool:
        return self.load == "compression" and self.values.get("side") == "rear" and not self.rig_board

    def _rear_bend(self) -> bool:
        return self.load == "bending" and self.values.get("side") == "rear"

    def _pin(self) -> bool:
        return tip_shape(self.values) == PIN

    def _material(self, group: str) -> bool:
        """그 부품의 재료 칸(E·ν·ρ)을 보고 있는가: 부품 테두리를 강조한다."""
        return self._is(*(f"{group}.{k}" for k in _ELASTIC))

    def _active_group(self) -> str:
        g = self.focus_key.partition(".")[0]
        if g in ("supports", "plate", "pcb", "placement", "tip"):
            return g
        return "placement" if self.rig_board or self.load == "direct" else "pcb"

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
        point = self._is("point.a", "point.b")              # 타점: 패키지 중심 → 팁 축
        fixture = "supports" if self.load == "bending" else "plate"
        centers = {"pcb": QPointF(o.x() + cw * 0.22, o.y() - ch * 0.30),
                   "placement": QPointF(o.x() + cw * 0.26, o.y() - ch * 0.34),
                   "tip": QPointF(o.x() + cw * (0.36 if point else 0.30), o.y() - ch * (0.46 if point else 0.38)),
                   fixture: QPointF(o.x() + cw * 0.20, o.y() - ch * 0.26)}
        c = centers["pcb"]
        pcb = QRectF(c.x() - cw * 0.30, c.y() - ch * 0.26, cw * 0.60, ch * 0.52)
        fc = centers[fixture]
        if fixture == "supports":
            span = cw * 0.44
            for sx in (-1, 1):
                rr = QRectF(fc.x() + sx * span / 2 - cw * 0.04, fc.y() - ch * 0.28, cw * 0.08, ch * 0.56)
                self._box(p, rr, COL["fixture"], dashed=True,
                          on=self._is("supports.width_mm", "supports.length_mm") or self._material("supports"))
            on = self._is("supports.span_mm")
            self._dim(p, QPointF(fc.x() - span / 2, fc.y() + ch * 0.31), QPointF(fc.x() + span / 2, fc.y() + ch * 0.31),
                      "간격(중심)" + (self._v("supports.span_mm") if on else ""), on, QPointF(0, 10))
        elif self.load != "direct":
            rr = QRectF(fc.x() - cw * 0.34, fc.y() - ch * 0.30, cw * 0.68, ch * 0.60)
            self._box(p, rr, COL["fixture"], dashed=True,
                      on=self._is("plate.size_a_mm", "plate.size_b_mm") or self._material("plate"))
        if self.load == "direct":       # 지그·PCB 대신 장착 중심에 고정된 시험기 충격면
            self._box(p, QRectF(o.x() - cw * 0.26, r.top() + 2, cw * 0.88, o.y() + 20 - r.top() - 2), COL["rig"],
                      "시험기 충격면")
            p.setPen(QPen(FAINT, 1))            # 면이 가린 축을 다시
            p.drawLine(QPointF(o.x() - cw * 0.26, o.y()), QPointF(o.x() + cw * 0.62, o.y()))
            p.drawLine(QPointF(o.x(), o.y() + 20), QPointF(o.x(), r.top() + 18))
        elif self.rig_board:
            self._box(p, pcb, COL["rig"], "시험기 PCB")
        else:
            self._box(p, pcb, COL["pcb"], "PCB",
                      on=self._is("pcb.size_a_mm", "pcb.size_b_mm") or self._material("pcb"))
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
        if self._pin():
            p.setPen(self._pen(self._is("tip.pin_diameter_mm")))
            p.drawEllipse(tc, rad * 0.35, rad * 0.35)
        # 원점 표시
        p.setPen(QPen(INK, 1.6))
        p.drawLine(o + QPointF(-6, 0), o + QPointF(6, 0))
        p.drawLine(o + QPointF(0, -6), o + QPointF(0, 6))
        p.drawText(QPointF(o.x() - 40, o.y() + 16), "장착 중심 (0, 0)")
        if point:                                           # 타점 a·b: 패키지 중심에서 팁 축까지
            on_a, on_b = self._is("point.a"), self._is("point.b")
            p.setPen(QPen(FAINT, 1, Qt.DotLine))
            p.drawLine(pc, QPointF(tc.x(), pc.y()))
            p.drawLine(QPointF(tc.x(), pc.y()), tc)
            self._dim(p, QPointF(pc.x(), pc.y() + ch * 0.13), QPointF(tc.x(), pc.y() + ch * 0.13),
                      "타점 a" + (self._v("point.a") if on_a else ""), on_a, QPointF(0, 11))
            self._dim(p, QPointF(tc.x() + rad + 10, pc.y()), QPointF(tc.x() + rad + 10, tc.y()),
                      "타점 b" + (self._v("point.b") if on_b else ""), on_b, QPointF(34, 0))
            for c0 in (pc, tc):
                p.setPen(QPen(ACCENT, 1.4))
                p.setBrush(QBrush(ACCENT))
                p.drawEllipse(c0, 2.6, 2.6)
            return
        # 활성 그룹의 오프셋 a·b 치수
        gc = centers.get(g, centers["pcb"])
        on_a, on_b = self._is(f"{g}.offset_a_mm"), self._is(f"{g}.offset_b_mm")
        p.setPen(QPen(FAINT, 1, Qt.DotLine))
        p.drawLine(QPointF(gc.x(), o.y()), gc)
        self._dim(p, QPointF(o.x(), o.y() + 26), QPointF(gc.x(), o.y() + 26),
                  f"{_GROUP[g]} 오프셋 a" + (self._v(f"{g}.offset_a_mm") if on_a else ""), on_a, QPointF(0, 11))
        xb = gc.x() + (16 if g == "tip" else cw * (0.20 if self.load == "direct" else 0.36))
        self._dim(p, QPointF(xb, o.y()), QPointF(xb, gc.y()),
                  "오프셋 b" + (self._v(f"{g}.offset_b_mm") if on_b else ""), on_b, QPointF(0, 0))
        p.setPen(QPen(ACCENT if (on_a or on_b) else INK, 1.4))
        p.setBrush(QBrush(ACCENT if (on_a or on_b) else INK))
        p.drawEllipse(gc, 2.6, 2.6)

    def _side(self, p: QPainter, r: QRectF) -> None:
        cw, ch = r.width(), r.height()
        base = r.bottom() - 6
        x0 = r.left() + cw * 0.10
        x1 = r.right() - cw * 0.25                           # 오른쪽 글(PCB 두께·받침판 두께) 자리
        # 장착면(해칭)
        p.setPen(QPen(INK, 1.6))
        p.drawLine(QPointF(x0 - 6, base), QPointF(x1 + 6, base))
        p.setPen(QPen(FAINT, 1))
        for k in range(int((x1 - x0) / 9) + 2):
            x = x0 - 6 + k * 9
            p.drawLine(QPointF(x, base), QPointF(x - 6, base + 6))
        p.setPen(INK)
        if self.load in ("bending", "direct"):      # 지지 블록 사이(후면이면 패키지)·충격면 연결 글을 비워 둔다: 왼쪽 끝에 짧게
            p.drawText(QPointF(r.left() + cw * 0.08, base - 3), "n=0")
        else:
            p.drawText(QPointF(x1 - 64, base - 3), "장착면 n=0")
        u = ch / 9.0                                              # n 방향 한 칸
        mid = (x0 + x1) / 2
        if self.load == "direct":
            pw = (x1 - x0) * 0.42
            pkg_top = self._direct_side(p, x0, x1, base, u, pw)
            self._tip_side(p, r, mid, x0, u, pw, pkg_top)
            self._n_axis(p, r, base)
            return
        # 지그
        tf = 1.6 * u
        colf = COL["rig"] if self.rig_board else COL["fixture"]
        if self.load == "bending":
            span = (x1 - x0) * 0.62
            wa = (x1 - x0) * 0.12
            for sx in (-1, 1):
                self._box(p, QRectF(mid + sx * span / 2 - wa / 2, base - tf, wa, tf), colf,
                          on=self._is("supports.width_mm") or self._material("supports"))
            tkey, lab = "supports.thickness_mm", "지지 두께"
            self._dim(p, QPointF(mid - span / 2 - wa / 2 - 10, base), QPointF(mid - span / 2 - wa / 2 - 10, base - tf),
                      "", self._is(tkey))
            if not self.rig_board:
                self._dim(p, QPointF(mid - span / 2, base - 3), QPointF(mid + span / 2, base - 3), "",
                          self._is("supports.span_mm"))         # 지지 블록 높이(글은 위에서 본 면에)
        else:
            self._box(p, QRectF(x0 + 6, base - tf, (x1 - x0) - 12, tf), colf,
                      on=self._is("plate.size_a_mm") or self._material("plate"))
            tkey, lab = "plate.thickness_mm", "받침판 두께"
        rear = self._rear_groove()
        on_off = rear and self._is("plate.groove_offset_mm")
        if not on_off:                  # 음각 오프셋을 볼 때는 이 자리에 그 이름을 적는다
            p.setPen(self._pen(self._is(tkey)))
            p.drawText(QPointF(x1 + 8, base - tf / 2 + 4), lab if not self.rig_board else "시험기 지그")
        # PCB
        tp = 0.9 * u
        pcb_y = base - tf - tp
        self._box(p, QRectF(x0, pcb_y, x1 - x0, tp), COL["rig"] if self.rig_board else COL["pcb"],
                  on=self._is("pcb.size_a_mm") or self._material("pcb"))
        p.setPen(self._pen(self._is("pcb.thickness_mm")))
        p.drawText(QPointF(x1 + 8, pcb_y + tp / 2 + 4), "PCB 두께" if not self.rig_board else "시험기 PCB")
        # 패키지
        pk = 1.0 * u
        pw = (x1 - x0) * 0.34
        if self._rear_bend():     # 후면 굽힘: 패키지는 PCB 아래(두 지지 블록 사이), 팁은 PCB 윗면을 친다
            self._box(p, QRectF(mid - pw / 2, pcb_y + tp, pw, min(pk, tf - 2)), COL["pkg"], "패키지")
            pkg_top = pcb_y
        elif rear:      # 후면 압축: PCB 아래 패키지가 받침판 윗면 홈(깊이 = 패키지 높이 + 음각 오프셋)에 들어간다
            gw = pw * 1.5
            on = self._is("plate.groove_width_mm")
            gap_n = 0.4 * u if on_off or float(self.values.get("plate.groove_offset_mm") or 0.0) > 0 else 0.0
            floor = base - tf + pk + gap_n
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(QColor("#FFFFFF")))
            p.drawRect(QRectF(mid - gw / 2, base - tf, gw, pk + gap_n))
            p.setPen(self._pen(on))
            p.drawLine(QPointF(mid - gw / 2, base - tf), QPointF(mid - gw / 2, floor))
            p.drawLine(QPointF(mid - gw / 2, floor), QPointF(mid + gw / 2, floor))
            p.drawLine(QPointF(mid + gw / 2, floor), QPointF(mid + gw / 2, base - tf))
            self._box(p, QRectF(mid - pw / 2, base - tf, pw, pk), COL["pkg"])
            p.setPen(INK)
            p.drawText(QRectF(r.left() + 8, floor - 14, mid - gw / 2 - r.left() - 12, 14),
                       Qt.AlignRight | Qt.AlignVCenter, "홈 깊이")
            if on_off:                  # 패키지 윗면 ↔ 홈 바닥 틈
                p.fillRect(QRectF(mid - pw / 2, floor - gap_n, pw, gap_n), ACCENT)
                y = floor - gap_n / 2
                p.setPen(QPen(ACCENT, 1))
                p.drawLine(QPointF(mid + pw / 2, y), QPointF(x1 + 6, y))
                p.save()                # 굵은 글꼴이 아래 그림으로 넘어가지 않게
                self._label(p, QPointF(x1 + 8, y + 4), "음각 오프셋", True)
                p.restore()
            pkg_top = pcb_y
        else:
            pkg_top = pcb_y - pk
            self._box(p, QRectF(mid - pw / 2, pkg_top, pw, pk), COL["pkg"])
            p.setPen(INK)
            p.drawText(QPointF(mid + pw / 2 + 6, pkg_top + pk / 2 + 4), "패키지")
        self._tip_side(p, r, mid, x0, u, pw, pkg_top)
        self._n_axis(p, r, base)

    def _direct_side(self, p: QPainter, x0: float, x1: float, base: float, u: float, pw: float) -> float:
        """직접 부착의 옆 단면: 장착면(n = 0)에 바로 놓인 패키지와 그 사이 연결(TIED = 채운 띠, 접촉만 = 점선). 패키지 윗면 y."""
        mid, on = (x0 + x1) / 2, self._is("direct_contact")
        pk = 2.0 * u
        rear = self.values.get("side") == "rear"
        self._box(p, QRectF(mid - pw / 2, base - pk, pw, pk), COL["pkg"], "패키지(뒤집음)" if rear else "패키지",
                  on=self._is("side"))
        tied = self.values.get("direct_contact", "tied") == "tied"
        color = ACCENT if on else INK
        if tied:
            p.fillRect(QRectF(mid - pw / 2, base - 4, pw, 4), color)
        else:
            p.setPen(QPen(color, 3.0 if on else 2.0, Qt.DotLine))
            p.drawLine(QPointF(mid - pw / 2, base - 1.5), QPointF(mid + pw / 2, base - 1.5))
        y = base - pk / 2
        p.setPen(QPen(color, 1))
        p.drawLine(QPointF(mid + pw / 2, base - 2), QPointF(mid + pw / 2 + 12, y))
        p.save()
        self._label(p, QPointF(mid + pw / 2 + 15, y + 4), DIRECT_CONTACT_KO["tied" if tied else "automatic"], on)
        p.restore()
        return base - pk

    def _tip_side(self, p: QPainter, r: QRectF, mid: float, x0: float, u: float, pw: float, pkg_top: float) -> None:
        """초기 간격 + 팁."""
        gap = 0.8 * u
        apex = pkg_top - gap
        tl = 3.2 * u
        tw = pw * 0.55
        pin = self._pin()
        half = tw * 0.17 if pin else tw / 2                       # 때리는 끝의 반폭
        rise = 0.35 * u
        shoulder = apex - 1.7 * u                                 # 핀형: 몸통 앞면
        path = QPainterPath()
        path.moveTo(mid - tw / 2, apex - tl)
        if pin:
            path.lineTo(mid - tw / 2, shoulder)
            path.lineTo(mid - half, shoulder)
        path.lineTo(mid - half, apex - rise)
        path.quadTo(QPointF(mid, apex + rise), QPointF(mid + half, apex - rise))
        if pin:
            path.lineTo(mid + half, shoulder)
            path.lineTo(mid + tw / 2, shoulder)
        path.lineTo(mid + tw / 2, apex - tl)
        path.closeSubpath()
        p.setPen(self._pen(self._is("tip.cap_radius_mm")))
        p.setBrush(QBrush(COL["tip"]))
        p.drawPath(path)
        p.setPen(self._pen(self._is("tip.cap_radius_mm")))
        p.drawText(QPointF(mid - half - 14, apex - 1) if pin else QPointF(mid - 8, apex - 0.6 * u), "R")
        if pin:
            on_d, on_l = self._is("tip.pin_diameter_mm"), self._is("tip.pin_length_mm")
            y = apex - 0.85 * u
            self._dim(p, QPointF(mid - half, y), QPointF(mid + half, y), "", on_d)
            self._dim(p, QPointF(mid - tw / 2 - 6, apex), QPointF(mid - tw / 2 - 6, shoulder), "", on_l)
            p.save()                    # 굵은 글꼴이 아래 그림으로 넘어가지 않게
            p.setPen(self._pen(on_l))
            p.setFont(self._small_font(on_l))
            p.drawText(QRectF(r.left(), (apex + shoulder) / 2 - 9, mid - tw / 2 - 11 - r.left(), 18),
                       Qt.AlignRight | Qt.AlignVCenter, "돌출 길이")
            p.setPen(QPen(ACCENT if on_d else FAINT, 1))
            p.drawLine(QPointF(mid + half, y), QPointF(mid + tw / 2 + 13, y))
            self._label(p, QPointF(mid + tw / 2 + 16, y + 4), "돌출 지름", on_d)
            p.restore()
        self._dim(p, QPointF(mid - pw / 2 - 16, apex), QPointF(mid - pw / 2 - 16, pkg_top), "",
                  self._is("tip.initial_gap_mm"))
        p.setPen(self._pen(self._is("tip.initial_gap_mm")))
        p.drawText(QPointF(x0 - 4, apex + gap / 2 + 4), "초기 간격")
        self._dim(p, QPointF(mid + tw / 2 + 10, apex), QPointF(mid + tw / 2 + 10, apex - tl), "",
                  self._is("tip.length_mm"))
        p.setPen(self._pen(self._is("tip.length_mm")))
        p.drawText(QPointF(mid + tw / 2 + 16, apex - tl * (0.75 if pin else 0.5) + 4), "전체 길이" if pin else "팁 길이")
        self._dim(p, QPointF(mid - tw / 2, apex - tl - 8), QPointF(mid + tw / 2, apex - tl - 8), "몸통 지름" if pin else "지름",
                  self._is("tip.diameter_mm"), QPointF(0, -10))

    def _n_axis(self, p: QPainter, r: QRectF, base: float) -> None:
        p.setPen(QPen(FAINT, 1))
        p.drawLine(QPointF(r.left() + 4, base), QPointF(r.left() + 4, r.top() + 4))
        p.drawText(QPointF(r.left() + 8, r.top() + 12), "n (충격 쪽)")
