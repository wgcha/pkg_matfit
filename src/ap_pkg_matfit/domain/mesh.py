"""정렬 Hexa 메쉬 생성과 검사 (단계 2). 모든 시험 종류가 같은 함수를 쓴다."""
from __future__ import annotations

import dataclasses
import hashlib
import math
from dataclasses import dataclass
from typing import Literal

import numpy as np

from .errors import ErrorCode, MatfitError
from .geometry import Geometry, RigidCylinder
from .hashing import canonical_json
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
    out.append(_res("aspect_ratio",
                    math.isfinite(max_ar) and max_ar <= spec.max_aspect_ratio * (1.0 + _AR_REL_TOL),
                    max_ar, f"<= {spec.max_aspect_ratio}"))

    layer_parts = [p for p in mesh.parts if p.role == "layer"]
    layer_parts.sort(key=lambda p: p.part_id)
    # 접합 경계 절점 공유
    bad_if = []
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
    for cyl in geo.jigs:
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
    if len(sp):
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
    empty = [n for n in need if n not in sets or len(sets[n].segments) == 0]
    out.append(_res("contact_sets", not empty, float(len(empty)), "필수 세트 비어 있지 않음",
                    ",".join(empty)))
    return tuple(out)


def _plane_ids(mesh: MeshResult, part_id: int, z: float, pos: dict[int, int]) -> list[int]:
    """파트 요소 절점 중 z 평면(경계)에 놓인 node id."""
    mask = mesh.element_part_ids == part_id
    ids = np.unique(mesh.elements[mask])
    return [i for i in ids.tolist() if i in pos and abs(mesh.nodes[pos[i], 2] - z) <= 1e-9]
