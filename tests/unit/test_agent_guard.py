"""쓰기 가드·비용 승인 입구(단계 20 A2 §9.4·§9.6.5·§9.8·§9.9·§9.10)를 시험용 도구 둘로 확인한다(실제 A2 도구는 P1·P3·P4).

- `fake_write`(R1, H): `guard.write_project` → `set_case_loads`. 기대 해시 일치·불일치(CONFLICT `hash_mismatch` +
  `project_root`, hint project_overview), 형식 오류, 잠금 대기 초과(retryable, hint 없음), **프로젝트 전환**(복사본
  프로젝트: 해시가 같아도 `project_switched`, `project_overview` 뒤 통과; epoch 0은 현재 해시만 비교).
- `fake_submit`(R2, H·A): `guard.hold` → `guard.budget`(예산 잠금·정책·장부·승인) → `run_service.submit` →
  `record_agent_run`. 허용·장부 charge/bind·`agent.json`, 동시 실행(다른 프로젝트 포함), NEEDS_APPROVAL(사용자 설정
  폴더 요청 파일, 같은 인자 같은 ID, PENDING), 승인 통과·`used`·재사용 거부, 거절, 변조, STALE, 다른 프로젝트 승인, 인자
  불일치, FAIL_STOP, 서비스 실패 → release, 장부 쓰기 실패 → INTERNAL·제출 없음, 예산 잠금 대기 초과, 정책 오류·호스트 없음
  → POLICY_INVALID.
- 감사 줄(§9.10), `server_info.budget`, `request_human_action`(프로젝트 없이·세션 상한), 에이전트 실행 기록·입력 경로."""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from types import MappingProxyType

import pytest

from ap_pkg_matfit.agent import guard
from ap_pkg_matfit.agent.audit import AUDIT_REL
from ap_pkg_matfit.agent.spec import AgentSession, Mode, Tier, ToolContext, ToolSpec
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.agent.tools.common import with_approval, with_hash
from ap_pkg_matfit.agent.tools.human import HUMAN_TOOLS
from ap_pkg_matfit.application.agent_approvals import MAX_REQUESTS_PER_SESSION
from ap_pkg_matfit.application.agent_policy import BUDGET_LOCK_REL, ledger_line, charge_record, bind_record
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.files import project_lock as PL
from ap_pkg_matfit.infrastructure.files.project_lock import OsProjectLock
from tests.fixtures.agent_approval import approval_path, decide, make_key
from tests.fixtures.agent_host import SESSION_ID, make_host
from tests.fixtures.make_project import RECIPE_PATH, make_project

H0 = "0" * 64


def _write(ctx, args):
    with guard.write_project(ctx, args) as app:
        app.project_service.set_case_loads(["bend_a_front"], velocity=float(args["velocity"]))
        return guard.result_meta(app)


def _submit(ctx, args):
    app = ctx.app
    with guard.hold(ctx, app, args["expected_manifest_hash"]):
        profile = app.profile_catalog.execution(args.get("profile_id") or "mock_test")
        req = guard.CostRequest("fake_submit", args, profile, int(args["jobs"]), (int(args["jobs"]),))
        with guard.budget(ctx, app, req) as charge:
            if args.get("fail"):
                raise MatfitError(ErrorCode.INVALID_INPUT, "서비스 실패(시험)")
            run_id = app.run_service.submit(RunRequest("recipe", RECIPE_PATH, profile.profile_id))
            charge.bind(run_id)
    guard.record_agent_run(ctx, app, run_id, tool="fake_submit", charge=charge, profile=profile,
                           recipe_path=RECIPE_PATH)
    return {"run_id": run_id, "estimate": charge.cost.estimate(),
            "policy": {"verdict": charge.verdict.verdict, "approval_id": charge.approval_id}, **guard.result_meta(app)}


FAKE_WRITE = ToolSpec("fake_write", "시험 쓰기", "시험용 쓰기 도구", with_hash({"velocity": {"type": "number"}},
                                                                         ["velocity"]),
                      Tier.R1, "0.5.0", _write, MappingProxyType({"CONFLICT": ("project_overview",)}))
FAKE_SUBMIT = ToolSpec("fake_submit", "시험 제출", "시험용 비용 도구",
                       with_approval({"jobs": {"type": "integer", "minimum": 0, "maximum": 100000},
                                      "profile_id": {"type": "string", "maxLength": 80},
                                      "fail": {"type": "boolean", "default": False}}, ["jobs"]),
                       Tier.R2, "0.5.0", _submit, MappingProxyType({"CONFLICT": ("project_overview",)}))


def _registry():
    reg = build_toolset()
    for spec in (FAKE_WRITE, FAKE_SUBMIT, *HUMAN_TOOLS):
        reg.register(spec)
    return reg


REG = _registry()


@pytest.fixture
def world(tmp_path, monkeypatch):
    hf = make_host(tmp_path, monkeypatch)
    fx = make_project(tmp_path / "a")
    app = hf.host.open_project(fx.root)
    return hf, fx, app


def _call(ctx, name, args=None):
    return REG.call(ctx, name, {} if args is None else args)


def _ok(ctx, name, args=None):
    env = _call(ctx, name, args)
    assert env["ok"], env.get("error")
    return env["data"]


def _err(ctx, name, args=None):
    env = _call(ctx, name, args)
    assert not env["ok"], env.get("data")
    return env["error"]


def _audit(root: Path) -> list[dict]:
    p = Path(root).joinpath(*AUDIT_REL.split("/"))
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines()] if p.is_file() else []


class _OsHolder:
    def __init__(self, lock: OsProjectLock, label: str) -> None:
        lock.file.parent.mkdir(parents=True, exist_ok=True)
        self.fd = os.open(lock.file, os.O_RDWR | os.O_CREAT, 0o644)
        assert PL._try_lock(self.fd)
        lock.holder_file.write_text(json.dumps({"pid": 1, "label": label, "since_utc": "x"}), encoding="utf-8")

    def release(self) -> None:
        PL._unlock(self.fd)
        os.close(self.fd)


# ---------------------------------------------------------------- 4단계: 잠금·기대 해시

def test_write_with_expected_hash_and_audit_lines(world):
    hf, fx, app = world
    ctx = hf.ctx(app)
    h0 = _ok(ctx, "project_overview")["manifest_hash"]
    out = _ok(ctx, "fake_write", {"velocity": 150.0, "expected_manifest_hash": h0})
    h1 = out["manifest_hash"]
    assert h1 != h0 and h1 == app.project_service.manifest_hash() and out["project_root"] == str(fx.root.resolve())
    err = _err(ctx, "fake_write", {"velocity": 160.0, "expected_manifest_hash": h0})
    assert err["code"] == "CONFLICT" and err["hint"] == ["project_overview"] and not err["retryable"]
    assert err["detail"] == {"reason": "hash_mismatch", "expected_hash": h0, "current_hash": h1, "path": "project.json",
                             "project_root": str(fx.root.resolve())}
    assert dict(app.project_service.load().case("bend_a_front").load)["velocity"] == 150.0
    bad = _err(ctx, "fake_write", {"velocity": 1.0, "expected_manifest_hash": "ABC"})
    assert bad["code"] == "INVALID_INPUT" and bad["issues"][0]["path"] == "expected_manifest_hash"
    recs = _audit(fx.root)
    start, end = [r for r in recs if r["tool"] == "fake_write"][:2]
    assert (start["phase"], end["phase"], start["seq"]) == ("start", "end", end["seq"])
    assert start["manifest_hash"] == h0 and end["manifest_hash_after"] == h1
    assert start["project_root"] == end["project_root"] == end["project_root_after"] == str(fx.root.resolve())
    assert (end["approval_id"], end["cost"], end["charge_id"], end["created"], end["policy"]) == (None, None, None,
                                                                                                  [], None)
    r0 = [r for r in recs if r["tool"] == "project_overview"][0]
    assert "phase" not in r0 and "created" not in r0 and r0["project_root"] == str(fx.root.resolve())


def test_lock_timeout_is_retryable_without_hint(world, monkeypatch):
    hf, fx, app = world
    monkeypatch.setattr("ap_pkg_matfit.application.project_service.LOCK_TIMEOUT_S", 0.2)
    ctx = hf.ctx(app)
    other = _OsHolder(app.project_lock, "gui")
    try:
        err = _err(ctx, "fake_write", {"velocity": 150.0, "expected_manifest_hash": app.project_service.manifest_hash()})
    finally:
        other.release()
    assert err["code"] == "CONFLICT" and err["retryable"] and err["hint"] == []
    assert err["detail"]["reason"] == "lock_timeout" and err["detail"]["holder"].startswith("gui")
    assert err["detail"]["project_root"] == str(fx.root.resolve())


def test_project_switch_rejects_hash_from_previous_project(world, tmp_path):
    hf, fx, _app = world
    copy = tmp_path / "copy"
    shutil.copytree(fx.root, copy, ignore=shutil.ignore_patterns(".runtime", "agent"))
    other = make_project(tmp_path / "b").root
    ws = hf.workspace()                               # 프로젝트 없이 시작
    ctx = hf.ctx(workspace=ws)
    assert ws.epoch == 0
    ha = _ok(ctx, "project_open", {"path": str(fx.root)})["manifest_hash"]
    assert ws.epoch == 1 and ws.is_issued(ha)
    _ok(ctx, "project_open", {"path": str(fx.root)})  # 같은 폴더 다시 열기: epoch 그대로
    assert ws.epoch == 1
    assert not _call(ctx, "project_open", {"path": str(tmp_path / "none")})["ok"]
    assert ws.epoch == 1 and ws.is_issued(ha)         # 열기 실패: 그대로
    ws.open(copy)                                     # 복사본으로 전환(이 프로젝트의 해시는 아직 받지 않음)
    assert ws.epoch == 2 and not ws.is_issued(ha)
    assert json.loads((copy / "project.json").read_text(encoding="utf-8")) == json.loads(
        (fx.root / "project.json").read_text(encoding="utf-8"))            # 해시가 같다
    err = _err(ctx, "fake_write", {"velocity": 150.0, "expected_manifest_hash": ha})
    assert err["code"] == "CONFLICT" and err["hint"] == ["project_overview"] and not err["retryable"]
    assert err["detail"] == {"reason": "project_switched", "expected_hash": ha, "project_root": str(copy.resolve()),
                             "opened_epoch": "2"}
    hb = _ok(ctx, "project_overview")["manifest_hash"]   # 이 프로젝트를 다시 읽으면 같은 값이라도 통과
    assert hb == ha
    out = _ok(ctx, "fake_write", {"velocity": 150.0, "expected_manifest_hash": hb})
    assert out["project_root"] == str(copy.resolve())
    assert json.loads((fx.root / "project.json").read_text(encoding="utf-8")) != json.loads(
        (copy / "project.json").read_text(encoding="utf-8"))               # A는 그대로
    _ok(ctx, "fake_write", {"velocity": 170.0, "expected_manifest_hash": out["manifest_hash"]})   # 쓰기 결과도 발급
    # 도구로 다른 프로젝트를 열면 그 결과 해시가 발급된다 — 이전 프로젝트 해시는 거부
    hc = _ok(ctx, "project_open", {"path": str(other)})["manifest_hash"]
    assert ws.epoch == 3
    err = _err(ctx, "fake_write", {"velocity": 150.0, "expected_manifest_hash": out["manifest_hash"]})
    assert err["detail"]["reason"] == "project_switched"
    _ok(ctx, "fake_write", {"velocity": 150.0, "expected_manifest_hash": hc})
    failed = _err(ctx, "fake_write", {"velocity": 150.0, "expected_manifest_hash": hc})   # 실패한 호출은 발급 없음
    assert failed["detail"]["reason"] == "hash_mismatch"


def test_epoch_zero_compares_current_hash_only(world):
    hf, fx, app = world
    ctx = hf.ctx(app)                                 # 시작 때 연 프로젝트(matfit mcp --project, tools call)
    h = app.project_service.manifest_hash()           # 이 세션이 발급하지 않은 해시(이전 세션·일지)
    assert ctx.workspace.epoch == 0
    _ok(ctx, "fake_write", {"velocity": 150.0, "expected_manifest_hash": h})


# ---------------------------------------------------------------- 5~7단계: 비용 승인 입구

def _submit_args(app, jobs=10, **kw):
    return {"jobs": jobs, "expected_manifest_hash": app.project_service.manifest_hash(), **kw}


def test_allowed_submit_writes_ledger_agent_run_and_audit(world):
    hf, fx, app = world
    ctx = hf.ctx(app)
    out = _ok(ctx, "fake_submit", _submit_args(app))
    rid = out["run_id"]
    assert out["policy"] == {"verdict": "allowed", "approval_id": None}
    assert out["estimate"] == {"jobs": 10, "job_s": None, "est_wall_s": None, "basis": "no_history"}
    led = hf.ledger()
    assert [r["kind"] for r in led] == ["charge", "bind"] and led[1]["run_id"] == rid
    ch = led[0]
    assert (ch["jobs"], ch["session_id"], ch["tool"], ch["project_root"], ch["profile_id"], ch["approval_id"],
            ch["run_id"]) == (10, SESSION_ID, "fake_submit", str(fx.root.resolve()), "mock_test", None, None)
    rec = json.loads((fx.root / "runs" / rid / "agent.json").read_text(encoding="utf-8"))
    assert rec["created_by"] == f"agent:{SESSION_ID}" and rec["charge_ids"] == [ch["charge_id"]]
    assert guard.require_agent_run(app, rid)["run_id"] == rid
    end = [r for r in _audit(fx.root) if r["tool"] == "fake_submit" and r.get("phase") == "end"][0]
    assert end["run_id"] == rid and end["charge_id"] == ch["charge_id"] and end["cost"] == {"jobs": 10,
                                                                                             "est_wall_s": None}
    assert end["policy"] == {"verdict": "allowed", "reasons": []} and end["created"] == [{"kind": "run", "ref": rid}]
    budget = _ok(ctx, "server_info")["budget"]
    assert (budget["session_jobs"], budget["daily_jobs"], budget["running_agent_runs"]) == (10, 10, 1)
    assert budget["ledger_path"] == str(hf.ledger_path()) and budget["solvers"] == ["mock@1"]
    # 동시 실행 한도(1): 끝나지 않은 에이전트 실행 → CONCURRENT_RUNS(retryable, hint run_wait), 장부 그대로
    err = _err(ctx, "fake_submit", _submit_args(app))
    assert err["code"] == "POLICY_DENIED" and err["retryable"] and err["hint"] == ["run_wait"]
    assert err["detail"]["reason"] == "CONCURRENT_RUNS" and err["detail"]["runs"][0]["run_id"] == rid
    assert len(hf.ledger()) == 2
    app.run_service.cancel(rid)


def test_needs_approval_then_approve_use_once(world):
    hf, fx, app = world
    hf.write_policy({"solvers": {"mock@1": {"session_max_jobs": 5}}, "max_concurrent_runs": 4})
    ctx = hf.ctx(app)
    args = _submit_args(app, rationale="계획대로")
    err = _err(ctx, "fake_submit", args)
    d = err["detail"]
    assert err["code"] == "NEEDS_APPROVAL" and not err["retryable"] and err["hint"] == ["journal_note",
                                                                                     "request_human_action"]
    assert d["reason"] == "BUDGET" and d["reasons"] == ["SESSION_JOBS"] and d["project_root"] == str(fx.root.resolve())
    aid = d["approval_id"]
    assert d["request_path"] == str(approval_path(hf.settings_dir, aid)) and Path(d["request_path"]).is_file()
    assert not (fx.root / "agent" / "approvals").exists()             # 프로젝트 폴더에는 승인 파일 없음
    req = json.loads(Path(d["request_path"]).read_text(encoding="utf-8"))
    assert req["reasons"][0] == {"code": "SESSION_JOBS", "limit": 5, "used": 0, "requested": 10}
    assert req["cost"] == {"jobs": 10, "est_wall_s": None} and req["rationale"] == "계획대로"
    assert req["project_key"] and req["manifest_hash"] == args["expected_manifest_hash"]
    assert hf.ledger() == []                                          # 승인 전에는 charge 없음
    assert _err(ctx, "fake_submit", {**args, "rationale": "다시"})["detail"]["approval_id"] == aid   # 같은 요청
    pend = _err(ctx, "fake_submit", {**args, "approval_id": aid})
    assert pend["code"] == "NEEDS_APPROVAL" and pend["detail"]["reason"] == "PENDING" and \
        pend["detail"]["approval_id"] == aid
    assert hf.files_under("agent/approvals") == [f"{aid}.json"]
    key = make_key(hf.settings_dir)
    decide(hf.settings_dir, aid, key)
    out = _ok(ctx, "fake_submit", {**args, "approval_id": aid})
    assert out["policy"] == {"verdict": "needs_approval", "approval_id": aid}
    used = json.loads(approval_path(hf.settings_dir, aid, ".used").read_text(encoding="utf-8"))
    assert used["run_id"] == out["run_id"] and used["session_id"] == SESSION_ID
    assert hf.ledger()[0]["approval_id"] == aid
    end = [r for r in _audit(fx.root) if r["tool"] == "fake_submit" and r.get("phase") == "end"][-1]
    assert end["approval_id"] == aid and end["policy"] == {"verdict": "allowed", "reasons": ["SESSION_JOBS"]}
    again = _err(ctx, "fake_submit", {**args, "approval_id": aid})
    assert again["code"] == "POLICY_DENIED" and again["detail"]["reason"] == "APPROVAL_USED"
    mism = _err(ctx, "fake_submit", {**args, "jobs": 11, "approval_id": aid})
    assert mism["code"] == "INVALID_INPUT" and mism["detail"]["reason"] == "approval_args_mismatch"
    assert _err(ctx, "fake_submit", {**args, "approval_id": "apr-x"})["code"] == "INVALID_INPUT"
    assert _err(ctx, "fake_submit", {**args, "approval_id": "apr-20261208T090000Z-000000"})["code"] == "NOT_FOUND"


@pytest.mark.parametrize("tamper", [{"args_sha256": "e" * 64}, {"expires_utc": "2027-01-01T00:00:00.000000Z"},
                                    {"sig": "0" * 64}])
def test_tampered_or_rejected_or_stale_approval(world, tamper):
    hf, fx, app = world
    hf.write_policy({"solvers": {"mock@1": {"session_max_jobs": 5}}})
    ctx = hf.ctx(app)
    args = _submit_args(app)
    aid = _err(ctx, "fake_submit", args)["detail"]["approval_id"]
    key = make_key(hf.settings_dir)
    decide(hf.settings_dir, aid, key, tamper=tamper)
    err = _err(ctx, "fake_submit", {**args, "approval_id": aid})
    assert err["code"] == "POLICY_DENIED" and err["detail"]["reason"] == "APPROVAL_INVALID"
    decide(hf.settings_dir, aid, key, verdict="rejected")
    err = _err(ctx, "fake_submit", {**args, "approval_id": aid})
    assert err["code"] == "APPROVAL_DENIED" and err["hint"] == ["request_human_action"]
    decide(hf.settings_dir, aid, key)
    h1 = _ok(ctx, "fake_write", {"velocity": 150.0, "expected_manifest_hash": args["expected_manifest_hash"]})[
        "manifest_hash"]                                                  # 승인 뒤 project.json이 바뀜
    err = _err(ctx, "fake_submit", {**args, "expected_manifest_hash": h1, "approval_id": aid})
    assert err["code"] == "NEEDS_APPROVAL" and err["detail"]["reason"] == "APPROVAL_STALE"
    assert err["detail"]["approval_id"] != aid and hf.ledger() == []


def test_approval_from_other_project(world, tmp_path):
    hf, fx, app = world
    hf.write_policy({"solvers": {"mock@1": {"session_max_jobs": 5}}})
    aid = _err(hf.ctx(app), "fake_submit", _submit_args(app))["detail"]["approval_id"]
    decide(hf.settings_dir, aid, make_key(hf.settings_dir))
    copy = tmp_path / "copy"
    shutil.copytree(fx.root, copy, ignore=shutil.ignore_patterns(".runtime", "agent", "runs"))
    other = hf.host.open_project(copy)
    err = _err(hf.ctx(other), "fake_submit", {**_submit_args(other), "approval_id": aid})
    assert err["code"] == "INVALID_INPUT" and err["detail"] == {"reason": "approval_project_mismatch",
                                                                "project_root": str(fx.root.resolve())}


def test_profile_not_allowed_and_fail_stop_and_other_project_runs(world, monkeypatch):
    hf, fx, app = world
    ctx = hf.ctx(app)
    err = _err(ctx, "fake_submit", {**_submit_args(app), "profile_id": "local_dyna"})
    assert err["code"] == "NEEDS_APPROVAL" and err["detail"]["reasons"] == ["PROFILE_NOT_ALLOWED"]
    other = str(Path(fx.root).parent / "elsewhere")
    lines = []
    for i, rid in enumerate(("run-x1", "run-x2")):
        cid = f"chg-2026120{i}T000000Z-00000{i}"
        lines.append(ledger_line(charge_record(charge_id=cid, time_utc="2026-12-08T08:00:00.000000Z",
                                               session_id="ses-other", client="x", tool="run_submit",
                                               project_root=other, run_id=None,
                                               profile=app.profile_catalog.execution("mock_test"), jobs=1,
                                               approval_id=None)))
        lines.append(ledger_line(bind_record(cid, "2026-12-08T08:00:01.000000Z", rid)))
    hf.ledger_path().parent.mkdir(parents=True, exist_ok=True)
    hf.ledger_path().write_text("\n".join(lines) + "\n", encoding="utf-8")
    states = {"run-x1": "failed", "run-x2": "failed"}
    monkeypatch.setattr(hf.host, "run_states", lambda refs: {(r, i): states[i] for r, i in refs})
    err = _err(ctx, "fake_submit", _submit_args(app))
    assert err["code"] == "NEEDS_APPROVAL" and err["detail"]["reasons"] == ["FAIL_STOP"]
    states["run-x2"] = "running"                     # 다른 프로젝트의 끝나지 않은 에이전트 실행
    err = _err(ctx, "fake_submit", _submit_args(app))
    assert err["detail"]["reason"] == "CONCURRENT_RUNS" and err["detail"]["runs"] == [
        {"project_root": other, "run_id": "run-x2", "status": "running"}]
    states["run-x2"] = None                           # 못 읽는 실행: 셈에서 뺀다
    assert _ok(ctx, "server_info")["budget"]["unknown_runs"] == 1
    _ok(ctx, "fake_submit", _submit_args(app))


def test_service_failure_releases_charge(world):
    hf, fx, app = world
    ctx = hf.ctx(app)
    err = _err(ctx, "fake_submit", _submit_args(app, fail=True))
    assert err["code"] == "INVALID_INPUT" and err["message"] == "서비스 실패(시험)"
    led = hf.ledger()
    assert [r["kind"] for r in led] == ["charge", "release"] and led[1]["charge_id"] == led[0]["charge_id"]
    assert _ok(ctx, "server_info")["budget"]["session_jobs"] == 0
    end = [r for r in _audit(fx.root) if r["tool"] == "fake_submit" and r.get("phase") == "end"][0]
    assert end["charge_id"] == led[0]["charge_id"] and end["ok"] is False


def test_ledger_write_failure_blocks_submit(world):
    hf, fx, app = world
    hf.ledger_path().mkdir(parents=True)              # 장부 자리에 폴더 → 덧붙이기 실패
    err = _err(hf.ctx(app), "fake_submit", _submit_args(app))
    assert err["code"] == "INTERNAL" and "ledger_write_failed" in err["message"]
    assert list(app.run_service.list_runs()) == []


def test_budget_lock_timeout(world, monkeypatch):
    hf, fx, app = world
    monkeypatch.setattr(guard, "P_LOCK_TIMEOUT_S", 0.2)
    other = _OsHolder(OsProjectLock(hf.settings_dir, "x", BUDGET_LOCK_REL), "mcp")
    try:
        err = _err(hf.ctx(app), "fake_submit", _submit_args(app))
    finally:
        other.release()
    assert err["code"] == "CONFLICT" and err["retryable"] and err["hint"] == []
    d = err["detail"]
    assert d["reason"] == "budget_lock_timeout" and d["lock_path"] == BUDGET_LOCK_REL
    assert d["project_root"] == str(fx.root.resolve()) and d["holder"].startswith("mcp")


def test_invalid_policy_or_no_host_blocks_cost_tools_only(world):
    hf, fx, app = world
    hf.write_policy("{oops")
    ctx = hf.ctx(app)
    err = _err(ctx, "fake_submit", _submit_args(app))
    assert err["code"] == "POLICY_DENIED" and err["detail"]["reason"] == "POLICY_INVALID"
    assert err["hint"] == ["request_human_action"]
    assert _ok(ctx, "server_info")["budget"]["error"]
    _ok(ctx, "fake_write", {"velocity": 150.0, "expected_manifest_hash": app.project_service.manifest_hash()})
    bare = ToolContext(app, AgentSession(SESSION_ID, Mode.OPERATE, "pytest"))    # 호스트 없음(A1 형태)
    err = _err(bare, "fake_submit", _submit_args(app))
    assert err["detail"]["reason"] == "POLICY_INVALID"


# ---------------------------------------------------------------- 실행 기록·입력 경로·사람 요청

def test_agent_run_records(world):
    hf, fx, app = world
    with pytest.raises(MatfitError) as e:
        guard.require_agent_run(app, "run-human")
    assert e.value.code == ErrorCode.POLICY_DENIED and dict(e.value.detail)["reason"] == "NOT_AGENT_RUN"
    assert e.value.hint == ("request_human_action",)
    ctx = hf.ctx(app)
    guard.record_agent_run(ctx, app, "run-a", tool="run_continue", charge=None)
    assert guard.add_agent_charge(ctx, app, "run-a", "chg-1")["charge_ids"] == ["chg-1"]
    assert guard.add_agent_charge(ctx, app, "run-a", "chg-1")["charge_ids"] == ["chg-1"]
    assert ctx.call_info is not None and ctx.call_info.created == [{"kind": "run", "ref": "run-a"}]


def test_input_path_hint(world, tmp_path):
    hf, fx, app = world
    ctx = hf.ctx(app)
    f = fx.root / "inputs" / "x.csv"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("x,y\n", encoding="utf-8")
    assert guard.input_path(ctx, app, str(f)) == f.resolve()
    outside = tmp_path / "out.csv"
    outside.write_text("x,y\n", encoding="utf-8")
    with pytest.raises(MatfitError) as e:
        guard.input_path(ctx, app, str(outside))
    assert dict(e.value.detail)["reason"] == "INPUT_DIR" and e.value.hint == ("request_human_action",)
    hf.write_policy({"input_dirs": [str(tmp_path)]})
    assert guard.input_path(ctx, app, str(outside)) == outside.resolve()       # 다시 읽음(재시작 없이)


def test_request_human_action_without_and_with_project(world):
    hf, fx, app = world
    ws = hf.workspace()
    ctx = hf.ctx(workspace=ws, mode=Mode.READ_ONLY)                 # R0: read_only에서도
    out = _ok(ctx, "request_human_action", {"kind": "setup", "summary": "새 프로젝트 폴더를 정해 주세요"})
    assert out["project_root"] is None and out["state"] == "pending"
    p = Path(out["path"])
    assert p.parent == hf.settings_dir / "agent" / "requests" and p.is_file()
    rec = json.loads(p.read_text(encoding="utf-8"))
    assert (rec["kind"], rec["project_key"], rec["case_ids"]) == ("setup", None, [])
    line = _audit(hf.settings_dir)[-1]                              # 프로젝트 없이 → 사용자 설정 폴더 감사
    assert line["tool"] == "request_human_action" and line["project_root"] is None
    assert line["created"] == [{"kind": "request", "ref": out["request_id"]}]
    ctx2 = hf.ctx(app)
    out2 = _ok(ctx2, "request_human_action", {"kind": "replace_data", "summary": "데이터 교체", "case_ids": ["a"],
                                              "run_id": "run-1"})
    assert out2["project_root"] == str(fx.root.resolve())
    assert json.loads(Path(out2["path"]).read_text(encoding="utf-8"))["run_id"] == "run-1"
    assert _err(ctx2, "request_human_action", {"kind": "approve", "summary": "x"})["code"] == "INVALID_INPUT"
    ctx2.session.requests_n = MAX_REQUESTS_PER_SESSION
    err = _err(ctx2, "request_human_action", {"kind": "other", "summary": "x"})
    assert err["code"] == "POLICY_DENIED" and err["detail"]["reason"] == "REQUEST_LIMIT" and \
        err["hint"] == ["journal_note"]


def test_server_info_budget_without_project(world, tmp_path, monkeypatch):
    hf, fx, _app = world
    hf2 = make_host(tmp_path / "h2", monkeypatch, recent=[str(fx.root)])
    data = _ok(hf2.ctx(), "server_info")
    b = data["budget"]
    assert set(b) == {"policy_path", "ledger_path", "approvals_dir", "error", "solvers", "profiles", "input_dirs_n",
                      "project_dirs", "max_concurrent_runs", "running_agent_runs", "unknown_runs", "session_jobs",
                      "daily_jobs", "fail_stop", "ledger_bad_lines"}
    assert b["error"] is None and b["project_dirs"] == [str(fx.root.resolve().parent)]
    assert b["approvals_dir"] == str(hf2.settings_dir / "agent" / "approvals")
    assert data["project_root"] is None
