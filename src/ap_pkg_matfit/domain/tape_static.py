"""테이프 정적 시험(DCB·ENF)의 시편·지그 정의, 검사, 조립 형상(계약 stage27-tape-static §2). IO 없음.

좌표(시편 기준, mm): x = 길이(0 = 균열이 있는 쪽 끝), y = 폭(0 = 폭 대칭면), z = 두께(0 = 아래 팔 밑면, 위 +).
DCB와 ENF는 `TapeCoupon.kind` 하나로 가르고 시험 이름은 모른다.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from .errors import ErrorCode, Issue, MatfitError
from .friction import friction_issues
from .geometry import RigidCylinder
from .specimens import JIG_MATERIALS, JigMaterial

TapeKind = Literal["dcb", "enf"]
TAPE_KINDS: tuple[str, ...] = ("dcb", "enf")
LOAD_MODES: tuple[str, ...] = ("block", "hinge")
BLOCK_MATERIALS: tuple[str, ...] = ("steel", "aluminum")   # 블록은 팔과 절점을 나눠 쓰는 변형체라 rigid가 없다
ARM_ELEMENTS_RANGE: tuple[int, int] = (2, 8)
STABLE_CRACK_RATIO = 0.7        # ENF: a/(스팬/2)가 이보다 작으면 균열이 한 번에 자란다
MIN_BONDED_MM = 20.0            # 붙은 길이 권장 하한
MAX_ELEMENTS = 2_000_000        # 어림한 요소 수의 한도(잘못 넣은 크기로 메모리를 다 쓰지 않게 메쉬를 만들기 전에 막는다)
_BLOCK_SIZE_Z_MM = 2.0          # 어림에 쓰는 블록 높이 방향 요소 크기(= tape_mesh.MAX_BLOCK_SIZE_Z_MM, 시험으로 고정)
_TOL = 1e-9


@dataclass(frozen=True, slots=True)
class TapeCoupon:
    """두 판(팔) 사이에 테이프를 붙인 시편. 두 팔은 두께와 재료가 같다."""
    kind: TapeKind
    length_mm: float
    width_mm: float = 25.0
    arm_thickness_mm: float = 3.0
    tape_thickness_mm: float = 0.2
    crack_length_mm: float = 60.0        # 시편 끝(x = 0)에서 테이프가 시작하는 곳까지
    arm_material: str = "arm"
    tape_material: str = "tape"

    @property
    def total_thickness_mm(self) -> float:
        return 2.0 * float(self.arm_thickness_mm) + float(self.tape_thickness_mm)


@dataclass(frozen=True, slots=True)
class DcbJig:
    """팔 끝에 붙인 하중 블록(block) 또는 힌지(hinge: `block_height_mm` = 힌지 판 두께, 핀 = 시편 끝 모서리)."""
    load_mode: Literal["block", "hinge"] = "block"
    block_length_mm: float = 20.0
    block_height_mm: float = 12.0
    pin_height_mm: float = 6.0           # 판 표면에서 핀 중심까지
    material: str = "steel"


@dataclass(frozen=True, slots=True)
class EnfJig:
    span_mm: float = 100.0
    support_radius_mm: float = 5.0
    load_radius_mm: float = 5.0
    roller_length_mm: float = 30.0
    specimen_offset_mm: float = 0.0      # + = 시편을 붙은 쪽(+x)으로 민 거리
    material: JigMaterial = "rigid"


@dataclass(frozen=True, slots=True)
class TapeMeshSpec:
    size_x_mm: float = 1.0
    size_y_mm: float = 2.0
    arm_elements: int = 2                # 팔 두께 방향 요소 수


@dataclass(frozen=True, slots=True)
class TapeStaticJig:
    """시험 레시피의 지그 부분. DCB·ENF 지그를 함께 갖고, 시편 종류에 맞는 쪽만 쓴다."""
    dcb: DcbJig = DcbJig()
    enf: EnfJig = EnfJig()
    mesh: TapeMeshSpec = TapeMeshSpec()
    friction_static: float = 0.0         # 롤러↔시편(ENF)
    friction_dynamic: float | None = None
    friction_decay: float = 0.0
    crack_friction: float = 0.0          # 균열면(ENF)


@dataclass(frozen=True, slots=True)
class TapeAssembly:
    """검사를 통과한 시편 + 지그 배치. `free_arm_mm` = 하중점(ENF는 왼쪽 받침)에서 균열 끝까지(a).
    `pin_z`는 위 핀의 z이고 아래 핀은 `-jig.dcb.pin_height_mm`이다. DCB면 `rollers`가 비고, ENF면 핀 값이 0이다."""
    coupon: TapeCoupon
    jig: TapeStaticJig
    crack_tip_x: float
    free_arm_mm: float
    pin_x: float
    pin_z: float
    rollers: tuple[RigidCylinder, ...]


def default_coupon(kind: TapeKind) -> TapeCoupon:
    """일반 예시 치수의 시편: DCB 길이 150·균열 60 mm, ENF 길이 120·균열 45 mm."""
    if kind == "dcb":
        return TapeCoupon("dcb", 150.0)
    if kind == "enf":
        return TapeCoupon("enf", 120.0, crack_length_mm=45.0)
    raise MatfitError(ErrorCode.INVALID_INPUT, _kind_msg(kind))


# ---------------------------------------------------------------- 검사

def _kind_msg(kind: object) -> str:
    return f"시편 종류는 {', '.join(TAPE_KINDS)} 중 하나여야 합니다(넣은 값 {kind!r})"


def _num(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _show(v: object) -> str:
    return f"{float(v):.6g}" if isinstance(v, (int, float)) and not isinstance(v, bool) else repr(v)


_COUPON_SIZES = (("length_mm", "시편 길이"), ("width_mm", "시편 폭"), ("arm_thickness_mm", "팔 두께"),
                 ("tape_thickness_mm", "테이프 두께"), ("crack_length_mm", "균열 길이"))
_DCB_SIZES = (("block_length_mm", "블록 길이"), ("block_height_mm", "블록 높이"), ("pin_height_mm", "핀 높이"))
_ENF_SIZES = (("span_mm", "받침 스팬"), ("support_radius_mm", "받침 롤러 반지름"),
              ("load_radius_mm", "누름 롤러 반지름"), ("roller_length_mm", "롤러 길이"))
_MESH_SIZES = (("size_x_mm", "길이 방향 요소 크기"), ("size_y_mm", "폭 방향 요소 크기"))


class _Issues:
    def __init__(self) -> None:
        self.items: list[Issue] = []

    def bad(self, path: str, msg: str) -> None:
        self.items.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

    def warn(self, path: str, msg: str) -> None:
        self.items.append(Issue(ErrorCode.INVALID_INPUT, path, msg, "warning"))

    def sizes(self, obj: object, base: str, fields: tuple[tuple[str, str], ...]) -> bool:
        """칸마다 유한한 양수인지 본다. 모두 맞으면 참."""
        n = len(self.items)
        for name, label in fields:
            v = getattr(obj, name)
            if not (_num(v) and v > 0):
                self.bad(f"{base}.{name}", f"{label} 값은 0보다 큰 수여야 합니다(넣은 값 {_show(v)} mm)")
        return len(self.items) == n

    def choice(self, path: str, label: str, v: object, allowed: tuple[str, ...]) -> None:
        if v not in allowed:
            self.bad(path, f"{label} 값은 {', '.join(allowed)} 중 하나여야 합니다(넣은 값 {v!r})")


def validate_assembly(coupon: TapeCoupon, jig: TapeStaticJig) -> tuple[Issue, ...]:
    """시편과 지그의 오류·경고(모두 INVALID_INPUT). 지그는 시편 종류에 맞는 쪽(DCB 또는 ENF)과 메쉬만 본다.
    치수 사이의 관계는 쓰이는 칸이 모두 양수일 때만 보고, 경고는 치수 오류가 없을 때만 낸다."""
    out = _Issues()
    if coupon.kind not in TAPE_KINDS:
        out.bad("coupon.kind", _kind_msg(coupon.kind))
    sized = out.sizes(coupon, "coupon", _COUPON_SIZES)
    if coupon.arm_material == coupon.tape_material:
        out.bad("coupon.tape_material", f"팔과 테이프의 재료 이름은 서로 달라야 합니다(둘 다 {coupon.tape_material!r})")
    meshed = out.sizes(jig.mesh, "jig.mesh", _MESH_SIZES)
    lo, hi = ARM_ELEMENTS_RANGE
    n = jig.mesh.arm_elements
    if not (isinstance(n, int) and not isinstance(n, bool) and lo <= n <= hi):
        out.bad("jig.mesh.arm_elements", f"팔 두께 방향 요소 수는 {lo} ~ {hi} 사이의 정수여야 합니다(넣은 값 {_show(n)})")
        meshed = False
    if sized and coupon.crack_length_mm >= coupon.length_mm - _TOL:
        out.bad("coupon.crack_length_mm", f"균열 길이 {_show(coupon.crack_length_mm)} mm는 시편 길이 "
                                          f"{_show(coupon.length_mm)} mm보다 짧아야 합니다")
        sized = False
    if coupon.kind == "dcb":
        sized = _check_dcb(out, coupon, jig.dcb, sized)
    elif coupon.kind == "enf":
        sized = _check_enf(out, coupon, jig, sized)
    count = _element_estimate(coupon, jig) if sized and meshed else 0.0
    if count > MAX_ELEMENTS:
        out.bad("jig.mesh.size_x_mm", f"요소가 약 {min(count, 1e15) / 1e4:,.0f}만 개로 {MAX_ELEMENTS // 10_000}만 개를 "
                                      f"넘습니다 — 요소 크기(길이 방향 {_show(jig.mesh.size_x_mm)} mm, 폭 방향 "
                                      f"{_show(jig.mesh.size_y_mm)} mm)를 키우거나 시편·지그 치수를 확인하세요")
    bonded = coupon.length_mm - coupon.crack_length_mm if sized else MIN_BONDED_MM
    if bonded < MIN_BONDED_MM - _TOL:
        out.warn("coupon.crack_length_mm", f"붙은 길이가 {_show(bonded)} mm로 {MIN_BONDED_MM:g} mm보다 짧아 균열이 금방 "
                                           "끝까지 갈 수 있습니다 — 시편을 늘리거나 균열 길이를 줄이세요")
    return tuple(out.items)


def _element_estimate(coupon: TapeCoupon, jig: TapeStaticJig) -> float:
    """메쉬를 만들지 않고 어림한 요소 수(끊는 자리마다 더해지는 몇 줄은 빼고 센다). 값은 모두 양수여야 한다."""
    m = jig.mesh

    def cells(length: float, size: float) -> float:
        n = length / size
        return float(math.ceil(n - _TOL)) if n < 1e9 else n

    ny = cells(coupon.width_mm / 2.0, m.size_y_mm)
    arms = 2.0 * m.arm_elements * cells(coupon.length_mm, m.size_x_mm) * ny
    if coupon.kind == "dcb":
        d = jig.dcb
        tape = cells(coupon.length_mm - coupon.crack_length_mm, m.size_x_mm) * ny
        return arms + tape + 2.0 * (cells(d.block_length_mm, m.size_x_mm) * ny
                                    * cells(d.block_height_mm, _BLOCK_SIZE_Z_MM))
    e = jig.enf
    rollers = cells(math.pi * (2.0 * e.support_radius_mm + e.load_radius_mm), m.size_x_mm) * cells(
        e.roller_length_mm / 2.0, m.size_y_mm)
    return arms + cells(coupon.length_mm, m.size_x_mm) * ny + rollers      # 테이프와 필름이 한 층을 채운다


def _check_dcb(out: _Issues, coupon: TapeCoupon, d: DcbJig, sized: bool) -> bool:
    """DCB 지그 검사. 치수에 오류가 없으면 참."""
    out.choice("jig.dcb.load_mode", "하중 방식", d.load_mode, LOAD_MODES)
    out.choice("jig.dcb.material", "블록 재질", d.material, BLOCK_MATERIALS)
    jig_ok = out.sizes(d, "jig.dcb", _DCB_SIZES)
    if jig_ok:
        over = d.pin_height_mm - d.block_height_mm
        if over > _TOL or (d.load_mode == "block" and over >= -_TOL):
            limit = "보다 낮아야" if d.load_mode == "block" else " 이하여야"
            out.bad("jig.dcb.pin_height_mm", f"핀 높이 {_show(d.pin_height_mm)} mm는 블록 높이 "
                                             f"{_show(d.block_height_mm)} mm{limit} 합니다")
            jig_ok = False
    if jig_ok and sized and d.block_length_mm >= coupon.crack_length_mm - _TOL:
        out.bad("jig.dcb.block_length_mm", f"블록 길이 {_show(d.block_length_mm)} mm는 균열 길이 "
                                           f"{_show(coupon.crack_length_mm)} mm보다 짧아야 합니다")
        jig_ok = False
    return jig_ok and sized


def _left_support_x(coupon: TapeCoupon, e: EnfJig) -> float:
    return (float(coupon.length_mm) - float(e.span_mm)) / 2.0 - float(e.specimen_offset_mm)


def _check_enf(out: _Issues, coupon: TapeCoupon, jig: TapeStaticJig, sized: bool) -> bool:
    """ENF 지그·마찰 검사. 치수에 오류가 없으면 참(이때만 경고를 낸다)."""
    e = jig.enf
    out.choice("jig.enf.material", "롤러 재질", e.material, JIG_MATERIALS)
    out.items += friction_issues(jig.friction_static, jig.friction_dynamic, jig.friction_decay, "jig.friction")
    out.items += friction_issues(jig.crack_friction, None, 0.0, "jig.crack_friction")
    jig_ok = out.sizes(e, "jig.enf", _ENF_SIZES)
    if not _num(e.specimen_offset_mm):
        out.bad("jig.enf.specimen_offset_mm", f"시편을 민 거리는 유한한 수여야 합니다(넣은 값 {_show(e.specimen_offset_mm)} mm)")
        jig_ok = False
    if jig_ok and e.span_mm <= 2.0 * e.support_radius_mm + _TOL:
        out.bad("jig.enf.support_radius_mm", f"두 받침 롤러가 겹칩니다: 반지름 {_show(e.support_radius_mm)} mm는 스팬 "
                                             f"{_show(e.span_mm)} mm의 절반보다 작아야 합니다")
        jig_ok = False
    if not (jig_ok and sized):
        return False
    room = (coupon.length_mm - e.span_mm) / 2.0
    if room <= _TOL:
        out.bad("jig.enf.span_mm", f"받침이 시편 밖에 있습니다: 스팬 {_show(e.span_mm)} mm는 시편 길이 "
                                   f"{_show(coupon.length_mm)} mm보다 짧아야 합니다")
        return False
    if abs(e.specimen_offset_mm) >= room - _TOL:
        out.bad("jig.enf.specimen_offset_mm", f"시편을 {_show(e.specimen_offset_mm)} mm 밀면 받침이 시편 밖으로 나갑니다 — "
                                              f"-{_show(room)} mm보다 크고 {_show(room)} mm보다 작아야 합니다")
        return False
    left, half = _left_support_x(coupon, e), e.span_mm / 2.0
    a = coupon.crack_length_mm - left
    if a <= _TOL or a >= half - _TOL:
        out.bad("coupon.crack_length_mm", f"균열 끝은 왼쪽 받침과 누름 롤러 사이에 있어야 합니다: 균열 길이 "
                                          f"{_show(coupon.crack_length_mm)} mm는 {_show(left)} mm보다 크고 "
                                          f"{_show(left + half)} mm보다 작아야 합니다")
        return False
    if a / half < STABLE_CRACK_RATIO - _TOL:
        out.warn("coupon.crack_length_mm", f"받침에서 균열 끝까지 {_show(a)} mm는 스팬 절반 {_show(half)} mm의 "
                                           f"{a / half:.3g}배라 균열이 한 번에 자라 곡선이 튈 수 있습니다 — 균열 길이를 "
                                           f"{_show(left + STABLE_CRACK_RATIO * half)} mm 이상으로 하세요")
    if e.roller_length_mm < coupon.width_mm - _TOL:
        out.warn("jig.enf.roller_length_mm", f"롤러 길이 {_show(e.roller_length_mm)} mm가 시편 폭 "
                                             f"{_show(coupon.width_mm)} mm보다 짧아 시편 가장자리가 눌리지 않습니다")
    return True


# ---------------------------------------------------------------- 조립

def build_assembly(coupon: TapeCoupon, jig: TapeStaticJig) -> TapeAssembly:
    """검사 뒤 배치를 정한다. 오류가 있으면 INVALID_INPUT(issues = 오류 목록). 경고는 막지 않는다."""
    errors = tuple(i for i in validate_assembly(coupon, jig) if i.severity == "error")
    if errors:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"테이프 시편·지그 값을 고쳐야 합니다: {errors[0].message}", issues=errors)
    tip = float(coupon.crack_length_mm)
    top = coupon.total_thickness_mm
    if coupon.kind == "dcb":
        d = jig.dcb
        pin_x = float(d.block_length_mm) / 2.0 if d.load_mode == "block" else 0.0
        return TapeAssembly(coupon, jig, tip, tip - pin_x, pin_x, top + float(d.pin_height_mm), ())
    e = jig.enf
    left, span = _left_support_x(coupon, e), float(e.span_mm)
    rs, rp, y1 = float(e.support_radius_mm), float(e.load_radius_mm), float(e.roller_length_mm) / 2.0
    rollers = (RigidCylinder("support_left", "support", left, -rs, rs, 0.0, y1, e.material),
               RigidCylinder("support_right", "support", left + span, -rs, rs, 0.0, y1, e.material),
               RigidCylinder("punch", "punch", left + span / 2.0, top + rp, rp, 0.0, y1, e.material))
    return TapeAssembly(coupon, jig, tip, tip - left, 0.0, 0.0, rollers)


__all__ = ["ARM_ELEMENTS_RANGE", "BLOCK_MATERIALS", "LOAD_MODES", "MAX_ELEMENTS", "MIN_BONDED_MM", "STABLE_CRACK_RATIO",
           "TAPE_KINDS", "DcbJig", "EnfJig", "TapeAssembly", "TapeCoupon", "TapeKind", "TapeMeshSpec", "TapeStaticJig",
           "build_assembly", "default_coupon", "validate_assembly"]
