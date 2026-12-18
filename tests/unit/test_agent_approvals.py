"""에이전트 승인 요청·서명(단계 20 A2 §9.9): `args_sha256`(approval_id·rationale·expected_manifest_hash 제외), 서명 왕복,
서명 칸 하나씩 바꾸면 거부, 키 없음·다른 키, 요청 파일 형식(사용자 설정 폴더 `agent/approvals/`), 확인 순서(형식 → 요청
있음 → 프로젝트 → 인자 → 결정 있음 → 승인 → 해시 → 만료 → 서명 → 사용), 대기 중 같은 요청 재사용, 사람 요청 파일."""
from __future__ import annotations

import json

import pytest

from ap_pkg_matfit.application import agent_approvals as A
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from tests.fixtures.agent_approval import approval_path, decide, make_key

NOW = "2026-12-08T09:00:00.000000Z"
LATER = "2026-12-08T10:00:00.000000Z"
MID = "2026-12-08T09:30:00.000000Z"
H1, H2 = "a" * 64, "b" * 64
ARGS = {"recipe_path": "recipes/x.yaml", "mode": "recipe", "lsdyna_verify": True, "expected_manifest_hash": H1,
        "approval_id": "apr-20261208T090000Z-abcdef", "rationale": "왜"}


def _store(tmp_path) -> A.ApprovalStore:
    return A.ApprovalStore(LocalProjectFiles(tmp_path))


def _request(store, *, tool="run_submit", args=ARGS, project_key="/p/a", manifest_hash=H1, ttl_s=3600, now=NOW):
    return store.create_request(
        now_utc=now, ttl_s=ttl_s, session_id="ses-a", client="pytest", mode="operate", tool=tool, args=dict(args),
        args_sha256=A.approval_args_sha256(args), project_root="/p/a", project_key=project_key,
        manifest_hash=manifest_hash, reasons=[{"code": "SESSION_JOBS", "limit": 1, "used": 0, "requested": 2}],
        cost={"jobs": 2, "est_wall_s": None}, flags=["NONDEFAULT_GATE"], rationale="왜", toolset_version="0.4.0")


def _check(store, key, aid, *, tool="run_submit", args=ARGS, project_key="/p/a", manifest_hash=H1, now=MID):
    return A.check_approval(store, key, aid, tool=tool, args_sha256=A.approval_args_sha256(args),
                            project_key=project_key, manifest_hash=manifest_hash, now_utc=now)


def test_args_sha256_excludes_approval_fields():
    base = A.approval_args_sha256(ARGS)
    assert base == A.approval_args_sha256({k: v for k, v in ARGS.items()
                                           if k not in ("approval_id", "rationale", "expected_manifest_hash")})
    assert base == A.approval_args_sha256({**ARGS, "approval_id": "apr-x", "rationale": "다른 이유",
                                           "expected_manifest_hash": H2})
    assert base != A.approval_args_sha256({**ARGS, "lsdyna_verify": False})   # 기본값을 채운 인자도 비교 대상


def test_sign_verify_and_each_field_tamper():
    key = bytes(range(32))
    fields = {"approval_id": "apr-20261208T090000Z-abcdef", "tool": "run_submit", "args_sha256": "c" * 64,
              "project_key": "/p/a", "manifest_hash": H1, "expires_utc": LATER, "approver": "x", "note": ""}
    dec = {**fields, "sig": A.sign(key, fields)}
    assert A.verify(key, dec)
    assert A.verify(key, {**dec, "approver": "y", "note": "바뀜"})     # 서명 대상 밖 칸은 상관없다
    for k in A.SIGNED_FIELDS:
        assert not A.verify(key, {**dec, k: "zzz"}), k
    assert not A.verify(key, {**dec, "sig": "0" * 64})
    assert not A.verify(None, dec) and not A.verify(b"", dec) and not A.verify(bytes(32), dec)
    assert json.loads(A.payload(fields))["purpose"] == A.PURPOSE == "matfit-agent-approval/1"


def test_request_file_and_pending_reuse(tmp_path):
    store = _store(tmp_path)
    req = _request(store)
    aid = req["approval_id"]
    assert A.APPROVAL_ID_RE.fullmatch(aid) and aid.startswith("apr-20261208T090000Z-")
    on_disk = json.loads(approval_path(tmp_path, aid).read_text(encoding="utf-8"))
    assert on_disk == req and set(on_disk) == {
        "v", "approval_id", "kind", "state", "created_utc", "expires_utc", "session_id", "client", "mode", "tool",
        "args", "args_sha256", "project_root", "project_key", "manifest_hash", "reasons", "cost", "flags",
        "rationale", "toolset_version"}
    assert (on_disk["kind"], on_disk["state"], on_disk["expires_utc"]) == ("tool_call", "pending",
                                                                          "2026-12-08T10:00:00.000000Z")
    sha = A.approval_args_sha256(ARGS)
    find = dict(tool="run_submit", args_sha256=sha, project_key="/p/a", manifest_hash=H1)
    assert store.find_pending(**find, now_utc=NOW)["approval_id"] == aid
    assert store.find_pending(**{**find, "manifest_hash": H2}, now_utc=NOW) is None
    assert store.find_pending(**{**find, "project_key": "/p/b"}, now_utc=NOW) is None
    assert store.find_pending(**find, now_utc="2026-12-08T10:00:01.000000Z") is None     # 요청 만료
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
    store.mark_used(aid, now_utc=NOW, session_id="ses-a", project_root="/p/a", run_id=None)
    assert _check(store, key, aid).status == "used"


@pytest.mark.parametrize("tamper", [
    {"args_sha256": "d" * 64}, {"expires_utc": "2026-12-09T09:00:00.000000Z"}, {"sig": "0" * 64},
    {"approval_id": "apr-20261208T090000Z-ffffff"}, {"tool": "run_resume"}, {"project_key": "/p/b"},
])
def test_tampered_decision_is_invalid(tmp_path, tamper):
    store = _store(tmp_path)
    key = make_key(tmp_path)
    aid = _request(store)["approval_id"]
    decide(tmp_path, aid, key, tamper=tamper)
    assert _check(store, key, aid).status == "invalid"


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
