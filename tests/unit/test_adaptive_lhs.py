from __future__ import annotations

import json

import numpy as np
import pytest

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.optimization import CandidateEvaluation, OptimizerState, SearchSpace
from ap_pkg_matfit.plugins.optimizers.adaptive_lhs import (
    MAX_EXPANSIONS, OPTIMIZER_REF, AdaptiveLhs, AdaptiveLhsFactory, split_budget,
)
from ap_pkg_matfit.plugins.optimizers.lhs_search import LhsSearchFactory

SPACE = SearchSpace(("a.x", "b.y"), (0.0, 10.0), (1.0, 20.0), ("-", "MPa"),
                    (-5.0, 0.0), (6.0, 60.0))


def _ce(c, loss, status="evaluated"):
    return CandidateEvaluation(c.candidate_id, c.stage_id, c.parameters, (), (), status, loss)


def _run(opt, loss_fn, step=4, record=None):
    """파이프라인처럼 ask → 평가 → tell을 반복한다. 모든 후보를 돌려준다."""
    out = []
    while True:
        b = opt.ask(step)
        if not b:
            return out
        if record is not None:
            record.append(opt.box)
        out.extend(b)
        opt.tell([_ce(c, loss_fn(c.parameters)) for c in b])


def _vec(c, keys):
    return np.array([c.parameters.get(k) for k in keys])


def _quad(target, keys=SPACE.keys, scale=None):
    t = np.asarray(target, dtype=float)
    s = np.ones_like(t) if scale is None else np.asarray(scale, dtype=float)
    return lambda p: float(np.sum(((np.array([p.get(k) for k in keys]) - t) / s) ** 2))


@pytest.mark.parametrize("b, expected", [(12, (6, 3, 3)), (30, (15, 8, 7)), (3, (2, 1)), (1, (1,)),
                                         (2, (1, 1)), (4, (2, 1, 1)), (7, (4, 2, 1))])
def test_split_budget(b, expected):
    assert split_budget(b) == expected
    assert sum(split_budget(b)) == b


def test_split_budget_invalid():
    with pytest.raises(MatfitError):
        split_budget(0)


def test_deterministic_candidates_and_snapshot():
    f = AdaptiveLhsFactory()
    loss = _quad((0.3, 14.0))
    a, b = f.create(SPACE, 5, 12, "s1"), f.create(SPACE, 5, 12, "s1")
    ca, cb = _run(a, loss), _run(b, loss)
    assert ca == cb
    assert a.snapshot().payload_json.encode() == b.snapshot().payload_json.encode()
    assert [c.candidate_id for c in ca] == [f"c{i:04d}" for i in range(1, 13)]
    assert [c.index for c in ca] == list(range(12))
    assert ca != _run(f.create(SPACE, 6, 12, "s1"), loss)
    assert a.snapshot().optimizer_ref == OPTIMIZER_REF


@pytest.mark.parametrize("budget", [1, 3, 12, 30])
def test_budget_exactly_consumed(budget):
    opt = AdaptiveLhsFactory().create(SPACE, 2, budget, "s1")
    cands = _run(opt, _quad((0.5, 15.0)), step=5)
    assert len(cands) == budget
    assert opt.ask(10) == []


def test_round_ask_stops_until_told():
    opt = AdaptiveLhsFactory().create(SPACE, 2, 12, "s1")
    first = opt.ask(100)
    assert len(first) == 6
    assert opt.ask(5) == []  # 라운드 1 tell 전에는 다음 라운드가 없다
    opt.tell([_ce(c, 1.0) for c in first[:5]])
    assert opt.ask(5) == []
    opt.tell([_ce(first[5], 1.0)])
    assert len(opt.ask(5)) == 3


def test_candidates_inside_box_and_hard_bounds():
    keys = SPACE.keys
    for seed in range(5):
        opt = AdaptiveLhsFactory().create(SPACE, seed, 30, "s1")
        boxes: list = []
        cands = []
        loss = _quad((5.5, 58.0))  # 범위 밖(위쪽): 확장을 유도
        while True:
            b = opt.ask(4)
            if not b:
                break
            lo, hi = opt.box
            for c in b:
                v = _vec(c, keys)
                assert (v >= np.array(lo)).all() and (v <= np.array(hi)).all()
                assert (v >= np.array(SPACE.hard_lower)).all() and (v <= np.array(SPACE.hard_upper)).all()
            boxes.append(opt.box)
            cands.extend(b)
            opt.tell([_ce(c, loss(c.parameters)) for c in b])
        assert len(cands) == 30


def test_hard_bounds_default_to_original_bounds():
    space = SearchSpace(SPACE.keys, SPACE.lower, SPACE.upper, SPACE.units)
    opt = AdaptiveLhsFactory().create(space, 1, 30, "s1")
    cands = _run(opt, _quad((5.0, 50.0)))
    for c in cands:
        v = _vec(c, space.keys)
        assert (v >= np.array(space.lower)).all() and (v <= np.array(space.upper)).all()
    # 경계에 붙어 움직일 수 없으므로 확장은 없고 축소만 한다
    assert opt.expansions_used == 0
    assert [h["action"] for h in opt.history] == ["zoom", "zoom"]


def test_edge_best_expands_upper_and_at_most_twice():
    space = SearchSpace(("p",), (0.0,), (1.0,), ("-",), (-100.0,), (100.0,))
    loss = lambda p: -p.get("p")  # 항상 최대값이 최선 → 상한 가장자리
    # 라운드당 10개면 맨 위 층(u ≥ 0.9)에 표본이 반드시 있다
    opt = AdaptiveLhs(space, 3, 40, "s1", rounds=(10, 10, 10, 10))
    uppers = []
    while True:
        b = opt.ask(10)
        if not b:
            break
        uppers.append(opt.box[1][0])
        opt.tell([_ce(c, loss(c.parameters)) for c in b])
    actions = [h["action"] for h in opt.history]
    assert actions == ["expand", "expand", "zoom"]
    assert opt.expansions_used == MAX_EXPANSIONS
    assert uppers[1] > uppers[0] and uppers[2] > uppers[1]
    assert uppers[1] == pytest.approx(1.5) and uppers[2] == pytest.approx(2.0)
    lo3, hi3 = opt.history[2]["box_lower"][0], opt.history[2]["box_upper"][0]
    assert hi3 - lo3 == pytest.approx(0.5)


def test_expansion_clipped_by_hard():
    space = SearchSpace(("p",), (0.0,), (1.0,), ("-",), (0.0,), (1.2,))
    opt = AdaptiveLhs(space, 3, 30, "s1", rounds=(10, 10, 10))
    _run(opt, lambda p: -p.get("p"), step=10)
    h = opt.history
    assert h[0]["action"] == "expand"
    assert h[0]["box_upper"] == [1.2]
    assert h[0]["box_lower"] == [pytest.approx(0.5)]
    # 이미 hard 상한에 붙었으므로 두 번째는 축소
    assert h[1]["action"] == "zoom"


def test_center_best_zooms_half_width():
    space = SearchSpace(("p", "q"), (0.0, 0.0), (1.0, 2.0), ("-", "-"), (-9.0, -9.0), (9.0, 9.0))
    opt = AdaptiveLhs(space, 4, 6, "s1", rounds=(3, 3))
    loss = _quad((0.5, 1.0), keys=space.keys)
    first = opt.ask(3)
    best = min(first, key=lambda c: loss(c.parameters))
    opt.tell([_ce(c, loss(c.parameters)) for c in first])
    (lo_p, lo_q), (hi_p, hi_q) = opt.box
    assert opt.history[0]["action"] == "zoom"
    assert hi_p - lo_p == pytest.approx(0.5) and hi_q - lo_q == pytest.approx(1.0)
    assert lo_p >= 0.0 and hi_p <= 1.0 and lo_q >= 0.0 and hi_q <= 2.0
    bp, bq = best.parameters.get("p"), best.parameters.get("q")
    assert lo_p <= bp <= hi_p and lo_q <= bq <= hi_q


def test_no_evaluated_keeps_box():
    opt = AdaptiveLhs(SPACE, 1, 6, "s1", rounds=(3, 3))
    b = opt.ask(3)
    opt.tell([_ce(b[0], None, "not_evaluated"), _ce(b[1], 1e3, "constraint_violation"),
              _ce(b[2], None, "not_evaluated")])
    assert opt.history[0]["action"] == "keep"
    assert opt.box == (SPACE.lower, SPACE.upper)
    told = json.loads(opt.snapshot().payload_json)["told"]
    assert told == [["c0001", None], ["c0002", None], ["c0003", None]]


def test_constraint_violation_not_used_as_best():
    space = SearchSpace(("p",), (0.0,), (1.0,), ("-",), (-5.0,), (5.0,))
    opt = AdaptiveLhs(space, 2, 6, "s1", rounds=(3, 3))
    b = opt.ask(3)
    top = max(b, key=lambda c: c.parameters.get("p"))
    # 최대값 후보는 제약 위반(벌점 손실이 작게 들어와도 무시), 나머지 중 최선은 가운데
    evals = []
    for c in b:
        if c is top:
            evals.append(_ce(c, -1e9, "constraint_violation"))
        else:
            evals.append(_ce(c, abs(c.parameters.get("p") - 0.5)))
    opt.tell(evals)
    # 제약 위반 후보(상한 가장자리)를 최선으로 썼다면 확장했을 것이다
    assert opt.history[0]["action"] == "zoom"
    assert [top.candidate_id, None] in json.loads(opt.snapshot().payload_json)["told"]


@pytest.mark.parametrize("cut", [0, 2, 6, 7, 9, 10, 12])
def test_snapshot_restore_matches_uninterrupted(cut):
    f = AdaptiveLhsFactory()
    loss = _quad((5.5, 25.0))

    def drive(opt, start, stop, out):
        i = start
        while i < stop:
            b = opt.ask(min(2, stop - i))
            if not b:
                break
            out.extend(b)
            opt.tell([_ce(c, loss(c.parameters)) for c in b])
            i += len(b)
        return i

    ref = f.create(SPACE, 11, 12, "s1")
    full: list = []
    drive(ref, 0, 12, full)

    opt = f.create(SPACE, 11, 12, "s1")
    part: list = []
    done = drive(opt, 0, cut, part)
    snap = opt.snapshot()
    restored = f.restore(snap)
    assert restored.snapshot().payload_json == snap.payload_json
    drive(restored, done, 12, part)
    assert part == full
    assert restored.snapshot().payload_json == ref.snapshot().payload_json


def test_restore_mid_round_with_pending_tell():
    f = AdaptiveLhsFactory()
    loss = _quad((0.2, 12.0))
    ref = f.create(SPACE, 7, 12, "s1")
    a = ref.ask(6)
    ref.tell([_ce(c, loss(c.parameters)) for c in a[:4]])
    restored = f.restore(ref.snapshot())
    restored.tell([_ce(c, loss(c.parameters)) for c in a[4:]])
    ref.tell([_ce(c, loss(c.parameters)) for c in a[4:]])
    assert restored.ask(3) == ref.ask(3)


def test_restore_errors():
    f = AdaptiveLhsFactory()
    snap = f.create(SPACE, 9, 12, "s1").snapshot()
    with pytest.raises(MatfitError) as e:
        f.restore(OptimizerState(snap.optimizer_ref, snap.seed + 1, snap.payload_json))
    assert e.value.code == ErrorCode.HASH_MISMATCH
    with pytest.raises(MatfitError) as e:
        f.restore(OptimizerState("lhs_search@1", snap.seed, snap.payload_json))
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_tell_errors():
    f = AdaptiveLhsFactory()
    opt = f.create(SPACE, 9, 12, "s1")
    batch = opt.ask(2)
    opt.tell([_ce(batch[0], 1.0)])
    with pytest.raises(MatfitError) as e:
        opt.tell([_ce(batch[0], 1.0)])
    assert e.value.code == ErrorCode.INVALID_INPUT
    other = f.create(SPACE, 9, 12, "s1").ask(4)[3]
    with pytest.raises(MatfitError) as e:
        opt.tell([_ce(other, 1.0)])
    assert e.value.code == ErrorCode.INVALID_INPUT
    restored = f.restore(opt.snapshot())
    with pytest.raises(MatfitError):
        restored.tell([_ce(batch[0], 1.0)])
    restored.tell([_ce(batch[1], 1.0)])


def test_log_space_dimension_is_log_uniform():
    space = SearchSpace(("e",), (1e2,), (1e5,), ("MPa",))
    n = 30
    cands = AdaptiveLhs(space, 3, n, "s1", rounds=(n,)).ask(n)
    v = np.array([c.parameters.get("e") for c in cands])
    assert ((v >= 1e2) & (v <= 1e5)).all()
    bins = np.floor((np.log10(v) - 2.0) / 3.0 * n).astype(int)
    assert sorted(bins.tolist()) == list(range(n))
    # 선형이었다면 1e4 미만 비율이 ~10%; log 균등이면 2/3
    assert np.mean(v < 1e4) == pytest.approx(2 / 3, abs=0.05)


def test_linear_when_ratio_small_or_nonpositive():
    space = SearchSpace(("a", "b"), (1.0, -1.0), (5.0, 1e3), ("-", "-"))
    n = 20
    cands = AdaptiveLhs(space, 3, n, "s1", rounds=(n,)).ask(n)
    for j, k in enumerate(space.keys):
        v = np.array([c.parameters.get(k) for c in cands])
        lo, hi = space.lower[j], space.upper[j]
        bins = np.floor((v - lo) / (hi - lo) * n).astype(int)
        assert sorted(bins.tolist()) == list(range(n))


def test_log_space_expansion_moves_by_ratio():
    space = SearchSpace(("e",), (1e2,), (1e4,), ("MPa",), (1.0,), (1e8,))
    opt = AdaptiveLhs(space, 1, 20, "s1", rounds=(10, 10))
    _run(opt, lambda p: -np.log10(p.get("e")), step=10)
    h = opt.history[0]
    assert h["action"] == "expand"
    assert h["box_lower"][0] == pytest.approx(1e3)
    assert h["box_upper"][0] == pytest.approx(1e5)


def test_boundary_expansion_finds_out_of_range_optimum():
    # 참값 (5.0, 45.0)은 초기 범위 [0,1]×[10,20] 밖, hard 범위 안
    target = (5.0, 45.0)
    loss = _quad(target, scale=(1.0, 10.0))
    for seed in range(3):
        opt = AdaptiveLhsFactory().create(SPACE, seed, 30, "s1")
        cands = _run(opt, loss)
        assert opt.history[0]["action"] == "expand"
        assert any(u > s for u, s in zip(opt.history[0]["box_upper"], SPACE.upper))
        assert (max(c.parameters.get("a.x") for c in cands) > SPACE.upper[0]
                or max(c.parameters.get("b.y") for c in cands) > SPACE.upper[1])
        best_a = min(loss(c.parameters) for c in cands)
        best_l = min(loss(c.parameters) for c in _all_lhs(seed, 30))
        assert best_a < best_l


def _all_lhs(seed, n):
    opt = LhsSearchFactory().create(SPACE, seed, n, "s1")
    out = []
    while b := opt.ask(100):
        out.extend(b)
    return out


def test_zoom_beats_plain_lhs_on_average():
    target = (0.37, 13.3)
    loss = _quad(target, scale=(1.0, 10.0))
    a_best, l_best = [], []
    for seed in range(20):
        a_best.append(min(loss(c.parameters) for c in _run(AdaptiveLhsFactory().create(SPACE, seed, 30, "s1"), loss)))
        l_best.append(min(loss(c.parameters) for c in _all_lhs(seed, 30)))
    assert np.mean(a_best) < np.mean(l_best)


def test_invalid_space():
    with pytest.raises(MatfitError):
        AdaptiveLhsFactory().create(SearchSpace(("a",), (0.0,), (1.0,), ("-",), (0.5,), (2.0,)), 1, 4, "s")
    with pytest.raises(MatfitError):
        AdaptiveLhsFactory().create(SearchSpace((), (), (), ()), 1, 4, "s")
    with pytest.raises(MatfitError):
        AdaptiveLhsFactory().create(SPACE, 1, 0, "s")
