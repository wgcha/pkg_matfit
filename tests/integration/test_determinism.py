from __future__ import annotations

from tests.fixtures.make_project import submit_and_run

FILES = ("results/stage1/stage_result.json", "results/stage1/locked_material.json",
         "results/stage2/stage_result.json", "results/frozen_result.json",
         "results/stage1/evaluations.json", "results/stage1/best_curves.csv",
         "results/validation/rank_summary.json")


def test_rerun_is_byte_identical(project):
    app = project.app()
    a = submit_and_run(app, project.recipe_path)
    b = submit_and_run(app, project.recipe_path)
    assert a != b
    for rel in FILES:
        pa = project.root / "runs" / a / rel
        pb = project.root / "runs" / b / rel
        assert pa.read_bytes() == pb.read_bytes(), rel
