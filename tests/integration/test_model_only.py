from __future__ import annotations

import json

from ap_pkg_matfit.application.events import MessageCode, RunStatus
from ap_pkg_matfit.domain.errors import ErrorCode
from tests.fixtures.make_project import submissions, submit_and_run, write_config_profile


def test_model_only_writes_models_without_jobs(project):
    app = project.app()
    run_id = submit_and_run(app, project.recipe_path, mode="model_only", case_ids=("bend_a_front", "impact_a_30"))
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    run = project.root / "runs" / run_id
    models = sorted((run / "models").iterdir())
    assert len(models) == 2
    for m in models:
        summary = json.loads((m / "model_summary.json").read_bytes())
        assert summary["model_id"] == m.name and m.name.startswith("m-")
        assert all(c["passed"] for c in summary["checks"])
        assert (m / "deck.json").is_file() and (m / "material.json").is_file()
    assert not (run / "jobs").exists()
    assert submissions(project.root, run_id) == []
    assert app.worker.store.load(run_id).jobs == ()
    codes = [e.message_code for e in app.run_service.events(run_id, 0)]
    assert codes.count(MessageCode.MODEL_WRITTEN) == 2 and MessageCode.JOB_STARTED not in codes


def test_model_only_mesh_failure_fails_run(project):
    # 메쉬 검사를 통과할 수 없는 프로필(종횡비 한도 1) → MESH_INVALID
    write_config_profile(project.root, "meshes", "aligned_hexa_v1", {"max_aspect_ratio": 1.0})
    app = project.app()
    run_id = submit_and_run(app, project.recipe_path, mode="model_only", case_ids=("bend_a_front",))
    st = app.run_service.status(run_id)
    assert st.status == RunStatus.FAILED and st.error_code == ErrorCode.MESH_INVALID
    assert not (project.root / "runs" / run_id / "models").exists()
