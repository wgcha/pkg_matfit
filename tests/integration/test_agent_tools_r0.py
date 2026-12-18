"""단계 20 A1: 읽기(R0) 에이전트 도구 12개를 Mock 실행으로 호출한다 — 봉투 형태·필수 키·크기 상한·결정성,
결과 요약과 실행 산출물 일치, Lock 확정 대기, 잡 실패 분류, 없는 실행·model_only 실행 오류, 감사 로그."""
from __future__ import annotations

import hashlib
import json

import pytest

from ap_pkg_matfit.agent import TOOLSET_VERSION
from ap_pkg_matfit.agent.audit import AUDIT_REL
from ap_pkg_matfit.agent.registry import MAX_RESULT_BYTES, dumps
from ap_pkg_matfit.agent.spec import AgentSession, Mode, ToolContext
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.digest import sig4
from ap_pkg_matfit.domain.errors import ErrorCode
from ap_pkg_matfit.domain.hashing import canonical_json
from ap_pkg_matfit.infrastructure.solvers.mock import MockOptions
from tests.fixtures.make_project import make_project, submit_and_run

REG = build_toolset()
FAIL_AT = "static_fit.c0002"        # 굽힘 Stage 두 번째 후보의 잡(케이스 2개)에 수치 오류 주입

REQUIRED = {
    "server_info": {"toolset_version", "mode", "max_tier", "tools", "project_folder", "project_root", "session_id",
                    "client"},
    "project_overview": {"project_id", "name", "unit_system", "manifest_hash", "packages", "cases", "cases_more",
                         "tests", "combos", "runs_recent"},
    "registry_list": {"ids"},
    "env_check": {"profile_id", "solver", "ok", "issues"},
    "run_list": {"runs"},
    "run_status": {"run_id", "status", "approval_state", "stage_id", "done_count", "planned_count", "last_seq",
                   "error_code", "updated_utc", "stages"},
    "run_events_digest": {"last_seq", "counts", "failed_jobs", "last_search_shift", "lock_awaiting", "finished"},
    "result_run_digest": {"run_id", "status", "mode", "approval_state", "stages"},
    "result_stage_digest": {"run_id", "stage_id", "test", "status", "gate", "budget", "best", "cases", "cases_more",
                            "convergence", "identifiability", "last_search_shift", "flags"},
    "result_case_digest": {"case", "metrics", "r2", "loss", "failure_match", "time_shift_s", "segments", "flags"},
    "result_compare": {"params", "cases", "flags_only_a", "flags_only_b"},
    "result_diagnose": {"status", "error_code", "job_failures", "gate_reasons", "suggestions"},
}


def _ctx(app, mode: Mode = Mode.READ_ONLY) -> ToolContext:
    return ToolContext(app, AgentSession.start(mode, "pytest", app.clock.now_utc()))


def _ok(ctx, name, args=None):
    env = REG.call(ctx, name, {} if args is None else args)
    assert env["ok"], env.get("error")
    return env


def _audit(root) -> list[dict]:
    p = root / AUDIT_REL
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    """한 프로젝트에 완료 실행 둘(정상·잡 실패 주입)과 model_only 실행 하나."""
    fx = make_project(tmp_path_factory.mktemp("agent"), budgets=(6, 4))
    app = fx.app()
    clean = submit_and_run(app, fx.recipe_path)
    failing_app = fx.app(MockOptions(fail_jobs=((FAIL_AT, ErrorCode.NUMERICAL_FAILURE),)))
    failing = submit_and_run(failing_app, fx.recipe_path)
    model_only = submit_and_run(app, fx.recipe_path, mode="model_only", case_ids=("bend_a_front",))
    return fx, app, clean, failing, model_only


def _calls(run_id: str, other: str):
    return [("server_info", {}), ("project_overview", {}), ("registry_list", {"kind": "optimizer"}),
            ("env_check", {}), ("run_list", {"limit": 5}), ("run_status", {"run_id": run_id}),
            ("run_events_digest", {"run_id": run_id}), ("result_run_digest", {"run_id": run_id}),
            ("result_stage_digest", {"run_id": run_id, "stage_id": "static_fit"}),
            ("result_case_digest", {"run_id": run_id, "stage_id": "impact_fit", "case_id": "impact_a_30",
                                    "curve_points": "16"}),
            ("result_compare", {"run_a": run_id, "stage_a": "static_fit", "run_b": other, "stage_b": "static_fit"}),
            ("result_diagnose", {"run_id": run_id})]


def test_all_tools_envelope_keys_size_and_determinism(done):
    fx, app, clean, failing, _ = done
    ctx = _ctx(app)
    calls = _calls(clean, failing)
    assert {n for n, _ in calls} == {s.name for s in REG.specs() if s.since == "0.1.0"} == set(REQUIRED)   # A1 도구
    for i, (name, args) in enumerate(calls, start=1):
        env = _ok(ctx, name, args)
        assert set(env) == {"ok", "tool", "data", "session_id", "seq", "toolset_version", "warnings"}
        assert (env["tool"], env["seq"], env["toolset_version"], env["warnings"]) == (
            name, 2 * i - 1, TOOLSET_VERSION, [])
        assert env["session_id"] == ctx.session.session_id
        assert REQUIRED[name] <= set(env["data"]), (name, sorted(env["data"]))
        assert len(dumps(env["data"]).encode("utf-8")) <= MAX_RESULT_BYTES
        again = REG.call(ctx, name, args)
        assert again["seq"] == 2 * i and dumps(again["data"]) == dumps(env["data"]), name   # 같은 호출 → 같은 바이트


def test_status_tools_reflect_project_and_runs(done):
    fx, app, clean, failing, model_only = done
    ctx = _ctx(app)
    info = _ok(ctx, "server_info")["data"]
    assert info["tools"] == len(REG) == 42 and info["mode"] == "read_only" and info["max_tier"] == "R0"
    assert info["project_folder"] == fx.root.name and info["client"] == "pytest"
    assert info["project_root"] == str(fx.root)                               # §10.4: 열린 프로젝트 절대 경로
    ov = _ok(ctx, "project_overview")["data"]
    assert ov["manifest_hash"] == app.project_service.manifest_hash()
    assert [c["id"] for c in ov["cases"]] == [c.case_id for c in app.project_service.load().cases]
    assert ov["runs_recent"][0]["run_id"] == model_only and ov["runs_recent"][0]["mode"] == "model_only"
    runs = _ok(ctx, "run_list", {})["data"]["runs"]
    assert [r["run_id"] for r in runs] == [model_only, failing, clean]
    assert _ok(ctx, "run_list", {"limit": 1})["data"]["runs"][0]["run_id"] == model_only
    assert "lhs_search@1" in _ok(ctx, "registry_list", {"kind": "optimizer"})["data"]["ids"]
    env = _ok(ctx, "env_check")["data"]
    assert env["profile_id"] == "mock_test" and env["ok"] is True
    st = _ok(ctx, "run_status", {"run_id": clean})["data"]
    assert st["status"] == "succeeded" and [s["stage_id"] for s in st["stages"]][:2] == ["static_fit", "impact_fit"]
    ev = _ok(ctx, "run_events_digest", {"run_id": clean})["data"]
    assert ev["finished"] is True and ev["lock_awaiting"] is None and ev["failed_jobs"] == []
    tail = _ok(ctx, "run_events_digest", {"run_id": clean, "after_seq": ev["last_seq"]})["data"]
    assert tail["counts"] == {} and tail["last_seq"] == ev["last_seq"]


def test_stage_digest_best_matches_stage_result(done):
    fx, app, clean, _, _ = done
    data = _ok(_ctx(app), "result_stage_digest", {"run_id": clean, "stage_id": "static_fit"})["data"]
    sr = json.loads((fx.root / "runs" / clean / "results/stage1/stage_result.json").read_bytes())
    assert data["status"] == "completed" and data["kind"] == "fit"
    assert data["best"]["candidate"] == sr["best_candidate_id"]
    assert {p["key"]: p["value"] for p in data["best"]["params"]} == {
        k: sig4(v) for k, v in sr["best_parameters"]["values"]}
    assert data["budget"] == {"used": sr["budget_used"], "max": sr["budget_max"]}
    for p in data["best"]["params"]:
        assert p["lo"] < p["hi"] and 0.0 <= p["pos"] <= 1.0 and isinstance(p["at_bound"], bool)
        assert (f"AT_BOUND:{p['key']}" in data["flags"]) is p["at_bound"]
    assert data["flags"] == sorted(data["flags"])
    evs = json.loads((fx.root / "runs" / clean / "results/stage1/evaluations.json").read_bytes())
    n_eval = sum(1 for e in evs if isinstance(e.get("loss"), (int, float)))
    assert data["identifiability"] == {"basis": "lhs_all", "estimate": True, "n": n_eval,   # 고정 상자 LHS 전부
                                       "insufficient": n_eval < 8, "flat_keys": [], "correlated": []}
    run = _ok(_ctx(app), "result_run_digest", {"run_id": clean})["data"]
    row = next(s for s in run["stages"] if s["stage_id"] == "static_fit")
    assert row["best_loss"] == data["best"]["loss"] and row["flags"] == data["flags"]
    val = next(s for s in run["stages"] if s["stage_id"] not in ("static_fit", "impact_fit"))
    assert "NOT_CONVERGED" not in val["flags"]                       # 검증 행은 수렴 판정 대상이 아니다


def test_adaptive_identifiability_uses_first_doe_round_only(tmp_path):
    """adaptive_lhs: 식별성 표본 = 시작 상자의 첫 DOE 라운드(초기값 점 c0001 제외), 뒤(수축) 라운드는 뺀다."""
    from ap_pkg_matfit.plugins.optimizers.adaptive_lhs import split_budget

    fx = make_project(tmp_path, n_cases=1, budgets=(20, 3), optimizer="adaptive_lhs@3")
    app = fx.app()
    run_id = submit_and_run(app, fx.recipe_path)
    data = _ok(_ctx(app), "result_stage_digest", {"run_id": run_id, "stage_id": "static_fit"})["data"]
    ident = data["identifiability"]
    first = split_budget(20)[0]                     # 고정 범위(재중심 없음): 첫 라운드 10개 = c0001(초기값 점)~c0010
    assert (ident["basis"], ident["estimate"], ident["n"], ident["insufficient"]) == (
        "initial_doe", True, first - 1, False)
    assert data["budget"]["used"] > first           # 뒤 라운드 후보가 있어도 표본에 들어가지 않는다
    assert {f.split(":")[0] for f in data["flags"]} & {"FLAT_KEY", "CORRELATED_KEYS"} == set()
    nxt = _ok(_ctx(app), "result_stage_digest", {"run_id": run_id, "stage_id": "impact_fit"})["data"]
    assert nxt["identifiability"]["basis"] == "initial_doe" and nxt["identifiability"]["insufficient"] is True


def test_case_digest_curve_and_compare(done):
    _, app, clean, failing, _ = done
    ctx = _ctx(app)
    args = {"run_id": clean, "stage_id": "impact_fit", "case_id": "impact_a_30"}
    plain = _ok(ctx, "result_case_digest", args)["data"]
    assert "curve" not in plain
    curve = _ok(ctx, "result_case_digest", {**args, "curve_points": "32"})["data"]["curve"]
    assert len(curve["x"]) == len(curve["obs"]) == len(curve["sim"]) == 32 and curve["x"] == sorted(curve["x"])
    same = _ok(ctx, "result_compare", {"run_a": clean, "stage_a": "static_fit", "run_b": clean,
                                       "stage_b": "static_fit"})["data"]
    assert all(p["diff_pct"] == 0.0 for p in same["params"]) and same["flags_only_a"] == same["flags_only_b"] == []


def test_job_failures_are_flagged_and_classified(done):
    _, app, _, failing, _ = done
    ctx = _ctx(app)
    ev = _ok(ctx, "run_events_digest", {"run_id": failing})["data"]
    assert ev["counts"]["JOB_FAILED"] == 2 and all(FAIL_AT in j["job_id"] for j in ev["failed_jobs"])
    assert ev["failed_jobs"][0]["detail"].startswith("NUMERICAL_FAILURE attempt=1")
    sd = _ok(ctx, "result_stage_digest", {"run_id": failing, "stage_id": "static_fit"})["data"]
    assert "JOB_FAILURES:NUMERICAL_FAILURE=2" in sd["flags"]
    other = _ok(ctx, "result_stage_digest", {"run_id": failing, "stage_id": "impact_fit"})["data"]
    assert not any(f.startswith("JOB_FAILURES:") for f in other["flags"])
    dg = _ok(ctx, "result_diagnose", {"run_id": failing})["data"]
    assert [(f["code"], f["n"]) for f in dg["job_failures"]] == [("NUMERICAL_FAILURE", 2)]
    assert FAIL_AT in dg["job_failures"][0]["sample_job"] and "check_model_numerics" in dg["suggestions"]


def test_missing_refs_and_model_only_errors(done):
    _, app, clean, _, model_only = done
    ctx = _ctx(app)
    env = REG.call(ctx, "run_status", {"run_id": "run-nope"})
    assert env["error"]["code"] == "NOT_FOUND" and env["error"]["hint"] == ["run_list"]
    assert env["error"]["issues"][0]["path"] == "run_id"
    env = REG.call(ctx, "result_stage_digest", {"run_id": clean, "stage_id": "nope"})
    assert env["error"]["code"] == "NOT_FOUND" and env["error"]["hint"] == ["result_run_digest"]
    assert env["error"]["issues"][0]["path"] == "stage_id"
    env = REG.call(ctx, "result_case_digest", {"run_id": clean, "stage_id": "static_fit", "case_id": "nope"})
    assert env["error"]["code"] == "NOT_FOUND" and env["error"]["hint"] == ["result_stage_digest"]
    for name, args in (("result_run_digest", {"run_id": model_only}), ("result_diagnose", {"run_id": model_only}),
                       ("result_stage_digest", {"run_id": model_only, "stage_id": "static_fit"})):
        env = REG.call(ctx, name, args)
        assert env["error"]["code"] == "INVALID_STATE" and env["error"]["hint"] == ["run_status"], name
    assert _ok(ctx, "run_status", {"run_id": model_only})["data"]["mode"] == "model_only"
    env = REG.call(ctx, "run_list", {"limit": 0})
    assert env["error"]["code"] == "INVALID_INPUT" and env["error"]["issues"][0]["path"] == "limit"


def test_audit_log_one_line_per_call(done):
    fx, app, clean, _, _ = done
    before = len(_audit(fx.root))
    ctx = _ctx(app)
    calls = [("run_status", {"run_id": clean}), ("run_status", {"run_id": "run-nope"}), ("nope_tool", {}),
             ("run_list", {"limit": 2})]
    for name, args in calls:
        REG.call(ctx, name, args)
    recs = _audit(fx.root)[before:]
    assert len(recs) == len(calls)
    assert [(r["seq"], r["tool"], r["ok"], r["code"], r["run_id"]) for r in recs] == [
        (1, "run_status", True, None, clean), (2, "run_status", False, "NOT_FOUND", "run-nope"),
        (3, "nope_tool", False, "NOT_FOUND", None), (4, "run_list", True, None, None)]
    for r, (_, args) in zip(recs, calls):
        assert r["args_sha256"] == hashlib.sha256(canonical_json(args)).hexdigest() and r["args"] == args
        assert (r["v"], r["session_id"], r["client"], r["mode"], r["toolset_version"], r["time_utc"]) == (
            1, ctx.session.session_id, "pytest", "read_only", TOOLSET_VERSION, app.clock.now_utc())
    assert recs[0]["tier"] == "R0" and recs[2]["tier"] is None


def test_manual_lock_awaiting_is_reported(tmp_path):
    fx = make_project(tmp_path, n_cases=1, budgets=(4, 3), lock_confirmation="manual")
    app = fx.app()
    run_id = app.run_service.submit(RunRequest("recipe", fx.recipe_path))
    assert app.worker.run_once() == run_id
    assert app.run_service.status(run_id).status == RunStatus.AWAITING_LOCK
    ctx = _ctx(app)
    ev = _ok(ctx, "run_events_digest", {"run_id": run_id})["data"]
    assert ev["lock_awaiting"]["stage_id"] == "static_fit" and ev["finished"] is False
    sd = _ok(ctx, "result_stage_digest", {"run_id": run_id, "stage_id": "static_fit"})["data"]
    assert "LOCK_PENDING" in sd["flags"]
    nxt = _ok(ctx, "result_stage_digest", {"run_id": run_id, "stage_id": "impact_fit"})["data"]
    assert nxt["status"] == "not_started" and "LOCK_PENDING" not in nxt["flags"] and nxt["best"] is None
    dg = _ok(ctx, "result_diagnose", {"run_id": run_id})["data"]
    assert dg["status"] == "awaiting_lock" and "confirm_lock" in dg["suggestions"]
