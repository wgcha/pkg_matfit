"""첫 파손 찾기와 파손 앞의 휨(값은 모두 지어낸 값)."""
from __future__ import annotations

import numpy as np
import pytest

from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries, load_span, span_slope
from ap_pkg_matfit.domain.first_failure import FIRST_DROP, bend_ratio, first_failure

K, BREAK, END = 80.0, 0.5, 1.0
X = np.linspace(0.0, END, 401)


def curve(y: np.ndarray, x: np.ndarray = X) -> CurveSeries:
    return CurveSeries(x, y, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N", None)


def dropping(residual: float) -> np.ndarray:
    return np.where(X <= BREAK, K * X, residual * K * BREAK)


@pytest.mark.parametrize("residual", [0.0, 0.3, 0.7, 0.8])
def test_first_drop_of_twenty_percent_or_more(residual: float) -> None:
    f = first_failure(curve(dropping(residual)))
    assert f.dropped and f.x == pytest.approx(BREAK) and f.load == pytest.approx(K * BREAK)
    assert X[f.index] == f.x


def test_smaller_drop_is_not_a_failure() -> None:
    y = dropping(0.85)
    f = first_failure(curve(y))
    assert not f.dropped and f.load == pytest.approx(y.max())


def test_no_drop_gives_the_highest_point() -> None:
    f = first_failure(curve(K * X))
    assert (f.dropped, f.index, f.x) == (False, X.size - 1, END)


def test_first_of_several_drops() -> None:
    """한 층이 먼저 깨져 하중이 일부 떨어졌다가 다시 올라 더 큰 하중에서 끝나는 곡선: 첫 강하가 답이다."""
    y = np.where(X <= 0.3, K * X, np.where(X <= 0.7, 0.6 * K * X, 0.0))
    f = first_failure(curve(y))
    assert f.dropped and f.x == pytest.approx(0.3) and y.max() > f.load


def test_contact_noise_near_zero_load_is_skipped() -> None:
    y = dropping(0.0)
    y[4:8] = [3.0, 0.2, 2.5, 0.1]                       # 닿을 때 튄 하중(최대 하중의 7 %)
    assert first_failure(curve(y)).x == pytest.approx(BREAK)


def test_measurement_noise_does_not_move_it() -> None:
    noisy = dropping(0.0) + np.random.default_rng(3).normal(0.0, 0.3, X.size)
    assert first_failure(curve(noisy)).x == pytest.approx(BREAK, abs=0.02)


def test_threshold_can_be_given() -> None:
    c = curve(dropping(0.7))
    assert first_failure(c, 0.5).dropped is False and first_failure(c, FIRST_DROP).dropped is True


def test_curve_without_positive_load() -> None:
    f = first_failure(curve(-K * X))
    assert (f.dropped, f.index) == (False, 0)


def test_bend_ratio_of_straight_and_softening_curves() -> None:
    assert bend_ratio(curve(dropping(0.0)), BREAK) == pytest.approx(1.0, abs=0.02)
    soft = np.where(X <= 0.25, K * X, K * 0.25 + 0.4 * K * (X - 0.25))
    assert bend_ratio(curve(np.where(X <= BREAK, soft, 0.0)), BREAK) < 0.7


def test_bend_ratio_needs_points() -> None:
    x = np.array([0.0, 0.25, 0.5, 0.6])
    assert bend_ratio(curve(np.array([0.0, 20.0, 40.0, 0.0]), x), 0.5) is None
    assert bend_ratio(curve(np.array([0.0, 40.0, 0.0, 0.0]), x), 0.25) is None


def test_load_span_and_slope() -> None:
    c = curve(dropping(0.0))
    xa, xb = load_span(c, 0.1, 0.5, BREAK)              # type: ignore[misc]
    assert (xa, xb) == (pytest.approx(0.05), pytest.approx(0.25))
    assert span_slope(c, xa, xb) == pytest.approx(K)
    assert span_slope(c, 0.9, 1.1) is None and span_slope(c, 0.3, 0.3) is None      # 구간을 다 덮지 않음 · 벌어지지 않음
    assert load_span(curve(-K * X), 0.1, 0.5) is None
