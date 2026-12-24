"""듀폰 지그 시험의 방향별 계획 표(계약 stage30-tape-shear §4). 지그 판을 눕히는 노멀과 세우는 전단은 레시피의 저장·확정·컴파일
흐름이 같고, 다른 것은 이 표의 한 줄에 모은다. `tape_impact_recipes`의 연결 어댑터와 서비스가 클래스 속성 `layout`으로 읽는다.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from ap_pkg_matfit.domain import dupont_shear_case, dupont_shear_geometry
from ap_pkg_matfit.domain.cohesive import CohesiveLaw
from ap_pkg_matfit.domain.dupont_calc import simulate
from ap_pkg_matfit.domain.dupont_case import case_of
from ap_pkg_matfit.domain.dupont_geometry import build_assembly, check, mount_issues, spec_issues
from ap_pkg_matfit.domain.dupont_mesh import mesh_dupont
from ap_pkg_matfit.domain.dupont_plan import load_issues
from ap_pkg_matfit.domain.dupont_shear_mesh import mesh_dupont_shear
from ap_pkg_matfit.domain.dupont_shear_spec import (
    TapeShearMethod, TapeShearRecipe, default_shear_spec, tape_shear_hash,
)
from ap_pkg_matfit.domain.dupont_spec import (
    DupontAssembly, DupontSpec, TapeImpactMethod, TapeImpactRecipe, default_spec, tape_impact_hash,
)
from ap_pkg_matfit.domain.errors import Issue
from ap_pkg_matfit.domain.mesh import MeshResult
from ap_pkg_matfit.domain.rig import RigConfig, RigPart
from ap_pkg_matfit.domain.tape_frame import TapeFrame
from ap_pkg_matfit.domain.tape_plan import ArmElastic
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TAPE_SHEAR, TestKind

from .method_store import RecipeFolder


@dataclass(frozen=True, slots=True)
class DupontLayout:
    """한 방향의 시험. 함수의 인자는 `NORMAL`에 넣은 함수와 같다."""
    test: TestKind                                       # 시험 종류. 탭 이름은 `test.model_tab_label`
    method_type: type[TapeImpactMethod]
    recipe_type: type[TapeImpactRecipe]
    folder: RecipeFolder
    geometry_field: str                                  # 조립 형상을 싣는 `Geometry` 칸
    default_spec: Callable[[], DupontSpec]
    spec_issues: Callable[..., tuple[Issue, ...]]        # 시험 조건만
    check: Callable[..., tuple[Issue, ...]]              # 시편 + 시험 조건
    mount_issues: Callable[..., tuple[Issue, ...]]       # 시험 조건 + 시험기(+ 시편, 방법만 볼 때는 None)
    build_assembly: Callable[..., DupontAssembly]
    mesh: Callable[..., tuple[MeshResult, object]]
    recipe_hash: Callable[..., str]
    load_issues: Callable[..., tuple[Issue, ...]]        # 배치·재료·하중으로 본 경고. 계산하지 못하면 MatfitError


def _normal_mount_issues(config: RigConfig, rig_parts: Sequence[RigPart], spec: DupontSpec,
                         _frame: TapeFrame | None) -> tuple[Issue, ...]:
    """눕힌 지그의 받침 자리는 시편과 무관하다."""
    return mount_issues(config, rig_parts, spec)


def _normal_load_issues(asm: DupontAssembly, panel: ArmElastic, law: CohesiveLaw, *, velocity: float, mass_t: float,
                        end_time_s: float, rated: bool) -> tuple[Issue, ...]:
    curve = simulate(case_of(asm.frame, asm.spec, panel, velocity, mass_t, end_time_s), law.mode1, rated=rated)
    return load_issues(asm, panel, law, velocity=velocity, mass_t=mass_t, end_time_s=end_time_s, rated=rated,
                       tape_rate=curve.rate, panel_travel_mm=float(curve.panel_x.max()), panel_force_n=curve.bend_force_max)


NORMAL = DupontLayout(
    test=TAPE_IMPACT, method_type=TapeImpactMethod, recipe_type=TapeImpactRecipe,
    folder=RecipeFolder("tape_impact_recipes", index_kind="tape_impact_recipe_index", method_kind="tape_impact_method",
                        recipe_kind="tape_impact_recipe", method_label="테이프 고속 시험 레시피"),
    geometry_field="dupont", default_spec=default_spec, spec_issues=spec_issues, check=check,
    mount_issues=_normal_mount_issues, build_assembly=build_assembly, mesh=mesh_dupont,
    recipe_hash=tape_impact_hash, load_issues=_normal_load_issues)

SHEAR = DupontLayout(
    test=TAPE_SHEAR, method_type=TapeShearMethod, recipe_type=TapeShearRecipe,
    folder=RecipeFolder("tape_shear_recipes", index_kind="tape_shear_recipe_index", method_kind="tape_shear_method",
                        recipe_kind="tape_shear_recipe", method_label="테이프 고속 전단 시험 레시피"),
    geometry_field="dupont_shear", default_spec=default_shear_spec, spec_issues=dupont_shear_geometry.spec_issues,
    check=dupont_shear_geometry.check, mount_issues=dupont_shear_geometry.mount_issues,
    build_assembly=dupont_shear_geometry.build_assembly, mesh=mesh_dupont_shear, recipe_hash=tape_shear_hash,
    load_issues=dupont_shear_case.load_issues)


__all__ = ["NORMAL", "SHEAR", "DupontLayout"]
