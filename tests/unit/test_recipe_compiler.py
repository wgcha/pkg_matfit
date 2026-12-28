from __future__ import annotations

import dataclasses
import json

import numpy as np
import pytest
import yaml

from ap_pkg_matfit.application.project_service import EROSION_PARAMS, dataset_meta_path
from ap_pkg_matfit.application.recipe_compiler import RecipeCompiler
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.curves import AxisKind, BandSpec, CurveSeries
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.files.recipe_io import load_recipe_text
from tests.fixtures.make_project import make_project, recipe_text


@pytest.fixture(scope="module")
def proj(tmp_path_factory):
    fx = make_project(tmp_path_factory.mktemp("compiler"), budgets=(4, 3))
    app = fx.app()
    catalog = FileProfileCatalog(fx.root)
    compiler = RecipeCompiler(app.registry, app.project_service.load(), catalog, LocalProjectFiles(fx.root))
    return fx, compiler, catalog


def _spec(mutate=None):
    data = yaml.safe_load(recipe_text(budgets=(4, 3)))
    if mutate:
        mutate(data)
    return load_recipe_text(json.dumps(data), "json")


def _compile(proj, mutate=None, profile="mock_test", **kw):
    _, compiler, catalog = proj
    return compiler.compile(_spec(mutate), catalog.execution(profile), recipe_sha256="0" * 64, **kw)


def _fails(proj, mutate, code=ErrorCode.INVALID_INPUT, **kw):
    with pytest.raises(MatfitError) as e:
        _compile(proj, mutate, **kw)
    assert e.value.code == code, e.value.issues
    assert e.value.issues
    return e.value


def test_compiles_two_stage_plan(proj):
    plan = _compile(proj)
    assert [(s.stage_id, s.kind) for s in plan.stages] == [
        ("static_fit", "fit"), ("impact_fit", "fit"), ("validation", "validate")]
    s1, s2, _ = plan.stages
    assert s1.result_dir == "results/stage1" and s1.lock_output == "static_properties"
    assert s2.lock_source is not None and s2.lock_source.kind == "internal"
    assert s1.batch_size == plan.profile.max_parallel_jobs
    assert s1.search.keys == ("die.static_e", "emc.static_e")
    assert s1.search.lower == (1.0e5, 1.5e4)
    assert len(s1.observations) == 2 and plan.validation_required
    assert plan.comparison_sets[0].set_id == "drop_holdout_a_b"


def test_plan_hash_deterministic(proj):
    assert _compile(proj).plan_hash() == _compile(proj).plan_hash()
    assert _compile(proj).plan_hash() != _compile(proj, lambda d: d.update(seed=8)).plan_hash()


def test_unknown_case_and_plugin(proj):
    _fails(proj, lambda d: d["stages"][0]["cases"].append("nope"))
    _fails(proj, lambda d: d["project_inputs"].update(material_model="elastic_erosion@1"), ErrorCode.NOT_FOUND)
    _fails(proj, lambda d: d["stages"][0]["optimizer"].update(id="cmaes@1"), ErrorCode.NOT_FOUND)


def test_case_test_mismatch(proj):
    e = _fails(proj, lambda d: d["stages"][0]["cases"].append("impact_a_30"))
    assert any("시험" in i.message for i in e.issues)


def test_lock_from_must_reference_earlier_stage(proj):
    def later(d):
        d["stages"][0]["lock_from"] = "impact_fit.static_properties"
        d["stages"][1]["outputs"] = {"lock": "static_properties"}
    _fails(proj, later)
    _fails(proj, lambda d: d["stages"][1].update(lock_from="static_fit.unknown"))


def test_key_overlap(proj):
    e = _fails(proj, lambda d: d["stages"][1]["material_keys"].append("die.static_e"), ErrorCode.KEY_OVERLAP)
    assert [i.path for i in e.issues] == ["stages[1].material_keys.die.static_e"]


def test_role_mismatch(proj):
    _fails(proj, lambda d: d["stages"][0]["material_keys"].append("emc.dynamic_e"))
    _fails(proj, lambda d: d["stages"][0]["material_keys"].append("emc.unknown"))


def test_mismatches_say_what_is_wrong_and_how_to_fix_it(proj):
    """시험이 다른 케이스, 단계에 맞지 않는 변수, 이미 확정한 변수: 내부 이름(시험 ID·role) 없이 고칠 법까지 적는다."""
    def text(mutate, code=ErrorCode.INVALID_INPUT) -> str:  # noqa: ANN001
        return " / ".join(i.message for i in _fails(proj, mutate, code).issues)
    case = text(lambda d: d["stages"][0]["cases"].append("impact_a_30"))
    assert "케이스 impact_a_30: 소형 충격 시험인데 이 단계는 3점 굽힘 시험입니다" in case and "빼거나" in case
    fast = text(lambda d: d["stages"][0]["material_keys"].append("emc.dynamic_e"))
    assert "emc.dynamic_e: 빠른 시험으로 정하는 값" in fast and "확정값을 받게 하세요" in fast
    static = text(lambda d: d["stages"][1]["material_keys"].append("emc.sigma_y"))
    assert "emc.sigma_y: 정적 시험으로 정하는 값" in static and "정적 단계에서 찾으세요" in static
    fixed = text(lambda d: d["stages"][0]["material_keys"].append("emc.nu"))
    assert "emc.nu: 피팅하지 않고 넣어 주는 값" in fixed
    locked = text(lambda d: d["stages"][1]["material_keys"].append("die.static_e"), ErrorCode.KEY_OVERLAP)
    assert "die.static_e: 앞 단계에서 이미 확정한 값" in locked and "빼세요" in locked
    assert not [w for w in ("role", "!=", "@1") if w in " ".join((case, fast, static, fixed, locked))]


def test_virtual_data_on_a_real_solver_is_one_warning(proj):
    """가상 시험 데이터도 실제 솔버로 맞춘다: 막지 않고, 케이스를 모두 적은 경고 하나를 낸다."""
    _, compiler, catalog = proj
    mock = catalog.execution("mock_test")
    compiler.compile(_spec(), mock, recipe_sha256="0" * 64)
    assert not [w for w in compiler.warnings if w.path == "execution_profile"]
    plan = compiler.compile(_spec(), dataclasses.replace(mock, synthetic_allowed=False), recipe_sha256="0" * 64)
    (warning,) = [w for w in compiler.warnings if w.path == "execution_profile"]
    assert warning.severity == "warning" and "예제 표시가 붙습니다" in warning.message and "실제 솔버(mock_test)" in warning.message
    assert all(c.case_id in warning.message for st in plan.stages for c in st.cases)


def test_warn_and_continue_is_the_same_for_real_and_virtual_data(proj):
    """'경고만 하고 계속'은 데이터 종류와 상관없이 같은 합격 기준을 쓴다: 계획은 고른 정책만 담고, 넘길 미달 사유는 `check_gate`가
    정한다(전에는 가상 데이터만 넘기도록 계획에 사유를 채웠고, 실제 데이터는 '경고만 하고 계속'을 골라도 멈췄다)."""
    def passes(d) -> None:  # noqa: ANN001
        d["stages"][0]["gate"]["policy"] = "continue_with_warning"

    def gates() -> list[tuple[str, tuple[str, ...]]]:
        return [(st.gate.policy, st.gate.preapproved_warnings) for st in _compile(proj, passes).stages if st.gate is not None]
    virtual = gates()
    assert virtual == [("continue_with_warning", ()), ("stop", ())]          # 둘째 단계의 정책은 '멈춤'이다
    root = proj[0].root
    case = _compile(proj).stages[0].cases[0]
    meta = root / dataset_meta_path(case.dataset_id)
    before = meta.read_bytes()
    try:
        meta.write_text(json.dumps({**json.loads(before), "synthetic": False}), encoding="utf-8")
        assert gates() == virtual
    finally:
        meta.write_bytes(before)


def test_validation_overlap_with_fit_cases(proj):
    def overlap(d):
        d["stages"][1]["cases"] = ["impact_a_30", "drop_a"]
    e = _fails(proj, overlap)
    assert any("겹침" in i.message for i in e.issues)


def test_model_only_rows(proj):
    plan = _compile(proj, mode="model_only")
    assert {s.kind for s in plan.stages} == {"model"}
    assert [s.cases[0].case_id for s in plan.stages] == ["bend_a_front", "bend_a_rear", "impact_a_30", "impact_a_44"]
    plan = _compile(proj, mode="model_only", case_ids=("impact_a_44",))
    assert [(s.stage_id, s.result_dir) for s in plan.stages] == [("model-impact_a_44", "models")]
    _fails(proj, None, mode="model_only", case_ids=("ghost",))


def test_project_lock_missing_or_hash_mismatch(proj):
    fx = proj[0]
    def lock_ref(ref):
        return lambda d: d["stages"][1].update(lock_from=ref)
    _fails(proj, lock_ref("project:library/none.json#sha256=" + "0" * 64), ErrorCode.NOT_FOUND)
    p = fx.root / "library" / "lock_x.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{}", encoding="utf-8")
    _fails(proj, lock_ref("project:library/lock_x.json#sha256=" + "0" * 64), ErrorCode.HASH_MISMATCH)


def _failure_notes(app, values, mutate=None):  # noqa: ANN001
    """기준값을 바꾼 프로젝트로 컴파일했을 때 '점수를 내지 못하고 멈춥니다' 경고."""
    project = dataclasses.replace(app.project_service.load(), baseline=ParameterSet.of(values))
    catalog = FileProfileCatalog(app.project_root)
    compiler = RecipeCompiler(app.registry, project, catalog, LocalProjectFiles(app.project_root))
    compiler.compile(_spec(mutate), catalog.execution("mock_test"), recipe_sha256="0" * 64)
    return [(w.path, w.message) for w in compiler.warnings if "점수를 내지 못하고" in w.message]


def test_a_bending_stage_without_failure_values_is_told(proj):
    """굽힘은 파손 변위도 견준다: 재료에 파손 값이 없으면 모든 후보가 계산 못 함으로 끝난다. 충격 단계는 해당 없다."""
    app = proj[0].app()
    values = app.project_service.load().baseline.as_dict()
    assert _failure_notes(app, values) == []
    bare = {k: v for k, v in values.items() if k.partition(".")[2] not in EROSION_PARAMS}
    [(path, message)] = _failure_notes(app, bare)
    assert path == "stages[0].material_keys" and "재료 die, emc" in message and "인장 파단변형률" in message


def test_bending_data_without_a_failure_is_told(tmp_path):
    """시험 데이터의 하중이 떨어지지 않으면 파손 변위를 견줄 수 없다."""
    fx = make_project(tmp_path, budgets=(4, 3))
    app = fx.app()
    ps = app.project_service
    values = ps.load().baseline.as_dict()
    x = np.linspace(0.0, 1.0, 60)
    rising = CurveSeries(x, 100.0 * x, AxisKind.DISPLACEMENT, AxisKind.FORCE, U.LENGTH, U.FORCE, source_sha256=None,
                         synthetic=True, label="r01")
    ps._register_dataset("bend_a_front", [rising], BandSpec())  # noqa: SLF001
    [(path, message)] = _failure_notes(app, values)
    assert path == "stages[0].cases" and "bend_a_front" in message and "3. 시험 케이스·데이터" in message
