"""원격 HPC 잡 전달 감시자(단계 23 §8): 가짜 게이트웨이 + 단조 시계·sleep·난수 주입(실제 대기 없음).

게이트웨이가 잡 id만 주고 SLURM에 넘기지 못한 잡을 기한·연속 확인으로 찾아 옛 잡을 취소하고 다시 제출하는지,
응답이 끊긴 제출을 중복 없이 처리하는지, 재시작·진척·대기 메모·회로 차단이 계약대로인지 본다.
"""
from __future__ import annotations

import dataclasses
import json

from ap_pkg_matfit.application.evaluations import EvalRequest, EvaluationRunner, ModelBuilder
from ap_pkg_matfit.application.events import MessageCode
from ap_pkg_matfit.application.ports import (
    ChannelMap, DeckRef, ExecutionProfile, JobHandle, JobSpec, JobState, JobStatus, OutputMapping,
)
from ap_pkg_matfit.domain.errors import ErrorCode
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.infrastructure.execution import remote_gateway as rg
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.mock import MockExecutor, MockOptions
from ap_pkg_matfit.ui.view_models import message_label
from tests.fixtures.fake_gateway import PAT, FakeGateway
from tests.fixtures.lsdyna_cases import card_ctx
from tests.fixtures.make_project import BASELINE, FakeClock, submit_and_run

DONE = (JobState.FINISHED, JobState.FAILED, JobState.CANCELLED)


class Mono:
    """주입 monotonic 시계 겸 sleep(부르면 그만큼 시간이 간다)."""

    def __init__(self, t: float = 0.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


def _spec(root, job="s.c0001.c1", timeout=7200.0) -> JobSpec:
    files = LocalProjectFiles(root)
    files.write_bytes_atomic("runs/r/models/m-1/model.k",
                             b"*KEYWORD\n*CONTROL_TERMINATION\n     0.015\n*END\n", kind="t")
    wd = f"runs/r/jobs/{job}/attempt-0001"
    main = files.write_bytes_atomic(f"{wd}/main.k", b"*KEYWORD\n*INCLUDE\n../../../models/m-1/model.k\n*END\n", kind="t")
    mapping = OutputMapping((ChannelMap("punch_force", "rcforc", 1, "z"),), ())
    return JobSpec(job, WorkspaceRef(wd), DeckRef(main, (), mapping, "fp"), 128, "2000m", timeout, "fp-1")


def _exe(root, gw: FakeGateway, mono: Mono, **kw) -> rg.GatewayExecutor:
    prof = ExecutionProfile("remote_hpc", "lsdyna@1", executor="remote_gateway", solver_mode="mpp", ncpu=128,
                            memory="2000m", gateway_url=gw.url, poll_interval_s=20.0)
    kw.setdefault("rand", lambda: 0.5)                       # 지터 0
    return rg.GatewayExecutor(LocalProjectFiles(root), prof, FakeClock(), token=PAT, monotonic=mono,
                              sleep=mono.sleep, **kw)


def _record(root, spec) -> dict:
    return json.loads((root / spec.workdir.path / rg.REMOTE_JOB_FILE).read_text(encoding="utf-8"))


def _watch_log(root, spec) -> list[dict]:
    p = root / spec.workdir.path / rg.WATCH_FILE
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def _accepted(root, spec) -> int:
    p = root / spec.workdir.path / rg.REMOTE_JOB_FILE
    if not p.exists():
        return 0
    return sum(1 for s in _record(root, spec)["submissions"] if s["state"] == "accepted")


def _drive(exe, h: JobHandle, mono: Mono, root, spec, *, step=20.0, until=10_000.0) -> JobStatus:
    """step초마다 폴링(끝나거나 until까지). 매 폴링 뒤 불변식: accepted 제출은 최대 1개."""
    st = exe.poll(h)
    while st.state not in DONE and mono.t < until:
        assert _accepted(root, spec) <= 1
        mono.t += step
        st = exe.poll(h)
    assert _accepted(root, spec) <= 1
    return st


def _no_secrets(root, gw: FakeGateway, notes) -> None:
    """토큰·게이트웨이 주소·업로드 티켓은 메모와 프로젝트 폴더 어디에도 없다(공개 저장소)."""
    host = gw.url.removeprefix("http://")
    bad = [PAT, host, "ticket-u"]
    for _, text in notes:
        assert not any(b in text for b in bad), text
    for p in root.rglob("*"):
        if p.is_file() and "_gateway" not in p.parts:
            data = p.read_text(encoding="utf-8", errors="replace")
            assert not any(b in data for b in bad), p


def _texts(notes) -> list[str]:
    return [t for _, t in notes]


# ---------------------------------------------------------------------------------------------- §8.1·8.2

def test_ghost_is_cancelled_then_resubmitted_once(tmp_path, gateway):
    """1. id를 주고 계속 SUBMITTED → T1에 옛 id DELETE + 재제출 1회, 두 번째는 정상 → FINISHED. accepted는 늘 1개 이하."""
    gateway.ghost_next = 1
    mono = Mono()
    exe = _exe(tmp_path, gateway, mono)
    spec = _spec(tmp_path)
    h = exe.submit(spec)
    assert h.scheduler_id == "j1" and _record(tmp_path, spec)["submissions"][0]["state"] == "accepted"
    st = _drive(exe, h, mono, tmp_path, spec)
    assert st.state == JobState.FINISHED, st
    assert gateway.count("POST", "/api/jobs") == 2 and gateway.count("DELETE", "/api/jobs/j1") == 1
    posts = [i for i, c in enumerate(gateway.calls) if c == ("POST", "/api/jobs")]
    assert gateway.calls.index(("DELETE", "/api/jobs/j1")) < posts[1]          # 재제출은 옛 id 취소 뒤에만
    assert list(gateway.uploads) == ["u1"]                                      # 살아 있는 업로드 재사용
    rec = _record(tmp_path, spec)
    assert rec["schema"] == 2 and rec["remote_job_id"] == "j2" and rec["upload_id"] == "u1"
    assert [(s["state"], s.get("remote_job_id")) for s in rec["submissions"]] == [
        ("ghost_cancelled", "j1"), ("accepted", "j2")]
    assert rec["watch"]["resubmits"] == 1 and rec["watch"]["phase"] in ("CONFIRMED", "RUNNING")
    done = json.loads((tmp_path / spec.workdir.path / "done.json").read_text(encoding="utf-8"))
    assert done["resubmits"] == 1 and done["ghost_ids"] == ["j1"] and done["remote_job_id"] == "j2"
    notes = exe.drain_notes()
    assert _texts(notes)[:2] == ["HPC 등록 확인 안 됨(3분, 원격 SUBMITTED) → 옛 원격 작업 취소, 1분 뒤 다시 실행 요청 1/2",
                                 "다시 실행 요청함(원격 작업 ID j2)"]
    assert "HPC 등록 확인(원격 PENDING)" in _texts(notes) and exe.drain_notes() == []
    log = _watch_log(tmp_path, spec)
    ghost = next(r for r in log if r["decision"] == "ghost")
    assert ghost["trigger"] == "T1" and ghost["remote_job_id"] == "j1" and "state" in ghost["keys"]
    assert sum(r["trigger"] == "first_response" for r in log) == 2               # 원격 잡마다 첫 응답 칸 이름
    _no_secrets(tmp_path, gateway, notes)


def test_late_registration_is_not_resubmitted(tmp_path, gateway):
    """2. 120 s에 RUNNING으로 나타남 → 재제출 없음."""
    gateway.prefix_states = ("SUBMITTED",) * 5
    gateway.pending_polls, gateway.running_polls = 0, 2
    mono = Mono()
    exe = _exe(tmp_path, gateway, mono)
    spec = _spec(tmp_path)
    h = exe.submit(spec)
    seen = []
    st = exe.poll(h)
    while st.state not in DONE:
        seen.append((mono.t, gateway.jobs["j1"].state))
        mono.t += 20
        st = exe.poll(h)
    assert (120.0, "RUNNING") in seen and st.state == JobState.FINISHED
    assert gateway.count("POST", "/api/jobs") == 1 and gateway.count("DELETE", "/api/jobs/j1") == 0
    assert "HPC 등록 확인(원격 RUNNING)" in _texts(exe.drain_notes())


# ---------------------------------------------------------------------------------------------- §8.3·8.4 애매한 제출

def test_dropped_post_found_in_job_list(tmp_path, gateway):
    """3. POST 응답 끊김(서버는 잡 생성), 목록 API 있음 → upload_id로 찾아 붙잡기, 게이트웨이 잡 수 1."""
    gateway.post_faults = ["drop_after_create"]
    gateway.list_api = True
    mono = Mono()
    exe = _exe(tmp_path, gateway, mono)
    spec = _spec(tmp_path)
    h = exe.submit(spec)
    assert h.scheduler_id.startswith("local-")
    rec = _record(tmp_path, spec)
    assert rec["remote_job_id"] is None and rec["submissions"][0]["state"] == "ambiguous"
    assert rec["watch"]["phase"] == "AMBIGUOUS" and exe.poll(h).state == JobState.QUEUED     # 바로 찾음
    assert _record(tmp_path, spec)["submissions"][0] == {**rec["submissions"][0], "state": "accepted",
                                                        "remote_job_id": "j1",
                                                        "accepted_utc": "2026-12-08T09:00:00.000000Z"}
    st = _drive(exe, h, mono, tmp_path, spec)
    assert st.state == JobState.FINISHED
    assert len(gateway.jobs) == 1 and gateway.count("POST", "/api/jobs") == 1
    notes = _texts(exe.drain_notes())
    assert notes[:2] == ["실행 요청 응답이 끊김(연결 끊김) → 게이트웨이 작업 목록에서 확인",
                         "응답이 끊긴 실행 요청을 목록에서 찾음(원격 작업 ID j1)"]


def test_post_failure_classification(tmp_path, gateway):
    """HTTP 502(서버는 잡 생성) = 애매(T6), 503 = 닿지 않음(기존 LICENSE_UNAVAILABLE, 재제출은 공통 루프)."""
    gateway.post_faults = ["502_after_create", "503"]
    gateway.list_api = True
    mono = Mono()
    exe = _exe(tmp_path / "a", gateway, mono)
    spec = _spec(tmp_path / "a")
    h = exe.submit(spec)
    assert exe.poll(h).state == JobState.QUEUED and _record(tmp_path / "a", spec)["remote_job_id"] == "j1"
    exe_b = _exe(tmp_path / "b", gateway, mono)
    spec_b = _spec(tmp_path / "b")
    st = exe_b.poll(exe_b.submit(spec_b))
    assert st.state == JobState.FAILED and st.error_code == ErrorCode.LICENSE_UNAVAILABLE
    assert _record(tmp_path / "b", spec_b)["submissions"][0]["state"] == "not_delivered"
    assert len(gateway.jobs) == 1


def test_dropped_post_without_list_api_resubmits_after_deadline(tmp_path, gateway):
    """4. POST 응답 끊김, 목록 API 없음, 서버도 잡 없음 → 기한 뒤 재제출 1회(남는 위험은 메모로)."""
    gateway.post_faults = ["drop"]
    mono = Mono()
    exe = _exe(tmp_path, gateway, mono)
    spec = _spec(tmp_path)
    h = exe.submit(spec)
    states = []
    while mono.t < 230:
        states.append(exe.poll(h).state)
        mono.t += 20
    assert set(states) == {JobState.QUEUED} and gateway.count("POST", "/api/jobs") == 1   # 기한까지 다시 POST 안 함
    assert gateway.count("GET", "/api/jobs") == 2                                         # 바로 한 번 + 기한에 한 번
    st = _drive(exe, h, mono, tmp_path, spec)
    assert st.state == JobState.FINISHED and gateway.count("POST", "/api/jobs") == 2 and len(gateway.jobs) == 1
    rec = _record(tmp_path, spec)
    assert [s["state"] for s in rec["submissions"]] == ["ghost_unknown", "accepted"]
    assert rec["watch"]["resubmits"] == 1                                                # 재제출 횟수에 포함
    notes = _texts(exe.drain_notes())
    assert "응답 끊긴 실행 요청의 원격 작업을 확인할 수 없음 — HPC 웹에서 중복 작업 확인" in notes
    assert "응답이 끊긴 실행 요청이 목록에 없음(3분) → 1분 뒤 다시 실행 요청 1/2" in notes
    assert any(r["decision"] == "unverifiable" for r in _watch_log(tmp_path, spec))


# ---------------------------------------------------------------------------------------------- §8.5 연결 실패는 '없음'이 아니다

def test_connection_failures_are_neutral(tmp_path, gateway):
    """5. 확인 중 연결 실패가 이어짐 → 재제출 없음(부재 횟수 0으로). 다시 닿으면 새로 연속 3회·60 s가 필요."""
    gateway.ghost_next = 1
    mono = Mono()
    exe = _exe(tmp_path, gateway, mono)
    spec = _spec(tmp_path)
    h = exe.submit(spec)
    for t in (20, 40):
        mono.t = t
        assert exe.poll(h).state == JobState.QUEUED                     # SUBMITTED(부재 2회)
    gateway.job_get_status = 503
    for t in range(60, 420, 20):                                        # 기한(180 s)이 지나도 판정 보류
        mono.t = t
        assert exe.poll(h).state == JobState.RUNNING
    assert gateway.count("DELETE", "/api/jobs/j1") == 0 and gateway.count("POST", "/api/jobs") == 1
    gateway.job_get_status = None
    for t in (420, 440, 460):                                           # 연속 3회지만 처음~끝 40 s
        mono.t = t
        exe.poll(h)
    assert gateway.count("DELETE", "/api/jobs/j1") == 0
    mono.t = 480
    exe.poll(h)
    assert gateway.count("DELETE", "/api/jobs/j1") == 1


# ---------------------------------------------------------------------------------------------- §8.6 재제출 한도(공통 루프)

def _runner_setup(project, gateway, mono, monkeypatch, **profile_kw):
    monkeypatch.setenv(rg.TOKEN_ENV, PAT)
    app = project.app()
    profile = dataclasses.replace(FileProfileCatalog(project.root).execution("remote_hpc"), gateway_url=gateway.url,
                                  **profile_kw)
    comps = app.registry.get("solver", "lsdyna@1").components(profile)
    exe = rg.GatewayExecutor(LocalProjectFiles(project.root), profile, project.clock, monotonic=mono,
                             sleep=mono.sleep, rand=lambda: 0.5)
    comps = dataclasses.replace(comps, executor=exe)
    catalog = FileProfileCatalog(project.root)
    manifest = app.project_service.load()
    builder = ModelBuilder(app.registry, manifest.packages[0], catalog.mesh("aligned_hexa_v1"))
    material = app.registry.get("material", "plastic_erosion@1").resolve(
        ParameterSet.of(BASELINE).merged(ParameterSet.of({"die.static_e": 1.2e5})))
    reqs = [EvalRequest(f"r1.static_fit.c0001.{cid}", builder.build(manifest.case(cid)), material, card_ctx(),
                        WorkspaceRef(f"runs/r1/jobs/static_fit.c0001.{cid}")) for cid in ("bend_a_front", "impact_a_30")]
    return comps, profile, reqs


class _NoteLedger:
    def __init__(self) -> None:
        self.notes: list[tuple[str, str]] = []
        self.records: list[tuple[str, JobState, int]] = []

    def reusable(self, job_id, fingerprint):
        return None

    def record(self, job_id, state, attempt, fingerprint, handle=None, outcome=None):
        self.records.append((job_id, state, attempt))

    def note(self, job_id, text):
        self.notes.append((job_id, text))


def test_resubmit_limit_gives_up_and_other_jobs_continue(project, gateway, monkeypatch):
    """6. 계속 SUBMITTED → 재제출 2회 뒤 FAILED · OUTPUT_MISSING(판정 불가), 다른 잡은 계속. 메모는 ledger.note로."""
    gateway.ghost_next = 3
    mono = Mono()
    comps, profile, reqs = _runner_setup(project, gateway, mono, monkeypatch, max_parallel_jobs=1)
    ledger = _NoteLedger()
    outcomes = EvaluationRunner(comps, profile, LocalProjectFiles(project.root), project.clock, mono.sleep,
                                ledger).run(reqs)
    a, b = outcomes
    assert a.status == "not_evaluated" and a.error_code == ErrorCode.OUTPUT_MISSING and a.attempts == 1
    assert a.detail == "게이트웨이 전달 실패: 3번 실행 요청했으나 HPC에 등록되지 않음(원격 작업 ID j1, j2, j3)"
    assert b.status == "finished"
    assert gateway.count("POST", "/api/jobs") == 4
    assert all(gateway.count("DELETE", f"/api/jobs/{j}") == 1 for j in ("j1", "j2", "j3"))
    mine = [t for j, t in ledger.notes if j == reqs[0].job_id]
    assert sum("뒤 다시 실행 요청" in t for t in mine) == 2 and any(t.endswith("1/2") for t in mine)
    assert any("게이트웨이 전달 실패: 3번 실행 요청" in t for t in mine)
    assert not any("보류" in t for _, t in ledger.notes)                   # 같은 잡 GHOST는 회로 차단을 걸지 않음
    assert any(j == reqs[1].job_id and t == "HPC 등록 확인(원격 PENDING)" for j, t in ledger.notes)
    wd = project.root / "runs/r1/jobs/static_fit.c0001.bend_a_front/attempt-0001"
    done = json.loads((wd / "done.json").read_text(encoding="utf-8"))
    assert done["resubmits"] == 2 and done["ghost_ids"] == ["j1", "j2", "j3"]
    rec = json.loads((wd / "remote_job.json").read_text(encoding="utf-8"))
    assert rec["watch"]["phase"] == "GHOST" and [s["state"] for s in rec["submissions"]] == ["ghost_cancelled"] * 3
    _no_secrets(project.root, gateway, ledger.notes)


# ---------------------------------------------------------------------------------------------- §8.7 회로 차단

def test_breaker_holds_new_submissions_then_resumes(tmp_path, gateway):
    """7. 서로 다른 잡 3개 GHOST → 600 s HELD(제출 POST 없음) 뒤 재개."""
    gateway.ghost_next = 3
    mono = Mono()
    exe = _exe(tmp_path, gateway, mono)
    specs = [_spec(tmp_path, job=f"s.c0001.c{i}") for i in range(1, 4)]
    handles = [exe.submit(s) for s in specs]
    while mono.t < 180:
        mono.t += 20
        for h in handles:
            exe.poll(h)
    assert gateway.count("POST", "/api/jobs") == 3 and all(
        gateway.count("DELETE", f"/api/jobs/j{i}") == 1 for i in (1, 2, 3))
    notes = _texts(exe.drain_notes())
    assert notes.count("게이트웨이 전달 실패 3건/15분 → 새 실행 요청 10분 보류") == 1
    spec4 = _spec(tmp_path, job="s.c0001.c4")
    late = None
    while mono.t < 760:                                                 # 보류 중(180 + 600 s 전): POST 없음
        mono.t += 20
        for h in handles:
            assert exe.poll(h).state == JobState.QUEUED
        if mono.t == 300:
            late = exe.submit(spec4)
            handles.append(late)
    assert gateway.count("POST", "/api/jobs") == 3
    assert late is not None and late.scheduler_id.startswith("local-") and not (
        tmp_path / spec4.workdir.path / rg.REMOTE_JOB_FILE).exists()
    assert sum("실행 요청 보류" in t for t in _texts(exe.drain_notes())) == 4
    mono.t = 780.0                                                      # 해제
    for h in handles:
        exe.poll(h)
    assert gateway.count("POST", "/api/jobs") == 7
    for h, s in zip(handles, specs + [spec4]):
        assert _drive(exe, h, mono, tmp_path, s).state == JobState.FINISHED


# ---------------------------------------------------------------------------------------------- §8.8·8.9 SLURM 대기·번호 칸

def test_long_pending_is_normal_and_warned_once(tmp_path, gateway):
    """8. PENDING 3 h(번호 칸 없음) → 재제출 없음, 대기 경고 메모 1회."""
    gateway.hold = True
    gateway.pending_reason = "Resources"
    mono = Mono()
    exe = _exe(tmp_path, gateway, mono)
    spec = _spec(tmp_path)
    h = exe.submit(spec)
    while mono.t <= 3 * 3600:
        assert exe.poll(h).state == JobState.QUEUED
        mono.t += 300
    assert gateway.count("POST", "/api/jobs") == 1 and gateway.count("DELETE", "/api/jobs/j1") == 0
    notes = _texts(exe.drain_notes())
    assert notes[0] == "HPC 등록 확인(원격 PENDING)"
    assert notes.count("원격 대기 2시간 넘음 — HPC 웹에서 원격 작업이 보이는지 확인") == 1
    assert "원격 대기 30분(사유 Resources)" in notes
    assert [r["trigger"] for r in _watch_log(tmp_path, spec)].count("T3") == len(notes) - 1


def test_pending_without_slurm_number_on_numbering_gateway_is_ghost(tmp_path, gateway):
    """9. 번호 칸이 있는 게이트웨이에서 번호 없는 PENDING이 계속 → GHOST(재제출 뒤 번호로 확인)."""
    gateway.slurm_field = True
    gateway.ghost_next, gateway.ghost_state = 1, "PENDING"
    mono = Mono()
    exe = _exe(tmp_path, gateway, mono)
    spec = _spec(tmp_path)
    st = _drive(exe, exe.submit(spec), mono, tmp_path, spec)
    assert st.state == JobState.FINISHED and gateway.count("DELETE", "/api/jobs/j1") == 1
    notes = _texts(exe.drain_notes())
    assert notes[0] == "HPC 등록 확인 안 됨(3분, 원격 PENDING) → 옛 원격 작업 취소, 1분 뒤 다시 실행 요청 1/2"
    assert "HPC 등록 확인(SLURM 1001)" in notes


# ---------------------------------------------------------------------------------------------- §8.10 재시작

def test_restart_posting_record_is_adopted_as_ambiguous(tmp_path, gateway):
    """10a. 제출 전 기록(posting)만 남기고 죽음 → AMBIGUOUS로 붙잡아 목록에서 찾음(다시 POST 안 함)."""
    gateway.post_faults = ["drop_after_create"]
    gateway.list_api = True
    spec = _spec(tmp_path)
    _exe(tmp_path, gateway, Mono()).submit(spec)
    p = tmp_path / spec.workdir.path / rg.REMOTE_JOB_FILE
    rec = json.loads(p.read_text(encoding="utf-8"))
    rec["submissions"][0]["state"] = "posting"                          # 응답 전에 죽은 것처럼
    p.write_text(json.dumps(rec), encoding="utf-8")
    mono = Mono(5000.0)
    exe = _exe(tmp_path, gateway, mono)
    h = exe.adopt(spec)
    assert h is not None and h.scheduler_id.startswith("local-")
    assert _drive(exe, h, mono, tmp_path, spec, until=8000).state == JobState.FINISHED
    assert gateway.count("POST", "/api/jobs") == 1 and len(gateway.jobs) == 1
    assert _record(tmp_path, spec)["submissions"][0]["remote_job_id"] == "j1"


def test_restart_accepted_record_keeps_watching_without_resubmit(tmp_path, gateway):
    """10b. accepted 기록 → 재제출 없이 이어서 감시. CONFIRMED면 그대로, ACCEPTED면 T1 기한을 붙잡은 때부터 다시 잰다.
    재제출 대기 중(ghost_cancelled)에 죽었으면 새 업로드로 재제출."""
    gateway.hold = True                                                 # (1) CONFIRMED 기록
    spec = _spec(tmp_path / "a")
    exe = _exe(tmp_path / "a", gateway, Mono())
    h = exe.submit(spec)
    assert exe.poll(h).state == JobState.QUEUED and _record(tmp_path / "a", spec)["watch"]["phase"] == "CONFIRMED"
    mono = Mono(9000.0)
    exe = _exe(tmp_path / "a", gateway, mono)
    h = exe.adopt(spec)
    assert h is not None and h.scheduler_id == "j1"
    for _ in range(50):
        mono.t += 20
        assert exe.poll(h).state == JobState.QUEUED
    gateway.hold = False
    assert _drive(exe, h, mono, tmp_path / "a", spec, until=12_000).state == JobState.FINISHED
    assert gateway.count("POST", "/api/jobs") == 1

    gateway.ghost_next = 1                                              # (2) ACCEPTED 기록(아직 SUBMITTED)
    root = tmp_path / "b"
    spec = _spec(root)
    exe = _exe(root, gateway, Mono())
    h = exe.submit(spec)
    assert h.scheduler_id == "j2" and _record(root, spec)["watch"]["phase"] == "ACCEPTED"
    mono = Mono(10_000.0)
    exe = _exe(root, gateway, mono)
    h = exe.adopt(spec)
    for _ in range(8):                                                  # 처음 제출부터는 한참 지났지만 붙잡은 뒤 160 s
        mono.t += 20
        exe.poll(h)
    assert gateway.count("DELETE", "/api/jobs/j2") == 0
    mono.t += 20
    exe.poll(h)                                                         # 붙잡은 뒤 180 s → GHOST
    assert gateway.count("DELETE", "/api/jobs/j2") == 1 and gateway.count("POST", "/api/jobs") == 2
    assert _record(root, spec)["watch"]["phase"] == "RESUBMIT_WAIT"

    uploads = len(gateway.uploads)                                      # (3) 재제출 대기 중 죽음 → 새 업로드로
    mono = Mono(20_000.0)
    exe = _exe(root, gateway, mono)
    h = exe.adopt(spec)
    assert h is not None and h.scheduler_id.startswith("local-")
    assert _drive(exe, h, mono, root, spec, until=21_000).state == JobState.FINISHED
    assert len(gateway.uploads) == uploads + 1 and gateway.count("POST", "/api/jobs") == 3
    rec = _record(root, spec)
    assert [s["state"] for s in rec["submissions"]] == ["ghost_cancelled", "accepted"] and rec["watch"]["resubmits"] == 1


def test_restart_v1_record_is_adopted_as_is(tmp_path, gateway):
    """10c. 예전(단계 21) remote_job.json(submissions 없음) → remote_job_id 하나짜리 accepted로 그대로 붙잡기."""
    gateway.hold = True
    spec = _spec(tmp_path)
    exe = _exe(tmp_path, gateway, Mono())
    exe.submit(spec)
    rec = _record(tmp_path, spec)
    v1 = {k: rec[k] for k in ("remote_job_id", "upload_id", "app", "params", "input", "input_bytes", "input_sha256",
                              "input_fingerprint", "submitted_utc")}
    (tmp_path / spec.workdir.path / rg.REMOTE_JOB_FILE).write_text(json.dumps(v1), encoding="utf-8")
    gateway.hold = False
    mono = Mono(100.0)
    exe = _exe(tmp_path, gateway, mono)
    h = exe.adopt(spec)
    assert h is not None and h.scheduler_id == "j1"
    assert _drive(exe, h, mono, tmp_path, spec).state == JobState.FINISHED
    assert gateway.count("POST", "/api/jobs") == 1
    rec = _record(tmp_path, spec)
    assert rec["schema"] == 2 and rec["submissions"][0]["state"] == "accepted"


# ---------------------------------------------------------------------------------------------- §8.11 진척

CYCLE = "  {n} t {t:.4E} dt 1.00E-07 write d3plot file\n"


def test_progress_milestones_and_stall_warning(tmp_path, gateway):
    """11. 진척: t 이정표 메모, 1800 s 무변화 경고 1회(다시 움직이면 재무장)."""
    gateway.pending_polls, gateway.running_polls = 1, 1000
    gateway.log_text = CYCLE.format(n=100, t=0.003)
    mono = Mono()
    exe = _exe(tmp_path, gateway, mono)
    spec = _spec(tmp_path)
    h = exe.submit(spec)
    mono.t = 20
    exe.poll(h)                                                         # PENDING: 등록 확인
    mono.t = 40
    assert exe.poll(h).state == JobState.RUNNING                        # T2 시작(다음 확인 340)
    assert _record(tmp_path, spec)["watch"]["phase"] == "RUNNING"
    exe.drain_notes()
    mono.t = 340
    exe.poll(h)                                                         # 20 %: 메모 없음
    gateway.log_text = CYCLE.format(n=200, t=0.008)
    mono.t = 640
    exe.poll(h)
    assert _texts(exe.drain_notes()) == ["진행 50 %(t=0.008/0.015 s)"]
    rec = _record(tmp_path, spec)
    assert rec["watch"]["sim_time"] == 0.008 and rec["watch"]["end_time"] == 0.015
    for _ in range(10):                                                 # 같은 t·로그 50분
        mono.t += 300
        assert exe.poll(h).state == JobState.RUNNING
    assert _texts(exe.drain_notes()) == ["30분째 진행 없음(t=0.008)"]
    gateway.log_text = CYCLE.format(n=300, t=0.012)
    mono.t += 300
    exe.poll(h)
    assert _texts(exe.drain_notes()) == ["진행 75 %(t=0.012/0.015 s)"]
    assert gateway.count("POST", "/api/jobs") == 1 and gateway.count("DELETE", "/api/jobs/j1") == 0   # 자동 조치 없음


# ---------------------------------------------------------------------------------------------- §8.12 실행 기록

def test_notes_become_remote_watch_events(project, monkeypatch):
    """12. 실행기 메모(drain_notes)가 파이프라인 이벤트 REMOTE_WATCH(화면 이름 "HPC 감시")로 남는다.
    자원 대기 때는 실행기 사유도 같은 길로 남는다(감시 메모를 내는 실행기에서만)."""
    def submit(self, spec, _orig=MockExecutor.submit):
        h = _orig(self, spec)
        self.__dict__.setdefault("_test_notes", []).append((spec.job_id, f"HPC 등록 확인(원격 PENDING) {spec.job_id}"))
        return h

    def drain_notes(self):
        out = self.__dict__.get("_test_notes", [])
        self.__dict__["_test_notes"] = []
        return out

    monkeypatch.setattr(MockExecutor, "submit", submit)
    monkeypatch.setattr(MockExecutor, "drain_notes", drain_notes, raising=False)
    app = project.app(MockOptions(license_busy_polls=1))
    run_id = submit_and_run(app, project.recipe_path)
    events = list(app.run_service.events(run_id, 0))
    watch = [e for e in events if e.message_code == MessageCode.REMOTE_WATCH]
    started = {e.job_id for e in events if e.message_code == MessageCode.JOB_STARTED}
    assert watch and {e.job_id for e in watch if e.detail.startswith("HPC 등록 확인")} == started
    assert all(e.detail.endswith(e.job_id) for e in watch if e.detail.startswith("HPC 등록 확인"))
    assert all(e.stage_id for e in watch)
    assert [e.detail for e in watch if not e.detail.startswith("HPC")] == ["license busy"]
    assert message_label("REMOTE_WATCH") == "원격 HPC 감시"


# ---------------------------------------------------------------------------------------------- 검증 결함 수정(단계 23 후속)

def _job(exe, h: JobHandle):
    return exe._jobs[(h.job_id, h.scheduler_id)]


def test_ended_jobs_drop_deck_bytes_and_ticket(tmp_path, gateway):
    """끝난 잡(FINISHED·FAILED·CANCELLED)은 합친 입력·업로드 티켓을 들고 있지 않다. poll은 끝난 상태를 계속 돌려준다."""
    mono = Mono()
    exe = _exe(tmp_path, gateway, mono)
    ended = {}
    spec = _spec(tmp_path, job="s.c0001.c1")                            # FINISHED
    h = exe.submit(spec)
    assert _job(exe, h).data and _job(exe, h).ticket                    # 실행 중에는 재제출용으로 들고 있다
    ended[JobState.FINISHED] = (h, _drive(exe, h, mono, tmp_path, spec))
    gateway.hold = True                                                 # FAILED(확인 뒤 404 = NOT_FOUND)
    h = exe.submit(_spec(tmp_path, job="s.c0001.c2"))
    assert exe.poll(h).state == JobState.QUEUED
    gateway.job_get_status = 404
    ended[JobState.FAILED] = (h, exe.poll(h))
    gateway.job_get_status = None
    h = exe.submit(_spec(tmp_path, job="s.c0001.c3"))                   # CANCELLED
    exe.cancel(h)
    ended[JobState.CANCELLED] = (h, exe.poll(h))
    for state, (h, st) in ended.items():
        job = _job(exe, h)
        assert st.state == state and exe.poll(h) == st
        assert job.data is None and job.ticket == "", state


def test_ambiguous_lookup_blocked_too_long_ends_output_missing(tmp_path, gateway, monkeypatch):
    """응답이 끊긴 제출 + 잡 목록 연결 실패·토큰 거부가 job_timeout_s보다 오래 → FAILED · OUTPUT_MISSING(공통 루프가 판정
    불가로 넘김, 자동 재제출 없음)과 중복 확인 메모·기록. 그 전까지는 QUEUED(SOLVER_TIMEOUT로 새 시도를 만들지 않는다)."""
    monkeypatch.setenv(rg.TOKEN_ENV, PAT)                               # 저장 토큰 그대로(새 토큰 없음)
    gateway.list_api = True
    faults = (rg.GatewayUnavailable("down", maybe_delivered=True, kind="시간 초과"), rg.GatewayHTTPError(401, "bad"))
    for k, fault in enumerate(faults):
        root = tmp_path / f"r{k}"
        gateway.post_faults = ["drop_after_create"]
        posts = gateway.count("POST", "/api/jobs")
        mono = Mono()
        exe = _exe(root, gateway, mono)
        spec = _spec(root, timeout=600.0)
        h = exe.submit(spec)

        def blocked(fault=fault):
            raise fault

        exe._client.list_jobs = blocked
        states = []
        st = exe.poll(h)                                                # 첫 찾기 실패(t=0)
        while st.state not in DONE and mono.t < 2000:
            states.append(st.state)
            mono.t += 20
            st = exe.poll(h)
        assert set(states) == {JobState.QUEUED} and mono.t == 620, fault
        assert st.state == JobState.FAILED and st.error_code == ErrorCode.OUTPUT_MISSING
        assert st.detail.startswith("게이트웨이 전달 확인 불가: 응답이 끊긴 실행 요청을 10분 동안 작업 목록에서 확인하지 못함(")
        assert st.detail.endswith("— HPC 웹에서 중복 작업 확인")
        assert gateway.count("POST", "/api/jobs") == posts + 1                     # 다시 POST 안 함
        notes = exe.drain_notes()
        assert _texts(notes)[-1] == "응답 끊긴 실행 요청의 원격 작업을 확인할 수 없음 — HPC 웹에서 중복 작업 확인"
        last = _watch_log(root, spec)[-1]
        assert (last["trigger"], last["decision"], last["action"]) == ("T6", "unverifiable", "fail")
        done = json.loads((root / spec.workdir.path / "done.json").read_text(encoding="utf-8"))
        assert done["error_code"] == "OUTPUT_MISSING" and done["detail"] == st.detail
        assert _record(root, spec)["submissions"][0]["state"] == "ambiguous"
        _no_secrets(root, gateway, notes)


def test_poll_driven_resubmit_never_sleeps(tmp_path, gateway):
    """폴링 안 재제출의 업로드 일시 장애: sleep 없이 RESUBMIT_WAIT로 마지막 대기 값(180 s) 뒤 다시, 재제출 횟수는 그대로.
    첫 실패부터 job_timeout_s를 넘으면 LICENSE_UNAVAILABLE(새 POST 없음)."""
    def flaky(exe, fails):
        orig = exe._client.create_upload
        n = {"calls": 0}

        def create_upload():
            n["calls"] += 1
            if fails is None or n["calls"] <= fails:
                raise rg.GatewayUnavailable("refused", kind="연결 거부")
            return orig()

        exe._client.create_upload = create_upload

    gateway.ghost_next = 1                                              # (1) 두 번 실패 뒤 성공
    mono = Mono()
    slept: list[float] = []
    exe = _exe(tmp_path / "a", gateway, mono)
    spec = _spec(tmp_path / "a")
    h = exe.submit(spec)
    exe._sleep = slept.append
    _job(exe, h).ticket = ""                                            # 업로드 재사용 불가 → 새 업로드가 필요
    flaky(exe, 2)
    seen = []
    st = exe.poll(h)
    while st.state not in DONE and mono.t < 5000:
        seen.append((mono.t, st.detail))
        mono.t += 20
        st = exe.poll(h)
    assert st.state == JobState.FINISHED and slept == []
    assert [t for t, d in seen if d == "다시 실행 요청 대기(3분, 업로드 실패 연결 거부)"] == [240.0, 420.0]
    assert gateway.count("POST", "/api/jobs") == 2 and _record(tmp_path / "a", spec)["watch"]["resubmits"] == 1
    fails = [r for r in _watch_log(tmp_path / "a", spec) if r["decision"] == "upload_failed"]
    assert [(r["trigger"], r["action"]) for r in fails] == [("T4", "retry_wait")] * 2
    notes = _texts(exe.drain_notes())
    assert notes.count("실행 요청 전 업로드 실패(연결 거부) → 3분 뒤 다시 시도") == 1 and "다시 실행 요청함(원격 작업 ID j2)" in notes

    gateway.ghost_next = 1                                              # (2) 계속 실패 → job_timeout_s 뒤 포기
    mono = Mono()
    root = tmp_path / "b"
    exe = _exe(root, gateway, mono)
    spec = _spec(root, timeout=600.0)
    h = exe.submit(spec)
    exe._sleep = slept.append
    _job(exe, h).ticket = ""
    flaky(exe, None)
    posts = gateway.count("POST", "/api/jobs")
    st = _drive(exe, h, mono, root, spec)
    assert slept == [] and mono.t == 960.0                              # 실패 240·420·600·780 → 960 s(첫 실패 + 720 s)
    assert st.state == JobState.FAILED and st.error_code == ErrorCode.LICENSE_UNAVAILABLE
    assert st.detail.startswith("게이트웨이 연결 실패")
    assert gateway.count("POST", "/api/jobs") == posts and _record(root, spec)["watch"]["resubmits"] == 1
    assert [s["state"] for s in _record(root, spec)["submissions"]] == ["ghost_cancelled"]


def test_scrub_removes_bare_hostname_host_port_and_url(tmp_path, gateway):
    """주소 칸에 포트가 있어도 인증서 오류 문구 등의 호스트 이름만(대소문자 그대로·소문자)도 기록·사유에서 지운다."""
    host = "Hpc-GW.example.com"
    prof = ExecutionProfile("remote_hpc", "lsdyna@1", executor="remote_gateway", solver_mode="mpp", ncpu=128,
                            memory="2000m", gateway_url=f"https://{host}:8443/gw", poll_interval_s=20.0)
    mono = Mono()
    exe = rg.GatewayExecutor(LocalProjectFiles(tmp_path), prof, FakeClock(), token=PAT,
                             client=rg.GatewayClient(gateway.url, PAT), monotonic=mono, sleep=mono.sleep,
                             rand=lambda: 0.5)
    msg = (f"[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: Hostname mismatch, certificate is not valid "
           f"for '{host}'. ({host}:8443 {host.lower()} {host.upper()} https://{host}:8443/gw/api/uploads)")
    out = exe._scrub(msg)
    assert "example.com" not in out.lower() and "8443" not in out and "<비공개>" in out
    keep = "HPC 등록 확인(원격 PENDING) hpc-gw.example.company"           # 다른 이름의 일부·문구는 그대로
    assert exe._scrub(keep) == keep

    def bad_cert():
        raise rg.GatewayUnavailable(msg, kind="인증서 확인 실패")

    exe._client.create_upload = bad_cert
    spec = _spec(tmp_path)
    st = exe.poll(exe.submit(spec))
    assert st.state == JobState.FAILED and st.error_code == ErrorCode.LICENSE_UNAVAILABLE
    assert st.detail.startswith("게이트웨이 연결 실패") and "example.com" not in st.detail.lower()
    for p in tmp_path.rglob("*"):
        if p.is_file() and "_gateway" not in p.parts:
            assert "example.com" not in p.read_text(encoding="utf-8", errors="replace").lower(), p


def test_job_list_without_upload_ids_is_treated_as_no_list(tmp_path, gateway):
    """잡 목록 항목에 upload_id가 없으면(하나라도) 목록 API가 없는 것과 같다: 기한 뒤 GHOST로 재제출하되 중복 확인 메모."""
    gateway.post_faults = ["drop_after_create"]                         # (1) 모든 항목에 upload_id 없음
    gateway.list_api, gateway.list_upload_ids = True, False
    mono = Mono()
    exe = _exe(tmp_path / "a", gateway, mono)
    spec = _spec(tmp_path / "a")
    st = _drive(exe, exe.submit(spec), mono, tmp_path / "a", spec)
    assert st.state == JobState.FINISHED and gateway.count("POST", "/api/jobs") == 2   # 남는 위험: 첫 잡이 접수됐을 수 있음
    assert "응답 끊긴 실행 요청의 원격 작업을 확인할 수 없음 — HPC 웹에서 중복 작업 확인" in _texts(exe.drain_notes())
    t6 = [(r["decision"], r["action"]) for r in _watch_log(tmp_path / "a", spec) if r["trigger"] == "T6"]
    assert t6 == [("ambiguous", "lookup"), ("no_upload_id", "wait"), ("no_upload_id", "ghost"),
                  ("unverifiable", "note"), ("ghost", "resubmit_wait")]

    gateway.post_faults = ["drop"]                                      # (2) 섞인 목록: 다른 잡만 upload_id가 있음
    mono = Mono()
    exe = _exe(tmp_path / "b", gateway, mono)
    spec = _spec(tmp_path / "b")
    h = exe.submit(spec)
    exe._client.list_jobs = lambda: [{"id": "j77", "upload_id": "u-other"}, {"id": "j78", "state": "RUNNING"}]
    while mono.t < 200:
        exe.poll(h)
        mono.t += 20
    assert "응답 끊긴 실행 요청의 원격 작업을 확인할 수 없음 — HPC 웹에서 중복 작업 확인" in _texts(exe.drain_notes())
    assert _record(tmp_path / "b", spec)["submissions"][0]["state"] == "ghost_unknown"
    assert rg._upload_of({"job": {"upload": "u1"}}) == "u1" and rg._upload_of({"id": "j1", "upload_id": None}) == ""


def test_requeued_job_goes_back_to_pending_handling(tmp_path, gateway):
    """RUNNING 뒤 다시 PENDING(requeue) → 대기 처리로(T3 메모 다시 잼), 진척 로그 요청은 멈췄다가 다시 RUNNING이 되면
    watch_progress_s마다."""
    gateway.pending_polls, gateway.running_polls = 1, 1000
    mono = Mono()
    exe = _exe(tmp_path, gateway, mono)
    spec = _spec(tmp_path)
    h = exe.submit(spec)
    asked: list[tuple[float, int]] = []
    orig = exe._client.job

    def job(jid, log_lines=0):
        asked.append((mono.t, log_lines))
        return orig(jid, log_lines)

    exe._client.job = job
    mono.t = 20
    exe.poll(h)                                                         # PENDING: 등록 확인
    mono.t = 40
    assert exe.poll(h).state == JobState.RUNNING                        # T2 시작(다음 확인 340)
    gateway.jobs["j1"].states = ["PENDING"] * 200 + ["RUNNING"] * 100 + ["COMPLETED"]
    exe.drain_notes()
    st = None
    phases = set()
    while st is None or st.state not in DONE:                          # 60~4040 s PENDING, 4060 s부터 RUNNING
        mono.t += 20
        st = exe.poll(h)
        if mono.t == 2000:
            phases.add(_record(tmp_path, spec)["watch"]["phase"])
    assert st.state == JobState.FINISHED and phases == {"CONFIRMED"}
    logs = [(t, n) for t, n in asked if n]
    assert logs == [(t, 30) for t in (4360.0, 4660.0, 4960.0, 5260.0, 5560.0, 5860.0)]   # 대기 중 로그 요청 없음
    notes = _texts(exe.drain_notes())
    assert "원격 대기 30분" in notes and "원격 대기 1시간" in notes
    assert any(r["trigger"] == "T3" and r["decision"] == "requeued" for r in _watch_log(tmp_path, spec))
    assert gateway.count("POST", "/api/jobs") == 1


def test_response_keys_logged_only_from_200(tmp_path, gateway):
    """응답 칸 이름(keys)은 200 JSON 응답에서만: 처음 404여도 나중 200 응답의 칸 이름이 남고, 404로 낸 GHOST에는 없다."""
    gateway.job_get_status = 404                                        # (1) 404 두 번 뒤 정상
    mono = Mono()
    exe = _exe(tmp_path / "a", gateway, mono)
    spec = _spec(tmp_path / "a")
    h = exe.submit(spec)
    for t in (0.0, 20.0):
        mono.t = t
        assert exe.poll(h).state == JobState.QUEUED
    gateway.job_get_status = None
    mono.t = 40.0
    assert _drive(exe, h, mono, tmp_path / "a", spec).state == JobState.FINISHED
    first = [r for r in _watch_log(tmp_path / "a", spec) if r["trigger"] == "first_response"]
    assert len(first) == 1 and {"id", "state"} <= set(first[0]["keys"])

    gateway.job_get_status = 404                                        # (2) 404만으로 GHOST
    mono = Mono()
    root = tmp_path / "b"
    exe = _exe(root, gateway, mono)
    spec = _spec(root)
    h = exe.submit(spec)
    while gateway.count("DELETE", "/api/jobs/j2") == 0:
        exe.poll(h)
        mono.t += 20
    gateway.job_get_status = None
    assert _drive(exe, h, mono, root, spec).state == JobState.FINISHED
    log = _watch_log(root, spec)
    ghost = next(r for r in log if r["decision"] == "ghost")
    assert ghost["remote_job_id"] == "j2" and "keys" not in ghost
    first = [r for r in log if r["trigger"] == "first_response"]
    assert [r["remote_job_id"] for r in first] == ["j3"] and "state" in first[0]["keys"]
