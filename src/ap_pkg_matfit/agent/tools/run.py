"""실행 도구(단계 20 A2 §9.3, since 0.5.0): 제출·취소·재개·추가 탐색·Lock 확정·가상검증·결과 내보내기.

| 도구 | 등급 | 하는 일 |
| --- | --- | --- |
| `run_submit`(core) | R2, H·A | `compile_plan` → 사전 승인 발행이면 `HUMAN_ONLY` → 예산(§9.8)·승인(§9.9) → 종료시간 갱신 → `submit` |
| `run_cancel` | R2 | 에이전트 실행만(`agent.json`, 아니면 `NOT_AGENT_RUN`) `cancel` |
| `run_resume` | R2, A | 에이전트 실행만(사전 승인 발행 동결 계획 = `HUMAN_ONLY`). 비용 = 계획 잡 − 끝난 잡 → `resume` |
| `run_continue_preview` | R0 | `preview_continue` + 비용·정책 미리보기 |
| `run_continue` | R2, H·A | 비용 = budget × 그 Stage 케이스 수(+ 다시 도는 뒤 Wave) → `continue_run`(부모가 사람 실행이어도 됨) |
| `run_confirm_lock` | R2 | 에이전트 실행이고 그 Stage 게이트가 passed일 때만 `confirm_lock(reviewer = agent:<세션>)` |
| `verify_grid` | R0 | 가상검증 실행 칸 상태 / 저장된 연구 미리보기(+ 비용·정책) |
| `verify_submit` | R2, H·A | 저장된 연구 `preview`(비용 = 실행 칸 수) → `submit` |
| `result_export` | R1 | `ResultExporter`: 발행 파일·케이스 곡선 → `runs/<id>/exports/<NNNN>/` + `export.json` |

순서(§9.4·§9.16): 해시 있는 도구는 `guard.hold`(프로젝트 잠금·전환·기대 해시) 안에서 컴파일·비용 추정 → `guard.budget`
(예산 잠금·정책·승인·장부) 블록 안에서 서비스 호출·`charge.bind`. 블록 밖에서 실행 출처 `agent.json`(`record_agent_run`·
`add_agent_charge`)을 먼저 쓰고 `ensure_worker`(worker가 곧바로 집어도 출처가 이미 있다). 해시 없는 도구(`run_cancel`·
`run_resume`·`run_confirm_lock`·`result_export`)는 프로젝트 잠금을 잡지 않는다(`run_resume`은 예산 잠금만).
동결 계획·레시피가 사전 승인 발행인 실행의 `run_continue`·`run_resume`·`run_confirm_lock`은 `HUMAN_ONLY`(검증 뒤 수정
2026-12-18 — worker가 사람 없이 발행하는 경로). 실제 솔버는 정책 기본으로 막힌다(§9.14 D1, `agent_policy` — 승인 없이는
Mock만). 승인은 인자와 함께 평가된 계획(`CostRequest.scope`: 레시피 내용 SHA-256·부모·재개 실행의 동결 계획 해시·가상검증
연구 해시 + 해석한 프로필·잡 수·Stage 평가 수)에 묶인다(검증 뒤 수정 2026-12-18, `guard.approval_scope` — 프로젝트 상태는
따로 `manifest_hash`가 묶는다). 등록은 `toolset.build_toolset()`."""
from __future__ import annotations

from datetime import datetime, timezone
from types import MappingProxyType
from typing import Any, Mapping, Sequence

from ap_pkg_matfit.application import agent_policy as P
from ap_pkg_matfit.application.events import TERMINAL, RunStatus
from ap_pkg_matfit.application.nondefault import read_nondefault
from ap_pkg_matfit.application.result_export import ResultExporter
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.continuation import plain_note
from ap_pkg_matfit.domain.digest import GOAL_LOWERED, clip_text, sig4
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.knowledge.plausibility import GRADE_KO

from .. import guard
from ..messages import internal_error
from ..spec import Tier, ToolContext, ToolSpec
from .common import (
    HASH_KEY, fit_budget, id_prop, invalid, object_schema, recipe_rel, with_approval,
)
from .plan import goal_flags, policy_preview, stale_flags

SINCE = "0.5.0"
MAX_CASE_IDS = 50
MAX_EXPORT_CASES = 20
MAX_CONTINUE_BUDGET = 500
MAX_GRID_CELLS = 60
MAX_KEYS = 40
NOTE_MAX = 500
WARNING_MAX = 160
RECIPE_PATH_MAX = 200
# run_resume: 다시 큐에 넣을 수 있는 상태(서비스가 정확히 다시 본다 — 여기서는 비용을 세기 전에 분명히 안 되는 것만 거른다:
# 최적화 실행은 중단·실패(재시도 가능 여부는 서비스), 가상검증은 실패·취소·경고 칸이 있는 실행)
_RESUMABLE = (RunStatus.INTERRUPTED, RunStatus.FAILED)
_RESUMABLE_VERIFY = (RunStatus.INTERRUPTED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.COMPLETED_WITH_WARNINGS)
HUMAN_HINT = ("request_human_action",)
APPROVAL_HINT = ("journal_note", "request_human_action")


def _hints(**by_code: tuple[str, ...]) -> Mapping[str, tuple[str, ...]]:
    return MappingProxyType(dict(by_code))


RUN_ID = id_prop("실행 ID(run-…, run_list·run_submit 결과)")
STAGE_ID = id_prop("단계 ID(run_status의 stages[].stage_id)")


def _now(ctx: ToolContext, app: Any) -> str:
    clock = ctx.workspace.clock() or getattr(app, "clock", None)
    if clock is not None:
        return str(clock.now_utc())
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _summary(app: Any, run_id: str) -> Any:
    """실행 요약(없으면 NOT_FOUND, issue path run_id — 프로젝트를 바꿨으면 이전 프로젝트 실행도 NOT_FOUND)."""
    return app.run_reader.summary(str(run_id))


def _status(app: Any, run_id: str) -> str:
    return str(app.run_service.status(run_id).status)


def _state_error(message: str, path: str = "run_id") -> MatfitError:
    return MatfitError(ErrorCode.INVALID_STATE, message, issues=(Issue(ErrorCode.INVALID_STATE, path, message),))


def _read(app: Any, rel: str) -> Any:
    try:
        files = app.project_files
        return files.read_json(rel) if files.exists(rel) else None
    except (MatfitError, ValueError, OSError):
        return None


def _run_profile(app: Any, run_id: str) -> Any:
    """실행의 실행 프로필(제출 때 스냅샷 `snapshot/execution_profile.json`의 ID → 지금 카탈로그). 정책 판정용."""
    pid = None
    for rel in (f"runs/{run_id}/snapshot/execution_profile.json", f"runs/{run_id}/manifest.json",
                f"runs/{run_id}/agent.json"):
        data = _read(app, rel)
        if isinstance(data, Mapping) and isinstance(data.get("profile_id"), str) and data["profile_id"]:
            pid = data["profile_id"]
            break
    if pid is None:
        raise _state_error(f"실행 {run_id}의 솔버 실행 설정을 읽을 수 없습니다(실행 시작 때 저장한 사본이 없음)")
    return app.profile_catalog.execution(pid)


def _publish_modes(app: Any, run_id: str) -> set[str]:
    """실행의 동결 계획(`snapshot/plan.json`)과 동결 레시피(`snapshot/recipe_resolved.json`)의 `publish.approval_mode`."""
    out: set[str] = set()
    plan = _read(app, f"runs/{run_id}/snapshot/plan.json")
    snap = _read(app, f"runs/{run_id}/snapshot/recipe_resolved.json")
    for holder in ((plan or {}).get("plan") if isinstance(plan, Mapping) else None,
                   (snap or {}).get("recipe") if isinstance(snap, Mapping) else None):
        pub = holder.get("publish") if isinstance(holder, Mapping) else None
        mode = pub.get("approval_mode") if isinstance(pub, Mapping) else None
        if isinstance(mode, str) and mode:
            out.add(mode)
    return out


def _refuse_preauthorized(app: Any, run_id: str, tool: str) -> None:
    """§9.7.1(검증 뒤 수정 2026-12-18): 동결 계획·레시피가 사전 승인 발행(`preauthorized`)인 실행에서 새 실행을 만들거나
    다시 돌리면 worker `after_run`이 사람 없이 승인·발행한다 → POLICY_DENIED `HUMAN_ONLY`(장부·승인 전에)."""
    if "preauthorized" not in _publish_modes(app, run_id):
        return
    raise guard.GuardError(
        ErrorCode.POLICY_DENIED,
        f"실행 {run_id}의 계획이 자동 승인 내보내기(publish.approval_mode: preauthorized)라 에이전트가 {tool}할 수 "
        "없습니다. 사람 승인 없이 물성 카드를 내보내는 경로이므로 사람이 GUI에서 하세요", hint=HUMAN_HINT,
        detail=(("reason", "HUMAN_ONLY"), ("run_id", run_id), ("project_root", guard.root_of(app))))


def _run_plan_hash(app: Any, run_id: str) -> str | None:
    snap = _read(app, f"runs/{run_id}/snapshot/plan.json")
    value = snap.get("plan_hash") if isinstance(snap, Mapping) else None
    return value if isinstance(value, str) else None


def _warn(ctx: ToolContext, issues: Sequence[Issue]) -> None:
    if ctx.call_info is None:
        return
    for i in issues[:5]:
        ctx.call_info.warnings.append(clip_text(f"{i.path}: {i.message}", WARNING_MAX))


def _policy_out(charge: guard.Charge) -> dict[str, Any]:
    return {"verdict": charge.verdict.verdict, "approval_id": charge.approval_id}


def _job_s(app: Any, profile: Any, jobs: int) -> float | None:
    if jobs <= 0:
        return None
    try:
        return P.job_seconds(app.run_service, getattr(app, "project_files", None), profile.profile_id)
    except Exception:  # noqa: BLE001 - 추정 보조 정보
        return None


# ---------------------------------------------------------------- run_submit (R2, core)

def _run_submit(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    rel = recipe_rel(args["recipe_path"], "recipe_path")
    mode = str(args["mode"])
    case_ids = tuple(dict.fromkeys(str(c) for c in args.get("case_ids") or []))
    profile_id = args.get("profile_id") or None
    lsdyna_verify = bool(args["lsdyna_verify"])
    app = ctx.app
    rs = app.run_service
    with guard.hold(ctx, app, args[HASH_KEY]):
        if not app.project_files.exists(rel):
            raise MatfitError(ErrorCode.NOT_FOUND, f"계획 파일을 찾을 수 없습니다: {rel}",
                              issues=(Issue(ErrorCode.NOT_FOUND, "recipe_path", f"파일을 찾을 수 없습니다: {rel}"),))
        plan, profile, warnings = rs.compile_plan(rel, profile_id, case_ids, mode,  # type: ignore[arg-type]
                                                  lsdyna_verify)
        if plan.publish.approval_mode == "preauthorized":
            raise guard.GuardError(
                ErrorCode.POLICY_DENIED,
                f"계획 파일 {rel}은 자동 승인 내보내기(publish.approval_mode: preauthorized)라 에이전트가 실행을 요청할 수 "
                "없습니다. 사람 승인 없이 물성 카드를 내보내는 경로이므로 사람이 GUI에서 실행하거나 수동 승인(manual)으로 "
                "바꿔야 합니다",
                hint=HUMAN_HINT, detail=(("reason", "HUMAN_ONLY"), ("path", rel), ("project_root", guard.root_of(app))))
        _warn(ctx, warnings)
        report = rs.plan_flags(plan)
        flags = sorted({*report.flags, *stale_flags(app, plan), *(goal_flags(app, plan) if mode == "recipe" else ())})
        cases = list(dict.fromkeys(c.case_id for st in plan.stages for c in st.cases))
        req = guard.CostRequest("run_submit", args, profile, P.plan_jobs(plan, profile, lsdyna_verify),
                                P.stage_evaluations(plan), flags=tuple(flags), profile_only=mode == "model_only",
                                scope={"recipe_sha256": plan.recipe_sha256})
        with guard.budget(ctx, app, req) as charge:
            refreshed = list(app.project_service.refresh_auto_end_times(cases))
            request = RunRequest(mode, rel, profile_id, case_ids, lsdyna_verify=lsdyna_verify)  # type: ignore[arg-type]
            run_id = str(rs.submit(request))
            charge.bind(run_id)
    guard.record_agent_run(ctx, app, run_id, tool="run_submit", charge=charge, profile=profile, recipe_path=rel,
                           flags=flags)
    rs.ensure_worker()
    snap = _read(app, f"runs/{run_id}/snapshot/plan.json")
    data = {"run_id": run_id, "status": _status(app, run_id), "mode": mode, "recipe_path": rel,
            "profile_id": profile.profile_id,
            "plan_hash": snap.get("plan_hash") if isinstance(snap, Mapping) else None,
            "estimate": charge.cost.estimate(), "flags": flags, "flags_error": report.error,
            "policy": _policy_out(charge), "end_times_refreshed": refreshed, **guard.result_meta(app)}
    return fit_budget(data, ("flags", "end_times_refreshed"))


RUN_SUBMIT = ToolSpec(
    name="run_submit", title="실행 요청", tier=Tier.R2, since=SINCE, handler=_run_submit, core=True,
    input_schema=with_approval({
        "recipe_path": {"type": "string", "maxLength": RECIPE_PATH_MAX,
                        "description": "프로젝트 안의 계획 파일 경로 recipes/<이름>.yaml(plan_draft 결과의 recipe_path)"},
        "profile_id": id_prop("솔버 실행 설정 ID(생략하면 계획 파일 → 프로젝트 기본 → 서버 기본)"),
        "case_ids": {"type": "array", "maxItems": MAX_CASE_IDS, "items": {"type": "string", "maxLength": 80},
                     "description": "model_only(모델 생성만)에서 모델을 만들 케이스(생략 = 계획 케이스 전부)"},
        "mode": {"type": "string", "enum": ["recipe", "model_only"], "default": "recipe",
                 "description": "recipe = 최적화 실행, model_only = 모델 생성만(해석 0건)"},
        "lsdyna_verify": {"type": "boolean", "default": True,
                          "description": "GPU 솔버 실행 설정이면 확정 카드를 LS-DYNA로 검증(기본 켬, 그만큼 해석 추가)"},
    }, ["recipe_path"]),
    hints=_hints(CONFLICT=("project_overview",), INVALID_INPUT=("plan_validate",), NOT_FOUND=("plan_draft",),
                 POLICY_DENIED=HUMAN_HINT, NEEDS_APPROVAL=APPROVAL_HINT, APPROVAL_DENIED=HUMAN_HINT),
    description=(
        "화면: 5. 실행(R2 확정·실행, 실행까지 모드, 기대 해시 필수). 계획 파일을 실행 요청과 같은 검사로 확인한 뒤 실행을 "
        "요청하고 백그라운드 실행기를 띄운다. 먼저 plan_validate로 valid·estimate·policy를 본다. 에이전트 허용 기준(사람이 "
        "정한 사용자 설정 파일)을 넘으면(해석 수·단계별 시도 횟수·허용되지 않은 솔버 실행 설정 — 실제 솔버는 기본으로 "
        "막힘·연속 실패) NEEDS_APPROVAL이고 승인 요청이 만들어진다: journal_note로 남기고 request_human_action으로 사람에게 "
        "알린 뒤 GUI에서 승인되면 detail.approval_id를 approval_id에 붙여 같은 인자로 다시 부른다. 끝나지 않은 에이전트 "
        "실행이 동시 실행 한도면 POLICY_DENIED CONCURRENT_RUNS(run_wait). 자동 승인 내보내기 계획 파일은 POLICY_DENIED "
        "HUMAN_ONLY. 승인은 그때 확인한 계획(계획 파일 내용·솔버 실행 설정·해석 수)에 묶여 계획 파일을 다시 쓰면 "
        "NEEDS_APPROVAL PLAN_CHANGED(새 요청). data: run_id, status, mode, recipe_path, profile_id, plan_hash, "
        "estimate{jobs, job_s, est_wall_s, basis}, flags(plan_validate와 같은 뜻), policy{verdict, approval_id}, "
        "end_times_refreshed(요청 전에 다시 계산한 자동 종료 시간 케이스), manifest_hash, project_root. 다음: run_wait → "
        "result_run_digest."))


# ---------------------------------------------------------------- run_cancel (R2)

def _run_cancel(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    run_id = str(args["run_id"])
    app = ctx.app
    s = _summary(app, run_id)
    guard.require_agent_run(app, run_id)
    if RunStatus(str(s.status)) in TERMINAL:
        raise _state_error(f"이미 끝난 실행입니다: {run_id} ({s.status})")
    app.run_service.cancel(run_id)
    status = _status(app, run_id)
    return {"run_id": run_id, "status": status, "cancel_requested": status != RunStatus.CANCELLED.value,
            **guard.result_meta(app)}


RUN_CANCEL = ToolSpec(
    name="run_cancel", title="실행 취소", tier=Tier.R2, since=SINCE, handler=_run_cancel,
    input_schema=object_schema({"run_id": RUN_ID}, ["run_id"]),
    hints=_hints(NOT_FOUND=("run_list",), INVALID_STATE=("run_status",), POLICY_DENIED=HUMAN_HINT),
    description=(
        "화면: 5. 실행(R2 확정·실행, 실행까지 모드). 에이전트가 시작한 실행만 취소한다(사람이 시작한 실행은 POLICY_DENIED "
        "NOT_AGENT_RUN — 사람에게 request_human_action). 대기·중간에 멈춤·결과 확정 대기 실행은 바로 cancelled, 실행 중이면 "
        "취소 요청만 남기고 백그라운드 실행기가 멈춘다(cancel_requested true). 이미 끝난 실행은 INVALID_STATE. data: run_id, status, "
        "cancel_requested, manifest_hash, project_root."))


# ---------------------------------------------------------------- run_resume (R2)

def _resume_jobs(app: Any, run_id: str, s: Any) -> int:
    """§9.8.3: 계획 잡 − 끝난 잡(계획 잡 수를 모르면 동결 계획으로 다시 센다)."""
    planned, done = int(s.planned_count or 0), int(s.done_count or 0)
    if planned > 0:
        return max(planned - done, 0)
    plan = app.run_reader.plan(run_id)
    return max(_plan_dict_jobs(plan.get("stages") or []) - done, 0)


def _n_cases(st: Mapping[str, Any]) -> int:
    return len([c for c in st.get("cases") or [] if isinstance(c, Mapping)])


def _stage_jobs(st: Mapping[str, Any]) -> int:
    kind = str(st.get("kind", "fit"))
    if kind == "fit":
        return int(st.get("max_evaluations") or 0) * _n_cases(st)
    return _n_cases(st) if kind in ("validate", "compare", "model") else 0


def _plan_dict_jobs(stages: Sequence[Any]) -> int:
    return sum(_stage_jobs(st) for st in stages if isinstance(st, Mapping))


def _run_resume(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    run_id = str(args["run_id"])
    app = ctx.app
    rs = app.run_service
    s = _summary(app, run_id)
    guard.require_agent_run(app, run_id)
    allowed = _RESUMABLE_VERIFY if rs.run_mode(run_id) == "verify" else _RESUMABLE
    if RunStatus(str(s.status)) not in allowed:
        raise _state_error(f"이어서 실행할 수 없는 상태입니다: {s.status} (중간에 멈춤·재시도할 수 있는 실패만, 가상검증은 실패·취소 칸)")
    _refuse_preauthorized(app, run_id, "이어서 실행")
    profile = _run_profile(app, run_id)
    req = guard.CostRequest("run_resume", args, profile, _resume_jobs(app, run_id, s), (), run_id=run_id,
                            scope={"plan_hash": _run_plan_hash(app, run_id)})
    with guard.budget(ctx, app, req) as charge:
        rs.resume(run_id)
    guard.add_agent_charge(ctx, app, run_id, charge.charge_id)
    rs.ensure_worker()
    return {"run_id": run_id, "status": _status(app, run_id), "estimate": charge.cost.estimate(),
            "policy": _policy_out(charge), **guard.result_meta(app)}


RUN_RESUME = ToolSpec(
    name="run_resume", title="이어서 실행", tier=Tier.R2, since=SINCE, handler=_run_resume,
    input_schema=with_approval({"run_id": RUN_ID}, ["run_id"], expected_hash=False),
    hints=_hints(NOT_FOUND=("run_list",), INVALID_STATE=("run_status",), POLICY_DENIED=HUMAN_HINT,
                 NEEDS_APPROVAL=APPROVAL_HINT, APPROVAL_DENIED=HUMAN_HINT),
    description=(
        "화면: 5. 실행(R2 확정·실행, 실행까지 모드). 에이전트가 시작한 실행만 이어서 실행한다(사람 실행은 POLICY_DENIED "
        "NOT_AGENT_RUN, 자동 승인 내보내기 계획의 실행은 HUMAN_ONLY). 대상: 중간에 멈춤(interrupted)·라이선스 대기 시간 "
        "초과 등 재시도할 수 있는 실패, 가상검증은 실패·취소 칸. "
        "비용 = 남은 해석 수(계획 − 끝난 것)라 허용 기준을 넘으면 NEEDS_APPROVAL(run_submit과 같은 승인 흐름, approval_id). "
        "result_diagnose의 retry_resume 제안 뒤에 쓴다. data: run_id, status, estimate, policy{verdict, approval_id}, "
        "manifest_hash, project_root. 다음: run_wait."))


# ---------------------------------------------------------------- run_continue_preview (R0) / run_continue (R2)

def _continue_cost(app: Any, run_id: str, stage_id: str, budget: int) -> tuple[int, tuple[int, ...]]:
    """§9.8.3 `budget × 그 Stage 케이스 수`. 추가 탐색 실행은 그 Stage 뒤 Wave를 다시 풀므로(앞 Wave·같은 Wave는 이전
    결과를 가져옴) 그 Stage들의 잡도 더한다(닫힌 쪽). Stage당 평가 수 = (budget, 뒤 Wave fit Stage max_evaluations…)."""
    stages = [st for st in app.run_reader.plan(run_id).get("stages") or [] if isinstance(st, Mapping)]
    target = next((st for st in stages if str(st.get("stage_id")) == stage_id), None)
    if target is None:
        return 0, (budget,)

    def wave(st: Mapping[str, Any]) -> int:
        return int(st.get("wave", st.get("index", 0)) or 0)

    jobs = budget * _n_cases(target)
    evals = [budget]
    for st in stages:
        if wave(st) > wave(target):
            jobs += _stage_jobs(st)
            if str(st.get("kind", "fit")) == "fit":
                evals.append(int(st.get("max_evaluations") or 0))
    return jobs, tuple(evals)


def _key_rows(box: Any) -> list[dict[str, Any]]:
    return [{"key": k.key, "unit": k.unit, "explored_lower": sig4(k.explored_lower),
             "explored_upper": sig4(k.explored_upper), "best": sig4(k.best), "lower": sig4(k.lower),
             "upper": sig4(k.upper), "status": k.status} for k in box.keys]


def _run_continue_preview(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    run_id, stage_id = str(args["run_id"]), str(args["stage_id"])
    budget = args.get("budget")
    app = ctx.app
    _summary(app, run_id)
    p = app.run_service.preview_continue(run_id, stage_id, None if budget is None else int(budget))
    profile = _run_profile(app, run_id)
    jobs, evals = _continue_cost(app, run_id, stage_id, int(p.budget))
    cost = P.estimate(jobs, profile, _job_s(app, profile, jobs))
    rows = _key_rows(p.box)
    data = {"parent_run_id": p.parent_run_id, "stage_id": p.stage_id, "best_candidate_id": p.best_candidate_id,
            "budget": int(p.budget), "profile_id": profile.profile_id, "keys": rows[:MAX_KEYS],
            "keys_more": max(len(rows) - MAX_KEYS, 0), "carried": list(p.carried),
            "notes": [clip_text(plain_note(n), WARNING_MAX) for n in p.box.notes][:10], "estimate": cost.estimate(),
            "policy": policy_preview(ctx, app, profile, cost, evals, False)}
    return fit_budget(data, ("keys", "notes"))


_BUDGET = {"type": "integer", "minimum": 1, "maximum": MAX_CONTINUE_BUDGET,
           "description": "새 탐색의 시도 횟수(1~500, 생략 = 이전 실행 그 단계의 시도 횟수 한도)"}

RUN_CONTINUE_PREVIEW = ToolSpec(
    name="run_continue_preview", title="추가 탐색 미리보기", tier=Tier.R0, since=SINCE, handler=_run_continue_preview,
    input_schema=object_schema({"run_id": RUN_ID, "stage_id": STAGE_ID, "budget": _BUDGET}, ["run_id", "stage_id"]),
    hints=_hints(NOT_FOUND=("run_list",), INVALID_STATE=("run_status",), INVALID_INPUT=("result_run_digest",)),
    description=(
        "화면: 5·6. 끝난 실행(succeeded·completed_with_warnings·gate_blocked)의 피팅 단계를 이전 최적 후보 중심의 새 범위로 "
        "다시 탐색할 때의 미리보기(실행 요청 안 함). result_stage_digest에 NOT_CONVERGED·AT_BOUND가 있을 때 본다. data: "
        "parent_run_id, stage_id, best_candidate_id, budget(시도 횟수), profile_id, keys[{key 변수, unit, explored_lower, "
        "explored_upper(이전 탐색 범위), best, lower, upper(새 범위), status: edge(범위 끝 → 이동)|inside(안쪽 → 좁힘)|limit"
        "(한계에 막힘)}], carried(이전 결과를 가져오는 단계), notes, estimate{jobs(= budget × 케이스 수 + 다시 도는 뒤 "
        "단계)}, policy{verdict, reasons}(needs_approval이면 run_continue가 승인을 요청). 실행 요청은 run_continue."))


def _run_continue(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    run_id, stage_id = str(args["run_id"]), str(args["stage_id"])
    budget = args.get("budget")
    app = ctx.app
    rs = app.run_service
    with guard.hold(ctx, app, args[HASH_KEY]):
        _summary(app, run_id)
        _refuse_preauthorized(app, run_id, "추가 탐색")
        p = rs.preview_continue(run_id, stage_id, None if budget is None else int(budget))
        profile = _run_profile(app, run_id)
        jobs, evals = _continue_cost(app, run_id, stage_id, int(p.budget))
        req = guard.CostRequest("run_continue", args, profile, jobs, evals,
                                scope={"parent_plan_hash": _run_plan_hash(app, run_id), "budget": int(p.budget)})
        with guard.budget(ctx, app, req) as charge:
            new_id = str(rs.continue_run(run_id, stage_id, int(p.budget)))
            charge.bind(new_id)
    _warn(ctx, rs.last_warnings)
    frozen = read_nondefault(app.project_files, new_id)
    lowered = [f for f in (guard.read_agent_run(app, run_id) or {}).get("flags") or [] if str(f).startswith(GOAL_LOWERED)]
    flags = sorted({*((frozen or {}).get("flags") or []), *lowered})      # 이어지는 탐색은 이전 실행의 목표 그대로다
    snap = _read(app, f"runs/{new_id}/snapshot/recipe_resolved.json")
    recipe_path = snap.get("recipe_path") if isinstance(snap, Mapping) else None
    guard.record_agent_run(ctx, app, new_id, tool="run_continue", charge=charge, profile=profile,
                           recipe_path=recipe_path if isinstance(recipe_path, str) else None, flags=flags)
    rs.ensure_worker()
    data = {"run_id": new_id, "parent_run_id": run_id, "stage_id": stage_id, "budget": int(p.budget),
            "status": _status(app, new_id), "estimate": charge.cost.estimate(), "flags": flags,
            "policy": _policy_out(charge), **guard.result_meta(app)}
    return fit_budget(data, ("flags",))


RUN_CONTINUE = ToolSpec(
    name="run_continue", title="추가 탐색 실행 요청", tier=Tier.R2, since=SINCE, handler=_run_continue,
    input_schema=with_approval({"run_id": RUN_ID, "stage_id": STAGE_ID, "budget": _BUDGET}, ["run_id", "stage_id"]),
    hints=_hints(CONFLICT=("project_overview",), NOT_FOUND=("run_list",), INVALID_STATE=("run_status",),
                 INVALID_INPUT=("run_continue_preview",), POLICY_DENIED=HUMAN_HINT, NEEDS_APPROVAL=APPROVAL_HINT,
                 APPROVAL_DENIED=HUMAN_HINT),
    description=(
        "화면: 5. 실행(R2 확정·실행, 실행까지 모드, 기대 해시 필수). run_continue_preview의 새 범위로 그 단계를 다시 탐색하는 "
        "새 실행을 요청한다(앞 단계 결과·확정값은 이전 실행에서 가져오고, 뒤 단계는 다시 푼다). 이전 실행은 바꾸지 않으므로 "
        "사람이 시작한 실행도 부모로 쓸 수 있다(부모 실행의 계획이 자동 승인 내보내기면 POLICY_DENIED HUMAN_ONLY). "
        "비용·승인은 run_submit과 같다(NEEDS_APPROVAL이면 approval_id를 붙여 "
        "다시). data: run_id(새 실행), parent_run_id, stage_id, budget(시도 횟수), status, estimate, flags(지금 프로젝트 기준 "
        "NONDEFAULT_*), policy{verdict, approval_id}, manifest_hash, project_root. 다음: run_wait → result_compare."))


# ---------------------------------------------------------------- run_confirm_lock (R2)

def _gate_outcome(app: Any, run_id: str, stage_id: str) -> str:
    plan = app.run_reader.plan(run_id)
    stage = next((st for st in plan.get("stages") or [] if isinstance(st, Mapping)
                  and str(st.get("stage_id")) == stage_id), None)
    if stage is None:
        ids = ", ".join(str(st.get("stage_id")) for st in plan.get("stages") or [] if isinstance(st, Mapping))
        raise MatfitError(ErrorCode.NOT_FOUND, f"단계를 찾을 수 없습니다: {stage_id} (있는 단계: {ids or '-'})",
                          issues=(Issue(ErrorCode.NOT_FOUND, "stage_id", f"단계를 찾을 수 없습니다: {stage_id}"),))
    gate = _read(app, f"runs/{run_id}/{stage.get('result_dir', '')}/gate.json")
    return str(gate.get("outcome") or "") if isinstance(gate, Mapping) else ""


GUARD_GRADES = ("caution", "at_limit", "unphysical")      # 단계 22 K1 가드 등급(이 이상이면 사람만 Lock 확정)


def plausibility_block(app: Any, run_id: str, stage_id: str) -> dict[str, Any] | None:
    """에이전트 Lock 확정을 막는 물리 타당성 사유(단계 22 K5 §9.3): 지금 근거 판정(`KnowledgeService.judge_stage`)의 worst가
    주의 이상이거나, 판정할 수 없거나, guard 확정 이유(`RunService.lock_note_reason` — guard Stage·파이프라인이 기다리는
    auto Stage)가 있으면 {worst, keys, why}. 막을 이유가 없으면 None. 서비스(`confirm_lock`)의 APPROVAL_DENIED
    `PLAUSIBILITY_HUMAN_ONLY`보다 먼저, 같은 판정으로 거절한다(`plausibility_check`의 `lock.blockers`도 이 함수)."""
    kn = getattr(app, "knowledge", None)
    if kn is None:
        return None
    verdict, problem = kn.judge_stage(run_id, stage_id)
    try:
        note = str(app.run_service.lock_note_reason(run_id, stage_id) or "")
    except MatfitError:
        note = ""
    worst = None if verdict is None else str(verdict.worst)
    why = "; ".join(dict.fromkeys(x for x in (problem, note) if x))
    if worst not in GUARD_GRADES and not why:
        return None
    return {"worst": worst, "keys": [] if verdict is None else list(verdict.flagged()), "why": why}


def _run_confirm_lock(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    run_id, stage_id = str(args["run_id"]), str(args["stage_id"])
    app = ctx.app
    rs = app.run_service
    s = _summary(app, run_id)
    guard.require_agent_run(app, run_id)
    if RunStatus(str(s.status)) != RunStatus.AWAITING_LOCK:
        raise _state_error(f"결과 확정 대기 상태가 아닙니다: {run_id} ({s.status})")
    _refuse_preauthorized(app, run_id, "결과 확정")
    outcome = _gate_outcome(app, run_id, stage_id)
    if outcome != "passed":
        raise guard.GuardError(
            ErrorCode.POLICY_DENIED,
            f"{stage_id} 단계의 합격 판정이 통과(passed)가 아니라({outcome or '결과 없음'}) 에이전트가 결과를 확정할 수 "
            "없습니다. 사람 검토가 필요합니다(request_human_action kind confirm_lock_warning)", hint=HUMAN_HINT,
            detail=(("reason", "GATE_NOT_PASSED"), ("outcome", outcome), ("stage_id", stage_id), ("run_id", run_id),
                    ("project_root", guard.root_of(app))))
    block = plausibility_block(app, run_id, stage_id)
    if block is not None:
        what = GRADE_KO.get(str(block["worst"]), "판정 못 함") if block["worst"] in GUARD_GRADES else "판정 못 함·사람 확인 대상 단계"
        raise guard.GuardError(
            ErrorCode.POLICY_DENIED,
            f"{stage_id} 단계는 물리 타당성 판정({what})이라 사람만 결과를 확정할 수 있습니다. 에이전트는 주의 이상인 결과를 "
            "확정하지 않습니다(제안은 사람 확인 필요: request_human_action kind confirm_lock_warning, 근거는 "
            "plausibility_check)",
            hint=HUMAN_HINT, retryable=False,
            detail=(("reason", "PLAUSIBILITY"), ("worst", str(block["worst"] or "")),
                    ("keys", clip_text(", ".join(block["keys"]), 300)), ("why", clip_text(block["why"], 300)),
                    ("run_id", run_id), ("stage_id", stage_id), ("project_root", guard.root_of(app))))
    reviewer = f"agent:{ctx.session.session_id}"
    summ = rs.confirm_lock(run_id, stage_id, reviewer, str(args.get("note") or ""))
    if ctx.call_info is not None:
        ctx.call_info.add_created("lock_confirmation", f"{run_id}/{stage_id}")
    rs.ensure_worker()
    return {"run_id": run_id, "stage_id": stage_id, "status": str(summ.status), "reviewer": reviewer,
            **guard.result_meta(app)}


RUN_CONFIRM_LOCK = ToolSpec(
    name="run_confirm_lock", title="결과 확정", tier=Tier.R2, since=SINCE, handler=_run_confirm_lock,
    input_schema=object_schema({
        "run_id": RUN_ID, "stage_id": STAGE_ID,
        "note": {"type": "string", "maxLength": NOTE_MAX, "description": "확정 메모(결과 확정 기록에 남는다)"}},
        ["run_id", "stage_id"]),
    # APPROVAL_DENIED: 물리 타당성 guard Stage·판정 불가는 사람만 확정(단계 22 K1 PLAUSIBILITY_HUMAN_ONLY)
    hints=_hints(NOT_FOUND=("run_status",), INVALID_STATE=("run_status",), INVALID_INPUT=("run_status",),
                 POLICY_DENIED=HUMAN_HINT, APPROVAL_DENIED=HUMAN_HINT),
    description=(
        "화면: 5. 실행(R2 확정·실행, 실행까지 모드). 결과 확정 대기(awaiting_lock, run_wait의 lock_awaiting) 실행에서 "
        "검토 후 확정(manual) 단계의 결과를 확정해 다음 차례로 진행한다. 에이전트가 시작한 실행이고 그 단계의 합격 판정이 "
        "통과(passed)일 때만 된다: 사람 실행은 NOT_AGENT_RUN, 자동 승인 내보내기 계획의 실행은 HUMAN_ONLY, "
        "continue_with_warning(경고 후 계속)·stop(멈춤)은 POLICY_DENIED GATE_NOT_PASSED(사람 검토 — request_human_action "
        "kind confirm_lock_warning). 물리 타당성 판정(지금 근거)이 주의 이상이거나 판정 못 함·사람 확인 대상 단계면 "
        "POLICY_DENIED PLAUSIBILITY(사람만 — 제안은 사람 확인 필요). 먼저 result_stage_digest·plausibility_check"
        "(lock.agent_may_confirm)로 본다. 검토자는 agent:<연결 ID>로 남는다. data: "
        "run_id, stage_id, status, reviewer, manifest_hash, project_root. 다음: run_wait."))


# ---------------------------------------------------------------- verify_grid (R0) / verify_submit (R2)

def _verify_service(app: Any) -> Any:
    vs = getattr(app, "verify", None)
    if vs is None:
        raise MatfitError(ErrorCode.INTERNAL, internal_error("verify 서비스가 없음"))
    return vs


def _issue_rows(issues: Sequence[Issue], limit: int = 20) -> list[dict[str, Any]]:
    return [{"path": i.path, "message": clip_text(i.message, 200), "severity": i.severity} for i in issues[:limit]]


def _verify_grid(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    app = ctx.app
    vs = _verify_service(app)
    run_id = args.get("run_id") or None
    if run_id is not None:
        _summary(app, run_id)
        if app.run_service.run_mode(run_id) != "verify":
            raise invalid("run_id", f"가상검증 실행이 아닙니다: {run_id} (최적화 실행은 result_run_digest)")
        g = vs.grid(run_id)
        cells = [{"variant_id": c.variant_id, "case_id": c.case_id, "state": c.state,
                  "metric": None if c.headline is None else c.headline[0],
                  "value": None if c.headline is None else sig4(c.headline[1]), "error_code": c.error_code}
                 for c in g.cells]
        data: dict[str, Any] = {
            "run_id": g.run_id, "status": g.status, "done": g.done, "planned": g.planned,
            "variants": [{"variant_id": v, "label": clip_text(lbl, 80)} for v, lbl in g.variants],
            "cases": list(g.cases), "cells": cells[:MAX_GRID_CELLS],
            "cells_more": max(len(cells) - MAX_GRID_CELLS, 0)}
        return fit_budget(data, ("cells", "cases", "variants"))
    pv = vs.preview(vs.load_study())
    cost = P.Cost(int(pv.runnable))
    policy: dict[str, Any] | None = None
    profile = None
    if pv.profile_id:
        try:
            profile = app.profile_catalog.execution(pv.profile_id)
        except MatfitError:
            profile = None
    if profile is not None:
        cost = P.estimate(int(pv.runnable), profile, _job_s(app, profile, int(pv.runnable)))
        policy = policy_preview(ctx, app, profile, cost, (), False)
    data = {"study_hash": pv.study_hash, "profile_id": pv.profile_id, "runnable": int(pv.runnable),
            "excluded": int(pv.excluded), "issues": _issue_rows(pv.issues), "issues_more": max(len(pv.issues) - 20, 0),
            "variants": [{"variant_id": v.variant_id, "label": clip_text(v.label, 80), "package_id": v.package_id,
                          "error": clip_text(v.error, 160) or None} for v in pv.variants],
            "cases": [c.case_id for c in pv.cases], "estimate": cost.estimate(), "policy": policy}
    return fit_budget(data, ("cases", "variants", "issues"))


VERIFY_GRID = ToolSpec(
    name="verify_grid", title="가상검증 격자", tier=Tier.R0, since=SINCE, handler=_verify_grid,
    input_schema=object_schema({"run_id": id_prop("가상검증 실행 ID(생략하면 저장된 가상검증 연구의 미리보기)")}),
    hints=_hints(NOT_FOUND=("run_list",), INVALID_INPUT=("run_list",)),
    description=(
        "화면: 6. 가상검증(설계안 × 케이스 격자). run_id를 주면 그 가상검증 실행의 칸 상태: run_id, status, done, "
        "planned, variants[{variant_id, label}], cases, cells[{variant_id, case_id, state: ok|failed|running|"
        "waiting_license|cancelled|not_run|pending|excluded, metric, value(대표 지표), error_code}](≤60). 생략하면 사람이 "
        "GUI에서 저장한 가상검증 연구의 미리보기(실행 요청 안 함): study_hash, profile_id, runnable(실행할 칸 수), excluded, "
        "issues, variants, cases, estimate{jobs = runnable}, policy{verdict, reasons}. 실행 요청은 verify_submit."))


def _verify_submit(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    app = ctx.app
    vs = _verify_service(app)
    rs = app.run_service
    profile_id = args.get("profile_id") or None
    with guard.hold(ctx, app, args[HASH_KEY]):
        study = vs.load_study()
        pv = vs.preview(study, profile_id)
        errors = tuple(i for i in pv.issues if i.severity == "error")
        if errors:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"가상검증 연구에 문제가 {len(errors)}건 있습니다: {errors[0].message}",
                              issues=errors)
        if int(pv.runnable) <= 0:
            raise invalid("profile_id", "실행할 칸이 없습니다(모든 칸이 제외됨). verify_grid로 제외 사유를 보세요")
        profile = app.profile_catalog.execution(pv.profile_id)
        req = guard.CostRequest("verify_submit", args, profile, int(pv.runnable), (),
                                scope={"study_hash": pv.study_hash, "excluded": int(pv.excluded)})
        with guard.budget(ctx, app, req) as charge:
            run_id = str(vs.submit(study, profile_id))
            charge.bind(run_id)
    guard.record_agent_run(ctx, app, run_id, tool="verify_submit", charge=charge, profile=profile)
    rs.ensure_worker()
    return {"run_id": run_id, "status": _status(app, run_id), "runnable": int(pv.runnable),
            "excluded": int(pv.excluded), "profile_id": profile.profile_id, "estimate": charge.cost.estimate(),
            "policy": _policy_out(charge), **guard.result_meta(app)}


VERIFY_SUBMIT = ToolSpec(
    name="verify_submit", title="가상검증 실행 요청", tier=Tier.R2, since=SINCE, handler=_verify_submit,
    input_schema=with_approval({"profile_id": id_prop("솔버 실행 설정 ID(생략하면 연구 → 프로젝트 기본 → 서버 기본)")}),
    hints=_hints(CONFLICT=("project_overview",), INVALID_INPUT=("verify_grid",), NOT_FOUND=("verify_grid",),
                 POLICY_DENIED=HUMAN_HINT, NEEDS_APPROVAL=APPROVAL_HINT, APPROVAL_DENIED=HUMAN_HINT),
    description=(
        "화면: 6. 가상검증(R2 확정·실행, 실행까지 모드, 기대 해시 필수). 사람이 GUI에서 저장한 가상검증 연구(설계안 × 케이스)를 "
        "그대로 실행 요청한다(연구 편집은 사람 일). 먼저 verify_grid(run_id 없이)로 runnable·issues·policy를 본다. 비용 = "
        "실행할 칸 수, 허용 기준·승인은 run_submit과 같다(NEEDS_APPROVAL이면 approval_id를 붙여 다시). 연구 오류·실행할 칸 "
        "없음은 INVALID_INPUT. data: run_id, status, runnable, excluded, profile_id, estimate, policy{verdict, "
        "approval_id}, manifest_hash, project_root. 다음: run_wait → verify_grid(run_id)."))


# ---------------------------------------------------------------- result_export (R1)

def _result_export(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    run_id = str(args["run_id"])
    app = ctx.app
    created_by = f"agent:{ctx.session.session_id}"
    res = ResultExporter(app.project_files, app.run_reader).export(
        run_id, created_by=created_by, created_utc=_now(ctx, app), curves=bool(args["curves"]),
        case_ids=tuple(dict.fromkeys(str(c) for c in args.get("case_ids") or [])))
    if ctx.call_info is not None:
        ctx.call_info.add_created("export", res.export_dir)
    data = {"run_id": run_id, "export_dir": res.export_dir,
            "files": [{"path": f.path, "bytes": f.bytes} for f in res.files], "created_by": created_by,
            **guard.result_meta(app)}
    return fit_budget(data, ("files",))


RESULT_EXPORT = ToolSpec(
    name="result_export", title="결과 내보내기", tier=Tier.R1, since=SINCE, handler=_result_export,
    input_schema=object_schema({
        "run_id": RUN_ID,
        "curves": {"type": "boolean", "default": True,
                   "description": "케이스별 곡선 CSV(시험 대표 곡선 obs·최적 후보 해석 곡선 sim)도 쓴다"},
        "case_ids": {"type": "array", "maxItems": MAX_EXPORT_CASES, "items": {"type": "string", "maxLength": 80},
                     "description": "곡선을 쓸 케이스(생략 = 계획 케이스 전부)"}}, ["run_id"]),
    hints=_hints(NOT_FOUND=("run_list",), INVALID_STATE=("run_wait",)),
    description=(
        "화면: 6. 결과·리포트(R1). 끝난 최적화 실행의 리포트·결과 파일(report.html·parameters.csv·metrics.csv, 있으면 소재에 가해진 "
        "하중 specimen_load.csv·굽힘의 층별 강도 bend_strength.csv)과 케이스 곡선 CSV(curves/<케이스>.csv: stage_id, candidate_id, series obs|sim, x, y, x_unit, y_unit)를 실행 폴더 안 새 "
        "내보내기 폴더 runs/<id>/exports/<NNNN>/에 모으고 export.json(created_by = agent:<연결 ID>)을 남긴다. project.json은 "
        "바꾸지 않는다. 승인 물성 카드는 복사하지 않는다(물성 승인·내보내기는 사람 일). 끝나지 않았거나 리포트가 없는 "
        "실행·모델 생성·가상검증 실행은 INVALID_STATE. data: run_id, export_dir(프로젝트 상대), files[{path(내보내기 "
        "폴더 상대), bytes}], created_by, manifest_hash, project_root."))


RUN_TOOLS: tuple[ToolSpec, ...] = (RUN_SUBMIT, RUN_CANCEL, RUN_RESUME, RUN_CONTINUE_PREVIEW, RUN_CONTINUE,
                                   RUN_CONFIRM_LOCK, VERIFY_GRID, VERIFY_SUBMIT, RESULT_EXPORT)

__all__ = ["RUN_TOOLS", "RUN_SUBMIT", "RUN_CANCEL", "RUN_RESUME", "RUN_CONTINUE_PREVIEW", "RUN_CONTINUE",
           "RUN_CONFIRM_LOCK", "VERIFY_GRID", "VERIFY_SUBMIT", "RESULT_EXPORT"]
