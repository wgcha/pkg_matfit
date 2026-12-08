"""3D 메쉬 뷰어 기하: hexa 외곽면 추출과 투영."""
from __future__ import annotations

import numpy as np

from ap_pkg_matfit.ui.mesh_geom import boundary_quads, project, rotation


def _block(nx: int, ny: int = 1, nz: int = 1) -> np.ndarray:
    def nid(i, j, k):
        return (k * (ny + 1) + j) * (nx + 1) + i

    els = []
    for k in range(nz):
        for j in range(ny):
            for i in range(nx):
                els.append([nid(i, j, k), nid(i + 1, j, k), nid(i + 1, j + 1, k), nid(i, j + 1, k),
                            nid(i, j, k + 1), nid(i + 1, j, k + 1), nid(i + 1, j + 1, k + 1), nid(i, j + 1, k + 1)])
    return np.array(els)


def test_single_hexa_has_six_boundary_faces():
    faces, owner = boundary_quads(_block(1))
    assert faces.shape == (6, 4) and set(owner.tolist()) == {0}
    assert len({tuple(sorted(f)) for f in faces.tolist()}) == 6


def test_two_by_one_by_one_block_has_ten_boundary_faces():
    faces, owner = boundary_quads(_block(2))
    assert faces.shape == (10, 4)
    assert sorted(np.bincount(owner).tolist()) == [5, 5]       # 공유면 1개씩 빠짐


def test_empty_and_projection_shapes():
    f, o = boundary_quads(np.zeros((0, 8), dtype=int))
    assert f.shape == (0, 4) and o.size == 0
    nodes = np.array([[i, j, k] for k in range(2) for j in range(2) for i in range(3)], dtype=float)
    faces, _ = boundary_quads(_block(2))
    pts, depth, shade = project(nodes, faces, rotation(-35, 25))
    assert pts.shape == (12, 2) and depth.shape == shade.shape == (10,)
    assert np.all((shade > 0) & (shade <= 1.0 + 1e-9))
