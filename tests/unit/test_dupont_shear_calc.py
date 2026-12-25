"""듀폰 지그 고속 전단 시험의 빠른 계산기(계약 stage30-tape-shear §6.1·§6.3). 재료·하중은 모두 일반 예시값이다."""
from __future__ import annotations

import math
import time
from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.domain import dupont_shear_calc
from ap_pkg_matfit.domain.cohesive import ModeLaw
from ap_pkg_matfit.domain.dupont_shear_calc import (
    ShearCase, _march, _masses, _mixed, _time_step, contact_force, simulate,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

PEEL = ModeLaw(200.0, 3.0, 0.15, 0.0, 0.3, 2.0, 0.25, 2.0)
SLIDE = ModeLaw(200.0 / 2.8, 6.0, 0.5, 0.0, 0.6, 2.0, 0.75, 2.0)
SOFT_PEEL, SOFT = ModeLaw(5.0, 0.6, 0.3), ModeLaw(5.0 / 2.8, 1.0, 1.0)
SPREAD = 7.0e4 / (1.0 - 0.33 ** 2)                          # 창판의 평면변형 탄성계수


def dome(radius: float) -> float:
    return 4.0 / 3.0 * SPREAD * math.sqrt(radius)


# 기본 배치: 23×23 테두리(폭 2)를 35×35×3 알루미늄 창판의 가운데에서 5 mm 아래에 붙이고 200 g의 평평한 팁으로 윗변을 때린다
STRIPS = ((5.5, 46.0), (2.125, 19.0), (-2.625, 19.0), (-7.375, 19.0), (-12.125, 19.0), (-15.5, 46.0))
CASE = ShearCase(2.0e-4, 9.9225e-6, 1.0204e-3, 1.6733e-4, 3.066e5, None, 5.1081e6, STRIPS, 1.55, 0.1, PEEL, 2000.0, 1.0e-3)
SLOW = replace(CASE, velocity_mm_s=1000.0)
ROUND = replace(CASE, dome_stiffness=dome(50.0))
SOFT_CASE = replace(CASE, mode1=SOFT_PEEL, end_time_s=2.0e-3)
FLAT_TOP = replace(SLIDE, fg=0.3)
RUNS = [(CASE, SLIDE), (SLOW, SLIDE), (ROUND, SLIDE), (SOFT_CASE, SOFT), (replace(CASE, mode1=replace(PEEL, fg=0.3)), FLAT_TOP)]


def total(y: np.ndarray, x: np.ndarray) -> float:
    return float(((y[1:] + y[:-1]) / 2 * np.diff(x)).sum())


# ---------------------------------------------------------------- 보존 법칙

@pytest.mark.parametrize("rated", [False, True])
@pytest.mark.parametrize(("case", "law"), RUNS)
def test_energy_is_conserved(case, law, rated):
    x, v, force, tape = _march(case, law, rated, _time_step(case, law))
    t = np.linspace(0.0, case.end_time_s, x.shape[1])
    moving = 0.5 * float(np.array(_masses(case)) @ v[:, -1] ** 2)
    push, slip = force[0, -1], x[1] - x[4] - case.lever_mm * x[3]
    springs = 0.5 * push ** 2 / case.contact_stiffness + 0.5 * case.jig_stiffness * x[4, -1] ** 2
    if case.dome_stiffness and push > 0:
        springs += 0.4 * push * (push / case.dome_stiffness) ** (2 / 3)
    gone = case.tape_mm if tape.break_time else 0.0          # 눌린 띠에 남은 탄성 에너지
    springs += sum(0.5 * case.mode1.modulus / case.tape_mm * area * min(x[2, -1] + x[3, -1] * y + gone, 0.0) ** 2
                   for y, area in case.strips)
    lost = 2 * case.damping * math.sqrt(case.jig_stiffness * case.jig_t) * total(v[4] ** 2, t)
    assert moving + springs + lost + total(force[1], slip) + tape.peel == pytest.approx(case.energy_mj, rel=5e-3)


@pytest.mark.parametrize(("case", "law"), RUNS)
def test_sensor_impulse_is_the_change_of_momentum(case, law):
    v = _march(case, law, True, _time_step(case, law))[1]
    curve = simulate(case, law, rated=True)
    change = case.tip_t * case.velocity_mm_s - (case.tip_t * v[0, -1] + case.panel_t * v[1, -1] + case.jig_t * v[4, -1])
    assert total(curve.force, curve.time) == pytest.approx(change, rel=5e-3)


# ---------------------------------------------------------------- 계약 §6.3의 표(지그를 한 줄 식으로 둔 간이 계산의 값)

@pytest.mark.parametrize(("velocity", "rated", "breaks", "sensor", "tape", "rate"), [
    (1000.0, False, 271.0, 1701.0, 1007.0, 6210.0), (2000.0, False, 92.0, 1628.0, 1005.0, 8550.0),
    (3000.0, False, 43.0, 1552.0, 1002.0, 10358.0), (1000.0, True, None, 3012.0, 1832.0, 8160.0),
    (2000.0, True, 71.0, 2947.0, 1872.0, 12433.0), (3000.0, True, 39.2, 2768.0, 1887.0, 14977.0)])
def test_the_table_of_the_contract(velocity, rated, breaks, sensor, tape, rate):
    curve = simulate(replace(CASE, velocity_mm_s=velocity), SLIDE, rated=rated)
    assert curve.break_time == (breaks and pytest.approx(breaks * 1e-6, rel=0.03))
    assert (curve.force.max(), curve.tape_force.max()) == pytest.approx((sensor, tape), rel=0.03)
    assert curve.rate == pytest.approx(rate, rel=0.07) and curve.peel_share < 0.01
    assert curve.opening_ratio == (1.0 if breaks else pytest.approx(0.57, abs=0.01))


@pytest.mark.parametrize(("velocity", "mass", "end", "breaks"), [
    (500.0, 2.0e-3, 8.0e-3, 5450.0), (1000.0, 1.0e-3, 4.0e-3, 2217.0), (2000.0, 2.0e-4, 2.0e-3, 1083.0),
    (3000.0, 2.0e-4, 1.0e-3, 682.0)])
def test_the_soft_example_of_the_contract(velocity, mass, end, breaks):
    """느린 충돌은 팁이 여러 번 튀며 밀어 떨어지는 시각이 조건의 작은 차이에 몇 % 흔들린다."""
    curve = simulate(replace(SOFT_CASE, velocity_mm_s=velocity, tip_t=mass, end_time_s=end), SOFT, rated=False)
    assert curve.break_time == pytest.approx(breaks * 1e-6, rel=0.05)


# ---------------------------------------------------------------- 테이프 법칙

@pytest.mark.parametrize("rated", [False, True])
@pytest.mark.parametrize("law", [SLIDE, FLAT_TOP])
def test_without_the_lever_the_tape_follows_the_shear_law(law, rated):
    """치우침이 0이면 벌어지지 않는다: 힘 = `ModeLaw.traction`(되돌아올 때는 원점까지의 직선), 떼는 일 = 파괴에너지 II."""
    curve = simulate(replace(CASE, lever_mm=0.0), law, rated=rated)
    used, slip = curve.rate if rated else None, curve.opening
    furthest = np.maximum.accumulate(np.maximum(np.abs(slip), 1e-300))
    stress = law.traction(furthest, CASE.tape_mm, used) * slip / furthest
    held = curve.time < curve.break_time - 1e-12
    assert np.abs(curve.tape_force / CASE.area_mm2 - stress)[held].max() < 1e-9 and not curve.tape_force[~held].any()
    assert curve.peel_share == 0.0
    assert total(curve.tape_force, slip) == pytest.approx(law.energy_at(used) * CASE.area_mm2, rel=5e-3)


@pytest.mark.parametrize("fg", [0.0, 0.3])
def test_mixed_opening_and_sliding(fg):
    """한 방향이면 그 방향의 법칙이고, 섞이면 항복에서 응력 비의 제곱 합이, 파단까지 에너지 비의 합이 1이다."""
    one, two, t = replace(PEEL, fg=fg), replace(SLIDE, fg=fg), 0.1
    assert _mixed(one, two, 1.0, 0.0, t, None) == pytest.approx(one.points(t)[1:])
    assert _mixed(one, two, 0.0, 1.0, t, None) == pytest.approx(two.points(t)[1:])
    for angle in (0.2, 0.7, 1.3):
        c, s = math.cos(angle), math.sin(angle)
        first, flat, end = _mixed(one, two, c, s, t, None)
        pull, shear = one.modulus / t * c * first, two.modulus / t * s * first
        assert (pull / one.strength) ** 2 + (shear / two.strength) ** 2 == pytest.approx(1.0)
        moved = (end + flat - first) / 2                     # 사다리꼴의 넓이 ÷ 높이
        assert pull * c * moved / one.energy + shear * s * moved / two.energy == pytest.approx(1.0)


def test_a_thicker_panel_opens_the_tape_more():
    share = [simulate(replace(SLOW, lever_mm=lever), SLIDE, rated=False).peel_share for lever in (0.8, 1.55, 5.05)]
    assert share == sorted(share) and share[0] < 0.005 and share[2] > 0.05


# ---------------------------------------------------------------- 팁 끝의 모양

def secant(radius: float | None, force: float = 2000.0) -> float:
    """이 힘에서의 접촉 강성(힘 ÷ 다가간 거리)."""
    point = None if radius is None else dome(radius)
    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if contact_force(mid, CASE.contact_stiffness, point) < force else (lo, mid)
    return force / hi


def test_the_contact_gets_stiffer_with_the_radius_up_to_the_flat_tip():
    flat = secant(None)
    assert flat == pytest.approx(CASE.contact_stiffness)
    for radius in (10.0, 50.0, 200.0):                       # 헤르츠 식의 깊이 (3F/(4E*√R))^(2/3)을 직렬로 더한 값
        depth = (3 * 2000.0 / (4 * SPREAD * math.sqrt(radius))) ** (2 / 3)
        assert secant(radius) == pytest.approx(1 / (1 / flat + depth / 2000.0), rel=1e-6)
    radii = np.geomspace(10.0, 1e9, 60)
    found = np.array([secant(r) for r in radii])
    assert (np.diff(found) > 0).all() and (found[1:] / found[:-1]).max() < 1.15          # 뛰는 곳이 없다
    assert found[-1] == pytest.approx(flat, rel=0.02)
    assert secant(50.0, 200.0) < secant(50.0) < secant(50.0, 2e4)                       # 세게 누를수록 뻣뻣하다


def test_a_nearly_flat_tip_gives_the_flat_curve():
    flat = simulate(CASE, SLIDE, rated=False)
    peaks, breaks = [], []
    for radius in (10.0, 50.0, 200.0, 1e10):
        curve = simulate(replace(CASE, dome_stiffness=dome(radius)), SLIDE, rated=False)
        peaks.append(curve.rate)
        breaks.append(curve.break_time)
    assert peaks == sorted(peaks) and peaks[-1] == pytest.approx(flat.rate, rel=0.02)
    assert breaks[-1] == pytest.approx(flat.break_time, rel=0.02)


# ---------------------------------------------------------------- 풀이

@pytest.mark.parametrize(("case", "law"), RUNS)
def test_half_the_time_step_gives_the_same_curve(monkeypatch, case, law):
    curve = simulate(case, law, rated=True)
    step = dupont_shear_calc._time_step
    monkeypatch.setattr(dupont_shear_calc, "_time_step", lambda c, m: step(c, m) / 2)
    finer = simulate(case, law, rated=True)
    assert finer.steps >= 2 * curve.steps - 1
    assert (finer.force.max(), finer.rate) == pytest.approx((curve.force.max(), curve.rate), rel=5e-3)


def test_values_and_laws_are_checked():
    def failure(call) -> MatfitError:
        with pytest.raises(MatfitError) as e:
            call()
        return e.value
    for change, what in (({"velocity_mm_s": 0.0}, "속도"), ({"dome_stiffness": -1.0}, "둥근 끝의 강성"), ({"strips": ()}, "테이프 넓이"),
                         ({"end_time_s": math.nan}, "종료 시간"), ({"damping": 1.0}, "감쇠비")):
        e = failure(lambda change=change: simulate(replace(CASE, **change), SLIDE, rated=True))
        assert e.code is ErrorCode.INVALID_INPUT and e.message.startswith(what)
    e = failure(lambda: simulate(replace(CASE, end_time_s=1.0), SLIDE, rated=True))
    assert e.code is ErrorCode.NUMERICAL_FAILURE and "종료 시간을 줄이거나" in e.message
    for case, law, what in ((CASE, replace(SLIDE, energy_inf=0.02), "전단 방향"),
                            (replace(CASE, mode1=replace(PEEL, energy_inf=0.001)), SLIDE, "두께 방향")):
        e = failure(lambda case=case, law=law: simulate(case, law, rated=True))
        assert e.code is ErrorCode.NUMERICAL_FAILURE and f"테이프의 {what} 법칙이 성립하지 않습니다" in e.message


def test_one_run_is_fast():
    def once(case: ShearCase) -> float:
        start = time.perf_counter()
        simulate(case, SLIDE, rated=True)
        return time.perf_counter() - start
    assert all(min(once(case) for _ in range(3)) < 0.02 for case in (CASE, SLOW, ROUND))
