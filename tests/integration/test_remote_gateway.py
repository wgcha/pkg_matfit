"""원격 HPC 게이트웨이 실행기(단계 21): 가짜 게이트웨이(127.0.0.1) + 가짜 LS-DYNA로 업로드·제출·대기·결과·재개를 확인한다."""
from __future__ import annotations

import dataclasses
import json
import socket

import numpy as np
import pytest

from ap_pkg_matfit.application.evaluations import EvalRequest, EvaluationRunner, ModelBuilder, simulation_case
from ap_pkg_matfit.application.ports import (
    ChannelMap, DeckRef, ExecutionProfile, JobSpec, JobState, OutputMapping,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.refs import ArtifactRef, WorkspaceRef
from ap_pkg_matfit.infrastructure.execution import remote_gateway as rg
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from tests.fixtures.fake_gateway import PAT, FakeGateway
from tests.fixtures.lsdyna_cases import card_ctx
from tests.fixtures.make_project import BASELINE, FakeClock, Sleeper

CASES = ("bend_a_front", "impact_a_30")


def _profile(project, gw: FakeGateway, **kw) -> ExecutionProfile:
    p = FileProfileCatalog(project.root).execution("remote_hpc")       # 내장 원격 프로필(주소 비어 있음)
    return dataclasses.replace(p, gateway_url=gw.url, **kw)


def _requests(project, app, cases=CASES):
    catalog = FileProfileCatalog(project.root)
    manifest = app.project_service.load()
    builder = ModelBuilder(app.registry, manifest.packages[0], catalog.mesh("aligned_hexa_v1"))
    material = app.registry.get("material", "plastic_erosion@1").resolve(
        ParameterSet.of(BASELINE).merged(ParameterSet.of({"die.static_e": 1.2e5})))
    return [EvalRequest(f"r1.static_fit.c0001.{cid}", builder.build(manifest.case(cid)), material, card_ctx(),
                        WorkspaceRef(f"runs/r1/jobs/static_fit.c0001.{cid}")) for cid in cases]


def _runner(app, project, profile, ledger=None):
    comps = app.registry.get("solver", "lsdyna@1").components(profile)
    return EvaluationRunner(comps, profile, LocalProjectFiles(project.root), project.clock, Sleeper(), ledger), comps


class _Ledger:
    def __init__(self, prior: dict | None = None) -> None:
        self._prior = prior or {}
        self.records: list[tuple[str, JobState, int]] = []

    def reusable(self, job_id, fingerprint):
        return None

    def prior(self, job_id):
        return self._prior.get(job_id)

    def record(self, job_id, state, attempt, fingerprint, handle=None, outcome=None):
        self.records.append((job_id, state, attempt))


def test_runner_end_to_end_through_gateway(project, gateway, monkeypatch):
    monkeypatch.setenv(rg.TOKEN_ENV, PAT)
    gateway.extra_results = {"d3plot": b"x" * 4096, "d3plot01": b"y", "runrsf": b"z"}
    app = project.app()
    profile = _profile(project, gateway, poll_interval_s=0.01)
    runner, _ = _runner(app, project, profile)
    outcomes = runner.run(_requests(project, app))
    assert [o.status for o in outcomes] == ["finished", "finished"], [o.detail for o in outcomes]
    fd = outcomes[0].result.curve("force_displacement")
    assert fd.x[-1] == np.float64(1.0) and np.allclose(fd.y, 50.0 * fd.x)
    assert outcomes[1].result.curve("force_time").x_unit == "s"

    wd = project.root / "runs/r1/jobs/static_fit.c0001.bend_a_front/attempt-0001"
    for name in ("main.k", "rcforc", "rbdout", "d3hsp", "slurm.out", "remote_job.json", "done.json"):
        assert (wd / name).is_file(), name
    assert not any((wd / n).exists() for n in ("d3plot", "d3plot01", "runrsf"))      # 판독에 안 쓰는 큰 파일은 안 받음
    rec = json.loads((wd / "remote_job.json").read_text(encoding="utf-8"))
    assert rec["remote_job_id"] == "j1" and rec["app"] == "lsdyna" and rec["params"] == {"ncpu": 128, "memory": "2000m"}
    done = json.loads((wd / "done.json").read_text(encoding="utf-8"))
    assert done["state"] == "finished" and done["remote_job_id"] == "j1"
    assert gateway.params_seen == [{"app": "lsdyna", "ncpu": 128, "memory": "2000m"}] * 2

    # 올라간 입력: *INCLUDE 없이 한 파일, *KEYWORD·*END 한 번씩
    up = gateway.uploads["u1"]["files"]
    assert list(up) == ["main.k"]
    lines = up["main.k"].decode("utf-8").splitlines()
    assert "*INCLUDE" not in lines and lines.count("*KEYWORD") == 1 and lines.count("*END") == 1
    assert lines[-1] == "*END" and "*CONTROL_TERMINATION" in lines and any(ln.startswith("*MAT_") for ln in lines)
    assert rec["input_bytes"] == len(up["main.k"])

    # 토큰·게이트웨이 주소는 프로젝트 폴더 어디에도 남지 않는다
    host = gateway.url.removeprefix("http://")
    for p in project.root.rglob("*"):
        if p.is_file():
            data = p.read_bytes()
            assert PAT.encode() not in data and host.encode() not in data, p


def test_restart_adopts_remote_job_without_resubmitting(project, gateway, monkeypatch):
    """제출 뒤 앱·worker가 죽어도 시도 폴더의 원격 잡 id로 다시 붙잡는다(같은 설계점 중복 제출 없음)."""
    monkeypatch.setenv(rg.TOKEN_ENV, PAT)
    app = project.app()
    profile = _profile(project, gateway, poll_interval_s=0.01)
    (req,) = _requests(project, app, cases=("bend_a_front",))
    gateway.hold = True
    _, comps = _runner(app, project, profile)
    wd = WorkspaceRef(f"{req.workspace.path}/attempt-0001")
    deck = comps.deck_builder.build(simulation_case(req), req.model.setup.output_request, wd)
    fp = simulation_case(req).input_fingerprint()
    handle = comps.executor.submit(JobSpec(req.job_id, wd, deck, profile.ncpu, profile.memory, profile.job_timeout_s, fp))
    assert handle.scheduler_id == "j1" and comps.executor.poll(handle).state == JobState.QUEUED
    # --- 여기서 장애: 새 실행기·새 실행기 인스턴스로 다시 시작
    gateway.hold = False
    ledger = _Ledger({req.job_id: (1, JobState.RUNNING, fp)})
    runner, _ = _runner(app, project, profile, ledger)
    (out,) = runner.run([req])
    assert out.status == "finished" and out.attempts == 1
    assert gateway.count("POST", "/api/jobs") == 1
    assert (req.job_id, JobState.RUNNING, 1) in ledger.records


def test_license_failure_is_retried_then_reported(project, gateway, monkeypatch):
    monkeypatch.setenv(rg.TOKEN_ENV, PAT)
    gateway.solver_args = ("--license-error",)
    app = project.app()
    profile = _profile(project, gateway, poll_interval_s=0.01, license_max_retries=1)
    runner, _ = _runner(app, project, profile)
    (out,) = runner.run(_requests(project, app, cases=("bend_a_front",)))
    assert out.status == "failed" and out.error_code == ErrorCode.LICENSE_UNAVAILABLE
    assert gateway.count("POST", "/api/jobs") == 2
    log = (project.root / "runs/r1/jobs/static_fit.c0001.bend_a_front/attempt-0002/slurm.out").read_text(encoding="utf-8")
    assert "LICENSE ERROR" in log


def test_model_error_keeps_log_tail_in_detail(project, gateway, monkeypatch):
    monkeypatch.setenv(rg.TOKEN_ENV, PAT)
    gateway.solver_args = ("--exit", "3")
    app = project.app()
    profile = _profile(project, gateway, poll_interval_s=0.01)
    runner, _ = _runner(app, project, profile)
    (out,) = runner.run(_requests(project, app, cases=("bend_a_front",)))
    assert out.status == "failed" and out.error_code == ErrorCode.NUMERICAL_FAILURE
    assert "원격 작업 FAILED 종료 코드 3" in out.detail and "slurm: job finished" in out.detail
    assert gateway.count("POST", "/api/jobs") == 1


# ---------------------------------------------------------------------------------------------- 실행기 단위


def _spec(root, job="s.c0001.c1", timeout=100.0) -> JobSpec:
    files = LocalProjectFiles(root)
    files.write_bytes_atomic("runs/r/models/m-1/model.k",
                             b"*KEYWORD\n*CONTROL_TERMINATION\n     0.015\n*END\n", kind="t")
    wd = f"runs/r/jobs/{job}/attempt-0001"
    main = files.write_bytes_atomic(f"{wd}/main.k", b"*KEYWORD\n*INCLUDE\n../../../models/m-1/model.k\n*END\n", kind="t")
    mapping = OutputMapping((ChannelMap("punch_force", "rcforc", 1, "z"),), ())
    return JobSpec(job, WorkspaceRef(wd), DeckRef(main, (), mapping, "fp"), 128, "2000m", timeout, "fp-1")


class _Mono:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def _exe(root, gw_url: str, token: str | None = PAT, **kw) -> rg.GatewayExecutor:
    prof = ExecutionProfile("remote_hpc", "lsdyna@1", executor="remote_gateway", solver_mode="mpp", ncpu=128,
                            memory="2000m", gateway_url=gw_url)
    return rg.GatewayExecutor(LocalProjectFiles(root), prof, FakeClock(), token=token, **kw)


def test_binary_results_fall_back_to_zip(tmp_path, gateway):
    gateway.refuse_binary = True
    gateway.extra_results = {"binout0000": b"BIN0", "binout0001": b"BIN1", "d3plot": b"big"}
    exe = _exe(tmp_path, gateway.url)
    spec = _spec(tmp_path)
    h = exe.submit(spec)
    states = [exe.poll(h).state for _ in range(3)]
    assert states == [JobState.QUEUED, JobState.RUNNING, JobState.FINISHED]
    wd = tmp_path / spec.workdir.path
    assert (wd / "binout0000").read_bytes() == b"BIN0" and (wd / "binout0001").read_bytes() == b"BIN1"
    assert (wd / "rcforc").is_file() and not (wd / "d3plot").exists()
    assert gateway.count("GET", "/api/jobs/j1/result.zip") == 1
    assert not list(wd.glob(".result-*.zip"))


def test_contact_forces_are_fetched_even_when_the_deck_reads_a_section(tmp_path, gateway):
    """리포트의 소재 하중(단계 33)은 접촉력을 읽는다. 시험과 견주는 값이 센서 단면력이어도 `rcforc`를 받는다."""
    gateway.extra_results = {"secforc": b"S", "nodout": b"N"}
    exe, spec = _exe(tmp_path, gateway.url), _spec(tmp_path)
    mapping = OutputMapping((ChannelMap("force", "secforc", 7, "x"),), ())
    h = exe.submit(dataclasses.replace(spec, deck=dataclasses.replace(spec.deck, output_mapping=mapping)))
    assert [exe.poll(h).state for _ in range(3)][-1] == JobState.FINISHED
    wd = tmp_path / spec.workdir.path
    assert (wd / "secforc").is_file() and (wd / "rcforc").is_file() and not (wd / "nodout").exists()


def test_timeout_counts_from_running_not_pending(tmp_path, gateway):
    gateway.pending_polls, gateway.running_polls = 3, 50
    mono = _Mono()
    exe = _exe(tmp_path, gateway.url, monotonic=mono)
    h = exe.submit(_spec(tmp_path, timeout=100.0))
    for t in (0.0, 500.0, 1000.0):                     # 대기열 PENDING은 타임아웃에 넣지 않는다
        mono.t = t
        assert exe.poll(h).state == JobState.QUEUED
    mono.t = 1001.0
    assert exe.poll(h).state == JobState.RUNNING       # 실행 시작
    mono.t = 1100.0
    assert exe.poll(h).state == JobState.RUNNING
    mono.t = 1102.0
    st = exe.poll(h)
    assert st.state == JobState.FAILED and st.error_code == ErrorCode.SOLVER_TIMEOUT
    assert gateway.count("DELETE", "/api/jobs/j1") == 1


def test_cancel_sends_delete(tmp_path, gateway):
    gateway.hold = True
    exe = _exe(tmp_path, gateway.url)
    h = exe.submit(_spec(tmp_path))
    exe.cancel(h)
    st = exe.poll(h)
    assert st.state == JobState.CANCELLED and gateway.count("DELETE", "/api/jobs/j1") == 1
    assert json.loads((tmp_path / _spec(tmp_path).workdir.path / "done.json").read_text())["state"] == "cancelled"


def _closed_port_url() -> str:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return f"http://127.0.0.1:{port}"


def test_submit_errors_are_classified(tmp_path, gateway):
    naps: list[float] = []
    exe = _exe(tmp_path / "a", _closed_port_url(), sleep=naps.append)    # 게이트웨이 장애 → 자원 대기·재시도 경로
    st = exe.poll(exe.submit(_spec(tmp_path / "a")))
    assert st.state == JobState.FAILED and st.error_code == ErrorCode.LICENSE_UNAVAILABLE
    assert "게이트웨이 연결 실패" in st.detail and naps == list(rg.SUBMIT_BACKOFF_S)

    exe = _exe(tmp_path / "b", gateway.url, token="wrong")             # 토큰 거부 → 재시도 없음
    st = exe.poll(exe.submit(_spec(tmp_path / "b")))
    assert st.error_code == ErrorCode.INVALID_INPUT and "토큰을 거부" in st.detail

    exe = _exe(tmp_path / "c", gateway.url, token="")                  # 토큰 없음
    st = exe.poll(exe.submit(_spec(tmp_path / "c")))
    assert st.error_code == ErrorCode.INVALID_INPUT and "토큰 없음" in st.detail
    assert gateway.count("POST", "/api/jobs") == 0


def test_check_connection(gateway):
    factory = lambda _url, tok: rg.GatewayClient(gateway.url, tok)    # noqa: E731 - https 주소를 로컬 가짜로
    assert "연결됨" in rg.check_connection("https://hpc.example/gw", PAT, client_factory=factory)
    with pytest.raises(MatfitError, match="토큰을 거부"):
        rg.check_connection("https://hpc.example/gw", "wrong", client_factory=factory)
    with pytest.raises(MatfitError, match="https://"):
        rg.check_connection(gateway.url, PAT, client_factory=factory)
    with pytest.raises(MatfitError, match="연결 실패"):
        rg.check_connection("https://hpc.example/gw", PAT,
                            client_factory=lambda _u, tok: rg.GatewayClient(_closed_port_url(), tok, timeout=5))
    assert gateway.count("PUT", "/api/uploads/u1/main.k") == 0           # 연결 시험은 파일을 올리지 않는다


def test_check_environment_reports_missing_url_and_token(project, monkeypatch):
    monkeypatch.delenv(rg.TOKEN_ENV, raising=False)
    app = project.app()
    paths = {i.path for i in app.project_service.check_environment("remote_hpc")}
    assert {"gateway_url", "gateway_token"} <= paths
    app.profile_catalog.save_machine_execution("remote_hpc", {"gateway_url": "https://hpc.example/gw"})
    app.profile_catalog.save_gateway_token("remote_hpc", "pat")
    assert not [i for i in app.project_service.check_environment("remote_hpc") if i.path.startswith("gateway")]


def test_token_renewed_mid_run_continues_same_job(tmp_path, gateway, monkeypatch):
    """실행 중 PAT 만료·폐기(401): 실패로 끊지 않고 기다리다가 솔버 프로필에 새 PAT를 넣으면 같은 원격 잡을 이어서 받는다."""
    monkeypatch.delenv(rg.TOKEN_ENV, raising=False)
    rg.save_token("remote_hpc", PAT)
    gateway.pending_polls, gateway.running_polls = 1, 1
    mono = _Mono()
    exe = _exe(tmp_path, gateway.url, token=None, monotonic=mono)
    h = exe.submit(_spec(tmp_path, timeout=100.0))
    gateway.pat = "pat-renewed"                          # 예전 PAT 폐기
    st = exe.poll(h)
    assert st.state == JobState.RUNNING and "토큰 거부" in st.detail
    mono.t = 90.0
    assert exe.poll(h).state == JobState.RUNNING          # 아직 기다림(원격 잡을 잃지 않음)
    rg.save_token("remote_hpc", "pat-renewed")            # 사용자가 1. 환경에서 새 PAT 입력
    assert exe.poll(h).detail == "새 토큰으로 다시 확인"
    states = [exe.poll(h).state for _ in range(3)]
    assert states[-1] == JobState.FINISHED, states
    assert gateway.count("POST", "/api/jobs") == 1


def test_token_rejected_too_long_fails_with_remote_id(tmp_path, gateway, monkeypatch):
    monkeypatch.delenv(rg.TOKEN_ENV, raising=False)
    mono = _Mono()
    exe = _exe(tmp_path, gateway.url, monotonic=mono)
    h = exe.submit(_spec(tmp_path, timeout=100.0))
    gateway.pat = "pat-renewed"
    assert exe.poll(h).state == JobState.RUNNING
    mono.t = 101.0
    st = exe.poll(h)
    assert st.state == JobState.FAILED and st.error_code == ErrorCode.INVALID_INPUT
    assert "API 토큰" in st.detail and "j1" in st.detail


def test_submit_retries_once_with_renewed_token(tmp_path, gateway, monkeypatch):
    monkeypatch.delenv(rg.TOKEN_ENV, raising=False)
    rg.save_token("remote_hpc", PAT)
    exe = _exe(tmp_path, gateway.url, token=None)
    gateway.pat = "pat-renewed"
    rg.save_token("remote_hpc", "pat-renewed")            # 실행 중 새 PAT로 바꿈(실행기는 아직 예전 것)
    h = exe.submit(_spec(tmp_path))
    assert h.scheduler_id == "j1" and gateway.count("POST", "/api/jobs") == 1
