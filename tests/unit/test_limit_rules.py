"""단계 17 A — 사용자 절대 한계: 범위 규칙·검사, 탐색 공간 기록, 모든 적응형 최적화기가 한계를 넘지 않음."""
from __future__ import annotations

import json
import math

import numpy as np
import pytest

from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.materials import ParameterSpec
from ap_pkg_matfit.domain.objectives import Evaluation, MetricResult
from ap_pkg_matfit.domain.optimization import CandidateEvaluation, SearchSpace
from ap_pkg_matfit.domain.prescale import plan_shift
from ap_pkg_matfit.domain.search_bounds import check_bounds, effective_limits, key_bounds, limit_side
from ap_pkg_matfit.plugins.optimizers.adaptive_lhs import AdaptiveLhs, AdaptiveLhs2, AdaptiveLhs3

E = ParameterSpec("static_e", "MPa", 1e2, 5e5, None, "static", scale_kind="modulus")
ALPHA = ParameterSpec("hs_weight", "-", 0.0, 1.0, None, "static", bound_rule="fraction")


# ---------------------------------------------------------------- 범위 규칙·검사
def test_auto_range_is_clipped_to_user_limit():
    b = key_bounds(E, 1.0e4, None, (None, 1.5e4))
    assert (b.lower, b.upper, b.source, b.log) == (5.0e3, 1.5e4, "auto", True)
    assert (b.hard_lower, b.hard_upper) == (1e2, 1.5e4)
    assert b.limited and check_bounds("k", E, b) == []
    assert limit_side(E, b) == "upper"


def test_no_limit_keeps_model_hard_and_no_side():
    b = key_bounds(E, 1.0e4)
    assert (b.lower, b.upper, b.hard_lower, b.hard_upper) == (5.0e3, 2.0e4, 1e2, 5e5)
    assert not b.limited and limit_side(E, b) == ""


def test_limit_wider_than_model_does_not_narrow():
    b = key_bounds(E, 1.0e4, None, (1.0, 1.0e7))
    assert (b.hard_lower, b.hard_upper) == (1e2, 5e5)
    assert b.limited and limit_side(E, b) == "" and check_bounds("k", E, b) == []


def test_no_initial_uses_effective_limit_with_limit_source():
    b = key_bounds(E, None, None, (2.0e3, 3.0e4))
    assert (b.lower, b.upper, b.source) == (2.0e3, 3.0e4, "limit")
    assert limit_side(E, b) == "both"


def test_fraction_rule_clipped_to_limit():
    b = key_bounds(ALPHA, 0.5, None, (0.4, None))
    assert (b.lower, b.upper, b.source, b.log) == (0.4, pytest.approx(0.8), "auto", False)


@pytest.mark.parametrize("limit, word", [
    ((2.0e4, 1.0e4), "하한 < 상한"),
    ((6.0e5, None), "겹치지 않습니다"),
    ((None, 50.0), "겹치지 않습니다"),
    ((math.inf, None), "유한"),
])
def test_bad_limits_are_errors(limit, word):
    b = key_bounds(E, 1.0e4, None, limit)
    errs = check_bounds("k", E, b)
    assert errs and word in errs[0]
    assert effective_limits(E, limit) == (1e2, 5e5)              # 잘못된 한계는 자르지 않는다(오류로 막는다)


def test_initial_outside_limit_is_error():
    errs = check_bounds("k", E, key_bounds(E, 1.0e4, None, (None, 8.0e3)))
    assert errs and "절대 한계" in errs[0] and "초기값" in errs[0]


def test_manual_range_outside_limit_is_error():
    errs = check_bounds("k", E, key_bounds(E, 1.0e4, (5.0e3, 2.0e4), (None, 1.5e4)))
    assert errs and "절대 한계" in errs[0]
    assert check_bounds("k", E, key_bounds(E, 1.0e4, (5.0e3, 1.2e4), (None, 1.5e4))) == []


# ---------------------------------------------------------------- 탐색 공간 기록
def test_search_space_limited_field_is_omitted_when_empty_and_round_trips():
    plain = SearchSpace(("a.static_e",), (5e3,), (2e4,), ("MPa",), (1e2,), (5e5,), (1e4,), (True,), ("auto",))
    assert "limited" not in json.dumps(to_jsonable(plain))
    assert plain.limit_sides() == ((False,), (False,))
    lim = SearchSpace(("a.static_e",), (5e3,), (1.5e4,), ("MPa",), (1e2,), (1.5e4,), (1e4,), (True,), ("auto",),
                      limited=("upper",))
    back = SearchSpace.from_jsonable(to_jsonable(lim))
    assert back == lim and back.limit_sides() == ((False,), (True,))


# ---------------------------------------------------------------- 최적화기: 정답이 한계 밖이어도 넘지 않음
KEY = "a.static_e"
X0 = 1.0e4
TRUTH = 4.0e4           # 초기값의 4배: 자동 범위(×0.5~×2) 밖(재중심 멈춤 기준 5배 안)
CAP = 1.5e4             # 사용자 절대 상한(정답보다 낮다)


def _space(cap=None):
    hi = min(2 * X0, cap) if cap else 2 * X0
    return SearchSpace((KEY,), (X0 / 2,), (hi,), ("MPa",), (1e2,), (cap or 5e5,), (X0,), (True,), ("auto",),
                       ("modulus",), ("upper",) if cap else ())


def _ce(c, truth):
    r = c.parameters.get(KEY) / truth                                   # 해석/시험 강성(강성 ∝ E)
    loss = abs(math.log10(r))
    rel = (r - 1.0) * 100.0
    ev = Evaluation("c1", (MetricResult("stiffness", "N/mm", 1.0, r, rel, "pass" if abs(rel) < 5 else "fail"),),
                    None, None, "evaluated", loss)
    return CandidateEvaluation(c.candidate_id, c.stage_id, c.parameters, (), (ev,), "evaluated", loss)


def _drive(opt, truth, step=3):
    seen, notes = [], []
    while True:
        b = opt.ask(step)
        if not b:
            return seen, notes
        seen.extend(b)
        opt.tell([_ce(c, truth) for c in b])
        if hasattr(opt, "take_notes"):
            notes.extend(opt.take_notes())


@pytest.mark.parametrize("cls", [AdaptiveLhs, AdaptiveLhs2, AdaptiveLhs3])
def test_without_limit_optimizers_leave_the_starting_range(cls):
    seen, _ = _drive(cls(_space(), 3, 24, "s1"), TRUTH)
    assert max(c.parameters.get(KEY) for c in seen) > 2.0 * X0          # 지금 동작: 시작 범위를 넘어간다


@pytest.mark.parametrize("cls", [AdaptiveLhs, AdaptiveLhs2, AdaptiveLhs3])
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_no_candidate_ever_crosses_user_limit(cls, seed):
    opt = cls(_space(CAP), seed, 24, "s1")
    seen, _ = _drive(opt, TRUTH)
    assert len(seen) == 24
    assert max(c.parameters.get(KEY) for c in seen) <= CAP
    assert max(c.parameters.get(KEY) for c in seen) > 0.9 * CAP          # 한계 가까이까지는 간다
    assert opt.box[1][0] <= CAP


def test_adaptive3_notes_user_limit_hits():
    _seen, notes = _drive(AdaptiveLhs3(_space(CAP), 5, 24, "s1"), TRUTH)
    assert any(n.startswith("절대 한계 도달") for n in notes)                # 재중심이 한계에 막힘
    assert any(n.startswith("절대 한계에 닿음") for n in notes)             # 라운드 끝 최선점이 한계에 붙음
    assert not any(n.startswith("물리 한계") for n in notes)


def test_adaptive3_unlimited_has_no_limit_notes():
    _seen, notes = _drive(AdaptiveLhs3(_space(), 5, 24, "s1"), TRUTH)
    assert not any("절대 한계" in n for n in notes)


def test_plan_shift_splits_model_and_user_limit_notes():
    t = np.log10
    args = ((KEY,), ("modulus",), (True,), (True,), (t(1e4),), (t(5e3),), (t(2e4),))
    errors = {"stiffness": t(3.5)}                                     # log(시험/해석) → ×3.5 위로
    model = plan_shift(*args, (t(1e2),), (t(2.5e4),), errors)
    user = plan_shift(*args, (t(1e2),), (t(2.5e4),), errors, limited=((False,), (True,)))
    assert any(n.startswith("물리 한계 도달") for n in model.notes)
    assert any(n.startswith("절대 한계 도달") for n in user.notes)
    assert not any(n.startswith("물리 한계") for n in user.notes)
    assert user.box_hi == model.box_hi and 10 ** user.box_hi[0] == pytest.approx(2.5e4)
