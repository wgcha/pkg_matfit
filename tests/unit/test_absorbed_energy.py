"""흡수 에너지 지표(계약 stage27-tape-static §7·§8): 적분, 겹치는 구간 비교, 기존 지표 불변."""
from __future__ import annotations

from dataclasses import fields, replace

import numpy as np
import pytest

from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.curves import (
    AxisKind, CurveSeries, FailureRule, ImpactFeatures, MetricSummary, absorbed_energy, feature_value, impact_features,
    metric_summary,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.objectives import MetricSpec, ObjectiveSpec, evaluate
from ap_pkg_matfit.domain.results import SimulationResult
from ap_pkg_matfit.domain.specimens import ObservationSet


def fd(x, y) -> CurveSeries:
    return CurveSeries(np.array(x, float), np.array(y, float), AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N", None)


def ft(x, y) -> CurveSeries:
    return CurveSeries(np.array(x, float), np.array(y, float), AxisKind.TIME, AxisKind.FORCE, "s", "N", None)


TRIANGLE = fd([0.0, 2.0, 6.0], [0.0, 30.0, 10.0])        # 오르는 삼각형 30 + 내려가는 사다리꼴 80 = 110 mJ


def run(observed: CurveSeries, simulated: CurveSeries, *metrics: str, curve: str = "force_displacement", **kw):
    spec = ObjectiveSpec("o", curve, tuple(MetricSpec(m) for m in metrics), **{"r2_weight": 0.0, **kw})
    return evaluate(ObservationSet("ds", "case1", "fit", observed, None, (), None, None, "mean"),
                    SimulationResult("case1", ((curve, simulated),), None, None, "normal"), spec)


def test_whole_curve():
    assert absorbed_energy(TRIANGLE) == pytest.approx(110.0, rel=1e-9)
    assert absorbed_energy(TRIANGLE, (0.0, 6.0)) == pytest.approx(110.0, rel=1e-9)


@pytest.mark.parametrize("lo,hi,want", [
    (0.0, 1.0, 7.5), (1.0, 2.0, 22.5), (0.5, 1.5, 15.0), (1.0, 4.0, 22.5 + 50.0), (3.0, 4.0, 22.5)])
def test_part_of_the_curve_is_interpolated(lo, hi, want):
    assert absorbed_energy(TRIANGLE, (lo, hi)) == pytest.approx(want, rel=1e-9)


def test_parts_add_up():
    x = np.linspace(0.0, 3.0, 41)
    c = fd(x, 50 * np.sin(x))
    cuts = [0.0, 0.33, 1.7, 2.999, 3.0]
    assert sum(absorbed_energy(c, p) for p in zip(cuts, cuts[1:])) == pytest.approx(absorbed_energy(c), rel=1e-9)


@pytest.mark.parametrize("part", [(1.0, 1.0), (2.0, 1.0), (-0.1, 1.0), (1.0, 6.1)])
def test_bad_range(part):
    with pytest.raises(MatfitError) as e:
        absorbed_energy(TRIANGLE, part)
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_time_curve_has_no_absorbed_energy():
    c = ft([0.0, 1.0, 2.0], [0.0, 5.0, 0.0])
    with pytest.raises(MatfitError):
        absorbed_energy(c)
    assert feature_value("absorbed_energy", None, impact_features(c), c) is None
    ev = run(c, c, "peak_force", "absorbed_energy", curve="force_time")
    assert [m.verdict for m in ev.metrics] == ["challenge_pass", "not_evaluated"] and ev.status == "not_evaluated"


def test_feature_value():
    assert feature_value("absorbed_energy", None, None, TRIANGLE) == pytest.approx(110.0, rel=1e-9)
    assert feature_value("absorbed_energy", None, None) is None
    with pytest.raises(MatfitError):
        feature_value("absorbed", None, None, TRIANGLE)


def test_evaluate_compares_the_common_displacement():
    """해석이 4 mm에서 끝나면 측정도 4 mm까지만 적분한다."""
    sim = fd([0.0, 2.0, 4.0], [0.0, 33.0, 22.0])         # 겹치는 구간에서 1.1배
    m = run(TRIANGLE, sim, "absorbed_energy").metrics[0]
    assert (m.name, m.unit) == ("absorbed_energy", U.ENERGY)
    assert m.observed == pytest.approx(80.0, rel=1e-9) and m.simulated == pytest.approx(88.0, rel=1e-9)
    assert m.rel_error_pct == pytest.approx(10.0, rel=1e-9) and m.verdict == "pass"


def test_evaluate_loss_uses_the_metric():
    sim = fd(TRIANGLE.x, 1.2 * TRIANGLE.y)
    ev = run(TRIANGLE, sim, "absorbed_energy")
    assert ev.status == "evaluated" and ev.loss == pytest.approx(0.2, rel=1e-9) and ev.metrics[0].verdict == "fail"


@pytest.mark.parametrize("end,verdict", [(2.9, "not_evaluated"), (3.0, "challenge_pass")])
def test_short_overlap_is_not_evaluated(end, verdict):
    """겹침이 측정 구간(6 mm)의 절반보다 짧으면 판정하지 않는다."""
    x = np.array([0.0, 2.0, end])
    sim = fd(x, np.interp(x, TRIANGLE.x, TRIANGLE.y))
    ev = run(TRIANGLE, sim, "absorbed_energy")
    assert ev.metrics[0].verdict == verdict
    assert ev.status == ("evaluated" if verdict == "challenge_pass" else "not_evaluated")
    if verdict == "not_evaluated":
        assert ev.metrics[0].observed is None and ev.metrics[0].simulated is None and ev.loss is None


def test_existing_metrics_are_unchanged():
    assert [f.name for f in fields(MetricSummary)] == [
        "stiffness", "max_load", "failure_energy", "failure_stress", "failure_displacement", "failed"]
    broken = fd([0.0, 1.0, 2.0, 2.1], [0.0, 60.0, 100.0, 10.0])
    summary = metric_summary(broken, None, FailureRule())
    assert (summary.max_load, summary.failure_energy, summary.failure_displacement) == (100.0, 110.0, 2.0)
    for f in fields(MetricSummary)[:-1]:                 # 곡선을 함께 넘겨도 다른 지표의 값은 그대로
        assert feature_value(f.name, summary, None, broken) == feature_value(f.name, summary, None)
        assert feature_value(f.name, None, None, broken) is None
    impact = ImpactFeatures(1.0, 2.0, 3.0, 4.0, 5.0, 6.0)
    assert [feature_value(f.name, None, impact, broken) for f in fields(ImpactFeatures)] == [1, 2, 3, 4, 5, 6]


def test_other_metrics_do_not_move_when_it_is_added():
    sim = fd([0.0, 2.0, 5.0], [0.0, 31.0, 14.0])
    before = run(TRIANGLE, sim, "stiffness", "max_load", r2_weight=0.5)
    after = run(TRIANGLE, sim, "stiffness", "max_load", "absorbed_energy", r2_weight=0.5)
    assert after.metrics[:2] == before.metrics and after.r2 == before.r2 and after.notes == before.notes
    assert replace(after, metrics=after.metrics[:2], loss=None) == replace(before, loss=None)
