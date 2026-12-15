"""단계 17 B — 추가 탐색 새 범위 규칙(domain.continuation.plan_continue)."""
from __future__ import annotations

import math

import pytest

from ap_pkg_matfit.domain.continuation import plan_continue
from ap_pkg_matfit.domain.optimization import SearchSpace

KEYS = ("a.static_e", "b.static_e")


def _space(x0=(1.0e4, 2.0e4), hard_hi=(5e5, 5e5)):
    lo = tuple(x / 2 for x in x0)
    hi = tuple(min(x * 2, h) for x, h in zip(x0, hard_hi))
    return SearchSpace(KEYS, lo, hi, ("MPa", "MPa"), (1e2, 1e2), hard_hi, x0, (True, True), ("auto", "auto"))


def _pts(vals):
    """손실 = 정답(a 4e4, b 2e4)과의 log 거리."""
    return [((a, b), abs(math.log10(a / 4e4)) + abs(math.log10(b / 2e4))) for a, b in vals]


def test_edge_key_moves_and_inside_key_narrows():
    sp = _space()
    vals = [(5e3, 1.5e4), (1e4, 2.2e4), (1.5e4, 1.9e4), (1.95e4, 2.05e4), (1.9e4, 1.8e4), (8e3, 3e4)]
    pts = _pts(vals)
    best = min(pts, key=lambda p: p[1])[0]
    box = plan_continue(sp, sp.lower, sp.upper, pts, best)
    a, b = box.keys
    assert a.status == "edge" and a.direction == 1                     # a 최선점이 상한 가장자리
    assert a.lower == pytest.approx(best[0] / 4 ** 0.25) and a.upper == pytest.approx(best[0] * 4 ** 0.75)  # ×4 폭
    assert a.upper > 4e4 > a.lower                                     # 정답 쪽으로 옮겨 정답을 포함
    assert b.status == "inside" and b.direction == 0
    assert b.upper / b.lower < 4.0 and b.lower <= best[1] <= b.upper   # 좁힘, 최선점 포함
    assert box.best == best
    assert any("a.static_e ↑" in n for n in box.notes)


def test_limit_key_is_reported_and_not_moved_past_limit():
    sp = _space(hard_hi=(2.0e4, 5e5))                                  # a 절대 상한 = 시작 상한
    pts = _pts([(5e3, 2e4), (1.2e4, 2e4), (1.99e4, 2e4), (2.0e4, 2.1e4)])
    best = (2.0e4, 2e4)
    box = plan_continue(sp, sp.lower, sp.upper, pts, best)
    a = box.keys[0]
    assert a.status == "limit" and a.upper == pytest.approx(2.0e4) and a.lower < 2.0e4
    assert any("한계에 막힘" in n for n in box.notes)


def test_all_inside_warns_and_narrows_around_best():
    sp = _space()
    pts = _pts([(8e3, 1.6e4), (1.0e4, 2.0e4), (1.1e4, 2.1e4), (1.2e4, 1.9e4), (6e3, 3.5e4)])
    best = (1.1e4, 2.1e4)
    box = plan_continue(sp, sp.lower, sp.upper, pts, best)
    assert {k.status for k in box.keys} == {"inside"}
    assert any("안쪽" in n for n in box.notes)
    for k, x in zip(box.keys, best):
        assert k.lower <= x <= k.upper and k.upper / k.lower <= 4.0 + 1e-9


def test_explored_range_includes_points_outside_plan_box():
    """적응형 탐색이 계획 범위 밖으로 옮겨 평가한 점도 '탐색한 범위'에 든다(최선점이 그 안쪽이면 안쪽)."""
    sp = _space()
    pts = _pts([(1e4, 2e4), (3e4, 2e4), (3.5e4, 2e4), (6e4, 2e4)])
    box = plan_continue(sp, sp.lower, sp.upper, pts, (3.5e4, 2e4))
    a = box.keys[0]
    assert a.explored_upper == pytest.approx(6e4) and a.status == "inside"      # 계획 상한 2e4 밖이지만 안쪽


def test_new_box_stays_inside_hard_limits():
    sp = _space(hard_hi=(3.0e4, 5e5))
    pts = _pts([(5e3, 2e4), (1e4, 2e4), (1.95e4, 2e4)])
    box = plan_continue(sp, sp.lower, sp.upper, pts, (1.95e4, 2e4))
    a = box.keys[0]
    assert a.status == "edge" and a.upper <= 3.0e4 + 1e-9
    assert a.upper / a.lower == pytest.approx(4.0)                     # 폭 유지, 한계 안으로 밀어 넣음
