"""시험 하중–변위 곡선 앞의 휜 구간(toe)을 찾아 없앤다(계약 docs/contracts/toe-compensation.md). 순수 계산.

시편 휨·지그 유격·평행 어긋남이 자리 잡는 동안 하중은 완만하게 휘어 오르고, 그 뒤에야 시편의 강성대로 곧게 오른다. 해석 모델에는 이
구간이 없다. ASTM D790 부속서의 toe compensation처럼 곧은 구간의 직선을 하중 0까지 늘려 만나는 변위를 새 0점으로 삼는다. 길이는
곡선마다 찾는다(고정값 없음).

찾는 법: 첫 파손 전까지에서 하중이 `RISE`만큼 오르는 창의 기울기가 가장 큰 자리를 고르고, 그 직선에서 벗어나지 않는 데까지 앞뒤로 넓혀
다시 맞춘다. 넓힌 구간의 앞 반과 뒤 반의 기울기가 다르면(끝까지 휘는 곡선) 곧은 구간이 없다고 보고 고치지 않는다."""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Literal

import numpy as np

from .curves import AxisKind, CurveSeries
from .first_failure import first_failure

GRID = 200             # 첫 파손 전까지를 고른 간격으로 나눠 보는 칸 수(칸 안의 점은 평균 — 잡음을 줄인다)
RISE = 0.3             # 기울기를 재는 창: 하중이 최대의 이만큼 오르는 구간
OFF_LINE = 0.01        # 직선에서 최대 하중의 이만큼 벗어나면(이웃 `AROUND`칸의 평균) 곧은 구간 밖이다
AROUND = 9             # 잡음 한 점이 튄 것과 휜 것을 가리려고 평균하는 칸 수. 평균에 남는 잡음의 3배까지는 곧은 것으로 본다
MIN_SHARE = 0.4        # 곧은 구간은 하중이 최대의 이만큼은 올라야 한다
BENT = 1.1             # 뒤 반 기울기 ÷ 앞 반 기울기가 이보다 크면 끝까지 휘는 곡선이다
ARCHED = 1.07          # 가운데 반의 기울기 ÷ 전체 기울기가 이보다 크면 곧은 구간 없이 휘었다가 눕는 곡선이다
MIN_SHIFT = 0.02       # 옮길 폭이 첫 파손 변위의 이만큼도 안 되면 고칠 것이 없다
UNSURE = 0.03          # 직선 기울기의 표준 오차가 이보다 크면 잡음 때문에 정할 수 없다
MIN_POINTS = 12        # 첫 파손까지 점이 이보다 적으면 곧은 구간을 가릴 수 없다
_MIN_CELLS = 8


@dataclass(frozen=True, slots=True)
class Toe:
    """`status`: "found" = 고칠 구간이 있음, "none" = 처음부터 곧음(고칠 것 없음), "unclear" = 곧은 구간이 뚜렷하지 않아 고치지 않음.
    `zero` = 새 0점이 되는 변위, `line_from` = 곧은 구간이 시작하는 변위(둘 다 원래 곡선의 x, mm), `slope` = 그 직선의 기울기 N/mm."""
    status: Literal["found", "none", "unclear"]
    zero: float = 0.0
    line_from: float = 0.0
    slope: float = 0.0


def _cells(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """고른 간격의 칸마다 점의 평균. 점이 칸보다 성기면 이은 선에서 읽는다."""
    if x.size < 2 * GRID:
        grid = np.linspace(x[0], x[-1], GRID)
        return grid, np.interp(grid, x, y)
    at = np.minimum(((x - x[0]) / (x[-1] - x[0]) * GRID).astype(int), GRID - 1)
    n = np.bincount(at, minlength=GRID)
    has = n > 0
    return np.bincount(at, x, GRID)[has] / n[has], np.bincount(at, y, GRID)[has] / n[has]


def _line(x: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    k, b = np.polyfit(x, y, 1)
    return float(k), float(b)


def _steepest(x: np.ndarray, y: np.ndarray, top: float) -> tuple[int, int] | None:
    """하중이 `RISE`만큼 오르는 창 가운데 기울기가 가장 큰 것(칸 번호, 끝은 뺀 값)."""
    level = np.maximum.accumulate(y)
    best, found = 0.0, None
    for i in range(x.size - _MIN_CELLS):
        j = max(int(np.searchsorted(level, y[i] + RISE * top)) + 1, i + _MIN_CELLS)
        if j > x.size:
            break
        k = _line(x[i:j], y[i:j])[0]
        if k > best:
            best, found = k, (i, j)
    return found


def _straight(x: np.ndarray, y: np.ndarray, i: int, j: int, top: float, few: float) -> tuple[int, int, float, float]:
    """창을 직선에서 벗어나지 않는 데까지 앞뒤로 넓히고 다시 맞춘 (처음, 끝, 기울기, 절편)."""
    k, b = _line(x[i:j], y[i:j])
    ones = np.ones(AROUND)
    count = np.convolve(np.ones(x.size), ones, "same")
    for _ in range(6):
        off = y - (k * x + b)
        noise = float(np.sqrt(np.mean(off[i:j] ** 2)))
        near = np.abs(np.convolve(off, ones, "same") / count) <= max(OFF_LINE * top, 3.0 * noise * min(1.0, few / AROUND) ** 0.5)
        mid = (i + j) // 2
        far = np.nonzero(~near)[0]
        i2 = int(far[far < mid].max()) + 1 if (far < mid).any() else 0
        j2 = int(far[far >= mid].min()) if (far >= mid).any() else x.size
        if j2 - i2 < _MIN_CELLS or (i2, j2) == (i, j):
            break
        i, j = i2, j2
        k, b = _line(x[i:j], y[i:j])
    return i, j, k, b


def _slope(x: np.ndarray, y: np.ndarray, few: float) -> tuple[float, float]:
    """맞춘 직선의 기울기와 그 표준 오차. `few` = 점이 성겨 이은 선에서 읽은 칸이 실제 점보다 몇 배 많은가."""
    k, b = _line(x, y)
    noise = float(np.sqrt(few * ((y - k * x - b) ** 2).sum() / max(x.size - 2, 1)))
    return k, noise / float(np.sqrt(((x - x.mean()) ** 2).sum()))


def find_toe(curve: CurveSeries) -> Toe:
    """하중–변위 곡선의 휜 앞부분. 시간 축이거나 점이 모자라면 "unclear"."""
    if curve.x_kind != AxisKind.DISPLACEMENT:
        return Toe("unclear")
    ff = first_failure(curve)
    n = ff.index + 1
    if n < MIN_POINTS or not ff.load > 0:
        return Toe("unclear")
    x, y = _cells(curve.x[:n], curve.y[:n])
    top = float(ff.load)
    window = _steepest(x, y, top)
    if window is None:
        return Toe("unclear")
    few = max(1.0, x.size / n)
    i, j, k, b = _straight(x, y, *window, top, few)
    if not k > 0 or k * (x[j - 1] - x[i]) < MIN_SHARE * top:
        return Toe("unclear")
    zero, reach = -b / k, float(curve.x[ff.index] - curve.x[0])
    error = _slope(x[i:j], y[i:j], few)[1] / k                       # 기울기의 상대 오차. 0점의 오차는 직선 가운데까지의 거리에 비례한다
    if error > UNSURE:
        return Toe("unclear")
    if zero - min(float(curve.x[0]), 0.0) < max(MIN_SHIFT * reach, 3.0 * error * (float(x[i:j].mean()) - zero)):
        return Toe("none")
    half, quarter = (i + j) // 2, (j - i) // 4
    (early, e1), (late, e2) = _slope(x[i:half], y[i:half], few), _slope(x[half:j], y[half:j], few)
    middle, e3 = _slope(x[i + quarter:j - quarter], y[i + quarter:j - quarter], few)
    if not early > 0 or late > BENT * early + 2.0 * float(np.hypot(e1, e2)) or middle > ARCHED * k + 2.0 * e3:
        return Toe("unclear")
    return Toe("found", float(zero), float(max(x[i], zero)), float(k))


def remove_toe(curve: CurveSeries, toe: Toe) -> CurveSeries:
    """0점을 `toe.zero`로 옮기고 휜 구간을 직선으로 바꾼 곡선(첫 점 = (0, 0)). `toe.status`가 "found"가 아니면 그대로."""
    if toe.status != "found":
        return curve
    keep = curve.x > toe.zero + 1e-9 * max(abs(toe.zero), 1.0)
    x = curve.x[keep] - toe.zero
    y = np.where(curve.x[keep] < toe.line_from, toe.slope * x, curve.y[keep])
    note = f"toe:-{toe.zero:.6g},line_from={toe.line_from:.6g},slope={toe.slope:.6g}"
    return dataclasses.replace(curve, x=np.concatenate(([0.0], x)), y=np.concatenate(([0.0], y)), history=(*curve.history, note))


__all__ = ["Toe", "find_toe", "remove_toe"]
