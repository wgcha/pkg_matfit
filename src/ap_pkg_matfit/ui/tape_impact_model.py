"""테이프 고속 탭의 화면 자료(Qt 없음, 계약 stage28-tape-impact §10): 도식이 그릴 배치(`place`)와 칸마다의 치수(`dimensions`), 케이스별
하중의 어림 줄(`estimate`).

배치는 검사에 걸린 값도 그릴 수 있게 오류를 내지 않는다(검사와 조립은 `dupont_geometry`). 좌표는 스테이지 중심에서 잰 (a 가로,
b 세로)와 스테이지 윗면에서 잰 높이 n이고 모두 mm다.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from ap_pkg_matfit.domain.cohesive import COH_REQUIRED, ModeLaw
from ap_pkg_matfit.domain.dupont_calc import ImpactCurve, simulate
from ap_pkg_matfit.domain.dupont_case import case_of, laws_of, offset_note
from ap_pkg_matfit.domain.dupont_plan import load_issues
from ap_pkg_matfit.domain.dupont_spec import DupontAssembly, DupontSpec
from ap_pkg_matfit.domain.opening import Opening
from ap_pkg_matfit.domain.tape_frame import TapeFrame
from ap_pkg_matfit.domain.tape_plan import ArmElastic

PANEL_REQUIRED = ("static_e", "nu", "rho")            # 어림에 필요한 창판의 재료 값
TAPE_REQUIRED = ("rho", *COH_REQUIRED)


@dataclass(frozen=True, slots=True)
class Rect:
    """가운데(a, b)와 크기."""
    a: float
    b: float
    size_a: float
    size_b: float

    @property
    def span_a(self) -> tuple[float, float]:
        return self.a - self.size_a / 2.0, self.a + self.size_a / 2.0

    @property
    def span_b(self) -> tuple[float, float]:
        return self.b - self.size_b / 2.0, self.b + self.size_b / 2.0


@dataclass(frozen=True, slots=True)
class Place:
    """도식에 그릴 배치. 시편을 모르면 `tape`·`inner`·`panel`이 None이고, 팁은 지그 판 밑면 높이에 그린다."""
    base: tuple[float, float]            # 받침 중심(두 받침의 가운데)
    supports: tuple[Rect, Rect]
    plate: Rect
    hole: Rect                           # 원형이면 지름을 가로·세로로
    round_hole: bool
    specimen: tuple[float, float]
    tape: Rect | None                    # 테두리의 바깥
    inner: Rect | None                   # 테두리의 안쪽
    panel: Rect | None
    tip: Rect                            # 지름을 가로·세로로
    top: float                           # 받침 윗면 = 지그 판 밑면
    plate_top: float
    panel_top: float
    panel_low: float
    tip_low: float
    tip_top: float
    cap_radius: float | None

    def hole_cut(self) -> tuple[float, float] | None:
        """팁 가운데를 지나는 단면에서 구멍의 a 범위(그 선이 구멍을 지나지 않으면 None)."""
        db = self.tip.b - self.hole.b
        half = self.hole.size_a / 2.0
        if self.round_hole:
            half = math.sqrt(max(half ** 2 - db ** 2, 0.0))
        elif abs(db) >= self.hole.size_b / 2.0:
            half = 0.0
        return (self.hole.a - half, self.hole.a + half) if half > 0 else None

    def tape_cut(self) -> tuple[tuple[float, float], ...]:
        """그 단면에서 테이프의 a 범위들(테두리의 양쪽 띠, 띠를 따라 자르면 하나)."""
        if self.tape is None or self.inner is None or abs(self.tip.b - self.tape.b) > self.tape.size_b / 2.0:
            return ()
        (o0, o1), (i0, i1) = self.tape.span_a, self.inner.span_a
        return ((o0, i0), (i1, o1)) if abs(self.tip.b - self.inner.b) < self.inner.size_b / 2.0 else ((o0, o1),)


def hole_size(o: Opening) -> tuple[float, float]:
    """구멍의 가로·세로(원형이면 둘 다 지름)."""
    if o.shape == "circle":
        return float(o.diameter_mm or 0.0), float(o.diameter_mm or 0.0)
    return float(o.size_a_mm or 0.0), float(o.size_b_mm or 0.0)


def place(spec: DupontSpec, frame: TapeFrame | None) -> Place:
    """시험 조건(과 시편)의 배치. 위치의 기준은 조립 순서를 따른다(`dupont_geometry`와 같다)."""
    s, p, t, o = spec.supports, spec.jig_plate, spec.tip, spec.jig_plate.opening
    base = (s.offset_a_mm, s.offset_b_mm)
    pa, pb = base[0] + p.offset_a_mm, base[1] + p.offset_b_mm
    ha, hb = hole_size(o)
    sa, sb = pa + spec.specimen_offset_a_mm, pb + spec.specimen_offset_b_mm
    top = s.thickness_mm
    panel_top = top - (frame.tape_thickness_mm if frame is not None else 0.0)
    low = panel_top + t.initial_gap_mm
    tape = inner = panel = None
    if frame is not None:
        w = 2.0 * frame.tape_width_mm
        tape, inner, panel = (Rect(sa, sb, max(a, 0.0), max(b, 0.0)) for a, b in (
            (frame.tape_a_mm, frame.tape_b_mm), (frame.tape_a_mm - w, frame.tape_b_mm - w),
            (frame.panel_a_mm, frame.panel_b_mm)))
    return Place(
        base=base, supports=(Rect(base[0] - s.span_mm / 2.0, base[1], s.width_mm, s.length_mm),
                             Rect(base[0] + s.span_mm / 2.0, base[1], s.width_mm, s.length_mm)),
        plate=Rect(pa, pb, p.size_a_mm, p.size_b_mm), hole=Rect(pa + o.offset_a_mm, pb + o.offset_b_mm, ha, hb),
        round_hole=o.shape == "circle", specimen=(sa, sb), tape=tape, inner=inner, panel=panel,
        tip=Rect(sa + t.offset_a_mm, sb + t.offset_b_mm, t.diameter_mm, t.diameter_mm),
        top=top, plate_top=top + p.thickness_mm, panel_top=panel_top,
        panel_low=panel_top - (frame.panel_thickness_mm if frame is not None else 0.0),
        tip_low=low, tip_top=low + t.length_mm, cap_radius=t.cap_radius_mm)


@dataclass(frozen=True, slots=True)
class Dimension:
    """칸 하나의 치수선: 어느 그림(`top` = 위에서 본 그림, `cut` = 단면)의 어디서 어디까지인가(mm)."""
    view: str
    start: tuple[float, float]
    end: tuple[float, float]


def dimensions(at: Place) -> dict[str, Dimension]:
    """칸 이름 → 치수선. 여기 없는 칸(재질·마찰·메쉬)은 도식이 그 부품이나 닿는 면을 칠한다."""
    left, plate, hole, tip = at.supports[0], at.plate, at.hole, at.tip
    (s0, s1), (p0, p1) = left.span_a, plate.span_a

    def top(a0: float, b0: float, a1: float, b1: float) -> Dimension:
        return Dimension("top", (a0, b0), (a1, b1))

    def cut(a0: float, n0: float, a1: float, n1: float) -> Dimension:
        return Dimension("cut", (a0, n0), (a1, n1))

    out = {
        "supports.thickness_mm": cut(s1, 0.0, s1, at.top), "supports.width_mm": cut(s0, 0.0, s1, 0.0),
        "supports.length_mm": top(s0, left.span_b[0], s0, left.span_b[1]),
        "supports.span_mm": cut(left.a, 0.0, at.supports[1].a, 0.0),
        "jig_plate.size_a_mm": top(p0, plate.span_b[1], p1, plate.span_b[1]),
        "jig_plate.size_b_mm": top(p1, plate.span_b[0], p1, plate.span_b[1]),
        "jig_plate.thickness_mm": cut(p1, at.top, p1, at.plate_top),
        "jig_plate.opening.diameter_mm": top(hole.span_a[0], hole.b, hole.span_a[1], hole.b),
        "jig_plate.opening.size_a_mm": top(hole.span_a[0], hole.b, hole.span_a[1], hole.b),
        "jig_plate.opening.size_b_mm": top(hole.a, hole.span_b[0], hole.a, hole.span_b[1]),
        "tip.diameter_mm": cut(tip.span_a[0], at.tip_top, tip.span_a[1], at.tip_top),
        "tip.length_mm": cut(tip.span_a[1], at.tip_low, tip.span_a[1], at.tip_top),
        "tip.initial_gap_mm": cut(tip.a, at.panel_top, tip.a, at.tip_low),
    }
    # 위치 a·b: 기준이 되는 중심에서 그 부품의 중심까지
    for key, origin, center in (("supports.offset", (0.0, 0.0), at.base), ("jig_plate.offset", at.base, (plate.a, plate.b)),
                                ("jig_plate.opening.offset", (plate.a, plate.b), (hole.a, hole.b)),
                                ("specimen_offset", (plate.a, plate.b), at.specimen),
                                ("tip.offset", at.specimen, (tip.a, tip.b))):
        out[f"{key}_a_mm"] = top(origin[0], center[1], center[0], center[1])
        out[f"{key}_b_mm"] = top(center[0], origin[1], center[0], center[1])
    return out


# ---------------------------------------------------------------- 케이스별 하중의 어림 줄

def missing_values(frame: TapeFrame, known: Mapping[str, float], heads: Callable[[str], str]) -> str:
    """어림에 필요한데 비어 있는 재료 값의 안내(다 있으면 빈 글). `known` = 재료 표의 값(`재료.칸` → 값), `heads` = 칸 → 표의 이름."""
    parts = []
    for who, material, names in (("창판", frame.panel_material, PANEL_REQUIRED), ("테이프", frame.tape_material, TAPE_REQUIRED)):
        empty = [heads(n) for n in names if f"{material}.{n}" not in known]
        if empty:
            parts.append(f"{who}({material})의 {', '.join(empty)}")
    return f"{' / '.join(parts)} 값이 없어 어림할 수 없습니다 — 시편 설계 탭의 재료 표에 넣으세요" if parts else ""


@lru_cache(maxsize=64)
def _solved(frame: TapeFrame, spec: DupontSpec, panel: ArmElastic, law: ModeLaw, velocity: float, mass_t: float,
            end_time_s: float) -> ImpactCurve:
    """빠른 계산 한 번(4 ~ 14 ms). 같은 값이면 다시 풀지 않는다."""
    return simulate(case_of(frame, spec, panel, velocity, mass_t, end_time_s), law, rated=True)


def needed_energy(law: ModeLaw, rate: float | None, area_mm2: float) -> float:
    """테이프를 다 떼는 데 드는 에너지 mJ. 속도를 모르면(항복하지 않음) 고속 값과 정적 값 가운데 큰 쪽(`load_issues`와 같다)."""
    if rate is None and law.energy_inf is not None:
        return max(law.energy, law.energy_inf) * area_mm2
    return law.energy_at(rate) * area_mm2


@dataclass(frozen=True, slots=True)
class LoadEstimate:
    """어림 줄 하나와 그 아래 경고들."""
    line: str
    warnings: tuple[str, ...]


def estimate_line(velocity: float, mass_t: float, need: float, curve: ImpactCurve, moved: str = "벌어짐") -> str:
    """어림 줄의 글. `need` = 테이프를 다 떼는 데 드는 에너지 mJ, `moved` = 테이프가 움직이는 방향의 이름."""
    speed = "항복하지 않음" if curve.rate is None else f"{curve.rate:,.3g} /s" if curve.rate < 1000 else f"{curve.rate:,.0f} /s"
    fall = (f"{curve.break_time * 1e3:.3g} ms에 떨어짐" if curve.break_time is not None else
            f"떨어지지 않음(끊어지는 {moved}의 {100.0 * curve.opening_ratio:.0f} %까지)")
    return (f"충격 에너지 {0.5 * mass_t * velocity ** 2:.3g} mJ / 필요한 에너지 {need:.3g} mJ / 테이프 속도 {speed} / "
            f"예상: {fall}")


def estimate(asm: DupontAssembly, materials: Mapping[str, Mapping[str, float]], velocity: float, mass_t: float,
             end_time_s: float) -> LoadEstimate:
    """케이스 하중의 어림: 충격 에너지, 필요한 에너지, 테이프 속도, 떨어지는 때. 재료 값이 없거나 풀 수 없으면 MatfitError."""
    frame, spec = asm.frame, asm.spec
    panel, law = laws_of(frame, materials)
    curve = _solved(frame, spec, panel, law.mode1, velocity, mass_t, end_time_s)
    warnings = [i.message for i in load_issues(
        asm, panel, law, velocity=velocity, mass_t=mass_t, end_time_s=end_time_s, rated=True, tape_rate=curve.rate,
        panel_travel_mm=float(curve.panel_x.max()), panel_force_n=curve.bend_force_max)]
    note = offset_note(spec)
    line = estimate_line(velocity, mass_t, needed_energy(law.mode1, curve.rate, frame.area_mm2), curve)
    return LoadEstimate(line, (*warnings, *((note,) if note else ())))


def material_fields(model: Any, baseline: Any, modes: Sequence[tuple[str, str]]) -> dict[str, dict[str, float]]:
    """재료 표의 값을 고속 시험의 재료 필드로 푼다(`model` = 재료 모델 `resolve`). 값이 빠졌으면 MatfitError."""
    return {m.material: dict(m.fields) for m in model.resolve(baseline, modes, "dynamic").materials}


__all__ = ["PANEL_REQUIRED", "TAPE_REQUIRED", "Dimension", "LoadEstimate", "Place", "Rect", "dimensions", "estimate",
           "estimate_line", "hole_size", "material_fields", "missing_values", "needed_energy", "place"]
