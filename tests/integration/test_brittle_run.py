"""단계 39: 취성 재료(탄성+파단) — 시험이 재료 표의 강도보다 먼저 깨지는 3점굽힘에서 탄성계수와 강도를 함께 찾는다.
값은 모두 지어낸 값(가상 솔버)."""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.recipe_compiler import FAILURE_OFF_MSG
from ap_pkg_matfit.bootstrap import App
from ap_pkg_matfit.domain.curves import BandSpec, CurveSeries
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.fit_goals import FULL
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.infrastructure.solvers.lsdyna.card_reader import LsDynaMaterialCardReader
from tests.fixtures.approval_helpers import decision
from tests.fixtures.broken_bend import write_recipe
from tests.fixtures.make_project import (
    BASELINE, CASES, RECIPE_PATH, TRUE_PARAMS, ProjectFixture, make_project, submit_and_run, truth_curve,
)
from tests.integration.test_bend_strength_run import TWO_BENDS

STAGE = "static_fit"
KEYS = ("emc.static_e", "emc.tens_stress")
START, TRUE = 300.0, 390.0                 # 재료 표의 강도와 시험편의 강도


def brittle_project(tmp_path: Path) -> ProjectFixture:
    fx = make_project(tmp_path, n_cases=1, validation=False)
    ps = fx.app().project_service
    pkg = ps.load().package("pkg_a")
    ps.update_package(dataclasses.replace(pkg, layers=(pkg.layers[0], dataclasses.replace(pkg.layers[1], material_model="brittle"))))
    ps.save(dataclasses.replace(ps.load(), baseline=ParameterSet.of({**BASELINE, "emc.tens_stress": START})))
    # 시험: 참값의 탄성계수와 강도로 깨진 곡선. 남아 있는 파단변형률(emc.tens_strain)은 쓰이지 않아야 한다
    truth = {k: v for k, v in BASELINE.items() if k != "emc.tens_strain"} | {
        "emc.static_e": TRUE_PARAMS["emc.static_e"], "emc.tens_stress": TRUE}
    for case, fast in ((CASES[0], {}), (CASES[2], {"emc.dynamic_e": TRUE_PARAMS["emc.dynamic_e"]})):
        c = truth_curve(fx.app(), pkg, case, ParameterSet.of(truth | fast))
        reps = [CurveSeries(c.x, c.y * s, c.x_kind, c.y_kind, c.x_unit, c.y_unit, None, synthetic=True, label=f"r{i}")
                for i, s in enumerate((0.99, 1.0, 1.01))]
        ps._register_dataset(case.case_id, reps, BandSpec())
    return fx


def stage(fx: ProjectFixture, run_id: str, name: str = "stage_result.json") -> dict:
    return json.loads((fx.root / "runs" / run_id / "results/stage1" / name).read_bytes())


def status(app: App, run_id: str) -> RunStatus:
    return RunStatus(str(app.run_service.status(run_id).status))


def test_strength_is_found_with_the_slope_and_carried_on(tmp_path: Path) -> None:
    fx = brittle_project(tmp_path)
    app = fx.app()
    write_recipe(fx, FULL.key, keys=KEYS, stages=2, budgets=(40, 12))
    run_id = submit_and_run(app, RECIPE_PATH)
    found = dict(stage(fx, run_id)["best_parameters"]["values"])
    assert found["emc.tens_stress"] == pytest.approx(TRUE, rel=0.1)
    assert found["emc.static_e"] == pytest.approx(TRUE_PARAMS["emc.static_e"], rel=0.1)
    assert stage(fx, run_id, "gate.json")["outcome"] == "passed"
    assert dict(stage(fx, run_id, "locked_material.json")["values"]["values"]).keys() == set(KEYS)
    assert status(app, run_id) == RunStatus.SUCCEEDED                             # 충격 단계는 확정한 강도로 푼다
    # 파손값도 찾은 단계는 기울기로 다시 고르지 않는다: 강도가 정해지지 않은 채 확정된다
    assert app.goal_advisor.after(run_id, STAGE) is None
    with pytest.raises(MatfitError) as e:
        app.run_service.preview_repick(run_id, STAGE)
    assert e.value.code == ErrorCode.INVALID_INPUT and "emc.tens_stress" in e.value.message

    app.approval_service.record(run_id, decision(app, run_id, "approved", fx.clock))
    app.publish_service.publish(run_id)
    pub = fx.root / "runs" / run_id / "publish"
    cards = {c.title: c for c in LsDynaMaterialCardReader().split((pub / "material.k").read_bytes(), "material.k")}
    emc = dict(cards["emc"].values)
    assert (cards["emc"].status, cards["emc"].mode) == ("value", "auto")
    assert set(emc) == {"rho", "nu", "static_e", "tens_stress"}                   # 남아 있던 파단변형률은 카드에도 없다
    assert emc["tens_stress"] == pytest.approx(found["emc.tens_stress"], rel=1e-4)


def errors(app: App) -> list[str]:
    with pytest.raises(MatfitError) as e:
        app.run_service.compile_plan(RECIPE_PATH)
    return [i.message for i in e.value.issues]


@pytest.mark.parametrize("goal", ["slope", "slope_strength"])
def test_slope_goals_cannot_search_the_strength(tmp_path: Path, goal: str) -> None:
    fx = brittle_project(tmp_path)
    write_recipe(fx, goal, keys=KEYS)
    assert errors(fx.app()) == [f"emc.tens_stress: {FAILURE_OFF_MSG}"]


def test_strength_received_from_the_bend_is_not_searched_again(tmp_path: Path) -> None:
    fx = brittle_project(tmp_path)
    path = Path(fx.root) / write_recipe(fx, FULL.key, keys=KEYS, stages=2)
    path.write_text(path.read_text(encoding="utf-8").replace("- emc.dynamic_e", "- emc.dynamic_e\n  - emc.tens_stress"),
                    encoding="utf-8", newline="\n")
    got = errors(fx.app())
    assert len(got) == 1 and got[0].startswith("emc.tens_stress: 앞 단계에서 이미 확정한 값")


def test_other_models_still_cannot_search_failure_in_bending(tmp_path: Path) -> None:
    fx = make_project(tmp_path, n_cases=1, validation=False)
    write_recipe(fx, FULL.key, keys=("emc.static_e", "emc.tens_strain"))
    got = errors(fx.app())
    assert len(got) == 1 and got[0].startswith("emc.tens_strain: ")


def test_other_models_are_only_warned_when_failure_is_off(tmp_path: Path) -> None:
    """앞 단계의 확정값을 받는 굽힘 단계는 전부터 다른 모델의 파손 값을 받았다: 기울기 목표여도 계획을 막지 않고 알린다."""
    fx = make_project(tmp_path, n_cases=1, validation=False)
    (Path(fx.root) / RECIPE_PATH).write_text(TWO_BENDS, encoding="utf-8", newline="\n")
    _plan, _profile, warnings = fx.app().run_service.compile_plan(RECIPE_PATH)
    assert [w.message for w in warnings if FAILURE_OFF_MSG in w.message] == [f"emc.tens_strain: {FAILURE_OFF_MSG}"]
