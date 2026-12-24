"""압축 시편(원기둥·직육면체·원뿔대)과 위·아래 강체 평판의 육면체 메쉬와 검사(계약 stage29-compression §4.2). 순수 계산, 결정적
(같은 입력 → 같은 지문).

- 파트: 1 `specimen`(층, 재료 = 시편 재료), 2 `platen_bottom`, 3 `platen_top`(지그). 평판은 한 겹이고 시편과 절점을 나누지 않는다.
  아래 평판 윗면은 z = 0, 위 평판 아랫면은 z = H라 처음 간극이 0이다(고체 접촉은 두께가 0이라 처음 관통이 없다).
- 원기둥·원뿔대: `chit_mesh._disk`(버터플라이 O-그리드)의 단위 원을 높이마다 r(z) = r아래 + (r위 − r아래)·z/H로 늘린다.
  분할은 큰 쪽 지름으로 정해 높이 내내 같다. 직육면체: 구조 격자. 분할식은 `compression_spec.specimen_divisions` 하나다.
- 세그먼트 세트: 1 `specimen_skin`(시편 바깥 면 전체 — 많이 누르면 옆면이 평판에 접혀 닿는다), 2 `platen_bottom_face`,
  3 `platen_top_face`(시편을 보는 면). 면 법선은 요소 바깥쪽이다.
"""
from __future__ import annotations

import dataclasses
import math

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
SEG_SPECIMEN_SKIN, SEG_PLATEN_BOTTOM, SEG_PLATEN_TOP = 1, 2, 3
MAX_ASPECT_RATIO = 20.0                 # 시편 요소 종횡비 한도(테이프 `check_tape_mesh`와 같은 기준)
GAP_TOL_MM = 1e-6                       # 시편 아랫면·윗면과 평판 면의 높이 차 한도
MARGIN_FACTOR = 1.0 / math.sqrt(1.0 - MAX_REDUCTION)     # 부피 일정이면 끝 변위에서 외곽이 이만큼 커진다
CHECK_NAMES = ("jacobian_positive", "aspect_ratio", "platen_gap", "platen_margin")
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


# ---------------------------------------------------------------- 메쉬

def mesh_assembly(asm: CompressionAssembly) -> MeshResult:
    """조립 형상의 메쉬(시편 → 아래 평판 → 위 평판 순서로 절점·요소 번호). 가져온 모델(C4)은 아직 받지 않는다."""
    spec = asm.specimen
    if spec is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, "가져온 모델의 압축 메쉬는 아직 만들 수 없습니다")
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


# ---------------------------------------------------------------- 검사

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

    spec_z, bottom_z, top_z = xyz[used["specimen"], 2], xyz[used["platen_bottom"], 2], xyz[used["platen_top"], 2]
    gaps = (abs(float(spec_z.min()) - float(bottom_z.max())), abs(float(top_z.min()) - float(spec_z.max())),
            abs(float(spec_z.max()) - float(asm.height_mm)))
    worst = max(gaps)
    out.append(_res("platen_gap", worst <= GAP_TOL_MM, worst, f"<= {GAP_TOL_MM:g} mm",
                    "" if worst <= GAP_TOL_MM else f"시편과 평판 사이가 {worst:.3g} mm 떠 있거나 겹칩니다"))

    spec_half = np.abs(xyz[used["specimen"], :2]).max(axis=0)
    platen_half = np.min([np.abs(xyz[used[n], :2]).max(axis=0) for n in ("platen_bottom", "platen_top")], axis=0)
    ratio = float(np.min(platen_half / (spec_half * MARGIN_FACTOR)))
    out.append(_res("platen_margin", ratio >= 1.0 - 1e-9, ratio, ">= 1",
                    "" if ratio >= 1.0 - 1e-9 else f"평판이 끝 변위({MAX_REDUCTION:.0%} 누름)에서 퍼진 시편을 다 덮지 못합니다"))
    return tuple(out)


__all__ = ["CHECK_NAMES", "GAP_TOL_MM", "MARGIN_FACTOR", "MAX_ASPECT_RATIO", "PART_IDS", "SEG_PLATEN_BOTTOM",
           "SEG_PLATEN_TOP", "SEG_SPECIMEN_SKIN", "boundary_faces", "check_compression_mesh", "estimate_elements",
           "mesh_assembly"]
