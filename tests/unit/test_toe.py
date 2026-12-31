"""시험 하중–변위 곡선의 처음 휜 구간(toe) 찾기·없애기(계약 docs/contracts/toe-compensation.md)."""
from __future__ import annotations

import numpy as np
import pytest

from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.toe import find_toe, remove_toe

K = 20.0            # 곧은 구간의 기울기 N/mm


def _curve(x, y, kind: AxisKind = AxisKind.DISPLACEMENT) -> CurveSeries:
    return CurveSeries(np.asarray(x, float), np.asarray(y, float), kind, AxisKind.FORCE,
                       "mm" if kind == AxisKind.DISPLACEMENT else "s", "N", None)


def _bend(toe: float, power: float = 1.0, end: float = 1.0, n: int = 400, noise: float = 0.0, drop: bool = True) -> CurveSeries:
    """`toe`까지 기울기가 `power`제곱으로 커지다가 곧게 오르고 `end`에서 깨지는 곡선. 0점의 정답은 toe·power/(power+1)."""
    x = np.linspace(0.0, end, n)
    y = K * (x - toe * power / (power + 1))
    if toe:
        y = np.where(x < toe, K * x ** (power + 1) / ((power + 1) * toe ** power), y)
    if drop:
        x = np.r_[x, end * 1.01, end * 1.03, end * 1.05]
        y = np.r_[y, y[-1] * np.array([0.3, 0.28, 0.25])]
    return _curve(x, y + np.random.default_rng(1).normal(0.0, noise * y.max(), y.size) if noise else y)


@pytest.mark.parametrize("toe", (0.1, 0.25, 0.4))
@pytest.mark.parametrize("power", (0.5, 1.0, 2.0))
@pytest.mark.parametrize("n,noise", ((60, 0.0), (400, 0.0), (400, 0.005), (4000, 0.02)))
def test_length_is_found_for_each_curve(toe, power, n, noise):
    """휜 길이와 모양이 달라도 곧은 구간의 기울기와 0점을 곡선에서 찾는다."""
    found = find_toe(_bend(toe, power, n=n, noise=noise))
    assert found.status == "found"
    assert found.slope == pytest.approx(K, rel=0.06)
    assert found.zero == pytest.approx(toe * power / (power + 1), abs=0.035)
    assert found.zero <= found.line_from <= toe + 0.12


def test_curve_without_failure_or_with_softening_is_found():
    assert find_toe(_bend(0.3, drop=False)).status == "found"
    c = _bend(0.3, drop=False)
    soft = _curve(c.x, np.where(c.x > 0.75, c.y - 0.5 * K * (c.x - 0.75) ** 2, c.y))
    assert find_toe(soft).slope == pytest.approx(K, rel=0.06)


@pytest.mark.parametrize("noise", (0.0, 0.005))
def test_straight_curve_has_nothing_to_remove(noise):
    c = _bend(0.0, noise=noise)
    toe = find_toe(c)
    assert toe.status == "none" and remove_toe(c, toe) is c


@pytest.mark.parametrize("shape", (lambda x: x ** 2, lambda x: x ** 3, lambda x: np.exp(3 * x) - 1, np.sqrt))
def test_curve_without_straight_part_is_left_alone(shape):
    """끝까지 휘는 곡선은 어디까지가 자리 잡는 구간인지 알 수 없다: 고치지 않는다."""
    x = np.linspace(0.0, 1.0, 300)
    c = _curve(x, shape(x))
    toe = find_toe(c)
    assert toe.status == "unclear" and remove_toe(c, toe) is c


def test_time_axis_few_points_and_no_load_are_unclear():
    x = np.linspace(0.0, 1.0, 100)
    assert find_toe(_curve(x, x, AxisKind.TIME)).status == "unclear"
    assert find_toe(_bend(0.3, n=8)).status == "unclear"
    assert find_toe(_curve(x, -x)).status == "unclear"


def test_removed_curve_starts_at_zero_on_the_line_and_keeps_the_rest():
    c = _bend(0.3)
    toe = find_toe(c)
    out = remove_toe(c, toe)
    assert (out.x[0], out.y[0]) == (0.0, 0.0) and np.all(np.diff(out.x) > 0)
    before = out.x < toe.line_from - toe.zero
    np.testing.assert_allclose(out.y[before], toe.slope * out.x[before])
    after = c.x >= toe.line_from                                   # 곧은 구간부터는 점을 옮기기만 한다
    np.testing.assert_allclose(out.x[~before], c.x[after] - toe.zero)
    np.testing.assert_array_equal(out.y[~before], c.y[after])
    assert out.history[-1].startswith("toe:-0.1") and out.source_sha256 == c.source_sha256
    assert find_toe(out).status == "none"                          # 두 번 고치지 않는다


def test_slack_before_contact_and_record_offset_are_removed():
    """닿기 전 헛움직임은 휘지 않아도 0점이 밀린 것이고, 변위가 0에서 시작하지 않은 기록도 마찬가지다."""
    x = np.linspace(0.0, 1.0, 300)
    assert find_toe(_curve(x, K * np.maximum(x - 0.3, 0.0))).zero == pytest.approx(0.3, abs=0.005)
    c = _bend(0.0)
    moved = _curve(c.x + 2.0, c.y)
    toe = find_toe(moved)
    assert toe.status == "found" and toe.zero == pytest.approx(2.0, abs=0.01)
    assert remove_toe(moved, toe).x[-1] == pytest.approx(c.x[-1], abs=0.01)
