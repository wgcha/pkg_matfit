from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.objectives import (
    SHORTFALL_CODES, Evaluation, GatePolicy, MetricResult, check_gate,
)
from ap_pkg_matfit.domain.results import StageResult


def mr(rel, name="max_load"):
    if rel is None:
        return MetricResult(name, "N", None, None, None, "not_evaluated")
    return MetricResult(name, "N", 1.0, 1.0, rel, "pass" if rel <= 10 else "fail")


def ev(rel=2.0, r2=0.99, fm=None, case="c1"):
    return Evaluation(case, (mr(rel),), r2, fm, "evaluated", 0.1)


def res(evals, best="c0001", status="completed"):
    return StageResult("s1", "t@1", best, ParameterSet.of({"a.b": 1}) if best else None,
                       tuple(evals), (), 1, 1, status)


def pol(policy="stop", **kw):
    return GatePolicy("p", policy, **kw)


def test_pass():
    d = check_gate(res([ev()]), pol())
    assert d.outcome == "passed" and d.lock_allowed and d.reasons == ()
    assert len(d.result_hash) == 64


def test_stop_policy_fail():
    d = check_gate(res([ev(rel=20.0)]), pol())
    assert d.outcome == "stop" and not d.lock_allowed
    assert d.reasons[0].code == "METRIC_FAIL"


def test_preapproved_warning_only():
    d = check_gate(res([ev(rel=20.0)]), pol("continue_with_warning",
                                            preapproved_warnings=("METRIC_FAIL",)))
    assert d.outcome == "continue_with_warning" and d.lock_allowed


def test_unapproved_reason_mixed_stops():
    d = check_gate(res([ev(rel=20.0, r2=0.5)]),
                   pol("continue_with_warning", min_r2=0.9,
                       preapproved_warnings=("METRIC_FAIL",)))
    assert {r.code for r in d.reasons} == {"METRIC_FAIL", "R2_BELOW"}
    assert d.outcome == "stop" and not d.lock_allowed


def test_no_valid_candidate_always_stops():
    d = check_gate(res([], best=None, status="no_valid_candidate"),
                   pol("continue_with_warning", preapproved_warnings=("NO_VALID_CANDIDATE",)))
    assert d.outcome == "stop" and d.reasons[0].code == "NO_VALID_CANDIDATE"


def test_not_evaluated_is_not_pass():
    d = check_gate(res([ev(rel=None)]), pol())
    assert d.reasons[0].code == "METRIC_NOT_EVALUATED" and d.outcome == "stop"
    d = check_gate(res([ev(r2=None)]), pol(min_r2=0.9))
    assert d.reasons[0].code == "R2_NOT_EVALUATED"


def test_failure_mismatch_and_required_metrics():
    d = check_gate(res([ev(fm=False)]), pol(require_failure_match=True))
    assert d.reasons[0].code == "FAILURE_MISMATCH"
    # 요구 지표(stiffness)만 판정, 요구 밖 지표(max_load 50%)는 무시
    e = Evaluation("c1", (mr(50.0), mr(2.0, "stiffness")), 0.99, None, "evaluated", 0.1)
    d = check_gate(res([e]), pol(required_metrics=("stiffness",)))
    assert d.outcome == "passed"


def test_required_metric_absent_is_not_pass():
    d = check_gate(res([ev()]), pol(required_metrics=("stiffness",)))
    assert d.outcome == "stop" and d.reasons[0].code == "METRIC_NOT_EVALUATED"


def test_warn_and_continue_without_a_list_passes_every_shortfall():
    """'경고만 하고 계속'을 고른 단계: 게이트 프로필에 넘길 사유가 따로 없으면(내장 기준 전부) 미달 사유를 모두 넘긴다."""
    e = Evaluation("c1", (mr(20.0), mr(None, "stiffness")), 0.5, False, "evaluated", 0.1)
    d = check_gate(res([e, ev(r2=None, case="c2")]),
                   pol("continue_with_warning", min_r2=0.9, require_failure_match=True))
    assert {r.code for r in d.reasons} == set(SHORTFALL_CODES)
    assert d.outcome == "continue_with_warning" and d.lock_allowed


def test_warn_and_continue_still_stops_without_a_solved_candidate():
    d = check_gate(res([], best=None, status="no_valid_candidate"), pol("continue_with_warning"))
    assert d.outcome == "stop" and not d.lock_allowed and d.reasons[0].code == "NO_VALID_CANDIDATE"

