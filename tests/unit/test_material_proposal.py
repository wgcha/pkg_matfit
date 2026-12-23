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
from ap_pkg_matfit.domain.search_bounds import check_bounds, key_bounds, limit_conflict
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
    assert any("참고값표 한계 밖이라 한계 끝 60000" in n for n in p.notes)
    assert bounds(p)["static_e"][2] == "auto"                                 # 이력 범위가 한계 밖 → 자동 규칙
    _saves(p, "polymer.syn_emc", CAT)


def test_initial_on_range_edge_uses_auto_rule_around_it():
    fam = dataclasses.replace(CAT.family("semiconductor.syn_die"), params=(
        ParamEntry("static_e", 1.69e5, (1.3e5, 1.69e5), (1.3e5, 1.88e5), ("source", "source"), ("syn_a",)),))
    cat = dataclasses.replace(CAT, families=tuple(fam if f.family_id == fam.family_id else f for f in CAT.families))
    p = P.propose_for(inp("die", mode="auto"), fam.family_id, cat, SPECS, confidence="high")
    assert bounds(p)["static_e"] == (1.3e5, 1.88e5, "auto")                   # 1.69e5 × 0.5~2 를 카탈로그 한계로
    assert any("static_e: 제안 값이 참고값표 범위 끝(1% 안)이라" in n for n in p.notes)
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


# ---------------------------------------------------------------- K2 재검증: 뒤집힌 유효 한계(사용자 한계 vs 카탈로그 한계)

@pytest.mark.parametrize("fam_id", ["polymer.syn_emc", "semiconductor.syn_die"])
def test_flipped_effective_limit_holds_value_and_range(fam_id):
    """사용자 상한만 3000이면 쪽별 병합(사용자 쪽이 이김) 유효 한계 = [카탈로그 하한 ~ 3000] → 뒤집힘: 그 파라미터는 값·범위를
    제안하지 않고(지금 값 유지) 원인을 메모한다. 예전엔 사용자 한계만으로 맞춘 값 3000 + 자동 규칙 [1500, 6000](사용자
    상한 밖)을 냈다."""
    lim = {"static_e": (None, 3000.0)}
    p = P.propose_for(inp(values={"static_e": 2500.0}, mode="auto"), fam_id, CAT, SPECS, limits=lim)
    e = CAT.family(fam_id).param("static_e")
    cat_lo = e.limit[0]
    assert p.held == ("static_e",) and "static_e" not in vals(p) and "static_e" not in bounds(p)
    note = next(n for n in p.notes if n.startswith("static_e:"))
    assert f"[{cat_lo:g} ~ 3000]가 뒤집혔습니다" in note and "지금 값을 둡니다" in note
    # 원인은 표·저장·컴파일 오류와 같은 K1 문구(search_bounds.limit_conflict, 카탈로그 한계 출처 id 포함)
    src = ", ".join(e.limit_src or e.src)
    assert note.endswith(limit_conflict((cat_lo, 3000.0), ("catalog", "user"), src))
    assert f"사용자 상한 3000이 참고값표 하한 {cat_lo:g}({src})보다 낮음 → 반대쪽 한계도 직접 넣거나" in note
    assert check_bounds("", SPECS["static_e"], key_bounds(SPECS["static_e"], 2500.0, None, lim["static_e"], e.limit),
                        src) == [f": {limit_conflict((cat_lo, 3000.0), ('catalog', 'user'), src)}"]
    assert vals(p)["rho"][0] > 0                                             # 다른 파라미터는 그대로 제안
    for b in p.bounds:                                                       # 낸 범위는 모두 사용자 한계 안
        lo_u, hi_u = lim.get(b.param, (None, None))
        assert (lo_u is None or b.lower >= lo_u) and (hi_u is None or b.upper <= hi_u)
    plan = P.apply_plan([p])
    assert not any(k.endswith(".static_e") for k in (*plan.values, *plan.bounds, *plan.autos, *plan.clears))
    if fam_id == "polymer.syn_emc":                                          # 비 항목은 지금 대상 값(2500) 기준
        assert vals(p)["dynamic_e"][0] == pytest.approx(1.2 * 2500.0)


def test_user_limit_itself_flipped_or_outside_model_is_held():
    p = P.propose_for(inp(), "polymer.syn_emc", CAT, SPECS, limits={"static_e": (3000.0, 1000.0)})
    assert p.held == ("static_e",) and any("사용자 절대 한계 [3000 ~ 1000]가 뒤집혀" in n for n in p.notes)
    hi = SPECS["static_e"].upper
    p = P.propose_for(inp(), "polymer.syn_emc", CAT, SPECS, limits={"static_e": (hi * 2, hi * 4)})
    assert p.held == ("static_e",) and any("모델 한계" in n and "겹치지 않아" in n for n in p.notes)


@pytest.mark.parametrize("user", [None, (None, 1.8e4), (2.4e4, None), (1.0e3, None), (None, 9.0e4), (1.0e3, 9.0e4),
                                  (6.0e3, 1.0e4)])
def test_effective_limit_matches_side_merge_of_table(user):
    """제안 값의 유효 한계 = 표·컴파일러(`key_bounds`)의 hard 한계(쪽마다 사용자 한계가 이긴다, `merge_limit`)."""
    spec = SPECS["static_e"]
    cat = CAT.family("polymer.syn_emc").param("static_e").limit
    win = P._effective(spec, user, cat)
    kb = key_bounds(spec, 2.0e4, None, user, cat)
    assert win is not None and (win.lo, win.hi) == (kb.hard_lower, kb.hard_upper)
    # 사용자 하한만 카탈로그 하한보다 낮으면 사용자 쪽이 이긴다(예전 교집합은 카탈로그 하한)
    if user == (1.0e3, None):
        assert win.lo == 1.0e3 and win.names == ("사용자 절대 한계", "참고값표 한계")


def test_history_below_catalog_lower_kept_when_user_lower_wins():
    """사용자 하한(1000)이 카탈로그 하한(5000)을 대신하면 이력 중앙값 3000은 맞추지 않는다(표가 받는 값)."""
    hist = {"static_e": P.HistoryPrior("static_e", 3.0e3, 5)}
    lim = {"static_e": (1.0e3, None)}
    p = P.propose_for(inp(), "polymer.syn_emc", CAT, SPECS, history=hist, limits=lim)
    assert vals(p)["static_e"] == (3.0e3, "history") and not any("맞췄습니다" in n for n in p.notes)
    _saves(p, "polymer.syn_emc", CAT, lim)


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
    assert p.notes == ("층 모델 탄성 — 참고값표 권장 탄소성",)
    assert not any(f.name in ("mode", "material_model") for f in dataclasses.fields(P.MaterialProposal))
    p = P.propose_for(inp("emc", {}, "plastic_erosion"), "polymer.syn_emc", CAT, SPECS)
    assert {"sigma_y", "etan"} <= {v.param for v in p.values}
    assert p.notes == ("층 모델 탄소성+파단(요소 삭제) — 참고값표 권장 탄소성",)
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


def test_remember_default_only_high_exact_top_family():
    """K2 재검증 1(c): "이 이름 기억" 기본 켬 = 기억할 수 있고 high이면서 적용할 family가 1위이고 정확 별칭(또는 기억한
    이름) 일치. 접두·유사·짧은 별칭·이름 없음·low에서 고름·1위가 아닌 family·이미 분류됨은 끈다."""
    def prop(name, **kw):
        return P.propose(inp(name, names=(name,), roles=None, **kw), CAT, SPECS, {"x_7": "polymer.syn_emc"})
    assert prop("mold_cap").remember_default and prop("x_7").remember_default
    for name in ("molds", "substrat", "da1", "die_attachment"):
        q = prop(name)
        assert q.rememberable and q.confidence == "medium" and not q.remember_default, name
    low = P.propose(inp("x1", names=("X1",), roles=frozenset({"interlayer_thick"})), CAT, SPECS)
    i = inp("x1", names=("X1",), roles=frozenset({"interlayer_thick"}))
    picked = P.propose_for(i, "semiconductor.syn_die", CAT, SPECS, chosen=True,
                           classification=classify(i.names, i.value_map(), i.roles, CAT))
    assert not low.remember_default and picked.rememberable and not picked.remember_default
    i = inp("mold_cap", names=("mold_cap",))
    other = P.propose_for(i, "laminate.syn_sub", CAT, SPECS, chosen=True,
                          classification=classify(i.names, i.value_map(), i.roles, CAT))
    assert other.confidence == "high" and other.rememberable and not other.remember_default
    assigned = prop("mold_cap", current_family="polymer.syn_emc")
    assert assigned.confidence == "assigned" and not assigned.remember_default
    imported = prop("mold_cap", imported=True)
    assert imported.confidence == "high" and not imported.remember_default


@pytest.mark.parametrize("name, family, conf, needle", [
    ("SiC_die", "semiconductor.si_die", "medium", "재료 토큰이 '실리콘 다이' 재료 종류와 다름: 이름에 이 재료 종류로 보지 않는 재료 이름(si_c)"),
    ("si3n4_die", "semiconductor.si_die", "medium", "재료 이름(si_3_n_4)"),
    ("muf", "polymer.emc", "medium", ("경계 이름: '언더필' 재료 종류가 뺀 이름(not_aliases) muf(기본 참고값표) 안에서 "
                                      "'몰드 수지(EMC)' 재료 종류 다른 이름 muf(기본 참고값표)가 맞았습니다")),
    ("die_att", "", "low", ("이름 겹침: 이름이 다른 이름 die에도, 더 긴 다른 이름 die_attach의 앞부분에도 맞아 '다이 접착재"
                            "(DAF·페이스트)'·'실리콘 다이' 두 재료 종류가 모두 후보입니다")),
    # K2 최종 검증 잔여: 수식 토큰 — 실리콘 다이로 보지 않은 이유(low도), 다이 접착으로 읽음(상한 medium)
    ("silicon_gel", "", "low", ("수식 토큰: 이름에서 다른 이름 silicon 옆에 수식 토큰 gel이(가) 붙어 '실리콘 다이' 재료 종류로 보지 "
                                "않습니다(수식 토큰 규칙: 기본 참고값표) — 맞는 재료 종류가 참고값표에 없으면")),
    ("chip_cap", "", "low", "수식 토큰: 이름에서 다른 이름 chip 옆에 수식 토큰 cap이(가) 붙어 '실리콘 다이' 재료 종류로 보지 않습니다"),
    ("die_epoxy", "polymer.die_attach", "medium", ("수식 토큰: 이름에서 다른 이름 die 옆에 수식 토큰 epoxy이(가) 붙어 '실리콘 "
                                                   "다이' 재료 종류로 보지 않습니다 — '다이 접착재(DAF·페이스트)' 재료 종류로 "
                                                   "읽었습니다")),
    # K2 마지막 검증: 옆 낱말 규칙(silicone 오타 가능), 한글 수식 토큰, 복수형
    ("silicon_emcs", "semiconductor.si_die", "medium", ("모르는 옆 낱말: 이름에서 '실리콘 다이' 재료 종류 다른 이름 silicon 옆에 "
                                                        "위치·번호·순서가 아닌 낱말이 붙어 철자가 비슷한 다른 재료(예: silicon "
                                                        "↔ silicone)일 수 있습니다(옆 낱말 규칙: 기본 참고값표) — '실리콘 "
                                                        "다이' 재료 종류로 두지만 일치 정도는 보통이고 '이 이름을 이 재료 종류로 기억'은 기본으로 "
                                                        "끕니다")),
    ("si_encapsulant", "polymer.emc", "medium", "모르는 옆 낱말: 이름에서 '실리콘 다이' 재료 종류 다른 이름 si 옆에"),
    ("silicon_encap", "", "low", "수식 토큰: 이름에서 다른 이름 silicon 옆에 수식 토큰 encap이(가) 붙어 '실리콘 다이' 재료 종류로 보지"),
    ("다이 에폭시", "polymer.die_attach", "medium", "수식 토큰: 이름에서 다른 이름 다이 옆에 수식 토큰 에폭시이(가) 붙어"),
    ("die_epoxies", "polymer.die_attach", "medium", "'다이 접착재(DAF·페이스트)' 재료 종류로 읽었습니다"),
])
def test_name_caution_notes_and_remember_off(name, family, conf, needle):
    """K2 최종 검증: 이름 확인 필요(재료 토큰 다름·경계 이름·이름 겹침)는 확신도 상한 medium, 메모 맨 앞, 기억 기본 끔."""
    cat = _builtin()
    p = P.propose(inp(name, names=(name,), roles=None, mode="auto"), cat, SPECS)
    assert (p.family_id, p.confidence) == (family, conf)
    assert p.notes and needle in p.notes[0], p.notes
    assert not p.remember_default
    # 이미 분류된 재료(지정됨)는 이름 메모를 내지 않는다
    if family:
        q = P.propose(inp(name, names=(name,), roles=None, mode="auto", current_family=family), cat, SPECS)
        assert q.confidence == "assigned" and not any("재료 토큰" in n or "경계" in n for n in q.notes)


def test_low_row_picked_as_dropped_family_keeps_modifier_note():
    """silicon_gel(low)에서 사람이 실리콘 다이를 직접 골라도 수식 토큰 메모가 남는다(확인 요청). 메모는 최종 결과대로 —
    고른 계열이 버린 계열이면 "보지 않습니다"가 아니라 그 이름을 근거로 쓰지 않았고 고른 계열이라고 적는다."""
    cat = _builtin()
    i = inp("silicon_gel", names=("silicon_gel",), roles=None, mode="auto")
    cls = classify(i.names, i.value_map(), i.roles, cat)
    p = P.propose_for(i, "semiconductor.si_die", cat, SPECS, classification=cls, chosen=True)
    assert p.applicable and not p.remember_default
    assert p.notes[0] == ("수식 토큰: 이름에서 다른 이름 silicon 옆에 수식 토큰 gel이(가) 붙어 그 이름은 '실리콘 다이' 재료 종류 근거로 "
                          "쓰지 않았습니다(수식 토큰 규칙: 기본 참고값표) — '실리콘 다이' 재료 종류는 자동으로 정한 결과가 아니라 고른 "
                          "재료 종류입니다 — 일치 정도는 낮음이고 '이 이름을 이 재료 종류로 기억'은 기본으로 끕니다. 재료 종류를 확인하세요"), p.notes


SI = "semiconductor.si_die"
SI_VALUES = {"static_e": 1.6e5, "rho": 2.329e-9}


def test_name_notes_follow_final_result():
    """K2 마지막 검증: 메모는 최종 결과(계열·확신도·기억 기본값)에서 만든다. 재현 1 — 층 이름 chip을 실리콘 다이로 기억해 두고
    재료 키 die_epoxy: 실리콘 다이 high·기억 켬, 메모도 그대로(예전: "보지 않습니다 … '이 이름 기억'은 기본으로 끕니다").
    재현 2 — die_epoxy + 실리콘 값: 실리콘 다이 medium, 메모 "값·위치 근거로 정했습니다"(예전: "실리콘 다이로 보지
    않습니다")."""
    cat = _builtin()
    p = P.propose(inp("die_epoxy", names=("die_epoxy", "chip"), roles=None, mode="auto"), cat, SPECS, {"chip": SI})
    assert (p.family_id, p.confidence, p.remember_default) == (SI, "high", True)
    assert p.notes[0] == ("수식 토큰: 이름에서 다른 이름 die 옆에 수식 토큰 epoxy이(가) 붙어 그 이름은 '실리콘 다이' 재료 종류 근거로 "
                          "쓰지 않았습니다(수식 토큰 규칙: 기본 참고값표) — '실리콘 다이' 재료 종류는 기억한 이름으로 정했습니다 "
                          "— 일치 정도는 높음이고 '이 이름을 이 재료 종류로 기억'은 기본으로 켭니다. 재료 종류를 확인하세요"), p.notes
    p = P.propose(inp("die_epoxy", SI_VALUES, names=("die_epoxy",), roles=frozenset({"interlayer_thick"}), mode="auto"),
                  cat, SPECS)
    assert (p.family_id, p.confidence, p.remember_default) == (SI, "medium", False)
    assert p.notes[0] == ("수식 토큰: 이름에서 다른 이름 die 옆에 수식 토큰 epoxy이(가) 붙어 그 이름은 '실리콘 다이' 재료 종류 근거로 "
                          "쓰지 않았습니다(수식 토큰 규칙: 기본 참고값표) — '실리콘 다이' 재료 종류는 값·위치 근거로 정했습니다 "
                          "— 일치 정도는 보통이고 '이 이름을 이 재료 종류로 기억'은 기본으로 끕니다. 재료 종류를 확인하세요"), p.notes
    # 버린 계열이 같은 이름의 남은 일치로 최종 계열이 되면 그 별칭을 적는다(재료 이름 자체는 적지 않음)
    p = P.propose(inp("silicon_encap", names=("silicon_encap", "die"), roles=None, mode="auto"), cat, SPECS)
    assert (p.family_id, p.confidence) == (SI, "medium")
    assert "'실리콘 다이' 재료 종류는 남은 이름 근거(다른 이름 die)로 정했습니다 — 일치 정도는 보통이고" in p.notes[0], p.notes
    # 사람이 직접 고른 계열(분류 결과 아님)
    cls = classify(("die_epoxy",), {}, None, cat)
    p = P.propose_for(inp("die_epoxy", names=("die_epoxy",), roles=None, mode="auto"), SI, cat, SPECS,
                      classification=cls, confidence="medium", chosen=True)
    assert "'실리콘 다이' 재료 종류는 자동으로 정한 결과가 아니라 고른 재료 종류입니다 — 일치 정도는 보통이고" in p.notes[0], p.notes


@pytest.mark.parametrize("names, values, roles, remembered", [
    (("die_epoxy", "chip"), {}, None, {"chip": SI}), (("die_epoxy",), SI_VALUES, frozenset({"interlayer_thick"}), {}),
    (("die_epoxy",), {}, None, {}), (("die_epoxy", "chip"), {}, frozenset({"interlayer_thick"}), {}),
    (("silicon_gel",), SI_VALUES, frozenset({"interlayer_thick"}), {}), (("silicon_gel",), {}, None, {"chip": SI}),
    (("silicon_emcs",), {}, None, {}), (("silicon_emcs",), SI_VALUES, None, {}), (("silicon_emcs", "die"), {}, None, {}),
    (("silicon_emcs", "chip"), {}, None, {"chip": SI}), (("si_encapsulant",), {}, None, {}),
    (("emc_chip_cap",), {}, None, {}), (("SiC_die",), SI_VALUES, None, {}), (("muf",), {}, None, {}),
    (("die_att",), {"static_e": 3.0e3}, frozenset({"interlayer_thin"}), {}), (("silicon_encap", "die"), {}, None, {}),
    (("다이 에폭시", "chip"), {}, None, {"chip": SI}), (("silicon_emc",), {}, None, {}),
])
def test_name_note_tail_matches_confidence_and_remember_default(names, values, roles, remembered):
    """이름 메모의 확신도·"이 이름 기억" 문구는 제안의 확신도·기억 기본값과 같다. 버린 계열이 최종 계열이면 "그 계열로 보지
    않습니다"라고 쓰지 않는다. 옆 낱말(입력)은 메모에 넣지 않는다."""
    cat = _builtin()
    p = P.propose(inp(names[0], values, names=names, roles=roles, mode="auto"), cat, SPECS, remembered)
    cls = classify(names, values, roles, cat, remembered)
    named = [n for n in p.notes if n.startswith(("수식 토큰", "모르는 옆 낱말", "재료 토큰", "경계 이름", "이름 겹침"))]
    assert named, p.notes
    for n in named:
        if "일치 정도는" in n:
            assert f"일치 정도는 {P.CONFIDENCE_KO[p.confidence]}이고" in n, (n, p.confidence)
            assert ("기본으로 켭니다" in n) == p.remember_default, (n, p.remember_default)
        for m in cls.modified:
            if p.family_id == m.family_id:
                assert f"'{cat.family(m.family_id).label_ko}' 재료 종류로 보지 않습니다" not in n, n
        assert "emcs" not in n and "encap " not in n


def test_overlap_note_names_partner_outside_top_three():
    """이름 겹침 상대 계열이 후보 3위 밖이어도 메모에 이름이 나온다(예전: 상대 이름 없이 "두 계열이 모두 후보")."""
    cat = _builtin()
    cls = classify(["die_att", "emc", "pcb", "solder"], {}, None, cat)
    assert "polymer.die_attach" not in {c.family_id for c in cls.candidates}
    assert "semiconductor.si_die" not in {c.family_id for c in cls.candidates}
    notes = P.name_notes(cls, "polymer.die_attach", cat)
    assert notes[0].startswith("이름 겹침: 이름이 다른 이름 die에도, 더 긴 다른 이름 die_attach의 앞부분에도 맞아 '다이 접착재"
                               "(DAF·페이스트)'·'실리콘 다이' 두 재료 종류가 모두 후보입니다"), notes


def test_boundary_note_names_layers_of_team_alias_and_builtin_not_alias():
    """팀 로컬 family 별칭이 기본 카탈로그 not_aliases 구간 안이면 경계 이름(상한 medium, 계약 문구대로) — 메모에 별칭과
    not_alias의 출처 층을 밝힌다."""
    from ap_pkg_matfit.domain.knowledge import catalog as C
    from tests.unit.test_knowledge_catalog import builtin_dict
    from tests.unit.test_name_matching import TESTS
    team = {"schema": 1, "units": "ton-mm-s", "families": {"polymer.team_silicone": {
        "label_ko": "팀 실리콘 고무", "aliases": ["silicone", "silicone_gel"]}}}
    pl_b, _ = C.parse_layer(builtin_dict(), "builtin", SPECS, TESTS)
    pl_t, issues = C.parse_layer(team, "team", SPECS, TESTS)
    assert pl_t is not None, issues
    cat, issues = C.merge([pl_b, pl_t], SPECS)
    assert not issues, issues
    p = P.propose(inp("silicone", names=("silicone",), roles=None, mode="auto"), cat, SPECS)
    assert (p.family_id, p.confidence) == ("polymer.team_silicone", "medium")
    assert p.notes[0].startswith("경계 이름: '실리콘 다이' 재료 종류가 뺀 이름(not_aliases) silicone(기본 참고값표) 안에서 "
                                 "'팀 실리콘 고무' 재료 종류 다른 이름 silicone(팀 참고값표)가 맞았습니다"), p.notes


def test_die_with_short_fragment_is_si_die_high_and_remembered_by_default():
    """K2 최종 검증 회귀: die_a(관계없는 조각)는 Si 다이 high·기억 켬 — 다이 접착 E(5256)를 제안하지 않는다."""
    cat = _builtin()
    for name in ("die_a", "DIE_A_TOP", "top_die_a"):
        p = P.propose(inp(name.lower(), names=(name,), roles=None, mode="auto"), cat, SPECS)
        assert (p.family_id, p.confidence) == ("semiconductor.si_die", "high") and p.remember_default, name
        assert {v.param: v.value for v in p.values}["static_e"] == 169000.0
        assert not any("이름" in n for n in p.notes)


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
