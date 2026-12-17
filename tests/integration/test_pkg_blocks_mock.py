"""단계 16 다단 블록 PKG: 프로젝트 JSON 저장·읽기, 컴파일 경고, Mock 경로 모델 생성 → 실행(통합)."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.recipe_compiler import BLOCK_BEND_WARNING, RecipeCompiler
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.curves import BandSpec, CurveSeries
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Block, Layer, PackageSpec
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.files.recipe_io import YamlJsonRecipeReader
from tests.fixtures.make_project import FakeClock, Sleeper, submissions, submit_and_run, truth_curve

RECIPE = "recipes/bending_3point.yaml"
BLOCK_PKG = PackageSpec("pkg_a", 14.0, 4.0, (
    Layer("sub", 0.2, "die"), Layer("top_die", 0.1, "die", block=1), Layer("top_emc", 0.2, "emc", block=1)),
    blocks=(Block("base", 14.0, 4.0), Block("top", 6.0, 2.0, 0, 0.5, 0.5)))


@pytest.fixture
def block_project(tmp_path):
    """3점 굽힘 템플릿(전면·후면, steel 지그) + 블록 PKG + Mock 참값 데이터셋, 평가 예산 4."""
    root = tmp_path / "proj"
    app = build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    ps = app.project_service
    m = pt.create_project(ps, "bending_3point", "demo", "Demo", profile="mock_test", links=app.recipe_links)
    ps.update_package(BLOCK_PKG)
    truth = ParameterSet.of(dict(m.baseline.as_dict(), **{"die.static_e": 1.25e5, "emc.static_e": 2.1e4}))
    for case in m.cases:
        c = truth_curve(app, BLOCK_PKG, case, truth)
        reps = [CurveSeries(c.x, c.y * s, c.x_kind, c.y_kind, c.x_unit, c.y_unit, source_sha256=None,
                            synthetic=True, label=f"r{i + 1:02d}") for i, s in enumerate((0.99, 1.01))]
        ps._register_dataset(case.case_id, reps, BandSpec())
    text = (root / RECIPE).read_text(encoding="utf-8").replace("max_evaluations: 30", "max_evaluations: 4")
    ps.save_recipe(RECIPE, text)
    return root, app


def test_block_package_saved_and_loaded(block_project):
    root, app = block_project
    raw = json.loads((root / "project.json").read_bytes())
    pkg = raw["packages"][0]
    assert [b["name"] for b in pkg["blocks"]] == ["base", "top"]
    assert [la.get("block", 0) for la in pkg["layers"]] == [0, 1, 1]
    assert app.project_service.load().package("pkg_a") == BLOCK_PKG


def test_editor_save_without_blocks_is_rejected(block_project):
    _, app = block_project
    flat = replace(BLOCK_PKG, blocks=(), layers=tuple(replace(la, block=0) for la in BLOCK_PKG.layers))
    with pytest.raises(MatfitError) as e:
        app.project_service.update_package(flat)
    assert e.value.code == ErrorCode.INVALID_INPUT and "블록" in e.value.message
    assert app.project_service.load().package("pkg_a") == BLOCK_PKG     # 데이터 손실 없음


def test_compile_warns_beam_theory_approximation(block_project):
    root, app = block_project
    recipe = YamlJsonRecipeReader(LocalProjectFiles(root)).read(RECIPE)[0]
    catalog = FileProfileCatalog(root)
    comp = RecipeCompiler(app.registry, app.project_service.load(), catalog, LocalProjectFiles(root))
    comp.compile(recipe, catalog.execution("mock_test"), recipe_sha256="0" * 64)
    assert [w.message for w in comp.warnings if w.path == "package.blocks"] == [BLOCK_BEND_WARNING]
    assert all(w.severity == "warning" for w in comp.warnings)


def test_mock_model_only_and_recipe_run(block_project):
    root, app = block_project
    run_id = submit_and_run(app, RECIPE, mode="model_only", case_ids=("bend_a_front", "bend_a_rear"))
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    models = sorted((root / "runs" / run_id / "models").iterdir())
    assert len(models) == 2
    for mdir in models:
        summary = json.loads((mdir / "model_summary.json").read_bytes())
        names = [c["name"] for c in summary["checks"]]
        assert all(c["passed"] for c in summary["checks"]) and "tied_interface" in names
        deck = json.loads((mdir / "deck.json").read_bytes())
        assert [b["name"] for b in deck["geometry"]["blocks"]] == ["base", "top"]
    run_id = submit_and_run(app, RECIPE)
    st = app.run_service.status(run_id)
    assert st.status == RunStatus.SUCCEEDED and st.done_count == 4, st
    assert len(submissions(root, run_id)) == 8                          # 평가 4 × 케이스 2(전면·후면)
