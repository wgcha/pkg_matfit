"""단계 26 §9 요소 1개 확인: 덱 글, `glstat`·`binout` 외부 일 판독, 스텝·출력 간격, 판정(통과·네 항목의 오차·미파단·중단)."""
from __future__ import annotations

import dataclasses
import re

import numpy as np
import pytest

from ap_pkg_matfit.application.cohesive_check import CheckCase, judge, make_case
from ap_pkg_matfit.application.ports import CohesiveCheckRun
from ap_pkg_matfit.domain.cohesive import ModeLaw
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.solvers.lsdyna.cohesive_check import binout_glstat, deck_text, parse_glstat
from ap_pkg_matfit.infrastructure.solvers.lsdyna.lsda import read_lsda
from tests.fixtures.cohesive_results import external_work, glstat_ascii, glstat_binout

LAW = ModeLaw(modulus=5.0, strength=0.6, energy=1.2, fg=0.2)
H = 0.15


DT = 1e-6


def _case(law: ModeLaw = LAW, rate: float | None = None) -> CheckCase:
    return make_case("tension", "tension", law, DT, H, rate)


def _run(c: CheckCase, solver: ModeLaw) -> np.ndarray:
    """솔버가 `solver` 법칙으로 푼 외부 일(덱의 속도·끝 시각·출력 간격)."""
    return external_work(solver, H, c.rate, c.velocity_mm_s, c.end_time_s, round(c.end_time_s / c.history_dt_s))


# ---------------------------------------------------------------- 덱 글

def _block(text: str, kw: str) -> list[str]:
    lines = text.splitlines()
    i = lines.index(kw) + 1
    n = next(j for j in range(i, len(lines)) if lines[j].startswith("*"))
    return [ln for ln in lines[i:n] if not ln.startswith("$")]


@pytest.mark.parametrize("axis, free", [("z", 3), ("x", 1)])
def test_deck_text(axis, free):
    text = deck_text(CohesiveCheckRun("tension", axis, 0.15, 12.5, 0.4, 0.0004, 0.45))
    assert text.startswith("*KEYWORD\n") and text.endswith("*INCLUDE\nmaterial.k\n*END\n")
    assert all(len(ln) <= 80 for ln in text.splitlines())
    nodes = [[float(ln[8 + 16 * k:24 + 16 * k]) for k in range(3)] for ln in _block(text, "*NODE")]
    assert nodes == [[x, y, z] for z in (0.0, 0.15) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))]
    assert _block(text, "*ELEMENT_SOLID")[0].split() == ["1", "1", *map(str, range(1, 9))]
    assert _block(text, "*SECTION_SOLID")[0].split() == ["1", "19", "0"]
    assert _block(text, "*PART")[1].split()[:3] == ["1", "1", "1"]
    spc = {int(r[0]): r[2:5] for r in (ln.split() for ln in _block(text, "*BOUNDARY_SPC_NODE"))}
    top = ["0" if d == free else "1" for d in (1, 2, 3)]
    assert spc == {**{n: ["1", "1", "1"] for n in range(1, 5)}, **{n: top for n in range(5, 9)}}
    move = [ln.split() for ln in _block(text, "*BOUNDARY_PRESCRIBED_MOTION_NODE")]
    assert move == [[str(n), str(free), "0", "1", "12.5"] for n in range(5, 9)]
    curve = [[float(x) for x in ln.split()] for ln in _block(text, "*DEFINE_CURVE")[1:]]
    assert curve == [[0.0, 1.0], [0.4, 1.0]]
    assert float(_block(text, "*CONTROL_TERMINATION")[0].split()[0]) == 0.4
    assert _block(text, "*CONTROL_TIMESTEP")[0].split()[:2] == ["0.0", "0.45"]
    assert _block(text, "*DATABASE_GLSTAT")[0].split()[:2] == ["0.0004", "3"]
    assert float(_block(text, "*DATABASE_BINARY_D3PLOT")[0].split()[0]) == 0.02
    assert _block(text, "*CONTROL_ENERGY")[0].split() == ["2"] * 4


# ---------------------------------------------------------------- 판독

def test_ascii_and_binout_read_the_same_work():
    work = external_work(LAW, H, None, 12.0, 0.25)
    for got in (parse_glstat(glstat_ascii(work)), binout_glstat(read_lsda([glstat_binout(work)]))):
        assert got.shape == work.shape and np.allclose(got, work, rtol=1e-5, atol=1e-12)


def test_reader_problems_are_named():
    with pytest.raises(MatfitError, match="external work") as e:
        parse_glstat(" time...........................   0.00000E+00\n")
    assert e.value.code == ErrorCode.OUTPUT_MISSING
    assert binout_glstat({"/rcforc/d000001/time": np.array([0.0])}) is None
    with pytest.raises(MatfitError, match="total_energy"):
        binout_glstat({"/glstat/d000001/time": np.array([0.0]), "/glstat/d000001/total_energy": np.array([0.0])})


# ---------------------------------------------------------------- 스텝·출력 간격

@pytest.mark.parametrize("modulus", [0.45, 5.0, 50.0, 500.0])
@pytest.mark.parametrize("rate", [None, 1.0, 100.0, 1e5])
def test_steps_and_history_reach_into_the_elastic_part(modulus, rate):
    law = ModeLaw(modulus, 0.6, 1.2)
    c = _case(law, rate)
    _t, d1, d2, df = law.points(H)
    assert (c.initial_stiffness_mpa_mm, c.yield_displacement_mm, c.plateau_end_displacement_mm,
            c.failure_displacement_mm) == pytest.approx((modulus / H, d1, d2, df))
    step, t1 = c.tssfac * DT, d1 / c.velocity_mm_s
    assert 0 < c.tssfac <= 0.9 and c.end_time_s / step >= 20_000 * (1 - 1e-9) and t1 / step >= 200 * (1 - 1e-9)
    assert c.steps == pytest.approx(c.end_time_s / step, abs=1.01)
    assert t1 / c.history_dt_s >= 20 * (1 - 1e-9) and c.end_time_s / c.history_dt_s >= 1000 * (1 - 1e-9)
    if rate is not None:
        assert c.end_time_s == pytest.approx(1.2 * df / (rate * H))           # 속도가 끝 시각을 정한다


# ---------------------------------------------------------------- 판정

@pytest.mark.parametrize("law", [LAW, ModeLaw(5.0, 0.6, 1.2), ModeLaw(50.0, 0.6, 1.2), ModeLaw(0.45, 0.5, 1.0),
                                 ModeLaw(0.45, 0.5, 1.0, 0.3)])
def test_matching_result_passes(law):
    c = _case(law)
    work = _run(c, law)
    for w in (work, parse_glstat(glstat_ascii(work))):
        r = judge(c, w)
        assert r.status == "pass" and not r.message, r
        assert r.initial_stiffness_mpa_mm == pytest.approx(law.modulus / H, rel=0.01)
        assert r.max_stress_mpa == pytest.approx(0.6 if law.strength == 0.6 else 0.5, rel=0.01)
        assert r.fracture_energy_n_mm == pytest.approx(law.energy, rel=1e-3)
        assert 0 <= r.curve_error < 2e-3


def test_starting_kinetic_energy_does_not_change_the_stiffness():
    """위 면이 첫 스텝에 속도를 얻으면 외부 일이 그만큼(여기서는 G의 0.5 %) 한 번에 오른다."""
    c = _case()
    work = _run(c, LAW)
    work[1:, 1] += 0.005 * LAW.energy
    r = judge(c, work)
    assert r.status == "pass" and abs(r.stiffness_error) < 0.01 and r.stress_error == pytest.approx(0, abs=0.01)


@pytest.mark.parametrize("change, item, words", [
    ({"modulus": 50.0}, "stiffness_error", "초기 강성 오차 \\+"),
    ({"modulus": 2.5}, "stiffness_error", "초기 강성 오차 -50.0%"),
    ({"fg": 0.0}, "curve_error", "일 곡선 모양 차이"),
    ({"strength": 0.63}, "stress_error", "최대 응력 오차 \\+5.0%"),
    ({"energy": 1.2 * 0.97}, "energy_error", "파괴 에너지 오차 -3.0%"),
])
def test_each_item_catches_its_own_error(change, item, words):
    law = dataclasses.replace(LAW, fg=0.3)
    c = _case(law)
    work = _run(c, dataclasses.replace(law, **change))
    for w in (work, parse_glstat(glstat_ascii(work))):
        r = judge(c, w)
        assert r.status == "fail" and re.search(words, r.message), r
        assert abs(getattr(r, item)) > {"stiffness_error": 0.05}.get(item, 0.02)
    if item in ("stiffness_error", "curve_error"):                 # 응력·에너지만 보면 놓치는 오류
        assert abs(r.stress_error) < 0.02 and abs(r.energy_error) < 0.02


def test_too_few_records_before_yield_fail():
    c = _case()
    r = judge(c, external_work(LAW, H, None, c.velocity_mm_s, c.end_time_s, 40))
    assert r.status == "fail" and r.stiffness_error is None and "항복 전 기록" in r.message


@pytest.mark.parametrize("solver, words", [
    (ModeLaw(5.0, 0.63, 1.2, 0.2), "최대 응력 오차 \\+"), (ModeLaw(5.0, 0.6, 1.14, 0.2), "파괴 에너지 오차 -5"),
    (ModeLaw(5.0, 0.6, 3.0, 0.2), "끝까지 떨어지지 않았습니다"),
])
def test_different_result_fails_with_the_reason(solver, words):
    c = _case()
    r = judge(c, _run(c, solver))
    assert r.status == "fail" and re.search(words, r.message), r


def test_stopped_or_empty_run_fails():
    c = _case()
    work = _run(c, LAW)
    assert "끝까지 가지 않았습니다" in judge(c, work[:600]).message
    assert judge(c, work[:1]).status == judge(c, work * np.nan).status == "fail"
    flat = judge(c, work * [1.0, 0.0])
    assert flat.status == "fail" and flat.stiffness_error == flat.stress_error == flat.energy_error == -1.0
