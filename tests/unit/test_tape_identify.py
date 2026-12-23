"""DCB·ENF로 정할 수 있는 계수 판정과 초기값 추정(계약 stage27-tape-static §6·§8). 재료값은 임의 값이다."""
from __future__ import annotations

from functools import cache

import numpy as np
import pytest

from ap_pkg_matfit.domain.cohesive import ModeLaw
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.tape_beam import BeamCase, beam_curve
from ap_pkg_matfit.domain.tape_identify import (
    DRIFT_BEND, DRIFT_ZERO, NAMES, ParamDrift, _first_energy, _first_slope, _stiffness, _stiffness_note, estimate, identify)

TAPE = 0.2
DCB = BeamCase("dcb", 70000.0, 25.0, 3.0, TAPE, 50.0, 150.0)
SHORT_DCB = BeamCase("dcb", 70000.0, 25.0, 3.0, TAPE, 50.0, 90.0)
ENF = BeamCase("enf", 70000.0, 25.0, 3.0, TAPE, 30.0, 70.0, 50.0)


def law(k: float, strength: float, energy: float, fg: float) -> ModeLaw:
    """K = 강성 계수/두께로 적은 법칙."""
    return ModeLaw(k * TAPE, strength, energy, fg)


SOFT_1, STIFF_1 = law(38.5, 0.48, 0.5, 0.3), law(1000.0, 20.0, 1.0, 0.2)      # 두께 방향: 연한 점착제, 뻣뻣하고 강한 접착제
HARD_1 = law(1000.0, 20.0, 2.0, 0.2)                     # 두께 방향: 질기고 강한 접착제
SOFT_2, STRUCTURAL_2 = law(0.75, 0.5, 1.0, 0.3), law(400.0, 20.0, 2.0, 0.2)   # 면내: 연한 점착제, 구조용 접착제


def status(senses) -> dict[str, str]:
    assert tuple(s.name for s in senses) == NAMES
    return {s.name: s.status for s in senses}


# ---------------------------------------------------------------- 판정

def test_soft_dcb_gives_energy_but_not_modulus():
    senses = identify(DCB, SOFT_1, 30.0)
    got = status(senses)
    assert got["energy"] == "fit" and got["modulus"] == "weak" and got["strength"] == "fit"
    by_name = {s.name: s for s in senses}
    assert 0.40 < by_name["energy"].rms < 0.47 and 0.02 < by_name["strength"].rms < 0.12
    assert by_name["modulus"].rms < 0.005


def test_soft_enf_gives_nothing():
    senses = identify(ENF, SOFT_2, 10.0)
    assert set(status(senses).values()) == {"weak"} and max(s.rms for s in senses) < 0.005


def test_structural_enf_gives_three():
    got = status(identify(ENF, STRUCTURAL_2, 8.0))
    assert got == {"modulus": "fit", "strength": "fit", "energy": "fit", "fg": "weak"}


def test_correlated_parameter_names_its_partner():
    """연한 점착제의 fg는 최대 응력과 비슷한 모양(상관 0.89)으로 하중을 바꾼다: 문턱을 낮추면 따로 정할 수 없는 쪽이 된다."""
    assert status(identify(DCB, SOFT_1, 30.0))["fg"] == "fit"
    senses = {s.name: s for s in identify(DCB, SOFT_1, 30.0, corr_max=0.85)}
    assert senses["fg"].status == "correlated" and senses["fg"].partner == "strength"
    assert 0.85 <= senses["fg"].correlation < 0.9
    assert all(s.partner == "" and s.correlation == 0.0 for n, s in senses.items() if n != "fg")


def test_one_sided_difference_near_the_limit_of_the_law():
    """10 % 바꾸면 법칙이 성립하지 않는 쪽은 빼고 한쪽만 본다(예외 없음)."""
    edge = law(1000.0, 20.0, 0.21, 0.0)                      # 하한 T²/(2K) = 0.2
    more = law(1000.0, 20.0, 0.21 * 1.1, 0.0)
    assert law(1000.0, 20.0, 0.21 / 1.1, 0.0).issue(TAPE) and more.issue(TAPE) == ""
    senses = {s.name: s for s in identify(DCB, edge, 10.0)}
    base, up = (beam_curve(DCB, m, 10.0, steps=40).force for m in (edge, more))
    want = np.sqrt((((up - base) / np.log(1.1) / base.max()) ** 2).mean())
    assert senses["energy"].rms == pytest.approx(want, rel=1e-9) and senses["energy"].status == "fit"
    assert senses["fg"].rms == 0.0 and senses["fg"].status == "weak"               # 0은 10 % 바꿔도 0


# ---------------------------------------------------------------- 추정

@pytest.mark.parametrize("case,true,end", [
    (DCB, SOFT_1, 30.0), (DCB, STIFF_1, 30.0), (DCB, law(840.0, 0.5, 0.045, 0.3), 8.0), (ENF, STRUCTURAL_2, 8.0)],
    ids=["dcb_soft", "dcb_stiff", "dcb_thin", "enf_structural"])
def test_estimate_recovers_what_can_be_fitted(case, true, end):
    """1 % 잡음을 넣은 계산 곡선에서 정할 수 있는 계수는 참값 근처로 돌아온다. 정할 수 없는 계수는 값을 보지 않는다."""
    curve = beam_curve(case, true, end)
    noise = 1 + 0.01 * np.random.default_rng(0).standard_normal(curve.force.size)
    got = estimate(case, curve.displacement, curve.force * noise)
    able = {name for name, s in status(got.senses).items() if s == "fit"}
    assert "energy" in able and "strength" in able
    assert got.energy == pytest.approx(true.energy, rel=0.15)
    assert got.strength == pytest.approx(true.strength, rel=0.30)
    assert got.fit_error < 0.015 and got.fg == 0.3 and not any("참고용" in n for n in got.notes)
    assert ModeLaw(got.modulus, got.strength, got.energy, got.fg).issue(TAPE) == ""
    assert any(n.startswith("강성 계수: 이 시험 곡선으로는 정할 수 없음") for n in got.notes) == ("modulus" not in able)
    assert 0.3 < got.stiffness_ratio < 1.05                  # 테이프가 아주 뻣뻣한 시편보다 뻣뻣할 수 없다
    assert not any("구조용 접착제라면" in n for n in got.notes) or true is SOFT_1       # 연한 점착제에만 조건을 붙여 알린다
    assert not any("치수" in n or "균열이 자라기 전" in n for n in got.notes)


def added(curve, count, size, seed) -> tuple[np.ndarray, np.ndarray]:
    """점 count개로 읽은 곡선. 잡음은 하중에 비례하지 않고 최대 하중의 size배가 처음부터 끝까지 똑같이 더해진다."""
    d = np.linspace(0.0, curve.displacement[-1], count + 1)
    p = np.interp(d, curve.displacement, curve.force)
    return d, p + size * p.max() * np.random.default_rng(seed).standard_normal(d.size)


READINGS = [(60, 0.01), (200, 0.005), (1000, 0.001)]


@pytest.mark.parametrize("count,size", READINGS)
@pytest.mark.parametrize("case,true,end", [(DCB, SOFT_1, 30.0), (SHORT_DCB, HARD_1, 12.0), (ENF, STRUCTURAL_2, 8.0)],
                         ids=["dcb_soft", "dcb_stiff", "enf_structural"])
def test_estimate_with_noise_added_to_the_load(case, true, end, count, size):
    """하중계 잡음은 하중이 작은 처음에도 같은 크기다. 점이 많으면 초기 직선에서도 한두 점은 크게 벗어난다."""
    got = estimate(case, *added(beam_curve(case, true, end), count, size, seed=1))
    assert got.energy == pytest.approx(true.energy, rel=0.15)
    assert got.strength == pytest.approx(true.strength, rel=0.30)
    assert got.fit_error < 1.2 * size + 0.003


@pytest.mark.parametrize("count,size", READINGS)
def test_first_energy_does_not_depend_on_single_noisy_points(count, size):
    """파괴 에너지 출발값: DCB는 참값 근처, ENF는 참값보다 작은 하한. 잡음 20가지에서 모두 같은 자리에 남는다."""
    for case, true, end, low, high in ((DCB, SOFT_1, 30.0, 0.97, 1.03), (SHORT_DCB, HARD_1, 12.0, 0.97, 1.03),
                                       (ENF, STRUCTURAL_2, 8.0, 0.1, 0.7)):
        curve = beam_curve(case, true, end)
        for seed in range(20):
            d, p = added(curve, count, size, seed)
            energy, sure = _first_energy(case, d, p, _first_slope(d, p))
            assert low < energy / true.energy < high and sure == (case.kind == "dcb")


# ---------------------------------------------------------------- 변위에 섞인 오차

ENF_35 = BeamCase("enf", 70000.0, 25.0, 3.0, TAPE, 35.0, 75.0, 50.0)
EXAMPLES = {                                                 # 구조용 접착제와 연한 점착제 수준의 예시 값(모드 I은 DCB, 모드 II는 ENF)
    "structural_dcb": (SHORT_DCB, law(1000.0, 5.0, 0.4, 0.0), 10.0), "structural_enf": (ENF_35, law(400.0, 10.0, 1.0, 0.0), 2.5),
    "soft_dcb": (SHORT_DCB, law(10.0, 0.5, 0.8, 0.0), 20.0), "epoxy_dcb": (SHORT_DCB, law(10000.0, 30.0, 0.5, 0.0), 12.0)}


def spoiled(name, bend=0.0, zero=0.0) -> tuple[BeamCase, ModeLaw, np.ndarray, np.ndarray]:
    """장비가 처음 기울기에서 bend배만큼 더 휘고 영점이 zero mm 어긋난 채로 잰 곡선."""
    case, true, end = EXAMPLES[name]
    curve = beam_curve(case, true, end, steps=120)
    d, p = curve.displacement, curve.force
    d = d + bend * p * d[1] / p[1]
    keep = np.concatenate(([True], np.diff(np.maximum.accumulate(d)) > 1e-9))
    d, p = d[keep], p[keep]
    return (case, true, d, p) if not zero else (
        case, true, np.concatenate((np.linspace(0.0, zero, 6)[:-1], d + zero)), np.concatenate((np.zeros(5), p)))


@cache
def compared(name, **error) -> dict[str, tuple[float, bool, ParamDrift]]:
    """계수 → (추정값 ÷ 참값, 믿고 써도 된다고 하는가, 흔들림)."""
    case, true, d, p = spoiled(name, **error)
    got = estimate(case, d, p, fg=0.0)
    able = {s.name for s in got.senses if s.status == "fit"}
    return {v.name: (getattr(got, v.name) / getattr(true, v.name), v.name in able and v.steady, v) for v in got.drifts}


@pytest.mark.parametrize("name,error", [
    ("structural_dcb", {"bend": 0.1}), ("structural_dcb", {"bend": 0.3}), ("structural_enf", {"bend": 0.1}),
    ("structural_enf", {"bend": 0.3}), ("structural_enf", {"zero": 0.1}), ("soft_dcb", {"bend": 0.3}),
    ("epoxy_dcb", {"bend": 0.1}), ("epoxy_dcb", {"zero": 0.1})], ids=str)
def test_wrong_values_from_a_wrong_displacement_are_never_called_sure(name, error):
    """장비가 휜 양이나 영점 오차가 섞여도 곡선은 잘 맞는다. 그때 크게 틀린 값을 믿어도 된다고 하지 않는다."""
    got = compared(name, **error)
    assert got["modulus"][0] < 0.72 and not got["modulus"][1]
    for ratio, sure, _v in got.values():
        assert not sure or 0.7 < ratio < 1.4


@pytest.mark.parametrize("name", ["structural_dcb", "structural_enf", "soft_dcb"])
def test_the_energy_of_a_clean_curve_stays_sure_and_the_stiffness_does_not(name):
    got = compared(name)
    assert got["energy"][1] and got["energy"][0] == pytest.approx(1.0, rel=0.01)
    assert not got["modulus"][1]


@pytest.mark.parametrize("name", ["structural_enf", "structural_dcb"])
def test_the_drift_is_what_a_new_estimate_would_give(name):
    """보를 다시 풀지 않고 어림한 흔들림이 오차를 섞어 다시 맞춘 값과 같은 크기다(값의 3 % 안, 강성은 15 % 안)."""
    clean = compared(name)
    for error, part in (({"bend": DRIFT_BEND}, "bend"), ({"zero": DRIFT_ZERO}, "zero")):
        again = compared(name, **error)
        for key, near in (("modulus", 0.15), ("strength", 0.03), ("energy", 0.03)):
            moved = abs(1 - again[key][0] / clean[key][0])
            assert 1 - np.exp(-getattr(clean[key][2], part)) == pytest.approx(moved, abs=near), (key, part)


# ---------------------------------------------------------------- 자료가 이상할 때

@pytest.mark.parametrize("ratio,word", [(1.7, "1배를 넘을 수 없으니"), (1.05, ""), (0.85, ""), (0.42, "구조용 접착제라면"),
                                        (0.10, "보다도 낮으니")])
def test_stiffness_note(ratio, word):
    note = _stiffness_note(SHORT_DCB, ratio, 40.0)
    assert (word in note and f"{ratio:.2f}배" in note and "확인하세요" in note) if word else note == ""


@pytest.mark.parametrize("tape", [0.05, 0.2, 0.5])
@pytest.mark.parametrize("kind,youngs", [("dcb", (0.06, 0.3, 1.8)), ("enf", (0.02, 0.1, 0.6))])
def test_soft_tape_is_not_called_impossible(kind, youngs, tape):
    """점착제의 탄성계수(E 0.06 ~ 1.8 MPa, G는 그 1/3)에서는 "연한 점착제라면 정상"까지만 말한다."""
    case = BeamCase(kind, 70000.0, 25.0, 3.0, tape, 30.0, 90.0, 50.0)
    rigid = _stiffness(case, 1e5 * tape)
    for modulus in youngs:
        assert "연한 점착제라면 정상" in _stiffness_note(case, _stiffness(case, modulus) / rigid, rigid)


def test_half_width_load_is_noticed():
    """반폭 하중을 그대로 넣으면 아주 연한 테이프로 잘 맞아 버린다(오차 0.5 %). 초기 강성으로만 알 수 있다."""
    curve = beam_curve(SHORT_DCB, HARD_1, 12.0)
    got = estimate(SHORT_DCB, curve.displacement, curve.force / 2)
    assert got.fit_error < 0.01 and got.stiffness_ratio < 0.5
    assert any("반폭" in n and "초기 강성" in n for n in got.notes)


@pytest.mark.parametrize("end", [6.0, 7.0])
def test_curve_that_ends_before_the_crack_grows(end):
    """균열이 자라기 전에 끝난 곡선: 파괴 에너지는 맞거나, 정할 수 없다고 하거나, fg에 달렸다고 알린다."""
    true, curve = HARD_1, beam_curve(SHORT_DCB, HARD_1, end)
    got = estimate(SHORT_DCB, curve.displacement, curve.force)
    senses = status(got.senses)
    assert got.fit_error < 0.002 and got.strength == pytest.approx(true.strength, rel=0.1)
    if senses["energy"] == "fit":
        assert got.energy == pytest.approx(true.energy, rel=0.15)
        assert any("균열이 자라기 전에" in n for n in got.notes)
    else:
        assert any(n.startswith("파괴 에너지: 이 시험 곡선으로는 정할 수 없음") for n in got.notes)


def test_soft_enf_estimate_says_it_cannot_be_used():
    curve = beam_curve(ENF, SOFT_2, 10.0)
    got = estimate(ENF, curve.displacement, curve.force)
    assert got.fit_error < 0.01                              # 곡선은 맞지만
    for name in ("강성 계수", "최대 응력", "파괴 에너지"):         # 값은 믿을 수 없다고 알린다
        assert any(n.startswith(f"{name}: 이 시험 곡선으로는 정할 수 없음") for n in got.notes)


def test_curve_the_model_cannot_follow_is_for_reference_only():
    d = np.linspace(0.0, 20.0, 41)
    p = 900.0 * d / (1 + d) * (1 + 0.5 * np.sin(3 * d))      # 시편보다 훨씬 뻣뻣하고 출렁이는 곡선
    got = estimate(DCB, d, p)
    assert got.fit_error > 0.05 and any("참고용" in n for n in got.notes)
    assert got.stiffness_ratio > 1.1 and any("초기 강성" in n and "1배를 넘을 수 없으니" in n for n in got.notes)
    assert got.doubt == "misfit"
    assert np.isfinite([got.modulus, got.strength, got.energy]).all()


D = np.linspace(0.0, 10.0, 20)


@pytest.mark.parametrize("d,p,kw,word", [
    (D[:9], D[:9], {}, "측정 점이 9개"),
    (D, D[:-1], {}, "같은 개수"),
    (np.where(D > 5, 5.0, D), D, {}, "늘어나야"),
    (D - 10.0, D, {}, "늘어나야"),
    (D, -D, {}, "하중의 최댓값"),
    (D, np.where(D > 9, np.nan, D), {}, "숫자가 아닌"),
    (D, D, {"fg": 1.0}, "fg"),
])
def test_bad_measurement(d, p, kw, word):
    with pytest.raises(MatfitError, match=word) as e:
        estimate(DCB, d, p, **kw)
    assert e.value.code == ErrorCode.INVALID_INPUT
