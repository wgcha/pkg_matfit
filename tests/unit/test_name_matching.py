"""단계 22 K2 이름 매칭(§6.2~§6.5): 정규화, 이름 점수(정확·짧은·유사 0.85 경계·접두·기억한 이름), 가장 긴 정확 일치·
`not_aliases`, 값·위치 근거, 확신도(초안 6개 예), 동점 사전순, 후보 ≤ 3, 같은 입력 같은 출력. 카탈로그·값은 합성
(기본 카탈로그 이름 시험만 저장소 builtin)."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.domain.knowledge import catalog as C
from ap_pkg_matfit.domain.knowledge import matching as M
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion

SPECS = {s.name: s for s in PlasticErosion().parameters()}
TESTS = TEST_KINDS.ids()


def _p(typical, rng, lim, **kw):
    d = {"typical": typical, "range": list(rng), "limit": list(lim), "limit_basis": "source", "src": ["syn_a"]}
    d.update(kw)
    return d


def syn_builtin() -> dict:
    """합성 기본 층: 몰드·기판·다이 접착·다이·금속(Swift 권장)·유리(값 없음). 값은 모두 합성."""
    return {
        "schema": 1, "units": "ton-mm-s", "temperature": "room", "model": "plastic_erosion@1",
        "groups": {g: {"label_ko": g} for g in C.GROUPS},
        "sources": {"syn_a": {"kind": "paper", "title": "합성 출처 A"}},
        "families": {
            "polymer.syn_emc": {
                "label_ko": "합성 몰드", "aliases": ["emc", "mold", "mold_cap", "몰드"],
                "signature": {"params": ["static_e", "rho"], "stack_role": ["top_cover"]},
                "models": [{"mode": "plastic", "hardening": "bilinear", "tests": ["bending.3point@1"]}],
                "params": {
                    "rho": _p(2.0e-9, (1.9e-9, 2.1e-9), (1.5e-9, 2.5e-9)),
                    "nu": _p(0.3, (0.28, 0.32), (0.2, 0.49)),
                    "static_e": _p(2.0e4, (1.5e4, 2.5e4), (5.0e3, 6.0e4)),
                    "sigma_y": _p(80.0, (60.0, 100.0), (20.0, 300.0)),
                    "etan": _p(500.0, (300.0, 800.0), (1.0, 3000.0)),
                    "dynamic_e": _p(1.2, (1.0, 30.0), (0.9, 40.0), ratio_to="static_e"),
                },
            },
            "laminate.syn_sub": {
                "label_ko": "합성 기판", "aliases": ["sub", "substrate", "core", "pcb"],
                "signature": {"params": ["static_e", "rho"], "stack_role": ["bottom"]},
                "params": {"rho": _p(1.9e-9, (1.8e-9, 2.0e-9), (1.0e-9, 3.0e-9)),
                           "static_e": _p(2.6e4, (2.2e4, 3.0e4), (1.0e4, 6.0e4))},
            },
            "polymer.syn_da": {
                "label_ko": "합성 다이 접착", "aliases": ["da", "daf", "die_attach"],
                "signature": {"params": ["static_e"], "stack_role": ["interlayer_thin"]},
                "params": {"static_e": _p(3.0e3, (1.0e3, 6.0e3), (5.0e2, 1.2e4))},
            },
            "semiconductor.syn_die": {
                "label_ko": "합성 다이", "aliases": ["die", "si", "silicon"],
                "signature": {"params": ["static_e", "rho"], "stack_role": ["interlayer_thick"]},
                "params": {"rho": _p(2.33e-9, (2.32e-9, 2.34e-9), (2.2e-9, 2.5e-9)),
                           "static_e": _p(1.3e5, (1.1e5, 1.7e5), (5.0e4, 2.0e5))},
            },
            "metal.syn_cu": {
                "label_ko": "합성 금속", "aliases": ["cu", "copper"],
                "signature": {"params": ["static_e"], "stack_role": ["interlayer_thin"]},
                "models": [{"mode": "plastic", "hardening": "swift"}],
                "params": {"static_e": _p(1.2e5, (1.0e5, 1.4e5), (6.0e4, 2.0e5)),
                           "swift_k": _p(500.0, (400.0, 600.0), (100.0, 2000.0)),
                           "swift_e0": _p(0.01, (0.005, 0.02), (1.0e-4, 0.5)),
                           "swift_n": _p(0.3, (0.2, 0.4), (0.05, 0.9))},
            },
            "ceramic_glass.syn_glass": {"label_ko": "합성 유리", "aliases": ["glass"]},
        },
    }


def syn_catalog(*local: tuple[dict, str]) -> C.Catalog:
    parsed = []
    for d, layer in ((syn_builtin(), "builtin"), *local):
        pl, issues = C.parse_layer(d, layer, SPECS, TESTS)
        assert pl is not None, issues
        parsed.append(pl)
    cat, issues = C.merge(parsed, SPECS)
    assert not issues, issues
    return cat


CAT = syn_catalog()
EMC_VALUES = {"static_e": 2.0e4, "rho": 2.05e-9}


# ---------------------------------------------------------------- 정규화(§6.2)

@pytest.mark.parametrize("text, tokens", [
    ("L1_EMC_A1", ("emc", "a", "1")),
    ("ＭＯＬＤ cap", ("mold", "cap")),            # NFKC 전각
    ("몰드_수지", ("몰드", "수지")),                 # 한글
    ("몰드2", ("몰드", "2")),                       # 한글·숫자 분리
    ("layer3-Die", ("die",)),                      # 층 접두 제거
    ("ly12 SUB_core", ("sub", "core")),
    ("SAC305", ("sac", "305")),                    # 글자·숫자 덩어리
    ("MAT_7", ("mat", "7")),
    ("l1", ()),
])
def test_normalize(text, tokens):
    assert C.normalize_name(text) == tokens


def test_name_groups_are_contiguous_up_to_three():
    assert M.name_groups(("a", "b", "c", "d")) == ("a_b_c", "b_c_d", "a_b", "b_c", "c_d", "a", "b", "c", "d")
    assert M.name_groups(()) == ()


# ---------------------------------------------------------------- 이름 점수(§6.3)

def test_exact_short_and_three_letter_alias_rules():
    assert M.alias_score("emc", "emc") == (2.0, "exact")
    assert M.alias_score("da", "da") == (1.5, "short")
    assert M.alias_score("emd", "emc") == (0.0, "")          # 3자 별칭: 유사 일치 없음
    assert M.similarity("emcc", "emc") >= 0.85
    assert M.alias_score("emcc", "emc") == (0.0, "")         # 비슷해도 3자 별칭이면 없음


def test_similar_threshold_boundary():
    alias = "abcdefghijklmnopqrst"                              # 20자
    at = "abcdefghijklmnopqxyz"                                 # 17자 일치 → 34/40 = 0.85
    below = "abcdefghijklmnxyz"                                 # 16자 별칭과 14자 일치 → 28/33 ≈ 0.8485
    assert M.similarity(at, alias) == 0.85
    assert M.alias_score(at, alias) == pytest.approx((1.6 * 0.85, "similar"))
    alias16 = "abcdefghijklmnop"
    assert 0.848 < M.similarity(below, alias16) < 0.85
    assert M.alias_score(below, alias16) == (0.0, "")


def test_prefix_rule():
    assert M.similarity("substr", "substrate") < 0.85
    assert M.alias_score("substr", "substrate") == pytest.approx((1.6 * 0.9, "prefix"))
    assert M.alias_score("subs", "substrate") == pytest.approx((1.44, "prefix"))   # 짧은 쪽 4자
    assert M.alias_score("sub", "substrate") == (0.0, "")                          # 짧은 쪽 3자: 없음
    hits = M.name_scores(["SUBSTR_x"], CAT)
    assert hits["laminate.syn_sub"].kind == "prefix" and hits["laminate.syn_sub"].alias == "substrate"


def test_name_score_takes_max_over_names_and_aliases():
    hits = M.name_scores(["mat9", "Mold_Cap"], CAT)
    assert hits["polymer.syn_emc"].score == 2.0
    assert hits["polymer.syn_emc"].kind == "exact"
    assert set(hits) == {"polymer.syn_emc"}


def test_remembered_name_is_high():
    remembered = {"x_1": "semiconductor.syn_die", "zz": "polymer.missing"}
    c = M.classify(["X1"], {}, {"interlayer_thick"}, CAT, remembered)
    assert (c.family_id, c.confidence) == ("semiconductor.syn_die", "high")
    assert c.candidates[0].name_kind == "remembered" and c.candidates[0].name_score == 2.5
    # 이름 일부만 같으면 기억한 이름이 아니다, 카탈로그에 없는 family는 무시
    assert M.name_scores(["X1_top"], CAT, remembered) == {}
    assert M.name_scores(["zz"], CAT, remembered) == {}


# ---------------------------------------------------------------- 가장 긴 정확 일치·not_aliases(K2 검증 수정)

def test_longest_exact_alias_wins_over_shorter_alias_inside():
    for name in ("die_attach", "L2_DIE_ATTACH", "die attach film"):
        c = M.classify([name], {}, None, CAT)
        assert (c.family_id, c.confidence) == ("polymer.syn_da", "high"), name
        assert [x.family_id for x in c.candidates] == ["polymer.syn_da"]       # 안쪽 die(다이)는 후보도 아님
    # 겹치지 않는 두 정확 일치는 그대로 모호(low), 따로 쓴 die는 다이
    assert M.classify(["die_daf"], {}, None, CAT).confidence == "low"
    assert M.classify(["die_top"], {}, None, CAT).family_id == "semiconductor.syn_die"
    # 기억한 이름(이름 전체)도 가장 긴 정확 일치: 안쪽 별칭은 점수가 되지 않는다
    hits = M.name_scores(["mold_die"], CAT, {"mold_die": "polymer.syn_da"})
    assert set(hits) == {"polymer.syn_da"} and hits["polymer.syn_da"].kind == "remembered"


def test_prefix_inside_exact_span_does_not_count():
    # 접두 일치 구간 = 별칭 글자가 걸친 토큰까지: solder_resist 묶음 앞의 solder(금속 솔더 별칭)는 토큰 0 →
    # 더 긴 정확 일치(solder_resist) 안이라 점수가 되지 않는다. 정확 일치 묶음 안의 유사·접두 일치도 마찬가지
    cat = _builtin()
    assert set(M.name_scores(["solder_resist"], cat)) == {"polymer.solder_resist"}
    assert set(M.name_scores(["solder_ball"], cat)) == {"metal.solder"}      # solder 토큰은 금속 솔더 정확 일치
    assert M.name_scores(["SUBSTR_x"], CAT)["laminate.syn_sub"].kind == "prefix"   # 정확 일치가 없으면 그대로


def test_not_aliases_block_matches_inside_that_name():
    d = syn_builtin()
    d["families"]["semiconductor.syn_die"]["not_aliases"] = ["silicone", "si_3_n_4"]
    pl, issues = C.parse_layer(d, "builtin", SPECS, TESTS)
    assert pl is not None, issues
    cat, issues = C.merge([pl], SPECS)
    assert not issues
    assert cat.family("semiconductor.syn_die").not_aliases == ("silicone", "si_3_n_4")
    for name in ("silicone", "Silicone_gel", "Si3N4", "si3n4_layer"):
        assert "semiconductor.syn_die" not in M.name_scores([name], cat), name
    assert M.classify(["silicone"], {}, None, CAT).family_id == "semiconductor.syn_die"   # 목록 없으면 비슷한 이름
    assert M.name_scores(["si3n4_die"], cat)["semiconductor.syn_die"].alias == "die"       # 목록 밖 일치는 그대로
    assert M.name_scores(["silicon"], cat)["semiconductor.syn_die"].kind == "exact"
    assert C.exact_alias(cat, {}, ["Si3N4"]) is None and C.exact_alias(CAT, {}, ["Si3N4"]) == "semiconductor.syn_die"
    # 지문: 빈 not_aliases는 지문에 들지 않는다(목록이 있으면 바뀐다)
    assert cat.fingerprint != CAT.fingerprint
    assert syn_catalog().fingerprint == CAT.fingerprint


@pytest.mark.parametrize("bad, needle", [(["Silicone"], "not_aliases"), (["s"], "not_aliases"),
                                         (["silicon"], "함께")])
def test_not_aliases_must_be_normalized_and_distinct_from_aliases(bad, needle):
    d = syn_builtin()
    d["families"]["semiconductor.syn_die"]["not_aliases"] = bad
    pl, issues = C.parse_layer(d, "builtin", SPECS, TESTS)
    assert pl is None and any(needle in i.message for i in issues), [i.message for i in issues]


def _builtin() -> C.Catalog:
    from tests.unit.test_knowledge_catalog import builtin_dict
    pl, issues = C.parse_layer(builtin_dict(), "builtin", SPECS, TESTS)
    assert pl is not None, issues
    cat, issues = C.merge([pl], SPECS)
    assert not issues
    return cat


@pytest.mark.parametrize("name, roles, family, confidence", [
    ("die_attach", None, "polymer.die_attach", "high"),
    ("DIE-ATTACH film", None, "polymer.die_attach", "high"),
    ("solder_resist", None, "polymer.solder_resist", "high"),
    ("solder mask", None, "polymer.solder_resist", "high"),
    ("molding_compound", None, "polymer.emc", "high"),
    ("epoxy molding compound", None, "polymer.emc", "high"),
    ("DA1", None, "polymer.die_attach", "medium"),                 # 짧은 별칭 da(정확만, 상한 보통)
    ("DA1", {"interlayer_thin"}, "polymer.die_attach", "medium"),
    ("DAF", None, "polymer.die_attach", "high"),
    ("solder_ball", None, "metal.solder", "high"),
])
def test_builtin_catalog_names(name, roles, family, confidence):
    c = M.classify([name], {}, roles, _builtin())
    assert (c.family_id, c.confidence) == (family, confidence), c.candidates


@pytest.mark.parametrize("name", ["compound_semiconductor", "compound", "silicone", "Silicone gel", "Si3N4", "SiO2",
                                  "silicon_nitride"])
def test_builtin_catalog_false_friends(name):
    cat = _builtin()
    c = M.classify([name], {}, None, cat)
    assert not (c.family_id == "polymer.emc" and c.confidence == "high"), c.candidates
    assert "semiconductor.si_die" not in M.name_scores([name], cat), name
    assert "compound" not in cat.family("polymer.emc").aliases


# ---------------------------------------------------------------- K2 재검증: 이름 변형 오매칭

def test_longer_alias_prefix_beats_shorter_exact_alias_inside():
    """더 긴 별칭이 앞부분 관계(접두·점수는 유사여도)로 일치하면 그 안쪽의 더 짧은 별칭 정확 일치는 점수가 되지 않는다."""
    for name in ("die_attachment", "die_attaching", "Die-Attachments", "DIE ATTACHES", "die_att"):
        hits = M.name_scores([name], CAT)
        assert set(hits) == {"polymer.syn_da"}, (name, hits)
        c = M.classify([name], {}, None, CAT)
        assert (c.family_id, c.confidence) == ("polymer.syn_da", "medium"), (name, c.candidates)
        assert c.candidates[0].name_kind in ("prefix", "similar")
    # 별칭 전체가 따로 있으면(die 토큰 + 다른 토큰) 그대로 다이, 3자 이하 묶음은 앞부분 관계가 아니다
    assert M.classify(["die_top"], {}, None, CAT).family_id == "semiconductor.syn_die"
    assert M.classify(["die"], {}, None, CAT).confidence == "high"
    assert M.prefix_related("die_attachment", "die_attach") and M.prefix_related("die_att", "die_attach")
    assert not M.prefix_related("die", "die_attach") and not M.prefix_related("die_attach", "die_attach")
    # 기억한 이름(이름 전체)은 더 긴 별칭의 앞부분 일치에 지지 않는다
    hits = M.name_scores(["die_attachment"], CAT, {"die_attachment": "semiconductor.syn_die"})
    assert hits["semiconductor.syn_die"].kind == "remembered"


def _blocked_cat(*nots: str) -> C.Catalog:
    d = syn_builtin()
    d["families"]["semiconductor.syn_die"]["not_aliases"] = list(nots)
    pl, issues = C.parse_layer(d, "builtin", SPECS, TESTS)
    assert pl is not None, [i.message for i in issues]
    cat, issues = C.merge([pl], SPECS)
    assert not issues
    return cat


def test_excluded_spans_cover_suffix_and_joined_variants():
    toks = C.normalize_name
    assert C.excluded_spans(toks("silicones"), ["silicone"]) == ((0, 1),)
    assert C.excluded_spans(toks("SiliconeGel"), ["silicone"]) == ((0, 1),)
    assert C.excluded_spans(toks("silicon_rubber_x"), ["silicon_rubber"]) == ((0, 2),)
    assert C.excluded_spans(toks("siliconrubber"), ["silicon_rubber"]) == ((0, 1),)
    assert C.excluded_spans(toks("si_o_2"), ["sio_2"]) == ((0, 3),)
    assert C.excluded_spans(toks("x_SiO2"), ["sio_2"]) == ((1, 3),)
    assert C.excluded_spans(toks("si3n4_die"), ["si_3_n_4"]) == ((0, 4),)       # 묶음 3개 넘어도 덮는다
    # 짧은(붙여 쓴 길이 < 4) not_alias는 토큰 끝에서 끝날 때만(접미 변형 없음)
    assert C.excluded_spans(toks("SiC"), ["si_c"]) == ((0, 1),)
    assert C.excluded_spans(toks("si-c-sub"), ["si_c"]) == ((0, 2),)
    assert C.excluded_spans(toks("sicx"), ["si_c"]) == ()
    # 앞부분만 같은(더 짧은) 이름은 막지 않는다
    for name in ("silicon", "silicon_die", "si_die", "si", "sil"):
        assert C.excluded_spans(toks(name), ["silicone", "silicon_rubber", "sio_2", "si_3_n_4", "si_c"]) == (), name


def test_not_aliases_block_prefix_and_joined_variants_but_keep_si_die():
    cat = _blocked_cat("silicone", "silicon_rubber", "silicon_dioxide", "silicon_nitride", "sio_2")
    for name in ("silicones", "SiliconeGel", "siliconegel", "Silicone1", "SILICONE-GEL", "siliconrubber",
                 "silicon_rubber", "Silicon-Rubbers", "silicondioxide", "silicon dioxide", "siliconnitride",
                 "si_o_2", "SiO2"):
        assert "semiconductor.syn_die" not in M.name_scores([name], cat), name
        assert M.classify([name], {}, None, cat).family_id != "semiconductor.syn_die", name
    for name in ("si_die", "silicon_die", "silicon", "Silicon_2", "SI-DIE"):
        c = M.classify([name], {}, None, cat)
        assert (c.family_id, c.confidence) == ("semiconductor.syn_die", "high"), name


def test_not_alias_that_blocks_own_alias_is_rejected():
    d = syn_builtin()
    d["families"]["semiconductor.syn_die"]["not_aliases"] = ["sili"]          # 별칭 silicon을 통째로 막는다
    pl, issues = C.parse_layer(d, "builtin", SPECS, TESTS)
    assert pl is None and any("통째로 막는다" in i.message and "'silicon'" in i.message for i in issues), issues


def test_not_alias_issue_text_uses_show():
    d = syn_builtin()
    d["families"]["semiconductor.syn_die"]["not_aliases"] = [10 ** 5000, "X" * 300]   # repr 불가 정수·긴 비정규 문자열
    pl, issues = C.parse_layer(d, "builtin", SPECS, TESTS)
    msgs = [i.message for i in issues if "not_aliases" in i.message]
    assert pl is None and len(msgs) == 2, [i.message for i in issues]
    assert "너무 큰 값" in msgs[0] and msgs[1].endswith("…") and len(msgs[1]) < 200


# 기본 카탈로그 이름 변형 표(대소문자·공백·하이픈·전각·숫자 접미·복수형). family None = 어느 쪽도 high·medium 아님.
VARIANTS = [
    ("si_die", "semiconductor.si_die", "high"), ("Si-Die", "semiconductor.si_die", "high"),
    ("silicon die", "semiconductor.si_die", "high"), ("SILICON", "semiconductor.si_die", "high"),
    ("ＳＩＬＩＣＯＮ　ＤＩＥ", "semiconductor.si_die", "high"), ("silicon_2", "semiconductor.si_die", "high"),
    ("Chip1", "semiconductor.si_die", "high"), ("chips", "semiconductor.si_die", "medium"),
    ("die_attachment", "polymer.die_attach", "medium"), ("die_attaching", "polymer.die_attach", "medium"),
    ("Die-Attachment", "polymer.die_attach", "medium"), ("DIE ATTACHMENTS", "polymer.die_attach", "medium"),
    ("ｄｉｅ＿ａｔｔａｃｈ", "polymer.die_attach", "high"), ("Die Attach 2", "polymer.die_attach", "high"),
    ("die_attach_1", "polymer.die_attach", "high"), ("dieattach_film", "polymer.die_attach", "medium"),
    ("silicones", None, "low"), ("SiliconeGel", None, "low"), ("siliconegel", None, "low"),
    ("silicone_rubber", None, "low"), ("siliconrubber", None, "low"), ("Silicone1", None, "low"),
    ("SILICONE-GEL", None, "low"), ("ＳＩＬＩＣＯＮＥ", None, "low"), ("Silicon Rubber", None, "low"),
    ("silicondioxide", None, "low"), ("silicon-dioxide", None, "low"), ("si_o_2", None, "low"),
    ("SiO_2", None, "low"), ("sio2", None, "low"), ("Si3N4_passivation", None, "low"), ("SiN", None, "low"),
    ("silicon_nitrides", None, "low"), ("SiC", None, "low"),
    ("SiC_sub", "laminate.substrate", "high"), ("moldcompound", "polymer.emc", "medium"),
    ("compound_emc", "polymer.emc", "high"), ("glass_die", None, "low"), ("die_glass", None, "low"),
    ("da", "polymer.die_attach", "medium"), ("DA-F", "polymer.die_attach", "medium"),
    ("molds", "polymer.emc", "medium"), ("solder_resists", "polymer.solder_resist", "medium"),
]


@pytest.mark.parametrize("name, family, confidence", VARIANTS)
def test_builtin_name_variants(name, family, confidence):
    cat = _builtin()
    c = M.classify([name], {}, None, cat)
    assert (c.family_id or None, c.confidence) == (family, confidence), c.candidates
    if family != "semiconductor.si_die" and name.lower().startswith(("silic", "si", "ｓｉ")):
        assert "semiconductor.si_die" not in M.name_scores([name], cat), name       # 후보에도 없다


# ---------------------------------------------------------------- 값·위치 근거(§6.4)

def test_value_and_role_evidence():
    emc = CAT.family("polymer.syn_emc")
    v, n_in, n_out, n, bad = M.value_evidence(emc, {"static_e": 2.0e4, "rho": 9.0e-9, "nu": 0.3})
    assert (v, n_in, n_out, n, bad) == (0.0, 1, 1, 2, 1)       # E 안 +1, ρ 한계 밖 −1 → 0/2
    v, *_ = M.value_evidence(emc, {"static_e": 3.0e4})          # range 밖·limit 안 → 0
    assert v == 0.0
    assert M.value_evidence(emc, {})[0] == 0.0
    assert M.role_evidence(emc, {"top_cover", "bottom"}) == (0.5, "match")
    assert M.role_evidence(emc, {"bottom"}) == (-0.5, "mismatch")
    assert M.role_evidence(emc, None) == (0.0, "")
    assert M.role_evidence(CAT.family("ceramic_glass.syn_glass"), {"bottom"}) == (0.0, "")


def test_ratio_signature_value_uses_reference():
    fam = C.Family("polymer.x", "polymer", "x", signature_params=("dynamic_e",),
                   params=(C.ParamEntry("dynamic_e", 1.2, (1.0, 1.5), (0.9, 3.0), ("source", "source"), ("s",),
                                        ratio_to="static_e"),))
    assert M.value_evidence(fam, {"dynamic_e": 2.4e4, "static_e": 2.0e4})[:4] == (1.0, 1, 0, 1)
    assert M.value_evidence(fam, {"dynamic_e": 2.4e4})[3] == 0                # 대상 값 없음 → 비교 안 함


# ---------------------------------------------------------------- 확신도(§6.5): 초안 예

@pytest.mark.parametrize("name, values, roles, family, confidence", [
    ("L1_EMC_A1", EMC_VALUES, {"top_cover"}, "polymer.syn_emc", "high"),
    ("mold_cap", {"static_e": 2.0e4}, {"top_cover"}, "polymer.syn_emc", "high"),
    ("SUB_core", {"static_e": 2.6e4, "rho": 1.9e-9}, {"bottom"}, "laminate.syn_sub", "high"),
    ("DA1", {"static_e": 3.0e3}, {"interlayer_thin"}, "polymer.syn_da", "medium"),       # 짧은 별칭
    ("MAT_7", EMC_VALUES, {"top_cover"}, "polymer.syn_emc", "medium"),                   # 이름 없음·값·위치
    ("X1", {}, {"interlayer_thick"}, "", "low"),                                         # 값 없음
])
def test_design_examples(name, values, roles, family, confidence):
    c = M.classify([name], values, roles, CAT)
    assert (c.family_id, c.confidence) == (family, confidence)
    if confidence == "low":
        assert c.candidates and c.candidates[0].family_id == "semiconductor.syn_die"   # 후보는 보인다


def test_short_alias_is_capped_at_medium_even_with_strong_evidence():
    c = M.classify(["DA"], {"static_e": 3.0e3}, {"interlayer_thin"}, CAT)
    assert c.candidates[0].name_kind == "short" and c.confidence == "medium"


def test_high_needs_margin_and_no_rival_evidence():
    # 이름은 몰드인데 값·위치가 기판 쪽으로 강하다 → high 아님
    c = M.classify(["emc"], {"static_e": 2.6e4, "rho": 1.85e-9}, {"bottom"}, CAT)
    assert c.confidence != "high"
    # 이름이 두 family에 정확히 맞으면 margin < 0.5 → low
    c = M.classify(["emc_sub"], {}, None, CAT)
    assert c.margin == 0.0 and c.confidence == "low" and c.family_id == ""


def test_ties_are_broken_by_family_id_and_candidates_at_most_three():
    c = M.classify(["q"], {}, None, CAT)
    assert [x.family_id for x in c.ranked] == sorted(f.family_id for f in CAT.families)
    assert c.candidates == ()                                   # 점수 > 0만 후보
    c = M.classify(["EMC_SUB_DA_DIE_CU"], {}, None, CAT)
    assert len(c.candidates) == 3
    # 정확 2.0 셋(사전순)이 짧은 별칭 1.5(cu·da)보다 앞
    assert [x.family_id for x in c.candidates] == ["laminate.syn_sub", "polymer.syn_emc", "semiconductor.syn_die"]


def test_same_input_same_output():
    args = (["L1_EMC_A1", "mold top"], EMC_VALUES, {"top_cover"}, CAT, {"mat_7": "polymer.syn_emc"})
    assert M.classify(*args) == M.classify(*args)


def test_evidence_text():
    c = M.classify(["L1_EMC_A1"], EMC_VALUES, {"top_cover"}, CAT)
    assert M.evidence_text(c.candidates[0]) == "별칭 emc · 값 2/2 · 위치 맞음"
    c = M.classify(["X1"], {"static_e": 9.0e5}, {"interlayer_thick"}, CAT)
    assert M.evidence_text(c.candidate("semiconductor.syn_die")) == "이름 근거 없음 · 값 0/1(한계 밖 1) · 위치 맞음"
    assert M.evidence_text(None) == "근거 없음"
