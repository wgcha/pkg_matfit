"""가져온 패키지 모델(`kind: imported`) DTO·장착면 검출·국소 좌표·재번호 순서 (단계 9). 순수 NumPy, IO 없음.

계약 stage9-package-import.md §1.2·§4·§5. 원본 메쉬는 stage8 `RigMesh`(conn (M,10), LS-DYNA 8슬롯 퇴화 패턴)다.
모든 좌표 변환은 적절 회전(행렬식 +1) + 평행이동이라 요소 절점 순서·부피 부호가 보존된다.
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np

from .errors import ErrorCode, Issue, MatfitError
from .rig import ELEMENT_KINDS, RigMaterial, RigMesh, RigModel
from .rig_surface import _element_faces

PackageKind = Literal["layered", "imported", "tape", "compression"]
PACKAGE_KINDS: tuple[str, ...] = ("layered", "imported", "tape", "compression")
MountFace = Literal["-z", "+z", "-x", "+x", "-y", "+y"]
MOUNT_FACES: tuple[str, ...] = ("-z", "+z", "-x", "+x", "-y", "+y")
LinkMode = Literal["link", "keep"]
ROTATIONS: tuple[int, ...] = (0, 90, 180, 270)
MAX_LINK_KEYS = 10
MOUNT_NORMAL_COS = math.cos(math.radians(5.0))
DEFAULT_KEEP_E = 1.0e4          # Mock 대리 모델: keep 파트 원본 E를 모를 때(MPa)
_KEY_RE = re.compile(r"^[a-z0-9_]+$")
_LINKABLE = ("*MAT_ELASTIC", "*MAT_001", "*MAT_PLASTIC_KINEMATIC", "*MAT_003", "*MAT_PIECEWISE_LINEAR_PLASTICITY",
             "*MAT_024")


@dataclass(frozen=True, slots=True)
class PartLink:
    pid: int
    mode: LinkMode
    material: str = ""                  # link면 재료 키


@dataclass(frozen=True, slots=True)
class ImportedPlacement:
    rotation_deg: Literal[0, 90, 180, 270] = 0
    offset_x_mm: float = 0.0
    offset_y_mm: float = 0.0


@dataclass(frozen=True, slots=True)
class ImportedPart:
    pid: int
    name: str
    mid: int
    secid: int
    n_elements: int
    element_kinds: tuple[str, ...]
    volume_mm3: float
    keep_e: float | None = None
    keep_pr: float | None = None
    keep_ro: float | None = None


@dataclass(frozen=True, slots=True)
class ImportedPackage:
    source_name: str
    source_sha256: str
    parts: tuple[ImportedPart, ...]
    links: tuple[PartLink, ...]          # PID 정렬, 모든 고체 파트 정확히 1번
    mount: MountFace = "-z"
    mount_auto: MountFace = "-z"
    mount_tol_mm: float = 0.0            # 0 = 자동 허용 오차
    placement: ImportedPlacement = ImportedPlacement()
    height_mm: float = 0.0               # 파생: 장착면 법선 방향 두께

    def link_of(self, pid: int) -> PartLink | None:
        return next((lk for lk in self.links if lk.pid == pid), None)

    def link_keys(self) -> tuple[str, ...]:
        return tuple(sorted({lk.material for lk in self.links if lk.mode == "link"}))


@dataclass(frozen=True, slots=True)
class MountCandidate:
    face: MountFace
    plane: float
    area_mm2: float
    n_segments: int
    pids: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class MountDetection:
    auto: MountFace
    tol_mm: float
    candidates: tuple[MountCandidate, ...]       # MOUNT_FACES 순서

    def candidate(self, face: str) -> MountCandidate | None:
        return next((c for c in self.candidates if c.face == face), None)


@dataclass(frozen=True, slots=True)
class LocalFrame:
    """국소 = rot @ 원본 + shift. x ∈ [ox, ox+L], y ∈ [oy, oy+W], z ∈ [0, H]."""
    rot: tuple[tuple[float, float, float], ...]
    shift: tuple[float, float, float]
    length_mm: float
    width_mm: float
    height_mm: float

    def apply(self, xyz: np.ndarray) -> np.ndarray:
        r = np.asarray(self.rot, dtype=np.float64)
        return np.asarray(xyz, dtype=np.float64) @ r.T + np.asarray(self.shift, dtype=np.float64)


@dataclass(frozen=True, eq=False, slots=True)
class ImportedRanks:
    """재번호 순서(계약 §4): 요소가 참조하는 원본 NID·EID·고체 PID 오름차순."""
    node_ids: np.ndarray
    element_ids: np.ndarray
    pids: np.ndarray


# ---------------------------------------------------------------- 회전

_MOUNT_ROT: dict[str, tuple[tuple[float, float, float], ...]] = {
    "-z": ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
    "+z": ((1.0, 0.0, 0.0), (0.0, -1.0, 0.0), (0.0, 0.0, -1.0)),
    "-x": ((0.0, 0.0, -1.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0)),
    "+x": ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0), (-1.0, 0.0, 0.0)),
    "-y": ((1.0, 0.0, 0.0), (0.0, 0.0, -1.0), (0.0, 1.0, 0.0)),
    "+y": ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, -1.0, 0.0)),
}
_DIRS: dict[str, tuple[float, float, float]] = {
    "-z": (0.0, 0.0, -1.0), "+z": (0.0, 0.0, 1.0), "-x": (-1.0, 0.0, 0.0),
    "+x": (1.0, 0.0, 0.0), "-y": (0.0, -1.0, 0.0), "+y": (0.0, 1.0, 0.0),
}


def mount_rotation(face: str) -> np.ndarray:
    """장착면 바깥 법선 d → −z 로 보내는 적절 회전(3×3)."""
    try:
        return np.array(_MOUNT_ROT[face], dtype=np.float64)
    except (KeyError, TypeError):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"알 수 없는 장착면: {face!r}") from None


def plane_rotation(deg: int) -> np.ndarray:
    if deg not in ROTATIONS:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"회전은 0·90·180·270만: {deg!r}")
    c, s = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}[int(deg)]
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]], dtype=np.float64)


# ---------------------------------------------------------------- 메쉬 보조

def _rows(mesh: RigMesh, ids: np.ndarray) -> np.ndarray:
    order = np.argsort(mesh.node_ids, kind="stable")
    pos = np.searchsorted(mesh.node_ids[order], ids)
    return order[np.clip(pos, 0, max(len(order) - 1, 0))]


def solid_mask(mesh: RigMesh) -> np.ndarray:
    """8절점 슬롯으로 표현되는 고체(hex8·penta6·tet4). tet10은 False."""
    return mesh.kinds != ELEMENT_KINDS.index("tet10")


def signed_volumes(nodes: np.ndarray, conn_rows: np.ndarray) -> np.ndarray:
    """8슬롯 요소(행 인덱스)의 부호 있는 부피(6사면체 분할, 퇴화 패턴도 정확)."""
    p = np.asarray(nodes, dtype=np.float64)[np.asarray(conn_rows, dtype=np.int64)]
    vol = np.zeros(p.shape[0])
    for a, b, c, d in ((0, 1, 2, 6), (0, 2, 3, 6), (0, 3, 7, 6), (0, 7, 4, 6), (0, 4, 5, 6), (0, 5, 1, 6)):
        vol += np.einsum("ij,ij->i", np.cross(p[:, b] - p[:, a], p[:, c] - p[:, a]), p[:, d] - p[:, a]) / 6.0
    return vol


def element_rows(mesh: RigMesh) -> np.ndarray:
    """요소 8슬롯 절점 ID → nodes 행 인덱스 (M,8)."""
    return _rows(mesh, mesh.conn[:, :8])


def boundary_faces(mesh: RigMesh) -> tuple[np.ndarray, np.ndarray]:
    """패키지 전체에서 한 번만 나오는 요소 면: (F,4) 원본 NID(삼각형 n4=n3), 면별 PID."""
    if mesh.element_ids.size == 0:
        return np.zeros((0, 4), dtype=np.int64), np.zeros(0, dtype=np.int64)
    faces, fpid = _element_faces(mesh.conn, mesh.kinds, mesh.element_part_ids)
    key = np.sort(faces, axis=1)
    tri = key[:, 2] == key[:, 3]
    key[tri, 3] = -1
    key = np.ascontiguousarray(key)
    view = key.view(np.dtype((np.void, key.dtype.itemsize * 4))).ravel()
    _, inv, cnt = np.unique(view, return_inverse=True, return_counts=True)
    once = cnt[inv.ravel()] == 1
    return faces[once], fpid[once]


def _face_geom(mesh: RigMesh, faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """면 바깥 법선(단위)·면적. 사각형은 대각선 외적, 삼각형(n4=n3)도 같은 식."""
    p = mesh.nodes[_rows(mesh, faces)]
    nrm = 0.5 * np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1])
    area = np.linalg.norm(nrm, axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        unit = np.where(area[:, None] > 0, nrm / area[:, None], 0.0)
    return unit, area


def auto_tol(mesh: RigMesh) -> float:
    if mesh.nodes.size == 0:
        return 1e-3
    diag = float(np.linalg.norm(mesh.nodes.max(axis=0) - mesh.nodes.min(axis=0)))
    return max(1e-3, 1e-4 * diag)


def _segments_for(mesh: RigMesh, faces: np.ndarray, fpid: np.ndarray, unit: np.ndarray, area: np.ndarray,
                  face: str, tol: float) -> tuple[np.ndarray, float, float, tuple[int, ...]]:
    d = np.asarray(_DIRS[face], dtype=np.float64)
    used = np.unique(mesh.conn[solid_mask(mesh)][:, :8])
    used = used[used > 0]
    pts = mesh.nodes[_rows(mesh, used)]
    s = float((pts @ d).max()) if len(pts) else 0.0
    if not len(faces):
        return np.zeros((0, 4), dtype=np.int64), 0.0, s, ()
    fp = mesh.nodes[_rows(mesh, faces)] @ d                    # (F,4)
    on = np.all(np.abs(fp - s) <= tol, axis=1) & (unit @ d >= MOUNT_NORMAL_COS)
    return faces[on], float(area[on].sum()), s, tuple(sorted({int(v) for v in fpid[on].tolist()}))


SOLDER_SIDE_AREA_RATIO = 0.5    # 두께 축 두 면 중 한쪽 면적이 다른 쪽의 이 비율 미만이면 그쪽 = 솔더볼 끝면(장착면)


def thickness_axis(mesh: RigMesh) -> str:
    """고체 절점 bbox가 가장 얇은 축("x"·"y"·"z"). z가 가장 얇거나 동률이면 "z"(사내 관례 z 위 우선)."""
    used = np.unique(mesh.conn[solid_mask(mesh)][:, :8])
    used = used[used > 0]
    if not used.size:
        return "z"
    pts = mesh.nodes[_rows(mesh, used)]
    ext = pts.max(axis=0) - pts.min(axis=0)
    if ext[2] <= min(ext[0], ext[1]):
        return "z"
    return "x" if ext[0] <= ext[1] else "y"


def detect_mount(mesh: RigMesh, tol_mm: float = 0.0) -> MountDetection:
    """장착면 후보 6방향(계약 §5). 자동 = 두께 축(bbox가 가장 얇은 축)의 면.

    두께 축이 z면 지금 관례대로 −z(세그먼트가 있으면). x·y면(충격 축이 x인 시험기 모델에서 잘라 온 패키지 등)
    그 축의 두 면 중 면적이 확연히 작은 면(솔더볼 끝면, < 다른 면 × 0.5), 비슷하면 − 방향. 두께 축 면에 세그먼트가
    없으면(기울어진 모델) 6방향 중 면적 최대(동률 표 순서)."""
    tol = float(tol_mm) if tol_mm and tol_mm > 0 else auto_tol(mesh)
    faces, fpid = boundary_faces(mesh)
    unit, area = _face_geom(mesh, faces) if len(faces) else (np.zeros((0, 3)), np.zeros(0))
    cands = []
    for f in MOUNT_FACES:
        segs, a, s, pids = _segments_for(mesh, faces, fpid, unit, area, f, tol)
        cands.append(MountCandidate(f, float(s), float(a), int(len(segs)), pids))  # type: ignore[arg-type]
    by = {c.face: c for c in cands}
    axis = thickness_axis(mesh)
    neg, pos = by[f"-{axis}"], by[f"+{axis}"]
    if axis == "z" and neg.n_segments > 0:
        auto = neg.face
    elif axis != "z" and neg.n_segments > 0 and pos.n_segments > 0:
        auto = pos.face if pos.area_mm2 < SOLDER_SIDE_AREA_RATIO * neg.area_mm2 else neg.face
    elif axis != "z" and (neg.n_segments > 0 or pos.n_segments > 0):
        auto = neg.face if neg.n_segments > 0 else pos.face
    else:
        best = max(cands, key=lambda c: (c.area_mm2, -MOUNT_FACES.index(c.face)))
        auto = best.face if best.n_segments > 0 else "-z"
    return MountDetection(auto, tol, tuple(cands))  # type: ignore[arg-type]


def side_mount_suspect(length_mm: float, width_mm: float, height_mm: float) -> bool:
    """배치 뒤 높이가 가로·세로 중 작은 쪽보다 크다 = 장착면이 옆면으로 잡혔을 가능성(패키지는 납작하다)."""
    return float(height_mm) > min(float(length_mm), float(width_mm))


def mount_segments(mesh: RigMesh, face: str, tol_mm: float = 0.0, *,
                   boundary: tuple[np.ndarray, np.ndarray] | None = None) -> tuple[np.ndarray, float]:
    """장착 세그먼트 (K,4) 원본 NID(바깥 법선 = d, 삼각형 n4=n3)와 면적. 0개 → INVALID_INPUT.
    `boundary` = 이미 구한 `boundary_faces(mesh)`(같은 메쉬의 바깥 면을 두 번 구하지 않게, 결과는 같다)."""
    if face not in MOUNT_FACES:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"알 수 없는 장착면: {face!r}")
    tol = float(tol_mm) if tol_mm and tol_mm > 0 else auto_tol(mesh)
    faces, fpid = boundary if boundary is not None else boundary_faces(mesh)
    unit, area = _face_geom(mesh, faces) if len(faces) else (np.zeros((0, 3)), np.zeros(0))
    segs, a, _, _ = _segments_for(mesh, faces, fpid, unit, area, face, tol)
    if not len(segs):
        raise MatfitError(ErrorCode.INVALID_INPUT, f"장착면 {face}에 외부 면 세그먼트가 없다(허용 오차 {tol:g} mm)",
                          issues=(Issue(ErrorCode.INVALID_INPUT, "package.imported.mount",
                                        f"장착면 {face}에 세그먼트 없음"),))
    return segs, a


# ---------------------------------------------------------------- 국소 좌표

def local_frame(mesh: RigMesh, face: str, placement: ImportedPlacement) -> LocalFrame:
    """원본 → 국소(장착면 z=0, 위 +z, 회전 뒤 bbox 최소 x·y = 0, 그다음 오프셋)."""
    rot = plane_rotation(int(placement.rotation_deg)) @ mount_rotation(face)
    used = np.unique(mesh.conn[solid_mask(mesh)][:, :8])
    used = used[used > 0]
    if not used.size:
        raise MatfitError(ErrorCode.INVALID_INPUT, "가져온 패키지에 고체 요소가 없다")
    q = mesh.nodes[_rows(mesh, used)] @ rot.T
    lo, hi = q.min(axis=0), q.max(axis=0)
    ox, oy = float(placement.offset_x_mm), float(placement.offset_y_mm)
    shift = (-float(lo[0]) + ox, -float(lo[1]) + oy, -float(lo[2]))
    ext = hi - lo
    return LocalFrame(tuple(tuple(float(v) for v in row) for row in rot), shift,  # type: ignore[arg-type]
                      float(ext[0]), float(ext[1]), float(ext[2]))


def imported_ranks(mesh: RigMesh) -> ImportedRanks:
    sel = solid_mask(mesh)
    conn = mesh.conn[sel][:, :8]
    nids = np.unique(conn[conn > 0])
    return ImportedRanks(nids.astype(np.int64), np.sort(mesh.element_ids[sel]).astype(np.int64),
                         np.unique(mesh.element_part_ids[sel]).astype(np.int64))


# ---------------------------------------------------------------- 연결·요약

def normalize_key(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", str(text).strip().lower()).strip("_")
    return s[:40]


def part_volumes(mesh: RigMesh) -> dict[int, float]:
    sel = solid_mask(mesh)
    vol = signed_volumes(mesh.nodes, _rows(mesh, mesh.conn[sel][:, :8]))
    out: dict[int, float] = {}
    for pid, v in zip(mesh.element_part_ids[sel].tolist(), vol.tolist()):
        out[int(pid)] = out.get(int(pid), 0.0) + float(v)
    return out


def imported_parts(model: RigModel, mesh: RigMesh) -> tuple[ImportedPart, ...]:
    """고체 요소가 있는 파트 요약(PID 정렬). keep_e·pr·ro는 탄성형 원본 카드에서만."""
    vols = part_volumes(mesh)
    mats = {m.mid: m for m in model.materials}
    out = []
    for p in sorted(model.parts, key=lambda q: q.pid):
        if p.pid not in vols:
            continue
        m = mats.get(p.mid)
        out.append(ImportedPart(int(p.pid), p.name.strip(), int(p.mid), int(p.secid), int(p.n_elements),
                                tuple(p.element_kinds), float(vols[p.pid]),
                                None if m is None else m.e, None if m is None else m.pr,
                                None if m is None else m.ro))
    return tuple(out)


def _linkable(m: RigMaterial | None) -> bool:
    if m is None:
        return False
    kw = m.keyword.upper()
    base = kw[:-len("_TITLE")] if kw.endswith("_TITLE") else kw
    return base in _LINKABLE


def default_links(model: RigModel, parts: Sequence[ImportedPart]) -> tuple[tuple[PartLink, ...], tuple[Issue, ...]]:
    """기본 연결(계약 §2-5): 탄성·소성 원본 재료 → link(키 = 재료 제목, 없으면 파트 이름 정규화),
    같은 원본 MID는 같은 키. 강체·카드 없음 → keep. 키 > 10개면 11번째부터 keep(경고)."""
    mats = {m.mid: m for m in model.materials}
    key_of_mid: dict[int, str] = {}
    proposed: dict[int, str | None] = {}
    for p in parts:
        m = mats.get(p.mid)
        if not _linkable(m):
            proposed[p.pid] = None
            continue
        if p.mid not in key_of_mid:
            key = normalize_key(m.title) if m is not None and m.title.strip() else normalize_key(p.name)
            key_of_mid[p.mid] = key or f"m{p.mid}"
        proposed[p.pid] = key_of_mid[p.mid]
    keys = sorted({k for k in proposed.values() if k})
    allowed = set(keys[:MAX_LINK_KEYS])
    issues: list[Issue] = []
    if len(keys) > MAX_LINK_KEYS:
        issues.append(Issue(ErrorCode.INVALID_INPUT, "package.imported.links",
                            f"연결 재료 이름 {len(keys)}개 > {MAX_LINK_KEYS}: {keys[MAX_LINK_KEYS:]}는 keep", "warning"))
    links = tuple(PartLink(pid, "link", k) if k in allowed else PartLink(pid, "keep", "")  # type: ignore[arg-type]
                  for pid, k in sorted(proposed.items()))
    return links, tuple(issues)


def validate_imported_config(imp: ImportedPackage, length_mm: float, width_mm: float) -> tuple[Issue, ...]:
    """연결·장착면·배치 검사(계약 §1.3-5). 경로 package.imported.*."""
    issues: list[Issue] = []

    def bad(path: str, msg: str) -> None:
        issues.append(Issue(ErrorCode.INVALID_INPUT, f"package.imported.{path}", msg))

    pids = [p.pid for p in imp.parts]
    lpids = [lk.pid for lk in imp.links]
    if sorted(lpids) != sorted(pids) or len(set(lpids)) != len(lpids):
        bad("links", "연결은 모든 고체 파트 PID를 정확히 한 번씩 가져야 한다")
    for lk in imp.links:
        if lk.mode not in ("link", "keep"):
            bad(f"links.{lk.pid}", f"알 수 없는 연결 방식: {lk.mode!r}")
        elif lk.mode == "link" and not (isinstance(lk.material, str) and _KEY_RE.match(lk.material)):
            bad(f"links.{lk.pid}", f"재료 이름 형식 오류: {lk.material!r}")
    keys = imp.link_keys()
    if not keys:
        bad("links", "최적화 대상 재료에 연결(link)된 파트가 1개 이상 필요하다")
    if len(keys) > MAX_LINK_KEYS:
        bad("links", f"연결 재료 이름은 최대 {MAX_LINK_KEYS}개: {len(keys)}")
    if imp.mount not in MOUNT_FACES:
        bad("mount", f"알 수 없는 장착면: {imp.mount!r}")
    if not (isinstance(imp.mount_tol_mm, (int, float)) and math.isfinite(imp.mount_tol_mm)
            and imp.mount_tol_mm >= 0):
        bad("mount_tol_mm", "0 이상 유한값이어야 한다")
    pl = imp.placement
    if pl.rotation_deg not in ROTATIONS:
        bad("placement.rotation_deg", f"0·90·180·270만: {pl.rotation_deg!r}")
    for f in ("offset_x_mm", "offset_y_mm"):
        v = getattr(pl, f)
        if not (isinstance(v, (int, float)) and math.isfinite(v)):
            bad(f"placement.{f}", "유한값이어야 한다")
    for name, v in (("height_mm", imp.height_mm), ("length_mm", length_mm), ("width_mm", width_mm)):
        if not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
            bad(name, f"양수여야 한다(파생값): {v!r}")
    if not isinstance(imp.source_sha256, str) or not re.match(r"^[0-9a-f]{64}$", imp.source_sha256):
        bad("source_sha256", "원본 파일 식별값(sha256) 형식 오류")
    return tuple(issues)


def unit_warnings(length_mm: float, width_mm: float, height_mm: float,
                  materials: Sequence[RigMaterial]) -> tuple[Issue, ...]:
    """단위계 의심 신호(계약 §2-4). 모두 warning."""
    out: list[Issue] = []

    def warn(msg: str) -> None:
        out.append(Issue(ErrorCode.INVALID_INPUT, "package.import.units", msg, "warning"))

    for name, v in (("가로", length_mm), ("세로", width_mm), ("높이", height_mm)):
        if v < 0.05 or v > 200.0:
            warn(f"패키지 {name} {v:.6g} mm — ton-mm-s 단위가 맞는지 확인(m·μm 의심)")
    for m in materials:
        if m.ro is not None and not (1e-11 <= m.ro <= 1e-7):
            warn(f"MID {m.mid} RO {m.ro:.6g} — t/mm^3 범위(1e-11~1e-7) 밖")
        if m.e is not None and not (1.0 <= m.e <= 1e7):
            warn(f"MID {m.mid} E {m.e:.6g} — MPa 범위(1~1e7) 밖")
    return tuple(out)


def link_map(links: Sequence[PartLink]) -> Mapping[int, PartLink]:
    return {lk.pid: lk for lk in links}


def preview_surface(mesh: RigMesh, face: str, placement: ImportedPlacement, tol_mm: float = 0.0
                    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """미리보기용 외부 면(국소 좌표): (절점 (N,3), 면 (F,4) 행 인덱스, 면별 PID, 장착면 여부)."""
    faces, fpid = boundary_faces(mesh)
    frame = local_frame(mesh, face, placement)
    nodes = frame.apply(mesh.nodes)
    rows = _rows(mesh, faces) if len(faces) else np.zeros((0, 4), dtype=np.int64)
    mount = np.zeros(len(faces), dtype=bool)
    if len(faces):
        unit, area = _face_geom(mesh, faces)
        tol = float(tol_mm) if tol_mm and tol_mm > 0 else auto_tol(mesh)
        segs, _, _, _ = _segments_for(mesh, faces, fpid, unit, area, face, tol)
        key = {tuple(r) for r in segs.tolist()}
        mount = np.array([tuple(r) in key for r in faces.tolist()], dtype=bool)
    return nodes, rows, fpid, mount


PACKAGES_DIR = "inputs/packages"
PACKAGE_SOURCE_FILE = "package.k"
PACKAGE_MESH_FILE = "mesh.npz"
PACKAGE_MODEL_FILE = "model.json"


def package_store_dir(package_id: str, source_sha256: str) -> str:
    """원본 보관 폴더(계약 §1.4): `inputs/packages/<package_id>/<sha[:12]>/`."""
    return f"{PACKAGES_DIR}/{package_id}/{source_sha256[:12]}"


def package_source_rel(package_id: str, source_sha256: str) -> str:
    return f"{package_store_dir(package_id, source_sha256)}/{PACKAGE_SOURCE_FILE}"
