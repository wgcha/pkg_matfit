"""천천히 하는 외연 해석이 정적이라고 볼 만한지 운동 에너지 비율로 점검(계약 stage27-tape-static §4). 시험 종류를 모른다.

팔 요소의 아워글라스 제어(IHQ 6, QM 1.0)는 굽힘 에너지의 일부를 아워글라스 에너지로 센다. 그래서 비율의 분모는
내부 + 아워글라스 에너지이고, 같은 이유로 아워글라스 비율은 점검하지 않는다.
처방 운동으로 끌려가는 무거운 지그의 운동 에너지는 정적인지와 무관하므로, 부르는 쪽이 구해 `carried`로 넘기면 뺀다.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

import numpy as np

from .errors import ErrorCode, MatfitError

KINETIC_LIMIT = 0.05
KINETIC_FLAG = "kinetic_energy_high"
INVALID_FLAG = "energy_invalid"        # 에너지나 시각에 NaN·무한대가 있음(발산한 계산)
UNCHECKED_FLAG = "energy_unchecked"    # 볼 에너지 기록이 없어 점검하지 못함(판독기가 붙인다)
FLAG_NOTES: Mapping[str, str] = MappingProxyType({     # 결과에 남는 표시 → 사람에게 보일 글
    KINETIC_FLAG: "하중을 너무 빠르게 주어 정적 결과로 보기 어렵습니다 — 속도를 낮추거나 종료 시간을 늘리세요",
    UNCHECKED_FLAG: "해석 결과에 에너지 기록이 없어 하중을 너무 빠르게 주었는지 점검하지 못했습니다",
})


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

    @property
    def finite(self) -> bool:
        return all(bool(np.isfinite(a).all()) for a in (self.time, self.kinetic, self.internal, self.hourglass))


def kinetic_ratio(hist: EnergyHistory, t_from: float, carried: np.ndarray | None = None) -> float | None:
    """`t_from`부터 운동 에너지 ÷ (내부 + 아워글라스 에너지)의 최댓값. 그 뒤에 볼 기록이 없거나 이력에 숫자가 아닌 값이
    있으면 None. `t_from`은 하중 초반(내부 에너지가 작아 비율이 의미 없는 구간)을 빼는 시각이다.
    `carried` = 운동 에너지에서 뺄 값 mJ(`hist.time`의 시각마다, 이력과 같은 반폭·전체 기준). 빼고 음수가 되면 0으로 본다."""
    if not hist.finite:
        return None
    moving = hist.kinetic
    if carried is not None:
        away = np.asarray(carried, dtype=float)
        if away.shape != hist.time.shape or not np.isfinite(away).all():
            raise MatfitError(ErrorCode.INVALID_INPUT, "뺄 에너지는 에너지 이력과 길이가 같은 유한한 값이어야 합니다")
        moving = np.maximum(moving - away, 0.0)
    total = hist.internal + hist.hourglass
    sel = (hist.time >= t_from) & (total > 0)
    return float(np.max(moving[sel] / total[sel])) if sel.any() else None


def energy_flags(hist: EnergyHistory, t_from: float, limit: float = KINETIC_LIMIT,
                 carried: np.ndarray | None = None) -> tuple[str, ...]:
    """("energy_invalid",) = 이력에 NaN·무한대가 있음, ("kinetic_energy_high",) = 운동 에너지 비율이 `limit`을 넘음, 아니면 ()."""
    if not hist.finite:
        return (INVALID_FLAG,)
    ratio = kinetic_ratio(hist, t_from, carried)
    return (KINETIC_FLAG,) if ratio is not None and ratio > limit else ()


__all__ = ["FLAG_NOTES", "INVALID_FLAG", "KINETIC_FLAG", "KINETIC_LIMIT", "UNCHECKED_FLAG", "EnergyHistory", "energy_flags",
           "kinetic_ratio"]
