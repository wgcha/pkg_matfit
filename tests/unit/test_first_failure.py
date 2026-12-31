"""첫 파손 찾기와 파손 앞의 휨(값은 모두 지어낸 값)."""
from __future__ import annotations

import numpy as np
import pytest

from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries, load_span, span_slope
from ap_pkg_matfit.domain.first_failure import FIRST_DROP, PEAK_FLOOR, bend_ratio, first_failure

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


# ---------------------------------------------------------------- 잡음: 떨어진 상태가 이어질 때만 파손

NOISES = (0.005, 0.01, 0.02, 0.03)                      # 최대 하중에 대한 백색 잡음의 표준편차
AT = 0.6                                                # 가상 곡선의 파손 변위


def noisy(n: int, noise: float, drop: float | None, seed: int) -> CurveSeries:
    """곧게 오르다 `AT`에서 `drop`만큼 떨어지는 곡선(None = 떨어지지 않음)에 잡음을 더한 것. 최대 하중은 1이다."""
    x = np.linspace(0.0, 1.0, n)
    y = x if drop is None else np.where(x <= AT, x / AT, 1.0 - drop)
    return curve(y + np.random.default_rng([seed, n, int(1e4 * noise), int(100 * (drop or 0))]).normal(0.0, noise, n), x)


@pytest.mark.parametrize("noise", NOISES)
@pytest.mark.parametrize("n", [100, 500, 3000, 10000])
def test_noise_is_not_a_failure_and_the_real_drop_is_found(n: int, noise: float) -> None:
    for seed in range(6):
        for drop in (0.3, 0.5, 1.0):
            f = first_failure(noisy(n, noise, drop, seed))
            assert f.dropped and f.load == pytest.approx(1.0, abs=0.1), (drop, seed, f)
            assert f.x == pytest.approx(AT, abs=0.1 * AT)
        assert not first_failure(noisy(n, noise, None, seed)).dropped, seed


@pytest.mark.parametrize("n", [500, 3000])
def test_first_of_several_drops_is_found_in_noise(n: int) -> None:
    """25 % 떨어졌다가 다시 올라 더 큰 하중에서 끝나는 곡선."""
    x = np.linspace(0.0, 1.0, n)
    y = np.where(x <= 0.4, x, np.where(x <= 0.8, 0.75 * x, 0.0)) / 0.6
    for seed in range(6):
        f = first_failure(curve(y + np.random.default_rng([seed, n]).normal(0.0, 0.01, n), x))
        assert f.dropped and f.x == pytest.approx(0.4, abs=0.03), seed


def test_one_bad_reading_is_not_a_failure() -> None:
    y = dropping(0.0)
    y[100] = 0.0                                        # 점 하나를 놓침
    assert first_failure(curve(y)).x == pytest.approx(BREAK)
    y = dropping(0.0)
    y[6] = 14.0                                         # 닿을 때 최대 하중의 35 %까지 튐
    assert first_failure(curve(y)).x == pytest.approx(BREAK)


@pytest.mark.parametrize("points", [1, 3])
def test_record_that_ends_right_after_the_break(points: int) -> None:
    end = int(np.searchsorted(X, BREAK, side="right")) + points
    y = dropping(0.0)[:end]
    assert first_failure(curve(y, X[:end])).x == pytest.approx(BREAK)
    f = first_failure(curve(y + np.random.default_rng(1).normal(0.0, 0.02 * K * BREAK, end), X[:end]))
    assert f.dropped and f.x == pytest.approx(BREAK, abs=0.03)


def test_load_of_a_noisy_curve_is_not_the_highest_spike() -> None:
    c = noisy(10000, 0.03, 1.0, 0)
    f = first_failure(c)
    assert c.y[f.index] > 1.04 and f.load == pytest.approx(1.0, abs=0.03) and c.y[: f.index + 200].argmax() == f.index
    quiet = noisy(10000, 0.002, 1.0, 0)
    f = first_failure(quiet)
    assert f.load == quiet.y[f.index]                   # 잡음이 작으면 원래 곡선의 최대점 그대로


def test_solver_curves_are_read_without_a_noise_margin() -> None:
    """해석 곡선의 떨림은 잡음이 아니다: 떨림이 있어도 한 층만 깨진 강하를 넘기지 않는다."""
    y = 1.5 * X * np.where(X <= 0.2, 1.0, 0.7) + 0.03 * np.sin(2 * np.pi * X / 0.03)
    f = first_failure(curve(y), noisy=False)
    assert f.dropped and f.x == pytest.approx(0.2, abs=0.03)
    assert first_failure(curve(y)).x > 0.3                          # 시험 곡선이면 잡음에 묻힌 작은 강하다


def simple_rule(c: CurveSeries, drop: float) -> tuple[int, bool]:
    """잡음을 보지 않는 규칙: 앞선 최대에서 `drop` 이상 떨어진 첫 점."""
    top = np.maximum.accumulate(c.y)[:-1]
    hit = np.nonzero((top > 0) & (top >= PEAK_FLOOR * c.y.max()) & (c.y[1:] <= (1 - drop) * top))[0]
    return (int(np.argmax(c.y[: hit[0] + 1])), True) if hit.size else (int(np.argmax(c.y)), False)


def test_curves_without_noise_keep_the_simple_answer() -> None:
    """점 수·간격·모양(급락, 여러 번 떨어짐, 눕는 곡선, 파손점이 흩어진 반복의 평균)이 달라도 잡음이 없으면 규칙이 바뀌지 않는다."""
    for seed in range(600):
        rng = np.random.default_rng(seed)
        n = int(rng.choice([4, 8, 20, 50, 100, 201, 500, 3000]))
        x = np.linspace(0.0, 1.0, n) if rng.random() < 0.7 else np.unique(rng.uniform(0.0, 1.0, n))
        at, left = float(rng.uniform(0.2, 1.05)), float(rng.uniform(0.0, 1.0))
        shapes = [np.where(x <= at, x, left * at),
                  np.where(x <= at, np.tanh(3 * x), left * np.tanh(3 * at)),
                  np.where(x <= at / 2, x, np.where(x <= at, left * x, 0.3 * left * x)),
                  np.mean([np.where(x <= at * b, x, 0.0) for b in np.linspace(0.6, 1.4, int(rng.integers(2, 11)))], axis=0)]
        for y in shapes:
            c = curve(y, x)
            for drop in (FIRST_DROP, 0.5):
                f = first_failure(c, drop)
                assert (f.index, f.dropped) == simple_rule(c, drop) and f.load == c.y[f.index], (seed, drop)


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
