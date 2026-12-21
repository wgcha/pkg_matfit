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


_BUILTIN = _builtin()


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
    for name in ("die_attachment", "die_attaching", "Die-Attachments", "DIE ATTACHES"):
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


# ---------------------------------------------------------------- K2 최종 검증: 앞부분 관계 (i)(ii)(iii)·확인 필요 표시

@pytest.mark.parametrize("name", ["die_a", "DIE_A", "Die A", "die-a", "die_a1", "DIE_A_TOP", "top_die_a", "ＤＩＥ＿Ａ",
                                  "Die_A_2", "die_at"])
def test_short_fragment_after_exact_alias_is_unrelated(name):
    """(ii) 이름 묶음이 더 긴 별칭의 진부분 앞부분(die_a ⊂ die_attach)이고 짧은 정확 일치(die) 뒤가 1~2글자면 관계없는
    조각 — 짧은 정확 일치가 원래 확신도로 이기고 더 긴 별칭은 후보도 아니다(수정 전: 다이 접착 medium)."""
    c = M.classify([name], {}, None, CAT)
    assert (c.family_id, c.confidence) == ("semiconductor.syn_die", "high"), c.candidates
    assert [x.family_id for x in c.candidates] == ["semiconductor.syn_die"]
    assert not c.candidates[0].capped


@pytest.mark.parametrize("name", ["die_att", "DIE-ATT", "die_atta", "Die Attac"])
def test_longer_fragment_after_exact_alias_raises_both_candidates(name):
    """(ii) 짧은 정확 일치 뒤로 3글자 이상이면 두 후보 모두 앞부분 일치 점수의 "이름 겹침"(확신도 상한 medium) —
    값·위치 근거가 없으면 동점이라 low(사람이 고름)."""
    c = M.classify([name], {}, None, CAT)
    assert (c.family_id, c.confidence) == ("", "low"), c.candidates
    got = {x.family_id: x for x in c.candidates}
    assert set(got) == {"polymer.syn_da", "semiconductor.syn_die"}
    assert got["semiconductor.syn_die"].score == pytest.approx(M.PARTIAL_SCORE)
    assert got["polymer.syn_da"].score == pytest.approx(M.PARTIAL_SCORE)
    assert got["semiconductor.syn_die"].overlap == "die_attach" and got["polymer.syn_da"].overlap == "die"
    assert "이름 겹침" in M.evidence_text(got["polymer.syn_da"])


def test_overlap_candidates_follow_evidence_but_never_high():
    # 값·위치가 다이 접착 쪽 → 다이 접착 medium, 다이 쪽(정확 별칭 die) → 다이 medium(high 아님)
    c = M.classify(["die_att"], {"static_e": 3.0e3}, {"interlayer_thin"}, CAT)
    assert (c.family_id, c.confidence) == ("polymer.syn_da", "medium")
    c = M.classify(["die_att"], {"static_e": 1.3e5, "rho": 2.33e-9}, {"interlayer_thick"}, CAT)
    assert (c.family_id, c.confidence) == ("semiconductor.syn_die", "medium")
    assert c.candidates[0].name_kind == "exact" and c.candidates[0].capped
    # 다른 이름에서 깨끗한 일치가 있으면 그쪽이 이긴다(같은 점수면 확인 필요 표시 없는 쪽)
    c = M.classify(["die_att", "die"], {}, None, CAT)
    assert (c.family_id, c.confidence) == ("semiconductor.syn_die", "high") and not c.candidates[0].capped
    # 기억한 이름은 이름 겹침과 상관없다
    c = M.classify(["die_att"], {}, None, CAT, {"die_att": "polymer.syn_da"})
    assert (c.family_id, c.confidence) == ("polymer.syn_da", "high")


def test_same_family_partial_is_not_an_overlap():
    # 짧은 정확 일치와 더 긴 별칭이 같은 family면(mold ⊂ mold_cap 앞부분) 겹침이 아니다 — 정확 일치 그대로
    c = M.classify(["mold_ca"], {}, None, CAT)
    assert (c.family_id, c.confidence) == ("polymer.syn_emc", "high") and not c.candidates[0].capped


def test_two_exact_tokens_with_fragment_stay_ambiguous():
    """(iii) die_a_emc: die·emc 둘 다 정확 토큰, a는 관계없는 조각 → 예전(a04b21f)처럼 모호(low), 다이 접착은 후보 아님."""
    c = M.classify(["die_a_emc"], {}, None, CAT)
    assert (c.family_id, c.confidence) == ("", "low")
    assert {x.family_id for x in c.candidates} == {"polymer.syn_emc", "semiconductor.syn_die"}


def test_name_containing_whole_longer_alias_still_wins():
    """(i) 이름이 더 긴 별칭을 통째로 품으면(die_attachment ⊇ die_attach) 긴 별칭이 이기고 안쪽 die는 지운다."""
    c = M.classify(["die_attachment"], {}, None, CAT)
    assert (c.family_id, c.confidence) == ("polymer.syn_da", "medium")
    assert [x.family_id for x in c.candidates] == ["polymer.syn_da"] and not c.candidates[0].capped


@pytest.mark.parametrize("name, token", [("SiC_die", "si_c"), ("sic-die", "si_c"), ("silicone_die", "silicone"),
                                         ("Si3N4_die", "si_3_n_4"), ("die_SiC", "si_c")])
def test_material_token_next_to_die_caps_at_medium(name, token):
    """다이 별칭 옆에 그 family의 not_alias 재료 토큰(SiC·Si3N4·silicone)이 있으면 다이로 두되 "재료 토큰 다름" —
    확신도 상한 medium(수정 전: high + "이 이름 기억" 켬)."""
    cat = _blocked_cat("silicone", "si_3_n_4", "si_c")
    c = M.classify([name], {}, None, cat)
    assert (c.family_id, c.confidence) == ("semiconductor.syn_die", "medium"), c.candidates
    assert c.candidates[0].foreign == token and c.candidates[0].capped
    assert "재료 토큰 다름" in M.evidence_text(c.candidates[0])
    # 값·위치가 다이와 맞아도 high는 아니다. 재료 이름 여럿 중 하나에만 있어도 같다
    c = M.classify([name], {"static_e": 1.3e5, "rho": 2.33e-9}, {"interlayer_thick"}, cat)
    assert c.confidence == "medium"
    assert M.classify(["mat_1", "die", "SiC"], {}, None, cat).confidence == "medium"       # 재료 키·층 이름 따로
    # 재료 토큰이 없으면 그대로 high, 기억한 이름은 사람이 확정해서 high
    assert M.classify(["si_die"], {}, None, cat).confidence == "high"
    assert M.classify([name], {}, None, cat, {"_".join(C.normalize_name(name)): "semiconductor.syn_die"}
                      ).confidence == "high"


# 기본 카탈로그 이름 표: m1_names(K2 재검증 독립 검증의 147개) + K2 최종 검증 사례·변형(대소문자·공백·하이픈·전각·
# 숫자 접미). (이름, family, 확신도, a04b21f의 family). family None = 어느 쪽도 high·medium 아님(사람이 고름).
E, S, DA, UF, SO, SR, CU, SUB, GL = ("polymer.emc", "semiconductor.si_die", "polymer.die_attach", "polymer.underfill",
                                     "metal.solder", "polymer.solder_resist", "metal.copper", "laminate.substrate",
                                     "ceramic_glass.glass")
H, M_, L = "high", "medium", "low"
NAME_TABLE = [
    ('EMC', E, H, E), ('emc_g770', E, H, E), ('L1_EMC_A1', E, H, E), ('mold compound', E, H, E),
    ('Mold_Compound', E, H, E), ('MOLD-COMPOUND', E, H, E), ('molding', E, H, E), ('Molding Compound', E, H, E),
    ('epoxy molding compound', E, H, E), ('EMC_top', E, H, E), ('mold_cap', E, H, E), ('encapsulant', E, H, E),
    ('몰드', E, M_, E), ('몰딩', E, M_, E), ('봉지재', E, H, E), ('몰드 수지', E, M_, E), ('compound', None, L, None),
    ('moldcompound', E, M_, E), ('mold_compounds', E, M_, E), ('molding_compounds', E, M_, E), ('Molded', E, M_, E),
    ('DAF', DA, H, DA), ('daf_01', DA, H, DA), ('L2_DAF', DA, H, DA), ('die attach film', DA, H, DA),
    ('Die-Attach', DA, H, DA), ('die_attach_paste', DA, H, DA), ('DIE_ATTACHMENT', DA, M_, S),
    ('die_attaching', DA, M_, S), ('die_att', None, L, S), ('DA', DA, M_, DA), ('adhesive', DA, H, DA),
    ('접착', DA, M_, DA), ('DieAttachFilm', None, L, None), ('die adhesive', DA, M_, None), ('다이 접착', DA, M_, None),
    ('underfill', UF, H, UF), ('UF', UF, M_, UF), ('capillary underfill', UF, H, UF), ('CUF_underfill', UF, H, UF),
    ('언더필', UF, H, UF), ('under_fill', UF, M_, UF), ('underfills', UF, M_, UF), ('solder', SO, H, SO),
    ('SAC305', SO, H, SO), ('sac_305_ball', SO, H, SO), ('solder_ball', SO, H, SO), ('bump', SO, H, SO),
    ('솔더', SO, M_, SO), ('solder bump', SO, H, SO), ('solder_resist', SR, H, SR), ('Solder Resist', SR, H, SR),
    ('solder mask', SR, H, SR), ('SR', SR, M_, SR), ('PSR', SR, H, SR), ('PSR4000', SR, H, SR), ('솔더레지스트', SR, H, SR),
    ('solder_resist_top', SR, H, SR), ('solderresist', None, L, None), ('solder_resists', SR, M_, None),
    ('solder_masks', SR, M_, None), ('Cu leadframe', CU, M_, CU), ('copper', CU, H, CU), ('Cu_trace', CU, H, CU),
    ('CU_PLANE', CU, H, CU), ('구리', CU, M_, CU), ('copper_pillar', CU, H, CU), ('Cu', CU, M_, CU),
    ('leadframe', None, L, None), ('substrate core', SUB, H, SUB), ('core', SUB, H, SUB), ('Substrate', SUB, H, SUB),
    ('PCB', SUB, H, SUB), ('FR-4', SUB, H, SUB), ('FR4', SUB, H, SUB), ('BT_core', SUB, H, SUB), ('기판', SUB, M_, SUB),
    ('sub', SUB, H, SUB), ('prepreg', None, L, None), ('PPG', None, L, None), ('ABF', None, L, None),
    ('substrates', SUB, M_, SUB), ('Si die', S, H, S), ('Si_die', S, H, S), ('silicon_die', S, H, S),
    ('silicon die', S, H, S), ('die', S, H, S), ('DIE_TOP', S, H, S), ('chip', S, H, S), ('chip_1', S, H, S),
    ('silicon', S, H, S), ('si', S, M_, S), ('다이', S, M_, S), ('flip chip', S, H, S), ('silicon_2', S, H, S),
    ('die1', S, H, S), ('Die-2', S, H, S), ('dies', None, L, None), ('chips', S, M_, S), ('silicone', None, L, None),
    ('silicones', None, L, S), ('silicone gel', None, L, None), ('SiliconeGel', None, L, S),
    ('Silicone_Rubber', None, L, None), ('siliconrubber', None, L, S), ('silicondioxide', None, L, S),
    ('SiO2', None, L, None), ('Si3N4', None, L, None), ('SiN', None, L, None), ('silicon nitride', None, L, None),
    ('silicon_oxide', None, L, S), ('SiC', None, L, None), ('silicone_pad', None, L, None), ('실리콘', None, L, None),
    ('실리콘 겔', None, L, None), ('silicone1', None, L, None), ('Silicon-Carbide', None, L, None),
    ('si_o_2', None, L, S), ('silicone_adhesive', DA, H, DA), ('silicone_underfill', UF, H, UF),
    ('SiC_die', S, M_, S), ('silicone_die', S, M_, S), ('si3n4_die', S, M_, S), ('glass', GL, H, GL),
    ('glass_core', None, L, None), ('유리', GL, M_, GL), ('emc_sub', None, L, None), ('dielectric', None, L, None),
    ('polyimide', None, L, None), ('TIM', None, L, None), ('lid', None, L, None), ('stiffener', None, L, None),
    ('chipset', S, M_, S), ('bumper', SO, M_, SO), ('copper_clad_laminate', SUB, H, CU), ('CCL', SUB, H, None),
    ('molded_underfill', E, M_, UF), ('MUF', E, M_, None), ('sicon', None, L, None), ('diet', None, L, None),
    ('planar', None, L, None), ('coreless', SUB, M_, SUB), ('traces', CU, M_, CU), ('balls', SO, M_, SO),
    ('silicon_die_attach', None, L, None), ('die_attach_silicone', DA, H, DA), ('si_die_attach', DA, H, DA),
    ('die_a', S, H, S), ('DIE_A', S, H, S), ('Die A', S, H, S), ('die_a1', S, H, S), ('DIE_A_TOP', S, H, S),
    ('top_die_a', S, H, S), ('die-a', S, H, S), ('ＤＩＥ＿Ａ', S, H, S), ('Die_A_2', S, H, S), ('die_at', S, H, S),
    ('solder_r', SO, H, SO), ('solder_m1', SO, H, SO), ('SOLDER-R', SO, H, SO), ('Solder M', SO, H, SO),
    ('die_a_emc', None, L, None), ('die_atta', None, L, S), ('solder_res', None, L, SO), ('chip_att', None, L, S),
    ('copper_clad', None, L, CU), ('sic_die', S, M_, S), ('SIC-DIE', S, M_, S),
    ('silicon_carbide_die', S, M_, S),
    ('Silicon Carbide', None, L, None), ('siliconcarbide', None, L, S), ('sic', None, L, None),
    ('die_bond', DA, H, S), ('die_bonding', DA, H, S), ('chip_attach', DA, H, S), ('Die Bond', DA, H, S),
    ('DIE-BONDING', DA, H, S), ('die_bond_film', DA, H, S), ('Chip-Attach', DA, H, S), ('die_pad', CU, H, S),
    ('die_paddle', CU, H, S), ('die_flag', CU, H, S), ('DIE_PAD', CU, H, S), ('die pad', CU, H, S),
    ('Die-Paddle', CU, H, S), ('die_flag1', CU, H, S), ('ＤＩＥ ＰＡＤ', CU, H, S), ('ccl', SUB, H, None),
    ('Copper Clad Laminate', SUB, H, CU), ('copper-clad-laminate', SUB, H, CU), ('CCL_core', SUB, H, SUB),
    ('ccl1', SUB, H, None), ('chip_capacitor', None, L, S), ('chip_resistor', None, L, S), ('mlcc', None, L, None),
    ('Chip Capacitor', None, L, S), ('chip-resistor', None, L, S), ('chip_capacitors', None, L, S),
    ('MLCC_1', None, L, None), ('muf', E, M_, None), ('Molded Underfill', E, M_, UF), ('MOLDED-UNDERFILL', E, M_, UF),
    ('MUF_1', E, M_, None), ('muf2', E, M_, None),
    # K2 최종 검증 잔여: 수식 토큰(실리콘 다이 high 오답 — silicone 오타·다이 접착 줄임·칩 부품 줄임)과 변형
    ('silicon_gel', None, L, S), ('Silicon Gel', None, L, S), ('SILICON-GEL', None, L, S),
    ('ｓｉｌｉｃｏｎ＿ｇｅｌ', None, L, S), ('silicon_gel1', None, L, S), ('silicon gel 2', None, L, S),
    ('silicongel', None, L, S), ('silicon_gels', None, L, S), ('gel_silicon', None, L, S), ('silicon_pad', None, L, S),
    ('Silicon-Pad', None, L, S), ('silicon_glue', None, L, S), ('silicon_oil', None, L, S), ('silicon_tim', None, L, S),
    ('silicon_grease', None, L, S), ('si_gel', None, L, S), ('si_rubber', None, L, S),
    ('die_epoxy', DA, M_, S), ('die_paste', DA, M_, S), ('die_glue', DA, M_, S), ('die_film', DA, M_, S),
    ('DIE-EPOXY', DA, M_, S), ('Die Paste', DA, M_, S), ('ｄｉｅ＿ｆｉｌｍ', DA, M_, S), ('die_film_1', DA, M_, S),
    ('die1_epoxy', DA, M_, S), ('epoxy_die', DA, M_, S), ('die_films', DA, M_, S), ('chip_epoxy', DA, M_, S),
    ('chip_bond', DA, M_, S),
    ('chip_cap', None, L, S), ('chip_res', None, L, S), ('chip_C', None, L, S), ('chip_R', None, L, S),
    ('chip_ind', None, L, S), ('SMD_chip', None, L, S), ('Chip-Cap', None, L, S), ('CHIP RES', None, L, S),
    ('ｃｈｉｐ＿ｃａｐ', None, L, S), ('chip_cap_0402', None, L, S), ('chip_C1', None, L, S), ('chipcap', None, L, S),
    ('chip_caps', None, L, S), ('smd-chip', None, L, S), ('cap_chip', None, L, S), ('chip_inductor', None, L, S),
    # K2 최종 검증 잔여: 붙여 쓴 구간이 다른 낱말 첫 글자까지 걸친 not_alias(silicon + e… ≠ silicone)는 경계 이름이 아님
    ('silicon_emc', None, L, None), ('Silicon-EMC', None, L, None), ('silicon_encapsulant', None, L, None),
    # K2 마지막 검증: silicon + e… 낱말(not_alias 경계 수정으로 풀린 Si 다이 high) — 수식 토큰(encap·epoxy 복수형·
    # elastomer·emulsion·enamel)은 low, 모르는 옆 낱말(emcs·edge·etch·eq)은 상한 medium, 위치·번호·순서 낱말은 그대로 high
    ('silicon_encap', None, L, S), ('Silicon Encapsulation', None, L, S), ('silicon_encaps', None, L, S),
    ('silicon_epoxies', None, L, S), ('silicon_elastomeric', None, L, S), ('silicon_emcs', S, M_, S),
    ('silicon emulsion', None, L, S), ('silicon enamel', None, L, S), ('SILICON-ENCAP', None, L, S),
    ('silicon_encapsulated', None, L, S), ('silicon_encapsulating', None, L, S), ('Silicon_Elastomers', None, L, S),
    ('silicon emulsions', None, L, S), ('silicon_enamel_1', None, L, S), ('si_emulsion', None, L, S),
    ('Silicon Encap 2', None, L, S), ('ｓｉｌｉｃｏｎ＿ｅｎｃａｐ', None, L, S), ('silicon-epoxies', None, L, S),
    ('silicon_epoxy', None, L, S), ('Silicon-EMCs', S, M_, S), ('silicon_emcs_1', S, M_, S), ('silicon_edge', S, M_, S),
    ('silicon_etch', S, M_, S), ('silicon_eq', S, M_, S), ('si_encapsulant', E, M_, E),
    ('top_silicon', S, H, S), ('silicon_1', S, H, S), ('silicon_top', S, H, S), ('bottom_silicon', S, H, S),
    ('silicon_wafer', S, H, S), ('Silicon Interposer', S, H, S), ('silicon_a', S, H, S), ('main_silicon', S, H, S),
    ('silicon_2_top', S, H, S), ('silicon_chip', S, H, S), ('upper_silicon', S, H, S), ('silicon 다이', S, H, S),
    # 복수형 -ies·-es, tape, 한글 수식 토큰(다이 에폭시·본딩·접착 = 다이 접착 medium, 겔·젤·패드·테이프 = low)
    ('die_epoxies', DA, M_, S), ('chip_epoxies', DA, M_, S), ('Die-Epoxies', DA, M_, S), ('die_tape', None, L, S),
    ('chip_tape', None, L, S), ('die_tapes', None, L, S), ('다이 에폭시', DA, M_, S), ('다이 본딩', DA, M_, S),
    ('다이 페이스트', DA, M_, S), ('다이 필름', DA, M_, S), ('다이_테이프', None, L, S), ('다이 겔', None, L, S),
    ('다이 젤', None, L, S), ('다이 패드', None, L, S),
]
# a04b21f 대비 family가 바뀐 이름 = 의도한 수정뿐(이유). 표의 family가 a04와 다르면 여기 있어야 하고, 여기 있으면 달라야 한다.
_PREV = "K2 재검증(7f8e38e)"
INTENDED_CHANGES = {
    **{n: f"{_PREV}: 이름이 더 긴 별칭을 통째로 품음(i)" for n in ("DIE_ATTACHMENT", "die_attaching")},
    **{n: f"{_PREV}: 복수형 유사 일치" for n in ("solder_resists", "solder_masks")},
    **{n: f"{_PREV}: not_aliases 접미·붙여 쓰기" for n in ("silicones", "SiliconeGel", "siliconrubber", "silicondioxide",
                                                         "silicon_oxide", "si_o_2", "siliconcarbide")},
    **{n: "(ii) 짧은 정확 일치 뒤 3글자 이상 → 두 후보 이름 겹침(low)" for n in ("die_att", "die_atta", "solder_res",
                                                                          "chip_att", "copper_clad")},
    **{n: "별칭: 다이 본딩·칩 접착 = 다이 접착" for n in ("die_bond", "die_bonding", "chip_attach", "Die Bond",
                                                      "DIE-BONDING", "die_bond_film", "Chip-Attach")},
    **{n: "별칭: 다이 패드 = 구리(리드프레임)" for n in ("die_pad", "die_paddle", "die_flag", "DIE_PAD", "die pad",
                                                   "Die-Paddle", "die_flag1", "ＤＩＥ ＰＡＤ")},
    **{n: "별칭: 동박 적층판 = 기판" for n in ("copper_clad_laminate", "CCL", "ccl", "Copper Clad Laminate",
                                          "copper-clad-laminate", "ccl1")},
    **{n: "not_aliases: 칩 부품은 Si 다이 아님" for n in ("chip_capacitor", "chip_resistor", "Chip Capacitor",
                                                    "chip-resistor", "chip_capacitors")},
    **{n: "별칭·경계 이름: 몰드 언더필 = EMC medium" for n in ("molded_underfill", "MUF", "muf", "Molded Underfill",
                                                        "MOLDED-UNDERFILL", "MUF_1", "muf2")},
    **{n: "수식 토큰: silicon·si + 형태 수식 = silicone 오타, 실리콘 다이 아님(low)"
       for n in ("silicon_gel", "Silicon Gel", "SILICON-GEL", "ｓｉｌｉｃｏｎ＿ｇｅｌ", "silicon_gel1", "silicon gel 2",
                 "silicongel", "silicon_gels", "gel_silicon", "silicon_pad", "Silicon-Pad", "silicon_glue", "silicon_oil",
                 "silicon_tim", "silicon_grease", "si_gel", "si_rubber")},
    **{n: "수식 토큰: 다이·칩 + 접착 수식 = 다이 접착(수식 읽기 medium)"
       for n in ("die_epoxy", "die_paste", "die_glue", "die_film", "DIE-EPOXY", "Die Paste", "ｄｉｅ＿ｆｉｌｍ", "die_film_1",
                 "die1_epoxy", "epoxy_die", "die_films", "chip_epoxy", "chip_bond", "die adhesive")},
    **{n: "수식 토큰: 칩·SMD + 부품 수식 = 칩 부품, 실리콘 다이 아님(low)"
       for n in ("chip_cap", "chip_res", "chip_C", "chip_R", "chip_ind", "SMD_chip", "Chip-Cap", "CHIP RES", "ｃｈｉｐ＿ｃａｐ",
                 "chip_cap_0402", "chip_C1", "chipcap", "chip_caps", "smd-chip", "cap_chip", "chip_inductor")},
    **{n: "K2 마지막 검증 수식 토큰: silicon·si + encap·복수형 epoxy·elastomer·emulsion·enamel = silicone 오타(low)"
       for n in ("silicon_encap", "Silicon Encapsulation", "silicon_encaps", "silicon_epoxies", "silicon_elastomeric",
                 "silicon emulsion", "silicon enamel", "SILICON-ENCAP", "silicon_encapsulated", "silicon_encapsulating",
                 "Silicon_Elastomers", "silicon emulsions", "silicon_enamel_1", "si_emulsion", "Silicon Encap 2",
                 "ｓｉｌｉｃｏｎ＿ｅｎｃａｐ", "silicon-epoxies", "silicon_epoxy")},
    **{n: "K2 마지막 검증 수식 토큰: 복수형 -ies(epoxies) = 다이 접착 읽기(medium)"
       for n in ("die_epoxies", "chip_epoxies", "Die-Epoxies")},
    **{n: "K2 마지막 검증 수식 토큰: 다이·칩 + 테이프·한글 형태 수식(겔·젤·패드) = 실리콘 다이 아님(low)"
       for n in ("die_tape", "chip_tape", "die_tapes", "다이_테이프", "다이 겔", "다이 젤", "다이 패드")},
    **{n: "K2 마지막 검증 한글 수식 토큰: 다이 + 에폭시·본딩·접착·페이스트·필름 = 다이 접착 읽기(medium)"
       for n in ("다이 에폭시", "다이 본딩", "다이 페이스트", "다이 필름", "다이 접착")},
}


@pytest.mark.parametrize("name, family, confidence, a04", NAME_TABLE)
def test_builtin_name_table(name, family, confidence, a04):
    c = M.classify([name], {}, None, _BUILTIN)
    assert (c.family_id or None, c.confidence) == (family, confidence), c.candidates
    assert (family != a04) == (name in INTENDED_CHANGES), (name, a04, INTENDED_CHANGES.get(name))
    # 표의 "제안" 표시(K1 exact_alias)도 같은 분류 결과
    assert C.exact_alias(_BUILTIN, {}, [name]) == family


def test_builtin_name_table_covers_the_reported_cases():
    names = [n for n, *_ in NAME_TABLE]
    assert len(names) == len(set(names)) == 304   # m1 147 + K2 최종 검증 57 + 최종 검증 잔여 49 + 마지막 검증 51
    for n in ("die_a", "DIE_A", "Die A", "die_a1", "DIE_A_TOP", "top_die_a", "solder_r", "solder_m1", "die_a_emc",
              "SiC_die", "si3n4_die", "die_bond", "die_pad", "ccl", "chip_capacitor", "mlcc", "molded_underfill",
              "muf", "silicon_gel", "Silicon Gel", "silicon_pad", "silicon_glue", "silicon_oil", "silicon_tim",
              "die_epoxy", "die_paste", "die_glue", "die_film", "chip_cap", "chip_res", "chip_C", "chip_R", "chip_ind",
              "SMD_chip", "silicon_encapsulant", "silicon_emc", "silicon_encap", "Silicon Encapsulation",
              "silicon_encaps", "silicon_epoxies", "silicon_elastomeric", "silicon_emcs", "silicon emulsion",
              "silicon enamel", "die_epoxies", "다이 에폭시", "다이 본딩", "top_silicon", "silicon_1"):
        assert n in names, n
    assert set(INTENDED_CHANGES) <= set(names)


@pytest.mark.parametrize("name, family, confidence, caution", [
    ("SiC_die", S, M_, "foreign"), ("si3n4_die", S, M_, "foreign"), ("silicone_die", S, M_, "foreign"),
    ("muf", E, M_, "boundary"), ("molded_underfill", E, M_, "boundary"), ("MLCC_chip", S, M_, "foreign"),
    ("die_att", None, L, "overlap"), ("copper_clad", None, L, "overlap"),
])
def test_builtin_cautions(name, family, confidence, caution):
    c = M.classify([name], {}, None, _BUILTIN)
    assert (c.family_id or None, c.confidence) == (family, confidence), c.candidates
    assert caution in c.candidates[0].cautions()


def test_not_alias_term_drops_shorter_fuzzy_alias_inside():
    """다른 family의 더 긴 not_alias(chip_capacitor) 안의 더 짧은 별칭 유사·접두 일치(chip ⊂ chip_attach)는 버린다."""
    for name in ("chip_capacitor", "Chip Resistor", "chip_capacitors"):
        assert M.name_scores([name], _BUILTIN) == {}, name
    hits = M.name_scores(["molded_underfills"], _BUILTIN)        # 같은 길이 별칭(복수형 유사)은 경계 이름으로 남는다
    assert set(hits) == {E} and hits[E].boundary == UF


# ---------------------------------------------------------------- K2 최종 검증 잔여: 수식 토큰·경계 이름 원인

@pytest.mark.parametrize("name, family, confidence", [
    ("si_die", S, H), ("silicon_die", S, H), ("die", S, H), ("die1", S, H), ("top_die", S, H), ("main_die", S, H),
    ("chip", S, H), ("Chip1", S, H), ("chip_1", S, H), ("die_top", S, H), ("logic_die", S, H), ("die_stack_1", S, H),
    ("flip chip", S, H), ("die_r", S, H), ("die_l", S, H), ("die_a", S, H), ("silicon", S, H), ("silicon_1", S, H),
    ("top_silicon", S, H), ("Si_Die_2", S, H),
    ("die_attach", DA, H), ("die_attach_film", DA, H), ("die_attach_paste", DA, H), ("Die_Attach_Film_2", DA, H),
    ("die_bond", DA, H), ("die_bond_film", DA, H), ("chip_attach", DA, H), ("die_pad", CU, H),
    ("silicone_adhesive", DA, H), ("silicon_elastomer", None, L),
])
def test_modifier_rule_keeps_existing_answers(name, family, confidence):
    """수식 토큰 규칙은 기존 정답을 깨지 않는다: 다이 단독·위치 낱말·숫자 접미는 그대로 Si 다이 high, 더 긴 정확 별칭
    (die_attach·die_bond·die_pad)은 그 별칭이 이긴다(안쪽 die는 이미 빠져 수식 규칙이 걸리지 않음). silicon_elastomer는
    not_alias 붙여 쓰기 수정 뒤에도 수식 토큰(elastomer)으로 low."""
    c = M.classify([name], {}, None, _BUILTIN)
    assert (c.family_id or None, c.confidence) == (family, confidence), c.candidates
    if family != S and name not in ("silicon_elastomer", "silicone_adhesive"):
        assert not c.modified, c.modified


def test_modifier_hits_and_reading():
    """silicon_gel: 실리콘 다이 일치를 버림(후보도 아님, 버린 이유는 `modified`). die_epoxy: 다이 접착 수식 읽기(2.0, 확신도
    상한 medium, 근거 "수식 읽기 die+epoxy · 수식 토큰"), 안쪽 epoxy의 EMC 앞부분 일치는 버림."""
    c = M.classify(["silicon_gel"], {}, None, _BUILTIN)
    assert (c.family_id, c.confidence, c.candidates) == ("", "low", ())
    assert c.modified == (M.ModifierHit(S, "silicon", "gel", "", "builtin"),)
    c = M.classify(["die_epoxy"], {}, None, _BUILTIN)
    assert (c.family_id, c.confidence) == (DA, "medium")
    top = c.candidates[0]
    assert (top.name_kind, top.alias, top.score, top.modifier) == ("modifier", "die+epoxy", 2.0, "die+epoxy")
    assert top.capped and [x.family_id for x in c.candidates] == [DA]
    assert M.evidence_text(top).startswith("수식 읽기 die+epoxy · 수식 토큰")
    assert c.modified == (M.ModifierHit(S, "die", "epoxy", DA, "builtin"),)
    # 값·위치가 다이와 맞으면 다이(이름 근거 없음, 근거로만 medium), 다이 접착과 맞으면 다이 접착 medium(high 아님)
    c = M.classify(["die_film"], {"static_e": 1.69e5, "rho": 2.329e-9}, {"interlayer_thick"}, _BUILTIN)
    assert (c.family_id, c.confidence) == (S, "medium") and c.candidates[0].name_score == 0
    c = M.classify(["die_film"], {"static_e": 3.0e3}, {"interlayer_thin"}, _BUILTIN)
    assert (c.family_id, c.confidence) == (DA, "medium")
    # 다른 이름(층 이름)이 깨끗한 다이면 둘이 맞서 low — 이 이름 하나로 high가 되지 않는다. 버린 family가 다른 이름에서
    # 맞으면 그 일치도 확인 필요(재료 키 die_epoxy + 층 이름 chip, 두꺼운 중간층 → 실리콘 다이 medium, high 아님)
    assert M.classify(["die_film", "die"], {}, None, _BUILTIN).confidence == "low"
    c = M.classify(["die_epoxy", "chip"], {}, {"interlayer_thick"}, _BUILTIN)
    assert (c.family_id, c.confidence) == (S, "medium") and c.candidates[0].modifier == "die+epoxy", c.candidates


def test_modifier_rule_exempts_remembered_name_and_caps_other_hits():
    # 기억한 이름(사람이 확정)은 수식 토큰과 상관없다
    c = M.classify(["die_epoxy"], {}, None, _BUILTIN, {"die_epoxy": S})
    assert (c.family_id, c.confidence) == (S, "high")
    # 규칙이 걸린 이름의 다른 일치도 확인 필요(상한 medium): emc_chip_cap → EMC medium(예전 low), adhesive_si → 다이 접착
    # medium(예전 high)
    c = M.classify(["emc_chip_cap"], {}, None, _BUILTIN)
    assert (c.family_id, c.confidence) == (E, "medium") and c.candidates[0].modifier == "chip+cap"
    c = M.classify(["si_adhesive"], {}, None, _BUILTIN)
    assert (c.family_id, c.confidence) == (DA, "medium")


def _mod_layer(rules=None, **fam) -> dict:
    d = syn_builtin()
    d["families"]["semiconductor.syn_die"]["modifiers"] = rules if rules is not None else [
        {"heads": ["die", "silicon"], "tokens": ["gel", "cap"]},
        {"heads": ["die"], "tokens": ["paste"], "reads_as": "polymer.syn_da"}]
    d["families"]["semiconductor.syn_die"].update(fam)
    return d


def test_modifier_rules_parse_and_apply_on_synthetic_catalog():
    pl, issues = C.parse_layer(_mod_layer(), "builtin", SPECS, TESTS)
    assert pl is not None, issues
    cat, issues = C.merge([pl], SPECS)
    assert not issues
    fam = cat.family("semiconductor.syn_die")
    assert fam.modifiers[1] == C.ModifierRule(("die",), ("paste",), "polymer.syn_da", "builtin")
    assert M.classify(["silicon_gel"], {}, None, cat).candidates == ()
    assert M.classify(["die_paste"], {}, None, cat).family_id == "polymer.syn_da"
    assert M.classify(["silicon_paste"], {}, None, cat).family_id == "semiconductor.syn_die"   # 규칙 heads 밖
    # 수식 토큰 규칙이 없는 family는 지문 JSON에 칸이 없다(OMIT_DEFAULT) — 예전 지문 그대로
    from ap_pkg_matfit.domain.hashing import to_jsonable
    assert "modifiers" not in to_jsonable(cat.family("polymer.syn_emc")) and "modifiers" in to_jsonable(fam)
    assert C.merge([C.parse_layer(syn_builtin(), "builtin", SPECS, TESTS)[0]], SPECS)[0].fingerprint != cat.fingerprint


@pytest.mark.parametrize("rules, needle", [
    ([{"heads": ["chip"], "tokens": ["gel"]}], "다른 이름이 아니다"),
    ([{"heads": ["die"], "tokens": ["silicon"]}], "다른 이름이다"),
    ([{"heads": ["die"], "tokens": ["die_x"]}], "정규화 토큰 하나"),
    ([{"heads": ["die"], "tokens": ["Gel"]}], "정규화 토큰 하나"),
    ([{"heads": ["die"], "tokens": ["12"]}], "정규화 토큰 하나"),
    ([{"heads": ["die"], "tokens": []}], "tokens(수식 토큰 목록"),
    ([{"tokens": ["gel"]}], "heads(이 재료 종류 다른 이름 목록"),
    ([{"heads": ["die"], "tokens": ["gel"], "reads_as": "semiconductor.syn_die"}], "reads_as는 다른 family"),
    ([{"heads": ["die"], "tokens": ["gel"], "note": "x"}], "모르는 칸 note"),
    ("die", "규칙 목록"),
    # K2 마지막 검증: 빈 문자열 토큰은 거부(예전엔 층이 통과), 옆 낱말 규칙(known) 형식
    ([{"heads": ["die"], "tokens": [""]}], "정규화 토큰 하나(비지 않은"),
    ([{"heads": ["die"], "tokens": ["gel", ""]}], "정규화 토큰 하나(비지 않은"),
    ([{"heads": [""], "tokens": ["gel"]}], "heads는 정규화 형식 다른 이름"),
    ([{"heads": ["silicon"], "known": [""]}], "known은 정규화 토큰 하나"),
    ([{"heads": ["silicon"], "known": ["Top"]}], "known은 정규화 토큰 하나"),
    ([{"heads": ["silicon"], "known": ["1"]}], "known은 정규화 토큰 하나"),
    ([{"heads": ["silicon"], "known": ["top_1"]}], "known은 정규화 토큰 하나"),
    ([{"heads": ["silicon"], "known": []}], "known(옆 낱말 목록"),
    ([{"heads": ["silicon"], "known": "top"}], "known(옆 낱말 목록"),
    ([{"heads": ["silicon"], "known": ["top"], "tokens": ["gel"]}], "함께 줄 수 없다"),
    ([{"heads": ["silicon"], "known": ["top"], "reads_as": "polymer.syn_da"}], "함께 줄 수 없다"),
    ([{"heads": ["chip"], "known": ["top"]}], "다른 이름이 아니다"),
])
def test_modifier_rule_schema_errors_reject_layer(rules, needle):
    pl, issues = C.parse_layer(_mod_layer(rules), "builtin", SPECS, TESTS)
    assert pl is None and any(needle in i.message for i in issues), [i.message for i in issues]


def test_modifier_reads_as_must_exist_after_merge():
    pl, issues = C.parse_layer(_mod_layer([{"heads": ["die"], "tokens": ["gel"], "reads_as": "polymer.nope"}]),
                               "builtin", SPECS, TESTS)
    assert pl is not None, issues
    _cat, issues = C.merge([pl], SPECS)
    assert any("reads_as 'polymer.nope' family를 찾지 못했다" in i.message for i in issues), issues


def test_local_layer_extends_modifier_tokens_and_bad_layer_is_dropped():
    """로컬 층은 overrides.<family>.modifiers_add로 수식 토큰 규칙을 늘린다(그 층 표시). 틀린 규칙이면 그 층 전체를 버린다."""
    team = ({"schema": 1, "units": "ton-mm-s", "overrides": {"semiconductor.syn_die": {"modifiers_add": [
        {"heads": ["die"], "tokens": ["led"]}]}}}, "team")
    cat = syn_catalog(team)
    assert cat.family("semiconductor.syn_die").modifiers == (C.ModifierRule(("die",), ("led",), "", "team"),)
    c = M.classify(["die_led"], {}, None, cat)
    assert c.candidates == () and c.modified == (M.ModifierHit("semiconductor.syn_die", "die", "led", "", "team"),)
    assert M.classify(["die_led"], {}, None, CAT).family_id == "semiconductor.syn_die"      # 기본 층만이면 그대로
    pb, _ = C.parse_layer(syn_builtin(), "builtin", SPECS, TESTS)
    for bad, needle in (({"heads": ["chip"], "tokens": ["led"]}, "다른 이름이 아니다"),
                        ({"heads": ["die"], "tokens": ["silicon"]}, "다른 이름이다"),
                        ({"heads": ["die"], "tokens": ["led"], "reads_as": "polymer.nope"}, "찾지 못했다")):
        layer = {"schema": 1, "units": "ton-mm-s", "overrides": {"semiconductor.syn_die": {"modifiers_add": [bad]}}}
        pt, issues = C.parse_layer(layer, "team", SPECS, TESTS)
        assert pt is not None, issues
        merged, issues = C.merge([pb, pt], SPECS)
        assert any(needle in i.message and i.layer == "team" for i in issues), [i.message for i in issues]
        assert merged.family("semiconductor.syn_die").modifiers == ()
    # 로컬 새 family도 자기 별칭에 modifiers를 줄 수 있다
    user = ({"schema": 1, "units": "ton-mm-s", "families": {"polymer.local_x": {
        "label_ko": "로컬 X", "aliases": ["xmat"], "modifiers": [{"heads": ["xmat"], "tokens": ["foam"]}]}}}, "user")
    cat = syn_catalog(user)
    assert M.classify(["xmat"], {}, None, cat).family_id == "polymer.local_x"
    assert M.classify(["xmat_foam"], {}, None, cat).candidates == ()


def test_not_alias_does_not_bleed_into_next_word():
    """not_alias 낱말 하나가 이름의 다음 낱말 첫 글자까지 걸친 우연(silicon + emc → 'silicone')은 막지 않는다 — 예전엔
    silicon_emc·silicon_encapsulant가 EMC medium + "경계 이름"(메모가 encapsulant를 원인으로 짚음)."""
    toks = C.normalize_name
    for name in ("silicon_emc", "Silicon-EMC", "silicon_encapsulant", "silicon_epoxy"):
        assert C.excluded_spans(toks(name), ["silicone"]) == (), name
    assert C.excluded_spans(toks("silicon_e"), ["silicone"]) == ((0, 2),)          # 글자가 딱 맞으면 그대로
    assert C.excluded_spans(toks("Silicon-Rubbers"), ["silicon_rubber"]) == ((0, 2),)   # 자기 토큰 경계면 접미 변형
    assert C.excluded_spans(toks("chip_capacitors"), ["chip_capacitor"]) == ((0, 2),)
    for name in ("silicon_emc", "silicon_encapsulant"):
        c = M.classify([name], {}, None, _BUILTIN)
        assert (c.family_id, c.confidence) == ("", "low"), c.candidates
        assert not any(x.boundary for x in c.ranked), name
    hits = M.name_scores(["muf"], _BUILTIN)
    assert (hits[E].boundary, hits[E].boundary_term) == (UF, "muf")
    hits = M.name_scores(["molded_underfills"], _BUILTIN)
    assert (hits[E].boundary, hits[E].boundary_term) == (UF, "molded_underfill")


# ---------------------------------------------------------------- K2 마지막 검증: 옆 낱말 규칙·복수형·한글 수식 토큰

@pytest.mark.parametrize("name", ["silicon_emcs", "Silicon-EMCs", "silicon_edge", "silicon_etch", "silicon_eq",
                                  "silicon_x", "silicon_emcs_1", "etch_silicon", "silicon_2_edge", "SILICON ELECTRODE"])
def test_unknown_word_next_to_silicon_caps_at_medium(name):
    """silicon·si 옆(숫자 건너뜀)에 위치·번호·순서가 아닌 모르는 글자 낱말이 붙으면 silicone 오타일 수 있어 실리콘 다이
    상한 medium("모르는 옆 낱말" — 기억 기본 끔). 수정 전(c86aea2): not_alias 붙여 쓰기 경계 수정으로 풀려 실리콘 다이 high."""
    c = M.classify([name], {}, None, _BUILTIN)
    assert (c.family_id, c.confidence) == (S, "medium"), c.candidates
    top = c.candidates[0]
    assert top.neighbor == "silicon" and top.cautions() == ("neighbor",) and top.capped
    assert "모르는 옆 낱말" in M.evidence_text(top)
    assert c.neighbors == (M.NeighborHit(S, "silicon", "builtin"),)
    # 값·위치가 실리콘 다이와 맞아도 high는 아니다
    c = M.classify([name], {"static_e": 1.69e5, "rho": 2.329e-9}, {"interlayer_thick"}, _BUILTIN)
    assert (c.family_id, c.confidence) == (S, "medium")


@pytest.mark.parametrize("name", ["si_die", "silicon_die", "silicon", "top_silicon", "silicon_1", "silicon_top",
                                  "bottom_silicon", "silicon_wafer", "Silicon Interposer", "silicon_a", "main_silicon",
                                  "silicon_2_top", "silicon_chip", "silicon_dies", "upper_silicon", "silicon 다이",
                                  "SI_DIE_1", "Si die", "die_si", "silicon_wafers", "si_die_top"])
def test_position_number_order_words_next_to_silicon_stay_high(name):
    """위치·번호·순서·다이 형태 낱말(카탈로그 known, 복수형 포함)과 숫자는 옆 낱말 규칙에 걸리지 않는다."""
    c = M.classify([name], {}, None, _BUILTIN)
    assert (c.family_id, c.confidence) == (S, "high"), c.candidates
    assert not c.neighbors and not c.candidates[0].cautions()


def test_unknown_neighbor_flags_whole_name_and_other_names():
    """옆 낱말 규칙이 걸린 이름의 다른 계열 일치도 확인 필요(si_encapsulant → EMC medium, 예전 high), silicon + 다른 계열
    별칭은 두 계열이 맞서 low(silicon_encapsulant·silicon_emc). 실리콘 다이가 다른 이름(층 이름 die)에서 깨끗하게 맞아도
    확인 필요(수식 토큰과 같은 규칙), 기억한 이름은 사람이 확정해서 high."""
    c = M.classify(["si_encapsulant"], {}, None, _BUILTIN)
    assert (c.family_id, c.confidence) == (E, "medium") and c.candidates[0].neighbor == "si", c.candidates
    for name in ("silicon_encapsulant", "silicon_emc", "Silicon-EMC"):
        c = M.classify([name], {}, None, _BUILTIN)
        assert (c.family_id, c.confidence) == ("", "low"), (name, c.candidates)
    for names in (["silicon_emcs", "die"], ["die", "silicon_emcs"]):
        c = M.classify(names, {}, None, _BUILTIN)
        assert (c.family_id, c.confidence) == (S, "medium") and c.candidates[0].neighbor == "silicon", names
    c = M.classify(["silicon_emcs"], {}, None, _BUILTIN, {"silicon_emcs": S})
    assert (c.family_id, c.confidence) == (S, "high") and not c.candidates[0].cautions()
    assert M.classify(["si_die", "top_silicon"], {}, None, _BUILTIN).confidence == "high"


def test_modifier_plurals_and_fuzzy_match_inside_modifier_span():
    """복수형 -ies·-es도 수식 토큰(die_epoxies → 다이 접착 medium, silicon_epoxies → low). 읽기 없는 규칙도 머리+수식 구간
    안의 다른 계열 유사·접두 일치를 버린다(silicon_encap의 encap ⊂ encapsulant, silicon_epoxy의 epoxy ⊂
    epoxy_molding_compound → EMC medium 아님). 정확 일치는 남는다(si_adhesive → 다이 접착 medium)."""
    assert M._plural("epoxies", ("epoxy",)) == "epoxy" and M._plural("glasses", ("glass",)) == "glass"
    assert M._plural("gels", ("gel",)) == "gel" and M._plural("dies", ("epoxy",)) == "" and M._plural("es", ("e",)) == ""
    for name in ("die_epoxies", "chip_epoxies", "Die-Epoxies", "epoxies_die"):
        c = M.classify([name], {}, None, _BUILTIN)
        assert (c.family_id, c.confidence) == (DA, "medium") and c.candidates[0].alias.endswith("+epoxy"), name
    for name in ("silicon_epoxies", "silicon_encap", "silicon_encaps", "silicon_epoxy", "silicon_encapsulated",
                 "silicon_encapsulation", "silicon_elastomeric", "silicon_emulsion", "silicon_enamel"):
        c = M.classify([name], {}, None, _BUILTIN)
        assert (c.family_id, c.confidence, c.candidates) == ("", "low", ()), (name, c.candidates)
        assert c.modified and c.modified[0].family_id == S, name
    c = M.classify(["si_adhesive"], {}, None, _BUILTIN)
    assert (c.family_id, c.confidence) == (DA, "medium")


@pytest.mark.parametrize("name, family, confidence", [
    ("다이 에폭시", DA, M_), ("다이 본딩", DA, M_), ("다이 접착", DA, M_), ("다이 페이스트", DA, M_), ("다이 필름", DA, M_),
    ("에폭시 다이", DA, M_), ("다이_에폭시_1", DA, M_), ("다이_테이프", None, L), ("다이 겔", None, L), ("다이 젤", None, L),
    ("다이 패드", None, L), ("die 에폭시", DA, M_), ("silicon 겔", None, L), ("다이", S, M_), ("다이 1", S, M_),
])
def test_korean_modifier_tokens(name, family, confidence):
    """한글 수식 토큰: 다이 + 에폭시·본딩·접착·페이스트·필름 = 다이 접착 읽기(medium), 겔·젤·패드·테이프 = 실리콘 다이 아님."""
    c = M.classify([name], {}, None, _BUILTIN)
    assert (c.family_id or None, c.confidence) == (family, confidence), c.candidates


def test_neighbor_rule_parse_union_and_local_extension():
    """옆 낱말 규칙(`known`)은 수식 토큰 규칙 목록에 둔다(지문: 옆 낱말이 없는 규칙은 칸 없음). 같은 머리의 규칙은 합치고,
    팀·사용자 층은 `modifiers_add`로 옆 낱말을 늘린다. known에는 그 계열 별칭(die)도 둘 수 있다."""
    rules = [{"heads": ["die", "silicon"], "tokens": ["gel"]}, {"heads": ["silicon"], "known": ["top", "die"]}]
    pl, issues = C.parse_layer(_mod_layer(rules), "builtin", SPECS, TESTS)
    assert pl is not None, issues
    cat, issues = C.merge([pl], SPECS)
    assert not issues, issues
    fam = cat.family("semiconductor.syn_die")
    assert fam.modifiers[1] == C.ModifierRule(("silicon",), (), "", "builtin", ("top", "die"))
    from ap_pkg_matfit.domain.hashing import to_jsonable
    assert "known" not in to_jsonable(fam.modifiers[0]) and to_jsonable(fam.modifiers[1])["known"] == ["top", "die"]
    for name in ("top_silicon", "silicon_die", "silicon_3", "silicon"):
        assert M.classify([name], {}, None, cat).confidence == "high", name
    c = M.classify(["silicon_bulk"], {}, None, cat)
    assert c.confidence == "medium" and c.candidates[0].neighbor == "silicon"
    assert M.classify(["silicon_gel"], {}, None, cat).candidates == ()          # 수식 토큰이 먼저
    team = ({"schema": 1, "units": "ton-mm-s", "overrides": {"semiconductor.syn_die": {"modifiers_add": [
        {"heads": ["silicon"], "known": ["bulk"]}]}}}, "team")
    pt, issues = C.parse_layer(team[0], "team", SPECS, TESTS)
    assert pt is not None, issues
    merged, issues = C.merge([pl, pt], SPECS)
    assert not issues, issues
    assert M.classify(["silicon_bulk"], {}, None, merged).confidence == "high"
    c = M.classify(["silicon_x"], {}, None, merged)
    assert c.confidence == "medium" and c.neighbors == (M.NeighborHit("semiconductor.syn_die", "silicon", "builtin"),)
    # 아래 층 규칙이 없으면 팀 층 규칙의 층이 기록된다
    only_team = C.merge([C.parse_layer(_mod_layer([{"heads": ["die"], "tokens": ["gel"]}]), "builtin", SPECS,
                                       TESTS)[0], pt], SPECS)[0]
    c = M.classify(["silicon_x"], {}, None, only_team)
    assert c.confidence == "medium" and c.neighbors == (M.NeighborHit("semiconductor.syn_die", "silicon", "team"),)
    assert M.classify(["silicon_bulk"], {}, None, only_team).confidence == "high"


def test_builtin_modifier_tokens_reject_empty_string():
    """기본 카탈로그 수식·옆 낱말 토큰에 빈 문자열이 없다(검사가 거부하므로 읽히면 없음)."""
    for f in _BUILTIN.families:
        for r in f.modifiers:
            assert all(r.tokens + r.known) and all(r.heads), r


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
    assert M.evidence_text(c.candidates[0]) == "다른 이름 emc · 값 2/2 · 위치 맞음"
    c = M.classify(["X1"], {"static_e": 9.0e5}, {"interlayer_thick"}, CAT)
    assert M.evidence_text(c.candidate("semiconductor.syn_die")) == "이름 근거 없음 · 값 0/1(한계 밖 1) · 위치 맞음"
    assert M.evidence_text(None) == "근거 없음"
