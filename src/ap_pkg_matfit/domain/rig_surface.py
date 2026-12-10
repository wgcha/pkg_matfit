"""rig 미리보기 경계면 추출 (단계 8 Q1). 순수 NumPy, IO 없음.

요소 면 중 선택 파트 안에서 한 번만 나오는 면(정렬 절점 키)이 경계다. hex8·penta6은 LS-DYNA 8슬롯
패턴(겹친 절점으로 퇴화)에서 6면을 만들고 서로 다른 절점 3개 면은 삼각형(n4 = n3), 2개 이하는 버린다.
tet4·tet10은 꼭짓점 4개로 삼각형 4개. 면 수가 한도를 넘거나 메쉬가 없으면 파트 bbox 상자만 돌려준다.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence

import numpy as np

from .rig import ELEMENT_KINDS, Bbox, RigMesh, RigPart, RigScene

# LS-DYNA hex 절점 순서(아래 1-2-3-4, 위 5-6-7-8), 바깥 법선 방향 면
_HEX_FACES = np.array([(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)])
_TET_FACES = np.array([(0, 2, 1), (0, 1, 3), (1, 2, 3), (0, 3, 2)])
_TET_CODES = (ELEMENT_KINDS.index("tet4"), ELEMENT_KINDS.index("tet10"))


def _empty_scene(boxes: tuple[tuple[int, str, Bbox], ...]) -> RigScene:
    return RigScene(np.zeros((0, 3)), np.zeros((0, 4), dtype=np.int64), np.zeros(0, dtype=np.int64), boxes)


def _boxes(mesh: RigMesh | None, pids: Sequence[int], parts: Sequence[RigPart]) -> tuple[tuple[int, str, Bbox], ...]:
    by_pid = {p.pid: p for p in parts}
    out: list[tuple[int, str, Bbox]] = []
    for pid in sorted(set(int(p) for p in pids)):
        part = by_pid.get(pid)
        bb = part.bbox if part is not None else None
        if bb is None and mesh is not None and mesh.element_ids.size:
            sel = mesh.conn[mesh.element_part_ids == pid]
            nids = np.unique(sel[sel > 0])
            if nids.size:
                pts = mesh.nodes[np.isin(mesh.node_ids, nids)]
                bb = Bbox(tuple(float(v) for v in pts.min(axis=0)),  # type: ignore[arg-type]
                          tuple(float(v) for v in pts.max(axis=0)))  # type: ignore[arg-type]
        if bb is not None:
            out.append((pid, part.name if part is not None else "", bb))
    return tuple(out)


def _element_faces(conn: np.ndarray, kinds: np.ndarray, pids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(F,4) 절점 ID 면(삼각형은 n4 = n3)과 면별 PID."""
    faces: list[np.ndarray] = []
    fp: list[np.ndarray] = []
    tet = np.isin(kinds, _TET_CODES)
    if tet.any():
        c = conn[tet][:, :4]
        f = c[:, _TET_FACES].reshape(-1, 3)
        faces.append(np.concatenate([f, f[:, 2:3]], axis=1))
        fp.append(np.repeat(pids[tet], 4))
    hexes = ~tet
    if hexes.any():
        c = conn[hexes][:, :8]
        f = c[:, _HEX_FACES].reshape(-1, 4)
        p = np.repeat(pids[hexes], 6)
        s = np.sort(f, axis=1)
        nd = 1 + (s[:, 1:] != s[:, :-1]).sum(axis=1)
        quad = nd == 4
        faces.append(f[quad])
        fp.append(p[quad])
        tri = nd == 3
        if tri.any():
            t = f[tri]
            keep = t != np.roll(t, 1, axis=1)          # 앞 절점과 같은 자리 하나를 지운다
            ok = keep.sum(axis=1) == 3
            t3 = t[ok][keep[ok]].reshape(-1, 3)
            faces.append(np.concatenate([t3, t3[:, 2:3]], axis=1))
            fp.append(p[tri][ok])
    if not faces:
        return np.zeros((0, 4), dtype=np.int64), np.zeros(0, dtype=np.int64)
    return np.concatenate(faces), np.concatenate(fp)


def boundary_scene(mesh: RigMesh | None, pids: Iterable[int], max_faces: int = 300_000,
                   parts: Sequence[RigPart] = ()) -> RigScene:
    """선택 파트의 경계면. 메쉬 없음·선택 요소 없음·면 수 > max_faces → 파트 bbox 상자만(`boxes`).

    `parts`는 상자 이름·bbox(메쉬가 없을 때)의 출처다.
    """
    pid_list = sorted(set(int(p) for p in pids))
    if mesh is None or mesh.element_ids.size == 0:
        return _empty_scene(_boxes(None, pid_list, parts))
    sel = np.isin(mesh.element_part_ids, np.asarray(pid_list, dtype=np.int64))
    if not sel.any():
        return _empty_scene(_boxes(mesh, pid_list, parts))
    faces, fpid = _element_faces(mesh.conn[sel], mesh.kinds[sel], mesh.element_part_ids[sel])
    key = np.sort(faces, axis=1)
    tri = key[:, 2] == key[:, 3]
    key[tri, 3] = -1                                   # 삼각형 키: 정렬 3절점 + −1
    key = np.ascontiguousarray(key)
    view = key.view(np.dtype((np.void, key.dtype.itemsize * 4))).ravel()
    _, inv, cnt = np.unique(view, return_inverse=True, return_counts=True)
    once = cnt[inv.ravel()] == 1
    if int(once.sum()) > max_faces:
        return _empty_scene(_boxes(mesh, pid_list, parts))
    bf, bp = faces[once], fpid[once]
    used, local = np.unique(bf, return_inverse=True)
    order = np.argsort(mesh.node_ids, kind="stable")
    rows = order[np.searchsorted(mesh.node_ids[order], used)]
    return RigScene(mesh.nodes[rows], local.reshape(-1, 4), bp)
