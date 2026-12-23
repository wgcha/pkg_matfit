"""원격 HPC 잡 전달 감시자(단계 23): 잡마다 시각 조건(트리거)을 가진 순수 상태 기계 + 정책 + 회로 차단.

게이트웨이가 제출 응답으로 잡 id만 주고 SLURM에는 넘기지 못한 잡(게이트웨이 SUBMITTED·QUEUED·404, HPC 웹에는 없음)을
기한과 연속 확인으로 찾아 안전하게 다시 제출하게 한다. 이 모듈은 REST 호출·파일 쓰기를 하지 않는다 — 실행기
(`remote_gateway.GatewayExecutor`)가 `poll()` 때 관측을 넣고 판정을 받아 조치한다. 시계(monotonic)와 지터 난수는
호출자가 넣는다(시험에서 실제 대기 없음).

- '있다'는 증거는 1번이면 충분하다. '없다'는 기한(T1) + 연속 부재 확인으로만 판정한다.
- 연결 실패·토큰 거부·빈 상태는 중립(판정 보류, 연속 부재 횟수 0으로).
- SLURM 대기(PENDING)는 정상이다(재제출하지 않음, T3 메모만).

트리거: T1 등록 마감, T2 진척, T3 대기 장기, T4 재제출, T5 회로 차단, T6 애매한 제출(계약 §3).
"""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Callable, Mapping

from ap_pkg_matfit.application.ports import DEFAULT_WATCH_ABSENT_STATES, ExecutionProfile

# 모듈 상수(계약 §6: 프로필 필드가 아님)
CONFIRM_SPAN_S = 60.0          # T1: 연속 부재의 처음과 끝이 이만큼 떨어져야 한다
PENDING_NOTE_S = 1800.0        # T3: 확인된 잡의 대기 메모 간격
LOG_LINES = 30                 # T2: 진척 확인 때 받는 로그 꼬리 줄 수
BREAKER_GHOSTS = 3             # T5: 서로 다른 잡 GHOST 건수
BREAKER_WINDOW_S = 900.0       # T5: 세는 창
BREAKER_HOLD_S = 600.0         # T5: 새 제출·재제출 보류 시간
JITTER = 0.2                   # T4: 재제출 대기 ±20 %
MILESTONE_PCT = 25             # T2: 진행률 이정표 단위(%)

# 게이트웨이 원격 상태(대문자). 실행기와 같이 쓴다.
PENDING_STATES = frozenset({"PENDING", "QUEUED", "SUBMITTED", "CONFIGURING", "REQUEUED", "SUSPENDED", "WAITING"})
RUNNING_STATES = frozenset({"RUNNING", "COMPLETING", "STAGING", "STAGE_OUT", "CANCELLING", "UPLOADING"})
FAILED_STATES = frozenset({"FAILED", "TIMEOUT", "NODE_FAIL", "OUT_OF_MEMORY", "BOOT_FAIL", "PREEMPTED", "DEADLINE",
                           "ERROR"})
# SLURM이 잡을 안다는 뜻인 상태(등록 증거 ②). PENDING은 번호 칸 유무로 따로 판정한다.
_SLURM_KNOWN = RUNNING_STATES | FAILED_STATES | {"COMPLETED", "CANCELLED", "CONFIGURING", "REQUEUED", "SUSPENDED"}

SLURM_KEYS = ("slurm_job_id", "slurm_id", "slurm_jobid", "scheduler_job_id", "scheduler_id", "batch_job_id")
REASON_KEYS = ("reason", "state_reason", "pending_reason")
_CYCLE_RE = re.compile(r"^\s*\d+\s+t\s+([-+]?\d*\.?\d+(?:[EeDd][-+]?\d+)?)\s+dt\b", re.MULTILINE)


class WatchPhase(StrEnum):
    POSTING = "POSTING"            # 제출 POST 중(제출 전 기록을 쓴 뒤)
    ACCEPTED = "ACCEPTED"          # 응답에 잡 id. 등록 증거를 기다림(T1)
    CONFIRMED = "CONFIRMED"        # 등록 증거 1회 이상(SLURM 대기 포함)
    RUNNING = "RUNNING"            # 원격 RUNNING(T2 진척)
    AMBIGUOUS = "AMBIGUOUS"        # 응답이 끊긴 제출(T6)
    GHOST = "GHOST"                # 부재 판정, 재제출 횟수를 다 씀(전달 실패)
    RESUBMIT_WAIT = "RESUBMIT_WAIT"  # 옛 잡 취소 뒤 재제출 대기(T4)
    HELD = "HELD"                  # 회로 차단 중 새 제출·재제출 보류(T5)


class Evidence(StrEnum):
    PRESENT = "present"
    ABSENT = "absent"
    NEUTRAL = "neutral"


# ---------------------------------------------------------------------------------------------- 정책

@dataclass(frozen=True, slots=True)
class WatchPolicy:
    """감시 설정(실행 프로필 `watch_*`, 계약 §6). 기본값은 프로필 기본과 같다."""
    confirm_s: float = 180.0
    confirm_checks: int = 3
    resubmit_max: int = 2
    resubmit_backoff_s: tuple[float, ...] = (60.0, 180.0)
    progress_s: float = 300.0
    stall_warn_s: float = 1800.0
    pending_warn_s: float = 7200.0
    absent_states: frozenset[str] = frozenset(DEFAULT_WATCH_ABSENT_STATES)

    @classmethod
    def from_profile(cls, p: ExecutionProfile) -> "WatchPolicy":
        return cls(float(p.watch_confirm_s), int(p.watch_confirm_checks), int(p.watch_resubmit_max),
                   tuple(float(x) for x in p.watch_resubmit_backoff_s) or (60.0,), float(p.watch_progress_s),
                   float(p.watch_stall_warn_s), float(p.watch_pending_warn_s),
                   frozenset(str(s).upper() for s in p.watch_absent_states))

    def backoff(self, k: int, rand: Callable[[], float]) -> float:
        """k번째(0부터) 재제출 대기: backoff[k](마지막 값 반복) × (1 ± JITTER)."""
        base = self.resubmit_backoff_s[min(max(k, 0), len(self.resubmit_backoff_s) - 1)]
        return base * (1.0 + JITTER * (2.0 * float(rand()) - 1.0))


# ---------------------------------------------------------------------------------------------- 관측 해석

def slurm_field(info: Mapping[str, object]) -> tuple[bool, str]:
    """(SLURM 번호 칸이 있는가, 값). 응답 최상위 → `job` 안 순서로 `SLURM_KEYS` 중 처음 있는 칸(값이 null이어도 '있음')."""
    for obj in (info, info.get("job")):
        if not isinstance(obj, Mapping):
            continue
        for k in SLURM_KEYS:
            if k in obj:
                v = obj[k]
                return True, "" if v is None else str(v).strip()
    return False, ""


def pending_reason(info: Mapping[str, object]) -> str:
    for obj in (info, info.get("job")):
        if not isinstance(obj, Mapping):
            continue
        for k in REASON_KEYS:
            v = obj.get(k)
            if v not in (None, ""):
                return str(v).strip()[:80]
    return ""


def classify(state: str, slurm: tuple[bool, str], slurm_gateway: bool,
             absent_states: frozenset[str] = frozenset(DEFAULT_WATCH_ABSENT_STATES)) -> Evidence:
    """원격 상태 한 번 → 등록 증거(계약 §2). `slurm_gateway`: 이 실행기가 SLURM 번호 칸을 본 적이 있다(이번 응답 포함).

    ① 번호 값이 있음 → 있음. 부재 상태 목록 → 없음. 빈 상태 → 중립.
    PENDING: 번호 칸 있는 게이트웨이면(값이 비어) 없음, 아니면 있음. ② SLURM이 아는 상태 → 있음. 모르는 상태 → 중립."""
    _, value = slurm
    if value:
        return Evidence.PRESENT
    if state in absent_states:
        return Evidence.ABSENT
    if not state:
        return Evidence.NEUTRAL
    if state == "PENDING":
        return Evidence.ABSENT if slurm_gateway else Evidence.PRESENT
    if state in _SLURM_KNOWN:
        return Evidence.PRESENT
    return Evidence.NEUTRAL


def sim_time(log: str) -> float | None:
    """로그 꼬리에서 LS-DYNA 사이클 줄(`  12345 t 1.2345E-03 dt 1.00E-07 …`)의 마지막 해석 시간. 없으면 None."""
    last = None
    for m in _CYCLE_RE.finditer(log or ""):
        last = m.group(1)
    if last is None:
        return None
    try:
        v = float(last.replace("D", "E").replace("d", "e"))
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def tail_hash(log: str) -> str:
    """로그 꼬리 지문(줄 끝 공백 무시). 빈 로그면 ""."""
    text = "\n".join(ln.rstrip() for ln in (log or "").splitlines() if ln.strip())
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16] if text else ""


def termination_time(deck: bytes) -> float | None:
    """합친 입력의 `*CONTROL_TERMINATION` 첫 데이터 줄 첫 칸(고정 10칸 또는 쉼표). 못 읽으면 None."""
    lines = deck.decode("utf-8", errors="replace").splitlines()
    for i, ln in enumerate(lines):
        if not ln.upper().startswith("*CONTROL_TERMINATION"):
            continue
        for data in lines[i + 1:]:
            if data.lstrip().startswith("$"):
                continue
            if data.startswith("*"):
                return None
            cell = data.split(",", 1)[0] if "," in data else data[:10]
            try:
                v = float(cell.strip().replace("D", "E").replace("d", "e"))
            except ValueError:
                return None
            return v if math.isfinite(v) and v > 0 else None
        return None
    return None


def dur(s: float) -> str:
    """사람이 읽는 시간 길이: 59초, 3분, 2시간, 2시간 30분."""
    s = max(0.0, float(s))
    if s < 60:
        return f"{s:.0f}초"
    if s < 3600:
        return f"{s // 60:.0f}분"
    h, m = int(s // 3600), int((s % 3600) // 60)
    return f"{h}시간" + (f" {m}분" if m else "")


def _num(v: float) -> str:
    return f"{v:.4g}"


# ---------------------------------------------------------------------------------------------- 회로 차단(T5)

class Breaker:
    """`window_s` 안에 서로 다른 잡 GHOST `count`건이면 `hold_s` 동안 새 제출·재제출을 보류한다. 해제 뒤 다시 센다."""

    def __init__(self, count: int = BREAKER_GHOSTS, window_s: float = BREAKER_WINDOW_S,
                 hold_s: float = BREAKER_HOLD_S) -> None:
        self._count = count
        self._window = window_s
        self._hold = hold_s
        self._ghosts: list[tuple[float, str]] = []
        self.hold_until: float | None = None

    def holding(self, now: float) -> bool:
        if self.hold_until is None:
            return False
        if now < self.hold_until:
            return True
        self.hold_until = None              # 해제: 다시 센다
        self._ghosts.clear()
        return False

    def left(self, now: float) -> float:
        return max(0.0, self.hold_until - now) if self.holding(now) else 0.0

    def ghost(self, now: float, key: str) -> bool:
        """GHOST 한 건(잡 key). 이번에 차단이 걸렸으면 True. 보류 중에는 세지 않는다."""
        if self.holding(now):
            return False
        self._ghosts = [(t, k) for t, k in self._ghosts if now - t <= self._window and k != key]
        self._ghosts.append((now, key))
        if len({k for _, k in self._ghosts}) >= self._count:
            self.hold_until = now + self._hold
            self._ghosts.clear()
            return True
        return False

    def note(self) -> str:
        return (f"게이트웨이 전달 실패 {self._count}건/{dur(self._window)} → 새 실행 요청 {dur(self._hold)} 보류")


# ---------------------------------------------------------------------------------------------- 잡 하나의 상태 기계

@dataclass
class JobWatch:
    """잡(시도 폴더) 하나의 감시 상태. 모든 시각은 호출자가 주는 monotonic 초."""
    policy: WatchPolicy = field(default_factory=WatchPolicy)
    phase: WatchPhase = WatchPhase.POSTING
    resubmits: int = 0                       # 이 시도 폴더에서 예약한 재제출 수(T4)
    # T1
    accepted_at: float | None = None
    absent_n: int = 0
    absent_first: float | None = None
    absent_last: float | None = None
    absent_state: str = ""
    # T4
    resubmit_due: float | None = None
    retry_since: float | None = None         # 폴링 중 (재)제출의 POST 전 일시 장애 연속 시작(T4, 재제출 횟수와 무관)
    # T6
    ambiguous_since: float | None = None
    lookups: int = 0
    # T2
    end_time: float | None = None
    sim_time: float | None = None
    next_progress: float | None = None
    milestone: int = 0
    tail: str = ""
    changed_at: float | None = None
    stall_warned: bool = False
    # T3
    pending_since: float | None = None
    next_pending_note: float | None = None
    pending_warned: bool = False

    # -------------------------------------------------------------- 단계 바꾸기

    def _reset_absent(self) -> None:
        self.absent_n, self.absent_first, self.absent_last, self.absent_state = 0, None, None, ""

    def accepted(self, now: float) -> None:
        """제출 응답에 잡 id(또는 T6로 찾음·재시작 붙잡기): T1 기한을 지금부터 잰다."""
        self.phase = WatchPhase.ACCEPTED
        self.accepted_at = now
        self._reset_absent()
        self.resubmit_due = self.ambiguous_since = self.retry_since = None
        self.lookups = 0
        self.pending_since = self.next_pending_note = None
        self.pending_warned = False
        self.next_progress = self.changed_at = None
        self.milestone, self.tail, self.sim_time, self.stall_warned = 0, "", None, False

    def ambiguous(self, now: float) -> None:
        self.phase = WatchPhase.AMBIGUOUS
        self.ambiguous_since = now
        self.lookups = 0
        self.retry_since = None

    def confirmed(self) -> None:
        self.phase = WatchPhase.CONFIRMED
        self._reset_absent()

    def running(self, now: float) -> bool:
        """원격 RUNNING을 봄(처음 또는 다시 대기열에 들어갔다가 다시, T2 시작). 단계가 바뀌었으면 True.
        진척 확인은 지금부터 `progress_s` 뒤."""
        if self.phase is WatchPhase.RUNNING:
            return False
        self.phase = WatchPhase.RUNNING
        self._reset_absent()
        self.next_progress = now + self.policy.progress_s
        self.changed_at = now
        return True

    # -------------------------------------------------------------- T1 등록 마감

    def observe(self, now: float, ev: Evidence, state: str = "") -> str:
        """ACCEPTED 단계의 관측 한 번. 반환: "confirmed"(등록 증거) | "ghost"(T1 부재 판정) | ""."""
        if self.phase is not WatchPhase.ACCEPTED:
            return ""
        if ev is Evidence.PRESENT:
            self.confirmed()
            return "confirmed"
        if ev is Evidence.NEUTRAL:
            self._reset_absent()
            return ""
        self.absent_n += 1
        if self.absent_first is None:
            self.absent_first = now
        self.absent_last = now
        self.absent_state = state
        return "ghost" if self.t1_due(now) else ""

    def t1_due(self, now: float) -> bool:
        """마감(`confirm_s`)이 지났고 마지막 `confirm_checks`회 연속 부재, 그 처음과 끝이 CONFIRM_SPAN_S 이상."""
        p = self.policy
        return (self.phase is WatchPhase.ACCEPTED and self.accepted_at is not None
                and now - self.accepted_at >= p.confirm_s and self.absent_n >= p.confirm_checks
                and self.absent_first is not None and self.absent_last is not None
                and self.absent_last - self.absent_first >= CONFIRM_SPAN_S)

    def waited(self, now: float) -> float:
        start = self.accepted_at if self.accepted_at is not None else self.ambiguous_since
        return 0.0 if start is None else now - start

    # -------------------------------------------------------------- T4 재제출

    def ghost(self, now: float, rand: Callable[[], float]) -> float | None:
        """GHOST 판정 뒤: 재제출이 남았으면 RESUBMIT_WAIT로 두고 기다릴 초를, 다 썼으면 GHOST로 두고 None."""
        self._reset_absent()
        if self.resubmits >= self.policy.resubmit_max:
            self.phase = WatchPhase.GHOST
            self.resubmit_due = None
            return None
        delay = self.policy.backoff(self.resubmits, rand)
        self.resubmits += 1
        self.phase = WatchPhase.RESUBMIT_WAIT
        self.resubmit_due = now + delay
        return delay

    def resubmit_ready(self, now: float) -> bool:
        return self.phase is WatchPhase.RESUBMIT_WAIT and (self.resubmit_due is None or now >= self.resubmit_due)

    def retry_later(self, now: float, rand: Callable[[], float]) -> float:
        """폴링 중 (재)제출의 POST 전 일시 장애(업로드 실패 등): 그 자리에서 기다리지 않고 RESUBMIT_WAIT로 두어
        마지막 재제출 대기 값(지터 포함) 뒤 다시. 재제출 횟수는 쓰지 않는다. 첫 실패 시각은 `retry_since`에 남는다."""
        if self.retry_since is None:
            self.retry_since = now
        delay = self.policy.backoff(len(self.policy.resubmit_backoff_s) - 1, rand)
        self.phase = WatchPhase.RESUBMIT_WAIT
        self.resubmit_due = now + delay
        return delay

    # -------------------------------------------------------------- T6 애매한 제출

    def lookup_due(self, now: float) -> bool:
        """처음 한 번은 바로, 못 찾으면 `confirm_s` 뒤 한 번 더."""
        if self.phase is not WatchPhase.AMBIGUOUS or self.ambiguous_since is None:
            return False
        return self.lookups == 0 or now - self.ambiguous_since >= self.policy.confirm_s

    def lookup_missed(self, now: float) -> bool:
        """목록에서 못 찾음(목록 API 없음 포함). 마지막 찾기였으면(→ GHOST) True."""
        self.lookups += 1
        return (self.lookups >= 2 and self.ambiguous_since is not None
                and now - self.ambiguous_since >= self.policy.confirm_s)

    # -------------------------------------------------------------- T3 대기 장기

    def requeued(self) -> None:
        """RUNNING 뒤 다시 대기(PENDING 계열, requeue·suspend): 대기 처리(CONFIRMED)로 돌아간다. T3 타이머는 다시 재고,
        진척 확인(T2)은 다시 RUNNING이 될 때부터 `progress_s` 간격으로."""
        self.phase = WatchPhase.CONFIRMED
        self.next_progress = None
        self.pending_since = self.next_pending_note = None
        self.pending_warned = False

    def pending(self, now: float, reason: str = "") -> list[str]:
        """확인된 잡의 원격 대기(PENDING 계열). PENDING_NOTE_S마다 메모, `pending_warn_s`를 넘으면 경고 1회."""
        if self.phase is not WatchPhase.CONFIRMED:
            return []
        if self.pending_since is None:
            self.pending_since = now
            self.next_pending_note = now + PENDING_NOTE_S
            return []
        notes: list[str] = []
        waited = now - self.pending_since
        if self.next_pending_note is not None and now >= self.next_pending_note:
            while self.next_pending_note <= now:
                self.next_pending_note += PENDING_NOTE_S
            notes.append(f"원격 대기 {dur(waited)}" + (f"(사유 {reason})" if reason else ""))
        if not self.pending_warned and waited > self.policy.pending_warn_s:
            self.pending_warned = True
            notes.append(f"원격 대기 {dur(self.policy.pending_warn_s)} 넘음 — HPC 웹에서 원격 작업이 보이는지 확인")
        return notes

    # -------------------------------------------------------------- T2 진척

    def progress_due(self, now: float) -> bool:
        return self.phase is WatchPhase.RUNNING and self.next_progress is not None and now >= self.next_progress

    def progress(self, now: float, t: float | None, tail: str) -> list[str]:
        """진척 확인 한 번(`progress_s`마다). 25 % 이정표를 넘으면 메모, `t`·로그 꼬리가 `stall_warn_s` 동안
        그대로면 경고 1회(다시 움직이면 재무장). 자동 조치는 없다."""
        self.next_progress = now + self.policy.progress_s
        notes: list[str] = []
        moved = (t is not None and t != self.sim_time) or (bool(tail) and tail != self.tail)
        if t is not None:
            self.sim_time = t
        if tail:
            self.tail = tail
        if moved or self.changed_at is None:
            self.changed_at = now
            self.stall_warned = False
        if moved and t is not None and self.end_time:
            pct = int(min(t / self.end_time, 1.0) * 100) // MILESTONE_PCT * MILESTONE_PCT
            if pct > self.milestone and pct >= MILESTONE_PCT:
                self.milestone = pct
                notes.append(f"진행 {pct} %(t={_num(t)}/{_num(self.end_time)} s)")
        known = self.sim_time is not None or bool(self.tail)
        if (not moved and known and not self.stall_warned
                and now - self.changed_at >= self.policy.stall_warn_s):
            self.stall_warned = True
            at = f"t={_num(self.sim_time)}" if self.sim_time is not None else "로그 그대로"
            notes.append(f"{dur(now - self.changed_at)}째 진행 없음({at})")
        return notes
