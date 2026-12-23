"""천천히 하는 외연 해석이 정적이라고 볼 만한지 운동 에너지 비율로 점검(계약 stage27-tape-static §4). 시험 종류를 모른다.

팔 요소의 아워글라스 제어(IHQ 6, QM 1.0)는 굽힘 에너지의 일부를 아워글라스 에너지로 센다. 그래서 비율의 분모는
내부 + 아워글라스 에너지이고, 같은 이유로 아워글라스 비율은 점검하지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .errors import ErrorCode, MatfitError

KINETIC_LIMIT = 0.05
KINETIC_FLAG = "kinetic_energy_high"


@dataclass(frozen=True, eq=False, slots=True)
class EnergyHistory:
    """전체 모델의 에너지 이력(시각 s, 에너지 mJ). 반폭 모델이면 모두 절반이라 비율은 그대로다."""
    time: np.ndarray
    kinetic: np.ndarray
    internal: np.ndarray
    hourglass: np.ndarray

    def __post_init__(self) -> None:
        for name in ("time", "kinetic", "internal", "hourglass"):
            a = np.array(getattr(self, name), dtype=float)
            a.flags.writeable = False
            object.__setattr__(self, name, a)
        if self.time.ndim != 1 or any(a.shape != self.time.shape for a in (self.kinetic, self.internal, self.hourglass)):
            raise MatfitError(ErrorCode.INVALID_INPUT, "에너지 이력은 시각과 길이가 같은 1차원 배열이어야 합니다")


def kinetic_ratio(hist: EnergyHistory, t_from: float) -> float | None:
    """`t_from`부터 운동 에너지 ÷ (내부 + 아워글라스 에너지)의 최댓값. 그 뒤에 볼 기록이 없으면 None.
    `t_from`은 하중 초반(내부 에너지가 작아 비율이 의미 없는 구간)을 빼는 시각이다."""
    total = hist.internal + hist.hourglass
    sel = (hist.time >= t_from) & (total > 0)
    return float(np.max(hist.kinetic[sel] / total[sel])) if sel.any() else None


def energy_flags(hist: EnergyHistory, t_from: float, limit: float = KINETIC_LIMIT) -> tuple[str, ...]:
    """운동 에너지 비율이 `limit`을 넘으면 ("kinetic_energy_high",), 아니면 ()."""
    ratio = kinetic_ratio(hist, t_from)
    return (KINETIC_FLAG,) if ratio is not None and ratio > limit else ()


__all__ = ["KINETIC_FLAG", "KINETIC_LIMIT", "EnergyHistory", "energy_flags", "kinetic_ratio"]
