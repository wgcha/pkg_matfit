"""단계 8 Q1: rig 미리보기 경계면."""
from __future__ import annotations

import numpy as np

from ap_pkg_matfit.domain.rig import Bbox, RigMesh, RigPart
from ap_pkg_matfit.domain.rig_surface import boundary_scene


def _box_mesh(nx: int, ny: int, nz: int, pid: int = 1, origin=(0.0, 0.0, 0.0), id0: int = 0) -> RigMesh:
    xs, ys, zs = (np.arange(n + 1, dtype=float) + o for n, o in zip((nx, ny, nz), origin))
    ids, pts = [], []
    for k in range(nz + 1):
        for j in range(ny + 1):
            for i in range(nx + 1):
                ids.append(id0 + 1 + i + (nx + 1) * (j + (ny + 1) * k))
                pts.append((xs[i], ys[j], zs[k]))

    def n(i, j, k):
        return id0 + 1 + i + (nx + 1) * (j + (ny + 1) * k)

    conn = []
    for k in range(nz):
        for j in range(ny):
            for i in range(nx):
                conn.append([n(i, j, k), n(i + 1, j, k), n(i + 1, j + 1, k), n(i, j + 1, k),
                             n(i, j, k + 1), n(i + 1, j, k + 1), n(i + 1, j + 1, k + 1), n(i, j + 1, k + 1), -1, -1])
    m = len(conn)
    return RigMesh(ids, pts, np.arange(id0 + 1, id0 + m + 1), [pid] * m, conn, [0] * m)


def _merge(a: RigMesh, b: RigMesh) -> RigMesh:
    return RigMesh(np.concatenate([a.node_ids, b.node_ids]), np.vstack([a.nodes, b.nodes]),
                   np.concatenate([a.element_ids, b.element_ids]),
                   np.concatenate([a.element_part_ids, b.element_part_ids]),
                   np.vstack([a.conn, b.conn]), np.concatenate([a.kinds, b.kinds]))


def test_single_box_hexa_faces_outward():
    nx, ny, nz = 2, 3, 4
    s = boundary_scene(_box_mesh(nx, ny, nz), [1])
    assert s.quads.shape == (2 * (nx * ny + ny * nz + nx * nz), 4)
    assert s.boxes == ()
    p = s.nodes[s.quads]
    normal = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    out = p.mean(axis=1) - np.array([nx, ny, nz]) / 2.0
    assert ((normal * out).sum(axis=1) > 0).all()
    assert len(np.unique(s.quads)) == s.nodes.shape[0]       # 쓰는 절점만, 0-기반 인덱스
    assert set(s.face_part_ids.tolist()) == {1}


def test_tet4_and_tet10_give_four_triangles():
    pts = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)]
    tet4 = RigMesh([1, 2, 3, 4], pts, [1], [5], [[1, 2, 3, 4, 4, 4, 4, 4, -1, -1]], [2])
    s = boundary_scene(tet4, [5])
    assert s.quads.shape == (4, 4) and (s.quads[:, 2] == s.quads[:, 3]).all()
    mids = [(0.5, 0, 0), (0.5, 0.5, 0), (0, 0.5, 0), (0, 0, 0.5), (0.5, 0, 0.5), (0, 0.5, 0.5)]
    tet10 = RigMesh(list(range(1, 11)), pts + mids, [1], [5], [list(range(1, 11))], [3])
    s = boundary_scene(tet10, [5])
    assert s.quads.shape == (4, 4) and s.nodes.shape == (4, 3)   # 꼭짓점만


def test_penta6_faces():
    # LS-DYNA 오면체 패턴 N1 N2 N3 N4 N5 N5 N6 N6: 바닥 사각형 1234 + 위 모서리 5-6
    pts = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (0, 1, 1)]
    penta = RigMesh([1, 2, 3, 4, 5, 6], pts, [1], [1], [[1, 2, 3, 4, 5, 5, 6, 6, -1, -1]], [1])
    s = boundary_scene(penta, [1])
    tri = s.quads[:, 2] == s.quads[:, 3]
    assert (int(tri.sum()), int((~tri).sum())) == (2, 3)


def test_shared_face_between_selected_parts_is_hidden():
    a = _box_mesh(1, 1, 1, pid=1)
    b = _box_mesh(1, 1, 1, pid=2, origin=(0.0, 0.0, 1.0), id0=4)   # 절점 5..8 공유
    mesh = _merge(a, RigMesh(b.node_ids[4:], b.nodes[4:], [9], [2], b.conn, [0]))
    both = boundary_scene(mesh, [1, 2])
    assert both.quads.shape[0] == 10
    one = boundary_scene(mesh, [1])
    assert one.quads.shape[0] == 6 and set(one.face_part_ids.tolist()) == {1}


def test_limit_and_no_mesh_give_boxes():
    mesh = _box_mesh(3, 3, 3, pid=4)
    s = boundary_scene(mesh, [4], max_faces=10)
    assert s.quads.shape == (0, 4) and s.nodes.shape == (0, 3)
    assert [(pid, bb) for pid, _, bb in s.boxes] == [(4, Bbox((0.0, 0.0, 0.0), (3.0, 3.0, 3.0)))]
    part = RigPart(4, "BOX", 1, 1, 0, 0, (), Bbox((1.0, 2.0, 3.0), (4.0, 5.0, 6.0)), "header")
    s = boundary_scene(None, [4, 99], parts=[part])
    assert s.quads.shape == (0, 4) and s.boxes == ((4, "BOX", part.bbox),)
