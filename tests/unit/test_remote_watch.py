"""원격 HPC 잡 전달 감시자(단계 23): 순수 상태 기계·정책·회로 차단·해석 함수와 실행 프로필 감시 필드."""
from __future__ import annotations

import dataclasses
import json

import pytest

from ap_pkg_matfit.application.ports import ExecutionProfile, watch_profile_issues
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.hashing import content_hash, to_jsonable
from ap_pkg_matfit.infrastructure.execution import remote_watch as rw
from ap_pkg_matfit.infrastructure.execution.remote_watch import Evidence, JobWatch, WatchPhase, WatchPolicy
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog

P = WatchPolicy()
ABS = P.absent_states


# ---------------------------------------------------------------------------------------------- 등록 증거(§2)

def test_slurm_field_top_level_or_inside_job():
    assert rw.slurm_field({"state": "PENDING"}) == (False, "")
    assert rw.slurm_field({"slurm_job_id": None}) == (True, "")             # 칸이 있으면 null이어도 '있음'
    assert rw.slurm_field({"job": {"scheduler_id": 123}}) == (True, "123")
    assert rw.slurm_field({"batch_job_id": " 77 ", "slurm_id": "9"}) == (True, "9")   # 정해진 순서로 처음 칸


@pytest.mark.parametrize("state, slurm, gw, want", [
    ("SUBMITTED", (False, ""), False, Evidence.ABSENT),
    ("QUEUED", (False, ""), False, Evidence.ABSENT),
    ("UPLOADING", (False, ""), False, Evidence.ABSENT),      # 부재 목록이 RUNNING 계열보다 먼저
    ("SUBMITTED", (True, "4242"), True, Evidence.PRESENT),   # ① 번호 값이 있으면 있음
    ("PENDING", (False, ""), False, Evidence.PRESENT),       # ③ 번호 칸을 본 적 없는 게이트웨이의 PENDING
    ("PENDING", (True, ""), True, Evidence.ABSENT),          # 번호 칸 있는 게이트웨이에서 값 없는 PENDING
    ("PENDING", (False, ""), True, Evidence.ABSENT),
    ("RUNNING", (False, ""), False, Evidence.PRESENT),       # ② SLURM이 아는 상태
    ("COMPLETED", (False, ""), True, Evidence.PRESENT),
    ("NODE_FAIL", (False, ""), False, Evidence.PRESENT),
    ("CANCELLED", (False, ""), False, Evidence.PRESENT),
    ("", (False, ""), False, Evidence.NEUTRAL),              # 빈 상태 = 중립
    ("WEIRD", (False, ""), False, Evidence.NEUTRAL),
])
def test_classify(state, slurm, gw, want):
    assert rw.classify(state, slurm, gw, ABS) == want


def test_pending_reason_and_sim_time_and_end_time():
    assert rw.pending_reason({"state": "PENDING", "state_reason": "Resources"}) == "Resources"
    assert rw.pending_reason({"job": {"pending_reason": "Priority"}}) == "Priority"
    log = ("  100 t 1.0000E-04 dt 1.00E-07 flush i/o buffers\n"
           " some other line t 9 dt\n"
           "  12345 t 1.2345E-03 dt 1.00E-07 write d3plot file\n")
    assert rw.sim_time(log) == pytest.approx(1.2345e-3)
    assert rw.sim_time("no cycles here") is None and rw.sim_time("") is None
    assert rw.tail_hash("") == "" and rw.tail_hash("a \nb") == rw.tail_hash("a\nb")
    assert rw.termination_time(b"*KEYWORD\n*CONTROL_TERMINATION\n$ endtim\n     0.015\n*END\n") == 0.015
    assert rw.termination_time(b"*CONTROL_TERMINATION\n2.5e-3,0,0.0\n") == 0.0025
    assert rw.termination_time(b"*CONTROL_TERMINATION\n*END\n") is None
    assert rw.termination_time(b"*KEYWORD\n*END\n") is None
    assert [rw.dur(s) for s in (30, 180, 7200, 9000)] == ["30초", "3분", "2시간", "2시간 30분"]


# ---------------------------------------------------------------------------------------------- T1 등록 마감

def _accepted(policy: WatchPolicy = P, at: float = 0.0) -> JobWatch:
    w = JobWatch(policy)
    w.accepted(at)
    return w


def test_t1_needs_deadline_checks_and_span():
    w = _accepted()
    for t in (20, 40, 60, 80, 100, 120, 140, 160):
        assert w.observe(t, Evidence.ABSENT, "SUBMITTED") == ""             # 마감 전
    assert w.observe(180, Evidence.ABSENT, "SUBMITTED") == "ghost"
    assert w.absent_state == "SUBMITTED"

    w = _accepted()                                                         # 연속 3회지만 처음~끝 < 60 s
    for t in (170, 180, 190):
        verdict = w.observe(t, Evidence.ABSENT)
    assert verdict == "" and w.observe(229, Evidence.ABSENT) == "" and w.observe(230, Evidence.ABSENT) == "ghost"

    w = _accepted()                                                         # 60 s 떨어졌지만 2회뿐
    w.observe(200, Evidence.ABSENT)
    assert w.observe(260, Evidence.ABSENT) == "" and w.observe(261, Evidence.ABSENT) == "ghost"


def test_t1_neutral_resets_streak_and_presence_confirms_once():
    w = _accepted()
    for t in (100, 140, 179):
        w.observe(t, Evidence.ABSENT)
    w.observe(185, Evidence.NEUTRAL)                                        # 연결 실패: 판정 보류, 0으로
    assert w.absent_n == 0
    assert w.observe(190, Evidence.ABSENT) == "" and w.observe(220, Evidence.ABSENT) == ""
    assert w.observe(250, Evidence.ABSENT) == "ghost"
    w = _accepted()
    w.observe(20, Evidence.ABSENT)
    assert w.observe(40, Evidence.PRESENT) == "confirmed" and w.phase is WatchPhase.CONFIRMED
    assert w.observe(400, Evidence.ABSENT) == ""                           # 확인 뒤에는 부재 판정 없음


# ---------------------------------------------------------------------------------------------- T4 재제출

def test_ghost_backoff_jitter_and_limit():
    w = _accepted()
    assert w.ghost(200, lambda: 0.5) == pytest.approx(60.0) and w.phase is WatchPhase.RESUBMIT_WAIT
    assert not w.resubmit_ready(259) and w.resubmit_ready(260) and w.resubmits == 1
    w.accepted(300)
    assert w.ghost(500, lambda: 1.0) == pytest.approx(180 * 1.2)            # +20 % 지터
    w.accepted(800)
    assert w.ghost(1000, lambda: 0.0) is None and w.phase is WatchPhase.GHOST   # 재제출 2회를 다 씀
    assert w.resubmits == 2
    assert P.backoff(5, lambda: 0.0) == pytest.approx(180 * 0.8)            # 마지막 값 반복
    w0 = _accepted(dataclasses.replace(P, resubmit_max=0))
    assert w0.ghost(200, lambda: 0.5) is None                               # 0 = 기록만(마감에 바로 전달 실패)


def test_retry_later_uses_last_backoff_and_keeps_resubmit_count():
    """폴링 중 재제출의 POST 전 일시 장애: 마지막 대기 값(지터 포함) 뒤 다시, 재제출 횟수는 그대로, 첫 실패 시각 유지."""
    w = _accepted()
    w.ghost(200, lambda: 0.5)                                               # 재제출 1/2, 260 s에 다시
    assert w.retry_later(260, lambda: 0.5) == pytest.approx(180.0) and w.resubmits == 1
    assert w.phase is WatchPhase.RESUBMIT_WAIT and w.resubmit_due == pytest.approx(440.0) and w.retry_since == 260
    assert not w.resubmit_ready(439) and w.resubmit_ready(440)
    assert w.retry_later(440, lambda: 1.0) == pytest.approx(216.0) and w.retry_since == 260 and w.resubmits == 1
    w.accepted(700)                                                         # POST가 되면 다시 센다
    assert w.retry_since is None


# ---------------------------------------------------------------------------------------------- T6 애매한 제출

def test_ambiguous_lookup_once_then_after_confirm_s():
    w = JobWatch(P)
    w.ambiguous(0.0)
    assert w.lookup_due(0.0)
    assert w.lookup_missed(5.0) is False                                    # 첫 찾기 실패 → confirm_s 뒤 한 번 더
    assert not w.lookup_due(100.0) and w.lookup_due(180.0)
    assert w.lookup_missed(180.0) is True                                   # 그래도 없음 → GHOST
    w.ambiguous(0.0)
    w.accepted(10.0)                                                        # 찾음 → ACCEPTED, T1은 지금부터
    assert w.phase is WatchPhase.ACCEPTED and w.accepted_at == 10.0 and w.lookups == 0


# ---------------------------------------------------------------------------------------------- T5 회로 차단

def test_breaker_trips_on_three_distinct_jobs_holds_then_recounts():
    b = rw.Breaker()
    assert not b.ghost(0, "a") and not b.ghost(10, "a") and not b.ghost(20, "b")   # 같은 잡은 한 건
    assert b.ghost(30, "c") and b.holding(31) and b.left(30) == pytest.approx(600)
    assert not b.ghost(40, "d")                                             # 보류 중에는 세지 않음
    assert b.holding(629) and not b.holding(630)                            # 해제
    assert not b.ghost(700, "x") and not b.ghost(710, "y")                  # 해제 뒤 다시 센다
    b2 = rw.Breaker()
    b2.ghost(0, "a")
    b2.ghost(100, "b")
    assert not b2.ghost(901, "c")                                           # 창(900 s) 밖은 빠짐
    assert "3건/15분" in b2.note() and "10분 보류" in b2.note()


# ---------------------------------------------------------------------------------------------- T2·T3

def test_progress_milestones_and_stall_warning_rearms():
    w = JobWatch(P, end_time=0.015)
    w.confirmed()
    assert w.running(0.0) and not w.running(1.0)
    assert not w.progress_due(299) and w.progress_due(300)
    assert w.progress(300, 0.003, "h1") == []                               # 20 %: 이정표 전
    assert w.progress(600, 0.008, "h2") == ["진행 50 %(t=0.008/0.015 s)"]   # 25 %를 건너도 넘은 가장 큰 이정표 한 번
    notes = []
    for k in range(1, 8):                                                   # 같은 t·꼬리 30분 넘게
        notes += w.progress(600 + 300 * k, 0.008, "h2")
    assert notes == ["30분째 진행 없음(t=0.008)"]                            # 경고 1회
    assert w.progress(3000, 0.012, "h3") == ["진행 75 %(t=0.012/0.015 s)"]  # 다시 움직이면 재무장
    later = [n for k in range(1, 8) for n in w.progress(3000 + 300 * k, 0.012, "h3")]
    assert later == ["30분째 진행 없음(t=0.012)"]
    w2 = JobWatch(P)
    w2.confirmed()
    w2.running(0.0)
    assert [n for k in range(1, 12) for n in w2.progress(300 * k, None, "")] == []   # 로그가 없으면 판단 안 함


def test_requeued_restarts_t3_and_pauses_progress():
    """RUNNING 뒤 다시 대기(requeue): 대기 처리(CONFIRMED)로, T3 타이머는 다시, 진척 확인은 다시 RUNNING 뒤 progress_s마다."""
    w = JobWatch(P, end_time=0.015)
    w.confirmed()
    assert w.pending(0.0) == [] and w.pending(1800.0) == ["원격 대기 30분"]
    w.running(2000.0)
    assert w.progress_due(2300.0)
    w.requeued()
    assert w.phase is WatchPhase.CONFIRMED and not w.progress_due(10_000.0)
    assert w.pending(2500.0) == [] and w.pending(4299.0) == [] and w.pending(4300.0) == ["원격 대기 30분"]
    assert w.running(5000.0) and not w.progress_due(5299.0) and w.progress_due(5300.0)


def test_pending_notes_every_30_min_and_warn_once():
    w = JobWatch(P)
    w.confirmed()
    notes = [n for t in range(0, 3 * 3600 + 1, 300) for n in w.pending(float(t), "Resources")]
    warns = [n for n in notes if "HPC 웹에서" in n]
    assert warns == ["원격 대기 2시간 넘음 — HPC 웹에서 원격 작업이 보이는지 확인"]
    regular = [n for n in notes if n not in warns]
    assert regular[0] == "원격 대기 30분(사유 Resources)" and len(regular) == 6
    a = _accepted()
    assert a.pending(5000.0) == []                                          # 확인 전 대기는 T3가 아니다


# ---------------------------------------------------------------------------------------------- 실행 프로필 필드(§6)

def test_watch_fields_default_out_of_json_and_hash():
    base = ExecutionProfile("remote_hpc", "lsdyna@1", executor="remote_gateway")
    js = to_jsonable(base)
    assert not any(k.startswith("watch_") for k in js)                       # 기본값이면 JSON·해시에서 빠짐
    same = dataclasses.replace(base, watch_resubmit_backoff_s=(60, 180))     # JSON 목록(정수)으로 읽어도 기본값
    assert content_hash(same) == content_hash(base)
    custom = dataclasses.replace(base, watch_confirm_s=300.0, watch_resubmit_backoff_s=(30.0, 90.0, 300.0),
                                 watch_absent_states=("SUBMITTED", "NEW"))
    js = to_jsonable(custom)
    assert js["watch_confirm_s"] == 300.0 and js["watch_resubmit_backoff_s"] == [30.0, 90.0, 300.0]
    assert content_hash(custom) != content_hash(base)
    pol = WatchPolicy.from_profile(custom)
    assert pol.confirm_s == 300.0 and pol.resubmit_backoff_s == (30.0, 90.0, 300.0)
    assert pol.absent_states == frozenset({"SUBMITTED", "NEW"})
    assert WatchPolicy.from_profile(base) == WatchPolicy()


@pytest.mark.parametrize("field, value", [
    ("watch_confirm_s", 30.0), ("watch_confirm_s", 2000.0), ("watch_confirm_checks", 1),
    ("watch_confirm_checks", 2.5), ("watch_resubmit_max", 6), ("watch_resubmit_max", True),
    ("watch_resubmit_backoff_s", ()), ("watch_resubmit_backoff_s", (5.0,)), ("watch_resubmit_backoff_s", (60.0,) * 6),
    ("watch_progress_s", 30.0), ("watch_stall_warn_s", 100.0), ("watch_pending_warn_s", 200000.0),
    ("watch_absent_states", ("submitted",)), ("watch_absent_states", ("",)), ("watch_confirm_s", "180"),
])
def test_watch_field_ranges(field, value):
    p = dataclasses.replace(ExecutionProfile("x", "lsdyna@1"), **{field: value})
    assert [f for f, _ in watch_profile_issues(p)] == [field]


def test_watch_fields_roundtrip_through_machine_profile(tmp_path):
    machine = tmp_path / "machine_profile.json"
    cat = FileProfileCatalog(tmp_path / "proj", machine_file=machine, machine_optional=True)
    cat.save_machine_execution("remote_hpc", {"watch_resubmit_backoff_s": (30.0, 120.0), "watch_resubmit_max": 3,
                                              "watch_absent_states": ("SUBMITTED", "QUEUED")})
    raw = json.loads(machine.read_text(encoding="utf-8"))["execution"]["remote_hpc"]
    assert raw["watch_resubmit_backoff_s"] == [30.0, 120.0]                 # 튜플은 JSON 목록으로
    p = cat.execution("remote_hpc")
    assert p.watch_resubmit_backoff_s == (30.0, 120.0) and p.watch_resubmit_max == 3
    assert p.watch_absent_states == ("SUBMITTED", "QUEUED")
    with pytest.raises(MatfitError, match="watch_confirm_s"):
        cat.save_machine_execution("remote_hpc", {"watch_confirm_s": 5})
    with pytest.raises(MatfitError, match="watch_resubmit_backoff_s"):
        cat.save_machine_execution("remote_hpc", {"watch_resubmit_backoff_s": [1, 2]})
