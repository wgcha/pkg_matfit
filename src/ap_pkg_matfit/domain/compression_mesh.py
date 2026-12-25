"""압축 시편(원기둥·직육면체·원뿔대)과 위·아래 강체 평판의 육면체 메쉬와 검사(계약 stage29-compression §4.2). 순수 계산, 결정적
(같은 입력 → 같은 지문).

- 파트: 1 `specimen`(층, 재료 = 시편 재료), 2 `platen_bottom`, 3 `platen_top`(지그). 평판은 한 겹이고 시편과 절점을 나누지 않는다.
  아래 평판 윗면은 z = 0, 위 평판 아랫면은 z = H라 처음 간극이 0이다(고체 접촉은 두께가 0이라 처음 관통이 없다).
- 원기둥·원뿔대: `chit_mesh._disk`(버터플라이 O-그리드)의 단위 원을 높이마다 r(z) = r아래 + (r위 − r아래)·z/H로 늘린다.
  분할은 큰 쪽 지름으로 정해 높이 내내 같다. 직육면체: 구조 격자. 분할식은 `compression_spec.specimen_divisions` 하나다.
- 세그먼트 세트: 1 `specimen_skin`(시편 바깥 면 전체 — 많이 누르면 옆면이 평판에 접혀 닿는다), 2 `platen_bottom_face`,
  3 `platen_top_face`(시편을 보는 면). 면 법선은 요소 바깥쪽이다.
- 가져온 상세 모델(C4, `mesh_imported`): 원본 메쉬(국소 좌표로 옮긴 `ImportedSolid`)를 그대로 두고 평판 둘만 만든다. 절점·요소는
  원본 ID 오름차순 순번 + 1, 파트는 `IMPORTED_PART_BASE` + 원본 PID 순번(덱이 원본 카드를 같은 규칙으로 옮긴다), 평판은 그 뒤
  (파트 2·3은 같다). `specimen_skin` = 원본 바깥 면 전체. 원본 요소는 퇴화(5·4면체) 패턴이 있어 부피 부호로 검사하고, 야코비안·
  종횡비는 평판 요소만 본다(CHIT 가져온 모델과 같다). RigMesh에서 `ImportedSolid`로 옮기는 일은 응용 층이 한다(이 모듈은
  가져오기 모듈을 모른다).
"""
from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass

import numpy as np

from .chit_mesh import _disk, _fix_orientation
from .compression_spec import (
    CORE_FRACTION, MAX_REDUCTION, CompressionAssembly, diameter_at, estimate_elements, platen_divisions,
    specimen_divisions,
)
from .errors import ErrorCode, MatfitError
from .mesh import (
    _AR_REL_TOL, CheckResult, MeshQuality, MeshResult, PartInfo, SegmentSet, _index_elements, _res, aspect_ratios,
    scaled_jacobians,
)

PART_IDS = {"specimen": 1, "platen_bottom": 2, "platen_top": 3}
IMPORTED_PART_BASE = 101                # 가져온 모델 파트 PID = 이 값 + 원본 PID 오름차순 순번(평판 2·3과 겹치지 않게)
PLATEN_NAMES = ("platen_bottom", "platen_top")
SEG_SPECIMEN_SKIN, SEG_PLATEN_BOTTOM, SEG_PLATEN_TOP = 1, 2, 3
MAX_ASPECT_RATIO = 20.0                 # 시편 요소 종횡비 한도(테이프 `check_tape_mesh`와 같은 기준)
GAP_TOL_MM = 1e-6                       # 시편 아랫면·윗면과 평판 면의 높이 차 한도
MARGIN_FACTOR = 1.0 / math.sqrt(1.0 - MAX_REDUCTION)     # 부피 일정이면 끝 변위에서 외곽이 이만큼 커진다
CHECK_NAMES = ("jacobian_positive", "aspect_ratio", "platen_gap", "platen_margin")
# 가져온 모델: 원본 요소 부피 > 0, 평판 요소 야코비안, 장착면이 아래 평판에 닿음, 평판 틈·여유
IMPORTED_CHECK_NAMES = ("imported_volume", "jacobian_positive", "mount_segments", "platen_gap", "platen_margin")
# 육면체 면(바깥 법선, 오른손 순서). 절점 1–4 = 아랫면(+z에서 보아 반시계), 5–8 = 윗면
_FACES = np.array([[0, 3, 2, 1], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]])


# ---------------------------------------------------------------- 블록

def _grid(xs: np.ndarray, ys: np.ndarray, zs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """구조 격자 (절점, 육면체 0-기반)."""
    nx, ny, nz = len(xs) - 1, len(ys) - 1, len(zs) - 1
    zz, yy, xx = np.meshgrid(zs, ys, xs, indexing="ij")
    pts = np.stack([xx.ravel(), yy.ravel(), zz.ravel()], axis=1)
    k, j, i = (a.ravel() for a in np.meshgrid(np.arange(nz), np.arange(ny), np.arange(nx), indexing="ij"))

    def nid(kk: np.ndarray, jj: np.ndarray, ii: np.ndarray) -> np.ndarray:
        return (kk * (ny + 1) + jj) * (nx + 1) + ii

    bottom = [nid(k, j, i), nid(k, j, i + 1), nid(k, j + 1, i + 1), nid(k, j + 1, i)]
    top = [nid(k + 1, j, i), nid(k + 1, j, i + 1), nid(k + 1, j + 1, i + 1), nid(k + 1, j + 1, i)]
    return pts, np.stack(bottom + top, axis=1).astype(np.int64)


def _box(asm: CompressionAssembly) -> tuple[np.ndarray, np.ndarray]:
    spec = asm.specimen
    assert spec is not None
    nx, ny, nz = specimen_divisions(spec, asm.jig.mesh.size_mm)
    lx, ly = float(spec.length_mm) / 2.0, float(spec.width_mm) / 2.0
    return _grid(np.linspace(-lx, lx, nx + 1), np.linspace(-ly, ly, ny + 1), np.linspace(0.0, asm.height_mm, nz + 1))


def _round(asm: CompressionAssembly) -> tuple[np.ndarray, np.ndarray]:
    """원기둥·원뿔대: 단위 원 O-그리드를 층마다 그 높이의 반지름으로 늘린다(아랫면·윗면 반지름은 정확히)."""
    spec = asm.specimen
    assert spec is not None
    q, m, nz = specimen_divisions(spec, asm.jig.mesh.size_mm)
    pts2, quads, _center = _disk(1.0, q, m, CORE_FRACTION)
    zs = np.linspace(0.0, asm.height_mm, nz + 1)
    radius = np.array([diameter_at(spec, z) / 2.0 for z in zs])
    radius[0], radius[-1] = diameter_at(spec, 0.0) / 2.0, diameter_at(spec, asm.height_mm) / 2.0
    n = len(pts2)
    pts = np.concatenate([np.column_stack([pts2 * radius[k], np.full(n, zs[k])]) for k in range(nz + 1)])
    hexa = np.concatenate([np.concatenate([quads + k * n, quads + (k + 1) * n], axis=1) for k in range(nz)])
    return pts, hexa.astype(np.int64)


def _platen(asm: CompressionAssembly, z0: float, z1: float) -> tuple[np.ndarray, np.ndarray]:
    n, half = platen_divisions(asm), float(asm.platen_mm) / 2.0
    side = np.linspace(-half, half, n + 1)
    return _grid(side, side, np.array([z0, z1]))


def _faces(hexa: np.ndarray, which: np.ndarray | slice = slice(None)) -> np.ndarray:
    return hexa[:, _FACES[which]].reshape(-1, 4)


def boundary_faces(hexa: np.ndarray) -> np.ndarray:
    """한 요소에만 속한 면(바깥 법선 순서, 요소 순서 그대로). `hexa`는 Jacobian이 양수인 0-기반 육면체."""
    f = _faces(hexa)
    _, inverse, counts = np.unique(np.sort(f, axis=1), axis=0, return_inverse=True, return_counts=True)
    return f[counts[np.asarray(inverse).ravel()] == 1]


def _plane_faces(xyz: np.ndarray, hexa: np.ndarray, z: float) -> np.ndarray:
    faces = boundary_faces(hexa)
    return faces[np.all(np.abs(xyz[faces, 2] - z) <= GAP_TOL_MM, axis=1)]


# 육면체 12변(절점 순번 쌍). 퇴화 요소의 길이 0 변은 `min_edge`가 뺀다
_EDGES = np.array([[0, 1], [1, 2], [2, 3], [3, 0], [4, 5], [5, 6], [6, 7], [7, 4], [0, 4], [1, 5], [2, 6], [3, 7]])


def min_edge(nodes: np.ndarray, elements: np.ndarray) -> float:
    """요소(0-기반 8절점 순번) 변 길이 중 가장 짧은 것 mm(퇴화 요소의 겹친 절점 사이 0은 뺀다). 요소가 없으면 0."""
    if not len(elements):
        return 0.0
    p = np.asarray(nodes, dtype=np.float64)[np.asarray(elements, dtype=np.int64)[:, _EDGES]]     # (M, 12, 2, 3)
    d = p[:, :, 1, :] - p[:, :, 0, :]
    length = np.sqrt(d[..., 0] * d[..., 0] + d[..., 1] * d[..., 1] + d[..., 2] * d[..., 2])
    length = length[length > 0.0]
    return float(length.min()) if length.size else 0.0


def signed_volumes(nodes: np.ndarray, elements: np.ndarray) -> np.ndarray:
    """8슬롯 요소(0-기반 순번)의 부호 있는 부피(6사면체 분할, 퇴화 패턴도 정확 — `package_import.signed_volumes`와 같은 식)."""
    p = np.asarray(nodes, dtype=np.float64)[np.asarray(elements, dtype=np.int64)]
    vol = np.zeros(p.shape[0])
    for a, b, c, d in ((0, 1, 2, 6), (0, 2, 3, 6), (0, 3, 7, 6), (0, 7, 4, 6), (0, 4, 5, 6), (0, 5, 1, 6)):
        vol += np.einsum("ij,ij->i", np.cross(p[:, b] - p[:, a], p[:, c] - p[:, a]), p[:, d] - p[:, a]) / 6.0
    return vol


@dataclass(frozen=True, eq=False, slots=True)
class ImportedSolid:
    """가져온 상세 모델의 고체 메쉬(국소 좌표: 장착면 z = 0, 위 +z, 바깥 상자 가운데 x = y = 0). 순서는 원본 ID 오름차순이다
    (절점·요소 순번 + 1 = 압축 덱의 ID, 덱이 원본 세트·접촉을 같은 규칙으로 옮긴다)."""
    nodes: np.ndarray                    # (N, 3)
    elements: np.ndarray                 # (M, 8) 0-기반 절점 순번(퇴화 패턴 그대로)
    part_index: np.ndarray               # (M,) 파트 순번(원본 PID 오름차순)
    parts: tuple[tuple[str, str], ...]   # 파트 순번마다 (이름, 재료 = 연결 재료 이름 또는 "keep:<원본 MID>")
    skin: np.ndarray                     # (F, 4) 원본 바깥 면 0-기반 절점 순번(삼각형은 n4 = n3, 바깥 법선 순서)
    mount: np.ndarray                    # (K, 4) 장착면 세그먼트 0-기반 절점 순번
    mount_tol_mm: float                  # 장착면 높이 허용 오차 mm


# ---------------------------------------------------------------- 메쉬

def mesh_assembly(asm: CompressionAssembly) -> MeshResult:
    """조립 형상의 메쉬(시편 → 아래 평판 → 위 평판 순서로 절점·요소 번호). 가져온 모델은 `mesh_imported`(원본 메쉬가 필요하다)."""
    spec = asm.specimen
    if spec is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, "가져온 모델의 압축 메쉬는 원본 메쉬와 함께 만듭니다(mesh_imported)")
    h, t = float(asm.height_mm), float(asm.platen_thickness_mm)
    blocks = [_box(asm) if spec.shape == "box" else _round(asm), _platen(asm, -t, 0.0), _platen(asm, h, h + t)]
    names = ("specimen", "platen_bottom", "platen_top")
    nodes, elements, pids, offset = [], [], [], 0
    for name, (pts, hexa) in zip(names, blocks):
        nodes.append(pts)
        elements.append(hexa + offset)
        pids.append(np.full(len(hexa), PART_IDS[name]))
        offset += len(pts)
    xyz = np.concatenate(nodes)
    conn = _fix_orientation(xyz, np.concatenate(elements))
    pid = np.concatenate(pids)
    by_part = {name: conn[pid == PART_IDS[name]] for name in names}
    segments = (SegmentSet(SEG_SPECIMEN_SKIN, "specimen_skin", boundary_faces(by_part["specimen"]) + 1),
                SegmentSet(SEG_PLATEN_BOTTOM, "platen_bottom_face", _plane_faces(xyz, by_part["platen_bottom"], 0.0) + 1),
                SegmentSet(SEG_PLATEN_TOP, "platen_top_face", _plane_faces(xyz, by_part["platen_top"], h) + 1))
    parts = (PartInfo(PART_IDS["specimen"], "specimen", "layer", spec.material, None),
             PartInfo(PART_IDS["platen_bottom"], "platen_bottom", "jig", None, "platen_bottom"),
             PartInfo(PART_IDS["platen_top"], "platen_top", "jig", None, "platen_top"))
    mesh = MeshResult(
        nodes=xyz, node_ids=np.arange(1, len(xyz) + 1), elements=conn + 1, element_ids=np.arange(1, len(conn) + 1),
        element_part_ids=pid, parts=parts, segment_sets=segments, node_sets=(),
        quality=MeshQuality(len(xyz), len(conn), float(scaled_jacobians(xyz, conn).min()),
                            float(aspect_ratios(xyz, by_part["specimen"]).max())),
        checks=(),
    )
    return dataclasses.replace(mesh, checks=check_compression_mesh(mesh, asm))


def mesh_imported(asm: CompressionAssembly, solid: ImportedSolid) -> MeshResult:
    """가져온 모델(원본 메쉬 그대로) + 평판 둘(계약 §8). 번호: 원본 절점·요소(순번 + 1) → 아래 평판 → 위 평판. 원본 요소의 절점
    순서는 바꾸지 않는다(국소 좌표 변환이 적절 회전이라 부피 부호가 그대로다)."""
    if asm.imported is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, "가져온 모델이 아닌 압축 조립입니다")
    h, t = float(asm.height_mm), float(asm.platen_thickness_mm)
    n_imp, m_imp = len(solid.nodes), len(solid.elements)
    nodes, elements, pids, offset = [np.asarray(solid.nodes, dtype=np.float64)], [np.asarray(solid.elements)], [
        IMPORTED_PART_BASE + np.asarray(solid.part_index, dtype=np.int64)], n_imp
    platens: dict[str, np.ndarray] = {}
    for name, (z0, z1) in zip(PLATEN_NAMES, ((-t, 0.0), (h, h + t))):
        pts, hexa = _platen(asm, z0, z1)
        hexa = _fix_orientation(pts, hexa) + offset
        nodes.append(pts)
        elements.append(hexa)
        pids.append(np.full(len(hexa), PART_IDS[name]))
        platens[name] = hexa
        offset += len(pts)
    xyz = np.concatenate(nodes)
    conn = np.concatenate(elements).astype(np.int64)
    pid = np.concatenate(pids)
    gen = conn[m_imp:]
    segments = (SegmentSet(SEG_SPECIMEN_SKIN, "specimen_skin", np.asarray(solid.skin, dtype=np.int64) + 1),
                SegmentSet(SEG_PLATEN_BOTTOM, "platen_bottom_face", _plane_faces(xyz, platens["platen_bottom"], 0.0) + 1),
                SegmentSet(SEG_PLATEN_TOP, "platen_top_face", _plane_faces(xyz, platens["platen_top"], h) + 1))
    parts = (*(PartInfo(IMPORTED_PART_BASE + k, name, "layer", material, None)   # type: ignore[arg-type]
               for k, (name, material) in enumerate(solid.parts)),
             *(PartInfo(PART_IDS[n], n, "jig", None, n) for n in PLATEN_NAMES))
    mesh = MeshResult(
        nodes=xyz, node_ids=np.arange(1, len(xyz) + 1), elements=conn + 1, element_ids=np.arange(1, len(conn) + 1),
        element_part_ids=pid, parts=parts, segment_sets=segments, node_sets=(),
        quality=MeshQuality(len(xyz), len(conn), float(scaled_jacobians(xyz, gen).min()),
                            float(aspect_ratios(xyz, gen).max())),
        checks=(),
    )
    return dataclasses.replace(mesh, checks=check_imported_mesh(mesh, asm, np.asarray(solid.mount, dtype=np.int64) + 1,
                                                                float(solid.mount_tol_mm)))


# ---------------------------------------------------------------- 검사

def _gap_and_margin(xyz: np.ndarray, model: np.ndarray, bottom: np.ndarray, top: np.ndarray,
                    asm: CompressionAssembly) -> list[CheckResult]:
    """평판 틈(아래: 모델 맨 아래 = 아래 평판 윗면, 위: 위 평판 아랫면 = 모델 맨 위 = 높이)과 평판 여유(끝 변위에서 퍼진 외곽)."""
    spec_z, bottom_z, top_z = xyz[model, 2], xyz[bottom, 2], xyz[top, 2]
    gaps = (abs(float(spec_z.min()) - float(bottom_z.max())), abs(float(top_z.min()) - float(spec_z.max())),
            abs(float(spec_z.max()) - float(asm.height_mm)))
    worst = max(gaps)
    out = [_res("platen_gap", worst <= GAP_TOL_MM, worst, f"<= {GAP_TOL_MM:g} mm",
                "" if worst <= GAP_TOL_MM else f"시편과 평판 사이가 {worst:.3g} mm 떠 있거나 겹칩니다")]
    spec_half = np.abs(xyz[model, :2]).max(axis=0)
    platen_half = np.min([np.abs(xyz[n, :2]).max(axis=0) for n in (bottom, top)], axis=0)
    ratio = float(np.min(platen_half / (spec_half * MARGIN_FACTOR)))
    out.append(_res("platen_margin", ratio >= 1.0 - 1e-9, ratio, ">= 1",
                    "" if ratio >= 1.0 - 1e-9 else f"평판이 끝 변위({MAX_REDUCTION:.0%} 누름)에서 퍼진 시편을 다 덮지 못합니다"))
    return out


def _node_rows(node_ids: np.ndarray, ids: np.ndarray) -> np.ndarray:
    """절점 ID → 절점 배열 행. ID가 1부터 차례(`mesh_imported`가 늘 그렇게 만든다)면 ID − 1, 아니면 ID 표로 찾는다(없는 ID는
    KeyError — 메쉬가 잘못 만들어졌다)."""
    ids = np.asarray(ids, dtype=np.int64)
    n = len(node_ids)
    if n and int(node_ids[0]) == 1 and int(node_ids[-1]) == n and np.array_equal(node_ids, np.arange(1, n + 1)):
        if ids.size and not (1 <= int(ids.min()) and int(ids.max()) <= n):
            raise KeyError(int(ids.min()) if int(ids.min()) < 1 else int(ids.max()))
        return ids - 1
    index = {int(v): i for i, v in enumerate(node_ids.tolist())}
    return np.array([index[int(v)] for v in ids.ravel().tolist()], dtype=np.int64).reshape(ids.shape)


def check_imported_mesh(mesh: MeshResult, asm: CompressionAssembly, mount: np.ndarray,
                        mount_tol_mm: float) -> tuple[CheckResult, ...]:
    """가져온 모델 메쉬 검사(`IMPORTED_CHECK_NAMES`): 원본 요소 부피 > 0(퇴화 포함), 평판 요소 야코비안 > 0, 장착면 세그먼트가
    아래 평판 윗면(z = 0)에 놓임(`mount` = 장착면 세그먼트 절점 ID, 허용 오차 `mount_tol_mm`), 평판 틈(위쪽은 모델의 가장 높은
    점 기준)·여유."""
    xyz, conn = mesh.nodes, _index_elements(mesh.nodes, mesh.elements, mesh.node_ids)
    own = mesh.element_part_ids >= IMPORTED_PART_BASE
    used = {n: np.unique(conn[mesh.element_part_ids == PART_IDS[n]]) for n in PLATEN_NAMES}
    model = np.unique(conn[own])
    missing = [n for n, ids in (("model", model), *used.items()) if not len(ids)]
    if missing:
        raise MatfitError(ErrorCode.MESH_INVALID, f"압축 메쉬에 파트가 없습니다: {', '.join(missing)}")
    vol = signed_volumes(xyz, conn[own])
    n_bad = int(np.count_nonzero(~(vol > 0)))
    out = [_res("imported_volume", n_bad == 0, float(vol.min()), "> 0",
                "" if n_bad == 0 else f"부피가 0 이하인 원본 요소 {n_bad}개 — 원본 모델을 확인하세요")]
    sj = scaled_jacobians(xyz, conn[~own])
    out.append(_res("jacobian_positive", bool(np.all(sj > 0)), float(sj.min()), "> 0",
                    f"뒤집히거나 찌그러진 평판 요소 {int(np.count_nonzero(~(sj > 0)))}개"))
    rows = _node_rows(mesh.node_ids, np.asarray(mount, dtype=np.int64).reshape(-1, 4))
    dz = float(np.abs(xyz[rows, 2]).max()) if len(rows) else math.inf
    tol = max(float(mount_tol_mm), GAP_TOL_MM)
    ok = len(rows) > 0 and dz <= tol
    out.append(_res("mount_segments", ok, None if not len(rows) else dz, f"세그먼트 ≥ 1, |z| <= {tol:g} mm",
                    f"장착면 {asm.imported.mount if asm.imported is not None else ''} 세그먼트 {len(rows)}개"
                    + ("" if ok else " — 장착면이 아래 평판에 닿지 않습니다")))
    out += _gap_and_margin(xyz, model, used["platen_bottom"], used["platen_top"], asm)
    return tuple(out)


def check_compression_mesh(mesh: MeshResult, asm: CompressionAssembly) -> tuple[CheckResult, ...]:
    """메쉬 결과만 보고 형상과 맞는지 다시 검사한다(만든 과정은 믿지 않는다): 야코비안 양수, 시편 요소 종횡비, 평판 간극 0,
    평판이 끝 변위까지 퍼진 시편을 덮는지."""
    xyz, conn = mesh.nodes, _index_elements(mesh.nodes, mesh.elements, mesh.node_ids)
    used = {p.name: np.unique(conn[mesh.element_part_ids == p.part_id]) for p in mesh.parts}
    missing = [n for n in PART_IDS if n not in used or not len(used[n])]
    if missing:
        raise MatfitError(ErrorCode.MESH_INVALID, f"압축 메쉬에 파트가 없습니다: {', '.join(missing)}")

    sj = scaled_jacobians(xyz, conn)
    out = [_res("jacobian_positive", bool(np.all(sj > 0)), float(sj.min()), "> 0",
                f"뒤집히거나 찌그러진 요소 {int(np.count_nonzero(~(sj > 0)))}개")]

    ar = float(aspect_ratios(xyz, conn[mesh.element_part_ids == PART_IDS["specimen"]]).max())
    ar_ok = ar <= MAX_ASPECT_RATIO * (1.0 + _AR_REL_TOL)
    out.append(_res("aspect_ratio", ar_ok, ar, f"<= {MAX_ASPECT_RATIO:g}",
                    "" if ar_ok else "시편에 가늘고 긴 요소가 있습니다 — 요소 크기를 줄이세요"))

    out += _gap_and_margin(xyz, used["specimen"], used["platen_bottom"], used["platen_top"], asm)
    return tuple(out)


__all__ = ["CHECK_NAMES", "GAP_TOL_MM", "IMPORTED_CHECK_NAMES", "IMPORTED_PART_BASE", "MARGIN_FACTOR", "MAX_ASPECT_RATIO",
           "PART_IDS", "PLATEN_NAMES", "SEG_PLATEN_BOTTOM", "SEG_PLATEN_TOP", "SEG_SPECIMEN_SKIN", "ImportedSolid",
           "boundary_faces", "check_compression_mesh", "check_imported_mesh", "estimate_elements", "mesh_assembly",
           "mesh_imported", "min_edge", "signed_volumes"]
