"""run_wait(단계 20 A3 §10): 대기 상한 = min(요청, 서버 설정 run_wait_max_s), 설정은 0~300 s로 자름(기본 50),
끝났거나 사람 확인이 필요하면 바로 돌아오고, 아니면 상한까지 기다린 뒤 still_running과 바뀐 것만 요약."""
from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from ap_pkg_matfit.agent.spec import (
    RUN_WAIT_HARD_MAX_S, RUN_WAIT_MAX_DEFAULT_S, AgentSession, Mode, ServerSettings, ToolContext,
)
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.agent.tools.wait import DEFAULT_WAIT_S, RUN_WAIT, effective_wait_s
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

REG = build_toolset()


class _Reader:
    """상태 목록을 차례로 돌려주는 가짜 RunReader(마지막 상태는 계속)."""

    def __init__(self, statuses, missing: bool = False) -> None:
        self.statuses = list(statuses)
        self.calls = 0
        self.missing = missing

    def summary(self, run_id):
        if self.missing:
            raise MatfitError(ErrorCode.NOT_FOUND, f"실행 없음: {run_id}")
        st = self.statuses[min(self.calls, len(self.statuses) - 1)]
        self.calls += 1
        return SimpleNamespace(status=st, stage_id="static_fit", done_count=self.calls, planned_count=9)

    def events_digest(self, run_id, after_seq):
        return {"last_seq": after_seq + 3, "counts": {"JOB_FINISHED": 3}, "failed_jobs": [],
                "last_search_shift": None, "lock_awaiting": None}


class _Lines:
    def append_line(self, rel, line):
        pass


def _call(reader, args, settings=ServerSettings()):
    app = SimpleNamespace(run_reader=reader, clock=None, line_appender=_Lines(), project_root=Path("/p"))
    ctx = ToolContext(app, AgentSession("ses-w", Mode.READ_ONLY, "t"), settings)
    t0 = time.monotonic()
    env = REG.call(ctx, "run_wait", {"run_id": "run-1", **args})
    return env, time.monotonic() - t0


def test_settings_cap_is_clamped():
    assert ServerSettings().run_wait_max_s == RUN_WAIT_MAX_DEFAULT_S == 50.0
    assert ServerSettings(run_wait_max_s=1000).run_wait_max_s == RUN_WAIT_HARD_MAX_S == 300.0
    assert ServerSettings(run_wait_max_s=-5).run_wait_max_s == 0.0
    assert effective_wait_s(25, 50) == 25 and effective_wait_s(100, 50) == 50 and effective_wait_s(100, 300) == 100
    assert effective_wait_s(-1, 50) == 0.0
    props = RUN_WAIT.input_schema["properties"]
    assert props["timeout_s"]["default"] == DEFAULT_WAIT_S == 25 and props["timeout_s"]["maximum"] == 300


def test_finished_run_returns_at_once_with_changes_only():
    env, dt = _call(_Reader(["succeeded"]), {"after_seq": 10})
    d = env["data"]
    assert env["ok"] and dt < 1.0
    assert (d["finished"], d["still_running"], d["reason"], d["status"]) == (True, False, "finished", "succeeded")
    assert (d["after_seq"], d["last_seq"], d["changed"], d["counts"]) == (10, 13, True, {"JOB_FINISHED": 3})
    assert d["wait_limit_s"] == 25 and d["capped"] is False


def test_running_run_times_out_with_still_running():
    env, dt = _call(_Reader(["running"]), {"timeout_s": 0})
    d = env["data"]
    assert env["ok"] and dt < 1.0
    assert (d["still_running"], d["finished"], d["reason"], d["waited_s"]) == (True, False, "timeout", 0.0)


def test_request_above_server_cap_is_clamped():
    reader = _Reader(["running"])
    env, dt = _call(reader, {"timeout_s": 25}, ServerSettings(run_wait_max_s=0.2, poll_s=0.05))
    d = env["data"]
    assert d["wait_limit_s"] == 0.2 and d["capped"] is True and d["reason"] == "timeout"
    assert dt < 5.0 and reader.calls >= 2


def test_polls_until_finished():
    reader = _Reader(["queued", "running", "running", "completed_with_warnings"])
    env, _ = _call(reader, {"timeout_s": 30}, ServerSettings(poll_s=0.01))
    assert env["data"]["reason"] == "finished" and env["data"]["status"] == "completed_with_warnings"


@pytest.mark.parametrize("status", ["awaiting_lock", "interrupted"])
def test_needs_attention_returns_at_once(status):
    env, dt = _call(_Reader([status]), {"timeout_s": 30})
    d = env["data"]
    assert dt < 1.0 and (d["reason"], d["still_running"], d["finished"]) == ("needs_attention", True, False)


def test_missing_run_is_not_found_with_hint():
    env, _ = _call(_Reader(["running"], missing=True), {})
    assert env["error"]["code"] == "NOT_FOUND" and env["error"]["hint"] == ["run_list"]
