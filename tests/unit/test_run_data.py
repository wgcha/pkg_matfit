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


# ---------------------------------------------------------------- 실행 중 단계 현황(후보 단위 갱신)

def _ce(cid, loss, value, stage="static_fit"):
    return {"candidate_id": cid, "stage_id": stage, "loss": loss, "status": "evaluated",
            "parameters": {"values": [["emc.static_e", value]]}, "job_ids": [f"{stage}.{cid}.bend_a"]}


def _cand(cid, value, stage="static_fit"):
    return {"candidate_id": cid, "stage_id": stage, "parameters": {"values": [["emc.static_e", value]]}}


def _write(path, obj):
    import json
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj), encoding="utf-8")


STAGE = {"stage_id": "static_fit", "kind": "fit", "max_evaluations": 8, "result_dir": "results/stage1",
         "cases": [{"case_id": "bend_a"}, {"case_id": "bend_b"}],
         "search": {"keys": ["emc.static_e"], "lower": [15000.0], "upper": [25000.0], "units": ["MPa"]}}


def test_stage_live_reads_round_in_progress_from_cursor_and_live_file(tmp_path):
    """라운드 진행 중: 반영된 후보 + 케이스가 다 끝난 후보(live 파일) + 해석 중 후보, 현재 탐색 상자, 진행 수."""
    import json

    from ap_pkg_matfit.ui.run_data import stage_live
    rd = tmp_path / "runs" / "r1"
    state = {"optimizer_ref": "adaptive_lhs@3", "seed": 1, "payload_json": json.dumps(
        {"space": {"keys": ["emc.static_e"]}, "box_lower": [30000.0], "box_upper": [60000.0]})}
    _write(rd / "checkpoints" / "000004.json", {
        "stage_id": "static_fit", "phase": "proposed", "cursors": [{
            "stage_id": "static_fit", "budget_used": 2, "optimizer_state": state,
            "evaluations": [_ce("c0001", 0.5, 20000.0), _ce("c0002", 0.2, 45000.0)],
            "batch": [_cand("c0003", 40000.0), _cand("c0004", 52000.0), _cand("c0005", 33000.0)]}]})
    _write(rd / "checkpoints" / "000003.json", {"stage_id": "static_fit", "cursors": [{"stage_id": "static_fit"}]})
    _write(rd / "live" / "static_fit.json", [_ce("c0001", 0.5, 20000.0), _ce("c0003", 0.1, 40000.0)])  # c0001 = 지난 라운드
    (rd / "jobs" / "static_fit.c0004.bend_b" / "attempt-0001").mkdir(parents=True)   # 케이스 하나라도 시작 = 해석 중
    live = stage_live(tmp_path, "r1", STAGE)
    assert [c.candidate_id for c in live.cands] == ["c0001", "c0002", "c0003"]
    assert best_of(live.cands).candidate_id == "c0003"                     # 라운드 끝 전에 수렴·최적 갱신
    assert [c.candidate_id for c in live.pending] == ["c0004"]
    assert live.pending[0].job_ids == ("static_fit.c0004.bend_a", "static_fit.c0004.bend_b")
    assert [(c.candidate_id, c.status) for c in live.queued] == [("c0005", "queued")]   # 잡 폴더 없음 = 칸 기다림(단계 36)
    assert live.box == {"emc.static_e": (30000.0, 60000.0)} and (live.used, live.budget) == (3, 8)
    rows = param_rows(STAGE, best_of(live.cands), live.cands, box=live.box, pending=live.pending)
    r = rows[0]
    assert (r.lower, r.upper, r.box, r.pending) == (15000.0, 60000.0, (30000.0, 60000.0), (52000.0,))
    assert not r.evaluating and not r.at_bound


def test_stage_live_first_evaluation_shows_running_candidate(tmp_path):
    """첫 해석 중(반영된 후보 없음): 파라미터 카드는 해석 중 후보 값을 보여 준다(경계 배지 없음)."""
    from ap_pkg_matfit.ui.run_data import stage_live
    rd = tmp_path / "runs" / "r1"
    _write(rd / "checkpoints" / "000001.json", {"stage_id": "static_fit", "stage_index": 0, "budget_used": 0,
                                                "evaluations": [], "batch": [_cand("c0001", 25000.0)]})  # 예전 형식
    (rd / "jobs" / "static_fit.c0001.bend_a").mkdir(parents=True)
    live = stage_live(tmp_path, "r1", STAGE)
    assert live.cands == [] and [c.candidate_id for c in live.pending] == ["c0001"]
    rows = param_rows(STAGE, best_of(live.cands), live.cands, pending=live.pending)
    assert rows[0].evaluating and rows[0].value == 25000.0 and not rows[0].at_bound


def test_stage_live_finished_and_not_started_stages(tmp_path):
    from ap_pkg_matfit.ui.run_data import stage_live
    rd = tmp_path / "runs" / "r1"
    _write(rd / "checkpoints" / "000009.json", {"stage_id": "impact_fit", "cursors": [{"stage_id": "impact_fit"}]})
    assert stage_live(tmp_path, "r1", STAGE).cands == []                    # 최신 Wave에 없음 = 시작 전
    _write(rd / "results" / "stage1" / "evaluations.json", [_ce("c0001", 0.4, 21000.0)])
    live = stage_live(tmp_path, "r1", STAGE)
    assert [c.candidate_id for c in live.cands] == ["c0001"] and not live.pending and live.used == 1


# ---------------------------------------------------------------- 이슈 88: 모니터 F–t 시작점 정렬

def _half_sine(delay, end, n=2001, amp=1000.0, T=1.5e-4):
    import numpy as np
    t = np.linspace(0.0, end, n)
    s = t - delay
    return t, np.where((s >= 0) & (s <= T), amp * np.sin(np.pi * np.clip(s, 0, T) / T), 0.0)


def test_align_for_display_follows_stage_objective():
    import numpy as np
    from ap_pkg_matfit.ui.run_data import Observation, align_for_display, alignment_note

    ox, oy = _half_sine(0.0, 1.5e-4)
    ob = Observation("c1", "time", "s", "N", ox, oy, oy, oy)
    xy = _half_sine(3e-5, 3e-5 + 2.25e-4)
    stage = {"objective": {"curve": "force_time", "time_align": "onset", "onset_fraction": 0.05}}
    a = align_for_display(stage, ob, xy)
    assert abs(a.shift_s - 3e-5) < 1e-7 and not a.incomplete
    assert np.allclose(a.xy[0], xy[0] - a.shift_s)
    assert "-30.0 μs" in alignment_note("c0001", a)
    # 정렬 안 하는 목적함수(v1)·F–δ: 그대로, 단 잘림 경고는 F–t면 낸다
    v1 = align_for_display({"objective": {"curve": "force_time"}}, ob, _half_sine(3e-5, 1.5e-4))
    assert v1.shift_s is None and v1.incomplete and "펄스 끝 전" in alignment_note("c0001", v1)
    fd = align_for_display({"objective": {"curve": "force_displacement"}}, ob, xy)
    assert fd.xy is xy and fd.shift_s is None and not fd.incomplete
    assert alignment_note(None, a) == "" and align_for_display(None, None, xy).xy is xy


def test_metrics_a_stage_did_not_compare_are_not_failures():
    """파손 전까지만 견준 단계(계약 stage38 §3 끝): 지표 카드의 견주지 않은 지표는 합격·불합격 색이 없고, 값은 단계 결과의 최적 후보 것이다."""
    from ap_pkg_matfit.ui import run_data as rd

    plan = {"stages": [{"stage_id": "static_fit", "kind": "fit", "test_id": "bending.3point@1", "objective": {
        "compare_range": "before_failure", "strength": True, "metrics": [{"name": "stiffness", "weight": 1.0}]}}]}

    def row(cand, metric, error, verdict="pass"):  # noqa: ANN001, ANN202
        return {"stage_id": "static_fit", "candidate_id": cand, "case_id": "a", "metric": metric, "unit": "N", "observed": "10",
                "simulated": "11", "rel_error_pct": str(error), "verdict": verdict}

    rows = [row("c0001", "stiffness", 4.0), row("c0002", "stiffness", 1.0), row("c0002", "max_load", 60.0, "summary"),
            row("c0002", "failure_displacement", 90.0, "summary")]
    got = rd.mark_reference(rd.result_rows(rows, plan, {"static_fit": "c0002"}), plan)
    assert [(r["candidate_id"], r["metric"], bool(r.get("uncompared"))) for r in got] == [
        ("c0002", "stiffness", False), ("c0002", "max_load", True), ("c0002", "failure_displacement", True)]
    cards = {k.metric: k for k in rd.stage_kpis(got, "static_fit", "bending.3point@1")[1]}
    assert cards["stiffness"].compared and cards["stiffness"].error_pct == 1.0
    assert not cards["max_load"].compared and cards["max_load"].level == "neutral"
    assert rd.has_strength(plan) and not rd.has_strength(PLAN) and not rd.has_strength(None)
    # 곡선 전체를 견주는 단계는 그대로다
    full = {"stages": [{**plan["stages"][0], "objective": {"metrics": [{"name": "stiffness"}]}}]}
    assert rd.mark_reference(rd.result_rows(rows, full, {"static_fit": "c0002"}), full) == rows


def test_compare_until_reads_the_candidate_evaluation():
    from ap_pkg_matfit.ui import run_data as rd

    cand = Candidate("c0001", 0.1, {}, (), "evaluated", ({"case_id": "a", "compare_until": 0.42}, {"case_id": "b"}))
    assert (rd.compare_until(cand, "a"), rd.compare_until(cand, "b"), rd.compare_until(cand, "c"), rd.compare_until(None, "a")) == (
        0.42, None, None, None)
