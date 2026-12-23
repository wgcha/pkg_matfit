"""판과 테이프를 쌓은 육면체 요소망과 절점 공유 규칙(계약 stage27-tape-static §3). 시편·지그 종류를 모르는 공용 계산이다.

모든 층은 같은 (x, y) 격자를 쓰고, 층마다 요소가 있는 칸만 채운다. 층 밑면의 (i, j) 절점은 `bond_to` 층 윗면에 같은 자리
절점이 있으면 그것을 쓰고 없으면 새로 만든다. 요소 절점 1~4 = 밑면, 5~8 = 윗면이다(ELFORM 19의 두께 방향).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from .errors import ErrorCode, MatfitError
from .mesh import _ro

_Z_TOL = 1e-9


@dataclass(frozen=True, eq=False, slots=True)
class StackLayer:
    name: str
    z: tuple[float, ...]                 # 절점면 높이(아래→위). 두께 방향 요소 수 = len(z) − 1
    cells: np.ndarray                    # cells[i, j] = 요소가 있는가 (nx, ny)
    bond_to: tuple[str, ...] = ()        # 밑면 절점을 나눠 쓸 아래층(앞의 것부터)


@dataclass(frozen=True, eq=False, slots=True)
class StackMesh:
    """`nodes`·`elements`는 0부터 센다. `layer_of` = 요소의 층 순번, `grids[층]` = 절점 번호 (면, i, j), 없으면 −1."""
    nodes: np.ndarray
    elements: np.ndarray
    layer_of: np.ndarray
    grids: Mapping[str, np.ndarray]

    def face(self, layer: str, side: str, cells: np.ndarray | None = None) -> np.ndarray:
        """층의 윗면("top") 또는 밑면("bottom")의 바깥을 향하는 4절점면(y → x 순). `cells`를 주면 그 칸만."""
        if side not in ("top", "bottom"):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"side는 top 또는 bottom이어야 합니다(넣은 값 {side!r})")
        grid = self.grids[layer]
        el = self.elements[self.layer_of == list(self.grids).index(layer)]
        per_plane = len(el) // (len(grid) - 1)
        el = el[-per_plane:] if side == "top" else el[:per_plane]
        if cells is not None:
            plane = grid[-2] if side == "top" else grid[0]      # el의 1번 절점(칸의 왼쪽 앞)이 있는 면
            cell_of = np.full((len(self.nodes), 2), -1)
            i, j = np.nonzero(plane >= 0)
            cell_of[plane[i, j]] = np.column_stack([i, j])
            i, j = cell_of[el[:, 0]].T
            el = el[np.asarray(cells, dtype=bool)[i, j]]
        return el[:, [4, 5, 6, 7]] if side == "top" else el[:, [0, 3, 2, 1]]


def _check(xs: np.ndarray, ys: np.ndarray, layers: Sequence[StackLayer]) -> None:
    def bad(msg: str) -> None:
        raise MatfitError(ErrorCode.INVALID_INPUT, msg)

    for what, axis in (("x", xs), ("y", ys)):
        if axis.ndim != 1 or len(axis) < 2 or not np.all(np.diff(axis) > 0):
            bad(f"{what} 눈금은 2개 이상이고 계속 커져야 합니다")
    if not layers:
        bad("층이 하나 이상 있어야 합니다")
    tops: dict[str, float] = {}
    for la in layers:
        if la.name in tops:
            bad(f"층 이름이 겹칩니다: {la.name!r}")
        if len(la.z) < 2 or not np.all(np.diff(la.z) > 0):
            bad(f"층 {la.name}: 높이는 2개 이상이고 계속 커져야 합니다")
        if np.shape(la.cells) != (len(xs) - 1, len(ys) - 1) or not np.any(la.cells):
            bad(f"층 {la.name}: 요소 칸은 ({len(xs) - 1}, {len(ys) - 1}) 크기이고 하나 이상 차 있어야 합니다")
        for name in la.bond_to:
            if name not in tops:
                bad(f"층 {la.name}: 붙일 아래층 {name!r}이 앞에 없습니다")
            if abs(tops[name] - la.z[0]) > _Z_TOL:
                bad(f"층 {la.name}: 밑면 z {la.z[0]:.6g} mm가 붙일 층 {name}의 윗면 z {tops[name]:.6g} mm와 다릅니다")
        tops[la.name] = la.z[-1]


def build_stack(xs: Sequence[float], ys: Sequence[float], layers: Sequence[StackLayer]) -> StackMesh:
    """층을 순서대로 쌓는다. 절점 번호는 층 → 면(z) → y → x 순이고 요소가 쓰는 자리만 붙인다. 요소는 층 → z → y → x 순."""
    x, y = np.asarray(xs, dtype=float), np.asarray(ys, dtype=float)
    _check(x, y, layers)
    nodes: list[np.ndarray] = []
    elements: list[np.ndarray] = []
    layer_of: list[np.ndarray] = []
    grids: dict[str, np.ndarray] = {}
    n_nodes = 0
    for index, la in enumerate(layers):
        cells = np.asarray(la.cells, dtype=bool)
        used = np.zeros((len(x), len(y)), dtype=bool)           # 요소가 쓰는 절점 자리
        for di in (0, 1):
            for dj in (0, 1):
                used[di:di + len(x) - 1, dj:dj + len(y) - 1] |= cells
        grid = np.full((len(la.z), len(x), len(y)), -1, dtype=np.int64)
        for name in la.bond_to:
            below = grids[name][-1]
            share = used & (grid[0] < 0) & (below >= 0)
            grid[0][share] = below[share]
        for k, z in enumerate(la.z):
            j, i = np.nonzero((used & (grid[k] < 0)).T)          # y → x 순
            grid[k][i, j] = np.arange(n_nodes, n_nodes + len(i))
            nodes.append(np.column_stack([x[i], y[j], np.full(len(i), float(z))]))
            n_nodes += len(i)
        j, i = np.nonzero(cells.T)
        ring = ((i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1))
        for lo, up in zip(grid[:-1], grid[1:]):
            elements.append(np.column_stack([lo[c] for c in ring] + [up[c] for c in ring]))
            layer_of.append(np.full(len(i), index))
        grid.flags.writeable = False
        grids[la.name] = grid
    return StackMesh(_ro(np.concatenate(nodes), np.float64), _ro(np.concatenate(elements), np.int64),
                     _ro(np.concatenate(layer_of), np.int64), grids)


__all__ = ["StackLayer", "StackMesh", "build_stack"]
