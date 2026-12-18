"""단계 22 K2 제안 구조(§6.6): 값 = typical(층 우선순위, 유효 한계 안으로 맞춤), 비 항목 = 대상 × 비, 범위 = range(하드
범위·사용자 한계로 자름, 제안 값이 끝 1% 안이면 자동 규칙), 절대 한계는 쓰지 않음, 층 모드 안 바꿈·다른 경화 형식
`clears`, 원본 카드 재료는 분류만, 적용 계획(low는 직접 고른 행만, 에이전트 제안·가져온 PKG 재료 키는 별칭 기억 없음).
카탈로그·값은 합성(Si 다이 끝 규칙만 저장소 builtin)."""
from __future__ import annotations

import dataclasses

import pytest

from ap_pkg_matfit.domain.knowledge import proposal as P
from ap_pkg_matfit.domain.knowledge.catalog import ParamEntry
from ap_pkg_matfit.domain.knowledge.matching import classify
from ap_pkg_matfit.domain.knowledge.plausibility import position
from ap_pkg_matfit.domain.search_bounds import check_bounds, key_bounds
from tests.unit.test_name_matching import CAT, SPECS, _builtin, _p, syn_catalog

TEAM = ({"schema": 1, "units": "ton-mm-s", "sources": {"team_src": {"kind": "internal_test", "note": "합성 팀"}},
         "overrides": {"polymer.syn_emc": {"params": {"sigma_y": {"typical": 90.0, "src": ["team_src"]}}}}}, "team")
USER = ({"schema": 1, "units": "ton-mm-s", "sources": {"user_src": {"kind": "internal_test", "note": "합성 사용자"}},
         "overrides": {"polymer.syn_emc": {"params": {"static_e": {"typical": 2.2e4, "src": ["user_src"]}}}},
         "families": {"polymer.local_plain": {
             "label_ko": "합성 무권장", "aliases": ["plain_x"],
             "params": {"static_e": _p(5.0e3, (4.0e3, 6.0e3), (1.0e3, 2.0e4), src=["user_src"]),
                        "sigma_y": _p(40.0, (30.0, 50.0), (5.0, 200.0), src=["user_src"]),
                        "tens_stress": _p(60.0, (50.0, 70.0), (10.0, 300.0), src=["user_src"])}}}}, "user")
LAYERED = syn_catalog(TEAM, USER)


def inp(material="mold_cap", values=None, mode="plastic", **kw) -> P.MaterialInput:
    return P.MaterialInput(material, kw.pop("names", (material,)), kw.pop("layer_names", ("Mold cap",)),
                           tuple(sorted((values or {}).items())), kw.pop("roles", frozenset({"top_cover"})), mode,
                           **kw)


def vals(p: P.MaterialProposal) -> dict[str, tuple[float, str]]:
    return {v.param: (v.value, v.origin) for v in p.values}


def bounds(p: P.MaterialProposal) -> dict[str, tuple[float, float, str]]:
    return {b.param: (b.lower, b.upper, b.origin) for b in p.bounds}


# ---------------------------------------------------------------- 값·범위

def test_values_are_typical_by_layer_priority_and_ratio_times_target():
    p = P.propose(inp(), LAYERED, SPECS)
    assert (p.family_id, p.confidence, p.source) == ("polymer.syn_emc", "high", "rules")
    v = vals(p)
    assert v["rho"] == (2.0e-9, "builtin") and v["nu"] == (0.3, "builtin")
    assert v["static_e"] == (2.2e4, "user")                     # 사용자 > 팀 > 기본
    assert v["sigma_y"] == (90.0, "team")
    assert v["etan"] == (500.0, "builtin")
    assert v["dynamic_e"][0] == pytest.approx(1.2 * 2.2e4)      # 비 항목 = 대상(제안 값) × 비
    assert [x.param for x in p.values] == [s for s in SPECS if s in v]      # 모델 파라미터 순서


def test_ratio_uses_current_target_when_target_not_proposed():
    fam = dataclasses.replace(CAT.family("polymer.syn_emc"),
                              params=tuple(e for e in CAT.family("polymer.syn_emc").params if e.name != "static_e"))
    vs, *_ = P.proposal_values(fam, inp(values={"static_e": 1.8e4}), SPECS)
    assert {v.param: v.value for v in vs}["dynamic_e"] == pytest.approx(1.2 * 1.8e4)
    vs, _b, _c, _m, _h, notes = P.proposal_values(fam, inp(), SPECS)
    assert "dynamic_e" not in {v.param for v in vs} and any("dynamic_e" in n for n in notes)


def test_bounds_are_catalog_range_clipped_to_hard_range_and_never_limits():
    p = P.propose(inp(), LAYERED, SPECS)
    b = bounds(p)
    assert b["static_e"] == (1.5e4, 2.5e4, "catalog")           # range 그대로(로그 키도)
    assert b["sigma_y"] == (60.0, 100.0, "catalog") and b["etan"] == (300.0, 800.0, "catalog")
    assert b["dynamic_e"][:2] == pytest.approx((1.0 * 2.2e4, SPECS["dynamic_e"].upper))   # 30 × 2.2e4 → 모델 상한
    assert "rho" not in b and "nu" not in b                      # 고정 물성은 탐색 범위 없음
    fam = LAYERED.family("polymer.syn_emc")
    for name, (lo, hi, _o) in b.items():
        e = fam.param(name)
        assert (lo, hi) != tuple(e.limit)                        # 절대 한계는 쓰지 않는다
    assert not hasattr(p, "limits") and "limits" not in {f.name for f in dataclasses.fields(P.ApplyPlan)}
    # 사용자 절대 한계가 있으면 그 안으로 자른다(유효 하드 범위)
    p2 = P.propose(inp(), LAYERED, SPECS, limits={"static_e": (1.6e4, None)})
    assert bounds(p2)["static_e"] == (1.6e4, 2.5e4, "catalog")


def test_point_range_gives_auto_bound():
    fam = dataclasses.replace(CAT.family("laminate.syn_sub"), params=(
        ParamEntry("static_e", 2.6e4, (2.6e4, 2.6e4), (1.0e4, 6.0e4), ("source", "source"), ("syn_a",)),))
    vs, bs, *_rest, notes = P.proposal_values(fam, inp("sub_core", mode="elastic"), SPECS)
    assert [v.param for v in vs] == ["static_e"] and any("한 점" in n for n in notes)
    assert bs == (P.ProposedBound("static_e", 1.3e4, 5.2e4, "auto"),)          # 자동 규칙 ×0.5~×2
    plan = P.apply_plan([P.propose_for(inp("sub_core", mode="elastic"), "laminate.syn_sub", syn_catalog(), SPECS)])
    assert "sub_core.static_e" not in plan.autos                                  # 보통 range는 사용자 지정 범위


def _saves(p: P.MaterialProposal, fam_id: str, cat, limits=None) -> None:
    """적용한 값·범위가 [PKG 저장] 검사(표·컴파일러와 같은 key_bounds + check_bounds)를 통과한다."""
    fam = cat.family(fam_id)
    vals_ = {v.param: v.value for v in p.values}
    for b in p.bounds:
        e = fam.param(b.param)
        manual = None if b.origin == "auto" else (b.lower, b.upper)
        kb = key_bounds(SPECS[b.param], vals_[b.param], manual, (limits or {}).get(b.param),
                        None if e.ratio_to else e.limit)
        assert check_bounds(b.param, SPECS[b.param], kb) == [], (b, kb)
        assert (kb.lower, kb.upper) == (b.lower, b.upper)                        # 창에 보인 범위 = 표가 쓰는 범위


def test_value_is_clipped_into_user_limit_with_note_and_range_contains_it():
    lim = {"static_e": (None, 1.8e4)}
    p = P.propose_for(inp(), "polymer.syn_emc", CAT, SPECS, limits=lim)
    assert vals(p)["static_e"] == (1.8e4, "builtin")                          # 2.0e4 → 사용자 상한 1.8e4
    assert vals(p)["dynamic_e"][0] == pytest.approx(1.2 * 1.8e4)              # 비 항목은 맞춘 값 기준
    assert any("static_e: 제안 값 20000이 사용자 절대 한계 밖이라 한계 끝 18000로 맞췄습니다" in n for n in p.notes)
    assert not any("한 점" in n for n in p.notes)                              # 예전의 틀린 이유 없음
    b = bounds(p)["static_e"]
    assert b == (9.0e3, 1.8e4, "auto") and b[0] <= 1.8e4 <= b[1]
    _saves(p, "polymer.syn_emc", CAT, lim)
    # 하한 쪽, 한계 안이면 그대로
    p = P.propose_for(inp(), "polymer.syn_emc", CAT, SPECS, limits={"static_e": (2.4e4, None)})
    assert vals(p)["static_e"][0] == 2.4e4 and any("사용자 절대 한계" in n for n in p.notes)
    _saves(p, "polymer.syn_emc", CAT, {"static_e": (2.4e4, None)})
    p = P.propose_for(inp(), "polymer.syn_emc", CAT, SPECS, limits={"static_e": (1.0e4, 3.0e4)})
    assert vals(p)["static_e"][0] == 2.0e4 and bounds(p)["static_e"] == (1.5e4, 2.5e4, "catalog") and not p.notes


def test_history_value_outside_catalog_limit_is_clipped():
    hist = {"static_e": P.HistoryPrior("static_e", 7.0e4, 5, 6.5e4, 7.5e4)}
    p = P.propose_for(inp(), "polymer.syn_emc", CAT, SPECS, history=hist)
    assert vals(p)["static_e"] == (6.0e4, "history")                          # 카탈로그 한계 상한 6.0e4
    assert any("카탈로그 한계 밖이라 한계 끝 60000" in n for n in p.notes)
    assert bounds(p)["static_e"][2] == "auto"                                 # 이력 범위가 한계 밖 → 자동 규칙
    _saves(p, "polymer.syn_emc", CAT)


def test_initial_on_range_edge_uses_auto_rule_around_it():
    fam = dataclasses.replace(CAT.family("semiconductor.syn_die"), params=(
        ParamEntry("static_e", 1.69e5, (1.3e5, 1.69e5), (1.3e5, 1.88e5), ("source", "source"), ("syn_a",)),))
    cat = dataclasses.replace(CAT, families=tuple(fam if f.family_id == fam.family_id else f for f in CAT.families))
    p = P.propose_for(inp("die", mode="auto"), fam.family_id, cat, SPECS, confidence="high")
    assert bounds(p)["static_e"] == (1.3e5, 1.88e5, "auto")                   # 1.69e5 × 0.5~2 를 카탈로그 한계로
    assert any("static_e: 제안 값이 카탈로그 범위 끝(1% 안)이라" in n for n in p.notes)
    pos = position(1.69e5, 1.3e5, 1.88e5, True)
    assert 0.01 < pos < 0.99
    assert P.apply_plan([p]).autos == ("die.static_e",) and "die.static_e" not in P.apply_plan([p]).bounds
    _saves(p, fam.family_id, cat)
    # 1% 경계: 로그 눈금 기준 안쪽이면 그대로 카탈로그 범위
    assert P.near_edge(1.0e3 * 10 ** 0.995, 1.0e3, 1.0e4, SPECS["static_e"])
    assert not P.near_edge(1.0e3 * 10 ** 0.98, 1.0e3, 1.0e4, SPECS["static_e"])


def test_builtin_si_die_proposal_is_not_on_box_edge():
    cat = _builtin()
    p = P.propose(inp("si_die", names=("si_die",), mode="auto", roles=None), cat, SPECS)
    assert (p.family_id, p.confidence) == ("semiconductor.si_die", "high")
    e = cat.family("semiconductor.si_die").param("static_e")
    assert vals(p)["static_e"][0] == e.typical == e.range[1]                    # typical = range 상한(기본 카탈로그)
    lo, hi, origin = bounds(p)["static_e"]
    assert origin == "auto" and (lo, hi) == (e.limit[0], e.limit[1])
    assert not P.near_edge(e.typical, lo, hi, SPECS["static_e"])
    _saves(p, "semiconductor.si_die", cat)
    for fam in cat.families:                                                     # 모든 기본 family: 저장 검사 통과
        q = P.propose_for(inp(fam.family_id.split(".")[1], mode="plastic_erosion", roles=None), fam.family_id, cat,
                          SPECS)
        _saves(q, fam.family_id, cat)
        for b in q.bounds:
            assert not P.near_edge(vals(q)[b.param][0], b.lower, b.upper, SPECS[b.param]) or b.origin == "auto"


def test_history_prior_wins_when_three_or_more():
    hist = {"static_e": P.HistoryPrior("static_e", 2.3e4, 3, 2.0e4, 2.6e4)}
    p = P.propose_for(inp(), "polymer.syn_emc", LAYERED, SPECS, history=hist)
    s = next(v for v in p.values if v.param == "static_e")
    assert (s.value, s.origin, s.n_history) == (2.3e4, "history", 3)
    assert bounds(p)["static_e"] == (2.0e4, 2.6e4, "history")
    p = P.propose_for(inp(), "polymer.syn_emc", LAYERED, SPECS,
                      history={"static_e": P.HistoryPrior("static_e", 2.3e4, 2)})
    assert vals(p)["static_e"] == (2.2e4, "user")                 # n < 3 → 카탈로그


# ---------------------------------------------------------------- 모드·경화 형식

def test_layer_mode_is_not_changed_and_other_hardening_is_cleared():
    have = {"static_e": 1.1e5, "sigma_y": 200.0, "etan": 1000.0, "hs_sat": 300.0}
    p = P.propose_for(inp("cu_trace", have, "plastic"), "metal.syn_cu", CAT, SPECS)
    assert (p.mode_hint, p.hardening) == ("plastic", "swift")
    assert [v.param for v in p.values] == ["static_e", "swift_k", "swift_e0", "swift_n"]
    assert p.clears == ("sigma_y", "etan", "hs_sat")              # 다른 경화 형식 기준값만, 있는 것만
    assert p.notes == ()
    # 층 모드가 명시되어 권장과 다르면 그 모드에 유효한 값만 + 메모, 층 모드는 그대로(제안에 모드 칸 없음)
    p = P.propose_for(inp("cu_trace", have, "elastic"), "metal.syn_cu", CAT, SPECS)
    assert [v.param for v in p.values] == ["static_e"] and p.clears == ()
    assert p.notes == ("층 모델 탄성 — 카탈로그 권장 탄소성",)
    assert not any(f.name in ("mode", "material_model") for f in dataclasses.fields(P.MaterialProposal))
    p = P.propose_for(inp("emc", {}, "plastic_erosion"), "polymer.syn_emc", CAT, SPECS)
    assert {"sigma_y", "etan"} <= {v.param for v in p.values}
    assert p.notes == ("층 모델 탄소성+EROSION — 카탈로그 권장 탄소성",)
    # 자동 층은 권장 모델을 따른다
    p = P.propose_for(inp("cu_trace", have, "auto"), "metal.syn_cu", CAT, SPECS)
    assert p.clears == ("sigma_y", "etan", "hs_sat") and p.notes == ()


def test_without_model_hint_auto_layer_gets_base_and_existing_params_only():
    p = P.propose_for(inp("plain", {}, "auto"), "polymer.local_plain", LAYERED, SPECS)
    assert [v.param for v in p.values] == ["static_e"] and (p.mode_hint, p.hardening) == ("", "")
    p = P.propose_for(inp("plain", {"sigma_y": 10.0}, "auto"), "polymer.local_plain", LAYERED, SPECS)
    assert [v.param for v in p.values] == ["static_e", "sigma_y"]
    p = P.propose_for(inp("plain", {}, "plastic_erosion"), "polymer.local_plain", LAYERED, SPECS)
    assert [v.param for v in p.values] == ["static_e", "sigma_y", "tens_stress"] and p.clears == ()
    p = P.propose_for(inp("plain", {}, "plastic"), "polymer.local_plain", LAYERED, SPECS)
    assert [v.param for v in p.values] == ["static_e", "sigma_y"]


# ---------------------------------------------------------------- 카드·값 없는 계열·지정됨

def test_raw_card_material_is_classification_only():
    p = P.propose(inp(card=P.CardRef("raw", "card x", "card")), CAT, SPECS)
    assert p.raw_card and p.family_id == "polymer.syn_emc"
    assert (p.values, p.bounds, p.clears) == ((), (), ()) and P.NOTE_RAW_CARD in p.notes
    plan = P.apply_plan([p])
    assert plan.families == {"mold_cap": ("polymer.syn_emc", "user")} and not plan.values and not plan.bounds
    p = P.propose(inp(card=P.CardRef("value", "card y", "plastic")), CAT, SPECS)
    assert p.values and P.NOTE_VALUE_CARD in p.notes


def test_family_without_params_and_assigned_material():
    p = P.propose(inp("glass", roles=None), CAT, SPECS)
    assert p.family_id == "ceramic_glass.syn_glass" and p.values == () and P.NOTE_NO_PARAMS in p.notes
    p = P.propose(inp("x1", names=("X1",), current_family="laminate.syn_sub", current_by="user"), CAT, SPECS)
    assert (p.family_id, p.confidence, p.current_family) == ("laminate.syn_sub", "assigned", "laminate.syn_sub")
    assert {v.param for v in p.values} == {"rho", "static_e"}


# ---------------------------------------------------------------- 적용 계획

def test_low_confidence_needs_explicit_pick():
    i = inp("x1", names=("X1",), roles=frozenset({"interlayer_thick"}))
    p = P.propose(i, CAT, SPECS)
    assert (p.confidence, p.family_id, p.applicable) == ("low", "", False)
    assert p.candidates[0].family_id == "semiconductor.syn_die"
    plan = P.apply_plan([p], remember={"x1"})
    assert plan.families == {} and plan.values == {} and plan.remember == () and plan.skipped == ("x1",)
    # 같은 low 제안에 family만 채워도(고르지 않음) 적용되지 않는다
    assert not dataclasses.replace(p, family_id="semiconductor.syn_die").applicable
    cls = classify(i.names, i.value_map(), i.roles, CAT)
    picked = P.propose_for(i, "semiconductor.syn_die", CAT, SPECS, classification=cls, chosen=True)
    assert picked.confidence == "low" and picked.chosen and picked.applicable
    plan = P.apply_plan([picked], remember={"x1"})
    assert plan.families == {"x1": ("semiconductor.syn_die", "user")} and plan.remember == (
        ("x1", "semiconductor.syn_die"),)
    assert plan.values["x1.static_e"] == 1.3e5 and plan.origins["x1.static_e"] == "catalog"


def test_imported_package_keys_are_never_remembered():
    p = P.propose(inp("emc_mold_cap", names=("emc_mold_cap", "EMC_MOLD_CAP"), imported=True), CAT, SPECS)
    assert p.family_id == "polymer.syn_emc" and p.imported and p.applicable and not p.rememberable
    plan = P.apply_plan([p], remember={"emc_mold_cap"})
    assert plan.families == {"emc_mold_cap": ("polymer.syn_emc", "user")} and plan.remember == ()
    low = P.propose(inp("x1", names=("X1",), roles=frozenset({"interlayer_thick"})), CAT, SPECS)
    assert not low.rememberable                                                 # 고르기 전 low 행도 기억 안 함


def test_apply_plan_keys_and_agent_source_never_remembers():
    p = P.propose(inp(), LAYERED, SPECS)
    plan = P.apply_plan([p], remember={"mold_cap"})
    assert plan.values["mold_cap.static_e"] == 2.2e4 and plan.bounds["mold_cap.static_e"] == (1.5e4, 2.5e4)
    assert plan.origins == {k: "catalog" for k in plan.bounds}
    assert plan.remember == (("mold_cap", "polymer.syn_emc"),)    # 재료 키만(층 이름 "Mold cap"은 아님)
    agent = P.propose_for(inp(), "polymer.syn_emc", LAYERED, SPECS, confidence="high", source="agent", note="합성")
    plan = P.apply_plan([agent], remember={"mold_cap"})
    assert plan.families == {"mold_cap": ("polymer.syn_emc", "agent")} and plan.remember == ()
    with pytest.raises(ValueError):
        P.propose_for(inp(), "polymer.syn_emc", CAT, SPECS, source="llm")


def test_changed_count_and_determinism():
    p = P.propose_for(inp("cu_trace", {"static_e": 1.2e5, "etan": 5.0}, "plastic"), "metal.syn_cu", CAT, SPECS)
    assert P.changed_count(p, {"static_e": 1.2e5, "etan": 5.0}) == 3 + 1     # swift 3개 + etan 지움, E는 같음
    assert P.propose(inp(), LAYERED, SPECS) == P.propose(inp(), LAYERED, SPECS)
