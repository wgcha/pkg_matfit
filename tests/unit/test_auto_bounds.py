"""stage14: 초기값 기준 자동 탐색 범위 규칙과 최적화기 초기점."""
from __future__ import annotations

import json

import numpy as np
import pytest

from ap_pkg_matfit.domain.optimization import CandidateEvaluation, SearchSpace
from ap_pkg_matfit.domain.search_bounds import check_bounds, key_bounds
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from ap_pkg_matfit.plugins.optimizers.adaptive_lhs import AdaptiveLhs2Factory, AdaptiveLhsFactory
from ap_pkg_matfit.plugins.optimizers.lhs_search import LhsSearchFactory

SPECS = {s.name: s for s in PlasticErosion().parameters()}


def test_ratio_rule_log_and_clipped():
    b = key_bounds(SPECS["static_e"], 2.0e4)
    assert (b.lower, b.upper, b.source, b.log) == (1.0e4, 4.0e4, "auto", True)
    hi = key_bounds(SPECS["static_e"], 4.0e5)                 # 모델 한계 5e5로 자름
    assert hi.upper == SPECS["static_e"].upper and hi.lower == 2.0e5
    n = key_bounds(SPECS["swift_n"], 0.8)
    assert n.lower == pytest.approx(0.4) and n.upper == SPECS["swift_n"].upper


def test_fraction_rule_for_alpha():
    b = key_bounds(SPECS["hs_weight"], 0.9)
    assert (b.lower, b.upper, b.log) == (pytest.approx(0.6), 1.0, False)


def test_no_initial_or_zero_falls_back_to_model_range():
    for spec, x0 in ((SPECS["etan"], 0.0), (SPECS["sigma_y"], None)):
        b = key_bounds(spec, x0)
        assert (b.lower, b.upper, b.source) == (spec.lower, spec.upper, "model")


def test_manual_wins_and_initial_outside_is_error():
    b = key_bounds(SPECS["static_e"], 2.0e4, (1.0e3, 5.0e3))
    assert (b.lower, b.upper, b.source) == (1.0e3, 5.0e3, "manual")
    assert any("초기값" in e for e in check_bounds("emc.static_e", SPECS["static_e"], b))
    assert not check_bounds("emc.static_e", SPECS["static_e"], key_bounds(SPECS["static_e"], 2.0e4))
    over = key_bounds(SPECS["static_e"], 2.0e4, (1.0e4, 1.0e6))
    assert any("한계" in e for e in check_bounds("k", SPECS["static_e"], over))


SPACE0 = SearchSpace(("a.e", "a.w"), (1.0e4, 0.6), (4.0e4, 1.0), ("MPa", "1"), (1e2, 0.0), (5e5, 1.0),
                     initial=(2.0e4, 0.9), log_scale=(True, False), sources=("auto", "auto"))


def _ce(c, loss=1.0):
    return CandidateEvaluation(c.candidate_id, c.stage_id, c.parameters, (), (), "evaluated", loss)


@pytest.mark.parametrize("factory", [LhsSearchFactory(), AdaptiveLhsFactory(), AdaptiveLhs2Factory()])
def test_first_candidate_is_initial_and_restore_identical(factory):
    opt = factory.create(SPACE0, 7, 8, "s1")
    first = opt.ask(3)
    assert first[0].parameters.as_dict() == {"a.e": 2.0e4, "a.w": 0.9}
    for c in first[1:]:
        p = c.parameters.as_dict()
        assert 1.0e4 <= p["a.e"] <= 4.0e4 and 0.6 <= p["a.w"] <= 1.0
    opt.tell([_ce(c) for c in first])
    st = opt.snapshot()
    assert json.loads(st.payload_json)["space"]["initial"] == [2.0e4, 0.9]
    again = factory.restore(st)
    assert [c.parameters for c in again.ask(8)] == [c.parameters for c in opt.ask(8)]


def test_log_scale_centres_box_on_initial():
    """log 눈금 ×0.5~×2 상자: 표본의 log 평균이 초기값 근처(선형이면 1.25배 쪽으로 치우친다)."""
    sp = SearchSpace(("a.e",), (1.0e4,), (4.0e4,), ("MPa",), initial=(2.0e4,), log_scale=(True,))
    xs = [c.parameters.as_dict()["a.e"] for c in LhsSearchFactory().create(sp, 3, 400, "s").ask(400)]
    assert 10 ** np.mean(np.log10(xs)) == pytest.approx(2.0e4, rel=0.02)


def test_old_space_without_new_fields_unchanged():
    old = SearchSpace(("a.x",), (1.0,), (100.0,), ("-",))
    raw = json.loads(LhsSearchFactory().create(old, 1, 4, "s").snapshot().payload_json)["space"]
    assert "initial" not in raw and "log_scale" not in raw
    xs = [c.parameters.as_dict()["a.x"] for c in LhsSearchFactory().create(old, 1, 4, "s").ask(4)]
    rng = np.random.default_rng(1)
    u = (rng.permutation(4) + rng.random(4)) / 4
    assert xs == list(1.0 + u * 99.0)                     # lhs_search@1: 선형 그대로(비트 동일)


def test_default_limit_per_side_user_wins():
    """단계 22 K1: 기본 절대 한계(카탈로그)는 사용자 한계가 없는 쪽에만 쓰고, 출처를 쪽마다 남긴다."""
    from ap_pkg_matfit.domain.search_bounds import key_bounds as kb
    from ap_pkg_matfit.domain.search_bounds import limit_side
    spec = SPECS["static_e"]
    b = kb(spec, 2.0e4, None, None, (5.0e3, 6.0e4))
    assert b.limit == (5.0e3, 6.0e4) and b.limit_origin == ("catalog", "catalog")
    assert (b.hard_lower, b.hard_upper) == (5.0e3, 6.0e4) and b.source == "auto"
    assert limit_side(spec, b) == "both"
    b = kb(spec, 2.0e4, None, (None, 2.0e5), (5.0e3, 6.0e4))
    assert b.limit == (5.0e3, 2.0e5) and b.limit_origin == ("catalog", "user")
    b = kb(spec, 2.0e4, None, (1.0e3, None), None)
    assert b.limit_origin == ("user", "") and b.limit == (1.0e3, None)
    b0 = kb(spec, 2.0e4)
    assert b0.limit_origin == ("", "") and b0 == kb(spec, 2.0e4, None, None, None)


def test_flipped_per_side_merge_names_cause_and_auto_range_stays_inside_user_limit():
    """단계 22 K1 재검증 메모3: 사용자 상한만 카탈로그 하한보다 낮게 주면 쪽별 병합(사용자 쪽이 이김)은 [카탈로그 하한 ~
    사용자 상한]으로 뒤집힌다. 병합 규칙은 그대로, 오류는 사용자가 넣지 않은 숫자만 보이지 않고 원인을 말하고, 자동 범위·
    유효 한계는 사용자 한계를 넘지 않는다(합성 값)."""
    from ap_pkg_matfit.domain.search_bounds import LIMIT_CONFLICT_GUIDE, check_limit, limit_conflict
    spec = SPECS["static_e"]
    b = key_bounds(spec, 2500.0, None, (None, 3000.0), (4800.0, 8.0e4))
    assert b.limit == (4800.0, 3000.0) and b.limit_origin == ("catalog", "user")     # 병합 규칙 그대로
    assert b.source == "auto" and (b.lower, b.upper) == (1250.0, 3000.0)               # 자동 범위 ≤ 사용자 상한
    assert b.hard_upper == 3000.0 and b.hard_lower == spec.lower
    errs = check_bounds("emc.static_e", spec, b, "syn_src_a, syn_src_b")
    assert errs == ["emc.static_e: 사용자 상한 3000이 참고값표 하한 4800(syn_src_a, syn_src_b)보다 낮음 → "
                    + LIMIT_CONFLICT_GUIDE]
    assert "하한 < 상한" not in errs[0] and "확정값·승인에서 물리적으로 불가능한 값으로 막힙니다" in LIMIT_CONFLICT_GUIDE
    # 반대쪽: 사용자 하한이 참고값표 상한보다 높음, 출처 없으면 괄호 없음
    b = key_bounds(spec, 2.0e5, None, (1.5e5, None), (5.0e3, 1.0e5))
    assert b.limit == (1.5e5, 1.0e5) and b.lower >= 1.5e5 and b.hard_lower == 1.5e5
    assert check_bounds("k", spec, b) == [f"k: 사용자 하한 150000이 참고값표 상한 100000보다 높음 → {LIMIT_CONFLICT_GUIDE}"]
    # 같은 값(하한 = 상한)도 원인 문구
    assert limit_conflict((3000.0, 3000.0), ("catalog", "user")).startswith("사용자 상한 3000이 참고값표 하한 3000보다 높지 않음")
    # 사용자 한계끼리 뒤집힘·카탈로그끼리는 예전 문구 그대로
    assert limit_conflict((5.0e3, 3.0e3), ("user", "user")) == ""
    assert check_limit("k", spec, (5.0e3, 3.0e3), ("user", "user")) == ["k: 절대 한계는 하한 < 상한이어야 합니다 [5000 ~ 3000]"]
    assert check_limit("k", spec, (5.0e3, 3.0e3)) == ["k: 절대 한계는 하한 < 상한이어야 합니다 [5000 ~ 3000]"]
    # 뒤집히지 않은 병합은 예전과 같다
    ok = key_bounds(spec, 2500.0, None, (None, 3000.0), (1000.0, 9.0e4))
    assert ok.limit == (1000.0, 3000.0) and (ok.hard_lower, ok.hard_upper) == (1000.0, 3000.0)
    assert check_bounds("k", spec, ok, "syn_src_a") == []


def test_search_space_new_fields_omitted_and_roundtrip():
    """단계 22 K1: limit_origins·origins는 기본값이면 JSON에서 빠지고, 있으면 from_jsonable이 되읽는다."""
    from ap_pkg_matfit.domain.hashing import to_jsonable
    sp = SearchSpace(("a.static_e",), (1.0,), (2.0,), ("MPa",), (0.5,), (3.0,))
    j = to_jsonable(sp)
    assert "limit_origins" not in j and "origins" not in j
    sp2 = SearchSpace(("a.static_e",), (1.0,), (2.0,), ("MPa",), (0.5,), (3.0,), limit_origins=(("catalog", "user"),),
                      origins=("catalog",))
    back = SearchSpace.from_jsonable(json.loads(json.dumps(to_jsonable(sp2))))
    assert back == sp2
