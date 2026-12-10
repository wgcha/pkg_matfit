"""단계 8 Q1: 대역 시험기 리소스."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

import ap_pkg_matfit
from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import read_rig
from ap_pkg_matfit.infrastructure.solvers.lsdyna.standin_rig import _SKELETON_BODY, standin_rig_text

ROOT = Path(__file__).resolve().parents[2]
SKELETON = ROOT / "docs" / "reference" / "chit_rig_skeleton.k"
STANDIN = Path(ap_pkg_matfit.__file__).parent / "resources" / "rigs" / "chit_standin" / "rig.k"


@pytest.fixture(scope="module")
def standin():
    return read_rig(STANDIN.read_bytes(), "rig.k")


def test_resource_is_generated_text():
    data = STANDIN.read_bytes()
    assert standin_rig_text().encode("utf-8") == data
    assert len(data) <= 300 * 1024


def test_body_is_skeleton_verbatim():
    lines = SKELETON.read_text(encoding="utf-8").splitlines(keepends=True)
    assert lines[31].startswith("*CONTROL_BULK_VISCOSITY") and lines[677].startswith("*END")
    assert _SKELETON_BODY == "".join(lines[31:677])


def test_bbox_matches_skeleton(standin):
    skel = read_rig(SKELETON.read_bytes(), "skel.k").model
    m = standin.model
    assert m.standin is True and m.has_mesh is True
    ref = {p.pid: p for p in skel.parts}
    assert [(p.pid, p.name, p.secid, p.mid) for p in m.parts] == [(p.pid, p.name, p.secid, p.mid) for p in skel.parts]
    for p in m.parts:
        assert p.bbox_source == "mesh" and p.element_kinds == ("hex8",)
        for a, b in zip(p.bbox.lo + p.bbox.hi, ref[p.pid].bbox.lo + ref[p.pid].bbox.hi):
            assert abs(a - b) <= 0.01
    assert {c.cid for c in m.contacts} == {c.cid for c in skel.contacts}
    assert m.end_time_s == skel.end_time_s


def test_mesh_rules(standin):
    m = standin.model
    parts = {p.pid: p for p in m.parts}
    assert parts[22].n_elements == 2 * 5 * 6                 # 0.8 mm PCB 2층, 50/10, 60/10 (겹침 없음)
    assert 0 < parts[10007].n_elements < 5 * 8 * 12           # STAGE: 센서 포켓만큼 빠짐
    ids = standin.mesh
    assert ids.node_ids.min() == 1 and ids.element_ids.min() == 1
    assert ids.element_ids.max() == ids.element_ids.size
    assert ids.node_ids.max() == ids.node_ids.size
    assert np.array_equal(np.unique(ids.conn[:, :8]), np.sort(ids.node_ids))   # 고아 절점 없음


def _element_boxes(mesh):
    pos = np.searchsorted(mesh.node_ids, mesh.conn[:, :8])
    xyz = mesh.nodes[pos]                                     # (M, 8, 3)
    return xyz.min(axis=1), xyz.max(axis=1), xyz.mean(axis=1)


def test_parts_do_not_overlap(standin):
    """어느 두 파트도 체적이 겹치지 않는다: 요소 중심이 다른 파트 요소 상자 안에 없다."""
    mesh = standin.mesh
    assert np.all(np.diff(mesh.node_ids) > 0)
    lo, hi, c = _element_boxes(mesh)
    pid = mesh.element_part_ids
    tol = 1e-6
    inside = np.all((c[:, None, :] > lo[None, :, :] + tol) & (c[:, None, :] < hi[None, :, :] - tol), axis=2)
    inside &= pid[:, None] != pid[None, :]
    bad = np.argwhere(inside)
    assert bad.size == 0, [(int(pid[a]), int(pid[b])) for a, b in bad[:5]]


def test_part_bbox_and_connectivity(standin):
    """파트별 요소 bbox가 요약본과 같고, 파트가 면으로 이어진 한 덩어리다."""
    skel = {p.pid: p for p in read_rig(SKELETON.read_bytes(), "skel.k").model.parts}
    mesh = standin.mesh
    lo, hi, _ = _element_boxes(mesh)
    for p in standin.model.parts:
        sel = np.flatnonzero(mesh.element_part_ids == p.pid)
        assert sel.size > 0
        got = np.concatenate([lo[sel].min(axis=0), hi[sel].max(axis=0)])
        ref = np.array(skel[p.pid].bbox.lo + skel[p.pid].bbox.hi)
        assert np.allclose(got, ref, atol=0.01), (p.name, got, ref)
        faces: dict[tuple[int, ...], list[int]] = {}
        for e in sel:
            n = mesh.conn[e, :8]
            for f in ((0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
                faces.setdefault(tuple(sorted(int(n[i]) for i in f)), []).append(int(e))
        adj: dict[int, set[int]] = {int(e): set() for e in sel}
        for es in faces.values():
            for a in es:
                adj[a].update(es)
        seen, stack = {int(sel[0])}, [int(sel[0])]
        while stack:
            for b in adj[stack.pop()] - seen:
                seen.add(b)
                stack.append(b)
        assert len(seen) == sel.size, p.name


def test_element_size_parameter():
    coarse = read_rig(standin_rig_text(50.0).encode(), "c.k").model
    fine = read_rig(standin_rig_text().encode(), "f.k").model
    n_coarse = {p.pid: p.n_elements for p in coarse.parts}
    assert n_coarse[22] == 2 * 1 * 2                           # PCB 2층, 50/50, 60/50
    assert n_coarse[6534842] < {p.pid: p.n_elements for p in fine.parts}[6534842]
    with pytest.raises(ValueError):
        standin_rig_text(0.0)
