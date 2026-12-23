"""점접착제(PSA)·전기박리 테이프(EDT) 계열과 연질 하한: 카탈로그 값, 이름 매칭, 모델·탐색 범위의 하한 규칙, 제안, 판정.
단단한 재료의 규칙(E ≥ 100 MPa)은 그대로고, 단위 실수(E 22, ν 0.3)는 계속 막는다. 기본 카탈로그(공개 값)만 쓴다."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.knowledge import catalog as C
from ap_pkg_matfit.domain.knowledge import identify as I
from ap_pkg_matfit.domain.knowledge import matching as M
from ap_pkg_matfit.domain.knowledge import proposal as P
from ap_pkg_matfit.domain.knowledge.plausibility import Grade, check
from ap_pkg_matfit.domain.knowledge.stack import center_stack
from ap_pkg_matfit.domain.materials import SOFT_NU_MIN, ParameterSet
from ap_pkg_matfit.domain.search_bounds import check_bounds, effective_limits, key_bounds, limit_side, model_lower
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.unit.test_knowledge_catalog import builtin_dict, merged, parse

SPECS = {s.name: s for s in PlasticErosion().parameters()}
E = SPECS["static_e"]
PSA, EDT = "polymer.psa", "polymer.edt"
H, M_, L = "high", "medium", "low"
CAT, _ISSUES = merged((builtin_dict(), "builtin"))


# ---------------------------------------------------------------- 카탈로그

@pytest.mark.parametrize("fid", [PSA, EDT])
def test_soft_families_are_near_incompressible_and_mpa_scale(fid):
    f = CAT.family(fid)
    assert _ISSUES == [] and f is not None and f.layer == "builtin"
    e, nu, rho = f.param("static_e"), f.param("nu"), f.param("rho")
    assert e.typical == 0.45 and e.range[0] == 0.06 and e.limit == (0.003, 30.0)       # MPa
    assert nu.typical == 0.49 and nu.limit[0] == SOFT_NU_MIN
    assert 0.5e-9 < rho.range[0] <= rho.typical <= rho.range[1] < 1.1e-9               # t/mm³
    assert f.param("tens_strain") is None and f.param("dynamic_e") is None


def test_below_model_range_needs_soft_poisson_limit():
    """100 MPa 아래 E는 ν 한계 하한이 0.45 이상인 계열만 — 병합 뒤(로컬 층 덮어쓰기)에도 본다."""
    d = builtin_dict()
    d["families"][PSA]["params"]["nu"].update(typical=0.4, range=[0.3, 0.49], limit=[0.2, 0.49])
    pl, issues = parse(d)
    assert pl is None and any("모델 범위" in i.message and "static_e" in i.message for i in issues)
    over = {"schema": 1, "units": "ton-mm-s", "sources": {"s": {"kind": "internal_test", "note": "합성"}},
            "overrides": {PSA: {"params": {"nu": {"range": [0.3, 0.49], "limit": [0.2, 0.49], "src": ["s"],
                                                  "limit_basis": "source", "reason": "합성 이유"}}}}}
    _cat, issues = merged((builtin_dict(), "builtin"), (over, "user"))
    assert any("nu limit" in i.message for i in issues), [i.message for i in issues]


# ---------------------------------------------------------------- 이름 매칭

@pytest.mark.parametrize("name, family, confidence", [
    ("psa", PSA, H), ("PSA_1", PSA, H), ("tape", PSA, H), ("TAPE_TOP", PSA, H), ("Double Sided Tape", PSA, H),
    ("oca", PSA, H), ("vhb", PSA, H), ("foam_tape", PSA, H), ("adhesive_tape", PSA, H),
    ("pressure sensitive adhesive", PSA, H), ("점접착제", PSA, H), ("점착제", PSA, H), ("양면테이프", PSA, H),
    ("양면 테이프", PSA, H), ("테이프", PSA, H), ("my_tape", PSA, M_),
    ("edt", EDT, H), ("EDT_tape", EDT, H), ("전기박리 테이프", EDT, H), ("전기박리테이프", EDT, H),
    ("전기분해테이프", EDT, H), ("전기분해 테이프", EDT, H), ("전기탈착_테이프", EDT, H),
    ("Electrically Debondable Tape", EDT, H), ("electric_debonding_tape", EDT, H), ("debond_psa", EDT, M_),
    # 기재·기능이 강성을 정하는 테이프는 점착층 값을 제안하지 않는다
    ("PET tape", None, L), ("kapton_tape", None, L), ("pi_tape", None, L), ("copper_tape", "metal.copper", M_),
    ("dicing_tape", None, L), ("emi_tape", None, L), ("thermal tape", None, L), ("방열 테이프", None, L),
    ("die_tape", None, L), ("chip_tape", None, L), ("다이_테이프", None, L), ("tape_emc", None, L),
    # 다이 접착 테이프는 다이 접착, 그냥 접착은 그대로
    ("die_attach_tape", "polymer.die_attach", H), ("daf_tape", "polymer.die_attach", H),
    ("adhesive", "polymer.die_attach", H), ("접착", "polymer.die_attach", M_),
])
def test_tape_names(name, family, confidence):
    c = M.classify([name], {}, None, CAT)
    assert (c.family_id or None, c.confidence) == (family, confidence), c.candidates


# ---------------------------------------------------------------- 하한 규칙

def test_model_lower_only_opens_for_soft_materials():
    assert (E.lower, E.floor) == (1e2, 1e-3)
    assert model_lower(E) == 1e2 and model_lower(E, None, 2.0e4) == 1e2
    assert model_lower(E, (0.003, 30.0)) == 1e-3                     # 카탈로그 한계가 통째로 100 MPa 아래
    assert model_lower(E, None, 0.45) == 1e-3
    assert model_lower(E, (1.0, 1.0e7), 1.0e4) == 1e2                # 단단한 재료에 낮은 절대 하한을 넣어도 예전 그대로
    assert model_lower(SPECS["sigma_y"], (0.1, 0.5), 0.2) == SPECS["sigma_y"].lower      # 연질 하한 없는 파라미터


def test_soft_key_bounds_and_limits():
    b = key_bounds(E, 0.45, None, None, (0.003, 30.0))
    assert (b.lower, b.upper) == (pytest.approx(0.225), pytest.approx(0.9))
    assert (b.hard_lower, b.hard_upper) == (0.003, 30.0)
    assert check_bounds("k", E, b) == [] and limit_side(E, b) == "both"
    b = key_bounds(E, 0.45, (0.06, 1.8))
    assert (b.hard_lower, b.hard_upper) == (1e-3, 5e5) and check_bounds("k", E, b) == []
    # 단단한 재료: 범위를 100 MPa 아래로 내리면 여전히 오류
    b = key_bounds(E, 2.0e4, (50.0, 3.0e4))
    assert b.hard_lower == 1e2 and any("모델 한계" in e for e in check_bounds("k", E, b))
    assert effective_limits(E, None, 2.0e4) == (1e2, 5e5)


def _resolve(**kw):
    base = {"rho": 1.012e-9, "nu": 0.49, "static_e": 0.45}
    return PlasticErosion().resolve(ParameterSet.of({f"tape.{k}": v for k, v in {**base, **kw}.items()}))


def test_resolve_accepts_soft_layer_and_rejects_unit_mistakes():
    f = dict(_resolve(tens_stress=0.48).materials[0].fields)
    assert (f["e"], f["pr"], f["sigp1"]) == (0.45, 0.49, 0.48)
    for kw in ({"static_e": 22.0, "nu": 0.3}, {"static_e": 0.45, "nu": 0.44}, {"dynamic_e": 25.0, "nu": 0.3},
               {"static_e": 2.0e4, "nu": 0.3, "tens_stress": 0.5}):
        with pytest.raises(MatfitError) as e:
            _resolve(**kw)
        assert e.value.code == ErrorCode.INVALID_INPUT and any("단위" in i.message for i in e.value.issues), kw
    with pytest.raises(MatfitError):
        _resolve(static_e=1e-4)                                      # 연질 하한 아래


# ---------------------------------------------------------------- 제안·판정·변수 추천

@pytest.mark.parametrize("name, fid", [("tape", PSA), ("전기분해테이프", EDT)])
def test_proposal_gives_mpa_scale_values_and_range(name, fid):
    p = P.propose(P.MaterialInput("m1", ("m1", name), (name,), (), frozenset({"interlayer_thin"}), "elastic"),
                  CAT, SPECS)
    assert (p.family_id, p.confidence) == (fid, "high")
    v = {x.param: x.value for x in p.values}
    assert v == {"rho": 1.012e-9, "nu": 0.49, "static_e": 0.45}
    b = {x.param: (x.lower, x.upper, x.origin) for x in p.bounds}
    assert b["static_e"] == (*CAT.family(fid).param("static_e").range, "catalog")
    PlasticErosion().resolve(ParameterSet.of({f"m1.{k}": x for k, x in v.items()}))      # 그대로 풀린다


@pytest.mark.parametrize("e, grade", [(0.45, Grade.OK), (5.0, Grade.CAUTION), (1.0e3, Grade.UNPHYSICAL)])
def test_guard_flags_tape_modulus(e, grade):
    basis = C.basis_from(CAT, [C.MaterialFamily("tape", PSA)], SPECS)
    v = check(basis, {"tape.static_e": e}, scope_materials=["tape"])
    assert v.worst == grade


def test_soft_interlayer_is_detected_only_between_layers():
    pkg = PackageSpec("p", 14.0, 8.0, (Layer("base", 0.3, "sub"), Layer("tape", 0.05, "tape"),
                                       Layer("top", 0.4, "emc")))
    stack = center_stack(pkg)
    e = {"sub": 2.5e4, "tape": 0.45, "emc": 2.0e4}
    assert I.soft_interlayers(stack, e) == ("tape",)
    assert I.bending_shares(stack, e)["tape"] < 1e-4                 # 완전 접합 가정이면 둔감으로 보인다 → 쓰면 안 됨
    assert I.soft_interlayers(stack, {**e, "tape": 1.0e3}) == ()     # 다이 접착 필름급은 예전 그대로
    assert I.soft_interlayers(stack[1:], e) == ()                    # 맨 아래(바깥) 층이면 끼어 있지 않다

