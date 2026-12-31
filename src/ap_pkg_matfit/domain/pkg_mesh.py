"""굽힘 시험 레시피의 패키지 메쉬 크기와 요소 계산 방식(계약 docs/contracts/pkg-mesh-size.md, bend-deck-elements.md). 메쉬 설정(`MeshSpec`) 가운데 사람이 고치는 칸만
담고, 비운 칸(None)은 메쉬 설정 값을 그대로 쓴다. 소형충격은 같은 값을 `ChitMeshSpec`에 이미 갖고 있다."""
from __future__ import annotations

import dataclasses
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal

from .errors import ErrorCode, Issue
from .hashing import OMIT_DEFAULT

if TYPE_CHECKING:
    from .mesh import MeshSpec

_OMIT = {OMIT_DEFAULT: True}


@dataclass(frozen=True, slots=True)
class PkgMesh:
    """칸 이름은 `MeshSpec`과 같다. 모두 비면 저장·해시에서 빠진다(예전 시험 레시피·케이스 불변)."""
    target_size_x_mm: float | None = field(default=None, metadata=_OMIT)        # 스팬 방향
    target_size_y_mm: float | None = field(default=None, metadata=_OMIT)        # 지그 축 방향
    max_size_z_mm: float | None = field(default=None, metadata=_OMIT)           # 두께 방향 최대
    min_elements_per_layer: int | None = field(default=None, metadata=_OMIT)
    max_aspect_ratio: float | None = field(default=None, metadata=_OMIT)        # 메쉬 검사 한도


DEFAULT_PKG_MESH = PkgMesh()
# 패키지 요소 계산 방식(LS-DYNA 굽힘 덱). full = 완전 적분 ELFORM -1(아워글래스 없음, 기본 — 12-31 사용자 "elform -1 해라"),
# one_point = ELFORM 1 + 강성형 아워글래스 제어(IHQ 6, 빠름). GPU Dyna는 이 값과 무관하게 ELFORM 1만 푼다
PkgElement = Literal["full", "one_point"]
DEFAULT_PKG_ELEMENT: PkgElement = "full"
PKG_ELEMENT_LABELS: Mapping[str, str] = MappingProxyType({
    "full": "완전 적분(ELFORM -1)", "one_point": "1점 적분 + 아워글래스 제어(빠름)"})
# 넣을 수 있는 가장 작은·큰 값(저장 검사와 화면 칸이 함께 쓴다)
PKG_MESH_LIMITS: Mapping[str, tuple[float, float]] = MappingProxyType({
    "target_size_x_mm": (0.001, 100.0), "target_size_y_mm": (0.001, 100.0), "max_size_z_mm": (0.001, 10.0),
    "min_elements_per_layer": (1, 64), "max_aspect_ratio": (1.0, 1000.0)})
PKG_MESH_LABELS: Mapping[str, str] = MappingProxyType({
    "target_size_x_mm": "스팬 방향", "target_size_y_mm": "지그 축 방향", "max_size_z_mm": "두께 방향 최대",
    "min_elements_per_layer": "층당 최소 요소 수", "max_aspect_ratio": "종횡비 한도"})


def pkg_mesh_issues(size: PkgMesh, path: str = "pkg_mesh") -> tuple[Issue, ...]:
    """값 오류(빈 칸은 보지 않는다)."""
    out = []
    for name, (lo, hi) in PKG_MESH_LIMITS.items():
        v = getattr(size, name)
        if v is None:
            continue
        whole = name == "min_elements_per_layer"
        ok = not isinstance(v, bool) and isinstance(v, int if whole else (int, float)) and math.isfinite(v) and lo <= v <= hi
        if not ok:
            out.append(Issue(ErrorCode.INVALID_INPUT, f"{path}.{name}", f"패키지 메쉬 {PKG_MESH_LABELS[name]}: {lo:g} ~ {hi:g} "
                                                                       f"사이의 {'정수' if whole else '값'}이어야 합니다: {v!r}"))
    return tuple(out)


def resolve_mesh(spec: "MeshSpec", size: PkgMesh) -> "MeshSpec":
    """메쉬 설정에 고친 칸을 얹은 값. 고친 칸이 없으면 `spec` 그대로."""
    own = {f.name: v for f in dataclasses.fields(size) if (v := getattr(size, f.name)) is not None}
    return dataclasses.replace(spec, **own) if own else spec


def own_values(spec: "MeshSpec", size: PkgMesh) -> PkgMesh:
    """메쉬 설정과 같은 값을 비운 것(같은 크기는 늘 같은 저장 값·같은 해시가 되게). 크기 칸은 실수로 맞춘다."""
    def own(name: str) -> float | int | None:
        v = getattr(size, name)
        if v is None or v == getattr(spec, name):
            return None
        return v if name == "min_elements_per_layer" else float(v)

    return PkgMesh(**{f.name: own(f.name) for f in dataclasses.fields(size)})  # type: ignore[arg-type]


__all__ = ["DEFAULT_PKG_ELEMENT", "DEFAULT_PKG_MESH", "PKG_ELEMENT_LABELS", "PKG_MESH_LABELS", "PKG_MESH_LIMITS",
           "PkgElement", "PkgMesh", "own_values", "pkg_mesh_issues", "resolve_mesh"]
