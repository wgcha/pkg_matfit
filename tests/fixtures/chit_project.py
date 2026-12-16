"""CHIT 통합 시험용 임시 프로젝트: 템플릿 `chit_impact`(대역 시험기) + Mock 응답으로 만든 합성 F–t 데이터셋."""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Mapping

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.evaluations import ModelBuilder
from ap_pkg_matfit.application.package_import import package_mesh_loader
from ap_pkg_matfit.application.ports import SimulationCase
from ap_pkg_matfit.application.rig_recipes import base_card_context, card_context_for
from ap_pkg_matfit.bootstrap import App, AppOverrides, build_app
from ap_pkg_matfit.domain.chit_spec import RigRecipe
from ap_pkg_matfit.domain.curves import BandSpec, CurveSeries
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.solvers.mock import MockOptions, mock_response, payload_curves
from tests.fixtures.make_project import FakeClock, Sleeper
from tests.fixtures.v1_template import add_v1_chit_examples, create_v1_template

RECIPE_PATH = "recipes/chit_impact.yaml"
TRUE_PARAMS: Mapping[str, float] = {"emc.static_e": 2.1e4}
SUMMARY_RIG = Path(__file__).resolve().parents[2] / "docs" / "reference" / "chit_rig_skeleton.k"


@dataclass
class ChitProject:
    root: Path
    recipe_path: str
    clock: FakeClock
    sleeper: Sleeper

    def app(self, mock_options: MockOptions | None = None, profile: str | None = "mock_test") -> App:
        return build_app(self.root, profile, AppOverrides(clock=self.clock, sleep=self.sleeper,
                                                          mock_options=mock_options, launch_worker=False))


def chit_truth_curve(app: App, case: CaseSpec, recipe: RigRecipe, params: ParameterSet) -> CurveSeries:
    """Mock '참값' 곡선: 실행과 같은 ModelBuilder·카드 컨텍스트로 만든다."""
    m = app.project_service.load()
    package = m.package(recipe.package.package_id)
    assert package is not None
    mesh_spec = FileProfileCatalog(app.project_root).mesh("aligned_hexa_v1")
    built = ModelBuilder(app.registry, package, mesh_spec, {recipe.recipe_hash: recipe},
                         package_mesh=package_mesh_loader(app.project_service._files)).build(case)  # noqa: SLF001
    model = app.registry.get("material", "plastic_erosion@1")
    ctx = card_context_for(base_card_context("mock@1", package), recipe)
    sc = SimulationCase("truth", case, built.setup, built.geometry, built.mesh, model.resolve(params), ctx)  # type: ignore[attr-defined]
    return payload_curves(mock_response(sc, recipe), synthetic=True)[built.profile.curve]


def register_truth(app: App, true_params: Mapping[str, float] | None = None) -> None:
    """chit 케이스마다 참값 곡선 ±1% 반복 2개를 데이터셋으로 등록한다."""
    ps = app.project_service
    m = ps.load()
    truth = dict(TRUE_PARAMS if true_params is None else true_params)
    params = m.baseline.merged(ParameterSet.of(truth))
    assert app.rig_recipes is not None
    for case in m.cases:
        if case.test_id != "impact.chit@1":
            continue
        recipe = app.rig_recipes.confirmed(case.test_recipe_id, case.test_recipe_hash)  # type: ignore[arg-type]
        c = chit_truth_curve(app, case, recipe, params)
        reps = [CurveSeries(c.x, c.y * s, c.x_kind, c.y_kind, c.x_unit, c.y_unit, source_sha256=None,
                            synthetic=True, label=f"r{i + 1:02d}") for i, s in enumerate((0.99, 1.01))]
        ps._register_dataset(case.case_id, reps, BandSpec())  # noqa: SLF001 - 시험 보조


def make_chit_project(tmp_path: Path, *, budget: int = 4, datasets: bool = True, v1: bool = False) -> ChitProject:
    """템플릿 `chit_impact`(mock_test) 프로젝트 + 예시 케이스 chit_25·chit_32. 탐색 예산을 `budget`으로 줄인다(기본 4).

    `v1=True`: 단계 18 D3 전 템플릿 모양(옛 레시피 `chit_rear_comp` 확정·연결, 케이스 조건 없음)을 옛 API로 만든다 —
    옛 API 시험용(D3b에서 그 시험들을 조합 API로 바꾸며 지운다)."""
    root = Path(tmp_path) / "chit"
    fx = ChitProject(root, RECIPE_PATH, FakeClock(), Sleeper())
    app = fx.app()
    if v1:
        create_v1_template(app, "chit_impact", "chit_demo", "CHIT demo")
        add_v1_chit_examples(app.project_service)
    else:
        pt.create_project(app.project_service, "chit_impact", "chit_demo", "CHIT demo", profile="mock_test",
                          links=app.recipe_links)
        pt.add_chit_examples(app.project_service, app.recipe_links)   # 템플릿은 케이스를 만들지 않는다(예시 2건을 넣음)
    p = root / RECIPE_PATH
    text = p.read_text(encoding="utf-8").replace("max_evaluations: 24", f"max_evaluations: {budget}")
    p.write_text(text, encoding="utf-8", newline="\n")
    if datasets:
        register_truth(app)
    return fx


def link_summary_rig(app: App, recipe_id: str = "chit_sum") -> RigRecipe:
    """요약본(메쉬 없음) rig으로 rear·compression 레시피를 확정해 chit 케이스에 연결한다."""
    assert app.rigs is not None and app.rig_recipes is not None
    app.rigs.import_rig(SUMMARY_RIG, "chit_summary")
    app.rig_recipes.save_draft(app.rig_recipes.new_draft(recipe_id, "chit_summary", "pkg_pop", "compression", "rear"))
    r = app.rig_recipes.confirm(recipe_id)
    app.project_service.link_rig_recipe(pt.CHIT_CASE_IDS, r.recipe_id, r.recipe_hash)
    return r


def confirm_chit_method(app: App, method_id: str = "pop_rear", load_type: str = "compression",
                        side: str = "rear", packages: tuple[str, ...] = ("pkg_pop",)) -> tuple[str, ...]:
    """대역 시험기로 CHIT 방법(시험 레시피)을 저장하고 적용 PKG 조합을 확정한다(단계 18). 확정 조합 ID들을 돌려준다."""
    assert app.rig_recipes is not None and app.recipe_links is not None
    links = app.recipe_links
    links.save_method("rig", app.rig_recipes.new_method(method_id, pt.CHIT_RIG_ID, load_type, side,
                                                        applies_to=packages))
    res = links.confirm_combos("rig", method_id, list(packages))
    assert all(r.error is None for r in res), [r.error for r in res]
    return tuple(r.combo_id for r in res)


__all__ = ["ChitProject", "make_chit_project", "register_truth", "chit_truth_curve", "link_summary_rig",
           "confirm_chit_method", "RECIPE_PATH", "TRUE_PARAMS", "SUMMARY_RIG", "replace"]


# 시험기 파일 안에 PCB·지그·팁이 함께 있는 경우(시험기 PCB 사용, 남은 시험품 진단 등)를 시험하는 10파트 덱.
# 내장 대역 시험기(v3)는 CHIT 표준 5파트뿐이라, 옛 대역 시험기 v2(이슈 #9 요약본 형상)를 픽스처로 둔다.
FULL_RIG = Path(__file__).resolve().parent / "lsdyna" / "chit_rig_skeleton10.k"
FULL_RIG_ID = "chit_full"


def import_full_rig(app: App) -> str:
    assert app.rigs is not None
    app.rigs.import_rig(FULL_RIG, FULL_RIG_ID)
    return FULL_RIG_ID
