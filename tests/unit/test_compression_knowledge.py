"""단계 22 §3.11 압축 시험용 참고값: 알루미늄·스테인리스 새 종류, EMC·솔더의 압축 항복·경화, 속도 항 `cs_c`·`cs_p`.
속도 항과 추정 항복·경화 값이 기본 카드(한 속도, 속도 항 없음)를 바꾸지 않는지도 본다."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.domain.hardening import RATE_KEYS, rate_factor
from ap_pkg_matfit.domain.knowledge import catalog as C
from ap_pkg_matfit.domain.knowledge import matching as M
from ap_pkg_matfit.domain.knowledge import proposal as P
from ap_pkg_matfit.domain.knowledge.plausibility import Grade, check
from tests.unit.test_knowledge_catalog import SPECS, builtin_dict, merged

EMC, SOLDER, AL, SUS = "polymer.emc", "metal.solder", "metal.aluminum", "metal.stainless_steel"
CAT, ISSUES = merged((builtin_dict(), "builtin"))

# 계약 §3.11 표: (family, 파라미터) → (typical, range, 근거에 꼭 있어야 하는 출처)
ESTIMATES = {
    (EMC, "sigma_y"): (160, (115, 350), "matweb_emc_overview"),
    (EMC, "cs_c"): (5000, (1500, 20000), "elmahdy2022_rtm6"),
    (EMC, "cs_p"): (6.6, (5.0, 9.0), "elmahdy2022_rtm6"),
    (SOLDER, "etan"): (540, (390, 1350), "liu2014_sac_jc"),
    (SOLDER, "cs_c"): (1000, (1.0, 1e6), "liang2008_sac_dynamic"),
    (SOLDER, "cs_p"): (10, (5.0, 15.0), "liu2014_sac_jc"),
    (AL, "etan"): (750, (300, 1650), "makeitfrom_6061_t6"),
    (AL, "cs_c"): (1.288e6, (6500, 1e8), "hsu2004_al6063"),
    (AL, "cs_p"): (4.0, (3.0, 10.0), "hsu2004_al6063"),
    (SUS, "etan"): (1700, (1500, 5400), "nordberg2004_ss_rate"),
    (SUS, "cs_c"): (100, (50, 1000), "nordberg2004_ss_rate"),
    (SUS, "cs_p"): (10, (3.5, 12.0), "nordberg2004_ss_rate"),
}
# 출처에서 확인한 값(판정에 씀): (typical, range, limit)
MEASURED = {
    (SOLDER, "sigma_y"): (28, (20, 43), (10, 172)),
    (AL, "rho"): (2.7e-9, (2.7e-9, 2.84e-9), (1.35e-9, 5.68e-9)),
    (AL, "static_e"): (70000, (69000, 75200), (34500, 150400)),
    (AL, "sigma_y"): (270, (29, 480), (14.5, 960)),
    (SUS, "rho"): (7.9e-9, (7.8e-9, 8.0e-9), (3.9e-9, 1.6e-8)),
    (SUS, "static_e"): (193000, (193000, 200000), (96500, 400000)),
    (SUS, "sigma_y"): (230, (205, 860), (102.5, 1720)),
}


@pytest.mark.parametrize("key", ESTIMATES, ids="-".join)
def test_estimates_have_values_sources_and_no_physical_limit(key):
    assert ISSUES == []
    fid, name = key
    typical, rng, src = ESTIMATES[key]
    p, spec = CAT.family(fid).param(name), SPECS[name]
    assert (p.typical, p.range) == (typical, rng)
    assert p.estimate and p.limit == (spec.floor, spec.upper) and p.limit_basis == ("rule", "rule")
    assert p.note.startswith(C.ESTIMATE_NOTE) and len(p.note) <= 160      # 에이전트 상세가 160자에서 자름
    assert {src, "rule_model_bounds"} <= set(p.src) <= {s.source_id for s in CAT.sources}


@pytest.mark.parametrize("key", MEASURED, ids="-".join)
def test_measured_values(key):
    p = CAT.family(key[0]).param(key[1])
    assert (p.typical, p.range) == MEASURED[key][:2] and p.limit == pytest.approx(MEASURED[key][2])
    assert not p.estimate and any(not s.startswith("rule_") for s in p.src)


def test_rate_terms_are_always_estimates_and_come_in_pairs():
    for f in CAT.families:
        got = [p for n in RATE_KEYS if (p := f.param(n)) is not None]
        assert len(got) in (0, 2) and all(p.estimate for p in got), f.family_id


# ---------------------------------------------------------------- 속도 항 값이 근거 자료와 맞는지

def test_emc_rate_term_reproduces_the_rtm6_compression_data():
    """elmahdy2022_rtm6: 순수 에폭시 압축 항복 6점을 정적 항복 110 MPa와 C·p로 4 % 안에서 되돌린다."""
    c, p = (CAT.family(EMC).param(k).typical for k in RATE_KEYS)
    data = {1e-3: 116.4, 1e-2: 125.3, 1e-1: 135.2, 366.0: 184.8, 527.0: 191.6, 1018.0: 192.3}
    for rate, stress in data.items():
        assert 110.0 * rate_factor(rate, c, p) == pytest.approx(stress, rel=0.04), rate


def test_rate_factors_stated_in_the_notes():
    def beta(fid: str, rate: float, c: float | None = None) -> float:
        fam = CAT.family(fid)
        return rate_factor(rate, fam.param("cs_c").typical if c is None else c, fam.param("cs_p").typical)
    lo, hi = CAT.family(SOLDER).param("cs_c").range
    assert (round(beta(SOLDER, 100, hi), 1), round(beta(SOLDER, 100, lo), 1)) == (1.4, 2.6)
    assert beta(EMC, 1000) / beta(EMC, 1e-3) == pytest.approx(1.6, abs=0.05)
    assert beta(AL, 1000) < 1.2 < beta(AL, 1000, 6500)                 # 6061-T6 평균과 교과서 값의 차이


# ---------------------------------------------------------------- 이름

@pytest.mark.parametrize("name, family", [
    ("aluminum", AL), ("Aluminium", AL), ("AL6061-T6", AL), ("al_alloy", AL), ("알루미늄", AL),
    ("SUS304", SUS), ("stainless steel", SUS), ("STS304", SUS), ("sus", SUS), ("스테인리스", SUS)])
def test_new_metal_names(name, family):
    c = M.classify([name], {}, None, CAT)
    assert c.family_id == family and c.confidence in ("high", "medium"), c.candidates


@pytest.mark.parametrize("name", ["Al2O3", "alumina", "aluminum nitride", "aluminum_oxide", "metal", "steel", "al", "specimen"])
def test_names_that_are_not_the_new_metals(name):
    c = M.classify([name], {}, None, CAT)
    assert c.family_id not in (AL, SUS), c.candidates


# ---------------------------------------------------------------- 제안: 기본 카드(한 속도, 속도 항 없음)를 바꾸지 않는다

def _propose(fid: str, mode: str, values: dict | None = None, **kw) -> P.MaterialProposal:
    inp = P.MaterialInput("spec", ("spec",), ("spec",), tuple(sorted((values or {}).items())), mode=mode)
    return P.propose_for(inp, fid, CAT, SPECS, confidence="high", **kw)


def _values(p: P.MaterialProposal) -> dict[str, float]:
    return {v.param: v.value for v in p.values}


@pytest.mark.parametrize("fid, want", [
    (EMC, {"sigma_y": 160}), (SOLDER, {"sigma_y": 28, "etan": 540}), (AL, {"sigma_y": 270, "etan": 750}),
    (SUS, {"sigma_y": 230, "etan": 1700})])
def test_plastic_specimen_gets_yield_and_hardening_but_not_the_rate_term(fid, want):
    p = _propose(fid, "plastic")
    got = _values(p)
    assert {k: v for k, v in got.items() if k not in P.BASE_PARAMS} == want
    assert {"rho", "nu", "static_e"} <= set(got)
    note = next(n for n in p.notes if n.startswith("속도 항 참고값"))
    assert all(f"{k} {CAT.family(fid).param(k).typical:g}" in note for k in RATE_KEYS)
    bounds = {b.param: (b.lower, b.upper) for b in p.bounds}
    assert bounds["sigma_y"] == CAT.family(fid).param("sigma_y").range and not set(RATE_KEYS) & set(bounds)


@pytest.mark.parametrize("have", [{"cs_c": 300.0}, {"cs_p": 5.0}, {"cs_c": 300.0, "cs_p": 5.0}])
def test_a_material_that_already_uses_the_rate_term_gets_both_values(have):
    p = _propose(AL, "plastic", {"sigma_y": 200.0, **have})
    got = _values(p)
    assert (got["cs_c"], got["cs_p"]) == (1.288e6, 4.0)
    assert not any(n.startswith("속도 항 참고값") for n in p.notes)
    assert {b.param: (b.lower, b.upper) for b in p.bounds}["cs_c"] == (6500, 1e8)


def test_agent_can_propose_the_rate_term_with_catalog_ranges():
    p = _propose(AL, "plastic", overrides={"cs_c": 6500.0 * 2, "cs_p": 4.0}, source="agent")
    got = {v.param: (v.value, v.origin) for v in p.values}
    assert got["cs_c"] == (13000.0, "agent") and got["cs_p"] == (4.0, "agent")
    assert {b.param: b.origin for b in p.bounds}["cs_c"] == "catalog"


def test_package_layers_keep_their_card_type():
    """탄성 + 파단 EMC 층은 추정 항복 값이 들어가면 탄소성 카드로 바뀐다 — 항복 값을 이미 쓰는 재료에만 채운다."""
    for mode in ("auto", "elastic", "plastic_erosion"):
        assert not {"sigma_y", "etan", *RATE_KEYS} & set(_values(_propose(EMC, mode))), mode
    assert "etan" not in _values(_propose(SOLDER, "plastic_erosion"))
    assert _values(_propose(EMC, "plastic_erosion", {"sigma_y": 90.0}))["sigma_y"] == 160


# ---------------------------------------------------------------- 판정

def test_emc_yield_estimate_and_rate_terms_are_not_judged():
    basis = C.basis_from(CAT, [C.MaterialFamily("m", EMC)], SPECS)
    v = check(basis, {"m.sigma_y": 900.0, "m.cs_c": 1.0, "m.cs_p": 1.0}, scope_materials=["m"])
    assert v.findings == () and set(v.unchecked) == {"m.sigma_y", "m.cs_c", "m.cs_p"}


@pytest.mark.parametrize("value, grade", [(28.0, Grade.OK), (110.0, Grade.CAUTION), (200.0, Grade.UNPHYSICAL)])
def test_solder_single_speed_card_is_cautioned_not_blocked(value, grade):
    """충격 한 속도 카드의 솔더 항복은 준정적 범위를 넘는다(홉킨슨 봉 약 4배) — 주의로 알리고 막지 않는다."""
    basis = C.basis_from(CAT, [C.MaterialFamily("m", SOLDER)], SPECS)
    v = check(basis, {"m.sigma_y": value}, scope_materials=["m"], units={"sigma_y": "MPa"})
    assert v.key_grades().get("m.sigma_y", Grade.OK) == grade


@pytest.mark.parametrize("fid", [EMC, AL, SUS, SOLDER])
def test_compression_values_are_identifiable_only_by_compression_tests(fid):
    """단계 29 C3b: 압축 시험으로 정해지는 값(σy·Etan·속도 항)을 적는다. EMC는 경화 기울기 항목이 없어 etan 줄이 없다. 자동 층 카드
    종류(`models`)는 그대로다."""
    fam = CAT.family(fid)
    both = ("compression.impact@1", "compression.static@1")
    want = {"sigma_y": both, "etan": both, "cs_c": ("compression.impact@1",), "cs_p": ("compression.impact@1",)}
    if fid == EMC:
        del want["etan"]
    assert {p: tuple(sorted(t)) for p, t in fam.identifiable_by} == want
    assert not any(t.startswith("compression.") for m in fam.models for t in m.tests)
