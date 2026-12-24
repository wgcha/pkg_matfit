"""듀폰 지그 판 + 받침의 닫힌 식(계약 stage28-tape-impact §8.2). 치수·재질은 모두 일반 예시값이다."""
from __future__ import annotations

import time
from dataclasses import replace

import pytest

from ap_pkg_matfit.domain.chit_spec import ContactOptions, ElasticSpec
from ap_pkg_matfit.domain.dupont_plate import _bend, plate_spring
from ap_pkg_matfit.domain.dupont_spec import DupontSpec, default_spec
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.opening import Opening
from ap_pkg_matfit.domain.tape_frame import new_frame

FRAME, SPEC = new_frame(), default_spec()
ALU = ElasticSpec(7.0e4, 0.33, 2.7e-9)
RECT = Opening("rect", size_a_mm=25.0, size_b_mm=25.0)


def plate(spec: DupontSpec = SPEC, **changes) -> DupontSpec:
    return replace(spec, jig_plate=replace(spec.jig_plate, **changes))


def wide_supports(span: float) -> DupontSpec:
    return replace(SPEC, supports=replace(SPEC.supports, span_mm=span))


OFFSET = replace(plate(opening=Opening("circle", 25.0, offset_a_mm=1.0, offset_b_mm=-0.5)),
                 specimen_offset_a_mm=1.0, specimen_offset_b_mm=1.0)
LOOSE = replace(SPEC, contacts=ContactOptions("automatic"))
# 강성 kN/mm, 유효 질량 g
FORMULA = {
    "steel 5": (SPEC, 498.3, 57.8), "steel 3": (plate(thickness_mm=3.0), 180.7, 39.1),
    "steel 6": (plate(thickness_mm=6.0), 658.7, 66.4), "alu 3": (plate(thickness_mm=3.0, material=ALU), 66.7, 13.9),
    "alu 6": (plate(thickness_mm=6.0, material=ALU), 304.1, 24.4), "rect": (plate(opening=RECT), 484.6, 49.8),
    "gap 60": (wide_supports(70.0), 149.6, 86.6), "offset": (OFFSET, 499.3, 58.5), "loose": (LOOSE, 121.5, 57.2)}
SOLID_FE = {"steel 3": (222, 48), "steel 5": (625, 73), "steel 6": (851, 85), "alu 3": (86, 17), "alu 6": (368, 30),
            "rect": (571, 62)}


@pytest.mark.parametrize("name", FORMULA)
def test_reference_values(name):
    spec, stiffness, mass = FORMULA[name]
    got = plate_spring(FRAME, spec)
    assert (got.stiffness / 1e3, got.mass_t * 1e6) == pytest.approx((stiffness, mass), rel=5e-3)


@pytest.mark.parametrize("name", SOLID_FE)
def test_close_to_the_solid_model(name):
    """지그 판과 받침을 함께 푼 3차원 유한요소와 ±30 % 안."""
    got = plate_spring(FRAME, FORMULA[name][0])
    assert (got.stiffness / 1e3, got.mass_t * 1e6) == pytest.approx(SOLID_FE[name], rel=0.3)


@pytest.mark.parametrize("name", FORMULA)
def test_deflection_agrees_with_the_energy(name):
    """처짐 곡선을 하중으로 가중 평균한 값 = 에너지로 구한 유연도."""
    bent = _bend(FRAME, FORMULA[name][0])
    assert bent.load.sum() == pytest.approx(1.0, rel=1e-12)
    assert bent.load @ bent.deflection == pytest.approx(bent.compliance, rel=1e-9)


def test_mirrored_layouts_are_equal():
    away = plate(OFFSET, offset_a_mm=0.7)
    hole = away.jig_plate.opening
    mirrored = replace(plate(away, offset_a_mm=-0.7, opening=replace(hole, offset_a_mm=-1.0, offset_b_mm=0.5)),
                       specimen_offset_a_mm=-1.0, specimen_offset_b_mm=-1.0)
    a, b = plate_spring(FRAME, away), plate_spring(FRAME, mirrored)
    assert (a.stiffness, a.mass_t) == pytest.approx((b.stiffness, b.mass_t), rel=1e-9)


def test_impossible_layouts_are_refused():
    for spec, what in ((wide_supports(42.0), "받침 간격을 늘리거나"), (plate(opening=Opening("circle", 70.0)), "구멍을 줄이거나")):
        with pytest.raises(MatfitError) as e:
            plate_spring(FRAME, spec)
        assert e.value.code is ErrorCode.INVALID_INPUT and what in e.value.message


def test_fast_enough_for_live_editing():
    def once() -> float:
        start = time.perf_counter()
        plate_spring(FRAME, SPEC)
        return time.perf_counter() - start
    assert min(once() for _ in range(5)) < 5e-3
