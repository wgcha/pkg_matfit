"""판에 뚫은 구멍 하나(원형·사각)의 치수·위치와 간격 계산(계약 stage28-tape-impact §3·§5). IO 없음.

구멍의 모양은 이 모듈의 함수로만 묻는다. 위치는 구멍이 뚫린 판의 중심에서 잰 값이다(이 모듈은 `errors`만 쓴다).
"""
from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass
from typing import Literal

from .errors import ErrorCode, Issue

OpeningShape = Literal["circle", "rect"]
SIZE_RANGE_MM: tuple[float, float] = (0.1, 500.0)           # 시험 조건의 치수 칸 범위
OFFSET_RANGE_MM: tuple[float, float] = (-100.0, 100.0)      # 시험 조건의 위치 칸 범위
# 모양 → 그 모양이 쓰는 치수 칸(필드 이름, 사용자에게 보이는 이름)
OPENING_SIZES: dict[str, tuple[tuple[str, str], ...]] = {
    "circle": (("diameter_mm", "구멍 지름"),),
    "rect": (("size_a_mm", "구멍 가로"), ("size_b_mm", "구멍 세로"))}
_OFFSETS = (("offset_a_mm", "구멍 위치 a"), ("offset_b_mm", "구멍 위치 b"))


@dataclass(frozen=True, slots=True)
class Opening:
    """원형이면 지름, 사각이면 가로(a)·세로(b)를 쓴다. 쓰지 않는 치수는 `normalized`가 비운다."""
    shape: OpeningShape
    diameter_mm: float | None = None
    size_a_mm: float | None = None
    size_b_mm: float | None = None
    offset_a_mm: float = 0.0             # 판 중심에서 구멍 중심까지
    offset_b_mm: float = 0.0


def normalized(o: Opening) -> Opening:
    """고른 모양이 쓰지 않는 치수를 비운 구멍(저장·해시용)."""
    used = {name for name, _label in OPENING_SIZES.get(o.shape, ())}
    unused = {name for sizes in OPENING_SIZES.values() for name, _label in sizes} - used
    return dataclasses.replace(o, **dict.fromkeys(unused)) if used else o


def _range_issue(path: str, label: str, v: object, lo: float, hi: float) -> Issue | None:
    ok = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
    if ok and lo <= v <= hi:  # type: ignore[operator]
        return None
    now = f"{label} 값이 비어 있습니다" if v is None else f"{label} 값이 {f'{v:.6g}' if ok else repr(v)} mm입니다"
    return Issue(ErrorCode.INVALID_INPUT, path, f"{now} — {lo:g} ~ {hi:g} mm 사이로 넣으세요")


def opening_issues(o: Opening, path: str) -> tuple[Issue, ...]:
    """구멍만 본 오류(경로 `<path>.<칸>`): 모양, 그 모양이 쓰는 치수와 위치의 범위. 쓰지 않는 치수는 보지 않는다."""
    if o.shape not in OPENING_SIZES:
        return (Issue(ErrorCode.INVALID_INPUT, f"{path}.shape",
                      f"구멍 모양은 {', '.join(OPENING_SIZES)} 중 하나여야 합니다(넣은 값 {o.shape!r})"),)
    found = [_range_issue(f"{path}.{name}", label, getattr(o, name), *limits)
             for fields, limits in ((OPENING_SIZES[o.shape], SIZE_RANGE_MM), (_OFFSETS, OFFSET_RANGE_MM))
             for name, label in fields]
    return tuple(i for i in found if i is not None)


def circle_gap(o: Opening, da: float, db: float, radius: float) -> float:
    """반지름 `radius`인 원이 구멍을 지날 때 가장 좁은 틈(음수 = 걸린다). `da`·`db` = 원의 중심 − 구멍 중심."""
    if o.shape == "circle":
        return o.diameter_mm / 2.0 - math.hypot(da, db) - radius  # type: ignore[operator]
    return min(o.size_a_mm / 2.0 - abs(da), o.size_b_mm / 2.0 - abs(db)) - radius  # type: ignore[operator]


def edge_gap(o: Opening, da: float, db: float, half_a: float, half_b: float) -> float:
    """구멍 가장자리에서 구멍을 둘러싼 사각(반폭 `half_a`·`half_b`)까지 가장 좁은 폭(음수 = 구멍이 사각 밖으로 나간다).
    `da`·`db` = 사각의 중심 − 구멍 중심."""
    if o.shape == "circle":
        return min(half_a - abs(da), half_b - abs(db)) - o.diameter_mm / 2.0  # type: ignore[operator]
    return min(half_a - abs(da) - o.size_a_mm / 2.0, half_b - abs(db) - o.size_b_mm / 2.0)  # type: ignore[operator]


__all__ = ["OFFSET_RANGE_MM", "OPENING_SIZES", "SIZE_RANGE_MM", "Opening", "OpeningShape", "circle_gap", "edge_gap",
           "normalized", "opening_issues"]
