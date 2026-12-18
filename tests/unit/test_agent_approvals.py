"""에이전트 승인 요청·서명(단계 20 A2 §9.9): `args_sha256`(approval_id·rationale·expected_manifest_hash 제외), 서명 왕복,
서명 칸 하나씩 바꾸면 거부(판정·승인자·결정 시각·메모·계획 해시·사유 포함, 용도 `/2` — `/1` 서명 거부), 키 없음·다른 키,
요청 파일 형식(사용자 설정 폴더 `agent/approvals/`, `scope`·`scope_sha256`), 확인 순서(형식 → 요청 있음 → 프로젝트 →
인자 → 계획 → 결정 있음 → 승인 → 해시 → 만료 → 서명 → 사용 → 사유 ⊆ 승인한 사유), 대기 중 같은 요청 재사용(계획까지
같을 때만), 사람 요청 파일."""
from __future__ import annotations

import hashlib
import hmac
import json

import pytest

from ap_pkg_matfit.application import agent_approvals as A
from ap_pkg_matfit.domain.hashing import canonical_json
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from tests.fixtures.agent_approval import approval_path, decide, make_key

NOW = "2026-12-08T09:00:00.000000Z"
LATER = "2026-12-08T10:00:00.000000Z"
MID = "2026-12-08T09:30:00.000000Z"
H1, H2 = "a" * 64, "b" * 64
ARGS = {"recipe_path": "recipes/x.yaml", "mode": "recipe", "lsdyna_verify": True, "expected_manifest_hash": H1,
        "approval_id": "apr-20261208T090000Z-abcdef", "rationale": "왜"}
SCOPE = {"recipe_sha256": "c" * 64, "plan_hash": "d" * 64, "profile_id": "mock_test", "solver_ref": "mock@1",
         "executor": "in_process", "jobs": 8, "stage_evaluations": [4], "profile_only": False}


def _store(tmp_path) -> A.ApprovalStore:
    return A.ApprovalStore(LocalProjectFiles(tmp_path))


def _request(store, *, tool="run_submit", args=ARGS, project_key="/p/a", manifest_hash=H1, ttl_s=3600, now=NOW,
             scope=SCOPE):
    return store.create_request(
        now_utc=now, ttl_s=ttl_s, session_id="ses-a", client="pytest", mode="operate", tool=tool, args=dict(args),
        args_sha256=A.approval_args_sha256(args), project_root="/p/a", project_key=project_key,
        manifest_hash=manifest_hash, scope=scope,
        reasons=[{"code": "SESSION_JOBS", "limit": 1, "used": 0, "requested": 2}],
        cost={"jobs": 2, "est_wall_s": None}, flags=["NONDEFAULT_GATE"], rationale="왜", toolset_version="0.4.0")


def _check(store, key, aid, *, tool="run_submit", args=ARGS, project_key="/p/a", manifest_hash=H1, now=MID,
           scope=SCOPE, reasons=("SESSION_JOBS",)):
    return A.check_approval(store, key, aid, tool=tool, args_sha256=A.approval_args_sha256(args),
                            project_key=project_key, manifest_hash=manifest_hash, scope_sha256=A.scope_sha256(scope),
                            reasons=reasons, now_utc=now)


def test_args_sha256_excludes_approval_fields():
    base = A.approval_args_sha256(ARGS)
    assert base == A.approval_args_sha256({k: v for k, v in ARGS.items()
                                           if k not in ("approval_id", "rationale", "expected_manifest_hash")})
    assert base == A.approval_args_sha256({**ARGS, "approval_id": "apr-x", "rationale": "다른 이유",
                                           "expected_manifest_hash": H2})
    assert base != A.approval_args_sha256({**ARGS, "lsdyna_verify": False})   # 기본값을 채운 인자도 비교 대상


def test_sign_verify_and_each_field_tamper():
    key = bytes(range(32))
    fields = {"approval_id": "apr-20261208T090000Z-abcdef", "verdict": "approved", "approver": "x",
              "decided_utc": NOW, "note": "", "tool": "run_submit", "args_sha256": "c" * 64, "project_key": "/p/a",
              "manifest_hash": H1, "scope_sha256": "e" * 64, "reasons": ["SESSION_JOBS"], "expires_utc": LATER}
    assert set(fields) == set(A.SIGNED_FIELDS)
    dec = {**fields, "v": 1, "sig": A.sign(key, fields)}
    assert A.verify(key, dec)
    assert A.verify(key, {**dec, "v": 9, "extra": "상관없음"})              # 서명 대상 밖 칸은 상관없다
    assert A.verify(key, {**dec, "reasons": ["SESSION_JOBS", "SESSION_JOBS"]})   # 사유는 정렬·중복 제거한 코드
    for k in A.SIGNED_FIELDS:
        assert not A.verify(key, {**dec, k: "zzz"}), k
    for k, v in (("verdict", "rejected"), ("approver", "someone-else"), ("decided_utc", LATER), ("note", "바뀜"),
                 ("reasons", ["SESSION_JOBS", "PROFILE_NOT_ALLOWED"]), ("reasons", []), ("scope_sha256", None)):
        assert not A.verify(key, {**dec, k: v}), (k, v)
    assert not A.verify(key, {**dec, "sig": "0" * 64})
    assert not A.verify(None, dec) and not A.verify(b"", dec) and not A.verify(bytes(32), dec)
    assert json.loads(A.payload(fields))["purpose"] == A.PURPOSE == "matfit-agent-approval/2"
    # 예전 형식(/1: 판정·승인자·결정 시각·계획 해시를 서명하지 않음)으로 서명한 결정은 받지 않는다
    old = {k: str(fields[k]) for k in ("approval_id", "tool", "args_sha256", "project_key", "manifest_hash",
                                       "expires_utc")}
    v1_sig = hmac.new(key, canonical_json({"purpose": "matfit-agent-approval/1", **old}), hashlib.sha256).hexdigest()
    assert not A.verify(key, {**dec, "sig": v1_sig})


def test_scope_sha256_and_reason_codes():
    assert A.scope_sha256(SCOPE) == A.scope_sha256(dict(reversed(list(SCOPE.items()))))     # 키 순서 무관
    for k, v in (("recipe_sha256", "f" * 64), ("profile_id", "local_dyna"), ("solver_ref", "lsdyna@1"),
                 ("executor", "local_process"), ("jobs", 600), ("stage_evaluations", [300])):
        assert A.scope_sha256({**SCOPE, k: v}) != A.scope_sha256(SCOPE), k
    assert A.reason_codes([{"code": "B"}, {"code": "A"}, "B", {"x": 1}, 3]) == ["A", "B"]
    assert A.reason_codes("SESSION_JOBS") == [] and A.reason_codes(None) == []


def test_request_file_and_pending_reuse(tmp_path):
    store = _store(tmp_path)
    req = _request(store)
    aid = req["approval_id"]
    assert A.APPROVAL_ID_RE.fullmatch(aid) and aid.startswith("apr-20261208T090000Z-")
    on_disk = json.loads(approval_path(tmp_path, aid).read_text(encoding="utf-8"))
    assert on_disk == req and set(on_disk) == {
        "v", "approval_id", "kind", "state", "created_utc", "expires_utc", "session_id", "client", "mode", "tool",
        "args", "args_sha256", "project_root", "project_key", "manifest_hash", "scope", "scope_sha256", "reasons",
        "cost", "flags", "rationale", "toolset_version"}
    assert on_disk["scope"] == SCOPE and on_disk["scope_sha256"] == A.scope_sha256(SCOPE)
    assert (on_disk["kind"], on_disk["state"], on_disk["expires_utc"]) == ("tool_call", "pending",
                                                                          "2026-12-08T10:00:00.000000Z")
    sha = A.approval_args_sha256(ARGS)
    find = dict(tool="run_submit", args_sha256=sha, project_key="/p/a", manifest_hash=H1,
                scope_sha256=A.scope_sha256(SCOPE), reasons=["SESSION_JOBS"])
    assert store.find_pending(**find, now_utc=NOW)["approval_id"] == aid
    assert store.find_pending(**{**find, "manifest_hash": H2}, now_utc=NOW) is None
    assert store.find_pending(**{**find, "project_key": "/p/b"}, now_utc=NOW) is None
    assert store.find_pending(**{**find, "scope_sha256": A.scope_sha256({**SCOPE, "jobs": 9})}, now_utc=NOW) is None
    assert store.find_pending(**{**find, "reasons": ["SESSION_JOBS", "DAILY_JOBS"]}, now_utc=NOW) is None
    assert store.find_pending(**find, now_utc="2026-12-08T10:00:01.000000Z") is None     # 요청 만료
    assert store.find_pending(**find, now_utc=NOW, undecided_only=True)["approval_id"] == aid
    approval_path(tmp_path, aid, ".decision").write_text("{}", encoding="utf-8")         # 결정됨(내용 무관)
    assert store.is_decided(aid) and store.find_pending(**find, now_utc=NOW)["approval_id"] == aid
    assert store.find_pending(**find, now_utc=NOW, undecided_only=True) is None
    store.mark_used(aid, now_utc=NOW, session_id="ses-a", project_root="/p/a", run_id="run-1")
    assert store.is_used(aid) and store.find_pending(**find, now_utc=NOW) is None
    assert store.read_used(aid)["run_id"] == "run-1"


def test_check_order(tmp_path):
    store = _store(tmp_path)
    key = make_key(tmp_path)
    aid = _request(store)["approval_id"]
    assert _check(store, key, "apr-bad").status == "bad_id"
    assert _check(store, key, "apr-20261208T090000Z-000000").status == "missing"
    assert _check(store, key, aid, project_key="/p/b", args={**ARGS, "mode": "x"}).status == "mismatch_project"
    assert _check(store, key, aid, args={**ARGS, "mode": "model_only"}).status == "mismatch_args"
    assert _check(store, key, aid, tool="run_resume").status == "mismatch_args"
    assert _check(store, key, aid, scope={**SCOPE, "jobs": 600}).status == "plan_changed"     # 결정보다 먼저
    assert _check(store, key, aid).status == "pending"
    decide(tmp_path, aid, key, verdict="rejected")
    assert _check(store, key, aid).status == "rejected"
    decide(tmp_path, aid, key)
    assert _check(store, key, aid, manifest_hash=H2).status == "stale"
    assert _check(store, key, aid, now="2026-12-08T10:00:00.000000Z").status == "expired"
    assert _check(store, None, aid).status == "invalid"                       # 키 없음
    assert _check(store, make_key(tmp_path / "other"), aid).status == "invalid"
    out = _check(store, key, aid)
    assert out.status == "ok" and out.request["approval_id"] == aid and out.decision["verdict"] == "approved"
    assert _check(store, key, aid, reasons=()).status == "ok"                                 # 사유가 줄면 그대로
    assert _check(store, key, aid, reasons=("SESSION_JOBS", "PROFILE_NOT_ALLOWED")).status == "reasons_changed"
    for scope in ({**SCOPE, "recipe_sha256": "f" * 64}, {**SCOPE, "profile_id": "local_dyna", "solver_ref": "lsdyna@1",
                                                         "executor": "local_process"}, {**SCOPE, "jobs": 600},
                  {**SCOPE, "stage_evaluations": [300]}):
        assert _check(store, key, aid, scope=scope).status == "plan_changed", scope
    store.mark_used(aid, now_utc=NOW, session_id="ses-a", project_root="/p/a", run_id=None)
    assert _check(store, key, aid).status == "used"


@pytest.mark.parametrize("tamper", [
    {"args_sha256": "d" * 64}, {"expires_utc": "2026-12-09T09:00:00.000000Z"}, {"sig": "0" * 64},
    {"approval_id": "apr-20261208T090000Z-ffffff"}, {"tool": "run_resume"}, {"project_key": "/p/b"},
    {"approver": "someone-else"}, {"decided_utc": "2026-12-08T09:10:00.000000Z"}, {"note": "고침"},
    {"scope_sha256": "f" * 64}, {"reasons": ["SESSION_JOBS", "PROFILE_NOT_ALLOWED"]}, {"reasons": "SESSION_JOBS"},
])
def test_tampered_decision_is_invalid(tmp_path, tamper):
    store = _store(tmp_path)
    key = make_key(tmp_path)
    aid = _request(store)["approval_id"]
    decide(tmp_path, aid, key, tamper=tamper)
    assert _check(store, key, aid).status == "invalid"


def test_flipped_verdict_is_invalid(tmp_path):
    """사람이 거절(서명)한 결정의 판정만 approved로 바꾸면 서명이 맞지 않는다(판정도 서명 대상)."""
    store = _store(tmp_path)
    key = make_key(tmp_path)
    aid = _request(store)["approval_id"]
    decide(tmp_path, aid, key, verdict="rejected", tamper={"verdict": "approved"})
    assert _check(store, key, aid).status == "invalid"
    decide(tmp_path, aid, key, verdict="rejected")
    assert _check(store, key, aid).status == "rejected"


def test_request_scope_edited_after_decision_is_invalid(tmp_path):
    """요청 파일의 계획(scope_sha256)을 승인 뒤 고쳐도 결정의 서명된 값과 달라 쓸 수 없다."""
    store = _store(tmp_path)
    key = make_key(tmp_path)
    aid = _request(store)["approval_id"]
    decide(tmp_path, aid, key)
    path = approval_path(tmp_path, aid)
    req = json.loads(path.read_text(encoding="utf-8"))
    big = {**SCOPE, "jobs": 600}
    path.write_text(json.dumps({**req, "scope": big, "scope_sha256": A.scope_sha256(big)}), encoding="utf-8")
    assert _check(store, key, aid, scope=big).status == "invalid"


def test_tampered_manifest_hash_reads_as_stale(tmp_path):
    """결정의 manifest_hash를 지금 해시로 고치면 서명이 맞지 않아 invalid, 다른 값이면 해시 확인(5단계)에서 stale."""
    store = _store(tmp_path)
    key = make_key(tmp_path)
    aid = _request(store)["approval_id"]
    decide(tmp_path, aid, key, tamper={"manifest_hash": H2})
    assert _check(store, key, aid, manifest_hash=H2).status == "invalid"
    assert _check(store, key, aid, manifest_hash=H1).status == "stale"


def test_human_request_file(tmp_path):
    store = _store(tmp_path)
    rec = store.write_human_request(now_utc=NOW, kind="setup", summary="폴더를 정해 주세요", details="", project_root=None,
                                    project_key=None, run_id=None, stage_id=None, case_ids=[], session_id="ses-a",
                                    client="pytest")
    rid = rec["request_id"]
    assert A.REQUEST_ID_RE.fullmatch(rid)
    on_disk = json.loads((tmp_path / "agent" / "requests" / f"{rid}.json").read_text(encoding="utf-8"))
    assert on_disk == rec and on_disk["state"] == "pending" and on_disk["created_by"] == "agent:ses-a"
    assert set(on_disk) == {"v", "request_id", "kind", "summary", "details", "project_root", "project_key", "run_id",
                            "stage_id", "case_ids", "created_utc", "session_id", "client", "created_by", "state"}
    assert set(A.REQUEST_KINDS) == {"approve_material", "publish_card", "confirm_lock_warning", "change_acceptance",
                                    "replace_data", "delete", "policy_change", "setup", "other"}
