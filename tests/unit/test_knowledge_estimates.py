"""단계 22 §3.10 추정 항목(`estimate: true`): 문헌에서 어림한 출발점·범위는 제안에만 쓰고, 물리 한계·타당성 판정에는 쓰지
않는다. 기본 카탈로그의 `polymer.carrier_tape`(기재 양면테이프, PET·PU) 값과 이름·단위가 단계 26·28과 같은지도 본다."""
from __future__ import annotations

import copy

import pytest

from ap_pkg_matfit.application.material_advisor import wider_limits
from ap_pkg_matfit.domain.cohesive import COH_PARAMS
from ap_pkg_matfit.domain.knowledge import catalog as C
from ap_pkg_matfit.domain.knowledge import proposal as P
from ap_pkg_matfit.domain.knowledge.plausibility import Grade, check
from tests.unit.test_knowledge_catalog import SPECS, builtin_dict, local, merged, parse, syn_builtin

TAPE = "polymer.carrier_tape"
CAT, ISSUES = merged((builtin_dict(), "builtin"))

# 계약 §3.10 표: (typical, range, 단위)
WANT = {
    "coh_t0": (0.8, (0.34, 1.1), "MPa"),
    "coh_g1c": (0.15, (0.05, 0.27), "N/mm"),
    "coh_t1": (0.25, (0.06, 0.7), "MPa"),
    "coh_edot_t": (2.0, (0.07, 2.0), "1/s"),
    "coh_g1c_inf": (0.25, (0.05, 1.4), "N/mm"),
    "coh_edot_g1": (2.0, (0.07, 2.0), "1/s"),
}

# 압축 시험용 추정 항목(§3.11): 값은 test_compression_knowledge.py에서 본다
COMPRESSION = {"polymer.emc": ("sigma_y", "cs_c", "cs_p"), "metal.solder": ("etan", "cs_c", "cs_p"),
               "metal.aluminum": ("etan", "cs_c", "cs_p"), "metal.stainless_steel": ("etan", "cs_c", "cs_p")}


# ---------------------------------------------------------------- 기본 카탈로그 값

def test_carrier_tape_values_are_all_estimates_without_physical_limits():
    assert ISSUES == []
    fam = CAT.family(TAPE)
    assert fam is not None and fam.label_ko == "기재 양면테이프(PET·PU, 점착 요소)"
    assert fam.aliases == () and fam.models[0].mode == "cohesive"      # 이름 추천은 그대로(별칭 없음)
    assert {p.name for p in fam.params} == set(WANT) and set(WANT) <= set(COH_PARAMS)
    known = {s.source_id for s in CAT.sources}
    for p in fam.params:
        typical, rng, unit = WANT[p.name]
        spec = SPECS[p.name]
        assert (p.typical, p.range, spec.unit) == (typical, rng, unit), p.name
        assert p.estimate and p.limit == (spec.floor, spec.upper) and p.limit_basis == ("rule", "rule")
        assert p.note.startswith(C.ESTIMATE_NOTE) and len(p.note) <= 160, p.name      # 에이전트 상세가 160자에서 자름
        assert "rule_model_bounds" in p.src and set(p.src) <= known
        assert any(not s.startswith("rule_") for s in p.src), p.name                   # 문헌 근거가 하나 이상


def test_names_and_reference_rates_match_the_tape_impact_stage():
    """단계 28(테이프 고속)의 후보는 `coh_t1`·`coh_g1c_inf`(dynamic), 기준 속도는 고정이고 비면 2 /s를 쓴다."""
    fam = CAT.family(TAPE)
    assert SPECS["coh_t1"].role == SPECS["coh_g1c_inf"].role == "dynamic"
    assert SPECS["coh_edot_t"].role == SPECS["coh_edot_g1"].role == "fixed"
    assert fam.param("coh_edot_t").typical == fam.param("coh_edot_g1").typical == 2.0
    psa = CAT.family("polymer.psa")
    assert not any(p.estimate for p in psa.params) and psa.param("coh_t1") is None     # PSA 출처 확인 값은 그대로


def test_only_estimates_are_flagged_and_new_sources_resolve():
    est = {(f.family_id, p.name) for f in CAT.families for p in f.params if p.estimate}
    assert est == {(TAPE, n) for n in WANT} | {(fid, n) for fid, names in COMPRESSION.items() for n in names}
    src = {s.source_id: s for s in CAT.sources}
    for sid in ("tesa_electronics_2024", "tesa_us20220056313", "dalbe2014_peel", "villey2015_peel",
                "hayashida2015_psa_impact", "chambers2025_psa_impact", "rule_model_bounds"):
        assert sid in src and src[sid].title, sid
    assert src["rule_model_bounds"].kind == "rule"
    assert all(x in src["tesa_us20220056313"].note for x in ("1.02~1.30 J", "1.10 J", "248 mm²"))


# ---------------------------------------------------------------- 형식 검사

def _syn_with(**param) -> dict:
    d = syn_builtin()
    d["families"]["polymer.syn"]["params"]["coh_t1"] = {
        "estimate": True, "typical": 0.3, "range": [0.1, 0.5], "limit": [0.0, 1000.0], "limit_basis": "rule",
        "src": ["syn_a", "syn_rule"], "note": f"{C.ESTIMATE_NOTE} — 합성", **param}
    return d


def test_valid_estimate_parses():
    pl, issues = parse(_syn_with())
    assert issues == [] and pl is not None
    assert next(f for f in pl.families if f.family_id == "polymer.syn").param("coh_t1").estimate


@pytest.mark.parametrize("change, needle", [
    ({"limit": [0.05, 1.0]}, "재료 모델 입력 범위"),                  # 추정을 물리 한계로 쓰지 않는다
    ({"limit_basis": "source"}, "limit_basis는 rule"),
    ({"note": "합성 메모"}, C.ESTIMATE_NOTE),
    ({"estimate": "yes"}, "estimate는 true|false"),
    ({"ratio_to": "coh_t0", "limit": [0.0, 10.0]}, "비(ratio_to)가 아닌"),
])
def test_estimate_rules_reject_layer(change, needle):
    d = _syn_with(**change)
    if "ratio_to" in change:
        d["families"]["polymer.syn"]["params"]["coh_t0"] = {
            "typical": 1.0, "range": [0.5, 2.0], "limit": [0.25, 4.0], "limit_basis": "source", "src": ["syn_a"]}
    pl, issues = parse(d)
    assert pl is None and any(needle in i.message for i in issues), [i.message for i in issues]


def test_override_cannot_set_estimate_and_range_or_limit_clears_it():
    base = _syn_with()
    bad = local(overrides={"polymer.syn": {"params": {"coh_t1": {"estimate": False}}}})
    pl, issues = parse(bad, "user")
    assert pl is None and any("모르는 칸 estimate" in i.message for i in issues)
    typical_only = local(overrides={"polymer.syn": {"params": {"coh_t1": {"typical": 0.4, "src": ["user_src"]}}}})
    cat, issues = merged((base, "builtin"), (typical_only, "user"))
    assert issues == [] and cat.family("polymer.syn").param("coh_t1").estimate      # 범위는 아직 추정
    ranged = local(overrides={"polymer.syn": {"params": {"coh_t1": {
        "range": [0.2, 0.4], "reason": "사내 시험", "src": ["user_src"]}}}})
    cat, issues = merged((base, "builtin"), (ranged, "user"))
    p = cat.family("polymer.syn").param("coh_t1")
    assert issues == [] and not p.estimate and p.range == (0.2, 0.4)
    # 표시가 풀리면 보통 항목처럼 판정한다(범위 밖 = 주의)
    b = C.basis_from(cat, [C.MaterialFamily("t", "polymer.syn")], SPECS)
    assert check(b, {"t.coh_t1": 0.6}, scope_materials=["t"]).key_grades()["t.coh_t1"] == Grade.CAUTION


def test_estimate_flag_is_left_out_of_the_fingerprint_when_false():
    a, _ = merged((syn_builtin(), "builtin"))
    d = syn_builtin()
    d["families"]["polymer.syn"]["params"]["static_e"]["estimate"] = False
    b, _ = merged((d, "builtin"))
    assert a.fingerprint == b.fingerprint


# ---------------------------------------------------------------- 판정·한계에 쓰지 않음

@pytest.mark.parametrize("values", [{"tape.coh_t1": 50.0, "tape.coh_g1c_inf": 9.0},
                                    {"tape.coh_t0": 0.001, "tape.coh_edot_t": 1e6}])
def test_estimates_are_not_judged(values):
    basis = C.basis_from(CAT, [C.MaterialFamily("tape", TAPE)], SPECS)
    assert basis is not None and basis.entries == ()
    v = check(basis, values, scope_materials=["tape"])
    assert v.worst == Grade.OK and v.findings == () and set(v.unchecked) == set(values)


def test_reclassifying_to_estimates_counts_as_no_limit():
    """PSA(출처 한계) → 기재 양면테이프(추정): 한계가 없어진다고 알린다. 반대 방향은 견줄 한계가 없다."""
    psa, tape = CAT.family("polymer.psa"), CAT.family(TAPE)
    wide = {name: new for name, _old, new in wider_limits(psa, tape)}
    assert wide["coh_t0"] is None and wide["coh_g1c"] is None
    assert wider_limits(tape, psa) == ()


# ---------------------------------------------------------------- 제안

def _propose(mode: str, values: dict | None = None, **kw) -> P.MaterialProposal:
    inp = P.MaterialInput("tape", ("tape",), ("tape",), tuple(sorted((values or {}).items())), mode=mode)
    return P.propose_for(inp, TAPE, CAT, SPECS, confidence="high", **kw)


def test_cohesive_layer_gets_estimates_with_catalog_ranges_and_a_note():
    p = _propose("cohesive")
    got = {v.param: (v.value, v.origin) for v in p.values}
    assert got == {n: (w[0], "builtin") for n, w in WANT.items()}
    bounds = {b.param: (b.lower, b.upper, b.origin) for b in p.bounds}
    # 탐색 범위 = 추정 범위(고정 값인 기준 속도는 범위 없음)
    assert bounds == {n: (*WANT[n][1], "catalog") for n in ("coh_t0", "coh_g1c", "coh_t1", "coh_g1c_inf")}
    note = next(n for n in p.notes if n.startswith(C.ESTIMATE_NOTE))
    assert all(n in note for n in WANT) and "물리 한계가 아니고" in note
    assert any("필수 항목: coh_s0, coh_g2c" in n for n in p.notes)                  # 모드 II는 값이 없다


def test_values_not_from_the_catalog_are_not_called_estimates():
    p = _propose("cohesive", overrides={"coh_t1": 0.4, "coh_g1c_inf": 0.3}, source="agent")
    note = next(n for n in p.notes if n.startswith(C.ESTIMATE_NOTE))
    head = note.split(" — ")[0]
    assert "coh_t1" not in head and "coh_g1c_inf" not in head and "coh_t0" in head


@pytest.mark.parametrize("mode", ["auto", "elastic", "plastic", "plastic_erosion"])
def test_other_layer_modes_get_nothing(mode):
    p = _propose(mode)
    assert p.values == () and p.bounds == () and not any(n.startswith(C.ESTIMATE_NOTE) for n in p.notes)


def test_estimate_survives_a_copy():
    """frozen dataclass 복사(replace)에도 표시가 남는다 — 덮어쓰기 경로가 replace를 쓴다."""
    p = copy.copy(CAT.family(TAPE).param("coh_t1"))
    assert p.estimate
