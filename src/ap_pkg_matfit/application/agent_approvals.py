"""에이전트 승인 요청·사람 요청·서명(단계 20 A2 §9.9). 파일은 사용자 설정 폴더(`agent/approvals/`·`agent/requests/`)에
둔다 — 프로젝트를 열지 않고도 생기고(GUI A4 "에이전트 요청" 목록이 한 곳에서 본다), 승인 키·정책·장부와 같은 "사람 영역"
이라 에이전트가 쓰기 도구로 고치는 프로젝트 폴더와 나뉜다. 프로젝트는 `project_root`·`project_key`로 묶는다.

- `approval_args_sha256`: 기본값을 채운 인자에서 `approval_id`·`rationale`·`expected_manifest_hash`를 뺀 canonical JSON
  SHA-256(감사 로그의 `args_sha256`과 다르다 — 승인을 받은 뒤 `approval_id`만 붙여 다시 부를 수 있게).
- 서명: HMAC-SHA256(키, canonical_json({purpose, approval_id, tool, args_sha256, project_key, manifest_hash,
  expires_utc})) hex. 키는 사용자 설정 폴더 `agent_approval.key`(GUI가 첫 승인 때 만든다, A4 — 서버는 읽기만).
  CLI 승인은 없다(§9.0).
- `check_approval`: §9.9.3 확인 순서(형식·요청 → 인자·프로젝트 → 결정 → 판정 → manifest → 만료 → 서명 → 사용 표시)."""
from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass
from typing import Any, Mapping

from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.hashing import canonical_json

from .agent_policy import add_seconds, stamp_id, utc_before
from .ports import Clock, ProjectFiles

APPROVALS_DIR = "agent/approvals"
REQUESTS_DIR = "agent/requests"
PURPOSE = "matfit-agent-approval/1"
APPROVAL_ID_RE = re.compile(r"^apr-\d{8}T\d{6}Z-[0-9a-f]{6}$")
REQUEST_ID_RE = re.compile(r"^req-\d{8}T\d{6}Z-[0-9a-f]{6}$")
EXCLUDED_ARGS = ("approval_id", "rationale", "expected_manifest_hash")
SIGNED_FIELDS = ("approval_id", "tool", "args_sha256", "project_key", "manifest_hash", "expires_utc")
REQUEST_KINDS = ("approve_material", "publish_card", "confirm_lock_warning", "change_acceptance", "replace_data",
                 "delete", "policy_change", "setup", "other")
MAX_REQUESTS_PER_SESSION = 20
FORMAT_VERSION = 1


def approval_args_sha256(args: Mapping[str, Any]) -> str:
    """승인 대상 인자 해시(§9.9.1): `approval_id`·`rationale`·`expected_manifest_hash`를 뺀 canonical JSON SHA-256."""
    kept = {k: v for k, v in dict(args).items() if k not in EXCLUDED_ARGS}
    return hashlib.sha256(canonical_json(kept)).hexdigest()


def payload(fields: Mapping[str, Any]) -> bytes:
    """서명 대상 바이트: 용도 문자열 + `SIGNED_FIELDS`(값은 문자열)."""
    return canonical_json({"purpose": PURPOSE, **{k: str(fields.get(k, "")) for k in SIGNED_FIELDS}})


def sign(key: bytes, fields: Mapping[str, Any]) -> str:
    """HMAC-SHA256(키, 페이로드) hex. GUI(A4)와 시험 도우미가 같은 함수를 쓴다."""
    return hmac.new(bytes(key), payload(fields), hashlib.sha256).hexdigest()


def verify(key: bytes | None, decision: Mapping[str, Any]) -> bool:
    sig = decision.get("sig")
    if not key or not isinstance(sig, str):
        return False
    return hmac.compare_digest(sign(key, decision), sig)


def approval_rel(approval_id: str, suffix: str = "") -> str:
    return f"{APPROVALS_DIR}/{approval_id}{suffix}.json"


def request_rel(request_id: str) -> str:
    return f"{REQUESTS_DIR}/{request_id}.json"


@dataclass(frozen=True, slots=True)
class ApprovalOutcome:
    """`check_approval` 결과. status: ok | bad_id | missing | mismatch_args | mismatch_project | pending | rejected |
    stale | expired | invalid | used."""
    status: str
    request: Mapping[str, Any] | None = None
    decision: Mapping[str, Any] | None = None


class ApprovalStore:
    """사용자 설정 폴더 기준 `ProjectFiles`(`agent/` 아래만 씀)로 승인 요청·결정·사용 표시·사람 요청을 읽고 쓴다."""

    def __init__(self, files: ProjectFiles, clock: Clock | None = None) -> None:
        self._files = files
        self._clock = clock

    def abs_path(self, rel: str) -> str:
        root = getattr(self._files, "root", None)
        return rel if root is None else str(root.joinpath(*rel.split("/")))

    def _read(self, rel: str) -> dict[str, Any] | None:
        try:
            if not self._files.exists(rel):
                return None
            data = self._files.read_json(rel)
        except (MatfitError, ValueError, OSError):
            return None
        return data if isinstance(data, dict) else None

    # -------------------------------------------------------------- 승인 요청

    def read_request(self, approval_id: str) -> dict[str, Any] | None:
        return self._read(approval_rel(approval_id)) if APPROVAL_ID_RE.fullmatch(approval_id or "") else None

    def read_decision(self, approval_id: str) -> dict[str, Any] | None:
        return self._read(approval_rel(approval_id, ".decision"))

    def read_used(self, approval_id: str) -> dict[str, Any] | None:
        return self._read(approval_rel(approval_id, ".used"))

    def is_used(self, approval_id: str) -> bool:
        try:
            return self._files.exists(approval_rel(approval_id, ".used"))
        except MatfitError:
            return False

    def _request_ids(self) -> list[str]:
        lister = getattr(self._files, "list_names", None)
        if lister is None:
            return []
        out = []
        for rel in lister(APPROVALS_DIR, "apr-"):
            name = rel.rsplit("/", 1)[-1]
            if name.endswith(".json") and APPROVAL_ID_RE.fullmatch(name[:-5]):
                out.append(name[:-5])
        return out

    def find_pending(self, *, tool: str, args_sha256: str, project_key: str, manifest_hash: str,
                     now_utc: str) -> dict[str, Any] | None:
        """같은 호출(tool·args_sha256·project_key·manifest_hash)의 대기 중 요청(사용 표시 없음·요청 만료 전), 최신 먼저."""
        for aid in sorted(self._request_ids(), reverse=True):
            req = self.read_request(aid)
            if req is None or (req.get("tool"), req.get("args_sha256"), req.get("project_key"),
                               req.get("manifest_hash")) != (tool, args_sha256, project_key, manifest_hash):
                continue
            if self.is_used(aid):
                continue
            try:
                if not utc_before(now_utc, str(req.get("expires_utc"))):
                    continue
            except ValueError:
                continue
            return req
        return None

    def create_request(self, *, now_utc: str, ttl_s: int, session_id: str, client: str, mode: str, tool: str,
                       args: object, args_sha256: str, project_root: str, project_key: str, manifest_hash: str,
                       reasons: list[dict[str, Any]], cost: Mapping[str, Any], flags: list[str], rationale: str,
                       toolset_version: str) -> dict[str, Any]:
        aid = stamp_id("apr", now_utc)
        req = {"v": FORMAT_VERSION, "approval_id": aid, "kind": "tool_call", "state": "pending",
               "created_utc": now_utc, "expires_utc": add_seconds(now_utc, ttl_s), "session_id": session_id,
               "client": client, "mode": mode, "tool": tool, "args": args, "args_sha256": args_sha256,
               "project_root": project_root, "project_key": project_key, "manifest_hash": manifest_hash,
               "reasons": list(reasons), "cost": dict(cost), "flags": sorted(flags), "rationale": rationale,
               "toolset_version": toolset_version}
        self._files.write_json_atomic(approval_rel(aid), req, kind="agent_approval_request")
        return req

    def mark_used(self, approval_id: str, *, now_utc: str, session_id: str, project_root: str,
                  run_id: str | None) -> None:
        self._files.write_json_atomic(approval_rel(approval_id, ".used"),
                                      {"v": FORMAT_VERSION, "approval_id": approval_id, "used_utc": now_utc,
                                       "session_id": session_id, "project_root": project_root, "run_id": run_id},
                                      kind="agent_approval_used")

    # -------------------------------------------------------------- 사람 요청(request_human_action)

    def write_human_request(self, *, now_utc: str, kind: str, summary: str, details: str, project_root: str | None,
                            project_key: str | None, run_id: str | None, stage_id: str | None,
                            case_ids: list[str], session_id: str, client: str) -> dict[str, Any]:
        rid = stamp_id("req", now_utc)
        req = {"v": FORMAT_VERSION, "request_id": rid, "kind": kind, "summary": summary, "details": details,
               "project_root": project_root, "project_key": project_key, "run_id": run_id, "stage_id": stage_id,
               "case_ids": list(case_ids), "created_utc": now_utc, "session_id": session_id, "client": client,
               "created_by": f"agent:{session_id}", "state": "pending"}
        self._files.write_json_atomic(request_rel(rid), req, kind="agent_human_request")
        return req


def check_approval(store: ApprovalStore, key: bytes | None, approval_id: str, *, tool: str, args_sha256: str,
                   project_key: str, manifest_hash: str, now_utc: str) -> ApprovalOutcome:
    """§9.9.3 확인 순서. 프로젝트가 다르면 인자보다 먼저 `mismatch_project`."""
    if not isinstance(approval_id, str) or not APPROVAL_ID_RE.fullmatch(approval_id):
        return ApprovalOutcome("bad_id")
    req = store.read_request(approval_id)
    if req is None:
        return ApprovalOutcome("missing")
    if req.get("project_key") != project_key:
        return ApprovalOutcome("mismatch_project", req)
    if req.get("tool") != tool or req.get("args_sha256") != args_sha256:
        return ApprovalOutcome("mismatch_args", req)
    dec = store.read_decision(approval_id)
    if dec is None:
        return ApprovalOutcome("pending", req)
    if dec.get("verdict") != "approved":
        return ApprovalOutcome("rejected", req, dec)
    if dec.get("manifest_hash") != manifest_hash:
        return ApprovalOutcome("stale", req, dec)
    try:
        live = utc_before(now_utc, str(dec.get("expires_utc")))
    except ValueError:
        return ApprovalOutcome("invalid", req, dec)
    if not live:
        return ApprovalOutcome("expired", req, dec)
    same = all(dec.get(k) == req.get(k) for k in ("tool", "args_sha256", "project_key", "manifest_hash"))
    if not same or dec.get("approval_id") != approval_id or not verify(key, dec):
        return ApprovalOutcome("invalid", req, dec)
    if store.is_used(approval_id):
        return ApprovalOutcome("used", req, dec)
    return ApprovalOutcome("ok", req, dec)
