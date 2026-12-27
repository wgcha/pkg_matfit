"""하중–시간 곡선의 저역 통과(계약 stage30-tape-shear §6.2). numpy만 쓴다.

가우스 창과의 합성이라 시간이 밀리지 않고 넘침이 없다. 곡선의 앞은 0(부딪히기 전), 뒤는 끝값이 이어진다고 본다. 견주는 두 곡선은
같은 구간으로 자른 뒤 걸러야 끝의 처리가 같다.
"""
from __future__ import annotations

import math

import numpy as np

HALF_POWER = math.sqrt(math.log(2.0)) / (2.0 * math.pi)      # 창의 표준편차 × 거르는 주파수: 그 주파수에서 −3 dB
STEPS = 20                         # 창의 표준편차를 나누는 최소 점 수
REACH = 5.0                        # 창을 자르는 폭(표준편차의 배수)


def window_s(cutoff_hz: float) -> float:
    """거르는 창의 폭(높이와 넓이가 같은 사각 창). 이보다 짧은 하중은 거르면 모양이 남지 않는다."""
    return math.sqrt(2.0 * math.pi) * HALF_POWER / cutoff_hz


def lowpass(time: np.ndarray, force: np.ndarray, cutoff_hz: float) -> np.ndarray:
    """`cutoff_hz` 위의 떨림을 지운 하중(같은 시각). `time`은 늘어나기만 하면 되고 간격이 고르지 않아도 된다."""
    width = HALF_POWER / cutoff_hz
    span = float(time[-1] - time[0])
    count = max(math.ceil(STEPS * span / width), time.size - 1)
    even = np.linspace(time[0], time[-1], count + 1)
    pad = math.ceil(REACH * width * count / span)
    filled = np.pad(np.interp(even, time, force), pad, constant_values=(0.0, float(force[-1])))
    pass_ = np.exp(-2.0 * (math.pi * width * np.fft.rfftfreq(filled.size, span / count)) ** 2)
    smooth = np.fft.irfft(np.fft.rfft(filled) * pass_, filled.size)[pad:pad + count + 1]
    return np.interp(time, even, smooth)


__all__ = ["lowpass", "window_s"]
