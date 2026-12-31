"""적층 PKG의 요소 수 어림(메쉬를 만들지 않는다). 3점굽힘과 소형충격의 메쉬 크기 칸 아래 안내와 만들기 전 한도 검사가 같이 쓴다."""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import accumulate

from .chit_mesh import MAX_ELEMENTS
from .errors import ErrorCode, Issue, MatfitError
from .geometry import PackageSpec, block_layer_indices, is_layered, mold_indices, package_balls, validate_package
from .mesh import MeshSpec
from .overmold import Solid, thickness_lines
from .pkg_mesh import PKG_MESH_LABELS


@dataclass(frozen=True, slots=True)
class PackageMeshEstimate:
    """`rows` = 가장 높은 자리의 두께 방향 요소 줄 수. `aspect` = 가장 납작한 요소의 종횡비. `bending_loss` = 1점 적분 요소
    (ELFORM 1)가 요소 안의 굽힘 응력 분포를 보지 못해 빠지는 굽힘강성 비율(가장 높은 자리의 균질 단면 Σt³/T³. TIED로 붙은
    블록은 한 덩어리, 붙지 않은 층은 따로 보고 가장 큰 값)."""
    elements: int
    rows: int
    aspect: float
    bending_loss: float


def _cells(length: float, size: float, least: int = 1) -> int:
    return max(least, math.ceil(length / size - 1e-9))


def estimate_package(package: PackageSpec, size_a: float, size_b: float, max_size_n: float,
                     min_elements: int) -> PackageMeshEstimate | None:
    """`size_a`·`size_b` = PKG 길이·폭 방향 크기. 지그·블록 엣지에서 격자를 끊어 더해지는 몇 줄은 세지 않는다. 적층 PKG가
    아니거나(가져온 모델은 원본 메쉬) 크기가 0 이하면 None."""
    if not is_layered(package) or not package.layers or min(size_a, size_b, max_size_n, min_elements) <= 0:
        return None
    groups = block_layer_indices(package)
    blocks = package.blocks
    molds = mold_indices(package) if blocks else (-1,)
    heights = [[float(package.layers[i].thickness_mm) for i in idx] for idx in groups]
    if any(not h or min(h) <= 0 for h in heights):
        return None
    total, aspect = 0, 0.0
    if package.balls is not None and not validate_package(package):         # 볼 하나 = 요소 하나. 맨 아래 층은 격자에서 뺀다
        plan, h = package_balls(package), heights[0][0]
        assert plan is not None
        total, aspect = plan.count, max(plan.side_mm, h) / min(plan.side_mm, h)
        groups = (groups[0][1:], *groups[1:])
        heights[0] = heights[0][1:]
    columns: list[list[list[float]]] = []          # 블록마다 바닥부터 그 블록 윗면까지 요소 줄 두께(붙은 덩어리별)
    for k, idx in enumerate(groups):
        parent = blocks[k].on_block if blocks and k else -1
        below = columns[parent] if parent >= 0 else []
        if molds[k] >= 0:                          # 몰딩 안 블록: 몰딩 격자에 함께 든다
            columns.append(below)
            continue
        if not idx:                                # 볼층만 있는 블록
            columns.append([])
            continue
        inner = [c for c, m in enumerate(molds) if m == k]
        if inner:
            stacks = [_molded_rows(package, k, inner, heights, max_size_n, min_elements)]
        else:
            stacks = _bonded_stacks(package, idx, max_size_n, min_elements)
        size = blocks[k] if blocks else package
        na, nb = _cells(size.length_mm, size_a), _cells(size.width_mm, size_b)
        plane = (size.length_mm / na, size.width_mm / nb)
        columns.append([*below[:-1], below[-1] + stacks[0], *stacks[1:]] if below else stacks)
        total += na * nb * sum(len(s) for s in stacks)
        for rows in stacks:
            aspect = max(aspect, *(max(*plane, dz) / min(*plane, dz) for dz in (min(rows), max(rows))))
    tallest = max(columns, key=lambda c: sum(map(sum, c)))
    loss = max(sum(dz ** 3 for dz in rows) / sum(rows) ** 3 for rows in tallest)
    return PackageMeshEstimate(total, sum(map(len, tallest)), aspect, loss)


def _bonded_stacks(package: PackageSpec, idx: Sequence[int], max_size: float, least: int) -> list[list[float]]:
    """붙은 층 덩어리마다 요소 줄 두께. 붙지 않은 층에서 끊는다."""
    out: list[list[float]] = []
    for n, i in enumerate(idx):
        la = package.layers[i]
        nz = _cells(float(la.thickness_mm), max_size, least)
        if n == 0 or not la.bonded_to_below:
            out.append([])
        out[-1] += [float(la.thickness_mm) / nz] * nz
    return out


def _molded_rows(package: PackageSpec, mold: int, inner: Sequence[int], heights: Sequence[Sequence[float]],
                 max_size: float, least: int) -> list[float]:
    base: dict[int, float] = {}

    def solid(k: int) -> Solid:
        parent = package.blocks[k].on_block
        w = tuple(accumulate(heights[k], initial=base.get(parent, 0.0)))
        base[k] = w[-1]
        return Solid(0.0, 1.0, 0.0, 1.0, w, tuple(range(len(heights[k]))))

    outer = Solid(0.0, 1.0, 0.0, 1.0, tuple(accumulate(heights[mold], initial=0.0)), tuple(range(len(heights[mold]))))
    lines = thickness_lines(outer, [solid(k) for k in inner], max_size, least)
    return [float(b - a) for a, b in zip(lines[:-1], lines[1:])]


def check_bend_size(package: PackageSpec, spec: MeshSpec) -> None:
    """굽힘 모델의 요소가 한도를 넘을 것 같으면 만들기 전에 INVALID_INPUT(고칠 칸 경로)."""
    est = estimate_package(package, spec.target_size_x_mm, spec.target_size_y_mm, spec.max_size_z_mm,
                           spec.min_elements_per_layer)
    if est is None or est.elements <= MAX_ELEMENTS:
        return
    name = min(("target_size_x_mm", "target_size_y_mm"), key=lambda k: getattr(spec, k))
    msg = (f"PKG {package.package_id}의 요소가 약 {est.elements / 1e4:,.0f}만 개로 {MAX_ELEMENTS // 10_000}만 개를 넘습니다 — "
           f"지그·치수의 패키지 메쉬 크기 {PKG_MESH_LABELS[name]}({getattr(spec, name):g} mm)를 키우거나 PKG 치수를 확인하세요")
    raise MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(Issue(ErrorCode.INVALID_INPUT, f"pkg_mesh.{name}", msg),))


__all__ = ["PackageMeshEstimate", "check_bend_size", "estimate_package"]
