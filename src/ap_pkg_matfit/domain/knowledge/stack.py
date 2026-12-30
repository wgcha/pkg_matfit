"""적층 위치·중심 단면(단계 22 K1 §6.4): 재료 제안(K2)의 위치 점수와 변수 선택(K3)의 굽힘 몫이 같이 쓴다.

층 PKG: 층 0 = `bottom`, 맨 위 층 = `top_cover`, 그 밖 두께 < 0.1·H = `interlayer_thin`, 아니면 `interlayer_thick`
(H = `package_height`). 블록 PKG: PKG 중심을 덮는 블록들의 층을 아래부터 쌓은 중심 단면에 같은 규칙(단면에 없는 재료는
모름). 가져온 PKG: 모름."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from ..geometry import (
    PackageSpec,
    block_centers,
    block_layer_indices,
    block_z_ranges,
    is_layered,
    mold_indices,
    package_height,
)

THIN_FRACTION = 0.1
_EPS = 1e-9


@dataclass(frozen=True, slots=True)
class StackLayer:
    material: str
    thickness: float
    z_bottom: float
    width: float           # 블록(없으면 PKG) 폭(PKG y)
    length: float          # 블록(없으면 PKG) 길이(PKG x)
    block: int = 0

    @property
    def z_center(self) -> float:
        return self.z_bottom + 0.5 * self.thickness


def center_stack(pkg: PackageSpec) -> tuple[StackLayer, ...] | None:
    """PKG 중심 단면의 층(아래 → 위). 적층 PKG가 아니면 None: 가져온 PKG는 층 위치를 모르고, 테이프 시편의 판은 기판·몰드로
    추측하면 안 된다."""
    if not is_layered(pkg):
        return None
    if not pkg.blocks:
        out: list[StackLayer] = []
        z = 0.0
        for la in pkg.layers:
            t = float(la.thickness_mm)
            out.append(StackLayer(la.material, t, z, float(pkg.width_mm), float(pkg.length_mm), 0))
            z += t
        return tuple(out)
    centers = block_centers(pkg)
    zr = block_z_ranges(pkg)
    groups = block_layer_indices(pkg)
    covering = [k for k, b in enumerate(pkg.blocks)
                if abs(centers[k][0]) <= 0.5 * float(b.length_mm) + _EPS
                and abs(centers[k][1]) <= 0.5 * float(b.width_mm) + _EPS]
    out = []
    inside = mold_indices(pkg)
    for k in sorted(covering, key=lambda k: (zr[k][0], k)):
        b = pkg.blocks[k]
        z = zr[k][0]
        top = max((zr[j][1] for j in covering if inside[j] == k), default=z)      # 몰딩: 중심을 덮는 다이 윗면
        for i in groups[k]:
            la = pkg.layers[i]
            t = float(la.thickness_mm)
            if top <= z + _EPS:
                out.append(StackLayer(la.material, t, z, float(b.width_mm), float(b.length_mm), k))
            elif z + t > top + _EPS:                        # 오버몰드: 다이 위에 남은 몰딩만 센다
                out.append(StackLayer(la.material, z + t - top, top, float(b.width_mm), float(b.length_mm), k))
            z += t
    return tuple(sorted(out, key=lambda s: (s.z_bottom, s.block)))


def layer_roles(stack: tuple[StackLayer, ...], height: float) -> tuple[frozenset[str], ...]:
    """단면 층마다 위치 집합(층이 하나면 bottom + top_cover)."""
    n = len(stack)
    out: list[frozenset[str]] = []
    for i, s in enumerate(stack):
        roles: set[str] = set()
        if i == 0:
            roles.add("bottom")
        if i == n - 1:
            roles.add("top_cover")
        if not roles:
            roles.add("interlayer_thin" if s.thickness < THIN_FRACTION * height else "interlayer_thick")
        out.append(frozenset(roles))
    return tuple(out)


def stack_roles(pkg: PackageSpec) -> Mapping[str, frozenset[str]]:
    """재료 키 → 위치 집합(그 재료 층들의 위치 합). 모르는 재료(가져온 PKG, 중심 단면 밖)는 키가 없다."""
    stack = center_stack(pkg)
    if not stack:
        return {}
    h = package_height(pkg)
    out: dict[str, set[str]] = {}
    for s, roles in zip(stack, layer_roles(stack, h)):
        out.setdefault(s.material, set()).update(roles)
    return {m: frozenset(r) for m, r in sorted(out.items())}
