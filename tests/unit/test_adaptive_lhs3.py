"""adaptive_lhs@3: 초기점 재중심(확인 평가·2단계·되돌림·멈춤), 재중심 조건, SRSM 패닝·진동 감쇠, 스냅샷 복원."""
from __future__ import annotations

import math

import numpy as np
import pytest

from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.objectives import Evaluation, MetricResult
from ap_pkg_matfit.domain.optimization import CandidateEvaluation, OptimizerState, SearchSpace
from ap_pkg_matfit.plugins.optimizers.adaptive_lhs import GAMMA_OSC, AdaptiveLhs3, AdaptiveLhs3Factory

X0 = (1.0e4, 2.0e4)


def _space(x0=X0, sources=("auto", "auto"), kinds=("modulus", "modulus"), width=2.0):
    lo = tuple(x / width for x in x0)
    hi = tuple(x * width for x in x0)
    return SearchSpace(("a.static_e", "b.static_e"), lo, hi, ("MPa", "MPa"), (1e2, 1e2), (5e5, 5e5),
                       tuple(x0), (True, True), sources, kinds)


def _stiffness(truth, expo=1.0):
    """시험 강성 1, 해석 강성 = (Π x/t)^(expo/2): 두 층 E를 같은 비율로 옮기면 expo승."""
    def f(p):
        r = math.prod(p.get(k) / t for k, t in zip(("a.static_e", "b.static_e"), truth))
        return r ** (expo / 2.0)
    return f


def _ce(c, sim, status="evaluated"):
    if status != "evaluated":
        ev = Evaluation("c1", (), None, None, "not_evaluated", None, ("X",))
        return CandidateEvaluation(c.candidate_id, c.stage_id, c.parameters, (), (ev,), "not_evaluated", None)
    rel = (sim - 1.0) * 100.0
    v = "pass" if abs(rel) < 5.0 else "fail"
    ev = Evaluation("c1", (MetricResult("stiffness", "N/mm", 1.0, sim, rel, v),), None, None, "evaluated",
                    abs(math.log10(sim)))
    return CandidateEvaluation(c.candidate_id, c.stage_id, c.parameters, (), (ev,), "evaluated", abs(math.log10(sim)))


def _run(opt, sim_fn, step=4, restore_every=False):
    out = []
    notes: list[str] = []
    fac = AdaptiveLhs3Factory()
    while True:
        if restore_every:
            opt = fac.restore(opt.snapshot())
        b = opt.ask(step)
        if not b:
            return out, notes, opt
        out.extend(b)
        if restore_every:
            opt = fac.restore(opt.snapshot())
        opt.tell([_ce(c, sim_fn(c.parameters)) for c in b])
        notes.extend(opt.take_notes())


def test_recenters_before_doe_and_doe_box_contains_truth():
    truth = (2.5e4, 5.0e4)                                     # 초기값의 2.5배(×0.5~×2 상자 밖)
    opt = AdaptiveLhs3(_space(), 7, 20, "s1")
    sim = _stiffness(truth)
    b1 = opt.ask(4)
    assert [c.candidate_id for c in b1] == ["c0001"]            # 초기점만 먼저
    assert b1[0].parameters.get("a.static_e") == pytest.approx(X0[0])
    opt.tell([_ce(c, sim(c.parameters)) for c in b1])
    notes = opt.take_notes()
    assert notes and notes[0].startswith("범위 이동 1단계")
    b2 = opt.ask(4)
    assert [c.candidate_id for c in b2] == ["c0002"]            # 확인 평가 1회
    assert b2[0].parameters.get("a.static_e") == pytest.approx(truth[0])
    opt.tell([_ce(c, sim(c.parameters)) for c in b2])
    assert any("채택" in n for n in opt.take_notes())
    assert opt.phase == "doe"
    b3 = opt.ask(4)
    assert len(b3) == 4 and b3[0].candidate_id == "c0003"
    lo, hi = opt.box
    assert lo[0] < truth[0] < hi[0] and lo[1] < truth[1] < hi[1]
    assert hi[0] / lo[0] == pytest.approx(4.0)                  # 폭 유지
    out, _notes, opt = _run(opt, sim)
    assert len(b1 + b2 + b3) + len(out) <= 20


def test_two_steps_with_measured_slope():
    truth = (4.0e4, 8.0e4)                                     # 4배, 실제 지수 0.6(기본 가정 1)
    out, notes, opt = _run(AdaptiveLhs3(_space(), 3, 24, "s1"), _stiffness(truth, 0.6))
    moves = [n for n in notes if n.startswith("범위 이동") and "단계" in n]
    assert len(moves) == 2, notes
    assert out[2].parameters.get("a.static_e") == pytest.approx(truth[0], rel=1e-6)   # 2단계 확인점 = 정답
    assert [h["event"] for h in opt.probe_log][:4] == ["move", "judge", "move", "judge"]


def test_no_move_inside_inner_half_costs_nothing_extra():
    out, notes, opt = _run(AdaptiveLhs3(_space(), 5, 20, "s1"), _stiffness((1.2e4, 2.4e4)))
    assert any(n.startswith("범위 유지") for n in notes)
    assert out[1].candidate_id == "c0002" and len(out) <= 20
    assert opt.box[0][0] <= X0[0] * 0.5 + 1e-9 or opt.history     # DOE는 원래 상자에서 시작


def test_over_five_times_stops_stage():
    opt = AdaptiveLhs3(_space(), 1, 20, "s1")
    b = opt.ask(4)
    opt.tell([_ce(c, 1.0 / 6.0) for c in b])
    assert any("멈춤" in n and "단위" in n for n in opt.take_notes())
    assert opt.ask(4) == [] and opt.stopped


def test_shape_problem_keeps_box():
    opt = AdaptiveLhs3(_space(), 1, 20, "s1")
    box0 = opt.box
    b = opt.ask(4)
    opt.tell([_ce(c, 1.0, status="not_evaluated") for c in b])
    assert any(n.startswith("범위 유지") for n in opt.take_notes())
    assert opt.phase == "doe" and opt.box == box0 and len(opt.ask(4)) == 4


def test_insensitive_response_reverts_and_widens_toward_move():
    opt = AdaptiveLhs3(_space(), 1, 20, "s1")
    box0 = opt.box
    for _ in range(2):
        b = opt.ask(4)
        opt.tell([_ce(c, 1.0 / 2.5) for c in b])               # 변수와 무관한 응답
    notes = opt.take_notes()
    assert any("되돌림" in n for n in notes), notes
    lo, hi = opt.box
    assert lo == pytest.approx(box0[0]) and hi[0] == pytest.approx(box0[1][0] * 2.5)


def test_no_probe_for_manual_small_budget_or_legacy_space():
    for space, budget in ((_space(sources=("manual", "manual")), 20), (_space(), 6),
                          (SearchSpace(("a.static_e",), (5e3,), (2e4,), ("MPa",)), 20)):
        opt = AdaptiveLhs3(space, 1, budget, "s1")
        assert opt.phase == "doe" and len(opt.ask(4)) == min(4, math.ceil(budget / 2))


def test_manual_range_gets_suggestion_from_initial_point():
    opt = AdaptiveLhs3(_space(sources=("manual", "manual")), 1, 20, "s1")
    sim = _stiffness((3.0e4, 6.0e4))
    b = opt.ask(4)
    assert b[0].parameters.get("a.static_e") == pytest.approx(X0[0])   # c0001 = 초기값(@2와 같음)
    opt.tell([_ce(c, sim(c.parameters)) for c in b])
    assert any(n.startswith("제안:") for n in opt.take_notes())
    assert opt.box == (tuple(x / 2 for x in X0), tuple(x * 2 for x in X0))   # 옮기지 않음


def test_srsm_pan_keeps_width_and_oscillation_shrinks():
    space = SearchSpace(("a.x", "b.y"), (0.0, 0.0), (1.0, 1.0), ("-", "-"), (-10.0, -10.0), (10.0, 10.0))
    opt = AdaptiveLhs3(space, 2, 40, "s1")
    _run(opt, lambda p: 10.0 ** (abs(p.get("a.x") - 1.4) + abs(p.get("b.y") - 0.5)), step=40)
    pans = [h for h in opt.history if h["action"].startswith("pan")]
    assert pans, opt.history
    h = pans[0]
    assert h["box_upper"][0] - h["box_lower"][0] == pytest.approx(1.0)       # 가장자리 축: 폭 유지
    assert h["box_upper"][0] > 1.0                                         # 위로 이동
    # 이동 방향 반전 → γ_osc만큼 축소
    opt2 = AdaptiveLhs3(space, 2, 40, "s1")
    opt2._d_prev = np.array([-1.0, 0.0])
    assert opt2._pan(np.array([0.99, 0.5]))
    lo, hi = opt2.box
    assert opt2.history[-1]["action"] == "pan_osc"
    assert hi[0] - lo[0] == pytest.approx(GAMMA_OSC, rel=0.01)                 # c = -0.98 → γ ≈ γ_osc


def test_snapshot_restore_at_every_step_is_identical():
    sim = _stiffness((4.0e4, 8.0e4), 0.6)
    ref, _n, _o = _run(AdaptiveLhs3(_space(), 11, 24, "s1"), sim)
    again, _n, _o = _run(AdaptiveLhs3(_space(), 11, 24, "s1"), sim, restore_every=True)
    assert [(c.candidate_id, c.parameters) for c in ref] == [(c.candidate_id, c.parameters) for c in again]


def test_restore_rejects_other_ref():
    with pytest.raises(MatfitError):
        AdaptiveLhs3Factory().restore(OptimizerState("adaptive_lhs@2", 1, "{}"))
