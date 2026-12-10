"""P4: Wave 표(`stage_waves`)·Wave/Lock 확정 컴파일 오류·옛 레시피 호환·층별 재료 모드 검사."""
from __future__ import annotations

import dataclasses
import json

import pytest
import yaml

from ap_pkg_matfit.application.ports import GateRef, OptimizerSpec, StageSpec
from ap_pkg_matfit.application.recipe_compiler import RecipeCompiler, stage_waves
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.files.recipe_io import load_recipe_text
from tests.fixtures.make_project import make_project, recipe_text


def _stage(sid: str, parallel: bool) -> StageSpec:
    return StageSpec(sid, "bending.3point@1", ("c",), ("die.static_e",), OptimizerSpec("lhs_search@1", 1),
                     "o", GateRef("stop", "g"), parallel=parallel)


def test_stage_waves_table():
    assert stage_waves([_stage(f"s{i}", p) for i, p in enumerate([False, True, False, True])]) == (0, 0, 1, 1)
    assert stage_waves([_stage(f"s{i}", p) for i, p in enumerate([False, False, False])]) == (0, 1, 2)
    assert stage_waves([_stage(f"s{i}", p) for i, p in enumerate([False, True, True])]) == (0, 0, 0)
    assert stage_waves([]) == ()


@pytest.fixture(scope="module")
def proj(tmp_path_factory):
    fx = make_project(tmp_path_factory.mktemp("waves"), budgets=(4, 3))
    app = fx.app()
    return fx, app


def _compiler(proj, manifest=None):
    fx, app = proj
    return RecipeCompiler(app.registry, manifest or app.project_service.load(), FileProfileCatalog(fx.root),
                          LocalProjectFiles(fx.root))


def _compile(proj, text: str | None = None, mutate=None, manifest=None):
    data = yaml.safe_load(text or recipe_text(budgets=(4, 3)))
    if mutate:
        mutate(data)
    spec = load_recipe_text(json.dumps(data), "json")
    catalog = FileProfileCatalog(proj[0].root)
    return _compiler(proj, manifest).compile(spec, catalog.execution("mock_test"), recipe_sha256="0" * 64)


def _fails(proj, *, text=None, mutate=None, manifest=None, path_part: str = ""):
    with pytest.raises(MatfitError) as e:
        _compile(proj, text, mutate, manifest)
    assert e.value.code == ErrorCode.INVALID_INPUT, e.value.issues
    if path_part:
        assert any(path_part in i.path for i in e.value.issues), e.value.issues
    return e.value


def test_old_recipe_reads_and_waves_equal_index(proj):
    spec = load_recipe_text(recipe_text(budgets=(4, 3)), "yaml")
    assert all(not s.parallel and s.lock_confirmation == "auto" for s in spec.stages)
    plan = _compile(proj)
    assert [(s.stage_id, s.wave, s.lock_confirmation) for s in plan.stages] == [
        ("static_fit", 0, "auto"), ("impact_fit", 1, "auto"), ("validation", 2, "auto")]
    assert plan.material_modes == ()
    # hard 경계 = 재료 ParameterSpec 범위
    s1 = plan.stages[0].search
    assert s1.hard_lower == (1e2, 1e2) and s1.hard_upper == (5e5, 5e5)


def test_parallel_recipe_compiles_to_same_wave(proj):
    plan = _compile(proj, recipe_text(budgets=(4, 3), parallel_impact=True))
    assert [(s.stage_id, s.wave) for s in plan.stages] == [("static_fit", 0), ("impact_fit", 0), ("validation", 1)]


def test_first_stage_parallel_rejected(proj):
    _fails(proj, mutate=lambda d: d["stages"][0].update(parallel=True), path_part="stages[0].parallel")


def test_same_wave_lock_reference_rejected(proj):
    _fails(proj, mutate=lambda d: d["stages"][1].update(parallel=True), path_part="stages[1].lock_from")


def test_same_wave_key_overlap_rejected(proj):
    def m(d):
        d["stages"][1].update(parallel=True, material_keys=["emc.static_e"])
        del d["stages"][1]["lock_from"]
    _fails(proj, mutate=m, path_part="stages[1].material_keys")


def test_manual_without_lock_output_rejected(proj):
    _fails(proj, mutate=lambda d: d["stages"][1].update(lock_confirmation="manual"),
           path_part="stages[1].lock_confirmation")
    plan = _compile(proj, recipe_text(budgets=(4, 3), lock_confirmation="manual"))
    assert plan.stages[0].lock_confirmation == "manual"


def test_schema_rejects_bad_lock_confirmation():
    data = yaml.safe_load(recipe_text())
    data["stages"][0]["lock_confirmation"] = "later"
    with pytest.raises(MatfitError) as e:
        load_recipe_text(json.dumps(data), "json")
    assert e.value.code == ErrorCode.INVALID_INPUT


def _with_mode(proj, mode: str, material: str = "emc", baseline_extra=None, drop=()):
    m = proj[1].project_service.load()
    pkg = m.packages[0]
    layers = tuple(dataclasses.replace(la, material_model=mode) if la.material == material else la
                   for la in pkg.layers)
    base = {k: v for k, v in m.baseline.as_dict().items() if k not in drop}
    base.update(baseline_extra or {})
    return dataclasses.replace(m, packages=(dataclasses.replace(pkg, layers=layers),),
                               baseline=ParameterSet.of(base))


def test_mode_plastic_requires_baseline_sigma_y(proj):
    _fails(proj, manifest=_with_mode(proj, "plastic"), path_part="emc.sigma_y")
    plan = _compile(proj, manifest=_with_mode(proj, "plastic", baseline_extra={"emc.sigma_y": 50.0}))
    assert plan.material_modes == (("emc", "plastic"),)


def test_mode_plastic_erosion_requires_erosion_key(proj):
    _fails(proj, manifest=_with_mode(proj, "plastic_erosion", baseline_extra={"emc.sigma_y": 50.0},
                                     drop=("emc.tens_strain",)), path_part="baseline.emc")
    plan = _compile(proj, manifest=_with_mode(proj, "plastic_erosion", baseline_extra={"emc.sigma_y": 50.0}))
    assert plan.material_modes == (("emc", "plastic_erosion"),)


def test_mode_elastic_keys_not_searchable(proj):
    _fails(proj, manifest=_with_mode(proj, "elastic", material="die"), path_part="stages[0].material_keys")
    # 탐색하지 않는 재료는 elastic 가능
    def m(d):
        d["stages"][0]["material_keys"] = ["emc.static_e"]
    plan = _compile(proj, mutate=m, manifest=_with_mode(proj, "elastic", material="die"))
    assert plan.material_modes == (("die", "elastic"),)


def test_inconsistent_modes_reported_as_issue(proj):
    m = proj[1].project_service.load()
    pkg = m.packages[0]
    from ap_pkg_matfit.domain.geometry import Layer
    layers = pkg.layers + (Layer("emc2", 0.1, "emc", material_model="plastic"),)
    bad = dataclasses.replace(m, packages=(dataclasses.replace(pkg, layers=layers),))
    _fails(proj, manifest=bad, path_part="package.layers[2].material_model")
