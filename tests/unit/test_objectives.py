import numpy as np
import pytest

from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.objectives import MetricSpec, ObjectiveSpec, evaluate
from ap_pkg_matfit.domain.results import SimulationResult
from ap_pkg_matfit.domain.specimens import ObservationSet


def fd(x, y):
    return CurveSeries(np.array(x, float), np.array(y, float), AxisKind.DISPLACEMENT,
                       AxisKind.FORCE, "mm", "N", None)


def obs(curve, failure=None):
    return ObservationSet("ds", "case1", "fit", curve, None, (), failure, None, "mean")


def sim(curve, failure=None, name="force_displacement"):
    curves = () if curve is None else ((name, curve),)
    return SimulationResult("case1", curves, failure, None, "normal")


X = np.linspace(0, 2, 101)
OBS = fd(X, 100 * X)  # max_load 200
SPEC = ObjectiveSpec("o", "force_displacement", (MetricSpec("max_load"),), r2_weight=0.0)


def scaled(k):
    return sim(fd(X, 100 * X * k))


@pytest.mark.parametrize("k,verdict", [
    (1.05, "challenge_pass"), (1.0501, "pass"), (1.10, "pass"), (1.1001, "fail"),
])
def test_verdict_boundaries(k, verdict):
    ev = evaluate(obs(OBS), scaled(k), SPEC)
    assert ev.metrics[0].verdict == verdict
    assert ev.metrics[0].rel_error_pct == pytest.approx(100 * abs(k - 1), rel=1e-6)
    assert ev.status == "evaluated"
    assert ev.loss == pytest.approx(abs(k - 1), rel=1e-6)


def test_r2_perfect_and_loss():
    spec = ObjectiveSpec("o", "force_displacement", (MetricSpec("max_load"),), r2_weight=0.5)
    ev = evaluate(obs(OBS), scaled(1.0), spec)
    assert ev.r2 == pytest.approx(1.0)
    assert ev.loss == pytest.approx(0.0, abs=1e-12)
    ev2 = evaluate(obs(OBS), scaled(1.1), spec)
    assert ev2.r2 < 1.0 and ev2.loss > 0.1


def test_insufficient_overlap_not_evaluated():
    spec = ObjectiveSpec("o", "force_displacement", (MetricSpec("max_load"),), r2_weight=0.5)
    short = fd(np.linspace(0, 0.2, 11), 100 * np.linspace(0, 0.2, 11))
    ev = evaluate(obs(OBS), sim(short), spec)
    assert ev.r2 is None and ev.status == "not_evaluated" and ev.loss is None
    assert "insufficient_overlap" in ev.notes


def test_missing_channel():
    ev = evaluate(obs(OBS), sim(None), SPEC)
    assert ev.status == "not_evaluated" and ev.notes == ("OUTPUT_MISSING",)
    ev = evaluate(obs(OBS), sim(OBS, name="force_time"), SPEC)
    assert ev.status == "not_evaluated"


def test_failure_match_loss():
    fx = [0, 1, 1.1]
    f = fd(fx, [0, 100, 0])
    spec = ObjectiveSpec("o", "force_displacement", (MetricSpec("max_load"),), r2_weight=0.0,
                         failure_weight=1.0, failure_required=True)
    match = evaluate(obs(f, True), sim(f, True), spec)
    assert match.failure_match is True and match.loss == pytest.approx(0.0)
    mism = evaluate(obs(f, True), sim(f, False), spec)
    assert mism.failure_match is False and mism.loss == pytest.approx(1.0)
    undet = evaluate(obs(f, None), sim(f, True), spec)
    assert undet.status == "not_evaluated" and undet.loss is None


def test_metric_not_evaluated_when_weighted():
    spec = ObjectiveSpec("o", "force_displacement", (MetricSpec("failure_energy"),), r2_weight=0.0)
    ev = evaluate(obs(OBS), scaled(1.0), spec)  # 파손 없음 → 지표 None
    assert ev.metrics[0].verdict == "not_evaluated" and ev.status == "not_evaluated"
