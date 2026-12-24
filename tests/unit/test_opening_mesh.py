"""원형 구멍 둘레의 고리 요소(계약 stage28-tape-impact §6). 치수는 일반 예시값이다."""
from __future__ import annotations

import math

import numpy as np
import pytest

from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.mesh import aspect_ratios, scaled_jacobians
from ap_pkg_matfit.domain.opening import Opening, edge_gap
from ap_pkg_matfit.domain.opening_mesh import RingBox, ring_block, ring_box
from ap_pkg_matfit.domain.rig_blocks import _axis, _hex_volumes
from ap_pkg_matfit.domain.tape_stack import StackLayer, build_stack

SIZE, THICK = 1.5, 5.0


def plate(o, center, half_a, half_b, *, size=SIZE):
    """구멍 뚫린 판: 한계 선(테이프 안쪽 변)의 반폭이 `half_a`·`half_b`이고 바깥은 15 mm 더 넓다."""
    outer = max(half_a, half_b) + 15.0
    marks = [[-outer, -h - 2.0, -h, h, h + 2.0, outer] for h in (half_a, half_b)]
    box = ring_box(o, center, (-half_a, half_a, -half_b, half_b), size, *marks)
    xs = _axis(-outer, outer, size, [*marks[0], box.a0, box.a1])
    ys = _axis(-outer, outer, size, [*marks[1], box.b0, box.b1])
    x, y = (xs[:-1] + xs[1:]) / 2.0, (ys[:-1] + ys[1:]) / 2.0
    cut = np.outer((x > box.a0) & (x < box.a1), (y > box.b0) & (y < box.b1))
    stack = build_stack(xs, ys, [StackLayer("plate", tuple(np.linspace(0.0, THICK, 4).tolist()), ~cut)])
    return stack, ring_block(o, center, box, stack, "plate", size), box


def random_holes(low, high, count, rng):
    """테이프 안쪽 변까지의 간격이 low ~ high인 구멍."""
    while count:
        half = rng.uniform(6.0, 25.0, 2)
        r = rng.uniform(3.0, half.min() - 0.5)
        center = tuple(float(v) for v in rng.uniform(-1.0, 1.0, 2) * (half - r - 0.5))
        o = Opening("circle", 2.0 * r)
        if low <= edge_gap(o, -center[0], -center[1], *half) < high:
            count -= 1
            yield o, center, *half


@pytest.mark.parametrize(("low", "high", "worst_aspect"), [(0.5, 1.0, 20.0), (1.0, 2.0, 12.0), (2.0, 10.0, 6.0)])
def test_random_holes_give_good_elements(low, high, worst_aspect):
    """구멍 300개(간격마다 100개): 뒤집힌 요소 없음, 종횡비 한도 안, 상자는 한계 선 안, 부피 = 상자 − 원 위의 다각형."""
    for o, center, ha, hb in random_holes(low, high, 100, np.random.default_rng(28)):
        stack, ring, box = plate(o, center, ha, hb)
        nodes = np.concatenate([stack.nodes, ring.nodes])
        assert scaled_jacobians(nodes, ring.elements).min() > 0.5
        assert max(aspect_ratios(nodes, ring.elements).max(), aspect_ratios(nodes, stack.elements).max()) <= worst_aspect
        assert -ha <= box.a0 and box.a1 <= ha and -hb <= box.b0 and box.b1 <= hb
        d = ring.nodes[ring.nodes[:, 2] == 0.0][:, :2] - center
        d = d[np.abs(np.hypot(*d.T) - o.diameter_mm / 2.0) < 1e-9]
        d = d[np.argsort(np.arctan2(d[:, 1], d[:, 0]))]
        polygon = 0.5 * np.sum(d[:, 0] * np.roll(d[:, 1], -1) - np.roll(d[:, 0], -1) * d[:, 1])
        assert 0.95 < polygon / (math.pi * o.diameter_mm ** 2 / 4.0) < 1.0
        full = (box.a1 - box.a0) * (box.b1 - box.b0)
        assert _hex_volumes(nodes, ring.elements).sum() == pytest.approx((full - polygon) * THICK, rel=1e-9)


def test_ring_uses_the_grid_nodes_and_faces_point_outward():
    stack, ring, box = plate(Opening("circle", 25.0), (1.0, -0.5), 14.5, 14.5)
    nodes = np.concatenate([stack.nodes, ring.nodes])
    used = np.unique(ring.elements)
    shared, new = used[used < len(stack.nodes)], used[used >= len(stack.nodes)]
    assert np.array_equal(new, np.arange(len(stack.nodes), len(nodes)))
    on_box = (np.isin(stack.nodes[:, 0], (box.a0, box.a1)) & (stack.nodes[:, 1] >= box.b0) & (stack.nodes[:, 1] <= box.b1)
              | np.isin(stack.nodes[:, 1], (box.b0, box.b1)) & (stack.nodes[:, 0] >= box.a0) & (stack.nodes[:, 0] <= box.a1))
    assert np.array_equal(shared, np.flatnonzero(on_box))                    # 상자 둘레의 절점을 빠짐없이 나눠 쓴다
    assert len(np.unique(nodes.round(9), axis=0)) == len(nodes)              # 겹친 절점 없음
    for faces, z, sign in ((ring.bottom, 0.0, -1.0), (ring.top, THICK, 1.0)):
        p = nodes[faces]
        assert (p[:, :, 2] == z).all()
        assert (sign * np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1])[:, 2] > 0).all()


def test_ring_box_avoids_thin_elements():
    """변은 원에서 요소 하나만큼 떨어지고, 가까운 한계 선이나 격자선이 있으면 그 선에 맞춘다."""
    o, far = Opening("circle", 10.0), (-20.0, 20.0, -20.0, 20.0)
    assert ring_box(o, (0.0, 0.0), far, 1.5, [], []) == RingBox(-6.5, 6.5, -6.5, 6.5)
    assert ring_box(o, (0.0, 0.0), far, 1.5, [7.4, 5.2], []).a1 == 7.4       # 5.2는 원에서 0.2 mm라 쓰지 않는다
    assert ring_box(o, (0.0, 0.0), (-7.9, 20.0, -20.0, 20.0), 1.5, [], []).a0 == -7.9
    assert ring_box(Opening("circle", 40.0), (0.0, 0.0), (-40.0, 40.0, -40.0, 40.0), 1.5, [], []).a1 == 23.0      # 0.15·R


def test_wrong_openings_are_rejected():
    stack, _ring, box = plate(Opening("circle", 10.0), (0.0, 0.0), 14.5, 14.5)
    with pytest.raises(MatfitError, match="원형 구멍에만"):
        ring_box(Opening("rect", size_a_mm=5.0, size_b_mm=5.0), (0.0, 0.0), (-9, 9, -9, 9), 1.5, [], [])
    with pytest.raises(MatfitError, match="상자 밖으로"):
        ring_block(Opening("circle", 14.0), (0.0, 0.0), box, stack, "plate", SIZE)
