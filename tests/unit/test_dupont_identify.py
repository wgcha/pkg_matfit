"""듀폰 지그 고속 시험의 판정과 초기값 추정(계약 stage28-tape-impact §8.5). 치수·재료는 모두 일반 예시값이다."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.domain.chit_spec import ElasticSpec
from ap_pkg_matfit.domain.cohesive import ModeLaw
from ap_pkg_matfit.domain.dupont_calc import ImpactCase, simulate
from ap_pkg_matfit.domain.dupont_case import case_of
from ap_pkg_matfit.domain.dupont_identify import RATED, STATIC, estimate, judge, speed_levels
from ap_pkg_matfit.domain.dupont_spec import STEEL, default_spec
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.tape_frame import new_frame
from ap_pkg_matfit.domain.tape_plan import ArmElastic

STRUCTURAL = ModeLaw(200.0, 5.0, 0.4, 0.0, 0.5, 2.0, 0.8, 2.0)
SOFT = ModeLaw(1.0, 0.5, 1.0, 0.0, 0.1, 2.0, 2.0, 2.0)
EXAMPLE = ModeLaw(200.0, 3.0, 0.15, 0.0, 0.3, 2.0, 0.25, 2.0)            # 기본 예 테이프(계약 §7)


def hit(velocity: float, plate_mm: float = 5.0, mass_t: float = 5.0e-5, end_s: float = 6.0e-4,
        material: ElasticSpec = STEEL, tape_mm: float = 0.2) -> ImpactCase:
    """계약 §8.5의 판정 표는 테이프 두께 0.2 mm에서 만든 것이다(기본 시편은 0.1 mm)."""
    spec = default_spec()
    plate = replace(spec.jig_plate, thickness_mm=plate_mm, material=material)
    panel = ArmElastic(7.0e4, 0.33, 2.7e-9)
    return case_of(replace(new_frame(), tape_thickness_mm=tape_mm), replace(spec, jig_plate=plate), panel, velocity, mass_t, end_s)


def measured(case: ImpactCase, law: ModeLaw, seed: int, *, rated: bool = True, start: float = 0.0):
    """계산기 곡선 + 최대 하중의 1 % 잡음. 닿기 50 µs 전부터 재고, 시각의 0점은 `start`만큼 어긋나 있다."""
    curve = simulate(case, law, rated=rated)
    t = np.linspace(-5.0e-5, case.end_time_s, 651)
    y = np.interp(t, curve.time, curve.force)
    return t + start, y + np.random.default_rng(seed).normal(0.0, 0.01 * y.max(), t.size)


def ratios(found, law: ModeLaw) -> list[float]:
    return [value / getattr(law, name) for name, value in found.values]


# ---------------------------------------------------------------- 판정

# 재료, 속도 → 떨어진 시각 µs(지그 판 3·5·6 mm), 벌어짐, 판정(고속 강도 기울기, 고속 파괴 에너지)
TABLE = {
    ("structural", 4000.0): ((96, 97, 97), (1.0, 1.0, 1.0), ("yes", "yes")),
    ("structural", 2500.0): ((None,) * 3, (0.07, 0.06, 0.06), ("yes", "no")),
    ("structural", 1000.0): ((None,) * 3, (0.03, 0.03, 0.03), ("no", "no")),
    ("soft", 4000.0): ((None,) * 3, (0.44, 0.44, 0.44), ("yes", "caution"))}


@pytest.mark.parametrize("plate", [0, 1, 2])
@pytest.mark.parametrize(("tape", "velocity"), TABLE)
def test_judgement_table(tape, velocity, plate):
    breaks, opened, levels = TABLE[tape, velocity]
    law = STRUCTURAL if tape == "structural" else SOFT
    found = judge(hit(velocity, (3.0, 5.0, 6.0)[plate]), law, rated=True)
    assert found.levels == tuple(zip(RATED, levels))
    assert found.curve.opening_ratio == pytest.approx(opened[plate], abs=0.01)
    if breaks[plate] is None:
        assert found.curve.break_time is None
    else:
        assert found.curve.break_time == pytest.approx(breaks[plate] * 1e-6, abs=1e-6)


def test_numbers_of_the_structural_example():
    curve = judge(hit(4000.0), STRUCTURAL, rated=True).curve
    assert (curve.force.max(), curve.tape_force.max(), curve.rate) == pytest.approx((3130.0, 2097.0, 2013.0), rel=0.01)


# 기본 시편·기본 예 테이프·50 g: 속도 → 떨어진 시각 µs, 벌어짐, 센서 힘 N, 테이프 속도 1/s, 판정. 숫자는 같은 식을 따로 짜서 2 ns
# 간격으로 푼 값이다
SPEEDS = {1000.0: (None, 0.021, 910.0, 253.0, ("yes", "no")), 2000.0: (115.3, 1.0, 1577.0, 570.0, ("yes", "yes")),
          3000.0: (76.3, 1.0, 2220.0, 1658.0, ("yes", "yes"))}


def test_the_default_specimen_at_the_three_default_speeds():
    rates = []
    for velocity, (breaks, opened, force, rate, levels) in SPEEDS.items():
        found = judge(hit(velocity, tape_mm=new_frame().tape_thickness_mm), EXAMPLE, rated=True)
        curve = found.curve
        assert found.levels == tuple(zip(RATED, levels))
        assert curve.break_time == (breaks and pytest.approx(breaks * 1e-6, abs=1e-6))
        assert (curve.opening_ratio, curve.force.max(), curve.rate) == pytest.approx((opened, force, rate), rel=0.02)
        rates.append(curve.rate)
    assert speed_levels(rates[1:]) == 2 and speed_levels(rates) == 3


def test_the_reason_tells_what_to_change():
    notes = dict(judge(hit(1000.0), STRUCTURAL, rated=True).notes)
    assert set(notes) == set(RATED)
    assert all("최대 응력에 닿지 않아" in n and "속도나 질량을 올리세요" in n for n in notes.values())
    notes = dict(judge(hit(2500.0), STRUCTURAL, rated=True).notes)
    assert "어림값" in notes["strength_rate"] and "파단 벌어짐의 6 %까지만" in notes["energy_inf"]
    assert "충격 에너지(400 mJ)" in dict(judge(hit(4000.0), SOFT, rated=True).notes)["energy_inf"]


def test_a_soft_plate_mixes_the_two_values():
    """얇은 알루미늄 지그 판: 떨어져도 두 값이 같은 모양으로 곡선을 바꾼다. 고칠 것은 속도가 아니라 판이다."""
    found = judge(hit(4000.0, 1.5, material=ElasticSpec(7.0e4, 0.33, 2.7e-9)), STRUCTURAL, rated=True)
    less = found.senses[1]
    assert found.curve.break_time is not None and less.status == "correlated" and less.partner == "strength_rate"
    assert less.correlation >= 0.9 and found.levels[1] == ("energy_inf", "no")
    assert "지그 판을 두껍게 하거나 받침 간격을 줄이세요" in dict(found.notes)["energy_inf"]


def test_static_stage_judges_the_static_values():
    found = judge(hit(1000.0, mass_t=8.0e-4, end_s=1.5e-3), STRUCTURAL, rated=False)
    assert found.levels == (("strength", "yes"), ("energy", "yes")) and found.notes == ()


def test_only_values_that_are_given_are_judged():
    only = replace(STRUCTURAL, energy_inf=None)
    assert [s.name for s in judge(hit(4000.0), only, rated=True).senses] == ["strength_rate"]
    with pytest.raises(MatfitError) as e:
        judge(hit(4000.0), ModeLaw(200.0, 5.0, 0.4), rated=True)
    assert e.value.code is ErrorCode.INVALID_INPUT and "기준 속도와 함께 넣으세요" in e.value.message


# ---------------------------------------------------------------- 추정

@pytest.mark.parametrize(("law", "seeds"), [(STRUCTURAL, 20), (SOFT, 5)])
def test_both_values_come_back_at_high_speed(law, seeds):
    case = hit(4000.0)
    for seed in range(seeds):
        found = estimate(case, law, *measured(case, law, seed), RATED)
        assert ratios(found, law) == pytest.approx([1.0, 1.0], abs=0.2) and not found.reference_only


def test_a_third_start_escapes_a_wrong_valley():
    """출발값 둘이면 맞춤 오차 2 %에서 멈춰 고속 강도 기울기가 참값의 0.3배로 나오던 조건."""
    law, case = ModeLaw(200.0, 7.0, 0.39, 0.0, 0.59, 2.0, 0.24, 2.0), hit(4000.0, 6.0, 2.0e-4)
    assert ratios(estimate(case, law, *measured(case, law, 0), RATED), law) == pytest.approx([1.0, 1.0], abs=0.05)


def test_only_the_strength_comes_back_when_the_tape_holds():
    """떨어지지 않은 시험: 파괴 에너지를 틀린 값(참값의 0.5 ~ 1.5배)에 고정해도 강도 기울기는 찾는다."""
    case = hit(2500.0)
    for seed in range(20):
        wrong = replace(STRUCTURAL, energy_inf=0.8 * (0.5, 1.0, 1.5)[seed % 3])
        found = estimate(case, wrong, *measured(case, STRUCTURAL, seed), ("strength_rate",))
        assert ratios(found, STRUCTURAL) == pytest.approx([1.0], abs=0.15)


def test_the_strength_comes_back_when_the_tape_just_yields():
    """기본 예 테이프를 1 m/s로: 기울기가 참값의 1.2배를 넘으면 항복하지 않아 곡선이 다 같다. 그런 출발값에 갇히지 않는다."""
    case = hit(1000.0, tape_mm=0.1, end_s=1.0e-3)
    for seed in range(5):
        found = estimate(case, EXAMPLE, *measured(case, EXAMPLE, seed), ("strength_rate",))
        assert ratios(found, EXAMPLE) == pytest.approx([1.0], abs=0.1)


def psa(modulus: float, slope: float, fast_energy: float) -> ModeLaw:
    """정적 최대 응력 0.3 MPa, 정적 파괴 에너지 0.3 N/mm인 테이프."""
    return ModeLaw(modulus, 0.3, 0.3, 0.0, slope, 2.0, fast_energy, 2.0)


@pytest.mark.parametrize("velocity", [2000.0, 3000.0])
@pytest.mark.parametrize("fast_energy", [0.45, 0.3, 0.15])
def test_energy_that_grows_stays_or_falls_with_speed_comes_back(fast_energy, velocity):
    """고속에서 강도가 정적의 4배가 되는 두께 0.1 mm 테이프. 파괴 에너지는 커지기도, 그대로이기도, 줄기도 한다."""
    case, law = hit(velocity, tape_mm=0.1), psa(50.0, 0.13, fast_energy)
    assert law.strength_at(judge(case, law, rated=True).curve.rate) == pytest.approx(1.2, rel=0.05)
    for seed in range(3):
        found = estimate(case, law, *measured(case, law, seed), RATED)
        assert ratios(found, law) == pytest.approx([1.0, 1.0], abs=0.1) and not found.reference_only


@pytest.mark.parametrize(("law", "case"), [
    (ModeLaw(29.0, 0.83, 0.63, 0.0, 0.12, 2.0, 0.059, 2.0), hit(1500.0, tape_mm=0.1)),           # 파괴 에너지가 정적의 0.09배
    (ModeLaw(22.0, 0.78, 0.33, 0.0, 0.77, 2.0, 0.53, 2.0), hit(3000.0, tape_mm=0.1))])           # 강도 기울기 = 정적 강도
def test_values_far_from_the_static_ones_come_back(law, case):
    found = estimate(case, law, *measured(case, law, 0), RATED)
    assert ratios(found, law) == pytest.approx([1.0, 1.0], abs=0.15) and not found.reference_only


def test_a_large_rebound_does_not_look_like_a_wrong_sign():
    """떨어지지 않고 되튀면 음수 하중이 첫 봉우리보다 클 수 있다. 부호는 첫 봉우리로 본다."""
    law = ModeLaw(281.0, 1.01, 1.18, 0.0, 0.15, 2.0, 2.39, 2.0)
    case = hit(2000.0, tape_mm=0.1, end_s=1.0e-3)
    t, y = measured(case, law, 0)
    assert -y.min() > y.max()
    with pytest.raises(MatfitError, match="부호가 반대인지"):
        estimate(case, law, t, -y, RATED)
    estimate(case, law, t, y, ("strength_rate",))
    first = t < 4.5e-4                                       # 안내(`TestKind.data_note`)대로 첫 충격까지만 넣으면 강도 기울기를 찾는다
    found = estimate(case, law, t[first], y[first], ("strength_rate",))
    assert ratios(found, law) == pytest.approx([1.0], abs=0.05) and not found.reference_only


def test_the_answer_does_not_depend_on_the_time_zero_or_the_present_value():
    case = hit(4000.0)
    want = estimate(case, STRUCTURAL, *measured(case, STRUCTURAL, 0), RATED)
    blank = replace(STRUCTURAL, strength_rate=0.0, energy_inf=None)
    got = estimate(case, blank, *measured(case, STRUCTURAL, 0, start=3.3e-4), RATED)
    assert ratios(got, STRUCTURAL) == pytest.approx(ratios(want, STRUCTURAL), rel=1e-3)
    assert got.judgement.levels == (("strength_rate", "yes"), ("energy_inf", "yes"))


def test_static_values_come_back_from_a_slow_hit():
    case = hit(1000.0, mass_t=8.0e-4, end_s=1.5e-3)
    unknown = replace(STRUCTURAL, strength=1.0, energy=1.0)
    found = estimate(case, unknown, *measured(case, STRUCTURAL, 0, rated=False), STATIC)
    assert ratios(found, STRUCTURAL) == pytest.approx([1.0, 1.0], abs=0.05)


def test_a_curve_of_another_test_is_for_reference_only():
    case = hit(4000.0)
    t = np.linspace(0.0, 6.0e-4, 601)
    assert estimate(case, STRUCTURAL, t, 3000.0 * np.sin(np.pi * t / 6.0e-4), RATED).reference_only


@pytest.mark.parametrize(("change", "what"), [
    (lambda t, y: (t, -y), "부호가 반대인지"), (lambda t, y: (t[::-1], y), "시간은 점마다 늘어나야"),
    (lambda t, y: (t[:-1], y), "같은 개수"), (lambda t, y: (t * 1e3, y), "시간 단위를 확인하세요"),
    (lambda t, y: (t, np.where(t > 1e-4, np.nan, y)), "숫자가 아닌 값")])
def test_bad_curves_are_refused(change, what):
    case = hit(4000.0)
    curve = simulate(case, STRUCTURAL, rated=True)
    t = np.linspace(0.0, 6.0e-4, 601)
    with pytest.raises(MatfitError) as e:
        estimate(case, STRUCTURAL, *change(t, np.interp(t, curve.time, curve.force)), RATED)
    assert e.value.code is ErrorCode.INVALID_INPUT and what in e.value.message


@pytest.mark.parametrize(("law", "keys", "what"), [
    (STRUCTURAL, ("strength", "energy_inf"), "가운데서 골라야"), (STRUCTURAL, (), "가운데서 골라야"),
    (replace(STRUCTURAL, edot_strength=0.0), RATED, "고속 강도 기울기의 기준 속도가 비어 있습니다")])
def test_wrong_requests_are_refused(law, keys, what):
    case = hit(4000.0)
    with pytest.raises(MatfitError) as e:
        estimate(case, law, *measured(case, STRUCTURAL, 0), keys)
    assert e.value.code is ErrorCode.INVALID_INPUT and what in e.value.message


# ---------------------------------------------------------------- 속도 수준

def test_speed_levels_count_the_tape_speed_not_the_tip_speed():
    rate = {v: simulate(hit(v, mass_t=m), STRUCTURAL, rated=True).rate for v, m in
            ((1000.0, 5.0e-5), (2000.0, 2.0e-4), (4000.0, 5.0e-5), (6000.0, 5.0e-5))}
    assert [rate[v] for v in (2000.0, 4000.0, 6000.0)] == pytest.approx([821.0, 2013.0, 2751.0], rel=0.01)
    assert speed_levels([rate[4000.0], rate[6000.0]]) == 1 and speed_levels([rate[6000.0], rate[2000.0]]) == 2
    assert speed_levels(rate.values()) == 2                  # 1 m/s는 항복 전이라 세지 않는다
    assert speed_levels([None]) == 0


@pytest.mark.parametrize(("noise", "zero"), [(0.01, 0.01), (0.02, 0.0)])
def test_a_long_quiet_part_before_the_hit_does_not_hide_the_start(noise, zero):
    """점 간격 1 µs, 때리기 전 50 ms인 10만 점 기록: 앞의 잡음이 최대의 5 %를 넘어도 시작점을 옳게 찾는다."""
    case, t = hit(2000.0, tape_mm=0.1), np.arange(100_000) * 1.0e-6
    curve = simulate(case, EXAMPLE, rated=True)
    peak = float(curve.force.max())
    y = np.interp(t - 0.05, curve.time, curve.force, left=0.0, right=0.0)
    y += peak * (zero + np.random.default_rng(0).normal(0.0, noise, t.size))
    assert (y[:49_000] > 0.05 * peak).any()
    found = estimate(case, EXAMPLE, t, y, RATED)
    assert ratios(found, EXAMPLE) == pytest.approx([1.0, 1.0], abs=0.05) and not found.reference_only
