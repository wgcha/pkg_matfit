"""결과 요약 계산(domain/digest, 단계 20 §6.3): 경계 위치, 수렴, 식별성, 구간 오차, 플래그·반올림 결정성."""
from __future__ import annotations

import json
import math

import numpy as np
import pytest

from ap_pkg_matfit.domain import digest as D
from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.objectives import Evaluation, MetricResult
from ap_pkg_matfit.domain.optimization import CandidateEvaluation, SearchSpace
from ap_pkg_matfit.domain.prescale import STOP_NOTE, plan_shift
from ap_pkg_matfit.domain.run_view import Candidate, ParamRow, doe_sample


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


UNIT_BOX = {k: (0.0, 1.0) for k in ("m.a", "m.b", "m.c", "m.x", "m.y")}


def test_identifiability_single_influential_key_marks_others_flat_est():
    pts, loss = _one_key_design()
    r = D.identifiability(["m.c", "m.a", "m.b"], pts, loss, UNIT_BOX, basis="lhs_all")
    assert not r.insufficient and r.n == 40 and r.basis == "lhs_all"
    assert r.flat_keys == ("m.b", "m.c") and r.correlated == ()
    flags = D.stage_flags(ident=r)
    assert flags == ("FLAT_KEY_EST:m.b", "FLAT_KEY_EST:m.c")
    assert {D.flag_name(f) for f in flags} <= set(D.FLAG_NAMES)
    assert r.as_json() == {"basis": "lhs_all", "estimate": True, "n": 40, "insufficient": False,
                           "flat_keys": ["m.b", "m.c"], "correlated": []}


def test_identifiability_sum_of_two_keys_is_correlated_est():
    g = [i / 6 for i in range(7)]
    pts = [{"m.x": x, "m.y": y} for x in g for y in g]
    loss = [(p["m.x"] + p["m.y"] - 1.0) ** 2 for p in pts]
    r = D.identifiability(["m.y", "m.x"], pts, loss, UNIT_BOX, basis="initial_doe")
    assert len(r.correlated) == 1
    a, b, rv = r.correlated[0]
    assert (a, b) == ("m.x", "m.y") and abs(rv) > 0.9 and rv < 0
    assert "CORRELATED_KEYS_EST" in D.stage_flags(ident=r) and "CORRELATED_KEYS" not in D.stage_flags(ident=r)
    js = r.as_json()
    assert js["correlated"] == [["m.x", "m.y", D.corr2(rv)]] and js["estimate"] is True and js["n"] == 49


def test_identifiability_insufficient_samples():
    pts, loss = _one_key_design()
    r = D.identifiability(["m.a", "m.b", "m.c"], pts[:8], loss[:8], UNIT_BOX, basis="lhs_all")  # 8 < max(8, 3 × 3)
    assert r.insufficient and r.n == 8 and r.flat_keys == () and r.correlated == ()
    assert D.stage_flags(ident=r) == ()
    assert r.as_json()["estimate"] is True
    nan = D.identifiability(["m.a"], pts, [float("nan")] * len(pts), UNIT_BOX, basis="lhs_all")
    assert nan.insufficient and nan.n == 0


def test_identifiability_normalised_by_doe_box_in_sampling_coordinates():
    """정규화 구간 = 표본을 뽑은 상자(표본 범위·계획 범위가 아님). log 눈금 키는 log10 좌표에서 나눈다."""
    pts, loss = _one_key_design()
    wide = {**UNIT_BOX, "m.b": (-1.0, 2.0)}                    # b 상위 폭 0.8 → 0.8/3 < 0.6: 평평하다고 보지 않음
    assert D.identifiability(["m.a", "m.b", "m.c"], pts, loss, wide, basis="lhs_all").flat_keys == ("m.c",)
    logged = [{**p, "m.b": 10.0 ** (3.0 * p["m.b"])} for p in pts]           # b를 [1, 1000] log 균등으로
    box = {**UNIT_BOX, "m.b": (1.0, 1000.0)}
    lin = D.identifiability(["m.a", "m.b", "m.c"], logged, loss, box, basis="lhs_all")
    log = D.identifiability(["m.a", "m.b", "m.c"], logged, loss, box, basis="lhs_all", log_keys={"m.b"})
    assert lin.flat_keys == ("m.c",) and log.flat_keys == ("m.b", "m.c")     # 선형 폭 0.5 < 0.6, log 폭 0.8


def _cands(rows):
    return [Candidate(f"c{i + 1:04d}", float(loss), dict(p), (), "evaluated") for i, (p, loss) in enumerate(rows)]


def _state(opt) -> dict:
    s = opt.snapshot()
    return {"optimizer_ref": s.optimizer_ref, "seed": s.seed, "payload_json": s.payload_json}


SPACE = SearchSpace(("m.a", "m.b"), (0.0, 0.0), (1.0, 1.0), ("", ""), initial=(0.5, 0.5))


def _loss_a(p) -> float:
    return (p.get("m.a") - 0.3) ** 2                                         # a만 영향


def _run_adaptive(factory, budget: int = 40):
    opt = factory.create(SPACE, 11, budget, "s1")
    rows = []
    while batch := opt.ask(5):
        evs = [CandidateEvaluation(c.candidate_id, "s1", c.parameters, (), (), "evaluated", _loss_a(c.parameters))
               for c in batch]
        opt.tell(evs)
        rows += [(c.parameters.as_dict(), e.loss) for c, e in zip(batch, evs)]
    return opt, rows


def test_adaptive_first_doe_round_only_and_contraction_independent():
    """적응형 탐색의 뒤 라운드(최적점 주변으로 좁힌 상자)는 식별성 계산에 들어가지 않는다: 첫 DOE 묶음이 같으면
    뒤 라운드 후보를 바꿔도 결과가 같다. 첫 라운드 첫 표본(초기값 점)도 뺀다."""
    from ap_pkg_matfit.plugins.optimizers.adaptive_lhs import AdaptiveLhs2Factory

    opt, rows = _run_adaptive(AdaptiveLhs2Factory())
    stage = {"stage_id": "s1", "optimizer_ref": "adaptive_lhs@2", "search": to_jsonable(SPACE)}
    sample = doe_sample(stage, _state(opt))
    n1 = opt._rounds[0]                                                      # 20(예산 40 → 20/10/10)
    assert sample.basis == "initial_doe" and sample.box == {"m.a": (0.0, 1.0), "m.b": (0.0, 1.0)}
    assert [c.candidate_id for c in _cands(rows) if sample.has(c.candidate_id)] == [
        f"c{i + 1:04d}" for i in range(1, n1)]
    base = D.sample_identifiability(["m.a", "m.b"], _cands(rows), sample)
    assert (base.basis, base.n, base.insufficient) == ("initial_doe", n1 - 1, False)
    assert base.as_json()["estimate"] is True
    # 뒤 라운드를 최적점 근처의 강하게 상관된 좁은 묶음으로 바꾸거나 더해도 그대로
    late = [({"m.a": 0.3 + 0.001 * k, "m.b": 0.5 + 0.001 * k}, 1e-9 * k) for k in range(len(rows) - n1 + 15)]
    changed = _cands(rows[:n1] + late)
    assert D.sample_identifiability(["m.a", "m.b"], changed, sample) == base
    everything = D.identifiability(["m.a", "m.b"], [c.params for c in changed], [c.loss for c in changed],
                                   sample.box, basis="lhs_all")
    assert everything.correlated and not base.correlated                     # 전체 후보로 보면 수축이 상관으로 보인다


def _stiffness_ce(c, truth):
    """재중심용 평가: 시험 강성 1, 해석 강성 = (Π x/t)^(1/2), loss = |log10 강성비|."""
    sim = math.sqrt(math.prod(c.parameters.get(k) / t for k, t in zip(("a.static_e", "b.static_e"), truth)))
    rel = (sim - 1.0) * 100.0
    ev = Evaluation("c1", (MetricResult("stiffness", "N/mm", 1.0, sim, rel, "pass" if abs(rel) < 5 else "fail"),),
                    None, None, "evaluated", abs(math.log10(sim)))
    return CandidateEvaluation(c.candidate_id, c.stage_id, c.parameters, (), (ev,), "evaluated", ev.loss)


def test_adaptive3_doe_starts_after_recentering_probes():
    """adaptive_lhs@3: 재중심 평가(초기점·확인)는 DOE 앞이라 빠지고, 상자는 재중심 뒤 DOE 시작 상자(round_boxes[0],
    log 눈금 키는 log 좌표). 재중심 중이면 빈 표본. 재중심이 없으면 첫 라운드 첫 표본(초기값 점)을 뺀다."""
    from ap_pkg_matfit.plugins.optimizers.adaptive_lhs import AdaptiveLhs3Factory

    keys = ("a.static_e", "b.static_e")
    space = SearchSpace(keys, (5.0e3, 1.0e4), (2.0e4, 4.0e4), ("MPa", "MPa"), (1e2, 1e2), (5e5, 5e5),
                        (1.0e4, 2.0e4), (True, True), ("auto", "auto"), ("modulus", "modulus"))
    stage = {"stage_id": "s1", "optimizer_ref": "adaptive_lhs@3", "search": to_jsonable(space)}
    truth = (2.5e4, 5.0e4)                                                   # 초기값의 2.5배(시작 상자 밖)
    opt = AdaptiveLhs3Factory().create(space, 7, 20, "s1")
    batch = opt.ask(4)
    assert [c.candidate_id for c in batch] == ["c0001"]                     # 초기점만 먼저(phase probe)
    probing = doe_sample(stage, _state(opt))
    rows = []
    while batch:
        evs = [_stiffness_ce(c, truth) for c in batch]
        opt.tell(evs)
        rows += [(c.parameters.as_dict(), e.loss) for c, e in zip(batch, evs)]
        batch = opt.ask(4)
    r = D.sample_identifiability(list(keys), _cands(rows), probing)          # DOE 전 스냅샷 → 빈 표본
    assert (r.basis, r.n, r.insufficient) == ("initial_doe", 0, True)
    p = json.loads(opt.snapshot().payload_json)
    n_probe, n1 = len(p["probes"]), p["rounds"][0]
    assert n_probe == 2 and p["starts"][0] == n_probe                       # 초기점 + 확인 1회 뒤 DOE
    sample = doe_sample(stage, _state(opt))
    assert (sample.basis, sample.start, sample.stop, sample.skip) == ("initial_doe", 2, 2 + n1, frozenset())
    lo, hi = p["round_boxes"][0]
    assert sample.box == {k: (a, b) for k, a, b in zip(keys, lo, hi)} != {k: (a, b) for k, a, b in zip(
        keys, space.lower, space.upper)}
    assert sample.log_keys == set(keys)
    picked = [c for c in _cands(rows) if sample.has(c.candidate_id)]
    assert [c.candidate_id for c in picked] == [f"c{i + 1:04d}" for i in range(2, 2 + n1)]
    assert all(sample.box[k][0] <= c.params[k] <= sample.box[k][1] for c in picked for k in keys)
    assert D.sample_identifiability(list(keys), _cands(rows), sample).n == n1

    plain, _rows = _run_adaptive(AdaptiveLhs3Factory(), budget=24)          # 재중심 없음: 초기점 = 첫 라운드 c0001
    s0 = doe_sample({"optimizer_ref": "adaptive_lhs@3", "search": to_jsonable(SPACE)}, _state(plain))
    assert (s0.start, s0.stop, s0.skip, s0.log_keys) == (0, 12, frozenset({0}), frozenset())


def test_lhs_search_all_and_unknown_optimizer():
    pts, loss = _one_key_design()
    rows = list(zip(pts, loss))
    search = {"keys": ["m.a", "m.b", "m.c"], "lower": [0.0, 0.0, 0.0], "upper": [1.0, 1.0, 1.0],
              "units": ["", "", ""]}
    lhs = doe_sample({"optimizer_ref": "lhs_search@1", "search": search}, None)
    assert lhs.basis == "lhs_all" and lhs.box == {k: (0.0, 1.0) for k in ("m.a", "m.b", "m.c")}
    r = D.sample_identifiability(["m.a", "m.b", "m.c"], _cands(rows), lhs)
    assert (r.basis, r.n, r.flat_keys) == ("lhs_all", 40, ("m.b", "m.c"))
    for stage, state in (({"optimizer_ref": "grid@1", "search": search}, None),          # 지원하지 않는 최적화기
                         ({"optimizer_ref": "adaptive_lhs@3", "search": search}, None),  # 스냅샷 없음(예전·손상)
                         ({"optimizer_ref": "adaptive_lhs@2", "search": search},
                          {"optimizer_ref": "adaptive_lhs@2", "seed": 1, "payload_json": "{}"})):
        u = D.sample_identifiability(["m.a", "m.b", "m.c"], _cands(rows), doe_sample(stage, state))
        assert u.as_json() == {"basis": "unknown", "estimate": True, "n": 0, "insufficient": True,
                               "flat_keys": [], "correlated": []}
        assert D.stage_flags(ident=u) == ()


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
