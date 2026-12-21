"""실행 대기 도구(R0, A3 §10): run_wait — 실행이 끝나거나 사람 확인이 필요해질 때까지(또는 대기 상한까지) 기다리고,
`after_seq` 뒤에 바뀐 것만 요약한다(`RunReader.events_digest`와 같은 요약)."""
from __future__ import annotations

import time
from types import MappingProxyType
from typing import Any, Mapping

from ap_pkg_matfit.application.events import TERMINAL, RunStatus

from ..spec import Tier, ToolContext, ToolSpec
from .common import fit_budget, id_prop, object_schema, service

SINCE = "0.2.0"
DEFAULT_WAIT_S = 25
HARD_MAX_WAIT_S = 300
# 끝나지 않았지만 기다려도 바뀌지 않는 상태: 사람이 Lock을 확정하거나 실행을 재개해야 한다
NEEDS_ATTENTION = (RunStatus.AWAITING_LOCK, RunStatus.INTERRUPTED)


def effective_wait_s(requested: float, cap: float) -> float:
    """실제 대기 상한 = min(요청, 서버 설정 상한), 0 이상."""
    return max(0.0, min(float(requested), float(cap)))


def _settled(status: str) -> bool:
    st = RunStatus(str(status))
    return st in TERMINAL or st in NEEDS_ATTENTION


def _run_wait(ctx: ToolContext, args: Mapping[str, Any]) -> object:
    reader = service(ctx, "run_reader")
    run_id = args["run_id"]
    after = int(args["after_seq"])
    requested = float(args["timeout_s"])
    limit = effective_wait_s(requested, ctx.settings.run_wait_max_s)
    t0 = time.monotonic()
    status = str(reader.summary(run_id).status)          # 없는 실행 → NOT_FOUND(기다리지 않음)
    while not _settled(status):
        left = limit - (time.monotonic() - t0)
        if left <= 0:
            break
        time.sleep(min(ctx.settings.poll_s, left))
        status = str(reader.summary(run_id).status)
    waited = time.monotonic() - t0
    digest = reader.events_digest(run_id, after)
    s = reader.summary(run_id)
    status = str(s.status)
    finished = RunStatus(status) in TERMINAL
    reason = "finished" if finished else ("needs_attention" if RunStatus(status) in NEEDS_ATTENTION else "timeout")
    data: dict[str, Any] = {
        "run_id": run_id, "status": status, "finished": finished, "still_running": not finished, "reason": reason,
        "waited_s": round(waited, 1), "wait_limit_s": round(limit, 3), "capped": requested > limit,
        "stage_id": s.stage_id, "done": s.done_count, "planned": s.planned_count,
        "after_seq": after, "last_seq": digest["last_seq"], "changed": digest["last_seq"] > after,
        "counts": digest["counts"], "failed_jobs": digest["failed_jobs"],
        "last_search_shift": digest["last_search_shift"], "lock_awaiting": digest["lock_awaiting"]}
    return fit_budget(data, ("failed_jobs",))


RUN_WAIT = ToolSpec(
    name="run_wait", title="실행 대기", tier=Tier.R0, since=SINCE, handler=_run_wait, core=True,
    input_schema=object_schema({
        "run_id": id_prop("실행 ID(run-…)"),
        "after_seq": {"type": "integer", "minimum": 0, "default": 0,
                      "description": "이 번호 뒤 진행 기록만 요약(이전 run_wait·run_events_digest의 last_seq)"},
        "timeout_s": {"type": "integer", "minimum": 0, "maximum": HARD_MAX_WAIT_S, "default": DEFAULT_WAIT_S,
                      "description": "최대 대기 초(기본 25). 서버 설정 상한(기본 50 s)을 넘으면 상한까지만 기다린다"}},
        ["run_id"]),
    hints=MappingProxyType({"NOT_FOUND": ("run_list",)}),
    description=(
        "화면: 5. 실행·진행 상황. 실행이 끝나거나(finished) 사람 확인이 필요해질 때까지(awaiting_lock 사람의 결과 "
        "확정 대기, interrupted 이어서 실행 필요) 최대 timeout_s초 기다린 뒤 after_seq 뒤에 바뀐 것만 요약한다: status, "
        "reason(finished·needs_attention·timeout), still_running, 진행 수(done/planned)·현재 단계, last_seq(다음 "
        "호출의 after_seq), 진행 기록 코드별 수, 실패한 해석(최신 20), 마지막 탐색 범위 조정 기록, 결과 확정 대기 단계. "
        "대기 상한은 서버 설정(기본 50 s)이라 긴 실행은 still_running=true면 last_seq를 이어 붙여 다시 부른다. 기다리는 "
        "동안 다른 도구 호출은 순서를 기다린다."))
