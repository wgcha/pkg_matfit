"""테이프 정적 시험의 지그 변수 도식(`TapeJigDiagram`, 계약 stage27c-tape-tab.md §7): 왼쪽 DCB, 오른쪽 ENF.

3점굽힘(`BendDiagram`)·소형충격(`ChitDiagram`)과 같은 바탕·같은 규칙이다: 축척을 맞추지 않은 설명용 그림이고, 이름은 늘 보이며
값은 누른 칸만 빨간 치수선과 함께 보인다. 옆면이 바탕이고, 폭 방향 값(롤러 길이·폭 방향 메쉬)은 위에서 본 면으로 바꿔 그린다.
칸 이름은 `TapeJigEditor.fields`와 같다. 값(`set_values`) = 칸 이름 → 값.
"""
from __future__ import annotations

import math
from collections.abc import Mapping

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPen

from ap_pkg_matfit.ui.coupon_diagram import ARM_COLOR, TAPE_COLOR
from ap_pkg_matfit.ui.recipe_library_model import TAPE_CHOICES
from ap_pkg_matfit.ui.tape_model import JIG_COLOR
from ap_pkg_matfit.ui.variable_diagram import ACCENT, FAINT, INK, VariableDiagram

DESCRIPTIONS: Mapping[str, str] = {
    "dcb.load_mode": "하중 전달: 블록은 블록 가운데의 핀을, 힌지는 시편 끝의 핀을 위아래로 당깁니다.",
    "dcb.block_length_mm": "블록 길이: 판에 붙인 블록(힌지면 힌지 판)의 시편 길이 방향 치수입니다.",
    "dcb.block_height_mm": "블록 높이: 판 표면에서 블록 윗면까지입니다. 힌지면 힌지 판의 두께입니다.",
    "dcb.pin_height_mm": "핀 높이: 판 표면에서 당기는 핀 가운데까지입니다.",
    "dcb.material": "재질: 블록(힌지)의 재료입니다.",
    "enf.span_mm": "스팬: 두 받침 롤러 가운데 사이의 거리입니다. 누름 롤러는 그 한가운데를 누릅니다.",
    "enf.support_radius_mm": "받침 R: 아래 받침 롤러의 반지름입니다.",
    "enf.load_radius_mm": "누름 R: 위 누름 롤러의 반지름입니다.",
    "enf.roller_length_mm": "롤러 길이: 롤러의 시편 폭 방향 길이입니다. 시편 폭보다 길게 둡니다.",
    "enf.specimen_offset_mm": "시편 민 거리: 누름 롤러에서 테이프가 붙은 쪽으로 시편을 민 거리입니다. 반대쪽이면 음수입니다.",
    "enf.material": "재질: 롤러의 재료입니다. 강체는 롤러가 변형하지 않는다고 봅니다.",
    "friction_static": "정적 μs: 롤러와 시편이 미끄러지기 전의 마찰계수입니다.",
    "friction_dynamic": "동적 μd: 롤러와 시편이 미끄러질 때의 마찰계수입니다. 비우면 정적 μs와 같습니다.",
    "friction_decay": "감쇠 DC: 미끄러지는 속도에 따라 μs에서 μd로 바뀌는 빠르기입니다.",
    "crack_friction": "균열면: 두 판의 붙지 않은 면이 서로 미끄러질 때의 마찰계수입니다.",
    "mesh.size_x_mm": "길이 방향: 시편 길이 방향의 요소 크기입니다.",
    "mesh.size_y_mm": "폭 방향: 시편 폭 방향의 요소 크기입니다.",
    "mesh.arm_elements": "판 두께 요소 수: 판 한 장의 두께를 나누는 요소 수입니다. 테이프는 두께 방향으로 늘 한 개입니다.",
}
FRICTION_KEYS = ("friction_static", "friction_dynamic", "friction_decay")
PLAN_KEYS = ("enf.roller_length_mm", "mesh.size_y_mm")            # 위에서 본 면으로 바꿔 그리는 칸
MAX_HEIGHT = 210.0                                                # 그림이 이보다 커지지 않게(남는 자리는 위아래 여백)
_NO_UNIT = (*FRICTION_KEYS, "crack_friction")
JIG = QColor(JIG_COLOR)
ON_JIG = QColor("#FFFFFF")                                        # 블록·롤러 위의 핀·반지름 선


class TapeJigDiagram(VariableDiagram):
    """지그·치수 칸 설명 도식(왼쪽 DCB, 오른쪽 ENF)."""

    def describe(self, key: str) -> str:
        return DESCRIPTIONS.get(key, "")

    def view_titles(self) -> tuple[str, str]:
        left = "위에서 본 면" if self._is("mesh.size_y_mm") else "옆면"
        return f"DCB {left}", f"ENF {'위에서 본 면' if self._is(*PLAN_KEYS) else '옆면'}"

    def value_text(self, key: str) -> str:
        v = self.values.get(key)
        if isinstance(v, str):
            return TAPE_CHOICES.get(v, v)
        text = super().value_text(key)
        if key == "mesh.arm_elements":
            return f"{text}개" if text else ""
        return f"{text}\u00a0mm" if text and key not in _NO_UNIT else text

    def paint_views(self, p: QPainter, left: QRectF, right: QRectF) -> None:
        plan = self._is("mesh.size_y_mm")
        for draw, r in ((self._dcb_plan if plan else self._dcb, left),
                        (self._enf_plan if self._is(*PLAN_KEYS) else self._enf, right)):
            p.save()                        # 강조 글꼴(굵게)이 다음 그림으로 넘어가지 않게
            h = min(r.height(), MAX_HEIGHT)
            draw(p, QRectF(r.x(), r.center().y() - h / 2, r.width(), h))
            p.restore()

    # ---------------------------------------------------------------- 도구
    def _named(self, key: str, name: str) -> str:
        """이름(누른 칸이면 값도, 단위는 아래 설명 줄에 있다)."""
        text = super().value_text(key)
        return f"{name} = {text}" if self._is(key) and text else name

    def _dim(self, p: QPainter, a: QPointF, b: QPointF, text: str, on: bool, off: QPointF = QPointF(0, 0)) -> None:
        """짧은 세로 치수(핀 높이 등)는 화살촉이 겹치므로 양 끝을 가로 눈금으로 그린다."""
        if text or a.x() != b.x() or abs(b.y() - a.y()) >= 15:
            super()._dim(p, a, b, text, on, off)
            return
        p.setPen(self._pen(on))
        p.drawLine(a, b)
        for e in (a, b):
            p.drawLine(QPointF(e.x() - 3.5, e.y()), QPointF(e.x() + 3.5, e.y()))

    def _arrow(self, p: QPainter, a: QPointF, b: QPointF) -> None:
        """하중 화살표 a → b(세로)."""
        s = 1.0 if b.y() > a.y() else -1.0
        p.setPen(QPen(INK, 1.4))
        p.drawLine(a, b)
        for dx in (-4, 4):
            p.drawLine(b, QPointF(b.x() + dx, b.y() - 6 * s))

    def _specimen(self, p: QPainter, x0: float, xc: float, x1: float, y0: float, arm: float, tape: float) -> None:
        """시편 옆면: 판 두 장, 균열 끝(xc) 오른쪽의 테이프, 메쉬·균열면 강조."""
        y1, y2, y3 = y0 + arm, y0 + arm + tape, y0 + 2 * arm + tape
        for y in (y0, y2):
            self._box(p, QRectF(x0, y, x1 - x0, arm), ARM_COLOR)
        self._box(p, QRectF(xc, y1, x1 - xc, tape), TAPE_COLOR)
        p.setPen(QPen(ACCENT, 1.2))
        if self._is("mesh.size_x_mm"):
            for k in range(1, int((x1 - x0) / 9.0)):
                x = x0 + 9.0 * k
                for a, b in ((y0, y1), (y2, y3), *(((y1, y2),) if x > xc else ())):
                    p.drawLine(QPointF(x, a), QPointF(x, b))
        if self._is("mesh.arm_elements"):
            n = min(max(int(self.values.get("mesh.arm_elements") or 2), 2), 8)
            for y in (y0, y2):
                for k in range(1, n):
                    p.drawLine(QPointF(x0, y + arm * k / n), QPointF(x1, y + arm * k / n))
        if self._is("crack_friction"):
            p.setPen(QPen(ACCENT, 2.4))
            for y in (y1, y2):
                p.drawLine(QPointF(x0, y), QPointF(xc, y))

    # ---------------------------------------------------------------- DCB
    def _dcb(self, p: QPainter, r: QRectF) -> None:
        hinge = self.values.get("dcb.load_mode") == "hinge"
        body = r.height() - 40.0                                   # 위 화살표 16 + 아래 치수 글 24
        block, arm, tape = body * 0.29, body * 0.155, body * 0.11
        plate = block * 0.62 if hinge else block                   # 힌지 판은 블록보다 얇게
        x0, x1 = r.left() + 10, r.right() - 4
        length = min(r.width() * 0.24, 80.0)
        xb = x0 + length
        xc = x0 + (x1 - x0) * 0.76
        y0 = r.top() + 16 + block                                  # 위 판 윗면
        y3 = y0 + 2 * arm + tape
        self._specimen(p, x0, xc, x1, y0, arm, tape)
        on = self._is("dcb.load_mode", "dcb.material")
        pin = plate * (0.6 if hinge else 0.5)
        xp = x0 if hinge else x0 + length / 2
        for box, yp, s in ((QRectF(x0, y0 - plate, length, plate), y0 - pin, -1.0),
                           (QRectF(x0, y3, length, plate), y3 + pin, 1.0)):
            self._box(p, box, JIG, on=on)
            end = box.top() - 14 if s < 0 else box.bottom() + 9
            self._arrow(p, QPointF(xp, box.top() if s < 0 else box.bottom()), QPointF(xp, end))
            p.setPen(self._pen(self._is("dcb.pin_height_mm")))
            p.setBrush(QBrush(ON_JIG))
            p.drawEllipse(QPointF(xp, yp), 3.0, 3.0)
        mode = "힌지" if hinge else "하중 블록"
        text = f"{mode} · {self.value_text('dcb.material')}" if self._is("dcb.material") else mode
        self._label(p, QPointF(max(xp, x0) + 9, y0 - plate - 5), text, on)
        # 블록 높이(위 블록 오른쪽) · 핀 높이(아래 블록 오른쪽) · 블록 길이(아래 블록 밑)
        x = xb + 9
        self._dim(p, QPointF(x, y0 - plate), QPointF(x, y0), "", self._is("dcb.block_height_mm"))
        self._label(p, QPointF(x + 7, y0 - plate / 2 + 4), self._named("dcb.block_height_mm", "블록 높이"),
                    self._is("dcb.block_height_mm"))
        on = self._is("dcb.pin_height_mm")
        p.setPen(QPen(ACCENT if on else ON_JIG, 1, Qt.DashLine))
        p.drawLine(QPointF(xp + 4, y3 + pin), QPointF(xb, y3 + pin))
        self._dim(p, QPointF(x, y3), QPointF(x, y3 + pin), "", on)
        self._label(p, QPointF(x + 7, y3 + pin / 2 + 5), self._named("dcb.pin_height_mm", "핀 높이"), on)
        on = self._is("dcb.block_length_mm")
        y = y3 + plate + 14
        self._dim(p, QPointF(x0, y), QPointF(xb, y), "", on)
        self._label(p, QPointF(x + 7, y + 5), self._named("dcb.block_length_mm", "블록 길이"), on)
        mid, xt = (y0 + y3) / 2, (xc + x1) / 2                     # 이름표: 균열 끝(판 위), 테이프(판 아래)
        for a, y, text in ((QPointF(xc, mid), y0 - 6, "균열 끝"), (QPointF(xt, mid), y3 + 6, "테이프")):
            p.setPen(QPen(INK, 1))
            p.setBrush(QBrush(INK))
            p.drawEllipse(a, 1.6, 1.6)
            p.drawLine(a, QPointF(a.x(), y))
            p.setFont(self._small_font(smaller=1.0))
            p.drawText(QRectF(a.x() - 30, y - 14 if y < mid else y, 60, 14), Qt.AlignCenter, text)

    def _dcb_plan(self, p: QPainter, r: QRectF) -> None:
        x0, x1 = r.left() + 10, r.right() - 4
        self._strip(p, r, x0, x0 + (x1 - x0) * 0.76, x1)
        h = r.height() * 0.44
        self._box(p, QRectF(x0, r.center().y() - h / 2, min(r.width() * 0.24, 80.0), h), JIG)
        self._label(p, QPointF(x0, r.center().y() - h / 2 - 6),
                    "힌지" if self.values.get("dcb.load_mode") == "hinge" else "하중 블록")

    def _strip(self, p: QPainter, r: QRectF, x0: float, xc: float, x1: float) -> QRectF:
        """시편을 위에서 본 면: 판 한 장, 균열 끝 점선, 폭 방향 메쉬선. 반환 = 시편 자리."""
        h = r.height() * 0.44
        box = QRectF(x0, r.center().y() - h / 2, x1 - x0, h)
        self._box(p, box, ARM_COLOR)
        if self._is("mesh.size_y_mm"):
            p.setPen(QPen(ACCENT, 1.2))
            n = max(int(h / 8.0), 4)
            for k in range(1, n):
                y = box.top() + h * k / n
                p.drawLine(QPointF(x0, y), QPointF(x1, y))
        p.setPen(QPen(INK, 1, Qt.DashLine))
        p.drawLine(QPointF(xc, box.top()), QPointF(xc, box.bottom()))
        p.setFont(self._small_font(smaller=1.0))
        p.drawText(QRectF(xc - 40, box.bottom() + 2, 80, 13), Qt.AlignCenter, "균열 끝")
        return box

    # ---------------------------------------------------------------- ENF
    def _enf_x(self, r: QRectF) -> tuple[float, float, float, float, float]:
        """(시편 왼쪽 끝, 균열 끝, 시편 오른쪽 끝, 누름 롤러 x, 스팬). 민 거리는 부호만 따르고 크기는 고정(설명용)."""
        half = r.width() / 2 - 22
        xm = r.center().x()
        off = float(self.values.get("enf.specimen_offset_mm") or 0.0)
        shift = 0.0
        if off or self._is("enf.specimen_offset_mm"):
            shift = r.width() * 0.06 * (-1.0 if off < 0 else 1.0)
        span = 1.36 * half
        return xm - half + shift, xm - span / 2 + 0.35 * span, xm + half + shift, xm, span

    def _enf(self, p: QPainter, r: QRectF) -> None:
        body = r.height() - 44.0                                   # 위 화살표 18 + 아래 치수 글 26
        rad, arm, tape = min(body * 0.12, 13.0), body * 0.22, body * 0.08
        x0, xc, x1, xm, span = self._enf_x(r)
        y0 = r.top() + 18 + 2 * rad
        y3 = y0 + 2 * arm + tape
        self._specimen(p, x0, xc, x1, y0, arm, tape)
        on_mat = self._is("enf.material")
        on_span, on_s, on_l = self._is("enf.span_mm"), self._is("enf.support_radius_mm"), self._is("enf.load_radius_mm")
        centers = (QPointF(xm - span / 2, y3 + rad), QPointF(xm + span / 2, y3 + rad), QPointF(xm, y0 - rad))
        for k, c in enumerate(centers):
            p.setPen(self._pen(on_mat or (on_l if k == 2 else on_s or on_span)))
            p.setBrush(QBrush(JIG))
            p.drawEllipse(c, rad, rad)
            if k < 2:
                self._hatch(p, c.x() - rad - 4, c.x() + rad + 4, c.y() + rad + 1)
        for c, sign, key, name, on in ((centers[1], -1.0, "enf.support_radius_mm", "받침 R", on_s),
                                       (centers[2], 1.0, "enf.load_radius_mm", "누름 R", on_l)):
            e = QPointF(c.x() + rad * math.sqrt(0.5), c.y() - sign * rad * math.sqrt(0.5))
            p.setPen(QPen(ON_JIG, 2.2 if on else 1.2))
            p.drawLine(c, e)
            text = self._named(key, name)
            if key == "enf.support_radius_mm":                     # 받침 오른쪽은 좁다: 롤러 왼쪽에 끝을 맞춘다
                p.setPen(self._pen(on))
                p.setFont(self._small_font(on))
                p.drawText(QRectF(c.x() - rad - 166, c.y() - 9, 160, 18), Qt.AlignRight | Qt.AlignVCenter, text)
            else:
                self._label(p, QPointF(c.x() + rad + 5, c.y() + 4), text, on)
        self._arrow(p, QPointF(xm, y0 - 2 * rad - 16), QPointF(xm, y0 - 2 * rad - 2))
        self._label(p, QPointF(xm + 7, y0 - 2 * rad - 7), f"누름 · {self.value_text('enf.material')}" if on_mat else "누름",
                    on_mat)
        y = y3 + 2 * rad + 13
        self._dim(p, QPointF(xm - span / 2, y), QPointF(xm + span / 2, y), "", on_span)
        p.setFont(self._small_font(on_span))
        p.drawText(QRectF(xm - 90, y + 1, 180, 14), Qt.AlignCenter, self._named("enf.span_mm", "스팬"))
        if self._is(*FRICTION_KEYS):                               # 롤러와 시편이 닿는 곳
            p.setPen(QPen(ACCENT, 3.0))
            for c, yy in zip(centers, (y3, y3, y0)):
                p.drawLine(QPointF(c.x() - 9, yy), QPointF(c.x() + 9, yy))
            self._label(p, QPointF(x0, y0 - 6), self._named(self.focus_key, "롤러 접촉면 μ"), True)
        elif self._is("crack_friction"):
            self._label(p, QPointF(x0, y0 - 6), self._named("crack_friction", "균열면 μ"), True)
        self._offset(p, (x0 + x1) / 2, xm, y0, y3, arm)

    def _offset(self, p: QPainter, xs: float, xm: float, y0: float, y3: float, arm: float) -> None:
        """시편 가운데선과 누름 롤러에서 시편 가운데까지의 치수(글은 판 띠 안, 민 쪽 바깥)."""
        on = self._is("enf.specimen_offset_mm")
        if xs == xm:
            return
        p.setPen(QPen(INK, 1, Qt.DashDotLine))
        p.drawLine(QPointF(xm, y0 - 4), QPointF(xm, y3 + 6))
        p.setPen(QPen(ACCENT if on else INK, 1, Qt.DashDotLine))
        p.drawLine(QPointF(xs, y0 - 4), QPointF(xs, y3 + 6))
        self._dim(p, QPointF(xm, (y0 + y3) / 2), QPointF(xs, (y0 + y3) / 2), "", on)
        right = xs > xm
        for y, text, hot in ((y0, "시편 가운데", False), (y3 - arm, self._named("enf.specimen_offset_mm", "시편 민 거리"), on)):
            p.setPen(self._pen(hot))
            p.setFont(self._small_font(hot, 1.0))
            box = QRectF(xs + 4, y, 160, arm) if right else QRectF(xs - 164, y, 160, arm)
            p.drawText(box, (Qt.AlignLeft if right else Qt.AlignRight) | Qt.AlignVCenter, text)

    def _enf_plan(self, p: QPainter, r: QRectF) -> None:
        x0, xc, x1, xm, span = self._enf_x(r)
        box = self._strip(p, r, x0, xc, x1)
        on = self._is("enf.roller_length_mm")
        half = r.height() * 0.36
        yc = r.center().y()
        for x, color in ((xm - span / 2, FAINT), (xm + span / 2, FAINT), (xm, JIG)):
            p.setPen(QPen(ACCENT if on else color, 5.0 if x == xm else 4.0, Qt.SolidLine if x == xm else Qt.DashLine))
            p.drawLine(QPointF(x, yc - half), QPointF(x, yc + half))
        self._label(p, QPointF(xm + 6, box.top() - 6), "누름")
        self._label(p, QPointF(xm - span / 2 + 6, box.top() - 6), "받침(아래)")
        x = xm + span / 2 - 12
        self._dim(p, QPointF(x, yc - half), QPointF(x, yc + half), "", on)
        p.setFont(self._small_font(on))
        p.drawText(QRectF(x1 - 160, yc + half + 1, 160, 15), Qt.AlignRight | Qt.AlignVCenter,
                   self._named("enf.roller_length_mm", "롤러 길이"))


__all__ = ["DESCRIPTIONS", "TapeJigDiagram"]
