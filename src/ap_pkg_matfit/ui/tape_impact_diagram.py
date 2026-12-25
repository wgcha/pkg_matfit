"""테이프 고속 시험의 지그 변수 도식(`TapeImpactDiagram`, 계약 stage28-tape-impact §10): 왼쪽 = 위에서 본 그림, 오른쪽 = 팁 가운데를
자른 단면. 받침·지그 판·구멍·테이프·창판·팁을 넣은 치수 그대로의 비율로 그린다.

다른 시험의 도식(`VariableDiagram`)과 같은 규칙이다: 누른 칸만 빨간 치수선과 값으로 보이고 아래 줄에 설명을 적는다. 치수가 아닌 칸
(재질·붙임·마찰·메쉬)은 그 부품이나 닿는 면을 빨갛게 칠한다. 배치와 치수선의 자리는 `tape_impact_model`이 정한다.
칸 이름은 `TapeImpactEditor.fields`와 같다.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPainterPath, QPen

from ap_pkg_matfit.domain.dupont_spec import DupontSpec, default_spec
from ap_pkg_matfit.domain.tape_frame import TapeFrame
from ap_pkg_matfit.ui.coupon_diagram import TAPE_COLOR
from ap_pkg_matfit.ui.opening_fields import SHAPES
from ap_pkg_matfit.ui.tape_impact_model import Dimension, Place, Rect, dimensions, place
from ap_pkg_matfit.ui.variable_diagram import ACCENT, COL, FAINT, INK, VariableDiagram

SUPPORT, PLATE, PANEL, TIP = COL["fixture"], QColor("#94A3B8"), COL["pkg"], COL["tip"]
LEADER = QColor("#64748B")             # 부품 이름에서 부품까지의 가는 선
PLATE_ALPHA = 120                    # 위에서 본 그림: 지그 판 아래의 테이프와 창판이 비쳐 보이게
THIN = 2.0                           # 얇은 테이프의 최소 굵기[px]
SIDE, HEAD, FOOT = 62.0, 20.0, 8.0   # 위에서 본 그림의 좌우(부품 이름 자리)·위·아래 여백[px]
CUT_SIDE, CUT_HEAD, CUT_FOOT = 18.0, 20.0, 34.0

DESCRIPTIONS: Mapping[str, str] = {
    "supports.thickness_mm": "받침 높이: 스테이지 윗면에서 지그 판 밑면까지입니다. 떨어진 창판이 이 안에서 움직입니다.",
    "supports.width_mm": "받침 폭: 받침 하나의 가로 치수입니다.",
    "supports.length_mm": "받침 길이: 받침 하나의 세로 치수입니다.",
    "supports.span_mm": "중심 간격: 두 받침 가운데 사이의 거리입니다. 창판은 두 받침의 안쪽 간격보다 작아야 합니다.",
    "supports.material": "받침의 재질입니다.",
    "supports.offset_a_mm": "받침 위치 a: 스테이지 중심에서 두 받침의 가운데까지의 가로 거리입니다. 위의 부품이 함께 움직입니다.",
    "supports.offset_b_mm": "받침 위치 b: 스테이지 중심에서 두 받침의 가운데까지의 세로 거리입니다. 위의 부품이 함께 움직입니다.",
    "jig_plate.size_a_mm": "지그 판의 가로 치수입니다.",
    "jig_plate.size_b_mm": "지그 판의 세로 치수입니다.",
    "jig_plate.thickness_mm": "지그 판의 두께입니다.",
    "jig_plate.material": "지그 판의 재질입니다.",
    "jig_plate.offset_a_mm": "지그 판 위치 a: 받침 가운데에서 지그 판 중심까지의 가로 거리입니다. 구멍·시편·팁이 함께 움직입니다.",
    "jig_plate.offset_b_mm": "지그 판 위치 b: 받침 가운데에서 지그 판 중심까지의 세로 거리입니다. 구멍·시편·팁이 함께 움직입니다.",
    "contacts.board": "받침에 고정: 붙임은 지그 판을 받침에 붙인 것, 얹기는 올려만 놓아 들릴 수 있는 것입니다.",
    "jig_plate.opening.shape": "구멍 모양: 팁이 지나는 구멍이 원형인지 사각인지 고릅니다.",
    "jig_plate.opening.diameter_mm": "구멍의 지름입니다. 테이프 안쪽 변보다 작아야 테이프가 판에 다 붙습니다.",
    "jig_plate.opening.size_a_mm": "구멍의 가로 치수입니다. 테이프 안쪽 변과 같거나 작아야 합니다.",
    "jig_plate.opening.size_b_mm": "구멍의 세로 치수입니다. 테이프 안쪽 변과 같거나 작아야 합니다.",
    "jig_plate.opening.offset_a_mm": "구멍 위치 a: 지그 판 중심에서 구멍 중심까지의 가로 거리입니다.",
    "jig_plate.opening.offset_b_mm": "구멍 위치 b: 지그 판 중심에서 구멍 중심까지의 세로 거리입니다.",
    "specimen_offset_a_mm": "시편 위치 a: 지그 판 중심에서 시편(테이프·창판) 중심까지의 가로 거리입니다. 팁이 함께 움직입니다.",
    "specimen_offset_b_mm": "시편 위치 b: 지그 판 중심에서 시편(테이프·창판) 중심까지의 세로 거리입니다. 팁이 함께 움직입니다.",
    "tip.diameter_mm": "팁의 지름입니다. 구멍에 걸리지 않아야 합니다.",
    "tip.length_mm": "팁의 길이입니다.",
    "tip.cap_radius_mm": "끝 R: 창판을 때리는 팁 끝의 둥근 반지름입니다. 0이면 평평합니다.",
    "tip.material": "팁의 재질입니다. 강체는 팁이 변형하지 않는다고 봅니다.",
    "tip.initial_gap_mm": "처음 틈: 계산을 시작할 때 팁 끝과 창판 사이의 거리입니다.",
    "tip.offset_a_mm": "팁 위치 a: 시편 중심에서 때리는 곳까지의 가로 거리입니다.",
    "tip.offset_b_mm": "팁 위치 b: 시편 중심에서 때리는 곳까지의 세로 거리입니다.",
    "contacts.friction": "정적 μs: 닿은 면이 미끄러지기 전의 마찰계수입니다.",
    "contacts.friction_dynamic": "동적 μd: 닿은 면이 미끄러질 때의 마찰계수입니다. 비우면 정적 μs와 같습니다.",
    "contacts.friction_decay": "감쇠 DC: 미끄러지는 속도에 따라 μs에서 μd로 바뀌는 빠르기입니다.",
    "mesh.metal_size_mm": "지그 판과 창판의 요소 크기(가로·세로 방향)입니다.",
    "mesh.tape_width_elements": "테이프 폭을 나누는 요소 수입니다. 테이프는 두께 방향으로 늘 한 개입니다.",
    "mesh.plate_layers": "지그 판의 두께를 나누는 요소 수입니다.",
    "mesh.panel_layers": "창판의 두께를 나누는 요소 수입니다.",
    "mesh.support_size_mm": "받침의 요소 크기입니다.",
}
FRICTION_KEYS = ("contacts.friction", "contacts.friction_dynamic", "contacts.friction_decay")
HOLE_KEYS = tuple(f"jig_plate.opening.{n}" for n in ("shape", "diameter_mm", "size_a_mm", "size_b_mm"))
NAMES = {"supports.thickness_mm": "높이", "supports.width_mm": "폭", "supports.length_mm": "길이",
         "supports.span_mm": "중심 간격", "jig_plate.size_a_mm": "가로", "jig_plate.size_b_mm": "세로",
         "jig_plate.thickness_mm": "두께", "jig_plate.opening.diameter_mm": "지름",
         "jig_plate.opening.size_a_mm": "가로", "jig_plate.opening.size_b_mm": "세로", "tip.diameter_mm": "지름",
         "tip.length_mm": "길이", "tip.initial_gap_mm": "처음 틈"}


class _View:
    """그림 한 칸의 mm → px. 두 방향의 비율이 같다."""

    def __init__(self, room: QRectF, x: tuple[float, float], y: tuple[float, float]) -> None:
        self.scale = min(room.width() / max(x[1] - x[0], 1e-6), room.height() / max(y[1] - y[0], 1e-6))
        self._c, self._mid = room.center(), ((x[0] + x[1]) / 2.0, (y[0] + y[1]) / 2.0)

    def at(self, x: float, y: float) -> QPointF:
        return QPointF(self._c.x() + (x - self._mid[0]) * self.scale, self._c.y() - (y - self._mid[1]) * self.scale)

    def box(self, x: tuple[float, float], y: tuple[float, float]) -> QRectF:
        return QRectF(self.at(x[0], y[1]), self.at(x[1], y[0]))

    def rect(self, r: Rect) -> QRectF:
        return self.box(r.span_a, r.span_b)


class TapeImpactDiagram(VariableDiagram):
    """지그·치수 칸 설명 도식. `show_setup`(시험 조건, 시편, 칸 → 값)으로 채운다."""

    titles = ("위에서 본 그림", "팁 가운데를 자른 단면")

    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self.place: Place = place(default_spec(), None)
        self.dims: dict[str, Dimension] = {}

    def show_setup(self, spec: DupontSpec, frame: TapeFrame | None, values: Mapping[str, Any]) -> None:
        self.place = place(spec, frame)
        self.dims = dimensions(self.place)
        self.set_values(values)

    def describe(self, key: str) -> str:
        return DESCRIPTIONS.get(key, "")

    def value_text(self, key: str) -> str:
        v = self.values.get(key)
        if key == "jig_plate.opening.shape":
            return dict(SHAPES).get(str(v), "")
        if v is None:
            return {"tip.cap_radius_mm": "평평", "contacts.friction_dynamic": "정적과 같음"}.get(key, "")
        text = super().value_text(key)
        if key.startswith("mesh.") and not key.endswith("_mm"):
            return f"{text}개"
        return f"{text}\u00a0mm" if key.endswith("_mm") else text

    def paint_views(self, p: QPainter, left: QRectF, right: QRectF) -> None:
        for draw, r in ((self._top, left), (self._cut, right)):
            p.save()
            p.setClipRect(r.adjusted(-6, -2, 6, 2))
            draw(p, r)
            p.restore()

    # ---------------------------------------------------------------- 도구
    def _fill(self, p: QPainter, shape: QRectF | QPainterPath, color: QColor, on: bool = False, alpha: int = 255) -> None:
        fill = QColor(color)
        fill.setAlpha(alpha)
        p.setPen(QPen(ACCENT if on else INK, 2.0 if on else 0.8))
        p.setBrush(fill)
        if isinstance(shape, QPainterPath):
            p.drawPath(shape)
        else:
            p.drawRect(shape)

    def _lines(self, p: QPainter, box: QRectF, step_x: float = 0.0, step_y: float = 0.0) -> None:
        """상자 안의 빨간 메쉬 선(간격 px, 0이면 그 방향은 긋지 않는다)."""
        p.setPen(QPen(ACCENT, 1.0))
        for k in range(1, int(box.width() / step_x + 1e-6) if step_x > 1.5 else 0):
            p.drawLine(QPointF(box.left() + k * step_x, box.top()), QPointF(box.left() + k * step_x, box.bottom()))
        for k in range(1, int(box.height() / step_y + 1e-6) if step_y > 1.5 else 0):
            p.drawLine(QPointF(box.left(), box.top() + k * step_y), QPointF(box.right(), box.top() + k * step_y))

    def _name(self, p: QPainter, text: str, slot: QPointF, target: QPointF, right: bool, below: bool = False) -> None:
        """부품 이름과 이름에서 그 부품까지의 가는 선. `slot` = 이름의 왼쪽 끝(right면 오른쪽 끝)이고 선은 그 반대쪽에서
        나간다(below면 오른쪽 끝에서)."""
        p.setFont(self._small_font(smaller=1.0))
        w = QFontMetricsF(p.font()).horizontalAdvance(text)
        near = QPointF(slot.x() + 2 if below else slot.x() - w - 3 if right else slot.x() + w + 3, slot.y())
        p.setPen(QPen(LEADER, 1))
        p.drawLine(near, target)
        p.setPen(QPen(INK, 1))
        p.setBrush(INK)
        p.drawEllipse(target, 1.4, 1.4)
        p.drawText(QRectF(slot.x() - w - 1 if right else slot.x(), slot.y() - 8, w + 2, 16), Qt.AlignCenter, text)

    def name_inside(self, p: QPainter, box: QRectF, text: str) -> bool:
        """상자 가운데 이름. 들어가지 않으면 그리지 않고 False."""
        p.setFont(self._small_font(smaller=1.0))
        m = QFontMetricsF(p.font())
        if box.width() < m.horizontalAdvance(text) + 4 or box.height() < m.height():
            return False
        p.setPen(INK)
        p.drawText(box, Qt.AlignCenter, text)
        return True

    def value_tag(self, p: QPainter, r: QRectF, center: QPointF, text: str, on: bool = True) -> QRectF:
        """흰 바탕의 값 글. 그림 칸 밖으로 나가지 않게 민다. 반환 = 글의 자리."""
        p.setFont(self._small_font(on))
        m = QFontMetricsF(p.font())
        w, h = m.horizontalAdvance(text) + 6, m.height()
        x = min(max(center.x() - w / 2, r.left()), r.right() - w)
        y = min(max(center.y() - h / 2, r.top()), r.bottom() - h)
        back = QColor("#FFFFFF")
        back.setAlpha(225)
        p.fillRect(QRectF(x, y, w, h), back)
        p.setPen(ACCENT if on else INK)
        p.drawText(QRectF(x, y, w, h), Qt.AlignCenter, text)
        return QRectF(x, y, w, h)

    def field_name(self, key: str) -> str:
        """치수선 옆에 적는 칸 이름."""
        _, _, axis = key.rpartition("offset_")
        return f"위치 {axis[0]}" if axis != key else NAMES[key]

    def _focused(self, p: QPainter, r: QRectF, view: _View, name: str) -> None:
        """누른 칸의 빨간 치수선(이 그림의 것일 때)."""
        dim = self.dims.get(self.focus_key)
        if dim is None or dim.view != name:
            return
        a, b = view.at(*dim.start), view.at(*dim.end)
        _, _, axis = self.focus_key.rpartition("offset_")
        text = f"{self.field_name(self.focus_key)} {self.value_text(self.focus_key)}"
        flat = abs(a.y() - b.y()) < 0.5 if axis == self.focus_key else axis.startswith("a")
        if axis != self.focus_key:                       # 위치: 기준 중심(고리)에서 부품 중심(점)까지
            p.setPen(QPen(ACCENT, 1.6))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(a, 4.5, 4.5)
            p.setBrush(ACCENT)
            p.drawEllipse(b, 2.4, 2.4)
            if abs(a.x() - b.x()) + abs(a.y() - b.y()) >= 12:
                self._dim(p, a, b, "", True)
            else:
                p.drawLine(a, b)
            mid, half = (a + b) / 2, self._half_width(text)
            self.value_tag(p, r, QPointF(mid.x(), mid.y() - 17) if flat else QPointF(mid.x() + half + 8, mid.y()), text)
            return
        away = self._away(name, a, b, flat)
        for q in (a, b):                                 # 부품에서 치수선까지
            p.setPen(QPen(FAINT, 1))
            p.drawLine(q, q + away)
        if abs(a.x() - b.x()) + abs(a.y() - b.y()) >= 14:
            self._dim(p, a + away, b + away, "", True)
        else:                                            # 짧은 치수: 화살촉이 겹치지 않게 끝을 눈금으로
            p.setPen(self._pen(True))
            p.drawLine(a + away, b + away)
            for q in (a + away, b + away):
                tick = QPointF(0, 4) if flat else QPointF(4, 0)
                p.drawLine(q - tick, q + tick)
        self.place_text(p, r, a + away, b + away, flat, away, text)

    def place_text(self, p: QPainter, r: QRectF, a: QPointF, b: QPointF, flat: bool, away: QPointF, text: str) -> None:
        mid = (a + b) / 2
        half = self._half_width(text) + 5
        if flat:
            above = away.y() <= 0
            if above and mid.y() - 19 < r.top():                     # 위에 자리가 없으면 치수선 옆에
                self.value_tag(p, r, QPointF(max(a.x(), b.x()) + half, mid.y()), text)
            else:
                self.value_tag(p, r, QPointF(mid.x(), mid.y() + (-11 if above else 12)), text)
            return
        x = mid.x() + (half if away.x() >= 0 else -half)
        outside = x + half > r.right() or x - half < r.left()        # 옆에 자리가 없으면 치수선 위에
        self.value_tag(p, r, QPointF(mid.x(), min(a.y(), b.y()) - 13) if outside else QPointF(x, mid.y()), text)

    def _half_width(self, text: str) -> float:
        return QFontMetricsF(self._small_font(True)).horizontalAdvance(text) / 2 + 3

    def _away(self, name: str, a: QPointF, b: QPointF, flat: bool) -> QPointF:
        """치수선을 부품 밖으로 옮기는 거리[px]. 구멍 치수는 구멍 안에 그대로 그린다."""
        if self.focus_key in HOLE_KEYS:
            return QPointF(0, 0)
        if self.focus_key == "tip.initial_gap_mm":
            return QPointF(0, 0)
        if name == "top":
            return QPointF(0, -9) if flat else QPointF(-9 if self.focus_key.startswith("supports") else 9, 0)
        if flat:
            return QPointF(0, -8 if self.focus_key.startswith("tip") else 17)
        return QPointF(9, 0)

    # ---------------------------------------------------------------- 위에서 본 그림
    def _hole_path(self, view: _View) -> QPainterPath:
        path, box = QPainterPath(), view.rect(self.place.hole)
        if self.place.round_hole:
            path.addEllipse(box)
        else:
            path.addRect(box)
        return path

    def _top(self, p: QPainter, r: QRectF) -> None:
        at = self.place
        rects = [*at.supports, at.plate, at.tip, *(x for x in (at.panel, at.tape) if x is not None)]
        view = _View(r.adjusted(SIDE, HEAD, -SIDE, -FOOT), _bounds(x.span_a for x in rects), _bounds(x.span_b for x in rects))
        for s in at.supports:
            self._fill(p, view.rect(s), SUPPORT, self._is("supports.material"))
        if at.panel is not None and at.tape is not None and at.inner is not None:
            self._fill(p, view.rect(at.panel), PANEL)
            ring = QPainterPath()
            ring.addRect(view.rect(at.tape))
            ring.addRect(view.rect(at.inner))
            self._fill(p, ring, TAPE_COLOR)
        plate, hole = QPainterPath(), self._hole_path(view)
        plate.addRect(view.rect(at.plate))
        plate.addPath(hole)
        self._fill(p, plate, PLATE, self._is("jig_plate.material"), PLATE_ALPHA)
        tip = QPainterPath()
        tip.addEllipse(view.rect(at.tip))
        self._fill(p, tip, TIP, self._is("tip.material"))
        self._top_mesh(p, view)
        p.setPen(QPen(FAINT, 1, Qt.DashLine))                   # 단면을 자른 자리
        cut = view.at(at.tip.a, at.tip.b).y()
        ends = view.rect(at.plate)
        p.drawLine(QPointF(ends.left() - 6, cut), QPointF(ends.right() + 6, cut))
        p.setPen(QPen(ACCENT if self._is(*HOLE_KEYS) else INK, 2.2 if self._is(*HOLE_KEYS) else 1.2))
        p.setBrush(Qt.NoBrush)
        p.drawPath(hole)
        self._top_names(p, r, view)
        self._focused(p, r, view, "top")

    def _top_names(self, p: QPainter, r: QRectF, view: _View) -> None:
        """그림 양옆의 부품 이름과 가는 선."""
        at, box = self.place, view.rect(self.place.plate)
        y, step = r.top() + HEAD + 6, max((r.height() - HEAD - FOOT - 12) / 4.0, 18.0)
        left, right = at.supports
        lo = view.rect(left)
        marks = [("지그 판", QPointF(box.left() + 0.25 * min(box.width(), 40.0), box.top() + 8), False, 0),
                 ("받침", QPointF(lo.left() + 4, lo.top() + 0.8 * lo.height()), False, 4)]
        hole = view.rect(at.hole)
        marks.append(("구멍", QPointF(hole.center().x() + 0.36 * hole.width(), hole.center().y() - 0.36 * hole.height())
                      if at.round_hole else QPointF(hole.right() - 2, hole.top() + 0.15 * hole.height()), True, 0))
        marks.append(("팁", QPointF(view.rect(at.tip).right() - 6, view.at(at.tip.a, at.tip.b).y() - 2), True, 1))
        if at.tape is not None and at.inner is not None and at.panel is not None:
            outer, inner, panel = view.rect(at.tape), view.rect(at.inner), view.rect(at.panel)
            marks.append(("테이프", QPointF((outer.right() + inner.right()) / 2, outer.top() + 0.75 * outer.height()), True, 2.6))
            marks.append(("창판", QPointF((panel.right() + outer.right()) / 2, panel.bottom() - 3), True, 4))
        for text, target, on_right, slot in marks:
            self._name(p, text, QPointF(r.right() if on_right else r.left(), y + slot * step), target, on_right)

    def _top_mesh(self, p: QPainter, view: _View) -> None:
        at = self.place
        size = float(self.values.get("mesh.metal_size_mm") or 0.0) * view.scale
        if self._is("mesh.metal_size_mm"):
            p.save()
            solid = QPainterPath()
            solid.addRect(view.rect(at.plate))
            p.setClipPath(solid.subtracted(self._hole_path(view)), Qt.IntersectClip)
            self._lines(p, view.rect(at.plate), size, size)
            p.restore()
        if self._is("mesh.support_size_mm"):
            step = float(self.values.get("mesh.support_size_mm") or 0.0) * view.scale
            for s in at.supports:
                self._lines(p, view.rect(s), step, step)
        if self._is("mesh.tape_width_elements") and at.tape is not None and at.inner is not None:
            outer, inner = view.rect(at.tape), view.rect(at.inner)
            n = max(int(self.values.get("mesh.tape_width_elements") or 1), 1)
            p.setPen(QPen(ACCENT, 0.8))
            p.setBrush(Qt.NoBrush)
            for k in range(n + 1):
                f = k / n
                p.drawRect(QRectF(outer.topLeft() + (inner.topLeft() - outer.topLeft()) * f,
                                  outer.bottomRight() + (inner.bottomRight() - outer.bottomRight()) * f))

    # ---------------------------------------------------------------- 단면
    def _cut(self, p: QPainter, r: QRectF) -> None:
        at = self.place
        rects = [*at.supports, at.plate, at.tip, *(x for x in (at.panel,) if x is not None)]
        view = _View(r.adjusted(CUT_SIDE + 34, CUT_HEAD, -CUT_SIDE - 34, -CUT_FOOT), _bounds(x.span_a for x in rects),
                     (min(0.0, at.panel_low), max(at.plate_top, at.tip_top)))
        ground = view.at(0.0, 0.0).y()
        ends = view.at(at.supports[0].span_a[0], 0.0).x() - 14, view.at(at.supports[1].span_a[1], 0.0).x() + 14
        self._hatch(p, *ends, ground)
        supports = [view.box(s.span_a, (0.0, at.top)) for s in at.supports]
        for box in supports:
            self._fill(p, box, SUPPORT, self._is("supports.material"))
            if self._is("mesh.support_size_mm"):
                step = float(self.values.get("mesh.support_size_mm") or 0.0) * view.scale
                self._lines(p, box, step, step)
        plates = self._plate_boxes(view)
        for box in plates:
            self._fill(p, box, PLATE, self._is("jig_plate.material"))
        self._specimen(p, view)
        self._tip(p, view, at.tip.a)
        self._cut_mesh(p, view, plates)
        self._contacts(p, view, plates)
        if self._is(*HOLE_KEYS) and (hole := at.hole_cut()) is not None:
            p.setPen(QPen(ACCENT, 2.2))
            for a in hole:
                p.drawLine(view.at(a, at.top), view.at(a, at.plate_top))
        self._cut_names(p, r, view, supports, plates)
        self._spans(p, r, view)
        self._focused(p, r, view, "cut")

    def _plate_boxes(self, view: _View) -> list[QRectF]:
        at = self.place
        (a0, a1), hole = at.plate.span_a, at.hole_cut()
        parts = [(a0, a1)] if hole is None else [(a0, max(hole[0], a0)), (min(hole[1], a1), a1)]
        return [view.box(x, (at.top, at.plate_top)) for x in parts if x[1] > x[0]]

    def _specimen(self, p: QPainter, view: _View) -> None:
        at = self.place
        if at.panel is not None and abs(at.tip.b - at.panel.b) <= at.panel.size_b / 2.0:
            self._fill(p, view.box(at.panel.span_a, (at.panel_low, at.panel_top)), PANEL)
        for span in at.tape_cut():
            box = view.box(span, (at.panel_top, at.top))
            if box.height() < THIN:                               # 얇은 테이프도 보이게(가운데는 제자리)
                box = QRectF(box.left(), box.center().y() - THIN / 2, box.width(), THIN)
            p.fillRect(box, TAPE_COLOR.darker(115))

    def cap_points(self, half: float, radius: float) -> list[float]:
        """둥근 끝을 그릴 점들의 가운데에서 잰 거리(반지름 `half`에서 −`half`까지)."""
        return [half * (1.0 - k / 12.0) for k in range(25)]

    def _tip(self, p: QPainter, view: _View, center: float) -> None:
        """팁의 옆모습. `center` = 그림의 가로축에서 팁 가운데."""
        at, half = self.place, self.place.tip.size_a / 2.0
        box = view.box((center - half, center + half), (at.tip_low, at.tip_top))
        path = QPainterPath(box.topLeft())
        path.lineTo(box.topRight())
        radius = at.cap_radius
        front = QPainterPath()
        if radius is None or radius < half:
            front.moveTo(box.bottomRight())
            front.lineTo(box.bottomLeft())
        else:                                                     # 둥근 끝: 꼭짓점이 `tip_low`에 닿는 원호
            for k, x in enumerate(self.cap_points(half, radius)):
                height = at.tip_low + radius - max(radius ** 2 - x ** 2, 0.0) ** 0.5
                spot = view.at(center + x, min(height, at.tip_top))     # 둥근 끝이 팁의 길이보다 높으면 팁의 뒤쪽에서 자른다
                (front.lineTo if k else front.moveTo)(spot)
        path.connectPath(front)
        path.closeSubpath()
        self._fill(p, path, TIP, self._is("tip.material"))
        if self._is("tip.cap_radius_mm"):
            p.setPen(QPen(ACCENT, 2.4))
            p.setBrush(Qt.NoBrush)
            p.drawPath(front)

    def _cut_mesh(self, p: QPainter, view: _View, plates: list[QRectF]) -> None:
        at = self.place
        panel = None if at.panel is None else view.box(at.panel.span_a, (at.panel_low, at.panel_top))
        if self._is("mesh.metal_size_mm"):
            step = float(self.values.get("mesh.metal_size_mm") or 0.0) * view.scale
            for box in (*plates, *((panel,) if panel is not None else ())):
                self._lines(p, box, step)
        for key, boxes in (("mesh.plate_layers", plates), ("mesh.panel_layers", [panel] if panel is not None else [])):
            if self._is(key):
                n = max(int(self.values.get(key) or 1), 1)
                p.setPen(QPen(ACCENT, 1.0))
                for box in boxes:
                    for k in range(n + 1):
                        y = box.top() + box.height() * k / n
                        p.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))

    def _contacts(self, p: QPainter, view: _View, plates: list[QRectF]) -> None:
        """닿는 면을 빨간 선으로: 받침 ↔ 지그 판(붙임/얹기 칸, 얹기일 때의 마찰), 팁 ↔ 창판(마찰)."""
        at, rub = self.place, self._is(*FRICTION_KEYS)
        p.setPen(QPen(ACCENT, 2.6))
        if self._is("contacts.board") or (rub and self.values.get("contacts.board") == "얹기"):
            (a0, a1) = at.plate.span_a
            for s in at.supports:
                x0, x1 = max(s.span_a[0], a0), min(s.span_a[1], a1)
                if x1 > x0:
                    p.drawLine(view.at(x0, at.top), view.at(x1, at.top))
        if rub:
            p.drawLine(view.at(at.tip.span_a[0], at.panel_top), view.at(at.tip.span_a[1], at.panel_top))

    def _cut_names(self, p: QPainter, r: QRectF, view: _View, supports: list[QRectF], plates: list[QRectF]) -> None:
        """받침·지그 판·팁은 그 안에(지그 판이 얇으면 밖에), 얇은 테이프와 창판은 지그 판 왼쪽 위에 이름을 적는다."""
        at = self.place
        self.name_inside(p, supports[1], "받침")
        tip = view.box(at.tip.span_a, (at.tip_low, at.tip_top))
        self.name_inside(p, QRectF(tip.left(), tip.top(), tip.width(), min(tip.height(), 26.0)), "팁")
        marks = []
        if plates and not self.name_inside(p, plates[-1], "지그 판"):
            marks.append(("지그 판", QPointF(plates[0].left() + 5, plates[0].center().y())))
        if at.panel is not None:
            panel, bands = view.box(at.panel.span_a, (at.panel_low, at.panel_top)), at.tape_cut()
            band = view.box(bands[0], (at.panel_top, at.top)).center() if bands else panel.topLeft()
            if bands:
                marks.append(("테이프", band))
            marks.append(("창판", QPointF((band.x() + tip.left()) / 2, panel.center().y())))
        y = view.at(0.0, at.plate_top).y() - 10
        for k, (text, target) in enumerate(marks):              # 이름의 오른쪽 끝에서 거의 바로 아래로 잇는다
            self._name(p, text, QPointF(max(target.x() - 9, r.left() + 40), y - 14 * k), target, True, below=True)

    def _spans(self, p: QPainter, r: QRectF, view: _View) -> None:
        """누른 칸과 겹치지 않으면 늘 보이는 두 간격: 받침 중심 사이와 안쪽(창판이 들어가는 폭)."""
        left, right = self.place.supports
        ground = view.at(0.0, 0.0).y()
        inner = view.at(left.span_a[1], 0.0).x(), view.at(right.span_a[0], 0.0).x()
        if inner[1] - inner[0] > 20 and not self._is("supports.thickness_mm"):
            y = ground - 8
            self._dim(p, QPointF(inner[0], y), QPointF(inner[1], y), "", False)
            self.value_tag(p, r, QPointF(sum(inner) / 2, y), f"안쪽 간격 {right.span_a[0] - left.span_a[1]:.5g}", False)
        if not self._is("supports.span_mm", "supports.width_mm"):
            y = ground + 17
            self._dim(p, QPointF(view.at(left.a, 0.0).x(), y), QPointF(view.at(right.a, 0.0).x(), y), "", False)
            self.value_tag(p, r, QPointF(view.at(self.place.base[0], 0.0).x(), y), f"중심 간격 {right.a - left.a:.5g}", False)


def _bounds(spans: Iterable[tuple[float, float]]) -> tuple[float, float]:
    ends = list(spans)
    return min(a for a, _b in ends), max(b for _a, b in ends)


__all__ = ["DESCRIPTIONS", "FRICTION_KEYS", "HOLE_KEYS", "TapeImpactDiagram"]
