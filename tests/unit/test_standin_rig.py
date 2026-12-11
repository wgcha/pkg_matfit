"""대역 시험기 리소스: CHIT 표준 시험기(이슈 #24 재구성 설명서) 육면체 메쉬."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

import ap_pkg_matfit
from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import read_rig
from ap_pkg_matfit.infrastructure.solvers.lsdyna.standin_rig import _CONTROL, standin_rig_text

ROOT = Path(__file__).resolve().parents[2]
SKELETON = ROOT / "docs" / "reference" / "chit_rig_skeleton.k"
STANDIN = Path(ap_pkg_matfit.__file__).parent / "resources" / "rigs" / "chit_standin" / "rig.k"

# 설명서 §9.1 검증표: pid → (이름, x, y, z 범위, 체적 mm³, 질량 kg)
SPEC = {
    6534842: ("SUPPORT", (-142.37030, -42.37033), (4.994485, 74.994490), (-59.73304, 55.26696), 667997.0, 5.34398),
    10007: ("STAGE", (-57.51, -22.51), (5.0, 75.0), (-38.0, 66.0), 110420.0, 0.88336),
    6534840: ("SENSOR", (-42.37, -34.51), (32.75375, 47.24365), (33.02225, 47.51215), 1037.6, 0.00280),
    6534845: ("SENSOR_STEEL", (-42.37016, -34.51016), (37.01622, 42.98185), (37.32854, 43.20037), 207.9, 0.00162),
    10011: ("POP_BODY", (-22.51, -10.01), (0.23, 79.77546), (-1.37546, 78.17), 79093.5, 0.21355),
}
SPEC_MID = {6534842: 1, 10007: 3, 6534840: 2, 6534845: 6534843, 10011: 5}
SPEC_RHO = {1: 8.0e-9, 2: 2.7e-9, 3: 8.0e-9, 5: 2.7e-9, 6534843: 7.8e-9}
_FACES = ((0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7))


@pytest.fixture(scope="module")
def standin():
    return read_rig(STANDIN.read_bytes(), "rig.k")


def _xyz(mesh):
    return mesh.nodes[np.searchsorted(mesh.node_ids, mesh.conn[:, :8])]          # (M, 8, 3)


def _tet(a, b, c, d):
    return np.einsum("ij,ij->i", np.cross(b - a, c - a), d - a) / 6.0


def _volumes(x):
    return sum(_tet(x[:, i], x[:, j], x[:, k], x[:, m])
               for i, j, k, m in ((0, 1, 3, 4), (1, 2, 3, 6), (1, 4, 5, 6), (3, 4, 6, 7), (1, 3, 4, 6)))


def test_resource_is_generated_text():
    data = STANDIN.read_bytes()
    assert standin_rig_text().encode("utf-8") == data
    assert len(data) <= 600 * 1024


def test_controls_are_skeleton_cards():
    """제어·출력 카드는 이슈 #9 요약본(= 설명서 부록 A)과 같다(줄 끝 공백만 제거)."""
    lines = SKELETON.read_text(encoding="utf-8").splitlines()
    start = 31
    end = next(i for i in range(start, len(lines)) if lines[i].startswith("*CONTACT"))
    assert lines[start].startswith("*CONTROL_BULK_VISCOSITY")
    assert _CONTROL.splitlines() == [s.rstrip() for s in lines[start:end]]


def test_parts_cards_and_no_dead_references(standin):
    m = standin.model
    assert m.standin is True and m.has_mesh is True
    assert m.issues == ()                                                       # 없는 절점·파트를 가리키는 세트 없음
    assert {p.pid: (p.name, p.mid) for p in m.parts} == {k: (v[0], SPEC_MID[k]) for k, v in SPEC.items()}
    assert {c.cid: c.title for c in m.contacts} == {101: "TIE_STAGE_POP_BODY", 109: "TIE_SENSOR"}
    mats = {mt.mid: mt for mt in m.materials}
    for mid, rho in SPEC_RHO.items():
        assert mats[mid].ro == pytest.approx(rho)                                # 고정폭 함정: 1.8e-9가 아님
    assert m.end_time_s == pytest.approx(2.6e-4)
    for p in m.parts:
        assert p.bbox_source == "mesh" and p.element_kinds == ("hex8",)


def test_geometry_matches_spec(standin):
    """설명서 §9.1: 파트별 바운딩박스(1e-4 mm)·체적·질량."""
    mesh, m = standin.mesh, standin.model
    x = _xyz(mesh)
    vol = _volumes(x)
    rho = {p.pid: {mt.mid: mt for mt in m.materials}[p.mid].ro for p in m.parts}
    total = 0.0
    for pid, (name, xr, yr, zr, v_ref, mass_ref) in SPEC.items():
        sel = mesh.element_part_ids == pid
        pts = x[sel].reshape(-1, 3)
        assert np.allclose(pts.min(axis=0), (xr[0], yr[0], zr[0]), atol=1e-4), name
        assert np.allclose(pts.max(axis=0), (xr[1], yr[1], zr[1]), atol=1e-4), name
        v = float(vol[sel].sum())
        tol = 0.005 if name == "SENSOR" else 1e-4                               # SENSOR 내경: 16각 대신 20등분 원
        assert v == pytest.approx(v_ref, rel=tol), name
        mass = v * rho[pid] * 1000.0
        assert mass == pytest.approx(mass_ref, rel=max(tol, 1e-3)), name
        total += mass
    assert total == pytest.approx(6.4453, abs=1e-3)


def test_stage_chamfer_and_support_boss(standin):
    """STAGE: z=66에서 y 20~60, y=5/75에서 z 최대 51. SUPPORT 보스 앞면 x=−42.37033(y 20~60, z 25.27~55.27)."""
    mesh = standin.mesh
    x = _xyz(mesh)
    st = x[mesh.element_part_ids == 10007].reshape(-1, 3)
    top = st[np.isclose(st[:, 2], 66.0)]
    assert top[:, 1].min() == pytest.approx(20.0) and top[:, 1].max() == pytest.approx(60.0)
    for y in (5.0, 75.0):
        assert st[np.isclose(st[:, 1], y)][:, 2].max() == pytest.approx(51.0)
    sp = x[mesh.element_part_ids == 6534842].reshape(-1, 3)
    front = sp[np.isclose(sp[:, 0], -42.37033)]
    assert np.allclose(front.min(axis=0)[1:], (19.99903, 25.26696))
    assert np.allclose(front.max(axis=0)[1:], (59.99903, 55.26696))


def test_mesh_quality_and_ids(standin):
    mesh = standin.mesh
    assert mesh.node_ids.min() == 1 and mesh.node_ids.max() == mesh.node_ids.size
    assert mesh.element_ids.min() == 1 and mesh.element_ids.max() == mesh.element_ids.size
    assert np.array_equal(np.unique(mesh.conn[:, :8]), np.sort(mesh.node_ids))   # 고아 절점 없음
    x = _xyz(mesh)
    corners = ((0, 1, 3, 4), (1, 2, 0, 5), (2, 3, 1, 6), (3, 0, 2, 7),
               (4, 7, 5, 0), (5, 4, 6, 1), (6, 5, 7, 2), (7, 6, 4, 3))
    sj = []
    for a, b, c, d in corners:
        e1, e2, e3 = x[:, b] - x[:, a], x[:, c] - x[:, a], x[:, d] - x[:, a]
        sj.append(np.einsum("ij,ij->i", np.cross(e1, e2), e3)
                  / (np.linalg.norm(e1, axis=1) * np.linalg.norm(e2, axis=1) * np.linalg.norm(e3, axis=1)))
    assert np.min(sj) > 0.5                                                     # 뒤집힌·찌그러진 요소 없음


def test_parts_do_not_overlap_and_are_connected(standin):
    mesh = standin.mesh
    x = _xyz(mesh)
    lo, hi, c = x.min(axis=1), x.max(axis=1), x.mean(axis=1)
    pid = mesh.element_part_ids
    for q in np.unique(pid):
        a, b = pid == q, pid != q
        inside = np.all((c[a][:, None, :] > lo[b][None] + 1e-6) & (c[a][:, None, :] < hi[b][None] - 1e-6), axis=2)
        assert not inside.any(), int(q)
        sel = np.flatnonzero(a)
        faces: dict[tuple[int, ...], list[int]] = {}
        for e in sel:
            n = mesh.conn[e, :8]
            for f in _FACES:
                faces.setdefault(tuple(sorted(int(n[i]) for i in f)), []).append(int(e))
        adj: dict[int, set[int]] = {int(e): set() for e in sel}
        for es in faces.values():
            for e in es:
                adj[e].update(es)
        seen, stack = {int(sel[0])}, [int(sel[0])]
        while stack:
            for nb in adj[stack.pop()] - seen:
                seen.add(nb)
                stack.append(nb)
        assert len(seen) == sel.size, int(q)                                    # 파트마다 한 덩어리
    shared = [set(np.unique(mesh.conn[pid == q, :8]).tolist()) for q in np.unique(pid)]
    assert all(not (s & t) for i, s in enumerate(shared) for t in shared[i + 1:])  # 파트끼리 절점 공유 없음


def test_element_size_parameter():
    coarse = {p.pid: p.n_elements for p in read_rig(standin_rig_text(20.0).encode(), "c.k").model.parts}
    fine = {p.pid: p.n_elements for p in read_rig(standin_rig_text().encode(), "f.k").model.parts}
    assert coarse[6534842] < fine[6534842] and coarse[10007] < fine[10007]
    assert coarse[10011] == fine[10011] == 13 * 13 * 2                          # POP_BODY는 설명서 분할 고정
    with pytest.raises(ValueError):
        standin_rig_text(0.0)
