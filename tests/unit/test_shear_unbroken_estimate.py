"""떨어지지 않은 전단 곡선만으로 한 [초기값 추정](계약 stage30-tape-shear §6.3): 다른 골에 빠지지 않는가, 두 값 모두 "주의"와 고칠 법이 붙는가.
치수·재료는 모두 일반 예시값이다."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.application.dupont_fit import INTACT, FrameCase, ShearFit
from ap_pkg_matfit.domain.dupont_identify import STATIC, estimate
from ap_pkg_matfit.domain.dupont_shear_calc import simulate
from ap_pkg_matfit.domain.dupont_shear_case import SHEAR_READING
from tests.unit.test_dupont_shear_case import EXAMPLE, hit

LAW = replace(EXAMPLE.mode2, energy=0.75)              # 속도에 따른 변화 없는 예시 법칙(S0 6 → 아래에서 11로)
TRUE = replace(LAW, strength=11.0)


def _case(name: str, velocity: float, noise: float = 0.0, seed: int = 0) -> FrameCase:
    impact = hit(velocity)
    curve = simulate(impact, TRUE, rated=False)
    t = np.linspace(0.0, impact.end_time_s, 1001)
    f = np.interp(t, curve.time, curve.force)
    f = f + noise * f.max() * np.random.default_rng(seed).standard_normal(f.size)
    return FrameCase(name, "tape", impact, LAW, (t.tobytes(), f.tobytes()), kind="shear")


@pytest.mark.parametrize("velocity", [500.0, 600.0, 700.0, 800.0])
@pytest.mark.parametrize("noise", [0.0, 0.01])
def test_the_search_does_not_stop_in_another_valley(velocity, noise):
    c = _case("slow", velocity, noise)
    assert simulate(c.impact, TRUE, rated=False).break_time is None
    t, f = (np.frombuffer(b) for b in c.curve)
    got = dict(estimate(c.impact, replace(LAW, strength=1.0, energy=1.0), t, f, STATIC, how=SHEAR_READING).values)
    assert got["strength"] == pytest.approx(TRUE.strength, rel=0.06)
    if noise == 0.0:
        assert got["energy"] == pytest.approx(TRUE.energy, rel=0.25)


def test_both_values_carry_the_reason_when_no_tape_broke():
    found = ShearFit.estimate_speed([_case("a", 600.0), _case("b", 700.0)])
    by = {v.key.partition(".")[2]: v for v in found.values}
    assert set(by) == {"coh_s0", "coh_g2c"} and not found.failed
    for v in by.values():
        assert INTACT in (v.caution, v.reason) or "떨어지지 않" in v.caution + v.reason
    assert by["coh_s0"].caution == INTACT and "속도나 질량을 올리세요" in INTACT
    assert not by["coh_g2c"].suggested


def test_one_broken_curve_is_enough():
    found = ShearFit.estimate_speed([_case("slow", 700.0), _case("fast", 2000.0)])
    by = {v.key.partition(".")[2]: v for v in found.values}
    assert all(v.caution != INTACT for v in by.values())
    assert by["coh_s0"].value == pytest.approx(TRUE.strength, rel=0.05) and by["coh_g2c"].value == pytest.approx(TRUE.energy, rel=0.05)
