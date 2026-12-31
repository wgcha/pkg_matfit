"""CHIT 조립 형상의 Hexa 메쉬·ID 배정·검사 (단계 8, Q2). 순수 NumPy, 결정적(같은 입력 → 같은 바이트).

메쉬는 정준 (n, a, b)에서 만들고 마지막에 `rig.to_global`(적절 회전 + 평행이동)로 옮긴다.
정준 프레임이 오른손계이므로 국소 (a, b, n)도 오른손계다: 요소 절점 1–4 = 낮은 n 면(+n에서 보아
반시계), 5–8 = 높은 n 면 → Jacobian 양수가 전역에서도 보존된다.

파트 순서: 상자(지지 L·R | 받침판, PCB, 층 layers[0]→끝) 다음 팁. 파트끼리 절점을 공유하지 않는다
(접촉으로 연결). 패키지 층은 `bonded_to_below`면 절점 공유.
"""
from __future__ import annotations

import dataclasses
import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from . import rig_blocks
from .ball_array import BallPlan, ball_mesh
from .chit_geometry import apex_terms, contact_block, tip_rise
from .chit_spec import BoxPart, ChitAssembly, ChitBlock, ChitMeshSpec, ChitSpec, IdPlan, TipPart
from .errors import ErrorCode, Issue, MatfitError
from .geometry import BlockGeom, PackageSpec, is_imported
from .mesh import (
    CheckResult,
    MeshQuality,
    MeshResult,
    NodeSet,
    PartInfo,
    SegmentSet,
    _block_axis,
    _check_inplane,
    _check_tied,
    _overlaps as _face_overlaps,
    aspect_ratios,
    molded_close_edges,
    scaled_jacobians,
)
from .overmold import Solid, coincident_nodes, molded_mesh
from .rig import IdUse, RigMesh, RigPart, to_global
from .tip_pin import pin_block, pin_mesh_plan
from .rig_blocks import (  # noqa: F401 - 옮긴 이름을 예전 경로(chit_mesh.<이름>)로도 쓴다
    DEFAULT_ID_BASE,
    ID_KINDS,
    ID_LIMIT,
    TIP_GROWTH,
    TIP_MAX_DIVISIONS,
    TipMeshPlan,
    _axis,
    _box_block,
    _disk,
    _fix_orientation,
    _hex_volumes,
    _overlaps,
    _tip_divisions,
    part_volume,
    resolve_ids,
    tip_mesh_plan,
)

# ID 오프셋(계약 Q2 규칙 8, Q4가 같은 값을 쓴다)
MID_FIXTURE_OFFSET = 100           # 고정구·PCB·팁 MID = mid + 100 + k
SET_PACKAGE_BOTTOM, SET_TIP_FRONT, SET_TIP_HISTORY, SET_PCB_BOTTOM = 0, 1, 2, 3
SET_PART_LIST_OFFSET = 100         # Q4: 생성 *SET_PART_LIST는 set + 100부터
N_FIXED_CONTACTS = 4               # Q4: k0..k3, 비접합 층 경계마다 1개 더
# 다단 블록 TIED 세그먼트 세트(단계 16 PR B): 블록 k(≥1) slave = set + 10 + 2(k − 1), master = +1 (k ≤ 4 → +10..+17)
SET_BLOCK_TIED_OFFSET = 10
CHIT_INPLANE_HINT = "블록 엣지와 팁 축 선이 가까워 얇은 요소 — 타점 또는 블록 dx·dy 조정"

_AR_REL_TOL = 1e-9
_PLANE_TOL = 1e-9

# 육면체 면(바깥 법선, 오른손 순서)
_FACE_LOW_N = (0, 3, 2, 1)
_FACE_HIGH_N = (4, 5, 6, 7)


# ---------------------------------------------------------------- ID

def id_counts(asm: ChitAssembly, n_nodes: int, n_elements: int,
              n_unbonded: int = 0) -> dict[str, int]:
    """생성 모델이 쓰는 ID 개수(범위 예약). part = 상자 + 팁, mid = 100 + 비층 파트 수,
    set = 100 + 파트 수(Q4 part list), contact = 4 + 비접합 층 경계 수 + 홈 + 블록 TIED(블록 1과 몰딩 안 블록을 뺀 블록 수),
    secid = 1(볼 배열이면 볼 단면까지 2)."""
    n_parts = len(asm.boxes) + 1
    n_nonlayer = sum(1 for b in asm.boxes if b.role != "layer") + 1
    g = 1 if has_groove(asm) else 0      # 홈: 층 part list 1개 + 패키지↔받침판 접촉 1개
    layer_set = bool(g) or asm.direct    # 직접 부착: 층 part list 1개(패키지↔충격면 접촉은 고정 번호 k0·k2를 쓴다)
    return {"node": n_nodes, "element": n_elements, "part": n_parts,
            "mid": MID_FIXTURE_OFFSET + n_nonlayer, "secid": 2 if _balls(asm) else 1,
            "set": SET_PART_LIST_OFFSET + max(n_parts, GROOVE_PSET + 1 if layer_set else 0),
            "contact": N_FIXED_CONTACTS + n_unbonded + g + sum(b.mold < 0 for b in asm.blocks[1:])}


GROOVE_PSET = 4                         # 홈·직접 부착 접촉용 층 part list = set + 100 + 4
GROOVE_CONTACT_IMPORTED = 100           # 가져온 패키지: 원본 접촉 하위 대역(100개) 바로 뒤


def has_groove(asm: ChitAssembly) -> bool:
    """후면 압축 받침판 홈(바닥 있는 창)이 있는가: 패키지가 홈 바닥에 닿거나(음각 오프셋 0) 눌려서 닿게 되므로 접촉이
    필요하다."""
    return any(b.window is not None and b.window_n0 is not None for b in asm.boxes)


# ---------------------------------------------------------------- 격자 보조

def _package_block(boxes: Sequence[BoxPart], layer_n: Sequence[float], bonded: Sequence[bool],
                   spec: ChitMeshSpec, axes: tuple[np.ndarray, np.ndarray] | None = None
                   ) -> tuple[np.ndarray, list[np.ndarray]]:
    """패키지 층: 공통 a·b 격자, 층마다 n 평면. bonded_to_below면 아래(PCB 쪽) 층의 평면을 공유.
    axes(a·b 격자)를 주면 그것을 쓴다(블록 PKG: 블록마다 따로 부른다). None이면 첫 상자 범위의 균일 격자."""
    b0 = boxes[0]
    if axes is None:
        as_ = _axis(b0.lo[1], b0.hi[1], spec.pkg_size_mm)
        bs = _axis(b0.lo[2], b0.hi[2], spec.pkg_size_mm)
    else:
        as_, bs = axes
    na, nb = len(as_), len(bs)
    per = na * nb
    A, B = np.meshgrid(as_, bs, indexing="ij")
    J, K = np.meshgrid(np.arange(na - 1), np.arange(nb - 1), indexing="ij")
    J, K = J.ravel(), K.ravel()
    planes: list[float] = []

    def new_plane(n: float) -> int:
        planes.append(float(n))
        return len(planes) - 1

    def nid(p: int, j: np.ndarray, k: np.ndarray) -> np.ndarray:
        return p * per + j * nb + k

    elems: list[np.ndarray] = []
    prev_top: int | None = None
    for k in range(len(boxes)):
        n0, n1 = float(layer_n[k]), float(layer_n[k + 1])
        nz = max(spec.min_elements_per_layer, math.ceil(abs(n1 - n0) / spec.pkg_max_size_n_mm - 1e-9))
        first = prev_top if (prev_top is not None and bonded[k]) else new_plane(n0)
        vals = np.linspace(n0, n1, nz + 1)
        vals[-1] = n1
        pl = [first] + [new_plane(float(v)) for v in vals[1:]]
        layer_e = []
        for p, q in zip(pl[:-1], pl[1:]):
            lo, hi = (p, q) if planes[p] < planes[q] else (q, p)
            layer_e.append(np.stack([nid(lo, J, K), nid(lo, J + 1, K), nid(lo, J + 1, K + 1), nid(lo, J, K + 1),
                                     nid(hi, J, K), nid(hi, J + 1, K), nid(hi, J + 1, K + 1), nid(hi, J, K + 1)],
                                    axis=1))
        elems.append(np.concatenate(layer_e).astype(np.int64))
        prev_top = pl[-1]
    pts = np.empty((len(planes) * per, 3))
    for p, n in enumerate(planes):
        blk = pts[p * per:(p + 1) * per]
        blk[:, 0] = n
        blk[:, 1] = A.ravel()
        blk[:, 2] = B.ravel()
    return pts, elems


def _balls(asm: ChitAssembly) -> BallPlan | None:
    """볼 배열이면 볼이 놓인 모양((u, v) = (a, b)). 볼층은 늘 블록 0번, 첫 층이다."""
    return asm.blocks[0].balls if asm.blocks else None


def _layer_groups(asm: ChitAssembly) -> list[range]:
    """블록별 평탄 층 인덱스 범위(블록 순서). 블록이 없으면 빈 목록."""
    return [range(b.first_layer, b.first_layer + len(b.layer_n) - 1) for b in asm.blocks]


def _pin(tip: TipPart) -> tuple[float, float]:
    return tip.pin_diameter, tip.pin_length


def _tip_in_disk(asm: ChitAssembly, b: ChitBlock) -> bool:
    return any(k == b.index for k, _, _ in apex_terms((b,), asm.tip.center_a, asm.tip.center_b, asm.tip.diameter,
                                                      asm.tip.cap_radius, _pin(asm.tip)))


def _block_axes(asm: ChitAssembly, spec: ChitMeshSpec) -> list[tuple[np.ndarray, np.ndarray]]:
    """블록별 a·b 격자(계약 stage16b §3, PR A `_block_axis`): 후보 = 부모·자식 블록 엣지(조각 규칙 0.5 × target),
    필수 = 팁이 패키지를 칠 때(전면·직접 부착) 팁 원판에 드는 블록의 팁 축 선(블록마다 팁 축 최근접점이 절점 → tip_gap 정확)과,
    몰딩이면 안쪽 블록의 엣지(계약 stage34 §3)."""
    hits = asm.target == "package"
    out = []
    for b in asm.blocks:
        nbrs = [c for c in asm.blocks if c.on_block == b.index or c.index == b.on_block]
        must = hits and _tip_in_disk(asm, b)
        inner = [c for c in asm.blocks if c.mold == b.index]
        as_ = _block_axis(b.a0, b.a1, ([asm.tip.center_a] if must else []) + [e for c in inner for e in (c.a0, c.a1)],
                          [e for c in nbrs for e in (c.a0, c.a1)], spec.pkg_size_mm)
        bs = _block_axis(b.b0, b.b1, ([asm.tip.center_b] if must else []) + [e for c in inner for e in (c.b0, c.b1)],
                         [e for c in nbrs for e in (c.b0, c.b1)], spec.pkg_size_mm)
        out.append((as_, bs))
    return out


def _block_package(asm: ChitAssembly, layer_boxes: Sequence[BoxPart], bonded: Sequence[bool],
                   spec: ChitMeshSpec) -> tuple[np.ndarray, list[np.ndarray]]:
    """블록 PKG 층: 블록마다 따로 `_package_block`(블록 사이 절점 공유 없음, 블록 첫 층 bonded_to_below 무시).
    오버몰드는 몰딩과 안쪽 블록을 격자 하나로 만든다(계약 stage34 §3).
    반환은 `_package_block`과 같은 꼴(절점 전체, 평탄 층 순서의 층별 요소)."""
    pts_all: list[np.ndarray] = []
    elems: dict[int, np.ndarray] = {}
    off = 0
    groups = _layer_groups(asm)
    for b, rng, axes in zip(asm.blocks, groups, _block_axes(asm, spec)):
        if b.mold >= 0:                 # 몰딩 차례에 함께 만든다
            continue
        inner = [c for c in asm.blocks if c.mold == b.index]
        if b.balls is not None:         # 볼마다 요소 하나(계약 ball-array §3)
            bm = ball_mesh(b.balls, b.layer_n[0], b.layer_n[-1])
            pts = bm.points[:, [2, 0, 1]]
            elems[rng[0]] = bm.elements + off
        elif inner:
            mm = molded_mesh(*axes, _solid(b, rng), [_solid(c, groups[c.index]) for c in inner],
                             spec.pkg_max_size_n_mm, spec.min_elements_per_layer)
            pts = mm.points[:, [2, 0, 1]]                     # (a, b, n) → 정준 (n, a, b)
            for i in [i for c in (b, *inner) for i in groups[c.index]]:
                elems[i] = mm.elements[mm.keys == i] + off
        else:
            pts, el = _package_block([layer_boxes[i] for i in rng], b.layer_n, [bonded[i] for i in rng], spec, axes)
            elems.update({i: e + off for i, e in zip(rng, el)})
        pts_all.append(pts)
        off += len(pts)
    return np.concatenate(pts_all), [elems[i] for i in sorted(elems)]


def _solid(b: ChitBlock, rng: range) -> Solid:
    """정준 블록 → 격자용 블록(평면 a·b, 두께 n이 커지는 순, 층 번호 = 평탄 층 인덱스)."""
    up = b.layer_n[-1] > b.layer_n[0]
    return Solid(b.a0, b.a1, b.b0, b.b1, tuple(b.layer_n if up else reversed(b.layer_n)),
                 tuple(rng if up else reversed(rng)))


def _close_edges(asm: ChitAssembly, spec: ChitMeshSpec, max_aspect: float) -> str:
    rows = [(b.name, b.index, b.mold, _solid(b, rng)) for b, rng in zip(asm.blocks, _layer_groups(asm))]
    return molded_close_edges(rows, (spec.pkg_size_mm, spec.pkg_size_mm), max_aspect, ("a", "b"))


def _bodies(asm: ChitAssembly) -> list[int]:
    """평탄 층마다 그 층이 속한 덩어리(몰딩 안 블록이면 몰딩, 아니면 자기 블록) 인덱스. 블록이 없으면 빈 목록."""
    return [b.mold if b.mold >= 0 else b.index for b, rng in zip(asm.blocks, _layer_groups(asm)) for _ in rng]


def _block_geoms(asm: ChitAssembly, part_base: int) -> list[BlockGeom]:
    """CHIT 블록 → PR A 검사용 BlockGeom(x = a, y = b, z = n, layer_z = PCB 쪽부터). part_ids = 메쉬 파트 ID."""
    return [BlockGeom(b.name, b.index, b.on_block, b.a0, b.a1, b.b0, b.b1, (), tuple(b.layer_n),
                      tuple(part_base + i for i in rng), b.mold, b.balls) for b, rng in zip(asm.blocks, _layer_groups(asm))]


def _block_tied_sets(asm: ChitAssembly, canon: np.ndarray, eidx: np.ndarray, pidx: np.ndarray,
                     layer_first: int) -> list[tuple[str, np.ndarray, np.ndarray]]:
    """블록 TIED 면(계약 stage16b §3): (블록 이름, slave 면, master 면), 0-기반 절점 인덱스, 블록 인덱스 순.
    slave = 자식 첫 층의 PCB 쪽 면(전면 낮은 n, 후면 높은 n), master = 부모 끝 층 바깥면 중 자식 평면과
    양의 면적으로 겹치는 면(PR A `_overlaps`를 (a, b)에). 오버몰드는 몰딩과 안쪽 블록이 한 덩어리라 세트도 하나다."""
    front = asm.layer_n[1] > asm.layer_n[0]
    groups = _layer_groups(asm)
    geoms = _block_geoms(asm, 0)
    bodies = np.array(_bodies(asm), dtype=np.int64)
    molds = {b.mold for b in asm.blocks if b.mold >= 0}

    def elements(k: int, end: int) -> np.ndarray:            # 블록 k의 첫 층(0)·끝 층(-1) 요소. 몰딩이면 덩어리 전체
        rows = np.flatnonzero(bodies == k) if k in molds else np.array([groups[k][end]])
        return eidx[np.isin(pidx, layer_first + rows)]

    out = []
    for c in asm.blocks[1:]:
        if c.mold >= 0:
            continue
        par = asm.blocks[c.on_block]
        n_if = float(c.layer_n[0])
        child, parent = elements(c.index, 0), elements(par.index, -1)
        sf = child[:, list(_FACE_LOW_N if front else _FACE_HIGH_N)]
        mf = parent[:, list(_FACE_HIGH_N if front else _FACE_LOW_N)]
        sf = sf[np.all(np.abs(canon[sf, 0] - n_if) <= _PLANE_TOL, axis=1)]
        mf = mf[np.all(np.abs(canon[mf, 0] - n_if) <= _PLANE_TOL, axis=1)]
        mf = mf[_face_overlaps(canon[:, 1:], mf, geoms[c.index])]
        if par.balls is not None:       # 볼 절점(slave)을 위 블록 면(master)에 묶는다: 볼이 위 블록 요소보다 작을 수 있다
            sf, mf = mf, sf
        out.append((c.name, sf, mf))
    return out


def _tip_block(asm: ChitAssembly, spec: ChitMeshSpec) -> tuple[np.ndarray, np.ndarray, int, np.ndarray]:
    """조립 형상의 팁: 원통형은 `rig_blocks._tip_block`, 돌출 핀형은 `tip_pin.pin_block`."""
    return pin_block(asm.tip, spec) if asm.tip.pin_diameter > 0 else rig_blocks._tip_block(asm.tip, spec)


# ---------------------------------------------------------------- 메쉬

def _bonded_flags(asm: ChitAssembly, package: PackageSpec | None) -> list[bool]:
    layer_boxes = [b for b in asm.boxes if b.role == "layer"]
    if package is None:
        return [True] * len(layer_boxes)
    if [la.name for la in package.layers] != [b.name for b in layer_boxes]:
        raise MatfitError(ErrorCode.INVALID_INPUT, "package 층 이름·순서가 조립 형상 층과 다르다")
    return [bool(la.bonded_to_below) for la in package.layers]


# ---------------------------------------------------------------- 만들기 전 요소 수 어림

MAX_ELEMENTS = 1_000_000               # 이보다 많은 모델은 만들지 않는다(메쉬를 만들고 검사하는 데 요소 하나에 약 3 KB = 3 GB)


def element_estimate(asm: ChitAssembly, spec: ChitMeshSpec) -> dict[str, float]:
    """메쉬를 만들지 않고 어림한 요소 수: 그 수를 정하는 메쉬 칸 → 요소 수. 격자를 끊는 자리마다 더해지는 몇 줄은 빼고, 뚫린 자리는
    찬 것으로 센다."""
    def cells(length: float, size: float, least: int = 1) -> float:
        n = abs(length) / size
        return max(float(least), float(math.ceil(n - 1e-9))) if n < 1e12 else n

    out = {"fixture_size_mm": 0.0, "pcb_size_mm": 0.0, "pkg_size_mm": 0.0}
    first = next((b.name for b in asm.boxes if b.role == "layer"), "")       # 볼 배열이면 볼층
    for b in asm.boxes:
        n, a, w = (hi - lo for lo, hi in zip(b.lo, b.hi))
        if b.role == "layer" and (plan := _balls(asm)) is not None and b.name == first:
            out["pkg_size_mm"] += plan.count
            continue
        if b.role == "layer":
            key, size, layers = "pkg_size_mm", spec.pkg_size_mm, cells(n, spec.pkg_max_size_n_mm,
                                                                       spec.min_elements_per_layer)
        else:
            board = b.role == "board"
            key = "pcb_size_mm" if board else "fixture_size_mm"
            size = getattr(spec, key)
            layers = cells(n, size, spec.pcb_min_layers if board else 1)
        out[key] += layers * cells(a, size) * cells(w, size)
    tip = asm.tip
    q, m, _h, _capped = _tip_divisions(tip.pin_diameter or tip.diameter, tip.cap_radius, spec)
    out["tip_axial_size_mm"] = float(q * q + 4 * q * m) * cells(tip.length, spec.tip_axial_size_mm)
    if tip.pin_diameter > 0 and out["tip_axial_size_mm"] <= MAX_ELEMENTS:     # 핀형: 몸통 고리·종횡비로 줄인 층까지 센 계획
        out["tip_axial_size_mm"] = float(pin_mesh_plan(tip, spec).elements)
    return out


_SIZE_LABELS = {"fixture_size_mm": "지그", "pcb_size_mm": "PCB", "pkg_size_mm": "패키지", "tip_axial_size_mm": "팁 축 방향"}


def _check_size(asm: ChitAssembly, spec: ChitMeshSpec, *, imported: bool) -> None:
    """요소가 너무 많을 모델을 만들기 전에 막는다(메모리를 다 쓰고 멈추지 않게). 미리보기·확정, 화면·도구가 모두 여기를 지난다.
    가져온 패키지 메쉬는 메쉬 크기를 따르지 않으므로 세지 않는다."""
    if imported:
        asm = dataclasses.replace(asm, boxes=tuple(b for b in asm.boxes if b.role != "layer"))
    parts = element_estimate(asm, spec)
    total = sum(parts.values())
    if total <= MAX_ELEMENTS:
        return
    key = max(parts, key=parts.__getitem__)
    msg = (f"요소가 약 {min(total, 1e15) / 1e4:,.0f}만 개로 {MAX_ELEMENTS // 10_000}만 개를 넘습니다. 가장 많은 곳은 "
           f"{_SIZE_LABELS[key]}입니다 — 메쉬 크기 {_SIZE_LABELS[key]}({getattr(spec, key):g} mm)를 키우거나 치수를 확인하세요")
    raise MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(Issue(ErrorCode.INVALID_INPUT, f"chit.mesh.{key}", msg),))


def mesh_chit(asm: ChitAssembly, spec: ChitMeshSpec, ids: IdPlan, rig_use: Sequence[IdUse],
              rig_parts: Sequence[RigPart], *, package: PackageSpec | None = None,
              chit: ChitSpec | None = None, imported_mesh: RigMesh | None = None
              ) -> tuple[MeshResult, IdPlan]:
    """조립 형상 → (Hexa MeshResult(checks 포함), 확정 IdPlan).

    rig_parts는 **fixed** rig 파트(rig_clearance 대상). package를 주면 층 `bonded_to_below`를 따른다
    (None이면 모든 층 접합 — ChitAssembly에 접합 플래그가 없어서). ID가 넘치면 MESH_INVALID.
    package.kind == "imported"(단계 9)면 `chit`(배치)와 `imported_mesh`(원본 메쉬)가 필요하다.
    요소가 `MAX_ELEMENTS`를 넘을 것 같으면 만들지 않고 INVALID_INPUT(고칠 칸 경로).
    """
    if not all(dataclasses.astuple(ids)):        # 번호가 모두 정해진 것은 확정본을 다시 만드는 것이다: 확정할 때 이미 봤다
        _check_size(asm, spec, imported=package is not None and is_imported(package))
    if package is not None and is_imported(package):
        if chit is None or imported_mesh is None:
            raise MatfitError(ErrorCode.INVALID_INPUT, "가져온 패키지 메쉬에는 ChitSpec과 원본 메쉬가 필요하다")
        return _mesh_imported(asm, spec, ids, rig_use, rig_parts, package, chit, imported_mesh)
    boxes = list(asm.boxes)
    layer_boxes = [b for b in boxes if b.role == "layer"]
    other_boxes = [b for b in boxes if b.role != "layer"]
    if not layer_boxes:
        raise MatfitError(ErrorCode.INVALID_INPUT, "조립 형상에 패키지 층이 없다")
    bonded = _bonded_flags(asm, package)

    # 파트 순서: 비층 상자(조립 순서), 층(layers[0]→), 팁
    blocks: list[tuple[BoxPart | None, np.ndarray, np.ndarray]] = []   # (box, 정준 절점, hexa 지역)
    part_rows: list[tuple[str, str, str | None]] = []
    for b in other_boxes:
        size = spec.pcb_size_mm if b.role == "board" else spec.fixture_size_mm
        min_n = spec.pcb_min_layers if b.role == "board" else 1
        win = b.window
        ns = _axis(b.lo[0], b.hi[0], size, () if b.window_n0 is None else (b.window_n0,), min_n=min_n)
        as_ = _axis(b.lo[1], b.hi[1], size, () if win is None else (win[0], win[1]))
        bs = _axis(b.lo[2], b.hi[2], size, () if win is None else (win[2], win[3]))
        pts, hexa = _box_block(ns, as_, bs, win, b.window_n0)
        blocks.append((b, pts, hexa))
        part_rows.append((b.name, b.role, b.material))

    if asm.blocks:          # 다단 블록(단계 16 PR B): 블록마다 따로 격자, 블록 사이는 TIED
        pkg_pts, pkg_elems = _block_package(asm, layer_boxes, bonded, spec)
    else:
        pkg_pts, pkg_elems = _package_block(layer_boxes, asm.layer_n, bonded, spec)
    tip_pts, tip_hexa, tip_center, tip_front = _tip_block(asm, spec)

    # 전역(0-기반) 배열 조립
    node_blocks: list[np.ndarray] = []
    elem_blocks: list[np.ndarray] = []
    part_index: list[np.ndarray] = []      # 요소별 파트 순번(0-기반)
    off = 0
    k_part = 0
    for _b, pts, hexa in blocks:
        node_blocks.append(pts)
        elem_blocks.append(_fix_orientation(pts, hexa) + off)
        part_index.append(np.full(len(hexa), k_part))
        off += len(pts)
        k_part += 1
    pkg_off = off
    node_blocks.append(pkg_pts)
    layer_first = k_part
    for e in pkg_elems:
        elem_blocks.append(_fix_orientation(pkg_pts, e) + pkg_off)
        part_index.append(np.full(len(e), k_part))
        part_rows.append(("", "layer", None))
        k_part += 1
    for i, b in enumerate(layer_boxes):
        part_rows[layer_first + i] = (b.name, "layer", b.material)
    off += len(pkg_pts)
    tip_off = off
    node_blocks.append(tip_pts)
    elem_blocks.append(_fix_orientation(tip_pts, tip_hexa) + tip_off)
    part_index.append(np.full(len(tip_hexa), k_part))
    part_rows.append(("tip", "impactor", "impactor:tip"))
    tip_k = k_part

    canon = np.concatenate(node_blocks)
    eidx = np.concatenate(elem_blocks)
    pidx = np.concatenate(part_index)

    # 패키지 바닥(PCB 쪽) 면: layers[0]에서 n = layer_n[0] 평면의 면, 바깥 법선이 PCB 쪽. 직접 부착은 충격면(n = 0)에 닿는
    # 면이다: 후면은 뒤집혀 있어 맨 위 층(블록 PKG는 가장 높은 블록)의 윗면이 된다
    n_pcb_side = 0.0 if asm.direct else float(asm.layer_n[0])
    front_side = asm.layer_n[1] > asm.layer_n[0]
    l0 = eidx[(pidx >= layer_first) & (pidx < layer_first + len(layer_boxes))] if asm.direct else eidx[pidx == layer_first]
    face = l0[:, list(_FACE_LOW_N if front_side or asm.direct else _FACE_HIGH_N)]
    on = np.all(np.abs(canon[face, 0] - n_pcb_side) <= _PLANE_TOL, axis=1)
    pkg_bottom = face[on]
    tip_front_faces = tip_front + tip_off
    # PCB 바닥(고정구 쪽) 면: 고정구는 항상 PCB 아래(n 작은 쪽)에 있다. PCB↔고정구 TIED의 slave(이슈 #15)
    k_board = next((k for k, row in enumerate(part_rows) if row[1] == "board"), None)
    pcb_bottom = None                       # 시험기 PCB를 쓰면 생성 PCB가 없다
    if k_board is not None:
        board_box = blocks[k_board][0]
        assert board_box is not None
        bd = eidx[pidx == k_board][:, list(_FACE_LOW_N)]
        pcb_bottom = bd[np.all(np.abs(canon[bd, 0] - float(board_box.lo[0])) <= _PLANE_TOL, axis=1)]

    if asm.blocks:          # 같은 블록 안 경계만 센다(블록 첫 층의 bonded_to_below는 무시)
        n_unbonded = sum(1 for rng in _layer_groups(asm) for k in rng[1:] if not bonded[k])
    else:
        n_unbonded = sum(1 for k in range(1, len(bonded)) if not bonded[k])
    plan = resolve_ids(ids, id_counts(asm, len(canon), len(eidx), n_unbonded), rig_use)

    nodes = to_global(asm.axis, asm.origin, canon)
    node_ids = np.arange(len(canon), dtype=np.int64) + plan.node
    elements = eidx + plan.node
    parts = tuple(PartInfo(plan.part + k, name, role, mat, None)  # type: ignore[arg-type]
                  for k, (name, role, mat) in enumerate(part_rows))
    seg_sets = (SegmentSet(plan.set + SET_PACKAGE_BOTTOM, "package_bottom", pkg_bottom + plan.node),
                SegmentSet(plan.set + SET_TIP_FRONT, "tip_front", tip_front_faces + plan.node))
    if pcb_bottom is not None:
        seg_sets += (SegmentSet(plan.set + SET_PCB_BOTTOM, "pcb_bottom", pcb_bottom + plan.node),)
    if asm.blocks:
        index = {b.name: b.index for b in asm.blocks}
        for name, slave, master in _block_tied_sets(asm, canon, eidx, pidx, layer_first):
            sid = plan.set + SET_BLOCK_TIED_OFFSET + 2 * (index[name] - 1)
            seg_sets += (SegmentSet(sid, f"tied_{name}_slave", slave + plan.node),
                         SegmentSet(sid + 1, f"tied_{name}_master", master + plan.node))
    node_sets = (NodeSet(plan.set + SET_TIP_HISTORY, "tip_history",
                         np.array([tip_off + tip_center + plan.node])),)

    sj = scaled_jacobians(nodes, eidx)
    ar = aspect_ratios(nodes, eidx)
    draft = MeshResult(
        nodes=nodes,
        node_ids=node_ids,
        elements=elements,
        element_ids=np.arange(len(eidx), dtype=np.int64) + plan.element,
        element_part_ids=pidx + plan.part,
        parts=parts,
        segment_sets=seg_sets,
        node_sets=node_sets,
        quality=MeshQuality(len(nodes), len(eidx), float(sj.min()), float(ar.max())),
        checks=(),
    )
    ctx = _Ctx(asm=asm, spec=spec, canon=canon, eidx=eidx, pidx=pidx, sj=sj, ar=ar,
               part_rows=part_rows, layer_first=layer_first, n_layers=len(layer_boxes), tip_k=tip_k,
               bonded=bonded, plan=plan, rig_use=rig_use, rig_parts=rig_parts, nodes=nodes,
               counts=id_counts(asm, len(canon), len(eidx), n_unbonded), draft=draft)
    return dataclasses.replace(draft, checks=_checks(ctx)), plan


# ---------------------------------------------------------------- 가져온 패키지 (단계 9)

# 계약 stage9 §4: 생성 대역 안 하위 대역(예약 크기). keep MID·hgid·단면·세트·접촉 수가 넘치면 덱 작성이 CARD_INVALID.
IMP_MID_KEEP_OFFSET = 200
IMP_HG_OFFSET = 300
IMP_SET_OFFSET = 200
IMP_RESERVE = {"mid": 400, "secid": 101, "set": 1200, "contact": N_FIXED_CONTACTS + 100}


def imported_id_counts(n_nodes: int, n_elements: int, n_parts: int, groove: bool = False) -> dict[str, int]:
    out = {"node": n_nodes, "element": n_elements, "part": n_parts, **IMP_RESERVE}
    if groove:
        out["contact"] = N_FIXED_CONTACTS + GROOVE_CONTACT_IMPORTED + 1
    return out


def _mesh_imported(asm: ChitAssembly, spec: ChitMeshSpec, ids: IdPlan, rig_use: Sequence[IdUse],
                   rig_parts: Sequence[RigPart], package: PackageSpec, chit: ChitSpec,
                   mesh0: RigMesh) -> tuple[MeshResult, IdPlan]:
    """가져온 파트(원본 ID 오름차순 rank) → 생성 상자 → 팁 순서. 계약 stage9 §4·§5."""
    from .chit_geometry import local_to_canonical
    from .package_import import auto_tol, imported_ranks, local_frame, mount_segments, signed_volumes

    imp = package.imported
    assert imp is not None
    frame = local_frame(mesh0, imp.mount, imp.placement)
    for name, got, want in (("length_mm", frame.length_mm, package.length_mm),
                            ("width_mm", frame.width_mm, package.width_mm),
                            ("height_mm", frame.height_mm, imp.height_mm)):
        if abs(float(got) - float(want)) > 1e-9 * max(1.0, abs(float(want))):
            raise MatfitError(ErrorCode.INVALID_INPUT,
                              f"가져온 패키지 {name}({want:.9g})가 원본 메쉬 배치 결과({got:.9g})와 다르다 — 다시 가져오기")
    ranks = imported_ranks(mesh0)
    order = np.argsort(mesh0.node_ids, kind="stable")
    rows = order[np.searchsorted(mesh0.node_ids[order], ranks.node_ids)]
    imp_canon = local_to_canonical(chit, package, float(asm.layer_n[0]), frame.apply(mesh0.nodes[rows]))
    sel = np.flatnonzero(mesh0.kinds != 3)                       # tet10 제외(가져오기에서 거부됨)
    sel = sel[np.argsort(mesh0.element_ids[sel], kind="stable")]
    imp_e = np.searchsorted(ranks.node_ids, mesh0.conn[sel][:, :8]).astype(np.int64)
    imp_p = np.searchsorted(ranks.pids, mesh0.element_part_ids[sel]).astype(np.int64)
    links = {lk.pid: lk for lk in imp.links}
    part_rows: list[tuple[str, str, str | None]] = []
    names = {p.pid: p.name for p in imp.parts}
    for pid in ranks.pids.tolist():
        lk = links.get(int(pid))
        mid = next((p.mid for p in imp.parts if p.pid == pid), 0)
        mat = lk.material if lk is not None and lk.mode == "link" else f"keep:{mid}"
        part_rows.append((names.get(int(pid)) or f"part_{pid}", "layer", mat))
    n_imp_parts = len(part_rows)

    node_blocks: list[np.ndarray] = [imp_canon]
    elem_blocks: list[np.ndarray] = [imp_e]
    part_index: list[np.ndarray] = [imp_p]
    off = len(imp_canon)
    k_part = n_imp_parts
    for b in [bx for bx in asm.boxes if bx.role != "layer"]:
        size = spec.pcb_size_mm if b.role == "board" else spec.fixture_size_mm
        min_n = spec.pcb_min_layers if b.role == "board" else 1
        win = b.window
        ns = _axis(b.lo[0], b.hi[0], size, () if b.window_n0 is None else (b.window_n0,), min_n=min_n)
        as_ = _axis(b.lo[1], b.hi[1], size, () if win is None else (win[0], win[1]))
        bs = _axis(b.lo[2], b.hi[2], size, () if win is None else (win[2], win[3]))
        pts, hexa = _box_block(ns, as_, bs, win, b.window_n0)
        node_blocks.append(pts)
        elem_blocks.append(_fix_orientation(pts, hexa) + off)
        part_index.append(np.full(len(hexa), k_part))
        part_rows.append((b.name, b.role, b.material))
        off += len(pts)
        k_part += 1
    tip_pts, tip_hexa, tip_center, tip_front = _tip_block(asm, spec)
    tip_off = off
    node_blocks.append(tip_pts)
    elem_blocks.append(_fix_orientation(tip_pts, tip_hexa) + tip_off)
    part_index.append(np.full(len(tip_hexa), k_part))
    part_rows.append(("tip", "impactor", "impactor:tip"))
    tip_k = k_part

    canon = np.concatenate(node_blocks)
    eidx = np.concatenate(elem_blocks)
    pidx = np.concatenate(part_index)
    n_imp_e = len(imp_e)

    plan = resolve_ids(ids, imported_id_counts(len(canon), len(eidx), len(part_rows), has_groove(asm)), rig_use)
    flipped = asm.direct and chit.side == "rear"             # 직접 부착 후면: 장착면 반대쪽(윗면)이 충격면에 닿는다
    on_face = ("+" if imp.mount[0] == "-" else "-") + imp.mount[1] if flipped else imp.mount
    segs, _ = mount_segments(mesh0, on_face, imp.mount_tol_mm)
    seg_new = np.searchsorted(ranks.node_ids, segs) + plan.node
    nodes = to_global(asm.axis, asm.origin, canon)
    gen = np.arange(len(eidx)) >= n_imp_e
    sj_all = scaled_jacobians(nodes, eidx[gen])
    ar_all = aspect_ratios(nodes, eidx[gen])
    parts = tuple(PartInfo(plan.part + k, name, role, mat, None)  # type: ignore[arg-type]
                  for k, (name, role, mat) in enumerate(part_rows))
    draft = MeshResult(
        nodes=nodes, node_ids=np.arange(len(canon), dtype=np.int64) + plan.node, elements=eidx + plan.node,
        element_ids=np.arange(len(eidx), dtype=np.int64) + plan.element, element_part_ids=pidx + plan.part,
        parts=parts,
        segment_sets=(SegmentSet(plan.set + SET_PACKAGE_BOTTOM, "package_bottom", seg_new),
                      SegmentSet(plan.set + SET_TIP_FRONT, "tip_front", tip_front + tip_off + plan.node)),
        node_sets=(NodeSet(plan.set + SET_TIP_HISTORY, "tip_history", np.array([tip_off + tip_center + plan.node])),),
        quality=MeshQuality(len(nodes), len(eidx), float(sj_all.min()), float(ar_all.max())),
        checks=(),
    )
    ctx = _Ctx(asm=asm, spec=spec, canon=canon, eidx=eidx, pidx=pidx, sj=sj_all, ar=ar_all,
               part_rows=part_rows, layer_first=0, n_layers=n_imp_parts, tip_k=tip_k,
               bonded=[False] * n_imp_parts, plan=plan, rig_use=rig_use, rig_parts=rig_parts, nodes=nodes,
               counts=imported_id_counts(len(canon), len(eidx), len(part_rows), has_groove(asm)))
    checks = list(_checks(ctx))
    vol = signed_volumes(canon, eidx[:n_imp_e])
    n_bad = int(np.count_nonzero(~(vol > 0)))
    checks.append(_res("imported_volume", n_bad == 0, float(vol.min()) if len(vol) else None, "> 0",
                       f"bad_elements={n_bad} (가져온 요소, 퇴화 포함)"))
    tol = max(float(spec.gap_tolerance_mm), float(imp.mount_tol_mm) or auto_tol(mesh0))
    seg_rows = np.searchsorted(ranks.node_ids, segs)
    n_face = 0.0 if asm.direct else float(asm.layer_n[0])
    dn = np.abs(canon[seg_rows, 0] - n_face) if len(segs) else np.zeros(0)
    worst = float(dn.max()) if len(dn) else math.inf
    checks.append(_res("mount_segments", len(segs) > 0 and worst <= tol, worst, f"세그먼트 ≥ 1, |Δn| <= {tol}",
                       f"segments={len(segs)} face={on_face}"))
    return dataclasses.replace(draft, checks=tuple(checks)), plan


# ---------------------------------------------------------------- 검사

@dataclass(frozen=True, eq=False, slots=True)
class _Ctx:
    asm: ChitAssembly
    spec: ChitMeshSpec
    canon: np.ndarray            # 정준 절점
    nodes: np.ndarray            # 전역 절점
    eidx: np.ndarray             # 요소(0-기반 절점 인덱스)
    pidx: np.ndarray             # 요소별 파트 순번
    sj: np.ndarray
    ar: np.ndarray
    part_rows: list[tuple[str, str, str | None]]
    layer_first: int
    n_layers: int
    tip_k: int
    bonded: list[bool]
    plan: IdPlan
    counts: dict[str, int]
    rig_use: Sequence[IdUse]
    rig_parts: Sequence[RigPart]
    draft: MeshResult | None = None      # 검사 전 메쉬(블록 PKG의 TIED·면 내 크기 검사용)


def _res(name: str, passed: bool, value: float | None, limit: str, detail: str = "") -> CheckResult:
    v = None if value is None or not math.isfinite(value) else float(value)
    return CheckResult(name, bool(passed), v, limit, detail)


def _sub_boxes(b: BoxPart) -> list[tuple[np.ndarray, np.ndarray]]:
    lo, hi = np.array(b.lo, dtype=np.float64), np.array(b.hi, dtype=np.float64)
    if b.window is None:
        return [(lo, hi)]
    a0, a1, b0, b1 = b.window
    out = []
    n_lo = lo[0]
    if b.window_n0 is not None:          # 홈: 바닥(창 아래 전체) + 홈 옆 벽
        n_lo = float(b.window_n0)
        if n_lo > lo[0]:
            out.append((lo.copy(), np.array([n_lo, hi[1], hi[2]])))
    for alo, ahi, blo, bhi in ((lo[1], a0, lo[2], hi[2]), (a1, hi[1], lo[2], hi[2]),
                               (a0, a1, lo[2], b0), (a0, a1, b1, hi[2])):
        if ahi > alo and bhi > blo:
            out.append((np.array([n_lo, alo, blo]), np.array([hi[0], ahi, bhi])))
    return out


def _box_depth(l1: np.ndarray, h1: np.ndarray, l2: np.ndarray, h2: np.ndarray) -> float:
    return float(np.min(np.minimum(h1, h2) - np.maximum(l1, l2)))


def _cyl_depth(asm: ChitAssembly, lo: np.ndarray, hi: np.ndarray, curved: bool = False) -> float:
    """팁 원기둥 ↔ 상자 겹침 깊이. curved면 상자 최근접점(축 거리 d ≤ r)의 팁 곡면 높이 apex + sag(d)를 팁 앞면으로
    본다(블록 PKG 층 상자, 계약 stage16b §5). 평팁이면 같은 값. 돌출 핀형은 핀과 몸통 두 원기둥 중 깊은 쪽이다."""
    tp = asm.tip
    if tp.pin_diameter > 0:
        body = dataclasses.replace(tp, apex_n=tp.apex_n + tp.pin_length, length=tp.length - tp.pin_length, cap_radius=None,
                                   pin_diameter=0.0, pin_length=0.0)
        pin = dataclasses.replace(tp, diameter=tp.pin_diameter, length=tp.pin_length, pin_diameter=0.0, pin_length=0.0)
        return max(_cyl_depth(dataclasses.replace(asm, tip=t), lo, hi, curved) for t in (pin, body))
    r = tp.diameter / 2.0
    da = max(lo[1] - tp.center_a, 0.0, tp.center_a - hi[1])
    db = max(lo[2] - tp.center_b, 0.0, tp.center_b - hi[2])
    front = tp.apex_n
    if curved and math.hypot(da, db) <= r:
        front = tp.apex_n + tip_rise(math.hypot(da, db), tp.cap_radius)
    dn = min(hi[0], tp.apex_n + tp.length) - max(lo[0], front)
    if da == 0.0 and db == 0.0:
        lat = r + min(tp.center_a - lo[1], hi[1] - tp.center_a, tp.center_b - lo[2], hi[2] - tp.center_b)
    else:
        lat = r - math.hypot(da, db)
    return float(min(dn, lat))


def _checks(c: _Ctx) -> tuple[CheckResult, ...]:
    asm: ChitAssembly = c.asm
    spec: ChitMeshSpec = c.spec
    tol = float(spec.gap_tolerance_mm)
    canon: np.ndarray = c.canon
    eidx: np.ndarray = c.eidx
    pidx: np.ndarray = c.pidx
    rows = c.part_rows
    out: list[CheckResult] = []

    sj, ar = c.sj, c.ar
    min_sj = float(sj.min()) if len(sj) else math.nan
    n_bad = int(np.count_nonzero(~(sj >= spec.min_scaled_jacobian)))
    out.append(_res("scaled_jacobian", n_bad == 0 and bool(np.all(sj > 0)), min_sj,
                    f">= {spec.min_scaled_jacobian}", f"bad_elements={n_bad}"))
    max_ar = float(ar.max()) if len(ar) else math.nan
    ar_ok = math.isfinite(max_ar) and max_ar <= spec.max_aspect_ratio * (1 + _AR_REL_TOL)
    out.append(_res("aspect_ratio", ar_ok, max_ar, f"<= {spec.max_aspect_ratio}",
                    "" if ar_ok else _close_edges(asm, spec, spec.max_aspect_ratio)))

    # ID 범위: 한도 안, rig ID와 겹치지 않음
    plan, counts = c.plan, c.counts
    bad_ids = []
    top = 0
    for kind in ID_KINDS:
        base, n = int(getattr(plan, kind)), int(counts[kind])
        end = base + max(n, 1) - 1
        top = max(top, end)
        if end > ID_LIMIT[kind]:
            bad_ids.append(f"{kind}: {end} > {ID_LIMIT[kind]}")
        if n > 0 and _overlaps(kind, base, n, [u for u in c.rig_use if u.kind == kind]):
            bad_ids.append(f"{kind}: [{base}, {end}] rig와 겹침")
    out.append(_res("id_range", not bad_ids, float(len(bad_ids)), "한도 안·rig ID와 겹침 0", ";".join(bad_ids)))

    # 파트별 정준 범위(메쉬 절점)
    def pnodes(k: int) -> np.ndarray:
        return canon[np.unique(eidx[pidx == k])]

    ranges = {k: (pnodes(k).min(axis=0), pnodes(k).max(axis=0)) for k in range(len(rows))}
    fixtures = [k for k in range(len(rows)) if rows[k][1] == "fixture"]
    pcb_k = next((k for k in range(len(rows)) if rows[k][1] == "board"), None)
    l0 = c.layer_first
    layers = list(range(l0, l0 + c.n_layers))
    front_side = asm.layer_n[1] > asm.layer_n[0]
    if pcb_k is not None:
        pcb_lo, pcb_hi = float(ranges[pcb_k][0][0]), float(ranges[pcb_k][1][0])
    else:                                   # 시험기 PCB(메쉬하지 않음): 조립의 정준 bbox
        assert asm.rig_board is not None
        pcb_lo, pcb_hi = float(asm.rig_board.lo[0]), float(asm.rig_board.hi[0])

    # tie_gap
    gaps: list[tuple[str, float]] = []
    for k in fixtures:
        gaps.append((f"{rows[k][0]}–장착면", float(ranges[k][0][0]) - 0.0))
    fix_top = max(float(ranges[k][1][0]) for k in fixtures) if fixtures else 0.0
    if pcb_k is not None:
        gaps.append(("pcb–고정구", pcb_lo - fix_top))
    # 패키지 전체(층 합집합)의 PCB 쪽 면. 적층은 layers[0]이 PCB 쪽이라 값이 같다(단계 9에서 일반화).
    if asm.direct:                          # 앞뒤 어느 쪽이든 가장 낮은 면이 충격면에 닿는다
        gaps.append(("패키지–시험기 충격면", min(float(ranges[k][0][0]) for k in layers) - pcb_hi))
    elif front_side:
        gaps.append(("패키지 바닥–pcb", min(float(ranges[k][0][0]) for k in layers) - pcb_hi))
    else:
        gaps.append(("패키지 바닥–pcb", pcb_lo - max(float(ranges[k][1][0]) for k in layers)))
    worst = max(abs(g) for _, g in gaps)
    out.append(_res("tie_gap", worst <= tol, worst, f"|Δn| <= {tol}",
                    ";".join(f"{n}={g:.6g}" for n, g in gaps)))

    # tip_gap: 메쉬 실측 vs 조립 설계값
    tip_k = c.tip_k
    apex = float(ranges[tip_k][0][0])
    if asm.target == "package":
        tgt = max(float(ranges[k][1][0]) for k in layers)
        tgt_design = max(b.hi[0] for b in asm.boxes if b.role == "layer")
    else:
        tgt = pcb_hi
        tgt_design = next(b.hi[0] for b in (*asm.boxes, *([asm.rig_board] if asm.rig_board else ()))
                          if b.role == "board")
    g_mesh = apex - tgt
    g_design = asm.tip.apex_n - float(tgt_design)
    if asm.blocks and asm.target == "package":
        g_mesh, g_design = _block_tip_gap(c, apex, layers)
    out.append(_res("tip_gap", abs(g_mesh - g_design) <= tol and g_mesh >= -tol, g_mesh,
                    f"|gap - {g_design:.6g}| <= {tol}", f"target={asm.target} gap={g_mesh:.6g}"))

    # penetration: 생성 파트끼리(상자: 창 제외 부분 상자, 팁: 원기둥)
    pen: list[str] = []
    worst_pen = -math.inf
    boxes = list(asm.boxes)
    subs = [_sub_boxes(b) for b in boxes]
    molds = {b.mold for b in asm.blocks if b.mold >= 0}
    owners = iter(_bodies(asm))
    body = [next(owners) if molds and b.role == "layer" else -1 for b in boxes]
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            if body[i] in molds and body[i] == body[j]:      # 몰딩과 안쪽 블록은 칸을 나눠 가진다(겹친 요소 없음)
                continue
            d = max(_box_depth(l1, h1, l2, h2) for l1, h1 in subs[i] for l2, h2 in subs[j])
            worst_pen = max(worst_pen, d)
            if d > tol:
                pen.append(f"{boxes[i].name}/{boxes[j].name}: {d:.6g}")
        curved = bool(asm.blocks) and boxes[i].role == "layer"
        d = max(_cyl_depth(asm, lo, hi, curved) for lo, hi in subs[i])
        worst_pen = max(worst_pen, d)
        if d > tol:
            pen.append(f"{boxes[i].name}/tip: {d:.6g}")
    out.append(_res("penetration", not pen, max(worst_pen, 0.0), f"겹침 깊이 <= {tol}", ";".join(pen)))

    # rig_clearance: 생성 파트 전역 bbox vs fixed rig 파트 bbox
    nodes: np.ndarray = c.nodes
    rig_msgs: list[str] = []
    worst_rig = -math.inf
    skipped = []
    gen = []
    for k in range(len(rows)):
        pts = nodes[np.unique(eidx[pidx == k])]
        gen.append((rows[k][0], pts.min(axis=0), pts.max(axis=0)))
    for rp in sorted(c.rig_parts, key=lambda p: p.pid):
        if rp.bbox is None:
            skipped.append(str(rp.pid))
            continue
        rl, rh = np.array(rp.bbox.lo, dtype=np.float64), np.array(rp.bbox.hi, dtype=np.float64)
        for name, gl, gh in gen:
            d = _box_depth(gl, gh, rl, rh)
            worst_rig = max(worst_rig, d)
            if d > tol:
                rig_msgs.append(f"{name}/{rp.pid}: {d:.6g}")
    detail = ";".join(rig_msgs + ([f"bbox 없음 건너뜀: {','.join(skipped)}"] if skipped else []))
    out.append(_res("rig_clearance", not rig_msgs, None if worst_rig == -math.inf else max(worst_rig, 0.0),
                    f"겹침 깊이 <= {tol}(장착면 면 접촉 허용)", detail))

    # rear_clearance
    if front_side or asm.direct:
        out.append(_res("rear_clearance", True, None, f">= {tol}",
                        "직접 부착: 해당 없음(지그·PCB 없음)" if asm.direct else "front: 해당 없음"))
    else:
        plo = np.array([min(b.lo[0] for b in boxes if b.role == "layer"),
                        *[min(b.lo[i] for b in boxes if b.role == "layer") for i in (1, 2)]])
        phi = np.array([max(b.hi[i] for b in boxes if b.role == "layer") for i in (0, 1, 2)])
        # 시험기 PCB를 쓰면 원점(장착면)과 지그가 시험기 쪽이라 rig_clearance가 본다
        clears: list[tuple[str, float]] = [] if asm.rig_board is not None else [("장착면", float(plo[0]))]
        floor_gap = ""                      # 음각 오프셋으로 둔 틈(메쉬에서 잰 값). 닿아 있으면 적지 않는다
        for b in boxes:
            if b.role != "fixture":
                continue
            if b.window is not None:
                a0, a1, b0, b1 = b.window
                lbl = f"{b.name} 창" if b.window_n0 is None else f"{b.name} 홈"
                clears.append((lbl, float(min(plo[1] - a0, a1 - phi[1], plo[2] - b0, b1 - phi[2]))))
                if b.window_n0 is not None:
                    gap = float(plo[0]) - float(b.window_n0)     # 홈 바닥 위 패키지(면 접촉 = 0)
                    if gap < -tol:
                        clears.append((f"{b.name} 홈 바닥", gap))
                    elif gap > tol:
                        top = min(float(ranges[k][0][0]) for k in layers)
                        floor_gap = f";패키지 윗면과 홈 바닥 틈={top - float(b.window_n0):.6g}"
            else:
                if min(b.hi[0], phi[0]) - max(b.lo[0], plo[0]) <= 0:
                    continue        # n 범위가 겹치지 않음
                sep = max(b.lo[1] - phi[1], plo[1] - b.hi[1], b.lo[2] - phi[2], plo[2] - b.hi[2])
                clears.append((b.name, float(sep)))
        if not clears:
            out.append(_res("rear_clearance", True, None, f">= {tol}", "시험기 지그: rig_clearance로 검사"))
        else:
            worst_c = min(v for _, v in clears)
            out.append(_res("rear_clearance", worst_c >= tol, worst_c, f">= {tol}",
                            ";".join(f"{n}={v:.6g}" for n, v in clears) + floor_gap))

    # 접합 층 경계 절점 공유(블록 PKG는 블록 안 경계만: (평탄 층 인덱스, 경계 n))
    bonded = c.bonded
    bad_if = []
    if asm.blocks:
        bounds = [(k, float(b.layer_n[j])) for b, rng in zip(asm.blocks, _layer_groups(asm))
                  for j, k in enumerate(rng) if j > 0 and b.mold < 0 and b.index not in molds]
        for m in sorted(molds):         # 오버몰드 덩어리: 같은 자리에 겹친 절점이 없어야 한다
            rows_m = [layers[i] for i, o in enumerate(_bodies(asm)) if o == m]
            if coincident_nodes(canon[np.unique(eidx[np.isin(pidx, rows_m)])]):
                bad_if.append(f"{asm.blocks[m].name}/" + "+".join(b.name for b in asm.blocks if b.mold == m))
    else:
        bounds = [(i, None) for i in range(1, len(layers))]
    for i, n_blk in bounds:
        if not bonded[i]:
            continue
        n_if = float(asm.layer_n[i]) if n_blk is None else n_blk
        lo_ids = set(np.unique(eidx[pidx == layers[i - 1]]).tolist())
        up_ids = set(np.unique(eidx[pidx == layers[i]]).tolist())
        lo_pl = {v for v in lo_ids if abs(canon[v, 0] - n_if) <= _PLANE_TOL}
        up_pl = {v for v in up_ids if abs(canon[v, 0] - n_if) <= _PLANE_TOL}
        if not lo_pl or lo_pl != up_pl:
            bad_if.append(f"{rows[layers[i - 1]][0]}/{rows[layers[i]][0]}")
    out.append(_res("shared_interface_nodes", not bad_if, float(len(bad_if)), "접합 경계 절점 집합 일치",
                    ",".join(bad_if)))
    if asm.blocks and c.draft is not None:      # 블록 경로에만 있는 항목(블록 없는 결과 목록은 그대로)
        abn = dataclasses.replace(c.draft, nodes=canon[:, [1, 2, 0]])     # PR A 검사 좌표: x = a, y = b, z = n
        idx = {int(v): k for k, v in enumerate(abn.node_ids.tolist())}
        sets = {s.name: s for s in abn.segment_sets}
        out.append(_check_tied(abn, None, idx, sets, blocks=_block_geoms(asm, c.plan.part + l0), rear=False))
        out.append(_check_inplane(abn, None, None, idx, targets=(spec.pkg_size_mm, spec.pkg_size_mm),
                                  hint=_close_edges(asm, spec, math.inf) or CHIT_INPLANE_HINT,
                                  skip=() if _balls(asm) is None else (c.plan.part + l0,)))
    return tuple(out)


def _block_tip_gap(c: _Ctx, apex: float, layers: Sequence[int]) -> tuple[float, float]:
    """블록 PKG 전면 tip_gap(계약 stage16b §5): 층 절점 중 팁 축 거리 ρ ≤ r + 1e-9인 절점의 apex_mesh + rise(ρ) − n
    최솟값(메쉬)과 설계 gap(꼭짓점 − apex 최대 항)."""
    tp = c.asm.tip
    pts = c.canon[np.unique(c.eidx[np.isin(c.pidx, list(layers))])]
    rho = np.hypot(pts[:, 1] - tp.center_a, pts[:, 2] - tp.center_b)
    near = rho <= tp.diameter / 2.0 + 1e-9
    if tp.cap_radius is None:
        rise = np.zeros(len(rho))
    else:
        R = float(tp.cap_radius)
        rise = R - np.sqrt(np.maximum(R * R - rho * rho, 0.0))
    if tp.pin_diameter > 0:
        rise = np.where(rho > tp.pin_diameter / 2.0 + 1e-9, tp.pin_length, rise)
    g_mesh = float((apex + rise[near] - pts[near, 0]).min()) if near.any() else math.inf
    best = contact_block(c.asm.blocks, tp.center_a, tp.center_b, tp.diameter, tp.cap_radius, _pin(tp))
    g_design = tp.apex_n - best[1] if best is not None else math.inf
    return g_mesh, g_design
