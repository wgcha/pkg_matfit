"""에이전트 정책·예산(단계 20 A2 §9.8): 정책 파일 형식·검증(`AgentPolicy`, 닫힌 쪽으로 실패), 비용 추정(`Cost`,
`plan_jobs`, `job_seconds`), 프로그램 예산 장부(사용자 설정 폴더 `agent/ledger.jsonl`: `charge`·`bind`·`release` 줄과
`ledger_totals`), 판정(`evaluate`, §9.8.4 1~3단계 — 4단계 승인은 `agent_approvals`), 허용 폴더(`input_dirs` 읽기,
`project_dirs` 새 프로젝트 부모, §9.8.6·§9.8.7).

정책·장부는 프로그램 단위다: 세션 한도는 그 세션이 연 모든 프로젝트 합, 하루·동시 실행·연속 실패는 이 PC 사용자의 모든
세션·프로젝트. 파일 위치·잠금·읽기는 포트(`AgentPolicySource`, `ProjectFiles`, `LineAppender`, `ProjectLock`)로 받는다."""
from __future__ import annotations

import json
import math
import os
import statistics
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError

from .events import TERMINAL, MessageCode
from .ports import AgentPolicySource, ExecutionProfile

POLICY_VERSION = 1
LEDGER_REL = "agent/ledger.jsonl"          # 사용자 설정 폴더 상대
BUDGET_LOCK_REL = "agent/budget.lock"      # 사용자 설정 폴더 상대
LEDGER_VERSION = 1
LEDGER_WINDOW_DAYS = 7                     # 동시 실행·연속 실패 셈에 쓰는 장부 기간
REMOTE_EXECUTOR = "remote_gateway"         # 단계 21 원격 HPC: profiles[<ID>]로만 허용
UNFINISHED = frozenset({"queued", "running", "waiting_license", "interrupted", "awaiting_lock"})
FAILED = "failed"
JOB_SAMPLE_RUNS = 5                        # job_seconds: 같은 프로필 최근 종료 실행 수
INPUT_EXTS = (".csv", ".txt", ".dat", ".tsv")
INPUT_MAX_BYTES = 50 * 1024 * 1024
INPUT_EXCLUDED = (".runtime", "runs", "agent", ".gemini")   # 열린 프로젝트 안에서도 읽지 않는 폴더
MAX_DIRS = 10

LIMIT_KEYS = ("session_max_jobs", "daily_max_jobs", "stage_max_evaluations", "run_max_wall_s")
_TOP_KEYS = ("v", "solvers", "profiles", "max_concurrent_runs", "fail_stop_runs", "approval_ttl_s", "input_dirs",
             "project_dirs", "run_wait_max_s")
_RANGES: Mapping[str, tuple[float, float]] = {"max_concurrent_runs": (1, 4), "fail_stop_runs": (0, 10),
                                              "approval_ttl_s": (300, 604800), "run_wait_max_s": (0, 300)}


# ---------------------------------------------------------------- 정책 형식

@dataclass(frozen=True, slots=True)
class Limits:
    """실행 프로필(또는 솔버)별 한도. None = 그 검사 안 함."""
    session_max_jobs: int | None = 2000
    daily_max_jobs: int | None = 10000
    stage_max_evaluations: int | None = 300
    run_max_wall_s: int | None = 14400

    def as_dict(self) -> dict[str, int | None]:
        return {k: getattr(self, k) for k in LIMIT_KEYS}


@dataclass(frozen=True, slots=True)
class AgentPolicy:
    solvers: tuple[tuple[str, Limits], ...] = (("mock@1", Limits()),)
    profiles: tuple[tuple[str, Limits], ...] = ()
    max_concurrent_runs: int = 1
    fail_stop_runs: int = 2
    approval_ttl_s: int = 86400
    input_dirs: tuple[str, ...] = ()
    project_dirs: tuple[str, ...] = ()
    run_wait_max_s: float = 50.0

    def limits_for(self, profile: ExecutionProfile) -> Limits | None:
        """해석 순서: `profiles[profile_id]` > `solvers[solver_ref]` > 허용 안 됨(None). 원격 HPC(`executor ==
        remote_gateway`)는 `profiles[<ID>]`로만 — 솔버 참조로 적은 허용은 원격 프로필을 덮지 않는다."""
        by_profile = dict(self.profiles)
        if profile.profile_id in by_profile:
            return by_profile[profile.profile_id]
        if profile.executor == REMOTE_EXECUTOR:
            return None
        return dict(self.solvers).get(profile.solver_ref)


DEFAULT_POLICY = AgentPolicy()
# 정책 파일 오류 때 쓰는 값(닫힌 쪽): 허용 솔버·프로필·폴더가 없다. 비용 도구는 POLICY_INVALID로 따로 막는다.
CLOSED_POLICY = AgentPolicy(solvers=(), profiles=(), input_dirs=(), project_dirs=())


class PolicyFormatError(ValueError):
    def __init__(self, path: str, message: str) -> None:
        super().__init__(message)
        self.path = path
        self.message = message


def _int(value: object, path: str, lo: float, hi: float) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise PolicyFormatError(path, f"{lo:g}~{hi:g} 정수여야 한다: {value!r}")
    return int(value)


def _limits(raw: object, path: str) -> Limits:
    if not isinstance(raw, Mapping):
        raise PolicyFormatError(path, "한도 object여야 한다")
    bad = sorted(str(k) for k in raw if k not in LIMIT_KEYS)
    if bad:
        raise PolicyFormatError(f"{path}.{bad[0]}", f"모르는 한도 항목: {bad[0]}(쓸 수 있는 항목: {', '.join(LIMIT_KEYS)})")
    values: dict[str, int | None] = {}
    for k in LIMIT_KEYS:
        if k not in raw:
            continue
        v = raw[k]
        if v is None:
            values[k] = None
        elif isinstance(v, bool) or not isinstance(v, int) or v <= 0:
            raise PolicyFormatError(f"{path}.{k}", f"양의 정수 또는 null이어야 한다: {v!r}")
        else:
            values[k] = int(v)
    return Limits(**values)  # type: ignore[arg-type]


def _limit_map(raw: object, path: str) -> tuple[tuple[str, Limits], ...]:
    if not isinstance(raw, Mapping):
        raise PolicyFormatError(path, "object여야 한다(이름 = 솔버 참조 또는 솔버 실행 설정 ID)")
    out = []
    for k in sorted(raw):
        if not isinstance(k, str) or not k.strip():
            raise PolicyFormatError(path, f"빈 항목 이름: {k!r}")
        out.append((k, _limits(raw[k], f"{path}.{k}")))
    return tuple(out)


def _dirs(raw: object, path: str) -> tuple[str, ...]:
    if not isinstance(raw, list) or len(raw) > MAX_DIRS:
        raise PolicyFormatError(path, f"절대 경로 목록(최대 {MAX_DIRS}개)이어야 한다")
    out = []
    for i, p in enumerate(raw):
        if not isinstance(p, str) or not p.strip() or "\x00" in p or not Path(p).is_absolute():
            raise PolicyFormatError(f"{path}.{i}", f"절대 경로여야 한다: {p!r}")
        out.append(p)
    return tuple(out)


def parse_policy(raw: object) -> AgentPolicy:
    """정책 JSON(이미 읽은 값) → `AgentPolicy`. 모르는 키·형식·범위 밖은 `PolicyFormatError(path, message)`. 빠진 키는
    기본값(§9.8.2)."""
    if not isinstance(raw, Mapping):
        raise PolicyFormatError("", "최상위가 JSON object가 아니다")
    bad = sorted(str(k) for k in raw if k not in _TOP_KEYS)
    if bad:
        raise PolicyFormatError(bad[0], f"모르는 항목: {bad[0]}")
    if "v" in raw and (isinstance(raw["v"], bool) or raw["v"] != POLICY_VERSION):
        raise PolicyFormatError("v", f"허용 기준 형식 버전은 {POLICY_VERSION}이어야 한다: {raw['v']!r}")
    kw: dict[str, Any] = {}
    if "solvers" in raw:
        kw["solvers"] = _limit_map(raw["solvers"], "solvers")
    if "profiles" in raw:
        kw["profiles"] = _limit_map(raw["profiles"], "profiles")
    for k in ("max_concurrent_runs", "fail_stop_runs", "approval_ttl_s"):
        if k in raw:
            kw[k] = _int(raw[k], k, *_RANGES[k])
    if "run_wait_max_s" in raw:
        v = raw["run_wait_max_s"]
        lo, hi = _RANGES["run_wait_max_s"]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
            raise PolicyFormatError("run_wait_max_s", f"{lo:g}~{hi:g} 숫자여야 한다: {v!r}")
        kw["run_wait_max_s"] = float(v)
    for k in ("input_dirs", "project_dirs"):
        if k in raw:
            kw[k] = _dirs(raw[k], k)
    return AgentPolicy(**kw)


@dataclass(frozen=True, slots=True)
class PolicyLoad:
    """정책 읽기 결과. `error`가 있으면 `policy`는 닫힌 쪽(`CLOSED_POLICY`)이다."""
    policy: AgentPolicy
    path: str = ""                 # 정책 파일 절대 경로(표시용)
    error: str | None = None       # 사유(파일 형식·범위·읽기 실패)
    error_path: str = ""           # 틀린 칸(점 경로)
    exists: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None

    def denied(self) -> MatfitError:
        """비용 도구 거부(POLICY_DENIED `POLICY_INVALID`)."""
        msg = f"에이전트 허용 기준 파일 오류로 비용이 드는 도구를 막습니다: {self.error} ({self.path})"
        return MatfitError(ErrorCode.POLICY_DENIED, msg, retryable=False,
                           detail=(("reason", "POLICY_INVALID"), ("path", self.error_path),
                                   ("message", str(self.error)), ("policy_path", self.path)),
                           issues=(Issue(ErrorCode.POLICY_DENIED, self.error_path or "policy", str(self.error)),))


def load_policy(source: AgentPolicySource | None) -> PolicyLoad:
    """정책 원본 → `PolicyLoad`. 파일이 없으면 기본 정책(Mock만). 원본이 없거나(프로그램 호스트 없음) 읽기·형식 오류면
    닫힌 쪽(`error`)."""
    if source is None:
        return PolicyLoad(CLOSED_POLICY, "", "허용 기준을 읽을 수 없다(앱에 연결되지 않은 상태)", "")
    path = str(getattr(source, "path", ""))
    try:
        data = source.read()
    except Exception as e:  # noqa: BLE001 - 어떤 읽기 실패든 닫힌 쪽
        return PolicyLoad(CLOSED_POLICY, path, f"읽기 실패: {type(e).__name__}: {e}"[:300], "", True)
    if data is None:
        return PolicyLoad(DEFAULT_POLICY, path, None, "", False)
    try:
        raw = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as e:
        return PolicyLoad(CLOSED_POLICY, path, f"JSON 형식 오류: {e}"[:300], "", True)
    try:
        return PolicyLoad(parse_policy(raw), path, None, "", True)
    except PolicyFormatError as e:
        return PolicyLoad(CLOSED_POLICY, path, e.message, e.path, True)


# ---------------------------------------------------------------- 비용 추정

@dataclass(frozen=True, slots=True)
class Cost:
    jobs: int
    job_s: float | None = None             # 잡 한 개 예상 시간(열린 프로젝트 같은 프로필 기록 중앙값)
    est_wall_s: float | None = None        # ceil(jobs / max_parallel_jobs) × job_s
    basis: str = "no_history"              # history | no_history

    def as_dict(self) -> dict[str, Any]:
        """감사 끝 줄·승인 요청의 `cost`."""
        return {"jobs": int(self.jobs), "est_wall_s": self.est_wall_s}

    def estimate(self) -> dict[str, Any]:
        """도구 결과의 `estimate`."""
        return {"jobs": int(self.jobs), "job_s": self.job_s, "est_wall_s": self.est_wall_s, "basis": self.basis}


def plan_jobs(plan: Any, profile: ExecutionProfile, lsdyna_verify: bool = True) -> int:
    """`run_submit`(recipe) 잡 수: Σ fit Stage `max_evaluations × 케이스 수` + Σ validate·compare·model Stage 케이스 수
    + (`lsdyna_verify`이고 GPU 프로필이면) fit Stage 케이스 수. `model_only` 계획은 0(§9.8.3)."""
    if getattr(plan, "mode", "recipe") == "model_only":
        return 0
    jobs = 0
    fit_cases = 0
    for st in getattr(plan, "stages", ()):
        n = len(getattr(st, "cases", ()))
        if st.kind == "fit":
            jobs += int(st.max_evaluations) * n
            fit_cases += n
        elif st.kind in ("validate", "compare", "model"):
            jobs += n
    if lsdyna_verify and profile.solver_mode == "gpu":
        jobs += fit_cases
    return jobs


def stage_evaluations(plan: Any) -> tuple[int, ...]:
    """fit Stage마다 `max_evaluations`(Stage당 평가 수 검사)."""
    return tuple(int(st.max_evaluations) for st in getattr(plan, "stages", ()) if st.kind == "fit")


def _parse_utc(ts: str) -> datetime:
    s = ts[:-1] if ts.endswith("Z") else ts
    dt = datetime.fromisoformat(s)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def add_seconds(now_utc: str, seconds: float) -> str:
    return _iso(_parse_utc(now_utc) + timedelta(seconds=float(seconds)))


def utc_before(a: str, b: str) -> bool:
    """a < b (UTC 문자열). 못 읽으면 ValueError."""
    return _parse_utc(a) < _parse_utc(b)


def job_seconds(runs: Any, files: Any, profile_id: str, limit: int = JOB_SAMPLE_RUNS) -> float | None:
    """열린 프로젝트의 같은 실행 프로필 최근 종료 실행 `limit`개에서 잡 시간(같은 `job_id`의 `JOB_STARTED`→
    `JOB_FINISHED`) 중앙값. 표본이 없으면 None. 실행 프로필은 `runs/<id>/snapshot/execution_profile.json`의
    `profile_id`. `runs`는 `list_runs()`·`events(run_id, after_seq)`(RunService·RunStore), `files`는 프로젝트 ProjectFiles."""
    picked: list[str] = []
    try:
        summaries = list(runs.list_runs())
    except MatfitError:
        return None
    for s in reversed(summaries):
        if len(picked) >= limit:
            break
        if str(getattr(s, "status", "")) not in {str(t) for t in TERMINAL}:
            continue
        rel = f"runs/{s.run_id}/snapshot/execution_profile.json"
        try:
            prof = files.read_json(rel) if files is not None and files.exists(rel) else None
        except (MatfitError, ValueError, OSError):
            prof = None
        if isinstance(prof, Mapping) and prof.get("profile_id") == profile_id:
            picked.append(s.run_id)
    durations: list[float] = []
    for run_id in picked:
        starts: dict[str, datetime] = {}
        after = 0
        while True:
            try:
                page = list(runs.events(run_id, after))
            except MatfitError:
                break
            if not page:
                break
            for ev in page:
                after = max(after, int(ev.seq))
                if not ev.job_id:
                    continue
                try:
                    t = _parse_utc(ev.time_utc)
                except ValueError:
                    continue
                if ev.message_code == MessageCode.JOB_STARTED:
                    starts[ev.job_id] = t
                elif ev.message_code == MessageCode.JOB_FINISHED and ev.job_id in starts:
                    durations.append(max((t - starts.pop(ev.job_id)).total_seconds(), 0.0))
    return float(statistics.median(durations)) if durations else None


def estimate(jobs: int, profile: ExecutionProfile, job_s: float | None) -> Cost:
    """예상 벽시계 = ceil(jobs / max_parallel_jobs) × job_s(표본이 없으면 None, basis no_history)."""
    if job_s is None:
        return Cost(int(jobs), None, None, "no_history")
    waves = math.ceil(int(jobs) / max(int(profile.max_parallel_jobs), 1))
    return Cost(int(jobs), round(float(job_s), 3), round(waves * float(job_s), 3), "history")


# ---------------------------------------------------------------- 예산 장부

def stamp_id(prefix: str, now_utc: str) -> str:
    """`<prefix>-<yyyymmddThhmmss>Z-<6 hex>`(실행 ID와 같은 모양)."""
    digits = now_utc[:19].replace("-", "").replace(":", "")
    return f"{prefix}-{digits}Z-{uuid.uuid4().hex[:6]}"


def charge_record(*, charge_id: str, time_utc: str, session_id: str, client: str, tool: str, project_root: str,
                  run_id: str | None, profile: ExecutionProfile, jobs: int, approval_id: str | None) -> dict[str, Any]:
    return {"v": LEDGER_VERSION, "kind": "charge", "charge_id": charge_id, "time_utc": time_utc,
            "day_utc": time_utc[:10], "session_id": session_id, "client": client, "tool": tool,
            "project_root": project_root, "run_id": run_id, "profile_id": profile.profile_id,
            "solver_ref": profile.solver_ref, "executor": profile.executor, "jobs": int(jobs),
            "approval_id": approval_id}


def bind_record(charge_id: str, time_utc: str, run_id: str) -> dict[str, Any]:
    return {"v": LEDGER_VERSION, "kind": "bind", "charge_id": charge_id, "time_utc": time_utc, "run_id": run_id}


def release_record(charge_id: str, time_utc: str, reason: str) -> dict[str, Any]:
    return {"v": LEDGER_VERSION, "kind": "release", "charge_id": charge_id, "time_utc": time_utc,
            "reason": reason[:300]}


def ledger_line(record: Mapping[str, Any]) -> str:
    return json.dumps(dict(record), sort_keys=True, ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True, slots=True)
class LedgerTotals:
    session_jobs: int = 0
    daily_jobs: int = 0
    runs: tuple[tuple[str, str], ...] = ()     # (project_root, run_id): 최근 7일 에이전트 실행, 최신 charge 순
    bad_lines: int = 0
    charges: int = 0


def _str(v: object) -> str | None:
    return v if isinstance(v, str) and v else None


def ledger_totals(text: str, session_id: str, now_utc: str) -> LedgerTotals:
    """장부 글 → 합계(§9.8.5). 세션 = 그 세션 charge `jobs` 합 − release된 charge, 하루 = `day_utc`가 오늘(UTC)인 것(모든
    세션). 실행 목록 = `bind.run_id`와 `run_resume` charge의 `run_id`(최근 7일, release 제외, `(project_root, run_id)` 중복
    제거, 최신 charge 시각 순). 못 읽는 줄(JSON 아님·모르는 kind·칸 없음)은 건너뛰고 센다."""
    charges: dict[str, dict[str, Any]] = {}
    binds: dict[str, str] = {}
    released: set[str] = set()
    bad = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            bad += 1
            continue
        kind = rec.get("kind") if isinstance(rec, dict) else None
        cid = _str(rec.get("charge_id")) if isinstance(rec, dict) else None
        if cid is None or kind not in ("charge", "bind", "release"):
            bad += 1
            continue
        if kind == "charge":
            jobs = rec.get("jobs")
            if (isinstance(jobs, bool) or not isinstance(jobs, int) or jobs < 0 or _str(rec.get("time_utc")) is None
                    or _str(rec.get("session_id")) is None):
                bad += 1
                continue
            charges[cid] = rec
        elif kind == "bind":
            rid = _str(rec.get("run_id"))
            if rid is None:
                bad += 1
                continue
            binds[cid] = rid
        else:
            released.add(cid)
    today = now_utc[:10]
    try:
        since = _parse_utc(now_utc) - timedelta(days=LEDGER_WINDOW_DAYS)
    except ValueError:
        since = None
    session = daily = 0
    stamped: list[tuple[datetime, str, str]] = []
    for cid, rec in charges.items():
        if cid in released:
            continue
        jobs = int(rec["jobs"])
        if rec.get("session_id") == session_id:
            session += jobs
        if str(rec.get("day_utc") or str(rec["time_utc"])[:10]) == today:
            daily += jobs
        rid = binds.get(cid) or _str(rec.get("run_id"))
        root = _str(rec.get("project_root"))
        if rid is None or root is None:
            continue
        try:
            t = _parse_utc(str(rec["time_utc"]))
        except ValueError:
            continue
        if since is not None and t < since:
            continue
        stamped.append((t, root, rid))
    stamped.sort(key=lambda x: x[0], reverse=True)
    seen: set[tuple[str, str]] = set()
    runs: list[tuple[str, str]] = []
    for _, root, rid in stamped:
        key = (_key(root), rid)
        if key not in seen:
            seen.add(key)
            runs.append((root, rid))
    return LedgerTotals(session, daily, tuple(runs), bad, len(charges))


def read_ledger(files: Any) -> str:
    """사용자 설정 폴더 ProjectFiles에서 장부 글(없으면 "")."""
    if files is None or not files.exists(LEDGER_REL):
        return ""
    return files.read_bytes(LEDGER_REL).decode("utf-8", errors="replace")


# ---------------------------------------------------------------- 판정(§9.8.4 1~3단계)

@dataclass(frozen=True, slots=True)
class Reason:
    code: str
    limit: Any = None
    used: Any = None
    requested: Any = None

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "limit": self.limit, "used": self.used, "requested": self.requested}


@dataclass(frozen=True, slots=True)
class RunRef:
    project_root: str
    run_id: str
    status: str | None


@dataclass(frozen=True, slots=True)
class Verdict:
    verdict: str                                  # allowed | needs_approval | denied
    reasons: tuple[Reason, ...] = ()
    error: MatfitError | None = None              # denied일 때(POLICY_INVALID·CONCURRENT_RUNS)
    executor: str = ""

    def summary(self) -> dict[str, Any]:
        """감사 끝 줄·도구 결과의 `policy`."""
        codes = [r.code for r in self.reasons]
        if self.error is not None:
            codes = [dict(self.error.detail).get("reason", str(self.error.code))]
        return {"verdict": self.verdict, "reasons": codes}


def unfinished_runs(refs: Sequence[RunRef], exclude: tuple[str, str] | None = None) -> list[RunRef]:
    ex = None if exclude is None else (_key(exclude[0]), exclude[1])
    return [r for r in refs if r.status in UNFINISHED and (ex is None or (_key(r.project_root), r.run_id) != ex)]


def fail_stop(policy: AgentPolicy, refs: Sequence[RunRef]) -> bool:
    """최근 에이전트 실행(상태를 읽을 수 있는 것, 최신 순) `fail_stop_runs`개가 모두 failed."""
    n = policy.fail_stop_runs
    if n <= 0:
        return False
    known = [r.status for r in refs if r.status is not None][:n]
    return len(known) == n and all(s == FAILED for s in known)


def evaluate(load: PolicyLoad, profile: ExecutionProfile, cost: Cost, stage_evals: Sequence[int],
             totals: LedgerTotals, refs: Sequence[RunRef], *, exclude: tuple[str, str] | None = None,
             profile_only: bool = False) -> Verdict:
    """§9.8.4 1~3단계: 정책 유효 → 동시 실행(에이전트 실행, 모든 프로젝트; `exclude` = 재개 대상 자신) → 사유 모으기.
    `profile_only`(model_only 제출)면 3단계는 허용 프로필만 본다."""
    if not load.ok:
        return Verdict("denied", (), load.denied())
    policy = load.policy
    running = unfinished_runs(refs, exclude)
    if len(running) >= policy.max_concurrent_runs:
        rows = [{"project_root": r.project_root, "run_id": r.run_id, "status": r.status} for r in running[:10]]
        err = MatfitError(ErrorCode.POLICY_DENIED,
                          f"끝나지 않은 에이전트 실행이 {len(running)}개라 동시 실행 한도({policy.max_concurrent_runs})에 "
                          "닿았다 — 끝나기를 기다리세요(run_wait)", retryable=True,
                          detail=(("reason", "CONCURRENT_RUNS"), ("limit", str(policy.max_concurrent_runs)),
                                  ("runs", rows)))
        return Verdict("denied", (Reason("CONCURRENT_RUNS", policy.max_concurrent_runs, len(running), 1),), err)
    reasons: list[Reason] = []
    limits = policy.limits_for(profile)
    if limits is None:
        reasons.append(Reason("PROFILE_NOT_ALLOWED", None, None, profile.profile_id))
    if not profile_only:
        if limits is not None:
            lim = limits.stage_max_evaluations
            if lim is not None and stage_evals and max(stage_evals) > lim:
                reasons.append(Reason("STAGE_EVALUATIONS", lim, None, max(stage_evals)))
            lim = limits.session_max_jobs
            if lim is not None and totals.session_jobs + cost.jobs > lim:
                reasons.append(Reason("SESSION_JOBS", lim, totals.session_jobs, cost.jobs))
            lim = limits.daily_max_jobs
            if lim is not None and totals.daily_jobs + cost.jobs > lim:
                reasons.append(Reason("DAILY_JOBS", lim, totals.daily_jobs, cost.jobs))
            lim = limits.run_max_wall_s
            if lim is not None and cost.est_wall_s is not None and cost.est_wall_s > lim:
                reasons.append(Reason("WALL_CLOCK", lim, None, cost.est_wall_s))
        if fail_stop(policy, refs):
            reasons.append(Reason("FAIL_STOP", policy.fail_stop_runs, policy.fail_stop_runs, None))
    return Verdict("needs_approval" if reasons else "allowed", tuple(reasons), None, profile.executor)


# ---------------------------------------------------------------- 허용 폴더(§9.8.6·§9.8.7)

_normcase = os.path.normcase      # 대소문자 규칙(Windows만 접는다). 시험이 바꿔 끼워 두 규칙을 확인한다


def path_key(path: str | os.PathLike[str]) -> str:
    """같은 폴더 비교용 키: 절대·정규화 경로 + `os.path.normcase`. 대소문자는 Windows(대소문자를 가리지 않는 파일
    시스템)에서만 접고 POSIX에서는 구별한다(검증 뒤 수정 2026-12-18: `/x/Data`를 허용해도 `/x/data`는 다른 폴더).
    `agent.workspace.path_key`·승인 `project_key`가 이 함수다."""
    return _normcase(os.path.normpath(os.path.abspath(os.fspath(path))))


_key = path_key


def _resolved(path: str | os.PathLike[str]) -> Path | None:
    try:
        return Path(path).resolve()
    except (OSError, RuntimeError, ValueError):
        return None


def _within(child: Path, parent: Path) -> bool:
    c, p = _key(child), _key(parent)
    return c == p or c.startswith(p.rstrip(os.sep) + os.sep)


def _input_denied(path: str, why: str) -> MatfitError:
    return MatfitError(ErrorCode.POLICY_DENIED, f"읽을 수 없는 입력 경로({why}): {path}",
                       detail=(("reason", "INPUT_DIR"), ("path", path)),
                       issues=(Issue(ErrorCode.POLICY_DENIED, "path", why),))


def input_roots(project_root: str | os.PathLike[str] | None, load: PolicyLoad) -> tuple[Path, ...]:
    """읽기 허용 폴더: 열린 프로젝트 폴더 ∪ 정책 `input_dirs`(정책 오류면 프로젝트 폴더만)."""
    roots: list[Path] = []
    for p in ([project_root] if project_root is not None else []) + list(load.policy.input_dirs if load.ok else ()):
        r = _resolved(p)
        if r is not None:
            roots.append(r)
    return tuple(roots)


def check_input_path(raw: str, project_root: str | os.PathLike[str] | None, load: PolicyLoad) -> Path:
    """외부 입력 파일 경로 검사(§9.8.6): resolve(심볼릭 링크로 빠져나가기 금지) 뒤 열린 프로젝트 폴더(`.runtime`·`runs`·
    `agent`·`.gemini` 제외) 또는 정책 `input_dirs` 안, 확장자 .csv·.txt·.dat·.tsv, ≤ 50 MB. 아니면 POLICY_DENIED
    `INPUT_DIR`. 허용 폴더 안인데 파일이 없으면 NOT_FOUND."""
    text = str(raw)
    if not text.strip() or "\x00" in text or not Path(text).is_absolute():
        raise _input_denied(text, "절대 경로가 아님")
    real = _resolved(text)
    if real is None:
        raise _input_denied(text, "경로를 해석할 수 없음")
    proj = _resolved(project_root) if project_root is not None else None
    ok = False
    if proj is not None and _within(real, proj):
        rel = real.parts[len(proj.parts):] if _key(real) != _key(proj) else ()
        # 제외 폴더는 거부 목록이라 대소문자를 늘 접는다(닫힌 쪽 — 대소문자를 가리지 않는 파일 시스템의 `RUNS/`도 막는다)
        ok = not rel or rel[0].casefold() not in {x.casefold() for x in INPUT_EXCLUDED}
    if not ok:
        ok = any(_within(real, d) for d in input_roots(None, load))
    if not ok:
        raise _input_denied(text, "열린 프로젝트 폴더·허용 기준 input_dirs 밖")
    try:
        if not real.is_file():
            raise MatfitError(ErrorCode.NOT_FOUND, f"파일 없음: {text}",
                              issues=(Issue(ErrorCode.NOT_FOUND, "path", "파일 없음"),))
        size = real.stat().st_size
    except OSError as e:
        raise MatfitError(ErrorCode.NOT_FOUND, f"파일을 읽을 수 없음: {text}: {e}"[:300]) from e
    if real.suffix.lower() not in INPUT_EXTS:
        raise _input_denied(text, f"확장자 {real.suffix or '(없음)'} — {', '.join(INPUT_EXTS)}만")
    if size > INPUT_MAX_BYTES:
        raise _input_denied(text, f"파일이 {INPUT_MAX_BYTES // (1024 * 1024)} MB를 넘음")
    return real


@dataclass(frozen=True, slots=True)
class ParentCheck:
    ok: bool
    allowed: tuple[str, ...]            # 허용 부모 폴더(resolve, 중복 제거, 정책 먼저)
    inside_project: bool = False        # 부모나 그 조상에 project.json이 있다


def _in_project(path: Path) -> bool:
    for p in (path, *path.parents):
        try:
            if (p / "project.json").is_file():
                return True
        except OSError:
            continue
    return False


def project_parents(load: PolicyLoad, recent: Iterable[str], pinned: Iterable[str]) -> tuple[str, ...]:
    """새 프로젝트 부모 폴더 허용 목록(§9.8.7): 정책 `project_dirs`(정책 오류면 빈 것) ∪ GUI 최근·고정 프로젝트 중 지금
    있는 프로젝트 폴더(`project.json`)의 부모. resolve 뒤 중복 제거(`path_key` — 대소문자는 Windows에서만 무시)."""
    out: list[str] = []
    seen: set[str] = set()

    def add(p: Path | None) -> None:
        if p is None:
            return
        k = _key(p)
        if k not in seen:
            seen.add(k)
            out.append(str(p))
    for d in (load.policy.project_dirs if load.ok else ()):
        add(_resolved(d))
    for proj in (*recent, *pinned):
        r = _resolved(proj)
        try:
            if r is not None and (r / "project.json").is_file():
                add(r.parent)
        except OSError:
            continue
    return tuple(out)


def check_project_parent(parent: str, load: PolicyLoad, recent: Iterable[str], pinned: Iterable[str]) -> ParentCheck:
    """`parent`(resolve)가 허용 부모 폴더 중 하나와 **같은가**(하위 폴더 안 됨), 부모나 조상에 project.json이 있으면 거부."""
    allowed = project_parents(load, recent, pinned)
    real = _resolved(parent)
    if real is None:
        return ParentCheck(False, allowed)
    if _in_project(real):
        return ParentCheck(False, allowed, True)
    return ParentCheck(_key(real) in {_key(a) for a in allowed}, allowed)


@dataclass
class BudgetStatus:
    """`server_info.budget`(§9.8 끝)에 쓰는 요약."""
    policy_path: str = ""
    ledger_path: str = ""
    approvals_dir: str = ""
    error: str | None = None
    solvers: list[str] = field(default_factory=list)
    profiles: list[str] = field(default_factory=list)
    input_dirs_n: int = 0
    project_dirs: list[str] = field(default_factory=list)
    max_concurrent_runs: int = 0
    running_agent_runs: int = 0
    unknown_runs: int = 0
    session_jobs: int = 0
    daily_jobs: int = 0
    fail_stop: bool = False
    ledger_bad_lines: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in (
            "policy_path", "ledger_path", "approvals_dir", "error", "solvers", "profiles", "input_dirs_n",
            "project_dirs", "max_concurrent_runs", "running_agent_runs", "unknown_runs", "session_jobs",
            "daily_jobs", "fail_stop", "ledger_bad_lines")}
