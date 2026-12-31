"""시험 기록의 가로축 정리: 기록 **전체**를 보고 x가 커지는 구간을 찾아 곡선에 쓸 점을 고른다(순수 함수).

저장 빈도가 높은 기록은 x가 적힌 자릿수에서 잘려 같은 값이 여러 행 이어지고(움직이기 전 몇 행은 모두 0), 잡음으로 조금 뒤로 가기도
한다. 처음 멈춘 행에서 자르면 쓸 점이 남지 않으므로, 이웃한 두 행이 아니라 전체에서 가장 크게 커진 구간을 쓴다.

- 하중을 풀며 뒤로 간 행은 뺀다. x의 잡음만큼 뒤로 간 행은 지금까지의 최대 x에 머문 것으로 보고 남긴다: 파손 순간의 몇 행이 여기에 들 수
  있다.
- 같은 x가 이어지는 행은 바로 앞 값에서 그 값까지의 사이에 고르게 놓는다. 하나로 줄이거나 평균하면 최대 하중과 파손 강하가 깎인다.
  옮기는 폭은 기록의 x 눈금 하나를 넘지 않는다.
- 이미 늘 커지는 기록은 값이 그대로다.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

BAND = 0.02        # 처음 자리로 볼 폭(커진 폭의 몫). 이보다 크게 뒤로 가면 하중을 푼 것으로 알린다
NOISE = 8.0        # x의 잡음 폭 = 뒤로 간 걸음의 중앙값의 이 배(정규 잡음이면 표준편차의 약 8배 = 가장 큰 값과 작은 값의 차이)
LIKELY = 0.7       # 기록에서 가장 크게 움직인 폭의 이 몫에 먼저 이른 쪽이 하중을 건 방향이다(뒤의 되돌아옴은 하중을 푼 것)
SIMILAR = 0.9      # 처음으로 되돌아온 기록이 여럿이면, 가장 긴 것의 이 몫을 넘는 첫 기록을 쓴다
THIN = 200         # 방향을 볼 때 기록을 이만큼의 토막으로 나눠 토막마다 중앙값을 쓴다(잡음과 튄 행에 흔들리지 않게)
MIN_POINTS = 3


@dataclass(frozen=True, eq=False, slots=True)
class AxisRows:
    """곡선에 쓸 점. `rows` = 원본의 행 번호(0 기준, 커지는 순서)."""
    x: np.ndarray
    y: np.ndarray
    rows: np.ndarray
    n_raw: int
    tied: int                  # x가 앞 점보다 커지지 않아 고르게 나눠 놓은 점
    back: int                  # 쓰는 구간 안에서 `BAND`보다 크게 뒤로 가 뺀 행
    back_by: float             # 그 가운데 가장 크게 뒤로 간 폭
    empty: int                 # 쓰는 구간 안에서 값이 비어 뺀 행
    other_runs: int            # x가 처음으로 되돌아가 쓰지 않은 다른 기록


def _rise(x: np.ndarray) -> np.ndarray:
    """점마다, 그 앞의 가장 작은 x에서 커진 폭."""
    return x - np.minimum.accumulate(x)


def direction(x: np.ndarray) -> float:
    """기록 전체에서 x가 커지는 쪽이면 1, 줄어드는 쪽이면 -1. 하중을 걸었다 푼 기록은 먼저 움직인 쪽이다."""
    v = np.asarray(x, dtype=np.float64)
    v = v[np.isfinite(v)]
    if v.size > 2 * THIN:
        v = np.array([np.median(c) for c in np.array_split(v, THIN)])
    if v.size < 2:
        return 1.0
    up, down = _rise(v), _rise(-v)
    far = LIKELY * max(float(up.max()), float(down.max()))
    if far <= 0 or not (down >= far).any():
        return 1.0
    return 1.0 if (up >= far).any() and np.argmax(up >= far) < np.argmax(down >= far) else -1.0


def _run_edges(x: np.ndarray) -> np.ndarray:
    """x가 맨 아래로 되돌아와 거기서부터 다시 커지는 곳에서 나눈 경계(처음 0, 끝 `x.size`). 잠깐 0이 찍혔다가 바로 제자리로 돌아온
    것은 나누지 않는다."""
    low, band = float(x.min()), BAND * float(np.ptp(x))
    side = np.where(x > low + 2 * band, 1, np.where(x <= low + band, -1, 0))
    at = np.flatnonzero(side)
    flip = np.flatnonzero(np.diff(side[at]))             # 위 → 아래, 아래 → 위로 바뀌는 자리(번갈아 나온다)
    edges, seen, top = [0], 0, low
    for n, k in enumerate(flip):
        if side[at[k]] < 0:
            continue
        top = max(top, float(x[seen: at[k] + 1].max()))
        seen = int(at[k + 1])
        if n + 1 == flip.size or x[at[flip[n + 1] + 1]] < top - 2 * band:
            edges.append(seen)
            top = low
    return np.array([*edges, x.size])


def _window(x: np.ndarray) -> tuple[int, int]:
    """가장 크게 커진 구간의 처음과 마지막 행. 앞의 쉬는 구간은 x가 가장 작은 행에서 시작하고, 끝은 최대 x가 이어지는 마지막 행이다."""
    rise = _rise(x)
    top = int(np.argmax(rise))
    band = BAND * float(rise[top])
    low = float(x[: top + 1].min())
    first = int(np.argmax(x[: top + 1] <= low + band))
    leave = np.flatnonzero(x[first: top + 1] > low + 2 * band)
    first += int(np.argmin(x[first: first + int(leave[0]) if leave.size else top + 1]))
    fell = np.flatnonzero(x[top:] < x[top] - band)
    stop = top + int(fell[0]) if fell.size else x.size
    return first, top + int(np.flatnonzero(x[top:stop] == x[top])[-1])


def _noise(x: np.ndarray) -> float:
    """x에 든 잡음의 폭. 하중을 풀 때처럼 뒤로 가는 걸음이 길게 이어지는 것은 잡음이 아니다(앞뒤로 자주 바뀌지 않으면 0)."""
    step = np.diff(x)
    step = step[step != 0]
    back = step < 0
    if not back.any() or np.count_nonzero(back[:-1] & ~back[1:]) < 0.1 * np.count_nonzero(back):
        return 0.0
    return NOISE * float(np.median(-step[back]))


def _spread(x: np.ndarray) -> np.ndarray:
    """줄지 않는 x에서 같은 값이 이어지는 점을 앞 값과 그 값 사이에 고르게 놓는다(첫 값은 하나뿐이어야 한다)."""
    start = np.flatnonzero(np.r_[True, np.diff(x) > 0])
    if start.size == x.size:
        return x
    count = np.diff(np.r_[start, x.size])
    step = np.r_[0.0, np.diff(x[start])]
    width = np.minimum(step, np.median(step[1:]))        # 오래 멈춘 뒤 크게 건너뛴 곳에서도 눈금 하나 안에 둔다
    left = np.repeat(start + count, count) - 1 - np.arange(x.size)      # 같은 값 가운데 뒤에 남은 점의 수
    return x - np.repeat(width / count, count) * left


def increasing_rows(x: np.ndarray, y: np.ndarray) -> AxisRows | None:
    """x가 늘 커지게 정리한 점. 전체에서 커지는 구간이 없거나(점 `MIN_POINTS`개 미만) 줄어드는 기록이면 None."""
    raw_x, raw_y = np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64)
    known = np.flatnonzero(np.isfinite(raw_x) & np.isfinite(raw_y))
    v = raw_x[known]
    if v.size < MIN_POINTS or np.ptp(v) <= 0 or direction(v) < 0:
        return None
    edges = _run_edges(v)
    runs = list(zip(edges[:-1], edges[1:], strict=True))
    rises = np.array([float(_rise(v[a:b]).max()) for a, b in runs])
    good = np.flatnonzero(rises >= SIMILAR * rises.max())
    a, b = runs[int(good[0])]
    first, last = (int(a) + i for i in _window(v[a:b]))
    band = BAND * float(v[last] - v[first])
    noise = min(_noise(v[first: last + 1]), band)
    fell = np.flatnonzero(v[last: b] < v[last] - noise)
    last = last + int(fell[0]) - 1 if fell.size else int(b) - 1
    top = np.maximum.accumulate(v[first: last + 1])
    behind = top - v[first: last + 1]
    keep = np.flatnonzero(behind <= noise)
    keep = keep[int(np.count_nonzero(top[keep] == top[0])) - 1:]       # 움직이기 전의 같은 값은 마지막 행만
    moved = _spread(top[keep])
    rising = np.r_[True, np.diff(moved) > 0]              # 자릿수 끝에서 구별되지 않는 점은 뺀다
    rows = known[first + keep][rising]
    if rows.size < MIN_POINTS:
        return None
    far = behind > band
    return AxisRows(moved[rising], raw_y[rows], rows, int(raw_x.size), int(np.count_nonzero(np.diff(top[keep]) == 0)),
                    int(np.count_nonzero(far)), float(behind[far].max()) if far.any() else 0.0,
                    int(known[last] - known[first] - (last - first)), int(np.count_nonzero(rises >= 0.5 * rises.max())) - 1)


__all__ = ["AxisRows", "MIN_POINTS", "direction", "increasing_rows"]
