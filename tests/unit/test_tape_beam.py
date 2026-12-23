"""DCB·ENF 1차원 보+cohesive 계산기(계약 stage27-tape-static §5·§8). 기준 곡선은 scipy로 따로 푼 값(300분할), 재료값은 임의 값."""
from __future__ import annotations

import time
from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.domain import tape_beam
from ap_pkg_matfit.domain.cohesive import ModeLaw
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.tape_beam import BeamCase, beam_curve, initial_stiffness, support_length

E, B, H = 70000.0, 25.0, 3.0
EI = E * B * H ** 3 / 12
DCB = BeamCase("dcb", E, B, H, 0.2, 50.0, 150.0)
ENF = BeamCase("enf", E, B, H, 0.001, 30.0, 70.0, 50.0)          # 테이프 0.001 mm = 두께를 무시한 닫힌 식과 비교


def law(case: BeamCase, k: float, strength: float, energy: float, fg: float) -> ModeLaw:
    """K = 강성 계수/두께로 적은 법칙."""
    return ModeLaw(k * case.tape_mm, strength, energy, fg)


def dcb_compliance(crack, decay: float):
    """균열 끝 회전을 넣은 보 이론의 벌어짐/하중. decay = 1/λ."""
    return 2 / EI * (crack ** 3 / 3 + crack ** 2 * decay + crack * decay ** 2 + decay ** 3 / 2)


# ---------------------------------------------------------------- 초기 강성

@pytest.mark.parametrize("k", [38.5, 840.0, 1e4, 1e5, 1e6])
def test_dcb_initial_stiffness(k):
    decay = (4 * EI / (2 * k * B)) ** 0.25
    m = law(DCB, k, 0.01, 1.0, 0.3)
    assert support_length(DCB, m) == pytest.approx(decay)
    assert initial_stiffness(DCB, m) == pytest.approx(1 / dcb_compliance(50.0, decay), rel=5e-4)


def test_enf_initial_stiffness():
    want = 8 * E * B * H ** 3 / (3 * 30.0 ** 3 + 2 * 50.0 ** 3)
    assert initial_stiffness(ENF, law(ENF, 1e6, 1.0, 1.0, 0.0)) == pytest.approx(want, rel=0.01)


@pytest.mark.parametrize("case", [DCB, ENF])
def test_first_step_follows_the_initial_stiffness(case):
    m = law(case, 400.0, 5.0, 0.5, 0.2)
    curve = beam_curve(case, m, 1e-3, steps=1)
    assert curve.force[1] / 1e-3 == pytest.approx(initial_stiffness(case, m), rel=1e-6)


# ---------------------------------------------------------------- 기준 곡선

CURVES = {
    "dcb_thin": (DCB, (840.0, 0.5, 0.045, 0.3), 8.0, (12.42, 28.18, 19.90, 14.06)),
    "dcb_soft": (DCB, (38.5, 0.48, 0.5, 0.3), 30.0, (34.02, 87.13, 62.73, 44.23)),
    "enf_thin": (ENF, (316.0, 1.38, 0.06, 0.3), 3.0, (113.2, 329.1, 581.8, 1138.8)),
    "enf_mid": (ENF, (400.0, 5.0, 0.5, 0.2), 6.0, (247.2, 791.6, 1210.3, 2292.0)),
}


@pytest.mark.parametrize("name", CURVES)
def test_reference_curves(name):
    case, numbers, end, want = CURVES[name]
    curve = beam_curve(case, law(case, *numbers), end, steps=40)
    assert curve.converged is True and curve.reached_end is False
    assert curve.displacement[[0, 2, 10, 20, 40]] == pytest.approx([0, end / 20, end / 4, end / 2, end])
    assert curve.force[0] == 0.0 and curve.force[[2, 10, 20, 40]] == pytest.approx(want, rel=3e-3)
    if name == "dcb_thin":
        assert curve.force.max() == pytest.approx(31.52, rel=3e-3)


@pytest.mark.parametrize("name", CURVES)
def test_calculation_time(name):
    case, numbers, end, _ = CURVES[name]
    began = time.perf_counter()
    assert beam_curve(case, law(case, *numbers), end).converged
    assert time.perf_counter() - began < 3.0


@pytest.mark.parametrize("numbers,end", [((840.0, 0.5, 0.045, 0.3), 8.0), ((38.5, 0.48, 0.5, 0.3), 30.0),
                                         ((1000.0, 20.0, 1.0, 0.2), 30.0)])
def test_dcb_steady_growth_gives_the_energy_back(numbers, end):
    """균열이 자라는 동안 컴플라이언스로 구한 균열 길이와 하중으로 계산한 G = 넣은 파괴 에너지."""
    m = law(DCB, *numbers)
    curve = beam_curve(DCB, m, end)
    decay = support_length(DCB, m)
    lengths = np.linspace(10.0, 400.0, 40001)
    d, p = curve.displacement[1:], curve.force[1:]
    crack = np.interp(d / p, dcb_compliance(lengths, decay), lengths)
    growing = (np.arange(p.size) > p.argmax()) & (p < 0.95 * p.max())
    g = p[growing] ** 2 * (crack[growing] + decay) ** 2 / (B * EI)
    assert growing.sum() >= 10 and np.median(g) == pytest.approx(m.energy, rel=0.02)


# ---------------------------------------------------------------- 곁들이는 값

def test_dcb_stress_and_tip_separation():
    m = law(DCB, 840.0, 0.5, 0.045, 0.3)
    curve = beam_curve(DCB, m, 0.02, steps=2)                # 상하기 전: 닫힌 식
    decay = support_length(DCB, m)
    p = curve.force[-1]
    beam = 2 * p / EI * (50.0 * decay ** 2 / 2 + decay ** 3 / 2)     # 탄성 바닥 위 보의 끝 벌어짐
    assert curve.tip_separation[-1] == pytest.approx(beam, rel=2e-3)
    at_tip = 6 * p * 50.0 / (B * H ** 2)                     # 균열 끝 모멘트 P·a, 최댓값은 조금 안쪽이라 약간 크다
    assert at_tip <= curve.arm_stress[-1] * (1 + 1e-6) and curve.arm_stress[-1] < 1.1 * at_tip
    grown = beam_curve(DCB, m, 8.0)
    assert grown.tip_separation[-1] > m.points(0.2)[3] and (np.diff(grown.tip_separation) > 0).all()


def test_enf_stress_of_separate_arms():
    """테이프가 거의 없으면 두 팔이 따로 휜다: 팔마다 모멘트 P·L/4."""
    curve = beam_curve(ENF, ModeLaw(1e-6, 1e-4, 1.0, 0.0), 1.0, steps=1)
    p = curve.force[-1]
    assert p == pytest.approx(48 * 2 * EI / 100.0 ** 3, rel=1e-3)
    assert curve.arm_stress[-1] == pytest.approx(6 * p * 100.0 / 8 / (B * H ** 2), rel=1e-3)


def test_enf_overhang_beyond_the_right_support():
    """받침 바깥으로 나온 붙은 부분이 있어도 받침 위치는 그대로다. 나온 테이프가 미끄럼을 더 막아 조금 뻣뻣하다."""
    m = law(ENF, 400.0, 5.0, 0.5, 0.2)
    base, longer = beam_curve(ENF, m, 3.0, steps=20), beam_curve(replace(ENF, bonded_mm=80.0), m, 3.0, steps=20)
    ratio = longer.force[1:] / base.force[1:]
    assert longer.converged and (ratio > 0.999).all() and (ratio < 1.03).all()


# ---------------------------------------------------------------- 분할·강건성

@pytest.mark.parametrize("case,numbers,end,limit", [
    (DCB, (38.5, 0.48, 0.5, 0.3), 30.0, 5e-4), (DCB, (1e4, 5.0, 0.3, 0.2), 20.0, 5e-3),
    (replace(ENF, tape_mm=0.2), (400.0, 20.0, 2.0, 0.2), 8.0, 5e-4)])
def test_default_division_is_fine_enough(case, numbers, end, limit):
    m = law(case, *numbers)
    base, fine = beam_curve(case, m, end, steps=30), beam_curve(case, m, end, steps=30, elements=240)
    assert base.converged and fine.converged
    assert np.abs(base.force - fine.force).max() <= limit * fine.force.max()


@pytest.mark.parametrize("case,numbers,end,steps,elements", [
    (DCB, (1e5, 20.0, 0.5, 0.0), 25.0, 60, 120),             # 가장 뻣뻣하고 강한 접착제
    (DCB, (1000.0, 20.0, 1.0, 0.2), 30.0, 60, 60),
    (DCB, (1000.0, 20.0, 1.0, 0.2), 30.0, 4, 120),           # 듬성한 스텝
    (replace(ENF, crack_mm=15.0, bonded_mm=85.0), (1e5, 20.0, 0.5, 0.0), 6.0, 60, 60)])    # 균열이 한 번에 자람
def test_hard_cases_converge(case, numbers, end, steps, elements):
    curve = beam_curve(case, law(case, *numbers), end, steps=steps, elements=elements)
    assert curve.converged and np.isfinite(curve.force).all() and (curve.force[1:] > 0).all()


def test_same_input_same_bytes():
    m = law(DCB, 1000.0, 20.0, 1.0, 0.2)
    a, b = beam_curve(DCB, m, 30.0, steps=20), beam_curve(DCB, m, 30.0, steps=20)
    assert a.force.tobytes() == b.force.tobytes() and a.arm_stress.tobytes() == b.arm_stress.tobytes()


def test_unsolved_step_is_flagged_not_raised(monkeypatch):
    monkeypatch.setattr(tape_beam, "MAX_ITERATIONS", 2)
    curve = beam_curve(DCB, law(DCB, 1000.0, 20.0, 1.0, 0.2), 30.0, steps=10)
    assert curve.converged is False and curve.force.size == 11 and np.isfinite(curve.force).all()


def test_singular_matrix_is_flagged_not_raised(monkeypatch):
    def broken(*_):
        raise np.linalg.LinAlgError("singular")
    monkeypatch.setattr(tape_beam.np.linalg, "solve", broken)
    curve = beam_curve(DCB, law(DCB, 38.5, 0.48, 0.5, 0.3), 1.0, steps=3)
    assert curve.converged is False and np.isfinite(curve.force).all()


def test_crack_reaching_the_bonded_end():
    m = law(DCB, 840.0, 0.5, 0.045, 0.3)
    short = replace(DCB, bonded_mm=30.0)
    before, after = beam_curve(short, m, 1.0, steps=20), beam_curve(short, m, 6.0)
    assert before.converged and not before.reached_end
    assert after.converged and after.reached_end and after.force[-1] < 0.02 * after.force.max()
    long = beam_curve(replace(DCB, bonded_mm=300.0), m, 8.0, elements=240)      # 표시가 꺼져 있으면 긴 시편과 같은 곡선
    assert np.abs(beam_curve(DCB, m, 8.0).force - long.force).max() < 0.02 * long.force.max()


def test_fully_slipped_enf_does_not_blow_up():
    curve = beam_curve(ENF, law(ENF, 316.0, 1.38, 0.06, 0.3), 60.0, steps=30)
    assert curve.converged
    slope = (curve.force[-1] - curve.force[-2]) / (curve.displacement[-1] - curve.displacement[-2])
    assert slope == pytest.approx(48 * 2 * EI / 100.0 ** 3, rel=0.01)      # 두 팔이 따로 휘는 강성


# ---------------------------------------------------------------- 연립방정식

@pytest.mark.parametrize("p", [2, 3])
@pytest.mark.parametrize("count", [1, 4, 5, 6, 26, 61, 121])
def test_chain_solution_satisfies_every_node(count, p):
    """묶음 크기로 나눠떨어지지 않아도, 음의 강성이 섞여도(연화) 절점마다 식이 맞는다."""
    rng = np.random.default_rng([count, p])
    a = rng.normal(size=(count, 2 * p, 2 * p))
    a = a + a.transpose(0, 2, 1) + rng.choice([-9.0, 9.0], size=(count, 1, 1)) * np.eye(2 * p)
    b = rng.normal(size=(count + 1, p))
    x = tape_beam._solve_chain(a, b)
    ends = (a @ np.concatenate((x[:-1], x[1:]), axis=1)[:, :, None])[:, :, 0]
    total = np.zeros_like(b)
    total[:-1] += ends[:, :p]
    total[1:] += ends[:, p:]
    assert total == pytest.approx(b, abs=1e-9)


def test_singular_chain_raises():
    with pytest.raises(np.linalg.LinAlgError):
        tape_beam._solve_chain(np.zeros((12, 4, 4)), np.ones((13, 2)))


@pytest.mark.parametrize("case", [DCB, ENF])
def test_matrices_stay_below_the_blas_thread_limit(case, monkeypatch):
    """OpenBLAS는 100 × 100부터 스레드를 쓰고, 그러면 여러 프로세스가 함께 풀 때 서로 막아 몇 분씩 걸린다."""
    sizes, solve = [], np.linalg.solve
    monkeypatch.setattr(tape_beam.np.linalg, "solve", lambda a, b: sizes.append(a.shape[-1]) or solve(a, b))
    m = law(case, 400.0, 5.0, 0.5, 0.2)
    initial_stiffness(case, m)
    for elements in (60, 120, 480):
        beam_curve(case, m, 1.0, steps=2, elements=elements)
    assert 0 < max(sizes) <= 32


# ---------------------------------------------------------------- 입력 검증

GOOD = law(DCB, 38.5, 0.48, 0.5, 0.3)


@pytest.mark.parametrize("case,m,end,kw,word", [
    (replace(DCB, kind="tdcb"), GOOD, 1.0, {}, "시험 종류"),
    (replace(DCB, e_mpa=0.0), GOOD, 1.0, {}, "판 탄성계수"),
    (replace(DCB, width_mm=-1.0), GOOD, 1.0, {}, "시편 폭"),
    (replace(DCB, arm_mm=float("nan")), GOOD, 1.0, {}, "판 두께"),
    (replace(DCB, tape_mm=0.0), GOOD, 1.0, {}, "테이프 두께"),
    (replace(DCB, crack_mm=float("inf")), GOOD, 1.0, {}, "균열 길이"),
    (replace(DCB, bonded_mm=0.0), GOOD, 1.0, {}, "붙은 길이"),
    (replace(ENF, half_span_mm=0.0), GOOD, 1.0, {}, "받침 사이 거리의 반"),
    (replace(ENF, crack_mm=50.0), GOOD, 1.0, {}, "누름 롤러"),
    (replace(ENF, bonded_mm=60.0), GOOD, 1.0, {}, "오른쪽 받침"),
    (DCB, GOOD, 0.0, {}, "끝 변위"),
    (DCB, GOOD, 1.0, {"steps": 0}, "스텝 수"),
    (DCB, GOOD, 1.0, {"elements": 3}, "분할 수"),
    (DCB, ModeLaw(7.7, 0.48, 1e-4, 0.3), 1.0, {}, "파괴 에너지"),
])
def test_bad_input(case, m, end, kw, word):
    with pytest.raises(MatfitError, match=word) as e:
        beam_curve(case, m, end, **kw)
    assert e.value.code == ErrorCode.INVALID_INPUT
