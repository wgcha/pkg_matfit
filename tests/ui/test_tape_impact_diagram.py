"""테이프 고속 탭의 도식(계약 stage28-tape-impact §10): 실제 비율, 칸마다 바뀌는 강조, 그림이 자기 칸 안에 그려지는지."""
from __future__ import annotations

from dataclasses import replace

import pytest
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPixmap

from ap_pkg_matfit.domain.dupont_spec import TapeImpactMethod, default_spec
from ap_pkg_matfit.domain.opening import Opening
from ap_pkg_matfit.domain.tape_frame import new_frame
from ap_pkg_matfit.ui.pages.tape_impact_editor import TapeImpactEditor
from ap_pkg_matfit.ui.tape_impact_diagram import DESCRIPTIONS, HOLE_KEYS, TapeImpactDiagram, _View


def _spec(shape: str):  # noqa: ANN202
    s = default_spec()
    if shape == "circle":
        return s
    return replace(s, jig_plate=replace(s.jig_plate, offset_a_mm=1.0, opening=Opening("rect", None, 24.0, 20.0, 1.0, 0.5)),
                   specimen_offset_a_mm=1.0, specimen_offset_b_mm=1.0,
                   tip=replace(s.tip, diameter_mm=14.0, cap_radius_mm=20.0, offset_a_mm=1.0, offset_b_mm=0.5))


def _diagram(shape: str, frame=new_frame()) -> tuple[TapeImpactDiagram, TapeImpactEditor]:  # noqa: ANN001, B008
    ed = TapeImpactEditor()
    ed.load(TapeImpactMethod("m", None, _spec(shape)))  # type: ignore[arg-type]
    d = TapeImpactDiagram()
    d.show_setup(ed.spec(), frame, ed.values())
    return d, ed


def _red(d: TapeImpactDiagram, key: str) -> frozenset[tuple[int, int]]:
    """그 칸을 누른 도식에서 빨갛게 칠한 점들(아래 설명 줄은 빼고)."""
    d.set_focus_key(key)
    d.resize(680, 240)
    img = d.grab().toImage()
    return frozenset((x, y) for x in range(0, img.width(), 2) for y in range(0, int(img.height() * 0.8), 2)
                     if (c := img.pixelColor(x, y)).red() - max(c.green(), c.blue()) > 90)


@pytest.mark.parametrize("shape", ["circle", "rect"])
def test_every_field_changes_the_highlight(qapp, shape):
    d, ed = _diagram(shape)
    keys = [k for k in ed.values() if k in DESCRIPTIONS and not (k in HOLE_KEYS and ed.values()[k] is None)]
    assert set(ed.fields) <= set(DESCRIPTIONS) and len(keys) >= len(ed.fields) + 4
    base = _red(d, "")
    assert not base
    marks = {k: _red(d, k) for k in keys}
    assert all(marks.values()), [k for k, m in marks.items() if not m]
    assert all(d.describe(k) and d.value_text(k) for k in keys)
    # 서로 다른 치수는 다른 자리를 강조한다(마찰 세 칸은 같은 닿는 면을, 0인 위치는 겹친 두 중심을 칠한다)
    own = [m for k, m in marks.items() if not k.startswith("contacts.friction") and not ("offset_" in k and not ed.values()[k])]
    assert len(set(own)) == len(own)


def test_both_views_keep_the_real_ratio(qapp):
    v = _View(QRectF(0, 0, 300, 100), (-30.0, 30.0), (0.0, 40.0))
    box = v.box((-10.0, 10.0), (0.0, 20.0))
    assert box.width() == pytest.approx(box.height()) and box.width() == pytest.approx(20.0 * v.scale)
    assert v.scale == pytest.approx(100.0 / 40.0)


@pytest.mark.parametrize("shape", ["circle", "rect"])
@pytest.mark.parametrize("key", ["", "jig_plate.size_a_mm", "jig_plate.opening.size_b_mm", "tip.diameter_mm", "supports.span_mm",
                                 "tip.offset_a_mm"])
def test_diagram_stays_inside_its_views(qapp, shape, key):
    d, _ed = _diagram(shape)
    d.set_focus_key(key)
    pm = QPixmap(760, 320)
    pm.fill(Qt.white)
    left, right = QRectF(20, 70, 330, 150), QRectF(400, 70, 330, 150)
    p = QPainter(pm)
    d.paint_views(p, left, right)
    p.end()
    img = pm.toImage()
    outside = [(x, y) for x in range(0, 760, 2) for y in range(0, 320, 2)
               if not any(r.adjusted(-7, -3, 7, 3).contains(QPointF(x, y)) for r in (left, right))
               and img.pixelColor(x, y).name() != "#ffffff"]
    assert not outside, (key, outside[:5])


def test_texts_of_empty_and_counted_values(qapp):
    d, _ed = _diagram("circle", None)                                            # 시편이 없어도 그린다
    assert not d.grab().isNull() and d.place.panel is None
    assert d.value_text("tip.cap_radius_mm") == "평평" and d.value_text("jig_plate.opening.shape") == "원형"
    assert d.value_text("mesh.tape_width_elements").endswith("개") and d.value_text("tip.diameter_mm") == "20\u00a0mm"
