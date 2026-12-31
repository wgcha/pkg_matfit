"""충격 시험 기록(하중–시간)의 정리와 검사(테이프 고속 시험, `TestKind.impact_record`).

기록에는 때리기 전의 긴 쉬는 구간이 붙어 있고 하중은 20 ~ 35 µs 만에 오른다. 등록할 때 쉬는 구간을 빼고 시작점을 맞춘다
(`from_first_load`): 그대로 두면 해석 종료 시간이 기록 길이만큼 길어지고, 영점의 작은 어긋남이 긴 시간 동안 쌓여 충격량이 틀리고,
반복 시험의 평균에서 봉우리가 뭉개진다. 끝은 첫 충격이 끝난 곳을 추천할 뿐이고(`first_impact_end`) 하중 값은 고치지 않는다 —
사용자가 고칠 것은 `record_notes`가 글로 알린다.
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np

from .curves import CurveSeries, _trapz
from .lowpass import window_s

FIRST_LOAD = 0.15          # 시작점 = 하중의 크기가 가장 큰 값의 이 몫을 처음 넘는 점. 더 낮으면 잡음에 걸린다
LEAD_S = 3.0e-5            # 시작점 앞에 남기는 시간(충돌부터 시작점까지는 약 17 µs). 정리한 기록에서는 이 시각이 시작점이다
RISE_S = (1.0e-6, 5.0e-3)  # 하중이 최대의 90 %까지 오르는 시간의 있을 법한 범위(보통 20 ~ 35 µs). 단위를 잘못 고르면 1,000배씩 벗어난다
MIN_RISE_POINTS = 4        # 시작점부터 최대의 90 %까지의 점 수. 이보다 적으면 최대 하중이 1 % 넘게 낮게 남을 수 있다
MIN_QUIET_POINTS = 20      # 영점을 보는 데 필요한 때리기 전의 점 수
IMPULSE_ERROR = 0.01       # 영점 때문에 충격량이 이보다 많이 틀리면 알린다
REST_S = 2.0e-4            # 하중이 이만큼 쉬면 첫 충격이 끝난 것이다(지그 판의 울림 주기 약 70 µs의 3배)
LONG_TAIL_S = 1.0e-3       # 첫 충격 뒤의 기록이 이보다 짧으면 자르지 않는다
FINE_STEP_S = 5.0e-6       # 거른 뒤 견주는 시험은 점 간격이 이 이하면 거른 최대 하중이 1 % 안에서 맞는다


def first_load(force: np.ndarray) -> int:
    """처음 하중이 걸리는 점의 번호. 점 하나짜리 잡음은 지나친다. 부호는 보지 않는다(하중이 모두 0이면 0)."""
    size = np.abs(force)
    loaded = size >= FIRST_LOAD * size.max()
    both = loaded[:-1] & loaded[1:]
    return int(np.argmax(both if both.any() else loaded))


def _start_time(x: np.ndarray, y: np.ndarray, i: int) -> float:
    """`i`번 점과 그 앞 점 사이에서 시작점 하중을 지난 시각(직선 보간)."""
    level = FIRST_LOAD * float(np.abs(y).max())
    if i == 0 or not y[i - 1] < level <= y[i]:
        return float(x[i])
    return float(x[i - 1] + (level - y[i - 1]) / (y[i] - y[i - 1]) * (x[i] - x[i - 1]))


def from_first_load(curve: CurveSeries) -> tuple[CurveSeries, float]:
    """때리기 전 구간을 빼고 시작점이 `LEAD_S`가 되게 시간을 옮긴 곡선과, 원래 기록에서 시작점의 시각. 하중이 음수로 시작하는
    기록(부호를 고쳐야 한다)은 그대로 둔다."""
    x, y = curve.x, curve.y
    i = first_load(y)
    start = _start_time(x, y, i)
    if y[i] <= 0 or (x[0] >= 0 and abs(start - LEAD_S) < 1e-9):      # 부호가 반대이거나 이미 정리한 기록
        return curve, start
    keep = x >= start - LEAD_S
    return replace(curve, x=x[keep] - start + LEAD_S, y=y[keep],
                   history=(*curve.history, f"first_load:{start:.9g}s->{LEAD_S:g}s")), start


def _zero(x: np.ndarray, y: np.ndarray, i: int) -> tuple[float, int, float]:
    """때리기 전 하중의 (평균, 점 수, 평균의 불확실한 폭). 점이 모자라면 평균은 0으로 본다. `i` = 시작점의 번호."""
    quiet = y[x < x[i] - LEAD_S]
    if quiet.size < MIN_QUIET_POINTS:
        return 0.0, quiet.size, 0.0
    return float(quiet.mean()), quiet.size, 3.0 * float(quiet.std()) / quiet.size ** 0.5


def first_impact_end(x: np.ndarray, y: np.ndarray) -> int:
    """첫 충격이 끝난 점의 번호(포함): 하중이 `REST_S` 동안 쉬는 곳. 뒤에 다시 걸리는 하중이 없고 남은 기록이 짧으면 마지막 점.
    점 간격이 `REST_S`보다 넓으면(시간 단위를 잘못 고른 기록) 쉬는 곳을 가릴 수 없어 마지막 점이다."""
    if np.median(np.diff(x)) >= REST_S:
        return x.size - 1
    i = first_load(y)
    zero = _zero(x, y, i)[0]
    loaded = i + np.flatnonzero(np.abs(y[i:] - zero) >= FIRST_LOAD * np.abs(y).max())
    if not loaded.size:                                      # 숫자가 아닌 값이 섞인 기록: 곡선을 만들 때 거절한다
        return x.size - 1
    rests = np.flatnonzero(np.diff(x[loaded]) > REST_S)
    last = x[loaded[rests[0]] if rests.size else loaded[-1]]
    if not rests.size and x[-1] - last <= LONG_TAIL_S:
        return x.size - 1
    return int(np.searchsorted(x, last + REST_S))


def first_impact(curve: CurveSeries) -> CurveSeries:
    """첫 충격이 끝난 곳까지만 남긴 곡선(뒤에 남은 기록이 짧으면 그대로)."""
    end = first_impact_end(curve.x, curve.y)
    if end == curve.x.size - 1:
        return curve
    return replace(curve, x=curve.x[: end + 1], y=curve.y[: end + 1],
                   history=(*curve.history, f"trim:0..{end}/{curve.x.size}"))


def record_notes(x: np.ndarray, y: np.ndarray, lowpass_hz: float = 0.0, rows: np.ndarray | None = None) -> tuple[str, ...]:
    """등록하기 전에 사용자가 고쳐야 할 것(없으면 빈 튜플). 끝점 번호는 점마다의 원본 행 번호 `rows`(없으면 `x`의 번호)다. `lowpass_hz` = 데이터를 거른 뒤 견주는 시험이면
    그 주파수(`TestKind.lowpass_hz`)."""
    i, top = first_load(y), float(np.abs(y).max())
    if top == 0:
        return ("하중이 모두 0입니다 — 하중 열을 확인하세요",)
    if y[i] < 0:
        return (f"처음 걸리는 하중이 음수입니다({y[i]:.4g} N) — 하중 부호를 반전하세요",)
    rise = int(np.argmax(y[i:] >= 0.9 * y[i:].max()))
    took = float(x[i + rise] - x[max(i - 1, 0)])
    if took > 0 and not RISE_S[0] <= took <= RISE_S[1]:
        return (f"하중이 오르는 데 {took:.2g}초가 걸려 고속 충격 기록으로는 너무 {'길' if took > RISE_S[1] else '짧'}습니다(보통 "
                "0.00002 ~ 0.00004초) — 시간 단위를 확인하세요",)
    lasts = float(x[-1]) - _start_time(x, y, i)
    if lowpass_hz and lasts < (window := window_s(lowpass_hz)):
        return (f"하중이 걸린 뒤의 기록이 {1e6 * lasts:.3g} µs뿐이라, {lowpass_hz / 1000:g} kHz로 거른 뒤 견주는 이 시험에는 너무 "
                f"짧습니다(적어도 {1e6 * window:.0f} µs) — 테이프가 떨어질 때까지 담긴 기록을 넣으세요",)
    if rise < MIN_RISE_POINTS and not (lowpass_hz and float(np.median(np.diff(x))) <= FINE_STEP_S * (1.0 + 1e-6)):
        return (f"점 간격이 {1e6 * float(np.median(np.diff(x))):.3g} µs라 하중이 오르는 동안의 점이 {rise}개뿐이어서 최대 하중이 낮게 남을 "
                "수 있습니다 — 점 간격이 5 µs 이하(권장 1 µs)인 기록을 넣으세요",)
    out: list[str] = []
    if i == 0:
        out.append(f"기록이 이미 하중이 걸린 상태({y[0]:.4g} N, 최대의 {100 * y[0] / top:.0f} %)에서 시작해 시작점을 맞추기 어렵습니다 — "
                   "때리기 전부터 담긴 기록을 넣으세요")
    end = first_impact_end(x, y)
    zero, before, doubt = _zero(x, y, i)
    rest = float(x[end] - x[before])
    impulse = float(_trapz(y[before:end + 1], x[before:end + 1])) - zero * rest
    if abs(zero) > doubt and abs(zero) * rest > IMPULSE_ERROR * abs(impulse):
        out.append(f"때리기 전 하중의 평균이 {zero:.4g} N(최대의 {100 * zero / top:.2g} %)이라 충격량이 약 "
                   f"{100 * abs(zero) * rest / abs(impulse):.0f} % 틀립니다 — 모든 하중에서 {zero:.4g} N을 빼고 넣으세요")
    if end < x.size - 1:
        out.append(f"첫 충격은 {1e3 * float(x[end]):.4g} ms에 끝났는데 기록이 {1e3 * float(x[-1] - x[end]):.3g} ms 더 이어져 충격량이 "
                   f"어긋나고 해석 종료 시간이 길어집니다 — 끝점을 {end if rows is None else rows[end]} 근처로 줄이세요")
    return tuple(out)


__all__ = ["FIRST_LOAD", "LEAD_S", "first_impact", "first_impact_end", "first_load", "from_first_load", "record_notes"]
