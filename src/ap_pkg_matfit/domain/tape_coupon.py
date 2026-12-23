"""테이프 정적 시험(DCB·ENF)의 시편: 치수·재료 이름, 처음 값, 시편만 보는 검사(계약 stage27b-coupon-tab §1). IO 없음.

프로젝트에는 `geometry.PackageSpec.tape`로 저장한다. 지그와 조립은 `tape_static`이 갖는다(이 모듈은 `errors`만 쓴다).
"""
from __future__ import annotations

import dataclasses
import math
from collections.abc import Collection
from dataclasses import dataclass
from typing import Literal

from .errors import ErrorCode, Issue, MatfitError

TapeKind = Literal["dcb", "enf"]
TAPE_KINDS: tuple[str, ...] = ("dcb", "enf")
MIN_BONDED_MM = 20.0            # 붙은 길이 권장 하한
ARM_DEFAULTS = {"rho": 2.7e-9, "nu": 0.33, "static_e": 7.0e4}      # 판의 처음 값: 알루미늄(= chit_geometry.DEFAULT_ELASTIC)
# 치수 칸(필드 이름, 사용자에게 보이는 이름)
COUPON_SIZES: tuple[tuple[str, str], ...] = (
    ("length_mm", "시편 길이"), ("width_mm", "시편 폭"), ("arm_thickness_mm", "판 두께"),
    ("tape_thickness_mm", "테이프 두께"), ("crack_length_mm", "균열 길이"))
_TOL = 1e-9


@dataclass(frozen=True, slots=True)
class TapeCoupon:
    """두 판(팔) 사이에 테이프를 붙인 시편. 두 판은 두께와 재료가 같다."""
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


def default_coupon(kind: TapeKind) -> TapeCoupon:
    """일반 예시 치수의 시편: DCB 길이 150·균열 60 mm, ENF 길이 120·균열 45 mm."""
    if kind == "dcb":
        return TapeCoupon("dcb", 150.0)
    if kind == "enf":
        return TapeCoupon("enf", 120.0, crack_length_mm=45.0)
    raise MatfitError(ErrorCode.INVALID_INPUT, _kind_msg(kind))


def new_coupon(kind: TapeKind, like: TapeCoupon | None = None, taken: Collection[str] = ()) -> TapeCoupon:
    """새 시편: 길이·균열은 종류의 처음 값, 폭·두께·재료 이름은 `like`(같은 테이프로 만든 다른 시편)와 같게.
    `like`가 없으면 재료 이름은 `taken`(재료카드가 연결된 이름)을 피해 짓는다(tape → tape_2)."""
    new = default_coupon(kind)
    if like is not None:
        return dataclasses.replace(new, width_mm=like.width_mm, arm_thickness_mm=like.arm_thickness_mm,
                                   tape_thickness_mm=like.tape_thickness_mm, arm_material=like.arm_material,
                                   tape_material=like.tape_material)

    def free(name: str) -> str:
        out, n = name, 2
        while out in taken:
            out, n = f"{name}_{n}", n + 1
        return out

    return dataclasses.replace(new, arm_material=free(new.arm_material), tape_material=free(new.tape_material))


# ---------------------------------------------------------------- 검사

def _kind_msg(kind: object) -> str:
    return f"시편 종류는 {', '.join(TAPE_KINDS)} 중 하나여야 합니다(넣은 값 {kind!r})"


def _num(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _show(v: object) -> str:
    return f"{float(v):.6g}" if isinstance(v, (int, float)) and not isinstance(v, bool) else repr(v)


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


def coupon_issues(coupon: TapeCoupon, base: str = "coupon") -> tuple[Issue, ...]:
    """시편만 본 오류·경고(경로 `<base>.<칸>`). 붙은 길이 경고는 치수 오류가 없을 때만 낸다."""
    out = _Issues()
    if coupon.kind not in TAPE_KINDS:
        out.bad(f"{base}.kind", _kind_msg(coupon.kind))
    sized = out.sizes(coupon, base, COUPON_SIZES)
    if coupon.arm_material == coupon.tape_material:
        out.bad(f"{base}.tape_material", f"판과 테이프의 재료 이름은 서로 달라야 합니다(둘 다 {coupon.tape_material!r})")
    if not sized:
        return tuple(out.items)
    bonded = coupon.length_mm - coupon.crack_length_mm
    if bonded <= _TOL:
        out.bad(f"{base}.crack_length_mm", f"균열 길이 {_show(coupon.crack_length_mm)} mm는 시편 길이 "
                                           f"{_show(coupon.length_mm)} mm보다 짧아야 합니다")
    elif bonded < MIN_BONDED_MM - _TOL:
        out.warn(f"{base}.crack_length_mm", f"붙은 길이가 {_show(bonded)} mm로 {MIN_BONDED_MM:g} mm보다 짧아 균열이 금방 "
                                            "끝까지 갈 수 있습니다 — 시편을 늘리거나 균열 길이를 줄이세요")
    return tuple(out.items)


__all__ = ["ARM_DEFAULTS", "COUPON_SIZES", "MIN_BONDED_MM", "TAPE_KINDS", "TapeCoupon", "TapeKind", "coupon_issues",
           "default_coupon", "new_coupon"]
