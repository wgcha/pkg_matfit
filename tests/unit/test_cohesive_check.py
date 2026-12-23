"""단계 26 §9 요소 1개 확인: 덱 글, `glstat`·`binout` 외부 일 판독, 판정(통과·오차 초과·미파단·중단)."""
from __future__ import annotations

import re

import numpy as np
import pytest

from ap_pkg_matfit.application.cohesive_check import CheckCase, judge
from ap_pkg_matfit.application.ports import CohesiveCheckRun
from ap_pkg_matfit.domain.cohesive import ModeLaw
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.solvers.lsdyna.cohesive_check import binout_glstat, deck_text, parse_glstat
from ap_pkg_matfit.infrastructure.solvers.lsdyna.lsda import read_lsda
from tests.fixtures.cohesive_results import external_work, glstat_ascii, glstat_binout

LAW = ModeLaw(modulus=5.0, strength=0.6, energy=1.2, fg=0.2)
H = 0.15


def _case(law: ModeLaw = LAW, end: float = 0.25) -> CheckCase:
    t, _d1, _d2, df = law.points(H)
    return CheckCase("tension", "tension", None, 1.2 * df / end, end, 1.2 * df, 20_000, t, law.energy, df)


# ---------------------------------------------------------------- 덱 글

def _block(text: str, kw: str) -> list[str]:
    lines = text.splitlines()
    i = lines.index(kw) + 1
    n = next(j for j in range(i, len(lines)) if lines[j].startswith("*"))
    return [ln for ln in lines[i:n] if not ln.startswith("$")]


@pytest.mark.parametrize("axis, free", [("z", 3), ("x", 1)])
def test_deck_text(axis, free):
    text = deck_text(CohesiveCheckRun("tension", axis, 0.15, 12.5, 0.4))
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


# ---------------------------------------------------------------- 판정

@pytest.mark.parametrize("law", [LAW, ModeLaw(5.0, 0.6, 1.2), ModeLaw(500.0, 0.6, 1.2), ModeLaw(0.45, 0.5, 1.0)])
def test_matching_result_passes(law):
    c = _case(law)
    work = external_work(law, H, None, c.velocity_mm_s, c.end_time_s)
    for w in (work, parse_glstat(glstat_ascii(work))):
        r = judge(c, w)
        assert r.status == "pass" and not r.message, r
        assert r.max_stress_mpa == pytest.approx(0.6 if law.strength == 0.6 else 0.5, rel=0.01)
        assert r.fracture_energy_n_mm == pytest.approx(law.energy, rel=1e-3)


@pytest.mark.parametrize("solver, words", [
    (ModeLaw(5.0, 0.63, 1.2, 0.2), "최대 응력 오차 \\+"), (ModeLaw(5.0, 0.6, 1.14, 0.2), "파괴 에너지 오차 -5"),
    (ModeLaw(5.0, 0.6, 3.0, 0.2), "끝까지 떨어지지 않았습니다"),
])
def test_different_result_fails_with_the_reason(solver, words):
    c = _case()
    r = judge(c, external_work(solver, H, None, c.velocity_mm_s, c.end_time_s))
    assert r.status == "fail" and re.search(words, r.message), r


def test_stopped_or_empty_run_fails():
    c = _case()
    work = external_work(LAW, H, None, c.velocity_mm_s, c.end_time_s)
    assert "끝까지 가지 않았습니다" in judge(c, work[:600]).message
    assert judge(c, work[:1]).status == judge(c, work * np.nan).status == "fail"
