"""P4: 병렬 Stage(같은 Wave) — 라운드 동기 실행, 단독 직렬과 결과 동일, 한 실행기에 동시 제출, 장애 재개."""
from __future__ import annotations

import json

import pytest
import yaml

from ap_pkg_matfit.application.evaluations import EvaluationRunner
from ap_pkg_matfit.application.events import MessageCode, RunStatus
from ap_pkg_matfit.application.ports import JobState
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.infrastructure.solvers.mock import InjectedCrash, MockExecutor, MockOptions
from tests.fixtures.make_project import make_project, submissions, submit_and_run

BUDGETS = (6, 5)
STAGES = (("static_fit", "results/stage1"), ("impact_fit", "results/stage2"))


@pytest.fixture
def par(tmp_path):
    fx = make_project(tmp_path, n_cases=1, budgets=BUDGETS, parallel_impact=True)
    fx.app().project_service.save_execution_overrides("mock_test", max_parallel_jobs=4)
    return fx


def _solo_recipe(fx, stage_id: str) -> str:
    data = yaml.safe_load((fx.root / fx.recipe_path).read_text(encoding="utf-8"))
    data["stages"] = [dict(s) for s in data["stages"] if s["id"] == stage_id]
    data["stages"][0].pop("parallel", None)
    data.pop("validation", None)
    rel = f"recipes/solo_{stage_id}.yaml"
    (fx.root / rel).write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return rel


def _read(fx, run_id, rel) -> bytes:
    return (fx.root / "runs" / run_id / rel).read_bytes()


def test_parallel_wave_matches_solo_serial(par, monkeypatch):
    calls: list[set[str]] = []
    orig = EvaluationRunner.run

    def run(self, requests):
        calls.append({r.job_id.split(".")[1] for r in requests})
        return orig(self, requests)

    monkeypatch.setattr(EvaluationRunner, "run", run)
    log: list[tuple[str, str]] = []
    orig_submit, orig_poll = MockExecutor.submit, MockExecutor.poll

    def submit(self, spec):
        log.append(("submit", spec.job_id))
        return orig_submit(self, spec)

    def poll(self, handle):
        st = orig_poll(self, handle)
        if st.state == JobState.FINISHED:
            log.append(("done", handle.job_id))
        return st

    monkeypatch.setattr(MockExecutor, "submit", submit)
    monkeypatch.setattr(MockExecutor, "poll", poll)

    app = par.app()
    run_id = submit_and_run(app, par.recipe_path)
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    table = app.run_service.stage_table(run_id)
    assert [(r.stage_id, r.wave, r.kind) for r in table] == [
        ("static_fit", 0, "fit"), ("impact_fit", 0, "fit"), ("validation", 1, "validate")]

    # 한 라운드의 요청이 두 Stage에 걸쳐 평가 실행기 한 번에 들어간다
    assert {"static_fit", "impact_fit"} in calls
    # 같은 시점에 두 Stage의 잡이 함께 제출돼 있다(max_parallel_jobs=4)
    in_flight: set[str] = set()
    overlap = False
    for kind, job in log:
        stage = job.split(".")[1]
        if kind == "submit":
            in_flight.add(job)
        elif job in in_flight:
            in_flight.discard(job)
        if len({j.split(".")[1] for j in in_flight}) == 2:
            overlap = True
    assert overlap, log

    # Wave 이벤트·체크포인트 커서
    events = list(app.run_service.events(run_id, 0))
    started = [e for e in events if e.message_code == MessageCode.STAGE_STARTED and e.stage_id != "validation"]
    assert [e.detail for e in started] == ["bending.3point@1 wave=0", "impact.compact@1 wave=0"]
    assert all(e.planned_count == sum(BUDGETS) for e in started)
    cp_files = sorted((par.root / "runs" / run_id / "checkpoints").glob("*.json"))
    first = json.loads(cp_files[0].read_bytes())
    assert first["phase"] == "proposed" and [c["stage_id"] for c in first["cursors"]] == ["static_fit", "impact_fit"]

    # 각 Stage 결과 = 같은 Stage를 단독 직렬로 돌린 결과(바이트 동일)
    for stage_id, rd in STAGES:
        solo = submit_and_run(par.app(), _solo_recipe(par, stage_id))
        assert par.app().run_service.status(solo).status == RunStatus.SUCCEEDED
        for name in ("stage_result.json", "evaluations.json", "gate.json"):
            assert _read(par, run_id, f"{rd}/{name}") == _read(par, solo, f"results/stage1/{name}"), (stage_id, name)


@pytest.mark.parametrize("crash_after", [3, 7])
def test_parallel_wave_crash_resume_same_result(par, crash_after):
    ref = submit_and_run(par.app(), par.recipe_path)
    app = par.app(MockOptions(crash_after_jobs=crash_after))
    run_id = app.run_service.submit(RunRequest("recipe", par.recipe_path))
    with pytest.raises(InjectedCrash):
        app.worker.run_once()
    assert app.run_service.status(run_id).status == RunStatus.INTERRUPTED
    app.run_service.resume(run_id)
    assert app.worker.run_once() == run_id
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    subs = submissions(par.root, run_id)
    assert len(subs) == len(set(subs))
    for _, rd in STAGES:
        for name in ("stage_result.json", "evaluations.json"):
            assert _read(par, run_id, f"{rd}/{name}") == _read(par, ref, f"{rd}/{name}")
    assert _read(par, run_id, "results/frozen_result.json") == _read(par, ref, "results/frozen_result.json")
    # told 목록 중복 없음(같은 배치 tell 1회)
    for p in (par.root / "runs" / run_id / "checkpoints").glob("*.json"):
        for cur in json.loads(p.read_bytes()).get("cursors", []):
            told = json.loads(cur["optimizer_state"]["payload_json"])["told"]
            assert len(told) == len(set(map(str, told))), p.name


def test_adaptive_lhs_recipe_runs(tmp_path):
    fx = make_project(tmp_path, n_cases=1, budgets=(12, 6), optimizer="adaptive_lhs@1")
    app = fx.app()
    run_id = submit_and_run(app, fx.recipe_path)
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    result = json.loads(_read(fx, run_id, "results/stage1/stage_result.json"))
    assert result["budget_used"] == 12 and result["status"] == "completed"
    ids = [c["candidate_id"] for c in result["candidates"]]
    assert ids == [f"c{i:04d}" for i in range(1, 13)]
    # 결정성: 같은 레시피 재실행 결과 바이트 동일
    again = submit_and_run(app, fx.recipe_path)
    for rel in ("results/stage1/stage_result.json", "results/stage2/stage_result.json",
                "results/frozen_result.json"):
        assert _read(fx, run_id, rel) == _read(fx, again, rel)


def test_adaptive_lhs2_recipe_runs_deterministically(tmp_path):
    """adaptive_lhs@2도 파이프라인에서 끝까지 돌고(조기 종료면 예산보다 적게) 재실행 결과가 같다."""
    fx = make_project(tmp_path, n_cases=1, budgets=(12, 6), optimizer="adaptive_lhs@2")
    app = fx.app()
    run_id = submit_and_run(app, fx.recipe_path)
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    result = json.loads(_read(fx, run_id, "results/stage1/stage_result.json"))
    assert 1 <= result["budget_used"] <= 12 and result["status"] == "completed"
    again = submit_and_run(app, fx.recipe_path)
    for rel in ("results/stage1/stage_result.json", "results/frozen_result.json"):
        assert _read(fx, run_id, rel) == _read(fx, again, rel)
