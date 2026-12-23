"""도구 정의·등급·모드·세션(단계 20 §2)."""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from enum import IntEnum, StrEnum
from types import MappingProxyType
from typing import Any, Callable, Mapping

from .workspace import AgentWorkspace

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,47}$")
MAX_DESCRIPTION = 1200
MAX_CLIENT = 40


class Tier(IntEnum):
    R0 = 0      # 읽기
    R1 = 1      # 초안 쓰기
    R2 = 2      # 확정·실행
    R3 = 3      # 사람 전용(어느 모드도 불가)


class Mode(StrEnum):
    READ_ONLY = "read_only"
    ASSIST = "assist"
    OPERATE = "operate"


MODE_MAX_TIER: Mapping[Mode, Tier] = MappingProxyType({Mode.READ_ONLY: Tier.R0, Mode.ASSIST: Tier.R1,
                                                       Mode.OPERATE: Tier.R2})

Handler = Callable[["ToolContext", Mapping[str, Any]], object]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str                       # ^[a-z][a-z0-9_]{2,47}$, 전역 유일
    title: str                      # 한 줄 한국어(목록 표시)
    description: str                # 모델용: 어느 단계 도구인지, 언제 쓰는지, 결과 뜻, 주의. ≤ 1200자
    input_schema: Mapping[str, Any]  # §4 부분집합 JSON Schema
    tier: Tier
    since: str                      # 도입 toolset 버전
    handler: Handler                # data(JSON 직렬화 가능) 반환 또는 MatfitError
    # ErrorCode 값 → 다음에 부를 도구(결정적). 기본값은 factory로: Python 3.11은 mappingproxy 기본값을 거부한다
    hints: Mapping[str, tuple[str, ...]] = field(default_factory=lambda: MappingProxyType({}))
    deprecated_by: str | None = None
    core: bool = False              # `--toolset core`(자주 쓰는 도구 묶음)에도 낸다(A3 §10)


def new_session_id(now_utc: str) -> str:
    """`ses-<UTC yyyymmddThhmmss>-<6hex>` (시각은 ISO-8601 `Z` 문자열에서)."""
    digits = now_utc[:19].replace("-", "").replace(":", "")
    return f"ses-{digits}-{uuid.uuid4().hex[:6]}"


@dataclass
class AgentSession:
    session_id: str
    mode: Mode
    client: str                     # "cli", MCP 클라이언트 이름 등(≤ 40자, 표시용)
    seq: int = 0                    # 세션 안 호출 순번(감사 로그)
    requests_n: int = 0             # 이 세션이 만든 사람 요청 수(request_human_action, A2 §9.3.2 세션당 상한)

    def __post_init__(self) -> None:
        self.mode = Mode(self.mode)
        self.client = " ".join(str(self.client or "").split())[:MAX_CLIENT] or "unknown"

    @classmethod
    def start(cls, mode: Mode | str, client: str, now_utc: str) -> "AgentSession":
        return cls(new_session_id(now_utc), Mode(mode), client)


RUN_WAIT_MAX_DEFAULT_S = 50.0      # run_wait 대기 상한 기본(서버 설정 run_wait_max_s)
RUN_WAIT_HARD_MAX_S = 300.0        # 서버 설정으로도 넘을 수 없는 상한
RUN_WAIT_POLL_S = 1.0              # run_wait 상태 확인 간격


@dataclass(frozen=True, slots=True)
class ServerSettings:
    """서버(세션) 설정(A3 §10). `run_wait_max_s`는 0~300 s로 자른다(클라이언트 도구 호출 제한이 60 s 안팎인 경우가
    많아 기본 50 s)."""
    run_wait_max_s: float = RUN_WAIT_MAX_DEFAULT_S
    poll_s: float = RUN_WAIT_POLL_S

    def __post_init__(self) -> None:
        object.__setattr__(self, "run_wait_max_s", min(max(float(self.run_wait_max_s), 0.0), RUN_WAIT_HARD_MAX_S))
        object.__setattr__(self, "poll_s", max(float(self.poll_s), 0.001))


@dataclass
class CallInfo:
    """호출 하나의 부가 기록(A2 §9.10): 레지스트리가 호출마다 새로 만들어 핸들러(`ctx.call_info`)에 넘기고, 핸들러·가드가
    채운 값을 감사 끝 줄(R1 이상)에 옮긴다. `created`는 R0 한 줄에도(`request_human_action`). `warnings`는 봉투
    `warnings`에 더한다(예: `ledger_bind_failed`)."""
    approval_id: str | None = None                  # 쓴 승인 또는 만든 승인 요청
    cost: dict[str, Any] | None = None              # {jobs, est_wall_s} — 비용 도구만
    charge_id: str | None = None                    # 장부 charge — 비용 도구만
    created: list[dict[str, str]] = field(default_factory=list)   # [{kind, ref}] ≤ 20
    run_id: str | None = None                       # 이번 호출이 만든 실행(인자에 run_id가 없을 때 감사 run_id)
    manifest_hash_after: str | None = None          # 안 채우면 레지스트리가 호출 끝 열린 프로젝트에서 읽는다
    project_root_after: str | None = None
    policy: dict[str, Any] | None = None            # {verdict, reasons} — 비용 도구만
    warnings: list[str] = field(default_factory=list)

    def add_created(self, kind: str, ref: str) -> None:
        if len(self.created) < 20:
            self.created.append({"kind": str(kind), "ref": str(ref)})


@dataclass(frozen=True, slots=True, init=False)
class ToolContext:
    """도구 호출 문맥: 작업 공간(열린 프로젝트, §10.4)·세션·서버 설정·호출 기록(A2 §9.10).

    `ToolContext(app, session[, settings])`(A1~A3 형태)는 그 App이 열린 작업 공간을 만든다. 프로그램 단위 서버는
    `ToolContext(AgentWorkspace(host), session, settings)` 또는 `workspace=`로 넘긴다. `ctx.app`은 열린 프로젝트의
    App(bootstrap.App — agent는 bootstrap을 import하지 않는다)이고, 없으면 `NoOpenProject`(INVALID_STATE).
    레지스트리는 호출마다 `ctx.with_call(CallInfo())` 사본(같은 workspace·session·settings 객체)을 핸들러에 넘긴다."""
    workspace: AgentWorkspace
    session: AgentSession
    settings: ServerSettings
    call_info: CallInfo | None

    def __init__(self, app: Any = None, session: AgentSession | None = None,
                 settings: ServerSettings | None = None, *, workspace: AgentWorkspace | None = None,
                 call_info: CallInfo | None = None) -> None:
        if workspace is None:
            workspace = app if isinstance(app, AgentWorkspace) else AgentWorkspace(current=app)
        elif app is not None:
            raise TypeError("ToolContext: app과 workspace를 함께 줄 수 없다")
        if session is None:
            raise TypeError("ToolContext: session이 필요하다")
        object.__setattr__(self, "workspace", workspace)
        object.__setattr__(self, "session", session)
        object.__setattr__(self, "settings", settings if settings is not None else ServerSettings())
        object.__setattr__(self, "call_info", call_info)

    def with_call(self, info: CallInfo) -> "ToolContext":
        """같은 작업 공간·세션·서버 설정에 호출 기록 `info`를 붙인 사본."""
        return ToolContext(session=self.session, settings=self.settings, workspace=self.workspace, call_info=info)

    @property
    def app(self) -> Any:
        """열린 프로젝트의 App. 없으면 NoOpenProject(INVALID_STATE, hint project_recent·project_open)."""
        return self.workspace.require()
