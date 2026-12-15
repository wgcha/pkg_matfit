"""CHIT 파라미터 형상: 초기 사양 추출·사양 검사·조립 형상 (단계 8, Q2). 순수 계산, IO 없음.

좌표는 정준 (n, a, b)(계약 stage8-chit.md §4). 원점 = 장착 중심(`RigInterface.mount_center`)을
장착 기준면(n0 = `mount_face`)에 투영한 점이라 장착면은 n = 0이다. 모든 a·b 오프셋은 이 원점 기준이고,
패키지 중심 = `PlacementSpec` 오프셋, 팁 축 = 패키지 중심 + `TipSpec` 오프셋.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

from .chit_spec import (
    BoxPart,
    ChitAssembly,
    ChitMeshSpec,
    ChitSpec,
    ElasticSpec,
    LoadType,
    PcbSpec,
    PlacementSpec,
    PlateSpec,
    RigRecipe,
    Side,
    SupportSpec,
    TipPart,
    TipSpec,
)
from .curves import FlexureGeometry
from .errors import ErrorCode, Issue, MatfitError
from .geometry import Geometry, PackageSpec, package_height, validate_package
from .rig import (
    IMPACT_AXES,
    Bbox,
    RigConfig,
    RigMaterial,
    RigPart,
    Vec3,
    frame,
    mount_face,
    suggest_roles,
    to_canonical,
)
from .specimens import ImpactorSpec
from .tests import TestSetup
from .package_import import side_mount_suspect

# 재료 카드가 없을 때 쓰는 알루미늄(E MPa, ν, ρ t/mm^3)
DEFAULT_ELASTIC = ElasticSpec(7.0e4, 0.33, 2.7e-9)
DEFAULT_GAP_MM = 0.01

# 파트 이름(모델 안 PartInfo.name·BoxPart.name). 층은 패키지 층 이름을 그대로 쓴다.
SUPPORT_L, SUPPORT_R, PLATE, PCB, TIP = "jig_support_l", "jig_support_r", "bending_jig", "pcb", "tip"
IMPORTED_BOX = "imported_package"      # 단계 9: 가져온 패키지 외곽 상자 이름(조립 형상)


def _r6(v: float) -> float:
    return float(round(float(v), 6))


def _fin(x: object) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _pos(x: object) -> bool:
    return _fin(x) and x > 0  # type: ignore[operator]


# ---------------------------------------------------------------- 정준 좌표 보조

def _mount_part(config: RigConfig, rig_parts: Sequence[RigPart]) -> RigPart:
    pid = config.interface.mount_pid
    for p in rig_parts:
        if p.pid == pid:
            if p.bbox is None:
                raise MatfitError(ErrorCode.INVALID_INPUT, f"장착 파트 {pid}에 bbox가 없다")
            return p
    raise MatfitError(ErrorCode.INVALID_INPUT, f"장착 파트 {pid}가 rig 파트 목록에 없다")


def assembly_origin(config: RigConfig, mount: RigPart) -> Vec3:
    """원점(전역) = mount_center의 n 성분을 장착 기준면 n0로 바꾼 점. 축 성분만 정확히 바꾼다."""
    axis = config.interface.impact_axis
    e_n = frame(axis)[0]
    i = int(np.argmax(np.abs(e_n)))
    s = 1.0 if e_n[i] > 0 else -1.0
    o = [float(v) for v in config.interface.mount_center]
    o[i] = s * mount_face(mount, axis)
    return (o[0], o[1], o[2])


def canonical_bbox(axis: str, origin: Vec3, bbox: Bbox) -> tuple[np.ndarray, np.ndarray]:
    """전역 bbox → 정준 (lo, hi). 프레임이 부호 있는 축 순열이라 두 꼭짓점만 바꾸면 된다."""
    pts = to_canonical(axis, origin, np.array([bbox.lo, bbox.hi], dtype=np.float64))  # type: ignore[arg-type]
    return pts.min(axis=0), pts.max(axis=0)


def package_extent(spec: ChitSpec, pkg: PackageSpec) -> tuple[float, float]:
    """패키지의 정준 (a 폭, b 폭). rotation 0: 길이→a, 폭→b. 90: 교환."""
    if spec.placement.rotation_deg == 90:
        return float(pkg.width_mm), float(pkg.length_mm)
    return float(pkg.length_mm), float(pkg.width_mm)


def _local_offsets(pkg: PackageSpec) -> tuple[float, float]:
    imp = pkg.imported
    if pkg.kind == "imported" and imp is not None:
        return float(imp.placement.offset_x_mm), float(imp.placement.offset_y_mm)
    return 0.0, 0.0


def local_to_canonical(spec: ChitSpec, pkg: PackageSpec, n0: float, xyz: np.ndarray) -> np.ndarray:
    """패키지 국소 (x, y, z) → 정준 (n, a, b) (계약 stage8 §4 식). n0 = PCB 쪽 장착면 n(layer_n[0]).
    front: n = n0 + z, b = cb + v / rear: n = n0 − z, b = cb − v. rotation 90은 먼저 z +90°."""
    p = np.asarray(xyz, dtype=np.float64).reshape(-1, 3)
    dx = p[:, 0] - float(pkg.length_mm) / 2.0
    dy = p[:, 1] - float(pkg.width_mm) / 2.0
    if spec.placement.rotation_deg == 90:
        u, v = -dy, dx
    else:
        u, v = dx, dy
    s = 1.0 if spec.side == "front" else -1.0
    ca, cb = float(spec.placement.offset_a_mm), float(spec.placement.offset_b_mm)
    return np.stack([float(n0) + s * p[:, 2], ca + u, cb + s * v], axis=1)


def package_footprint(spec: ChitSpec, pkg: PackageSpec) -> tuple[float, float, float, float]:
    """패키지 외곽 (a0, a1, b0, b1). imported는 국소 오프셋 포함(단계 9)."""
    ox, oy = _local_offsets(pkg)
    L, W = float(pkg.length_mm), float(pkg.width_mm)
    corners = np.array([[ox + x, oy + y, 0.0] for x in (0.0, L) for y in (0.0, W)])
    c = local_to_canonical(spec, pkg, 0.0, corners)
    return float(c[:, 1].min()), float(c[:, 1].max()), float(c[:, 2].min()), float(c[:, 2].max())


# ---------------------------------------------------------------- 초기 사양

def rig_board_candidate(rig_parts: Sequence[RigPart], roles: dict[int, str] | Sequence[tuple[int, str]]) -> int:
    """시험기 PCB 사용 여부: replace `PCB*`가 없고 fixed `PCB*`(bbox 있음)가 있으면 그 PID(가장 작은 것), 아니면 0."""
    role = dict(roles)

    def pcb(p: RigPart) -> bool:
        return p.name.strip().upper().startswith("PCB") and p.bbox is not None

    if any(pcb(p) and role.get(p.pid) == "replace" for p in rig_parts):
        return 0
    fixed = sorted(p.pid for p in rig_parts if pcb(p) and role.get(p.pid) == "fixed")
    return int(fixed[0]) if fixed else 0


def default_spec(rig_parts: Sequence[RigPart], config: RigConfig, load_type: LoadType, side: Side,
                 materials: Sequence[RigMaterial] = ()) -> ChitSpec:
    """replace 파트 bbox(정준)에서 초기 ChitSpec. 해당 파트가 없으면 고정 기본값(요약본 치수).

    replace PCB가 없고 fixed PCB* 파트가 있으면 시험기 지그·PCB를 그대로 쓴다(`rig_board_pid`): PCB 치수·재료는
    그 파트에서 읽어 참고값으로 채우고, 지그·PCB는 만들지 않는다.

    지지: 두께 = n 폭, 폭 = a 폭, 길이 = b 폭, span = a 중심 간격. 받침판 = BENDING_JIG. PCB = PCB*.
    팁: 지름 = round(max(a폭, b폭), 3), 길이 = n 폭, 캡 반경 100, gap = 팁 n 최솟값 − PCB 앞면 n
    (≤ 0이면 0.01). 패키지는 팁 축 아래에 놓는다(배치 오프셋 = 팁 중심, 팁 오프셋 0).
    """
    axis = config.interface.impact_axis
    mount = _mount_part(config, rig_parts)
    origin = assembly_origin(config, mount)
    roles = dict(config.roles) or dict(suggest_roles(rig_parts))
    replace = [p for p in sorted(rig_parts, key=lambda q: q.pid)
               if roles.get(p.pid) == "replace" and p.bbox is not None]
    mats = {m.mid: m for m in materials}

    def find(prefix: str) -> list[RigPart]:
        return [p for p in replace if p.name.strip().upper().startswith(prefix)]

    def mat(part: RigPart) -> ElasticSpec:
        m = mats.get(part.mid)
        if (m is not None and m.keyword.strip().upper().startswith("*MAT_ELASTIC")
                and _pos(m.e) and _fin(m.pr) and 0 <= m.pr < 0.5 and _pos(m.ro)):  # type: ignore[operator]
            return ElasticSpec(float(m.e), float(m.pr), float(m.ro))  # type: ignore[arg-type]
        return DEFAULT_ELASTIC

    def box(part: RigPart) -> tuple[np.ndarray, np.ndarray]:
        return canonical_bbox(axis, origin, part.bbox)  # type: ignore[arg-type]

    sups = find("JIG_SUPPORT")
    if len(sups) >= 2:
        pair = sorted(sups[:2], key=lambda p: float(box(p)[0][1] + box(p)[1][1]))
        (l_lo, l_hi), (r_lo, r_hi) = box(pair[0]), box(pair[1])
        ca_l, ca_r = (l_lo[1] + l_hi[1]) / 2, (r_lo[1] + r_hi[1]) / 2
        cb = ((l_lo[2] + l_hi[2]) / 2 + (r_lo[2] + r_hi[2]) / 2) / 2
        supports = SupportSpec(
            thickness_mm=_r6(l_hi[0] - l_lo[0]), width_mm=_r6(l_hi[1] - l_lo[1]),
            length_mm=_r6(l_hi[2] - l_lo[2]), span_mm=_r6(ca_r - ca_l), material=mat(pair[0]),
            offset_a_mm=_r6((ca_l + ca_r) / 2), offset_b_mm=_r6(cb))
    else:
        supports = SupportSpec(5.0, 10.0, 60.0, 40.0, DEFAULT_ELASTIC)

    plates = find("BENDING_JIG")
    if plates:
        lo, hi = box(plates[0])
        plate = PlateSpec(thickness_mm=_r6(hi[0] - lo[0]), size_a_mm=_r6(hi[1] - lo[1]),
                          size_b_mm=_r6(hi[2] - lo[2]), material=mat(plates[0]),
                          offset_a_mm=_r6((lo[1] + hi[1]) / 2), offset_b_mm=_r6((lo[2] + hi[2]) / 2))
    else:
        plate = PlateSpec(7.0, 50.0, 50.0, DEFAULT_ELASTIC)

    pcbs = find("PCB")
    pcb_front: float | None = None
    rig_board_pid = rig_board_candidate(rig_parts, roles)
    if rig_board_pid:                   # PCB를 고정으로 남김: 시험기 지그·PCB를 그대로 쓴다
        pcbs = [p for p in rig_parts if p.pid == rig_board_pid]
    if pcbs:
        lo, hi = box(pcbs[0])
        pcb = PcbSpec(thickness_mm=_r6(hi[0] - lo[0]), size_a_mm=_r6(hi[1] - lo[1]),
                      size_b_mm=_r6(hi[2] - lo[2]), material=mat(pcbs[0]),
                      offset_a_mm=_r6((lo[1] + hi[1]) / 2), offset_b_mm=_r6((lo[2] + hi[2]) / 2))
        pcb_front = float(hi[0])
    else:
        pcb = PcbSpec(0.8, 50.0, 60.0, DEFAULT_ELASTIC)

    tips = find("TIP")
    if tips:
        lo, hi = box(tips[0])
        gap = DEFAULT_GAP_MM
        if pcb_front is not None and _r6(lo[0] - pcb_front) > 0:
            gap = _r6(lo[0] - pcb_front)
        tip = TipSpec(diameter_mm=float(round(max(hi[1] - lo[1], hi[2] - lo[2]), 3)),
                      length_mm=_r6(hi[0] - lo[0]), cap_radius_mm=100.0,
                      material=ImpactorSpec("aluminum"), initial_gap_mm=gap)
        placement = PlacementSpec(offset_a_mm=_r6((lo[1] + hi[1]) / 2), offset_b_mm=_r6((lo[2] + hi[2]) / 2))
    else:
        tip = TipSpec(20.0, 60.0, 100.0, ImpactorSpec("aluminum"))
        placement = PlacementSpec(offset_a_mm=pcb.offset_a_mm, offset_b_mm=pcb.offset_b_mm)

    if rig_board_pid and not tips:      # 팁도 고정이면 패키지는 시험기 PCB 중심에
        placement = PlacementSpec(offset_a_mm=pcb.offset_a_mm, offset_b_mm=pcb.offset_b_mm)
    return ChitSpec(load_type=load_type, side=side, supports=supports, plate=plate, pcb=pcb,
                    placement=placement, tip=tip, rig_board_pid=rig_board_pid)


# 새 초안의 메쉬 기본값: 팁 곡면이 매끄럽도록(곡면 1 mm·3°, 앞면 첫 층 0.25 mm → 축 2 mm까지 증가).
# ChitMeshSpec() 기본값(끔)은 예전 레시피 메쉬를 그대로 두기 위한 것이다.
NEW_DRAFT_MESH = ChitMeshSpec(tip_axial_size_mm=2.0, tip_cap_size_mm=1.0, tip_cap_angle_deg=3.0,
                              tip_front_size_mm=0.25)


# ---------------------------------------------------------------- 사양 검사

# 다단 블록 PKG(단계 16 PR A)는 소형충격에서 거절한다(PR B에서 푼다)
BLOCK_CHIT_UNSUPPORTED_MSG = "블록 적층 PKG는 소형충격에서 아직 지원하지 않는다(다음 단계)"


def _block_rejection() -> Issue:
    return Issue(ErrorCode.INVALID_INPUT, "package.blocks", BLOCK_CHIT_UNSUPPORTED_MSG)


def validate_chit(spec: ChitSpec, pkg: PackageSpec) -> tuple[Issue, ...]:
    """ChitSpec + 패키지 검사(오류 = INVALID_INPUT, 경로 "chit.<필드>" / "package.<필드>")."""
    issues: list[Issue] = list(validate_package(pkg))
    if getattr(pkg, "blocks", ()):
        issues.append(_block_rejection())

    def bad(path: str, msg: str) -> None:
        issues.append(Issue(ErrorCode.INVALID_INPUT, f"chit.{path}", msg))

    def need_pos(obj: object, path: str, fields: Sequence[str]) -> None:
        for f in fields:
            if not _pos(getattr(obj, f)):
                bad(f"{path}.{f}", f"양수 유한값이어야 한다: {getattr(obj, f)!r}")

    def need_fin(obj: object, path: str, fields: Sequence[str]) -> None:
        for f in fields:
            if not _fin(getattr(obj, f)):
                bad(f"{path}.{f}", f"유한값이어야 한다: {getattr(obj, f)!r}")

    def elastic(m: ElasticSpec, path: str) -> None:
        need_pos(m, path, ("e_mpa", "rho"))
        if not (_fin(m.nu) and 0 <= m.nu < 0.5):
            bad(f"{path}.nu", f"0 ≤ ν < 0.5여야 한다: {m.nu!r}")

    if spec.load_type not in ("compression", "bending"):
        bad("load_type", f"알 수 없는 하중 조건: {spec.load_type!r}")
    if spec.side not in ("front", "rear"):
        bad("side", f"알 수 없는 면: {spec.side!r}")

    s, p = spec.supports, spec.plate
    if s is not None:
        need_pos(s, "supports", ("thickness_mm", "width_mm", "length_mm", "span_mm"))
        need_fin(s, "supports", ("offset_a_mm", "offset_b_mm"))
        elastic(s.material, "supports.material")
        if _pos(s.span_mm) and _pos(s.width_mm) and s.span_mm <= s.width_mm:
            bad("supports.span_mm", "span은 지지 폭보다 커야 한다(두 지지가 겹친다)")
    if p is not None:
        need_pos(p, "plate", ("thickness_mm", "size_a_mm", "size_b_mm"))
        need_fin(p, "plate", ("offset_a_mm", "offset_b_mm"))
        elastic(p.material, "plate.material")
        if not (_fin(p.pocket_clearance_mm) and p.pocket_clearance_mm >= 0):
            bad("plate.pocket_clearance_mm", "0 이상이어야 한다")
        if not _pos(p.groove_width_mm):
            bad("plate.groove_width_mm", "0보다 커야 한다")
    if spec.load_type == "bending" and s is None:
        bad("supports", "bending에는 지지(supports)가 필요하다")
    if spec.load_type == "compression" and p is None:
        bad("plate", "compression에는 받침판(plate)이 필요하다")

    need_pos(spec.pcb, "pcb", ("thickness_mm", "size_a_mm", "size_b_mm"))
    need_fin(spec.pcb, "pcb", ("offset_a_mm", "offset_b_mm"))
    elastic(spec.pcb.material, "pcb.material")

    need_fin(spec.placement, "placement", ("offset_a_mm", "offset_b_mm"))
    if spec.placement.rotation_deg not in (0, 90):
        bad("placement.rotation_deg", f"0 또는 90이어야 한다: {spec.placement.rotation_deg!r}")

    t = spec.tip
    need_pos(t, "tip", ("diameter_mm", "length_mm"))
    need_fin(t, "tip", ("offset_a_mm", "offset_b_mm"))
    if not (_fin(t.initial_gap_mm) and t.initial_gap_mm >= 0):
        bad("tip.initial_gap_mm", f"0 이상이어야 한다: {t.initial_gap_mm!r}")
    if t.cap_radius_mm is not None:
        if not _pos(t.cap_radius_mm):
            bad("tip.cap_radius_mm", "양수이거나 None(평팁)이어야 한다")
        elif _pos(t.diameter_mm) and t.cap_radius_mm < t.diameter_mm / 2:
            bad("tip.cap_radius_mm", "구면 캡 반경은 팁 반지름 이상이어야 한다")

    m = spec.mesh
    need_pos(m, "mesh", ("fixture_size_mm", "pcb_size_mm", "pkg_size_mm", "pkg_max_size_n_mm",
                         "tip_axial_size_mm", "max_aspect_ratio"))
    for f in ("pcb_min_layers", "min_elements_per_layer", "tip_radial_divisions"):
        v = getattr(m, f)
        if not (isinstance(v, int) and not isinstance(v, bool) and v >= 1):
            bad(f"mesh.{f}", f"1 이상 정수여야 한다: {v!r}")
    q = m.tip_quadrant_divisions
    if not (isinstance(q, int) and not isinstance(q, bool) and q >= 2 and q % 2 == 0):
        bad("mesh.tip_quadrant_divisions", f"2 이상 짝수여야 한다: {q!r}")
    for f in ("tip_cap_size_mm", "tip_cap_angle_deg", "tip_front_size_mm"):
        if not (_fin(getattr(m, f)) and getattr(m, f) >= 0):
            bad(f"mesh.{f}", "0(끔) 이상이어야 한다")
    if _fin(m.tip_cap_angle_deg) and m.tip_cap_angle_deg >= 45:
        bad("mesh.tip_cap_angle_deg", "45° 미만이어야 한다")
    if not (_fin(m.tip_core_fraction) and 0 < m.tip_core_fraction < 1):
        bad("mesh.tip_core_fraction", "0과 1 사이여야 한다")
    if not (_fin(m.min_scaled_jacobian) and -1 <= m.min_scaled_jacobian < 1):
        bad("mesh.min_scaled_jacobian", "-1 이상 1 미만이어야 한다")
    if not (_fin(m.gap_tolerance_mm) and m.gap_tolerance_mm >= 0):
        bad("mesh.gap_tolerance_mm", "0 이상이어야 한다")
    if m.solid_elform not in (1, 2, -1):
        bad("mesh.solid_elform", f"1, 2, -1 중 하나여야 한다: {m.solid_elform!r}")
    if not (_fin(spec.contacts.friction) and spec.contacts.friction >= 0):
        bad("contacts.friction", "0 이상이어야 한다")
    if spec.contacts.board not in ("tied", "automatic"):
        bad("contacts.board", f"알 수 없는 값: {spec.contacts.board!r}")
    if spec.output_dt_s is not None and not _pos(spec.output_dt_s):
        bad("output_dt_s", "양수이거나 None이어야 한다")

    if issues:      # 아래 배치 검사는 값이 모두 유효할 때만
        return tuple(issues)

    tol = float(m.gap_tolerance_mm)
    H = sum(float(la.thickness_mm) for la in pkg.layers)
    pa, pb = package_extent(spec, pkg)
    ca, cb = float(spec.placement.offset_a_mm), float(spec.placement.offset_b_mm)
    pkg_a = (ca - pa / 2, ca + pa / 2)
    pkg_b = (cb - pb / 2, cb + pb / 2)
    if pkg.kind == "imported":          # 단계 9: 국소 오프셋을 반영한 실제 외곽
        H = package_height(pkg)
        a0, a1, b0, b1 = package_footprint(spec, pkg)
        pkg_a, pkg_b = (a0, a1), (b0, b1)
    if spec.rig_board_pid > 0:          # 시험기 PCB·지그 사용: 외곽·간섭은 조립(시험기 PCB bbox)·메쉬 검사가 본다
        return tuple(issues)
    pcb = spec.pcb
    if (pkg_a[0] < pcb.offset_a_mm - pcb.size_a_mm / 2 - tol or pkg_a[1] > pcb.offset_a_mm + pcb.size_a_mm / 2 + tol
            or pkg_b[0] < pcb.offset_b_mm - pcb.size_b_mm / 2 - tol
            or pkg_b[1] > pcb.offset_b_mm + pcb.size_b_mm / 2 + tol):
        bad("placement", "패키지 외곽이 PCB 밖으로 나간다")

    if spec.side == "rear" and spec.load_type == "compression" and p is not None:
        if not p.pocket:
            bad("plate.pocket", "rear·compression은 받침판 홈이 필요하다(pocket=False면 패키지가 받침판과 겹친다)")
        elif _pos(p.groove_width_mm):
            g0, g1 = groove_span_a(p, pkg_a)
            if g0 < p.offset_a_mm - p.size_a_mm / 2 - 1e-9 or g1 > p.offset_a_mm + p.size_a_mm / 2 + 1e-9:
                bad("plate.groove_width_mm", "홈(패키지 a 중심 ± 폭/2)이 받침판 a 범위를 넘는다")
            if pkg_a[0] < g0 + tol or pkg_a[1] > g1 - tol:
                bad("plate.groove_width_mm",
                    f"홈 폭 {p.groove_width_mm:.6g} mm가 패키지 a 폭 {pkg_a[1] - pkg_a[0]:.6g} mm + 2×허용차보다 좁다")
        if H > p.thickness_mm - tol:
            bad("plate.thickness_mm",
                f"rear·compression: 홈 깊이(패키지 높이) {H:.6g} mm가 받침판 두께 {p.thickness_mm:.6g} mm 이상이라 홈 "
                f"바닥이 남지 않는다 — 받침판 두께를 {H + tol:.6g} mm보다 크게 하라"
                + _side_mount_hint(pkg, H))
    if spec.side == "rear" and spec.load_type == "bending" and s is not None:
        if H > s.thickness_mm - tol:
            bad("supports.thickness_mm",
                f"rear·bending: 패키지 높이 {H:.6g} mm > 지지 두께 {s.thickness_mm:.6g} − {tol:g}"
                + _side_mount_hint(pkg, H))
        inner = (s.offset_a_mm - s.span_mm / 2 + s.width_mm / 2, s.offset_a_mm + s.span_mm / 2 - s.width_mm / 2)
        if pkg_a[0] < inner[0] + tol or pkg_a[1] > inner[1] - tol:
            bad("placement", "rear·bending: 패키지가 두 지지 사이에 들어가지 않는다")
    return tuple(issues)


def _side_mount_hint(pkg: PackageSpec, H: float) -> str:
    """가져온 모델 높이가 가로·세로보다 크면(장착면이 옆면으로 잡힘) 고칠 곳 안내. 아니면 ""."""
    if pkg.kind != "imported" or not side_mount_suspect(pkg.length_mm, pkg.width_mm, H):
        return ""
    return (f" · 가져온 모델 높이가 가로·세로({float(pkg.length_mm):.6g} × {float(pkg.width_mm):.6g} mm)보다 크다: "
            "장착면이 옆면으로 잡힌 것 같다 — PKG 탭 '장착면'에서 두께 방향 면(솔더볼 쪽)을 고르라")


# ---------------------------------------------------------------- 조립

def groove_span_a(plate: PlateSpec, pkg_a: tuple[float, float]) -> tuple[float, float]:
    """후면 압축 받침판 홈의 a 범위: 패키지 a 중심 ± groove_width/2."""
    c = (float(pkg_a[0]) + float(pkg_a[1])) / 2
    w = float(plate.groove_width_mm) / 2
    return c - w, c + w


def build_assembly(config: RigConfig, rig_parts: Sequence[RigPart], spec: ChitSpec,
                   pkg: PackageSpec) -> ChitAssembly:
    """정준 좌표 조립 형상. 검사 오류 → INVALID_INPUT(issues)."""
    if getattr(pkg, "blocks", ()):
        raise MatfitError(ErrorCode.INVALID_INPUT, BLOCK_CHIT_UNSUPPORTED_MSG, issues=(_block_rejection(),))
    if config.interface.impact_axis not in IMPACT_AXES:
        frame(config.interface.impact_axis)          # INVALID_INPUT
    issues = tuple(i for i in validate_chit(spec, pkg) if i.severity == "error")
    if issues:
        raise MatfitError(ErrorCode.INVALID_INPUT, "CHIT 사양이 올바르지 않다", issues=issues)
    mount = _mount_part(config, rig_parts)
    origin = assembly_origin(config, mount)

    boxes: list[BoxPart] = []
    pa, pb = package_extent(spec, pkg)
    ca, cb = float(spec.placement.offset_a_mm), float(spec.placement.offset_b_mm)
    rig_board: BoxPart | None = None
    if spec.rig_board_pid > 0:
        bp = next((q for q in rig_parts if q.pid == spec.rig_board_pid), None)
        if bp is None or bp.bbox is None:
            raise MatfitError(ErrorCode.INVALID_INPUT,
                              f"시험기 PCB 파트 {spec.rig_board_pid}가 고정 파트에 없거나 bbox가 없다",
                              issues=(Issue(ErrorCode.INVALID_INPUT, "chit.rig_board_pid", "고정 PCB 파트가 아니다"),))
        blo, bhi = canonical_bbox(config.interface.impact_axis, origin, bp.bbox)
        rig_board = BoxPart(f"rig_pcb_{bp.pid}", "board", f"rig:{bp.pid}", tuple(float(v) for v in blo),  # type: ignore[arg-type]
                            tuple(float(v) for v in bhi))  # type: ignore[arg-type]
        pcb_bot, pcb_top = float(blo[0]), float(bhi[0])
        if pkg.kind == "imported":
            fa0, fa1, fb0, fb1 = package_footprint(spec, pkg)
        else:
            fa0, fa1, fb0, fb1 = ca - pa / 2, ca + pa / 2, cb - pb / 2, cb + pb / 2
        tol = float(spec.mesh.gap_tolerance_mm)
        if fa0 < blo[1] - tol or fa1 > bhi[1] + tol or fb0 < blo[2] - tol or fb1 > bhi[2] + tol:
            raise MatfitError(ErrorCode.INVALID_INPUT, "패키지 외곽이 시험기 PCB 밖으로 나간다",
                              issues=(Issue(ErrorCode.INVALID_INPUT, "chit.placement", "패키지가 시험기 PCB 밖"),))
    elif spec.load_type == "compression":
        p = spec.plate
        assert p is not None
        a0, a1 = p.offset_a_mm - p.size_a_mm / 2, p.offset_a_mm + p.size_a_mm / 2
        b0, b1 = p.offset_b_mm - p.size_b_mm / 2, p.offset_b_mm + p.size_b_mm / 2
        window, window_n0 = None, None
        if spec.side == "rear":       # 윗면 홈: a = 패키지 중심 ± 폭/2, b = 받침판 전체, 깊이 = 패키지 높이
            if pkg.kind == "imported":
                fa0, fa1, _fb0, _fb1 = package_footprint(spec, pkg)
                h = package_height(pkg)
            else:
                fa0, fa1 = ca - pa / 2, ca + pa / 2
                h = sum(float(la.thickness_mm) for la in pkg.layers)
            g0, g1 = groove_span_a(p, (fa0, fa1))
            window = (g0, g1, b0, b1)
            window_n0 = float(p.thickness_mm) - h
        boxes.append(BoxPart(PLATE, "fixture", f"fixture:{PLATE}", (0.0, a0, b0),
                             (float(p.thickness_mm), a1, b1), window, window_n0))
        base_top = float(p.thickness_mm)
    else:
        s = spec.supports
        assert s is not None
        t = float(s.thickness_mm)
        b0, b1 = s.offset_b_mm - s.length_mm / 2, s.offset_b_mm + s.length_mm / 2
        for name, sgn in ((SUPPORT_L, -1.0), (SUPPORT_R, 1.0)):
            c = s.offset_a_mm + sgn * s.span_mm / 2
            boxes.append(BoxPart(name, "fixture", f"fixture:{name}", (0.0, c - s.width_mm / 2, b0),
                                 (t, c + s.width_mm / 2, b1)))
        base_top = t

    if rig_board is None:
        pcb = spec.pcb
        pcb_bot, pcb_top = base_top, base_top + float(pcb.thickness_mm)
        boxes.append(BoxPart(PCB, "board", f"fixture:{PCB}",
                             (pcb_bot, pcb.offset_a_mm - pcb.size_a_mm / 2, pcb.offset_b_mm - pcb.size_b_mm / 2),
                             (pcb_top, pcb.offset_a_mm + pcb.size_a_mm / 2, pcb.offset_b_mm + pcb.size_b_mm / 2)))

    z = [0.0]
    if pkg.kind == "imported":          # 단계 9: 가져온 모델 전체를 외곽 상자 하나로(검사·대리 모델용)
        z.append(package_height(pkg))
    else:
        for la in pkg.layers:
            z.append(z[-1] + float(la.thickness_mm))
    if spec.side == "front":
        layer_n = tuple(pcb_top + zz for zz in z)
        target_n, target = layer_n[-1], "package"
    else:
        layer_n = tuple(pcb_bot - zz for zz in z)
        target_n, target = pcb_top, "pcb"
    if pkg.kind == "imported":
        a0, a1, b0, b1 = package_footprint(spec, pkg)
        n0, n1 = sorted((layer_n[0], layer_n[1]))
        boxes.append(BoxPart(IMPORTED_BOX, "layer", f"imported:{pkg.package_id}", (n0, a0, b0), (n1, a1, b1)))
    for k, la in enumerate(pkg.layers if pkg.kind != "imported" else ()):
        n0, n1 = sorted((layer_n[k], layer_n[k + 1]))
        boxes.append(BoxPart(la.name, "layer", la.material, (n0, ca - pa / 2, cb - pb / 2),
                             (n1, ca + pa / 2, cb + pb / 2)))

    t = spec.tip
    tip = TipPart(apex_n=target_n + float(t.initial_gap_mm), center_a=ca + float(t.offset_a_mm),
                  center_b=cb + float(t.offset_b_mm), diameter=float(t.diameter_mm),
                  length=float(t.length_mm),
                  cap_radius=None if t.cap_radius_mm is None else float(t.cap_radius_mm))
    return ChitAssembly(axis=config.interface.impact_axis, origin=origin, boxes=tuple(boxes), tip=tip,
                        layer_n=layer_n, target=target, mount_pid=int(mount.pid),  # type: ignore[arg-type]
                        rig_board=rig_board)


def chit_geometry(recipe: RigRecipe, setup: TestSetup) -> Geometry:
    """레시피 → Geometry(chit=조립 형상). layers는 패키지 순서 그대로(layers[0] = PCB에 붙는 층)."""
    spec, pkg = recipe.chit, recipe.package
    asm = build_assembly(recipe.rig, recipe.rig_parts, spec, pkg)
    z = [0.0]
    for la in pkg.layers:
        z.append(z[-1] + float(la.thickness_mm))
    if spec.load_type == "bending" and spec.supports is not None:
        span = float(spec.supports.span_mm - spec.supports.width_mm)
    else:
        span = float(spec.pcb.size_a_mm)
    return Geometry(
        package_id=pkg.package_id,
        test_id=setup.test_id,
        orientation=spec.side,
        layers=tuple(pkg.layers),
        layer_z=tuple(z),
        length_mm=float(pkg.length_mm),
        width_mm=float(pkg.width_mm),
        jigs=(),
        initial_gap_mm=float(spec.tip.initial_gap_mm),
        flexure=FlexureGeometry(span_mm=span, width_mm=float(pkg.width_mm), thickness_mm=z[-1]),
        jig=setup.jig,
        chit=asm,
    )
