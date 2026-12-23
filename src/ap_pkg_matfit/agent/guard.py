"""쓰기 도구 공통 순서(단계 20 A2 §9.4): 쓰기 가드·비용 승인 입구·입력 경로 검사·에이전트 실행 기록.

레지스트리(§9.4 1~3단계: 모드·등급 → 인자·기본값 → 감사 시작 줄)를 지난 핸들러가 이 모듈로 4~7단계를 한다.

- `hold(ctx, app, expected_hash)` / `write_project(ctx, args)`(4단계): `app.project_service.hold_lock()`(5 s) 안에서
  **전환 검사**(§9.6.5: 세션 안에서 프로젝트를 바꿨으면 `expected_hash`가 지금 프로젝트를 연 뒤 발급된 값인지) → 지금
  `manifest_hash()` == `expected_hash`. 블록(핸들러 본문)이 끝날 때까지 잠금을 쥔다(같은 프로세스 재진입 가능).
- `budget(ctx, app, CostRequest)`(5~6단계, 비용 도구만): 사용자 설정 폴더 예산 잠금(`host.budget_lock`, 5 s) 안에서
  비용 추정 → 정책 판정(§9.8.4) → 승인 확인(§9.9.3) → 장부 `charge` → 블록(서비스 호출) → 성공이면 `bind`·승인 `used`,
  실패면 `release`. `ensure_worker`는 블록 밖(예산 잠금 해제 뒤)에서 부른다. 승인은 인자만이 아니라 평가된 계획
  (`approval_scope(req)`: 도구가 준 `scope` + 프로필·solver_ref·executor·잡 수·Stage 평가 수)에 묶인다.
- 잠금 순서는 언제나 프로젝트 잠금 → 예산 잠금(예산 잠금을 쥔 채 프로젝트 잠금을 잡지 않는다).
- `record_agent_run`·`add_agent_charge`·`require_agent_run`(7단계·§9.8.5): 실행 출처 `runs/<id>/agent.json`.
- `input_path`(§9.8.6), `budget_status`(`server_info.budget`).

사용 예(P4 `run_submit`)::

    app = ctx.app
    with guard.hold(ctx, app, args["expected_manifest_hash"]):
        plan, profile, issues = app.run_service.compile_plan(...)
        req = guard.CostRequest("run_submit", args, profile, agent_policy.plan_jobs(plan, profile),
                                agent_policy.stage_evaluations(plan))
        with guard.budget(ctx, app, req) as charge:
            run_id = app.run_service.submit(...)
            charge.bind(run_id)
    app.run_service.ensure_worker()
    guard.record_agent_run(ctx, app, run_id, tool="run_submit", charge=charge, profile=profile, ...)
"""
from __future__ import annotations

import re
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from ap_pkg_matfit.application import agent_policy as P
from ap_pkg_matfit.application.agent_approvals import (
    ApprovalStore, approval_args_sha256, check_approval, scope_sha256,
)
from ap_pkg_matfit.application.ports import ExecutionProfile
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError

from . import TOOLSET_VERSION
from .audit import truncate_args
from .messages import internal_error
from .registry import manifest_hash_of
from .spec import CallInfo, ToolContext
from .workspace import path_key

HASH_KEY = "expected_manifest_hash"
HASH_RE = re.compile(r"^[0-9a-f]{64}$")
AGENT_RUN_VERSION = 1
CONFLICT_HINT = ("project_overview",)
APPROVAL_HINT = ("journal_note", "request_human_action")
HUMAN_HINT = ("request_human_action",)


class GuardError(MatfitError):
    """봉투 `hint`를 도구 정의와 무관하게 정하는 오류(레지스트리는 `hint` 속성을 먼저 본다)."""

    def __init__(self, code: ErrorCode, message: str, *, hint: Sequence[str] = (), retryable: bool | None = None,
                 detail: tuple[tuple[str, Any], ...] = (), issues: tuple[Issue, ...] = ()) -> None:
        super().__init__(code, message, retryable=retryable, detail=detail, issues=issues)
        self.hint = tuple(hint)


def hinted(e: MatfitError, hint: Sequence[str] | None, **detail: Any) -> MatfitError:
    """같은 코드·메시지·issues·retryable에 hint와 detail(덮어쓰기·추가)을 붙인 오류. hint None = 도구 정의 hints."""
    pairs = dict(e.detail)
    pairs.update(detail)
    items = tuple(pairs.items())
    if hint is None:
        return MatfitError(e.code, e.message, retryable=e.retryable, detail=items, issues=e.issues)
    return GuardError(e.code, e.message, hint=hint, retryable=e.retryable, detail=items, issues=e.issues)


def _now(ctx: ToolContext) -> str:
    clock = ctx.workspace.clock()
    if clock is not None:
        return str(clock.now_utc())
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _info(ctx: ToolContext) -> CallInfo:
    """레지스트리가 붙인 호출 기록(없으면 버리는 새 기록 — 레지스트리 밖에서 직접 부른 경우)."""
    if ctx.call_info is None:
        object.__setattr__(ctx, "call_info", CallInfo())
    return ctx.call_info  # type: ignore[return-value]


def root_of(app: Any) -> str:
    return str(Path(app.project_root).resolve())


# ---------------------------------------------------------------- 4단계: 프로젝트 잠금·전환·기대 해시

def check_hash_arg(value: object, path: str = HASH_KEY) -> str:
    """`expected_manifest_hash` 형식(64 hex, 소문자). 아니면 INVALID_INPUT."""
    if not isinstance(value, str) or not HASH_RE.fullmatch(value):
        msg = "64자리 소문자 16진수여야 합니다(manifest_hash) — project_open·project_overview·직전 쓰기 결과의 값을 쓰세요"
        raise GuardError(ErrorCode.INVALID_INPUT, f"{path}: {msg}", hint=CONFLICT_HINT,
                         issues=(Issue(ErrorCode.INVALID_INPUT, path, msg),))
    return value


def _switched(ctx: ToolContext, app: Any, expected_hash: str) -> MatfitError:
    ws = ctx.workspace
    return GuardError(
        ErrorCode.CONFLICT,
        "이번 대화에서 프로젝트를 바꾼 뒤에는 지금 프로젝트를 연 뒤 받은 값(manifest_hash)만 쓸 수 있습니다. "
        "project_overview로 이 프로젝트의 값을 다시 받으세요", hint=CONFLICT_HINT, retryable=False,
        detail=(("reason", "project_switched"), ("expected_hash", expected_hash), ("project_root", root_of(app)),
                ("opened_epoch", str(ws.epoch))))


@contextmanager
def hold(ctx: ToolContext, app: Any, expected_hash: str | None) -> Iterator[None]:
    """§9.4 4단계. `expected_hash`가 None이면(해시 없는 쓰기 도구는 보통 이것을 부르지 않는다) 잠금만."""
    if expected_hash is not None:
        check_hash_arg(expected_hash)
    ps = app.project_service
    with ExitStack() as stack:
        try:
            stack.enter_context(ps.hold_lock())
        except MatfitError as e:            # CONFLICT lock_timeout(retryable, hint 없음)
            raise hinted(e, (), project_root=root_of(app)) from None
        if expected_hash is not None:
            ws = ctx.workspace
            if ws.epoch >= 1 and not ws.is_issued(expected_hash):
                raise _switched(ctx, app, expected_hash)
            current = manifest_hash_of(app)
            if current != expected_hash:
                raise GuardError(
                    ErrorCode.CONFLICT,
                    "그사이 GUI 등에서 프로젝트가 바뀌었습니다(expected_manifest_hash 불일치). project_overview로 다시 읽은 뒤 하세요",
                    hint=CONFLICT_HINT, retryable=False,
                    detail=(("reason", "hash_mismatch"), ("expected_hash", expected_hash),
                            ("current_hash", current), ("path", "project.json"), ("project_root", root_of(app))))
        yield


@contextmanager
def write_project(ctx: ToolContext, args: Mapping[str, Any], hash_key: str = HASH_KEY) -> Iterator[Any]:
    """해시가 있는 쓰기 도구의 4단계: 열린 프로젝트를 한 번 잡고(`ctx.app`) 잠금·전환·해시를 확인한 채 App을 준다."""
    app = ctx.app
    with hold(ctx, app, check_hash_arg(args.get(hash_key), hash_key)):
        yield app


def result_meta(app: Any) -> dict[str, Any]:
    """쓰기 도구 결과에 넣는 `manifest_hash`(지금 해시)·`project_root`(§9.3.3)."""
    return {"manifest_hash": manifest_hash_of(app), "project_root": root_of(app)}


# ---------------------------------------------------------------- 5~6단계: 비용 승인 입구

@dataclass
class CostRequest:
    """비용 도구 호출 하나(§9.8.3)."""
    tool: str
    args: Mapping[str, Any]                  # 채워진 인자(approval_id·rationale·expected_manifest_hash 포함)
    profile: ExecutionProfile
    jobs: int
    stage_evaluations: tuple[int, ...] = ()
    run_id: str | None = None                # run_resume 대상(장부 charge.run_id, 동시 실행 셈에서 뺌)
    flags: tuple[str, ...] = ()
    profile_only: bool = False               # run_submit model_only: 허용 프로필 검사만(예산 검사 없음)
    scope: Mapping[str, Any] = field(default_factory=dict)   # 승인을 묶는 계획 내용(레시피 SHA-256·동결 계획 해시 등)


def approval_scope(req: CostRequest) -> dict[str, Any]:
    """승인 범위 = 사람이 본 평가된 계획(검증 뒤 수정 2026-12-18): 도구가 준 `scope`(레시피 내용 SHA-256·부모·재개 실행
    동결 계획 해시·연구 해시 등 — 프로젝트 상태는 `manifest_hash`가 따로 묶으므로 넣지 않는다) + 해석한 실행 프로필
    (`profile_id`·`solver_ref`·`executor`)·잡 수·Stage 평가 수·`profile_only`. 요청의 `scope`로 남고 그 해시
    (`scope_sha256`)를 결정이 서명한다 — 승인을 쓸 때 다시 계산해 같아야 한다."""
    p = req.profile
    return {**{str(k): v for k, v in dict(req.scope).items()}, "profile_id": p.profile_id,
            "solver_ref": p.solver_ref, "executor": p.executor, "jobs": int(req.jobs),
            "stage_evaluations": [int(x) for x in req.stage_evaluations], "profile_only": bool(req.profile_only)}


@dataclass
class Charge:
    """예산 입구를 통과한 호출. 블록 안에서 새 실행을 만들었으면 `bind(run_id)`."""
    charge_id: str
    cost: P.Cost
    verdict: P.Verdict
    approval_id: str | None = None
    run_id: str | None = None
    policy: dict[str, Any] = field(default_factory=dict)

    def bind(self, run_id: str) -> None:
        self.run_id = str(run_id)


def _closed(info: CallInfo, load: P.PolicyLoad) -> MatfitError:
    info.policy = {"verdict": "denied", "reasons": ["POLICY_INVALID"]}
    return hinted(load.denied(), HUMAN_HINT)


@contextmanager
def _budget_lock(lock: Any, app: Any) -> Iterator[None]:
    with ExitStack() as stack:
        try:
            stack.enter_context(lock.hold(P_LOCK_TIMEOUT_S))
        except MatfitError as e:
            if e.code != ErrorCode.CONFLICT:
                raise
            d = dict(e.detail)
            raise GuardError(ErrorCode.CONFLICT, f"다른 AI 에이전트 서버가 실행을 요청하는 중이라 기다리다 시간이 지났습니다(허용 한도 기록 잠금): {e.message}",
                             hint=(), retryable=True,
                             detail=(("reason", "budget_lock_timeout"), ("waited_s", str(d.get("waited_s", ""))),
                                     ("lock_path", str(d.get("lock_path", P.BUDGET_LOCK_REL))),
                                     ("holder", str(d.get("holder", ""))), ("project_root", root_of(app)))) from None
        yield


P_LOCK_TIMEOUT_S = 5.0          # 예산 잠금 대기(프로젝트 잠금과 같은 값, §9.8.5)


def run_refs(ctx: ToolContext, app: Any, refs: Sequence[tuple[str, str]]) -> list[P.RunRef]:
    """장부의 (project_root, run_id) → 상태. 지금 열린 프로젝트는 그 App의 RunStore, 다른 프로젝트는 호스트가 실행
    색인을 읽기 전용으로 읽는다(못 읽으면 None)."""
    here = path_key(app.project_root) if app is not None else None
    others = [(r, i) for r, i in refs if path_key(r) != here]
    states: Mapping[Any, Any] = {}
    fn = getattr(ctx.workspace.host, "run_states", None)
    if others and fn is not None:
        try:
            states = fn(others)
        except Exception:  # noqa: BLE001 - 못 읽으면 None(셈에서 뺀다)
            states = {}
    out = []
    for root, rid in refs:
        status: str | None
        if here is not None and path_key(root) == here:
            try:
                status = str(app.run_service.status(rid).status)
            except Exception:  # noqa: BLE001
                status = None
        else:
            v = states.get((root, rid))
            status = None if v is None else str(v)
        out.append(P.RunRef(root, rid, status))
    return out


def _needs_approval(message: str, reason: str, approval_id: str, path: str, codes: Sequence[str],
                    root: str, executor: str = "", previous: str | None = None) -> GuardError:
    detail: list[tuple[str, Any]] = [("reason", reason), ("approval_id", approval_id), ("request_path", path),
                                     ("reasons", list(codes)), ("project_root", root)]
    if previous:
        detail.append(("previous_approval_id", previous))
    if executor == P.REMOTE_EXECUTOR:
        detail.append(("executor", executor))
    return GuardError(ErrorCode.NEEDS_APPROVAL, message, hint=APPROVAL_HINT, retryable=False, detail=tuple(detail))


def _approve(ctx: ToolContext, app: Any, req: CostRequest, verdict: P.Verdict, cost: P.Cost, load: P.PolicyLoad,
             files: Any, now: str) -> str:
    """§9.8.4 4단계·§9.9.3: 유효한 승인이 이번 호출을 덮으면 그 approval_id, 아니면 NEEDS_APPROVAL(요청 파일)·거부."""
    info = _info(ctx)
    host = ctx.workspace.host
    store = ApprovalStore(files, ctx.workspace.clock())
    root = root_of(app)
    key_store = getattr(host, "approval_keys", None)
    args_sha = approval_args_sha256(req.args)
    project_key = path_key(root)
    mhash = manifest_hash_of(app)
    scope = approval_scope(req)
    scope_sha = scope_sha256(scope)
    codes = [r.code for r in verdict.reasons]
    session = ctx.session

    def new_request() -> dict[str, Any]:
        out = store.create_request(
            now_utc=now, ttl_s=load.policy.approval_ttl_s, session_id=session.session_id, client=session.client,
            mode=str(session.mode), tool=req.tool, args=truncate_args(dict(req.args)), args_sha256=args_sha,
            project_root=root, project_key=project_key, manifest_hash=mhash, scope=scope,
            reasons=[r.as_dict() for r in verdict.reasons], cost=cost.as_dict(), flags=list(req.flags),
            rationale=str(req.args.get("rationale") or "")[:500], toolset_version=TOOLSET_VERSION)
        info.add_created("approval_request", out["approval_id"])
        return out

    def pending_or_new(undecided_only: bool = False) -> dict[str, Any]:
        found = store.find_pending(tool=req.tool, args_sha256=args_sha, project_key=project_key, manifest_hash=mhash,
                                   scope_sha256=scope_sha, reasons=codes, now_utc=now, undecided_only=undecided_only)
        rec = found or new_request()
        info.approval_id = rec["approval_id"]
        return rec

    def request_path(approval_id: str) -> str:
        return store.abs_path(f"agent/approvals/{approval_id}.json")

    aid = req.args.get("approval_id")
    if not aid:
        rec = pending_or_new()
        raise _needs_approval(
            f"허용 한도를 넘어 사람 승인이 필요합니다({', '.join(codes)}). 승인 요청 {rec['approval_id']}을 만들었습니다. "
            "사람에게 알리고 기다리세요(승인은 GUI에서만 할 수 있습니다)", "BUDGET", rec["approval_id"],
            request_path(rec["approval_id"]), codes, root, verdict.executor)
    key = key_store.read() if key_store is not None else None
    out = check_approval(store, key, str(aid), tool=req.tool, args_sha256=args_sha, project_key=project_key,
                         manifest_hash=mhash, scope_sha256=scope_sha, reasons=codes, now_utc=now)
    info.approval_id = str(aid)
    st = out.status
    if st == "ok":
        return str(aid)
    if st in ("plan_changed", "reasons_changed"):
        rec = pending_or_new()
        why = ("승인 요청 뒤 계획(계획 파일 내용·솔버 실행 설정·해석 수·단계별 시도 횟수)이 바뀌어" if st == "plan_changed"
               else f"승인하지 않은 허용 한도 사유가 새로 생겨({', '.join(codes)})")
        raise _needs_approval(
            f"{why} 승인 {aid}으로 실행할 수 없습니다. 지금 계획의 승인 요청 {rec['approval_id']}을 만들었습니다(사람에게 "
            "다시 승인을 요청하세요)", "PLAN_CHANGED" if st == "plan_changed" else "REASONS_CHANGED",
            rec["approval_id"], request_path(rec["approval_id"]), codes, root, verdict.executor, previous=str(aid))
    if st == "bad_id":
        raise GuardError(ErrorCode.INVALID_INPUT, f"승인 번호(approval_id) 형식이 맞지 않습니다: {aid!r}", hint=(),
                         issues=(Issue(ErrorCode.INVALID_INPUT, "approval_id", "apr-<yyyymmddThhmmss>Z-<6 hex>"),))
    if st == "missing":
        raise GuardError(ErrorCode.NOT_FOUND, f"승인 요청을 찾을 수 없습니다: {aid}", hint=(),
                         issues=(Issue(ErrorCode.NOT_FOUND, "approval_id", "승인 요청 파일 없음"),))
    if st == "mismatch_project":
        other = str((out.request or {}).get("project_root") or "")
        raise GuardError(ErrorCode.INVALID_INPUT, f"승인 {aid}은 다른 프로젝트의 요청입니다: {other}", hint=(),
                         detail=(("reason", "approval_project_mismatch"), ("project_root", other)),
                         issues=(Issue(ErrorCode.INVALID_INPUT, "approval_id", "다른 프로젝트의 승인"),))
    if st == "mismatch_args":
        raise GuardError(ErrorCode.INVALID_INPUT, f"승인 {aid}은 이 호출(도구·인자)에 대한 것이 아닙니다", hint=(),
                         detail=(("reason", "approval_args_mismatch"), ("project_root", root)),
                         issues=(Issue(ErrorCode.INVALID_INPUT, "approval_id", "도구·인자가 승인 요청과 다름"),))
    if st == "pending":
        raise _needs_approval(f"승인 {aid}을 아직 사람이 결정하지 않았습니다 — 기다리세요", "PENDING", str(aid),
                              request_path(str(aid)), codes, root, verdict.executor)
    if st == "rejected":
        raise GuardError(ErrorCode.APPROVAL_DENIED, f"사람이 승인 {aid}을 거절했습니다", hint=HUMAN_HINT,
                         detail=(("reason", "APPROVAL_REJECTED"), ("approval_id", str(aid)), ("project_root", root)))
    if st in ("stale", "expired"):
        rec = pending_or_new(undecided_only=True)      # 같은 옛 ID로 거듭 불러도 새 요청은 하나(검증 뒤 수정 2026-12-18)
        why = ("승인 뒤 프로젝트가 바뀌어" if st == "stale" else "승인 기한이 지나")
        raise _needs_approval(f"{why} 승인 {aid}을 쓸 수 없습니다 — 새 승인 요청 {rec['approval_id']}을 만들었습니다",
                              "APPROVAL_STALE" if st == "stale" else "APPROVAL_EXPIRED", rec["approval_id"],
                              request_path(rec["approval_id"]), codes, root, verdict.executor)
    reason = "APPROVAL_USED" if st == "used" else "APPROVAL_INVALID"
    msg = (f"승인 {aid}은 이미 썼습니다(한 번만 쓸 수 있음)" if st == "used"
           else f"승인 {aid}의 서명·내용이 맞지 않습니다(승인 결정 파일이나 프로젝트 파일을 직접 고쳤거나 승인 키가 없음)")
    raise GuardError(ErrorCode.POLICY_DENIED, msg, hint=HUMAN_HINT,
                     detail=(("reason", reason), ("approval_id", str(aid)), ("project_root", root)))


@contextmanager
def budget(ctx: ToolContext, app: Any, req: CostRequest) -> Iterator[Charge]:
    """§9.4 5~6단계. 블록 = 서비스 호출(새 실행이면 `charge.bind(run_id)`). 블록이 예외로 끝나면 장부 `release` 뒤 그
    예외를 그대로. 성공하면 `bind`(못 쓰면 warning `ledger_bind_failed`)와 승인 `used` 표시(못 쓰면 INTERNAL — 서비스
    결과는 이미 반영). 모두 예산 잠금 안에서 한다(두 서버가 같은 한도·같은 승인을 동시에 쓰지 못하게)."""
    info = _info(ctx)
    host = ctx.workspace.host
    root = root_of(app)
    lock = getattr(host, "budget_lock", None)
    source = getattr(host, "agent_policy", None)
    files = getattr(host, "agent_files", None)
    appender = getattr(host, "line_appender", None)
    if host is None or lock is None or source is None or files is None or appender is None:
        raise _closed(info, P.load_policy(None))
    with _budget_lock(lock, app):
        now = _now(ctx)
        load = P.load_policy(source)
        if not load.ok:
            raise _closed(info, load)
        job_s = None
        if req.jobs > 0 and not req.profile_only:
            job_s = P.job_seconds(app.run_service, getattr(app, "project_files", None), req.profile.profile_id)
        cost = P.estimate(req.jobs, req.profile, job_s)
        info.cost = cost.as_dict()
        totals = P.ledger_totals(P.read_ledger(files), ctx.session.session_id, now)
        refs = run_refs(ctx, app, totals.runs)
        verdict = P.evaluate(load, req.profile, cost, req.stage_evaluations, totals, refs,
                             exclude=(root, req.run_id) if req.run_id else None, profile_only=req.profile_only)
        info.policy = verdict.summary()
        if verdict.error is not None:
            reason = dict(verdict.error.detail).get("reason")
            raise hinted(verdict.error, ("run_wait",) if reason == "CONCURRENT_RUNS" else HUMAN_HINT,
                         project_root=root)
        approval_id = None
        if verdict.reasons:
            info.policy = {"verdict": "needs_approval", "reasons": [r.code for r in verdict.reasons]}
            approval_id = _approve(ctx, app, req, verdict, cost, load, files, now)
            info.policy = {"verdict": "allowed", "reasons": [r.code for r in verdict.reasons]}
        charge_id = P.stamp_id("chg", now)
        rec = P.charge_record(charge_id=charge_id, time_utc=now, session_id=ctx.session.session_id,
                              client=ctx.session.client, tool=req.tool, project_root=root, run_id=req.run_id,
                              profile=req.profile, jobs=req.jobs, approval_id=approval_id)
        try:
            appender.append_line(P.LEDGER_REL, P.ledger_line(rec))
        except Exception as e:  # noqa: BLE001 - 장부를 못 쓰면 제출하지 않는다(닫힌 쪽)
            why = e.message if isinstance(e, MatfitError) else f"{type(e).__name__}: {e}"
            raise MatfitError(ErrorCode.INTERNAL, internal_error(f"ledger_write_failed: {why}")[:300]) from e
        info.charge_id = charge_id
        charge = Charge(charge_id, cost, verdict, approval_id, policy=dict(info.policy or {}))
        try:
            yield charge
        except BaseException as e:
            try:
                appender.append_line(P.LEDGER_REL, P.ledger_line(P.release_record(
                    charge_id, _now(ctx), f"{type(e).__name__}: {getattr(e, 'message', e)}")))
            except Exception:  # noqa: BLE001 - 못 쓰면 그대로 둔다(예산을 더 센 쪽 = 닫힌 쪽)
                pass
            raise
        if charge.run_id:
            if info.run_id is None:
                info.run_id = charge.run_id
            try:
                appender.append_line(P.LEDGER_REL, P.ledger_line(P.bind_record(charge_id, _now(ctx), charge.run_id)))
            except Exception as e:  # noqa: BLE001 - 실행은 이미 있음(잡 수는 charge로 이미 셈)
                info.warnings.append(f"ledger_bind_failed: {getattr(e, 'message', e)}")
        if approval_id:
            try:
                ApprovalStore(files).mark_used(approval_id, now_utc=_now(ctx), session_id=ctx.session.session_id,
                                               project_root=root, run_id=charge.run_id or req.run_id)
            except Exception as e:  # noqa: BLE001
                raise MatfitError(ErrorCode.INTERNAL, internal_error(f"approval_used_write_failed: {getattr(e, 'message', e)}; "
                                                 f"작업 결과는 이미 반영됨: run_id={charge.run_id or req.run_id}")[:300]) from e


# ---------------------------------------------------------------- 7단계: 에이전트 실행 기록(§9.8.5)

def agent_run_rel(run_id: str) -> str:
    return f"runs/{run_id}/agent.json"


def _files(app: Any) -> Any:
    files = getattr(app, "project_files", None)
    if files is None:
        raise MatfitError(ErrorCode.INTERNAL, internal_error("project_files가 없음"))
    return files


def read_agent_run(app: Any, run_id: str) -> dict[str, Any] | None:
    """`runs/<id>/agent.json`(없거나 못 읽으면 None)."""
    files = _files(app)
    rel = agent_run_rel(run_id)
    try:
        data = files.read_json(rel) if files.exists(rel) else None
    except (MatfitError, ValueError, OSError):
        return None
    return data if isinstance(data, dict) else None


def require_agent_run(app: Any, run_id: str) -> dict[str, Any]:
    """에이전트 실행만(§9.14 D2 — 어느 에이전트 세션이 만들었든). 사람 실행이면 POLICY_DENIED `NOT_AGENT_RUN`."""
    rec = read_agent_run(app, run_id)
    if rec is None:
        raise GuardError(ErrorCode.POLICY_DENIED,
                         f"{run_id}은 사람이 시작한 실행이라 에이전트가 취소·재개·결과 확정을 할 수 없습니다",
                         hint=HUMAN_HINT, detail=(("reason", "NOT_AGENT_RUN"), ("run_id", run_id)))
    return rec


def record_agent_run(ctx: ToolContext, app: Any, run_id: str, *, tool: str, charge: Charge | None,
                     profile: ExecutionProfile | None = None, recipe_path: str | None = None,
                     flags: Sequence[str] = ()) -> dict[str, Any]:
    """새 실행 출처 `runs/<id>/agent.json`(§9.8.5)·`ctx.call_info.created` run. 못 쓰면 INTERNAL(실행은 이미 있음)."""
    info = _info(ctx)
    rec = {"v": AGENT_RUN_VERSION, "run_id": run_id, "created_by": f"agent:{ctx.session.session_id}",
           "session_id": ctx.session.session_id, "client": ctx.session.client, "tool": tool,
           "created_utc": _now(ctx), "recipe_path": recipe_path,
           "profile_id": None if profile is None else profile.profile_id,
           "solver_ref": None if profile is None else profile.solver_ref,
           "charge_ids": [] if charge is None else [charge.charge_id], "flags": sorted(set(flags))}
    info.run_id = info.run_id or run_id
    info.add_created("run", run_id)
    try:
        _files(app).write_json_atomic(agent_run_rel(run_id), rec, kind="agent_run")
    except MatfitError as e:
        raise MatfitError(ErrorCode.INTERNAL, internal_error(f"agent_run_write_failed: {e.message}; 실행 {run_id}은 이미 만들어짐")[:300]) \
            from e
    return rec


def add_agent_charge(ctx: ToolContext, app: Any, run_id: str, charge_id: str) -> dict[str, Any]:
    """`run_resume`: 그 실행 `agent.json`의 `charge_ids`에 하나 더한다."""
    rec = require_agent_run(app, run_id)
    ids = [str(x) for x in rec.get("charge_ids") or [] if isinstance(x, str)]
    if charge_id not in ids:
        ids.append(charge_id)
    rec = {**rec, "charge_ids": ids}
    try:
        _files(app).write_json_atomic(agent_run_rel(run_id), rec, kind="agent_run")
    except MatfitError as e:
        raise MatfitError(ErrorCode.INTERNAL, internal_error(f"agent_run_write_failed: {e.message}")[:300]) from e
    return rec


# ---------------------------------------------------------------- 입력 경로·정책 상태

def policy(ctx: ToolContext) -> P.PolicyLoad:
    """정책을 지금 다시 읽는다(호출마다 — 사람이 고친 값이 서버 재시작 없이 반영, §9.8.2)."""
    return P.load_policy(getattr(ctx.workspace.host, "agent_policy", None))


def input_path(ctx: ToolContext, app: Any, raw: str) -> Path:
    """외부 입력 파일 경로 검사(§9.8.6, `data_preview_table`·`data_import`): 열린 프로젝트 폴더(`.runtime`·`runs`·`agent`·
    `.gemini` 제외) ∪ 정책 `input_dirs`. 아니면 POLICY_DENIED `INPUT_DIR`(hint request_human_action)."""
    try:
        return P.check_input_path(raw, app.project_root, policy(ctx))
    except MatfitError as e:
        if e.code == ErrorCode.POLICY_DENIED:
            raise hinted(e, HUMAN_HINT) from None
        raise


def budget_status(ctx: ToolContext) -> dict[str, Any]:
    """`server_info.data.budget`(§9.8 끝, 열린 프로젝트 없이도). 읽기만 한다."""
    host = ctx.workspace.host
    st = P.BudgetStatus()
    if host is None:
        st.error = "허용 기준·사용 기록을 읽을 수 없습니다(앱에 연결되지 않은 상태)"
        return st.as_dict()
    load = policy(ctx)
    settings_dir = getattr(host, "settings_dir", None)
    if settings_dir is not None:
        st.ledger_path = str(Path(settings_dir) / P.LEDGER_REL)
        st.approvals_dir = str(Path(settings_dir) / "agent" / "approvals")
    st.policy_path = load.path
    st.error = load.error
    st.solvers = [k for k, _ in load.policy.solvers]
    st.profiles = [k for k, _ in load.policy.profiles]
    st.input_dirs_n = len(load.policy.input_dirs)
    recent = _listed(host, "recent_projects")
    pinned = _listed(host, "pinned_projects")
    st.project_dirs = list(P.project_parents(load, recent, pinned))[:20]
    st.max_concurrent_runs = load.policy.max_concurrent_runs if load.ok else 0
    try:
        totals = P.ledger_totals(P.read_ledger(getattr(host, "agent_files", None)), ctx.session.session_id, _now(ctx))
    except Exception:  # noqa: BLE001 - 보조 정보
        totals = P.LedgerTotals()
    st.session_jobs, st.daily_jobs, st.ledger_bad_lines = totals.session_jobs, totals.daily_jobs, totals.bad_lines
    refs = run_refs(ctx, ctx.workspace.current, totals.runs)
    st.running_agent_runs = len(P.unfinished_runs(refs))
    st.unknown_runs = sum(1 for r in refs if r.status is None)
    st.fail_stop = bool(load.ok and P.fail_stop(load.policy, refs))
    return st.as_dict()


def _listed(host: Any, name: str) -> tuple[str, ...]:
    fn = getattr(host, name, None)
    if fn is None:
        return ()
    try:
        return tuple(str(p) for p in fn() if isinstance(p, str) and p.strip())
    except Exception:  # noqa: BLE001
        return ()
