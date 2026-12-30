"""돌출 핀형 충격체 팁의 메쉬(계약 stage8-chit §7). 순수 NumPy, 결정적.

몸통 원통의 충격면 가운데에 가는 원기둥(핀)이 튀어나온 팁이다. 핀 단면은 원통형 팁과 같은 O-grid(`rig_blocks._disk`)이고, 몸통은 그
둘레 분할을 그대로 바깥으로 이은 고리다. 핀과 몸통은 어깨 면(몸통 앞면)에서 절점을 공유한다. 핀의 잔 격자는 몸통 안쪽으로 가면서
단면 전체로 퍼진다(축 방향으로도 커질 수 있게). 좌표는 정준 (n, a, b).
"""
from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from .chit_spec import ChitMeshSpec, TipPart
from .rig_blocks import TIP_GROWTH, _disk, _tip_divisions

RIM_SLOPE = math.tan(math.radians(70.0))   # 핀 끝 가장자리 고리 한 칸의 기울기 상한: 반구 끝(R = 핀 반지름)도 요소가 찌그러지지 않는다
RIM_STRETCH = 2.0                          # 곡면이 가파른 곳에서 앞면 첫 층을 n 방향으로 늘리는 배율 상한(면에 수직인 두께를 지킨다)
STRETCH_DECAY = 0.5                        # 그 배율이 층마다 줄어드는 비
ASPECT_SHARE = 0.75                        # 요소 모서리 길이의 비를 종횡비 기준 × 이 값 안에 둔다
BODY_GROWTH = 1.4                          # 핀에서 멀어지며 몸통 요소가 커지는 비(반지름·축 방향)


@dataclass(frozen=True, slots=True)
class PinMeshPlan:
    """핀형 팁의 메쉬 계획(메쉬·화면 표시 공용). 길이는 mm."""
    quadrant_divisions: int
    radial_divisions: int                 # 핀 단면의 고리 수
    ring_fractions: tuple[float, ...]     # 핀 고리의 자리(0 = 중심 정사각형, 1 = 핀 둘레)
    pin_planes: tuple[float, ...]         # 핀 축에서 잰 층 경계(0 = 꼭짓점, 끝 = 어깨)
    body_planes: tuple[float, ...]        # 어깨에서 잰 몸통 층 경계(0 = 어깨, 끝 = 뒷면)
    body_radii: tuple[tuple[float, ...], ...]     # 몸통 층 경계마다: 핀 둘레를 이은 고리부터 몸통 둘레까지의 반지름
    capped: bool                          # 자동 분할이 상한에 걸렸다
    elements: int
    min_edge_mm: float                    # 대략값: 앞면 층 두께·핀 단면 요소 크기 중 최소
    cap_facet_deg: float | None           # 핀 끝 곡면의 이웃 면 법선 각(가장자리 고리 제외, 평평한 끝 None)


def _sag(rho: float, R: float | None) -> float:
    return 0.0 if R is None else R - math.sqrt(max(R * R - rho * rho, 0.0))


def _ring_fractions(r: float, m: int, cap_radius: float | None, core: float) -> tuple[float, ...]:
    """핀 고리의 자리. 끝 곡면이 가장자리에서 옆면과 거의 나란하면(반구에 가까우면) 마지막 고리를 넓혀 기울기를 RIM_SLOPE까지로 한다."""
    even = tuple(k / m for k in range(1, m + 1))
    if cap_radius is None or m < 2:
        return even

    def slope(f: float) -> float:          # 중심 정사각형 꼭짓점 방향(고리가 가장 좁은 곳)의 마지막 고리 기울기
        rho = r * (core + (1.0 - core) * f)
        return (_sag(r, cap_radius) - _sag(rho, cap_radius)) / (r - rho)

    if slope(even[-2]) <= RIM_SLOPE or slope(0.0) >= RIM_SLOPE:
        return even
    lo, hi = 0.0, even[-2]
    for _ in range(60):
        mid = (lo + hi) / 2.0
        lo, hi = (mid, hi) if slope(mid) <= RIM_SLOPE else (lo, mid)
    return tuple(lo * k / (m - 1) for k in range(1, m)) + (1.0,)


def _pin_depths(planes: Sequence[float], cos: np.ndarray) -> np.ndarray:
    """핀 층 경계의 깊이 비(0 = 앞면, 1 = 어깨), (층 경계, 단면 점). `cos` = 그 점의 앞면 법선과 n축 사이 각의 cos."""
    thick = np.diff(planes)[:, None]
    decay = STRETCH_DECAY ** np.arange(len(thick))[:, None]
    thick = thick * (1.0 + (1.0 / np.maximum(cos, 1.0 / RIM_STRETCH) - 1.0) * decay)
    return np.concatenate([np.zeros((1, len(cos))), np.cumsum(thick, axis=0)]) / thick.sum(axis=0)


def _planes(length: float, first: float, growth: float, most: Callable[[float], float], settled: float = 0.0
            ) -> tuple[float, ...]:
    """첫 두께 first에서 growth배씩, 그 깊이의 상한 most(깊이)까지 커지는 층의 경계. 끝이 length가 되도록 전체를 같은 비로 줄인다.
    settled = 상한이 더 바뀌지 않는 깊이(여기부터 상한에 닿으면 같은 두께로 끝까지 채운다)."""
    at, step = [0.0], min(first, most(0.0))
    while at[-1] < length - 1e-9:
        limit = most(at[-1])
        if at[-1] >= settled and step >= limit:
            n = max(1, math.ceil((length - at[-1]) / limit - 1e-9))
            at += (at[-1] + limit * np.arange(1, n + 1)).tolist()
            break
        at.append(at[-1] + step)
        step = min(step * growth, most(at[-1]))
    return (*(z * length / at[-1] for z in at[:-1]), length)


def pin_mesh_plan(tip: TipPart, spec: ChitMeshSpec) -> PinMeshPlan:
    """팁 메쉬 칸을 핀 끝에 적용한 계획: 곡면 요소·각도·분할은 핀 단면, 앞면 첫 층은 핀 끝, 축 방향 크기는 핀과 몸통."""
    r, R, end = tip.pin_diameter / 2.0, tip.cap_radius, tip.diameter / 2.0
    core = float(spec.tip_core_fraction)
    aspect, axial = ASPECT_SHARE * float(spec.max_aspect_ratio), float(spec.tip_axial_size_mm)
    q, m, _h, capped = _tip_divisions(tip.pin_diameter, R, spec)
    rings = _ring_fractions(r, m, R, core)
    steps = np.diff((0.0, *rings))
    wide = r * (1.0 - core / math.sqrt(2.0)) * float(steps[-1])       # 가장자리 고리의 폭(가장 넓은 방향)
    chord = math.hypot(wide, _sag(r, R) - _sag(r - wide, R))
    # 가장자리 고리가 긴데 둘레만 잘게 나누면 종횡비를 넘는다: 자동 분할을 그 안으로 줄인다(직접 넣은 분할은 그대로)
    most_q = max(2 * int(aspect * math.pi * (r - wide) / (2.2 * chord) / 2.0), int(spec.tip_quadrant_divisions))
    if q > most_q:
        q, capped = most_q, True
    around = 4 * q
    edge = min(math.pi * r / (2.0 * q), math.sqrt(2.0) * core * r / q, float(steps.min()) * r * (1.0 - core))

    # 어깨 면의 몸통 고리: 핀 가장자리 고리의 폭에서 시작해 그 자리의 둘레 한 칸 길이까지 커진다
    radii, step = [r], float(steps[-1]) * r * (1.0 - core)
    while end - radii[-1] > 1e-9:
        step = min(step * BODY_GROWTH, max(2.0 * math.pi * radii[-1] / around, edge))
        radii.append(end if end - radii[-1] < 1.5 * step else radii[-1] + step)
    near = np.array(radii)
    # 몸통 깊은 곳: 단면을 고르게 나눈다. 퍼지는 깊이 = 몸통 반지름(짧은 몸통은 그 길이)
    cells = q / 2.0 + m
    far = end * (cells + np.arange(len(near))) / (cells + len(near) - 1)
    far = np.maximum(far, near)
    body = tip.length - tip.pin_length
    spread = min(end, body)

    def section(z: float) -> np.ndarray:
        return near + (far - near) * min(z / spread, 1.0)

    def most_body(z: float) -> float:
        at = section(z)
        return min(axial, aspect * min(edge * at[0] / r, float(np.diff(at).min())))

    # 핀 층: 곡면 가장자리에서 짧아지는 기둥도 종횡비 안에 들도록, 필요하면 첫 층을 두껍게 한다
    most_pin = min(axial, aspect * edge)
    first = min(float(spec.tip_front_size_mm) or most_pin, most_pin)
    rim = np.array([1.0 if R is None else math.sqrt(max(1.0 - (r / R) ** 2, 0.0))])
    while True:
        pin = _planes(tip.pin_length, first, TIP_GROWTH, lambda _z: most_pin)
        thin = float(np.diff(_pin_depths(pin, rim), axis=0).min()) * (tip.pin_length - _sag(r, R))
        if thin * aspect >= chord or first >= most_pin:
            break
        first = min(first * TIP_GROWTH, most_pin)
    back = _planes(body, (pin[-1] - pin[-2]) * BODY_GROWTH, BODY_GROWTH, most_body, spread)

    n_pin, n_body = len(pin) - 1, len(back) - 1
    section_quads = q * q + around * m
    facet = None
    if R is not None:
        inner = steps[:-1] if len(steps) > 1 else steps
        facet = math.degrees(max(2.0 * math.pi * r / around, float(inner.max()) * r * (1.0 - core / math.sqrt(2.0))) / R)
    return PinMeshPlan(q, m, rings, pin, back, tuple(tuple(section(z).tolist()) for z in back), capped,
                       section_quads * n_pin + (section_quads + around * (len(near) - 1)) * n_body,
                       min(edge, pin[1]), facet)


def pin_block(tip: TipPart, spec: ChitMeshSpec) -> tuple[np.ndarray, np.ndarray, int, np.ndarray]:
    """핀형 팁: (정준 절점, hexa, 뒷면 중심 지역 인덱스, 접촉면 사각형 지역 인덱스). 접촉면 = 핀 끝, 핀 옆면, 몸통 앞면(바깥 법선)."""
    plan = pin_mesh_plan(tip, spec)
    r, around = tip.pin_diameter / 2.0, 4 * plan.quadrant_divisions
    disk, quads, center = _disk(r, plan.quadrant_divisions, plan.radial_divisions, float(spec.tip_core_fraction),
                                plan.ring_fractions)
    K = len(disk)
    rim = np.arange(K - around, K)                         # 핀 둘레 절점(반시계)
    n_ring = len(plan.body_radii[0]) - 1
    loops = np.stack([rim, *(K + k * around + np.arange(around) for k in range(n_ring))])
    inner, outer = loops[:-1], loops[1:]
    ring = np.stack([inner, outer, np.roll(outer, -1, axis=1), np.roll(inner, -1, axis=1)], axis=2).reshape(-1, 4)
    section = np.concatenate([quads, ring])

    # 핀: 층마다 K개 절점. 마지막 층의 뒤쪽은 몸통 첫 면(어깨)의 앞 K개
    cos = np.ones(K)
    rise = np.zeros(K)
    if tip.cap_radius is not None:
        R = float(tip.cap_radius)
        cos = np.sqrt(np.maximum(1.0 - (disk ** 2).sum(axis=1) / R ** 2, 0.0))
        rise = R * (1.0 - cos)
    front, shoulder = tip.apex_n + rise, tip.apex_n + tip.pin_length
    planes = [(front + (shoulder - front) * d, disk) for d in _pin_depths(plan.pin_planes, cos)[:-1]]
    n_pin = len(planes)
    unit = disk[rim] / r
    for z, radii in zip(plan.body_planes, plan.body_radii):
        n = tip.apex_n + tip.length if z == plan.body_planes[-1] else shoulder + z
        pts2 = np.concatenate([disk * (radii[0] / r), *(unit * rho for rho in radii[1:])])
        planes.append((np.full(len(pts2), n), pts2))
    pts = np.concatenate([np.stack([n, tip.center_a + p[:, 0], tip.center_b + p[:, 1]], axis=1) for n, p in planes])

    F = K + n_ring * around
    base = [k * K for k in range(n_pin)] + [n_pin * K + k * F for k in range(len(planes) - n_pin)]      # 면마다 첫 절점
    hexa = np.concatenate([np.concatenate([sec + base[k], sec + base[k + 1]], axis=1)
                           for k in range(len(base) - 1) for sec in [quads if k < n_pin else section]]).astype(np.int64)
    nxt = np.roll(rim, -1)
    side = np.concatenate([np.stack([rim + lo, nxt + lo, nxt + hi, rim + hi], axis=1)
                           for lo, hi in zip(base[:n_pin], base[1:n_pin + 1])])
    faces = np.concatenate([quads[:, ::-1], side, ring[:, ::-1] + base[n_pin]])
    return pts, hexa, base[-1] + center, faces


__all__ = ["PinMeshPlan", "pin_block", "pin_mesh_plan"]
