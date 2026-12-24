"""판에 뚫은 원형 구멍의 둘레를 채우는 육면체 고리(계약 stage28-tape-impact §6). 순수 계산, 결정적.

구멍을 감싼 사각 상자의 **안**만 만든다. 상자 밖은 `tape_stack.build_stack`의 직교 격자가 그대로 채우고, 고리는 상자 둘레의
절점을 그 격자의 번호 그대로 쓴다. 좌표는 `build_stack`과 같은 (a, b, n)이다.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from .errors import ErrorCode, MatfitError
from .opening import Opening
from .tape_stack import StackMesh

MIN_EDGE_MM = 0.5               # 고리의 반지름 방향 요소가 이보다 짧아지지 않게 층 수를 정한다
_MARGIN = 0.15                  # 원에서 상자 변까지의 폭 / 반지름(요소 크기가 더 크면 요소 크기)
_TOL = 1e-9


@dataclass(frozen=True, slots=True)
class RingBox:
    """구멍을 감싼 상자. 격자선이 네 변을 지나야 한다."""
    a0: float
    a1: float
    b0: float
    b1: float


@dataclass(frozen=True, eq=False, slots=True)
class RingBlock:
    """고리의 새 절점과 요소. 번호는 격자의 절점 뒤로 이어지고, `bottom`·`top`은 바깥을 향하는 4절점면이다."""
    nodes: np.ndarray
    elements: np.ndarray
    bottom: np.ndarray
    top: np.ndarray


def _radius(o: Opening) -> float:
    if o.shape != "circle" or not o.diameter_mm:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"고리 메쉬는 원형 구멍에만 만듭니다(넣은 모양 {o.shape!r})")
    return float(o.diameter_mm) / 2.0


def ring_box(o: Opening, center: tuple[float, float], limits: tuple[float, float, float, float], size_mm: float,
             lines_a: Sequence[float], lines_b: Sequence[float]) -> RingBox:
    """원에서 요소 하나쯤 떨어진 상자. `limits` = 상자가 넘지 못하는 선 (a0, a1, b0, b1), `lines_*` = 다른 격자선.
    한계 선까지 남는 폭이 요소 하나보다 좁으면 한계 선에, 요소 하나 안에 격자선이 있으면 그 선에 맞춰 얇은 요소를 막는다."""
    r = _radius(o)
    margin = max(size_mm, _MARGIN * r)

    def side(c: float, sign: int, limit: float, lines: Sequence[float]) -> float:
        rim = c + sign * r
        at = rim + sign * margin
        if sign * (limit - at) < size_mm:
            return float(limit)
        near = [float(v) for v in lines if abs(v - at) < size_mm and sign * (v - rim) >= MIN_EDGE_MM]
        return min(near, key=lambda v: abs(v - at), default=at)

    (ca, cb), (a0, a1, b0, b1) = center, limits
    return RingBox(side(ca, -1, a0, lines_a), side(ca, 1, a1, lines_a),
                   side(cb, -1, b0, lines_b), side(cb, 1, b1, lines_b))


def _perimeter(points: np.ndarray, box: RingBox) -> np.ndarray:
    """상자의 네 변 위에 있는 점의 번호(반시계)."""
    a, b = points.T
    in_a, in_b = (a > box.a0 - _TOL) & (a < box.a1 + _TOL), (b > box.b0 - _TOL) & (b < box.b1 + _TOL)
    on = (in_b & (np.minimum(abs(a - box.a0), abs(a - box.a1)) <= _TOL)
          | in_a & (np.minimum(abs(b - box.b0), abs(b - box.b1)) <= _TOL))
    at = np.flatnonzero(on)
    mid = ((box.a0 + box.a1) / 2.0, (box.b0 + box.b1) / 2.0)
    return at[np.argsort(np.arctan2(b[at] - mid[1], a[at] - mid[0]), kind="stable")]


def ring_block(o: Opening, center: tuple[float, float], box: RingBox, stack: StackMesh, layer: str,
               size_mm: float) -> RingBlock:
    """`layer`에서 비워 둔 상자를 채운다. 둘레 절점마다 구멍 중심으로 그은 반직선이 원과 만나는 점까지를 고르게 나누고,
    두께 방향 층은 `layer`와 같다."""
    r, c = _radius(o), np.asarray(center, dtype=float)
    corners = np.array([(a, b) for a in (box.a0, box.a1) for b in (box.b0, box.b1)]) - c
    narrow = float(np.abs(corners).min()) - r
    if narrow <= _TOL:
        raise MatfitError(ErrorCode.MESH_INVALID, f"구멍(지름 {2.0 * r:.6g} mm)이 둘레를 채울 상자 밖으로 나갑니다 — 구멍의 "
                                                  "지름이나 위치를 고치세요")
    wide = float(np.hypot(*corners.T).max()) - r
    m = max(1, min(math.ceil((narrow + wide) / (2.0 * size_mm) - _TOL), math.floor(narrow / MIN_EDGE_MM + _TOL)))

    grid = stack.grids[layer].reshape(len(stack.grids[layer]), -1)
    placed = grid[:, grid[0] >= 0]                                       # 층마다 같은 자리에 절점이 있다
    outer = placed[:, _perimeter(stack.nodes[placed[0], :2], box)]       # (면, 둘레)
    rim = stack.nodes[outer[0], :2]
    ray = rim - c
    circle = c + ray * (r / np.hypot(*ray.T))[:, None]

    planes, n = outer.shape
    first = len(stack.nodes)
    inner = first + np.arange(planes * m * n).reshape(planes, m, n)
    ids = np.concatenate([outer[:, None, :], inner], axis=1)             # (면, 원 쪽으로 층, 둘레)
    share = np.arange(1, m + 1)[:, None, None] / m
    flat = (rim + (circle - rim) * share).reshape(-1, 2)
    z = stack.nodes[outer[:, 0], 2]
    nodes = np.column_stack([np.tile(flat, (planes, 1)), np.repeat(z, m * n)])

    after = np.roll(ids, -1, axis=2)
    quads = np.stack([ids[:, :-1], after[:, :-1], after[:, 1:], ids[:, 1:]], axis=-1).reshape(planes, -1, 4)
    elements = np.concatenate([quads[:-1], quads[1:]], axis=2).reshape(-1, 8)
    return RingBlock(nodes, elements, quads[0][:, ::-1], quads[-1])


__all__ = ["MIN_EDGE_MM", "RingBlock", "RingBox", "ring_block", "ring_box"]
