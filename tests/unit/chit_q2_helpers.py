"""Q2 테스트 공용: 요약본(chit_rig_skeleton.k) 10파트 중 형상에 쓰는 파트를 RigPart로 직접 만든다."""
from __future__ import annotations

import numpy as np

from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.rig import (
    Bbox,
    RigConfig,
    RigInterface,
    RigPart,
    suggest_roles,
    to_canonical,
    to_global,
)

SKELETON = (  # pid, 이름, mid, lo, hi (전역, 충격 −x)
    (6534842, "SUPPORT", 6534842, (-142.37, 4.99, -59.73), (-42.37, 74.99, 55.27)),
    (6534840, "SENSOR", 6534840, (-42.37, 32.75, 33.02), (-34.51, 47.24, 47.51)),
    (6534845, "SENSOR_STEEL", 6534845, (-42.37, 37.02, 37.33), (-34.51, 42.98, 43.20)),
    (10007, "STAGE", 10007, (-57.51, 5.0, -38.0), (-22.51, 75.0, 66.0)),
    (10011, "POP_BODY", 10011, (-22.51, 0.23, -1.38), (-10.01, 79.78, 78.17)),
    (6534843, "JIG_SUPPORT_L", 6534843, (-10.01, 15.0, 8.39), (-5.01, 25.0, 68.39)),
    (6534844, "JIG_SUPPORT_R", 6534843, (-10.01, 55.0, 8.39), (-5.01, 65.0, 68.39)),
    (6534847, "BENDING_JIG", 6534847, (-10.01, 15.0, 13.39), (-3.01, 65.0, 63.40)),
    (22, "PCB_BLR", 22, (-3.01, 15.0, 3.39), (-2.21, 65.0, 63.39)),
    (6534850, "Tip_200R", 6534850, (-2.12, 30.0, 28.41), (58.12, 50.0, 48.39)),
)
MOUNT_PID = 10011
MOUNT_CENTER = (0.0, 40.0, 33.39)        # PCB bbox 중심(y, z)


def _part(pid: int, name: str, mid: int, lo, hi) -> RigPart:
    return RigPart(pid, name, 1, mid, 0, 0, (), Bbox(tuple(lo), tuple(hi)), "header")


def rig(axis: str = "-x") -> tuple[list[RigPart], RigConfig]:
    """요약본 파트(전역 −x)를 같은 정준 배치의 다른 충격 축으로 옮긴 rig."""
    parts, center = [], np.array(MOUNT_CENTER)
    for pid, name, mid, lo, hi in SKELETON:
        corners = np.array([lo, hi], dtype=float)
        if axis != "-x":
            corners = to_global(axis, (0.0, 0.0, 0.0), to_canonical("-x", (0.0, 0.0, 0.0), corners))
        parts.append(_part(pid, name, mid, corners.min(axis=0), corners.max(axis=0)))
    if axis != "-x":
        center = to_global(axis, (0.0, 0.0, 0.0), to_canonical("-x", (0.0, 0.0, 0.0), center))
    cfg = RigConfig("skeleton", "0" * 64, suggest_roles(parts),
                    RigInterface(axis, MOUNT_PID, tuple(float(v) for v in center)))  # type: ignore[arg-type]
    return parts, cfg


def fixed_parts(parts: list[RigPart], cfg: RigConfig) -> list[RigPart]:
    roles = dict(cfg.roles)
    return [p for p in parts if roles[p.pid] == "fixed"]


def package(bonded_emc: bool = True, length: float = 14.0, width: float = 14.0) -> PackageSpec:
    return PackageSpec("pkg_pop", length, width,
                       (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc", bonded_emc)))
