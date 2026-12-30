"""시험기 위에 놓는 부품의 메쉬 조각(상자·팁)과 생성 ID 배정(계약 stage28-tape-impact §4). 순수 NumPy, 결정적.

소형충격(`chit_mesh`)이 쓰고, 같은 시험기를 쓰는 다른 시험도 부를 수 있다. 좌표는 정준 (n, a, b)이고 요소 절점 1–4 = 낮은 n 면
(+n에서 보아 반시계), 5–8 = 높은 n 면이다. 시험의 조립 형상은 모른다: 팁은 `TipPart`와 메쉬 사양의 `tip_*` 값만 읽는다.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from .chit_spec import ChitMeshSpec, IdPlan, TipPart
from .errors import ErrorCode, MatfitError
from .mesh import MeshResult
from .rig import IdUse

ID_KINDS: tuple[str, ...] = ("node", "element", "part", "mid", "secid", "set", "contact")
DEFAULT_ID_BASE: Mapping[str, int] = {
    "node": 90_000_001, "element": 90_000_001, "part": 9_000_001, "mid": 9_000_001,
    "secid": 9_000_001, "set": 9_000_001, "contact": 9_001,
}
_I8 = 99_999_999
_I10 = 9_999_999_999
ID_LIMIT: Mapping[str, int] = {"node": _I8, "element": _I8, "part": _I8, "mid": _I10,
                               "secid": _I10, "set": _I10, "contact": _I10}
_RANGE_KINDS = ("node", "element")


# ---------------------------------------------------------------- ID

def _overlaps(kind: str, base: int, count: int, uses: Sequence[IdUse]) -> bool:
    end = base + count - 1
    for u in uses:
        if u.count <= 0 and not u.ids:
            continue
        if kind in _RANGE_KINDS or not u.ids:
            if u.lo <= end and u.hi >= base:
                return True
        elif any(base <= i <= end for i in u.ids):
            return True
    return False


def resolve_ids(requested: IdPlan, counts: Mapping[str, int], use: Sequence[IdUse]) -> IdPlan:
    """요청 기저(0 = 기본 기저)를 rig ID와 겹치지 않게 확정한다. 겹침 판정은 node·element = 범위,
    그 밖 = 실제 ID 집합(없으면 범위). 겹치면 rig 최대값 위 다음 1,000,000 배수 + 1(contact 1,000).
    필드 한도(node·element·part i8, 나머지 i10)를 넘으면 MESH_INVALID."""
    out: dict[str, int] = {}
    for kind in ID_KINDS:
        n = int(counts.get(kind, 0))
        req = int(getattr(requested, kind))
        if n < 0 or req < 0:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"ID {kind}: 음수 요청/개수 {req}/{n}")
        base = req if req > 0 else DEFAULT_ID_BASE[kind]
        uses = [u for u in use if u.kind == kind]
        if n > 0 and _overlaps(kind, base, n, uses):
            step = 1_000 if kind == "contact" else 1_000_000
            top = max(max(u.hi for u in uses), max((max(u.ids) for u in uses if u.ids), default=0))
            base = (top // step + 1) * step + 1
        if base + max(n, 1) - 1 > ID_LIMIT[kind]:
            raise MatfitError(ErrorCode.MESH_INVALID,
                              f"ID {kind}: 기저 {base} + {n}개가 필드 한도 {ID_LIMIT[kind]}를 넘는다",
                              detail=(("kind", kind), ("base", str(base)), ("count", str(n))))
        out[kind] = base
    return IdPlan(**out)


# ---------------------------------------------------------------- 격자 상자

def _axis(lo: float, hi: float, size: float, breaks: Sequence[float] = (), min_n: int = 1) -> np.ndarray:
    """[lo, hi] 격자점(breaks를 격자선에 포함). 구간마다 max(1, ceil(길이/size)); 전체 최소 min_n."""
    pts = sorted({float(lo), float(hi), *(float(b) for b in breaks if lo < b < hi)})
    total = max(1, math.ceil((hi - lo) / size - 1e-9))
    if len(pts) == 2 and total < min_n:
        total = min_n
    out: list[np.ndarray] = []
    for a, b in zip(pts[:-1], pts[1:]):
        n = max(1, math.ceil((b - a) / size - 1e-9))
        if len(pts) == 2:
            n = max(n, min_n)
        seg = np.linspace(a, b, n + 1)
        seg[0], seg[-1] = a, b
        out.append(seg if not out else seg[1:])
    return np.concatenate(out)


def _box_block(ns: np.ndarray, as_: np.ndarray, bs: np.ndarray,
               window: tuple[float, float, float, float] | None, window_n0: float | None = None
               ) -> tuple[np.ndarray, np.ndarray]:
    """구조 격자 상자: (정준 절점 (N,3), hexa (M,8) 지역 인덱스). window 셀은 지우고 고아 절점 제거.
    window_n0이 있으면 n 중심이 그보다 큰 셀만 지운다(홈, 바닥 유지)."""
    nn, na, nb = len(ns), len(as_), len(bs)
    N, A, B = np.meshgrid(ns, as_, bs, indexing="ij")
    pts = np.stack([N.ravel(), A.ravel(), B.ravel()], axis=1)

    def nid(i: np.ndarray, j: np.ndarray, k: np.ndarray) -> np.ndarray:
        return (i * na + j) * nb + k

    I, J, K = np.meshgrid(np.arange(nn - 1), np.arange(na - 1), np.arange(nb - 1), indexing="ij")
    I, J, K = I.ravel(), J.ravel(), K.ravel()
    hexa = np.stack([nid(I, J, K), nid(I, J + 1, K), nid(I, J + 1, K + 1), nid(I, J, K + 1),
                     nid(I + 1, J, K), nid(I + 1, J + 1, K), nid(I + 1, J + 1, K + 1), nid(I + 1, J, K + 1)],
                    axis=1)
    if window is not None:
        a0, a1, b0, b1 = window
        ac = (as_[J] + as_[J + 1]) / 2
        bc = (bs[K] + bs[K + 1]) / 2
        cut = (ac > a0) & (ac < a1) & (bc > b0) & (bc < b1)
        if window_n0 is not None:
            cut &= (ns[I] + ns[I + 1]) / 2 > window_n0
        keep = ~cut
        hexa = hexa[keep]
        used = np.unique(hexa)
        remap = np.full(len(pts), -1, dtype=np.int64)
        remap[used] = np.arange(len(used))
        pts, hexa = pts[used], remap[hexa]
    return pts, hexa.astype(np.int64)


# ---------------------------------------------------------------- 팁

def _disk(r: float, q: int, m: int, core_fraction: float, rings_at: Sequence[float] | None = None
          ) -> tuple[np.ndarray, np.ndarray, int]:
    """원형 단면 butterfly(O-grid): 중심 정사각형(반대각 = core_fraction·r, q×q) + 링 4개(q×m).
    rings_at = 고리 m개의 자리(0 = 정사각형 둘레, 1 = 원), None이면 같은 간격.
    반환 (점 (K,2) 국소 a·b, 사각형 (F,4) 반시계, 중심 점 인덱스)."""
    s = core_fraction * r / math.sqrt(2.0)
    t = np.linspace(-s, s, q + 1)
    t[0], t[-1], t[q // 2] = -s, s, 0.0
    X, Y = np.meshgrid(t, t, indexing="xy")             # 행 j(y), 열 i(x)
    core = np.stack([X.ravel(), Y.ravel()], axis=1)

    def cid(i: int, j: int) -> int:
        return j * (q + 1) + i

    quads: list[list[int]] = []
    for j in range(q):
        for i in range(q):
            quads.append([cid(i, j), cid(i + 1, j), cid(i + 1, j + 1), cid(i, j + 1)])
    perim = ([cid(i, 0) for i in range(q)] + [cid(q, j) for j in range(q)]
             + [cid(q - i, q) for i in range(q)] + [cid(0, q - j) for j in range(q)])
    npm = 4 * q
    theta = -0.75 * math.pi + np.arange(npm) * (0.5 * math.pi / q)
    circ = r * np.stack([np.cos(theta), np.sin(theta)], axis=1)
    circ[np.abs(circ) < 1e-12 * r] = 0.0
    sq = core[perim]
    rings = [sq + (circ - sq) * f for f in (rings_at or [k / m for k in range(1, m + 1)])]
    rings[-1] = circ
    pts = np.concatenate([core] + rings)
    n_core = len(core)

    def rid(k: int, p: int) -> int:
        p %= npm
        return perim[p] if k == 0 else n_core + (k - 1) * npm + p

    for k in range(m):
        for p in range(npm):
            quads.append([rid(k, p), rid(k + 1, p), rid(k + 1, p + 1), rid(k, p + 1)])
    qa = np.array(quads, dtype=np.int64)
    # 반시계(+n에서 보아)로 맞춘다
    P = pts[qa]
    area = 0.5 * np.sum(P[:, :, 0] * np.roll(P[:, :, 1], -1, axis=1)
                        - np.roll(P[:, :, 0], -1, axis=1) * P[:, :, 1], axis=1)
    qa[area < 0] = qa[area < 0][:, ::-1]
    return pts, qa, cid(q // 2, q // 2)


TIP_MAX_DIVISIONS = 96                 # 자동 분할 상한(사분면·반경 각각)
TIP_GROWTH = 1.25                      # 앞면 첫 층 → 축 방향 크기까지 층 두께 증가비


@dataclass(frozen=True, slots=True)
class TipMeshPlan:
    """팁 메쉬 계획(메쉬·UI 표시 공용): 실제 분할, 층 경계 τ(0 = 앞면, 1 = 뒷면), 요소 수·최소 길이."""
    quadrant_divisions: int
    radial_divisions: int
    tau: tuple[float, ...]
    target_size_mm: float | None          # 곡면 목표 크기(크기·각도 중 작은 값), 끄면 None
    capped: bool                          # 자동 분할이 상한에 걸렸다
    quads_per_layer: int
    elements: int
    min_edge_mm: float                    # 대략값: 앞면 층 두께·곡면 면 내 크기 중 최소
    rim_facet_deg: float                  # 원주 한 칸 각(360 / 원주 분할)
    cap_facet_deg: float | None           # 곡면 가장자리 이웃 면 법선 각(평팁 None)


def _tip_divisions(diameter: float, cap_radius: float | None,
                   spec: ChitMeshSpec) -> tuple[int, int, float | None, bool]:
    """팁 단면 분할: (사분면, 반경, 곡면 목표 크기, 상한에 걸림)."""
    r = float(diameter) / 2.0
    q, m = int(spec.tip_quadrant_divisions), int(spec.tip_radial_divisions)
    s = float(spec.tip_core_fraction) * r / math.sqrt(2.0)
    R = None if not cap_radius else float(cap_radius)
    targets = []
    if spec.tip_cap_size_mm > 0:
        targets.append(float(spec.tip_cap_size_mm))
    if spec.tip_cap_angle_deg > 0 and R is not None:
        targets.append(R * math.radians(float(spec.tip_cap_angle_deg)))
    h = min(targets) if targets else None
    capped = False
    if h is not None and h > 0:
        q_need = max(math.ceil(math.pi * r / (2.0 * h) - 1e-9), math.ceil(2.0 * s / h - 1e-9))
        q_need += q_need % 2                                  # 중심 절점(이력 절점)이 있으려면 짝수
        m_need = math.ceil((r - s) / h - 1e-9)
        capped = q_need > TIP_MAX_DIVISIONS or m_need > TIP_MAX_DIVISIONS
        q = max(q, min(q_need, TIP_MAX_DIVISIONS))
        m = max(m, min(m_need, TIP_MAX_DIVISIONS))
    return q, m, h, capped


def tip_mesh_plan(diameter: float, length: float, cap_radius: float | None, spec: ChitMeshSpec) -> TipMeshPlan:
    r = float(diameter) / 2.0
    q, m, h, capped = _tip_divisions(diameter, cap_radius, spec)
    s = float(spec.tip_core_fraction) * r / math.sqrt(2.0)
    R = None if not cap_radius else float(cap_radius)
    L = float(length)
    amax = float(spec.tip_axial_size_mm)
    if spec.tip_front_size_mm > 0 and spec.tip_front_size_mm < amax:
        th, t = [], float(spec.tip_front_size_mm)
        while sum(th) + t < L - 1e-9:
            th.append(t)
            t = min(t * TIP_GROWTH, amax)
        rest = L - sum(th)
        if th and rest < 0.5 * th[-1]:
            th[-1] += rest                                    # 너무 얇은 마지막 층은 앞 층에 합친다
        else:
            th.append(rest)
        z = np.concatenate([[0.0], np.cumsum(th)])
        tau = tuple(float(v) for v in z / z[-1])
    else:
        nz = max(1, math.ceil(L / amax - 1e-9))
        tau = tuple(lv / nz for lv in range(nz + 1))
    nz = len(tau) - 1
    qpl = q * q + 4 * q * m
    inplane = min(math.pi * r / (2.0 * q), 2.0 * s / q, (r - s) / m) if r > 0 else 0.0
    first = (tau[1] - tau[0]) * L if nz else L
    cap_deg = None
    if R is not None and R > 0:
        cap_deg = math.degrees(max(math.pi * r / (2.0 * q), (r - s) / m) / R)
    return TipMeshPlan(q, m, tau, h, capped, qpl, qpl * nz, min(inplane, first), 360.0 / (4 * q), cap_deg)


def _tip_block(tp: TipPart, spec: ChitMeshSpec) -> tuple[np.ndarray, np.ndarray, int, np.ndarray]:
    """팁: (정준 절점, hexa, 뒷면 중심 지역 인덱스, 앞면 사각형(바깥 −n) 지역 인덱스)."""
    r = tp.diameter / 2.0
    plan = tip_mesh_plan(tp.diameter, tp.length, tp.cap_radius, spec)
    q, m = plan.quadrant_divisions, plan.radial_divisions
    pts2, quads, center = _disk(r, q, m, float(spec.tip_core_fraction))
    K = len(pts2)
    rho = np.hypot(pts2[:, 0], pts2[:, 1])
    if tp.cap_radius is None:
        sag = np.zeros(K)
    else:
        R = float(tp.cap_radius)
        sag = R - np.sqrt(np.maximum(R * R - rho * rho, 0.0))
    nz = len(plan.tau) - 1
    front = tp.apex_n + sag
    back = tp.apex_n + tp.length
    layers = []
    for lv in range(nz + 1):
        tau = plan.tau[lv]
        n = front + (back - front) * tau if lv < nz else np.full(K, back)
        layers.append(np.stack([n, tp.center_a + pts2[:, 0], tp.center_b + pts2[:, 1]], axis=1))
    pts = np.concatenate(layers)
    hexa = np.concatenate([np.concatenate([quads + lv * K, quads + (lv + 1) * K], axis=1)
                           for lv in range(nz)]).astype(np.int64)
    front_faces = quads[:, ::-1].copy()                 # 바깥 법선 −n
    return pts, hexa, nz * K + center, front_faces


# ---------------------------------------------------------------- 부피

def _fix_orientation(pts: np.ndarray, hexa: np.ndarray) -> np.ndarray:
    """안전장치: 부피가 음수인 요소는 아래·위 면을 바꾼다(정상 생성이면 바뀌는 요소 없음)."""
    if not len(hexa):
        return hexa
    vol = _hex_volumes(pts, hexa)
    flip = vol < 0
    if flip.any():
        hexa = hexa.copy()
        hexa[flip] = np.concatenate([hexa[flip][:, 4:], hexa[flip][:, :4]], axis=1)
    return hexa


_G = 1.0 / math.sqrt(3.0)
_SIGN = np.array([[-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1],
                  [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1]], dtype=np.float64)


def _hex_volumes(nodes: np.ndarray, hexa: np.ndarray) -> np.ndarray:
    """3선형 육면체 부피(2×2×2 Gauss, 정확). hexa는 nodes 행 인덱스."""
    X = np.asarray(nodes, dtype=np.float64)[hexa]            # (M,8,3)
    vol = np.zeros(len(hexa))
    for gx in (-_G, _G):
        for gy in (-_G, _G):
            for gz in (-_G, _G):
                g = np.array([gx, gy, gz])
                # dN/dξ (8,3)
                f = 1.0 + _SIGN * g                          # (8,3)
                dN = np.empty((8, 3))
                dN[:, 0] = _SIGN[:, 0] * f[:, 1] * f[:, 2] / 8.0
                dN[:, 1] = _SIGN[:, 1] * f[:, 0] * f[:, 2] / 8.0
                dN[:, 2] = _SIGN[:, 2] * f[:, 0] * f[:, 1] / 8.0
                J = np.einsum("mki,kj->mij", X, dN)          # (M,3,3): J[i,j] = dx_i/dξ_j
                vol += np.linalg.det(J)
    return vol


def part_volume(mesh: MeshResult, part_id: int) -> float:
    """파트 체적(mm^3, 3선형 요소 정확 적분). 없는 파트 → 0."""
    mask = mesh.element_part_ids == int(part_id)
    if not mask.any():
        return 0.0
    order = np.argsort(mesh.node_ids, kind="stable")
    pos = order[np.searchsorted(mesh.node_ids, mesh.elements[mask], sorter=order)]
    return float(_hex_volumes(mesh.nodes, pos).sum())
