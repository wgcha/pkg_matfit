"""테이프 고속 전단 탭의 화면 자료(Qt 없음, 계약 stage30-tape-shear §8): 도식이 그릴 배치(`place`)와 칸마다의 치수(`dimensions`),
케이스별 하중의 어림 줄(`estimate`). 노멀 탭의 `tape_impact_model`과 짝이다.

배치는 검사에 걸린 값도 그릴 수 있게 오류를 내지 않는다(검사와 조립은 `dupont_shear_geometry`). 가로 a는 스테이지 중심에서, 높이는
스테이지 윗면에서, 앞뒤는 팁의 축에서 재고(앞이 +) 모두 mm다. 앞에서 본 그림의 `Rect`는 (가로 a, 높이)를 담는다.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache

from ap_pkg_matfit.domain.cohesive import CohesiveLaw
from ap_pkg_matfit.domain.dupont_case import laws_of
from ap_pkg_matfit.domain.dupont_shear_calc import ShearCurve, simulate
from ap_pkg_matfit.domain.dupont_shear_case import case_of, load_issues, offset_note
from ap_pkg_matfit.domain.dupont_shear_spec import ShearAssembly
from ap_pkg_matfit.domain.dupont_spec import DupontSpec
from ap_pkg_matfit.domain.tape_frame import TapeFrame
from ap_pkg_matfit.domain.tape_plan import ArmElastic
from ap_pkg_matfit.ui.tape_impact_model import Dimension, LoadEstimate, Rect, estimate_line, hole_size, needed_energy

Span = tuple[float, float]


@dataclass(frozen=True, slots=True)
class ShearPlace:
    """도식에 그릴 배치. 시편을 모르면 `tape`·`inner`·`panel`이 None이고, 팁은 지그 판 윗변 위에 그린다."""
    base: tuple[float, float]            # 받침의 가운데(a, 높이)
    supports: tuple[Rect, Rect]
    plate: Rect
    hole: Rect                           # 원형이면 지름을 가로·높이로
    round_hole: bool
    specimen: tuple[float, float]        # 테이프의 가운데(a, 높이)
    tape: Rect | None                    # 테두리의 바깥
    inner: Rect | None                   # 테두리의 안쪽
    panel: Rect | None
    tip: Rect
    cap_radius: float | None
    support_side: Span                   # 앞뒤 자리(뒤, 앞)
    plate_side: Span
    tape_side: Span
    panel_side: Span

    @property
    def tip_low(self) -> float:
        return self.tip.span_b[0]

    @property
    def tip_top(self) -> float:
        return self.tip.span_b[1]

    @property
    def standout(self) -> float | None:
        """지그 위로 나온 높이: 창판 윗변 − 지그 판 윗변(음수 = 창판이 더 낮다)."""
        return None if self.panel is None else self.panel.span_b[1] - self.plate.span_b[1]

    @property
    def room(self) -> float | None:
        """아래 여유: 창판 아랫변에서 스테이지까지."""
        return None if self.panel is None else self.panel.span_b[0]

    @property
    def lever(self) -> float:
        """치우침: 테이프 두께의 가운데에서 팁의 축까지."""
        return -sum(self.tape_side) / 2.0

    def cuts(self, outer: Rect, inner: Rect) -> tuple[Span, ...]:
        """팁 가운데를 지나는 앞뒤 단면에서 `inner`를 뚫은 `outer`가 남는 높이 범위들."""
        low, high = outer.span_b
        half = inner.size_b / 2.0
        if inner is self.hole and self.round_hole:
            half = max(half ** 2 - (self.tip.a - inner.a) ** 2, 0.0) ** 0.5
        elif abs(self.tip.a - inner.a) >= inner.size_a / 2.0:
            half = 0.0
        if half <= 0:
            return ((low, high),)
        return tuple(s for s in ((low, inner.b - half), (inner.b + half, high)) if s[1] > s[0])


def place(spec: DupontSpec, frame: TapeFrame | None) -> ShearPlace:
    """시험 조건(과 시편)의 배치. 위치의 기준은 조립 순서를 따른다(`dupont_shear_geometry.build_assembly`와 같다)."""
    s, p, t, o = spec.supports, spec.jig_plate, spec.tip, spec.jig_plate.opening
    base = (s.offset_a_mm, s.thickness_mm / 2.0)
    pa, pn = base[0] + p.offset_a_mm, base[1] + p.offset_b_mm
    sa, sn = pa + spec.specimen_offset_a_mm, pn + spec.specimen_offset_b_mm
    plate = Rect(pa, pn, p.size_a_mm, p.size_b_mm)
    ha, hn = hole_size(o)
    tape = inner = panel = None
    thick = film = 0.0
    top = plate.span_b[1]
    if frame is not None:
        w, thick, film = 2.0 * frame.tape_width_mm, frame.panel_thickness_mm, frame.tape_thickness_mm
        tape, inner = (Rect(sa, sn, max(frame.tape_a_mm - cut, 0.0), max(frame.tape_b_mm - cut, 0.0)) for cut in (0.0, w))
        panel = Rect(sa, sn + frame.panel_shift_b_mm, frame.panel_a_mm, frame.panel_b_mm)
        top = panel.span_b[1]
    tape_front = -thick / 2.0
    tape_back = tape_front - film
    front = tape_back - p.thickness_mm
    return ShearPlace(
        base=base, supports=(Rect(base[0] - s.span_mm / 2.0, base[1], s.width_mm, s.thickness_mm),
                             Rect(base[0] + s.span_mm / 2.0, base[1], s.width_mm, s.thickness_mm)),
        plate=plate, hole=Rect(pa + o.offset_a_mm, pn + o.offset_b_mm, ha, hn), round_hole=o.shape == "circle",
        specimen=(sa, sn), tape=tape, inner=inner, panel=panel,
        tip=Rect(sa + t.offset_a_mm, top + t.initial_gap_mm + t.length_mm / 2.0, t.diameter_mm, t.length_mm),
        cap_radius=t.cap_radius_mm, support_side=(front - s.length_mm, front), plate_side=(front, tape_back),
        tape_side=(tape_back, tape_front), panel_side=(tape_front, -tape_front))


def dimensions(at: ShearPlace) -> dict[str, Dimension]:
    """칸 이름 → 치수선(`front` = 앞에서 본 그림, `side` = 옆에서 자른 단면). 여기 없는 칸(재질·마찰·메쉬)은 도식이 그 부품이나 닿는
    면을 칠한다."""
    left, plate, hole, tip = at.supports[0], at.plate, at.hole, at.tip
    (s0, s1), (p0, p1), (t0, t1) = left.span_a, plate.span_a, tip.span_a
    back, seat = at.support_side

    def front(a0: float, n0: float, a1: float, n1: float) -> Dimension:
        return Dimension("front", (a0, n0), (a1, n1))

    def side(b0: float, n0: float, b1: float, n1: float) -> Dimension:
        return Dimension("side", (b0, n0), (b1, n1))

    low, high = plate.span_b
    out = {
        "supports.thickness_mm": side(back, 0.0, back, left.span_b[1]), "supports.width_mm": front(s0, 0.0, s1, 0.0),
        "supports.length_mm": side(back, 0.0, seat, 0.0), "supports.span_mm": front(left.a, 0.0, at.supports[1].a, 0.0),
        "jig_plate.size_a_mm": front(p0, low, p1, low), "jig_plate.size_b_mm": front(p0, low, p0, high),
        "jig_plate.thickness_mm": side(at.plate_side[0], high, at.plate_side[1], high),
        "jig_plate.opening.diameter_mm": front(hole.span_a[0], hole.b, hole.span_a[1], hole.b),
        "jig_plate.opening.size_a_mm": front(hole.span_a[0], hole.b, hole.span_a[1], hole.b),
        "jig_plate.opening.size_b_mm": front(hole.a, hole.span_b[0], hole.a, hole.span_b[1]),
        "tip.diameter_mm": front(t0, at.tip_top, t1, at.tip_top), "tip.length_mm": front(t0, at.tip_low, t0, at.tip_top),
        "tip.initial_gap_mm": side(0.0, (at.plate if at.panel is None else at.panel).span_b[1], 0.0, at.tip_low),
    }
    # 위치 a와 높이 위치: 기준이 되는 가운데에서 그 부품의 가운데까지
    for key, origin, center in (("supports.offset", (0.0, at.base[1]), at.base), ("jig_plate.offset", at.base, (plate.a, plate.b)),
                                ("jig_plate.opening.offset", (plate.a, plate.b), (hole.a, hole.b)),
                                ("specimen_offset", (plate.a, plate.b), at.specimen),
                                ("tip.offset", at.specimen, (tip.a, tip.b))):
        out[f"{key}_a_mm"] = front(origin[0], center[1], center[0], center[1])
        if not key.startswith(("supports", "tip")):             # 받침과 팁은 스테이지와 창판이 높이를 정한다
            out[f"{key}_b_mm"] = front(center[0], origin[1], center[0], center[1])
    return out


# ---------------------------------------------------------------- 케이스별 하중의 어림 줄

@lru_cache(maxsize=64)
def _solved(asm: ShearAssembly, panel: ArmElastic, law: CohesiveLaw, velocity: float, mass_t: float, end_time_s: float
            ) -> tuple[ShearCurve, tuple[str, ...]]:
    """빠른 계산과 하중 경고. 같은 값이면 다시 풀지 않는다."""
    curve = simulate(case_of(asm.frame, asm.spec, panel, law.mode1, velocity, mass_t, end_time_s), law.mode2, rated=True)
    issues = load_issues(asm, panel, law, velocity=velocity, mass_t=mass_t, end_time_s=end_time_s, rated=True)
    return curve, tuple(i.message for i in issues)


def estimate(asm: ShearAssembly, materials: Mapping[str, Mapping[str, float]], velocity: float, mass_t: float,
             end_time_s: float) -> LoadEstimate:
    """케이스 하중의 어림(노멀과 같은 줄, 전단 방향의 법칙). 재료 값이 없거나 풀 수 없으면 MatfitError."""
    panel, law = laws_of(asm.frame, materials)
    curve, warnings = _solved(asm, panel, law, velocity, mass_t, end_time_s)
    need, note = needed_energy(law.mode2, curve.rate, asm.frame.area_mm2), offset_note(asm.spec)
    return LoadEstimate(estimate_line(velocity, mass_t, need, curve, "미끄러짐"), (*warnings, *((note,) if note else ())))


__all__ = ["ShearPlace", "dimensions", "estimate", "place"]
