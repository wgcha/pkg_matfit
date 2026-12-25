"""하중–시간 곡선의 저역 통과와 거른 뒤 견주는 목적함수(계약 stage30-tape-shear §6.2·§7)."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import content_hash, to_jsonable
from ap_pkg_matfit.domain.lowpass import lowpass
from ap_pkg_matfit.domain.objectives import align_simulated, evaluate, judged_curves
from ap_pkg_matfit.domain.results import SimulationResult
from ap_pkg_matfit.domain.specimens import ObservationSet
from ap_pkg_matfit.infrastructure.files.profiles import BUILTIN_PROFILES, FileProfileCatalog

T = np.linspace(0.0, 1.0e-3, 2001)


def test_the_cutoff_is_the_half_power_point():
    mid = (T > 3e-4) & (T < 7e-4)
    for hz, passed in ((500.0, 0.997), (5000.0, 0.7071), (28000.0, 0.0)):
        out = lowpass(T, np.sin(2 * np.pi * hz * T), 5000.0)
        assert np.abs(out[mid]).max() == pytest.approx(passed, abs=2e-3)


def test_front_is_zero_and_the_end_value_goes_on():
    out = lowpass(T, np.ones_like(T), 5000.0)
    assert out[0] == pytest.approx(0.5, abs=0.01) and np.allclose(out[T > 1.2e-4], 1.0, atol=1e-5)


def test_the_answer_does_not_depend_on_the_points():
    def pulse(t):
        return np.where(t < 2e-4, np.sin(np.pi * t / 2e-4), 0.0)
    rng = np.random.default_rng(0)
    uneven = np.sort(np.concatenate(([0.0, 1e-3], rng.uniform(0.0, 1e-3, 1500))))
    fine, coarse, odd = (lowpass(t, pulse(t), 5000.0) for t in (T, T[::20], uneven))
    assert np.abs(coarse - fine[::20]).max() < 5e-3 and np.abs(np.interp(T, uneven, odd) - fine).max() < 2e-3


# ---------------------------------------------------------------- 목적함수

def curve(t, y):
    return CurveSeries(np.asarray(t, float), np.asarray(y, float), AxisKind.TIME, AxisKind.FORCE, "s", "N", None)


def run(data, analysis, spec):
    return evaluate(ObservationSet("ds", "c", "fit", data, None, (), None, None, "mean"),
                    SimulationResult("c", (("force_time", analysis),), None, None, "normal"), spec)


CATALOG = FileProfileCatalog(BUILTIN_PROFILES)
SHEAR, NORMAL = CATALOG.objective("tape_shear_v1"), CATALOG.objective("tape_impact_v1")


def ringing(t, swing):
    """1,000 N으로 100 µs 버티고 끊어지는 테이프에 28 kHz 울림이 얹힌 센서 힘."""
    return np.where((t > 0) & (t < 1e-4), 1000.0, 0.0) + np.where(
        t > 0, swing * np.exp(-np.maximum(t, 0.0) / 2e-4) * np.sin(2 * np.pi * 2.8e4 * t), 0.0)


def test_shear_profiles_are_the_normal_ones_with_the_filter():
    """하중 기울기만 없다: 닿은 순간부터 시작하는 데이터에서는 거른 곡선의 첫 값이 이미 커서 구할 수 없다."""
    kept = tuple(m for m in NORMAL.metrics if m.name != "loading_slope")
    assert replace(SHEAR, objective_id=NORMAL.objective_id, lowpass_hz=0.0) == replace(NORMAL, metrics=kept) and SHEAR.lowpass_hz == 5000.0
    gates = [CATALOG.gate(f"tape_{k}_qualification_v1", "stop") for k in ("shear", "impact")]
    assert replace(gates[0], profile_id=gates[1].profile_id) == gates[1]


def test_a_different_ringing_of_the_same_tape_is_not_an_error_after_the_filter():
    t = np.linspace(-1e-4, 9e-4, 1001)                       # 데이터는 닿기 전부터, 해석은 닿은 때부터
    after = np.linspace(0.0, 1.2e-3, 2401)
    data, analysis = curve(t, ringing(t, 900.0)), curve(after, ringing(after, 300.0))
    raw, smooth = run(data, analysis, NORMAL), run(data, analysis, SHEAR)
    assert raw.metrics[0].rel_error_pct > 20 and smooth.metrics[0].rel_error_pct < 5
    assert smooth.metrics[1].name == "impulse" and smooth.metrics[1].rel_error_pct < 5
    assert smooth.r2 > 0.99 > raw.r2 and smooth.time_shift_s == raw.time_shift_s       # 시작점은 거르기 전 곡선으로


def test_data_that_start_at_the_contact_leave_no_metric_empty():
    t = np.linspace(0.0, 9e-4, 901)
    after = np.linspace(0.0, 1.2e-3, 2401)
    ev = run(curve(t, ringing(t, 300.0)), curve(after, ringing(after, 300.0)), SHEAR)
    assert [m.name for m in ev.metrics if m.rel_error_pct is None] == []


def test_no_filter_is_left_out_of_the_file_and_the_hash():
    assert "lowpass_hz" not in to_jsonable(NORMAL) and to_jsonable(SHEAR)["lowpass_hz"] == 5000
    assert content_hash(NORMAL) == content_hash(replace(NORMAL, lowpass_hz=0.0))
    assert content_hash(NORMAL) != content_hash(replace(NORMAL, lowpass_hz=5e3))


@pytest.mark.parametrize("change", [{"lowpass_hz": -1.0}, {"lowpass_hz": float("nan")},
                                    {"lowpass_hz": 5e3, "curve": "force_displacement", "time_align": "none"}])
def test_bad_filters_are_refused(change):
    with pytest.raises(MatfitError) as e:
        replace(NORMAL, **change)
    assert e.value.code is ErrorCode.INVALID_INPUT and "lowpass_hz" in e.value.message


def test_the_drawn_curves_have_the_judged_peaks():
    """화면과 리포트가 그리는 거른 곡선의 꼭대기가 지표와 같고, 거르지 않는 시험의 곡선은 자르기만 한다."""
    t, after = np.linspace(-1e-4, 9e-4, 1001), np.linspace(0.0, 1.2e-3, 2401)
    data, analysis = curve(t, ringing(t, 900.0)), curve(after, ringing(after, 300.0))
    ev = run(data, analysis, SHEAR)
    test, sim = judged_curves(data, align_simulated(data, analysis, SHEAR)[0], SHEAR.lowpass_hz)
    assert (test.y.max(), sim.y.max()) == (ev.metrics[0].observed, ev.metrics[0].simulated)
    assert test.y.max() < 0.8 * data.y.max() and sim.x[-1] <= data.x[-1]
    assert judged_curves(data, analysis, 0.0)[0] is data


def test_a_filter_needs_the_measured_range():
    with pytest.raises(MatfitError):
        replace(SHEAR, compare_range="full")
