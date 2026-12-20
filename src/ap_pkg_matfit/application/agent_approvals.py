"""에이전트 승인 요청·사람 요청·서명(단계 20 A2 §9.9). 파일은 사용자 설정 폴더(`agent/approvals/`·`agent/requests/`)에
둔다 — 프로젝트를 열지 않고도 생기고(GUI A4 "에이전트 요청" 목록이 한 곳에서 본다), 승인 키·정책·장부와 같은 "사람 영역"
이라 에이전트가 쓰기 도구로 고치는 프로젝트 폴더와 나뉜다. 프로젝트는 `project_root`·`project_key`로 묶는다.

- `approval_args_sha256`: 기본값을 채운 인자에서 `approval_id`·`rationale`·`expected_manifest_hash`를 뺀 canonical JSON
  SHA-256(감사 로그의 `args_sha256`과 다르다 — 승인을 받은 뒤 `approval_id`만 붙여 다시 부를 수 있게).
- `scope_sha256`(검증 뒤 수정 2026-12-18): 사람이 본 **평가된 계획**(도구가 정한 `scope`: 레시피 내용 SHA-256·계획 해시·
  해석한 프로필·solver_ref·executor·잡 수·Stage 평가 수 등)의 canonical JSON SHA-256. 인자가 같아도 레시피 내용·프로필·
  잡 수가 바뀌면 다른 값이라 그 승인으로 제출할 수 없다(`plan_changed`).
- 서명: HMAC-SHA256(키, canonical_json({purpose, `SIGNED_FIELDS`})) hex — 판정(`verdict`)·승인자·결정 시각·메모·
  `scope_sha256`·승인한 사유 코드(`reasons`)까지 서명한다(용도 문자열 `/2`, `/1` 결정은 서명이 맞지 않아 거부). 키는
  사용자 설정 폴더 `agent_approval.key`(GUI가 첫 승인 때 만든다, A4 — 서버는 읽기만). CLI 승인은 없다(§9.0).
- `check_approval`: §9.9.3 확인 순서(형식·요청 → 프로젝트·인자 → 계획 → 결정 → 판정 → manifest → 만료 → 서명 → 사용 표시
  → 지금 사유 ⊆ 승인한 사유).
- 재료 제안(단계 22 K5 §9.2·§9.4): `material_propose`가 같은 `agent/requests/`에 kind `material_proposal` 요청을 쓰고
  (`write_material_proposal`), GUI가 그 프로젝트·PKG의 `pending` 제안을 읽어(`material_proposals`) 사람이 적용·버리면
  상태를 바꾼다(`mark_request`, pending → applied | dismissed만). `AgentProposalInbox`는 그 묶음을 프로젝트 하나에 묶은
  포트 구현(`ports.ProposalInbox`, bootstrap이 `KnowledgeService.attach_proposals`로 연결)."""
from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import canonical_json

from .agent_policy import add_seconds, stamp_id, utc_before
from .ports import Clock, ProjectFiles

APPROVALS_DIR = "agent/approvals"
REQUESTS_DIR = "agent/requests"
PURPOSE = "matfit-agent-approval/2"
APPROVAL_ID_RE = re.compile(r"^apr-\d{8}T\d{6}Z-[0-9a-f]{6}$")
REQUEST_ID_RE = re.compile(r"^req-\d{8}T\d{6}Z-[0-9a-f]{6}$")
EXCLUDED_ARGS = ("approval_id", "rationale", "expected_manifest_hash")
SIGNED_FIELDS = ("approval_id", "verdict", "approver", "decided_utc", "note", "tool", "args_sha256", "project_key",
                 "manifest_hash", "scope_sha256", "reasons", "expires_utc")
BOUND_FIELDS = ("tool", "args_sha256", "project_key", "manifest_hash", "scope_sha256")   # 결정 == 요청이어야 하는 칸
REQUEST_KINDS = ("approve_material", "publish_card", "confirm_lock_warning", "change_acceptance", "replace_data",
                 "delete", "policy_change", "setup", "other")
MAX_REQUESTS_PER_SESSION = 20
FORMAT_VERSION = 1
PROPOSAL_KIND = "material_proposal"            # 단계 22 K5: 에이전트 재료 제안(사람이 [재료 추천] 창에서 적용)
PROPOSAL_STATES = ("pending", "applied", "dismissed")
MAX_PROPOSALS_LISTED = 200                    # GUI가 한 번에 읽는 최근 요청 파일 수(이름순 최신 먼저)


def approval_args_sha256(args: Mapping[str, Any]) -> str:
    """승인 대상 인자 해시(§9.9.1): `approval_id`·`rationale`·`expected_manifest_hash`를 뺀 canonical JSON SHA-256."""
    kept = {k: v for k, v in dict(args).items() if k not in EXCLUDED_ARGS}
    return hashlib.sha256(canonical_json(kept)).hexdigest()


def scope_sha256(scope: Mapping[str, Any]) -> str:
    """승인 범위(평가된 계획) 해시: `scope`의 canonical JSON SHA-256."""
    return hashlib.sha256(canonical_json(dict(scope))).hexdigest()


def reason_codes(reasons: object) -> list[str]:
    """요청 `reasons`([{code, …}]) 또는 코드 목록 → 정렬·중복 제거한 코드. 목록이 아니면 빈 것."""
    if not isinstance(reasons, (list, tuple)):
        return []
    out = set()
    for r in reasons:
        code = r.get("code") if isinstance(r, Mapping) else r
        if isinstance(code, str) and code:
            out.add(code)
    return sorted(out)


def _signed(key: str, value: object) -> object:
    if key == "reasons":
        return reason_codes(value)
    return "" if value is None else str(value)


def payload(fields: Mapping[str, Any]) -> bytes:
    """서명 대상 바이트: 용도 문자열 + `SIGNED_FIELDS`(값은 문자열, `reasons`는 정렬한 코드 목록)."""
    return canonical_json({"purpose": PURPOSE, **{k: _signed(k, fields.get(k)) for k in SIGNED_FIELDS}})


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
    """`check_approval` 결과. status: ok | bad_id | missing | mismatch_args | mismatch_project | plan_changed | pending |
    rejected | stale | expired | invalid | used | reasons_changed."""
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

    def is_decided(self, approval_id: str) -> bool:
        """결정 파일이 있다(읽을 수 없어도 있으면 결정된 것으로 — 새 요청으로 다시 쓰지 않게)."""
        try:
            return self._files.exists(approval_rel(approval_id, ".decision"))
        except MatfitError:
            return True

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

    def find_pending(self, *, tool: str, args_sha256: str, project_key: str, manifest_hash: str, scope_sha256: str,
                     reasons: Sequence[str], now_utc: str, undecided_only: bool = False) -> dict[str, Any] | None:
        """같은 호출(tool·args_sha256·project_key·manifest_hash·scope_sha256·사유 코드)의 대기 중 요청(사용 표시 없음·요청
        만료 전), 최신 먼저. `undecided_only` = 결정 파일이 없는 요청만(STALE·만료 뒤 새 요청 — 결정만 만료된 옛 요청 자신이나
        다른 결정된 요청을 "새 요청"으로 돌려주지 않게; 검증 뒤 수정 2026-12-18)."""
        want = (tool, args_sha256, project_key, manifest_hash, scope_sha256)
        codes = reason_codes(list(reasons))
        for aid in sorted(self._request_ids(), reverse=True):
            req = self.read_request(aid)
            if req is None or tuple(req.get(k) for k in BOUND_FIELDS) != want:
                continue
            if reason_codes(req.get("reasons")) != codes:
                continue
            if self.is_used(aid) or (undecided_only and self.is_decided(aid)):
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
                       scope: Mapping[str, Any], reasons: list[dict[str, Any]], cost: Mapping[str, Any],
                       flags: list[str], rationale: str, toolset_version: str) -> dict[str, Any]:
        aid = stamp_id("apr", now_utc)
        req = {"v": FORMAT_VERSION, "approval_id": aid, "kind": "tool_call", "state": "pending",
               "created_utc": now_utc, "expires_utc": add_seconds(now_utc, ttl_s), "session_id": session_id,
               "client": client, "mode": mode, "tool": tool, "args": args, "args_sha256": args_sha256,
               "project_root": project_root, "project_key": project_key, "manifest_hash": manifest_hash,
               "scope": dict(scope), "scope_sha256": scope_sha256(scope),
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

    # -------------------------------------------------------------- 재료 제안(단계 22 K5, material_propose)

    def write_material_proposal(self, *, now_utc: str, project_root: str, project_key: str, manifest_hash: str,
                                package_id: str, items: list[dict[str, Any]], session_id: str, client: str,
                                toolset_version: str) -> dict[str, Any]:
        """제안 요청 파일 하나(`agent/requests/<req-…>.json`, A2 사람 요청 형식 + kind `material_proposal`)."""
        rid = stamp_id("req", now_utc)
        mats = ", ".join(str(i.get("material")) for i in items[:5]) + (" …" if len(items) > 5 else "")
        req = {"v": FORMAT_VERSION, "request_id": rid, "kind": PROPOSAL_KIND,
               "summary": f"재료 제안 {len(items)}건({package_id}: {mats}) — 사람 확인 필요",
               "details": "", "project_root": project_root, "project_key": project_key, "run_id": None,
               "stage_id": None, "case_ids": [], "created_utc": now_utc, "session_id": session_id, "client": client,
               "created_by": f"agent:{session_id}", "state": "pending", "package_id": package_id,
               "manifest_hash": manifest_hash, "toolset_version": toolset_version, "items": list(items)}
        self._files.write_json_atomic(request_rel(rid), req, kind="agent_human_request")
        return req

    def _request_files(self) -> list[str]:
        lister = getattr(self._files, "list_names", None)
        if lister is None:
            return []
        out = []
        for rel in lister(REQUESTS_DIR, "req-"):
            name = rel.rsplit("/", 1)[-1]
            if name.endswith(".json") and REQUEST_ID_RE.fullmatch(name[:-5]):
                out.append(name[:-5])
        return out

    def read_human_request(self, request_id: str) -> dict[str, Any] | None:
        return self._read(request_rel(request_id)) if REQUEST_ID_RE.fullmatch(request_id or "") else None

    def material_proposals(self, project_key: str, package_id: str | None = None,
                           states: Sequence[str] = ("pending",)) -> list[dict[str, Any]]:
        """그 프로젝트(`project_key`)의 재료 제안 요청(최신 먼저, 최근 `MAX_PROPOSALS_LISTED`개 파일 안에서). `package_id`를
        주면 그 PKG만. 형식이 아닌 파일(kind·items 없음)은 건너뛴다 — 내용 검사는 적용하는 쪽이 다시 한다."""
        out = []
        for rid in sorted(self._request_files(), reverse=True)[:MAX_PROPOSALS_LISTED]:
            req = self.read_human_request(rid)
            if (req is None or req.get("kind") != PROPOSAL_KIND or req.get("project_key") != project_key
                    or req.get("state") not in states or not isinstance(req.get("items"), list)):
                continue
            if package_id is not None and req.get("package_id") != package_id:
                continue
            out.append(req)
        return out

    def mark_request(self, request_id: str, state: str, *, now_utc: str, by: str = "user") -> dict[str, Any]:
        """사람이 처리한 제안: pending → applied | dismissed(이미 처리된 요청·없는 요청은 MatfitError)."""
        if state not in PROPOSAL_STATES[1:]:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"제안 상태는 applied|dismissed: {state!r}")
        req = self.read_human_request(request_id)
        if req is None:
            raise MatfitError(ErrorCode.NOT_FOUND, f"요청 없음: {request_id}")
        if req.get("state") != "pending":
            raise MatfitError(ErrorCode.INVALID_STATE, f"이미 처리된 요청: {request_id} ({req.get('state')})")
        rec = {**req, "state": state, "decided_utc": now_utc, "decided_by": by}
        self._files.write_json_atomic(request_rel(request_id), rec, kind="agent_human_request")
        return rec


class AgentProposalInbox:
    """프로젝트 하나에 묶은 에이전트 재료 제안함(`ports.ProposalInbox` 구현, 단계 22 K5 §9.4). 파일은 사용자 설정 폴더
    `agent/requests/`(에이전트 서버와 같은 곳). GUI·서비스는 이 객체만 본다."""

    def __init__(self, files: ProjectFiles, project_key: str, clock: Clock | None = None) -> None:
        self._store = ApprovalStore(files, clock)
        self._key = project_key
        self._clock = clock

    def pending(self, package_id: str | None = None) -> list[dict[str, Any]]:
        try:
            return self._store.material_proposals(self._key, package_id)
        except (MatfitError, OSError, ValueError):
            return []

    def mark(self, request_id: str, state: str) -> None:
        now = str(self._clock.now_utc()) if self._clock is not None else ""
        self._store.mark_request(request_id, state, now_utc=now)


def check_approval(store: ApprovalStore, key: bytes | None, approval_id: str, *, tool: str, args_sha256: str,
                   project_key: str, manifest_hash: str, scope_sha256: str, reasons: Sequence[str],
                   now_utc: str) -> ApprovalOutcome:
    """§9.9.3 확인 순서(검증 뒤 수정 2026-12-18). 프로젝트가 다르면 인자보다 먼저 `mismatch_project`. 인자가 같아도
    평가된 계획(`scope_sha256`)이 요청과 다르면 결정을 보기 전에 `plan_changed`. 서명은 판정·승인자·결정 시각·메모·계획·
    승인한 사유까지 덮고, 결정의 묶는 칸(`BOUND_FIELDS`)·사유 코드는 요청과 같아야 한다. 마지막으로 지금 사유(`reasons`)가
    승인한 사유 안에 있어야 한다(아니면 `reasons_changed`)."""
    if not isinstance(approval_id, str) or not APPROVAL_ID_RE.fullmatch(approval_id):
        return ApprovalOutcome("bad_id")
    req = store.read_request(approval_id)
    if req is None:
        return ApprovalOutcome("missing")
    if req.get("project_key") != project_key:
        return ApprovalOutcome("mismatch_project", req)
    if req.get("tool") != tool or req.get("args_sha256") != args_sha256:
        return ApprovalOutcome("mismatch_args", req)
    if req.get("scope_sha256") != scope_sha256:
        return ApprovalOutcome("plan_changed", req)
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
    approved = dec.get("reasons")
    same = (all(dec.get(k) == req.get(k) for k in BOUND_FIELDS) and isinstance(approved, list)
            and reason_codes(approved) == reason_codes(req.get("reasons")) and len(reason_codes(approved)) > 0)
    if not same or dec.get("approval_id") != approval_id or not verify(key, dec):
        return ApprovalOutcome("invalid", req, dec)
    if store.is_used(approval_id):
        return ApprovalOutcome("used", req, dec)
    if not set(reasons) <= set(reason_codes(approved)):
        return ApprovalOutcome("reasons_changed", req, dec)
    return ApprovalOutcome("ok", req, dec)
