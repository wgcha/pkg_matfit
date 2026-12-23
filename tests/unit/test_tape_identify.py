"""DCB·ENF로 정할 수 있는 계수 판정과 초기값 추정(계약 stage27-tape-static §6·§8). 재료값은 임의 값이다."""
from __future__ import annotations

import numpy as np
import pytest

from ap_pkg_matfit.domain.cohesive import ModeLaw
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.tape_beam import BeamCase, beam_curve
from ap_pkg_matfit.domain.tape_identify import NAMES, estimate, identify

TAPE = 0.2
DCB = BeamCase("dcb", 70000.0, 25.0, 3.0, TAPE, 50.0, 150.0)
ENF = BeamCase("enf", 70000.0, 25.0, 3.0, TAPE, 30.0, 70.0, 50.0)


def law(k: float, strength: float, energy: float, fg: float) -> ModeLaw:
    """K = 강성 계수/두께로 적은 법칙."""
    return ModeLaw(k * TAPE, strength, energy, fg)


SOFT_1, STIFF_1 = law(38.5, 0.48, 0.5, 0.3), law(1000.0, 20.0, 1.0, 0.2)      # 두께 방향: 연한 점착제, 뻣뻣하고 강한 접착제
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
    assert any("초기 강성" in n for n in got.notes)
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
