"""점착 요소 삼선형 법칙(계약 stage26 §3): 넓이 = 파괴 에너지, 속도식, 성립 조건, 재료 필드 ↔ 법칙. 값은 모두 임의 값."""
from __future__ import annotations

import math

import numpy as np
import pytest

from ap_pkg_matfit.domain.cohesive import CohesiveLaw, ModeLaw, law_from_fields, work_at
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion

RATED = ModeLaw(modulus=2.0, strength=0.5, energy=1.0, fg=0.3, strength_rate=0.1, edot_strength=2.0,
                energy_inf=1.8, edot_energy=50.0)


def _area(law: ModeLaw, thickness: float, rate: float | None) -> float:
    t, d1, d2, df = law.points(thickness, rate)
    x = np.unique(np.concatenate((np.linspace(0.0, df, 2001), (d1, d2))))
    y = law.traction(x, thickness, rate)
    assert y.max() == pytest.approx(t)
    return float(np.sum(np.diff(x) * (y[1:] + y[:-1]) / 2))


@pytest.mark.parametrize("thickness", [0.05, 0.2, 1.1])
@pytest.mark.parametrize("fg", [0.0, 0.3, 0.8])
@pytest.mark.parametrize("rate", [None, 0.5, 40.0, 3000.0])
def test_area_is_the_fracture_energy(thickness, fg, rate):
    law = ModeLaw(20.0, 0.5, 1.0, fg, 0.1, 2.0, 1.8, 50.0)
    assert _area(law, thickness, rate) == pytest.approx(law.energy_at(rate), rel=1e-6)


def test_curve_shape():
    law = ModeLaw(modulus=10.0, strength=2.0, energy=1.0, fg=0.4)
    t, d1, d2, df = law.points(0.1)
    assert (t, d1, d2) == (2.0, pytest.approx(0.02), pytest.approx(0.02 + 0.4 * 1.0 / 2.0))
    got = law.traction(np.array([0.0, d1 / 2, d1, (d1 + d2) / 2, d2, (d2 + df) / 2, df, 2 * df, -1.0]), 0.1)
    assert got == pytest.approx([0.0, 1.0, 2.0, 2.0, 2.0, 1.0, 0.0, 0.0, 0.0])


@pytest.mark.parametrize("law", [ModeLaw(10.0, 2.0, 1.0, 0.4), ModeLaw(10.0, 2.0, 1.0), RATED])
def test_work_is_the_integral_of_the_curve(law):
    pts = law.points(0.1, 40.0)
    x = np.unique(np.concatenate((np.linspace(0.0, 1.5 * pts[3], 3001), pts[1:])))
    y = law.traction(x, 0.1, 40.0)
    want = np.concatenate(([0.0], np.cumsum(np.diff(x) * (y[1:] + y[:-1]) / 2)))
    assert work_at(x, *pts) == pytest.approx(want, rel=1e-9, abs=1e-12)
    assert work_at(np.array([-1.0, 9.0]), *pts) == pytest.approx([0.0, law.energy_at(40.0)])


def test_rate_forms():
    assert RATED.strength_at(None) == RATED.strength_at(2.0) == RATED.strength_at(1e-9) == RATED.strength_at(0.0) == 0.5
    assert RATED.strength_at(2.0 * math.e ** 3) == pytest.approx(0.5 + 0.1 * 3)
    assert RATED.energy_at(None) == RATED.energy_at(0.0) == RATED.energy_at(-1.0) == 1.0
    assert RATED.energy_at(1e-3) == pytest.approx(1.0) and RATED.energy_at(1e9) == pytest.approx(1.8, rel=1e-6)
    assert RATED.energy_at(50.0) == pytest.approx(1.0 + 0.8 / math.e)
    brittle = ModeLaw(2.0, 0.5, 1.0, energy_inf=0.4, edot_energy=50.0)          # 빠를수록 잘 깨지는 재료도 된다
    assert brittle.energy_at(1e9) == pytest.approx(0.4) and brittle.issue(0.1, 1e9) == ""
    plain = ModeLaw(2.0, 0.5, 1.0)
    assert (plain.strength_at(1e6), plain.energy_at(1e6)) == (0.5, 1.0)


def test_validity_limit():
    """fg < 1 − T²t / (2·modulus·G)일 때만 떨어지는 구간이 있다."""
    top = 1 - 0.5 ** 2 * 0.2 / (2 * 2.0 * 1.0)
    assert ModeLaw(2.0, 0.5, 1.0, top - 1e-6).issue(0.2) == ""
    over = ModeLaw(2.0, 0.5, 1.0, top + 1e-6)
    assert "평탄 구간 비율" in over.issue(0.2) and "0.2 mm" in over.issue(0.2)
    for call in (lambda: over.points(0.2), lambda: over.traction(np.zeros(2), 0.2)):
        with pytest.raises(MatfitError) as e:
            call()
        assert e.value.code == ErrorCode.INVALID_INPUT
    soft = ModeLaw(modulus=0.01, strength=0.5, energy=1.0)                       # 강성이 낮아 fg를 줄여도 안 된다
    assert "강성 계수를 키우거나" in soft.issue(0.2)
    assert ModeLaw(2.0, 0.5, 1.0).issue(0.0) and ModeLaw(2.0, 0.5, 1.0, fg=1.0).issue(0.2)


def test_law_from_fields_round_trip():
    p = {"rho": 1e-9, "nu": 0.45, "static_e": 3.0, "coh_g": 1.5, "coh_t0": 0.5, "coh_s0": 0.6, "coh_g1c": 1.0,
         "coh_g2c": 2.0, "coh_fg1": 0.2, "coh_t1": 0.1, "coh_edot_t": 2.0, "coh_g1c_inf": 1.8, "coh_edot_g1": 50.0,
         "coh_g2c_inf": 3.0, "coh_edot_g2": 70.0}

    def law(rate: str) -> CohesiveLaw:
        st = PlasticErosion().resolve(ParameterSet.of({f"tape.{k}": v for k, v in p.items()}),
                                      (("tape", "cohesive"),), rate)
        out = law_from_fields(dict(st.materials[0].fields))
        assert out is not None
        return out

    assert law("dynamic") == CohesiveLaw(1e-9, ModeLaw(3.0, 0.5, 1.0, 0.2, 0.1, 2.0, 1.8, 50.0),
                                         ModeLaw(1.5, 0.6, 2.0, energy_inf=3.0, edot_energy=70.0))
    assert law("static") == CohesiveLaw(1e-9, ModeLaw(3.0, 0.5, 1.0, 0.2), ModeLaw(1.5, 0.6, 2.0))
    assert law_from_fields({"ro": 1e-9, "e": 3.0, "pr": 0.45}) is None
