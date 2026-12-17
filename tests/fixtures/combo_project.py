"""방법(시험 레시피)만으로 만든 시험 프로젝트(단계 18 E): 3점 굽힘 방법 `bend_std`(front·rear) + PKG 2개(pkg_a·pkg_b,
emc 두께만 다름) + 대역 시험기(chit_standin). 옛 레시피 API(초안·확정·파생)는 쓰지 않는다.

케이스는 방법 조건으로 만든다(`case_for_condition`): bend_a_front·bend_a_rear(pkg_a). `chit=True`면 CHIT 방법
`chit_rear`(압축·후면, 두 PKG)도 만든다(케이스 없음). 값은 모두 예시 값이다."""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.bend_recipes import BendMethod, BendMethodCondition, BendRecipe
from ap_pkg_matfit.application.project_service import PROJECT_SCHEMA, ProjectManifest
from ap_pkg_matfit.bootstrap import App, AppOverrides, build_app
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.specimens import Specimen
from ap_pkg_matfit.infrastructure.solvers.mock import MockOptions
from tests.fixtures.make_project import BASELINE, FakeClock, Sleeper

RECIPE_PATH = "recipes/combo_bend.yaml"
PKG_A = PackageSpec("pkg_a", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
PKG_B = PackageSpec("pkg_b", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.4, "emc")))
BEND_METHOD = BendMethod(
    method_id="bend_std", test_id="bending.3point@1", jig_profile_id="jig.3pt.std@1", jig_overrides=(),
    mesh_id="aligned_hexa_v1",
    conditions=(BendMethodCondition("front", "front"), BendMethodCondition("rear", "rear")),
    applies_to=("pkg_a", "pkg_b"))
CHIT_METHOD_ID = "chit_rear"
BEND_CASES = (("bend_a_front", "bend_std:front", "pkg_a"), ("bend_a_rear", "bend_std:rear", "pkg_a"))

_RECIPE = """schema_version: 1
id: combo_bend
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
    cases: [bend_a_front, bend_a_rear]
    material_keys: [die.static_e, emc.static_e]
    optimizer:
      id: lhs_search@1
      max_evaluations: 4
    objective: bending_stiffness_v1
    gate: {policy: stop, profile: bending_qualification_v1}
publish:
  approval_mode: manual
  outputs: [html, csv, lsdyna_mat]
  retention_profile: keep_best_and_failed
"""


@dataclass
class ComboProject:
    root: Path
    recipe_path: str
    clock: FakeClock
    sleeper: Sleeper

    def app(self, mock_options: MockOptions | None = None, profile: str | None = "mock_test") -> App:
        return build_app(self.root, profile, AppOverrides(clock=self.clock, sleep=self.sleeper,
                                                          mock_options=mock_options, launch_worker=False))


def make_combo_project(tmp_path: Path, *, cases: bool = True, chit: bool = False, rig: bool = True) -> ComboProject:
    """PKG 2 × 굽힘 방법(front·rear) 프로젝트. `cases`면 pkg_a 조건 케이스 2개, `chit`이면 CHIT 방법도(대역 시험기 필요),
    `rig`이면 대역 시험기를 가져온다."""
    root = Path(tmp_path) / "combo"
    fx = ComboProject(root, RECIPE_PATH, FakeClock(), Sleeper())
    app = fx.app()
    ps = app.project_service
    m0 = ps.init_project("combo_demo", "Combo demo")
    ps.save(ProjectManifest(
        schema_version=PROJECT_SCHEMA, project_id=m0.project_id, name=m0.name, unit_system=U.REQUIRED_UNIT_SYSTEM,
        packages=(PKG_A, PKG_B), specimens=(Specimen("spec_a", "pkg_a"), Specimen("spec_b", "pkg_b")), cases=(),
        baseline=ParameterSet.of(BASELINE), search_bounds=(), default_profile="mock_test", bounds_auto=True,
        enabled_tests=("bending",)))
    ps.save_recipe(RECIPE_PATH, _RECIPE)
    links = app.recipe_links
    assert links is not None
    links.save_method("bend", BEND_METHOD)
    if cases:
        for cid, cond, pkg in BEND_CASES:
            ps.add_case(links.case_for_condition("bend", cond, cid, ps.specimen_for(pkg)), join_stages=False)
    if rig or chit:
        assert app.rigs is not None and app.standin_rig is not None
        app.rigs.import_rig(Path(app.standin_rig), pt.CHIT_RIG_ID)
    if chit:
        rig_svc = app.rig_recipes
        assert rig_svc is not None
        links.save_method("rig", rig_svc.new_method(CHIT_METHOD_ID, pt.CHIT_RIG_ID, "compression", "rear",
                                                    applies_to=("pkg_a", "pkg_b")))
    return fx


def add_chit_method(app: App, method_id: str, side: str, load_type: str = "compression",
                    pkgs: tuple[str, ...] = ("pkg_a", "pkg_b")) -> None:
    """대역 시험기로 CHIT 방법을 하나 더 저장한다(`make_combo_project(chit=True)` 뒤)."""
    rig_svc = app.rig_recipes
    assert rig_svc is not None and app.recipe_links is not None
    app.recipe_links.save_method("rig", rig_svc.new_method(method_id, pt.CHIT_RIG_ID, load_type, side,
                                                           applies_to=pkgs))


def confirm_bend_method(app: App, case_ids: tuple[str, ...] = ("bend_a_front", "bend_a_rear"),
                        packages: tuple[str, ...] = ("pkg_a",), method: BendMethod | None = None) -> BendRecipe:
    """굽힘 방법(기본 `bend_std` front·rear, 적용 PKG `packages`)을 저장하고, 케이스마다 그 방향 조건 × 첫 PKG에
    맞춘 뒤(`assign_case`) 조합을 확정·연결한다(단계 18). 첫 PKG 조합의 확정본을 돌려준다."""
    links = app.recipe_links
    assert links is not None and app.bend_recipes is not None
    m = replace(method or BEND_METHOD, applies_to=packages)
    links.save_method("bend", m)
    project = app.project_service.load()
    for cid in case_ids:
        case = project.case(cid)
        assert case is not None, cid
        links.assign_case(cid, f"{m.method_id}:{case.orientation}", packages[0])
    res = links.confirm_combos("bend", m.method_id, list(packages))
    assert all(r.error is None for r in res), [r.error for r in res]
    return app.bend_recipes.confirmed(res[0].combo_id)


def thicker(app: App, package_id: str, factor: float = 1.5) -> PackageSpec:
    """PKG 두 번째 층을 두껍게 저장한다(형상 변경 → 그 PKG 행만 재확정 필요). 예전 PKG를 돌려준다."""
    ps = app.project_service
    old = ps.load().package(package_id)
    assert old is not None
    la = old.layers[1]
    ps.update_package(replace(old, layers=(old.layers[0], replace(la, thickness_mm=la.thickness_mm * factor))))
    return old


__all__ = ["BEND_CASES", "BEND_METHOD", "CHIT_METHOD_ID", "ComboProject", "PKG_A", "PKG_B", "RECIPE_PATH",
           "add_chit_method", "confirm_bend_method", "make_combo_project", "thicker"]
