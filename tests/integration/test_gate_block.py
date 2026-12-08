from __future__ import annotations

import json

from ap_pkg_matfit.application.events import MessageCode, RunStatus
from tests.fixtures.make_project import write_config_profile

from tests.fixtures.make_project import submit_and_run

IMPOSSIBLE = {"required_metrics": ["peak_force"], "max_rel_error_pct": -1.0}


def test_stage2_gate_blocks_without_approved_material(project):
    write_config_profile(project.root, "gates", "impact_qualification_v1", IMPOSSIBLE)
    app = project.app()
    run_id = submit_and_run(app, project.recipe_path)
    st = app.run_service.status(run_id)
    assert st.status == RunStatus.GATE_BLOCKED and st.approval_state == "none"
    run = project.root / "runs" / run_id
    gate = json.loads((run / "results/stage2/gate.json").read_bytes())
    assert gate["outcome"] == "stop" and not gate["lock_allowed"]
    assert (run / "results/stage1/locked_material.json").is_file()
    assert not (run / "publish/approved_material.json").exists()
    assert not (run / "publish/material.k").exists()
    assert not (run / "results/validation").exists()  # 후속 검증 건너뜀
    frozen = json.loads((run / "results/frozen_result.json").read_bytes())
    assert [g["outcome"] for g in frozen["gate_decisions"]] == ["passed", "stop"]
    assert [e.message_code for e in app.run_service.events(run_id, 0)
            if e.message_code not in (MessageCode.REPORT_WRITTEN, MessageCode.PUBLISHED)][-1] == MessageCode.RUN_FINISHED


def test_stage1_stop_runs_no_stage2_jobs(project):
    write_config_profile(project.root, "gates", "bending_qualification_v1",
                         {"required_metrics": ["stiffness"], "max_rel_error_pct": -1.0})
    app = project.app()
    run_id = submit_and_run(app, project.recipe_path)
    assert app.run_service.status(run_id).status == RunStatus.GATE_BLOCKED
    run = project.root / "runs" / run_id
    assert not list((run / "jobs").glob("impact_fit.*"))
    assert not (run / "results/stage1/locked_material.json").exists()
    assert not (run / "results/stage2").exists()
    jobs = [e for e in app.run_service.events(run_id, 0) if e.message_code == MessageCode.JOB_STARTED]
    assert jobs and all(e.stage_id == "static_fit" for e in jobs)
