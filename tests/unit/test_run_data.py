"""그래픽 화면용 데이터 정리(Qt 비의존): 파이프라인 상태, 수렴, 범위 경계, KPI."""
from __future__ import annotations

from types import SimpleNamespace

from ap_pkg_matfit.ui.run_data import (BLOCKED, DONE, PENDING, RUNNING, Candidate, ParamRow, PipelineTracker,
                                       best_of, best_so_far, env_groups, kpis, param_rows)

PLAN = {"mode": "recipe", "stages": [
    {"stage_id": "static_fit", "kind": "fit", "test_id": "bending.3point@1", "lock_output": "static_properties",
     "search": {"keys": ["emc.static_e"], "lower": [15000.0], "upper": [25000.0], "units": ["MPa"]}},
    {"stage_id": "impact_fit", "kind": "fit", "test_id": "impact.compact@1"},
    {"stage_id": "validation", "kind": "validate", "test_id": "impact.compact@1"}]}


def _ev(code, stage=None, state="running", done=0, planned=None, detail=""):
    return SimpleNamespace(message_code=code, stage_id=stage, state=state, done_count=done, planned_count=planned,
                           detail=detail)


def test_pipeline_nodes_and_progress():
    t = PipelineTracker(PLAN)
    assert [n.key for n in t.nodes] == ["env", "model", "static_fit", "lock:static_fit", "impact_fit", "validation",
                                        "approve"]
    assert t.node("static_fit").subtitle == "굽힘 F–δ" and t.node("impact_fit").subtitle == "충격 F–t"
    t.feed(_ev("RUN_STARTED"))
    t.feed(_ev("STAGE_STARTED", "static_fit", done=0, planned=12))
    t.feed(_ev("JOB_FINISHED", "static_fit", done=8, planned=12))
    assert t.node("env").state == DONE and t.node("model").state == DONE
    n = t.node("static_fit")
    assert n.state == RUNNING and (n.done, n.planned) == (8, 12) and t.node("impact_fit").state == PENDING
    t.feed(_ev("GATE_DECIDED", "static_fit", detail="passed"))
    t.feed(_ev("LOCK_WRITTEN", "static_fit"))
    t.feed(_ev("STAGE_FINISHED", "static_fit", done=12, planned=12))
    assert t.node("static_fit").state == DONE and t.node("lock:static_fit").state == DONE
    t.feed(_ev("STAGE_STARTED", "impact_fit", done=0, planned=8))
    t.feed(_ev("GATE_DECIDED", "impact_fit", detail="stop"))
    t.feed(_ev("RUN_FINISHED", state="gate_blocked"))
    assert t.node("impact_fit").state == BLOCKED and t.node("approve").state == PENDING


def test_succeeded_run_marks_all_done_and_approval_running():
    t = PipelineTracker(PLAN)
    t.feed(_ev("RUN_STARTED"))
    t.feed(_ev("RUN_FINISHED", state="succeeded"))
    assert all(n.state == DONE for n in t.nodes[:-1]) and t.node("approve").state == RUNNING
    t.feed(_ev("PUBLISHED"))                                    # 승인 전 발행 = 검토용 리포트
    assert t.node("approve").state == RUNNING
    t.feed(_ev("APPROVAL_RECORDED", detail="dec-1 manual approved"))
    t.feed(_ev("PUBLISHED"))
    assert t.node("approve").state == DONE


def test_best_so_far_and_param_bounds():
    assert best_so_far([3.0, 1.0, float("nan"), 2.0, 0.5]) == [3.0, 1.0, 1.0, 1.0, 0.5]
    cands = [Candidate("c0001", 0.3, {"emc.static_e": 20000.0}, (), "evaluated"),
             Candidate("c0002", 0.1, {"emc.static_e": 24950.0}, (), "evaluated")]
    best = best_of(cands)
    assert best is not None and best.candidate_id == "c0002"
    rows = param_rows(PLAN["stages"][0], best)
    assert rows[0].unit == "MPa" and rows[0].at_bound                       # 범위 1% 이내
    assert not ParamRow("k", 20000.0, "MPa", 15000.0, 25000.0).at_bound
    assert ParamRow("k", 15050.0, "MPa", 15000.0, 25000.0).at_bound
    assert ParamRow("k", 1.0, "", None, None).fraction is None


def test_kpis_use_best_candidate_and_levels():
    rows = []
    for cand, err in (("c0001", 20.0), ("c0002", 3.0)):
        for m in ("stiffness", "max_load"):
            rows.append({"stage_id": "s", "candidate_id": cand, "case_id": "a", "metric": m, "unit": "N",
                         "observed": "10", "simulated": "10.3", "rel_error_pct": str(err)})
    ks = {k.metric: k for k in kpis(rows)}
    assert ks["stiffness"].error_pct == 3.0 and ks["stiffness"].level == "success"
    assert ks["failure_energy"].level == "neutral"


def test_env_groups_bucket_issues():
    iss = [SimpleNamespace(path="solver_command", severity="error", message="x"),
           SimpleNamespace(path="license_wait_s", severity="error", message="y")]
    g = {k: items for k, _, items in env_groups(iss)}
    assert len(g["solver"]) == 1 and len(g["license"]) == 1 and not g["workdir"]


def test_model_only_run_finishes_without_approval_node():
    """이슈 #34: model_only 계획에는 승인 노드가 없다 → 성공 종료·승인·발행 이벤트가 KeyError 없이 지나가야 한다."""
    t = PipelineTracker({"mode": "model_only", "stages": PLAN["stages"]})
    assert [n.key for n in t.nodes] == ["env", "model"] and t.node("approve") is None
    t.feed(_ev("RUN_STARTED"))
    t.feed(_ev("MODEL_WRITTEN", detail="m1"))
    t.feed(_ev("RUN_FINISHED", state="succeeded"))
    for code in ("REPORT_WRITTEN", "APPROVAL_RECORDED", "PUBLISHED"):
        t.feed(_ev(code, detail="dec-1 manual approved"))
    assert all(n.state == DONE for n in t.nodes)


def test_param_bounds_include_explored_points_outside_plan_box():
    """적응형 탐색이 상자를 옮겨 계획 범위 밖을 탐색했으면 범위 = 계획 ∪ 평가점(경계 배지 오판 방지, stage15)."""
    cands = [Candidate("c0001", 0.3, {"emc.static_e": 20000.0}, (), "evaluated"),
             Candidate("c0002", 0.1, {"emc.static_e": 50000.0}, (), "evaluated"),
             Candidate("c0003", 0.2, {"emc.static_e": 90000.0}, (), "evaluated")]
    rows = param_rows(PLAN["stages"][0], cands[1], cands)
    assert rows[0].upper == 90000.0 and not rows[0].at_bound
    assert param_rows(PLAN["stages"][0], cands[2], cands)[0].at_bound      # 평가한 가장 끝 = 경계
