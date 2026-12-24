"""단계 26 카탈로그·제안: 점착제(PSA)·전기박리 테이프(EDT)의 `coh_*` 값·출처·판정, 층 모드별 제안."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.domain.cohesive import COH_BASE, COH_PARAMS, COH_REQUIRED
from ap_pkg_matfit.domain.knowledge import catalog as C
from ap_pkg_matfit.domain.knowledge import proposal as P
from ap_pkg_matfit.domain.knowledge.plausibility import Grade, check
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.unit.test_knowledge_catalog import builtin_dict, merged

SPECS = {s.name: s for s in PlasticErosion().parameters()}
PSA, EDT = "polymer.psa", "polymer.edt"
CAT, ISSUES = merged((builtin_dict(), "builtin"))


@pytest.mark.parametrize("fid, name, typical, rng, limit, src", [
    (PSA, "coh_t0", 0.5, (0.34, 1.1), (0.17, 2.2),
     {"biel2014_foam_tape", "mmm_vhb_tds", "rudawska2021_psa_joints", "stigh2018_psa_rate"}),
    (PSA, "coh_s0", 0.55, (0.445, 0.9), (0.2225, 1.8), {"mmm_vhb_tds", "mmm_200mp_tds"}),
    (PSA, "coh_g1c", 1.0, (0.17, 2.0), (0.085, 4.0),
     {"simoes2023_acrylic_psa", "stigh2018_psa_rate", "biel2014_foam_tape"}),
    (EDT, "coh_t0", 1.0, (1.0, 1.0), (0.5, 2.0), {"mmm_edt_1200_tds"}),
])
def test_values_and_sources(fid, name, typical, rng, limit, src):
    assert ISSUES == []
    p = CAT.family(fid).param(name)
    assert (p.typical, p.range, p.limit) == (typical, rng, limit)
    assert p.limit == pytest.approx((rng[0] / 2, rng[1] * 2)) and p.limit_basis == ("rule", "rule")
    assert set(p.src) == src | {"rule_half_double"}


def test_only_published_values_are_listed_and_notes_say_so():
    # 출처로 확인한 값(추정 아님)은 PSA·EDT뿐이다. 점착 요소 추정 항목(단계 22 §3.10)은 기재 양면테이프 계열에만 있다
    have = {f.family_id: {p.name for p in f.params if p.name in COH_PARAMS and not p.estimate} for f in CAT.families}
    assert {k: v for k, v in have.items() if v} == {PSA: {"coh_t0", "coh_s0", "coh_g1c"}, EDT: {"coh_t0"}}
    est = {f.family_id for f in CAT.families if any(p.estimate and p.name in COH_PARAMS for p in f.params)}
    assert est == {"polymer.carrier_tape"}
    psa = CAT.family(PSA)
    assert all(x in psa.param("coh_g1c").note for x in ("두께", "0.13 mm 0.27", "0.26 mm 1.0", "1.1 mm 2.0"))
    assert "2 /s" in psa.param("coh_t0").note and "coh_edot_t" in psa.param("coh_t0").note
    assert "coh_g2c" in psa.param("coh_s0").note and "찾지 못해" in psa.param("coh_s0").note
    src = {s.source_id: s for s in CAT.sources}
    assert all(x in src["simoes2023_acrylic_psa"].note for x in (
        "0.17 ±0.02", "0.27 ±0.05", "0.9 ±0.13", "1.04 ±0.06"))
    assert src["biel2014_foam_tape"].doi == "10.1016/j.mspro.2014.06.224"
    assert src["stigh2018_psa_rate"].doi == "10.1016/j.engfracmech.2018.07.011"


@pytest.mark.parametrize("value, grade", [(0.5, Grade.OK), (0.2, Grade.CAUTION), (5.0, Grade.UNPHYSICAL),
                                          (0.05, Grade.UNPHYSICAL)])
def test_baseline_is_judged_against_the_catalog(value, grade):
    basis = C.basis_from(CAT, [C.MaterialFamily("tape", PSA)], SPECS)
    v = check(basis, {"tape.coh_t0": value}, scope_materials=["tape"], units={"coh_t0": "MPa"})
    assert v.key_grades()["tape.coh_t0"] == grade


# ---------------------------------------------------------------- 제안

def _propose(fid, mode, values=None, **kw) -> P.MaterialProposal:
    inp = P.MaterialInput("tape", ("tape",), ("tape",), tuple(sorted((values or {}).items())), mode=mode)
    return P.propose_for(inp, fid, CAT, SPECS, confidence="high", **kw)


@pytest.mark.parametrize("mode", ["auto", "elastic", "plastic", "plastic_erosion"])
@pytest.mark.parametrize("fid", [PSA, EDT])
def test_other_layer_modes_get_no_cohesive_values(fid, mode):
    p = _propose(fid, mode, {"coh_t0": 0.4})
    names = {v.param for v in p.values} | {b.param for b in p.bounds} | set(p.clears)
    assert not names & set(COH_PARAMS) and not any("coh_" in n for n in p.notes)
    assert {"rho", "nu", "static_e"} <= names


def test_cohesive_input_gets_base_and_listed_values_and_names_what_is_missing():
    p = _propose(PSA, "cohesive", {"etan": 5.0, "sigma_y": 3.0})
    got = {v.param: v.value for v in p.values}
    assert set(got) <= {*COH_BASE, *COH_PARAMS} and "tens_stress" not in got
    assert {k: got[k] for k in got if k in COH_PARAMS} == {"coh_t0": 0.5, "coh_s0": 0.55, "coh_g1c": 1.0}
    assert p.clears == ()                                    # 안 쓰는 경화 값은 건드리지 않는다
    assert [n for n in p.notes if "필수" in n] == [
        "참고값표에 값이 없는 필수 항목: coh_g2c — 시험이나 제품 자료의 값을 직접 넣으세요"]
    b = {x.param: (x.lower, x.upper) for x in p.bounds}
    assert b["coh_g1c"] == (0.17, 2.0)
    assert not any("필수" in n for n in _propose(PSA, "cohesive", {"coh_g2c": 2.0}).notes)
    miss = next(n for n in _propose(EDT, "cohesive").notes if "필수" in n)
    assert all(x in miss for x in COH_REQUIRED if x != "coh_t0") and "coh_t0" not in miss


def test_agent_values_follow_the_layer_mode():
    p = _propose(PSA, "cohesive", overrides={"coh_g2c": 2.0, "etan": 5.0}, source="agent")
    got = {v.param: (v.value, v.origin) for v in p.values}
    assert got["coh_g2c"] == (2.0, "agent") and "etan" not in got and not any("필수" in n for n in p.notes)
    assert "coh_t0" not in {v.param for v in _propose(PSA, "plastic", overrides={"coh_t0": 0.5},
                                                      source="agent").values}
