"""에이전트 정책·예산(단계 20 A2 §9.8): 정책 파일(없음 = Mock만, 모르는 키·범위 밖·JSON 오류 → POLICY_INVALID, 닫힌 쪽),
해석 순서(profiles > solvers, 원격 프로필은 profiles로만), 비용 공식(recipe·model_only·GPU 검증·벽시계), `job_seconds`
(중앙값·표본 없음), 판정 순서(정책 → 동시 실행 → 사유), 장부 합계(세션 = 여러 프로젝트 합, 하루 = 모든 세션, release
뺌, 못 읽는 줄 수, 7일 창), 허용 폴더(입력 `input_dirs`·제외 폴더·확장자·심볼릭 링크, 새 프로젝트 부모 = `project_dirs`
∪ 최근·고정 프로젝트 부모, 하위 폴더·프로젝트 안 거부)."""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from ap_pkg_matfit.application import agent_policy as P
from ap_pkg_matfit.application.events import MessageCode
from ap_pkg_matfit.application.ports import ExecutionProfile
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.files.agent_settings import FileAgentPolicySource, read_run_statuses

NOW = "2026-12-08T09:00:00.000000Z"
MOCK = ExecutionProfile("mock_test", "mock@1", "in_process", max_parallel_jobs=4)
DYNA = ExecutionProfile("local_dyna", "lsdyna@1")
GPU = ExecutionProfile("local_dyna_gpu", "lsdyna@1", solver_mode="gpu")
REMOTE = ExecutionProfile("remote_hpc", "lsdyna@1", "remote_gateway")


class _Src:
    path = "/u/agent_policy.json"

    def __init__(self, data):
        self.data = data

    def read(self):
        if isinstance(self.data, Exception):
            raise self.data
        if self.data is None:
            return None
        return self.data if isinstance(self.data, bytes) else json.dumps(self.data).encode("utf-8")


def _load(data) -> P.PolicyLoad:
    return P.load_policy(_Src(data))


# ---------------------------------------------------------------- 정책 파일

def test_missing_file_is_default_mock_only(tmp_path):
    load = P.load_policy(FileAgentPolicySource(tmp_path))
    assert load.ok and not load.exists and load.path == str(tmp_path / "agent_policy.json")
    pol = load.policy
    assert pol == P.DEFAULT_POLICY and pol.limits_for(MOCK) == P.Limits()
    assert pol.limits_for(DYNA) is None and pol.limits_for(REMOTE) is None
    assert (pol.max_concurrent_runs, pol.fail_stop_runs, pol.approval_ttl_s, pol.run_wait_max_s) == (1, 2, 86400, 50.0)


@pytest.mark.parametrize("data, path", [
    ({"budget": 1}, "budget"),
    ({"v": 2}, "v"),
    ({"max_concurrent_runs": 5}, "max_concurrent_runs"),
    ({"approval_ttl_s": 10}, "approval_ttl_s"),
    ({"run_wait_max_s": 301}, "run_wait_max_s"),
    ({"solvers": {"mock@1": {"session_max_jobs": 0}}}, "solvers.mock@1.session_max_jobs"),
    ({"solvers": {"mock@1": {"jobs": 1}}}, "solvers.mock@1.jobs"),
    ({"input_dirs": ["relative/dir"]}, "input_dirs.0"),
    ({"project_dirs": "/abs"}, "project_dirs"),
    (b"{not json", ""),
    ([1, 2], ""),
])
def test_invalid_policy_is_closed(data, path):
    load = _load(data)
    assert not load.ok and load.error and load.error_path == path
    assert load.policy == P.CLOSED_POLICY and load.policy.limits_for(MOCK) is None
    err = load.denied()
    d = dict(err.detail)
    assert err.code == ErrorCode.POLICY_DENIED and d["reason"] == "POLICY_INVALID" and d["path"] == path
    assert d["policy_path"] == "/u/agent_policy.json" and d["message"] == load.error


def test_read_failure_and_no_source_are_closed():
    assert not _load(PermissionError("denied")).ok
    assert not P.load_policy(None).ok


def test_resolution_order_and_remote_profiles():
    pol = P.parse_policy({"solvers": {"lsdyna@1": {"session_max_jobs": 10}},
                          "profiles": {"local_dyna": {"session_max_jobs": 3}, "remote_hpc": {"daily_max_jobs": 7}}})
    assert pol.limits_for(DYNA).session_max_jobs == 3                  # profiles > solvers
    assert pol.limits_for(GPU).session_max_jobs == 10                  # 솔버로 허용
    assert pol.limits_for(MOCK) is None                                # solvers를 적으면 기본(mock)을 대체
    assert pol.limits_for(REMOTE).daily_max_jobs == 7
    only_solver = P.parse_policy({"solvers": {"lsdyna@1": {}}})
    assert only_solver.limits_for(REMOTE) is None                       # 원격은 profiles로만
    null = P.parse_policy({"solvers": {"mock@1": {"session_max_jobs": None}}})
    assert null.limits_for(MOCK).session_max_jobs is None and null.limits_for(MOCK).daily_max_jobs == 10000


# ---------------------------------------------------------------- 비용

def _stage(kind, n, evals=0):
    return SimpleNamespace(kind=kind, cases=tuple(f"c{i}" for i in range(n)), max_evaluations=evals)


def test_plan_jobs_and_estimate():
    plan = SimpleNamespace(mode="recipe", stages=(_stage("fit", 2, 30), _stage("fit", 3, 10), _stage("validate", 2),
                                                  _stage("compare", 1)))
    assert P.plan_jobs(plan, MOCK) == 60 + 30 + 2 + 1
    assert P.plan_jobs(plan, GPU) == 93 + 5 and P.plan_jobs(plan, GPU, lsdyna_verify=False) == 93
    assert P.plan_jobs(SimpleNamespace(mode="model_only", stages=plan.stages), MOCK) == 0
    assert P.stage_evaluations(plan) == (30, 10)
    cost = P.estimate(10, MOCK, 2.0)
    assert (cost.jobs, cost.job_s, cost.est_wall_s, cost.basis) == (10, 2.0, 6.0, "history")    # ceil(10/4) × 2
    assert P.estimate(10, MOCK, None).as_dict() == {"jobs": 10, "est_wall_s": None}
    assert P.estimate(10, MOCK, None).estimate()["basis"] == "no_history"


class _Runs:
    def __init__(self, runs):
        self.runs = runs        # run_id → (status, [(seq, code, job_id, time)])

    def list_runs(self):
        return [SimpleNamespace(run_id=r, status=st) for r, (st, _) in self.runs.items()]

    def events(self, run_id, after_seq):
        return [SimpleNamespace(seq=s, message_code=c, job_id=j, time_utc=t)
                for s, c, j, t in self.runs[run_id][1] if s > after_seq]


class _Files:
    def __init__(self, profiles):
        self.profiles = profiles

    def exists(self, rel):
        return rel.split("/")[1] in self.profiles

    def read_json(self, rel):
        return {"profile_id": self.profiles[rel.split("/")[1]]}


def _ev(seq, code, job, sec):
    return (seq, code, job, f"2026-12-08T09:00:{sec:02d}.000000Z")


def test_job_seconds_median_of_same_profile():
    S, F = MessageCode.JOB_STARTED, MessageCode.JOB_FINISHED
    runs = _Runs({
        "r1": ("succeeded", [_ev(1, S, "j1", 0), _ev(2, F, "j1", 4), _ev(3, S, "j2", 4), _ev(4, F, "j2", 10)]),
        "r2": ("failed", [_ev(1, S, "j1", 0), _ev(2, F, "j1", 8)]),
        "r3": ("running", [_ev(1, S, "j1", 0), _ev(2, F, "j1", 50)]),          # 끝나지 않은 실행은 표본 아님
        "r4": ("succeeded", [_ev(1, S, "j1", 0), _ev(2, F, "j1", 40)]),        # 다른 프로필
    })
    files = _Files({"r1": "mock_test", "r2": "mock_test", "r3": "mock_test", "r4": "local_dyna"})
    assert P.job_seconds(runs, files, "mock_test") == 6.0                 # median(4, 6, 8)
    assert P.job_seconds(runs, files, "local_dyna") == 40.0
    assert P.job_seconds(runs, files, "remote_hpc") is None


# ---------------------------------------------------------------- 장부

def _charge(cid, jobs, *, session="ses-a", root="/p/a", time_utc=NOW, run_id=None, tool="run_submit"):
    return P.charge_record(charge_id=cid, time_utc=time_utc, session_id=session, client="pytest", tool=tool,
                           project_root=root, run_id=run_id, profile=MOCK, jobs=jobs, approval_id=None)


def _text(*recs, extra=()):
    return "\n".join([*(P.ledger_line(r) for r in recs), *extra]) + "\n"


def test_ledger_totals_across_projects_sessions_and_days():
    text = _text(
        _charge("c1", 10, root="/p/a"), P.bind_record("c1", NOW, "run-1"),
        _charge("c2", 5, root="/p/b"), P.bind_record("c2", NOW, "run-2"),               # 다른 프로젝트, 같은 세션
        _charge("c3", 7, session="ses-b"), P.bind_record("c3", NOW, "run-3"),          # 다른 세션, 오늘
        _charge("c4", 100), P.release_record("c4", NOW, "INVALID_INPUT: x"),           # 실패 → 뺌
        _charge("c5", 3, time_utc="2026-12-07T23:59:59.000000Z"), P.bind_record("c5", NOW, "run-5"),   # 어제
        _charge("c6", 2, run_id="run-1", tool="run_resume"),                           # 재개: 같은 실행
        _charge("c7", 1, time_utc="2026-11-20T00:00:00.000000Z"), P.bind_record("c7", NOW, "run-old"),  # 7일 밖
        extra=("not json", json.dumps({"kind": "charge"}), json.dumps({"kind": "zap", "charge_id": "x"})))
    t = P.ledger_totals(text, "ses-a", NOW)
    assert t.session_jobs == 10 + 5 + 3 + 2 + 1 and t.daily_jobs == 10 + 5 + 7 + 2
    assert t.bad_lines == 3 and t.charges == 7
    assert ("/p/a", "run-1") in t.runs and ("/p/b", "run-2") in t.runs and ("/p/a", "run-5") in t.runs
    assert ("/p/a", "run-old") not in t.runs and len([r for r in t.runs if r[1] == "run-1"]) == 1
    assert P.ledger_totals("", "ses-a", NOW) == P.LedgerTotals()


def test_stamp_id_shape():
    cid = P.stamp_id("chg", NOW)
    assert cid.startswith("chg-20261208T090000Z-") and len(cid) == len("chg-20261208T090000Z-") + 6


# ---------------------------------------------------------------- 판정

def _refs(*statuses):
    return [P.RunRef("/p/a", f"run-{i}", s) for i, s in enumerate(statuses)]


def test_evaluate_order():
    ok = _load(None)
    cost = P.estimate(10, MOCK, None)
    totals = P.LedgerTotals()
    bad = P.evaluate(_load({"x": 1}), MOCK, cost, (), totals, _refs("running"))
    assert bad.verdict == "denied" and dict(bad.error.detail)["reason"] == "POLICY_INVALID"   # 1: 정책이 먼저
    busy = P.evaluate(ok, DYNA, cost, (), totals, _refs("running"))
    d = dict(busy.error.detail)
    assert busy.verdict == "denied" and d["reason"] == "CONCURRENT_RUNS" and busy.error.retryable   # 2: 사유보다 먼저
    assert d["runs"] == [{"project_root": "/p/a", "run_id": "run-0", "status": "running"}]
    resumed = P.evaluate(ok, MOCK, cost, (), totals, _refs("interrupted"), exclude=("/p/a", "run-0"))
    assert resumed.verdict == "allowed"                                  # 재개 대상 자신은 셈에서 뺀다
    unknown = P.evaluate(ok, MOCK, cost, (), totals, _refs(None, None))
    assert unknown.verdict == "allowed"                                  # 못 읽는 실행은 셈에서 뺀다
    many = P.evaluate(ok, DYNA, P.estimate(2001, DYNA, 10.0), (301,), P.LedgerTotals(1, 9000), _refs("failed", "failed"))
    assert many.verdict == "needs_approval"
    assert [r.code for r in many.reasons] == ["PROFILE_NOT_ALLOWED", "FAIL_STOP"]   # 허용 안 된 프로필은 한도를 모름
    lim = P.evaluate(ok, MOCK, P.estimate(2000, MOCK, 30.0), (301,), P.LedgerTotals(1, 8001), _refs("failed", None))
    assert [r.code for r in lim.reasons] == ["STAGE_EVALUATIONS", "SESSION_JOBS", "DAILY_JOBS", "WALL_CLOCK"]
    assert lim.reasons[1].as_dict() == {"code": "SESSION_JOBS", "limit": 2000, "used": 1, "requested": 2000}
    only = P.evaluate(ok, DYNA, P.estimate(0, DYNA, None), (), totals, _refs("failed", "failed"), profile_only=True)
    assert [r.code for r in only.reasons] == ["PROFILE_NOT_ALLOWED"]     # model_only: 허용 프로필만
    assert P.evaluate(ok, MOCK, cost, (), totals, []).summary() == {"verdict": "allowed", "reasons": []}


def test_fail_stop_counts_latest_known_runs():
    pol = P.DEFAULT_POLICY
    assert P.fail_stop(pol, _refs("failed", "failed", "succeeded"))
    assert not P.fail_stop(pol, _refs("failed", "succeeded", "failed"))
    assert P.fail_stop(pol, _refs(None, "failed", "failed"))             # 못 읽는 실행은 건너뜀
    assert not P.fail_stop(pol, _refs("failed"))
    assert not P.fail_stop(P.parse_policy({"fail_stop_runs": 0}), _refs("failed", "failed"))


# ---------------------------------------------------------------- 허용 폴더

def _csv(path: Path, text="x,y\n0,0\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_input_paths(tmp_path):
    proj = tmp_path / "proj"
    shared = tmp_path / "shared"
    ok = _load({"input_dirs": [str(shared)]})
    inside = _csv(proj / "inputs" / "a.csv")
    assert P.check_input_path(str(inside), proj, ok) == inside.resolve()
    assert P.check_input_path(str(_csv(shared / "b.TXT")), proj, ok).name == "b.TXT"
    for rel in (".runtime/x.csv", "runs/r/x.csv", "agent/x.csv", ".gemini/x.csv"):
        with pytest.raises(MatfitError) as e:
            P.check_input_path(str(_csv(proj / rel)), proj, ok)
        assert e.value.code == ErrorCode.POLICY_DENIED and dict(e.value.detail)["reason"] == "INPUT_DIR", rel
    outside = _csv(tmp_path / "other" / "c.csv")
    for raw, load in ((str(outside), ok), ("relative.csv", ok), (str(_csv(shared / "d.csv")), _load({"x": 1}))):
        with pytest.raises(MatfitError) as e:
            P.check_input_path(raw, proj, load)
        assert dict(e.value.detail)["reason"] == "INPUT_DIR"
    with pytest.raises(MatfitError) as e:
        P.check_input_path(str(_csv(proj / "inputs" / "e.xlsx")), proj, ok)
    assert dict(e.value.detail)["reason"] == "INPUT_DIR"
    with pytest.raises(MatfitError) as e:
        P.check_input_path(str(proj / "inputs" / "missing.csv"), proj, ok)
    assert e.value.code == ErrorCode.NOT_FOUND


@pytest.mark.skipif(os.name == "nt", reason="심볼릭 링크 권한")
def test_input_symlink_cannot_escape(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    target = _csv(tmp_path / "secret" / "s.csv")
    (proj / "link.csv").symlink_to(target)
    with pytest.raises(MatfitError) as e:
        P.check_input_path(str(proj / "link.csv"), proj, _load(None))
    assert dict(e.value.detail)["reason"] == "INPUT_DIR"


def test_project_parents(tmp_path):
    work = tmp_path / "work"
    a = work / "a"
    _csv(a / "project.json", "{}")
    nested_parent = tmp_path / "deep" / "x"
    _csv(nested_parent / "b" / "project.json", "{}")
    gone = tmp_path / "gone" / "c"
    policy_dir = tmp_path / "policy_dir"
    policy_dir.mkdir()
    load = _load({"project_dirs": [str(policy_dir)]})
    parents = P.project_parents(load, [str(a), str(gone)], [str(nested_parent / "b")])
    assert parents == (str(policy_dir.resolve()), str(work.resolve()), str(nested_parent.resolve()))
    assert P.project_parents(_load({"x": 1}), [str(a)], []) == (str(work.resolve()),)   # 정책 오류 → 최근 부모만
    assert P.check_project_parent(str(work), load, [str(a)], []).ok
    assert P.check_project_parent(str(policy_dir), load, [], []).ok
    sub = work / "sub"
    sub.mkdir()
    assert not P.check_project_parent(str(sub), load, [str(a)], []).ok          # 하위 폴더 안 됨
    inside = P.check_project_parent(str(a), _load({"project_dirs": [str(a)]}), [], [])
    assert not inside.ok and inside.inside_project                                # 프로젝트 안
    none = P.check_project_parent(str(work), _load(None), [], [])
    assert not none.ok and none.allowed == ()


# ---------------------------------------------------------------- 경로 대소문자(검증 뒤 수정 2026-12-18)

def _windows_case(text: str) -> str:
    """Windows `os.path.normcase`의 대소문자 접기만 흉내(구분자는 이 플랫폼 그대로 — 접기 규칙만 확인)."""
    return text.lower()


@pytest.mark.skipif(os.name == "nt", reason="POSIX 규칙(대소문자 구별)")
def test_path_case_is_significant_on_posix(tmp_path):
    """`input_dirs=/x/Data`는 `/x/data`를, 열린 프로젝트 `/x/Proj`는 `/x/proj`를, `project_dirs=/x/Projects`는
    `/x/projects`를 허용하지 않는다(Linux에서는 다른 폴더). 제외 폴더(`runs` 등)는 거부 목록이라 대소문자를 늘 접는다."""
    assert P.path_key(tmp_path / "Data") != P.path_key(tmp_path / "data")
    allowed, other = tmp_path / "Data", tmp_path / "data"
    load = _load({"input_dirs": [str(allowed)]})
    assert P.check_input_path(str(_csv(allowed / "ok.csv")), None, load).name == "ok.csv"
    with pytest.raises(MatfitError) as e:
        P.check_input_path(str(_csv(other / "private.csv")), None, load)
    assert dict(e.value.detail)["reason"] == "INPUT_DIR"
    proj, twin = tmp_path / "Proj", tmp_path / "proj"
    proj.mkdir()
    with pytest.raises(MatfitError) as e:
        P.check_input_path(str(_csv(twin / "y.csv")), proj, _load(None))
    assert dict(e.value.detail)["reason"] == "INPUT_DIR"
    for rel in ("RUNS/r/x.csv", "Agent/x.csv", ".Runtime/x.csv"):
        with pytest.raises(MatfitError) as e:
            P.check_input_path(str(_csv(proj / rel)), proj, _load(None))
        assert dict(e.value.detail)["reason"] == "INPUT_DIR", rel
    projects = tmp_path / "Projects"
    projects.mkdir()
    (tmp_path / "projects").mkdir()
    pload = _load({"project_dirs": [str(projects)]})
    assert P.check_project_parent(str(projects), pload, [], []).ok
    assert not P.check_project_parent(str(tmp_path / "projects"), pload, [], []).ok


def test_path_case_folds_under_windows_normcase(tmp_path, monkeypatch):
    """Windows(`os.path.normcase`가 대소문자를 접는 곳)에서는 같은 폴더다."""
    monkeypatch.setattr(P, "_normcase", _windows_case)
    assert P.path_key(tmp_path / "Data") == P.path_key(tmp_path / "data")
    allowed, other = tmp_path / "Data", tmp_path / "data"
    allowed.mkdir()
    load = _load({"input_dirs": [str(allowed)]})
    assert P.check_input_path(str(_csv(other / "x.csv")), None, load).name == "x.csv"
    proj = tmp_path / "Proj"
    proj.mkdir()
    twin = tmp_path / "proj"
    assert P.check_input_path(str(_csv(twin / "inputs" / "y.csv")), proj, _load(None)).name == "y.csv"
    with pytest.raises(MatfitError) as e:
        P.check_input_path(str(_csv(twin / "RUNS" / "z.csv")), proj, _load(None))
    assert dict(e.value.detail)["reason"] == "INPUT_DIR"
    projects = tmp_path / "Projects"
    projects.mkdir()
    (tmp_path / "projects").mkdir(exist_ok=True)          # 대소문자를 구별하지 않는 NTFS에서는 이미 있는 폴더
    assert P.check_project_parent(str(tmp_path / "projects"), _load({"project_dirs": [str(projects)]}), [], []).ok


# ---------------------------------------------------------------- 실행 색인 읽기 전용

def test_read_run_statuses_read_only(tmp_path):
    assert read_run_statuses(tmp_path / "none", ["r1"]) == {"r1": None}
    assert not (tmp_path / "none").exists()                                       # 파일을 만들지 않는다
    db = tmp_path / "p" / ".runtime" / "runs.sqlite3"
    db.parent.mkdir(parents=True)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE runs (run_id TEXT PRIMARY KEY, status TEXT)")
    con.execute("INSERT INTO runs VALUES ('r1', 'running'), ('r2', 'failed')")
    con.commit()
    con.close()
    assert read_run_statuses(tmp_path / "p", ["r1", "r2", "r9"]) == {"r1": "running", "r2": "failed", "r9": None}
