"""CHIT 파라미터 형상: 초기 사양 추출·사양 검사·조립 형상 (단계 8, Q2). 순수 계산, IO 없음.

좌표는 정준 (n, a, b)(계약 stage8-chit.md §4). 원점 = 장착 중심(`RigInterface.mount_center`)을
장착 기준면(n0 = `mount_face`)에 투영한 점이라 장착면은 n = 0이다. 모든 a·b 오프셋은 이 원점 기준이고,
패키지 중심 = `PlacementSpec` 오프셋, 팁 축 = 패키지 중심 + `TipSpec` 오프셋.

직접 부착(`load_type="direct"`, 계약 stage35)은 지그·PCB 상자가 없다: 패키지가 장착면(n = 0)에 바로 놓이고 팁은 늘 패키지를
친다. 전면 = 패키지 밑면(PCB 쪽)이 충격면에 닿고 윗면을, 후면 = 뒤집어 윗면이 닿고 밑면을 친다.
"""
from __future__ import annotations

import dataclasses
import math
from collections.abc import Sequence

import numpy as np

from .chit_spec import (
    BoxPart,
    ChitAssembly,
    ChitBlock,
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
from .friction import friction_issues, normalize_friction
from .geometry import (
    Geometry,
    PackageSpec,
    block_centers,
    block_layer_indices,
    block_z_ranges,
    is_imported,
    is_layered,
    mold_indices,
    package_balls,
    package_height,
    package_test_issue,
    split_balls,
    split_shift,
    validate_package,
)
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
from .test_kinds import CHIT_IMPACT
from .tests import TestSetup
from .package_import import side_mount_suspect

# 재료 카드가 없을 때 쓰는 알루미늄(E MPa, ν, ρ t/mm^3) — 지그 지지·받침판
DEFAULT_ELASTIC = ElasticSpec(7.0e4, 0.33, 2.7e-9)
# 재료 카드가 없을 때 쓰는 PCB(적층 기판) — 재료 지식 카탈로그 laminate.substrate 대표값(typical)
DEFAULT_PCB_ELASTIC = ElasticSpec(2.4e4, 0.2, 1.95e-9)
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
    raise MatfitError(ErrorCode.INVALID_INPUT, f"장착 파트 {pid}가 시험기 파트 목록에 없다")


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
    if is_imported(pkg) and imp is not None:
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

    def mat(part: RigPart, fallback: ElasticSpec = DEFAULT_ELASTIC) -> ElasticSpec:
        m = mats.get(part.mid)
        if (m is not None and m.keyword.strip().upper().startswith("*MAT_ELASTIC")
                and _pos(m.e) and _fin(m.pr) and 0 <= m.pr < 0.5 and _pos(m.ro)):  # type: ignore[operator]
            return ElasticSpec(float(m.e), float(m.pr), float(m.ro))  # type: ignore[arg-type]
        return fallback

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
                      size_b_mm=_r6(hi[2] - lo[2]), material=mat(pcbs[0], DEFAULT_PCB_ELASTIC),
                      offset_a_mm=_r6((lo[1] + hi[1]) / 2), offset_b_mm=_r6((lo[2] + hi[2]) / 2))
        pcb_front = float(hi[0])
    else:
        pcb = PcbSpec(0.8, 50.0, 60.0, DEFAULT_PCB_ELASTIC)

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

# 다단 블록 PKG(단계 16 PR B). 전면 타점 한도는 가정(사용자 확인 전): PCB가 꼭짓점 높이를 정하는 경우를 없앤다
BALL_DIRECT_REAR_MSG = ("직접 부착에서 뒤집어 놓으면 팁이 볼을 때리는데, 볼 배열은 이 배치를 지원하지 않습니다. 볼 배열을 끄고 재료 모델을 "
                        "'볼층 등가(방향별)'로 두세요")
BLOCK_TIP_OUTSIDE_MSG = "블록 PKG 전면 타점은 PKG 외곽 안이어야 한다"
RIG_BOARD_DIRECT_MSG = ("직접 부착은 지그·PCB 없이 충격면에 붙이는데 시험기 파일의 PCB(파트 {})가 '그대로 사용'이다 — '시험기' 탭에서 "
                        "그 PCB와 지그의 역할을 '빼기'로 바꾸라")
_TIP_TOL = 1e-9                         # 팁 원판·타점 한도의 닫힌 범위 허용차(mm)


FRICTION_PATH = "chit.contacts.friction"     # 마찰 검사 Issue 경로(오류·경고 모두)
SLIP_MSG = ("충격면에 닿아 있기만 하는데 정적 마찰 μs가 0이라 패키지가 옆으로 그대로 미끄러진다 — '지그·치수' 탭의 마찰에 "
            "값을 넣거나 TIED로 붙이라")


def friction_issues_of(spec: ChitSpec) -> tuple[Issue, ...]:
    """CHIT 접촉 마찰(정적 μs = `contacts.friction`, 동적 μd, 감쇠 DC) 검사 오류·경고(단계 18 D2, path FRICTION_PATH).
    직접 부착을 접촉만으로 두고 마찰이 0이면 경고한다: 패키지를 옆으로 잡아 주는 것이 마찰뿐이다."""
    c = spec.contacts
    out = friction_issues(c.friction, c.friction_dynamic, c.friction_decay, FRICTION_PATH)
    if spec.load_type == "direct" and spec.direct_contact == "automatic" and c.friction == 0:
        out += (Issue(ErrorCode.INVALID_INPUT, FRICTION_PATH, SLIP_MSG, "warning"),)
    return out


def normalized_friction(spec: ChitSpec) -> ChitSpec:
    """저장 경로 정규화(단계 18 D2): 동적 μd가 정적 μs와 같으면 None(= μs). 같은 값을 적어도 해시는 그대로다."""
    c = spec.contacts
    _fs, fd, _dc = normalize_friction(c.friction, c.friction_dynamic, c.friction_decay)
    return spec if fd == c.friction_dynamic else dataclasses.replace(
        spec, contacts=dataclasses.replace(c, friction_dynamic=fd))


def validate_chit(spec: ChitSpec, pkg: PackageSpec) -> tuple[Issue, ...]:
    """ChitSpec + 패키지 검사(오류 = INVALID_INPUT, 경로 "chit.<필드>" / "package.<필드>"). 마찰 경고(severity
    "warning")는 다른 검사 결과 뒤에 붙는다(경고만으로는 배치 검사를 건너뛰지 않는다)."""
    return _validate_chit(spec, pkg) + tuple(i for i in friction_issues_of(spec) if i.severity == "warning")


def _validate_chit(spec: ChitSpec, pkg: PackageSpec) -> tuple[Issue, ...]:
    unfit = package_test_issue(pkg, CHIT_IMPACT.test_id)
    if unfit is not None:           # 이 시험에 쓸 수 없는 시편(테이프): 아래 치수 검사는 뜻이 없다
        return (unfit,)
    issues: list[Issue] = list(validate_package(pkg))

    def bad(path: str, msg: str) -> None:
        issues.append(Issue(ErrorCode.INVALID_INPUT, f"chit.{path}", msg))

    if pkg.balls is not None and not issues:
        if spec.load_type == "direct" and spec.side == "rear":
            bad("side", BALL_DIRECT_REAR_MSG)
        pkg = split_balls(pkg)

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

    direct = spec.load_type == "direct"
    if spec.load_type not in ("compression", "bending", "direct"):
        bad("load_type", f"알 수 없는 하중 조건: {spec.load_type!r}")
    if spec.side not in ("front", "rear"):
        bad("side", f"알 수 없는 면: {spec.side!r}")
    if spec.direct_contact not in ("tied", "automatic"):
        bad("direct_contact", f"tied 또는 automatic이어야 한다: {spec.direct_contact!r}")
    if direct and spec.rig_board_pid > 0:
        bad("rig_board_pid", RIG_BOARD_DIRECT_MSG.format(spec.rig_board_pid))

    s, p = (None, None) if direct else (spec.supports, spec.plate)     # 직접 부착은 지그·PCB 값을 쓰지 않는다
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
        if not (_fin(p.groove_offset_mm) and p.groove_offset_mm >= 0):
            bad("plate.groove_offset_mm", f"0 이상이어야 한다: {p.groove_offset_mm!r}(홈이 패키지 높이보다 얕으면 "
                                          "PCB가 받침판에 닿지 않는다)")
    if spec.load_type == "bending" and s is None:
        bad("supports", "bending에는 지지(supports)가 필요하다")
    if spec.load_type == "compression" and p is None:
        bad("plate", "compression에는 받침판(plate)이 필요하다")

    if not direct:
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
        elif not (t.pin_diameter_mm or t.pin_length_mm) and _pos(t.diameter_mm) and t.cap_radius_mm < t.diameter_mm / 2:
            bad("tip.cap_radius_mm", "구면 캡 반경은 팁 반지름 이상이어야 한다")
    for f, msg in pin_faults(t):
        bad(f"tip.{f}", msg)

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
    issues.extend(i for i in friction_issues_of(spec) if i.severity == "error")     # 마찰 0~1·DC ≥ 0(D2)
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
    if is_imported(pkg):          # 단계 9: 국소 오프셋을 반영한 실제 외곽
        H = package_height(pkg)
        a0, a1, b0, b1 = package_footprint(spec, pkg)
        pkg_a, pkg_b = (a0, a1), (b0, b1)
    if pkg.blocks:                      # 다단 블록(단계 16 PR B): 높이 = 최대 윗면, 외곽 = 블록 0(지금 식 그대로)
        H = package_height(pkg)
        if spec.side == "front" or direct:   # 팁이 패키지를 칠 때의 타점 한도(가정): 팁 축이 블록 0 평면(닫힌 범위) 안
            for f, half in (("offset_a_mm", pa / 2), ("offset_b_mm", pb / 2)):
                v = float(getattr(t, f))
                if abs(v) > half + _TIP_TOL:
                    bad(f"tip.{f}", f"{BLOCK_TIP_OUTSIDE_MSG}: {f} {v:.6g} mm, 허용 −{half:.6g} ~ {half:.6g} mm")
    if spec.rig_board_pid > 0 or direct:    # 시험기 PCB·지그나 충격면에 놓음: 외곽·간섭은 조립(그 파트 bbox)·메쉬 검사가 본다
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
        depth = groove_depth(p, H)
        if depth > p.thickness_mm - tol:
            off = float(p.groove_offset_mm)
            what = f"패키지 높이 {H:.6g} + 음각 오프셋 {off:.6g}" if off else "패키지 높이"
            bad("plate.thickness_mm",
                f"rear·compression: 홈 깊이({what}) {depth:.6g} mm가 받침판 두께 {p.thickness_mm:.6g} mm 이상이라 홈 "
                f"바닥이 남지 않는다 — 받침판 두께를 {depth + tol:.6g} mm보다 크게 하"
                + ("거나 음각 오프셋을 줄이라" if off else "라") + _side_mount_hint(pkg, H))
    if spec.side == "rear" and spec.load_type == "bending" and s is not None:
        if H > s.thickness_mm - tol:
            bad("supports.thickness_mm",
                f"rear·bending: 패키지 높이 {H:.6g} mm > 지지 두께 {s.thickness_mm:.6g} − {tol:g}"
                + _side_mount_hint(pkg, H))
        inner = (s.offset_a_mm - s.span_mm / 2 + s.width_mm / 2, s.offset_a_mm + s.span_mm / 2 - s.width_mm / 2)
        if pkg_a[0] < inner[0] + tol or pkg_a[1] > inner[1] - tol:
            bad("placement", "rear·bending: 패키지가 두 지지 사이에 들어가지 않는다")
    return tuple(issues)


def pin_faults(t: TipSpec) -> list[tuple[str, str]]:
    """돌출 핀 치수 검사(서비스·화면 공용): (팁 칸, 까닭). 핀이 없으면(지름·길이 모두 0) 빈 목록."""
    d, length = t.pin_diameter_mm, t.pin_length_mm
    out = [(f, f"돌출 핀 {name}은(는) 0(돌출 없음) 이상이어야 합니다: {v!r}")
           for f, name, v in (("pin_diameter_mm", "지름", d), ("pin_length_mm", "길이", length)) if not (_fin(v) and v >= 0)]
    if out or not (d or length):
        return out
    if not d or not length:
        f, name = ("pin_length_mm", "길이") if d else ("pin_diameter_mm", "지름")
        return [(f, f"돌출 핀 {name}이(가) 0입니다 — 돌출 핀형은 지름과 길이를 모두 넣고, 원통형은 둘 다 0으로 하세요")]
    if _pos(t.diameter_mm) and d >= t.diameter_mm:
        out.append(("pin_diameter_mm", f"돌출 핀 지름 {d:.6g} mm는 팁 몸통 지름 {t.diameter_mm:.6g} mm보다 작아야 합니다"))
    if _pos(t.length_mm) and length >= t.length_mm:
        out.append(("pin_length_mm", f"돌출 핀 길이 {length:.6g} mm는 팁 전체 길이 {t.length_mm:.6g} mm보다 짧아야 합니다"
                                     "(전체 길이 = 핀 끝에서 몸통 뒷면까지)"))
    R = t.cap_radius_mm
    if R is not None and _pos(R):
        if R < d / 2:
            out.append(("cap_radius_mm", f"핀 끝 곡률 R {R:.6g} mm는 핀 반지름 {d / 2:.6g} mm 이상이어야 합니다(같으면 반구)"))
        elif length <= tip_sag(d / 2, R):
            out.append(("pin_length_mm", f"돌출 핀 길이 {length:.6g} mm는 핀 끝 곡면의 높이 {tip_sag(d / 2, R):.6g} mm보다 "
                                         "길어야 합니다(길이에 둥근 끝이 들어갑니다)"))
    return out


def _side_mount_hint(pkg: PackageSpec, H: float) -> str:
    """가져온 모델 높이가 가로·세로보다 크면(장착면이 옆면으로 잡힘) 고칠 곳 안내. 아니면 ""."""
    if not is_imported(pkg) or not side_mount_suspect(pkg.length_mm, pkg.width_mm, H):
        return ""
    return (f" · 가져온 모델 높이가 가로·세로({float(pkg.length_mm):.6g} × {float(pkg.width_mm):.6g} mm)보다 크다: "
            "장착면이 옆면으로 잡힌 것 같다 — 시편 설계 탭 '장착면'에서 두께 방향 면(솔더볼 쪽)을 고르라")


# ---------------------------------------------------------------- 조립

def groove_span_a(plate: PlateSpec, pkg_a: tuple[float, float]) -> tuple[float, float]:
    """후면 압축 받침판 홈의 a 범위: 패키지 a 중심 ± groove_width/2."""
    c = (float(pkg_a[0]) + float(pkg_a[1])) / 2
    w = float(plate.groove_width_mm) / 2
    return c - w, c + w


def groove_depth(plate: PlateSpec, height: float) -> float:
    """후면 압축 받침판 홈 깊이 = 패키지 높이(가장 높은 면) + 음각 오프셋."""
    return float(height) + float(plate.groove_offset_mm)


def _base_part(axis: str, origin: Vec3, part: RigPart, name: str) -> BoxPart:
    """패키지가 놓이는 시험기 파트(메쉬하지 않음)의 정준 상자."""
    lo, hi = canonical_bbox(axis, origin, part.bbox)  # type: ignore[arg-type]
    return BoxPart(name, "board", f"rig:{part.pid}", tuple(float(v) for v in lo),  # type: ignore[arg-type]
                   tuple(float(v) for v in hi))  # type: ignore[arg-type]


def _check_on_base(spec: ChitSpec, pkg: PackageSpec, base: BoxPart, what: str) -> None:
    """패키지 외곽이 놓이는 시험기 파트의 a·b 범위 안인가. 아니면 INVALID_INPUT."""
    if is_imported(pkg):
        a0, a1, b0, b1 = package_footprint(spec, pkg)
    else:
        pa, pb = package_extent(spec, pkg)
        ca, cb = float(spec.placement.offset_a_mm), float(spec.placement.offset_b_mm)
        a0, a1, b0, b1 = ca - pa / 2, ca + pa / 2, cb - pb / 2, cb + pb / 2
    tol = float(spec.mesh.gap_tolerance_mm)
    if a0 < base.lo[1] - tol or a1 > base.hi[1] + tol or b0 < base.lo[2] - tol or b1 > base.hi[2] + tol:
        msg = f"패키지 외곽이 {what} 밖으로 나간다"
        raise MatfitError(ErrorCode.INVALID_INPUT, msg, issues=(Issue(ErrorCode.INVALID_INPUT, "chit.placement", msg),))


def build_assembly(config: RigConfig, rig_parts: Sequence[RigPart], spec: ChitSpec,
                   pkg: PackageSpec) -> ChitAssembly:
    """정준 좌표 조립 형상. 검사 오류 → INVALID_INPUT(issues)."""
    if config.interface.impact_axis not in IMPACT_AXES:
        frame(config.interface.impact_axis)          # INVALID_INPUT
    issues = tuple(i for i in validate_chit(spec, pkg) if i.severity == "error")
    if issues:
        raise MatfitError(ErrorCode.INVALID_INPUT, "CHIT 사양이 올바르지 않다", issues=issues)
    pkg = split_balls(pkg)
    mount = _mount_part(config, rig_parts)
    origin = assembly_origin(config, mount)

    boxes: list[BoxPart] = []
    pa, pb = package_extent(spec, pkg)
    ca, cb = float(spec.placement.offset_a_mm), float(spec.placement.offset_b_mm)
    rig_board: BoxPart | None = None
    direct = spec.load_type == "direct"
    if spec.rig_board_pid > 0:
        bp = next((q for q in rig_parts if q.pid == spec.rig_board_pid), None)
        if bp is None or bp.bbox is None:
            raise MatfitError(ErrorCode.INVALID_INPUT,
                              f"시험기 PCB 파트 {spec.rig_board_pid}가 고정 파트에 없거나 bbox가 없다",
                              issues=(Issue(ErrorCode.INVALID_INPUT, "chit.rig_board_pid", "고정 PCB 파트가 아니다"),))
        rig_board = _base_part(config.interface.impact_axis, origin, bp, f"rig_pcb_{bp.pid}")
        pcb_bot, pcb_top = float(rig_board.lo[0]), float(rig_board.hi[0])
        _check_on_base(spec, pkg, rig_board, "시험기 PCB")
    elif direct:                        # 지그·PCB 없음: 장착 파트의 앞면(n = 0)이 충격면이다
        rig_board = _base_part(config.interface.impact_axis, origin, mount, f"rig_mount_{mount.pid}")
        pcb_bot = pcb_top = 0.0
        _check_on_base(spec, pkg, rig_board, "시험기 충격면")
    elif spec.load_type == "compression":
        p = spec.plate
        assert p is not None
        a0, a1 = p.offset_a_mm - p.size_a_mm / 2, p.offset_a_mm + p.size_a_mm / 2
        b0, b1 = p.offset_b_mm - p.size_b_mm / 2, p.offset_b_mm + p.size_b_mm / 2
        window, window_n0 = None, None
        if spec.side == "rear":       # 윗면 홈: a = 패키지 중심 ± 폭/2, b = 받침판 전체, 깊이 = 높이 + 음각 오프셋
            if is_imported(pkg):
                fa0, fa1, _fb0, _fb1 = package_footprint(spec, pkg)
                h = package_height(pkg)
            elif pkg.blocks:          # 블록: 홈 폭·위치는 블록 0, 높이 = 최대 윗면(가장 높은 블록이 홈 바닥에 가장 가깝다)
                fa0, fa1 = ca - pa / 2, ca + pa / 2
                h = package_height(pkg)
            else:
                fa0, fa1 = ca - pa / 2, ca + pa / 2
                h = sum(float(la.thickness_mm) for la in pkg.layers)
            g0, g1 = groove_span_a(p, (fa0, fa1))
            window = (g0, g1, b0, b1)
            window_n0 = float(p.thickness_mm) - groove_depth(p, h)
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

    t = spec.tip
    if pkg.blocks:                      # 다단 블록(단계 16 PR B)
        return _block_assembly(config, spec, pkg, origin, mount, boxes, rig_board, pcb_bot, pcb_top)
    z = [0.0]
    if is_imported(pkg):          # 단계 9: 가져온 모델 전체를 외곽 상자 하나로(검사·대리 모델용)
        z.append(package_height(pkg))
    else:
        for la in pkg.layers:
            z.append(z[-1] + float(la.thickness_mm))
    if direct and spec.side == "rear":  # 뒤집어 놓음: 윗면이 충격면(n = 0)에, 밑면(PCB 쪽)이 팁 쪽에
        layer_n = tuple(z[-1] - zz for zz in z)
        target_n, target = layer_n[0], "package"
    elif spec.side == "front":
        layer_n = tuple(pcb_top + zz for zz in z)
        target_n, target = layer_n[-1], "package"
    else:
        layer_n = tuple(pcb_bot - zz for zz in z)
        target_n, target = pcb_top, "pcb"
    if is_imported(pkg):
        a0, a1, b0, b1 = package_footprint(spec, pkg)
        n0, n1 = sorted((layer_n[0], layer_n[1]))
        boxes.append(BoxPart(IMPORTED_BOX, "layer", f"imported:{pkg.package_id}", (n0, a0, b0), (n1, a1, b1)))
    for k, la in enumerate(pkg.layers if not is_imported(pkg) else ()):
        n0, n1 = sorted((layer_n[k], layer_n[k + 1]))
        boxes.append(BoxPart(la.name, "layer", la.material, (n0, ca - pa / 2, cb - pb / 2),
                             (n1, ca + pa / 2, cb + pb / 2)))

    tip = TipPart(apex_n=target_n + float(t.initial_gap_mm), center_a=ca + float(t.offset_a_mm),
                  center_b=cb + float(t.offset_b_mm), diameter=float(t.diameter_mm),
                  length=float(t.length_mm),
                  cap_radius=None if t.cap_radius_mm is None else float(t.cap_radius_mm),
                  pin_diameter=float(t.pin_diameter_mm), pin_length=float(t.pin_length_mm))
    return ChitAssembly(axis=config.interface.impact_axis, origin=origin, boxes=tuple(boxes), tip=tip,
                        layer_n=layer_n, target=target, mount_pid=int(mount.pid),  # type: ignore[arg-type]
                        rig_board=rig_board, direct=direct)


# ---------------------------------------------------------------- 다단 블록 PKG (단계 16 PR B)

def tip_sag(rho: float, cap_radius: float | None) -> float:
    """팁 곡면의 축 거리 ρ에서 꼭짓점 대비 높이 R − √(R² − ρ²). 평팁(None)은 0."""
    if cap_radius is None:
        return 0.0
    R = float(cap_radius)
    return R - math.sqrt(max(0.0, R * R - float(rho) ** 2))


NO_PIN = (0.0, 0.0)                     # 돌출 핀 (지름, 길이): 원통형 팁


def tip_rise(rho: float, cap_radius: float | None, pin: tuple[float, float] = NO_PIN) -> float:
    """팁 앞면의 축 거리 ρ에서 꼭짓점 대비 높이. 핀형은 핀 안에서 끝 곡면의 높이, 핀 밖(몸통 앞면)에서 핀 길이다."""
    return float(pin[1]) if pin[0] > 0 and rho > pin[0] / 2.0 + _TIP_TOL else tip_sag(rho, cap_radius)


def _rect_distance(a0: float, a1: float, b0: float, b1: float, ta: float, tb: float) -> float:
    """팁 축 (ta, tb)에서 평면 사각형까지 거리(축을 덮으면 0)."""
    return math.hypot(max(a0 - ta, 0.0, ta - a1), max(b0 - tb, 0.0, tb - b1))


def apex_terms(blocks: Sequence[ChitBlock], center_a: float, center_b: float, diameter: float,
               cap_radius: float | None, pin: tuple[float, float] = NO_PIN) -> tuple[tuple[int, float, float], ...]:
    """전면 팁 꼭짓점 식의 항(계약 stage16b §2): 팁 원판(닫힌 범위, d_b ≤ r + 1e-9)에 드는 블록마다
    (블록 인덱스, top_b − rise(d_b), d_b). rise = 팁 앞면 높이(`tip_rise`: 원통형은 sag). top_b = 블록 바깥면 n, d_b = 팁 축에서 블록 평면 사각형까지 거리."""
    r = float(diameter) / 2.0
    out: list[tuple[int, float, float]] = []
    for b in blocks:
        d = _rect_distance(b.a0, b.a1, b.b0, b.b1, float(center_a), float(center_b))
        if d <= r + _TIP_TOL:
            out.append((b.index, max(b.layer_n) - tip_rise(d, cap_radius, pin), d))
    return tuple(out)


_APEX_TIE_TOL = 1e-9                    # 꼭짓점 항 동률 허용차(mm): 최대 항에서 이 안이면 동률


def contact_block(blocks: Sequence[ChitBlock], center_a: float, center_b: float, diameter: float,
                  cap_radius: float | None, pin: tuple[float, float] = NO_PIN) -> tuple[int, float, float] | None:
    """전면 팁이 먼저 닿는 블록(계약 stage16b §2·§6). 조립 꼭짓점·`chit_warnings`·메쉬 tip_gap·Mock이 함께 쓴다.

    반환 (접촉 블록 인덱스, 꼭짓점 항 최댓값 max_b(top_b − rise(d_b)), 접촉 블록 d_b). 팁 원판에 드는 블록이 없으면 None.
    항은 블록 0의 PCB 쪽 면(layer_n[0]) 기준 높이로 비교한다(경고는 n_face = 0, 조립·Mock은 실제 PCB 면이라 같은
    기준으로 맞춘다). 최대 항에서 1e-9 mm 안의 항은 동률이고, 동률이면 축을 덮는 블록(d_b ≤ 1e-9)이 먼저, 그다음 몰딩 안
    블록(윗면이 드러난 다이), 그다음 작은 인덱스다(0.1 + 0.35와 0.1 + 0.1 + 0.25처럼 부동소수 끝자리만 다른 높이에서 거짓 모서리 경고를 내지 않는다)."""
    terms = apex_terms(blocks, center_a, center_b, diameter, cap_radius, pin)
    if not terms:
        return None
    face = float(blocks[0].layer_n[0])
    top = max(v - face for _, v, _ in terms)
    tied = [t for t in terms if t[1] - face >= top - _APEX_TIE_TOL]
    inner = {b.index for b in blocks if b.mold >= 0}         # 몰딩 윗면에 드러난 다이는 몰딩보다 먼저(단계 34)
    k, _, d = min(tied, key=lambda t: (t[2] > _TIP_TOL, t[0] not in inner, t[0]))
    return k, max(v for _, v, _ in terms), d


def _chit_blocks(spec: ChitSpec, pkg: PackageSpec, n_face: float) -> tuple[ChitBlock, ...]:
    """블록 PKG → 정준 블록(계약 stage16b §2). n_face = PCB 쪽 장착면 n(전면 PCB 윗면, 후면 PCB 밑면, 직접 부착 후면 PKG 높이).
    블록 0은 지금 식(ca ± pa/2, cb ± pb/2), 블록 k는 (u, v) = (cx, cy)(rotation 90이면 (−cy, cx), 길이·폭 교환),
    a = ca + u ± 반폭, b = cb + s·v ± 반폭. n = n_face + s·z(전면 s = +1 팁 쪽으로 쌓임, 후면 s = −1 매달림)."""
    s = 1.0 if spec.side == "front" else -1.0
    rot = spec.placement.rotation_deg == 90
    ca, cb = float(spec.placement.offset_a_mm), float(spec.placement.offset_b_mm)
    pa, pb = package_extent(spec, pkg)
    groups = block_layer_indices(pkg)
    zr = block_z_ranges(pkg)
    centers = block_centers(pkg)
    inside = mold_indices(pkg)
    ball0 = package_balls(pkg)
    out: list[ChitBlock] = []
    for k, blk in enumerate(pkg.blocks):
        if k == 0:
            u, v, ha, hb = 0.0, 0.0, pa / 2, pb / 2
        else:
            cx, cy = centers[k]
            L, W = float(blk.length_mm), float(blk.width_mm)
            u, v, ha, hb = (-cy, cx, W / 2, L / 2) if rot else (cx, cy, L / 2, W / 2)
        z = [zr[k][0]]
        for i in groups[k]:
            z.append(z[-1] + float(pkg.layers[i].thickness_mm))
        out.append(ChitBlock(blk.name, k, int(blk.on_block), ca + u - ha, ca + u + ha, cb + s * v - hb,
                             cb + s * v + hb, int(groups[k][0]), tuple(float(n_face) + s * zz for zz in z),
                             inside[k], ball0.moved(rot, -1.0 if rot else 1.0, s, ca, cb)
                             if k == 0 and ball0 is not None else None))
    return tuple(out)


def _block_assembly(config: RigConfig, spec: ChitSpec, pkg: PackageSpec, origin: Vec3, mount: RigPart,
                    boxes: list[BoxPart], rig_board: BoxPart | None, pcb_bot: float, pcb_top: float) -> ChitAssembly:
    """블록 PKG 조립(계약 stage16b §2): 층 상자는 평탄 층 순서, asm.layer_n = 블록 0 경계.
    전면 팁 꼭짓점 = max_b(top_b − sag(d_b)) + gap(PR A 굽힘 원호 간격 규칙), 후면은 PCB 윗면 + gap 그대로.
    직접 부착 후면은 뒤집어 놓아 가장 높은 블록이 충격면(n = 0)에 닿고, 팁은 블록 0 밑면을 전면과 같은 식으로 친다."""
    front, direct = spec.side == "front", spec.load_type == "direct"
    blocks = _chit_blocks(spec, pkg, pcb_top if front else package_height(pkg) if direct else pcb_bot)
    for b in blocks:
        for j in range(len(b.layer_n) - 1):
            la = pkg.layers[b.first_layer + j]
            n0, n1 = sorted((b.layer_n[j], b.layer_n[j + 1]))
            boxes.append(BoxPart(la.name, "layer", la.material, (n0, b.a0, b.b0), (n1, b.a1, b.b1)))
    t = spec.tip
    ta = float(spec.placement.offset_a_mm) + float(t.offset_a_mm)
    tb = float(spec.placement.offset_b_mm) + float(t.offset_b_mm)
    cap = None if t.cap_radius_mm is None else float(t.cap_radius_mm)
    pin = (float(t.pin_diameter_mm), float(t.pin_length_mm))
    if front or direct:
        best = contact_block(blocks, ta, tb, float(t.diameter_mm), cap, pin)
        if best is None:        # 타점 한도(validate_chit)가 막으므로 내부 오류
            raise MatfitError(ErrorCode.INVALID_INPUT, BLOCK_TIP_OUTSIDE_MSG)
        target_n, target = best[1], "package"
    else:
        target_n, target = pcb_top, "pcb"
    tip = TipPart(apex_n=target_n + float(t.initial_gap_mm), center_a=ta, center_b=tb,
                  diameter=float(t.diameter_mm), length=float(t.length_mm), cap_radius=cap,
                  pin_diameter=pin[0], pin_length=pin[1])
    return ChitAssembly(axis=config.interface.impact_axis, origin=origin, boxes=tuple(boxes), tip=tip,
                        layer_n=blocks[0].layer_n, target=target, mount_pid=int(mount.pid),  # type: ignore[arg-type]
                        rig_board=rig_board, blocks=blocks, direct=direct)


def chit_warnings(spec: ChitSpec, pkg: PackageSpec) -> tuple[Issue, ...]:
    """검사 실패가 아닌 CHIT 형상 경고(severity="warning"). 블록 PKG 전면에서 팁 꼭짓점 높이를 정하는 블록(apex
    최대 항)이 팁 축을 덮지 않으면(d_b > 0) 팁이 그 블록 모서리에 먼저 닿는다. 블록이 없거나 후면이거나 사양
    오류가 있으면 ()."""
    if not is_layered(pkg) or not pkg.blocks or spec.side != "front":     # 블록이 없으면 볼 배열이어도 모서리가 없다
        return ()
    if any(i.severity == "error" for i in validate_chit(spec, pkg)):
        return ()
    shift = split_shift(pkg)
    pkg = split_balls(pkg)
    t = spec.tip
    blocks = _chit_blocks(spec, pkg, 0.0)   # PCB 면 n = 0: contact_block이 블록 0 PCB 쪽 면 기준으로 비교(조립과 같은 선택)
    ta = float(spec.placement.offset_a_mm) + float(t.offset_a_mm)
    tb = float(spec.placement.offset_b_mm) + float(t.offset_b_mm)
    cap = None if t.cap_radius_mm is None else float(t.cap_radius_mm)
    best = contact_block(blocks, ta, tb, float(t.diameter_mm), cap, (float(t.pin_diameter_mm), float(t.pin_length_mm)))
    if best is None or best[2] <= _TIP_TOL:
        return ()
    name = blocks[best[0]].name
    return (Issue(ErrorCode.INVALID_INPUT, f"package.blocks[{best[0] - shift}]",
                  f"팁이 블록 {name} 모서리에 먼저 닿는다(팁 축에서 {best[2]:.6g} mm) — 타점 또는 블록 dx·dy 확인",
                  "warning"),)


def chit_geometry(recipe: RigRecipe, setup: TestSetup) -> Geometry:
    """레시피 → Geometry(chit=조립 형상). layers는 패키지 순서 그대로(layers[0] = PCB에 붙는 층)."""
    spec, pkg = recipe.chit, split_balls(recipe.package)
    asm = build_assembly(recipe.rig, recipe.rig_parts, spec, pkg)
    z = [0.0]
    layers = tuple(pkg.layers)
    if pkg.blocks:      # 블록: layers·layer_z = 블록 0, 굽힘 두께 = 최대 윗면. 블록 정보는 geo.chit.blocks에만 둔다
        layers = tuple(pkg.layers[i] for i in block_layer_indices(pkg)[0])
    for la in layers:
        z.append(z[-1] + float(la.thickness_mm))
    thickness = package_height(pkg) if pkg.blocks else z[-1]
    if spec.load_type == "bending" and spec.supports is not None:
        span = float(spec.supports.span_mm - spec.supports.width_mm)
    elif spec.load_type == "direct":
        span = package_extent(spec, pkg)[0]
    else:
        span = float(spec.pcb.size_a_mm)
    return Geometry(
        package_id=pkg.package_id,
        test_id=setup.test_id,
        orientation=spec.side,
        layers=layers,
        layer_z=tuple(z),
        length_mm=float(pkg.length_mm),
        width_mm=float(pkg.width_mm),
        jigs=(),
        initial_gap_mm=float(spec.tip.initial_gap_mm),
        flexure=FlexureGeometry(span_mm=span, width_mm=float(pkg.width_mm), thickness_mm=thickness),
        jig=setup.jig,
        chit=asm,
    )
