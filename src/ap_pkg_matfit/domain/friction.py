"""지그↔시편 마찰(단계 18 D2, 계약 stage18-recipe-combos §5): 값 검사와 덱 칸 값. IO 없음.

LS-DYNA 접촉 마찰 μ = FD + (FS − FD)·e^(−DC·|v|)(v = 상대 속도 mm/s, DC 단위 s/mm). DC = 0이면 FD는 쓰이지 않는다.
값은 시험 레시피(방법) 속성이고 기본은 정적 μs 0 · 동적 μd None(= μs) · 감쇠 DC 0이다(모두 저장·해시에서 빠진다).
"""
from __future__ import annotations

import math

from .errors import ErrorCode, Issue

DEFAULT_FRICTION: tuple[float, float | None, float] = (0.0, None, 0.0)


def _num(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _show(v: object) -> str:
    return f"{float(v):.6g}" if _num(v) else repr(v)


def _coef_ok(v: object) -> bool:
    return _num(v) and math.isfinite(float(v)) and 0.0 <= float(v) <= 1.0  # type: ignore[arg-type]


def friction_issues(fs: object, fd: object, dc: object, path: str) -> tuple[Issue, ...]:
    """마찰 값 검사. 오류(INVALID_INPUT): μs·μd(None이면 = μs, 검사 생략)가 0 이상 1 이하가 아님(NaN 포함), DC가 0 미만
    (NaN 포함). 경고(값이 모두 유효할 때만): μd ≠ μs인데 DC = 0(LS-DYNA는 μd를 쓰지 않는다), μd > μs. 모든 Issue의
    경로는 `path`다."""
    out: list[Issue] = []

    def err(msg: str) -> None:
        out.append(Issue(ErrorCode.INVALID_INPUT, path, msg))

    def warn(msg: str) -> None:
        out.append(Issue(ErrorCode.INVALID_INPUT, path, msg, "warning"))

    if not _coef_ok(fs):
        err(f"마찰계수는 0 이상 1 이하여야 한다(μs = {_show(fs)})")
    if fd is not None and not _coef_ok(fd):
        err(f"마찰계수는 0 이상 1 이하여야 한다(μd = {_show(fd)})")
    if not (_num(dc) and math.isfinite(float(dc)) and float(dc) >= 0.0):  # type: ignore[arg-type]
        err("감쇠 계수(DC)는 0 이상이어야 한다")
    if out or fd is None:
        return tuple(out)
    s, d = float(fs), float(fd)  # type: ignore[arg-type]
    if d != s and float(dc) == 0.0:  # type: ignore[arg-type]
        warn(f"동적 마찰계수 μd({d:.6g})가 정적 μs({s:.6g})와 다른데 감쇠 DC = 0이라 LS-DYNA는 μd를 쓰지 않는다 "
             "— μd를 쓰려면 DC > 0")
    if d > s:
        warn("동적 μd가 정적 μs보다 크다(보통 μd ≤ μs) — 값 확인")
    return tuple(out)


def friction_fields(fs: float, fd: float | None, dc: float) -> tuple[float, float, float]:
    """덱 접촉 카드 "fs fd dc" 칸 값: (μs, μd가 None이면 μs, DC)."""
    return float(fs), float(fs if fd is None else fd), float(dc)


def normalize_friction(fs: float, fd: float | None, dc: float) -> tuple[float, float | None, float]:
    """저장 값 정규화: 동적 μd가 정적 μs와 같으면 None(= μs, 저장·해시에서 빠진다). 덱 "fs fd dc" 칸은 그대로다
    (μd None → μs). 같은 값을 μd에 적어도 해시가 바뀌거나 재확정이 필요해지지 않게 저장 경로가 모두 부른다."""
    if fd is not None and _num(fd) and _num(fs) and float(fd) == float(fs):
        return fs, None, dc
    return fs, fd, dc


def is_default(fs: float, fd: float | None, dc: float) -> bool:
    """기본 마찰(μs 0 · μd None · DC 0)인가."""
    return fs == 0.0 and fd is None and dc == 0.0


__all__ = ["DEFAULT_FRICTION", "friction_issues", "friction_fields", "normalize_friction", "is_default"]
