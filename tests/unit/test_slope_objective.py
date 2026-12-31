"""시험이 파손하기 전까지만 견주는 목적함수('기울기만'). 값은 모두 지어낸 값."""
from __future__ import annotations

import dataclasses
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.objectives import (
    Evaluation, ObjectiveSpec, before_failure, evaluate, unmeasured_reason,
)
from ap_pkg_matfit.domain.results import SimulationResult
from ap_pkg_matfit.domain.specimens import ObservationSet
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog

K, BREAK, END = 120.0, 0.6, 1.0
X = np.linspace(0.0, END, 501)


@pytest.fixture(scope="module")
def spec(tmp_path_factory: pytest.TempPathFactory) -> ObjectiveSpec:
    return FileProfileCatalog(tmp_path_factory.mktemp("p")).objective("bending_slope_v1")


@pytest.fixture(scope="module")
def full(tmp_path_factory: pytest.TempPathFactory) -> ObjectiveSpec:
    return FileProfileCatalog(tmp_path_factory.mktemp("q")).objective("bending_stiffness_v1")


def fd(y: np.ndarray, x: np.ndarray = X) -> CurveSeries:
    return CurveSeries(x, y, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N", None)


def run(y_obs: np.ndarray, y_sim: np.ndarray, spec: ObjectiveSpec, x_sim: np.ndarray = X,
        failure: bool | None = True, off: bool = False) -> Evaluation:
    """`off` = 재료의 파손을 끄고 푼 해석."""
    obs = ObservationSet("ds", "c1", "fit", fd(y_obs), None, (), True, None, "mean")
    return evaluate(obs, SimulationResult("c1", (("force_displacement", fd(y_sim, x_sim)),), failure, None, "normal",
                                          failure_off=off), spec)


def broken(residual: float = 0.0, k: float = K, at: float = BREAK) -> np.ndarray:
    return np.where(X <= at, k * X, residual * k * at)


def best_scale(y_obs: np.ndarray, spec: ObjectiveSpec) -> tuple[float, Evaluation]:
    """곧은 해석 곡선 가운데 손실이 가장 작은 기울기."""
    ks = K * np.linspace(0.3, 1.5, 1201)
    evs = [run(y_obs, k * X, spec) for k in ks]
    i = int(np.argmin([e.loss if e.loss is not None else np.inf for e in evs]))
    return float(ks[i]), evs[i]


def test_exact_slope_scores_zero_and_ignores_the_drop(spec: ObjectiveSpec) -> None:
    ev = run(broken(), K * X, spec)
    assert ev.status == "evaluated" and ev.loss == pytest.approx(0.0, abs=1e-9) and ev.r2 == pytest.approx(1.0)
    assert ev.compare_until == pytest.approx(BREAK)
    assert ev.failure_match is None                     # 파손을 견주지 않는다
    assert [m.name for m in ev.metrics] == ["stiffness"]
    assert ev.metrics[0].observed == pytest.approx(K) and ev.metrics[0].verdict == "challenge_pass"


def test_full_goal_settles_between_and_slope_goal_does_not(spec: ObjectiveSpec, full: ObjectiveSpec) -> None:
    """이 계약의 원인: 파손 시점이 다르면 '파손까지'는 기울기를 낮춘 쪽이 이긴다."""
    ks = K * np.linspace(0.5, 1.2, 141)

    def best(s: ObjectiveSpec) -> float:
        losses = [run(broken(), np.where(X <= 0.9, k * X, 0.0), s).loss for k in ks]
        return float(ks[int(np.argmin([np.inf if v is None else v for v in losses]))])
    assert best(full) < 0.9 * K
    assert best(spec) == pytest.approx(K, rel=0.006)


@pytest.mark.parametrize("shape", ["toe", "bend", "toe_and_bend"])
def test_best_point_keeps_the_slope_with_toe_or_bend(spec: ObjectiveSpec, shape: str) -> None:
    """초기 눌림(기울기가 서서히 붙음)이나 파손 전 휨이 있어도 손실이 가장 작은 자리의 강성 오차는 1 % 이하."""
    x = X
    if "toe" in shape:
        x = np.where(X < 0.08, X ** 2 / 0.16, X - 0.04)
    y = K * x
    if "bend" in shape:
        y = np.where(X <= 0.35, y, np.interp(0.35, X, y) + 0.6 * K * (X - 0.35))
    k, ev = best_scale(np.where(X <= BREAK, y, 0.0), spec)
    assert ev.metrics[0].rel_error_pct is not None and ev.metrics[0].rel_error_pct <= 1.0, (shape, k)


def test_simulation_that_breaks_later_in_the_range_is_compared_until_then(spec: ObjectiveSpec) -> None:
    """강성 구간(최대 하중의 50 %까지)은 덮고 시험보다 먼저 파손한 해석: 파손 전까지로 점수를 낸다."""
    ev = run(broken(), broken(at=0.4), spec)
    assert ev.status == "evaluated" and ev.compare_until == pytest.approx(0.4)
    assert ev.loss == pytest.approx(0.0, abs=1e-9) and ev.notes == ()


def test_simulation_that_breaks_before_the_range_cannot_be_scored(spec: ObjectiveSpec) -> None:
    ev = run(broken(), broken(at=0.2), spec)
    assert (ev.status, ev.loss, ev.metrics[0].simulated) == ("not_evaluated", None, None)
    assert "sim_failed_early" in ev.notes and "크게 떨어져" in unmeasured_reason(ev, spec)


def ringing(size: float, decay: float | None = None) -> np.ndarray:
    """누르개가 부딪히며 생긴 떨림(최대 하중에 대한 진폭, 주기 0.03 mm). `decay` = 줄어드는 거리 [mm](None = 일정)."""
    fade = 1.0 if decay is None else np.exp(-X / decay)
    return size * K * BREAK * fade * np.sin(2 * np.pi * X / 0.03)


@pytest.mark.parametrize("wave", [ringing(0.05), ringing(0.08), ringing(0.15, 0.12), ringing(0.24, 0.12)])
def test_ringing_simulation_did_not_break(spec: ObjectiveSpec, wave: np.ndarray) -> None:
    """파손을 끄고 푼 해석: 하중이 떨림으로 20 % 넘게 내려가도 시험의 파손 변위 전에 앞선 봉우리를 되찾으면 파손이 아니다."""
    ev = run(broken(), K * X + wave, spec, failure=False, off=True)
    assert ev.status == "evaluated" and ev.notes == () and ev.compare_until == pytest.approx(BREAK)
    assert ev.metrics[0].rel_error_pct is not None and ev.metrics[0].rel_error_pct < 6.0


@pytest.mark.parametrize("off", [False, True])
@pytest.mark.parametrize("residual", [0.0, 0.7])
def test_ringing_simulation_that_breaks_is_still_found(spec: ObjectiveSpec, residual: float, off: bool) -> None:
    early = run(broken(), broken(residual, at=0.2) + ringing(0.02, 0.12), spec, off=off)
    assert (early.status, early.loss) == ("not_evaluated", None) and "sim_failed_early" in early.notes
    later = run(broken(), broken(residual, at=0.4) + ringing(0.02, 0.12), spec, off=off)
    assert later.status == "evaluated" and later.compare_until == pytest.approx(0.4, abs=0.02)


@pytest.mark.parametrize("ring", [0.0, 0.03, 0.05])
@pytest.mark.parametrize("scale,left,share", [(1.48, 0.6, 0.45), (2.14, 0.7, 0.35)])
def test_partly_broken_simulation_with_a_wrong_modulus_is_not_scored(spec: ObjectiveSpec, scale: float, left: float,
                                                                     share: float, ring: float) -> None:
    """파손을 켠 채 푼 해석에서 한 층만 먼저 깨지고 하중이 다시 봉우리를 넘는 곡선. 그 뒤까지 견주면 탄성계수가 1.5~2배인 후보의
    기울기가 우연히 맞는다."""
    y = scale * K * X * np.where(X <= share * BREAK, 1.0, left) + ringing(ring)
    ev = run(broken(), y, spec)
    assert (ev.status, ev.loss) == ("not_evaluated", None) and "sim_failed_early" in ev.notes
    assert "크게 떨어져" in unmeasured_reason(ev, spec)


def test_short_simulation_cannot_be_scored(spec: ObjectiveSpec) -> None:
    x = np.linspace(0.0, 0.2, 101)
    ev = run(broken(), K * x, spec, x, None)
    assert ev.status == "not_evaluated" and "sim_short" in ev.notes and "종료 시간" in unmeasured_reason(ev, spec)
    x = np.linspace(0.0, 0.45, 101)                     # 강성 구간은 덮은 짧은 해석
    ev = run(broken(), 0.9 * K * x, spec, x, None)
    assert ev.status == "evaluated" and ev.compare_until == pytest.approx(0.45)
    assert ev.metrics[0].rel_error_pct == pytest.approx(10.0, abs=1e-6)


@pytest.mark.parametrize("residual,at", [(0.0, BREAK), (0.7, BREAK), (None, END)])
def test_any_drop_or_none_is_scored(spec: ObjectiveSpec, residual: float | None, at: float) -> None:
    """30 %만 떨어지는 데이터와 급락이 없는 데이터에서도 점수가 난다."""
    ev = run(K * X if residual is None else broken(residual), 0.95 * K * X, spec, failure=None)
    assert ev.status == "evaluated" and ev.compare_until == pytest.approx(at)
    assert ev.metrics[0].rel_error_pct == pytest.approx(5.0, abs=1e-6)


def test_partial_first_drop_then_higher_peak(spec: ObjectiveSpec) -> None:
    """한 층이 먼저 깨지는 데이터: 첫 강하까지로 강성 구간과 비교 구간을 정한다."""
    y = np.where(X <= 0.3, K * X, np.where(X <= 0.8, 0.65 * K * X, 0.0))
    ev = run(y, K * X, spec)
    assert ev.compare_until == pytest.approx(0.3) and ev.loss == pytest.approx(0.0, abs=1e-9)


def test_shared_cut_helper(spec: ObjectiveSpec) -> None:
    cut = before_failure(fd(broken()), spec)
    assert cut.until == pytest.approx(BREAK) and cut.target.x[-1] == pytest.approx(BREAK)
    assert cut.span == (pytest.approx(0.06), pytest.approx(0.3))
    assert cut.stiffness(fd(K * X)) == pytest.approx(K)
    assert before_failure(fd(broken()), dataclasses.replace(spec, stiffness_range=None)).span is None
