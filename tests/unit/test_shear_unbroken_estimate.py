"""떨어지지 않은 전단 곡선만으로 한 [초기값 추정](계약 stage30-tape-shear §6.3): 다른 골에 빠지지 않는가, 두 값 모두 "주의"와 고칠 법이 붙는가.
치수·재료는 모두 일반 예시값이다."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.application.dupont_fit import INTACT, FrameCase, ShearFit
from ap_pkg_matfit.domain.dupont_identify import STATIC, estimate
from ap_pkg_matfit.domain import dupont_shear_calc
from ap_pkg_matfit.domain.dupont_shear_calc import rough_solver, simulate
from ap_pkg_matfit.domain.dupont_shear_case import SHEAR_READING, reads_both
from ap_pkg_matfit.domain.lowpass import lowpass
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


def _soft(strength: float, energy: float, velocity: float, mass_t: float):  # noqa: ANN202
    """연한 테이프의 4 ms 기록(스텝이 많아 오래 걸리던 조건)."""
    case, true = hit(velocity, mass_t=mass_t, end_s=4.0e-3), replace(LAW, strength=strength, energy=energy)
    curve = simulate(case, true, rated=False)
    t = np.linspace(0.0, case.end_time_s, 4001)
    f = np.interp(t, curve.time, curve.force)
    return case, curve, t, f + 0.01 * f.max() * np.random.default_rng(3).standard_normal(f.size)


@pytest.mark.parametrize(("strength", "energy", "velocity", "mass_t"), [(1.0, 3.0, 500.0, 5.0e-4), (1.0, 1.0, 1000.0, 1.0e-3)])
def test_a_long_soft_record_is_solved_with_few_steps(monkeypatch, strength, energy, velocity, mass_t):
    """푼 스텝의 합으로 본다(걸린 시간은 컴퓨터마다 다르다): 예전에는 케이스 하나에 450만, 170만 스텝이었다."""
    case, curve, t, f = _soft(strength, energy, velocity, mass_t)
    steps = []
    march = dupont_shear_calc._march                                       # noqa: SLF001
    monkeypatch.setattr(dupont_shear_calc, "_march", lambda c, law, rated, step: steps.append(c.end_time_s / step) or march(
        c, law, rated, step))
    got = dict(estimate(case, LAW, t, f, STATIC, how=SHEAR_READING).values)
    assert got["strength"] == pytest.approx(strength, rel=0.03) and got["energy"] == pytest.approx(energy, rel=0.1)
    assert sum(steps) < 1.1e6 and max(steps) == pytest.approx(curve.steps, rel=0.05)      # 마지막은 제 간격으로 푼다


def test_the_rough_solver_is_only_for_cases_with_many_steps():
    assert rough_solver(hit(1000.0), TRUE) is None                           # 보통 테이프는 예전 그대로 푼다
    case, curve, t, _f = _soft(1.0, 1.0, 1000.0, 1.0e-3)
    law = replace(LAW, strength=1.0, energy=1.0)
    rough = rough_solver(case, law)(case, law, rated=False)
    seen, near = (lowpass(t, np.interp(t, c.time, c.force), 5000.0) for c in (curve, rough))
    assert rough.steps < curve.steps / 4 and np.sqrt(np.mean((seen - near) ** 2)) < 0.01 * seen.max()


@pytest.mark.parametrize(("strength", "energy", "mass_t", "end_s"), [(11.0, 0.75, 2.0e-4, 6.0e-4), (3.0, 0.5, 2.0e-4, 1.0e-3), (8.0, 0.6, 4.0e-4, 1.0e-3)])
def test_the_cheap_reading_agrees_with_the_estimate(strength, energy, mass_t, end_s):
    """처음 속도를 고르는 `reads_both`: 참이면 추정한 두 값에 주의가 없고, 거짓이면 있다."""
    said = []
    for velocity in (1000.0, 2000.0, 3000.0):
        impact = hit(velocity, mass_t=mass_t, end_s=end_s)
        curve = simulate(impact, replace(LAW, strength=strength, energy=energy), rated=False)
        t = np.linspace(0.0, impact.end_time_s, 1001)
        f = np.interp(t, curve.time, curve.force)
        f = f + 0.01 * f.max() * np.random.default_rng(1).standard_normal(f.size)
        found = ShearFit.estimate_speed([FrameCase("a", "tape", impact, LAW, (t.tobytes(), f.tobytes()), kind="shear")])
        said.append((reads_both(t, f, velocity, mass_t, impact.end_time_s), all(not v.caution and v.can_fit for v in found.values)))
    assert [cheap for cheap, _full in said] == [full for _cheap, full in said]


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
