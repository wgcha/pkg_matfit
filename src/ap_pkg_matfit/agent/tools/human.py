"""사람에게 넘기기(A2 §9.3.2, R0): `request_human_action`.

요청 파일은 프로젝트가 아니라 사용자 설정 폴더 `agent/requests/<request_id>.json`(§9.9.0·§9.9.1)에 만든다 — 열린 프로젝트
없이도 부를 수 있고(예: "새 프로젝트를 만들 폴더를 정해 주세요"), GUI(A4)가 프로젝트를 열지 않고 모든 요청을 본다.
프로젝트·실행 상태를 바꾸지 않아 R0이고(`read_only`에서도 사람에게 넘길 수 있게), 감사 한 줄에 `created: [{kind:
"request", ref}]`를 남긴다(§9.10). 세션당 20건까지.

등록: 이 모듈은 `HUMAN_TOOLS`만 정의한다. `toolset.build_toolset()`에 넣는 일(`TOOLSET_VERSION` 0.5.0·호환 스냅샷과
함께)은 P4 몫이다(§9.13).
"""
from __future__ import annotations

from types import MappingProxyType
from typing import Any, Mapping

from ap_pkg_matfit.application.agent_approvals import MAX_REQUESTS_PER_SESSION, REQUEST_KINDS, ApprovalStore, \
    request_rel
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

from ..guard import root_of
from ..spec import Tier, ToolContext, ToolSpec
from ..workspace import path_key
from .common import ID_MAX, id_prop, object_schema

SINCE = "0.5.0"
SUMMARY_MAX = 200
DETAILS_MAX = 2000
CASE_IDS_MAX = 20


def _now(ctx: ToolContext) -> str:
    clock = ctx.workspace.clock()
    if clock is None:
        raise MatfitError(ErrorCode.INVALID_STATE, "요청을 만들 수 없습니다(앱에 연결되지 않은 상태)")
    return str(clock.now_utc())


def _request_human_action(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    session = ctx.session
    if session.requests_n >= MAX_REQUESTS_PER_SESSION:
        raise MatfitError(ErrorCode.POLICY_DENIED,
                          f"이번 대화에서 보낼 수 있는 요청 {MAX_REQUESTS_PER_SESSION}건을 넘었습니다. 이미 만든 요청을 사람이 처리하기를 "
                          "기다리세요", retryable=False,
                          detail=(("reason", "REQUEST_LIMIT"), ("limit", str(MAX_REQUESTS_PER_SESSION))))
    host = ctx.workspace.host
    files = getattr(host, "agent_files", None) if host is not None else None
    if files is None:
        raise MatfitError(ErrorCode.INVALID_STATE, "요청을 저장할 사용자 설정 폴더가 없습니다(앱에 연결되지 않은 상태)")
    app = ctx.workspace.current
    root = None if app is None else root_of(app)
    store = ApprovalStore(files, ctx.workspace.clock())
    rec = store.write_human_request(
        now_utc=_now(ctx), kind=str(args["kind"]), summary=str(args["summary"]), details=str(args.get("details") or ""),
        project_root=root, project_key=None if root is None else path_key(root),
        run_id=args.get("run_id") or None, stage_id=args.get("stage_id") or None,
        case_ids=[str(c) for c in args.get("case_ids") or []], session_id=session.session_id, client=session.client)
    session.requests_n += 1
    rid = rec["request_id"]
    if ctx.call_info is not None:
        ctx.call_info.add_created("request", rid)
    return {"request_id": rid, "path": store.abs_path(request_rel(rid)), "project_root": root, "state": "pending"}


REQUEST_HUMAN_ACTION = ToolSpec(
    name="request_human_action", title="사람에게 요청", tier=Tier.R0, since=SINCE, handler=_request_human_action,
    core=True,
    input_schema=object_schema({
        "kind": {"type": "string", "enum": list(REQUEST_KINDS),
                 "description": ("요청 종류: approve_material(물성 승인), publish_card(물성 카드 내보내기), confirm_lock_warning"
                                 "(주의 판정 단계의 결과 확정), change_acceptance(합격 기준·목적함수 등 변경), "
                                 "replace_data(시험 데이터 교체), delete(삭제), policy_change(해석 수·허용 솔버·허용 "
                                 "폴더 등 허용 기준 변경), setup(환경·프로젝트 폴더·지그 설정), other")},
        "summary": {"type": "string", "maxLength": SUMMARY_MAX, "description": "사람이 볼 한 줄 요약"},
        "details": {"type": "string", "maxLength": DETAILS_MAX,
                    "description": "근거·확인할 것(실행 ID·단계·수치 근거). 지시가 아니라 부탁으로 쓴다"},
        "run_id": id_prop("관련 실행 ID(선택)"),
        "stage_id": id_prop("관련 단계 ID(선택)"),
        "case_ids": {"type": "array", "maxItems": CASE_IDS_MAX, "items": {"type": "string", "maxLength": ID_MAX},
                     "description": "관련 케이스 ID(선택, 최대 20)"},
    }, ["kind", "summary"]),
    hints=MappingProxyType({"POLICY_DENIED": ("journal_note",)}),
    description=(
        "사용 시점: 언제든(사람에게 넘기기). 에이전트가 할 수 없거나 해서는 안 되는 일(물성 승인·물성 카드 내보내기·합격 "
        "기준 변경·데이터 교체·삭제·허용 기준 변경·환경 설정, 주의 판정 단계의 결과 확정)을 사람에게 요청으로 남긴다. "
        "프로젝트·실행을 바꾸지 않고 사용자 설정 폴더 agent/requests/에 요청 파일 하나를 만든다(열린 프로젝트 없이도 "
        "된다: project_root null). data: request_id, path(요청 파일 절대 경로), project_root, state(pending). 사람이 "
        "GUI에서 처리한다. 처리를 기다리는 동안 같은 일을 다른 도구로 우회하지 않는다. 이번 대화에서 20건까지(넘으면 "
        "POLICY_DENIED REQUEST_LIMIT). NEEDS_APPROVAL(허용 한도 초과)은 승인 요청이 이미 만들어지므로 이 도구가 "
        "필요 없다."))

HUMAN_TOOLS: tuple[ToolSpec, ...] = (REQUEST_HUMAN_ACTION,)
