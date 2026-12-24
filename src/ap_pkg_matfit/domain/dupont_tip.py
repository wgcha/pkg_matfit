"""듀폰 지그 시험의 팁 모양 검사(계약 stage28-tape-impact §5, stage30-tape-shear §5): 이 지름·길이·끝 R로 팁의 요소가 제대로
나뉘는지 메쉬를 만들기 전에 보고, 막히면 어느 칸을 얼마로 고칠지 알린다. 순수 계산, 결정적.

팁의 메쉬(`rig_blocks._tip_block`)와 같은 점을 계산해 메쉬 검사와 같은 한도로 본다. 메쉬가 되는 팁은 막지 않는다.
"""
from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable
from functools import lru_cache

import numpy as np

from .chit_spec import TipSpec
from .dupont_spec import DupontMeshSpec
from .mesh import _EDGES, scaled_jacobians
from .rig_blocks import _disk, tip_mesh_plan

_SIZE_END_MM, _CAP_END_MM, _MESH_END_MM = 500.0, 1.0e4, 0.05        # 고칠 값을 찾는 끝: 치수와 요소 크기 칸의 범위
_REL_TOL = 1e-8                    # 메쉬 검사는 전역 좌표로 계산해 끝자리가 다르다


@lru_cache(maxsize=4)
def _quarter(radius: float, around: int, across: int, core: float) -> tuple[np.ndarray, np.ndarray]:
    """팁 단면의 점과 한 쪽(4분의 1)의 사각형."""
    pts, quads, _center = _disk(radius, around, across, core)
    return pts, quads[(pts[quads].mean(axis=1) > 0).all(axis=1)]


@lru_cache(maxsize=256)
def tip_shape(diameter: float, length: float, cap_radius: float | None, mesh: DupontMeshSpec
              ) -> tuple[float, float, float]:
    """팁 메쉬의 (가장 작은 자코비안, 가장 긴 변 ÷ 가장 짧은 축 방향 변, 가장 긴 변 ÷ 가장 짧은 단면 방향 변). 뒤의 둘 가운데 큰 쪽이
    종횡비다. 네 쪽이 대칭이라 한 쪽만 본다. 축 방향으로는 앞 층이 가장 기울고, 가장 얇거나 두꺼운 층은 앞 층이나 뒤의 두 층이다."""
    spec = mesh.tip_spec()
    plan = tip_mesh_plan(diameter, length, cap_radius, spec)
    pts, quads = _quarter(diameter / 2.0, plan.quadrant_divisions, plan.radial_divisions, float(spec.tip_core_fraction))
    rise = np.zeros(len(pts)) if cap_radius is None else (
        cap_radius - np.sqrt(np.maximum(cap_radius ** 2 - (pts ** 2).sum(axis=1), 0.0)))
    last = len(plan.tau) - 2
    layers = []
    for k in sorted({0, max(last - 1, 0), last}):
        low, high = (np.column_stack([rise + (length - rise) * tau, pts]) for tau in plan.tau[k:k + 2])
        layers.append(np.concatenate([low[quads], high[quads]], axis=1))
    sj = scaled_jacobians(layers[0].reshape(-1, 3), np.arange(8 * len(quads)).reshape(-1, 8))
    corners = np.concatenate(layers)
    edge = np.linalg.norm(corners[:, _EDGES[:, 0]] - corners[:, _EDGES[:, 1]], axis=-1)       # 0~7은 단면, 8~11은 축 방향
    longest = edge.max(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        flat, thin = longest / edge[:, 8:].min(axis=1), longest / edge[:, :8].min(axis=1)
    return float(sj.min()), float(flat.max()), float(thin.max())


def _first_fit(ok: Callable[[float], bool], start: float, step: float, end: float) -> float | None:
    """`start`에서 `end` 쪽으로 점점 크게 옮겨 처음 `ok`인 값(세 자리로, 되는 쪽으로 자른다). 없으면 None."""
    up = step > 1.0
    near = min if up else max                                   # 끝을 넘지 않게
    bad, good = start, near(start * step, end)
    while not ok(good):
        if good == end:
            return None
        step **= 1.5
        bad, good = good, near(good * step, end)
    for _ in range(12):
        middle = math.sqrt(bad * good)
        bad, good = (bad, middle) if ok(middle) else (middle, good)
    digit = 10.0 ** (math.floor(math.log10(good)) - 2)
    count = (math.ceil if up else math.floor)(good / digit)
    for k in range(20):                                         # 층 수가 바뀌는 자리에서는 잘라 낸 값이 다시 안 될 수 있다
        value = float(f"{(count + k if up else count - k) * digit:.3g}")
        if ok(value):
            return value
    return None


def tip_faults(tip: TipSpec, mesh: DupontMeshSpec) -> list[tuple[str, str]]:
    """(칸, 글). 값은 모두 범위 안이고 끝 R이 반지름 이상이어야 한다. 글이 말한 값을 넣으면 팁의 메쉬가 된다. 모양이 아니라 메쉬 설정
    때문에 안 되는 것(자코비안 하한을 높인 경우 등)은 메쉬 검사에 맡긴다."""
    diameter, length = float(tip.diameter_mm), float(tip.length_mm)
    cap = None if tip.cap_radius_mm is None else float(tip.cap_radius_mm)
    limit = float(mesh.max_aspect_ratio)

    def square(sj: float) -> bool:
        return sj > 0 and sj >= mesh.min_scaled_jacobian - _REL_TOL

    def short(ratio: float) -> bool:
        return ratio <= limit * (1.0 + _REL_TOL)

    def deep(long: float, radius: float | None) -> bool:        # 앞면이 가파르지 않고 가장자리의 두께가 넉넉하다
        sj, flat, _thin = tip_shape(diameter, long, radius, mesh)
        return square(sj) and short(flat)

    def fits(d: float, radius: float | None, by: DupontMeshSpec = mesh) -> bool:
        sj, flat, thin = tip_shape(d, length, radius, by)
        return square(sj) and short(flat) and short(thin)

    if fits(diameter, cap):
        return []
    out: list[tuple[str, str]] = []

    def add(path: str, why: str, *fixes: str | None) -> None:
        out.append((path, f"{why} — {'거나 '.join(f for f in fixes if f)}세요"))

    if not deep(length, cap):
        wide = None if cap is None else _first_fit(lambda v: deep(length, v), cap, 1.05, _CAP_END_MM)
        rounder = None if wide is None else f"R을 {wide:g} mm 이상으로 키우"
        level = "평평하게(비움) 하" if cap is not None and deep(length, None) else None
        # 가장자리의 기울기는 길이와 무관하다. 둥근 끝의 높이는 반지름을 넘지 않으므로 지름만큼 긴 팁으로 본다
        if cap is not None and not square(tip_shape(diameter, max(length, diameter), cap, mesh)[0]):
            if level is None:
                return []
            add("tip.cap_radius_mm", f"팁 끝 R {cap:.6g} mm가 팁 반지름 {diameter / 2.0:.6g} mm와 거의 같아 둥근 끝의 가장자리가 너무 "
                                     "가파릅니다", rounder, level)
            cap = wide                                          # 이대로 고쳤다고 보고 다음 까닭을 본다
        else:
            need = _first_fit(lambda v: deep(v, cap), length, 1.1, _SIZE_END_MM)
            longer = None if need is None else f"길이를 {need:g} mm 이상으로 늘리"
            if not (longer or rounder or level):
                return []
            why = f"팁 길이 {length:.6g} mm가 "
            if cap is None:
                why += f"지름 {diameter:.6g} mm에 비해 너무 짧아 요소가 납작해집니다"
            else:
                dome = cap - math.sqrt(max(cap ** 2 - diameter ** 2 / 4.0, 0.0))
                why += f"둥근 끝의 높이 {dome:.4g} mm" + (
                    "보다 짧습니다" if length < dome else "와 비슷해 팁 가장자리가 너무 얇습니다")
            add("tip.length_mm", why, longer, rounder or (None if longer else level))
            length, cap = (length, wide) if need is None else (need, cap)
    ratio = tip_shape(diameter, length, cap, mesh)[2]
    if short(ratio):
        return out
    size = _first_fit(lambda v: fits(diameter, cap, dataclasses.replace(mesh, tip_axial_size_mm=v)),
                      float(mesh.tip_axial_size_mm), 0.9, _MESH_END_MM)
    finer = None if size is None else f"팁 축 방향 요소 크기를 {size:g} mm 이하로 줄이"
    many = f"팁의 요소가 가늘고 길어집니다(종횡비 {ratio:.3g}, 한도 {limit:g})"
    if cap is None:
        big = _first_fit(lambda v: fits(v, None), diameter, 1.1, _SIZE_END_MM)
        add("tip.diameter_mm", f"팁 지름이 {diameter:.6g} mm로 작아 {many}",
            "지름을 키우" if big is None else f"지름을 {big:g} mm 이상으로 키우", finer)
    else:
        big = _first_fit(lambda v: fits(diameter, v), cap, 1.1, _CAP_END_MM)
        thick = None if big or finer else "팁 지름과 R을 함께 키우"
        add("tip.cap_radius_mm", f"팁 끝 R이 {cap:.6g} mm면 팁의 단면을 잘게 나눠 {many}",
            None if big is None else f"R을 {big:g} mm 이상으로 키우", finer, thick)
    return out


__all__ = ["tip_faults", "tip_shape"]
