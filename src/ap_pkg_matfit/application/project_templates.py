"""프로젝트 템플릿 4종: 표준 2단계(정적 굽힘 → CHIT), 3점 굽힘, CHIT 충격(셋은 데이터셋이 없다), 테이프 정적(예시 데이터까지).

12-14 사용자 결정: 간이 소형 충격(`impact.compact@1`)을 템플릿에서 뺐다. 소형 충격 단독 템플릿은 없애고,
표준 2단계의 충격 단계는 CHIT로 바꿨다. 시험 유형 자체는 남아 있어 예전 프로젝트는 그대로 열린다.

schema 2(단계 18 D3 §1.4): 굽힘 템플릿은 시험 레시피(방법) `bend_std`를 저장하고 케이스에 조건(`bend_std:front|rear`)을
쓴다(확정하지 않음 — v1 템플릿도 굽힘을 확정하지 않았다). CHIT 템플릿은 방법 `chit_rear_comp`(rear·compression)를 저장하고
조합 `chit_rear_comp--pkg_pop`을 확정한다. 케이스·덱은 v1 템플릿과 같다(condition_id만 더해짐).

테이프 정적(단계 27 T2-2 `tape_static`)은 두 시편의 시험 모델까지 확정하고 계산기로 만든 예시 곡선을 넣어, 만들자마자 실행할 수
있다. 가상 데이터는 실제 솔버 프로필이 거절하므로 이 템플릿만 고른 프로필 대신 시험용 가상 솔버(`mock_test`)를 쓴다."""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from ap_pkg_matfit.domain.cohesive import CohesiveLaw, ModeLaw
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec, tape_package
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.rig import STANDIN_RIG_ID
from ap_pkg_matfit.domain.specimens import CaseSpec, Specimen
from ap_pkg_matfit.domain.tape_case import curve_of
from ap_pkg_matfit.domain.tape_coupon import TapeCoupon, default_coupon, new_coupon
from ap_pkg_matfit.domain.tape_plan import ArmElastic, plan_load
from ap_pkg_matfit.domain.tape_static import TapeStaticJig, build_assembly
from ap_pkg_matfit.domain.test_kinds import TAPE_STATIC

from .bend_recipes import BendMethod, BendMethodCondition
from .project_service import ProjectManifest, ProjectService
from .recipe_combos import CONDITION_SEP, combo_id
from .recipe_links import RECIPE_LINKS
from .tape_recipes import TAPE_LINK, TapeMethod

if TYPE_CHECKING:
    from .recipe_links import RecipeLinkService
    from .rig_service import RigService

TEMPLATE_IDS = ("standard_2stage", "bending_3point", "chit_impact", "tape_static")

_PACKAGE = PackageSpec("pkg_a", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
_BASELINE = {
    "die.rho": 2.33e-9, "die.nu": 0.28, "die.static_e": 1.3e5,
    "emc.rho": 2.0e-9, "emc.nu": 0.3, "emc.static_e": 2.0e4, "emc.tens_strain": 0.03,
}
# 탐색 범위는 템플릿에 고정하지 않는다: 초기값(기준값) 기준 자동, 사용자가 PKG 재료 표에서 고친 것만 저장(stage14)
_BOUNDS_ALL: tuple[tuple[str, float, float], ...] = ()
_BOUNDS_STATIC = _BOUNDS_ALL
_BOUNDS_IMPACT = _BOUNDS_ALL

_BEND = (("end_time", 0.015), ("velocity", 100.0))
BEND_METHOD_ID = "bend_std"             # 굽힘 템플릿의 시험 레시피(방법), 조건 front·rear
_BEND_MESH = "aligned_hexa_v1"          # 레시피 yaml project_inputs.mesh와 같다


def _bend_case(cid: str, orientation: str, specimen: str = "spec_a") -> CaseSpec:
    # 새 프로젝트의 3점굽힘 받침·압자 기본 재질은 steel(탄성). 예전 프로젝트는 저장값(없으면 강체) 그대로
    return CaseSpec(cid, specimen, "bending.3point@1", "jig.3pt.std@1", orientation, None, "fit", _BEND,  # type: ignore[arg-type]
                    support_material="steel", punch_material="steel",
                    condition_id=f"{BEND_METHOD_ID}{CONDITION_SEP}{orientation}")


def bend_method(package_id: str) -> BendMethod:
    """굽힘 템플릿 방법 `bend_std`: 3점·표준 지그·메쉬 aligned_hexa_v1·조건 front/rear·받침·압자 steel(케이스와 같다)."""
    return BendMethod(BEND_METHOD_ID, "bending.3point@1", "jig.3pt.std@1", (), _BEND_MESH,
                      (BendMethodCondition("front", "front"), BendMethodCondition("rear", "rear")), (package_id,),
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
    packages: tuple[PackageSpec, ...] = ()              # 시편이 여럿일 때 전부(비면 `package` 하나)
    curves: tuple[tuple[str, float], ...] = ()          # 예시 곡선을 넣을 케이스 → 곡선의 끝 변위 mm
    profile: str = ""                                   # 이 템플릿이 쓰는 솔버 실행 설정(비면 고른 것)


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

CHIT_RIG_ID = STANDIN_RIG_ID
CHIT_METHOD_ID = "chit_rear_comp"       # CHIT 템플릿 시험 레시피(방법): rear·compression, applies_to (pkg_pop,)
CHIT_PACKAGE = PackageSpec("pkg_pop", 14.0, 14.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
# 예시 케이스(2.5·3.2 m/s). 템플릿은 만들지 않는다(12-11 결정: 사용자가 만든 조건만 케이스).
# 시험·데모용으로 `add_chit_examples`가 넣는다.
CHIT_CASE_IDS = ("chit_25", "chit_32")
CHIT_COMBO_ID = combo_id(CHIT_METHOD_ID, CHIT_PACKAGE.package_id)     # "chit_rear_comp--pkg_pop"
_CHIT_LOADS = {"chit_25": 2500.0, "chit_32": 3200.0}


def _chit_load(v_mm_s: float) -> tuple[tuple[str, float], ...]:
    # 2.5·3.2 m/s → mm/s, 충격체 5.6 g → 5.6e-6 t, 종료 2.6e-4 s.
    return (("end_time", 2.6e-4), ("mass", 5.6e-6), ("velocity", v_mm_s))


def _chit_case(cid: str, v_mm_s: float) -> CaseSpec:
    return CaseSpec(cid, "spec_pop", "impact.chit@1", "jig.chit@1", "rear", None, "fit",  # type: ignore[arg-type]
                    _chit_load(v_mm_s), condition_id=CHIT_METHOD_ID)


# `add_chit_examples`가 넣는 케이스(연결 전)
CHIT_EXAMPLE_CASES = (_chit_case("chit_25", 2500.0), _chit_case("chit_32", 3200.0))

# 단계 케이스는 비워 두고, 3. 시험 데이터에서 CHIT 케이스를 추가하면 자동으로 들어간다(join_case_refs).
_CHIT_STAGE = """  - id: chit_fit
    test: impact.chit@1
    cases: []
    material_keys: [emc.static_e]
    optimizer:
      id: lhs_search@1
      max_evaluations: 24
    objective: impact_curve_damage_v2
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
    objective: impact_curve_damage_v2
    gate: {policy: stop, profile: impact_qualification_v1}
"""
# CHIT 시험기·레시피가 필요한 템플릿(표준 소형 충격 시험기 가져오기 → chit_rear_comp 확정)
_CHIT_TEMPLATES = ("standard_2stage", "chit_impact")


# ---------------------------------------------------------------- 테이프 정적(단계 27 T2-2)

TAPE_METHOD_ID = "tape_std"             # 테이프 템플릿 시험 레시피(방법): 두 시편, 지그는 처음 값
TAPE_PROFILE = "mock_test"              # 예시 데이터는 가상 데이터라 실제 솔버 실행 설정으로는 풀 수 없다
_DCB = default_coupon("dcb")
_TAPE_COUPONS: tuple[tuple[str, TapeCoupon], ...] = (("dcb_demo", _DCB), ("enf_demo", new_coupon("enf", like=_DCB)))
# 예시 재료: 판 = 알루미늄 합금, 테이프 = 구조용 접착제 수준의 일반값(MPa, N/mm, ton/mm³). coh_*는 탐색 시작값
_TAPE_BASELINE = {
    "arm.rho": 2.7e-9, "arm.nu": 0.33, "arm.static_e": 7.0e4,
    "tape.rho": 1.2e-9, "tape.nu": 0.4, "tape.static_e": 200.0, "tape.coh_e": 200.0, "tape.coh_g": 80.0,
    "tape.coh_t0": 4.0, "tape.coh_g1c": 0.5, "tape.coh_s0": 8.0, "tape.coh_g2c": 0.8,
}
TAPE_EXAMPLE_VALUES = {"coh_t0": 5.0, "coh_g1c": 0.4, "coh_s0": 10.0, "coh_g2c": 1.0}      # 예시 곡선을 만든 값(찾아야 할 답)
# 끝 변위: 시작값과 답 모두에서 균열이 자라 강도와 파괴 에너지가 함께 정해지는 만큼(G2c 시작값이 1.3이면 ENF가 자라지 않는다)
_TAPE_CURVES = (("dcb_1", 10.0), ("enf_1", 2.5))
_TAPE_SCATTER = (0.99, 1.01)            # 반복 시편 2개의 하중 배율
_TAPE_STAGE = """  - id: tape_fit
    test: tape.static@1
    cases: [dcb_1, enf_1]
    material_keys: [tape.coh_t0, tape.coh_g1c, tape.coh_s0, tape.coh_g2c]
    optimizer:
      id: adaptive_lhs@3
      max_evaluations: 40
    objective: tape_static_v1
    gate: {policy: stop, profile: tape_static_qualification_v1}
    outputs: {lock: tape_properties}
"""


def _tape_case(cid: str, package_id: str) -> CaseSpec:
    return CaseSpec(cid, f"spec_{package_id}", TAPE_STATIC.test_id, TAPE_STATIC.default_jig, "front", None, "fit",
                    TAPE_STATIC.load_defaults, condition_id=TAPE_METHOD_ID)


def _tape_curves(coupon: TapeCoupon, end_mm: float) -> list[CurveSeries]:
    """예시 측정 곡선: `TAPE_EXAMPLE_VALUES`를 1차원 계산기에 넣은 하중–변위를 반복 시편마다 조금씩 늘리고 줄인 것."""
    b, x = _TAPE_BASELINE, TAPE_EXAMPLE_VALUES
    arm = ArmElastic(b["arm.static_e"], b["arm.nu"], b["arm.rho"])
    law = CohesiveLaw(b["tape.rho"], ModeLaw(b["tape.coh_e"], x["coh_t0"], x["coh_g1c"]),
                      ModeLaw(b["tape.coh_g"], x["coh_s0"], x["coh_g2c"]))
    asm = build_assembly(coupon, TapeStaticJig())
    c = curve_of(asm, arm, law, plan_load(asm, arm, end_mm))
    return [CurveSeries(c.displacement, c.force * s, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N",
                        source_sha256=None, synthetic=True, label=f"r{i + 1:02d}") for i, s in enumerate(_TAPE_SCATTER)]


def _fill_tape(service: ProjectService, links: "RecipeLinkService", tpl: ProjectTemplate) -> None:
    """테이프 템플릿: 시험 레시피 저장 → 두 시편 확정(케이스에 반영) → 예시 곡선 등록(하중은 곡선의 끝 변위로 맞춘다)."""
    targets = tuple(p.package_id for p in tpl.packages)
    links.save_method(TAPE_LINK.kind, TapeMethod(TAPE_METHOD_ID, TapeStaticJig(), targets))
    _confirm(links, TAPE_LINK.kind, TAPE_METHOD_ID, targets, tpl.template_id)
    coupons = {f"spec_{p.package_id}": p.tape for p in tpl.packages}
    of = {c.case_id: coupons[c.specimen_id] for c in tpl.cases}
    for case_id, end_mm in tpl.curves:
        service.add_example_curves(case_id, _tape_curves(of[case_id], end_mm))          # type: ignore[arg-type]


def _build(profile: str) -> tuple[ProjectTemplate, ...]:
    base = ParameterSet.of(_BASELINE)
    spec_a, spec_pop = Specimen("spec_a", "pkg_a"), Specimen("spec_pop", "pkg_pop")
    coupons = tuple(tape_package(pid, c) for pid, c in _TAPE_COUPONS)
    return (
        ProjectTemplate(
            "standard_2stage", "표준 2단계(정적 굽힘 → CHIT 충격)",
            "정적 굽힘으로 정적 물성을 확정한 뒤 CHIT 충격 곡선으로 동적 물성을 피팅한다. 표준 소형 충격 시험 "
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
            f"표준 소형 충격 시험기({CHIT_RIG_ID})를 가져와 rear·compression 시험 레시피를 확정한다. 케이스는 만들지 않으며, "
            "3. 시험 데이터에서 추가한 CHIT 케이스로 emc.static_e를 탐색한다.",
            CHIT_PACKAGE, (spec_pop,), (), base, _BOUNDS_IMPACT,
            _recipe("chit_impact", _CHIT_STAGE, profile, package="pkg_pop")),
        ProjectTemplate(
            "tape_static", "테이프 정적 피팅(DCB·ENF)",
            "DCB·ENF 시편과 시험 레시피, 예시 데이터까지 갖춰 바로 실행할 수 있다. 예시 데이터라 실제 해석에는 측정 데이터로 "
            "바꾸세요. 솔버 실행 설정은 시험용 가상 솔버로 정해집니다.",
            coupons[0], tuple(Specimen(f"spec_{p.package_id}", p.package_id) for p in coupons),
            tuple(_tape_case(cid, p.package_id) for (cid, _), p in zip(_TAPE_CURVES, coupons)),
            ParameterSet.of(_TAPE_BASELINE), _BOUNDS_ALL,
            _recipe("tape_static", _TAPE_STAGE, TAPE_PROFILE, package=coupons[0].package_id),
            packages=coupons, curves=_TAPE_CURVES, profile=TAPE_PROFILE),
    )


def list_templates() -> tuple[ProjectTemplate, ...]:
    return _build("local_dyna")


def create_project(service: ProjectService, template_id: str, project_id: str, name: str,
                   profile: str = "local_dyna", *, links: "RecipeLinkService | None" = None,
                   rig_source: Path | None = None, rigs: "RigService | None" = None) -> ProjectManifest:
    """템플릿 새 프로젝트(schema 2). 굽힘 케이스가 있는 템플릿은 방법 `bend_std`를 저장하고(확정 안 함), CHIT 템플릿
    (`standard_2stage`·`chit_impact`)은 표준 소형 충격 시험기를 가져와 방법 `chit_rear_comp`를 저장한 뒤 조합
    `chit_rear_comp--pkg_pop`을 확정한다(CHIT 케이스 없음). 테이프 템플릿은 방법 확정과 예시 데이터까지 넣고, 프로필은
    `ProjectTemplate.profile`(시험용 가상 솔버)로 정한다. 모든 템플릿에 `links`(RecipeLinkService)가 필요하다 — 없으면
    INVALID_STATE. `rigs`·`rig_source`를 안 주면 bootstrap이 ProjectService에 붙인 값(`attach_chit`)을 쓴다."""
    tpl = next((t for t in _build(profile) if t.template_id == template_id), None)
    if tpl is None:
        raise MatfitError(ErrorCode.NOT_FOUND, f"알 수 없는 템플릿: {template_id}")
    if links is None:
        raise MatfitError(ErrorCode.INVALID_STATE, f"{template_id} 템플릿에는 RecipeLinkService가 필요하다")
    if template_id in _CHIT_TEMPLATES:
        attached = service.chit_services() or (None, None, None)
        rigs = rigs or attached[0]                  # type: ignore[assignment]
        rig_source = rig_source or attached[2]
        if rigs is None or rig_source is None or links.service("rig") is None:
            raise MatfitError(ErrorCode.INVALID_STATE,
                              f"{template_id} 템플릿에는 RigService·CHIT 시험 레시피 서비스·시험기 원본 경로가 필요하다")
    m = service.init_project(project_id, name)
    m = replace(m, packages=tpl.packages or (tpl.package,), specimens=tpl.specimens, cases=tpl.cases,
                baseline=tpl.baseline, search_bounds=tpl.search_bounds, default_profile=tpl.profile or profile,
                bounds_auto=True)
    service.save(m)
    service.save_recipe(f"recipes/{template_id}.yaml", tpl.recipe_yaml)
    if tpl.curves:
        _fill_tape(service, links, tpl)
    elif tpl.cases:
        links.save_method("bend", bend_method(tpl.package.package_id))
    if template_id in _CHIT_TEMPLATES:
        assert rigs is not None and rig_source is not None
        rigs.import_rig(Path(rig_source), CHIT_RIG_ID)
        rig = links.service("rig")
        method = rig.new_method(CHIT_METHOD_ID, CHIT_RIG_ID, "compression", "rear",  # type: ignore[union-attr]
                                (CHIT_PACKAGE.package_id,))
        links.save_method("rig", method)
        _confirm(links, "rig", CHIT_METHOD_ID, (CHIT_PACKAGE.package_id,), template_id)
    return service.load()


def _confirm(links: "RecipeLinkService", kind: str, method_id: str, package_ids: tuple[str, ...], template_id: str) -> None:
    """시험 레시피의 대상을 확정한다. 하나라도 실패하면 그 이름과 함께 MatfitError."""
    bad = [r for r in links.confirm_combos(kind, method_id, package_ids) if r.error is not None]
    if bad:
        first = bad[0].error
        assert first is not None
        raise MatfitError(first.code, f"{template_id} 템플릿: {RECIPE_LINKS.require(kind).noun}별 시험 모델 "
                          f"{bad[0].combo_id} 확정 실패: {first.message}", issues=tuple(r.error for r in bad if r.error))


def add_chit_examples(service: ProjectService, links: "RecipeLinkService") -> ProjectManifest:
    """예시 케이스 chit_25·chit_32(2.5·3.2 m/s, 5.6e-6 t, 2.6e-4 s)를 방법 `chit_rear_comp` 조건으로 넣고(피팅 단계에도
    들어간다) 확정 조합 `chit_rear_comp--pkg_pop`에 자동 연결한다."""
    spec = service.specimen_for(CHIT_PACKAGE.package_id)
    for cid in CHIT_CASE_IDS:
        case = links.case_for_condition("rig", CHIT_METHOD_ID, cid, spec)
        service.add_case(replace(case, load=_chit_load(_CHIT_LOADS[cid])))
        links.autolink_new_case(cid)
    return service.load()
