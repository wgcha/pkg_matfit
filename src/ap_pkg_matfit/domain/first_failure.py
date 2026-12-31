"""하중–변위 곡선의 첫 파손과 그 앞의 휨(계약 docs/contracts/stage38-bend-goals.md §2). 순수 계산.

첫 파손 = 앞선 최대 하중보다 `drop`(기본 20 %) 이상 처음 떨어지기 직전의 최대점. 여러 층이 차례로 깨져 일부만 떨어지는 곡선도 첫
강하를 잡으려고 결과 지표의 파손 판정(`curves.detect_failure`, 50 %)보다 작게 둔다."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .curves import CurveSeries, load_span, span_slope

FIRST_DROP = 0.2      # 앞선 최대의 20 % 이상 떨어지면 첫 파손
PEAK_FLOOR = 0.2      # 앞선 최대가 곡선 최대의 20 % 미만일 때의 강하는 접촉 초기 잡음으로 본다
BEND_EARLY = (0.1, 0.5)      # 휨을 보는 하중 구간(파손 전 최대 하중의 비율): 앞 구간 …
BEND_LATE = (0.5, 0.9)       # … 과 뒤 구간
_MIN_POINTS = 2              # 구간마다 있어야 하는 측정점 수(이보다 적으면 기울기를 견줄 수 없다)


@dataclass(frozen=True, slots=True)
class FirstFailure:
    """`dropped`가 참이면 떨어지기 직전의 최대점, 거짓이면(급락 없음) 곡선의 최대점."""
    index: int
    x: float
    load: float
    dropped: bool


def first_failure(curve: CurveSeries, drop: float = FIRST_DROP) -> FirstFailure:
    y = curve.y
    run_max = np.maximum.accumulate(y)[:-1]
    floor = PEAK_FLOOR * float(y.max())
    hits = np.nonzero((run_max > 0) & (run_max >= floor) & (y[1:] <= (1.0 - float(drop)) * run_max))[0]
    index = int(np.argmax(y[: int(hits[0]) + 1])) if hits.size else int(np.argmax(y))
    return FirstFailure(index, float(curve.x[index]), float(y[index]), bool(hits.size))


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
