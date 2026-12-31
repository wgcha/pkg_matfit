"""절차 bending.3point.plastic@1(계약 stage38-bend-plastic): 공통 기준 데이터, 식, 거절. MatNexus도 같은 기준 데이터를 쓴다."""
from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.application.bend_plastic_fit import fit_request, hardening_params, parse_curve, table_csv
from ap_pkg_matfit.domain import bend_plastic as core
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.hardening import law_from_params

GOLDEN = json.loads((Path(__file__).parents[1] / "fixtures/standards/bending_3point_plastic_v1.json")
                    .read_text(encoding="utf-8"))
TRUTH, FE = GOLDEN["truth"], GOLDEN["finite_element"]
E = TRUTH["youngs_modulus_gpa"] * 1e9
SPAN, WIDTH, THICK, RADIUS = 0.030, 0.010, 0.0015, 0.002
_s, _h = TRUTH["swift"], TRUTH["hockett_sherby"]
LAW = core.Law(np.array([_s["k_mpa"] * 1e6, _s["e0"], _s["n"]]),
               np.array([_h["sigma_0_mpa"] * 1e6, _h["q_mpa"] * 1e6, _h["b"], _h["m"]]), TRUTH["swift_weight"])


def _curve(deepest: float = 0.005) -> tuple[np.ndarray, np.ndarray]:
    beam = core.section(LAW, E, 0.3, WIDTH, THICK, wide=False, top=0.5, points=400)
    drop, force = core.load_deflection(beam, SPAN, thickness=THICK, support_radius=RADIUS,
                                       shear_stiffness=5 / 6 * E / 2.6 * WIDTH * THICK)
    at = np.linspace(0.0, deepest, 400)
    return at, np.interp(at, drop, force)


def _solve(at, force, *, span=SPAN, width=WIDTH, thickness=THICK, **options):
    return core.solve([core.specimen("S-01", at, force, span=span, width=width, thickness=thickness)],
                      **{"support_radius": RADIUS, "section_state": "beam", **options})


def _request(case: dict) -> tuple[dict, dict]:
    files = {f"{i}.csv": "deflection_mm,force_n\n" + "\n".join(
        f"{x},{y}" for x, y in zip(s["deflection_mm"], s["force_n"])) for i, s in enumerate(case["specimens"])}
    items = [{"label": f"S-{i}", "curve": f"{i}.csv", **{k: s[k] for k in ("span_mm", "width_mm", "thickness_mm")}}
             for i, s in enumerate(case["specimens"])]
    return {**case["options"], "specimens": items}, files


def test_core_file_matches_golden_hash():
    """고치면 기준 데이터의 해시도 바꾸고 MatNexus에 알린다(결과가 달라지면 절차 버전을 올린다)."""
    body = Path(core.__file__).read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(body).hexdigest() == GOLDEN["core"]["sha256_lf"]
    assert core.PROCEDURE == GOLDEN["procedure"]


def test_core_imports_only_numpy_and_stdlib():
    names = set()
    for node in ast.walk(ast.parse(Path(core.__file__).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0
            names.add(node.module.split(".")[0])
    assert names <= {"__future__", "collections", "dataclasses", "hashlib", "json", "math", "typing", "numpy"}


@pytest.mark.parametrize("case", GOLDEN["cases"], ids=lambda c: c["id"])
def test_golden_case(case):
    data, files = _request(case)
    r = fit_request(data, files.__getitem__)
    want, tol = case["expected"], case["truth_tolerance"]
    strain = np.array(want["plastic_strain"])
    got = np.interp(strain, [t["plastic_strain"] for t in r["table"]], [t["true_stress_mpa"] for t in r["table"]])
    # 두 프로그램이 같은가
    same = GOLDEN["between_programs"]["fitted"]
    assert got == pytest.approx(want["true_stress_mpa"], rel=same)
    for one, force in zip(r["specimens"], want["force_n"], strict=True):
        assert one["force_fitted_n"][::10] == pytest.approx(force, abs=same * max(force))
    # 정답에 가까운가
    assert np.max(np.abs(got * 1e6 / LAW.stress(strain) - 1)) < tol["table"]
    if tol["youngs_modulus"] is None:
        assert r["youngs_modulus_given"] and r["youngs_modulus_mpa"] == 200e3
        assert r["specimens"][0]["machine_compliance_mm_per_n"] == pytest.approx(
            TRUTH["machine_compliance_mm_per_n"], rel=0.02)
    else:
        assert r["youngs_modulus_mpa"] == pytest.approx(E / 1e6, rel=tol["youngs_modulus"])
    assert r["verification"] == "검증 전" and len(r["input_sha256"]) == 64


def test_formula_matches_golden_and_matfit_hardening_law():
    f = GOLDEN["formula"]
    eps = np.array(f["plastic_strain"])
    rel = GOLDEN["between_programs"]["formula"]
    assert LAW.stress(eps) / 1e6 == pytest.approx(f["true_stress_mpa"], rel=rel)
    values = dict(zip(("swift_k", "swift_e0", "swift_n"), LAW.swift)) | dict(
        zip(("hs_sigma_0", "hs_q", "hs_b", "hs_n"), LAW.hockett)) | {"swift_weight": LAW.alpha}
    law, errors = law_from_params(hardening_params(values))
    assert not errors and law.stress(eps) == pytest.approx(f["true_stress_mpa"], rel=rel)


def test_elastic_slope_is_beam_formula():
    at, force = _curve()
    slope = np.polyfit(at[1:10], force[1:10], 1)[0]
    shear = 12 * E * THICK**2 / 12 / (5 / 6 * E / 2.6 * SPAN**2)
    assert slope == pytest.approx(48 * E * (WIDTH * THICK**3 / 12) / SPAN**3 / (1 + shear), rel=2e-3)


def test_fully_plastic_moment_is_1_5_times_yield():
    flat = core.Law(np.ones(3), np.array([300e6, 1.0, 1.0, 1.0]), 0.0)
    beam = core.section(flat, E, 0.3, WIDTH, THICK, wide=False, top=0.5)
    assert beam.moment[-1] / (300e6 * WIDTH * THICK**2 / 6) == pytest.approx(1.5, rel=1e-3)
    wide = core.section(flat, E, 0.3, WIDTH, THICK, wide=True, top=0.5)
    assert wide.moment[-1] / beam.moment[-1] == pytest.approx(2 / np.sqrt(3), rel=1e-3)


def test_force_matches_finite_element():
    at, force = _curve()
    x, want = np.array(FE["deflection_mm"]), np.array(FE["force_n"])
    keep = x >= FE["compare_from_mm"]
    assert np.interp(x[keep] / 1e3, at, force) == pytest.approx(want[keep], rel=FE["force_tolerance"])


def test_least_squares_stops_at_bound_and_finds_minimum():
    low, high = np.array([0.0, 0.0]), np.array([1.0, 10.0])
    got = core.least_squares(lambda x: np.array([x[0] - 2.0, x[1] - 3.0]), np.array([0.5, 9.0]), low, high)
    assert got == pytest.approx([1.0, 3.0], abs=1e-6)


def test_extrapolated_part_is_marked_and_weight_warned():
    at, force = _curve()
    r = _solve(at, force, extrapolate_to=1.0)
    assert r.plastic_strain[-1] == pytest.approx(1.0) and r.values["plastic_strain_max"] < 0.2
    assert any("이 시험이 정한 값이 아닙니다" in w for w in r.warnings)
    low = _solve(at, force, swift_weight=0.0, extrapolate_to=1.0)
    high = _solve(at, force, swift_weight=1.0, extrapolate_to=1.0)
    assert high.true_stress[-1] > 1.05 * low.true_stress[-1]      # 잰 구간 밖은 비중에 따라 갈린다


def test_crosshead_without_modulus_is_warned_and_gauge_is_not():
    at, force = _curve()
    assert any("장비 처짐" in w for w in _solve(at, force, deflection_source="crosshead").warnings)
    assert not any("장비 처짐" in w for w in _solve(at, force, deflection_source="gauge").warnings)


@pytest.mark.parametrize(("size", "options", "said"), [
    ({"width": 0.0}, {}, "시편 폭"),
    ({}, {"swift_weight": 1.5}, "0~1"),
    ({}, {"extrapolate_to": 0.01}, "이하입니다"),
    ({}, {"section_state": "plate"}, "단면 가정"),
    ({}, {"poisson": 0.5}, "푸아송비"),
])
def test_core_refuses_with_reason(size, options, said):
    with pytest.raises(core.BendPlasticError, match=said):
        _solve(*_curve(), **size, **options)


def test_elastic_only_test_is_refused():
    with pytest.raises(core.BendPlasticError, match="거의 탄성"):
        _solve(*_curve(deepest=0.0001))


def test_digest_ignores_unit_round_off_and_sees_options():
    at, force = _curve()
    a = core.specimen("a", at, force, span=SPAN, width=WIDTH, thickness=THICK)
    b = core.specimen("b", at * 1e3 / 1e3, force, span=30 / 1e3, width=10 / 1e3, thickness=1.5 / 1e3)
    assert core.input_digest([a], {"x": 1.0}) == core.input_digest([b], {"x": 1.0})
    assert core.input_digest([a], {"x": 1.0}) != core.input_digest([a], {"x": 2.0})


@pytest.mark.parametrize(("change", "said"), [
    ({"deflection_source": None}, "deflection_source"),
    ({"spam": 1}, "모르는 항목"),
    ({"specimens": []}, "시편을 하나 이상"),
    ({"poisson": "0.3"}, "숫자"),
])
def test_request_refuses(change, said):
    data, files = _request(GOLDEN["cases"][0])
    with pytest.raises(MatfitError, match=said):
        fit_request({**data, **change}, files.__getitem__)


def test_curve_text():
    x, y = parse_curve("처짐,하중\nmm,N\n0,0\n0.1;5\n\n0.2\t9\n", "a.csv")
    assert x.tolist() == [0, 0.1, 0.2] and y.tolist() == [0, 5, 9]
    with pytest.raises(MatfitError, match="3번째 줄"):
        parse_curve("0,0\n1,1\n2,x\n", "a.csv")


def test_contact_offset_and_table_csv():
    data, files = _request(GOLDEN["cases"][0])
    base = fit_request(data, files.__getitem__)
    x, y = parse_curve(files["0.csv"], "0.csv")
    files["0.csv"] = "\n".join(f"{a + 0.25},{b}" for a, b in zip(x, y))
    data["specimens"][0]["contact_mm"] = 0.25
    moved = fit_request({**data, "extrapolate_to": 0.5}, files.__getitem__)
    n = len(base["table"])
    assert [t["true_stress_mpa"] for t in moved["table"][:n]] == pytest.approx(
        [t["true_stress_mpa"] for t in base["table"]], rel=1e-4)
    text = table_csv(moved).splitlines()
    assert text[0].startswith("# bending.3point.plastic@1 (검증 전)")
    assert text[2].endswith(",measured") and text[-1].endswith(",extrapolated")
