"""굽힘 단계의 목표가 '기울기와 강도'인 임시 프로젝트(단계 38 §7). 시험 곡선은 가상 솔버의 기울기로 올라가다 반복마다 다른 변위에서
급락한다. 값은 모두 지어낸 것이다."""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np

from ap_pkg_matfit.domain.curves import AxisKind, BandSpec, CurveSeries
from tests.fixtures.make_project import ProjectFixture, make_project

BREAKS = (0.12, 0.14, 0.16)                   # 반복마다의 첫 파손 변위 [mm]
FAMILIES = {"emc": ("polymer.emc", "user")}      # 참고값표 범위가 있는 재료는 하나만


def ramp(slope: float, stop: float, *, drop: bool = True, label: str = "r01") -> CurveSeries:
    """기울기 `slope`[N/mm]로 `stop`까지 곧게 올라간 뒤 5 %만 남는 곡선(`drop`이 거짓이면 거기서 끝난다)."""
    n = int(round(stop / 0.01))
    x = np.arange(n + 1 + (12 if drop else 0)) * 0.01
    y = slope * x
    y[n + 1:] = 0.05 * slope * x[n]
    return CurveSeries(x, y, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N", source_sha256=None, label=label)


def strength_project(tmp_path: Path, breaks: Sequence[float] = BREAKS, *, budgets: tuple[int, int] = (12, 4),
                     objective: str = "bending_slope_strength_v1", drop: bool = True) -> ProjectFixture:
    fx = make_project(tmp_path, budgets=budgets, validation=False, measured=True)
    recipe = fx.root / fx.recipe_path
    text = recipe.read_text(encoding="utf-8").replace("bending_stiffness_v1", objective)
    recipe.write_text(text.replace("bending_qualification_v1", "bending_slope_qualification_v1"), encoding="utf-8", newline="\n")
    ps = fx.app().project_service
    ps.set_material_families(FAMILIES)
    for case in ("bend_a_front", "bend_a_rear"):
        c = ps.dataset_curves(case)[0]
        slope = float(c.y[10] / c.x[10])
        ps._register_dataset(case, [ramp(slope, b, drop=drop, label=f"r{i:02d}") for i, b in enumerate(breaks, 1)], BandSpec())
    return fx


__all__ = ["BREAKS", "FAMILIES", "ramp", "strength_project"]
