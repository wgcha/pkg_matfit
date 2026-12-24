"""듀폰 지그 고속 시험의 빠른 계산기(계약 stage28-tape-impact §8.1·§8.4). 재료·하중은 모두 일반 예시값이다."""
from __future__ import annotations

import math
import time
from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.domain import dupont_calc
from ap_pkg_matfit.domain.cohesive import ModeLaw
from ap_pkg_matfit.domain.dupont_calc import ImpactCase, _march, _time_step, simulate
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

# 기본 배치(강철 지그 판 5 mm, 알루미늄 창판 35×35×3)를 4 m/s의 50 g 팁으로 때린다
CASE = ImpactCase(5.0e-5, 3.97e-6, 5.95e-6, 5.78e-5, 1.571e6, 1.586e4, 4.983e5, 248.0, 0.2, 4000.0, 6.0e-4)
STRUCTURAL = ModeLaw(200.0, 5.0, 0.4, 0.0, 0.5, 2.0, 0.8, 2.0)
SOFT = ModeLaw(1.0, 0.5, 1.0, 0.0, 0.1, 2.0, 2.0, 2.0)
FLAT = replace(STRUCTURAL, fg=0.3)
SLOW = replace(CASE, velocity_mm_s=2500.0)
RUNS = [(CASE, STRUCTURAL), (SLOW, STRUCTURAL), (CASE, SOFT), (CASE, FLAT)]


def traces(case: ImpactCase, law: ModeLaw, rated: bool = True):
    """(시각, 변위 4, 속도 4, 힘 4)."""
    x, u, force, _ = _march(case, law, rated, _time_step(case, law))
    return np.linspace(0.0, case.end_time_s, x.shape[1]), x, u, force


def masses(case: ImpactCase) -> np.ndarray:
    return np.array([case.tip_t, case.center_t, case.edge_t, case.plate_t])


def total(y: np.ndarray, x: np.ndarray) -> float:
    return float(((y[1:] + y[:-1]) / 2 * np.diff(x)).sum())


# ---------------------------------------------------------------- 보존 법칙

@pytest.mark.parametrize(("case", "law"), RUNS)
def test_energy_is_conserved(case, law):
    t, x, u, force = traces(case, law)
    moving = 0.5 * masses(case) @ u[:, -1] ** 2
    push = max(x[0, -1] - x[1, -1], 0.0)
    springs = 0.5 * (case.contact_stiffness * push ** 2 + case.panel_stiffness * (x[1, -1] - x[2, -1]) ** 2
                     + case.plate_stiffness * x[3, -1] ** 2)
    lost = (2 * case.damping * math.sqrt(case.panel_stiffness * case.center_t) * total((u[1] - u[2]) ** 2, t)
            + 2 * case.damping * math.sqrt(case.plate_stiffness * case.plate_t) * total(u[3] ** 2, t))
    tape = total(force[2], x[2] - x[3])
    assert moving + springs + lost + tape == pytest.approx(case.energy_mj, rel=5e-3)


@pytest.mark.parametrize(("case", "law"), RUNS)
def test_sensor_impulse_is_the_change_of_momentum(case, law):
    u = traces(case, law)[2]
    curve = simulate(case, law, rated=True)
    change = case.tip_t * case.velocity_mm_s - masses(case) @ u[:, -1]
    assert total(curve.force, curve.time) == pytest.approx(change, rel=5e-3)


@pytest.mark.parametrize("rated", [False, True])
@pytest.mark.parametrize("law", [STRUCTURAL, FLAT])
def test_work_to_break_is_the_fracture_energy(law, rated):
    curve = simulate(CASE, law, rated=rated)
    assert curve.break_time is not None and curve.opening_ratio == 1.0
    open_ = curve.opening >= 0
    work = total(np.where(open_, curve.tape_force, 0.0), np.maximum(curve.opening, 0.0))
    assert work == pytest.approx(law.energy_at(curve.rate if rated else None) * CASE.area_mm2, rel=5e-3)


# ---------------------------------------------------------------- 테이프 법칙

@pytest.mark.parametrize("rated", [False, True])
@pytest.mark.parametrize(("case", "law"), RUNS)
def test_tape_follows_the_law_and_unloads_to_the_origin(case, law, rated):
    """벌어짐이 늘어나는 동안 = `ModeLaw.traction`(속도 항을 켜면 굳은 속도의 법칙), 되돌아올 때 = 가장 벌어진 점까지의 직선."""
    curve = simulate(case, law, rated=rated)
    gap, stress = curve.opening, curve.tape_force / case.area_mm2
    used = curve.rate if rated else None
    widest = np.maximum.accumulate(np.maximum(gap, 1e-300))
    envelope = law.traction(widest, case.tape_mm, used)
    pulled = gap > 0
    assert np.abs(stress - envelope * gap / widest)[pulled].max() < 1e-9
    assert np.allclose(stress[~pulled], law.modulus / case.tape_mm * gap[~pulled], rtol=1e-12)      # 눌리면 처음 강성
    top, first, _, _ = law.points(case.tape_mm, used)
    assert stress.max() == pytest.approx(top, rel=1e-2) and stress.max() <= top + 1e-9
    at = int(np.argmax(gap >= first))                        # 속도 = 당기기 시작한 때부터 항복한 때까지의 평균(스텝 사이는 직선)

    def crossed(level: float, i: int) -> float:
        return float(np.interp(level, gap[i:i + 2], curve.time[i:i + 2]))

    pressed, end = np.nonzero(gap[:at] < 0)[0], crossed(first, at - 1)
    begin = crossed(0.0, pressed[-1]) if pressed.size else 0.0      # 한 번도 눌리지 않으면 부딪힌 때부터
    assert curve.rate == pytest.approx(first / (end - begin) / case.tape_mm, rel=5e-3)


def test_below_the_reference_speed_nothing_changes():
    slow = replace(STRUCTURAL, edot_strength=1e6, edot_energy=1e6)
    on, off = simulate(CASE, slow, rated=True), simulate(CASE, STRUCTURAL, rated=False)
    assert np.abs(on.force - off.force).max() < 1e-9 and on.break_time == off.break_time and on.rate == off.rate
    assert simulate(CASE, STRUCTURAL, rated=True).tape_force.max() > 1.2 * off.tape_force.max()


def test_a_weak_hit_does_not_reach_the_strength():
    curve = simulate(replace(CASE, velocity_mm_s=1000.0), STRUCTURAL, rated=True)
    assert curve.rate is None and curve.break_time is None and curve.opening_ratio < 0.05


# ---------------------------------------------------------------- 풀이

@pytest.mark.parametrize(("case", "law"), RUNS)
def test_half_the_time_step_gives_the_same_peak(monkeypatch, case, law):
    curve = simulate(case, law, rated=True)
    monkeypatch.setattr(dupont_calc, "STEP_PART", dupont_calc.STEP_PART / 2)
    finer = simulate(case, law, rated=True)
    assert finer.steps >= 2 * curve.steps - 1
    assert finer.force.max() == pytest.approx(curve.force.max(), rel=5e-3)


def conditions(count: int, seed: int) -> list[tuple[ImpactCase, ModeLaw]]:
    """계수를 넓게 바꾼 무작위 조건(강성 계수 / 최대 응력 0.1 ~ 1.7만). 고속에서 법칙이 성립하지 않는 값은 뺀다."""
    rng, out = np.random.default_rng(seed), []

    def spread(lo: float, hi: float) -> float:
        return float(np.exp(rng.uniform(math.log(lo), math.log(hi))))

    while len(out) < count:
        top, energy = spread(0.3, 10.0), spread(0.05, 1.5)
        law = ModeLaw(spread(1.0, 5000.0), top, energy, float(rng.choice([0.0, 0.3])), top * spread(0.03, 0.7), 2.0,
                      energy * spread(0.05, 3.0), 2.0)
        case = replace(CASE, tape_mm=spread(0.05, 0.4), velocity_mm_s=rng.uniform(800.0, 5000.0),
                       tip_t=spread(1e-5, 2e-4))
        if not any(law.issue(case.tape_mm, rate) for rate in (None, 1.0, 1e3, 1e5)):
            out.append((case, law))
    return out


def test_the_first_hit_does_not_depend_on_the_time_step(monkeypatch):
    """항복까지의 시간이 짧은(뻣뻣한) 테이프도: 첫 충돌의 최대 하중이 간격을 반으로 줄여도 0.5 % 안에서 같다."""
    step, off = dupont_calc._time_step, []
    for case, law in conditions(100, 0):
        peaks = []
        for part in (1.0, 0.5):
            monkeypatch.setattr(dupont_calc, "_time_step", lambda c, m, part=part: part * step(c, m))
            curve = simulate(case, law, rated=True)
            pulled = int(np.argmax(curve.opening >= 0.5 * curve.opening.max()))
            closed = np.nonzero(curve.opening[pulled:] < 0)[0]          # 창판이 되돌아와 판에 다시 부딪히는 때
            peaks.append(curve.force[:pulled + closed[0] if closed.size else None].max())
        off.append(abs(peaks[1] / peaks[0] - 1.0))
    assert sum(v > 5e-3 for v in off) <= 1, sorted(off)[-5:]


def test_springs_in_a_row_give_a_half_sine():
    """감쇠가 없고 팁만 무거우며 테이프가 뻣뻣하고 강하면 최대 하중 = v·√(k·m)."""
    light = replace(CASE, center_t=5e-9, edge_t=5e-9, plate_t=5e-9, damping=0.0, end_time_s=2.5e-4)
    stiff = ModeLaw(2e4, 1e4, 1e6)
    parts = (light.contact_stiffness, light.panel_stiffness, stiff.modulus / light.tape_mm * light.area_mm2,
             light.plate_stiffness)
    series = 1.0 / sum(1.0 / k for k in parts)
    curve = simulate(light, stiff, rated=False)
    half = math.pi * math.sqrt(light.tip_t / series)
    assert curve.force.max() == pytest.approx(light.velocity_mm_s * math.sqrt(series * light.tip_t), rel=0.02)
    assert curve.time[curve.force.argmax()] == pytest.approx(half / 2, rel=0.03)
    assert np.abs(curve.force[curve.time > 1.05 * half]).max() < 0.05 * curve.force.max()   # 떨어진 뒤에는 판의 작은 떨림만


def test_too_many_steps_is_a_numerical_failure():
    with pytest.raises(MatfitError) as e:
        simulate(replace(CASE, end_time_s=1.0), STRUCTURAL, rated=True)
    assert e.value.code is ErrorCode.NUMERICAL_FAILURE and "종료 시간을 줄이거나" in e.value.message


def test_law_that_fails_at_this_speed_is_a_bad_candidate():
    """정적으로는 성립하지만 고속 파괴 에너지가 너무 작아 떨어지는 구간이 없어지는 값."""
    law = replace(STRUCTURAL, energy_inf=0.02)
    simulate(CASE, law, rated=False)
    with pytest.raises(MatfitError) as e:
        simulate(CASE, law, rated=True)
    assert e.value.code is ErrorCode.NUMERICAL_FAILURE and "/s에서 테이프 법칙이 성립하지 않습니다" in e.value.message


@pytest.mark.parametrize(("change", "what"), [
    ({"velocity_mm_s": 0.0}, "속도"), ({"tip_t": -1.0}, "팁 질량"), ({"end_time_s": math.nan}, "종료 시간"),
    ({"plate_stiffness": 0.0}, "지그 판 강성"), ({"damping": 1.0}, "감쇠비")])
def test_values_are_checked(change, what):
    with pytest.raises(MatfitError) as e:
        simulate(replace(CASE, **change), STRUCTURAL, rated=True)
    assert e.value.code is ErrorCode.INVALID_INPUT and e.value.message.startswith(what)


def test_one_run_is_fast():
    def once() -> float:
        start = time.perf_counter()
        simulate(CASE, STRUCTURAL, rated=True)
        return time.perf_counter() - start
    assert min(once() for _ in range(3)) < 0.05
