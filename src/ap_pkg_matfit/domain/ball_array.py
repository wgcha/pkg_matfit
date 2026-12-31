"""솔더 볼 배열(계약 docs/contracts/ball-array.md): PKG 맨 아래 층을 층 하나가 아니라 볼 하나하나로 만든다. 순수 계산.

볼 하나는 부피가 같은 사각 기둥(요소 하나)이다. 볼은 등간격으로 밑면 가운데에 맞춰 놓고, 직사각형 마스킹에 걸치는 볼은 뺀다.
볼은 서로 떨어져 있어 층 하나로 둘 때와 달리 옆 방향 강성을 더하지 않고, 받침은 볼 몇 개에만 닿는다.
좌표는 PKG 밑면 가운데 기준(x 길이, y 폭)이고, 시험 좌표로 옮긴 값은 `BallPlan`이다."""
from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from .ball_layer import BallEffective, effective
from .hashing import OMIT_DEFAULT

MAX_BALLS = 50_000
MAX_MASKS = 50
_TOL = 1e-9


@dataclass(frozen=True, slots=True)
class BallMask:
    """볼을 놓지 않는 직사각형. 위치 = PKG 밑면 가운데에서 이 직사각형 가운데까지(블록의 dx·dy와 같은 기준)."""
    length_mm: float                 # PKG x(길이) 방향
    width_mm: float                  # PKG y(폭) 방향
    offset_x_mm: float = 0.0
    offset_y_mm: float = 0.0


@dataclass(frozen=True, slots=True)
class BallArray:
    """저장하는 볼 배열. 볼 높이는 이 층의 두께다."""
    diameter_mm: float               # 붙이기 전 볼 지름(눌려도 부피는 같다)
    pitch_mm: float                  # 이웃한 볼 가운데끼리의 거리(가로·세로 같음)
    masks: tuple[BallMask, ...] = field(default=(), metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class BallPlan:
    """시험 좌표(u, v)에 놓은 볼 배열: 첫 볼 가운데 (u0, v0)에서 간격 pitch로 nu × nv개, `masks` = (u0, u1, v0, v1)에 걸치는 볼은
    뺀다. side = 볼 기둥의 변, size = 놓을 자리와 걸침을 볼 때의 볼 크기."""
    side_mm: float
    size_mm: float
    pitch_mm: float
    u0: float
    v0: float
    nu: int
    nv: int
    masks: tuple[tuple[float, float, float, float], ...] = ()

    def centers(self) -> np.ndarray:
        """남은 볼의 가운데 (N, 2), v 줄 순서로."""
        u = self.u0 + self.pitch_mm * np.arange(self.nu)
        v = self.v0 + self.pitch_mm * np.arange(self.nv)
        V, U = np.meshgrid(v, u, indexing="ij")
        c = np.column_stack([U.ravel(), V.ravel()])
        return c[~self._masked(c)]

    def _masked(self, c: np.ndarray) -> np.ndarray:
        r = self.size_mm / 2.0 - _TOL
        out = np.zeros(len(c), dtype=bool)
        for a0, a1, b0, b1 in self.masks:
            out |= (c[:, 0] > a0 - r) & (c[:, 0] < a1 + r) & (c[:, 1] > b0 - r) & (c[:, 1] < b1 + r)
        return out

    @property
    def count(self) -> int:
        return len(self.centers())

    def as_layer(self, e: float, area_mm2: float) -> BallEffective:
        """볼 배열을 층 하나로 볼 때의 등가 값(가상 솔버·어림 계산용). 볼층 등가 재료와 같은 식이고 채움 비율은 볼 단면적의 합 ÷ 면적이다."""
        return effective(1.0, e, self.count * self.side_mm**2 / area_mm2)

    def columns(self, v_lo: float, v_hi: float) -> np.ndarray:
        """v 범위에 걸치는 볼이 있는 자리의 u(가운데), 커지는 순."""
        c = self.centers()
        half = self.side_mm / 2.0
        hit = (c[:, 1] + half > v_lo) & (c[:, 1] - half < v_hi)
        return np.unique(c[hit, 0])

    def inside(self, points: np.ndarray, shrink: float = 0.0) -> np.ndarray:
        """점 (N, 2)마다 남은 볼 기둥 단면 안(shrink만큼 안쪽)에 있는가."""
        p = np.asarray(points, dtype=float).reshape(-1, 2)
        i = np.clip(np.rint((p[:, 0] - self.u0) / self.pitch_mm), 0, self.nu - 1)
        j = np.clip(np.rint((p[:, 1] - self.v0) / self.pitch_mm), 0, self.nv - 1)
        c = np.column_stack([self.u0 + i * self.pitch_mm, self.v0 + j * self.pitch_mm])
        half = self.side_mm / 2.0 - shrink
        return (np.abs(p - c) < half).all(axis=1) & ~self._masked(c)

    def moved(self, swap: bool, su: float, sv: float, du: float, dv: float) -> BallPlan:
        """(u, v) → (su·u' + du, sv·v' + dv), swap이면 u' = v, v' = u."""
        def turn(lo_u: float, hi_u: float, lo_v: float, hi_v: float) -> tuple[float, float, float, float]:
            (a, b), (c, d) = ((lo_v, hi_v), (lo_u, hi_u)) if swap else ((lo_u, hi_u), (lo_v, hi_v))
            a, b = sorted((su * a + du, su * b + du))
            c, d = sorted((sv * c + dv, sv * d + dv))
            return a, b, c, d

        u0, _u1, v0, _v1 = turn(self.u0, self.u0 + (self.nu - 1) * self.pitch_mm,
                                self.v0, self.v0 + (self.nv - 1) * self.pitch_mm)
        nu, nv = (self.nv, self.nu) if swap else (self.nu, self.nv)
        return BallPlan(self.side_mm, self.size_mm, self.pitch_mm, u0, v0, nu, nv, tuple(turn(*m) for m in self.masks))


def plan_of(d: Mapping) -> BallPlan:
    """JSON으로 바꾼 `BallPlan`을 되돌린다."""
    return BallPlan(*(float(d[k]) for k in ("side_mm", "size_mm", "pitch_mm", "u0", "v0")), int(d["nu"]), int(d["nv"]),
                    tuple(tuple(float(v) for v in m) for m in d.get("masks", ())))  # type: ignore[misc]


def ball_side(diameter: float, height: float) -> float:
    """부피가 볼과 같은 사각 기둥의 변 √(π·D³ ÷ (6·H))."""
    return math.sqrt(math.pi * diameter**3 / (6.0 * height))


def _count(length: float, size: float, pitch: float) -> int:
    return max(0, math.floor((length - size) / pitch + 1e-9) + 1)


def ball_plan(balls: BallArray, height: float, length: float, width: float) -> BallPlan:
    """PKG 좌표(밑면 가운데 기준)의 볼 배열. 들어가는 만큼 등간격으로 가운데에 맞춘다. `array_errors`를 통과한 값에서만 부른다."""
    side = ball_side(balls.diameter_mm, height)
    size = max(side, float(balls.diameter_mm))
    p = float(balls.pitch_mm)
    nu, nv = _count(length, size, p), _count(width, size, p)
    masks = tuple((m.offset_x_mm - m.length_mm / 2, m.offset_x_mm + m.length_mm / 2,
                   m.offset_y_mm - m.width_mm / 2, m.offset_y_mm + m.width_mm / 2) for m in balls.masks)
    return BallPlan(side, size, p, -(nu - 1) * p / 2, -(nv - 1) * p / 2, nu, nv, masks)


def _positive(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0


def array_errors(balls: BallArray, height: float, length: float, width: float, bad: Callable[[str, str], None]) -> None:
    """볼 배열의 오류를 `bad(칸, 글)`로 알린다. 칸 = `diameter_mm`·`pitch_mm`·`masks[k].<칸>` 또는 ""(배열 전체)."""
    ok = True
    for name, label in (("diameter_mm", "볼 지름"), ("pitch_mm", "볼 간격")):
        if not _positive(getattr(balls, name)):
            bad(name, f"{label}은 0보다 커야 합니다")
            ok = False
    if len(balls.masks) > MAX_MASKS:
        bad("masks", f"마스킹은 {MAX_MASKS}개까지 넣을 수 있습니다(지금 {len(balls.masks)}개)")
        ok = False
    for k, m in enumerate(balls.masks):
        sized = True
        for name, label in (("length_mm", "길이"), ("width_mm", "폭")):
            if not _positive(getattr(m, name)):
                bad(f"masks[{k}].{name}", f"마스킹 {k + 1}의 {label}은 0보다 커야 합니다")
                sized = False
        for name in ("offset_x_mm", "offset_y_mm"):
            v = getattr(m, name)
            if not (isinstance(v, (int, float)) and math.isfinite(v)):
                bad(f"masks[{k}].{name}", f"마스킹 {k + 1}의 위치는 숫자여야 합니다")
                sized = False
        if sized and _positive(length) and _positive(width):
            for name, off, size, whole, label in (("offset_x_mm", m.offset_x_mm, m.length_mm, length, "길이"),
                                                  ("offset_y_mm", m.offset_y_mm, m.width_mm, width, "폭")):
                if abs(off) >= (size + whole) / 2 - _TOL:
                    bad(f"masks[{k}].{name}", f"마스킹 {k + 1}이 {label} 방향으로 PKG 밑면 밖에 있습니다")
                    sized = False
        ok = ok and sized
    if not (ok and _positive(height) and _positive(length) and _positive(width)):
        return
    d, p = float(balls.diameter_mm), float(balls.pitch_mm)
    side = ball_side(d, height)
    if height > d * (1.0 + 1e-9):
        bad("diameter_mm", f"층 두께 {height:g} mm가 볼 지름 {d:g} mm보다 큽니다. 볼이 붙으면 지름보다 낮아집니다")
    elif max(d, side) >= p - _TOL:
        what = f"볼 지름 {d:g} mm" if d >= side else f"층 두께 {height:g} mm로 눌린 볼의 폭 {side:.3g} mm"
        bad("pitch_mm", f"{what}가 볼 간격 {p:g} mm 이상이라 이웃한 볼과 닿습니다")
    elif (length / p + 1) * (width / p + 1) > 2 * MAX_BALLS:
        bad("pitch_mm", f"볼이 {MAX_BALLS:,}개를 넘습니다. 볼 간격을 확인하세요")
    else:
        n = ball_plan(balls, height, length, width).count
        if n > MAX_BALLS:
            bad("pitch_mm", f"볼이 {n:,}개로 {MAX_BALLS:,}개를 넘습니다. 볼 간격을 확인하세요")
        elif n == 0:
            bad("masks" if balls.masks else "pitch_mm", "놓을 볼이 하나도 없습니다. 마스킹과 볼 간격을 확인하세요")


def roller_sag(plan: BallPlan, x: float, radius: float, v_lo: float, v_hi: float) -> float | None:
    """x에 축이 있는 원통(축 = v 방향)의 꼭짓점이 볼 바닥 면을 지나 볼 사이로 들어가는 깊이. 볼에 바로 닿으면 0, 원통이 닿는
    볼이 없으면 None."""
    cols = plan.columns(v_lo, v_hi)
    if not len(cols):
        return None
    d = float(np.maximum(np.abs(cols - x) - plan.side_mm / 2.0, 0.0).min())
    return radius - math.sqrt(radius * radius - d * d) if d < radius - _TOL else None


@dataclass(frozen=True, eq=False, slots=True)
class BallMesh:
    """절점 (8N, 3) = (u, v, w)와 요소(0부터, 1–4 = 낮은 w 면을 +w에서 보아 반시계, 5–8 = 높은 w 면). `overmold.MoldedMesh`와 같은
    규칙이고, 볼마다 절점을 따로 가진다."""
    points: np.ndarray
    elements: np.ndarray
    faces_low: np.ndarray
    faces_high: np.ndarray
    sides: tuple[tuple[np.ndarray, tuple[float, float]], ...]


def ball_mesh(plan: BallPlan, w0: float, w1: float) -> BallMesh:
    """볼마다 육면체 요소 하나."""
    c = plan.centers()
    h = plan.side_mm / 2.0
    corner = np.array([(-h, -h), (h, -h), (h, h), (-h, h)])
    lo, hi = min(w0, w1), max(w0, w1)
    pts = np.empty((len(c), 8, 3))
    pts[:, :4, :2] = pts[:, 4:, :2] = c[:, None, :] + corner[None]
    pts[:, :4, 2], pts[:, 4:, 2] = lo, hi
    e = np.arange(8 * len(c), dtype=np.int64).reshape(-1, 8)
    sides = ((e[:, [0, 4, 7, 3]], (-1.0, 0.0)), (e[:, [1, 2, 6, 5]], (1.0, 0.0)),
             (e[:, [0, 1, 5, 4]], (0.0, -1.0)), (e[:, [3, 7, 6, 2]], (0.0, 1.0)))
    return BallMesh(pts.reshape(-1, 3), e, e[:, [0, 3, 2, 1]], e[:, [4, 5, 6, 7]], sides)


def uncovered(plan: BallPlan, rects: Sequence[tuple[float, float, float, float]]) -> int:
    """어느 사각형 (u0, u1, v0, v1) 하나에도 다 들지 않는 볼 수."""
    c, h = plan.centers(), plan.side_mm / 2.0
    ok = np.zeros(len(c), dtype=bool)
    for a0, a1, b0, b1 in rects:
        ok |= ((c[:, 0] - h >= a0 - _TOL) & (c[:, 0] + h <= a1 + _TOL) & (c[:, 1] - h >= b0 - _TOL)
               & (c[:, 1] + h <= b1 + _TOL))
    return int(np.count_nonzero(~ok))


__all__ = ["MAX_BALLS", "MAX_MASKS", "BallArray", "BallMask", "BallMesh", "BallPlan", "array_errors", "ball_mesh", "ball_plan",
           "ball_side", "plan_of", "roller_sag", "uncovered"]
