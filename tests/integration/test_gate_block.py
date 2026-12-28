from __future__ import annotations

import json

from ap_pkg_matfit.application.events import MessageCode, RunStatus
from tests.fixtures.make_project import make_project, submit_and_run, write_config_profile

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


def test_warn_and_continue_goes_on_with_real_data(tmp_path):
    """실제 시험 데이터(가상 표시 없음)에서 '기준 미달 시'를 '경고만 하고 계속'으로 고르면, 내장 합격 기준처럼 넘길 사유를 따로 적지
    않은 기준에 못 미쳐도 확정값을 넘기고 다음 단계까지 간다. 경고는 승인할 물성까지 따라간다(전에는 이 경우 늘 멈췄다)."""
    fx = make_project(tmp_path, budgets=(8, 6), measured=True)
    recipe = fx.root / fx.recipe_path
    text = recipe.read_text(encoding="utf-8")
    old = "gate: {policy: stop, profile: bending_qualification_v1}"
    assert old in text
    recipe.write_text(text.replace(old, "gate: {policy: continue_with_warning, profile: bending_qualification_v1}"),
                      encoding="utf-8", newline="\n")
    write_config_profile(fx.root, "gates", "bending_qualification_v1",
                         {"required_metrics": ["stiffness"], "max_rel_error_pct": -1.0, "preapproved_warnings": []})
    app = fx.app()
    run_id = submit_and_run(app, fx.recipe_path)
    st = app.run_service.status(run_id)
    assert st.status == RunStatus.COMPLETED_WITH_WARNINGS and st.approval_state == "pending"
    run = fx.root / "runs" / run_id
    gate = json.loads((run / "results/stage1/gate.json").read_bytes())
    assert gate["outcome"] == "continue_with_warning" and gate["lock_allowed"]
    assert {r["code"] for r in gate["reasons"]} == {"METRIC_FAIL"}
    lock = json.loads((run / "results/stage1/locked_material.json").read_bytes())
    assert lock["warnings"] and all(w.startswith("METRIC_FAIL:") for w in lock["warnings"])
    assert list((run / "jobs").glob("impact_fit.*"))                       # 다음 단계가 돌았다
    frozen = json.loads((run / "results/frozen_result.json").read_bytes())
    assert [g["outcome"] for g in frozen["gate_decisions"]] == ["continue_with_warning", "passed"]
