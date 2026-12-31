"""통합 시험용 임시 프로젝트: Mock 응답으로 만든 '참값' 합성 데이터셋 + §6 레시피 사본(mock_test 프로필)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Mapping

import numpy as np

from ap_pkg_matfit.application.evaluations import ModelBuilder
from ap_pkg_matfit.application.ports import CardContext, SimulationCase
from ap_pkg_matfit.application.project_service import PROJECT_SCHEMA, ProjectManifest
from ap_pkg_matfit.bootstrap import App, AppOverrides, build_app
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.curves import BandSpec, CurveSeries
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.specimens import CaseSpec, Specimen
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.solvers.mock import MockOptions, mock_response, payload_curves

RECIPE_PATH = "recipes/standard_2stage.yaml"
TRUE_PARAMS: Mapping[str, float] = {"die.static_e": 1.25e5, "emc.static_e": 2.1e4, "emc.dynamic_e": 3.0e4}
BASELINE = {
    "die.rho": 2.33e-9, "die.nu": 0.28, "die.static_e": 1.3e5,
    "emc.rho": 2.0e-9, "emc.nu": 0.3, "emc.static_e": 2.0e4, "emc.tens_strain": 0.03,
}
SEARCH_BOUNDS = (("die.static_e", 1.0e5, 1.6e5), ("emc.dynamic_e", 2.0e4, 4.0e4), ("emc.static_e", 1.5e4, 2.5e4))
STATIC_KEYS = ("die.static_e", "emc.static_e")

_BEND = (("end_time", 0.015), ("velocity", 100.0))


def _impact(v: float) -> tuple[tuple[str, float], ...]:
    return (("end_time", 0.001), ("mass", 1e-5), ("velocity", v))


CASES = (
    CaseSpec("bend_a_front", "spec_a", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit", _BEND),
    CaseSpec("bend_a_rear", "spec_a", "bending.3point@1", "jig.3pt.std@1", "rear", None, "fit", _BEND),
    CaseSpec("impact_a_30", "spec_a", "impact.compact@1", "jig.impact.std@1", "front", None, "fit",
             _impact(1000.0)),
    CaseSpec("impact_a_44", "spec_a", "impact.compact@1", "jig.impact.std@1", "front", None, "fit",
             _impact(1400.0)),
    CaseSpec("drop_a", "spec_a", "impact.compact@1", "jig.impact.std@1", "front", None, "validation",
             _impact(900.0), comparison_group="drop_holdout_a_b"),
    CaseSpec("drop_b", "spec_b", "impact.compact@1", "jig.impact.std@1", "front", None, "validation",
             _impact(1300.0), comparison_group="drop_holdout_a_b"),
)


class FakeClock:
    def __init__(self, start: datetime = datetime(2026, 12, 8, 9, 0, 0, tzinfo=timezone.utc)) -> None:
        self.t = start

    def now_utc(self) -> str:
        return self.t.strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    def advance(self, seconds: float) -> None:
        self.t += timedelta(seconds=seconds)


@dataclass
class Sleeper:
    calls: list[float] = field(default_factory=list)

    def __call__(self, s: float) -> None:
        self.calls.append(s)


@dataclass
class ProjectFixture:
    root: Path
    recipe_path: str
    true_params: dict[str, float]
    clock: FakeClock
    sleeper: Sleeper

    def app(self, mock_options: MockOptions | None = None, profile: str | None = "mock_test",
            launch_worker: bool = False) -> App:
        """시험 기본은 launcher 미연결(ensure_worker 무동작): 시험이 worker.run_once를 직접 부른다."""
        return build_app(self.root, profile, AppOverrides(clock=self.clock, sleep=self.sleeper,
                                                          mock_options=mock_options, launch_worker=launch_worker))


def recipe_text(n_cases: int = 2, budgets: tuple[int, int] = (30, 24), validation: bool = True, *,
                parallel_impact: bool = False, lock_confirmation: str = "auto",
                optimizer: str = "lhs_search@1") -> str:
    """기본 인자의 출력은 바뀌지 않는다.

    `parallel_impact`: 충격 Stage를 굽힘 Stage와 같은 Wave(`parallel: true`)로 둔다. 같은 Wave 안 Lock 참조·
    키 겹침이 금지되므로 굽힘은 `die.static_e`, 충격은 `emc.static_e`를 Lock 없이 탐색한다.
    `lock_confirmation`: 굽힘 Stage(Lock 출력)의 확정 방식. `optimizer`: 두 Stage의 최적화기."""
    bend = ", ".join(["bend_a_front", "bend_a_rear"][:n_cases])
    imp = ", ".join(["impact_a_30", "impact_a_44"][:n_cases])
    static_keys = "die.static_e" if parallel_impact else "die.static_e, emc.static_e"
    confirm = f"\n    lock_confirmation: {lock_confirmation}" if lock_confirmation != "auto" else ""
    impact_head = ("    parallel: true\n    material_keys: [emc.static_e]\n" if parallel_impact else
                   "    lock_from: static_fit.static_properties\n    material_keys: [emc.dynamic_e]\n")
    text = f"""schema_version: 1
id: standard_2stage
revision: 1
seed: 7
execution_profile: mock_test
project_inputs:
  package: pkg_a
  material_model: plastic_erosion@1
  mesh: aligned_hexa_v1
stages:
  - id: static_fit
    test: bending.3point@1
    cases: [{bend}]
    material_keys: [{static_keys}]
    optimizer:
      id: {optimizer}
      max_evaluations: {budgets[0]}
    objective: bending_stiffness_v1
    gate: {{policy: stop, profile: bending_qualification_v1}}
    outputs: {{lock: static_properties}}{confirm}
  - id: impact_fit
    test: impact.compact@1
    cases: [{imp}]
{impact_head}    optimizer:
      id: {optimizer}
      max_evaluations: {budgets[1]}
    objective: impact_curve_damage_v1
    gate: {{policy: stop, profile: impact_qualification_v1}}
"""
    if validation:
        text += """validation:
  profile: drop_rank_v1
  comparison_sets: [drop_holdout_a_b]
  required_for_release: true
"""
    text += """publish:
  approval_mode: manual
  outputs: [html, csv, lsdyna_mat]
  retention_profile: keep_best_and_failed
"""
    return text


def truth_curve(app: App, package: PackageSpec, case: CaseSpec, params: ParameterSet,
                modes: tuple[tuple[str, str], ...] = ()) -> CurveSeries:
    mesh_spec = FileProfileCatalog(app.project_root).mesh("aligned_hexa_v1")
    built = ModelBuilder(app.registry, package, mesh_spec).build(case)
    model = app.registry.get("material", "plastic_erosion@1")
    mats = sorted({la.material for la in package.layers})
    ctx = CardContext("mock@1", U.REQUIRED_UNIT_SYSTEM, tuple((m, i + 1) for i, m in enumerate(mats)))
    sc = SimulationCase("truth", case, built.setup, built.geometry, built.mesh, model.resolve(params, modes), ctx)
    return payload_curves(mock_response(sc), synthetic=True)[built.profile.curve]


def make_project(tmp_path: Path, true_params: Mapping[str, float] | None = None, n_cases: int = 2,
                 budgets: tuple[int, int] = (30, 24), validation: bool = True, *,
                 parallel_impact: bool = False, lock_confirmation: str = "auto",
                 optimizer: str = "lhs_search@1", measured: bool = False) -> ProjectFixture:
    """`measured`: 곡선에 가상 표시를 하지 않는다(실제 시험 데이터처럼 다룬다)."""
    truth = dict(TRUE_PARAMS if true_params is None else true_params)
    root = Path(tmp_path) / "proj"
    fx = ProjectFixture(root, RECIPE_PATH, truth, FakeClock(), Sleeper())
    app = fx.app()
    ps = app.project_service
    m = ps.init_project("demo", "Demo project")
    package = PackageSpec("pkg_a", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
    manifest = ProjectManifest(
        schema_version=PROJECT_SCHEMA, project_id=m.project_id, name=m.name, unit_system=U.REQUIRED_UNIT_SYSTEM,
        packages=(package,), specimens=(Specimen("spec_a", "pkg_a"), Specimen("spec_b", "pkg_a")),
        cases=CASES, baseline=ParameterSet.of(BASELINE), search_bounds=SEARCH_BOUNDS, default_profile="mock_test",
        bounds_auto=True,   # 고정 범위 = 사용자 지정(stage14). 예전 프로젝트 이관은 test_search_bounds에서
    )
    ps.save(manifest)
    base = ParameterSet.of(BASELINE)
    for case in CASES:
        keys = STATIC_KEYS if case.test_id.startswith("bending") else tuple(truth)
        params = base.merged(ParameterSet.of({k: v for k, v in truth.items() if k in keys}))
        c = truth_curve(app, package, case, params)
        reps = [CurveSeries(c.x, c.y * s, c.x_kind, c.y_kind, c.x_unit, c.y_unit, source_sha256=None,
                            synthetic=not measured, label=f"r{i + 1:02d}") for i, s in enumerate((0.99, 1.01))]
        ps._register_dataset(case.case_id, reps, BandSpec())
    (root / "recipes").mkdir(exist_ok=True)
    (root / RECIPE_PATH).write_text(recipe_text(n_cases, budgets, validation, parallel_impact=parallel_impact,
                                                lock_confirmation=lock_confirmation, optimizer=optimizer),
                                    encoding="utf-8", newline="\n")
    return fx


def submit_and_run(app: App, recipe_path: str, mode: str = "recipe", case_ids=()) -> str:
    from ap_pkg_matfit.application.run_service import RunRequest

    run_id = app.run_service.submit(RunRequest(mode, recipe_path, case_ids=tuple(case_ids)))  # type: ignore[arg-type]
    assert app.worker.run_once() == run_id
    return run_id


def submissions(root: Path, run_id: str) -> list[str]:
    import json

    p = root / "runs" / run_id / "mock_submissions.jsonl"
    return [json.loads(x)["job_id"] for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def write_config_profile(root: Path, kind: str, pid: str, data: dict) -> None:
    import json

    p = root / "config" / "profiles" / kind / f"{pid}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data), encoding="utf-8")


def read_bytes(root: Path, run_id: str, rel: str) -> bytes:
    return (root / "runs" / run_id / rel).read_bytes()


__all__ = ["make_project", "submit_and_run", "submissions", "ProjectFixture", "FakeClock", "Sleeper", "write_config_profile", "read_bytes",
           "recipe_text", "TRUE_PARAMS", "RECIPE_PATH", "np"]
