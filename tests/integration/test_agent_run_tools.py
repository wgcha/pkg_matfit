"""단계 20 A2 실행 도구(§9.3 실행 행, §9.12 `test_agent_run_tools`, P4). 전체 도구 묶음으로 Mock 프로젝트에서 부른다.

확인: `run_submit` 결과·실행 출처 `agent.json`·장부 charge/bind·감사 끝 줄 `created`, 사전 승인 발행 레시피 →
POLICY_DENIED `HUMAN_ONLY`(실행·장부 없음), 없는 레시피·옛 해시·assist 모드(MODE_TIER); 사람이 제출한 실행의
취소·재개·Lock 확정 → `NOT_AGENT_RUN`; 게이트 passed면 Lock 확정(검토자 `agent:<세션>`), continue_with_warning이면
`GATE_NOT_PASSED`; 다른 에이전트 세션이 만든 실행도 취소·재개(중단 실행, 비용 = 남은 잡, charge 추가); `run_continue`
비용(budget × 케이스 + 다시 도는 뒤 Stage)·`agent.json`·사람 실행을 부모로; 동결 레시피가 사전 승인 발행인 실행의
`run_continue`·`run_resume`·`run_confirm_lock` → `HUMAN_ONLY`(검증 뒤 수정 2026-12-18); `verify_grid`·`verify_submit` 비용(실행 칸
수)·`agent.json`; `result_export` 폴더·파일·`export.json`·번호; 프로젝트를 바꾸면 이전 run_id → NOT_FOUND."""
from __future__ import annotations

import json

import pytest

from ap_pkg_matfit.agent.spec import Mode
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.verify import VerifyStudy, VerifyVariant
from ap_pkg_matfit.infrastructure.solvers.mock import InjectedCrash, MockOptions
from tests.fixtures.agent_host import SESSION_ID
from tests.fixtures.agent_project import agent_world, set_gate
from tests.fixtures.combo_project import confirm_bend_method
from tests.fixtures.make_project import make_project

OTHER = "ses-20261208T100000-fedcba"
BUDGETS = (4, 3)


def _submit(w, session_id: str = SESSION_ID, **kw) -> dict:
    return w.ok("run_submit", {"recipe_path": w.fx.recipe_path, "expected_manifest_hash": w.hash(), **kw},
                session_id=session_id)


def _ledger(w, kind: str) -> list[dict]:
    return [r for r in w.hf.ledger() if r["kind"] == kind]


def _plan_stages(w, run_id: str) -> list[dict]:
    return list(w.app.run_reader.plan(run_id)["stages"])


@pytest.fixture
def world(tmp_path, monkeypatch):
    return agent_world(tmp_path, monkeypatch, n_cases=1, budgets=BUDGETS)


@pytest.fixture
def manual(tmp_path, monkeypatch):
    return agent_world(tmp_path, monkeypatch, n_cases=1, budgets=BUDGETS, lock_confirmation="manual")


# ---------------------------------------------------------------- run_submit · result_export

def test_run_submit_records_agent_run_and_exports(world):
    w = world
    h0 = w.hash()
    out = _submit(w)
    rid = out["run_id"]
    assert out["status"] == "queued" and out["mode"] == "recipe" and out["recipe_path"] == w.fx.recipe_path
    assert out["profile_id"] == "mock_test" and len(out["plan_hash"]) == 64
    stages = _plan_stages(w, rid)
    jobs = sum(st["max_evaluations"] * len(st["cases"]) if st["kind"] == "fit" else len(st["cases"]) for st in stages)
    assert out["estimate"]["jobs"] == jobs and out["policy"] == {"verdict": "allowed", "approval_id": None}
    assert out["flags_error"] is None and isinstance(out["flags"], list)
    assert out["project_root"] == str(w.root.resolve()) and out["manifest_hash"] == w.hash()
    assert set(out["end_times_refreshed"]) <= {"bend_a_front", "impact_a_30", "drop_a", "drop_b"}
    rec = w.agent_json(rid)
    assert rec["created_by"] == f"agent:{SESSION_ID}" and rec["tool"] == "run_submit"
    assert rec["recipe_path"] == w.fx.recipe_path and rec["profile_id"] == "mock_test"
    charges = _ledger(w, "charge")
    assert [c["charge_id"] for c in charges] == rec["charge_ids"] and charges[0]["jobs"] == jobs
    assert [(b["charge_id"], b["run_id"]) for b in _ledger(w, "bind")] == [(charges[0]["charge_id"], rid)]
    end = w.end_line("run_submit")
    assert {"kind": "run", "ref": rid} in end["created"] and end["run_id"] == rid
    start = [r for r in w.audit() if r["tool"] == "run_submit" and r.get("phase") == "start"][-1]
    assert start["seq"] == end["seq"]
    assert h0 != out["manifest_hash"] or not out["end_times_refreshed"]

    # 끝나기 전 내보내기 → INVALID_STATE, 없는 실행 → NOT_FOUND
    assert w.err("result_export", {"run_id": rid})["code"] == "INVALID_STATE"
    assert w.err("result_export", {"run_id": "run-20261208T000000Z-000000"})["code"] == "NOT_FOUND"
    assert w.run_once() == rid
    assert w.app.run_service.status(rid).status == RunStatus.SUCCEEDED
    wait = w.ok("run_wait", {"run_id": rid, "timeout_s": 0})
    assert wait["finished"] is True

    before = (w.root / "project.json").read_bytes()
    ex = w.ok("result_export", {"run_id": rid}, mode=Mode.ASSIST)               # R1: assist부터
    assert ex["export_dir"] == f"runs/{rid}/exports/0001" and ex["created_by"] == f"agent:{SESSION_ID}"
    names = [f["path"] for f in ex["files"]]
    assert names[0] == "report.html" and "curves/bend_a_front.csv" in names and "material.k" not in names
    d = w.root / ex["export_dir"]
    meta = json.loads((d / "export.json").read_text(encoding="utf-8"))
    assert meta["run_id"] == rid and meta["created_by"] == f"agent:{SESSION_ID}"
    assert [f["path"] for f in meta["files"]] == names
    assert all((d / f["path"]).stat().st_size == f["bytes"] for f in ex["files"])
    assert (d / "report.html").read_bytes() == (w.run_dir(rid) / "publish" / "report.html").read_bytes()
    head = (d / "curves" / "bend_a_front.csv").read_text(encoding="utf-8").splitlines()
    assert head[0] == "stage_id,candidate_id,series,x,y,x_unit,y_unit"
    assert {ln.split(",")[2] for ln in head[1:]} == {"obs", "sim"}
    assert (w.root / "project.json").read_bytes() == before
    assert {"kind": "export", "ref": ex["export_dir"]} in w.end_line("result_export")["created"]
    two = w.ok("result_export", {"run_id": rid, "curves": False})
    assert two["export_dir"] == f"runs/{rid}/exports/0002" and not any("curves/" in f["path"] for f in two["files"])
    bad = w.err("result_export", {"run_id": rid, "case_ids": ["nope"]})
    assert bad["code"] == "NOT_FOUND" and bad["issues"][0]["path"] == "case_ids.0"
    assert not (w.root / f"runs/{rid}/exports/0003").exists()


def test_run_submit_refusals(world):
    w = world
    h = w.hash()
    missing = w.err("run_submit", {"recipe_path": "recipes/nope.yaml", "expected_manifest_hash": h})
    assert missing["code"] == "NOT_FOUND" and missing["hint"] == ["plan_draft"]
    stale = w.err("run_submit", {"recipe_path": w.fx.recipe_path, "expected_manifest_hash": "0" * 64})
    assert stale["code"] == "CONFLICT" and stale["detail"]["reason"] == "hash_mismatch"
    tier = w.err("run_submit", {"recipe_path": w.fx.recipe_path, "expected_manifest_hash": h}, mode=Mode.ASSIST)
    assert tier["code"] == "POLICY_DENIED" and tier["detail"]["reason"] == "MODE_TIER"
    # 사전 승인 발행 레시피(사람이 바꾼 것) → HUMAN_ONLY, 실행·장부 없음
    p = w.root / w.fx.recipe_path
    p.write_text(p.read_text(encoding="utf-8").replace("approval_mode: manual", "approval_mode: preauthorized"),
                 encoding="utf-8", newline="\n")
    pre = w.err("run_submit", {"recipe_path": w.fx.recipe_path, "expected_manifest_hash": h})
    assert pre["code"] == "POLICY_DENIED" and pre["detail"]["reason"] == "HUMAN_ONLY"
    assert pre["hint"] == ["request_human_action"] and pre["detail"]["path"] == w.fx.recipe_path
    assert w.hf.ledger() == [] and not any((w.root / "runs").glob("run-*"))


# ---------------------------------------------------------------- 사람 실행 · Lock 확정

def test_human_run_cannot_be_cancelled_resumed_or_lock_confirmed(manual):
    w = manual
    rid = w.app.run_service.submit(RunRequest("recipe", w.fx.recipe_path))
    assert w.run_once() == rid and w.app.run_service.status(rid).status == RunStatus.AWAITING_LOCK
    for name, args in (("run_confirm_lock", {"run_id": rid, "stage_id": "static_fit"}),
                       ("run_cancel", {"run_id": rid}), ("run_resume", {"run_id": rid})):
        err = w.err(name, args)
        assert err["code"] == "POLICY_DENIED" and err["detail"]["reason"] == "NOT_AGENT_RUN", name
        assert err["hint"] == ["request_human_action"]
    assert w.app.run_service.status(rid).status == RunStatus.AWAITING_LOCK
    assert not (w.run_dir(rid) / "locks").exists() or not any((w.run_dir(rid) / "locks").iterdir())
    assert w.hf.ledger() == []


def test_agent_confirms_passed_lock(manual):
    w = manual
    rid = _submit(w)["run_id"]
    assert w.run_once() == rid and w.app.run_service.status(rid).status == RunStatus.AWAITING_LOCK
    nf = w.err("run_confirm_lock", {"run_id": rid, "stage_id": "nope"})
    assert nf["code"] == "NOT_FOUND" and nf["issues"][0]["path"] == "stage_id"
    out = w.ok("run_confirm_lock", {"run_id": rid, "stage_id": "static_fit", "note": "게이트 통과 확인"})
    assert out["status"] == "queued" and out["reviewer"] == f"agent:{SESSION_ID}"
    conf = json.loads((w.run_dir(rid) / "locks/static_fit.confirmed.json").read_text(encoding="utf-8"))
    assert conf["reviewer"] == f"agent:{SESSION_ID}" and conf["note"] == "게이트 통과 확인"
    assert {"kind": "lock_confirmation", "ref": f"{rid}/static_fit"} in w.end_line("run_confirm_lock")["created"]
    assert w.run_once() == rid and w.app.run_service.status(rid).status == RunStatus.SUCCEEDED
    again = w.err("run_confirm_lock", {"run_id": rid, "stage_id": "static_fit"})
    assert again["code"] == "INVALID_STATE" and again["hint"] == ["run_status"]


def test_gate_warning_lock_is_human_only(manual):
    w = manual
    set_gate(w.fx, "continue_with_warning")
    out = _submit(w)
    rid = out["run_id"]
    assert "NONDEFAULT_GATE" in out["flags"]
    assert w.run_once() == rid and w.app.run_service.status(rid).status == RunStatus.AWAITING_LOCK
    err = w.err("run_confirm_lock", {"run_id": rid, "stage_id": "static_fit"})
    assert err["code"] == "POLICY_DENIED" and err["detail"]["reason"] == "GATE_NOT_PASSED"
    assert err["detail"]["outcome"] == "continue_with_warning" and err["detail"]["stage_id"] == "static_fit"
    assert err["hint"] == ["request_human_action"]
    assert w.app.run_service.status(rid).status == RunStatus.AWAITING_LOCK
    assert not (w.run_dir(rid) / "locks/static_fit.confirmed.json").exists()
    # 사람이 확정하면 그대로 진행(도구 결과와 무관)
    w.app.run_service.confirm_lock(rid, "static_fit", "kim")
    assert w.app.run_service.status(rid).status == RunStatus.QUEUED


# ---------------------------------------------------------------- 취소 · 재개(다른 세션)

def test_other_agent_session_can_cancel_and_resume(world):
    w = world
    rid = _submit(w)["run_id"]
    out = w.ok("run_cancel", {"run_id": rid}, session_id=OTHER)
    assert out["status"] == "cancelled" and out["cancel_requested"] is False
    done = w.err("run_cancel", {"run_id": rid})
    assert done["code"] == "INVALID_STATE" and done["hint"] == ["run_status"]
    no = w.err("run_resume", {"run_id": rid}, session_id=OTHER)           # 취소된 최적화 실행은 재개 대상 아님
    assert no["code"] == "INVALID_STATE" and len(_ledger(w, "charge")) == 1

    # 중단 실행(작업자 충돌) → 다른 세션이 재개: 비용 = 남은 잡, charge 추가
    sub2 = w.ok("run_submit", {"recipe_path": w.fx.recipe_path, "expected_manifest_hash": w.hash()})
    rid2 = sub2["run_id"]
    crash = w.fx.app(MockOptions(crash_after_jobs=2))
    with pytest.raises(InjectedCrash):
        crash.worker.run_once()
    s = w.app.run_reader.summary(rid2)
    assert s.status == RunStatus.INTERRUPTED
    # 계획 잡 − 끝난 잡(요약에 계획 잡 수가 아직 없으면 동결 계획으로 센 값 = 제출 때 잡 수)
    remaining = int(s.planned_count or sub2["estimate"]["jobs"]) - int(s.done_count or 0)
    res = w.ok("run_resume", {"run_id": rid2}, session_id=OTHER)
    assert res["status"] == "queued" and res["estimate"]["jobs"] == remaining
    assert res["policy"] == {"verdict": "allowed", "approval_id": None}
    rec = w.agent_json(rid2)
    charges = _ledger(w, "charge")
    assert len(rec["charge_ids"]) == 2 and rec["charge_ids"][1] == charges[-1]["charge_id"]
    assert charges[-1]["run_id"] == rid2 and charges[-1]["session_id"] == OTHER and charges[-1]["tool"] == "run_resume"
    assert rec["created_by"] == f"agent:{SESSION_ID}"                    # 출처는 처음 만든 세션 그대로
    assert w.run_once() == rid2 and w.app.run_service.status(rid2).status == RunStatus.SUCCEEDED
    assert w.err("run_resume", {"run_id": rid2})["code"] == "INVALID_STATE"


# ---------------------------------------------------------------- run_continue

def test_run_continue_from_human_run_costs_and_records(world):
    w = world
    parent = w.app.run_service.submit(RunRequest("recipe", w.fx.recipe_path))
    assert w.run_once() == parent
    pv = w.ok("run_continue_preview", {"run_id": parent, "stage_id": "static_fit", "budget": 5})
    stages = _plan_stages(w, parent)
    target = next(st for st in stages if st["stage_id"] == "static_fit")
    later = [st for st in stages if st["wave"] > target["wave"]]
    jobs = 5 * len(target["cases"]) + sum(
        st["max_evaluations"] * len(st["cases"]) if st["kind"] == "fit" else len(st["cases"]) for st in later)
    assert pv["parent_run_id"] == parent and pv["budget"] == 5 and pv["estimate"]["jobs"] == jobs
    assert pv["policy"]["verdict"] == "allowed" and pv["keys"] and pv["profile_id"] == "mock_test"
    assert {k["status"] for k in pv["keys"]} <= {"edge", "inside", "limit"}
    assert w.hf.ledger() == []                                          # 미리보기는 장부를 쓰지 않는다
    out = w.ok("run_continue", {"run_id": parent, "stage_id": "static_fit", "budget": 5,
                                "expected_manifest_hash": w.hash()})
    new = out["run_id"]
    assert new != parent and out["parent_run_id"] == parent and out["estimate"]["jobs"] == jobs
    rec = w.agent_json(new)
    assert rec["tool"] == "run_continue" and rec["recipe_path"] == w.fx.recipe_path
    assert w.agent_json(parent) is None                                 # 부모(사람 실행)는 그대로
    assert _ledger(w, "charge")[0]["jobs"] == jobs
    assert [b["run_id"] for b in _ledger(w, "bind")] == [new]
    assert w.run_once() == new
    # 한도를 넘으면 NEEDS_APPROVAL(승인 요청 파일), 실행 없음
    w.hf.write_policy({"v": 1, "solvers": {"mock@1": {"session_max_jobs": jobs + 1}}})
    na = w.err("run_continue", {"run_id": parent, "stage_id": "static_fit", "budget": 5,
                                "expected_manifest_hash": w.hash()})
    assert na["code"] == "NEEDS_APPROVAL" and na["detail"]["reasons"] == ["SESSION_JOBS"]
    assert na["hint"] == ["journal_note", "request_human_action"]
    assert w.hf.files_under("agent/approvals") == [f"{na['detail']['approval_id']}.json"]
    assert len(_ledger(w, "charge")) == 1


# ---------------------------------------------------------------- 사전 승인 발행 실행(검증 뒤 수정 2026-12-18)

def _preauthorize(w) -> None:
    """사람이 레시피 발행을 사전 승인(preauthorized)으로 바꾼다(정책 = 경고 허용) — worker `after_run`이 사람 없이 승인한다."""
    from tests.fixtures.approval_helpers import make_preauthorized

    make_preauthorized(w.fx, allow_warnings=True)


def test_run_continue_of_preauthorized_run_is_human_only(world):
    """사람이 제출한 사전 승인 발행 실행을 부모로 run_continue → POLICY_DENIED HUMAN_ONLY(장부·실행 없음). 막지 않으면
    새 실행이 동결 레시피의 publish를 이어받아 worker가 사람 없이 승인·material.k를 발행한다."""
    w = world
    _preauthorize(w)
    assert w.err("run_submit", {"recipe_path": w.fx.recipe_path,
                                "expected_manifest_hash": w.hash()})["detail"]["reason"] == "HUMAN_ONLY"
    parent = w.app.run_service.submit(RunRequest("recipe", w.fx.recipe_path))
    assert w.run_once() == parent
    before = sorted(p.name for p in (w.root / "runs").glob("run-*"))
    err = w.err("run_continue", {"run_id": parent, "stage_id": "static_fit", "budget": 2,
                                 "expected_manifest_hash": w.hash()})
    assert err["code"] == "POLICY_DENIED" and err["hint"] == ["request_human_action"]
    assert err["detail"] == {"reason": "HUMAN_ONLY", "run_id": parent, "project_root": str(w.root.resolve())}
    assert sorted(p.name for p in (w.root / "runs").glob("run-*")) == before and w.hf.ledger() == []
    assert w.run_once() is None


def test_run_resume_of_preauthorized_run_is_human_only(world):
    """동결 레시피가 사전 승인 발행인 에이전트 실행(예: 이 수정 전 run_continue로 생긴 것)이 중단되면 run_resume도
    HUMAN_ONLY(장부 없음, 실행은 중단 그대로)."""
    w = world
    _preauthorize(w)
    rid = w.app.run_service.submit(RunRequest("recipe", w.fx.recipe_path))
    (w.run_dir(rid) / "agent.json").write_text(json.dumps({"v": 1, "run_id": rid, "created_by": f"agent:{OTHER}",
                                                           "session_id": OTHER, "tool": "run_continue",
                                                           "charge_ids": []}), encoding="utf-8")
    crash = w.fx.app(MockOptions(crash_after_jobs=1))
    with pytest.raises(InjectedCrash):
        crash.worker.run_once()
    assert w.app.run_service.status(rid).status == RunStatus.INTERRUPTED
    err = w.err("run_resume", {"run_id": rid})
    assert err["code"] == "POLICY_DENIED" and err["hint"] == ["request_human_action"]
    assert err["detail"] == {"reason": "HUMAN_ONLY", "run_id": rid, "project_root": str(w.root.resolve())}
    assert w.app.run_service.status(rid).status == RunStatus.INTERRUPTED and w.hf.ledger() == []


def test_lock_confirm_of_preauthorized_run_is_human_only(manual):
    """같은 규칙: 사전 승인 발행 동결 계획의 에이전트 실행은 Lock 확정(→ 끝까지 진행 → 자동 발행)도 HUMAN_ONLY."""
    w = manual
    _preauthorize(w)
    rid = w.app.run_service.submit(RunRequest("recipe", w.fx.recipe_path))
    (w.run_dir(rid) / "agent.json").write_text(json.dumps({"v": 1, "run_id": rid, "created_by": f"agent:{OTHER}",
                                                           "charge_ids": []}), encoding="utf-8")
    assert w.run_once() == rid and w.app.run_service.status(rid).status == RunStatus.AWAITING_LOCK
    err = w.err("run_confirm_lock", {"run_id": rid, "stage_id": "static_fit"})
    assert err["code"] == "POLICY_DENIED" and err["detail"]["reason"] == "HUMAN_ONLY"
    assert w.app.run_service.status(rid).status == RunStatus.AWAITING_LOCK


# ---------------------------------------------------------------- 가상검증

def test_verify_grid_and_submit(world):
    w = world
    confirm_bend_method(w.app)
    vs = w.app.verify
    vs.save_study(VerifyStudy((VerifyVariant("v1", "기본", "pkg_a"),), ("bend_a_front", "bend_a_rear")))
    pv = w.ok("verify_grid")
    assert pv["runnable"] == 2 and pv["excluded"] == 0 and pv["estimate"]["jobs"] == 2
    assert pv["policy"]["verdict"] == "allowed" and pv["cases"] == ["bend_a_front", "bend_a_rear"]
    out = w.ok("verify_submit", {"expected_manifest_hash": w.hash()})
    rid = out["run_id"]
    assert out["runnable"] == 2 and out["estimate"]["jobs"] == 2 and out["profile_id"] == "mock_test"
    rec = w.agent_json(rid)
    assert rec["tool"] == "verify_submit" and rec["recipe_path"] is None
    assert _ledger(w, "charge")[0]["jobs"] == 2 and _ledger(w, "charge")[0]["tool"] == "verify_submit"
    assert w.run_once() == rid
    g = w.ok("verify_grid", {"run_id": rid})
    assert (g["status"], g["done"], g["planned"]) == ("succeeded", 2, 2)
    assert [c["state"] for c in g["cells"]] == ["ok", "ok"] and g["cells"][0]["metric"]
    # 최적화 실행 run_id → INVALID_INPUT, 가상검증 실행 내보내기 → INVALID_STATE
    opt = w.app.run_service.submit(RunRequest("recipe", w.fx.recipe_path))
    bad = w.err("verify_grid", {"run_id": opt})
    assert bad["code"] == "INVALID_INPUT" and bad["issues"][0]["path"] == "run_id"
    assert w.err("result_export", {"run_id": rid})["code"] == "INVALID_STATE"


def test_verify_submit_without_runnable_cells(world):
    w = world
    w.app.verify.save_study(VerifyStudy((VerifyVariant("v1", "기본", "pkg_a"),), ("bend_a_front",)))
    pv = w.ok("verify_grid")
    assert pv["runnable"] == 0 and pv["excluded"] == 1
    err = w.err("verify_submit", {"expected_manifest_hash": w.hash()})
    assert err["code"] == "INVALID_INPUT" and err["hint"] == ["verify_grid"] and w.hf.ledger() == []


# ---------------------------------------------------------------- 프로젝트 전환

def test_old_run_id_after_project_switch_is_not_found(world, tmp_path):
    w = world
    rid = _submit(w)["run_id"]
    assert w.run_once() == rid
    other = make_project(tmp_path / "b", n_cases=1, budgets=BUDGETS)
    sw = w.ok("project_open", {"path": str(other.root)})
    assert sw["previous"] in (str(w.fx.root.resolve()), str(w.fx.root))
    for name, args in (("run_cancel", {"run_id": rid}), ("run_resume", {"run_id": rid}),
                       ("run_confirm_lock", {"run_id": rid, "stage_id": "static_fit"}),
                       ("run_continue_preview", {"run_id": rid, "stage_id": "static_fit"}),
                       ("result_export", {"run_id": rid}), ("verify_grid", {"run_id": rid})):
        err = w.err(name, args)
        assert err["code"] == "NOT_FOUND", name
    h = w.ok("project_overview")["manifest_hash"]
    cont = w.err("run_continue", {"run_id": rid, "stage_id": "static_fit", "expected_manifest_hash": h})
    assert cont["code"] == "NOT_FOUND"
    assert not (w.fx.root / "runs" / rid / "exports").exists()
