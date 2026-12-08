from __future__ import annotations

import numpy as np
import pytest

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.optimization import CandidateEvaluation, OptimizerState, SearchSpace
from ap_pkg_matfit.plugins.optimizers.lhs_search import LhsSearchFactory

SPACE = SearchSpace(("a.x", "b.y"), (0.0, 10.0), (1.0, 20.0), ("-", "MPa"))


def _all(opt, step):
    out = []
    while True:
        b = opt.ask(step)
        if not b:
            return out
        out.extend(b)


def _ce(c):
    return CandidateEvaluation(c.candidate_id, c.stage_id, c.parameters, (), (), "evaluated", 0.0)


def test_same_seed_same_samples():
    f = LhsSearchFactory()
    a = _all(f.create(SPACE, 5, 8, "s1"), 3)
    b = _all(f.create(SPACE, 5, 8, "s1"), 3)
    assert a == b
    assert [c.candidate_id for c in a] == [f"c{i:04d}" for i in range(1, 9)]
    assert a != _all(f.create(SPACE, 6, 8, "s1"), 3)


def test_bounds_and_stratification():
    n = 10
    cands = _all(LhsSearchFactory().create(SPACE, 1, n, "s1"), 100)
    for j, key in enumerate(SPACE.keys):
        v = np.array([c.parameters.get(key) for c in cands])
        lo, hi = SPACE.lower[j], SPACE.upper[j]
        assert ((v >= lo) & (v <= hi)).all()
        bins = np.floor((v - lo) / (hi - lo) * n).astype(int)
        assert sorted(bins.tolist()) == list(range(n))


def test_batch_size_does_not_change_order():
    f = LhsSearchFactory()
    assert _all(f.create(SPACE, 3, 7, "s1"), 1) == _all(f.create(SPACE, 3, 7, "s1"), 4)


def test_snapshot_restore_continues_identically():
    f = LhsSearchFactory()
    opt = f.create(SPACE, 9, 6, "s1")
    first = opt.ask(2)
    opt.tell([_ce(c) for c in first])
    restored = f.restore(opt.snapshot())
    assert restored.ask(4) == opt.ask(4)


def test_tell_errors():
    f = LhsSearchFactory()
    opt = f.create(SPACE, 9, 6, "s1")
    batch = opt.ask(2)
    opt.tell([_ce(batch[0])])
    with pytest.raises(MatfitError) as e:
        opt.tell([_ce(batch[0])])
    assert e.value.code == ErrorCode.INVALID_INPUT
    other = f.create(SPACE, 9, 6, "s1").ask(4)[3]
    with pytest.raises(MatfitError) as e:
        opt.tell([_ce(other)])
    assert e.value.code == ErrorCode.INVALID_INPUT
    # restore 후에도 이미 tell된 후보는 거부
    restored = f.restore(opt.snapshot())
    with pytest.raises(MatfitError):
        restored.tell([_ce(batch[0])])
    restored.tell([_ce(batch[1])])


def test_restore_hash_mismatch():
    f = LhsSearchFactory()
    snap = f.create(SPACE, 9, 6, "s1").snapshot()
    with pytest.raises(MatfitError) as e:
        f.restore(OptimizerState(snap.optimizer_ref, snap.seed + 1, snap.payload_json))
    assert e.value.code == ErrorCode.HASH_MISMATCH
