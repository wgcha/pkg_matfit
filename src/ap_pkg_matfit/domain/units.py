"""단위 상수와 변환 (고정 단위계 ton-mm-s-N-MPa)."""
from __future__ import annotations

from typing import Final

import numpy as np

from .errors import ErrorCode, MatfitError

LENGTH = "mm"
TIME = "s"
FORCE = "N"
STRESS = "MPa"
DENSITY = "t/mm^3"
MASS = "t"
ENERGY = "mJ"
VELOCITY = "mm/s"
STIFFNESS = "N/mm"
IMPULSE = "N*s"
FORCE_RATE = "N/s"
FRACTURE_ENERGY = "N/mm"      # = kJ/m²(면적당 에너지)
STRAIN_RATE = "1/s"
DIMENSIONLESS = "-"

REQUIRED_UNIT_SYSTEM: Final[str] = "ton-mm-s-N-MPa"
# 화면·리포트 표시 전용 라벨(에너지 mJ 포함). 저장 식별자는 REQUIRED_UNIT_SYSTEM 그대로.
UNIT_SYSTEM_LABEL: Final[str] = "ton-mm-s-N-MPa-mJ"

# 차원별 {단위: 기준 단위(고정 단위계)로의 배율}
_TABLE: Final[dict[str, dict[str, float]]] = {
    "length": {"m": 1e3, "mm": 1.0, "µm": 1e-3, "um": 1e-3},
    "time": {"s": 1.0, "ms": 1e-3, "µs": 1e-6, "us": 1e-6},
    "force": {"N": 1.0, "kN": 1e3},
    "stress": {"Pa": 1e-6, "kPa": 1e-3, "MPa": 1.0, "GPa": 1e3},
    "density": {"t/mm^3": 1.0, "kg/m^3": 1e-12, "g/cm^3": 1e-9},
    "mass": {"t": 1.0, "kg": 1e-3, "g": 1e-6},
    "energy": {"mJ": 1.0, "J": 1e3, "N*mm": 1.0},
    "velocity": {"mm/s": 1.0, "m/s": 1e3},
    "stiffness": {"N/mm": 1.0},
    "impulse": {"N*s": 1.0},
    "force_rate": {"N/s": 1.0, "N/ms": 1e3, "kN/ms": 1e6},
    "fracture_energy": {"N/mm": 1.0, "mJ/mm^2": 1.0, "kJ/m^2": 1.0, "J/m^2": 1e-3, "N/m": 1e-3},
    "strain_rate": {"1/s": 1.0, "1/ms": 1e3},
    "dimensionless": {"-": 1.0},
}


def convert(value: float | np.ndarray, from_unit: str, to_unit: str) -> float | np.ndarray:
    for dim, units in _TABLE.items():
        if from_unit in units and to_unit in units:
            factor = units[from_unit] / units[to_unit]
            return value * factor
    raise MatfitError(
        ErrorCode.INVALID_INPUT,
        f"단위 변환 불가: {from_unit!r} -> {to_unit!r}",
        detail=(("from_unit", from_unit), ("to_unit", to_unit)),
    )


def require_unit_system(name: str) -> None:
    if name != REQUIRED_UNIT_SYSTEM:
        raise MatfitError(
            ErrorCode.INVALID_INPUT,
            f"단위계는 {REQUIRED_UNIT_SYSTEM!r}만 허용: {name!r}",
            detail=(("unit_system", str(name)),),
        )
