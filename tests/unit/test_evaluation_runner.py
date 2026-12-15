from __future__ import annotations

import pytest

from ap_pkg_matfit.application.evaluations import EvalOutcome, EvalRequest, EvaluationRunner, ModelBuilder
from ap_pkg_matfit.application.ports import CardContext, ExecutionProfile, JobState
from ap_pkg_matfit.bootstrap import build_registry
from ap_pkg_matfit.domain.errors import ErrorCode
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.mesh import MeshSpec
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.mock import MockOptions, MockSolverProvider
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.make_project import FakeClock, Sleeper

PKG = PackageSpec("pkg_a", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
CASE = CaseSpec("b1", "s", "bending.3point@1", "jig.3pt.std@1", "front", None, "fit",
                (("end_time", 0.015), ("velocity", 100.0)))
MAT = PlasticErosion().resolve(ParameterSet.of({
    "die.rho": 2.33e-9, "die.nu": 0.28, "die.static_e": 1.3e5, "emc.rho": 2e-9, "emc.nu": 0.3,
    "emc.static_e": 2e4, "emc.tens_strain": 0.03}))
CTX = CardContext("mock@1", "ton-mm-s-N-MPa", (("die", 1), ("emc", 2)))
PROFILE = ExecutionProfile("t", "mock@1", executor="in_process", max_parallel_jobs=2, poll_interval_s=0.5,
                           max_attempts=2, backoff_s=5.0, license_wait_s=10.0, license_max_retries=2)


class Ledger:
    def __init__(self, reuse: dict[str, EvalOutcome] | None = None) -> None:
        self.records: list[tuple[str, JobState, int]] = []
        self.reuse = reuse or {}

    def reusable(self, job_id, fingerprint):
        return self.reuse.get(job_id)

    def record(self, job_id, state, attempt, fingerprint, handle=None, outcome=None):
        self.records.append((job_id, state, attempt))


@pytest.fixture(scope="module")
def model(tmp_path_factory):
    reg = build_registry(LocalProjectFiles(tmp_path_factory.mktemp("rm")), None, FakeClock())
    return ModelBuilder(reg, PKG, MeshSpec(target_size_x_mm=0.5, target_size_y_mm=1.0)).build(CASE)


def _run(tmp_path, model, options, n=1, ledger=None, profile=PROFILE):
    files = LocalProjectFiles(tmp_path)
    provider = MockSolverProvider(files, options, FakeClock())
    sleeper = Sleeper()
    runner = EvaluationRunner(provider.components(profile), profile, files, FakeClock(), sleeper, ledger)
    reqs = [EvalRequest(f"r.s.c{i:04d}.b1", model, MAT, CTX, WorkspaceRef(f"runs/r/jobs/s.c{i:04d}.b1"))
            for i in range(1, n + 1)]
    return runner.run(reqs), sleeper, provider, tmp_path


def test_license_wait_then_success(tmp_path, model):
    ledger = Ledger()
    (out,), sleeper, _, root = _run(tmp_path, model, MockOptions(license_busy_polls=2), ledger=ledger)
    assert out.status == "finished" and out.attempts == 3 and out.result is not None
    assert sleeper.calls == [PROFILE.license_wait_s, PROFILE.license_wait_s]
    states = [s for _, s, _ in ledger.records]
    assert states.count(JobState.WAITING_LICENSE) == 2 and states[-1] == JobState.FINISHED
    for a in (1, 2, 3):  # 시도마다 새 폴더
        assert (root / "runs" / "r" / "jobs" / "s.c0001.b1" / f"attempt-{a:04d}" / "deck.json").is_file()


def test_license_retries_exceeded_fails(tmp_path, model):
    (out,), sleeper, _, _ = _run(tmp_path, model, MockOptions(license_busy_polls=10))
    assert out.status == "failed" and out.error_code == ErrorCode.LICENSE_UNAVAILABLE
    assert sleeper.calls == [10.0, 10.0]


def test_output_missing_not_evaluated(tmp_path, model):
    (out,), _, _, _ = _run(tmp_path, model, MockOptions(fail_jobs=(("c0001", ErrorCode.OUTPUT_MISSING),)))
    assert out.status == "not_evaluated" and out.error_code == ErrorCode.OUTPUT_MISSING
    assert out.detail.startswith("곡선 누락")                       # 판독기 사유가 결과에 남는다


def test_numerical_failure_and_timeout(tmp_path, model):
    outs, sleeper, _, _ = _run(tmp_path, model, MockOptions(fail_jobs=(
        ("c0001", ErrorCode.NUMERICAL_FAILURE), ("c0002", ErrorCode.SOLVER_TIMEOUT))), n=3)
    assert [o.status for o in outs] == ["failed", "not_evaluated", "finished"]
    assert outs[0].detail == "injected" and outs[2].detail == ""     # 실행기 실패 사유
    assert outs[1].error_code == ErrorCode.SOLVER_TIMEOUT and outs[1].attempts == PROFILE.max_attempts
    assert sleeper.calls == [PROFILE.backoff_s]


def test_reuse_skips_submit(tmp_path, model):
    reused = EvalOutcome("r.s.c0001.b1", "finished", None, None, 1, "fp")
    outs, _, provider, root = _run(tmp_path, model, MockOptions(), n=2, ledger=Ledger({"r.s.c0001.b1": reused}))
    assert outs[0].reused and outs[0].status == "finished"
    assert outs[1].status == "finished" and not outs[1].reused
    log = (root / "runs" / "r" / "mock_submissions.jsonl").read_text().splitlines()
    assert len(log) == 1 and "c0002" in log[0]


def test_order_preserved_and_parallel_limit(tmp_path, model):
    outs, sleeper, _, _ = _run(tmp_path, model, MockOptions(), n=5)
    assert [o.job_id for o in outs] == [f"r.s.c{i:04d}.b1" for i in range(1, 6)]
    assert all(o.status == "finished" for o in outs) and sleeper.calls == []


def test_cancel_stops_new_submissions(tmp_path, model):
    files = LocalProjectFiles(tmp_path)
    submitted: list[str] = []
    provider = MockSolverProvider(files, MockOptions(on_submit=submitted.append), FakeClock())
    runner = EvaluationRunner(provider.components(PROFILE), PROFILE, files, FakeClock(), Sleeper(),
                              should_cancel=lambda: bool(submitted))
    reqs = [EvalRequest(f"r.s.c{i:04d}.b1", model, MAT, CTX, WorkspaceRef(f"runs/r/jobs/s.c{i:04d}.b1"))
            for i in range(1, 4)]
    outs = runner.run(reqs)
    assert len(submitted) == 1
    assert [o.status for o in outs][1:] == ["cancelled", "cancelled"]
