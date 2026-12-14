"""물리 스케일 재중심(stage15) 순수 함수: 지표비, 트리거, 단계 한도, 멈춤, 부호 불일치, 고정 범위 제안, hard, ρ 판정."""
from __future__ import annotations

import math

import pytest

from ap_pkg_matfit.domain.objectives import Evaluation, MetricResult
from ap_pkg_matfit.domain.prescale import (judge_shift, metric_errors, plan_shift, shape_problem, stop_reason,
                                           widen_toward)

L = math.log10
X0 = 1.0e4
BOX = (L(X0 / 2), L(X0 * 2))           # 자동 범위 ×0.5~×2(log10)
HARD = (L(1e2), L(5e5))


def _ev(case, *metrics, status="evaluated", fmatch=None, notes=()):
    ms = tuple(MetricResult(n, "-", o, s, None, "fail") for n, o, s in metrics)
    return Evaluation(case, ms, None, fmatch, status, 1.0 if status == "evaluated" else None, notes)


def _plan(errors, *, kinds=("modulus",), movable=(True,), box=BOX, point=(L(X0),), hard=HARD, **kw):
    n = len(kinds)
    return plan_shift(tuple(f"k{i}" for i in range(n)), kinds, (True,) * n, movable, point * n if len(point) == 1 else point,
                      (box[0],) * n, (box[1],) * n, (hard[0],) * n, (hard[1],) * n, errors, **kw)


def test_metric_errors_geometric_mean_and_filters():
    evs = [_ev("a", ("stiffness", 2.0, 1.0), ("impulse", 5.0, 1.0)),
           _ev("b", ("stiffness", 8.0, 1.0), ("max_load", 1.0, 0.0))]
    e = metric_errors(evs)
    assert set(e) == {"stiffness"}                       # 표에 없는 지표·0 이하 값은 뺀다
    assert e["stiffness"] == pytest.approx(L(4.0))       # 기하평균(2, 8) = 4


def test_shape_problem():
    assert shape_problem("not_evaluated", ()) != ""
    assert "파손" in shape_problem("evaluated", [_ev("a", fmatch=False)])
    assert "겹침" in shape_problem("evaluated", [_ev("a", notes=("insufficient_overlap",))])
    assert shape_problem("evaluated", [_ev("a", fmatch=True)]) == ""


def test_inside_inner_half_does_not_move():
    p = _plan({"stiffness": L(1.3)})                    # E ×1.3 < ×1.41(안쪽 절반 경계)
    assert p.action == "none" and p.applied == (0.0,) and "범위 유지" in p.notes[0]


def test_bending_ratio_moves_by_same_factor_keeping_width():
    p = _plan({"stiffness": L(2.5)})
    assert p.action == "move"
    assert 10 ** p.applied[0] == pytest.approx(2.5)
    assert p.box_hi[0] - p.box_lo[0] == pytest.approx(BOX[1] - BOX[0])      # 폭 유지
    assert 10 ** p.point[0] == pytest.approx(2.5 * X0)
    assert "범위 이동 1단계" in p.notes[0]


def test_impact_peak_force_uses_exponent_and_step_cap():
    # 최대 충격력 1.25배 → E ×1.25^(1/0.45) ≈ 1.64배(굽힘이면 안쪽 절반 안이지만 충격은 이동)
    p = _plan({"peak_force": L(1.25)})
    assert p.action == "move" and 10 ** p.applied[0] == pytest.approx(1.25 ** (1 / 0.45))
    # 2배 → 4.66배 예측이지만 단계당 4배로 자른다
    q = _plan({"peak_force": L(2.0)})
    assert 10 ** q.applied[0] == pytest.approx(4.0)


def test_contact_time_negative_exponent_moves_same_direction_as_peak_force():
    p = _plan({"peak_force": L(1.5), "contact_time": L(1.5 ** (-1.0))})     # 둘 다 "E가 더 커야"
    assert p.action == "move" and p.applied[0] > 0


def test_opposite_metric_signs_do_not_move():
    p = _plan({"stiffness": L(1.6), "peak_force": L(0.8)})
    assert p.action == "conflict" and p.applied == (0.0,)
    assert any("서로 반대" in n for n in p.notes)


def test_over_five_times_stops():
    p = _plan({"stiffness": L(6.0)})
    assert p.action == "stop" and "5배" in p.notes[0]
    assert stop_reason({"stiffness": L(6.0)}, ["strength"]) == ""      # 옮길 종류가 아니면 멈추지 않는다


def test_manual_range_is_not_moved_but_suggested():
    p = _plan({"stiffness": L(3.0)}, movable=(False,))
    assert p.action == "none" and p.applied == (0.0,)
    assert p.notes and p.notes[0].startswith("제안:")


def test_hard_limit_clips_and_reports():
    x0 = 3.0e5
    p = _plan({"stiffness": L(3.0)}, box=(L(x0 / 2), L(x0 * 2 if x0 * 2 < 5e5 else 5e5)), point=(L(x0),))
    assert p.action == "move"
    assert p.box_hi[0] == pytest.approx(HARD[1]) and p.point[0] <= HARD[1] + 1e-12
    assert any("물리 한계" in n for n in p.notes)


def test_group_kind_moves_all_layers_together_and_other_kinds_stay():
    p = _plan({"stiffness": L(2.0)}, kinds=("modulus", "modulus", "strength"), movable=(True, True, True))
    assert p.applied[0] == pytest.approx(L(2.0)) and p.applied[1] == pytest.approx(L(2.0))
    assert p.applied[2] == 0.0                              # σy를 가리키는 지표 없음


def test_judge_accept_partial_revert_and_measured_slope():
    e0 = {"peak_force": L(1.5)}
    shift = {"modulus": L(1.5) / 0.45}
    exact = judge_shift(e0, {"peak_force": 0.0}, shift)
    assert exact.verdict == "accept" and exact.rho == pytest.approx(1.0)
    assert exact.slopes["peak_force"] == pytest.approx(0.45)
    weak = judge_shift(e0, {"peak_force": L(1.5) * 0.6}, shift)          # 40%만 개선
    assert weak.verdict == "partial"
    wrong = judge_shift(e0, {"peak_force": L(1.5) * 1.2}, shift)         # 나빠짐 = 방향 틀림
    assert wrong.verdict == "revert" and wrong.rho < 0
    assert judge_shift(e0, {}, shift).verdict == "revert"


def test_measured_slope_is_clamped():
    e0 = {"stiffness": L(2.0)}
    j = judge_shift(e0, {"stiffness": L(2.0) * 0.99}, {"modulus": L(2.0)})   # 거의 무감도
    assert j.verdict == "revert"
    assert "stiffness" not in j.slopes or j.slopes["stiffness"] >= 0.25


def test_widen_toward_only_extends_in_move_direction():
    lo, hi = widen_toward((0.0, 0.0), (1.0, 1.0), (0.4, -0.3), (-5.0, -0.1), (5.0, 5.0))
    assert lo == (0.0, -0.1) and hi == (1.4, 1.0)
