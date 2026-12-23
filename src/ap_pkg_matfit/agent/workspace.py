"""작업 공간(단계 20 §10.4): 프로그램 단위 에이전트 — MCP 서버 세션이 지금 연 프로젝트.

서버는 프로젝트 없이 시작할 수 있고(`matfit mcp`의 `--project`는 선택), 에이전트가 `project_recent`로 찾아
`project_open`으로 열고 바꾼다. 프로젝트 도구는 `ToolContext.app`으로 열린 프로젝트의 App을 받는데, 열린 프로젝트가
없으면 `NoOpenProject`(INVALID_STATE, hint `project_recent`·`project_open`)다. 그래서 기존 프로젝트 도구 핸들러는
그대로 둔다.

프로젝트 열기·최근 프로젝트 목록·project.json 요약 읽기·프로젝트 없이 쓰는 감사 기록기·시계·레지스트리는 진입점이
조립해 넘기는 `ProgramHost`(bootstrap)가 한다 — agent는 bootstrap·infrastructure를 import하지 않는다.

A2 §9.6.5(프로젝트 전환과 기대 해시): `epoch`는 `open()`이 실제로 다른 프로젝트로 바꿀 때마다 +1(없음 → 프로젝트 포함).
레지스트리는 성공한 호출 결과의 `manifest_hash`를 그때 `epoch`에 발급된 것으로 `issue()`에 남기고, 쓰기 가드는 세션
안에서 프로젝트를 바꾼 적이 있으면(`epoch ≥ 1`) 지금 `epoch`에 발급된 해시만 받는다(`is_issued`). 해시 값은 프로젝트를
가리키지 않으므로(복사본 프로젝트는 해시가 같다) 이렇게 "어느 프로젝트를 연 뒤 받은 해시인지"를 세션이 기억한다.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from ap_pkg_matfit.application.agent_policy import path_key as _policy_path_key
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError

NO_PROJECT_HINT: tuple[str, ...] = ("project_recent", "project_open")
NO_PROJECT_MESSAGE = "열린 프로젝트가 없습니다: project_recent로 찾아 project_open으로 여세요"


class NoOpenProject(MatfitError):
    """열린 프로젝트 없이 프로젝트 도구를 불렀다. 봉투 `hint`는 도구 정의와 무관하게 `NO_PROJECT_HINT`."""

    hint: tuple[str, ...] = NO_PROJECT_HINT

    def __init__(self) -> None:
        super().__init__(ErrorCode.INVALID_STATE, NO_PROJECT_MESSAGE,
                         issues=(Issue(ErrorCode.INVALID_STATE, "project", "열린 프로젝트 없음"),))


@dataclass(frozen=True, slots=True)
class ProjectPeek:
    """최근 프로젝트 목록 한 줄에 쓰는 요약(project.json을 열지 않고 읽기만)."""
    path: str
    exists: bool                # 폴더가 있다
    is_project: bool            # project.json이 있다
    name: str | None = None     # project.json의 name(없거나 못 읽으면 None)
    project_id: str | None = None


class ProgramHost(Protocol):
    """진입점(bootstrap)이 조립해 넘기는 프로그램 단위 기능.

    A2 선택 멤버(없는 호스트는 `getattr`로 없음으로 본다 — 비용 도구는 닫힌 쪽으로 실패):
    `settings_dir`(사용자 설정 폴더 Path), `agent_policy`(AgentPolicySource, `agent_policy.json`), `approval_keys`
    (ApprovalKeyStore, `agent_approval.key`), `agent_files`(사용자 설정 폴더 기준 ProjectFiles — `agent/` 아래만 씀:
    장부·승인 요청·사람 요청), `budget_lock`(ProjectLock, `agent/budget.lock`), `run_states(refs) -> {(project_root,
    run_id): status | None}`(다른 프로젝트 실행 색인을 읽기 전용으로), `create_project(root, template_id, project_id, name,
    profile_id, provenance) -> None`, `profile_exists(profile_id) -> bool`, `default_profile: str | None`,
    `remember_project(path) -> bool`(GUI 최근 목록 맨 앞, 사용자 설정을 못 읽으면 쓰지 않고 False).
    단계 22 K5: `knowledge() -> KnowledgeService`(프로젝트 없이 병합 카탈로그·피팅 이력만 읽음, `material_knowledge`)."""
    clock: Any                  # Clock — 프로젝트 없이 부른 도구의 감사 로그 시각·세션 ID
    line_appender: Any          # LineAppender — 사용자 설정 폴더 기준(`agent/audit.jsonl`)
    registry: Any               # 프로그램 레지스트리(시험·재료 모델·최적화기·솔버 목록, registry_list)

    def open_project(self, root: Path) -> Any:
        """프로젝트 App 조립·확인. 폴더·project.json 없음 → NOT_FOUND, v1 → MIGRATION_REQUIRED."""
        ...

    def recent_projects(self) -> tuple[str, ...]:
        """GUI 최근 프로젝트 목록(사용자 설정, 최신 먼저)."""
        ...

    def pinned_projects(self) -> tuple[str, ...]:
        ...

    def settings_problem(self) -> str | None:
        """사용자 설정을 못 읽었으면 사유(그때 목록은 빈 것), 아니면 None. 선택 — 없는 호스트는 None으로 본다."""
        ...

    def peek_project(self, path: str) -> ProjectPeek:
        ...


def path_key(path: str | os.PathLike[str]) -> str:
    """같은 폴더 비교용 키(정규화 + `os.path.normcase`: 대소문자는 Windows에서만 무시, POSIX는 구별 — 검증 뒤 수정
    2026-12-18). `application.agent_policy.path_key` 그대로(허용 폴더·승인 `project_key`와 같은 규칙)."""
    return _policy_path_key(path)


class AgentWorkspace:
    """세션의 작업 공간: 열린 프로젝트(App) 하나와 프로그램 호스트. 호출은 한 번에 하나씩 온다(MCP 서버 잠금)."""

    def __init__(self, host: ProgramHost | None = None, current: Any = None) -> None:
        self._host = host
        self._current = current
        self._epoch = 0
        self._issued: set[str] = set()

    @property
    def host(self) -> ProgramHost | None:
        return self._host

    @property
    def current(self) -> Any:
        """열린 프로젝트의 App(없으면 None)."""
        return self._current

    @property
    def root(self) -> Path | None:
        root = getattr(self._current, "project_root", None) if self._current is not None else None
        return None if root is None else Path(root)

    def require(self) -> Any:
        if self._current is None:
            raise NoOpenProject()
        return self._current

    @property
    def epoch(self) -> int:
        """세션 안에서 프로젝트를 바꾼 횟수(0 = 세션 시작 때 연 프로젝트 그대로, §9.6.5)."""
        return self._epoch

    def issue(self, manifest_hash: str) -> None:
        """지금 `epoch`에 이 해시를 에이전트에게 줬다(레지스트리가 성공한 호출의 `data.manifest_hash`로 부른다)."""
        self._issued.add(str(manifest_hash))

    def is_issued(self, manifest_hash: str) -> bool:
        return str(manifest_hash) in self._issued

    def open(self, path: str | os.PathLike[str]) -> Any:
        """프로젝트를 연다(같은 폴더면 지금 App 그대로). 실패하면 열려 있던 프로젝트가 그대로 남는다. 다른 프로젝트로
        바꾸면 `epoch` + 1, 발급 기록을 비운다."""
        root = self.root
        if root is not None and path_key(root) == path_key(path):
            return self._current
        if self._host is None:
            raise MatfitError(ErrorCode.INVALID_STATE, "이번 연결에서는 프로젝트를 열 수 없습니다(앱에 연결되지 않은 상태)")
        app = self._host.open_project(Path(path))
        self._current = app
        self._epoch += 1
        self._issued.clear()
        return app

    def audit_sink(self) -> Any:
        """감사 로그를 쓸 곳: 열린 프로젝트 App(`<project>/agent/audit.jsonl`), 없으면 호스트(사용자 설정 폴더)."""
        return self._current if self._current is not None else self._host

    def clock(self) -> Any:
        return getattr(self.audit_sink(), "clock", None)

    def registry(self) -> Any:
        """열린 프로젝트의 레지스트리, 없으면 프로그램 레지스트리(같은 등록 목록)."""
        return getattr(self.audit_sink(), "registry", None)
