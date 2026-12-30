"""단계 36: 동시 해석 칸을 비우지 않는다 — 계획 파일에 '한 회차의 해석 수'가 없으면 최적화기가 다음 결과 없이 낼 수
있는 후보(적응형 = 라운드 끝까지)를 한 번에 받아, 해석 하나가 끝나면 다음 후보를 바로 넣는다. 결과는 회차 단위로
돌던 때(batch_size 지정)와 바이트까지 같다."""
from __future__ import annotations

import json

import pytest
import yaml

from ap_pkg_matfit.application.events import MessageCode, RunStatus
from ap_pkg_matfit.application.ports import JobState, JobStatus
from ap_pkg_matfit.infrastructure.solvers.mock import MockExecutor
from tests.fixtures.make_project import make_project, submit_and_run

STAGES = (("static_fit", "results/stage1"), ("impact_fit", "results/stage2"))


def _fixed_batch_recipe(fx, batch: int) -> str:
    """같은 계획에 '한 회차의 해석 수'만 적은 사본(예전처럼 회차 단위로 돈다)."""
    data = yaml.safe_load((fx.root / fx.recipe_path).read_text(encoding="utf-8"))
    for st in data["stages"]:
        st["optimizer"]["batch_size"] = batch
    rel = "recipes/fixed_batch.yaml"
    (fx.root / rel).write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return rel


def _plan(fx, run_id) -> dict:
    return json.loads((fx.root / "runs" / run_id / "snapshot" / "plan.json").read_bytes())["plan"]


def _read(fx, run_id, rel) -> bytes:
    return (fx.root / "runs" / run_id / rel).read_bytes()


@pytest.mark.parametrize("optimizer", ["lhs_search@1", "adaptive_lhs@3"])
def test_fill_slots_gives_same_results_as_fixed_batches(tmp_path, optimizer):
    fx = make_project(tmp_path, n_cases=1, budgets=(10, 6), validation=False, optimizer=optimizer)
    fx.app().project_service.save_execution_overrides("mock_test", max_parallel_jobs=2)
    app = fx.app()
    fill = submit_and_run(app, fx.recipe_path)
    fixed = submit_and_run(app, _fixed_batch_recipe(fx, 2))
    for run_id in (fill, fixed):
        assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    assert [s.get("fill_slots", False) for s in _plan(fx, fill)["stages"] if s["kind"] == "fit"] == [True, True]
    assert [s.get("fill_slots", False) for s in _plan(fx, fixed)["stages"] if s["kind"] == "fit"] == [False, False]
    assert all(s["batch_size"] == 2 for s in _plan(fx, fixed)["stages"] if s["kind"] == "fit")
    for _sid, rd in STAGES:
        for name in ("stage_result.json", "evaluations.json", "gate.json", "best_curves.csv"):
            assert _read(fx, fill, f"{rd}/{name}") == _read(fx, fixed, f"{rd}/{name}"), (rd, name)
    # 빈 칸 채우기는 한 번에 더 많이 제안한다(lhs = 예산 전부, 적응형 = 라운드 끝까지)
    def proposed(run_id):
        return [len(e.detail.split(",")) for e in app.run_service.events(run_id, 0)
                if e.message_code == MessageCode.BATCH_PROPOSED and e.stage_id == "static_fit"]
    assert max(proposed(fill)) > 2 and max(proposed(fixed)) == 2
    assert sum(proposed(fill)) == sum(proposed(fixed))           # 적응형은 일찍 끝내도 같은 곳에서 끝냄


def _slow_poll(monkeypatch, slow: str, polls: int, log: list[tuple[str, str]]):
    """`slow` 후보의 잡만 `polls`번 조회해야 끝나게 하고, 제출·완료 순서를 `log`에 남긴다."""
    left: dict[str, int] = {}
    orig_submit, orig_poll = MockExecutor.submit, MockExecutor.poll

    def submit(self, spec):
        log.append(("submit", spec.job_id))
        handle = orig_submit(self, spec)
        left[handle.scheduler_id] = polls if f".{slow}." in spec.job_id else 0
        return handle

    def poll(self, handle):
        if left.get(handle.scheduler_id, 0) > 0:
            left[handle.scheduler_id] -= 1
            return JobStatus(JobState.RUNNING)
        st = orig_poll(self, handle)
        if st.state == JobState.FINISHED and ("done", handle.job_id) not in log:
            log.append(("done", handle.job_id))
        return st

    monkeypatch.setattr(MockExecutor, "submit", submit)
    monkeypatch.setattr(MockExecutor, "poll", poll)


def _stage_log(log, stage="static_fit"):
    return [(k, j.split(".")[2]) for k, j in log if j.split(".")[1] == stage]


def _max_in_flight(log) -> int:
    cur, top = set(), 0
    for k, c in log:
        cur.add(c) if k == "submit" else cur.discard(c)
        top = max(top, len(cur))
    return top


@pytest.mark.parametrize("fixed", [False, True])
def test_next_job_starts_as_soon_as_one_finishes(tmp_path, monkeypatch, fixed):
    """c0002가 오래 걸릴 때: 빈 칸 채우기는 c0001이 끝나자마자 c0003을 넣고(c0002가 끝나기 전),
    회차 단위(batch_size 2)는 c0002가 끝나야 c0003을 넣는다. 어느 쪽이든 동시 해석 수(2)는 넘지 않는다."""
    fx = make_project(tmp_path, n_cases=1, budgets=(6, 2), validation=False)
    fx.app().project_service.save_execution_overrides("mock_test", max_parallel_jobs=2)
    log: list[tuple[str, str]] = []
    _slow_poll(monkeypatch, "c0002", 5, log)
    app = fx.app()
    run_id = submit_and_run(app, _fixed_batch_recipe(fx, 2) if fixed else fx.recipe_path)
    # 예산 6이라 굽힘 합격 기준에 못 미쳐 멈출 수 있다 — 굽힘 단계 6개 해석은 어느 쪽이든 끝난다
    assert app.run_service.status(run_id).status in (RunStatus.SUCCEEDED, RunStatus.GATE_BLOCKED)
    seq = _stage_log(log)
    assert sorted(c for k, c in seq if k == "done") == [f"c{i:04d}" for i in range(1, 7)]
    assert _max_in_flight(seq) == 2
    third, slow_done = seq.index(("submit", "c0003")), seq.index(("done", "c0002"))
    if fixed:
        assert third > slow_done, seq
    else:
        assert third < slow_done, seq
        # c0002가 도는 동안 나머지 후보가 차례로 다른 칸을 쓴다
        assert [c for k, c in seq[:slow_done] if k == "submit"] == ["c0001", "c0002", "c0003", "c0004", "c0005",
                                                                   "c0006"], seq
