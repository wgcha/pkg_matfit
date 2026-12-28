"""프로젝트 템플릿 8종: 표준 2단계(정적 굽힘 → CHIT), 3점 굽힘, CHIT 충격(셋은 데이터셋이 없다), 테이프 정적, 테이프 정적 → 고속,
테이프 고속, 테이프 고속 전단, 압축 경화 곡선(다섯은 예시 데이터까지).

12-14 사용자 결정: 간이 소형 충격(`impact.compact@1`)을 템플릿에서 뺐다. 소형 충격 단독 템플릿은 없애고,
표준 2단계의 충격 단계는 CHIT로 바꿨다. 시험 유형 자체는 남아 있어 예전 프로젝트는 그대로 열린다.

schema 2(단계 18 D3 §1.4): 굽힘 템플릿은 시험 레시피(방법) `bend_std`를 저장하고 케이스에 조건(`bend_std:front|rear`)을
쓴다(확정하지 않음 — v1 템플릿도 굽힘을 확정하지 않았다). CHIT 템플릿은 방법 `chit_rear_comp`(rear·compression)를 저장하고
조합 `chit_rear_comp--pkg_pop`을 확정한다. 케이스·덱은 v1 템플릿과 같다(condition_id만 더해짐).

테이프 정적(단계 27 T2-2 `tape_static`)은 두 시편의 시험 모델까지 확정하고 계산기로 만든 예시 곡선을 넣어, 만들자마자 실행할 수
있다. LS-DYNA가 없어도 돌아가게 고른 프로필 대신 시험용 가상 솔버(`mock_test`)로 시작한다(4번 탭에서 바꿀 수 있다). 테이프 정적 → 고속(단계 28
`tape_static_fast`)도 같고, 듀폰 프레임 시편과 고속 케이스 셋(하나는 검증 역할)이 더 있다. 테이프 고속(`tape_fast`)은 프레임만 있고,
속도가 다른 세 곡선 가운데 하나로 한 속도 카드를 맞추는 계획이다(§9.1, 속도 항까지로 바꿀 수 있다). 테이프 고속 전단(단계 30
`tape_fast_shear`)은 창판을 위로 벗어나게 붙인 프레임을 세운 지그에서 때린 것으로, 계획은 2 m/s 한 속도 카드다.

압축 경화 곡선(단계 29 C3 `compression_static`)은 원기둥 압축 시편 하나, 확정한 시험 레시피, 예시 데이터를 붙인 준정적 케이스와
방식을 보여 주는 충격 케이스(데이터 없음, 계획 밖)를 넣는다. 계획은 준정적 한 단계로 항복 응력·접선계수를 찾는다."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from ap_pkg_matfit.domain.cohesive import CohesiveLaw, ModeLaw
from ap_pkg_matfit.domain.compression_case import CompressionLaw, curve_of as compression_curve_of, load_of
from ap_pkg_matfit.domain.compression_spec import CompressionJig, CompressionSpecimen
from ap_pkg_matfit.domain.compression_spec import build_assembly as compression_assembly
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.dupont_calc import simulate
from ap_pkg_matfit.domain.dupont_case import case_of
from ap_pkg_matfit.domain.dupont_shear_calc import simulate as simulate_shear
from ap_pkg_matfit.domain.dupont_shear_case import case_of as shear_case_of
from ap_pkg_matfit.domain.dupont_shear_spec import default_shear_spec
from ap_pkg_matfit.domain.dupont_spec import default_spec
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec, compression_package, frame_package, tape_package
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.rig import STANDIN_RIG_ID
from ap_pkg_matfit.domain.specimens import CaseSpec, Specimen
from ap_pkg_matfit.domain.tape_case import curve_of
from ap_pkg_matfit.domain.tape_coupon import TapeCoupon, default_coupon, new_coupon
from ap_pkg_matfit.domain.tape_frame import TapeFrame, new_frame
from ap_pkg_matfit.domain.tape_plan import ArmElastic, plan_load
from ap_pkg_matfit.domain.tape_static import TapeStaticJig, build_assembly
from ap_pkg_matfit.domain.test_kinds import COMPRESSION_IMPACT, COMPRESSION_STATIC, TAPE_IMPACT, TAPE_SHEAR, TAPE_STATIC

from .bend_recipes import BendMethod, BendMethodCondition
from .compression_recipes import COMPRESSION_LINK, CompressionMethod
from .project_service import ProjectManifest, ProjectService
from .recipe_combos import CONDITION_SEP, combo_id
from .recipe_links import RECIPE_LINKS
from .tape_impact_recipes import TAPE_IMPACT_LINK
from .tape_recipes import TAPE_LINK, TapeMethod
from .tape_shear_recipes import TAPE_SHEAR_LINK

if TYPE_CHECKING:
    from .recipe_links import RecipeLinkService
    from .rig_service import RigService

TEMPLATE_IDS = ("standard_2stage", "bending_3point", "chit_impact", "tape_static", "tape_static_fast", "tape_fast",
                "tape_fast_shear", "compression_static")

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
    curves: tuple[tuple[str, float], ...] = ()          # 예시 곡선을 넣을 케이스 → 곡선의 끝(변위 mm, 고속은 시간 s)
    answer: tuple[tuple[str, float], ...] = ()          # 예시 곡선을 만든 테이프 값(찾아야 할 답). 나머지는 `baseline`과 같다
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
TAPE_PROFILE = "mock_test"              # 처음 설정: LS-DYNA가 없어도 바로 돌아간다(4번 탭에서 실제 솔버로 바꿀 수 있다)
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


def _series(x: np.ndarray, y: np.ndarray, kind: AxisKind, unit: str) -> list[CurveSeries]:
    """계산한 곡선 하나 → 반복 시편마다 하중을 조금씩 늘리고 줄인 예시 측정 곡선."""
    return [CurveSeries(x, y * s, kind, AxisKind.FORCE, unit, "N", source_sha256=None, synthetic=True, label=f"r{i + 1:02d}")
            for i, s in enumerate(_TAPE_SCATTER)]


def _tape_curves(coupon: TapeCoupon, end_mm: float, values: Mapping[str, float]) -> list[CurveSeries]:
    """정적 시편의 예시 하중–변위: 재료 값 `values`를 1차원 계산기에 넣은 것."""
    arm = ArmElastic(*(values[f"{coupon.arm_material}.{k}"] for k in ("static_e", "nu", "rho")))
    law = CohesiveLaw(values["tape.rho"], *(ModeLaw(*(values[f"tape.{k}"] for k in keys)) for keys in (
        ("coh_e", "coh_t0", "coh_g1c"), ("coh_g", "coh_s0", "coh_g2c"))))
    asm = build_assembly(coupon, TapeStaticJig())
    c = curve_of(asm, arm, law, plan_load(asm, arm, end_mm))
    return _series(c.displacement, c.force, AxisKind.DISPLACEMENT, "mm")


def _rated_law(values: Mapping[str, float], *names: str) -> ModeLaw:
    """한 방향의 법칙. `names` = (강성, 강도, 파괴 에너지, 강도 기울기, 그 기준 속도, 고속 파괴 에너지, 그 기준 속도)의 재료 칸."""
    e, strength, energy, *rates = (values[f"tape.{k}"] for k in names)
    return ModeLaw(e, strength, energy, 0.0, *rates)


def _impact_curves(frame: TapeFrame, case: CaseSpec, end_s: float, values: Mapping[str, float]) -> list[CurveSeries]:
    """듀폰 프레임의 예시 하중–시간(1 µs 간격): 재료 값 `values`의 속도 항을 켜고 그 시험의 빠른 계산기에 넣은 것."""
    panel = ArmElastic(*(values[f"{frame.panel_material}.{k}"] for k in ("static_e", "nu", "rho")))
    normal = _rated_law(values, "coh_e", "coh_t0", "coh_g1c", "coh_t1", "coh_edot_t", "coh_g1c_inf", "coh_edot_g1")
    load = dict(case.load)
    if case.test_id == TAPE_SHEAR.test_id:
        law = _rated_law(values, "coh_g", "coh_s0", "coh_g2c", "coh_s1", "coh_edot_s", "coh_g2c_inf", "coh_edot_g2")
        c = simulate_shear(shear_case_of(frame, default_shear_spec(), panel, normal, load["velocity"], load["mass"], end_s), law,
                           rated=True)
    else:
        c = simulate(case_of(frame, default_spec(), panel, load["velocity"], load["mass"], end_s), normal, rated=True)
    t = np.linspace(0.0, end_s, round(end_s / 1e-6) + 1)
    return _series(t, np.interp(t, c.time, c.force), AxisKind.TIME, "s")


def _fill_tape(service: ProjectService, links: "RecipeLinkService", tpl: ProjectTemplate) -> None:
    """테이프 템플릿: 시험 레시피 저장 → 시편 확정(케이스에 반영) → 예시 곡선 등록(하중은 곡선의 끝에 맞춘다)."""
    pkgs = {f"spec_{p.package_id}": p for p in tpl.packages}
    static = tuple(p.package_id for p in tpl.packages if p.tape is not None)
    if static:
        links.save_method(TAPE_LINK.kind, TapeMethod(TAPE_METHOD_ID, TapeStaticJig(), static))
        _confirm(links, TAPE_LINK.kind, TAPE_METHOD_ID, static, tpl.template_id)
    for link, method_id in ((TAPE_IMPACT_LINK, FAST_METHOD_ID), (TAPE_SHEAR_LINK, SHEAR_METHOD_ID)):
        frames = tuple(dict.fromkeys(pkgs[c.specimen_id].package_id for c in tpl.cases if link.handles(c)))
        if frames:
            links.save_method(link.kind, links.service(link.kind).new_method(method_id, STANDIN_RIG_ID, frames))  # type: ignore[union-attr]
            _confirm(links, link.kind, method_id, frames, tpl.template_id)
    values = {**tpl.baseline.as_dict(), **dict(tpl.answer)}
    of = {c.case_id: c for c in tpl.cases}
    for case_id, end in tpl.curves:
        case = of[case_id]
        pkg = pkgs[case.specimen_id]
        service.add_example_curves(case_id, _tape_curves(pkg.tape, end, values) if pkg.tape is not None
                                   else _impact_curves(pkg.frame, case, end, values))    # type: ignore[arg-type]


# ---------------------------------------------------------------- 테이프 정적 → 고속(단계 28)

FAST_METHOD_ID = "dupont_std"           # 듀폰 프레임의 시험 레시피(방법): 내장 표준 시험기, 시험 조건은 처음 값
_FAST_TAPE = replace(default_coupon("dcb"), tape_thickness_mm=new_frame().tape_thickness_mm)     # 세 시편은 같은 테이프다
# DCB는 균열이 짧고 판이 두꺼워야 벌어지는 양에서 테이프가 늘어나는 몫이 커져 수직 강도가 곡선에서 정해진다. 처음 치수(균열 60, 판
# 두께 3)로는 합격한 강도가 참값의 0.65 ~ 1.5배까지 흩어지고, 그 어긋남이 고속 강도 기울기로 옮겨 간다
_FAST_COUPONS = (("dcb_demo", replace(_FAST_TAPE, crack_length_mm=30.0, arm_thickness_mm=8.0)),
                 ("enf_demo", new_coupon("enf", like=_FAST_TAPE)))
_FAST_FRAME = "frame_demo"
# 예시 재료: 얇은 점착 테이프 수준의 일반값. coh_*는 탐색 시작값이고 기준 속도(coh_edot_*)는 찾지 않는다
_FAST_BASELINE = {
    "arm.rho": 2.7e-9, "arm.nu": 0.33, "arm.static_e": 7.0e4, "panel.rho": 2.7e-9, "panel.nu": 0.33, "panel.static_e": 7.0e4,
    "tape.rho": 1.2e-9, "tape.nu": 0.4, "tape.static_e": 200.0, "tape.coh_e": 200.0, "tape.coh_g": 80.0,
    "tape.coh_t0": 2.5, "tape.coh_g1c": 0.12, "tape.coh_s0": 4.5, "tape.coh_g2c": 0.4,
    "tape.coh_t1": 0.2, "tape.coh_edot_t": 2.0, "tape.coh_g1c_inf": 0.2, "tape.coh_edot_g1": 2.0,
}
FAST_EXAMPLE_VALUES = {"coh_t0": 3.0, "coh_g1c": 0.15, "coh_s0": 6.0, "coh_g2c": 0.5, "coh_t1": 0.3, "coh_g1c_inf": 0.25}
# 듀폰 케이스 → (팁 속도 mm/s, 역할). 1 m/s는 테이프가 떨어지지 않아 피팅에서 빼 두고 맞춘 값을 견주는 데 쓴다
_FAST_CASES = {"frame_1": (1000.0, "validation"), "frame_2": (2000.0, "fit"), "frame_3": (3000.0, "fit")}
# 정적 곡선의 끝 = 균열이 자라기 시작한 직후(더 길면 강도가 결과를 거의 바꾸지 않아 되찾지 못한다), 고속 곡선의 끝 = 센서 힘이
# 최대의 5 % 아래로 잦아든 뒤
_FAST_CURVES = (("dcb_1", 0.27), ("enf_1", 1.75), ("frame_1", 1.0e-3), ("frame_2", 6.0e-4), ("frame_3", 6.0e-4))
# 한 단계에서 네 값을 찾으므로 40회로는 강도가 덜 좁혀진 채 합격한다
_FAST_STATIC_STAGE = _TAPE_STAGE.replace("max_evaluations: 40", "max_evaluations: 120")
_FAST_STAGE = """  - id: fast_fit
    test: tape.impact@1
    cases: [frame_2, frame_3]
    lock_from: tape_fit.tape_properties
    material_keys: [tape.coh_t1, tape.coh_g1c_inf]
    optimizer:
      id: adaptive_lhs@3
      max_evaluations: 60
    objective: tape_impact_v1
    gate: {policy: stop, profile: tape_impact_qualification_v1}
    outputs: {lock: fast_properties}
"""


def _fast_case(cid: str, velocity: float, role: str, mass: float = dict(TAPE_IMPACT.load_defaults)["mass"]) -> CaseSpec:
    load = tuple({**dict(TAPE_IMPACT.load_defaults), "velocity": velocity, "mass": mass}.items())
    return CaseSpec(cid, f"spec_{_FAST_FRAME}", TAPE_IMPACT.test_id, TAPE_IMPACT.default_jig, "front", None,
                    role, load, condition_id=FAST_METHOD_ID)  # type: ignore[arg-type]


# ---------------------------------------------------------------- 테이프 고속만(단계 28 §9.1)

# 예시 곡선을 만든 값은 `tape_static_fast`와 같다. 3 m/s에서 이 테이프의 강도는 약 5.0 MPa, 파괴 에너지는 0.25 N/mm다. 재료 표의
# 속도 값은 비워 둔다: 한 속도 카드는 쓰지 않고, 속도 항까지로 바꾸면 컴파일러가 느린 단계의 속도를 기준 속도로 넣는다
_ONE_SPEED_ANSWER = {**FAST_EXAMPLE_VALUES, "coh_edot_t": 2.0, "coh_edot_g1": 2.0}
_ONE_SPEED_BASELINE = {**{k: v for k, v in _FAST_BASELINE.items()
                          if not k.startswith("arm.") and k.partition(".")[2] not in TAPE_IMPACT.rate_params},
                       "tape.coh_t0": 4.0, "tape.coh_g1c": 0.2}
# 1 m/s는 처음 질량(50 g)으로 테이프가 떨어지지 않아 파괴 에너지를 정할 수 없다: 넉넉히 떨어지는 만큼(200 g) 올린다
_ONE_SPEED_CASES = {"frame_1": (1000.0, "fit", 2.0e-4), "frame_2": (2000.0, "fit"), "frame_3": (3000.0, "fit")}
_ONE_SPEED_CURVES = tuple((cid, 6.0e-4) for cid in _ONE_SPEED_CASES)
_ONE_SPEED_STAGE = _FAST_STAGE.replace("[frame_2, frame_3]\n    lock_from: tape_fit.tape_properties", "[frame_3]").replace(
    "[tape.coh_t1, tape.coh_g1c_inf]", "[tape.coh_t0, tape.coh_g1c]")


# ---------------------------------------------------------------- 테이프 고속 전단(단계 30)

SHEAR_METHOD_ID = "shear_std"           # 듀폰 프레임을 세운 시험 레시피(방법): 내장 표준 시험기, 시험 조건은 처음 값
_SHEAR_FRAME = "shear_demo"
_SHEAR_TAPE = replace(new_frame(), tape_a_mm=23.0, tape_b_mm=23.0, panel_shift_b_mm=5.0)     # 창판을 지그 위로 내민 시편
# 예시 곡선은 `tape_fast`와 같은 테이프로 만들었다. 2 m/s에서 이 테이프의 전단 강도는 약 11 MPa, 파괴 에너지 II는 0.75 N/mm다
SHEAR_EXAMPLE_VALUES = {**_ONE_SPEED_ANSWER, "coh_s1": 0.6, "coh_edot_s": 2.0, "coh_g2c_inf": 0.75, "coh_edot_g2": 2.0}
# 수직 값은 찾지 않으므로 `tape_fast`가 정하는 값(고속에서의 값)을 재료 표에 넣어 둔다. 전단 값의 시작값은 [초기값 추정]을 쓴 것과
# 비슷하게 둔다: 거른 곡선은 강도가 달라져도 조금만 변해, 먼 값(8.0·0.7)에서 시작하면 60번으로는 강도가 ±20 %까지 흩어진다
_SHEAR_BASELINE = {**_ONE_SPEED_BASELINE, "tape.coh_t0": 5.0, "tape.coh_g1c": 0.25, "tape.coh_s0": 11.0, "tape.coh_g2c": 0.76}
# 1 m/s는 처음 질량(200 g)으로 테이프가 떨어지지 않아 맞춘 값을 견주는 데만 쓴다. 전단 강도는 느릴수록 곡선에 잘 나타나므로 떨어지는
# 것 가운데 느린 2 m/s로 맞춘다
_SHEAR_CASES = {"shear_1": (1000.0, "validation", 1.0e-3), "shear_2": (2000.0, "fit", 6.0e-4), "shear_3": (3000.0, "fit", 6.0e-4)}
_SHEAR_STAGE = """  - id: shear_fit
    test: tape.shear@1
    cases: [shear_2]
    material_keys: [tape.coh_s0, tape.coh_g2c]
    optimizer:
      id: adaptive_lhs@3
      max_evaluations: 60
    objective: tape_shear_v1
    gate: {policy: stop, profile: tape_shear_qualification_v1}
    outputs: {lock: shear_properties}
"""


def _shear_case(cid: str, velocity: float, role: str) -> CaseSpec:
    load = tuple({**dict(TAPE_SHEAR.load_defaults), "velocity": velocity}.items())
    return CaseSpec(cid, f"spec_{_SHEAR_FRAME}", TAPE_SHEAR.test_id, TAPE_SHEAR.default_jig, "front", None,
                    role, load, condition_id=SHEAR_METHOD_ID)  # type: ignore[arg-type]


# ---------------------------------------------------------------- 압축 경화 곡선(단계 29 C3)

COMPRESSION_METHOD_ID = "comp_std"      # 압축 템플릿 시험 레시피(방법): 평판 마찰 0.1·요소 0.5 mm(처음 값)
COMPRESSION_PROFILE = TAPE_PROFILE
_COMP_ID = "cyl_demo"
_COMP_SPECIMEN = CompressionSpecimen("cylinder", 10.0, 10.0, material="al")     # 지름 10 · 높이 10 mm 원기둥
# 예시 재료: 교과서 알루미늄 합금(밀도 2.7 g/cm³, ν 0.33, E 70 GPa). σy·Etan은 탐색 시작값이고 답은 아래 예시 값이다
_COMP_BASELINE = {"al.rho": 2.7e-9, "al.nu": 0.33, "al.static_e": 7.0e4, "al.sigma_y": 200.0, "al.etan": 1000.0}
COMPRESSION_EXAMPLE_VALUES = {"sigma_y": 250.0, "etan": 700.0}      # 예시 곡선을 만든 값(찾아야 할 답, 교과서 알루미늄)
# 예시 곡선의 끝 변위 0.5 mm(높이의 5 %). Mock 곡선은 장비 휨이 없어 탄성 구간이 약 0.03 mm뿐이고, 목적 함수는 곡선을 201점
# 등간격 밴드로 옮겨 최대 하중 20 % 아래의 점 3개 이상으로 처음 기울기를 잰다: 끝 변위 ≤ 약 20·H·σ/E(높이의 약 7 %)여야
# 기울기 지표를 잴 수 있다(계약 stage29 §14.3). 1 mm면 점이 2개라 기울기 지표가 판정 불가가 된다
_COMP_CURVES = (("cyl_1", 0.5),)
_COMP_VELOCITY = 100.0                  # 준정적 속도 mm/s(실제 시험보다 빠른 준정적, 설명서 처음 값)
# 평가 60회: 변형률 5 %에서는 접선계수가 최대 하중·흡수 에너지에 약하게만 드러나 40회로는 덜 모인다(계약 §10 잰 값)
_COMP_STAGE = """  - id: compression_fit
    test: compression.static@1
    cases: [cyl_1]
    material_keys: [al.sigma_y, al.etan]
    optimizer:
      id: adaptive_lhs@3
      max_evaluations: 60
    objective: compression_curve_v1
    gate: {policy: stop, profile: compression_qualification_v1}
    outputs: {lock: compression_properties}
"""


def _compression_cases() -> tuple[CaseSpec, ...]:
    """준정적 케이스(예시 데이터, 계획에 듦)와 충격 케이스(질량 5 kg·5 m/s, 데이터 없음 — 탭에서 방식 고르기를 보여 준다)."""
    spec = f"spec_{_COMP_ID}"
    static = CaseSpec("cyl_1", spec, COMPRESSION_STATIC.test_id, COMPRESSION_STATIC.default_jig, "front", None, "fit",
                      COMPRESSION_STATIC.load_defaults, condition_id=COMPRESSION_METHOD_ID)
    impact = CaseSpec("cyl_impact", spec, COMPRESSION_IMPACT.test_id, COMPRESSION_IMPACT.default_jig, "front", None, "fit",
                      COMPRESSION_IMPACT.load_defaults, condition_id=COMPRESSION_METHOD_ID)
    return static, impact


def _compression_curves(spec: CompressionSpecimen, end_mm: float, values: Mapping[str, float]) -> list[CurveSeries]:
    """준정적 예시 하중–변위: 재료 값 `values`를 Mock과 같은 해석식(탄성 + 부피 일정 + 마찰 보정)에 넣은 것."""
    m = spec.material
    law = CompressionLaw(values[f"{m}.static_e"], values[f"{m}.nu"], values[f"{m}.rho"], values[f"{m}.sigma_y"],
                         values[f"{m}.etan"])
    x, y = compression_curve_of(compression_assembly(spec, CompressionJig()), law,
                                load_of(_COMP_VELOCITY, end_mm / _COMP_VELOCITY))
    return _series(x, y, AxisKind.DISPLACEMENT, "mm")


def _fill_compression(service: ProjectService, links: "RecipeLinkService", tpl: ProjectTemplate) -> None:
    """압축 템플릿: 시험 레시피 저장 → 시편 확정(케이스에 반영) → 준정적 케이스에 예시 곡선(종료 시간은 곡선의 끝에 맞춘다)."""
    pids = tuple(p.package_id for p in tpl.packages if p.compression is not None)
    links.save_method(COMPRESSION_LINK.kind, CompressionMethod(COMPRESSION_METHOD_ID, applies_to=pids))
    _confirm(links, COMPRESSION_LINK.kind, COMPRESSION_METHOD_ID, pids, tpl.template_id)
    values = {**tpl.baseline.as_dict(), **dict(tpl.answer)}
    pkgs = {f"spec_{p.package_id}": p for p in tpl.packages}
    of = {c.case_id: c for c in tpl.cases}
    for case_id, end in tpl.curves:
        spec = pkgs[of[case_id].specimen_id].compression
        assert spec is not None
        service.add_example_curves(case_id, _compression_curves(spec, end, values))


# 예시 데이터가 든 템플릿의 설명 끝
_SOLVER_NOTE = ("솔버 실행 설정은 시험용 가상 솔버로 시작하고, 4. 해석 계획에서 실제 솔버로 바꿔 돌려 볼 수도 있습니다(결과에 예제 표시가 "
                "붙습니다).")


def _build(profile: str) -> tuple[ProjectTemplate, ...]:
    base = ParameterSet.of(_BASELINE)
    spec_a, spec_pop = Specimen("spec_a", "pkg_a"), Specimen("spec_pop", "pkg_pop")
    coupons = tuple(tape_package(pid, c) for pid, c in _TAPE_COUPONS)
    fast = (*(tape_package(pid, c) for pid, c in _FAST_COUPONS), frame_package(_FAST_FRAME, new_frame()))
    shear = frame_package(_SHEAR_FRAME, _SHEAR_TAPE)
    comp = compression_package(_COMP_ID, _COMP_SPECIMEN)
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
            "바꾸세요. " + _SOLVER_NOTE,
            coupons[0], tuple(Specimen(f"spec_{p.package_id}", p.package_id) for p in coupons),
            tuple(_tape_case(cid, p.package_id) for (cid, _), p in zip(_TAPE_CURVES, coupons)),
            ParameterSet.of(_TAPE_BASELINE), _BOUNDS_ALL,
            _recipe("tape_static", _TAPE_STAGE, TAPE_PROFILE, package=coupons[0].package_id),
            packages=coupons, curves=_TAPE_CURVES, answer=_answer(TAPE_EXAMPLE_VALUES), profile=TAPE_PROFILE),
        ProjectTemplate(
            "tape_static_fast", "테이프 정적 → 고속 피팅(DCB·ENF·듀폰 프레임)",
            "DCB·ENF로 정적 값을 정한 뒤 듀폰 프레임의 충격 하중–시간으로 속도에 따른 값을 정한다. 시편과 시험 레시피, 예시 "
            "데이터까지 갖춰 바로 실행할 수 있다. 예시 데이터라 실제 해석에는 측정 데이터로 바꾸세요. " + _SOLVER_NOTE,
            fast[0], tuple(Specimen(f"spec_{p.package_id}", p.package_id) for p in fast),
            (*(_tape_case(cid, pid) for cid, (pid, _) in zip(("dcb_1", "enf_1"), _FAST_COUPONS)), *(_fast_case(cid, *of) for cid, of in _FAST_CASES.items())),
            ParameterSet.of(_FAST_BASELINE), _BOUNDS_ALL,
            _recipe("tape_static_fast", _FAST_STATIC_STAGE + _FAST_STAGE, TAPE_PROFILE, package=fast[0].package_id),
            packages=fast, curves=_FAST_CURVES, answer=_answer(FAST_EXAMPLE_VALUES), profile=TAPE_PROFILE),
        ProjectTemplate(
            "tape_fast", "테이프 고속 피팅(듀폰 프레임, 한 속도 카드)",
            "듀폰 프레임의 3 m/s 충격 하중–시간 하나로 그 속도에서 쓸 테이프 값을 정한다. 1·2 m/s 곡선도 있어 4. 해석 계획에서 "
            "속도 항까지로 바꿀 수 있다. 예시 데이터라 실제 해석에는 측정 데이터로 바꾸세요. " + _SOLVER_NOTE,
            fast[-1], (Specimen(f"spec_{_FAST_FRAME}", _FAST_FRAME),),
            tuple(_fast_case(cid, *of) for cid, of in _ONE_SPEED_CASES.items()), ParameterSet.of(_ONE_SPEED_BASELINE),
            _BOUNDS_ALL, _recipe("tape_fast", _ONE_SPEED_STAGE, TAPE_PROFILE, package=_FAST_FRAME),
            packages=fast[-1:], curves=_ONE_SPEED_CURVES, answer=_answer(_ONE_SPEED_ANSWER), profile=TAPE_PROFILE),
        ProjectTemplate(
            "tape_fast_shear", "테이프 고속 전단 피팅(듀폰 프레임, 한 속도 카드)",
            "세운 지그에서 창판의 윗변을 때린 2 m/s 하중–시간으로 그 속도에서 쓸 테이프의 전단 강도와 파괴 에너지 II를 정한다. "
            "수직 방향의 값은 재료 표의 값을 그대로 쓴다. 예시 데이터라 실제 해석에는 측정 데이터로 바꾸고, 시편 설계 탭의 [초기값 "
            "추정]으로 시작값도 다시 맞추세요. " + _SOLVER_NOTE,
            shear, (Specimen(f"spec_{_SHEAR_FRAME}", _SHEAR_FRAME),),
            tuple(_shear_case(cid, v, role) for cid, (v, role, _end) in _SHEAR_CASES.items()), ParameterSet.of(_SHEAR_BASELINE),
            _BOUNDS_ALL, _recipe("tape_fast_shear", _SHEAR_STAGE, TAPE_PROFILE, package=_SHEAR_FRAME),
            packages=(shear,), curves=tuple((cid, end) for cid, (_v, _role, end) in _SHEAR_CASES.items()),
            answer=_answer(SHEAR_EXAMPLE_VALUES), profile=TAPE_PROFILE),
        ProjectTemplate(
            "compression_static", "압축 경화 곡선 피팅(준정적)",
            "원기둥 압축 시편을 위·아래 평판으로 누른 하중–변위 곡선으로 항복 응력과 경화(접선계수)를 정한다. 시편과 시험 "
            "레시피, 예시 데이터까지 갖춰 바로 실행할 수 있고, 충격 압축 케이스도 하나 있어 케이스별 하중에서 방식을 바꿔 볼 수 "
            "있다. 예시 데이터라 실제 해석에는 측정 데이터로 바꾸세요. " + _SOLVER_NOTE,
            comp, (Specimen(f"spec_{_COMP_ID}", _COMP_ID),), _compression_cases(), ParameterSet.of(_COMP_BASELINE),
            _BOUNDS_ALL, _recipe("compression_static", _COMP_STAGE, COMPRESSION_PROFILE, package=_COMP_ID),
            packages=(comp,), curves=_COMP_CURVES,
            answer=tuple((f"{_COMP_SPECIMEN.material}.{k}", v) for k, v in COMPRESSION_EXAMPLE_VALUES.items()),
            profile=COMPRESSION_PROFILE),
    )


def _answer(values: Mapping[str, float]) -> tuple[tuple[str, float], ...]:
    return tuple((f"tape.{k}", v) for k, v in values.items())


def list_templates() -> tuple[ProjectTemplate, ...]:
    return _build("local_dyna")


def example_templates() -> tuple[ProjectTemplate, ...]:
    """예시 데이터까지 든 템플릿: 화면의 '예시로 시작'에 내는 것. 나머지는 빈 프로젝트에서 시험을 더하면 같은 상태가 되어 화면에는
    내지 않는다(에이전트 도구 `project_create`와 시험이 쓴다)."""
    return tuple(t for t in list_templates() if t.curves)


def create_project(service: ProjectService, template_id: str, project_id: str, name: str,
                   profile: str = "local_dyna", *, links: "RecipeLinkService | None" = None,
                   rig_source: Path | None = None, rigs: "RigService | None" = None) -> ProjectManifest:
    """템플릿 새 프로젝트(schema 2). 굽힘 케이스가 있는 템플릿은 방법 `bend_std`를 저장하고(확정 안 함), CHIT 템플릿
    (`standard_2stage`·`chit_impact`)은 표준 소형 충격 시험기를 가져와 방법 `chit_rear_comp`를 저장한 뒤 조합
    `chit_rear_comp--pkg_pop`을 확정한다(CHIT 케이스 없음). 테이프 템플릿 넷과 압축 템플릿은 방법 확정과 예시 데이터까지 넣고, 프로필은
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
    if tpl.curves and any(p.compression is not None for p in tpl.packages):
        _fill_compression(service, links, tpl)
    elif tpl.curves:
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
