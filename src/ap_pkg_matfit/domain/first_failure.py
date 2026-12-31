"""하중–변위 곡선의 첫 파손과 그 앞의 휨(계약 docs/contracts/stage38-bend-goals.md §2). 순수 계산.

첫 파손 = 앞선 최대 하중보다 `drop`(기본 20 %) 이상 처음 떨어지기 직전의 최대점. 여러 층이 차례로 깨져 일부만 떨어지는 곡선도 첫
강하를 잡으려고 결과 지표의 파손 판정(`curves.detect_failure`, 50 %)보다 작게 둔다.

점 하나가 아래로 튄 것은 파손이 아니다. 점이 조밀하면 잡음만으로도 어딘가에서 20 %가 떨어지므로 떨어진 상태가 이어지는지 본다: 떨어진
점의 앞과 뒤에서 이웃한 k점(최대 하중까지의 점 수 × `HOLD_SPAN`, 홀수)의 가운뎃값을 구해, 뒤가 앞보다 `HOLD_SHARE`와 `NOISE_FACTOR`가
정한 만큼 낮을 때만 파손이다. 점이 적은 곡선은 k = 1이다. 잡음이 없는 곡선의 답은 이 확인으로 달라지지 않는다."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .curves import CurveSeries, load_span, span_slope

FIRST_DROP = 0.2      # 앞선 최대의 20 % 이상 떨어지면 첫 파손
PEAK_FLOOR = 0.2      # 앞선 최대가 곡선 최대의 20 % 미만일 때의 강하는 접촉 초기 잡음으로 본다
HOLD_SPAN = 0.02      # 떨어진 상태를 확인하는 폭(최대 하중까지의 비율): 잡음을 고를 만큼 넓고 부분 파손의 계단보다 좁다
HOLD_SHARE = 0.25     # 가운뎃값이 `drop`의 1/4 넘게 내려가 있어야 한다. 점 하나만 튄 곳은 내려가지 않고, 떨어진 뒤 곧 다시 오르는 곡선은 남는다
NOISE_FACTOR = 6.0    # 그리고 가운뎃값 곡선에 남은 잡음(표준편차)의 6배 이상. 가장 튄 값끼리 견주게 되므로 3배로는 모자라다
BEND_EARLY = (0.1, 0.5)      # 휨을 보는 하중 구간(파손 전 최대 하중의 비율): 앞 구간 …
BEND_LATE = (0.5, 0.9)       # … 과 뒤 구간
_MIN_POINTS = 2              # 구간마다 있어야 하는 측정점 수(이보다 적으면 기울기를 견줄 수 없다)
_NOISE_POINTS = 20           # 최대 하중까지 점이 이보다 적으면 꺾인 곳과 잡음을 가릴 수 없어 잡음을 0으로 본다
_WINDOW_POINTS = 100         # 폭 안의 점이 이보다 많으면 고르게 솎아 가운뎃값을 구한다(점이 아주 많은 곡선의 계산량)


@dataclass(frozen=True, slots=True)
class FirstFailure:
    """`dropped`가 참이면 떨어지기 직전의 최대점, 거짓이면(급락 없음) 곡선의 최대점. `index`·`x`는 원래 곡선의 점이다. `load`는 그 점의
    하중이고, 잡음이 커서 최대점이 위로 튄 값인 곡선에서는 가운뎃값 곡선의 최대다(최대점을 그대로 읽으면 잡음 3 %에서 하중이 7 % 크다)."""
    index: int
    x: float
    load: float
    dropped: bool


def first_failure(curve: CurveSeries, drop: float = FIRST_DROP, *, noisy: bool = True) -> FirstFailure:
    """첫 파손. `noisy=False`는 측정 잡음이 없는 해석 곡선: 떨림을 잡음으로 보고 넘기면 한 층만 깨진 강하를 놓치므로 `NOISE_FACTOR`
    조건을 보지 않는다."""
    x, y, drop = curve.x, curve.y, float(drop)
    run_max = np.maximum.accumulate(y)[:-1]
    floor = PEAK_FLOOR * float(y.max())
    hits = np.nonzero((run_max > 0) & (run_max >= floor) & (y[1:] <= (1.0 - drop) * run_max))[0] + 1
    to_peak = int(np.argmax(y))
    k = max(1, 2 * ((int(HOLD_SPAN * to_peak) - 1) // 2) + 1)
    step = max(1, k // _WINDOW_POINTS)
    med = np.median(sliding_window_view(y, k)[::step, ::step], axis=1)          # med[r] = y[r·step]부터 k점의 가운뎃값
    left = _noise(x[k // 2: k // 2 + y.size - k + 1: step], med, -(-k // step)) if noisy and to_peak >= _NOISE_POINTS else 0.0
    at = _first_lasting(y, hits, k, step, med, drop, left)
    index = to_peak if at is None else int(np.argmax(y[:at]))
    load = float(y[index])
    if noisy and k > 1 and NOISE_FACTOR * _noise(x, y, k) > HOLD_SHARE * drop * load:
        load = min(load, float(med.max() if at is None else med[: (at - k) // step + 1].max()))
    return FirstFailure(index, float(x[index]), load, at is not None)


def _first_lasting(y: np.ndarray, hits: np.ndarray, k: int, step: int, med: np.ndarray, drop: float,
                   noise: float) -> int | None:
    """떨어진 점 `hits` 가운데 떨어진 상태가 이어지는 첫 점. 없으면 None. `noise` = 가운뎃값 `med`에 남은 잡음."""
    highest = np.maximum.accumulate(med)

    def lasting(at: np.ndarray, after: np.ndarray, rest: int) -> np.ndarray:
        level = highest[(at - k) // step]
        return level - after >= np.maximum(HOLD_SHARE * drop * level, NOISE_FACTOR * noise * math.sqrt(k / rest))
    hits = hits[hits >= k]                                           # 앞쪽 k점이 없는 자리(처음 2 %)는 닿을 때 튄 하중이다
    whole = hits[hits <= y.size - k]
    found = whole[lasting(whole, med[np.minimum(-(-whole // step), med.size - 1)], k)]
    if found.size:
        return int(found[0])
    for at in hits[hits > y.size - k]:                               # 기록이 파손 직후에 끝난 곡선은 남은 점으로 본다
        if lasting(at, np.median(y[at:]), y.size - int(at)):
            return int(at)
    return None


def _noise(x: np.ndarray, y: np.ndarray, lag: int) -> float:
    """곡선에 섞인 잡음의 표준편차: `lag`만큼 떨어진 두 이웃을 이은 직선에서 벗어난 크기의 가운뎃값으로 구한다. 곧은 곳은 0이고, 급락한 몇
    곳은 가운뎃값에 들지 않는다."""
    if y.size <= 2 * lag:
        return 0.0
    left, mid, right = (slice(None, -2 * lag), slice(lag, -lag), slice(2 * lag, None))
    w = (x[mid] - x[left]) / (x[right] - x[left])
    off = np.abs(y[mid] - (1.0 - w) * y[left] - w * y[right]) / np.sqrt(1.0 + (1.0 - w) ** 2 + w ** 2)
    return float(np.median(off)) / 0.6745                            # 정규분포에서 |값|의 가운뎃값 = 0.6745 표준편차


def bend_ratio(curve: CurveSeries, until: float) -> float | None:
    """`until`(보통 첫 파손 변위)까지의 곡선에서 (50~90 % 하중 구간 기울기) / (10~50 % 구간 기울기). 곧은 곡선이면 1, 파손 전에
    눕는(소성·층간 미끄러짐) 곡선이면 1보다 작다. 구간에 측정점이 모자라거나 기울기를 구할 수 없으면 None."""
    keep = curve.x <= float(until) + 1e-12
    if int(keep.sum()) < 3:
        return None
    slopes = []
    for lo, hi in (BEND_EARLY, BEND_LATE):
        span = load_span(curve, lo, hi, float(until))
        if span is None or int(((curve.x >= span[0]) & (curve.x <= span[1])).sum()) < _MIN_POINTS:
            return None
        slopes.append(span_slope(curve, *span))
    early, late = slopes
    return None if early is None or late is None or not early > 0 else late / early


__all__ = ["FIRST_DROP", "PEAK_FLOOR", "FirstFailure", "first_failure", "bend_ratio"]
