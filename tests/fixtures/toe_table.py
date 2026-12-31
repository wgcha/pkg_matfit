"""처음 휘다가 곧게 오르는 굽힘 시험 표(가상)."""
from __future__ import annotations

from pathlib import Path

import numpy as np


def toe_csv(path: Path, toe: float = 0.12) -> Path:
    """처음 `toe`까지 휘다가 곧게 오르고, 곧은 직선을 늘려 만나는 0점(toe/2)에서 0.3 mm 더 간 곳에서 깨지는 시험 표."""
    end = 0.3 + toe / 2
    x = np.r_[np.linspace(0.0, end, 200), end + 0.005, end + 0.01, end + 0.015]
    y = np.where(x < toe, 100.0 * x ** 2 / toe, 200.0 * (x - toe / 2)) if toe else 200.0 * x
    y[-3:] = 0.3 * y[199]
    path.write_text("변위(mm),Load(N)\n" + "".join(f"{a:.6f},{b:.6f}\n" for a, b in zip(x, y)), encoding="utf-8")
    return path
