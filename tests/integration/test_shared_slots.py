"""단계 37: 가상검증과 최적화를 함께 돌린다 — 프로젝트 worker가 실행 하나를 도는 동안 다음 대기 실행을 보조 프로세스가
맡고, 두 실행의 잡은 PC 전체 공유 자리(솔버 실행 설정의 '최대 동시 작업 수')를 넘지 않는다.

보조 프로세스 대신 같은 프로세스의 스레드로 띄운다(실제 프로세스 띄우기는 `test_helper_process_claims_next_run`).
"""
from __future__ import annotations

import threading
import time

import pytest

from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.ports import JobState, JobStatus
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.bootstrap import _run_slots_reader, user_settings_dir
from ap_pkg_matfit.infrastructure.execution.job_slots import SLOTS_DB_NAME, SqliteJobSlots
from ap_pkg_matfit.infrastructure.execution.local_worker import LocalRunHelpers
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.mock import MockExecutor
from ap_pkg_matfit.worker import WorkerRuntime
from tests.fixtures.chit_project import register_truth
from tests.fixtures.make_project import make_project
from tests.fixtures.verify_project import CASES, VerifyTemplate, copy_env, study_of, verify_template

OK = (RunStatus.SUCCEEDED, RunStatus.COMPLETED_WITH_WARNINGS, RunStatus.GATE_BLOCKED)


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> VerifyTemplate:
    return verify_template(tmp_path_factory.mktemp("verify_tpl"))


class _Trace:
    """잡 제출·완료를 스레드 이름과 함께 기록하고, 동시에 도는 잡 수의 최댓값을 잰다. 잡마다 조회 `polls`번(실제 시간
    `poll_s`씩)이 지나야 끝난다 — 보조 실행이 붙을 시간을 준다."""

    def __init__(self, monkeypatch, polls: int = 4, poll_s: float = 0.02) -> None:
        self.lock = threading.Lock()
        self.log: list[tuple[str, str, str]] = []           # (submit|done, 스레드 이름, 잡 id)
        self.inflight: set[str] = set()
        self.peak = 0
        left: dict[str, int] = {}
        orig_submit, orig_poll = MockExecutor.submit, MockExecutor.poll
        trace = self

        def submit(self, spec):
            handle = orig_submit(self, spec)
            with trace.lock:
                left[handle.scheduler_id] = polls
                trace.inflight.add(handle.scheduler_id)
                trace.peak = max(trace.peak, len(trace.inflight))
                trace.log.append(("submit", threading.current_thread().name, spec.job_id))
            return handle

        def poll(self, handle):
            time.sleep(poll_s)
            with trace.lock:
                if left.get(handle.scheduler_id, 0) > 0:
                    left[handle.scheduler_id] -= 1
                    return JobStatus(JobState.RUNNING)
            st = orig_poll(self, handle)
            if st.state in (JobState.FINISHED, JobState.FAILED, JobState.CANCELLED):
                with trace.lock:
                    if handle.scheduler_id in trace.inflight:
                        trace.inflight.discard(handle.scheduler_id)
                        trace.log.append(("done", threading.current_thread().name, handle.job_id))
            return st

        monkeypatch.setattr(MockExecutor, "submit", submit)
        monkeypatch.setattr(MockExecutor, "poll", poll)

    def threads(self, kind: str) -> set[str]:
        return {t for k, t, _ in self.log if k == kind}


class _ThreadHelpers:
    """RunHelpers 대역: 보조 실행 = 새 앱 인스턴스의 `worker.run_once()`를 스레드로."""

    def __init__(self, make_app) -> None:
        self._make_app = make_app
        self.threads: list[threading.Thread] = []

    def spawn(self) -> None:
        t = threading.Thread(target=lambda: self._make_app().worker.run_once(), name=f"helper{len(self.threads)}")
        self.threads.append(t)
        t.start()

    def busy(self) -> bool:
        return any(t.is_alive() for t in self.threads)


def _serve_with_helpers(app, root, helpers) -> None:
    w = app.worker
    rt = WorkerRuntime(w.store, w.executor, sleep=time.sleep, presence=w.presence, helpers=helpers,
                       run_slots=_run_slots_reader(LocalProjectFiles(root)), helper_grace_s=60.0)
    rt.serve(poll_interval_s=0.05, max_idle_s=0.3)
    for t in helpers.threads:
        t.join(timeout=120)


def test_verify_then_optimization_run_together_within_two_slots(template, tmp_path, monkeypatch):
    env = copy_env(template, tmp_path, monkeypatch)
    env.app().project_service.save_execution_overrides("mock_test", max_parallel_jobs=2)
    app = env.app()
    register_truth(app)                                                  # 최적화 컴파일에 CHIT 데이터셋이 필요하다
    trace = _Trace(monkeypatch)
    vid = app.verify.submit(study_of(env, CASES))                       # 1) 가상검증
    oid = app.run_service.submit(RunRequest("recipe", env.fx.recipe_path))  # 2) 이어서 최적화
    helpers = _ThreadHelpers(env.app)
    _serve_with_helpers(app, env.root, helpers)
    assert app.run_service.status(vid).status == RunStatus.SUCCEEDED
    assert app.run_service.status(oid).status in OK
    assert len(helpers.threads) == 1                                     # 보조 실행 하나가 최적화를 맡았다
    # 두 실행이 겹쳐 돌았다: 보조 실행의 첫 제출이 worker(가상검증)의 마지막 완료보다 앞선다
    main_done = [i for i, (k, t, _) in enumerate(trace.log) if k == "done" and t == "MainThread"]
    helper_submit = [i for i, (k, t, _) in enumerate(trace.log) if k == "submit" and t.startswith("helper")]
    assert helper_submit and main_done and helper_submit[0] < main_done[-1], trace.log
    assert trace.peak <= 2                                               # PC 전체 자리 2개를 넘지 않았다
    assert SqliteJobSlots(user_settings_dir() / SLOTS_DB_NAME).in_use("mock_test") == []


def test_one_slot_keeps_runs_in_order(template, tmp_path, monkeypatch):
    """최대 동시 작업 수 1이면 보조 실행을 띄우지 않는다(예전처럼 실행을 차례로)."""
    env = copy_env(template, tmp_path, monkeypatch)
    env.app().project_service.save_execution_overrides("mock_test", max_parallel_jobs=1)
    app = env.app()
    register_truth(app)
    trace = _Trace(monkeypatch, polls=2, poll_s=0.01)
    vid = app.verify.submit(study_of(env, CASES))
    oid = app.run_service.submit(RunRequest("recipe", env.fx.recipe_path))
    helpers = _ThreadHelpers(env.app)
    _serve_with_helpers(app, env.root, helpers)
    assert helpers.threads == [] and trace.peak == 1
    assert app.run_service.status(vid).status == RunStatus.SUCCEEDED and app.run_service.status(oid).status in OK


def test_helper_process_claims_next_run(tmp_path):
    """실제 보조 프로세스(`worker --once`): 대기 실행 하나를 가져가 끝내고 종료한다."""
    fx = make_project(tmp_path, n_cases=1, budgets=(4, 4), validation=False)
    app = fx.app()
    rid = app.run_service.submit(RunRequest("model_only", fx.recipe_path, case_ids=("bend_a_front",)))
    helpers = LocalRunHelpers(fx.root, "mock_test")
    helpers.spawn()
    end = time.monotonic() + 120
    while helpers.busy() and time.monotonic() < end:
        time.sleep(0.2)
    log = fx.root / ".runtime" / "worker-helper.log"
    assert not helpers.busy(), log
    assert str(app.run_service.status(rid).status) in ("succeeded", "completed_with_warnings"), \
        log.read_text(encoding="utf-8", errors="replace")
