import numpy as np
import pytest

from ap_pkg_matfit.domain.curves import (
    AxisKind, CurveSeries, ImpactFeatures, MetricSummary, feature_value, impact_features,
)
from ap_pkg_matfit.domain.errors import MatfitError


def half_sine(A=1000.0, T=0.01, n=20001):
    t = np.linspace(0, T, n)
    return CurveSeries(t, A * np.sin(np.pi * t / T), AxisKind.TIME, AxisKind.FORCE, "s", "N", None)


def test_half_sine_features():
    A, T = 1000.0, 0.01
    f = impact_features(half_sine(A, T))
    assert f.peak_force == pytest.approx(A, rel=1e-6)
    assert f.peak_time == pytest.approx(T / 2, rel=1e-3)
    assert f.impulse == pytest.approx(2 * A * T / np.pi, rel=1e-6)
    rise = T / np.pi * (np.arcsin(0.9) - np.arcsin(0.1))
    assert f.rise_time == pytest.approx(rise, rel=1e-4)
    contact = T - 2 * T / np.pi * np.arcsin(0.05)
    assert f.contact_time == pytest.approx(contact, rel=1e-4)


def test_fd_curve_rejected():
    c = CurveSeries(np.array([0, 1.0]), np.array([0, 1.0]), AxisKind.DISPLACEMENT,
                    AxisKind.FORCE, "mm", "N", None)
    with pytest.raises(MatfitError):
        impact_features(c)


def test_feature_value():
    ms = MetricSummary(1.0, 2.0, None, None, None, None)
    imp = ImpactFeatures(5.0, 0.1, 0.2, 0.3, 0.4)
    assert feature_value("stiffness", ms, None) == 1.0
    assert feature_value("failure_energy", ms, None) is None
    assert feature_value("peak_force", None, imp) == 5.0
    assert feature_value("peak_force", ms, None) is None
    with pytest.raises(MatfitError):
        feature_value("nope", ms, imp)
