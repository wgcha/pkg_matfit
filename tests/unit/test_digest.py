"""결과 요약 계산(domain/digest, 단계 20 §6.3): 경계 위치, 수렴, 식별성, 구간 오차, 플래그·반올림 결정성."""
from __future__ import annotations

import math

import numpy as np
import pytest

from ap_pkg_matfit.domain import digest as D
from ap_pkg_matfit.domain.prescale import STOP_NOTE, plan_shift
from ap_pkg_matfit.domain.run_view import ParamRow


# ---------------------------------------------------------------- 경계 위치

@pytest.mark.parametrize("value,at_bound", [(1.0, True), (1.1, False), (50.0, False), (98.9, False), (99.0, True),
                                            (0.0, True), (100.0, True), (-5.0, True)])
def test_pos_and_at_bound_follow_one_percent_rule(value, at_bound):
    (p,) = D.param_positions({"k.e": value}, {"k.e": (0.0, 100.0)})
    assert p.pos == pytest.approx(value / 100.0) and p.at_bound is at_bound
    # 화면 ParamRow.at_bound와 같은 판정
    assert ParamRow("k.e", value, "MPa", 0.0, 100.0).at_bound is at_bound


def test_param_positions_without_bounds_and_sorted_capped():
    vals = {f"m.p{i:02d}": float(i) for i in range(30)}
    ps = D.param_positions(vals, {})
    assert [p.key for p in ps] == sorted(vals)[:24] and all(p.pos is None and not p.at_bound for p in ps)
    j = ps[0].as_json()
    assert set(j) == {"key", "value", "lo", "hi", "pos", "at_bound"} and j["lo"] is None


# ---------------------------------------------------------------- 수렴

def test_best_so_far_thinned_to_eight_points_with_first_and_last():
    losses = [float(20 - i) for i in range(20)]
    c = D.convergence(losses)
    assert len(c.best_loss) == 8 and c.best_loss[0] == 20.0 and c.best_loss[-1] == 1.0
    assert D.thin_indices(20, 8) == (0, 3, 5, 8, 11, 14, 16, 19)
    assert D.thin_indices(5, 8) == (0, 1, 2, 3, 4)
    short = D.convergence([3.0, float("nan"), 1.0])
    assert short.best_loss == (3.0, 3.0, 1.0) and short.n == 3


def test_gain_last_20pct_and_plateau():
    base = [5.0, 4.0, 3.0, 2.0, 1.0, 1.0, 1.0, 1.0]
    flat = D.convergence(base + [1.0, 0.99])            # b(⌈0.8·10⌉ = 8) = 1.0, b(10) = 0.99 → 1% 개선
    assert flat.gain_last_20pct == pytest.approx(0.01) and flat.plateau
    moving = D.convergence(base + [1.0, 0.97])          # 3% 개선
    assert moving.gain_last_20pct == pytest.approx(0.03) and not moving.plateau
    assert not D.convergence(base + [1.0]).plateau      # n < 10
    zero = D.convergence([0.0] * 12)
    assert zero.gain_last_20pct == 0.0 and zero.plateau
    assert D.convergence([float("nan")] * 12).gain_last_20pct is None
    b = base + [1.0, 0.99]
    assert flat.as_json() == {"best_loss": [b[i] for i in D.thin_indices(10, 8)], "gain_last_20pct": 0.01,
                              "plateau": True}
    assert flat.best_loss[0] == 5.0 and flat.best_loss[-1] == 0.99


def test_stall_rel_matches_adaptive_lhs():
    from ap_pkg_matfit.plugins.optimizers.adaptive_lhs import STALL_REL

    assert D.DigestThresholds().stall_rel == STALL_REL


# ---------------------------------------------------------------- 식별성

def _one_key_design():
    """loss = (a − 0.5)²(a만 영향). 같은 loss 쌍마다 b·c가 0.1/0.9로 갈려 ρ(b, loss) = ρ(c, loss) = 0, 상위 후보에서도
    a·b·c가 서로 상관 없게 배치."""
    pts, loss = [], []
    for k in range(20):
        d = (k + 1) / 42
        b = 0.1 if k % 4 in (0, 3) else 0.9
        c = 0.1 if k % 4 in (0, 1) else 0.9
        pts += [{"m.a": 0.5 - d, "m.b": b, "m.c": c}, {"m.a": 0.5 + d, "m.b": 1.0 - b, "m.c": 1.0 - c}]
        loss += [d * d, d * d]
    return pts, loss


def test_identifiability_single_influential_key_marks_others_flat():
    pts, loss = _one_key_design()
    r = D.identifiability(["m.c", "m.a", "m.b"], pts, loss, {k: (0.0, 1.0) for k in ("m.a", "m.b", "m.c")})
    assert not r.insufficient and r.evaluated == 40
    assert r.flat_keys == ("m.b", "m.c") and r.correlated == ()
    flags = D.stage_flags(ident=r)
    assert flags == ("FLAT_KEY:m.b", "FLAT_KEY:m.c")


def test_identifiability_sum_of_two_keys_is_correlated():
    g = [i / 6 for i in range(7)]
    pts = [{"m.x": x, "m.y": y} for x in g for y in g]
    loss = [(p["m.x"] + p["m.y"] - 1.0) ** 2 for p in pts]
    r = D.identifiability(["m.y", "m.x"], pts, loss, {"m.x": (0.0, 1.0), "m.y": (0.0, 1.0)})
    assert len(r.correlated) == 1
    a, b, rv = r.correlated[0]
    assert (a, b) == ("m.x", "m.y") and abs(rv) > 0.9 and rv < 0
    assert "CORRELATED_KEYS" in D.stage_flags(ident=r)
    assert r.as_json()["correlated"] == [["m.x", "m.y", D.corr2(rv)]]


def test_identifiability_insufficient_samples():
    pts, loss = _one_key_design()
    r = D.identifiability(["m.a", "m.b", "m.c"], pts[:8], loss[:8])       # 8 < max(8, 3 × 3)
    assert r.insufficient and r.flat_keys == () and r.correlated == ()
    assert D.stage_flags(ident=r) == ()
    nan = D.identifiability(["m.a"], pts, [float("nan")] * len(pts))
    assert nan.insufficient and nan.evaluated == 0


# ---------------------------------------------------------------- 구간 오차

def test_segments_analytic_curves():
    x = np.linspace(0.0, math.pi, 101)
    y = np.sin(x)
    same = D.segments(x, y, x, y)
    assert same is not None and same.pre_peak_nrmse == 0.0 and same.post_peak_nrmse == 0.0
    post = np.where(np.arange(len(x)) > int(np.argmax(y)), 0.5 * y, y)    # 피크 뒤만 다르다
    s = D.segments(x, y, x, post)
    assert s.pre_peak_nrmse == pytest.approx(0.0, abs=1e-12) and s.post_peak_nrmse > 0.3
    assert D.case_flags("B1", seg=s) == ("POST_PEAK_MISMATCH:B1",)
    assert D.case_flags("B1", seg=same) == ()
    # 피크 뒤 점이 5개 미만이면 그 값 null, 겹치지 않으면 None
    short = D.segments(x, y, x[:52], y[:52])
    assert short.pre_peak_nrmse == 0.0 and short.post_peak_nrmse is None
    assert D.segments(x, y, x + 10.0, y) is None


def test_case_flags_curve_truncation_failure_metrics_time_shift():
    ox = np.linspace(0.0, 1.0e-3, 50)
    fl = D.case_flags("I1", failure_match=False, verdicts=["pass", "not_evaluated"], time_shift_s=2.0e-4,
                      time_axis=True, obs_x=ox, sim_x=ox[:40])
    assert fl == ("CURVE_TRUNCATED:I1", "FAILURE_MISMATCH:I1", "METRIC_NOT_EVALUATED:I1", "TIME_SHIFT_LARGE:I1")
    assert D.case_flags("I1", failure_match=None, time_shift_s=2.0e-4, time_axis=False, obs_x=ox, sim_x=ox) == ()


def test_resample_common_range():
    x = np.linspace(0.0, 2.0, 21)
    rs = D.resample(x, x * 2.0, x[:11], x[:11] * 3.0, 16)
    assert rs is not None and len(rs[0]) == 16 and rs[0][0] == 0.0 and rs[0][-1] == 1.0
    assert np.allclose(rs[1], rs[0] * 2.0) and np.allclose(rs[2], rs[0] * 3.0)


# ---------------------------------------------------------------- 플래그·반올림·이벤트 판독

def test_stage_flags_sorted_and_vocabulary():
    conv = D.convergence([1.0] * 12)
    params = D.param_positions({"z.e": 0.0, "a.e": 50.0}, {"z.e": (0.0, 1.0), "a.e": (0.0, 100.0)})
    flags = D.stage_flags(conv=conv, completed=True, budget_exhausted=True, params=params, search_stopped=True,
                          cases=[("POST_PEAK_MISMATCH:c2",), ("FAILURE_MISMATCH:c1",)],
                          job_failures={"SOLVER_TIMEOUT": 2, "OTHER": 0}, rank_inversions=1, lock_pending=True)
    assert list(flags) == sorted(flags)
    assert flags == ("AT_BOUND:z.e", "FAILURE_MISMATCH:c1", "JOB_FAILURES:SOLVER_TIMEOUT=2", "LOCK_PENDING",
                     "PLATEAU", "POST_PEAK_MISMATCH:c2", "RANK_INVERSIONS=1", "SEARCH_STOPPED")
    assert {D.flag_name(f) for f in flags} <= set(D.FLAG_NAMES)
    assert "NOT_CONVERGED" in D.stage_flags(conv=D.convergence([3.0, 2.0, 1.0]), completed=True,
                                            budget_exhausted=True)
    assert D.stage_flags(conv=D.convergence([3.0, 2.0, 1.0]), completed=True, budget_exhausted=False) == ()


def test_rounding_is_deterministic():
    assert D.sig4(1234.5678) == 1235.0 and D.sig4(0.000123456) == 0.0001235
    assert D.sig4(float("nan")) is None and D.sig4(float("inf")) is None and D.sig4(None) is None
    assert D.sig4(-0.0) == 0.0 and math.copysign(1.0, D.sig4(-0.0)) == 1.0
    assert D.ratio3(0.98765) == 0.988 and D.corr2(-0.93456) == -0.93 and D.sig4(True) is None
    a = D.param_positions({"k.e": 2.0 / 3.0}, {"k.e": (0.0, 1.0)})[0].as_json()
    b = D.param_positions({"k.e": 2.0 / 3.0}, {"k.e": (0.0, 1.0)})[0].as_json()
    assert a == b == {"key": "k.e", "value": 0.6667, "lo": 0.0, "hi": 1.0, "pos": 0.667, "at_bound": False}


def test_event_detail_helpers():
    assert D.job_failure_code("NUMERICAL_FAILURE attempt=1: 발산") == "NUMERICAL_FAILURE"
    assert D.job_failure_code("LICENSE_UNAVAILABLE attempt=2 retry") == "LICENSE_UNAVAILABLE"
    assert D.job_failure_code(" attempt=1") == "OTHER" and D.job_failure_code("CANCELLED attempt=1") == "OTHER"
    t = math.log10
    plan = plan_shift(("k0",), ("modulus",), (True,), (True,), (t(2.0e4),), (t(1.0e4),), (t(4.0e4),), (t(1.0e2),),
                      (t(5.0e5),), {"stiffness": t(8.0)})
    assert plan.action == "stop" and plan.notes[0].startswith(STOP_NOTE) and D.is_search_stop(plan.notes[0])
    assert not D.is_search_stop("조기 종료: 최선 후보가 모든 지표 기준을 통과") and not D.is_search_stop("")
    assert D.clip_text("가" * 10, 5) == "가가가가…" and D.clip_text("a\nb", 10) == "a b"


def test_suggestions_rule_table():
    s = D.suggestions(status="failed", error_code="LICENSE_UNAVAILABLE", failure_codes=["OUTPUT_MISSING"],
                      gate_codes=["METRIC_FAIL"], flags=["AT_BOUND:m.e", "PLATEAU"])
    assert s == ("check_output_channels", "retry_resume", "review_bounds_or_budget", "widen_bounds")
    assert D.suggestions(status="interrupted", error_code=None) == ("retry_resume",)
    assert D.suggestions(status="succeeded", error_code=None) == ()
