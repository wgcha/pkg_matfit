import numpy as np
import pytest

from ap_pkg_matfit.domain.curves import (
    AxisKind, CurveSeries, FailureRule, FlexureGeometry, detect_failure,
    flexural_stress, metric_summary,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError


def fd(x, y):
    return CurveSeries(np.array(x, float), np.array(y, float), AxisKind.DISPLACEMENT,
                       AxisKind.FORCE, "mm", "N", None)


RULE = FailureRule()


def test_noise_before_loading_is_not_a_failure():
    """저장 빈도가 높은 기록은 하중이 걸리기 전의 잡음이 여러 행 든다: 그 작은 봉우리의 급락은 파손이 아니다."""
    y = np.r_[0.0, 0.2, 0.01, 0.15, 0.0, np.linspace(1.0, 30.0, 30), 4.0]
    c = CurveSeries(np.arange(y.size) * 0.01, y, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N", None)
    assert detect_failure(c, RULE) == (True, 34)
    assert detect_failure(CurveSeries(c.x[:-1], y[:-1], c.x_kind, c.y_kind, "mm", "N", None), RULE) == (None, None)


def test_linear_stiffness():
    x = np.linspace(0, 2, 41)
    s = metric_summary(fd(x, 50 * x), None, RULE)
    assert s.stiffness == pytest.approx(50.0)
    assert s.max_load == pytest.approx(100.0)
    assert s.failed is None  # 피크가 마지막 점: 판단 불가


def test_nonlinear_beyond_initial_ignored():
    x = np.linspace(0, 2, 201)
    y = np.where(x <= 0.4, 50 * x, 20 + 10 * (x - 0.4))  # F_max=36, 20%=7.2 → x<=0.144
    s = metric_summary(fd(x, y), None, RULE)
    assert s.stiffness == pytest.approx(50.0)


def test_too_few_points_stiffness_none():
    s = metric_summary(fd([0, 1, 2], [0, 100, 90]), None, RULE)
    assert s.stiffness is None
    assert s.max_load == 100


def test_failure_energy_triangle_and_stress():
    # 0→(1,100)로 선형 상승 후 (1.1, 0)으로 급락
    c = fd([0, 1, 1.1], [0, 100, 0])
    assert detect_failure(c, RULE) == (True, 1)
    geom = FlexureGeometry(span_mm=10, width_mm=2, thickness_mm=0.5)
    s = metric_summary(c, geom, RULE)
    assert s.failed is True
    assert s.failure_energy == pytest.approx(50.0)  # 0.5 * 1 * 100 mJ
    assert s.failure_displacement == pytest.approx(1.0)
    assert s.failure_stress == pytest.approx(3000.0)


def test_flexural_stress_formulas():
    g3 = FlexureGeometry(10, 2, 0.5)
    assert flexural_stress(100, g3) == pytest.approx(3000.0)
    g4 = FlexureGeometry(10, 2, 0.5, load_span_mm=4)
    assert flexural_stress(100, g4) == pytest.approx(3 * 100 * 6 / (2 * 2 * 0.25))


def test_no_failure():
    c = fd([0, 1, 2, 3], [0, 100, 95, 90])
    s = metric_summary(c, FlexureGeometry(10, 2, 0.5), RULE)
    assert s.failed is False
    assert s.failure_energy is None and s.failure_stress is None and s.failure_displacement is None


def test_no_geometry_gives_no_stress():
    s = metric_summary(fd([0, 1, 1.1], [0, 100, 0]), None, RULE)
    assert s.failure_stress is None and s.failure_energy is not None


def test_ft_curve_rejected():
    c = CurveSeries(np.array([0, 1.0]), np.array([0, 1.0]), AxisKind.TIME, AxisKind.FORCE,
                    "s", "N", None)
    with pytest.raises(MatfitError) as e:
        metric_summary(c, None, RULE)
    assert e.value.code == ErrorCode.INVALID_INPUT
