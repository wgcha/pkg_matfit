"""기록 전체를 보고 x가 커지는 구간을 고르는 규칙(domain/record_axis)."""
from __future__ import annotations

import numpy as np
import pytest

from ap_pkg_matfit.domain.record_axis import direction, increasing_rows

UP = np.linspace(0.0, 5.0, 501)


def _axis(x, y=None):
    x = np.asarray(x, dtype=float)
    return increasing_rows(x, np.arange(x.size, dtype=float) if y is None else np.asarray(y, dtype=float))


def test_increasing_record_is_left_as_it_is():
    a = _axis(UP)
    assert np.array_equal(a.x, UP) and np.array_equal(a.rows, np.arange(501))
    assert (a.tied, a.back, a.empty, a.other_runs) == (0, 0, 0, 0)


def test_first_rows_all_zero():
    a = _axis([0, 0, 0, 1, 2, 3])
    assert a.x.tolist() == [0, 1, 2, 3] and a.rows.tolist() == [2, 3, 4, 5]


def test_fast_sampling_keeps_every_row_near_its_true_position():
    """x가 0.001에서 잘려 한 값이 네 번쯤 이어지는 기록: 움직인 뒤의 행은 모두 남고, 옮긴 폭은 눈금 하나 안이다."""
    t = np.linspace(0.0, 5.0, 20_001)
    a = _axis(np.round(t, 3))
    assert a.x.size == 19_999 and a.rows[-1] == 20_000 and (np.diff(a.x) > 0).all()
    assert np.abs(a.x - t[a.rows]).max() < 1.0e-3


@pytest.mark.parametrize(("noise", "digits"), [(0.0, 3), (0.002, 3), (0.002, 9), (0.0, 2)])
def test_failure_in_the_last_rows_is_kept(noise, digits):
    """저장 빈도가 높으면 파손이 x 눈금 하나 안에서 끝난다. 거기서 자르거나 평균하면 파손이 없는 곡선이 된다."""
    t = np.linspace(0.0, 1.0, 20_000)
    f = 100.0 * t
    f[-4:] = (60.0, 20.0, 1.0, 0.0)
    a = _axis(np.round(t + np.random.default_rng(0).normal(0.0, noise, t.size), digits), f)
    assert a.y[-4:].tolist() == [60.0, 20.0, 1.0, 0.0] and a.y.max() > 99.9 and a.back == 0


def test_unloading_at_the_end_is_cut():
    for back in (UP[::-1][1:], np.linspace(4.99, -0.5, 300)):
        a = _axis(np.r_[UP, back])
        assert a.rows[-1] == 500 and a.x[-1] == 5.0 and a.back == 0


def test_unload_and_reload_is_skipped_and_counted():
    a = _axis(np.r_[UP[:301], UP[200:300][::-1], UP[200:]])
    assert (np.diff(a.x) > 0).all() and a.x[-1] == 5.0 and a.rows[-1] == 701
    assert a.back > 150 and a.back_by == pytest.approx(1.0) and a.other_runs == 0


def test_several_tests_in_one_record_use_the_first():
    a = _axis(np.r_[UP, 1.05 * UP])
    assert a.rows[-1] == 500 and a.other_runs == 1
    longest = _axis(np.r_[UP[:101], UP[:100][::-1], UP])         # 예비로 조금 눌렀다가 처음부터 다시 누른 기록
    assert longest.rows[0] == 200 + 1 and longest.x[-1] == 5.0 and longest.other_runs == 0


def test_position_before_zeroing_and_sensor_dropout():
    a = _axis(np.r_[[12.3] * 5, np.linspace(0.0, 5.0, 5000)])
    assert a.rows[0] == 5 and a.x[-1] == 5.0
    b = _axis(np.r_[UP[:300], 0.0, 0.0, UP[300:]])               # 잠깐 0이 찍힌 두 행만 빠진다
    assert np.array_equal(b.x, UP) and b.back == 2


def test_blank_rows_are_left_out():
    a = _axis([np.nan, 0, 1, np.nan, 2, 3, np.nan])
    assert a.rows.tolist() == [1, 2, 4, 5] and a.empty == 1 and a.n_raw == 7


@pytest.mark.parametrize("x", [[1, 1, 1, 1], [0, 1], [0, -1, -2, -3], [np.nan] * 5, []])
def test_nothing_to_use(x):
    assert _axis(x) is None


def test_direction_follows_the_loading():
    assert direction(UP) == 1.0 and direction(-UP) == -1.0 and direction(np.zeros(5)) == 1.0
    assert direction(np.r_[UP, UP[::-1], -0.01]) == 1.0          # 끝에서 처음 자리를 조금 지나 되돌아온 기록
    assert direction(np.r_[-UP, -UP[::-1], 0.01]) == -1.0
