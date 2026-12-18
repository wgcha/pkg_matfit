"""에이전트 프로그램 호스트 시험 도우미(단계 20 A2): 사용자 설정 폴더 = tmp인 `AgentProgram`(정책·승인 키·장부·
예산 잠금·승인 요청이 모두 그 폴더 아래)과 정책 쓰기·장부 읽기·작업 공간 문맥.

`AP_PKG_MATFIT_SETTINGS`를 tmp의 settings.json으로 옮겨(monkeypatch) 사용자 실제 설정 폴더를 건드리지 않는다."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from ap_pkg_matfit.agent.spec import AgentSession, Mode, ServerSettings, ToolContext
from ap_pkg_matfit.agent.workspace import AgentWorkspace
from ap_pkg_matfit.application.agent_policy import LEDGER_REL
from ap_pkg_matfit.bootstrap import AgentProgram, AppOverrides
from ap_pkg_matfit.infrastructure.files.agent_settings import POLICY_FILE
from tests.fixtures.make_project import FakeClock

SESSION_ID = "ses-20261208T090000-abcdef"


@dataclass
class HostFixture:
    host: AgentProgram
    settings_dir: Path
    clock: FakeClock

    def write_policy(self, data: Mapping[str, Any] | str) -> Path:
        """정책 파일(dict는 JSON으로, str은 그대로 — 형식 오류 시험)."""
        p = self.settings_dir / POLICY_FILE
        p.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return p

    def ledger(self) -> list[dict[str, Any]]:
        p = self.settings_dir.joinpath(*LEDGER_REL.split("/"))
        if not p.is_file():
            return []
        return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]

    def ledger_path(self) -> Path:
        return self.settings_dir.joinpath(*LEDGER_REL.split("/"))

    def workspace(self, app: Any = None) -> AgentWorkspace:
        return AgentWorkspace(self.host, app)

    def ctx(self, app: Any = None, mode: Mode = Mode.OPERATE, session_id: str = SESSION_ID,
            workspace: AgentWorkspace | None = None, settings: ServerSettings | None = None) -> ToolContext:
        ws = workspace if workspace is not None else self.workspace(app)
        return ToolContext(session=AgentSession(session_id, mode, "pytest"), settings=settings, workspace=ws)

    def files_under(self, rel_dir: str) -> list[str]:
        d = self.settings_dir.joinpath(*rel_dir.split("/"))
        return sorted(p.name for p in d.iterdir()) if d.is_dir() else []


def make_host(tmp_path: Path, monkeypatch, *, profile: str | None = "mock_test", lock_label: str = "mcp",
              recent: Sequence[str] = (), pinned: Sequence[str] = (), clock: FakeClock | None = None) -> HostFixture:
    """tmp 사용자 설정 폴더(`<tmp>/user`)를 쓰는 `AgentProgram`. `recent`·`pinned`를 주면 settings.json에 적는다."""
    settings = Path(tmp_path) / "user" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    if recent or pinned:
        settings.write_text(json.dumps({"recent_projects": list(recent), "pinned_projects": list(pinned)},
                                       ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("AP_PKG_MATFIT_SETTINGS", str(settings))
    clock = clock or FakeClock()
    host = AgentProgram(profile, AppOverrides(clock=clock, launch_worker=False, lock_label=lock_label))
    return HostFixture(host, settings.parent, clock)
