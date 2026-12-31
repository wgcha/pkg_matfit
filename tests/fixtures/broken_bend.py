"""시험이 해석보다 먼저 파손하는 3점굽힘 프로젝트(계약 stage38-bend-goals 시험용). 값은 모두 지어낸 값.

가상 솔버의 파손 변위는 재료 표의 인장 파단변형률로 정해진다. 시험 곡선은 참값으로 푼 파손 없는 곡선을 그보다 앞(`scale`배)에서
떨어뜨려 만든다: 탄성계수로는 파손 시점을 옮길 수 없어 '파손까지'로는 기울기가 치우친다."""
from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import yaml

from ap_pkg_matfit.bootstrap import App
from ap_pkg_matfit.domain.curves import BandSpec, CurveSeries
from ap_pkg_matfit.domain.fit_goals import BEND_GOALS, goal_by_key
from ap_pkg_matfit.domain.materials import ParameterSet

from .make_project import (
    BASELINE, CASES, RECIPE_PATH, STATIC_KEYS, TRUE_PARAMS, ProjectFixture, make_project, recipe_text, truth_curve,
)

MODEL_BREAK_MM = BASELINE["emc.tens_strain"] * 10.0 ** 2 / (6 * 0.5)       # 해석이 깨지는 변위(스팬 10 mm, 두께 0.5 mm)

# 파손 조건이 든 원본 재료카드(값은 지어낸 값)
KINEMATIC_BREAKING = """*KEYWORD
*MAT_PLASTIC_KINEMATIC
       301   2.33e-9  125000.0      0.28    5000.0       0.0       0.0
       0.0       0.0       0.0
*MAT_ADD_EROSION
       301       0.0       0.0       0.0       0.0       0.0       1.0       1.0
       0.0     500.0       0.0       0.0       0.0       0.0       0.0       0.0
*END
"""


def set_baseline(app: App, drop: Sequence[str] = (), **values: float) -> None:
    """재료 표의 값을 바꾼다(`emc_sigma_y=…`처럼 점 대신 밑줄 하나)."""
    ps = app.project_service
    m = ps.load()
    base = {k: v for k, v in m.baseline.as_dict().items() if k not in drop}
    base.update({k.replace("_", ".", 1): v for k, v in values.items()})
    ps.save(dataclasses.replace(m, baseline=ParameterSet.of(base)))


def register_broken(app: App, case_id: str, *, scale: float = 0.6, residual: float | None = 0.0, bend: float = 1.0,
                    synthetic: bool = False) -> float:
    """케이스의 시험 데이터를 새로 등록하고 파손 변위를 돌려준다. `residual` = 파손 뒤 남는 하중 비율(None이면 떨어지지 않는다),
    `bend` < 1이면 파손 변위의 절반부터 기울기가 그 배로 눕는다."""
    ps = app.project_service
    case = next(c for c in CASES if c.case_id == case_id)
    params = {k: v for k, v in BASELINE.items() if k != "emc.tens_strain"} | {k: TRUE_PARAMS[k] for k in STATIC_KEYS}
    c = truth_curve(app, ps.load().package("pkg_a"), case, ParameterSet.of(params))
    at = scale * MODEL_BREAK_MM
    x, y = np.array(c.x), np.array(c.y)
    if bend < 1:
        y = np.where(x <= at / 2, y, np.interp(at / 2, x, y) + bend * (y - np.interp(at / 2, x, y)))
    if residual is not None:
        y = np.where(x > at, residual * np.interp(at, x, y), y)
    reps = [CurveSeries(x, y * s, c.x_kind, c.y_kind, c.x_unit, c.y_unit, None, synthetic=synthetic, label=f"r{i}")
            for i, s in enumerate((0.99, 1.0, 1.01))]
    ps._register_dataset(case_id, reps, BandSpec())
    return at


def write_recipe(fx: ProjectFixture, goal: str = "full", *, keys: Sequence[str] = ("emc.static_e",), cases: int = 1,
                 budgets: tuple[int, int] = (24, 6), stages: int = 1, policy: str = "stop", path: str = RECIPE_PATH,
                 validation: bool = False, optimizer: str = "lhs_search@1") -> str:
    """굽힘 단계 하나(`stages=2`면 그 확정값을 받는 충격 단계까지)의 계획 파일."""
    r = yaml.safe_load(recipe_text(cases, budgets, validation, optimizer=optimizer))
    g = goal_by_key(BEND_GOALS, goal)
    assert g is not None
    r["stages"] = r["stages"][:stages]
    bend = r["stages"][0]
    bend.update(objective=g.objective, gate={"policy": policy, "profile": g.gate}, material_keys=list(keys))
    (Path(fx.root) / path).write_text(yaml.safe_dump(r, sort_keys=False, allow_unicode=True), encoding="utf-8", newline="\n")
    return path


def broken_project(tmp_path: Path, goal: str = "full", *, scale: float = 0.6, residual: float | None = 0.0,
                   bend: float = 1.0, synthetic: bool = False, **recipe: object) -> ProjectFixture:
    fx = make_project(tmp_path, n_cases=int(recipe.get("cases", 1)), validation=False)        # type: ignore[call-overload]
    app = fx.app()
    for case_id in ("bend_a_front", "bend_a_rear")[:int(recipe.get("cases", 1))]:              # type: ignore[call-overload]
        register_broken(app, case_id, scale=scale, residual=residual, bend=bend, synthetic=synthetic)
    write_recipe(fx, goal, **recipe)             # type: ignore[arg-type]
    return fx
