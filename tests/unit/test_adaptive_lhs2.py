"""adaptive_lhs@2: 상위 k점 기반 차원별 축소, 기준 충족·정체 시 조기 종료, 스냅샷 복원."""
from __future__ import annotations

import numpy as np

from ap_pkg_matfit.domain.objectives import Evaluation, MetricResult
from ap_pkg_matfit.domain.optimization import CandidateEvaluation, SearchSpace
from ap_pkg_matfit.plugins.optimizers.adaptive_lhs import AdaptiveLhs
from ap_pkg_matfit.plugins.optimizers.adaptive_lhs import MIN_WIDTH, AdaptiveLhs2, AdaptiveLhs2Factory

SPACE = SearchSpace(("a.x", "b.y"), (0.0, 0.0), (1.0, 1.0), ("-", "-"))


def _ce(c, loss, ok=False):
    v = "pass" if ok else "fail"
    ev = Evaluation("c1", (MetricResult("max_load", "N", 1.0, 1.0, 0.0, v),), None, None, "evaluated", loss)
    return CandidateEvaluation(c.candidate_id, c.stage_id, c.parameters, (), (ev,), "evaluated", loss)


def _run(opt, loss_fn, ok_fn=lambda loss: False, step=4):
    out = []
    while True:
        b = opt.ask(step)
        if not b:
            return out
        out.extend(b)
        opt.tell([_ce(c, loss_fn(c.parameters), ok_fn(loss_fn(c.parameters))) for c in b])


def _aniso(p):
    """a.x에 민감, b.y에 둔감한 손실(최소 0.6, 0.5 근처)."""
    return 100.0 * (p.get("a.x") - 0.6) ** 2 + 0.01 * (p.get("b.y") - 0.5) ** 2


def test_topk_zoom_keeps_insensitive_dimension_wider():
    opt = AdaptiveLhs2(SPACE, 7, 40, "s1")
    _run(opt, _aniso)
    zooms = [h for h in opt.history if h["action"] == "zoom_topk"]
    assert zooms and all(h["top_k"] >= 2 for h in zooms)
    lo, hi = np.array(zooms[0]["box_lower"]), np.array(zooms[0]["box_upper"])
    w = hi - lo
    assert w[1] > w[0]                                   # 둔감한 b.y가 더 넓게 남는다
    assert np.all(w >= MIN_WIDTH * 1.0 - 1e-12)           # 첫 축소: 현재 폭(1.0)의 25% 이상


def test_topk_zoom_finds_optimum_no_worse_than_v1():
    best2 = min(_aniso(c.parameters) for c in _run(AdaptiveLhs2(SPACE, 3, 30, "s1"), _aniso))
    best1 = min(_aniso(c.parameters) for c in _run(AdaptiveLhs(SPACE, 3, 30, "s1"), _aniso))
    assert best2 <= best1 * 1.5 + 1e-9


def test_early_stop_when_passing_and_stalled():
    flat = lambda p: 1.0                                  # noqa: E731 - 개선 없음
    opt = AdaptiveLhs2(SPACE, 1, 40, "s1")
    out = _run(opt, flat, ok_fn=lambda loss: True)
    assert opt.stopped and len(out) < 40                  # 1라운드(20) + 2라운드(10) 뒤 멈춤
    assert len(out) == 30 and opt.history[-1]["action"] == "stop"


def test_no_early_stop_without_pass():
    opt = AdaptiveLhs2(SPACE, 1, 40, "s1")
    out = _run(opt, lambda p: 1.0, ok_fn=lambda loss: False)
    assert not opt.stopped and len(out) == 40


def test_snapshot_restore_continues_identically():
    f = AdaptiveLhs2Factory()
    a = f.create(SPACE, 11, 24, "s1")
    b0 = a.ask(12)
    a.tell([_ce(c, _aniso(c.parameters)) for c in b0])
    st = a.snapshot()
    assert st.optimizer_ref == "adaptive_lhs@2"
    b = f.restore(st)
    assert b.snapshot().payload_json == st.payload_json
    ra, rb = a.ask(6), b.ask(6)
    assert [c.parameters.values for c in ra] == [c.parameters.values for c in rb]
