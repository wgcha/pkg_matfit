"""이슈 88: 충격 F–t 시작점 정렬·펄스 잘림 검출·상승 기울기·v2 목적함수."""
from __future__ import annotations

import json

import numpy as np
import pytest

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.domain.curves import (
    AxisKind, CurveSeries, impact_features, onset_time, pulse_incomplete, shift_time,
)
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.objectives import (
    Evaluation, MetricSpec, ObjectiveSpec, align_simulated, evaluate, onset_shift_s,
)
from ap_pkg_matfit.domain.results import SimulationResult
from ap_pkg_matfit.domain.specimens import ObservationSet
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog

A, T = 1000.0, 1.5e-4          # 피크 [N], 펄스 길이 [s]
IMPACT_METRICS = tuple(MetricSpec(m) for m in ("peak_force", "impulse", "rise_time", "contact_time",
                                                "loading_slope"))


def ft(t, y) -> CurveSeries:
    return CurveSeries(np.asarray(t, float), np.asarray(y, float), AxisKind.TIME, AxisKind.FORCE, "s", "N", None)


def pulse(delay: float = 0.0, end: float | None = None, n: int = 3001, amp: float = A) -> CurveSeries:
    """[0, end]에서 delay 뒤에 시작하는 반 사인 펄스(그 전·후는 0)."""
    end = (delay + T) if end is None else end
    t = np.linspace(0.0, end, n)
    s = t - delay
    y = np.where((s >= 0) & (s <= T), amp * np.sin(np.pi * np.clip(s, 0, T) / T), 0.0)
    return ft(t, y)


def obs(curve: CurveSeries) -> ObservationSet:
    return ObservationSet("ds", "c1", "fit", curve, None, (), None, None, "mean")


def sim(curve: CurveSeries) -> SimulationResult:
    return SimulationResult("c1", (("force_time", curve),), None, None, "normal")


def spec(align: str = "onset", **kw) -> ObjectiveSpec:
    return ObjectiveSpec("imp", "force_time", IMPACT_METRICS, r2_weight=0.5, time_align=align, **kw)


# ---------------------------------------------------------------- curves

def test_onset_time_interpolates_first_crossing():
    c = ft([0.0, 1.0, 2.0, 3.0], [0.0, 10.0, 30.0, 5.0])
    assert onset_time(c, 20.0) == pytest.approx(1.5)
    assert onset_time(c, 0.0 + 1e-9) == pytest.approx(1e-10)
    assert onset_time(c, 31.0) is None
    with pytest.raises(MatfitError):
        onset_time(c, 0.0)


def test_shift_time_keeps_values_and_records_history():
    c = pulse(delay=3e-5)
    s = shift_time(c, 3e-5)
    assert s.x[0] == pytest.approx(-3e-5) and np.array_equal(s.y, c.y)
    assert s.history[-1].startswith("time_shift:")


def test_pulse_incomplete_flags_truncated_simulation():
    assert not pulse_incomplete(pulse())
    assert pulse_incomplete(pulse(delay=3e-5, end=T))           # 펄스 도중 종료
    fd = CurveSeries(np.array([0.0, 1.0]), np.array([0.0, 1.0]), AxisKind.DISPLACEMENT, AxisKind.FORCE,
                     "mm", "N", None)
    assert not pulse_incomplete(fd)


def test_loading_slope_half_sine():
    f = impact_features(pulse(n=40001))
    want = 0.4 * A / (T / np.pi * (np.arcsin(0.5) - np.arcsin(0.1)))
    assert f.loading_slope == pytest.approx(want, rel=1e-3)
    flat = impact_features(ft([0.0, 1.0], [0.0, 0.0]))
    assert flat.loading_slope is None


# ---------------------------------------------------------------- 정렬·평가

def test_onset_shift_uses_same_absolute_level():
    o, s = pulse(), pulse(delay=3e-5, end=3e-5 + 1.5 * T)
    sh = onset_shift_s(o, s, "onset", 0.05, None)
    assert sh == pytest.approx(3e-5, rel=1e-3)
    assert onset_shift_s(o, s, "onset", 0.05, 25.0) == pytest.approx(3e-5, rel=1e-3)
    assert onset_shift_s(o, s, "none") is None
    assert onset_shift_s(o, ft([0.0, 1.0], [0.0, 1.0]), "onset", 0.05, None) is None   # 해석이 수준 미달


def test_evaluate_aligns_delayed_simulation():
    o, s = pulse(), pulse(delay=3e-5, end=3e-5 + 1.5 * T)
    raw = evaluate(obs(o), sim(s), spec("none"))
    ev = evaluate(obs(o), sim(s), spec())
    assert ev.time_shift_s == pytest.approx(3e-5, rel=1e-3) and raw.time_shift_s is None
    assert ev.r2 == pytest.approx(1.0, abs=1e-4) and raw.r2 < 0.5
    assert ev.status == "evaluated" and ev.loss == pytest.approx(0.0, abs=5e-3)
    assert raw.loss > ev.loss + 0.2
    # 지표 4개는 이동 불변(정렬 여부와 같은 값)
    same = {m.name: m.simulated for m in raw.metrics}
    for m in ev.metrics:
        assert m.simulated == pytest.approx(same[m.name], rel=1e-9)
    assert "sim_pulse_incomplete" not in ev.notes


def test_evaluate_flags_truncated_and_missing_onset():
    o = pulse()
    trunc = evaluate(obs(o), sim(pulse(delay=3e-5, end=T)), spec())
    assert "sim_pulse_incomplete" in trunc.notes
    flat = evaluate(obs(o), sim(ft([0.0, 2 * T], [0.0, 1.0])), spec())
    assert "onset_not_found" in flat.notes and flat.time_shift_s is None


def test_align_simulated_passthrough_for_other_specs():
    s = pulse(delay=3e-5)
    c, sh = align_simulated(pulse(), s, spec("none"))
    assert c is s and sh is None


def test_spec_validation():
    with pytest.raises(MatfitError):
        ObjectiveSpec("o", "force_displacement", (), time_align="onset")
    with pytest.raises(MatfitError):
        spec(onset_fraction=0.0)
    with pytest.raises(MatfitError):
        spec(onset_force_n=-1.0)
    with pytest.raises(MatfitError):
        ObjectiveSpec("o", "force_time", (), time_align="xcorr")    # type: ignore[arg-type]


# ---------------------------------------------------------------- 저장 호환

def test_new_fields_omitted_at_default():
    v1 = ObjectiveSpec("o", "force_time", IMPACT_METRICS)
    assert not {"time_align", "onset_fraction", "onset_force_n"} & set(to_jsonable(v1))
    ev = Evaluation("c1", (), None, None, "not_evaluated", None)
    assert "time_shift_s" not in to_jsonable(ev)
    f = impact_features(ft([0.0, 1.0], [0.0, 0.0]))
    assert "loading_slope" not in to_jsonable(f)


def test_old_evaluation_json_decodes():
    old = {"case_id": "c1", "metrics": [], "r2": None, "failure_match": None, "status": "not_evaluated",
           "loss": None, "notes": []}
    ev = decode(Evaluation, json.loads(json.dumps(old)))
    assert ev.time_shift_s is None
    new = decode(Evaluation, to_jsonable(evaluate(obs(pulse()), sim(pulse(delay=2e-5, end=2e-5 + 1.5 * T)),
                                                  spec())))
    assert new.time_shift_s == pytest.approx(2e-5, rel=1e-3)


def test_builtin_v2_profile_loads(tmp_path):
    cat = FileProfileCatalog(tmp_path)
    v2 = cat.objective("impact_curve_damage_v2")
    assert v2.time_align == "onset" and v2.onset_fraction == 0.05 and v2.onset_force_n is None
    assert "loading_slope" in {m.name for m in v2.metrics}
    v1 = cat.objective("impact_curve_damage_v1")
    assert v1.time_align == "none" and "loading_slope" not in {m.name for m in v1.metrics}
