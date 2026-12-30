"""충격 기록의 정리와 검사(`domain/impact_record`, 테이프 고속 시험): 점 간격 1 µs의 긴 기록에서 첫 충격만 남기고, 최대 하중과 충격량을
지킨다. 곡선은 기본 예 테이프를 빠른 계산기로 푼 것에 최대 하중의 1 % 잡음을 더한 것이다."""
from __future__ import annotations

import numpy as np
import pytest

from ap_pkg_matfit.application.curve_table import build_curve, preview
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries, impact_features
from ap_pkg_matfit.domain.impact_record import first_impact_end, first_load, from_first_load, record_notes
from tests.fixtures.tape_impact import FRAME_A, measured

HIT = measured(FRAME_A, 3000.0, end_time=6.0e-4)
PEAK, IMPULSE = float(HIT.force.max()), float(np.trapezoid(HIT.force, HIT.time) if hasattr(np, "trapezoid")
                                              else np.trapz(HIT.force, HIT.time))


def record(n: int = 10_000, before: float = 5.0e-3, *, dt: float = 1.0e-6, noise: float = 0.01, zero: float = 0.0,
           again: float | None = None) -> tuple[np.ndarray, np.ndarray]:
    """`before`초를 쉰 뒤 때리는 기록 `n`점. `zero` = 영점 어긋남(최대의 몫), `again` = 다시 부딪히는 시각."""
    t = np.arange(n) * dt
    y = np.interp(t - before, HIT.time, HIT.force, left=0.0, right=0.0)
    if again is not None:
        y += np.interp(t - again, HIT.time, HIT.force, left=0.0, right=0.0)
    return t, y + PEAK * (zero + np.random.default_rng(0).normal(0.0, noise, n))


def series(t: np.ndarray, y: np.ndarray) -> CurveSeries:
    return CurveSeries(t, y, AxisKind.TIME, AxisKind.FORCE, "s", "N", None)


@pytest.mark.parametrize(("n", "before"), [(10_000, 1.0e-3), (100_000, 5.0e-2)])
def test_only_the_first_impact_is_left_with_its_peak_and_impulse(n, before):
    t, y = record(n, before)
    end = first_impact_end(t, y)
    curve, start = from_first_load(series(t[:end + 1], y[:end + 1]))
    f = impact_features(curve)
    assert start == pytest.approx(before + 1.7e-5, abs=2.0e-6) and curve.x[0] >= 0 and curve.x[-1] < 1.0e-3
    assert f.peak_force == pytest.approx(PEAK, rel=0.02) and f.impulse == pytest.approx(IMPULSE, rel=0.03)
    assert np.isin(curve.y, y).all() and record_notes(t[:end + 1], y[:end + 1]) == ()      # 하중 값은 고치지 않는다
    again, _ = from_first_load(curve)
    assert again is curve                                                                   # 정리한 기록은 그대로다


def test_a_single_spike_or_noise_is_not_the_start():
    t, y = record(noise=0.03)
    y[1000] = 0.5 * PEAK
    assert t[first_load(y)] == pytest.approx(5.017e-3, abs=2.0e-6)


def test_the_end_is_before_the_second_hit():
    t, y = record(again=8.0e-3)
    assert 5.2e-3 < t[first_impact_end(t, y)] < 6.0e-3
    assert first_impact_end(*record(5700)) == 5699                  # 남은 기록이 짧으면 자르지 않는다


@pytest.mark.parametrize(("change", "words"), [
    (dict(zero=0.01), ("때리기 전 하중의 평균이 22", "빼고 넣으세요")),
    (dict(zero=-0.03), ("때리기 전 하중의 평균이 -6", "빼고 넣으세요")),
    (dict(n=600, dt=2.0e-5), ("점 간격이 20 µs", "권장 1 µs")),
    (dict(before=-2.5e-5), ("이미 하중이 걸린 상태", "때리기 전부터")),
    (dict(), ("ms 더 이어져", "근처로 줄이세요")),
])
def test_what_the_user_has_to_fix_is_said_in_words(change, words):
    t, y = record(**change)
    end = first_impact_end(t, y) if change else t.size - 1          # 끝을 자르지 않은 기록이면 자를 곳을 알려 준다
    (note,) = record_notes(t[:end + 1], y[:end + 1])
    assert all(w in note for w in words), note


@pytest.mark.parametrize(("times", "word"), [(1.0e6, "길"), (1.0e3, "길"), (1.0e-3, "짧"), (1.0e-6, "짧")])
def test_a_wrong_time_unit_is_said_before_anything_else(times, word):
    """µs나 ms 숫자를 초로 읽은 기록과 그 반대. 끝점도 엉뚱한 곳에서 자르지 않는다."""
    t, y = record(3000, 1.0e-3)
    end = first_impact_end(t * times, y)
    assert t[end] > 1.0e-3 + 1.0e-4
    (note,) = record_notes(t[:end + 1] * times, y[:end + 1])
    assert f"너무 {word}" in note and "시간 단위를 확인하세요" in note


def test_a_record_that_is_filtered_is_checked_against_the_filter():
    """거른 뒤 견주는 시험: 거르는 창보다 짧은 기록을 알리고, 거른 하중이 맞는 점 간격 5 µs는 고치라고 하지 않는다. 거르지 않는 시험은 그대로다."""
    t, y = record(5100, noise=0.0)
    short = t <= 5.017e-3 + 1.5e-5
    (note,) = record_notes(t[short], y[short], 5000.0)
    assert "16.3 µs뿐이라" in note and "5 kHz" in note and "너무 짧습니다" in note and "떨어질 때까지" in note
    assert not any("너무 짧습니다" in n for n in record_notes(t[short], y[short]))
    t, y = record(1200, dt=5.0e-6, noise=0.0)
    end = first_impact_end(t, y)
    plain = record_notes(t[:end + 1], y[:end + 1])
    assert record_notes(t[:end + 1], y[:end + 1], 5000.0) == tuple(n for n in plain if "점 간격이 5 µs라" not in n)
    t, y = record(600, dt=2.0e-5)
    assert "점 간격이 20 µs라" in record_notes(t, y, 5000.0)[0]


def test_a_wrong_sign_is_said_first():
    t, y = record()
    (note,) = record_notes(t, -y)
    assert "음수" in note and "부호를 반전하세요" in note
    assert from_first_load(series(t, -y))[0].x.size == t.size


def test_the_table_reader_recommends_the_sign_and_the_end():
    """쉬는 구간이 길면 하중의 중앙값은 잡음이다: 부호는 처음 걸리는 하중으로, 끝점은 첫 충격이 끝난 곳으로 추천한다."""
    t, y = record()
    y -= np.median(y) + 1.0                                         # 쉬는 동안의 하중이 조금 음수다
    data = ("Time (s),Load (N)\n" + "".join(f"{a!r},{b!r}\n" for a, b in zip(t.tolist(), y.tolist()))).encode()
    pv, plain = preview(data, None, "time", True), preview(data, None, "time")
    assert (pv.mapping.sign_y, plain.mapping.sign_y) == (1.0, 1.0)  # 충격 기록 정리를 하지 않는 시험(소형충격)도 부호는 같게 정한다
    assert t[pv.trim.recommended_end_index] < 6.0e-3 and plain.trim.recommended_end_index == t.size - 1
    curve, trim = build_curve(data, pv.mapping, None, "0" * 64, "r01", impact=True)
    assert trim.end_index == pv.trim.recommended_end_index == curve.x.size - 1
    longer, _ = build_curve(data, pv.mapping, t.size - 1, "0" * 64, "r01", impact=True)
    assert longer.x.size == t.size                                  # 사용자가 정한 끝점은 그대로 쓴다
