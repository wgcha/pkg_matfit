"""정렬 Hexa 메쉬 생성과 검사 (단계 2). 모든 시험 종류가 같은 함수를 쓴다."""
from __future__ import annotations

import bisect
import dataclasses
import hashlib
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np

from .ball_array import ball_mesh
from .errors import ErrorCode, MatfitError
from .geometry import BlockGeom, Geometry, RigidCylinder
from .hashing import canonical_json
from .overmold import Solid, close_edges, coincident_nodes, molded_mesh
from .units import REQUIRED_UNIT_SYSTEM

# 반원 분할·셸 두께·gap/관통/대칭 허용차는 geo.jig(사용한 JigProfile)에서 읽는다.
_X_MATCH_TOL = 1e-9
_AR_REL_TOL = 1e-9   # 종횡비가 한도와 기하적으로 같을 때 부동소수 오차로 실패하지 않게

# LS-DYNA hexa 꼭짓점별 인접 절점(오른손 순서) — scaled Jacobian용
_CORNER_NEIGHBORS = np.array([
    [1, 3, 4], [2, 0, 5], [3, 1, 6], [0, 2, 7],
    [7, 5, 0], [4, 6, 1], [5, 7, 2], [6, 4, 3],
])
_EDGES = np.array([[0, 1], [1, 2], [2, 3], [3, 0], [4, 5], [5, 6], [6, 7], [7, 4],
                   [0, 4], [1, 5], [2, 6], [3, 7]])


@dataclass(frozen=True, slots=True)
class MeshSpec:
    mesh_id: str = "aligned_hexa_v1"
    unit_system: str = REQUIRED_UNIT_SYSTEM
    target_size_x_mm: float = 0.25
    target_size_y_mm: float = 0.5
    max_size_z_mm: float = 0.1
    min_elements_per_layer: int = 2
    max_aspect_ratio: float = 20.0
    min_scaled_jacobian: float = 0.0


@dataclass(frozen=True, slots=True)
class PartInfo:
    part_id: int
    name: str
    role: Literal["layer", "jig", "fixture", "board", "impactor"]
    material: str | None
    jig_name: str | None


def _ro(a: np.ndarray, dtype: type) -> np.ndarray:
    arr = np.array(a, dtype=dtype, copy=True)
    arr.flags.writeable = False
    return arr


@dataclass(frozen=True, eq=False, slots=True)
class SegmentSet:
    set_id: int
    name: str
    segments: np.ndarray

    def __post_init__(self) -> None:
        object.__setattr__(self, "segments", _ro(np.asarray(self.segments).reshape(-1, 4), np.int64))


@dataclass(frozen=True, eq=False, slots=True)
class NodeSet:
    set_id: int
    name: str
    node_ids: np.ndarray

    def __post_init__(self) -> None:
        object.__setattr__(self, "node_ids", _ro(np.asarray(self.node_ids).reshape(-1), np.int64))


@dataclass(frozen=True, slots=True)
class MeshQuality:
    n_nodes: int
    n_elements: int
    min_scaled_jacobian: float
    max_aspect_ratio: float


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    passed: bool
    value: float | None
    limit: str
    detail: str


@dataclass(frozen=True, eq=False, slots=True)
class MeshResult:
    nodes: np.ndarray
    node_ids: np.ndarray
    elements: np.ndarray
    element_ids: np.ndarray
    element_part_ids: np.ndarray
    parts: tuple[PartInfo, ...]
    segment_sets: tuple[SegmentSet, ...]
    node_sets: tuple[NodeSet, ...]
    quality: MeshQuality
    checks: tuple[CheckResult, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "nodes", _ro(np.asarray(self.nodes).reshape(-1, 3), np.float64))
        object.__setattr__(self, "node_ids", _ro(self.node_ids, np.int64))
        object.__setattr__(self, "elements", _ro(np.asarray(self.elements).reshape(-1, 8), np.int64))
        object.__setattr__(self, "element_ids", _ro(self.element_ids, np.int64))
        object.__setattr__(self, "element_part_ids", _ro(self.element_part_ids, np.int64))

    @property
    def ok(self) -> bool:
        return all(c.passed for c in self.checks)

    def fingerprint(self) -> str:
        h = hashlib.sha256()
        for arr in (self.nodes, self.node_ids, self.elements, self.element_ids,
                    self.element_part_ids):
            a = np.ascontiguousarray(arr, dtype=arr.dtype.newbyteorder("<"))
            h.update(f"{a.dtype.str}{a.shape}".encode())
            h.update(a.tobytes())
        h.update(canonical_json({"parts": self.parts, "segment_sets": self.segment_sets,
                                 "node_sets": self.node_sets}))
        return h.hexdigest()


# ---------------------------------------------------------------- 품질 지표

def _corner_dets(nodes: np.ndarray, elements: np.ndarray) -> np.ndarray:
    xyz = np.asarray(nodes, dtype=np.float64)[np.asarray(elements, dtype=np.int64)]  # (M,8,3)
    base = xyz[:, :, None, :]                       # (M,8,1,3)
    nb = xyz[:, _CORNER_NEIGHBORS, :]               # (M,8,3,3)
    v = nb - base
    norm = np.linalg.norm(v, axis=-1, keepdims=True)
    with np.errstate(invalid="ignore", divide="ignore"):
        u = np.where(norm > 0, v / norm, 0.0)
    return np.linalg.det(u)                         # (M,8)


def _index_elements(nodes: np.ndarray, elements: np.ndarray, node_ids: np.ndarray | None
                    ) -> np.ndarray:
    """요소의 node id를 nodes 배열 행 인덱스로 바꾼다(node_ids가 None이면 이미 인덱스)."""
    if node_ids is None:
        return np.asarray(elements, dtype=np.int64)
    order = np.argsort(node_ids, kind="stable")
    pos = np.searchsorted(node_ids, elements, sorter=order)
    pos = np.clip(pos, 0, len(order) - 1)
    return order[pos]


def scaled_jacobians(nodes: np.ndarray, elements: np.ndarray) -> np.ndarray:
    """요소별 8 꼭짓점 scaled Jacobian 최소값. elements는 nodes 행 인덱스(0부터)."""
    if len(elements) == 0:
        return np.zeros(0)
    return _corner_dets(nodes, elements).min(axis=1)


def aspect_ratios(nodes: np.ndarray, elements: np.ndarray) -> np.ndarray:
    """요소별 최대 변 / 최소 변. elements는 nodes 행 인덱스(0부터)."""
    if len(elements) == 0:
        return np.zeros(0)
    xyz = np.asarray(nodes, dtype=np.float64)[np.asarray(elements, dtype=np.int64)]
    lens = np.linalg.norm(xyz[:, _EDGES[:, 1]] - xyz[:, _EDGES[:, 0]], axis=-1)
    with np.errstate(divide="ignore", invalid="ignore"):
        return lens.max(axis=1) / lens.min(axis=1)


# ---------------------------------------------------------------- 생성

def _breaks(geo: Geometry) -> np.ndarray:
    half = geo.length_mm / 2.0
    pts = [-half, 0.0, half] + [j.center_x for j in geo.jigs if -half < j.center_x < half]
    pts = sorted(pts)
    out = [pts[0]]
    for p in pts[1:]:
        if p - out[-1] > 1e-12:
            out.append(p)
    return np.array(out)


def _axis(breaks: np.ndarray, target: float) -> np.ndarray:
    parts = []
    for a, b in zip(breaks[:-1], breaks[1:]):
        n = max(1, math.ceil((b - a) / target - 1e-9))
        seg = np.linspace(a, b, n + 1)
        parts.append(seg if not parts else seg[1:])
    return np.concatenate(parts)


def _validate_spec(spec: MeshSpec) -> None:
    for f in ("target_size_x_mm", "target_size_y_mm", "max_size_z_mm", "max_aspect_ratio"):
        v = getattr(spec, f)
        if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"MeshSpec.{f}는 양수여야 한다")
    if spec.min_elements_per_layer < 1:
        raise MatfitError(ErrorCode.INVALID_INPUT, "MeshSpec.min_elements_per_layer ≥ 1")


def _jig_block(cyl: RigidCylinder, ny: int, node_offset: int, n: int, radial_fraction: float
               ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """반원 셸 hexa: (nodes, elements(0-기반 전역 인덱스), outer segments(0-기반)).
    n = 호 분할 수(짝수), radial_fraction = 셸 두께 / 반지름."""
    if n < 2 or n % 2:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"arc_divisions는 2 이상 짝수여야 한다: {n!r}")
    r_out = cyl.radius
    r_in = cyl.radius * (1.0 - radial_fraction)
    sign = 1.0 if cyl.role == "support" else -1.0   # 시편을 향하는 쪽(+z 또는 −z)
    theta = -math.pi / 2 + np.arange(n + 1) * (math.pi / n)
    s, c = np.sin(theta), np.cos(theta)
    s[n // 2], c[n // 2] = 0.0, 1.0                  # 최하·최상점을 정확히
    ys = np.linspace(cyl.y_min, cyl.y_max, ny + 1)
    # 인덱스 (a, r, j): a 호, r 0=안쪽 1=바깥, j y
    na, nr = n + 1, 2

    def nid(a, r, j):
        return node_offset + (j * nr + r) * na + a

    pts = np.empty((ny + 1, nr, na, 3))
    for r, rho in enumerate((r_in, r_out)):
        pts[:, r, :, 0] = cyl.center_x + rho * s
        pts[:, r, :, 2] = cyl.center_z + sign * rho * c
        pts[:, r, :, 1] = ys[:, None]
    nodes = pts.reshape(-1, 3)

    elems, segs = [], []
    for j in range(ny):
        for a in range(n):
            bottom = [nid(a, 0, j), nid(a + 1, 0, j), nid(a + 1, 1, j), nid(a, 1, j)]
            top = [nid(a, 0, j + 1), nid(a + 1, 0, j + 1), nid(a + 1, 1, j + 1), nid(a, 1, j + 1)]
            elems.append(bottom + top)
            segs.append([nid(a, 1, j), nid(a + 1, 1, j), nid(a + 1, 1, j + 1), nid(a, 1, j + 1)])
    elems_a = np.array(elems, dtype=np.int64)
    segs_a = np.array(segs, dtype=np.int64)
    return nodes, elems_a, segs_a


def _fix_orientation(all_nodes: np.ndarray, elems: np.ndarray) -> np.ndarray:
    """음의 Jacobian 요소는 하면·상면을 바꿔 양수로 만든다."""
    det = _corner_dets(all_nodes, elems).mean(axis=1)
    flip = det < 0
    out = elems.copy()
    out[flip] = np.concatenate([elems[flip][:, 4:], elems[flip][:, :4]], axis=1)
    return out


def _fix_segments(all_nodes: np.ndarray, segs: np.ndarray, outward: np.ndarray) -> np.ndarray:
    """세그먼트 법선(오른손)이 outward(K,3)와 같은 방향이 되게 순서를 맞춘다."""
    p = all_nodes[segs]
    nrm = np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1])
    flip = np.einsum("ij,ij->i", nrm, outward) < 0
    out = segs.copy()
    out[flip] = segs[flip][:, ::-1]
    return out


def mesh_hexa(geo: Geometry, spec: MeshSpec) -> MeshResult:
    _validate_spec(spec)
    if geo.blocks:
        return _mesh_hexa_blocks(geo, spec)
    xs = _axis(_breaks(geo), spec.target_size_x_mm)
    ny = max(1, math.ceil(geo.width_mm / spec.target_size_y_mm - 1e-9))
    ys = np.linspace(0.0, geo.width_mm, ny + 1)
    nx = len(xs) - 1
    per_plane = (nx + 1) * (ny + 1)
    gx, gy = np.meshgrid(xs, ys)                      # (ny+1, nx+1), j 행 i 열

    planes_z: list[float] = []

    def new_plane(z: float) -> int:
        planes_z.append(z)
        return len(planes_z) - 1

    def nid(p: int, i: np.ndarray, j: np.ndarray) -> np.ndarray:
        return p * per_plane + j * (nx + 1) + i

    ii, jj = np.meshgrid(np.arange(nx), np.arange(ny))
    ii, jj = ii.ravel(), jj.ravel()

    elems, part_of = [], []
    layer_bottom_faces: list[np.ndarray] = []
    layer_top_faces: list[np.ndarray] = []
    prev_top: int | None = None
    for k, la in enumerate(geo.layers):
        z0, z1 = geo.layer_z[k], geo.layer_z[k + 1]
        nz = max(spec.min_elements_per_layer, math.ceil((z1 - z0) / spec.max_size_z_mm - 1e-9))
        bottom = prev_top if (prev_top is not None and la.bonded_to_below) else new_plane(z0)
        zs = np.linspace(z0, z1, nz + 1)
        pl = [bottom] + [new_plane(float(z)) for z in zs[1:]]
        pl_layer_elems = []
        for a, b in zip(pl[:-1], pl[1:]):
            e = np.stack([nid(a, ii, jj), nid(a, ii + 1, jj), nid(a, ii + 1, jj + 1), nid(a, ii, jj + 1),
                          nid(b, ii, jj), nid(b, ii + 1, jj), nid(b, ii + 1, jj + 1), nid(b, ii, jj + 1)],
                         axis=1)
            pl_layer_elems.append(e)
        first, last = pl_layer_elems[0], pl_layer_elems[-1]
        layer_bottom_faces.append(first[:, [0, 3, 2, 1]])   # 법선 −z
        layer_top_faces.append(last[:, [4, 5, 6, 7]])       # 법선 +z
        le = np.concatenate(pl_layer_elems)
        elems.append(le)
        part_of.append(np.full(len(le), k + 1))
        prev_top = pl[-1]

    spec_nodes = np.empty((len(planes_z) * per_plane, 3))
    for p, z in enumerate(planes_z):
        blk = spec_nodes[p * per_plane:(p + 1) * per_plane]
        blk[:, 0] = gx.ravel()
        blk[:, 1] = gy.ravel()
        blk[:, 2] = z

    node_blocks = [spec_nodes]
    offset = len(spec_nodes)
    jig_surf: list[np.ndarray] = []
    jig_node_idx: list[np.ndarray] = []
    for m, cyl in enumerate(geo.jigs):
        jn, je, js = _jig_block(cyl, _jig_ny(cyl, ny, geo, spec), offset, geo.jig.arc_divisions,
                                geo.jig.radial_thickness_fraction)
        node_blocks.append(jn)
        elems.append(je)
        part_of.append(np.full(len(je), 101 + m))
        jig_surf.append(js)
        jig_node_idx.append(np.arange(offset, offset + len(jn)))
        offset += len(jn)

    nodes = np.concatenate(node_blocks)
    elements_idx = _fix_orientation(nodes, np.concatenate(elems))
    part_ids = np.concatenate(part_of)

    # 지그 외곽면 세그먼트: 바깥 법선 = 원통 축에서 멀어지는 방향
    for m, cyl in enumerate(geo.jigs):
        cen = nodes[jig_surf[m]].mean(axis=1)
        outward = cen - np.array([cyl.center_x, 0.0, cyl.center_z])
        outward[:, 1] = 0.0
        jig_surf[m] = _fix_segments(nodes, jig_surf[m], outward)

    parts = [PartInfo(k + 1, la.name, "layer", la.material, None) for k, la in enumerate(geo.layers)]
    parts += [PartInfo(101 + m, cyl.name, "jig", None, cyl.name) for m, cyl in enumerate(geo.jigs)]

    seg_sets = [SegmentSet(1, "specimen_top", layer_top_faces[-1] + 1),
                SegmentSet(2, "specimen_bottom", layer_bottom_faces[0] + 1)]
    seg_sets += [SegmentSet(11 + m, f"{cyl.name}_surface", jig_surf[m] + 1)
                 for m, cyl in enumerate(geo.jigs)]
    sid = 51
    for k in range(1, len(geo.layers)):
        if not geo.layers[k].bonded_to_below:
            lo, up = geo.layers[k - 1].name, geo.layers[k].name
            seg_sets.append(SegmentSet(sid, f"interface_{lo}_{up}_lower", layer_top_faces[k - 1] + 1))
            seg_sets.append(SegmentSet(sid + 1, f"interface_{lo}_{up}_upper", layer_bottom_faces[k] + 1))
            sid += 2
    node_sets = [NodeSet(101 + m, f"{cyl.name}_nodes", jig_node_idx[m] + 1)
                 for m, cyl in enumerate(geo.jigs)]

    sj = scaled_jacobians(nodes, elements_idx)
    draft = MeshResult(
        nodes=nodes,
        node_ids=np.arange(1, len(nodes) + 1),
        elements=elements_idx + 1,
        element_ids=np.arange(1, len(elements_idx) + 1),
        element_part_ids=part_ids,
        parts=tuple(parts),
        segment_sets=tuple(seg_sets),
        node_sets=tuple(node_sets),
        quality=MeshQuality(len(nodes), len(elements_idx), float(sj.min()), 0.0),
        checks=(),
    )
    ar = aspect_ratios(nodes, elements_idx)[_deformable_mask(draft, geo)]
    draft = dataclasses.replace(draft, quality=dataclasses.replace(
        draft.quality, max_aspect_ratio=float(ar.max()) if len(ar) else 0.0))
    return dataclasses.replace(draft, checks=check_mesh(draft, geo, spec))


# ---------------------------------------------------------------- 다단 블록 메쉬 (단계 16 §4)

TIED_SET_BASE = 301          # 블록 TIED 세그먼트 세트: 블록 k(≥1)마다 slave 301+2(k−1), master 302+2(k−1)
_SLIVER_FRACTION = 0.5       # 이웃 블록 엣지 선은 모든 새 구간이 0.5 × target 이상일 때만 넣는다
MIN_INPLANE_FRACTION = 0.1   # min_inplane_size: 시편 x·y 요소 폭 ≥ 0.1 × target
_FACE_TOL = 1e-9


def _block_axis(lo: float, hi: float, mandatory, candidates, target: float) -> np.ndarray:  # noqa: ANN001
    """블록 한 축의 절점선: [lo, hi] + 안쪽의 필수 선(전부) + 이웃 블록 엣지 중 조각을 만들지 않는 것."""
    pts = sorted([lo, hi] + [float(p) for p in mandatory if lo < p < hi])
    br = [pts[0]]
    for p in pts[1:]:
        if p - br[-1] > 1e-12:
            br.append(p)
    for e in sorted({float(c) for c in candidates if lo < c < hi}):
        pos = bisect.bisect_left(br, e)
        left, right = br[pos - 1], br[pos]
        if e - left <= 1e-12 or right - e <= 1e-12:
            continue                                   # 이미 있는 선(공유 격자선)
        need = _SLIVER_FRACTION * target - 1e-9
        if e - left >= need and right - e >= need:
            br.insert(pos, e)
    return _axis(np.array(br), target)


def _solid(bg: BlockGeom) -> Solid:
    return Solid(bg.x0, bg.x1, bg.y0, bg.y1, tuple(bg.layer_z), tuple(bg.part_ids))


def molded_close_edges(blocks: Sequence[tuple[str, int, int, Solid]], plane: tuple[float, float], max_aspect: float,
                       axes: tuple[str, str]) -> str:
    """요소가 얇아 검사에 실패했을 때: 오버몰드 묶음마다 엣지·층 경계가 아주 가까운 두 블록을 찾은 안내(없으면 ""). `blocks` =
    (이름, 인덱스, 몰딩 인덱스, 격자용 블록), `plane` = 평면 요소 크기. `max_aspect` = inf면 평면 폭 기준만 본다."""
    thin = max(plane) / max_aspect
    for m in sorted({mold for _n, _k, mold, _s in blocks if mold >= 0}):
        group = [(name, s) for name, k, mold, s in blocks if m in (k, mold)]
        text = close_edges(group, (max(thin, MIN_INPLANE_FRACTION * plane[0]), max(thin, MIN_INPLANE_FRACTION * plane[1]),
                                   thin), axes, max_aspect)
        if text:
            return text
    return ""


def _face_rects(nodes: np.ndarray, faces: np.ndarray) -> tuple[np.ndarray, ...]:
    p = nodes[faces]
    return p[:, :, 0].min(axis=1), p[:, :, 0].max(axis=1), p[:, :, 1].min(axis=1), p[:, :, 1].max(axis=1)


def _covered(nodes: np.ndarray, faces: np.ndarray, blocks: list[BlockGeom]) -> np.ndarray:
    """면 사각형이 블록 평면 하나 안에 모두 들어가는가(덮인 면)."""
    x0, x1, y0, y1 = _face_rects(nodes, faces)
    out = np.zeros(len(faces), dtype=bool)
    for b in blocks:
        out |= ((x0 >= b.x0 - _FACE_TOL) & (x1 <= b.x1 + _FACE_TOL)
                & (y0 >= b.y0 - _FACE_TOL) & (y1 <= b.y1 + _FACE_TOL))
    return out


def _overlaps(nodes: np.ndarray, faces: np.ndarray, b: BlockGeom) -> np.ndarray:
    """면 사각형이 블록 평면과 양의 면적으로 겹치는가."""
    x0, x1, y0, y1 = _face_rects(nodes, faces)
    return ((np.minimum(x1, b.x1) - np.maximum(x0, b.x0) > _FACE_TOL)
            & (np.minimum(y1, b.y1) - np.maximum(y0, b.y0) > _FACE_TOL))


def _oriented(nodes: np.ndarray, faces: np.ndarray, normal: tuple[float, float, float]) -> np.ndarray:
    if not len(faces):
        return faces.reshape(-1, 4)
    return _fix_segments(nodes, faces, np.tile(np.array(normal, dtype=float), (len(faces), 1)))


def _mesh_hexa_blocks(geo: Geometry, spec: MeshSpec) -> MeshResult:
    """블록마다 따로 격자를 만들고(블록 사이 절점 공유 없음) TIED 세트로 잇는다(계약 stage16 §4).
    오버몰드는 몰딩과 그 안의 블록을 격자 하나로 만든다(계약 stage34 §3).
    볼 배열(블록 0번)은 볼마다 요소 하나를 만들고, 볼의 절점을 slave로 위 블록 밑면에 묶는다(계약 ball-array §3)."""
    tx, ty = spec.target_size_x_mm, spec.target_size_y_mm
    must_x = [0.0] + [j.center_x for j in geo.jigs]
    rear = geo.orientation == "rear"
    elems: list[np.ndarray] = []
    part_of: list[np.ndarray] = []
    node_blocks: list[np.ndarray] = []
    bottoms: list[np.ndarray] = []      # 블록 밑면(첫 층 첫 요소층 하면, 법선 −z)
    tops: list[np.ndarray] = []         # 블록 윗면(끝 층 끝 요소층 상면, 법선 +z)
    sides: list[list[tuple[np.ndarray, tuple[float, float, float]]]] = []
    iface_sets: list[tuple[str, str, np.ndarray, np.ndarray]] = []
    offset = 0
    balls = geo.blocks[0].balls
    ny_ref = 1 if balls is None else max(1, math.ceil(geo.width_mm / ty - 1e-9))
    for bg in geo.blocks:
        if bg.mold >= 0:                # 몰딩 안 블록: 몰딩 차례에 함께 만든다
            bottoms.append(np.zeros((0, 4), dtype=np.int64))
            tops.append(np.zeros((0, 4), dtype=np.int64))
            sides.append([])
            continue
        if bg.balls is not None:
            bm = ball_mesh(bg.balls, bg.layer_z[0], bg.layer_z[-1])
            elems.append(bm.elements + offset)
            part_of.append(np.full(len(bm.elements), bg.part_ids[0]))
            node_blocks.append(bm.points)
            bottoms.append(bm.faces_low + offset)
            tops.append(bm.faces_high + offset)
            sides.append([(f + offset, (nx_, ny_, 0.0)) for f, (nx_, ny_) in bm.sides])
            offset += len(bm.points)
            continue
        inner = [c for c in geo.blocks if c.mold == bg.index]
        nbrs = [c for c in geo.blocks if c.on_block == bg.index or c.index == bg.on_block]
        xs = _block_axis(bg.x0, bg.x1, must_x + [e for c in inner for e in (c.x0, c.x1)],
                         [e for c in nbrs for e in (c.x0, c.x1)], tx)
        ys = _block_axis(bg.y0, bg.y1, [e for c in inner for e in (c.y0, c.y1)],
                         [e for c in nbrs for e in (c.y0, c.y1)], ty)
        if inner:
            mm = molded_mesh(xs, ys, _solid(bg), [_solid(c) for c in inner], spec.max_size_z_mm,
                             spec.min_elements_per_layer)
            for pid in sorted({p for b in (bg, *inner) for p in b.part_ids}):
                le = mm.elements[mm.keys == pid] + offset
                elems.append(le)
                part_of.append(np.full(len(le), pid))
            node_blocks.append(mm.points)
            bottoms.append(mm.faces_low + offset)
            tops.append(mm.faces_high + offset)
            sides.append([(f + offset, (nx_, ny_, 0.0)) for f, (nx_, ny_) in mm.sides])
            offset += len(mm.points)
            continue
        nx, ny = len(xs) - 1, len(ys) - 1
        if bg.index == 0:
            ny_ref = ny
        per_plane = (nx + 1) * (ny + 1)
        gx, gy = np.meshgrid(xs, ys)
        planes_z: list[float] = []

        def new_plane(z: float) -> int:
            planes_z.append(z)
            return len(planes_z) - 1

        def nid(p: int, i: np.ndarray, j: np.ndarray, _o=offset, _pp=per_plane, _nx=nx) -> np.ndarray:
            return _o + p * _pp + j * (_nx + 1) + i

        ii, jj = np.meshgrid(np.arange(nx), np.arange(ny))
        ii, jj = ii.ravel(), jj.ravel()
        layer_bottom: list[np.ndarray] = []
        layer_top: list[np.ndarray] = []
        blk_sides: list[tuple[np.ndarray, tuple[float, float, float]]] = []
        prev_top: int | None = None
        for k, la in enumerate(bg.layers):
            z0, z1 = bg.layer_z[k], bg.layer_z[k + 1]
            nz = max(spec.min_elements_per_layer, math.ceil((z1 - z0) / spec.max_size_z_mm - 1e-9))
            bottom = prev_top if (prev_top is not None and k > 0 and la.bonded_to_below) else new_plane(z0)
            zs = np.linspace(z0, z1, nz + 1)
            pl = [bottom] + [new_plane(float(z)) for z in zs[1:]]
            sub = []
            for a, b in zip(pl[:-1], pl[1:]):
                e = np.stack([nid(a, ii, jj), nid(a, ii + 1, jj), nid(a, ii + 1, jj + 1), nid(a, ii, jj + 1),
                              nid(b, ii, jj), nid(b, ii + 1, jj), nid(b, ii + 1, jj + 1), nid(b, ii, jj + 1)],
                             axis=1)
                sub.append(e)
                blk_sides += [(e[ii == 0][:, [0, 4, 7, 3]], (-1.0, 0.0, 0.0)),
                              (e[ii == nx - 1][:, [1, 2, 6, 5]], (1.0, 0.0, 0.0)),
                              (e[jj == 0][:, [0, 1, 5, 4]], (0.0, -1.0, 0.0)),
                              (e[jj == ny - 1][:, [3, 7, 6, 2]], (0.0, 1.0, 0.0))]
            layer_bottom.append(sub[0][:, [0, 3, 2, 1]])
            layer_top.append(sub[-1][:, [4, 5, 6, 7]])
            le = np.concatenate(sub)
            elems.append(le)
            part_of.append(np.full(len(le), bg.part_ids[k]))
            prev_top = pl[-1]
        for k in range(1, len(bg.layers)):
            if not bg.layers[k].bonded_to_below:
                iface_sets.append((bg.layers[k - 1].name, bg.layers[k].name, layer_top[k - 1], layer_bottom[k]))
        blk = np.empty((len(planes_z) * per_plane, 3))
        for p, z in enumerate(planes_z):
            v = blk[p * per_plane:(p + 1) * per_plane]
            v[:, 0] = gx.ravel()
            v[:, 1] = gy.ravel()
            v[:, 2] = z
        node_blocks.append(blk)
        bottoms.append(layer_bottom[0])
        tops.append(layer_top[-1])
        sides.append(blk_sides)
        offset += len(blk)

    jig_surf: list[np.ndarray] = []
    jig_node_idx: list[np.ndarray] = []
    for m, cyl in enumerate(geo.jigs):
        jig_ny, arc = _jig_ny(cyl, ny_ref, geo, spec), geo.jig.arc_divisions
        if touches_balls(geo, cyl):
            jig_ny, arc = _ball_jig_divisions(cyl, balls.side_mm, jig_ny, arc)  # type: ignore[union-attr]
        jn, je, js = _jig_block(cyl, jig_ny, offset, arc, geo.jig.radial_thickness_fraction)
        node_blocks.append(jn)
        elems.append(je)
        part_of.append(np.full(len(je), 101 + m))
        jig_surf.append(js)
        jig_node_idx.append(np.arange(offset, offset + len(jn)))
        offset += len(jn)

    nodes = np.concatenate(node_blocks)
    elements_idx = _fix_orientation(nodes, np.concatenate(elems))
    part_ids = np.concatenate(part_of)
    for m, cyl in enumerate(geo.jigs):
        cen = nodes[jig_surf[m]].mean(axis=1)
        outward = cen - np.array([cyl.center_x, 0.0, cyl.center_z])
        outward[:, 1] = 0.0
        jig_surf[m] = _fix_segments(nodes, jig_surf[m], outward)

    layer_info = {pid: la for bg in geo.blocks for pid, la in zip(bg.part_ids, bg.layers)}
    parts = [PartInfo(pid, layer_info[pid].name, "layer", layer_info[pid].material, None)
             for pid in sorted(layer_info)]
    parts += [PartInfo(101 + m, cyl.name, "jig", None, cyl.name) for m, cyl in enumerate(geo.jigs)]

    # 접촉 면: 전면은 드러난 윗면(위에 놓인 블록 평면 제외) + 블록 1이 아닌 블록의 옆면 / 블록 1 밑면.
    # 후면은 위아래를 바꾼다(위 블록이 아래로 매달린다).
    # 드러난 면 법선: 전면 +z(윗면), 후면 −z(밑면)
    exposed_faces, contact_side = (bottoms, -1.0) if rear else (tops, 1.0)
    exposed: list[np.ndarray] = []
    for bg in geo.blocks:
        if bg.balls is not None:           # 볼 윗면은 위 블록에 묶인다
            continue
        children = [c for c in geo.blocks if c.on_block == bg.index and c.index > 0]
        f = exposed_faces[bg.index]
        if children:
            f = f[~_covered(nodes, f, children)]
        exposed.append(_oriented(nodes, f, (0.0, 0.0, contact_side)))
    for bg in geo.blocks[1:]:
        exposed += [_oriented(nodes, f, n) for f, n in sides[bg.index] if len(f)]
    exposed_set = np.concatenate(exposed)
    flat_set = _oriented(nodes, tops[0] if rear else bottoms[0], (0.0, 0.0, -contact_side))
    if balls is not None:                  # 볼 바닥·옆면 + 볼 사이로 보이는 위 블록 밑면
        flat_set = np.concatenate([flat_set, *(_oriented(nodes, f, n) for f, n in sides[0]),
                                   *(_oriented(nodes, (tops if rear else bottoms)[c.index], (0.0, 0.0, -contact_side))
                                     for c in geo.blocks[1:] if c.on_block == 0 and c.mold < 0)])
    top_set, bottom_set = (flat_set, exposed_set) if rear else (exposed_set, flat_set)
    seg_sets = [SegmentSet(1, "specimen_top", top_set + 1), SegmentSet(2, "specimen_bottom", bottom_set + 1)]
    seg_sets += [SegmentSet(11 + m, f"{cyl.name}_surface", jig_surf[m] + 1)
                 for m, cyl in enumerate(geo.jigs)]
    sid = 51
    for lo, upn, lower, upper in iface_sets:
        seg_sets.append(SegmentSet(sid, f"interface_{lo}_{upn}_lower", lower + 1))
        seg_sets.append(SegmentSet(sid + 1, f"interface_{lo}_{upn}_upper", upper + 1))
        sid += 2
    # TIED: slave = 위 블록의 놓이는 쪽 면, master = 놓이는 블록의 맞닿는 면 중 위 블록 평면과 겹치는 면
    for n, c in enumerate(geo.blocks[1:]):
        if c.mold >= 0:              # 몰딩 안 블록의 밑면은 몰딩 slave 면에 들어 있다
            continue
        par = geo.blocks[c.on_block]
        if rear:     # 매달린 블록의 윗면(+z) ↔ 놓이는 블록 밑면(−z)
            slave, master, sn = tops[c.index], bottoms[par.index], 1.0
        else:        # 위 블록 밑면(−z) ↔ 놓이는 블록 윗면(+z)
            slave, master, sn = bottoms[c.index], tops[par.index], -1.0
        master = master[_overlaps(nodes, master, c)]
        if par.balls is not None:    # 볼은 위 블록 요소보다 작을 수 있어, 볼 절점을 위 블록 면에 묶는다(slave ↔ master)
            slave, master, sn = master, slave, -sn
        seg_sets.append(SegmentSet(TIED_SET_BASE + 2 * n, f"tied_{c.name}_slave",
                                   _oriented(nodes, slave, (0.0, 0.0, sn)) + 1))
        seg_sets.append(SegmentSet(TIED_SET_BASE + 2 * n + 1, f"tied_{c.name}_master",
                                   _oriented(nodes, master, (0.0, 0.0, -sn)) + 1))
    node_sets = [NodeSet(101 + m, f"{cyl.name}_nodes", jig_node_idx[m] + 1)
                 for m, cyl in enumerate(geo.jigs)]

    sj = scaled_jacobians(nodes, elements_idx)
    draft = MeshResult(
        nodes=nodes,
        node_ids=np.arange(1, len(nodes) + 1),
        elements=elements_idx + 1,
        element_ids=np.arange(1, len(elements_idx) + 1),
        element_part_ids=part_ids,
        parts=tuple(parts),
        segment_sets=tuple(seg_sets),
        node_sets=tuple(node_sets),
        quality=MeshQuality(len(nodes), len(elements_idx), float(sj.min()), 0.0),
        checks=(),
    )
    ar = aspect_ratios(nodes, elements_idx)[_deformable_mask(draft, geo)]
    draft = dataclasses.replace(draft, quality=dataclasses.replace(
        draft.quality, max_aspect_ratio=float(ar.max()) if len(ar) else 0.0))
    return dataclasses.replace(draft, checks=check_mesh(draft, geo, spec))


def _jig_elastic(cyl: RigidCylinder, geo: Geometry) -> bool:
    return cyl.material != "rigid" or (cyl.name == "impactor" and geo.jig.kind == "compact_impact")


def _jig_ny(cyl: RigidCylinder, ny: int, geo: Geometry, spec: MeshSpec) -> int:
    """지그 축(y) 분할 수. 강체는 시편과 같게(예전과 동일). 탄성 지그는 작은 R에서도 종횡비가 한도의 절반 이하가
    되도록 늘린다(호 길이 πR/n·셸 두께 f·R 중 작은 값 기준)."""
    if cyl.material == "rigid":
        return ny
    n, f = geo.jig.arc_divisions, geo.jig.radial_thickness_fraction
    small = cyl.radius * min(math.pi / n, f)
    dy_max = 0.5 * spec.max_aspect_ratio * small
    return max(ny, math.ceil((cyl.y_max - cyl.y_min) / dy_max - 1e-9))


def touches_balls(geo: Geometry, cyl: RigidCylinder) -> bool:
    """이 지그가 볼 쪽 면에 닿는가: 전면은 받침, 후면은 압자."""
    return bool(geo.blocks) and geo.blocks[0].balls is not None and (cyl.role == "punch") == (geo.orientation == "rear")


BALL_ARC_MAX = 128          # 볼에 닿는 지그의 반원 분할 수 한도


def _ball_jig_divisions(cyl: RigidCylinder, side: float, ny: int, arc: int) -> tuple[int, int]:
    """볼에 닿는 지그의 (축 방향, 호) 분할 수. 축 방향 절점은 볼마다 한 줄 이상 걸리게 볼 변 이하로, 호는 볼 변의 절반 이하로 나눈다.
    성기면 절점이 볼 사이에만 놓여 접촉을 놓치거나, 평평한 토막 모서리를 볼이 넘을 때 하중이 튄다."""
    n = math.ceil(math.pi * cyl.radius / (side / 2.0) - 1e-9)
    return (max(ny, math.ceil((cyl.y_max - cyl.y_min) / side - 1e-9)),
            max(arc, min(BALL_ARC_MAX, n + n % 2)))


def _deformable_mask(mesh: MeshResult, geo: Geometry) -> np.ndarray:
    """종횡비를 볼 요소: 시편 층과 탄성 지그(steel·aluminum, 탄성 임팩터 가능성이 있는 소형 충격 임팩터).
    *MAT_RIGID 지그는 요소 모양이 해에 영향이 없고 작은 R(예: 0.05 mm)에서 종횡비가 커질 수밖에 없어 뺀다."""
    elastic = {j.name for j in geo.jigs if _jig_elastic(j, geo)}
    keep = {p.part_id for p in mesh.parts if p.role == "layer" or p.jig_name in elastic}
    return np.isin(mesh.element_part_ids, list(keep))


# ---------------------------------------------------------------- 검사

def _res(name: str, passed: bool, value: float | None, limit: str, detail: str = "") -> CheckResult:
    return CheckResult(name, bool(passed), None if value is None else float(value), limit, detail)


def _node_index(mesh: MeshResult) -> tuple[dict[int, int], bool]:
    ids = mesh.node_ids.tolist()
    return {nid: i for i, nid in enumerate(ids)}, len(set(ids)) == len(ids)


def _part_nodes(mesh: MeshResult, part_ids: set[int], idx: dict[int, int]) -> np.ndarray:
    mask = np.isin(mesh.element_part_ids, list(part_ids))
    ids = np.unique(mesh.elements[mask])
    return np.array([idx[i] for i in ids.tolist() if i in idx], dtype=np.int64)


def check_mesh(mesh: MeshResult, geo: Geometry, spec: MeshSpec) -> tuple[CheckResult, ...]:
    gap_tol = float(geo.jig.gap_tolerance_mm)
    pen_tol = float(geo.jig.penetration_tolerance_mm)
    sym_tol = float(geo.jig.symmetry_tolerance_mm)
    target_gap = float(geo.jig.initial_gap_mm)
    out: list[CheckResult] = []
    out.append(_res("unit_system", spec.unit_system == REQUIRED_UNIT_SYSTEM, None,
                    REQUIRED_UNIT_SYSTEM, f"unit_system={spec.unit_system}"))

    idx, nodes_unique = _node_index(mesh)
    elem_unique = len(np.unique(mesh.element_ids)) == len(mesh.element_ids)
    missing = int(np.count_nonzero(~np.isin(mesh.elements, mesh.node_ids)))
    ids_ok = nodes_unique and elem_unique and missing == 0
    out.append(_res("unique_ids", ids_ok, float(missing), "중복 0, 미존재 참조 0",
                    f"nodes_unique={nodes_unique} elements_unique={elem_unique} missing_refs={missing}"))

    nodes = mesh.nodes
    if missing == 0 and len(mesh.elements):
        eidx = _index_elements(nodes, mesh.elements, mesh.node_ids)
        sj = scaled_jacobians(nodes, eidx)
        ar = aspect_ratios(nodes, eidx)[_deformable_mask(mesh, geo)]
        min_sj, max_ar = float(sj.min()), (float(ar.max()) if len(ar) else 0.0)
        n_bad = int(np.count_nonzero(~(sj > spec.min_scaled_jacobian)))
    else:
        min_sj, max_ar, n_bad = float("nan"), float("nan"), -1
    out.append(_res("jacobian_positive", n_bad == 0, min_sj, f"> {spec.min_scaled_jacobian}",
                    f"bad_elements={n_bad}"))
    ar_ok = math.isfinite(max_ar) and max_ar <= spec.max_aspect_ratio * (1.0 + _AR_REL_TOL)
    close = "" if ar_ok else molded_close_edges(
        [(b.name, b.index, b.mold, _solid(b)) for b in geo.blocks], (spec.target_size_x_mm, spec.target_size_y_mm),
        spec.max_aspect_ratio, ("x", "y"))
    out.append(_res("aspect_ratio", ar_ok, max_ar, f"<= {spec.max_aspect_ratio}", close))

    layer_parts = [p for p in mesh.parts if p.role == "layer"]
    layer_parts.sort(key=lambda p: p.part_id)
    # 접합 경계 절점 공유
    bad_if = []
    if geo.blocks:              # 블록 안 접합 층끼리만(블록 사이는 TIED)
        bad_if = _block_bonded_mismatch(mesh, geo, idx)
    else:
        for k in range(1, len(geo.layers)):
            if not geo.layers[k].bonded_to_below or k >= len(layer_parts):
                continue
            lo = layer_parts[k - 1].part_id
            up = layer_parts[k].part_id
            lo_top = set(_plane_ids(mesh, lo, geo.layer_z[k], idx))
            up_bot = set(_plane_ids(mesh, up, geo.layer_z[k], idx))
            if not lo_top or lo_top != up_bot:
                bad_if.append(f"{geo.layers[k - 1].name}/{geo.layers[k].name}")
    out.append(_res("shared_interface_nodes", not bad_if, float(len(bad_if)), "접합 경계 절점 집합 일치",
                    ",".join(bad_if)))

    spec_idx = _part_nodes(mesh, {p.part_id for p in layer_parts}, idx)
    sp = nodes[spec_idx] if len(spec_idx) else np.zeros((0, 3))
    jig_parts = {p.jig_name: p.part_id for p in mesh.parts if p.role == "jig"}
    jig_pts = {name: nodes[_part_nodes(mesh, {pid}, idx)] for name, pid in jig_parts.items()}

    # span 대칭
    def cx(name: str) -> float | None:
        pts = jig_pts.get(name)
        return None if pts is None or not len(pts) else float(pts[:, 0].mean())

    sym_err: list[float] = []
    msgs = []
    sl, sr = cx("support_left"), cx("support_right")
    if sl is None or sr is None:
        msgs.append("지지 지그 없음")
        sym_err.append(math.inf)
    else:
        sym_err.append(abs(sl + sr - 2.0 * geo.span_offset_mm))      # 지그는 스팬 이동 중심 기준 대칭
    if len(sp):
        sym_err.append(abs(sp[:, 0].min() + sp[:, 0].max()) / 2.0)
    for name in ("punch", "impactor"):
        v = cx(name)
        if v is not None:
            sym_err.append(abs(v - geo.span_offset_mm))
    pl, pr = cx("punch_left"), cx("punch_right")
    if pl is not None or pr is not None:
        sym_err.append(math.inf if pl is None or pr is None else abs(pl + pr - 2.0 * geo.span_offset_mm))
    worst = max(sym_err) if sym_err else math.inf
    out.append(_res("span_symmetry", worst <= sym_tol, worst, f"<= {sym_tol}", ";".join(msgs)))

    # span 중앙 gap
    gaps, gap_msgs = [], []
    top_z = sp[:, 2].max() if len(sp) else math.nan
    if geo.blocks:              # 블록 경로(보완 12-14): 원호와 시편 윗면 절점의 실제 최소 연직 간격
        block_gaps, block_msgs = (_block_arc_gaps(mesh, geo, idx, jig_pts, target_gap) if geo.blocks[0].balls is None else
                                  _face_arc_gaps(mesh, geo, idx, target_gap, "punch"))
        gaps.extend(block_gaps)
        gap_msgs.extend(block_msgs)
    for cyl in () if geo.blocks else geo.jigs:
        if cyl.role != "punch":
            continue
        pts = jig_pts.get(cyl.name)
        if pts is None or not len(pts):
            gaps.append(math.inf)
            gap_msgs.append(f"{cyl.name}: 절점 없음")
            continue
        low = pts[np.argmin(pts[:, 2])]
        near = sp[np.abs(sp[:, 0] - low[0]) <= _X_MATCH_TOL] if len(sp) else sp
        if not len(near):
            gaps.append(math.inf)
            gap_msgs.append(f"{cyl.name}: x={low[0]:.6g}에 시편 절점 없음")
            continue
        g = float(low[2] - near[:, 2].max())
        gaps.append(abs(g - target_gap))
        gap_msgs.append(f"{cyl.name}: gap={g:.6g}")
    worst_gap = max(gaps) if gaps else math.inf
    out.append(_res("mid_span_gap", worst_gap <= gap_tol, worst_gap,
                    f"|gap - {target_gap}| <= {gap_tol}", ";".join(gap_msgs)))
    if geo.blocks and geo.blocks[0].balls is not None:      # 볼 배열: 받침이 볼(또는 기판 밑면)에 틈·관통 없이 닿는가
        s_gaps, s_msgs = _face_arc_gaps(mesh, geo, idx, 0.0, "support")
        worst_s = max(s_gaps, default=math.inf)
        out.append(_res("support_gap", worst_s <= gap_tol, worst_s, f"|gap| <= {gap_tol}", ";".join(s_msgs)))

    # 초기 관통
    pen_msgs = []
    min_margin = math.inf
    for cyl in geo.jigs:
        if not len(sp):
            break
        in_y = (sp[:, 1] >= cyl.y_min - pen_tol) & (sp[:, 1] <= cyl.y_max + pen_tol)
        d = np.hypot(sp[in_y, 0] - cyl.center_x, sp[in_y, 2] - cyl.center_z)
        if len(d):
            margin = float(d.min() - cyl.radius)
            min_margin = min(min_margin, margin)
            if margin < -pen_tol:
                pen_msgs.append(f"{cyl.name}: 시편 절점 축 거리 부족 {margin:.3g}")
    if len(sp) and geo.blocks:  # 블록별 상자: 지그 절점이 어느 블록 상자 내부에 있으면 실패
        for bg in geo.blocks:
            bidx = _part_nodes(mesh, set(bg.part_ids), idx)
            if not len(bidx):
                pen_msgs.append(f"블록 {bg.name}: 절점 없음")
                continue
            bp = nodes[bidx]
            x0, x1 = bp[:, 0].min(), bp[:, 0].max()
            y0, y1 = bp[:, 1].min(), bp[:, 1].max()
            z0, z1 = bp[:, 2].min(), bp[:, 2].max()
            for name, pts in jig_pts.items():
                inside = ((pts[:, 2] > z0 + pen_tol) & (pts[:, 2] < z1 - pen_tol)
                          & (pts[:, 0] > x0) & (pts[:, 0] < x1) & (pts[:, 1] >= y0) & (pts[:, 1] <= y1))
                if bg.balls is not None:                       # 볼 사이 빈 곳에는 지그가 들어갈 수 있다
                    inside &= bg.balls.inside(pts[:, :2], pen_tol)
                if inside.any():
                    pen_msgs.append(f"{name}: 블록 {bg.name} 내부 지그 절점 {int(inside.sum())}개")
    elif len(sp):
        x0, x1 = sp[:, 0].min(), sp[:, 0].max()
        y0, y1 = sp[:, 1].min(), sp[:, 1].max()
        z0, z1 = sp[:, 2].min(), sp[:, 2].max()
        for name, pts in jig_pts.items():
            inside = ((pts[:, 2] > z0 + pen_tol) & (pts[:, 2] < z1 - pen_tol)
                      & (pts[:, 0] > x0) & (pts[:, 0] < x1) & (pts[:, 1] >= y0) & (pts[:, 1] <= y1))
            if inside.any():
                pen_msgs.append(f"{name}: 시편 내부 지그 절점 {int(inside.sum())}개")
    else:
        pen_msgs.append("시편 절점 없음")
    out.append(_res("initial_penetration", not pen_msgs,
                    None if not math.isfinite(min_margin) else min_margin,
                    f">= -{pen_tol}", ";".join(pen_msgs)))

    # 접촉 세트
    sets = {s.name: s for s in mesh.segment_sets}
    need = ["specimen_top", "specimen_bottom"] + [f"{c.name}_surface" for c in geo.jigs]
    need += [f"tied_{b.name}_{r}" for b in geo.blocks[1:] if b.mold < 0 for r in ("slave", "master")]
    empty = [n for n in need if n not in sets or len(sets[n].segments) == 0]
    out.append(_res("contact_sets", not empty, float(len(empty)), "필수 세트 비어 있지 않음",
                    ",".join(empty)))
    if geo.blocks:              # 블록 경로에만 있는 항목(블록 없는 결과 목록은 그대로)
        out.append(_check_tied(mesh, geo, idx, sets))
        out.append(_check_inplane(mesh, geo, spec, idx, hint=molded_close_edges(
            [(b.name, b.index, b.mold, _solid(b)) for b in geo.blocks], (spec.target_size_x_mm, spec.target_size_y_mm),
            math.inf, ("x", "y")) or _INPLANE_HINT, skip=ball_parts(geo.blocks)))
    return tuple(out)


def _block_arc_gaps(mesh: MeshResult, geo: Geometry, idx: dict[int, int], jig_pts: dict[str | None, np.ndarray],
                    target_gap: float) -> tuple[list[float], list[str]]:
    """블록 경로 mid_span_gap(계약 stage16 §5 보완 12-14): 가압 원통마다 시편 윗면(`specimen_top`) 절점의
    연직 간격 zc − √(R² − (x_n − x)²) − z_n의 최솟값. 원통 x·zc는 메쉬의 최저 지그 절점(x, zc − R)에서 읽는다.
    |x_n − x| = R인 절점(원호 끝, 간격 = zc − z_n)도 넣는다: 형상의 닫힌 구간 규칙(d_b = R인 블록)과 맞춘다."""
    gaps: list[float] = []
    msgs: list[str] = []
    top = next((s for s in mesh.segment_sets if s.name == "specimen_top"), None)
    rows = [] if top is None else [idx[i] for i in np.unique(top.segments).tolist() if i in idx]
    tp = mesh.nodes[rows] if rows else np.zeros((0, 3))
    for cyl in geo.jigs:
        if cyl.role != "punch":
            continue
        pts = jig_pts.get(cyl.name)
        if pts is None or not len(pts):
            gaps.append(math.inf)
            msgs.append(f"{cyl.name}: 절점 없음")
            continue
        low = pts[np.argmin(pts[:, 2])]
        r = float(cyl.radius)
        x, zc = float(low[0]), float(low[2]) + r
        dx = tp[:, 0] - x
        near = tp[np.abs(dx) <= r + _X_MATCH_TOL]
        if not len(near):
            gaps.append(math.inf)
            msgs.append(f"{cyl.name}: x={x:.6g} ± R {r:.6g}에 시편 윗면 절점 없음")
            continue
        arc = np.sqrt(np.maximum(0.0, r * r - (near[:, 0] - x) ** 2))
        g = float((zc - arc - near[:, 2]).min())
        gaps.append(abs(g - target_gap))
        msgs.append(f"{cyl.name}: gap={g:.6g}")
    return gaps, msgs


def _face_arc_gaps(mesh: MeshResult, geo: Geometry, idx: dict[int, int], target_gap: float, role: str
                   ) -> tuple[list[float], list[str]]:
    """볼 배열 모델에서 지그(`role` = punch·support)마다 원호와 마주 보는 면의 가장 작은 연직 간격. 볼 면은 절점보다 넓으므로
    면의 x 범위까지 거리로 잰다."""
    gaps: list[float] = []
    msgs: list[str] = []
    side = 1.0 if role == "punch" else -1.0            # 압자는 윗면(+z), 받침은 밑면(−z)을 본다
    found = next((s for s in mesh.segment_sets if s.name == ("specimen_top" if role == "punch" else "specimen_bottom")), None)
    faces = np.zeros((0, 4, 3)) if found is None or not len(found.segments) else \
        mesh.nodes[_index_elements(mesh.nodes, found.segments, mesh.node_ids)]
    for cyl in (c for c in geo.jigs if c.role == role):
        on = (faces[:, :, 1].max(axis=1) >= cyl.y_min) & (faces[:, :, 1].min(axis=1) <= cyl.y_max)
        lo, hi = faces[on, :, 0].min(axis=1), faces[on, :, 0].max(axis=1)
        d = np.maximum(np.maximum(lo - cyl.center_x, cyl.center_x - hi), 0.0)
        near = d < cyl.radius
        if not near.any():
            gaps.append(math.inf)
            msgs.append(f"{cyl.name}: 닿을 면 없음")
            continue
        face = (side * faces[on][near][:, :, 2]).max(axis=1)
        g = float((side * cyl.center_z - np.sqrt(cyl.radius**2 - d[near] ** 2) - face).min())
        gaps.append(abs(g - target_gap))
        msgs.append(f"{cyl.name}: gap={g:.6g}")
    return gaps, msgs


def _block_bonded_mismatch(mesh: MeshResult, geo: Geometry, idx: dict[int, int]) -> list[str]:
    bad: list[str] = _molded_mismatch(mesh, geo.blocks, idx)
    molds = {bg.mold for bg in geo.blocks}
    for bg in geo.blocks:
        if bg.mold >= 0 or bg.index in molds:       # 오버몰드는 위에서 묶음 전체를 봤다
            continue
        for k in range(1, len(bg.layers)):
            if not bg.layers[k].bonded_to_below:
                continue
            lo_top = set(_plane_ids(mesh, bg.part_ids[k - 1], bg.layer_z[k], idx))
            up_bot = set(_plane_ids(mesh, bg.part_ids[k], bg.layer_z[k], idx))
            if not lo_top or lo_top != up_bot:
                bad.append(f"{bg.layers[k - 1].name}/{bg.layers[k].name}")
    return bad


def _molded_mismatch(mesh: MeshResult, blocks: Sequence[BlockGeom], idx: dict[int, int]) -> list[str]:
    """오버몰드 묶음(몰딩 + 안쪽 블록)마다 같은 자리에 겹친 절점이 있으면 그 묶음 이름(계약 stage34 §4)."""
    out: list[str] = []
    for m in sorted({b.mold for b in blocks if b.mold >= 0}):
        group = [b for b in blocks if b.mold == m]
        ids = set().union(*(_block_node_ids(mesh, b) for b in (blocks[m], *group)))
        if coincident_nodes(mesh.nodes[[idx[i] for i in sorted(ids) if i in idx]]):
            out.append(f"{blocks[m].name}/" + "+".join(b.name for b in group))
    return out


def ball_parts(blocks: Sequence[BlockGeom]) -> tuple[int, ...]:
    return tuple(p for b in blocks if b.balls is not None for p in b.part_ids)


def _block_node_ids(mesh: MeshResult, bg: BlockGeom) -> set[int]:
    mask = np.isin(mesh.element_part_ids, list(bg.part_ids))
    return set(np.unique(mesh.elements[mask]).tolist())


def _check_tied(mesh: MeshResult, geo: Geometry | None, idx: dict[int, int], sets: dict[str, SegmentSet], *,
                blocks: Sequence[BlockGeom] | None = None, rear: bool | None = None) -> CheckResult:
    """TIED 경계: slave 절점 100%가 master 평면(|z − z_if| ≤ 1e-9) 위·놓이는 블록 평면 안, master 절점도 그 평면 위,
    한 절점이 두 slave 세트에 들지 않음, 블록 사이 공유 절점 0.
    blocks·rear를 주면 geo 대신 그것을 쓴다(CHIT 정준 좌표: x = a, y = b, z = n, layer_z = PCB 쪽부터라 rear=False)."""
    blocks = geo.blocks if blocks is None else blocks  # type: ignore[union-attr]
    rear = geo.orientation == "rear" if rear is None else rear  # type: ignore[union-attr]
    msgs: list[str] = []
    n_bad = 0
    seen: dict[int, str] = {}
    for c in blocks[1:]:
        if c.mold >= 0:                 # 몰딩 안 블록은 몰딩과 한 덩어리로 묶인다
            continue
        par = blocks[c.on_block] if blocks[c.on_block].balls is None else c      # 볼 절점은 위 블록 면 안에 들어야 묶인다
        slave, master = sets.get(f"tied_{c.name}_slave"), sets.get(f"tied_{c.name}_master")
        if slave is None or master is None or not len(slave.segments) or not len(master.segments):
            msgs.append(f"{c.name}: TIED 세트 없음")
            n_bad += 1
            continue
        z_if = c.layer_z[-1] if rear else c.layer_z[0]
        s_ids = np.unique(slave.segments).tolist()
        sp = mesh.nodes[[idx[i] for i in s_ids if i in idx]]
        off = ((np.abs(sp[:, 2] - z_if) > _FACE_TOL)
               | (sp[:, 0] < par.x0 - _FACE_TOL) | (sp[:, 0] > par.x1 + _FACE_TOL)
               | (sp[:, 1] < par.y0 - _FACE_TOL) | (sp[:, 1] > par.y1 + _FACE_TOL))
        missing = len(s_ids) - len(sp)
        if off.any() or missing:
            msgs.append(f"{c.name}: master 평면·놓이는 블록 {par.name} 밖 slave 절점 {int(off.sum()) + missing}개")
            n_bad += int(off.sum()) + missing
        mp = mesh.nodes[[idx[i] for i in np.unique(master.segments).tolist() if i in idx]]
        m_off = int(np.count_nonzero(np.abs(mp[:, 2] - z_if) > _FACE_TOL))
        if m_off:
            msgs.append(f"{c.name}: master 평면 밖 절점 {m_off}개")
            n_bad += m_off
        dup = [i for i in s_ids if i in seen]
        if dup:
            msgs.append(f"{c.name}: 다른 slave 세트({seen[dup[0]]})와 겹친 절점 {len(dup)}개")
            n_bad += len(dup)
        seen.update({i: c.name for i in s_ids})
    owner: dict[int, int] = {}
    shared = 0
    for bg in blocks:
        body = bg.mold if bg.mold >= 0 else bg.index        # 오버몰드 묶음은 한 덩어리
        for i in _block_node_ids(mesh, bg):
            if owner.get(i, body) != body:
                shared += 1
            owner[i] = body
    if shared:
        msgs.append(f"블록 사이 공유 절점 {shared}개")
        n_bad += shared
    return _res("tied_interface", n_bad == 0, float(n_bad),
                "slave 절점 100% master 평면 위·놓이는 블록 안, 두 slave 세트 중복 0, 블록 사이 공유 절점 0",
                ";".join(msgs))


_INPLANE_HINT = "블록 엣지와 지그 선이 가까워 얇은 요소 — dx 또는 스팬 이동을 조정"


def _check_inplane(mesh: MeshResult, geo: Geometry | None, spec: MeshSpec | None, idx: dict[int, int], *,
                   targets: tuple[float, float] | None = None, hint: str = _INPLANE_HINT,
                   skip: Sequence[int] = ()) -> CheckResult:
    """시편 요소의 x·y 폭 최솟값 ≥ 0.1 × target(블록 엣지·지그 선이 가까워 생기는 얇은 요소).
    targets·hint를 주면 spec의 target·지그 문구 대신 쓴다(CHIT: x = a, y = b). skip = 보지 않는 파트(볼: 요소 크기가 볼 크기다)."""
    if targets is None:
        targets = (spec.target_size_x_mm, spec.target_size_y_mm)  # type: ignore[union-attr]
    tx, ty = targets
    layer_pids = [p.part_id for p in mesh.parts if p.role == "layer" and p.part_id not in skip]
    mask = np.isin(mesh.element_part_ids, layer_pids)
    if not mask.any() or np.count_nonzero(~np.isin(mesh.elements[mask], mesh.node_ids)):
        return _res("min_inplane_size", False, None, f">= {MIN_INPLANE_FRACTION} × target", "시편 요소 없음")
    xyz = mesh.nodes[_index_elements(mesh.nodes, mesh.elements[mask], mesh.node_ids)]
    dx = float((xyz[:, :, 0].max(axis=1) - xyz[:, :, 0].min(axis=1)).min())
    dy = float((xyz[:, :, 1].max(axis=1) - xyz[:, :, 1].min(axis=1)).min())
    rx, ry = dx / tx, dy / ty
    ok = rx >= MIN_INPLANE_FRACTION - 1e-9 and ry >= MIN_INPLANE_FRACTION - 1e-9
    detail = f"x 최소 {dx:.4g} mm, y 최소 {dy:.4g} mm"
    if not ok:
        detail = f"{hint} ({detail})"
    return _res("min_inplane_size", ok, min(rx, ry), f">= {MIN_INPLANE_FRACTION} × target", detail)


def _plane_ids(mesh: MeshResult, part_id: int, z: float, pos: dict[int, int]) -> list[int]:
    """파트 요소 절점 중 z 평면(경계)에 놓인 node id."""
    mask = mesh.element_part_ids == part_id
    ids = np.unique(mesh.elements[mask])
    return [i for i in ids.tolist() if i in pos and abs(mesh.nodes[pos[i], 2] - z) <= 1e-9]
