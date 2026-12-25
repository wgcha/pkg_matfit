"""단계 20 A2 정책·승인(§9.8·§9.9, §9.12 `test_agent_policy_approval`, P4): 실제 `run_submit`(전체 도구 묶음, Mock
프로젝트)으로 예산 입구를 지난다. 결정 파일은 시험 도우미(`agent_approval`: 키 + `sign`)가 쓴다(GUI 승인의 대역).

확인: 한도 초과 → NEEDS_APPROVAL + 사용자 설정 폴더 승인 요청(프로젝트 폴더에는 없음)·같은 인자 → 같은 ID·결정 전
PENDING·승인 → 통과 + `used`·다시 쓰면 APPROVAL_USED; 결정 파일 변조(`args_sha256`·`expires_utc`·`sig`) →
APPROVAL_INVALID, rejected → APPROVAL_DENIED, 승인 뒤 project.json 수정 → APPROVAL_STALE(새 요청); 승인 = 평가된
계획(검증 뒤 수정 2026-12-18): 인자가 같아도 레시피 내용·잡 수·실행 프로필이 바뀌면 PLAN_CHANGED, 승인하지 않은 사유가
새로 생기면 REASONS_CHANGED(둘 다 새 요청), 그대로면 통과, 거절 결정의 verdict·승인자·시각·메모 변조 → APPROVAL_INVALID; 허용 안 된 솔버
프로필(기본 정책 = Mock만) → PROFILE_NOT_ALLOWED, `remote_hpc`는 `solvers["lsdyna@1"]`가 있어도 PROFILE_NOT_ALLOWED;
동시 실행 → CONCURRENT_RUNS; 연속 실패 → FAIL_STOP; 다른 프로젝트의 승인 → `approval_project_mismatch`; 프로젝트 두
개가 세션·하루 한도와 동시 실행 수를 함께 씀; 두 프로세스 동시 `run_submit` → 한도를 넘는 쪽 하나만 NEEDS_APPROVAL;
장부 charge 쓰기 실패 → INTERNAL·제출 없음; 서비스 실패 → release."""
from __future__ import annotations

import json
import multiprocessing as mp
import shutil
from pathlib import Path

import pytest

from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.solvers.mock import MockOptions
from tests.fixtures.agent_approval import approval_path, decide, make_key, read_request
from tests.fixtures.agent_host import SESSION_ID
from tests.fixtures.agent_project import agent_world
from tests.fixtures.make_project import RECIPE_PATH, make_project, write_config_profile

CTX = mp.get_context("spawn")
OTHER = "ses-20261208T100000-fedcba"
BUDGETS = (4, 3)


def _settle(app) -> None:
    """자동 종료시간을 미리 맞춰 둔다(첫 제출이 project.json을 바꾸지 않게 — GUI에서 한 번 열어 둔 프로젝트)."""
    ps = app.project_service
    ps.refresh_auto_end_times([c.case_id for c in ps.load().cases])


def _args(w, **kw) -> dict:
    return {"recipe_path": RECIPE_PATH, "expected_manifest_hash": w.hash(), **kw}


def _jobs(w) -> int:
    return int(w.ok("plan_validate", {"recipe_path": RECIPE_PATH})["estimate"]["jobs"])


def _runs(root: Path) -> list[str]:
    d = Path(root) / "runs"
    return sorted(p.name for p in d.glob("run-*")) if d.is_dir() else []


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = agent_world(tmp_path, monkeypatch, n_cases=1, budgets=BUDGETS)
    _settle(w.app)
    return w


# ---------------------------------------------------------------- 승인 흐름

def test_needs_approval_then_approve_once(world):
    w = world
    jobs = _jobs(w)
    w.hf.write_policy({"v": 1, "solvers": {"mock@1": {"session_max_jobs": jobs - 1}}, "max_concurrent_runs": 4})
    args = _args(w, rationale="계획대로 정적 Stage부터")
    err = w.err("run_submit", args)
    d = err["detail"]
    assert err["code"] == "NEEDS_APPROVAL" and err["hint"] == ["journal_note", "request_human_action"]
    assert d["reason"] == "BUDGET" and d["reasons"] == ["SESSION_JOBS"] and d["project_root"] == str(w.root.resolve())
    aid = d["approval_id"]
    assert d["request_path"] == str(approval_path(w.settings_dir, aid)) and Path(d["request_path"]).is_file()
    assert not (w.root / "agent" / "approvals").exists()                 # 프로젝트 폴더에는 승인 파일 없음
    req = read_request(w.settings_dir, aid)
    assert req["tool"] == "run_submit" and req["reasons"][0]["code"] == "SESSION_JOBS"
    assert req["cost"]["jobs"] == jobs and req["project_key"] and req["manifest_hash"] == args["expected_manifest_hash"]
    assert req["rationale"] == "계획대로 정적 Stage부터" and req["args"]["recipe_path"] == RECIPE_PATH
    assert w.hf.ledger() == [] and _runs(w.root) == []
    end = w.end_line("run_submit")
    assert end["approval_id"] == aid and end["code"] == "NEEDS_APPROVAL"
    assert {"kind": "approval_request", "ref": aid} in end["created"]
    assert w.err("run_submit", {**args, "rationale": "다시"})["detail"]["approval_id"] == aid      # 같은 요청
    pend = w.err("run_submit", {**args, "approval_id": aid})
    assert pend["code"] == "NEEDS_APPROVAL" and pend["detail"]["reason"] == "PENDING"
    assert w.hf.files_under("agent/approvals") == [f"{aid}.json"]

    decide(w.settings_dir, aid, make_key(w.settings_dir))
    out = w.ok("run_submit", {**args, "approval_id": aid})
    rid = out["run_id"]
    assert out["policy"] == {"verdict": "needs_approval", "approval_id": aid}
    used = json.loads(approval_path(w.settings_dir, aid, ".used").read_text(encoding="utf-8"))
    assert used["run_id"] == rid and used["session_id"] == SESSION_ID
    charge = [r for r in w.hf.ledger() if r["kind"] == "charge"]
    assert len(charge) == 1 and charge[0]["approval_id"] == aid and w.agent_json(rid)["charge_ids"] == [
        charge[0]["charge_id"]]
    assert w.end_line("run_submit")["policy"] == {"verdict": "allowed", "reasons": ["SESSION_JOBS"]}
    again = w.err("run_submit", {**args, "approval_id": aid})
    assert again["code"] == "POLICY_DENIED" and again["detail"]["reason"] == "APPROVAL_USED"
    other = w.err("run_submit", {**args, "lsdyna_verify": False, "approval_id": aid})
    assert other["code"] == "INVALID_INPUT" and other["detail"]["reason"] == "approval_args_mismatch"
    assert _runs(w.root) == [rid]


@pytest.mark.parametrize("tamper", [{"args_sha256": "e" * 64}, {"expires_utc": "2027-01-01T00:00:00.000000Z"},
                                    {"sig": "0" * 64}])
def test_tampered_rejected_or_stale_approval(world, tamper):
    w = world
    w.hf.write_policy({"v": 1, "solvers": {"mock@1": {"session_max_jobs": 1}}})
    args = _args(w)
    aid = w.err("run_submit", args)["detail"]["approval_id"]
    key = make_key(w.settings_dir)
    decide(w.settings_dir, aid, key, tamper=tamper)
    err = w.err("run_submit", {**args, "approval_id": aid})
    assert err["code"] == "POLICY_DENIED" and err["detail"]["reason"] == "APPROVAL_INVALID"
    decide(w.settings_dir, aid, key, verdict="rejected")
    rej = w.err("run_submit", {**args, "approval_id": aid})
    assert rej["code"] == "APPROVAL_DENIED" and rej["hint"] == ["request_human_action"]
    decide(w.settings_dir, aid, key)
    h1 = w.ok("case_set", {"case_ids": ["bend_a_front"], "velocity_mm_s": 120.0,
                           "expected_manifest_hash": args["expected_manifest_hash"]})["manifest_hash"]
    stale = w.err("run_submit", {**args, "expected_manifest_hash": h1, "approval_id": aid})
    assert stale["code"] == "NEEDS_APPROVAL" and stale["detail"]["reason"] == "APPROVAL_STALE"
    assert stale["detail"]["approval_id"] != aid
    assert w.hf.ledger() == [] and _runs(w.root) == []


@pytest.mark.parametrize("kind", ["expired", "expired_ttl", "stale"])
def test_stale_or_expired_retries_reuse_one_new_request(world, kind):
    """같은 옛 approval_id로 거듭 부르면(만료·STALE) 새 요청은 하나만 생기고 모든 재시도가 같은 새 ID를 받는다(검증 뒤
    수정 2026-12-18). `expired` = 결정만 만료(요청은 아직 — 옛 요청 자신을 새 요청으로 돌려주지 않음), `expired_ttl` =
    시계가 요청 TTL도 넘김, `stale` = 승인 뒤 project.json 수정."""
    w = world
    w.hf.write_policy({"v": 1, "solvers": {"mock@1": {"session_max_jobs": 1}}})
    args = _args(w)
    aid = w.err("run_submit", args)["detail"]["approval_id"]
    key = make_key(w.settings_dir)
    if kind == "expired":
        decide(w.settings_dir, aid, key, expires_utc=read_request(w.settings_dir, aid)["created_utc"])
    else:
        decide(w.settings_dir, aid, key)
    if kind == "expired_ttl":
        w.hf.clock.advance(86400 + 60)
    if kind == "stale":
        h1 = w.ok("case_set", {"case_ids": ["bend_a_front"], "velocity_mm_s": 120.0,
                               "expected_manifest_hash": args["expected_manifest_hash"]})["manifest_hash"]
        args = {**args, "expected_manifest_hash": h1}
    before = set(w.hf.files_under("agent/approvals"))
    reason = "APPROVAL_STALE" if kind == "stale" else "APPROVAL_EXPIRED"
    got = []
    for _ in range(5):
        err = w.err("run_submit", {**args, "approval_id": aid})
        assert err["code"] == "NEEDS_APPROVAL" and err["detail"]["reason"] == reason
        got.append(err["detail"]["approval_id"])
    new = got[0]
    assert new != aid and got == [new] * 5
    assert set(w.hf.files_under("agent/approvals")) - before == {f"{new}.json"}
    assert read_request(w.settings_dir, new)["manifest_hash"] == args["expected_manifest_hash"]
    assert w.hf.ledger() == [] and _runs(w.root) == []


def test_approval_from_other_project_is_refused(world, tmp_path):
    w = world
    w.hf.write_policy({"v": 1, "solvers": {"mock@1": {"session_max_jobs": 1}}})
    aid = w.err("run_submit", _args(w))["detail"]["approval_id"]
    decide(w.settings_dir, aid, make_key(w.settings_dir))
    copy = tmp_path / "copy"
    shutil.copytree(w.root, copy, ignore=shutil.ignore_patterns(".runtime", "agent", "runs"))
    w.ok("project_open", {"path": str(copy)})
    h = w.ok("project_overview")["manifest_hash"]
    err = w.err("run_submit", {"recipe_path": RECIPE_PATH, "expected_manifest_hash": h, "approval_id": aid})
    assert err["code"] == "INVALID_INPUT" and err["detail"] == {"reason": "approval_project_mismatch",
                                                                "project_root": str(w.fx.root.resolve())}
    assert _runs(copy) == [] and w.hf.ledger() == []


# ---------------------------------------------------------------- 승인 = 평가된 계획(검증 뒤 수정 2026-12-18)

STAGE = {"stage_id": "static_fit", "test": "bending.3point@1", "material_keys": "die.static_e, emc.static_e",
         "max_evaluations": 4}
MOCK_ALT = {"solver_ref": "mock@1", "executor": "in_process", "max_parallel_jobs": 2, "job_timeout_s": 60.0,
            "poll_interval_s": 0.1, "max_attempts": 3, "backoff_s": 1.0, "license_wait_s": 10.0,
            "license_max_retries": 3, "lease_s": 60.0, "synthetic_allowed": True}


def _approved_draft(w) -> tuple[str, dict, str, int, str]:
    """에이전트 레시피(`plan_draft`, Mock) → 세션 한도 1 모자라게 → NEEDS_APPROVAL → 사람 승인. (레시피 경로, 인자,
    approval_id, 잡 수, 레시피 SHA-256). 프로젝트에 사람이 둔 두 번째 Mock 프로필 `mock_alt`(같은 솔버)도 있다."""
    write_config_profile(w.root, "execution", "mock_alt", MOCK_ALT)
    d = w.ok("plan_draft", {"recipe_id": "scope", "stages": [STAGE], "expected_manifest_hash": w.hash()})
    rel = d["recipe_path"]
    jobs = int(w.ok("plan_validate", {"recipe_path": rel})["estimate"]["jobs"])
    w.hf.write_policy({"v": 1, "solvers": {"mock@1": {"session_max_jobs": jobs - 1}}, "max_concurrent_runs": 4})
    args = {"recipe_path": rel, "expected_manifest_hash": w.hash()}
    na = w.err("run_submit", args)
    assert na["code"] == "NEEDS_APPROVAL" and na["detail"]["reasons"] == ["SESSION_JOBS"]
    aid = na["detail"]["approval_id"]
    req = read_request(w.settings_dir, aid)
    assert req["scope"]["recipe_sha256"] == d["recipe_sha256"] and req["scope"]["jobs"] == jobs
    assert (req["scope"]["profile_id"], req["scope"]["solver_ref"]) == ("mock_test", "mock@1")
    decide(w.settings_dir, aid, make_key(w.settings_dir))
    return rel, args, aid, jobs, d["recipe_sha256"]


def _redraft(w, sha: str, **kw) -> dict:
    """에이전트가 같은 recipe_id로 레시피를 다시 쓴다(project.json은 그대로)."""
    stage = {**STAGE, **kw.pop("stage", {})}
    out = w.ok("plan_draft", {"recipe_id": "scope", "stages": [stage], "expected_manifest_hash": w.hash(),
                              "expected_recipe_sha256": sha, **kw})
    return out


@pytest.mark.parametrize("change", ["recipe_content", "jobs", "profile", "new_reason"])
def test_approval_is_bound_to_evaluated_plan(world, change):
    """승인 뒤 인자는 그대로 두고 계획을 바꾸면(레시피 내용·잡 수·실행 프로필 = 실제 솔버) 그 승인으로 제출할 수 없다
    (NEEDS_APPROVAL PLAN_CHANGED + 지금 계획의 새 요청), 승인하지 않은 사유가 새로 생겨도(REASONS_CHANGED) 마찬가지."""
    w = world
    rel, args, aid, jobs, sha = _approved_draft(w)
    h = w.hash()
    if change == "recipe_content":                                    # 잡 수·프로필은 같고 내용만 다름
        p = w.root / rel
        p.write_text(p.read_text(encoding="utf-8") + "# 승인 뒤 고침\n", encoding="utf-8", newline="\n")
    elif change == "jobs":
        _redraft(w, sha, stage={"max_evaluations": 300})
    elif change == "profile":                                         # 인자는 그대로, 레시피의 실행 프로필만
        out = _redraft(w, sha, execution_profile="mock_alt")
        assert out["valid"] and out["profile_id"] == "mock_alt"
    else:                                                             # 정책이 바뀌어 하루 한도도 넘음
        w.hf.write_policy({"v": 1, "solvers": {"mock@1": {"session_max_jobs": jobs - 1, "daily_max_jobs": jobs - 1}},
                           "max_concurrent_runs": 4})
    assert w.hash() == h                                              # project.json은 그대로(STALE 아님)
    err = w.err("run_submit", {**args, "approval_id": aid})
    d = err["detail"]
    assert err["code"] == "NEEDS_APPROVAL" and err["hint"] == ["journal_note", "request_human_action"]
    assert d["reason"] == ("REASONS_CHANGED" if change == "new_reason" else "PLAN_CHANGED")
    assert d["previous_approval_id"] == aid and d["approval_id"] != aid
    new = read_request(w.settings_dir, d["approval_id"])
    if change == "jobs":
        assert new["scope"]["jobs"] > jobs and new["scope"]["stage_evaluations"] == [300]
    if change == "profile":
        assert (new["scope"]["profile_id"], new["scope"]["solver_ref"]) == ("mock_alt", "mock@1")
    if change == "new_reason":
        assert d["reasons"] == ["SESSION_JOBS", "DAILY_JOBS"] and new["scope"] == read_request(w.settings_dir,
                                                                                               aid)["scope"]
    assert w.hf.ledger() == [] and _runs(w.root) == []
    assert not approval_path(w.settings_dir, aid, ".used").exists()
    again = w.err("run_submit", {**args, "approval_id": aid})          # 다시 불러도 같은 새 요청(쌓이지 않음)
    assert again["detail"]["approval_id"] == d["approval_id"]
    decide(w.settings_dir, d["approval_id"], make_key(w.settings_dir))  # 사람이 지금 계획을 승인하면 통과
    out = w.ok("run_submit", {**args, "approval_id": d["approval_id"]})
    assert out["policy"]["approval_id"] == d["approval_id"] and _runs(w.root) == [out["run_id"]]


def test_unchanged_plan_uses_approval(world):
    w = world
    rel, args, aid, jobs, sha = _approved_draft(w)
    assert w.ok("plan_validate", {"recipe_path": rel})["recipe_sha256"] == sha
    out = w.ok("run_submit", {**args, "approval_id": aid})
    assert out["policy"] == {"verdict": "needs_approval", "approval_id": aid} and out["estimate"]["jobs"] == jobs
    assert approval_path(w.settings_dir, aid, ".used").is_file() and _runs(w.root) == [out["run_id"]]


def test_mock_budget_approval_cannot_submit_real_solver(tmp_path, monkeypatch):
    """Mock 잡 수 초과로 받은 승인 뒤 에이전트가 같은 recipe_id를 실제 솔버 프로필(`local_dyna`)로 다시 쓰고(project.json
    그대로) 같은 인자 + approval_id로 제출 → PLAN_CHANGED(새 요청 = local_dyna·PROFILE_NOT_ALLOWED), 실행 없음."""
    from ap_pkg_matfit.application.rig_library import LIBRARY_ENV
    from tests.fixtures.agent_project import bend_csvs

    monkeypatch.setenv(LIBRARY_ENV, str(tmp_path / "global_library"))
    parent = tmp_path / "projects"
    parent.mkdir()
    incoming = tmp_path / "incoming"
    csvs = bend_csvs(incoming, tmp_path / "scratch")
    base = {"v": 1, "project_dirs": [str(parent)], "input_dirs": [str(incoming)], "max_concurrent_runs": 4}
    w = agent_world(tmp_path, monkeypatch, project=False, policy=base)
    h = w.ok("project_create", {"parent_dir": str(parent), "project_id": "p1", "template_id": "bending_3point",
                                "profile_id": "mock_test"})["manifest_hash"]
    h = w.ok("combo_confirm", {"kind": "bend", "method_id": "bend_std", "package_ids": ["pkg_a"],
                               "expected_manifest_hash": h})["manifest_hash"]
    for cid in ("bend_a_front", "bend_a_rear"):
        h = w.ok("data_import", {"case_id": cid, "paths": [str(p) for p in csvs[cid]],
                                 "expected_manifest_hash": h})["manifest_hash"]
    d1 = w.ok("plan_draft", {"recipe_id": "p", "stages": [STAGE], "expected_manifest_hash": h})
    rel = d1["recipe_path"]
    jobs = int(w.ok("plan_validate", {"recipe_path": rel})["estimate"]["jobs"])
    w.hf.write_policy({**base, "solvers": {"mock@1": {"session_max_jobs": jobs - 1}}})
    args = {"recipe_path": rel, "expected_manifest_hash": w.hash()}
    aid = w.err("run_submit", args)["detail"]["approval_id"]
    decide(w.settings_dir, aid, make_key(w.settings_dir))
    # 실제 솔버를 등록한 PC(빈 명령이면 계획 검사가 막아 PLAN_CHANGED까지 가지 않는다)
    w.app.profile_catalog.save_machine_execution("local_dyna", {"solver_command": ["lsdyna", "i={input}"]})
    d2 = w.ok("plan_draft", {"recipe_id": "p", "stages": [STAGE], "expected_manifest_hash": w.hash(),
                             "expected_recipe_sha256": d1["recipe_sha256"], "execution_profile": "local_dyna"})
    assert d2["valid"] and d2["profile_id"] == "local_dyna" and w.hash() == args["expected_manifest_hash"]
    err = w.err("run_submit", {**args, "approval_id": aid})
    assert err["code"] == "NEEDS_APPROVAL" and err["detail"]["reason"] == "PLAN_CHANGED"
    assert err["detail"]["reasons"] == ["PROFILE_NOT_ALLOWED"] and err["detail"]["previous_approval_id"] == aid
    new = read_request(w.settings_dir, err["detail"]["approval_id"])
    assert (new["scope"]["profile_id"], new["scope"]["solver_ref"], new["scope"]["executor"]) == (
        "local_dyna", "lsdyna@1", "local_process")
    assert _runs(w.root) == [] and [r for r in w.hf.ledger() if r["kind"] == "charge"] == []


def test_flipped_verdict_is_refused(world):
    """사람이 거절(서명)한 결정 파일의 verdict만 approved로 고치면 APPROVAL_INVALID(판정도 서명 대상)."""
    w = world
    w.hf.write_policy({"v": 1, "solvers": {"mock@1": {"session_max_jobs": 1}}})
    args = _args(w)
    aid = w.err("run_submit", args)["detail"]["approval_id"]
    key = make_key(w.settings_dir)
    for tamper in ({"verdict": "approved"}, {"verdict": "approved", "approver": "someone-else"}):
        decide(w.settings_dir, aid, key, verdict="rejected", tamper=tamper)
        err = w.err("run_submit", {**args, "approval_id": aid})
        assert err["code"] == "POLICY_DENIED" and err["detail"]["reason"] == "APPROVAL_INVALID"
    for tamper in ({"approver": "someone-else"}, {"decided_utc": "2026-12-08T09:30:00.000000Z"}, {"note": "고침"}):
        decide(w.settings_dir, aid, key, tamper=tamper)
        err = w.err("run_submit", {**args, "approval_id": aid})
        assert err["code"] == "POLICY_DENIED" and err["detail"]["reason"] == "APPROVAL_INVALID", tamper
    assert w.hf.ledger() == [] and _runs(w.root) == []


# ---------------------------------------------------------------- 정책 사유

def test_real_solver_profiles_need_approval(world):
    w = world
    mo = {"mode": "model_only", "case_ids": ["bend_a_front"]}
    err = w.err("run_submit", _args(w, profile_id="local_dyna", **mo))       # 기본 정책 = Mock만(D1)
    assert err["code"] == "NEEDS_APPROVAL" and err["detail"]["reasons"] == ["PROFILE_NOT_ALLOWED"]
    assert "executor" not in err["detail"]
    w.hf.write_policy({"v": 1, "solvers": {"mock@1": {}, "lsdyna@1": {}}})
    remote = w.err("run_submit", _args(w, profile_id="remote_hpc", **mo))
    assert remote["code"] == "NEEDS_APPROVAL" and remote["detail"]["reasons"] == ["PROFILE_NOT_ALLOWED"]
    assert remote["detail"]["executor"] == "remote_gateway"
    assert read_request(w.settings_dir, remote["detail"]["approval_id"])["reasons"][0]["requested"] == "remote_hpc"
    w.hf.write_policy({"v": 1, "profiles": {"remote_hpc": {}}})              # 원격은 profiles[<ID>]로만 허용
    ok = w.ok("run_submit", _args(w, profile_id="remote_hpc", **mo))
    assert ok["profile_id"] == "remote_hpc" and ok["policy"]["verdict"] == "allowed"


def test_concurrent_runs_and_fail_stop(world):
    w = world
    rid = w.ok("run_submit", _args(w))["run_id"]
    busy = w.err("run_submit", _args(w))
    assert busy["code"] == "POLICY_DENIED" and busy["retryable"] and busy["hint"] == ["run_wait"]
    assert busy["detail"]["reason"] == "CONCURRENT_RUNS" and busy["detail"]["runs"][0]["run_id"] == rid
    failing = w.fx.app(MockOptions(license_busy_polls=1000))                # 라이선스 재시도 소진 → failed
    assert failing.worker.run_once() == rid and w.app.run_service.status(rid).status == RunStatus.FAILED
    rid2 = w.ok("run_submit", _args(w))["run_id"]
    assert failing.worker.run_once() == rid2 and w.app.run_service.status(rid2).status == RunStatus.FAILED
    stop = w.err("run_submit", _args(w))
    assert stop["code"] == "NEEDS_APPROVAL" and stop["detail"]["reasons"] == ["FAIL_STOP"]
    assert len(_runs(w.root)) == 2


def test_two_projects_share_session_daily_and_concurrency(world, tmp_path):
    w = world
    jobs = _jobs(w)
    w.hf.write_policy({"v": 1, "solvers": {"mock@1": {"session_max_jobs": jobs + 1}}})
    a_app = w.app
    rid_a = w.ok("run_submit", _args(w))["run_id"]
    b = make_project(tmp_path / "b", n_cases=1, budgets=BUDGETS)
    w.ok("project_open", {"path": str(b.root)})
    hb = w.ok("project_overview")["manifest_hash"]
    args_b = {"recipe_path": RECIPE_PATH, "expected_manifest_hash": hb}
    busy = w.err("run_submit", args_b)                                       # A의 끝나지 않은 에이전트 실행
    assert busy["detail"]["reason"] == "CONCURRENT_RUNS"
    assert busy["detail"]["runs"] == [{"project_root": str(w.fx.root.resolve()), "run_id": rid_a, "status": "queued"}]
    assert a_app.worker.run_once() == rid_a
    sess = w.err("run_submit", args_b)                                       # A의 잡이 이 세션 한도에 들어감
    assert sess["code"] == "NEEDS_APPROVAL" and sess["detail"]["reasons"] == ["SESSION_JOBS"]
    w.hf.write_policy({"v": 1, "solvers": {"mock@1": {"session_max_jobs": 2000, "daily_max_jobs": jobs + 1}}})
    day = w.err("run_submit", args_b, session_id=OTHER)                      # 다른 세션도 하루 한도는 함께
    assert day["code"] == "NEEDS_APPROVAL" and day["detail"]["reasons"] == ["DAILY_JOBS"]
    assert _runs(b.root) == []


# ---------------------------------------------------------------- 두 프로세스 · 장부 실패 · 서비스 실패

def _child_submit(settings: str, root: str, session_id: str, start, out) -> None:
    import os

    os.environ["AP_PKG_MATFIT_SETTINGS"] = settings
    from ap_pkg_matfit.agent.spec import AgentSession, Mode, ToolContext
    from ap_pkg_matfit.agent.toolset import build_toolset
    from ap_pkg_matfit.agent.workspace import AgentWorkspace
    from ap_pkg_matfit.bootstrap import AgentProgram, AppOverrides

    host = AgentProgram("mock_test", AppOverrides(launch_worker=False, lock_label="mcp"))
    app = host.open_project(Path(root))
    ctx = ToolContext(session=AgentSession(session_id, Mode.OPERATE, "pytest"), workspace=AgentWorkspace(host, app))
    reg = build_toolset()
    args = {"recipe_path": RECIPE_PATH, "expected_manifest_hash": app.project_service.manifest_hash()}
    start.wait(120)
    env = reg.call(ctx, "run_submit", args)
    err = env.get("error") or {}
    out.put((root, bool(env["ok"]), err.get("code"), (err.get("detail") or {}).get("reasons")))


def test_two_processes_submit_at_once(world, tmp_path):
    w = world
    jobs = _jobs(w)
    w.hf.write_policy({"v": 1, "solvers": {"mock@1": {"daily_max_jobs": jobs}}, "max_concurrent_runs": 4})
    b = make_project(tmp_path / "b", n_cases=1, budgets=BUDGETS)
    _settle(b.app())
    start, out = CTX.Event(), CTX.Queue()
    settings = str(w.settings_dir / "settings.json")
    procs = [CTX.Process(target=_child_submit, args=(settings, str(root), sid, start, out))
             for root, sid in ((w.fx.root, SESSION_ID), (b.root, OTHER))]
    for p in procs:
        p.start()
    try:
        start.set()
        results = sorted(out.get(timeout=120) for _ in procs)
    finally:
        for p in procs:
            p.join(60)
    oks = [r for r in results if r[1]]
    denied = [r for r in results if not r[1]]
    assert len(oks) == 1 and len(denied) == 1, results
    assert denied[0][2] == "NEEDS_APPROVAL" and denied[0][3] == ["DAILY_JOBS"]
    charges = [r for r in w.hf.ledger() if r["kind"] == "charge"]
    assert len(charges) == 1 and charges[0]["jobs"] == jobs
    assert len(_runs(Path(oks[0][0]))) == 1 and _runs(Path(denied[0][0])) == []


def test_ledger_write_failure_blocks_submit(world):
    w = world
    w.hf.ledger_path().mkdir(parents=True)                                  # 장부 자리에 폴더 → 덧붙이기 실패
    err = w.err("run_submit", _args(w))
    assert err["code"] == "INTERNAL" and "ledger_write_failed" in err["message"]
    assert _runs(w.root) == []


def test_service_failure_releases_charge(world, monkeypatch):
    w = world

    def boom(*a, **k):
        raise MatfitError(ErrorCode.INVALID_STATE, "제출 실패(시험)")
    monkeypatch.setattr(w.app.run_service, "submit", boom)
    err = w.err("run_submit", _args(w))
    assert err["code"] == "INVALID_STATE" and err["message"] == "제출 실패(시험)"
    led = w.hf.ledger()
    assert [r["kind"] for r in led] == ["charge", "release"] and led[1]["charge_id"] == led[0]["charge_id"]
    assert w.ok("server_info")["budget"]["session_jobs"] == 0
    assert w.end_line("run_submit")["charge_id"] == led[0]["charge_id"] and _runs(w.root) == []
