"""단계 22 K1 카탈로그(§3): 기본 카탈로그 검사, 합성 층 오류, 관계식 파서, 병합 순서, 지문, 이름 정규화."""
from __future__ import annotations

import copy
import math
from pathlib import Path

import pytest
import yaml

from ap_pkg_matfit.domain.hardening import law_from_params
from ap_pkg_matfit.domain.knowledge import catalog as C
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion

SPECS = {s.name: s for s in PlasticErosion().parameters()}
TESTS = TEST_KINDS.ids()
RES = Path(__file__).resolve().parents[2] / "src" / "ap_pkg_matfit" / "resources" / "knowledge"
REQUIRED = ("polymer.emc", "laminate.substrate", "semiconductor.si_die", "polymer.die_attach", "polymer.underfill",
            "polymer.solder_resist", "metal.copper", "metal.solder", "ceramic_glass.glass")


def builtin_dict() -> dict:
    d = yaml.safe_load((RES / "catalog.yaml").read_text(encoding="utf-8"))
    d["sources"] = yaml.safe_load((RES / "sources.yaml").read_text(encoding="utf-8"))["sources"]
    return d


def syn_builtin() -> dict:
    """합성 기본 층(값은 합성)."""
    return {
        "schema": 1, "units": "ton-mm-s", "temperature": "room", "model": "plastic_erosion@1",
        "groups": {g: {"label_ko": g} for g in C.GROUPS},
        "sources": {"syn_a": {"kind": "paper", "title": "합성 출처 A"},
                    "syn_rule": {"kind": "rule", "title": "합성 규칙"}},
        "families": {
            "polymer.syn": {
                "label_ko": "합성 고분자", "aliases": ["syn", "syn_mold"],
                "signature": {"params": ["static_e"], "stack_role": ["top_cover"]},
                "models": [{"mode": "plastic_erosion", "hardening": "bilinear", "tests": ["bending.3point@1"]}],
                "params": {
                    "static_e": {"typical": 1000, "range": [800, 1200], "limit": [400, 2400],
                                 "limit_basis": "rule", "note": "합성 규칙", "src": ["syn_a", "syn_rule"]},
                    "dynamic_e": {"ratio_to": "static_e", "typical": 1.2, "range": [1.0, 1.5], "limit": [0.9, 3.0],
                                  "limit_basis": "source", "src": ["syn_a"]},
                },
                "relations": [{"rule": "dynamic_e >= 0.9*static_e", "grade": "caution", "src": ["syn_a"]}],
                "identifiable_by": {"static_e": ["bending.3point@1"]},
            },
            "metal.syn_metal": {"label_ko": "합성 금속", "aliases": ["synm"],
                                "params": {"nu": {"typical": 0.3, "range": [0.28, 0.32], "limit": [0.2, 0.49],
                                                  "limit_basis": "source", "src": ["syn_a"]}}},
        },
    }


def local(layer: str = "user", **kw) -> dict:
    d = {"schema": 1, "units": "ton-mm-s", "sources": {f"{layer}_src": {"kind": "internal_test", "note": "합성"}}}
    d.update(kw)
    return d


def parse(d: dict, layer: str = "builtin"):
    return C.parse_layer(d, layer, SPECS, TESTS)


def merged(*layers: tuple[dict, str]):
    parsed = []
    issues = []
    for d, lay in layers:
        pl, iss = parse(d, lay)
        parsed.append(pl)
        issues.extend(iss)
    cat, more = C.merge(parsed, SPECS)
    return cat, issues + more


# ---------------------------------------------------------------- 기본 카탈로그

def test_builtin_catalog_passes_and_has_required_families():
    pl, issues = parse(builtin_dict())
    assert issues == [] and pl is not None
    cat, issues = C.merge([pl], SPECS)
    assert issues == []
    ids = {f.family_id for f in cat.families}
    assert set(REQUIRED) <= ids
    assert cat.units == "ton-mm-s" and cat.temperature == "room" and cat.model_id == "plastic_erosion@1"
    assert len(cat.fingerprint) == 64


def test_builtin_numbers_all_have_resolved_sources_and_no_internal_test():
    cat, _ = merged((builtin_dict(), "builtin"))
    known = {s.source_id for s in cat.sources}
    assert all(s.kind != "internal_test" for s in cat.sources)
    n = 0
    for f in cat.families:
        for p in f.params:
            n += 1
            assert p.src and set(p.src) <= known, (f.family_id, p.name)
            assert p.range[0] <= p.typical <= p.range[1]
            assert p.limit[0] <= p.range[0] and p.range[1] <= p.limit[1]
            assert all(math.isfinite(v) for v in (p.typical, *p.range, *p.limit))
            if "rule" in p.limit_basis:
                assert p.note.strip()
                assert any(s.startswith("rule_") for s in p.src), (f.family_id, p.name)
            if p.name == "nu":
                assert p.limit[1] <= 0.49
        for r in f.relations:
            assert r.src and set(r.src) <= known
    assert n > 20


def test_builtin_source_years_are_plausible():
    """출처 연도는 선택 칸, 있으면 실제 연도(예전 `henkel_8008ht_ds`의 `year: 8008` 같은 오타 방지)."""
    years = {sid: s.get("year") for sid, s in builtin_dict()["sources"].items() if s.get("year") is not None}
    assert years and all(isinstance(y, int) and 1900 <= y <= 2100 for y in years.values()), years
    assert "year" not in builtin_dict()["sources"]["henkel_8008ht_ds"]


def test_builtin_rule_limits_reach_the_plan_basis():
    """규칙 한계(limit_basis rule)는 판정 근거에 실려 화면·리포트가 "규칙 한계"로 표시한다(K1 수정)."""
    pl, issues = parse(builtin_dict())
    cat, more = C.merge([pl], SPECS)
    assert issues == [] and more == []
    b = C.basis_from(cat, [C.MaterialFamily("cu", "metal.copper"), C.MaterialFamily("mold", "polymer.emc")], SPECS)
    assert b.entry("mold.static_e").limit_basis == ("rule", "rule")
    assert b.entry("cu.sigma_y").limit_basis == ("rule", "source")
    assert b.entry("cu.static_e").limit_basis == ("source", "source")


def test_builtin_internal_test_source_rejected():
    d = builtin_dict()
    d["sources"]["syn_internal"] = {"kind": "internal_test", "note": "합성"}
    pl, issues = parse(d)
    assert pl is None and any("internal_test" in i.message for i in issues)


def test_builtin_seed_values_guard_obvious_cases():
    """씨앗 카탈로그 성질: EMC 100 GPa = 한계 밖, 구리 E 한계 = 출처 물리 한계, 동적 비는 없음(검사 안 함)."""
    cat, _ = merged((builtin_dict(), "builtin"))
    emc = cat.family("polymer.emc")
    assert emc.param("static_e").limit[1] < 1.0e5
    cu = cat.family("metal.copper").param("static_e")
    assert cu.limit == (66600.0, 191400.0) and cu.limit_basis == ("source", "source")
    assert cat.family("metal.copper").param("sigma_y").limit_basis == ("rule", "source")
    assert all(f.param("dynamic_e") is None for f in cat.families)
    assert "fr_4" in cat.family("laminate.substrate").aliases
    assert all(len(a) >= 2 for f in cat.families for a in f.aliases)


# ---------------------------------------------------------------- 층 오류(하나씩)

def _with_param(**kw):
    d = syn_builtin()
    d["families"]["polymer.syn"]["params"]["static_e"].update(kw)
    return d


@pytest.mark.parametrize("change, needle", [
    ({"typical": 5000}, "typical"),
    ({"range": [300, 1200]}, "limit"),
    ({"range": [50, 1200], "limit": [10, 2400], "typical": 100}, "모델 범위"),
    ({"typical": float("inf")}, "유한"),
    ({"limit": [400, float("nan")]}, "유한"),
    ({"note": None}, "note"),
    ({"src": []}, "src"),
    ({"src": None}, "src"),
    ({"limit": [2400, 400]}, "하한"),
    ({"limit_basis": "guess"}, "limit_basis"),
])
def test_layer_errors_one_at_a_time(change, needle):
    d = _with_param(**change)
    if change.get("note", 1) is None:
        del d["families"]["polymer.syn"]["params"]["static_e"]["note"]
    if change.get("src", 1) is None:
        del d["families"]["polymer.syn"]["params"]["static_e"]["src"]
    pl, issues = parse(d)
    assert pl is None
    assert any(needle in i.message for i in issues), [i.message for i in issues]


def test_unresolved_source_is_error_in_merge():
    pl, issues = parse(_with_param(src=["syn_missing"]))
    assert pl is not None and issues == []               # 층 안 형식은 맞다 — 출처 해석은 병합에서
    _, issues = C.merge([pl], SPECS)
    assert any("syn_missing" in i.message for i in issues)


def test_alias_overlap_within_layer_rejected():
    d = syn_builtin()
    d["families"]["metal.syn_metal"]["aliases"] = ["syn"]
    pl, issues = parse(d)
    assert pl is None and any("겹친다" in i.message for i in issues)


def test_alias_must_be_normalized():
    d = syn_builtin()
    d["families"]["metal.syn_metal"]["aliases"] = ["Syn-Metal"]
    assert parse(d)[0] is None
    d["families"]["metal.syn_metal"]["aliases"] = ["x"]
    assert parse(d)[0] is None


@pytest.mark.parametrize("key, value", [("units", "mm-kg-ms"), ("temperature", "hot"), ("model", "other@1"),
                                        ("schema", 2)])
def test_header_mismatch_rejects_layer(key, value):
    d = syn_builtin()
    d[key] = value
    pl, issues = parse(d)
    assert pl is None and issues


def test_local_new_family_prefix():
    fam = {"label_ko": "합성", "params": {"static_e": {"typical": 1000, "range": [800, 1200], "limit": [400, 2400],
                                                       "limit_basis": "source", "src": ["user_src"]}}}
    assert parse(local(families={"polymer.local_x": fam}), "user")[0] is not None
    pl, issues = parse(local(families={"polymer.x": fam}), "user")
    assert pl is None and any("local_" in i.message for i in issues)
    pl, issues = parse(local("team", families={"polymer.local_x": fam}), "team")
    assert pl is None and any("team_" in i.message for i in issues)


def test_redefining_lower_family_is_error():
    fam = {"label_ko": "다시", "params": {}}
    cat, issues = merged((syn_builtin(), "builtin"), (local(families={"polymer.local_syn": fam}), "user"))
    assert issues == []
    d = local(families={"polymer.local_syn": fam})
    cat2, issues = merged((syn_builtin(), "builtin"), (d, "team"))
    assert issues  # team 층에 local_ 이름
    up = local()
    up["families"] = {"polymer.syn": fam}
    cat3, issues = merged((syn_builtin(), "builtin"), (up, "user"))
    assert any("overrides" in i.message for i in issues)


@pytest.mark.parametrize("ov, needle", [
    ({"limit": [100, 5000], "src": ["user_src"]}, "reason"),
    ({"limit": [100, 5000], "reason": "합성 이유"}, "src"),
    ({"limit": [100, 5000], "reason": "", "src": ["user_src"]}, "reason"),
    ({"limit": [100, 5000], "reason": "x" * 501, "src": ["user_src"]}, "reason"),
    ({"range": [700, 1300]}, "src"),
    ({"typical": 900}, "src"),
    # 판정을 바꿀 수 있는 칸은 limit처럼 이유·출처가 함께 있어야 한다(K1 수정)
    ({"range": [700, 1300], "src": ["user_src"]}, "reason"),
    ({"ratio_to": "tens_strain"}, "reason"),
    ({"ratio_to": "tens_strain", "reason": "합성 이유"}, "src"),
    ({"limit_basis": "source"}, "limit_basis는 limit과 함께만"),
])
def test_override_requirements(ov, needle):
    d = local(overrides={"polymer.syn": {"params": {"static_e": ov}}})
    pl, issues = parse(d, "user")
    assert pl is None and any(needle in i.message for i in issues), [i.message for i in issues]


def test_override_ratio_to_change_needs_values_and_reports_local_limit():
    """비 대상(ratio_to)을 바꾸면 값의 뜻이 바뀐다: typical·range·limit을 함께 주고, 한계 출처는 그 층으로 보고한다."""
    partial = local(overrides={"polymer.syn": {"params": {"static_e": {
        "ratio_to": "tens_strain", "reason": "합성 이유", "src": ["user_src"]}}}})
    cat, issues = merged((syn_builtin(), "builtin"), (partial, "user"))
    assert any("ratio_to를 바꾸려면 typical·range·limit" in i.message for i in issues)
    p = cat.family("polymer.syn").param("static_e")
    assert p.ratio_to == "" and p.limit_layer == "builtin"
    full = local(overrides={"polymer.syn": {"params": {"static_e": {
        "ratio_to": "dynamic_e", "typical": 0.9, "range": [0.8, 1.0], "limit": [0.5, 1.5],
        "reason": "합성 이유", "src": ["user_src"]}, "dynamic_e": {"ratio_to": ""}}}})
    cat, issues = merged((syn_builtin(), "builtin"), (full, "user"))
    assert any("dynamic_e" in i.message and "reason" in i.message for i in issues)   # ratio_to 지우기도 같은 규칙
    full["overrides"]["polymer.syn"]["params"].pop("dynamic_e")
    cat, issues = merged((syn_builtin(), "builtin"), (full, "user"))
    assert issues == [], [i.message for i in issues]
    p = cat.family("polymer.syn").param("static_e")
    assert p.ratio_to == "dynamic_e" and p.limit == (0.5, 1.5)
    assert p.limit_layer == "user" and p.limit_src == ("user_src",) and p.limit_reason == "합성 이유"
    assert p.limit_basis == ("source", "source")          # 아래 층의 "규칙" 근거를 잇지 않는다


def test_override_new_param_needs_all_fields():
    d = local(overrides={"polymer.syn": {"params": {"tens_stress": {"limit": [1, 100], "reason": "r",
                                                                    "src": ["user_src"]}}}})
    cat, issues = merged((syn_builtin(), "builtin"), (d, "user"))
    assert any("모두 필요" in i.message for i in issues)
    assert cat.family("polymer.syn").param("tens_stress") is None


def test_degenerate_range_allowed_but_limit_strict():
    d = _with_param(range=[1000, 1000])
    assert parse(d)[0] is not None
    d = _with_param(limit=[1000, 1000], range=[1000, 1000])
    assert parse(d)[0] is None


# ---------------------------------------------------------------- 관계식

@pytest.mark.parametrize("text", [
    "__import__('os').system('x') > 1", "static_e ** 2 > 1", "(static_e) > 1", "abs(static_e) > 1",
    "static_e > 1 > 0", "unknown_name > 1", "static_e >= 0.9*unknown", "1 < 2", "static_e = 1", "",
    "static_e.real > 1", "static_e; > 1",
])
def test_relation_parser_rejects(text):
    with pytest.raises(ValueError):
        C.parse_relation(text, SPECS.keys())


def test_relation_parser_accepts_and_evaluates():
    r = C.parse_relation("dynamic_e >= 0.9*static_e", SPECS.keys())
    assert r.op == ">=" and r.lhs.name == "dynamic_e" and r.rhs.coef == 0.9 and r.rhs.name == "static_e"
    assert r.holds({"dynamic_e": 95.0, "static_e": 100.0}) is True
    assert r.holds({"dynamic_e": 80.0, "static_e": 100.0}) is False
    assert r.holds({"static_e": 100.0}) is None
    r = C.parse_relation("tens_stress/static_e < 0.05", SPECS.keys())
    assert r.lhs.den == "static_e" and r.rhs.const == 0.05
    assert r.holds({"tens_stress": 10.0, "static_e": 1000.0}) is True


def test_catalog_module_does_not_use_eval():
    src = Path(C.__file__).read_text(encoding="utf-8")
    assert "eval(" not in src and "exec(" not in src


# ---------------------------------------------------------------- 병합

def test_merge_order_builtin_team_user():
    team = local("team", overrides={"polymer.syn": {"params": {
        "static_e": {"limit": [300, 3000], "reason": "팀 합성 이유", "src": ["team_src"]}}}})
    user = local("user", overrides={"polymer.syn": {"params": {
        "static_e": {"limit": [200, 4000], "reason": "사용자 합성 이유", "src": ["user_src"]},
        "dynamic_e": {"range": [1.0, 1.6], "reason": "사용자 합성 범위", "src": ["user_src"]}}}})
    cat, issues = merged((syn_builtin(), "builtin"), (team, "team"), (user, "user"))
    assert issues == []
    p = cat.family("polymer.syn").param("static_e")
    assert p.limit == (200.0, 4000.0) and p.limit_layer == "user" and p.limit_src == ("user_src",)
    assert p.limit_reason == "사용자 합성 이유" and p.layer == "builtin" and p.range == (800.0, 1200.0)
    d = cat.family("polymer.syn").param("dynamic_e")
    assert d.range == (1.0, 1.6) and d.layer == "user" and d.limit_layer == "builtin"
    cat2, _ = merged((syn_builtin(), "builtin"), (team, "team"))
    assert cat2.family("polymer.syn").param("static_e").limit_layer == "team"


def test_bad_user_layer_ignored_with_issue_and_lower_values_kept():
    team = local("team", overrides={"polymer.syn": {"params": {
        "static_e": {"limit": [300, 3000], "reason": "팀", "src": ["team_src"]}}}})
    bad = local("user", overrides={"polymer.syn": {"params": {
        "static_e": {"limit": [900, 1100], "reason": "range를 자르는 한계", "src": ["user_src"]}}}})
    cat, issues = merged((syn_builtin(), "builtin"), (team, "team"), (bad, "user"))
    assert issues and all(i.layer == "user" for i in issues)
    p = cat.family("polymer.syn").param("static_e")
    assert p.limit == (300.0, 3000.0) and p.limit_layer == "team"


def test_bad_builtin_raises_via_issues():
    d = syn_builtin()
    d["families"]["polymer.syn"]["params"]["static_e"]["src"] = ["nowhere"]
    pl, _ = parse(d)
    _, issues = C.merge([pl], SPECS)
    assert issues and issues[0].layer == "builtin"


def test_fingerprint_independent_of_key_order():
    a = syn_builtin()
    b = copy.deepcopy(a)
    b["families"] = dict(reversed(list(b["families"].items())))
    b["sources"] = dict(reversed(list(b["sources"].items())))
    for f in b["families"].values():
        f["params"] = dict(reversed(list(f.get("params", {}).items())))
    ca, _ = merged((a, "builtin"))
    cb, _ = merged((b, "builtin"))
    assert ca.fingerprint == cb.fingerprint
    c = copy.deepcopy(a)
    c["families"]["polymer.syn"]["params"]["static_e"]["typical"] = 1001
    cc, _ = merged((c, "builtin"))
    assert cc.fingerprint != ca.fingerprint



# ---------------------------------------------------------------- 재검증 D1 잔여: 거대 정수·유한 범위·지문

HUGE = int("f" * 3700, 16)          # 10진 4300자리를 넘는 정수(str()·정규 JSON이 ValueError)


@pytest.mark.parametrize("year", [HUGE, 1899, 2101, -5, "2020", True],
                         ids=["huge", "1899", "2101", "neg", "str", "bool"])
@pytest.mark.parametrize("layer", ["user", "team"])
def test_local_source_year_must_be_int_in_range(year, layer):
    d = local(layer)
    d["sources"][f"{layer}_src"]["year"] = year
    pl, issues = parse(d, layer)
    assert pl is None and any("year는 1900~2100 정수" in i.message for i in issues), [i.message for i in issues]
    cat, more = merged((syn_builtin(), "builtin"), (d, layer))
    base, _ = merged((syn_builtin(), "builtin"))
    assert cat.fingerprint == base.fingerprint and {i.layer for i in more} == {layer}   # 그 층만 빠지고 지문은 그대로


def test_local_source_year_in_range_kept():
    d = local("user")
    d["sources"]["user_src"]["year"] = 2026
    cat, issues = merged((syn_builtin(), "builtin"), (d, "user"))
    assert issues == [] and cat.source("user_src").year == 2026


@pytest.mark.parametrize("change", [
    {"typical": HUGE},
    {"range": [800, HUGE]},
    {"limit": [-HUGE, 2400]},
    {"limit": [400, 1.0e300]},
    {"typical": -1.0e16},
])
def test_numbers_must_be_finite_and_bounded(change):
    pl, issues = parse(_with_param(**change))
    assert pl is None
    assert any("유한한 수(절댓값 ≤ 1e+15)" in i.message for i in issues), [i.message for i in issues]


def test_override_huge_numbers_rejected_without_exception():
    for pd in ({"typical": HUGE, "src": ["user_src"]},
               {"limit": [1, HUGE], "reason": "합성", "src": ["user_src"]},
               {"range": [1.0e300, 1.0e301], "reason": "합성", "src": ["user_src"]}):
        d = local("user", overrides={"polymer.syn": {"params": {"static_e": pd}}})
        pl, issues = parse(d, "user")
        assert pl is None and any("유한" in i.message for i in issues), [i.message for i in issues]


@pytest.mark.parametrize("rule", ["static_e <= 1e300", "1e16*static_e >= dynamic_e"])
def test_relation_numbers_bounded(rule):
    with pytest.raises(ValueError, match="유한하지 않다"):
        C.parse_relation(rule, SPECS.keys())


def test_huge_header_value_is_reported_not_raised():
    d = local("user")
    d["schema"] = HUGE
    pl, issues = parse(d, "user")
    assert pl is None and issues[0].message.startswith("schema <int: 너무 큰 값>")


def test_builtin_huge_year_is_builtin_issue():
    d = syn_builtin()
    d["sources"]["syn_a"]["year"] = HUGE
    pl, issues = parse(d)
    assert pl is None and issues[0].layer == "builtin" and "year는 1900~2100 정수" in issues[0].message


def test_layer_that_cannot_be_fingerprinted_is_dropped_in_merge():
    """층 검사를 빠져나간 값이 지문(정규 JSON)을 못 내게 해도 그 층만 버린다 — 병합 끝 지문 계산이 카탈로그 전체를
    실패시키지 않는다(층 적용 안에서 지문을 낸다)."""
    import dataclasses
    base_pl, _ = parse(syn_builtin())
    user_pl, issues = parse(local("user"), "user")
    assert issues == []
    bad_src = dataclasses.replace(user_pl.sources[0], year=HUGE)    # 파서를 거치지 않은 값(방어 시험)
    bad_pl = dataclasses.replace(user_pl, sources=(bad_src,))
    cat, more = C.merge([base_pl, bad_pl], SPECS)
    base, _ = C.merge([base_pl], SPECS)
    assert cat.fingerprint == base.fingerprint and cat.source("user_src") is None
    assert [i.layer for i in more] == ["user"] and more[0].message.startswith("병합 중 오류 ValueError")
    with pytest.raises(ValueError):                                   # 기본 층은 그대로 프로그램 오류
        C.merge([dataclasses.replace(base_pl, sources=(dataclasses.replace(base_pl.sources[0], year=HUGE),
                                                       *base_pl.sources[1:]))], SPECS)

# ---------------------------------------------------------------- 이름·별칭·근거

def test_normalize_name():
    assert C.normalize_name("L1_EMC_A1") == ("emc", "a", "1")
    assert C.normalize_name("ＭＯＬＤ cap") == ("mold", "cap")
    assert C.normalize_name("layer2-몰드") == ("몰드",)
    assert C.normalize_name("SAC305") == ("sac", "305")
    assert C.alias_form("die attach") == "die_attach"


def test_exact_alias_suggestion():
    cat, _ = merged((builtin_dict(), "builtin"))
    assert C.exact_alias(cat, {}, ["emc"]) == "polymer.emc"
    assert C.exact_alias(cat, {}, ["L2_DIE_ATTACH"]) == "polymer.die_attach"
    assert C.exact_alias(cat, {}, ["x1"]) is None
    assert C.exact_alias(cat, {}, ["da1"]) == "polymer.die_attach"   # 짧은 별칭 da(단계 22 K2)
    assert C.exact_alias(cat, {}, ["mold_die"]) is None          # 두 family가 같은 길이로 겹치면 모호
    assert C.exact_alias(cat, {"x_1": "polymer.die_attach"}, ["X1"]) == "polymer.die_attach"
    assert C.exact_alias(cat, {"x_1": "polymer.nowhere"}, ["X1"]) is None
    # 가장 긴 일치·not_aliases(단계 22 K2): die_attach 안의 die, Si3N4 안의 si는 Si 다이 아님
    assert C.exact_alias(cat, {}, ["die_attach_film"]) == "polymer.die_attach"
    assert C.exact_alias(cat, {}, ["Si3N4"]) is None and C.exact_alias(cat, {}, ["compound_x"]) is None
    # K2 최종 검증: 재료 제안 창과 같은 분류(classify, high·medium만) — die_a는 다이, die_att(이름 겹침)는 제안 없음
    assert C.exact_alias(cat, {}, ["die_a"]) == "semiconductor.si_die"
    assert C.exact_alias(cat, {}, ["DIE_ATTACHMENT"]) == "polymer.die_attach"
    assert C.exact_alias(cat, {}, ["die_att"]) is None and C.exact_alias(cat, {}, ["chip_capacitor"]) is None


def test_hardening_params_match_law_from_params():
    vals = {"sigma_y": 10.0, "etan": 5.0, "swift_k": 50.0, "swift_e0": 0.01, "swift_n": 0.2, "hs_sat": 40.0,
            "hs_m": 5.0, "hs_p": 1.0, "hs_weight": 0.5}
    assert C.HARDENING_PARAMS["none"] == ()
    assert set(C.HARDENING_PARAMS["bilinear"]) == {"sigma_y", "etan"}
    for kind in ("swift", "hs", "swift_hs"):
        law, errs = law_from_params({k: vals[k] for k in C.HARDENING_PARAMS[kind]})
        assert errs == [] and law is not None and law.kind == kind
    law, errs = law_from_params({k: vals[k] for k in C.HARDENING_PARAMS["bilinear"]})
    assert law is None and errs == []


def test_basis_from_and_limit_for():
    cat, _ = merged((syn_builtin(), "builtin"))
    assert C.basis_from(cat, [], SPECS) is None
    assert C.basis_from(cat, [C.MaterialFamily("m", "polymer.nowhere")], SPECS) is None
    b = C.basis_from(cat, [C.MaterialFamily("m", "polymer.syn")], SPECS)
    assert b.family_of("m") == "polymer.syn" and b.label("polymer.syn") == "합성 고분자"
    assert b.limit_for("m.static_e") == (400.0, 2400.0)
    assert b.limit_for("m.dynamic_e") is None            # 비 항목은 탐색 한계 기본값이 아니다
    assert b.limit_for("m.nu") is None
    assert [r.rule for r in b.relations] == ["dynamic_e >= 0.9*static_e"]
    assert b.catalog_fingerprint == cat.fingerprint
