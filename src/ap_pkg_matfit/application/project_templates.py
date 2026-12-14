"""프로젝트 템플릿 3종: 표준 2단계(정적 굽힘 → CHIT), 3점 굽힘, CHIT 충격(데이터셋은 없다).

12-14 사용자 결정: 간이 소형 충격(`impact.compact@1`)을 템플릿에서 뺐다. 소형 충격 단독 템플릿은 없애고,
표준 2단계의 충격 단계는 CHIT로 바꿨다. 시험 유형 자체는 남아 있어 예전 프로젝트는 그대로 열린다."""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.specimens import CaseSpec, Specimen

from .project_service import ProjectManifest, ProjectService
from .rig_recipes import RigRecipeService
from .rig_service import RigService

TEMPLATE_IDS = ("standard_2stage", "bending_3point", "chit_impact")

_PACKAGE = PackageSpec("pkg_a", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
_BASELINE = {
    "die.rho": 2.33e-9, "die.nu": 0.28, "die.static_e": 1.3e5,
    "emc.rho": 2.0e-9, "emc.nu": 0.3, "emc.static_e": 2.0e4, "emc.tens_strain": 0.03,
}
_BOUNDS_ALL = (("die.static_e", 1.0e5, 1.6e5), ("emc.dynamic_e", 2.0e4, 4.0e4), ("emc.static_e", 1.5e4, 2.5e4))
_BOUNDS_STATIC = (("die.static_e", 1.0e5, 1.6e5), ("emc.static_e", 1.5e4, 2.5e4))
_BOUNDS_IMPACT = (("emc.static_e", 1.5e4, 2.5e4),)

_BEND = (("end_time", 0.015), ("velocity", 100.0))


def _bend_case(cid: str, orientation: str, specimen: str = "spec_a") -> CaseSpec:
    # 새 프로젝트의 3점굽힘 받침·압자 기본 재질은 steel(탄성). 예전 프로젝트는 저장값(없으면 강체) 그대로
    return CaseSpec(cid, specimen, "bending.3point@1", "jig.3pt.std@1", orientation, None, "fit", _BEND,  # type: ignore[arg-type]
                    support_material="steel", punch_material="steel")


_BEND_CASES = (_bend_case("bend_a_front", "front"), _bend_case("bend_a_rear", "rear"))
# 표준 2단계: 레시피 하나는 패키지 하나라 굽힘도 CHIT 패키지(pkg_pop) 시편으로 한다
_BEND_CASES_POP = (_bend_case("bend_pop_front", "front", "spec_pop"), _bend_case("bend_pop_rear", "rear", "spec_pop"))


@dataclass(frozen=True, slots=True)
class ProjectTemplate:
    template_id: str
    title: str
    description: str
    package: PackageSpec
    specimens: tuple[Specimen, ...]
    cases: tuple[CaseSpec, ...]
    baseline: ParameterSet
    search_bounds: tuple[tuple[str, float, float], ...]
    recipe_yaml: str


_STATIC_STAGE_TMPL = """  - id: static_fit
    test: bending.3point@1
    cases: [@CASES@]
    material_keys: [die.static_e, emc.static_e]
    optimizer:
      id: lhs_search@1
      max_evaluations: 30
    objective: bending_stiffness_v1
    gate: {policy: stop, profile: bending_qualification_v1}
    outputs: {lock: static_properties}
"""
_STATIC_STAGE = _STATIC_STAGE_TMPL.replace("@CASES@", "bend_a_front, bend_a_rear")
_PUBLISH = """publish:
  approval_mode: manual
  outputs: [html, csv, lsdyna_mat]
  retention_profile: keep_best_and_failed
"""


def _recipe(template_id: str, stages: str, profile: str, package: str = "pkg_a") -> str:
    return (f"schema_version: 1\nid: {template_id}\nrevision: 1\nseed: 7\nexecution_profile: {profile}\n"
            f"project_inputs:\n  package: {package}\n  material_model: plastic_erosion@1\n  mesh: aligned_hexa_v1\n"
            f"stages:\n{stages}{_PUBLISH}")


# ---------------------------------------------------------------- CHIT (단계 8 Q5)

CHIT_RIG_ID = "chit_standin"
CHIT_RECIPE_ID = "chit_rear_comp"
CHIT_PACKAGE = PackageSpec("pkg_pop", 14.0, 14.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
# 예시 케이스(2.5·3.2 m/s). 템플릿은 만들지 않는다(12-11 결정: 사용자가 만든 조건만 케이스).
# 시험·데모용으로 `add_chit_examples`가 넣는다.
CHIT_CASE_IDS = ("chit_25", "chit_32")


def _chit_case(cid: str, v_mm_s: float) -> CaseSpec:
    # 2.5·3.2 m/s → mm/s, 충격체 5.6 g → 5.6e-6 t, 종료 2.6e-4 s. 레시피 고정은 확정 뒤 link_rig_recipe.
    return CaseSpec(cid, "spec_pop", "impact.chit@1", "jig.chit@1", "rear", None, "fit",  # type: ignore[arg-type]
                    (("end_time", 2.6e-4), ("mass", 5.6e-6), ("velocity", v_mm_s)))


CHIT_EXAMPLE_CASES = (_chit_case("chit_25", 2500.0), _chit_case("chit_32", 3200.0))
# 단계 케이스는 비워 두고, 3. 시험 데이터에서 CHIT 케이스를 추가하면 자동으로 들어간다(join_case_refs).
_CHIT_STAGE = """  - id: chit_fit
    test: impact.chit@1
    cases: []
    material_keys: [emc.static_e]
    optimizer:
      id: lhs_search@1
      max_evaluations: 24
    objective: impact_curve_damage_v1
    gate: {policy: stop, profile: impact_qualification_v1}
"""
# 표준 2단계: 정적 굽힘 Lock 뒤 CHIT로 동적 물성. CHIT 케이스는 사용자가 추가하면 들어간다(join_case_refs).
_CHIT_STAGE_LOCKED = """  - id: chit_fit
    test: impact.chit@1
    cases: []
    lock_from: static_fit.static_properties
    material_keys: [emc.dynamic_e]
    optimizer:
      id: lhs_search@1
      max_evaluations: 24
    objective: impact_curve_damage_v1
    gate: {policy: stop, profile: impact_qualification_v1}
"""
# CHIT 시험기·레시피가 필요한 템플릿(표준 소형 충격 시험기 가져오기 → chit_rear_comp 확정)
_CHIT_TEMPLATES = ("standard_2stage", "chit_impact")


def _build(profile: str) -> tuple[ProjectTemplate, ...]:
    base = ParameterSet.of(_BASELINE)
    spec_a, spec_pop = Specimen("spec_a", "pkg_a"), Specimen("spec_pop", "pkg_pop")
    return (
        ProjectTemplate(
            "standard_2stage", "표준 2단계(정적 굽힘 → CHIT 충격)",
            "정적 굽힘으로 정적 물성을 Lock한 뒤 CHIT 충격 곡선으로 동적 물성을 피팅한다. 표준 소형 충격 시험 "
            "레시피를 확정해 두며, CHIT 케이스는 3. 시험 데이터에서 추가한다.",
            CHIT_PACKAGE, (spec_pop,), _BEND_CASES_POP, base, _BOUNDS_ALL,
            _recipe("standard_2stage", _STATIC_STAGE_TMPL.replace("@CASES@", "bend_pop_front, bend_pop_rear")
                    + _CHIT_STAGE_LOCKED, profile, package="pkg_pop")),
        ProjectTemplate(
            "bending_3point", "3점 굽힘 피팅", "3점 굽힘 시험 한 단계로 정적 물성을 피팅한다.",
            _PACKAGE, (spec_a,), _BEND_CASES, base, _BOUNDS_STATIC,
            _recipe("bending_3point", _STATIC_STAGE, profile)),
        ProjectTemplate(
            "chit_impact", "CHIT 충격 피팅(표준 소형 충격)",
            "표준 소형 충격 시험기(chit_standin)를 가져와 rear·compression 시험 레시피를 확정한다. 케이스는 만들지 않으며, "
            "3. 시험 데이터에서 추가한 CHIT 케이스로 emc.static_e를 탐색한다.",
            CHIT_PACKAGE, (spec_pop,), (), base, _BOUNDS_IMPACT,
            _recipe("chit_impact", _CHIT_STAGE, profile, package="pkg_pop")),
    )


def list_templates() -> tuple[ProjectTemplate, ...]:
    return _build("local_dyna")


def create_project(service: ProjectService, template_id: str, project_id: str, name: str,
                   profile: str = "local_dyna", rig_source: Path | None = None,
                   rigs: RigService | None = None, recipes: RigRecipeService | None = None) -> ProjectManifest:
    """`chit_impact`·`standard_2stage`: rig(표준 소형 충격 시험기) 가져오기 → 초안 `chit_rear_comp` 확정까지 한다
    (CHIT 케이스 없음).
    `rigs`·`recipes`·`rig_source`를 안 주면 bootstrap이 ProjectService에 붙인 값(`attach_chit`)을 쓴다."""
    tpl = next((t for t in _build(profile) if t.template_id == template_id), None)
    if tpl is None:
        raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 템플릿: {template_id}")
    if template_id in _CHIT_TEMPLATES:
        attached = service.chit_services() or (None, None, None)
        rigs = rigs or attached[0]                  # type: ignore[assignment]
        recipes = recipes or attached[1]            # type: ignore[assignment]
        rig_source = rig_source or attached[2]
        if rigs is None or recipes is None or rig_source is None:
            raise MatfitError(ErrorCode.INVALID_STATE,
                              f"{template_id} 템플릿에는 RigService·RigRecipeService·rig 원본 경로가 필요하다")
    m = service.init_project(project_id, name)
    m = replace(m, packages=(tpl.package,), specimens=tpl.specimens, cases=tpl.cases, baseline=tpl.baseline,
                search_bounds=tpl.search_bounds, default_profile=profile)
    service.save(m)
    service.save_recipe(f"recipes/{template_id}.yaml", tpl.recipe_yaml)
    if template_id in _CHIT_TEMPLATES:
        assert rigs is not None and recipes is not None and rig_source is not None
        rigs.import_rig(Path(rig_source), CHIT_RIG_ID)
        recipes.save_draft(recipes.new_draft(CHIT_RECIPE_ID, CHIT_RIG_ID, CHIT_PACKAGE.package_id,
                                             "compression", "rear"))
        recipes.confirm(CHIT_RECIPE_ID)
        m = service.load()
    return m


def add_chit_examples(service: ProjectService) -> ProjectManifest:
    """예시 케이스 chit_25·chit_32를 넣고(피팅 단계에도 들어간다) 확정 레시피 `chit_rear_comp`에 연결한다."""
    for case in CHIT_EXAMPLE_CASES:
        service.add_case(case)
    return service.link_rig_recipe(CHIT_CASE_IDS, CHIT_RECIPE_ID)
