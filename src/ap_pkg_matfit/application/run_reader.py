"""실행 결과 판독·요약(단계 20 §5·§6): `ProjectFiles` 포트와 `RunStore`로 실행 폴더·이벤트를 읽어
`domain/digest`로 요약(JSON으로 바로 내보낼 수 있는 dict)을 만든다. 쓰기는 하지 않는다.

판독 규칙(후보·진행 중 단계 현황·탐색 상자·해석 곡선 선택·표시 정렬)은 화면(`ui/run_data.py`)과 같은
`domain/run_view.py`를 쓴다. 숫자는 유효숫자로 반올림하고(`digest.sig`), 목록은 정렬·고정 순서라 같은 실행 파일이면
같은 출력이다.

단계 20 A2(§9.7.2): 제출 때 동결한 `snapshot/nondefault.json`(`application/nondefault.read_nondefault`)의 `NONDEFAULT_*`
플래그를 `stage_digest`(그 Stage 플래그)·`run_digest`(실행 `flags` + Stage 행 플래그)에 더한다(`digest.merge_flags`).
파일이 없는 예전 실행은 더하지 않는다. `case_curves`는 결과 내보내기(`result_export`)용 관측·최선 후보 곡선(전체 점).

단계 38: '맞출 목표'가 있는 시험(3점·4점굽힘)의 피팅 단계 요약에는 `goal`, 끝난 실행이면 실행 뒤 제안 `goal_advice`, '기울기와 강도'면
층별 `strength`를 더한다. 계산은 `attach_goals`로 붙인 서비스가 한다. 다른 시험의 요약에는 이 칸들이 없다.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Callable, Iterator, Mapping, Sequence

import numpy as np

from ap_pkg_matfit.domain import digest as D
from ap_pkg_matfit.domain.bend_strength import MEANING_KO, SURFACE_NOTE, CaseStrength
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.fit_goals import FULL, FitGoal, goal_of
from ap_pkg_matfit.domain.labels import filtered_name
from ap_pkg_matfit.domain.run_view import (
    BASIS_UNKNOWN, Observation, StageLive, align_for_display, best_of, box_of, candidate_index, curve_from_result,
    doe_sample, last_box, last_optimizer_state, plan_stage, stage_live_from,
)
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS

from . import estimate_check
from ._snapshot import run_dir, run_mode
from .events import TERMINAL, MessageCode, RunEvent, RunStatus
from .nondefault import read_nondefault
from .ports import JobRecord, ProjectFiles, RunStore, RunSummary
from .project_service import load_observation
from .speed_scope import SINGLE_SPEED, speed_scope

if TYPE_CHECKING:
    from ap_pkg_matfit.domain.bend_strength import StageStrength

    from .goal_advisor import PickedCandidate, RunAdvice

__all__ = ["CaseCurve", "DoeData", "RunReader", "RESULT_MODES_REJECTED", "STAGE_STATUSES"]

EVENT_PAGE = 1000                                   # RunStore.events 한 번에 읽는 수(끝까지 넘겨 읽는다)
RESULT_MODES_REJECTED = ("model_only", "verify")    # result_* 요약 대상이 아닌 실행 종류(INVALID_STATE)
STAGE_STATUSES = ("completed", "running", "no_valid_candidate", "cancelled", "failed", "not_started")
MAX_GATE_REASONS = 8
MAX_RANK_SETS = 8
MAX_FAILED_JOBS = 20
MAX_COMPARE_CASES = 12
MAX_DIAG_REASONS = 20
DETAIL_JOB = 160
DETAIL_SHIFT = 200
DETAIL_GOAL = 300
DETAIL_NOTE = 200
_READ_ERRORS = (MatfitError, OSError, ValueError, KeyError, TypeError)       # 덧붙이는 칸: 못 읽으면 그 칸만 빠진다
_log = logging.getLogger(__name__)
_ACTIVE = (RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.WAITING_LICENSE, RunStatus.INTERRUPTED,
           RunStatus.AWAITING_LOCK)


def _invalid_ref(code: ErrorCode, path: str, message: str) -> MatfitError:
    return MatfitError(code, message, issues=(Issue(code, path, message),))


@dataclass(frozen=True)
class _Curve:
    x: np.ndarray
    y: np.ndarray
    x_kind: str
    x_unit: str
    y_unit: str


def _until(curve: _Curve | None, x_max: object) -> _Curve | None:
    """`x_max`까지의 곡선. 값이 없거나 남는 점이 2개보다 적으면 그대로."""
    if curve is None or not isinstance(x_max, (int, float)):
        return curve
    keep = curve.x <= float(x_max) + 1e-9 * abs(float(x_max))
    return curve if int(keep.sum()) < 2 else replace(curve, x=curve.x[keep], y=curve.y[keep])


@dataclass(frozen=True, eq=False)
class CaseCurve:
    """결과 내보내기 곡선(Stage 하나 × 케이스 하나): 관측 대표 곡선(target)과 최선 후보 해석 곡선(목적함수와 같은 시작점
    정렬). 없으면 None. 숫자는 그대로(반올림 없음)."""
    stage_id: str
    case_id: str
    candidate_id: str | None
    x_kind: str
    x_unit: str
    y_unit: str
    obs: tuple[np.ndarray, np.ndarray] | None
    sim: tuple[np.ndarray, np.ndarray] | None


def _goal(stage: Mapping[str, Any]) -> tuple[bool, FitGoal | None]:
    """(맞출 목표가 있는 시험의 피팅 단계인가, 지금 목표). 직접 고친 계획의 목표는 None."""
    kind = TEST_KINDS.match(str(stage.get("test_id")))
    if kind is None or not kind.goals or str(stage.get("kind", "fit")) != "fit":
        return False, None
    objective, gate = (stage.get(k) if isinstance(stage.get(k), Mapping) else {} for k in ("objective", "gate"))
    return True, goal_of(kind.goals, str(objective.get("objective_id")), str(gate.get("profile_id")))  # type: ignore[union-attr]


def _picked_json(p: PickedCandidate | None) -> dict[str, Any] | None:
    return None if p is None else {"candidate": p.candidate_id, "stiffness_err_pct": D.sig4(p.error_pct)}


def _strength_json(c: CaseStrength) -> dict[str, Any]:
    """케이스 하나의 층별 강도. 응력은 반복 시험의 평균과 표준편차 [MPa], 압축인 층은 값이 없다. 계산하지 않았으면 까닭만 있다."""
    if not c.layers:
        return {"case": c.case_id, "reason": D.clip_text(c.reason, DETAIL_NOTE)}
    forces = np.array([ld.force_n for ld in c.loads])
    failed = c.layer(c.chosen)
    return {"case": c.case_id,
            "load_n": {"n": len(forces), "mean": D.sig4(forces.mean()), "std": D.sig4(forces.std(ddof=1)) if len(forces) > 1 else None},
            "layers": [{"layer": la.title, "material": la.material, "stress_mpa": D.sig4(la.mean), "std_mpa": D.sig4(la.std),
                        "meaning": MEANING_KO.get(la.meaning, la.meaning),
                        **({"reference_mpa": [D.sig4(v) for v in la.reference]} if la.reference is not None else {})} for la in c.layers],
            "failed_layer": None if failed is None else failed.title,
            **({"notes": [D.clip_text(n, DETAIL_NOTE) for n in c.notes]} if c.notes else {})}


@dataclass(frozen=True)
class DoeData:
    """식별성 표본(첫 DOE, `run_view.doe_sample`)의 판독 결과(단계 22 K3 §7.6). A1 식별성(`digest.sample_identifiability`)과
    같은 표본: 표본 구간 안 후보 중 loss가 유한하고 모든 탐색 키 값이 유한한 것. `points`·`evaluations`·`candidate_ids`는
    같은 순서(후보 ID 순), `evaluations` = 후보마다 케이스 평가 원본(JSON dict).
    `box` = 표본을 뽑은 상자, `log_keys` = 그 상자를 로그 좌표로 나눈 키, `sample_basis` = lhs_all·initial_doe·unknown.
    더한 칸: `complete` = 표본 구간의 후보가 모두 평가됨(Stage가 끝났거나 표본 구간 뒤 후보가 나옴),
    `search_box` = 최적화기의 마지막 탐색 상자(`run_view.last_box`, 적응형 탐색만 — 물리 타당성 판정 상자)."""
    keys: tuple[str, ...]
    log_keys: frozenset[str]
    box: Mapping[str, tuple[float, float]]
    sample_basis: str
    points: tuple[Mapping[str, float], ...]
    evaluations: tuple[tuple[Mapping[str, Any], ...], ...]
    candidate_ids: tuple[str, ...] = ()
    complete: bool = False
    search_box: Mapping[str, tuple[float, float]] = field(default_factory=dict)

    @property
    def n(self) -> int:
        return len(self.points)


@dataclass
class _Events:
    """한 실행의 이벤트에서 뽑은 사실(Stage별 잡 실패 수·마지막 탐색 범위 기록, Lock 확정 대기 Stage)."""
    failures: dict[str, dict[str, int]] = field(default_factory=dict)       # stage → 분류 코드 → 수
    samples: dict[str, tuple[str, str]] = field(default_factory=dict)       # 분류 코드 → (최신 잡, detail)
    totals: dict[str, int] = field(default_factory=dict)                    # 분류 코드 → 수(실행 전체)
    last_shift: dict[str, str] = field(default_factory=dict)                # stage → 마지막 SEARCH_SHIFTED detail
    awaiting: list[str] = field(default_factory=list)                       # Lock 확정 대기 Stage(이벤트 순)


@dataclass
class _Stage:
    """한 Stage 요약 재료(파일 판독 결과)."""
    stage: Mapping[str, Any]
    sid: str
    kind: str
    status: str
    result: Mapping[str, Any] | None
    gate: Mapping[str, Any] | None
    rank: Mapping[str, Any] | None
    live: StageLive
    best_id: str | None
    best_loss: float | None
    best_params: dict[str, float]
    best_evals: dict[str, Mapping[str, Any]]
    plan_bounds: dict[str, tuple[float, float]]
    bounds: dict[str, tuple[float, float]]
    used: int
    budget: int


class _Checkpoints:
    """실행 체크포인트를 최신 것부터 필요한 만큼만 읽는다(`checkpoints/<seq:06d>.json`, RunStore의 마지막 포인터부터
    번호를 내려가며). 읽은 것은 한 요약 호출 안에서 다시 쓴다."""

    def __init__(self, reader: "RunReader", run_id: str, last_seq: int) -> None:
        self._reader = reader
        self._run_id = run_id
        self._last = last_seq
        self._cache: dict[int, Any] = {}

    def __iter__(self) -> Iterator[Any]:
        for seq in range(self._last, 0, -1):
            if seq not in self._cache:
                self._cache[seq] = self._reader.read_json(f"{run_dir(self._run_id)}/checkpoints/{seq:06d}.json")
            yield self._cache[seq]


class RunReader:
    def __init__(self, files: ProjectFiles, store: RunStore, thresholds: D.DigestThresholds | None = None) -> None:
        self._files = files
        self._store = store
        self.thresholds = thresholds or D.DigestThresholds()
        self._goal_after: Callable[[str, str], RunAdvice | None] | None = None
        self._strength: Callable[[str], Sequence[StageStrength]] | None = None

    def attach_goals(self, after: Callable[[str, str], RunAdvice | None],
                     strength: Callable[[str], Sequence[StageStrength]]) -> None:
        """굽힘 단계 요약에 더할 계산: 실행 뒤 제안(`GoalAdvisor.after`)과 층별 강도(`BendStrengthService.read`)."""
        self._goal_after, self._strength = after, strength

    # -------------------------------------------------------------- 공통 판독

    def read_json(self, rel: str) -> Any:
        """프로젝트 상대 JSON. 없거나 읽지 못하면 None(표시용 판독 규칙)."""
        try:
            return self._files.read_json(rel) if self._files.exists(rel) else None
        except (MatfitError, ValueError, OSError):
            return None

    def summary(self, run_id: str) -> RunSummary:
        """실행 요약. 없으면 NOT_FOUND(issue path run_id)."""
        try:
            return self._store.summary(run_id)
        except MatfitError as e:
            if e.code == ErrorCode.NOT_FOUND:
                raise _invalid_ref(ErrorCode.NOT_FOUND, "run_id", e.message) from e
            raise

    def mode(self, run_id: str) -> str:
        return run_mode(self._files, run_id)

    def plan(self, run_id: str) -> dict[str, Any]:
        """동결 계획 원본(`snapshot/plan.json`의 plan, 표시용 판독). 못 읽으면 빈 dict."""
        d = self.read_json(f"{run_dir(run_id)}/snapshot/plan.json")
        p = d.get("plan") if isinstance(d, dict) else None
        return p if isinstance(p, dict) else {}

    def events(self, run_id: str, after_seq: int = 0) -> list[RunEvent]:
        """`after_seq` 뒤 이벤트 전부(RunStore 한 번 상한을 넘으면 이어 읽는다)."""
        out: list[RunEvent] = []
        after = int(after_seq)
        while True:
            batch = self._store.events(run_id, after, EVENT_PAGE)
            out.extend(batch)
            if len(batch) < EVENT_PAGE:
                return out
            after = batch[-1].seq

    def _jobs(self, run_id: str) -> tuple[dict[str, JobRecord], int]:
        st = self._store.load(run_id)
        last = st.last_checkpoint.seq if st.last_checkpoint is not None else 0
        return {j.job_id: j for j in st.jobs}, last

    def _event_facts(self, events: Sequence[RunEvent]) -> _Events:
        f = _Events()
        for e in events:
            code = str(e.message_code)
            if code == MessageCode.JOB_FAILED:
                fc = D.job_failure_code(e.detail)
                if e.stage_id:
                    per = f.failures.setdefault(e.stage_id, {})
                    per[fc] = per.get(fc, 0) + 1
                f.totals[fc] = f.totals.get(fc, 0) + 1
                f.samples[fc] = (str(e.job_id or ""), str(e.detail))
            elif code == MessageCode.SEARCH_SHIFTED and e.stage_id:
                f.last_shift[e.stage_id] = str(e.detail)
            elif code == MessageCode.LOCK_AWAITING and e.stage_id and e.stage_id not in f.awaiting:
                f.awaiting.append(e.stage_id)
            elif code == MessageCode.LOCK_CONFIRMED and e.stage_id in f.awaiting:
                f.awaiting.remove(e.stage_id)  # type: ignore[arg-type]
            elif code in (MessageCode.RUN_FINISHED, MessageCode.RUN_CANCELLED, MessageCode.RUN_INTERRUPTED):
                f.awaiting.clear()
        return f

    def _result_run(self, run_id: str) -> tuple[RunSummary, str]:
        """result_* 대상 실행: 없으면 NOT_FOUND, 모델 생성·가상검증 실행이면 INVALID_STATE."""
        s = self.summary(run_id)
        mode = self.mode(run_id)
        if mode in RESULT_MODES_REJECTED:
            raise _invalid_ref(ErrorCode.INVALID_STATE, "run_id",
                               f"{mode} 실행에는 단계 결과 요약이 없다(최적화 실행만): {run_id}")
        return s, mode

    @staticmethod
    def _stage_of(plan: Mapping[str, Any], stage_id: str, path: str = "stage_id") -> dict[str, Any]:
        st = plan_stage(plan, stage_id)
        if st is None:
            ids = ", ".join(str(s.get("stage_id")) for s in plan.get("stages") or []) or "-"
            raise _invalid_ref(ErrorCode.NOT_FOUND, path, f"단계 없음: {stage_id} (있는 단계: {ids})")
        return st

    # -------------------------------------------------------------- 목록·상태

    def fit_results(self, test_id: str) -> list[tuple[str, dict[str, Any]]]:
        """이 시험의 피팅 결과 파일이 있는 (실행 ID, 동결 계획의 단계), 실행을 만든 차례. 결과 확정 대기처럼 끝나지 않은 실행도 센다. 이전
        실행에서 가져온 단계는 그 실행의 결과라 뺀다."""
        out = []
        for s in self._store.list_runs():
            plan = self.plan(s.run_id)
            carried = {c[0] for c in (plan.get("continuation") or {}).get("carried") or () if isinstance(c, (list, tuple)) and c}
            out += [(s.run_id, st) for st in plan.get("stages") or () if isinstance(st, dict)
                    and st.get("kind") == "fit" and st.get("test_id") == test_id and st.get("stage_id") not in carried
                    and self.read_json(f"{run_dir(s.run_id)}/{st.get('result_dir')}/stage_result.json") is not None]
        return out

    def result_utc(self, run_id: str, stage_id: str) -> str:
        """그 단계의 결과가 나온(합격 판정을 한) 시각. 기록이 없으면 실행을 마지막으로 고친 시각."""
        return next((e.time_utc for e in reversed(self.events(run_id)) if e.message_code == MessageCode.GATE_DECIDED
                     and e.stage_id == stage_id), "") or self.summary(run_id).updated_utc

    def run_list(self, limit: int = 10) -> list[dict[str, Any]]:
        """실행 목록(최신순, 최대 limit개)."""
        rows = list(self._store.list_runs())[::-1][: max(int(limit), 0)]
        return [{"run_id": s.run_id, "status": str(s.status), "mode": self.mode(s.run_id),
                 "approval_state": s.approval_state, "stage_id": s.stage_id, "done": s.done_count,
                 "planned": s.planned_count, "updated_utc": s.updated_utc} for s in rows]

    def run_status(self, run_id: str) -> dict[str, Any]:
        """RunSummary 필드 + 실행 종류 + 동결 계획 Stage 행(index 순)."""
        s = self.summary(run_id)
        stages = [{"stage_id": st.get("stage_id"), "wave": st.get("wave", st.get("index")),
                   "test": st.get("test_id"), "kind": st.get("kind"),
                   "lock_confirmation": st.get("lock_confirmation", "auto"),
                   "max_evaluations": st.get("max_evaluations")}
                  for st in self.plan(run_id).get("stages") or [] if isinstance(st, Mapping)]
        return {"run_id": s.run_id, "status": str(s.status), "mode": self.mode(run_id),
                "approval_state": s.approval_state, "stage_id": s.stage_id, "done_count": s.done_count,
                "planned_count": s.planned_count, "last_seq": s.last_seq, "error_code": s.error_code,
                "updated_utc": s.updated_utc, "stages": stages}

    def events_digest(self, run_id: str, after_seq: int = 0) -> dict[str, Any]:
        """`after_seq` 뒤 이벤트 요약: 코드별 수, 실패 잡(최신 20), 마지막 탐색 범위 기록, Lock 확정 대기, 종료 여부."""
        s = self.summary(run_id)
        evs = self.events(run_id, after_seq)
        counts: dict[str, int] = {}
        for e in evs:
            counts[str(e.message_code)] = counts.get(str(e.message_code), 0) + 1
        failed = [e for e in evs if e.message_code == MessageCode.JOB_FAILED][::-1][:MAX_FAILED_JOBS]
        shift = next((e for e in reversed(evs) if e.message_code == MessageCode.SEARCH_SHIFTED), None)
        lock = None
        if s.status == RunStatus.AWAITING_LOCK:
            waiting = self._event_facts(self.events(run_id, 0)).awaiting
            if waiting:
                lock = {"stage_id": waiting[0], "stage_ids": list(waiting)}
        return {"run_id": run_id, "last_seq": evs[-1].seq if evs else int(after_seq), "counts": counts,
                "failed_jobs": [{"job_id": e.job_id, "stage_id": e.stage_id,
                                 "detail": D.clip_text(e.detail, DETAIL_JOB)} for e in failed],
                "last_search_shift": None if shift is None else D.clip_text(shift.detail, DETAIL_SHIFT),
                "lock_awaiting": lock, "finished": RunStatus(str(s.status)) in TERMINAL, "status": str(s.status)}

    # -------------------------------------------------------------- Stage 판독

    def _observation(self, stage: Mapping[str, Any], case_id: str) -> _Curve | None:
        """케이스 데이터셋 대표(target) — 계획 Stage의 observations(케이스 순서와 같다)."""
        cases = [c for c in stage.get("cases") or [] if isinstance(c, Mapping)]
        refs = [r for r in stage.get("observations") or [] if isinstance(r, Mapping)]
        for c, ref in zip(cases, refs):
            if c.get("case_id") != case_id:
                continue
            try:
                ob = load_observation(self._files, str(ref.get("path")), ref.get("sha256"))
            except (MatfitError, KeyError, ValueError, TypeError, IndexError):
                return None
            t = ob.target
            return _Curve(np.asarray(t.x, dtype=float), np.asarray(t.y, dtype=float), str(t.x_kind), str(t.x_unit),
                          str(t.y_unit))
        return None

    def _sim_curve(self, run_id: str, jobs: Mapping[str, JobRecord], local_job: str,
                   x_kind: str) -> tuple[np.ndarray, np.ndarray] | None:
        """잡(`<stage>.<candidate>.<case>`)의 마지막 기록 결과에서 x_kind가 맞는 곡선(`run_view.curve_from_result`)."""
        rec = jobs.get(f"{run_id}.{local_job}")
        if rec is None or not rec.result_path:
            return None
        return curve_from_result(self.read_json(rec.result_path), x_kind)

    def _stage_data(self, run_id: str, summary: RunSummary, stage: Mapping[str, Any],
                    ckpts: _Checkpoints) -> _Stage:
        sid = str(stage.get("stage_id"))
        kind = str(stage.get("kind", "fit"))
        base = f"{run_dir(run_id)}/{stage.get('result_dir', '')}"
        result = self.read_json(f"{base}/stage_result.json")
        result = result if isinstance(result, dict) else None
        gate = self.read_json(f"{base}/gate.json")
        gate = gate if isinstance(gate, dict) else None
        rank = self.read_json(f"{base}/rank_summary.json") if kind == "validate" else None
        rank = rank if isinstance(rank, dict) else None
        if kind == "validate":
            live = StageLive()
        else:
            live = stage_live_from(stage, self.read_json(f"{base}/evaluations.json"), ckpts,
                                   lambda: self.read_json(f"{run_dir(run_id)}/live/{sid}.json"))
        search = stage.get("search") or {}
        keys = [str(k) for k in search.get("keys") or []]
        lows, highs = list(search.get("lower") or []), list(search.get("upper") or [])
        plan_bounds = {k: (float(lows[i]), float(highs[i])) for i, k in enumerate(keys)
                       if i < len(lows) and i < len(highs)}
        box = last_box(sid, ckpts) if kind != "validate" and keys else {}
        bounds = {k: box.get(k, plan_bounds.get(k)) for k in keys if k in box or k in plan_bounds}
        best_id: str | None = None
        best_loss: float | None = None
        params: dict[str, float] = {}
        evals: dict[str, Mapping[str, Any]] = {}
        if result is not None:
            best_id = result.get("best_candidate_id")
            bp = result.get("best_parameters") or {}
            params = {str(k): float(v) for k, v in (bp.get("values") or []) if D.sig4(v) is not None}
            cand = next((c for c in live.cands if c.candidate_id == best_id), None)
            best_loss = cand.loss if cand is not None else None
            evals = {str(e.get("case_id")): e for e in result.get("best_evaluations") or [] if isinstance(e, Mapping)}
            used, budget = int(result.get("budget_used") or 0), int(result.get("budget_max") or 0)
        else:
            b = best_of(live.cands)
            if b is not None:
                best_id, best_loss, params = b.candidate_id, b.loss, dict(b.params)
                evals = {str(e.get("case_id")): e for e in b.evaluations}
            used, budget = live.used, live.budget
        if kind == "validate":
            used = budget = len([c for c in stage.get("cases") or [] if isinstance(c, Mapping)])
            if rank is None:
                used = 0
        status = self._stage_status(summary, sid, kind, result, rank, live)
        return _Stage(stage, sid, kind, status, result, gate, rank, live, best_id, best_loss, params, evals,
                      plan_bounds, bounds, used, budget)

    @staticmethod
    def _stage_status(summary: RunSummary, sid: str, kind: str, result: Mapping[str, Any] | None,
                      rank: Mapping[str, Any] | None, live: StageLive) -> str:
        if result is not None:
            st = str(result.get("status") or "completed")
            return st if st in STAGE_STATUSES else "completed"
        if kind == "validate" and rank is not None:
            return "completed"
        active = bool(live.cands or live.pending or live.used > 0 or summary.stage_id == sid)
        if not active:
            return "not_started"
        run = RunStatus(str(summary.status))
        if run in _ACTIVE:
            return "running"
        return "cancelled" if run == RunStatus.CANCELLED else "failed"

    @staticmethod
    def _candidate(sd: _Stage) -> str | None:
        """케이스 곡선·요약의 후보: fit Stage는 최선 후보, 검증 Stage는 c0001(고정 후보)."""
        return sd.best_id if sd.kind != "validate" else "c0001"

    def _curves(self, run_id: str, sd: _Stage, jobs: Mapping[str, JobRecord], case_id: str,
                ) -> tuple[_Curve | None, tuple[np.ndarray, np.ndarray] | None]:
        """관측 대표 곡선과 (화면·목적함수와 같은 시작점 정렬을 한) 최선 후보 해석 곡선."""
        cand = self._candidate(sd)
        obs = self._observation(sd.stage, case_id)
        sim = None
        if cand is not None:
            raw = self._sim_curve(run_id, jobs, f"{sd.sid}.{cand}.{case_id}", obs.x_kind if obs else "")
            if raw is not None:
                ob = None if obs is None else Observation(case_id, obs.x_kind, obs.x_unit, obs.y_unit, obs.x, obs.y,
                                                          obs.y, obs.y)
                sim = align_for_display(sd.stage, ob, raw).xy
                sim = (np.asarray(sim[0], dtype=float), np.asarray(sim[1], dtype=float))
        return obs, sim

    def _case_parts(self, run_id: str, sd: _Stage, jobs: Mapping[str, JobRecord], case_id: str,
                    ) -> tuple[dict[str, Any], tuple[str, ...], _Curve | None, tuple[np.ndarray, np.ndarray] | None]:
        """케이스 요약 행·플래그·관측 곡선·(정렬된) 해석 곡선."""
        thr = self.thresholds
        ev = sd.best_evals.get(case_id) or {}
        metrics = [m for m in ev.get("metrics") or [] if isinstance(m, Mapping)]
        hz = float((sd.stage.get("objective") or {}).get("lowpass_hz") or 0.0)
        obs, sim = self._curves(run_id, sd, jobs, case_id)
        until = ev.get("compare_until")
        judged = _until(obs, until)             # 파손 전까지만 견준 단계는 거기까지의 시험 곡선으로 잰다(해석도 거기까지만 푼다)
        seg = D.segments(judged.x, judged.y, sim[0], sim[1], thr) if judged is not None and sim is not None else None
        flags = D.case_flags(case_id, failure_match=ev.get("failure_match"),
                             verdicts=[str(m.get("verdict")) for m in metrics],
                             time_shift_s=ev.get("time_shift_s"), time_axis=obs is not None and obs.x_kind == "time",
                             notes=ev.get("notes") or (),
                             obs_x=None if judged is None else judged.x, sim_x=None if sim is None else sim[0], seg=seg,
                             thr=thr)
        row = {"case": case_id, "r2": D.sig4(ev.get("r2")), "loss": D.sig4(ev.get("loss")),
               "failure_match": ev.get("failure_match") if isinstance(ev.get("failure_match"), bool) else None,
               "time_shift_s": D.sig4(ev.get("time_shift_s")),
               "metrics": [{"name": str(m.get("name")), "unit": str(m.get("unit") or ""),
                            "err_pct": D.sig4(m.get("rel_error_pct")), "verdict": str(m.get("verdict")),
                            **({"label": name} if (name := filtered_name(str(m.get("name")), hz)) else {})}
                           for m in metrics],
               "segments": None if seg is None else seg.as_json(),
               **({"compare_until": D.sig4(until)} if isinstance(until, (int, float)) else {})}
        return row, flags, obs, sim

    def _stage_digest(self, run_id: str, summary: RunSummary, plan: Mapping[str, Any], stage: Mapping[str, Any],
                      ckpts: _Checkpoints, jobs: Mapping[str, JobRecord], facts: _Events,
                      frozen: Mapping[str, Any] | None = None) -> tuple[dict[str, Any], _Stage]:
        thr = self.thresholds
        sd = self._stage_data(run_id, summary, stage, ckpts)
        case_ids = [str(c.get("case_id")) for c in stage.get("cases") or [] if isinstance(c, Mapping)]
        rows, case_flags = [], []
        for cid in case_ids:
            row, flags, _o, _s = self._case_parts(run_id, sd, jobs, cid)
            rows.append(row)
            case_flags.append(flags)
        rows.sort(key=lambda r: (-(r["loss"] if r["loss"] is not None else float("-inf")), r["case"]))
        shown, more = rows[: thr.max_cases], max(len(rows) - thr.max_cases, 0)
        params = D.param_positions(sd.best_params, sd.bounds, thr)
        conv = ident = None
        if sd.kind != "validate":
            conv = D.convergence([c.loss for c in sd.live.cands], thr)
            sample = doe_sample(stage, last_optimizer_state(sd.sid, ckpts))
            ident = D.sample_identifiability(sorted(sd.plan_bounds), sd.live.cands, sample, thr)
        shift = facts.last_shift.get(sd.sid)
        inversions = sum(int(r.get("inversions") or 0) for r in (sd.rank or {}).get("rank_summaries") or []
                         if isinstance(r, Mapping))
        flags = D.stage_flags(
            conv=conv, completed=sd.status == "completed" and sd.kind != "validate",
            budget_exhausted=sd.budget > 0 and sd.used >= sd.budget, params=params,
            search_stopped=shift is not None and D.is_search_stop(shift), cases=case_flags,
            job_failures=facts.failures.get(sd.sid), ident=ident, rank_inversions=inversions,
            lock_pending=summary.status == RunStatus.AWAITING_LOCK and sd.sid in facts.awaiting)
        if frozen is not None:                      # 제출 때 동결한 NONDEFAULT_*(그 Stage)
            flags = D.merge_flags(flags, (frozen.get("stages") or {}).get(sd.sid) or ())
        # 단계 22 K5: worker Stage 끝 물리 타당성 판정(계획 근거, 표시용 — 못 읽으면 플래그 없음)
        flags = D.merge_flags(flags, D.plausibility_flags(self._stage_record(run_id, stage, "plausibility.json")))
        differs = self._stage_record(run_id, stage, estimate_check.FILE)
        flags = D.merge_flags(flags, (f"ESTIMATE_DIFFERS:{k}" for k in estimate_check.differing_keys(differs)))
        test = TEST_KINDS.get(str(stage.get("test_id")))
        scope = speed_scope(plan, test.test_id) if sd.kind == "fit" and test is not None and test.rate_by_stage else ""
        flags = D.merge_flags(flags, (SINGLE_SPEED,) if scope else ())
        gate = None
        if sd.gate is not None:
            reasons = [r for r in sd.gate.get("reasons") or [] if isinstance(r, Mapping)]
            gate = {"outcome": sd.gate.get("outcome"),
                    "reasons": [{"code": r.get("code"), "case": r.get("case_id") or None,
                                 "detail": D.clip_text(r.get("detail"), DETAIL_JOB)} for r in reasons[:MAX_GATE_REASONS]],
                    "reasons_more": max(len(reasons) - MAX_GATE_REASONS, 0)}
        best = None
        if sd.best_id is not None and sd.kind != "validate":
            best = {"candidate": sd.best_id, "loss": D.sig4(sd.best_loss), "params": [p.as_json() for p in params]}
        out: dict[str, Any] = {
            "run_id": run_id, "stage_id": sd.sid, "test": stage.get("test_id"), "kind": sd.kind,
            "status": sd.status, "gate": gate, "budget": {"used": sd.used, "max": sd.budget}, "best": best,
            "cases": shown, "cases_more": more, "convergence": None if conv is None else conv.as_json(),
            "identifiability": None if ident is None else ident.as_json(),
            "last_search_shift": None if shift is None else D.clip_text(shift, DETAIL_SHIFT), "flags": list(flags)}
        if notes := [t for t in (scope, *estimate_check.notes_of(differs)) if t]:       # 테이프 단계에서 알릴 것이 있을 때만 있는 칸
            out["notes"] = notes
        has_goals, goal = _goal(stage)
        if has_goals:
            out["goal"] = None if goal is None else {"key": goal.key, "label": goal.label}
        if sd.kind == "validate":
            sets = [r for r in (sd.rank or {}).get("rank_summaries") or [] if isinstance(r, Mapping)]
            out["rank"] = [{k: r.get(k) for k in ("set_id", "status", "comparable_pairs", "inversions", "ties",
                                                   "undetermined")} for r in sets[:MAX_RANK_SETS]]
        return out, sd

    def _stage_record(self, run_id: str, stage: Mapping[str, Any], name: str) -> Mapping[str, Any] | None:
        """단계 결과 폴더에 worker가 남긴 표시용 기록 `runs/<id>/<result_dir>/<name>`. 없거나 못 읽으면 None."""
        result_dir = stage.get("result_dir")
        if not isinstance(result_dir, str) or not result_dir:
            return None
        try:
            data = self.read_json(f"{run_dir(run_id)}/{result_dir}/{name}")
        except (MatfitError, ValueError, OSError):
            return None
        return data if isinstance(data, Mapping) else None

    def _advice(self, run_id: str, stage: Mapping[str, Any]) -> RunAdvice | None:
        """'파손까지'로 맞춘 단계의 실행 뒤 제안. 끝나지 않은 실행과 다른 목표는 None."""
        if self._goal_after is None or _goal(stage)[1] != FULL:
            return None
        try:
            return self._goal_after(run_id, str(stage.get("stage_id")))
        except _READ_ERRORS as e:
            _log.warning("맞출 목표 제안 %s/%s: %s", run_id, stage.get("stage_id"), e)
            return None

    def _goal_parts(self, run_id: str, summary: RunSummary, stage: Mapping[str, Any], out: dict[str, Any]) -> None:
        """굽힘 단계 요약에 더하는 칸(다른 시험은 그대로): 끝난 실행의 `goal_advice`(제안이 없으면 null), 강도 목표의 `strength`."""
        if not _goal(stage)[0]:
            return
        if RunStatus(str(summary.status)) in TERMINAL:
            a = self._advice(run_id, stage)
            out["goal_advice"] = None if a is None else {
                "code": a.code, "message": D.clip_text(a.message, DETAIL_GOAL), "recommend": a.goal, "limit_pct": D.sig4(a.limit_pct),
                "current": _picked_json(a.current), "better": _picked_json(a.better)}
        if self._strength is None or not (stage.get("objective") or {}).get("strength"):
            return
        try:
            found = next((st for st in self._strength(run_id) if st.stage_id == stage.get("stage_id")), None)
        except _READ_ERRORS as e:
            _log.warning("층별 강도 %s/%s: %s", run_id, stage.get("stage_id"), e)
            return
        if found is None:
            return
        top = self.thresholds.max_cases
        out["strength"] = [_strength_json(c) for c in found.cases[:top]]
        if len(found.cases) > top:
            out["strength_more"] = len(found.cases) - top
        if any(la.stresses for c in found.cases for la in c.layers):
            out["notes"] = [*out.get("notes", ()), SURFACE_NOTE]

    def _context(self, run_id: str) -> tuple[RunSummary, dict[str, Any], _Checkpoints, dict[str, JobRecord], _Events]:
        s, _mode = self._result_run(run_id)
        plan = self.plan(run_id)
        jobs, last = self._jobs(run_id)
        return s, plan, _Checkpoints(self, run_id, last), jobs, self._event_facts(self.events(run_id, 0))

    def frozen_flags(self, run_id: str) -> dict[str, Any] | None:
        """제출 때 동결한 `NONDEFAULT_*`(`snapshot/nondefault.json`, §9.7.2)와, 에이전트가 제출한 실행이면 그때 적은 `GOAL_LOWERED:<단계>`
        (`agent.json`의 `flags`). 둘 다 없거나 못 읽으면 None(예전 실행)."""
        frozen = read_nondefault(self._files, run_id)
        lowered = {sid: f"{D.GOAL_LOWERED}{sid}" for sid in self.lowered_stages(run_id)}
        if not lowered:
            return frozen
        out = {"flags": [], "stages": {}, **(frozen or {})}
        stages = dict(out["stages"])
        for sid, f in lowered.items():
            stages[sid] = [*stages.get(sid, ()), f]
        return {**out, "flags": [*out["flags"], *lowered.values()], "stages": stages}

    def lowered_stages(self, run_id: str) -> tuple[str, ...]:
        """에이전트가 제출할 때 `GOAL_LOWERED:<단계>`를 단 단계(`agent.json`의 `flags`). 사람이 화면에서 시작한 실행은 비어 있다."""
        rec = self.read_json(f"{run_dir(run_id)}/agent.json")
        raw = rec.get("flags") if isinstance(rec, Mapping) else None
        return tuple(f[len(D.GOAL_LOWERED):] for f in (raw if isinstance(raw, list) else ())
                     if isinstance(f, str) and f.startswith(D.GOAL_LOWERED))

    # -------------------------------------------------------------- 식별성 표본(단계 22 K3)

    def doe_data(self, run_id: str, stage_id: str) -> DoeData:
        """Stage의 식별성 표본(첫 DOE) 판독: 키·로그 키·표본 상자·표본 근거·점·케이스 평가(§7.6). 실행이 없으면
        NOT_FOUND(run_id), Stage가 없으면 NOT_FOUND(stage_id). 검증 Stage·탐색 키 없음 → 표본 없음(unknown)."""
        summary = self.summary(run_id)
        plan = self.plan(run_id)
        stage = self._stage_of(plan, stage_id)
        sid = str(stage.get("stage_id"))
        search = stage.get("search") or {}
        keys_all = [str(k) for k in search.get("keys") or []]
        lows, highs = list(search.get("lower") or []), list(search.get("upper") or [])
        keys = tuple(sorted(k for i, k in enumerate(keys_all) if i < len(lows) and i < len(highs)))
        if str(stage.get("kind", "fit")) == "validate" or not keys:
            return DoeData(keys, frozenset(), {}, BASIS_UNKNOWN, (), ())
        _jobs, last = self._jobs(run_id)
        ckpts = _Checkpoints(self, run_id, last)
        state = last_optimizer_state(sid, ckpts)
        sample = doe_sample(stage, state)
        base = f"{run_dir(run_id)}/{stage.get('result_dir', '')}"
        result = self.read_json(f"{base}/stage_result.json")
        live = stage_live_from(stage, self.read_json(f"{base}/evaluations.json"), ckpts,
                               lambda: self.read_json(f"{run_dir(run_id)}/live/{sid}.json"))
        in_sample = [c for c in live.cands if sample.has(c.candidate_id)]
        picked = [c for c in in_sample if np.isfinite(c.loss)
                  and all(k in c.params and np.isfinite(c.params[k]) for k in keys)]
        idx = [i for c in live.cands if (i := candidate_index(c.candidate_id)) is not None]
        if sample.basis == BASIS_UNKNOWN:
            complete = False
        elif isinstance(result, dict) or RunStatus(str(summary.status)) in TERMINAL:
            complete = True
        elif sample.stop is None:                                        # lhs_search: 후보 전부 = 예산 다 씀
            complete = live.budget > 0 and live.used >= live.budget and not live.pending
        else:                                                            # adaptive: 첫 라운드가 다 반영됨
            want = sample.stop - sample.start - len([i for i in sample.skip if sample.start <= i < sample.stop])
            complete = len(in_sample) >= want or any(i >= sample.stop for i in idx)
        return DoeData(keys, frozenset(k for k in keys if k in sample.log_keys), dict(sample.box), sample.basis,
                       tuple(dict(c.params) for c in picked), tuple(tuple(c.evaluations) for c in picked),
                       tuple(c.candidate_id for c in picked), bool(complete), box_of(state) if state else {})

    # -------------------------------------------------------------- 공개 요약

    def stage_digest(self, run_id: str, stage_id: str, *, goals: bool = True) -> dict[str, Any]:
        """Stage 요약(§6.1): 게이트·예산·최선 후보와 경계 위치·케이스(loss 큰 순 6개)·수렴·식별성·플래그. 굽힘 단계는 실행 뒤 제안과
        층별 강도도(`goals=False`면 뺀다 — 푼 후보와 시험 곡선을 모두 읽는 계산이다)."""
        s, plan, ckpts, jobs, facts = self._context(run_id)
        stage = self._stage_of(plan, stage_id)
        out = self._stage_digest(run_id, s, plan, stage, ckpts, jobs, facts, self.frozen_flags(run_id))[0]
        if goals:
            self._goal_parts(run_id, s, stage, out)
        return out

    def run_digest(self, run_id: str) -> dict[str, Any]:
        """실행 요약: Stage마다 상태·게이트 결과·최선 loss·예산·플래그(계획 순서), 실행 `flags` = 제출 때 동결한
        `NONDEFAULT_*`(예전 실행은 [])."""
        s, plan, ckpts, jobs, facts = self._context(run_id)
        frozen = self.frozen_flags(run_id)
        stages = []
        for st in plan.get("stages") or []:
            if not isinstance(st, Mapping):
                continue
            d = self._stage_digest(run_id, s, plan, st, ckpts, jobs, facts, frozen)[0]
            stages.append({"stage_id": d["stage_id"], "test": d["test"], "kind": d["kind"], "status": d["status"],
                           "gate": None if d["gate"] is None else d["gate"]["outcome"],
                           "best_loss": None if d["best"] is None else d["best"]["loss"], "budget": d["budget"],
                           "flags": d["flags"]})
        return {"run_id": run_id, "status": str(s.status), "mode": self.mode(run_id),
                "approval_state": s.approval_state, "error_code": s.error_code, "stages": stages,
                "flags": list(D.merge_flags((frozen or {}).get("flags") or ()))}

    def case_digest(self, run_id: str, stage_id: str, case_id: str, curve_points: int = 0) -> dict[str, Any]:
        """케이스 요약: 최선 후보의 지표 오차·R²·loss·파손 일치·시간 정렬·구간 오차·플래그, 요청하면 곡선
        (공통 x 구간 등간격 재표본 `curve_points`점)."""
        s, plan, ckpts, jobs, _facts = self._context(run_id)
        stage = self._stage_of(plan, stage_id)
        if case_id not in [str(c.get("case_id")) for c in stage.get("cases") or [] if isinstance(c, Mapping)]:
            ids = ", ".join(str(c.get("case_id")) for c in stage.get("cases") or [] if isinstance(c, Mapping))
            raise _invalid_ref(ErrorCode.NOT_FOUND, "case_id", f"단계 {stage_id}에 케이스 없음: {case_id} (있는 케이스: "
                                                              f"{ids or '-'})")
        sd = self._stage_data(run_id, s, stage, ckpts)
        row, flags, obs, sim = self._case_parts(run_id, sd, jobs, case_id)
        out: dict[str, Any] = {"run_id": run_id, "stage_id": stage_id,
                               "candidate": sd.best_id if sd.kind != "validate" else "c0001", **row,
                               "flags": list(flags)}
        if curve_points > 0:
            curve = None
            if obs is not None and sim is not None:
                rs = D.resample(obs.x, obs.y, sim[0], sim[1], int(curve_points))
                if rs is not None:
                    curve = {"x_unit": obs.x_unit, "y_unit": obs.y_unit, "x": [D.sig4(v) for v in rs[0]],
                             "obs": [D.sig4(v) for v in rs[1]], "sim": [D.sig4(v) for v in rs[2]]}
            out["curve"] = curve
        return out

    def compare(self, run_a: str, stage_a: str, run_b: str, stage_b: str) -> dict[str, Any]:
        """두 Stage 최선 결과 비교: 파라미터(차이 %), 케이스별 loss·지표 오차, 한쪽에만 있는 플래그."""
        da = self._compare_side(run_a, stage_a, "a")
        db = self._compare_side(run_b, stage_b, "b")
        (pa, ea, fa), (pb, eb, fb) = da, db
        params = []
        for k in sorted(set(pa) | set(pb))[: self.thresholds.max_params]:
            a, b = pa.get(k), pb.get(k)
            diff = (b - a) / abs(a) * 100.0 if a is not None and b is not None and a != 0 else None
            params.append({"key": k, "a": D.sig4(a), "b": D.sig4(b), "diff_pct": D.sig4(diff)})
        cases = []
        all_cases = sorted(set(ea) | set(eb))
        for cid in all_cases[:MAX_COMPARE_CASES]:
            xa, xb = ea.get(cid) or {}, eb.get(cid) or {}
            ma = {str(m.get("name")): m for m in xa.get("metrics") or [] if isinstance(m, Mapping)}
            mb = {str(m.get("name")): m for m in xb.get("metrics") or [] if isinstance(m, Mapping)}
            cases.append({"case": cid, "loss_a": D.sig4(xa.get("loss")), "loss_b": D.sig4(xb.get("loss")),
                          "metrics": [{"name": n, "err_a": D.sig4((ma.get(n) or {}).get("rel_error_pct")),
                                       "err_b": D.sig4((mb.get(n) or {}).get("rel_error_pct"))}
                                      for n in sorted(set(ma) | set(mb))]})
        return {"run_a": run_a, "stage_a": stage_a, "run_b": run_b, "stage_b": stage_b, "params": params,
                "cases": cases, "cases_more": max(len(all_cases) - MAX_COMPARE_CASES, 0),
                "flags_only_a": sorted(set(fa) - set(fb)), "flags_only_b": sorted(set(fb) - set(fa))}

    def _compare_side(self, run_id: str, stage_id: str, side: str
                      ) -> tuple[dict[str, float], dict[str, Mapping[str, Any]], list[str]]:
        try:
            s, plan, ckpts, jobs, facts = self._context(run_id)
            stage = self._stage_of(plan, stage_id, f"stage_{side}")
        except MatfitError as e:
            if e.issues and e.issues[0].path == "run_id":
                raise _invalid_ref(e.code, f"run_{side}", e.message) from e
            raise
        d, sd = self._stage_digest(run_id, s, plan, stage, ckpts, jobs, facts, self.frozen_flags(run_id))
        return sd.best_params, sd.best_evals, list(d["flags"])

    def diagnose(self, run_id: str) -> dict[str, Any]:
        """실패·정체 진단: 잡 실패 분류(코드별 수·최신 예), 게이트 사유, 고정 규칙표 제안 키. '맞출 목표'의 실행 뒤 제안이 있는 단계의
        까닭은 시도 횟수·범위 제안 대신 그 제안의 키를 낸다(다른 단계의 까닭은 그대로)."""
        s, plan, ckpts, jobs, facts = self._context(run_id)
        failures = [{"code": code, "n": n, "sample_job": facts.samples[code][0],
                     "sample_detail": D.clip_text(facts.samples[code][1], DETAIL_JOB)}
                    for code, n in sorted(facts.totals.items())]
        reasons: list[dict[str, Any]] = []
        flags: list[str] = []
        gate_codes: list[str] = []
        goal_codes: list[str] = []
        frozen = self.frozen_flags(run_id)
        for st in plan.get("stages") or []:
            if not isinstance(st, Mapping):
                continue
            d = self._stage_digest(run_id, s, plan, st, ckpts, jobs, facts, frozen)[0]
            mine = [] if d["gate"] is None else d["gate"]["reasons"]
            reasons += [{"stage_id": d["stage_id"], **r} for r in mine]
            codes, marks = [str(r["code"]) for r in mine], list(d["flags"])
            if (advice := self._advice(run_id, st)) is not None:
                goal_codes.append(advice.code)
                codes, marks = ([c for c in cs if not D.goal_replaces(c)] for cs in (codes, marks))
            gate_codes += codes
            flags += marks
        return {"run_id": run_id, "status": str(s.status), "error_code": s.error_code, "job_failures": failures,
                "gate_reasons": reasons[:MAX_DIAG_REASONS], "gate_reasons_more": max(len(reasons) - MAX_DIAG_REASONS, 0),
                "suggestions": list(D.suggestions(status=str(s.status), error_code=s.error_code,
                                                  failure_codes=facts.totals, gate_codes=gate_codes, flags=flags,
                                                  goal_codes=goal_codes))}

    def case_curves(self, run_id: str, case_ids: Sequence[str] = ()) -> tuple[CaseCurve, ...]:
        """결과 내보내기 곡선(§9.3.3 `result_export`): 계획의 fit·검증 Stage마다 그 Stage 케이스의 관측 대표 곡선과 최선
        후보 해석 곡선(`result_case_digest`와 같은 정렬, 재표본 없음). `case_ids`를 주면 그 케이스만(계획에 없는 케이스는
        NOT_FOUND, issue path `case_ids.<i>`). 순서 = 계획 Stage 순 × Stage 케이스 순. 곡선이 하나도 없는 칸은 뺀다."""
        s, plan, ckpts, jobs, _facts = self._context(run_id)
        stages = [st for st in plan.get("stages") or [] if isinstance(st, Mapping)]
        known = {str(c.get("case_id")) for st in stages for c in st.get("cases") or [] if isinstance(c, Mapping)}
        for i, cid in enumerate(case_ids):
            if cid not in known:
                raise _invalid_ref(ErrorCode.NOT_FOUND, f"case_ids.{i}",
                                   f"실행 {run_id}의 계획에 없는 케이스: {cid} (있는 케이스: {', '.join(sorted(known)) or '-'})")
        wanted = set(case_ids) if case_ids else None
        out: list[CaseCurve] = []
        for st in stages:
            cids = [str(c.get("case_id")) for c in st.get("cases") or [] if isinstance(c, Mapping)]
            cids = [c for c in cids if wanted is None or c in wanted]
            if not cids:
                continue
            sd = self._stage_data(run_id, s, st, ckpts)
            for cid in cids:
                obs, sim = self._curves(run_id, sd, jobs, cid)
                if obs is None and sim is None:
                    continue
                out.append(CaseCurve(sd.sid, cid, self._candidate(sd), obs.x_kind if obs else "",
                                     obs.x_unit if obs else "", obs.y_unit if obs else "",
                                     None if obs is None else (obs.x, obs.y), sim))
        return tuple(out)
