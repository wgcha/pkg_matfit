"""테이프 고속 전단 시험의 지그 변수 도식(`TapeShearDiagram`, 계약 stage30-tape-shear §8): 왼쪽 = 앞에서 본 그림(판과 창판은 비쳐
보인다), 오른쪽 = 팁 가운데를 옆에서 자른 단면(왼쪽이 뒤). 늘 보이는 치수는 셋이다: 지그 위로 나온 높이, 아래 여유, 치우침(테이프
두께의 가운데에서 팁의 축까지).

그리는 규칙은 노멀 탭의 도식(`TapeImpactDiagram`)과 같다: 넣은 치수 그대로의 비율로 그리고, 누른 칸만 빨간 치수선과 값으로 보인다.
누른 칸의 값과 겹치는 이름은 그동안 뺀다. 배치와 치수선의 자리는 `tape_shear_model`이 정하고, 칸 이름은 `TapeShearEditor.fields`와 같다.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QFontMetricsF, QPainter, QPainterPath, QPen

from ap_pkg_matfit.domain.dupont_shear_spec import default_shear_spec
from ap_pkg_matfit.domain.dupont_spec import DupontSpec
from ap_pkg_matfit.domain.tape_frame import TapeFrame
from ap_pkg_matfit.ui import tape_impact_diagram as normal
from ap_pkg_matfit.ui.coupon_diagram import TAPE_COLOR
from ap_pkg_matfit.ui.tape_impact_diagram import (
    FRICTION_KEYS, HOLE_KEYS, PANEL, PLATE, PLATE_ALPHA, SUPPORT, THIN, TIP, TapeImpactDiagram, _bounds, _View,
)
from ap_pkg_matfit.ui.tape_shear_model import ShearPlace, dimensions, place
from ap_pkg_matfit.ui.variable_diagram import ACCENT, FAINT, INK

NAME_SIDE, DIM_SIDE = 64.0, 24.0         # 옆 여백[px]: 부품 이름의 폭, 늘 보이는 치수의 글 앞에 둘 치수선의 폭
HEAD, FOOT = 18.0, 27.0                  # 위(팁의 지름)와 아래(가로 치수) 여백[px]
LINE = 15.0                              # 옆 여백에 적는 글의 줄 간격[px]
LEVEL = 1e-6                             # 높이 차이가 이보다 작으면 같은 높이로 본다[mm]
BELOW = 17.0                             # 땅에서 아래 치수선까지[px]

DESCRIPTIONS: Mapping[str, str] = {
    **{k: v for k, v in normal.DESCRIPTIONS.items()
       if k not in ("supports.offset_b_mm", "tip.material", "tip.offset_b_mm", "contacts.board")},
    "supports.thickness_mm": "받침 높이: 스테이지 윗면에서 받침 윗변까지입니다. 지그 판의 자리는 이 높이의 가운데에서 잽니다.",
    "supports.length_mm": "받침 깊이: 지그 판을 붙인 앞면에서 뒷면까지입니다.",
    "supports.span_mm": "중심 간격: 두 받침 가운데 사이의 거리입니다. 지그 판이 두 받침에 다 걸쳐야 합니다.",
    "jig_plate.size_b_mm": "지그 판의 세로(높이 방향) 치수입니다.",
    "jig_plate.offset_a_mm": "지그 판 위치 a: 받침 가운데에서 지그 판 중심까지의 가로 거리입니다. 구멍·시편·팁이 함께 움직입니다.",
    "jig_plate.offset_b_mm": "지그 판 높이 위치: 받침 높이의 가운데에서 지그 판 중심까지입니다. 위가 +이고 구멍·시편이 함께 움직입니다.",
    "jig_plate.opening.shape": "구멍 모양: 지그 판의 구멍이 원형인지 사각인지 고릅니다.",
    "jig_plate.opening.offset_b_mm": "구멍 높이 위치: 지그 판 중심에서 구멍 중심까지입니다. 위가 +입니다.",
    "specimen_offset_b_mm": "시편 높이 위치: 지그 판 중심에서 테이프 중심까지입니다. 위가 +이고, 올리면 창판이 지그 위로 더 나옵니다.",
    "tip.diameter_mm": "팁의 지름입니다. 창판 두께보다 커야 윗변을 고르게 누릅니다.",
    "tip.cap_radius_mm": "끝 R: 창판의 윗변을 때리는 팁 끝의 둥근 반지름입니다. 0이면 평평합니다.",
    "tip.initial_gap_mm": "처음 틈: 계산을 시작할 때 팁 끝과 창판 윗변 사이의 거리입니다.",
}
NAMES = {**normal.NAMES, "supports.length_mm": "깊이"}
BOTTOM_KEYS = ("supports.width_mm", "supports.length_mm", "supports.span_mm", "jig_plate.size_a_mm")     # 땅 아래에 긋는 가로 치수


class TapeShearDiagram(TapeImpactDiagram):
    """지그·치수 칸 설명 도식. `show_setup`(시험 조건, 시편, 칸 → 값)으로 채운다."""

    titles = ("앞에서 본 그림", "팁 가운데를 옆에서 자른 단면")
    place: ShearPlace                                             # type: ignore[assignment]

    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self.place = place(default_shear_spec(), None)
        self._ground = self._left = 0.0                           # 그리는 그림에서 땅의 y와 부품의 왼쪽 끝 x[px]
        self._scale = 1.0                                         # px/mm
        self._taken: QRectF | None = None                         # 누른 칸의 값을 적은 자리

    def show_setup(self, spec: DupontSpec, frame: TapeFrame | None, values: Mapping[str, Any]) -> None:
        self.place = place(spec, frame)
        self.dims = dimensions(self.place)
        self.set_values(values)

    def describe(self, key: str) -> str:
        return DESCRIPTIONS.get(key, "")

    def field_name(self, key: str) -> str:
        if key.endswith("offset_b_mm"):
            return "높이 위치"
        return NAMES[key] if key in NAMES else super().field_name(key)

    def cap_points(self, half: float, radius: float) -> list[float]:
        """각도를 고르게 나눈다: 반지름과 거의 같은 R의 가파른 가장자리도 둥글게 보인다."""
        edge = math.asin(min(half / radius, 1.0))
        return [radius * math.sin(edge * (1.0 - k / 24.0)) for k in range(49)]

    # ---------------------------------------------------------------- 도구
    def _view(self, r: QRectF, which: int) -> _View:
        """앞에서 본 그림(0)이나 단면(1). 두 그림은 비율과 땅의 높이가 같다."""
        at, half = self.place, self.place.tip.size_a / 2.0
        boxes = [*at.supports, at.plate, at.tip, *(b for b in (at.panel, at.tape) if b is not None)]
        high = _bounds([(0.0, 0.0), *(b.span_b for b in boxes)])
        sides = (_bounds(b.span_a for b in boxes), _bounds([at.support_side, at.plate_side, at.panel_side, (-half, half)]))
        wide = QFontMetricsF(self._small_font(True)).horizontalAdvance
        rooms = [r.adjusted(NAME_SIDE, HEAD, -DIM_SIDE - max((wide(t) for t in texts), default=0.0), -FOOT)
                 for texts in (self._standing_texts(), [self._lever_text()])]
        scale = min(_View(room, x, high).scale for room, x in zip(rooms, sides))
        room, x = rooms[which], sides[which]
        slack = (room.height() - scale * (high[1] - high[0])) / 2.0
        view = _View(room.adjusted(0, slack, 0, -slack), x, high)
        self._ground, self._left, self._scale = view.at(0.0, 0.0).y(), view.at(x[0], 0.0).x(), view.scale
        self._taken = None
        return view

    def _free(self, box: QRectF) -> bool:
        return self._taken is None or not self._taken.intersects(box)

    def name_inside(self, p: QPainter, box: QRectF, text: str) -> bool:
        return self._free(box) and super().name_inside(p, box, text)

    def _spread(self, r: QRectF, wanted: Sequence[float]) -> list[float]:
        """옆 여백에 적을 글들의 y: 바라는 자리의 순서대로 `LINE`만큼 떼고 그림 칸 안에 둔다."""
        order, out = sorted(range(len(wanted)), key=wanted.__getitem__), [0.0] * len(wanted)
        low = r.top() + 8
        for k in order:
            low = out[k] = max(wanted[k], low)
            low += LINE
        high = r.bottom() - 8
        for k in reversed(order):
            high = out[k] = min(out[k], high)
            high -= LINE
        return out

    def _notes(self, p: QPainter, r: QRectF, marks: Sequence[tuple[str, QPointF]], right: bool) -> None:
        """옆 여백의 부품 이름과 가는 선. 이름이나 선이 누른 칸의 값과 겹치면 뺀다."""
        edge = r.right() if right else r.left()
        for (text, target), y in zip(marks, self._spread(r, [m[1].y() for m in marks])):
            w = QFontMetricsF(self._small_font(smaller=1.0)).horizontalAdvance(text) + 4
            start = QPointF(edge - w if right else edge + w, y)
            crossed = self._taken is not None and any(self._taken.contains(start + (target - start) * (k / 24)) for k in range(25))
            if not crossed and self._free(QRectF(edge - w if right else edge, y - 8, w, 16)):
                self._name(p, text, QPointF(edge, y), target, right)

    def _tick(self, p: QPainter, a: QPointF, b: QPointF, on: bool = False) -> None:
        """치수선. 짧으면 화살촉이 겹치지 않게 끝을 눈금으로 그린다."""
        if abs(a.y() - b.y()) + abs(a.x() - b.x()) >= 14:
            self._dim(p, a, b, "", on)
            return
        p.setPen(self._pen(on))
        p.drawLine(a, b)
        for q in (a, b):
            p.drawLine(q - QPointF(4, 0), q + QPointF(4, 0))

    # ---- 누른 칸
    def value_tag(self, p: QPainter, r: QRectF, center: QPointF, text: str, on: bool = True) -> QRectF:
        self._taken = super().value_tag(p, r, center, text, on)
        return self._taken

    def _away(self, name: str, a: QPointF, b: QPointF, flat: bool) -> QPointF:
        key = self.focus_key
        if key in HOLE_KEYS or key == "tip.initial_gap_mm":
            return QPointF(0, 0)
        if key in BOTTOM_KEYS:
            return QPointF(0, self._ground + BELOW - a.y())
        if flat:                                                  # 팁의 지름, 지그 판의 두께
            return QPointF(0, -8)
        return QPointF(-9 if key == "tip.length_mm" else self._left - 9 - a.x(), 0)

    def place_text(self, p: QPainter, r: QRectF, a: QPointF, b: QPointF, flat: bool, away: QPointF, text: str) -> None:
        mid, half = (a + b) / 2, self._half_width(text) + 5
        if self.focus_key in BOTTOM_KEYS:                         # 선 위에, 짧으면 선의 옆에
            beside = min(a.x(), b.x()) - half
            fits = abs(a.x() - b.x()) > 2 * half + 16
            x = mid.x() if fits else beside if beside - half >= r.left() else max(a.x(), b.x()) + half
            self.value_tag(p, r, QPointF(x, mid.y()), text)
        elif self.focus_key in ("jig_plate.thickness_mm", "tip.initial_gap_mm"):       # 왼쪽의 빈 곳에
            edge = min(a.x(), b.x()) - (0 if flat else self.place.tip.size_a / 2.0 * self._scale)
            self.value_tag(p, r, QPointF(edge - half, mid.y()), text)
        else:
            super().place_text(p, r, a, b, flat, away, text)

    # ---------------------------------------------------------------- 앞에서 본 그림
    def _top(self, p: QPainter, r: QRectF) -> None:
        at = self.place
        view = self._view(r, 0)
        ends = [x for s in at.supports for x in s.span_a]
        self._hatch(p, view.at(min(ends), 0.0).x() - 10, view.at(max(ends), 0.0).x() + 10, self._ground)
        for s in at.supports:
            self._fill(p, view.rect(s), SUPPORT, self._is("supports.material"))
        plate, hole = QPainterPath(), self._hole_path(view)
        plate.addRect(view.rect(at.plate))
        plate.addPath(hole)
        self._fill(p, plate, PLATE, self._is("jig_plate.material"), PLATE_ALPHA)
        if at.tape is not None and at.inner is not None and at.panel is not None:
            ring = QPainterPath()
            ring.addRect(view.rect(at.tape))
            ring.addRect(view.rect(at.inner))
            self._fill(p, ring, TAPE_COLOR)
            self._fill(p, view.rect(at.panel), PANEL, alpha=PLATE_ALPHA)
        self._tip(p, view, at.tip.a)
        self._top_mesh(p, view)
        p.setPen(QPen(ACCENT if self._is(*HOLE_KEYS) else INK, 2.2 if self._is(*HOLE_KEYS) else 1.2))
        p.setBrush(Qt.NoBrush)
        p.drawPath(hole)
        self._cut_line(p, view)
        self._rub(p, view, at.tip.span_a, None if at.panel is None else at.panel.span_a)
        self._focused(p, r, view, "front")
        self._front_names(p, r, view)
        self._standing(p, r, view)

    def _cut_line(self, p: QPainter, view: _View) -> None:
        """단면을 자른 자리."""
        box = view.rect(self.place.plate)
        x = view.at(self.place.tip.a, 0.0).x()
        p.setPen(QPen(FAINT, 1, Qt.DashLine))
        p.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))

    def _rub(self, p: QPainter, view: _View, tip: tuple[float, float], panel: tuple[float, float] | None) -> None:
        """마찰 칸: 팁이 창판의 윗변에 닿는 곳(`tip`·`panel` = 그림의 가로 범위)."""
        if panel is None or not self._is(*FRICTION_KEYS):
            return
        x0, x1 = max(tip[0], panel[0]), min(tip[1], panel[1])
        if x1 > x0:
            top = self.place.panel.span_b[1]                      # type: ignore[union-attr]
            p.setPen(QPen(ACCENT, 2.6))
            p.drawLine(view.at(x0, top), view.at(x1, top))

    def _front_names(self, p: QPainter, r: QRectF, view: _View) -> None:
        at = self.place
        tip = view.rect(at.tip)
        self.name_inside(p, tip, "팁")
        plate, hole, support = view.rect(at.plate), view.rect(at.hole), view.rect(at.supports[0])
        marks = [("지그 판", QPointF(plate.left() + 6, plate.top() + min(0.3 * plate.height(), 14.0))),
                 ("구멍", QPointF(hole.center().x() - 0.35 * hole.width(), hole.center().y() + 0.35 * hole.height())
                  if at.round_hole else QPointF(hole.left() + 2, hole.bottom() - 0.2 * hole.height())),
                 ("받침", QPointF(support.left() + 2, max(support.bottom() - 6, support.center().y())))]
        if at.tape is not None and at.inner is not None and at.panel is not None:
            outer, inner, panel = view.rect(at.tape), view.rect(at.inner), view.rect(at.panel)
            marks.append(("테이프", QPointF((outer.left() + inner.left()) / 2, outer.center().y())))
            marks.append(("창판", QPointF(panel.left() + 3, panel.top() + 4)))
        self._notes(p, r, marks, right=False)

    def _standing_texts(self) -> list[str]:
        """앞에서 본 그림의 오른쪽에 늘 보이는 두 치수: 지그 위로 나온 높이와 아래 여유(시편을 모르면 없다)."""
        at = self.place
        if at.standout is None or at.room is None:
            return []
        above, room = (0.0 if abs(v) < LEVEL else v for v in (at.standout, at.room))      # 계산의 끝자리(-0, 1e-15)를 적지 않는다
        rises = "지그와 같은 높이" if not above else f"지그 위로 {above:.4g} mm" if above > 0 else f"지그보다 {-above:.4g} mm 낮음"
        return [rises, f"아래 여유 {room:.4g} mm"]

    def _standing(self, p: QPainter, r: QRectF, view: _View) -> None:
        at, texts = self.place, self._standing_texts()
        if at.panel is None:
            return
        panel, plate = view.rect(at.panel), view.rect(at.plate)
        x = max(view.rect(b).right() for b in (*at.supports, at.plate, at.panel, at.tip)) + 10
        rows = (((plate.right(), plate.top()), (panel.right(), panel.top()), at.standout),
                ((panel.right(), panel.bottom()), (panel.right(), self._ground), at.room))
        for (a, b, value), text, y in zip(rows, texts, self._spread(r, [(a[1] + b[1]) / 2 for a, b, _v in rows])):
            bad = value is not None and value < LEVEL
            p.setPen(QPen(FAINT, 1))
            for q in (a, b):
                p.drawLine(QPointF(*q), QPointF(x + 4, q[1]))
            self._tick(p, QPointF(x, a[1]), QPointF(x, b[1]), bad)
            box = QRectF(x + 8, y - 8, r.right() - x - 8, 16)
            if self._free(box):
                p.setPen(ACCENT if bad else INK)
                p.setFont(self._small_font(bad))
                p.drawText(box, Qt.AlignLeft | Qt.AlignVCenter, text)

    # ---------------------------------------------------------------- 옆에서 자른 단면
    def _cut(self, p: QPainter, r: QRectF) -> None:
        at, half = self.place, self.place.tip.size_a / 2.0
        view = self._view(r, 1)
        self._hatch(p, view.at(at.support_side[0], 0.0).x() - 10, view.at(max(half, at.panel_side[1]), 0.0).x() + 10, self._ground)
        support = view.box(at.support_side, at.supports[0].span_b)
        self._fill(p, support, SUPPORT, self._is("supports.material"))
        if self._is("mesh.support_size_mm"):
            step = float(self.values.get("mesh.support_size_mm") or 0.0) * view.scale
            self._lines(p, support, step, step)
        plates = [view.box(at.plate_side, n) for n in at.cuts(at.plate, at.hole)]
        for box in plates:
            self._fill(p, box, PLATE, self._is("jig_plate.material"))
        panel = None if at.panel is None else view.box(at.panel_side, at.panel.span_b)
        bands = () if at.tape is None or at.inner is None else at.cuts(at.tape, at.inner)
        if panel is not None:
            self._fill(p, panel, PANEL)
        for n in bands:
            box = view.box(at.tape_side, n)
            if box.width() < THIN:                                # 얇은 테이프도 보이게(가운데는 제자리)
                box = QRectF(box.center().x() - THIN / 2, box.top(), THIN, box.height())
            p.fillRect(box, TAPE_COLOR.darker(115))
        self._tip(p, view, 0.0)
        self._side_mesh(p, view, plates, panel)
        if self._is(*HOLE_KEYS):
            p.setPen(QPen(ACCENT, 2.2))
            for y in ({q for b in plates for q in (b.top(), b.bottom())}
                      - {view.at(0.0, n).y() for n in at.plate.span_b}):
                p.drawLine(QPointF(plates[0].left(), y), QPointF(plates[0].right(), y))
        self._rub(p, view, (-half, half), None if at.panel is None else at.panel_side)
        if panel is not None and self._is(*FRICTION_KEYS):        # 떨어진 창판이 닿는 지그 판 앞면
            p.setPen(QPen(ACCENT, 2.0))
            for box in plates:
                p.drawLine(QPointF(box.right(), box.top()), QPointF(box.right(), box.bottom()))
        self._focused(p, r, view, "side")
        self._side_names(p, r, view, support, plates, panel, bands)
        if panel is not None:
            self._lever(p, r, view, panel)

    def _side_mesh(self, p: QPainter, view: _View, plates: list[QRectF], panel: QRectF | None) -> None:
        both = (*plates, *((panel,) if panel is not None else ()))
        if self._is("mesh.metal_size_mm"):
            step = float(self.values.get("mesh.metal_size_mm") or 0.0) * view.scale
            for box in both:
                self._lines(p, box, 0.0, step)
        for key, boxes in (("mesh.plate_layers", plates), ("mesh.panel_layers", [panel] if panel is not None else [])):
            if self._is(key):
                n = max(int(self.values.get(key) or 1), 1)
                p.setPen(QPen(ACCENT, 1.0))
                for box in boxes:
                    for k in range(n + 1):
                        x = box.left() + box.width() * k / n
                        p.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))

    def _side_names(self, p: QPainter, r: QRectF, view: _View, support: QRectF, plates: list[QRectF], panel: QRectF | None,
                    bands: Sequence[tuple[float, float]]) -> None:
        at = self.place
        if not self._is("mesh.support_size_mm"):                  # 메쉬 선 위에는 적지 않는다
            self.name_inside(p, support, "받침")
        tip = view.box((-at.tip.size_a / 2.0, at.tip.size_a / 2.0), at.tip.span_b)
        self.name_inside(p, tip, "팁")
        if plates:
            top = min(plates, key=QRectF.top)
            self._notes(p, r, [("지그 판", QPointF(top.center().x(), top.top() + 3))], right=False)
        if panel is None:
            return
        marks = [("창판", QPointF(panel.center().x(), panel.top() + 4))]
        if bands:
            high = max(bands)
            marks.append(("테이프", view.at(sum(at.tape_side) / 2.0, (high[0] + high[1]) / 2.0)))
        self._notes(p, r.adjusted(0, 0, view.at(at.tip.size_a / 2.0, 0.0).x() + NAME_SIDE + 8 - r.right(), 0), marks, right=True)

    def _lever_text(self) -> str:
        return f"치우침 {self.place.lever:.4g} mm"

    def _lever(self, p: QPainter, r: QRectF, view: _View, panel: QRectF) -> None:
        """치우침: 팁의 축과 테이프 두께의 가운데를 창판 아래로 내려 그 사이를 바깥 화살표로 잰다."""
        at = self.place
        axis, tape = view.at(0.0, 0.0).x(), view.at(-at.lever, 0.0).x()
        y = panel.bottom() + 9 if panel.bottom() + 16 < self._ground else self._ground + BELOW      # 여유가 좁으면 땅 아래에
        p.setPen(QPen(FAINT, 1, Qt.DashLine))
        p.drawLine(QPointF(axis, view.at(0.0, at.tip_top).y()), QPointF(axis, y + 5))
        p.setPen(QPen(INK, 1))
        for x in (axis, tape):
            p.drawLine(QPointF(x, panel.bottom() + 2), QPointF(x, y + 5))
        for x, way in ((tape, -1.0), (axis, 1.0)):               # 바깥에서 안으로 가리키는 화살촉
            p.drawLine(QPointF(x, y), QPointF(x + 12 * way, y))
            for up in (-3.0, 3.0):
                p.drawLine(QPointF(x, y), QPointF(x + 5 * way, y + up))
        box = QRectF(axis + 16, y - 8, r.right() - axis - 16, 16)
        if self._free(box):
            p.setPen(INK)
            p.setFont(self._small_font())
            p.drawText(box, Qt.AlignLeft | Qt.AlignVCenter, self._lever_text())


__all__ = ["DESCRIPTIONS", "TapeShearDiagram"]
