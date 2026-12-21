"""단계 22 K1 물리 타당성 판정(§5.1~§5.3): 규칙 1~7, 로그 좌표 at_limit, 비 항목·관계식, worst, lock_mode, 문구."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.domain.digest import DigestThresholds
from ap_pkg_matfit.domain.knowledge.catalog import BasisEntry, BasisRelation, KnowledgeBasis, MaterialFamily
from ap_pkg_matfit.domain.knowledge.plausibility import (
    AT_LIMIT_FRACTION, GRADE_KO, CauseFacts, Grade, SearchedKey, check, explain, finding_text, key_message, lock_mode,
    position, record_of, summary_text, verdict_lines, worst,
)
from ap_pkg_matfit.domain.run_view import AT_BOUND_FRACTION

UNITS = {"static_e": "MPa", "dynamic_e": "MPa", "nu": "-", "rho": "t/mm^3"}


def basis(**extra) -> KnowledgeBasis:
    """합성 근거: emc(합성 계열), sub(합성 계열). 값은 합성."""
    entries = (
        BasisEntry("emc.static_e", "polymer.syn_emc", 20000, (10000, 30000), (5000, 60000),
                   limit_src=("syn_a", "syn_rule")),
        BasisEntry("emc.dynamic_e", "polymer.syn_emc", 1.2, (1.0, 1.5), (0.9, 3.0), ratio_to="static_e",
                   limit_src=("syn_b",)),
        BasisEntry("emc.nu", "polymer.syn_emc", 0.3, (0.3, 0.3), (0.15, 0.49), limit_src=("syn_a",)),
        BasisEntry("sub.static_e", "laminate.syn_sub", 24000, (9000, 34000), (4500, 68000), limit_src=("syn_c",)),
    )
    kw = dict(catalog_fingerprint="f" * 64, temperature="room",
              families=(MaterialFamily("emc", "polymer.syn_emc"), MaterialFamily("sub", "laminate.syn_sub")),
              entries=entries, relations=(), labels=(("laminate.syn_sub", "합성 기판"),
                                                     ("polymer.syn_emc", "몰드 수지(EMC)")))
    kw.update(extra)
    return KnowledgeBasis(**kw)


def grades(v):
    return v.key_grades()


def test_constants_shared():
    assert AT_LIMIT_FRACTION == AT_BOUND_FRACTION == DigestThresholds().at_bound == 0.01


def test_grade_order_and_worst():
    assert [g.value for g in Grade] == ["ok", "unclassified", "caution", "at_limit", "unphysical"]
    assert worst([]) == Grade.OK
    assert worst(["ok", "caution", "unclassified"]) == Grade.CAUTION
    assert worst(["at_limit", "caution"]) == Grade.AT_LIMIT
    assert worst(["unphysical", "at_limit"]) == Grade.UNPHYSICAL
    assert GRADE_KO == {"ok": "정상", "unclassified": "판정 못 함(종류 미지정)", "caution": "주의(문헌 범위 밖)", "at_limit": "한계에 닿음",
                        "unphysical": "물리적으로 불가능"}


def test_rule_1_unclassified_material_not_judged():
    v = check(basis(), {"die.static_e": 1e9, "emc.static_e": 20000}, scope_materials=["die", "emc"], units=UNITS)
    assert v.unclassified == ("die",)
    assert "die.static_e" not in grades(v)
    assert v.worst == Grade.UNCLASSIFIED
    v = check(None, {"emc.static_e": 20000}, scope_materials=["emc"])
    assert v.unclassified == ("emc",) and v.findings == () and v.worst == Grade.UNCLASSIFIED


def test_rule_2_missing_entry_unchecked():
    v = check(basis(), {"emc.tens_stress": 50.0, "emc.static_e": 20000}, scope_materials=["emc"])
    assert v.unchecked == ("emc.tens_stress",) and "emc.tens_stress" not in grades(v)
    assert v.worst == Grade.OK


def test_rule_3_ratio_entry():
    vals = {"emc.static_e": 20000.0, "emc.dynamic_e": 24000.0}
    v = check(basis(), vals, scope_materials=["emc"])
    assert grades(v)["emc.dynamic_e"] == Grade.OK
    vals["emc.dynamic_e"] = 70000.0                     # 비 3.5 > 3.0
    v = check(basis(), vals, scope_materials=["emc"])
    f = next(f for f in v.findings if f.key == "emc.dynamic_e" and f.rule == "limit")
    assert f.grade == Grade.UNPHYSICAL and f.ref_value == 20000.0 and f.ratio_value() == pytest.approx(3.5)
    v = check(basis(), {"emc.dynamic_e": 24000.0}, scope_materials=["emc"])
    assert v.unchecked == ("emc.dynamic_e",)
    v = check(basis(), {"emc.dynamic_e": 24000.0, "emc.static_e": 0.0}, scope_materials=["emc"])
    assert "emc.dynamic_e" in v.unchecked


@pytest.mark.parametrize("x, grade, rule", [
    (60000.0, Grade.CAUTION, "range"),          # 경계값 = limit은 비물리 아님
    (5000.0, Grade.CAUTION, "range"),
    (60000.1, Grade.UNPHYSICAL, "limit"),
    (4999.9, Grade.UNPHYSICAL, "limit"),
    (1.0e5, Grade.UNPHYSICAL, "limit"),
    (35000.0, Grade.CAUTION, "range"),
    (30000.0, Grade.OK, "range"),
    (20000.0, Grade.OK, "range"),
])
def test_rules_4_6_7(x, grade, rule):
    v = check(basis(), {"emc.static_e": x}, scope_materials=["emc"], units=UNITS)
    assert grades(v)["emc.static_e"] == grade
    assert any(f.rule == rule and f.grade == grade for f in v.findings)
    if grade == Grade.UNPHYSICAL:
        assert len([f for f in v.findings if f.key == "emc.static_e"]) == 2   # limit + range 둘 다 남김


def test_degenerate_range_any_other_value_is_caution():
    v = check(basis(), {"emc.nu": 0.3}, scope_materials=["emc"])
    assert grades(v)["emc.nu"] == Grade.OK
    v = check(basis(), {"emc.nu": 0.31}, scope_materials=["emc"])
    assert grades(v)["emc.nu"] == Grade.CAUTION


def test_rule_5_log_coordinates_at_limit():
    """상자 [1e3, 1e4]: x = 1.05e3은 선형 위치 0.0056이지만 로그 위치 0.021 → at_limit 아님, x = 1.02e3 → at_limit."""
    b = basis(entries=(BasisEntry("emc.static_e", "polymer.syn_emc", 2000, (500, 20000), (100, 50000)),))
    sk = SearchedKey("emc.static_e", (1e3, 1e4), (1e2, 5e5), log=True)
    assert (1.05e3 - 1e3) / (1e4 - 1e3) < 0.01
    assert position(1.05e3, 1e3, 1e4, True) == pytest.approx(0.0212, abs=1e-4)
    v = check(b, {"emc.static_e": 1.05e3}, scope_materials=["emc"], searched=[sk])
    assert grades(v)["emc.static_e"] == Grade.OK
    v = check(b, {"emc.static_e": 1.02e3}, scope_materials=["emc"], searched=[sk])
    f = next(f for f in v.findings if f.rule == "box")
    assert f.grade == Grade.AT_LIMIT and f.side == "lower"
    lin = SearchedKey("emc.static_e", (1e3, 1e4), (1e2, 5e5), log=False)
    v = check(b, {"emc.static_e": 1.05e3}, scope_materials=["emc"], searched=[lin])
    assert grades(v)["emc.static_e"] == Grade.AT_LIMIT


def test_rule_5_abs_limit_and_only_searched_keys():
    b = basis()
    sk = SearchedKey("emc.static_e", (10000, 30000), (5000, 60000), log=True, limit_origin=("catalog", "user"))
    v = check(b, {"emc.static_e": 59900.0}, scope_materials=["emc"], searched=[sk])
    rules = {(f.rule, f.side, f.origin) for f in v.findings}
    assert ("abs_limit", "upper", "user") in rules and ("box", "upper", "") in rules
    assert grades(v)["emc.static_e"] == Grade.AT_LIMIT
    v = check(b, {"emc.static_e": 29999.0}, scope_materials=["emc"])          # 탐색 안 한 키: 상자 판정 없음
    assert grades(v)["emc.static_e"] == Grade.OK


def test_relations_use_absolute_values():
    b = basis(relations=(BasisRelation("emc", "dynamic_e >= 0.9*static_e", "caution", ("syn_a",)),))
    v = check(b, {"emc.static_e": 20000.0, "emc.dynamic_e": 17000.0}, scope_materials=["emc"])
    rel = [f for f in v.findings if f.rule == "relation"]
    assert len(rel) == 1 and rel[0].key == "emc.dynamic_e" and rel[0].grade == Grade.CAUTION
    v = check(b, {"emc.static_e": 20000.0}, scope_materials=["emc"])        # 이름 없음 → 건너뜀
    assert not [f for f in v.findings if f.rule == "relation"]
    b = basis(relations=(BasisRelation("emc", "nu < 0.2", "unphysical", ("syn_a",)),))
    v = check(b, {"emc.nu": 0.3}, scope_materials=["emc"])
    assert grades(v)["emc.nu"] == Grade.UNPHYSICAL


def test_scope_limits_materials():
    v = check(basis(), {"emc.static_e": 1e5, "sub.static_e": 24000}, scope_materials=["sub"])
    assert set(grades(v)) == {"sub.static_e"} and v.worst == Grade.OK


def test_lock_mode():
    ok = check(basis(), {"emc.static_e": 20000}, scope_materials=["emc"])
    bad = check(basis(), {"emc.static_e": 35000}, scope_materials=["emc"])
    unc = check(basis(), {"die.static_e": 1}, scope_materials=["die"])
    assert lock_mode(ok, "auto") == "auto" and lock_mode(unc, "auto") == "auto"
    assert lock_mode(bad, "auto") == "manual_by_guard" and lock_mode(bad, "manual") == "manual"
    assert lock_mode(None, "auto") == "auto" and lock_mode(bad, "none") == "auto"
    rec = record_of("s1", bad, "auto")
    assert rec.lock_mode == "manual_by_guard" and rec.verdict().worst == Grade.CAUTION


def test_flagged_counts_and_summary():
    v = check(basis(), {"emc.static_e": 1e5, "emc.nu": 0.31, "sub.static_e": 24000, "die.static_e": 1},
              scope_materials=["emc", "sub", "die"])
    assert v.flagged() == ("caution:emc.nu", "unphysical:emc.static_e")
    assert summary_text(v) == "주의(문헌 범위 밖) 1 · 한계에 닿음 0 · 물리적으로 불가능 1 · 판정 못 함(종류 미지정) 1"


CAUSE_TEXTS = {
    "COLLINEAR": "emc.static_e는 sub.static_e와 함께 움직입니다(상관 0.95, 추정) — 둘 중 하나를 고정하면 정해질 수 있습니다",
    "NOT_IDENTIFIED": "emc.static_e를 바꿔도 목적함수 값이 거의 변하지 않습니다(추정) — 이 데이터로는 정해지지 않습니다",
    "AT_SEARCH_BOUND": "탐색 범위 상한에 붙었습니다 — 범위를 넓히기 전에 물리 범위부터 확인하세요",
    "MODEL_FORM": "곡선 피크 뒤 불일치 — 모델 형식(경화·파손)이 데이터와 맞지 않아 값이 대신 보상하고 있을 수 있습니다",
    "INPUT_SCALE": "초기점 지표비 ×6.2 — 시험 데이터 단위·형상·지그 입력을 먼저 확인하세요",
}


def test_explain_fixed_texts():
    sk = SearchedKey("emc.static_e", (5e4, 1.2e5), (5e2, 5e5), log=True)
    v = check(basis(), {"emc.static_e": 1.2e5}, scope_materials=["emc"], searched=[sk], units=UNITS)
    facts = CauseFacts(correlated=(("emc.static_e", "sub.static_e", 0.95),), flat_keys=("emc.static_e",),
                       stage_flags=("POST_PEAK_MISMATCH:c1",), input_scale=(("emc.static_e", 6.2),))
    v = explain(v, facts)
    by = {c.code: c.text for c in v.causes}
    for code, text in CAUSE_TEXTS.items():
        assert by[code] == text
    assert [c.code for c in v.causes] == ["AT_SEARCH_BOUND", "COLLINEAR", "NOT_IDENTIFIED", "MODEL_FORM",
                                         "INPUT_SCALE"]
    b = basis(relations=(BasisRelation("emc", "dynamic_e >= 0.9*static_e", "caution", ("syn_a",)),))
    v = explain(check(b, {"emc.static_e": 2e4, "emc.dynamic_e": 1.7e4}, scope_materials=["emc"]), CauseFacts())
    assert [c.text for c in v.causes] == ["dynamic_e >= 0.9*static_e 위반"]
    ok = explain(check(basis(), {"emc.static_e": 2e4}, scope_materials=["emc"]), facts)
    assert ok.causes == ()                                   # 주의 미만 키에는 원인을 붙이지 않는다


def test_abs_limit_cause_text():
    sk = SearchedKey("emc.static_e", (1e4, 6e4), (5e3, 6e4), log=True, limit_origin=("catalog", "catalog"))
    v = explain(check(basis(), {"emc.static_e": 6e4}, scope_materials=["emc"], searched=[sk]), CauseFacts())
    texts = [c.text for c in v.causes if c.code == "AT_ABS_LIMIT"]
    assert texts == ["절대 한계(참고값표, syn_a, syn_rule)에 붙었습니다 — 모델·데이터가 값을 한계로 밀고 있습니다"]


def test_draft_example_message():
    """초안 예 메시지(합성 카탈로그)."""
    sk = SearchedKey("emc.static_e", (5e4, 1.2e5), (5e2, 5e5), log=True)
    v = check(basis(), {"emc.static_e": 120000.0}, scope_materials=["emc"], searched=[sk], units=UNITS)
    v = explain(v, CauseFacts(correlated=(("emc.static_e", "sub.static_e", 0.95),)))
    assert key_message(v, "emc.static_e") == (
        "emc.static_e = 120000 MPa — 몰드 수지(EMC) 물리 한계 5000~60000 MPa 밖(기본 참고값표, 출처 syn_a, syn_rule): "
        "물리적으로 불가능. 원인 후보: 탐색 범위 상한에 붙음 · emc.static_e는 sub.static_e와 함께 움직임(추정).")
    assert verdict_lines(v) == [key_message(v, "emc.static_e")]


def test_user_limit_shows_layer_and_reason():
    e = BasisEntry("emc.static_e", "polymer.syn_emc", 20000, (10000, 30000), (5000, 150000), limit_layer="user",
                   limit_src=("user_src",), limit_reason="합성 이유")
    v = check(basis(entries=(e,)), {"emc.static_e": 1e5}, scope_materials=["emc"], units=UNITS)
    f = next(f for f in v.findings if f.rule == "range")
    assert f.grade == Grade.CAUTION and f.limit_layer == "user" and f.limit_reason == "합성 이유"
    assert v.limit_layers() == ("user",)
    assert "일반 범위 10000~30000 MPa 밖" in finding_text(f, "몰드 수지(EMC)")


def test_rule_based_limit_is_marked_in_texts_and_record():
    """`limit_basis: rule`(바깥 한계 출처가 없어 범위 ÷2·×2로 정한 한계)은 문구·판정 파일에 규칙 한계로 남는다(K1 수정)."""
    from ap_pkg_matfit.domain.hashing import to_jsonable
    from ap_pkg_matfit.domain.knowledge.catalog import rule_limit_text
    assert rule_limit_text(("rule", "rule")) == "규칙 한계" and rule_limit_text(("source", "source")) == ""
    assert rule_limit_text(("rule", "source")) == "하한 규칙 한계" and rule_limit_text(("source", "rule")) == "상한 규칙 한계"
    assert rule_limit_text(("rule", "source"), "upper") == "" and rule_limit_text(("rule", "source"), "lower") == "규칙 한계"
    e = BasisEntry("emc.static_e", "polymer.syn_emc", 20000, (10000, 30000), (5000, 60000),
                   limit_src=("syn_a", "syn_rule"), limit_basis=("rule", "rule"))
    b = basis(entries=(e,))
    v = check(b, {"emc.static_e": 120000.0}, scope_materials=["emc"], units=UNITS)
    assert key_message(v, "emc.static_e").startswith(
        "emc.static_e = 120000 MPa — 몰드 수지(EMC) 물리 한계 5000~60000 MPa 밖(기본 참고값표, 출처 syn_a, syn_rule · 규칙 "
        "한계): 물리적으로 불가능")
    c = check(b, {"emc.static_e": 40000.0}, scope_materials=["emc"], units=UNITS)
    assert "(한계 5000~60000 안 · 규칙 한계)" in key_message(c, "emc.static_e")
    sk = SearchedKey("emc.static_e", (1e4, 6e4), (5e3, 6e4), log=True, limit_origin=("catalog", "catalog"))
    a = explain(check(b, {"emc.static_e": 6e4}, scope_materials=["emc"], searched=[sk]), CauseFacts())
    assert [x.text for x in a.causes if x.code == "AT_ABS_LIMIT"] == [
        "절대 한계(참고값표, syn_a, syn_rule · 규칙 한계)에 붙었습니다 — 모델·데이터가 값을 한계로 밀고 있습니다"]
    rec = to_jsonable(record_of("s1", v, "auto"))
    assert rec["findings"][0]["limit_basis"] == ["rule", "rule"]
    assert "limit_basis" not in to_jsonable(basis()).get("entries")[0]          # 출처 기반은 JSON에서 빠짐(계획 바이트 불변)
