"""Stage 1 → Lock → Stage 2 → 검증 파이프라인 (RunPlan 행을 Wave 순서대로 실행).

직렬·병렬 차이는 `StagePlan.wave` 표 값뿐이다: 실행기는 "Wave 하나를 라운드 동기로 돈다"는 경로 하나만
갖고, 직렬 Stage는 Stage 1개짜리 Wave다. manual Lock 확정은 Wave 경계에서 `awaiting_lock`으로 멈춘다."""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Callable, Collection, Iterator, Literal, Mapping, Sequence

from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.continuation import plain_note
from ap_pkg_matfit.domain.curves import (
    AxisKind, CurveSeries, FailureRule, feature_value, impact_features, metric_summary,
)
from ap_pkg_matfit.domain.energy_check import FLAG_NOTES
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import TAPE_TESTS
from ap_pkg_matfit.domain.hashing import canonical_json, sha256_bytes
from ap_pkg_matfit.domain.knowledge.plausibility import GUARD_GRADES, Grade, grade_rank
from ap_pkg_matfit.domain.materials import (
    LockedMaterialSet, MaterialModel, MaterialState, ParameterSet, check_key_overlap, make_lock, merge_with_lock,
    verify_lock, with_raw_cards, without_failure,
)
from ap_pkg_matfit.domain.objectives import (
    ComparisonSet, Evaluation, GateDecision, RankEntry, RankSummary, align_simulated, check_gate, compare_rank,
    evaluate, unmeasured_reason,
)
from ap_pkg_matfit.domain.optimization import (
    Candidate, CandidateEvaluation, Optimizer, OptimizerFactory, OptimizerState, aggregate_candidate,
)
from ap_pkg_matfit.domain.pkg_mesh import resolve_mesh
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.results import SimulationResult, StageResult
from ap_pkg_matfit.domain.run_view import box_of, last_optimizer_state
from ap_pkg_matfit.domain.specimens import ObservationSet

from ._codec import decode
from . import estimate_check, repick, verify_run
from ._snapshot import _raw_plan, load_any_plan, run_dir
from .package_import import package_mesh_loader
from .evaluations import (BuiltModel, EvalOutcome, EvalRequest, EvaluationRunner, ModelBuilder, _mid_card_context,
                          material_rate, stage_rate)
from .knowledge_service import (
    PLAUSIBILITY_FILE, carried_record_need, join_needs, param_units, plan_guard_mode, plan_guard_verdict,
    read_received_lock, read_record, record_json, stage_values, stage_verdict,
)
from .events import MessageCode, NewEvent, RunStatus
from .ports import (
    CardContext, CheckpointPointer, Claim, Clock, JobHandle, JobRecord, JobSlots, JobState, ProfileCatalog,
    ProjectFiles, RunStore, RunUpdate, SimulationCase, SolverComponents, _cached_mesh_fingerprint,
)
from .project_service import load_observation
from .recipe_compiler import Continuation, RunPlan, StagePlan, in_comparison_set, rank_label
from .recipe_links import case_card_context, link_for
from .registry import Registry
from .solver_check import CaseCheck, StageCheck, compare_curves, metric_pairs


LSDYNA_CHECK_SUFFIX = "_lsdyna"   # LS-DYNA 검증 잡의 후보 ID 꼬리(GPU 잡과 작업 폴더·잡 ID를 나눈다)
LOCK_CONFIRM_DIR = "locks"   # 실행 폴더 기준: locks/<stage_id>.confirmed.json (결과 해시에 넣지 않음)


def lock_confirmation_path(run_id: str, stage_id: str) -> str:
    return f"{run_dir(run_id)}/{LOCK_CONFIRM_DIR}/{stage_id}.confirmed.json"


def _filled(v: object) -> bool:
    return isinstance(v, str) and bool(v.strip())


def confirmation_valid(data: object, *, run_id: str, stage_id: str, lock_id: str, sha256: str,
                       need_reason: bool, parent_run_id: str | None = None,
                       ancestors: Collection[str] = (), need_grade: str | None = None) -> bool:
    """Lock 확정 기록(`locks/<stage>.confirmed.json`)이 이 실행·이 Stage·이 Lock의 사람 확정인가 — 파이프라인 Wave
    경계와 `RunService.confirm_lock`(다시 큐에 넣는 조건)이 같이 쓴다(단계 22 K1 §5.6).

    - `lock_id`·`sha256`이 그 Lock과 같고 `stage_id`가 이 Stage, `reviewer`가 비지 않음(예전 기록에도 늘 있던 칸).
    - `run_id`: 있으면 이 실행이어야 한다(가져온 Stage는 조상 실행 `ancestors`(`run_ancestors` — 부모·조부모…)나
      `parent_run_id`도 됨) — 같은 Lock 내용을 가진 다른 실행(형제 포함)의 확정 파일을 복사해도 지나가지 않는다. 없으면
      예전(K1 전) 기록으로 보고 manual 확정에만 받는다.
    - `need_reason`(물리 타당성 guard가 지금 사람 확정을 요구하는 Stage): `run_id`가 있고, `note`(이유)가 비지 않고,
      `reviewer`가 사람(`agent:`로 시작하지 않음)이어야 한다 — 이 실행 기록이든 조상 기록이든.
    - `need_reason` + 조상 실행 기록: 기록 당시 판정(`plausibility.worst`)이 지금 요구 등급(`need_grade`, 없거나 모르면
      주의) 이상이어야 한다 — 정상일 때 미리 한 확정, 판정 없이 한 확정, 더 가벼운 등급의 확정은 받지 않는다. 이 실행
      기록은 같은 동결 계획·자료로 `confirm_lock`이 그때 guard 규칙을 적용해 썼으므로 등급을 다시 견주지 않는다(지금
      근거 판정이 계획 근거보다 가벼우면 끝없이 다시 기다리게 됨)."""
    if not isinstance(data, dict):
        return False
    if data.get("lock_id") != lock_id or data.get("sha256") != sha256 or data.get("stage_id") != stage_id:
        return False
    if not _filled(data.get("reviewer")):
        return False
    rid = data.get("run_id")
    if rid is None:
        return not need_reason
    if rid != run_id and (parent_run_id is None or rid != parent_run_id) and not (
            isinstance(rid, str) and rid in ancestors):
        return False
    if not need_reason:
        return True
    if not _filled(data.get("note")) or str(data.get("reviewer")).strip().startswith("agent:"):
        return False
    return rid == run_id or _grade_covers(data.get("plausibility"), need_grade)


def _grade_covers(block: object, need_grade: str | None) -> bool:
    """확정 기록의 `plausibility` 칸(기록 당시 판정)이 지금 요구 등급(없거나 모르면 주의) 이상인가. 칸이 없거나 형식이
    틀리면 아니다."""
    need = need_grade if need_grade in GUARD_GRADES else Grade.CAUTION
    worst = block.get("worst") if isinstance(block, dict) else None
    try:
        return isinstance(worst, str) and grade_rank(worst) >= grade_rank(str(need))
    except ValueError:
        return False


ANCESTOR_DEPTH_MAX = 64   # 추가 탐색 사슬을 따라 올라가는 최대 깊이(확정 기록 run_id 검사)


def run_ancestors(files: ProjectFiles, store: RunStore, run_id: str) -> tuple[str, ...]:
    """추가 탐색 실행의 조상(부모 → 조부모 → …, 가까운 순): 각 실행의 동결 계획(실행 DB의 계획 해시로 확인한
    `snapshot/plan.json`)의 `continuation.parent_run_id`를 따라 올라간다. 가져온 Stage의 확정 기록(`_carry_in`이 그대로
    복사 — 손자 실행에는 조부모 run_id)을 받는 데만 쓴다. 깊이 상한 `ANCESTOR_DEPTH_MAX`, 이미 본 실행(이 실행 포함)이
    다시 나오면(순환) 멈추고, 계획을 못 읽거나 해시가 다른 실행에서도 멈춘다(그 위 조상은 받지 않음). 추가 탐색이
    아니면 ()."""
    out: list[str] = []
    seen = {run_id}
    cur: object = run_id
    while len(out) < ANCESTOR_DEPTH_MAX:
        try:
            raw = _raw_plan(files, str(cur), store.load(str(cur)).plan_hash)
        except Exception:  # noqa: BLE001 - 못 읽는 실행에서 사슬이 끝난다
            break
        cont = raw.get("continuation")
        cur = cont.get("parent_run_id") if isinstance(cont, dict) else None
        if not isinstance(cur, str) or not cur or cur in seen:
            break
        out.append(cur)
        seen.add(cur)
    return tuple(out)


def _carries(raw: dict, stage_id: str) -> bool:
    cont = raw.get("continuation")
    return isinstance(cont, dict) and any(
        isinstance(c, (list, tuple)) and c and c[0] == stage_id for c in cont.get("carried") or [])


def stage_origin_run(files: ProjectFiles, store: RunStore, run_id: str, stage_id: str) -> str | None:
    """그 Stage 결과를 만든 실행: 이 실행부터 추가 탐색 사슬(`run_ancestors`와 같은 동결 계획·해시 확인)을 따라 올라가며
    그 Stage를 가져오지 않은(직접 탐색한) 가장 가까운 실행. 사슬이 끊기면(계획 못 읽음·해시 다름·부모 없음·순환·깊이
    상한 `ANCESTOR_DEPTH_MAX`) None."""
    seen: set[str] = set()
    cur = run_id
    while len(seen) <= ANCESTOR_DEPTH_MAX and cur not in seen:
        seen.add(cur)
        try:
            raw = _raw_plan(files, cur, store.load(cur).plan_hash)
        except Exception:  # noqa: BLE001 - 못 읽는 실행에서 사슬이 끝난다
            return None
        if not _carries(raw, stage_id):
            return cur
        nxt = raw["continuation"].get("parent_run_id")
        if not isinstance(nxt, str) or not nxt:
            return None
        cur = nxt
    return None


def carried_box(files: ProjectFiles, store: RunStore, run_id: str,
                stage_id: str) -> dict[str, tuple[float, float]] | None:
    """추가 탐색에서 가져온 Stage를 판정할 탐색 상자(단계 22 K1 §5.6): 그 결과를 만든 조상 실행(`stage_origin_run`)의
    마지막 체크포인트 상자(`last_optimizer_state` → `box_of` — 적응형이 아니면 빈 dict = 계획 상자). 이 실행에는 그
    Stage 커서가 없다. 만든 실행을 못 찾거나 그 실행 체크포인트에 그 Stage 최적화기 상태가 없으면 None(판정할 수 없음).
    파이프라인 Wave 경계 다시 판정과 서비스(`KnowledgeService._box` — 확정 창·승인·리포트)가 같이 쓴다."""
    origin = stage_origin_run(files, store, run_id, stage_id)
    if origin is None:
        return None
    try:
        ptr = store.load(origin).last_checkpoint
    except Exception:  # noqa: BLE001
        return None
    if ptr is None:
        return None

    def checkpoints() -> Iterator[object]:
        for seq in range(ptr.seq, 0, -1):
            try:
                yield files.read_json(f"{run_dir(origin)}/checkpoints/{seq:06d}.json")
            except Exception:  # noqa: BLE001 - 못 읽은 체크포인트는 건너뛴다(표시용 판독과 같음)
                yield None

    state = last_optimizer_state(stage_id, checkpoints())
    return None if state is None else box_of(state)


@dataclass(frozen=True, slots=True)
class StageCursor:
    """Wave 안 fit Stage 하나의 진행 상태(체크포인트 행)."""
    stage_id: str
    batch: tuple[Candidate, ...]
    optimizer_state: OptimizerState | None
    budget_used: int
    evaluations: tuple[CandidateEvaluation, ...]
    done: bool


@dataclass(frozen=True, slots=True)
class RunCheckpoint:
    run_id: str
    seq: int
    plan_hash: str
    stage_index: int
    stage_id: str
    phase: Literal["proposed", "told", "stage_done", "awaiting_lock"]
    batch: tuple[Candidate, ...]
    completed_job_ids: tuple[str, ...]
    optimizer_state: OptimizerState | None
    budget_used: int
    locks: tuple[tuple[str, str, str], ...]          # (output, lock_id, sha256)
    gate_decisions: tuple[GateDecision, ...]
    evaluations: tuple[CandidateEvaluation, ...]
    cursors: tuple[StageCursor, ...] = ()            # 그 Wave의 모든 fit Stage(1개 Wave도 1행)


def wave_of_checkpoint(plan: RunPlan, cp: RunCheckpoint) -> int:
    return plan.stages[cp.stage_index].wave


def checkpoint_cursors(cp: RunCheckpoint) -> tuple[StageCursor, ...]:
    """`cursors`가 빈 옛 체크포인트는 최상위 필드로 커서 1개를 만든다."""
    if cp.cursors:
        return cp.cursors
    if cp.optimizer_state is None:      # 검증 행 등 fit이 아닌 단계
        return ()
    return (StageCursor(cp.stage_id, cp.batch if cp.phase == "proposed" else (), cp.optimizer_state,
                        cp.budget_used, cp.evaluations, cp.phase == "stage_done"),)


def manual_lock_stages(plan: RunPlan, wave: int) -> tuple[StagePlan, ...]:
    """그 Wave에서 Lock을 쓰는 manual 확정 fit Stage(index 순)."""
    return tuple(s for s in plan.stages if s.wave == wave and s.kind == "fit"
                 and s.lock_confirmation == "manual" and s.lock_output is not None)


def guard_lock_stages(files: ProjectFiles, run_id: str, plan: RunPlan, wave: int) -> tuple[StagePlan, ...]:
    """그 Wave에서 물리 타당성 판정으로 수동 확정이 된 auto Lock fit Stage(단계 22 K1): `plausibility.json`의
    `lock_mode == "manual_by_guard"`. 계획 근거가 없는 실행(판정 파일 없음)은 빈 튜플.

    판정 파일을 믿을 수 없으면 확정 필요로 본다(fail closed): 못 읽음·객체 아님, 다른 Stage·모르는 lock_mode,
    `lock_mode`와 `worst`가 어긋남(주의 이상인데 auto), 이 실행에서 Lock을 썼는데 판정 파일이 없음.
    추가 탐색에서 가져온 Stage는 여기서 보지 않는다 — 가져온 판정 파일은 표시용 사본이고, 확정 필요는 실행 자료로 다시
    판정해 정한다(파이프라인 `_guard_recheck`·`KnowledgeService.plan_guard_required`)."""
    if plan.knowledge is None:
        return ()
    carried = plan.carried_ids()
    out = []
    for s in plan.stages:
        if (s.wave != wave or s.kind != "fit" or s.lock_confirmation != "auto" or s.lock_output is None
                or s.stage_id in carried):
            continue
        if _guard_required(files, run_id, s):
            out.append(s)
    return tuple(out)


def _guard_required(files: ProjectFiles, run_id: str, s: StagePlan) -> bool:
    try:
        rec = read_record(files, run_id, s.result_dir)
    except MatfitError:
        return True
    if rec is None:          # Stage 끝에서 Lock 다음에 쓰는 파일: Lock만 있으면 판정이 빠진 것
        try:
            return files.exists(f"{run_dir(run_id)}/{s.result_dir}/locked_material.json")
        except Exception:  # noqa: BLE001
            return True
    mode = rec.get("lock_mode")
    if rec.get("stage_id") != s.stage_id or mode not in ("auto", "manual_by_guard"):
        return True
    return mode == "manual_by_guard" or str(rec.get("worst")) in GUARD_GRADES


class _Cancelled(Exception):
    pass


class _RunFailed(Exception):
    def __init__(self, code: ErrorCode, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


class _Ledger:
    """JobLedger 구현: 잡 상태를 RunStore에 커밋하고 완료 결과 파일을 기록한다."""

    def __init__(self, ctx: "_Ctx") -> None:
        self._ctx = ctx
        self._records: dict[str, JobRecord] = {j.job_id: j for j in ctx.store.load(ctx.run_id).jobs}
        self._meta: dict[str, tuple[str, str | None, str, str]] = {}  # job_id → (stage, cand, case, ws)
        # 잡 최종 결과 훅(표시용 후보 단위 기록, `_LiveBoard`). 실행 결과·체크포인트에는 영향 없음.
        self.on_outcome: Callable[[EvalOutcome], None] | None = None
        # 추가 탐색(stage17 B): 이 실행 잡 id → 이전 실행 잡 id. 해석 입력 지문이 같으면 이전 결과를 가져온다.
        self._parent_jobs: dict[str, str] = {}
        self._parent_run: str | None = None
        self._parent_records: dict[str, JobRecord] | None = None

    def reuse_parent(self, parent_run_id: str, jobs: dict[str, str]) -> None:
        self._parent_run = parent_run_id
        self._parent_jobs.update(jobs)

    def _notify(self, outcome: EvalOutcome) -> None:
        if self.on_outcome is not None:
            try:
                self.on_outcome(outcome)
            except Exception:  # noqa: BLE001 - 표시용 기록 실패가 실행을 멈추면 안 된다
                pass

    def register(self, job_id: str, stage_id: str, candidate_id: str | None, case_id: str, ws: str) -> None:
        self._meta[job_id] = (stage_id, candidate_id, case_id, ws)

    def result_of(self, job_id: str) -> SimulationResult | None:
        rec = self._records.get(job_id)
        if rec is None or rec.state != JobState.FINISHED or not rec.result_path:
            return None
        data = self._ctx.files.read_bytes(rec.result_path, rec.result_sha256)
        return decode(SimulationResult, json.loads(data))

    def reusable(self, job_id: str, fingerprint: str) -> EvalOutcome | None:
        rec = self._records.get(job_id)
        if rec is None and job_id in self._parent_jobs:
            return self._from_parent(job_id, fingerprint)
        if rec is None or rec.state != JobState.FINISHED or rec.input_fingerprint != fingerprint:
            return None
        if not rec.result_path or not self._ctx.files.exists(rec.result_path):
            return None
        result = self.result_of(job_id)
        meta = self._meta.get(job_id)
        self._ctx.commit(events=(self._ctx.event(
            MessageCode.JOB_REUSED, job_id=job_id, state="finished",
            **({"stage_id": meta[0]} if meta is not None else {})),))
        out = EvalOutcome(job_id, "finished", result, None, rec.attempt, fingerprint, reused=True)
        self._notify(out)
        return out

    def _from_parent(self, job_id: str, fingerprint: str) -> EvalOutcome | None:
        """이전 실행의 같은 후보 잡이 끝났고 해석 입력 지문이 같으면 그 결과를 이 실행 잡 결과로 기록한다(해석 안 함)."""
        assert self._parent_run is not None
        if self._parent_records is None:
            try:
                self._parent_records = {j.job_id: j for j in self._ctx.store.load(self._parent_run).jobs}
            except MatfitError:
                self._parent_records = {}
        prec = self._parent_records.get(self._parent_jobs[job_id])
        if prec is None or prec.input_fingerprint != fingerprint:
            return None
        return self._adopt(job_id, prec)

    def _adopt(self, job_id: str, prec: JobRecord) -> EvalOutcome | None:
        """이전 실행의 끝난 잡 결과를 이 실행 잡의 결과로 기록한다. 끝나지 않았거나 읽을 수 없으면 None."""
        if prec.state != JobState.FINISHED or not prec.result_path or not self._ctx.files.exists(prec.result_path):
            return None
        try:
            result = repick.past_result(self._ctx.files, prec)
        except MatfitError:
            return None
        fingerprint = prec.input_fingerprint
        out = EvalOutcome(job_id, "finished", result, None, 1, fingerprint, reused=True)
        meta = self._meta.get(job_id)
        self._ctx.commit(events=(self._ctx.event(
            MessageCode.JOB_REUSED, job_id=job_id, state="finished", detail=f"이전 실행 {prec.job_id}",
            **({"stage_id": meta[0]} if meta is not None else {})),))
        self.record(job_id, JobState.FINISHED, 1, fingerprint, outcome=out)
        return out

    def replay(self, job_id: str, past: JobRecord | None) -> EvalOutcome:
        """다시 고르기(계약 stage38-bend-goals §6): 이전 실행의 잡 `past`의 결과를 입력 지문을 견주지 않고 그대로 쓴다(같은 동결
        계획이다. 지문은 기록만 한다). 중단 전에 이 실행이 이미 옮긴 잡은 그 기록을 쓴다. 쓸 수 없으면 실패로 남긴다."""
        rec = self._records.get(job_id)
        out = None if rec is None or rec.state != JobState.FINISHED else self.reusable(job_id, rec.input_fingerprint)
        if out is None and past is not None:
            out = self._adopt(job_id, past)
        if out is None:
            out = EvalOutcome(job_id, "failed", None, ErrorCode.OUTPUT_MISSING, 1, "",
                              detail="이전 실행의 해석 결과를 읽지 못했습니다")
            self.record(job_id, JobState.FAILED, 1, "", outcome=out)
        return out

    def prior(self, job_id: str) -> tuple[int, JobState, str] | None:
        """장애 전 기록된 마지막 시도 (attempt, state, fingerprint) — 재개 시 시도 번호 연속·조정용."""
        rec = self._records.get(job_id)
        return None if rec is None else (rec.attempt, rec.state, rec.input_fingerprint)

    def note(self, job_id: str, text: str) -> None:
        """실행기 감시 메모(선택 메서드, 단계 23 원격 HPC 감시자) → `REMOTE_WATCH` 이벤트(detail = 메모 한 줄)."""
        meta = self._meta.get(job_id)
        self._ctx.commit(events=(self._ctx.event(
            MessageCode.REMOTE_WATCH, job_id=job_id, detail=text,
            **({"stage_id": meta[0]} if meta is not None else {})),))

    def record(self, job_id: str, state: JobState, attempt: int, fingerprint: str,
               handle: JobHandle | None = None, outcome: EvalOutcome | None = None) -> None:
        ctx = self._ctx
        stage_id, cand, case_id, ws = self._meta[job_id]
        prev = self._records.get(job_id)
        result_path = result_sha = None
        if state == JobState.FINISHED and outcome is not None and outcome.result is not None:
            ref = ctx.files.write_json_atomic(f"{ws}/attempt-{attempt:04d}/simulation_result.json",
                                              outcome.result, kind="simulation_result")
            result_path, result_sha = ref.path, ref.sha256
        pid = handle.pid if handle is not None else (prev.pid if prev and prev.attempt == attempt else None)
        code = outcome.error_code if outcome is not None else None
        rec = JobRecord(job_id, stage_id, cand, case_id, state, attempt, fingerprint, pid,
                        result_path, result_sha, None if code is None else str(code))
        self._records[job_id] = rec
        events: tuple[NewEvent, ...] = ()
        status = None
        if state == JobState.STARTING:
            events = (ctx.event(MessageCode.JOB_STARTED, job_id=job_id, state=state.value,
                                detail=f"attempt={attempt}", stage_id=stage_id),)
            if ctx.waiting_license:
                status, ctx.waiting_license = RunStatus.RUNNING, False
        elif state == JobState.WAITING_LICENSE:
            events = (ctx.event(MessageCode.LICENSE_WAIT, job_id=job_id, state=state.value,
                                detail=f"attempt={attempt}", stage_id=stage_id),)
            status, ctx.waiting_license = RunStatus.WAITING_LICENSE, True
        elif state == JobState.FINISHED:
            events = (ctx.event(MessageCode.JOB_FINISHED, job_id=job_id, state=state.value, stage_id=stage_id),)
        elif state in (JobState.FAILED, JobState.CANCELLED, JobState.UNKNOWN):
            detail = f"{code or ''} attempt={attempt}" + ("" if outcome is not None else " retry")
            if outcome is not None and outcome.detail:          # 판독기·실행기 사유(예: 어떤 출력이 없는지)
                detail += f": {outcome.detail}"
            events = (ctx.event(MessageCode.JOB_FAILED, job_id=job_id, state=state.value, detail=detail,
                                stage_id=stage_id),)
        ctx.commit(status=status, jobs=(rec,), events=events)
        if outcome is not None:
            self._notify(outcome)


class _ReplayRunner:
    """다시 고르기 단계의 평가 실행기: 이전 실행의 잡 결과만 옮긴다. 해석기를 갖고 있지 않아 새 해석을 낼 수 없다."""

    def __init__(self, ledger: _Ledger, records: Mapping[str, JobRecord], origin: str, run_id: str,
                 should_cancel: Callable[[], bool]) -> None:
        self._ledger, self._records, self._origin, self._run_id = ledger, records, origin, run_id
        self._should_cancel = should_cancel

    def run(self, requests: Sequence[EvalRequest]) -> list[EvalOutcome]:
        out: list[EvalOutcome] = []
        for i, r in enumerate(requests):
            if i % 10 == 0 and self._should_cancel():
                return out + [EvalOutcome(q.job_id, "cancelled", None, ErrorCode.CANCELLED, 0, "") for q in requests[i:]]
            past = self._records.get(self._origin + r.job_id[len(self._run_id):])
            out.append(self._ledger.replay(r.job_id, past))
        return out


class _Ctx:
    def __init__(self, run_id: str, claim: Claim, store: RunStore, files: ProjectFiles, clock: Clock) -> None:
        self.run_id = run_id
        self.claim = claim
        self.store = store
        self.files = files
        self.clock = clock
        self.stage_id: str | None = None
        self.done = 0
        self.planned: int | None = None
        self.waiting_license = False
        self.status = RunStatus.RUNNING

    def event(self, code: MessageCode, *, job_id: str | None = None, state: str | None = None,
              detail: str = "", stage_id: str | None = "__ctx__") -> NewEvent:
        return NewEvent(self.stage_id if stage_id == "__ctx__" else stage_id, job_id,
                        state or self.status.value, self.done, self.planned, code, detail)

    def commit(self, *, status: RunStatus | None = None, jobs: tuple[JobRecord, ...] = (),
               events: tuple[NewEvent, ...] = (), checkpoint: CheckpointPointer | None = None,
               error_code: str | None = None, approval_state: str | None = None) -> None:
        if status is not None:
            self.status = status
        # 소유 작업자의 커밋이 heartbeat(lease 연장)를 겸한다
        self.store.commit(self.run_id, RunUpdate(self.claim.generation, status, jobs, events, checkpoint,
                                                 error_code, approval_state))

    def path(self, rel: str) -> str:
        return f"{run_dir(self.run_id)}/{rel}"


def _fmt(v: float) -> str:
    return repr(float(v))


def _metric_of(curve: CurveSeries | None, metric: str, geom) -> float | None:
    if curve is None:
        return None
    try:
        if curve.x_kind == AxisKind.TIME:
            return feature_value(metric, None, impact_features(curve), curve)
        return feature_value(metric, metric_summary(curve, geom, FailureRule()), None, curve)
    except MatfitError:
        return None


class RunExecutor:
    def __init__(self, registry: Registry, files: ProjectFiles, store: RunStore, catalog: ProfileCatalog,
                 clock: Clock, sleep: Callable[[float], None], slots: JobSlots | None = None) -> None:
        """`slots`: PC 전체의 동시 해석 자리(단계 37) — 평가 실행기마다 넘긴다(최적화·가상검증·LS-DYNA 검증 모두)."""
        self._registry = registry
        self._files = files
        self._store = store
        self._catalog = catalog
        self._clock = clock
        self._sleep = sleep
        self._slots = slots

    # ================================================================ 진입

    def execute(self, claim: Claim) -> RunStatus:
        ctx = _Ctx(claim.run_id, claim, self._store, self._files, self._clock)
        state = self._store.load(claim.run_id)
        try:
            plan = load_any_plan(self._files, claim.run_id, state.plan_hash)
        except MatfitError as e:
            return self._fail(ctx, e.code, e.message)
        resumed = state.last_checkpoint is not None or bool(state.jobs)
        ctx.commit(status=RunStatus.RUNNING,
                   events=(ctx.event(MessageCode.RUN_STARTED, state="running",
                                     detail=f"mode={plan.mode}" + (" resume" if resumed else "")),))
        cp: RunCheckpoint | None = None
        if state.last_checkpoint is not None and not isinstance(plan, verify_run.VerifyPlan):
            ptr = state.last_checkpoint
            cp = decode(RunCheckpoint, json.loads(self._files.read_bytes(ptr.path, ptr.sha256)))
            if cp.plan_hash != state.plan_hash:
                return self._fail(ctx, ErrorCode.HASH_MISMATCH, "중간 저장 지점의 계획이 실행 때와 다릅니다")
        try:
            if isinstance(plan, verify_run.VerifyPlan):
                return self._run_verify(ctx, plan, state.plan_hash)
            if plan.mode == "model_only":
                return self._run_models(ctx, plan)
            return self._run_recipe(ctx, plan, cp, state.last_checkpoint.seq if state.last_checkpoint else 0,
                                    state.plan_hash)
        except _Cancelled:
            ctx.stage_id = None
            ctx.commit(status=RunStatus.CANCELLED, error_code=str(ErrorCode.CANCELLED),
                       events=(ctx.event(MessageCode.RUN_CANCELLED, state="cancelled"),))
            return RunStatus.CANCELLED
        except _RunFailed as e:
            return self._fail(ctx, e.code, e.detail)
        except MatfitError as e:
            if e.code == ErrorCode.STALE_WORKER:
                raise
            return self._fail(ctx, e.code, e.message)

    def _fail(self, ctx: _Ctx, code: ErrorCode, detail: str) -> RunStatus:
        ctx.commit(status=RunStatus.FAILED, error_code=str(code),
                   events=(ctx.event(MessageCode.RUN_FINISHED, state="failed", detail=f"{code}: {detail}"),))
        return RunStatus.FAILED

    # ================================================================ 공통 준비

    def _components(self, plan: RunPlan) -> SolverComponents:
        provider = self._registry.get("solver", plan.profile.solver_ref)
        return provider.components(plan.profile)  # type: ignore[attr-defined]

    def _card_context(self, plan: RunPlan) -> CardContext:
        return _mid_card_context(plan.profile.solver_ref, plan.package)

    def _model(self, plan: RunPlan) -> MaterialModel:
        return self._registry.get("material", plan.material_model_ref)  # type: ignore[return-value]

    def _heartbeat_sleep(self, ctx: _Ctx) -> Callable[[float], None]:
        """폴링·라이선스·백오프 대기 뒤 heartbeat(lease 연장). 세대가 바뀌었으면 STALE_WORKER로 멈춘다."""
        def sleep(seconds: float) -> None:
            self._sleep(seconds)
            self._store.heartbeat(ctx.claim)
        return sleep

    def _cancel_requested(self, ctx: _Ctx) -> bool:
        return self._store.load(ctx.run_id).cancel_requested

    # ================================================================ model_only

    def _run_models(self, ctx: _Ctx, plan: RunPlan) -> RunStatus:
        comps = self._components(plan)
        builder = ModelBuilder(self._registry, plan.package, plan.mesh, plan.link_snapshots(),
                               package_mesh=package_mesh_loader(self._files))
        mat_model = self._model(plan)
        cctx = self._card_context(plan)
        ctx.planned = len(plan.stages)
        for st in plan.stages:
            if self._cancel_requested(ctx):
                raise _Cancelled()
            ctx.stage_id = st.stage_id
            built = builder.build(st.cases[0])
            target = ctx.path(f"{st.result_dir}/{built.model_id}")
            mesh = built.mesh
            link = link_for(built.case)       # 케이스마다 시편이 다를 수 있는 연결이면 그 케이스의 시편을 적는다
            own = builder.snapshot_for(built.case).package if link is not None and link.by_materials else plan.package
            summary = {
                "model_id": built.model_id, "fingerprint": built.fingerprint, "case": built.case,
                "setup": built.setup, "package": own, "mesh_spec": resolve_mesh(plan.mesh, built.case.pkg_mesh),
                "mesh_fingerprint": _cached_mesh_fingerprint(mesh), "quality": mesh.quality, "checks": mesh.checks,
                "parts": mesh.parts, "layer_z": built.geometry.layer_z, "jigs": built.geometry.jigs,
                "flexure": built.geometry.flexure,
            }
            if built.geometry.blocks:     # 블록 굽힘 형상(단계 16 PR C 단면 그림용). 블록이 없으면 예전 요약 바이트 그대로
                summary["blocks"] = built.geometry.blocks
            self._files.write_json_atomic(f"{target}/model_summary.json", summary, kind="model_summary")
            material = with_raw_cards(mat_model.resolve(plan.baseline, plan.material_modes,
                                                        material_rate(built.case.test_id)), plan.raw_cards)
            sc = SimulationCase(built.model_id, built.case, built.setup, built.geometry, built.mesh,
                                material, builder.card_context(cctx, built.case))
            comps.deck_builder.build(sc, built.setup.output_request, WorkspaceRef(target))
            ctx.done += 1
            ctx.commit(events=(ctx.event(MessageCode.MODEL_WRITTEN, detail=built.model_id),))
        ctx.stage_id = None
        ctx.commit(status=RunStatus.SUCCEEDED,
                   events=(ctx.event(MessageCode.RUN_FINISHED, state="succeeded"),))
        return RunStatus.SUCCEEDED

    # ================================================================ verify(단계 19 §4.4)

    def _run_verify(self, ctx: _Ctx, plan: verify_run.VerifyPlan, plan_hash: str) -> RunStatus:
        """가상검증: 실행 칸을 한 번에 평가하고 칸·실행 결과 파일을 쓴다. 체크포인트 없음(재개 = 잡 원장)."""
        provider = self._registry.get("solver", plan.profile.solver_ref)
        comps = provider.components(plan.profile)  # type: ignore[attr-defined]
        ctx.planned = len(plan.cells)
        ledger = _Ledger(ctx)
        requests, built, failed = verify_run.build_cells(plan, self._registry, self._files, ctx.run_id,
                                                         ledger.register)
        by_job = {verify_run.job_id(ctx.run_id, c.variant_id, c.case.case_id): c for c in plan.cells}

        def on_outcome(o: EvalOutcome) -> None:
            ctx.done += 1
            cell = by_job[o.job_id]
            res, curve = verify_run.cell_result(self._files, plan, cell, o, built.get(o.job_id), ctx.run_id)
            if res.status in verify_run.WRITTEN:
                verify_run.write_cell(self._files, ctx.run_id, res, curve)

        for v in plan.variants:
            if any(c.variant_id == v.variant_id for c in plan.cells):
                ctx.stage_id = v.variant_id
                ctx.commit(events=(ctx.event(MessageCode.STAGE_STARTED, detail=verify_run.material_line(v)),))
        ctx.stage_id = None
        ledger.on_outcome = on_outcome
        outcomes: dict[str, EvalOutcome] = {}
        for jid, code, detail in failed:
            o = EvalOutcome(jid, "failed", None, code, 0, "", detail=detail)
            ledger.record(jid, JobState.FAILED, 0, "", outcome=o)
            outcomes[jid] = o
        runner = EvaluationRunner(comps, plan.profile, self._files, self._clock, self._heartbeat_sleep(ctx),
                                  ledger, should_cancel=lambda: self._cancel_requested(ctx), slots=self._slots)
        outcomes.update((o.job_id, o) for o in runner.run(requests))
        ledger.on_outcome = None
        result = verify_run.finish(self._files, plan, plan_hash, ctx.run_id, outcomes, built)
        n = result.counts
        ctx.done = n.ok + n.failed
        self._check_outcomes(list(outcomes.values()))
        detail = f"ok {n.ok}/{n.planned} · 실패 {n.failed} · 제외 {n.excluded}"
        if n.ok == n.planned:
            status = RunStatus.SUCCEEDED
        elif n.ok > 0:
            status = RunStatus.COMPLETED_WITH_WARNINGS
        else:
            first = next((c.error_code for c in result.cells if c.status == "failed" and c.error_code), None)
            ctx.commit(status=RunStatus.FAILED, error_code=first or str(ErrorCode.INTERNAL),
                       events=(ctx.event(MessageCode.RUN_FINISHED, state="failed", detail=detail),))
            return RunStatus.FAILED
        ctx.commit(status=status, events=(ctx.event(MessageCode.RUN_FINISHED, state=status.value, detail=detail),))
        return status

    # ================================================================ recipe

    def _run_recipe(self, ctx: _Ctx, plan: RunPlan, cp: RunCheckpoint | None, last_seq: int,
                    plan_hash: str) -> RunStatus:
        comps = self._components(plan)
        model = self._model(plan)
        builder = ModelBuilder(self._registry, plan.package, plan.mesh, plan.link_snapshots(),
                               package_mesh=package_mesh_loader(self._files))
        ledger = _Ledger(ctx)
        cont = plan.continuation
        if cont is not None and not cont.repick:
            tst = next(s for s in plan.stages if s.stage_id == cont.stage_id)
            ledger.reuse_parent(cont.parent_run_id, {
                f"{ctx.run_id}.{tst.stage_id}.c0001.{c.case_id}":
                    f"{cont.parent_run_id}.{tst.stage_id}.{cont.parent_candidate_id}.{c.case_id}" for c in tst.cases})
        runner = EvaluationRunner(comps, plan.profile, self._files, self._clock, self._heartbeat_sleep(ctx),
                                  ledger, should_cancel=lambda: self._cancel_requested(ctx), slots=self._slots)
        cctx = self._card_context(plan)
        units = dict(plan.units)
        # 체크포인트의 계획 해시는 제출 때 기록한 값(옛 실행은 새 필드 없는 원본 dict 해시)
        state = _State(seq=last_seq, plan_hash=plan_hash,
                       locks={o: (lid, sha) for o, lid, sha in (cp.locks if cp else ())},
                       gates=list(cp.gate_decisions) if cp else [])
        # Wave 표: wave 오름차순, 같은 Wave 안은 index 순
        wave_ids = sorted({s.wave for s in plan.stages})
        rows = {w: [s for s in plan.stages if s.wave == w] for w in wave_ids}
        pos = 0
        resume: tuple[dict[str, StageCursor], str] | None = None
        boundary = False                       # 재개 지점이 Wave 경계(그 Wave는 끝남)
        last_cursors: tuple[StageCursor, ...] = ()
        carried = plan.carried_ids()
        if cp is None and plan.continuation is not None:
            pos = self._carry_in(ctx, plan, state, wave_ids)
            # 가져온 앞 Wave의 경계(§5.6): 그 Wave 확정 대상(manual ∪ guard — 가져온 Stage도 이 실행 계획 근거로 다시 판정)이
            # 유효하게 확정돼 있어야 다음 Wave가 그 Lock을 받는다. 없으면 여기서 기다린다(재개는 그 Wave 경계부터).
            for w in wave_ids[:pos]:
                pending = self._unconfirmed_locks(ctx, plan, w, state)
                if pending:
                    return self._await_lock(ctx, plan, state, pending, (), write_checkpoint=True)
        if cp is not None:
            w = wave_of_checkpoint(plan, cp)
            pos = wave_ids.index(w)
            cursors = checkpoint_cursors(cp)
            done_ids = {c.stage_id for c in cursors if c.done}
            fits = [s for s in rows[w] if s.kind == "fit" and s.stage_id not in carried]
            boundary = cp.phase == "awaiting_lock" or (
                cp.phase == "stage_done" and all(s.stage_id in done_ids for s in fits))
            last_cursors = cursors
            if not boundary:
                resume = ({c.stage_id: c for c in cursors}, cp.phase)
            # 이미 끝난 단계 결과 읽기
            for s in plan.stages:
                if s.wave < w or (s.wave == w and boundary) or s.stage_id in carried:
                    self._read_done(ctx, s, state)
                elif s.wave == w and s.kind == "fit" and s.stage_id in done_ids:
                    self._read_done(ctx, s, state)
        blocked = any(g.outcome == "stop" for g in state.gates)
        while pos < len(wave_ids) and not blocked:
            w = wave_ids[pos]
            if not boundary:
                fits = [s for s in rows[w] if s.kind == "fit" and s.stage_id not in carried]
                if fits:
                    # 다시 고르는 단계는 이전 실행의 결과만 읽는다. 같은 차례의 다른 단계는 모두 가져온 것이라 여기 없다
                    past = self._past_stage(ctx, cont, fits)
                    last_cursors = self._run_wave(ctx, plan, fits, resume, state, model, builder, ledger, runner if past is None
                                                  else _ReplayRunner(ledger, past.records, past.origin_run_id, ctx.run_id,
                                                                     lambda: self._cancel_requested(ctx)), cctx, units, past)
                for s in rows[w]:
                    if s.kind == "validate" and s.stage_id not in carried:
                        self._run_validation(ctx, plan, s, state, model, builder, ledger, runner, cctx)
                resume = None
                if any(g.outcome == "stop" for g in state.gates):
                    blocked = True
                    break
            # Wave 경계: 다음 Wave가 있고 manual Lock이 확인되지 않았으면 멈춘다
            if pos + 1 < len(wave_ids):
                pending = self._unconfirmed_locks(ctx, plan, w, state, last_cursors)
                if pending:
                    already = cp is not None and boundary and cp.phase == "awaiting_lock" \
                        and wave_of_checkpoint(plan, cp) == w
                    return self._await_lock(ctx, plan, state, pending, last_cursors, write_checkpoint=not already)
            boundary = False
            pos += 1
        checks: list[tuple[str, str]] = []
        if plan.verify_profile is not None and not blocked:
            checks = self._run_lsdyna_check(ctx, plan, state, model, builder, ledger, cctx, units)
        # 고정 결과
        order = {s.stage_id: s.index for s in plan.stages}
        frozen = {
            "stage_results": [{"stage_id": sid, "sha256": sha} for sid, (_, sha)
                              in sorted(state.results.items(), key=lambda kv: order.get(kv[0], 0))],
            "gate_decisions": state.gates,
            "rank_summaries": state.ranks,
            "locks": [{"output": o, "lock_id": lid, "sha256": sha} for o, (lid, sha) in sorted(state.locks.items())],
            "validation_required": plan.validation_required,
        }
        if checks:   # GPU 최적화의 LS-DYNA 검증(고지 전용, 판정·Lock에 쓰지 않음)
            frozen["lsdyna_checks"] = [{"stage_id": sid, "sha256": sha} for sid, sha in checks]
        self._files.write_json_atomic(ctx.path("results/frozen_result.json"), frozen, kind="frozen_result")
        ctx.stage_id = None
        if blocked:
            final = RunStatus.GATE_BLOCKED
        elif any(g.outcome == "continue_with_warning" for g in state.gates):
            final = RunStatus.COMPLETED_WITH_WARNINGS
        else:
            final = RunStatus.SUCCEEDED
        ctx.commit(status=final, error_code=str(ErrorCode.GATE_FAILED) if blocked else None,
                   approval_state="none" if blocked else "pending",
                   events=(ctx.event(MessageCode.RUN_FINISHED, state=final.value),))
        return final

    # `plausibility.json`은 표시용 사본(리포트·실행 때 판정): 가져온 Stage의 확정 필요는 실행 자료로 다시 판정한다
    _CARRY_FILES = ("stage_result.json", "evaluations.json", "gate.json", "best_curves.csv", "locked_material.json",
                    "rank_summary.json", "lsdyna_check.json", PLAUSIBILITY_FILE, estimate_check.FILE)

    def _carry_in(self, ctx: _Ctx, plan: RunPlan, state: "_State", wave_ids: list[int]) -> int:
        """추가 탐색 실행 시작(stage17 B): 가져올 Stage의 이전 실행 결과·게이트·Lock(·확인 기록)을 이 실행 폴더로 복사하고
        상태에 넣는다. 반환 = 시작할 Wave 위치(추가 탐색 Stage의 Wave). 같은 내용으로 다시 복사해도 결과는 같다."""
        cont = plan.continuation
        assert cont is not None
        parent = cont.parent_run_id
        src_dir = dict(cont.carried)
        for st in sorted(plan.stages, key=lambda s: s.index):
            if st.stage_id not in src_dir:
                continue
            ctx.stage_id = st.stage_id
            src = f"runs/{parent}/{src_dir[st.stage_id]}"
            for name in self._CARRY_FILES:
                if self._files.exists(f"{src}/{name}"):
                    self._files.write_bytes_atomic(ctx.path(f"{st.result_dir}/{name}"),
                                                   self._files.read_bytes(f"{src}/{name}"), kind="carried_result")
            conf = lock_confirmation_path(parent, st.stage_id)
            if self._files.exists(conf):
                self._files.write_bytes_atomic(lock_confirmation_path(ctx.run_id, st.stage_id),
                                               self._files.read_bytes(conf), kind="lock_confirmation")
            events = [ctx.event(MessageCode.STAGE_STARTED, detail=f"이전 실행 {parent}에서 가져옴")]
            self._read_done(ctx, st, state)
            if st.kind == "fit":
                gate = decode(GateDecision, self._files.read_json(ctx.path(f"{st.result_dir}/gate.json")))
                state.gates.append(gate)
                events.append(ctx.event(MessageCode.GATE_DECIDED, detail=gate.outcome))
                lock_rel = ctx.path(f"{st.result_dir}/locked_material.json")
                if st.lock_output is not None and self._files.exists(lock_rel):
                    raw = self._files.read_bytes(lock_rel)
                    lock = LockedMaterialSet.from_json(json.loads(raw))
                    state.locks[f"{st.stage_id}.{st.lock_output}"] = (lock.lock_id, sha256_bytes(raw))
                    events.append(ctx.event(MessageCode.LOCK_WRITTEN, detail=lock.lock_id))
                events.append(ctx.event(MessageCode.STAGE_FINISHED,
                                        detail=f"carried gate={gate.outcome} (이전 실행 {parent})"))
            ctx.commit(events=tuple(events))
        ctx.stage_id = None
        target = next(s for s in plan.stages if s.stage_id == cont.stage_id)
        return wave_ids.index(target.wave)

    def _read_done(self, ctx: _Ctx, st: StagePlan, state: "_State") -> None:
        if st.kind == "fit":
            state.results[st.stage_id] = self._read_stage_result(ctx, st)
        elif st.kind == "validate":
            data = self._files.read_json(ctx.path(f"{st.result_dir}/rank_summary.json"))
            state.ranks = [decode(RankSummary, r) for r in data["rank_summaries"]]  # type: ignore[index]

    def _read_stage_result(self, ctx: _Ctx, st: StagePlan) -> tuple[StageResult, str]:
        data = self._files.read_bytes(ctx.path(f"{st.result_dir}/stage_result.json"))
        return decode(StageResult, json.loads(data)), sha256_bytes(data)

    # ================================================================ manual Lock 확정

    def _unconfirmed_locks(self, ctx: _Ctx, plan: RunPlan, wave: int, state: "_State",
                           cursors: tuple[StageCursor, ...] = ()) -> list[tuple[StagePlan, str, str]]:
        """그 Wave의 확정이 필요한 Stage(manual ∪ 물리 타당성 guard) 중 확인 파일(Lock sha 일치)이 없는 것
        (stage, lock_id, sha). guard = 판정 파일(`guard_lock_stages`) ∪ 실행 자료로 다시 판정(`_guard_recheck` — 추가
        탐색에서 가져온 Stage도). 확인 파일 검사는 `confirmation_valid`(이 실행 run_id — 가져온 Stage는 조상 실행
        run_id도, guard Stage는 사람 검토자·이유 필수, 조상 기록은 기록 당시 등급 ≥ 지금 요구 등급)."""
        out = []
        carried = plan.carried_ids()
        guard = list(guard_lock_stages(self._files, ctx.run_id, plan, wave))
        need: dict[str, str] = {}
        if plan.knowledge is not None:
            for s in plan.stages:
                if (s in guard or s.wave != wave or s.kind != "fit" or s.lock_confirmation != "auto"
                        or s.lock_output is None or f"{s.stage_id}.{s.lock_output}" not in state.locks):
                    continue
                grade = self._guard_recheck(ctx, plan, s, state, cursors)
                if grade is not None:
                    guard.append(s)
                    need[s.stage_id] = grade
        ancestors = run_ancestors(self._files, self._store, ctx.run_id) if carried else ()
        for st in manual_lock_stages(plan, wave) + tuple(sorted(guard, key=lambda s: s.index)):
            entry = state.locks.get(f"{st.stage_id}.{st.lock_output}")
            if entry is None:
                continue
            lid, sha = entry
            rel = lock_confirmation_path(ctx.run_id, st.stage_id)
            ok = False
            if self._files.exists(rel):
                try:
                    ok = confirmation_valid(self._files.read_json(rel), run_id=ctx.run_id, stage_id=st.stage_id,
                                            lock_id=lid, sha256=sha, need_reason=st in guard,
                                            ancestors=ancestors if st.stage_id in carried else (),
                                            need_grade=need.get(st.stage_id))
                except (MatfitError, ValueError):
                    ok = False
            if not ok:
                out.append((st, lid, sha))
        return out

    def _guard_recheck(self, ctx: _Ctx, plan: RunPlan, st: StagePlan, state: "_State",
                       cursors: tuple[StageCursor, ...]) -> str | None:
        """Lock을 쓴 auto Stage를 실행 자료로 다시 판정해 사람 확정이 필요하면 그 요구 등급(주의 이상), 필요 없으면 None
        (단계 22 K1 §5.6, fail closed — 판정할 자료를 못 읽거나 다시 내다 오류면 주의).
        `plausibility.json`은 보지 않는다: 계획 근거 + 기준값 ← 앞 Lock ← 이 Stage 최선(`stage_result.json`) + 그 Stage
        커서의 탐색 상자 — `_write_plausibility`와 같은 계산(`plan_guard_mode`, 등급은 `plan_guard_verdict`). 그래서
        Stage 끝 체크포인트 뒤·awaiting_lock 커밋 전에 멈춘 실행의 판정 파일을 고치거나 지워도 재개 때 확정 없이 지나가지 않는다.
        추가 탐색에서 가져온 Stage는 이 실행에 커서가 없으므로 그 결과를 만든 조상 실행의 마지막 체크포인트 상자로
        판정하고(`carried_box`, 못 찾으면 판정할 수 없음 — 서비스 `_box`와 같음), 가져온 판정 파일(조상의 Stage 끝
        판정 사본)이 주의 이상·`manual_by_guard`면 요구를 더한다(`carried_record_need` — 더하기만 함)."""
        carried = st.stage_id in plan.carried_ids()
        rec = carried_record_need(self._files, ctx.run_id, st.result_dir, st.stage_id) if carried else None
        try:
            assert plan.knowledge is not None and st.search is not None
            got = state.results.get(st.stage_id)
            if got is None or got[0].best_parameters is None:
                return join_needs(rec, "")
            if carried:
                box = carried_box(self._files, self._store, ctx.run_id, st.stage_id)
                if box is None:
                    return join_needs(rec, "")
            else:
                cur = next((c for c in cursors if c.stage_id == st.stage_id), None)
                if cur is None or cur.optimizer_state is None:
                    return join_needs(rec, "")
                box = box_of({"payload_json": cur.optimizer_state.payload_json})
            lock = self._lock_values(ctx, plan, st, state) if st.lock_source is not None else None
            args = (plan.knowledge, st.search, plan.baseline, lock, got[0].best_parameters, param_units(plan.units),
                    box)
            need = None
            if plan_guard_mode(*args) == "manual_by_guard":
                need = str(plan_guard_verdict(*args).worst)      # 요구 등급(주의 미만이면 join_needs가 주의로)
        except Exception:  # noqa: BLE001 - 다시 판정할 수 없으면 확정 필요(fail closed)
            return join_needs(rec, "")
        return join_needs(rec, need)

    def _received_lock(self, ctx: _Ctx, plan: RunPlan, st: StagePlan, state: "_State") -> LockedMaterialSet:
        """Stage가 받은 Lock(`knowledge_service.read_received_lock` — 서비스 판정과 같은 파일·sha 검사)."""
        src = st.lock_source
        assert src is not None
        return read_received_lock(self._files, ctx.run_id, src.kind, src.ref, src.sha256,
                                  {s.stage_id: s.result_dir for s in plan.stages},
                                  {o: sha for o, (_lid, sha) in state.locks.items()})

    def _lock_values(self, ctx: _Ctx, plan: RunPlan, st: StagePlan, state: "_State") -> ParameterSet:
        """Stage가 받은 Lock 값(`_load_lock`과 같은 파일·sha, 모델 검사 없이 값만)."""
        return self._received_lock(ctx, plan, st, state).values

    def _await_lock(self, ctx: _Ctx, plan: RunPlan, state: "_State", pending: list[tuple[StagePlan, str, str]],
                    cursors: tuple[StageCursor, ...], *, write_checkpoint: bool) -> RunStatus:
        first = pending[0][0]
        ctx.stage_id = first.stage_id
        ctx.status = RunStatus.AWAITING_LOCK
        events: list[NewEvent] = []
        ptr: CheckpointPointer | None = None
        if write_checkpoint:
            focus = next((c for c in cursors if c.stage_id == first.stage_id), None)
            state.seq += 1
            cp = RunCheckpoint(
                run_id=ctx.run_id, seq=state.seq, plan_hash=state.plan_hash, stage_index=first.index,
                stage_id=first.stage_id, phase="awaiting_lock", batch=(), completed_job_ids=(),
                optimizer_state=focus.optimizer_state if focus else None,
                budget_used=focus.budget_used if focus else 0,
                locks=tuple((o, lid, sha) for o, (lid, sha) in sorted(state.locks.items())),
                gate_decisions=tuple(state.gates), evaluations=focus.evaluations if focus else (),
                cursors=cursors)
            ref = self._files.write_json_atomic(ctx.path(f"checkpoints/{state.seq:06d}.json"), cp, kind="checkpoint")
            ptr = CheckpointPointer(state.seq, ref.path, ref.sha256)
            events.append(ctx.event(MessageCode.CHECKPOINT_COMMITTED, detail=f"awaiting_lock seq={state.seq}"))
        events += [ctx.event(MessageCode.LOCK_AWAITING, detail=lid, stage_id=st.stage_id) for st, lid, _ in pending]
        ctx.commit(status=RunStatus.AWAITING_LOCK, checkpoint=ptr, events=tuple(events))
        return RunStatus.AWAITING_LOCK

    # ================================================================ 체크포인트

    def _checkpoint_row(self, ctx: _Ctx, state: "_State", st: StagePlan, phase: str,
                        batch: tuple[Candidate, ...], opt_state: OptimizerState | None, budget: int,
                        evaluations: tuple[CandidateEvaluation, ...], cursors: tuple[StageCursor, ...],
                        completed: tuple[str, ...] = ()) -> None:
        state.seq += 1
        cp = RunCheckpoint(
            run_id=ctx.run_id, seq=state.seq, plan_hash=state.plan_hash, stage_index=st.index,
            stage_id=st.stage_id, phase=phase, batch=batch,  # type: ignore[arg-type]
            completed_job_ids=completed, optimizer_state=opt_state, budget_used=budget,
            locks=tuple((o, lid, sha) for o, (lid, sha) in sorted(state.locks.items())),
            gate_decisions=tuple(state.gates), evaluations=evaluations, cursors=cursors,
        )
        ref = self._files.write_json_atomic(ctx.path(f"checkpoints/{state.seq:06d}.json"), cp, kind="checkpoint")
        ctx.commit(checkpoint=CheckpointPointer(state.seq, ref.path, ref.sha256),
                   events=(ctx.event(MessageCode.CHECKPOINT_COMMITTED, detail=f"{phase} seq={state.seq}"),))

    def _wave_checkpoint(self, ctx: _Ctx, state: "_State", lives: list["_Live"], phase: str,
                         focus: "_Live | None" = None, completed: tuple[str, ...] = ()) -> None:
        """Wave 체크포인트: 최상위 필드는 focus(없으면 첫 미완료 Stage, 모두 끝났으면 마지막) 커서 값."""
        if focus is None:
            focus = next((lv for lv in lives if not lv.done), lives[-1])
        ctx.stage_id = focus.st.stage_id
        cursors = tuple(lv.cursor() for lv in lives)
        cur = next(c for c in cursors if c.stage_id == focus.st.stage_id)
        self._checkpoint_row(ctx, state, focus.st, phase, cur.batch, cur.optimizer_state, cur.budget_used,
                             cur.evaluations, cursors, completed)

    def _load_lock(self, ctx: _Ctx, plan: RunPlan, st: StagePlan, state: "_State",
                   model: MaterialModel, units: dict[str, str]) -> LockedMaterialSet:
        src = st.lock_source
        assert src is not None
        if src.kind == "internal" and src.ref not in state.locks:
            raise MatfitError(ErrorCode.LOCK_MISMATCH, f"앞 단계 확정값 {src.ref}가 아직 확정되지 않았다")
        lock = self._received_lock(ctx, plan, st, state)
        issues = verify_lock(lock, model, units)
        if issues:
            raise MatfitError(ErrorCode.LOCK_MISMATCH, "확정값 검사 실패", issues=issues)
        assert st.search is not None
        overlap = check_key_overlap(lock, st.search.keys)
        if overlap:
            raise MatfitError(ErrorCode.KEY_OVERLAP, "확정값 변수와 탐색 변수 겹침", issues=overlap)
        return lock

    def _requests(self, ctx: _Ctx, plan: RunPlan, st: StagePlan, candidate_id: str, params: ParameterSet,
                  models: dict[str, BuiltModel], model: MaterialModel, cctx: CardContext, ledger: _Ledger,
                  lock: LockedMaterialSet | None) -> list[EvalRequest]:
        by_rate: dict[str, MaterialState] = {}     # 시험 속도별(정적 static_e·동적 dynamic_e) 한 번씩 해석
        snapshots = plan.link_snapshots()
        out = []
        for case in st.cases:
            local = f"{st.stage_id}.{candidate_id}.{case.case_id}"
            job_id = f"{ctx.run_id}.{local}"
            ws = ctx.path(f"jobs/{local}")
            ledger.register(job_id, st.stage_id, candidate_id, case.case_id, ws)
            rate = stage_rate(case.test_id, st.lock_source, st.search.keys if st.search is not None else ()) \
                if st.kind == "fit" else material_rate(case.test_id)
            if rate not in by_rate:
                resolved = model.resolve(params, plan.material_modes, rate)
                by_rate[rate] = with_raw_cards(without_failure(resolved) if st.no_failure else resolved, plan.raw_cards)
            # 요청별 카드 컨텍스트: 스냅샷 연결 케이스(예: chit)는 시험 레시피 MID 기저(model.k와 같은 매핑)
            out.append(EvalRequest(job_id, models[case.case_id], by_rate[rate],
                                   case_card_context(cctx, case, snapshots),
                                   WorkspaceRef(ws),
                                   locked_keys=lock.keys if lock else (),
                                   lock_static_hash=lock.static_hash if lock else None,
                                   # 원본 카드는 글자 그대로 쓰므로 파손이 들었는지 다 알 수 없고 끌 수도 없다
                                   failure_off=st.no_failure and not plan.raw_cards))
        return out

    def _check_outcomes(self, outcomes: list[EvalOutcome]) -> None:
        if any(o.status == "cancelled" for o in outcomes):
            raise _Cancelled()
        for o in outcomes:
            if o.status == "failed" and o.error_code == ErrorCode.LICENSE_UNAVAILABLE:
                raise _RunFailed(ErrorCode.LICENSE_UNAVAILABLE, f"라이선스 재시도 초과: {o.job_id}")

    def _past_stage(self, ctx: _Ctx, cont: Continuation | None, fits: Sequence[StagePlan]) -> repick.PastStage | None:
        """이 차례가 다시 고르는 단계이면 이전 실행의 후보와 잡 기록, 아니면 None."""
        if cont is None or not cont.repick or [s.stage_id for s in fits] != [cont.stage_id]:
            return None
        parent = cont.parent_run_id
        origin = stage_origin_run(self._files, self._store, parent, cont.stage_id) or parent
        past = repick.past_stage(self._files, self._store, parent, origin, fits[0])
        if past is None:
            raise _RunFailed(ErrorCode.NOT_FOUND, f"이전 실행 {parent}에 단계 {cont.stage_id}의 결과가 없습니다")
        return past

    # ================================================================ Wave 실행기 (직렬 = Stage 1개 Wave)

    def _run_wave(self, ctx: _Ctx, plan: RunPlan, fits: list[StagePlan],
                  resume: tuple[dict[str, StageCursor], str] | None, state: "_State", model: MaterialModel,
                  builder: ModelBuilder, ledger: _Ledger, runner: "EvaluationRunner | _ReplayRunner", cctx: CardContext,
                  units: dict[str, str], past: repick.PastStage | None = None) -> tuple[StageCursor, ...]:
        cursors, phase = resume if resume is not None else ({}, "")
        ctx.planned = sum(s.max_evaluations for s in fits)
        lives: list[_Live] = []
        fresh: list[_Live] = []
        for st in fits:
            assert st.search is not None and st.objective is not None and st.gate is not None
            factory: OptimizerFactory = self._registry.get("optimizer", st.optimizer_ref)  # type: ignore[assignment,arg-type]
            cur = cursors.get(st.stage_id)
            if cur is not None and cur.done:
                assert cur.optimizer_state is not None
                lives.append(_Live(st, factory.restore(cur.optimizer_state), None, {}, {},
                                   list(cur.evaluations), cur.budget_used, (), True))
                continue
            lock = self._load_lock(ctx, plan, st, state, model, units) if st.lock_source else None
            models = {c.case_id: builder.build(c) for c in st.cases}
            obs: dict[str, ObservationSet] = {
                c.case_id: load_observation(self._files, ref.path, ref.sha256, case_id=c.case_id)
                for c, ref in zip(st.cases, st.observations)}
            if cur is None:
                opt = factory.create(st.search, st.seed, st.max_evaluations, st.stage_id) if past is None else \
                    factory.replay(st.search, st.seed, st.stage_id, past.candidates[:st.max_evaluations],  # type: ignore[attr-defined]
                                   carried_box(self._files, self._store, plan.continuation.parent_run_id, st.stage_id))  # type: ignore[union-attr]
                lv = _Live(st, opt, lock, models, obs, [], 0)
                fresh.append(lv)
            else:
                assert cur.optimizer_state is not None
                lv = _Live(st, factory.restore(cur.optimizer_state), lock, models, obs, list(cur.evaluations),
                           cur.budget_used, cur.batch if phase == "proposed" else ())
            lives.append(lv)
        ctx.done = sum(lv.budget for lv in lives)
        cont = plan.continuation
        for lv in fresh:
            ctx.stage_id = lv.st.stage_id
            ctx.commit(events=(ctx.event(MessageCode.STAGE_STARTED, detail=f"{lv.st.test_id} wave={lv.st.wave}"),))
            if cont is not None and lv.st.stage_id == cont.stage_id and (cont.notes or cont.repick):
                # 추가 탐색(stage17 B): 새 범위 판정을 모니터·리포트 "탐색 범위"에 남긴다
                head = f"추가 탐색: 이전 실행 {cont.parent_run_id}의 최적 후보 {cont.parent_candidate_id}에서 시작" if past is None else \
                    f"다시 고르기: 이전 실행 {cont.parent_run_id}이 푼 후보 {len(past.candidates)}개를 새 목표로 다시 계산(새 해석 없음)"
                ctx.commit(events=tuple(ctx.event(MessageCode.SEARCH_SHIFTED, detail=n)
                                        for n in (head, *map(plain_note, cont.notes))))
        base = plan.baseline
        pending = any(lv.batch for lv in lives)

        def merged(lv: _Live, c: Candidate) -> ParameterSet:
            return merge_with_lock(base, lv.lock, c.parameters) if lv.lock else base.merged(c.parameters)

        while True:
            if not pending:
                active = [lv for lv in lives if not lv.done and not lv.exhausted
                          and lv.budget < lv.st.max_evaluations]
                if not active:
                    break
                if self._cancel_requested(ctx):
                    raise _Cancelled()
                for lv in active:
                    lv.batch = tuple(lv.opt.ask(_ask_limit(lv.st, lv.budget)))
                    if not lv.batch:
                        lv.exhausted = True
                if not any(lv.batch for lv in lives):
                    break
                self._wave_checkpoint(ctx, state, lives, "proposed")
                for lv in lives:
                    if lv.batch:
                        ctx.commit(events=(ctx.event(MessageCode.BATCH_PROPOSED, stage_id=lv.st.stage_id,
                                                     detail=",".join(c.candidate_id for c in lv.batch)),))
            pending = False
            # 라운드의 모든 요청을 평가 실행기에 한 번에 넣는다. 같은 Wave의 Stage가 여럿이면 후보를 Stage마다 번갈아
            # 놓아(후보 하나의 케이스 잡은 붙여서) 한 Stage의 라운드가 다른 Stage를 오래 막지 않게 한다.
            reqs: list[EvalRequest] = []
            spans: list[tuple[_Live, Candidate, int, int]] = []
            for lv, c in _interleaved(lives):
                r = self._requests(ctx, plan, lv.st, c.candidate_id, merged(lv, c), lv.models, model, cctx,
                                   ledger, lv.lock)
                spans.append((lv, c, len(reqs), len(reqs) + len(r)))
                reqs.extend(r)
            board = _LiveBoard(self._files, ctx, reqs, spans, self._candidate_eval)
            ledger.on_outcome = board.add
            try:
                outcomes = runner.run(reqs)
            finally:
                ledger.on_outcome = None
            self._check_outcomes(outcomes)
            told: dict[int, list[CandidateEvaluation]] = {}
            for lv, c, a, b in spans:
                told.setdefault(id(lv), []).append(self._candidate_eval(ctx, lv, c, reqs[a:b], outcomes[a:b]))
            notes: list[tuple[str, str]] = []
            for lv in lives:
                batch_evals = told.get(id(lv))
                if not batch_evals:
                    continue
                lv.opt.tell(batch_evals)
                take = getattr(lv.opt, "take_notes", None)     # 탐색 범위 이동 기록(adaptive_lhs@3, stage15)
                if callable(take):
                    notes += [(lv.st.stage_id, str(n)) for n in take()]
                lv.evaluations.extend(batch_evals)
                lv.budget += len(lv.batch)
            ctx.done = sum(lv.budget for lv in lives)
            self._wave_checkpoint(ctx, state, lives, "told",
                                  completed=tuple(o.job_id for o in outcomes if o.status == "finished"))
            if notes:
                ctx.commit(events=tuple(ctx.event(MessageCode.SEARCH_SHIFTED, stage_id=sid, detail=n)
                                        for sid, n in notes))
            missing = [(lv, f"{ctx.run_id}.{local}", lv.unmeasured(ev)) for lv in lives for e in told.get(id(lv), ())
                       for local, ev in zip(e.job_ids, e.evaluations)]
            if any(why for _lv, _job, why in missing):
                ctx.commit(events=tuple(ctx.event(MessageCode.METRIC_MISSING, stage_id=lv.st.stage_id, job_id=job,
                                                  detail=why) for lv, job, why in missing if why))
            for lv in lives:
                lv.batch = ()
            for lv in lives:   # 예산을 다 쓴(또는 제안이 끝난) Stage는 라운드 끝에 index 순으로 마감
                if not lv.done and (lv.budget >= lv.st.max_evaluations or lv.exhausted):
                    self._finish_fit(ctx, plan, lv, lives, state, model, units, ledger)
        for lv in lives:
            if not lv.done:
                self._finish_fit(ctx, plan, lv, lives, state, model, units, ledger)
        return tuple(lv.cursor() for lv in lives)

    @staticmethod
    def _candidate_eval(ctx: _Ctx, lv: "_Live", c: Candidate, reqs: Sequence[EvalRequest],
                        outcomes: Sequence[EvalOutcome]) -> CandidateEvaluation:
        """후보 하나의 케이스별 결과 → 평가(라운드 끝 tell과 표시용 후보 단위 기록이 같은 계산을 쓴다)."""
        st = lv.st
        assert st.objective is not None
        evs: list[Evaluation] = []
        codes: list[str] = []
        for case, o in zip(st.cases, outcomes):
            if o.status == "finished" and o.result is not None:
                ev = evaluate(lv.obs[case.case_id], o.result, st.objective, lv.models[case.case_id].geometry.flexure)
                marks = tuple(f for f in o.result.quality_flags if f in FLAG_NOTES)     # 정적인지 의심되는 해석(테이프·굽힘)
                why = lv.unmeasured(ev)
                marks += (why,) if why else ()
                evs.append(replace(ev, notes=ev.notes + marks) if marks else ev)
            else:
                code = str(o.error_code or ErrorCode.INTERNAL)
                codes.append(code)
                evs.append(Evaluation(case.case_id, (), None, None, "not_evaluated", None, (code,)))
        local_ids = [r.job_id[len(ctx.run_id) + 1:] for r in reqs]
        return aggregate_candidate(c, local_ids, evs, codes)

    def _finish_fit(self, ctx: _Ctx, plan: RunPlan, lv: "_Live", lives: list["_Live"], state: "_State",
                    model: MaterialModel, units: dict[str, str], ledger: _Ledger) -> GateDecision:
        st = lv.st
        assert st.gate is not None and st.objective is not None
        ctx.stage_id = st.stage_id
        evaluations, budget, obs = lv.evaluations, lv.budget, lv.obs
        valid = [e for e in evaluations if e.status == "evaluated" and e.loss is not None]
        best = min(valid, key=lambda e: e.loss) if valid else None  # type: ignore[arg-type,return-value]
        result = StageResult(
            stage_id=st.stage_id, test_id=st.test_id,
            best_candidate_id=best.candidate_id if best else None,
            best_parameters=best.parameters if best else None,
            best_evaluations=best.evaluations if best else (),
            candidates=tuple(evaluations), budget_used=budget, budget_max=st.max_evaluations,
            status="completed" if best else "no_valid_candidate",
        )
        rd = ctx.path(st.result_dir)
        ref = self._files.write_json_atomic(f"{rd}/stage_result.json", result, kind="stage_result")
        self._files.write_json_atomic(f"{rd}/evaluations.json", list(evaluations), kind="evaluations")
        # 최적 후보 곡선(관측 타깃 + 해석)
        lines = ["case_id,source,x,y"]
        for case in st.cases:
            o = obs[case.case_id].target
            lines += [f"{case.case_id},observed,{_fmt(x)},{_fmt(y)}" for x, y in zip(o.x, o.y)]
            if best is not None:
                sim = ledger.result_of(f"{ctx.run_id}.{st.stage_id}.{best.candidate_id}.{case.case_id}")
                curve = sim.curve(st.objective.curve) if sim else None
                if curve is not None:      # 목적함수가 시간 정렬하면 평가와 같은 시작점으로 옮긴 곡선(이슈 88)
                    curve, _ = align_simulated(o, curve, st.objective)
                    lines += [f"{case.case_id},simulated,{_fmt(x)},{_fmt(y)}" for x, y in zip(curve.x, curve.y)]
        self._files.write_bytes_atomic(f"{rd}/best_curves.csv", ("\n".join(lines) + "\n").encode("utf-8"),
                                       kind="best_curves")
        state.results[st.stage_id] = (result, ref.sha256)
        decision = check_gate(result, st.gate)
        self._files.write_json_atomic(f"{rd}/gate.json", decision, kind="gate_decision")
        state.gates.append(decision)
        ctx.commit(events=(ctx.event(MessageCode.GATE_DECIDED, detail=decision.outcome),))
        if st.lock_output is not None and decision.lock_allowed:
            assert st.search is not None
            lock = make_lock(result, decision, st.lock_output, st.search.keys, model, units)
            lref = self._files.write_json_atomic(f"{rd}/locked_material.json", lock, kind="locked_material")
            state.locks[f"{st.stage_id}.{st.lock_output}"] = (lock.lock_id, lref.sha256)
            ctx.commit(events=(ctx.event(MessageCode.LOCK_WRITTEN, detail=lock.lock_id),))
        if plan.knowledge is not None:
            self._write_plausibility(ctx, plan, lv, best.parameters if best else None, rd)
        if best is not None and st.test_id in TAPE_TESTS:
            self._write_estimate_check(ctx, plan, lv, best.parameters, units, rd,
                                       locked=st.lock_output is not None and decision.lock_allowed)
        lv.done = True
        self._wave_checkpoint(ctx, state, lives, "stage_done", focus=lv)
        ctx.stage_id = st.stage_id
        ctx.commit(events=(ctx.event(MessageCode.STAGE_FINISHED, detail=f"{result.status} gate={decision.outcome}"),))
        return decision

    def _write_plausibility(self, ctx: _Ctx, plan: RunPlan, lv: "_Live", best: ParameterSet | None,
                            rd: str) -> None:
        """Stage 끝 물리 타당성 판정(계획 근거, 단계 22 K1 §5.5): 값 = 기준값 ← 앞 Lock ← 이 Stage 최선.
        `plausibility.json`을 원자적으로 쓰고 PLAUSIBILITY_CHECKED를 남긴다(결과 해시에는 넣지 않는다)."""
        st = lv.st
        values = stage_values(plan.baseline, lv.lock.values if lv.lock else None, best)
        try:
            box = box_of({"payload_json": lv.opt.snapshot().payload_json})
        except (AttributeError, TypeError, ValueError):
            box = {}
        verdict = stage_verdict(plan.knowledge, st.search, values.as_dict(), param_units(plan.units), box=box)
        rec = record_json(st.stage_id, verdict, st.lock_confirmation if st.lock_output is not None else "none")
        self._files.write_json_atomic(f"{rd}/{PLAUSIBILITY_FILE}", rec, kind="plausibility")
        ctx.commit(events=(ctx.event(MessageCode.PLAUSIBILITY_CHECKED,
                                     detail=f"worst={rec['worst']} findings={len(rec.get('findings', []))} "
                                            f"lock={rec['lock_mode']}"),))

    def _write_estimate_check(self, ctx: _Ctx, plan: RunPlan, lv: "_Live", best: ParameterSet, units: dict[str, str],
                              rd: str, *, locked: bool) -> None:
        """테이프 단계가 찾은 값과 같은 곡선에서 어림한 값의 견주기(표시용, 결과 해시에 넣지 않는다). 어림은 몇 초 걸려 케이스마다
        heartbeat를 보낸다. 어림하지 못하면 견주지 못한 까닭을 남기고 실행은 그대로 간다. 작업자의 자리를 잃었으면(heartbeat 실패)
        아무것도 쓰지 않는다."""
        lost = False

        def stopped() -> bool:
            nonlocal lost
            lost = True
            self._store.heartbeat(ctx.claim)
            cancelled = self._cancel_requested(ctx)
            lost = False
            return cancelled
        try:
            values = stage_values(plan.baseline, lv.lock.values if lv.lock else None, best)
            rec = estimate_check.check_stage(lv.st, {c: m.geometry for c, m in lv.models.items()}, lv.obs, values, units,
                                             locked=locked, stopped=stopped)
        except Exception as e:  # noqa: BLE001 - 알림일 뿐이라 실행을 멈추지 않는다
            if lost:
                return
            rec = estimate_check.missed_record(lv.st.stage_id, e)
        try:
            self._files.write_json_atomic(f"{rd}/{estimate_check.FILE}", rec, kind="estimate_check")
        except Exception:  # noqa: BLE001 - 위와 같다
            pass

    def _run_validation(self, ctx: _Ctx, plan: RunPlan, st: StagePlan, state: "_State", model: MaterialModel,
                        builder: ModelBuilder, ledger: _Ledger, runner: EvaluationRunner,
                        cctx: CardContext) -> None:
        ctx.stage_id = st.stage_id
        ctx.planned = len(st.cases)
        ctx.done = 0
        ctx.commit(events=(ctx.event(MessageCode.STAGE_STARTED, detail="validation"),))
        final = plan.baseline
        for fst in plan.stages:
            if fst.kind == "fit" and fst.stage_id in state.results:
                bp = state.results[fst.stage_id][0].best_parameters
                if bp is not None:
                    final = final.merged(bp)
        models = {c.case_id: builder.build(c) for c in st.cases}
        reqs = self._requests(ctx, plan, st, "c0001", final, models, model, cctx, ledger, None)
        outcomes = runner.run(reqs)
        self._check_outcomes(outcomes)
        ctx.done = len(outcomes)
        obs = {c.case_id: load_observation(self._files, ref.path, ref.sha256, case_id=c.case_id)
               for c, ref in zip(st.cases, st.observations)}
        by_case = {c.case_id: (c, o) for c, o in zip(st.cases, outcomes)}
        ranks: list[RankSummary] = []
        for cs in plan.comparison_sets:
            entries = []
            for c, o in by_case.values():
                if not in_comparison_set(c, cs):
                    continue
                geom = models[c.case_id].geometry.flexure
                curve_name = models[c.case_id].profile.curve
                observed = _metric_of(obs[c.case_id].target, cs.metric, geom)
                sim = o.result.curve(curve_name) if (o.status == "finished" and o.result) else None
                entries.append(RankEntry(rank_label(c, cs.set_id), observed, _metric_of(sim, cs.metric, geom)))
            group = ComparisonSet(cs.set_id, cs.condition_id, cs.metric, cs.better, tuple(entries),
                                  cs.tie_tolerance)
            ranks.append(compare_rank(group))
        state.ranks = ranks
        self._files.write_json_atomic(ctx.path(f"{st.result_dir}/rank_summary.json"),
                                      {"final_parameters": final, "rank_summaries": ranks},
                                      kind="rank_summary")
        self._checkpoint_row(ctx, state, st, "stage_done", (), None, len(outcomes), (), ())
        ctx.commit(events=(ctx.event(MessageCode.VALIDATION_FINISHED,
                                     detail=",".join(f"{r.set_id}:{r.status}" for r in ranks)),))


    # ================================================================ GPU 확정 카드 LS-DYNA 검증

    def _run_lsdyna_check(self, ctx: _Ctx, plan: RunPlan, state: "_State", model: MaterialModel,
                          builder: ModelBuilder, ledger: _Ledger, cctx: CardContext,
                          units: dict[str, str]) -> list[tuple[str, str]]:
        """fit Stage마다 확정(최적) 후보를 같은 덱으로 LS-DYNA 검증 프로필에서 다시 풀고 GPU 결과와 비교한다.
        결과는 고지만 한다(재최적화·카드 수정 없음). LS-DYNA 잡이 실패해도 실행은 실패시키지 않는다."""
        vp = plan.verify_profile
        assert vp is not None
        comps = self._registry.get("solver", vp.solver_ref).components(vp)  # type: ignore[attr-defined]
        runner = EvaluationRunner(comps, vp, self._files, self._clock, self._heartbeat_sleep(ctx),
                                  ledger, should_cancel=lambda: self._cancel_requested(ctx), slots=self._slots)
        targets: list[tuple[StagePlan, str, dict[str, BuiltModel], list[EvalRequest]]] = []
        for st in sorted(plan.stages, key=lambda s: s.index):
            res = state.results.get(st.stage_id)
            if st.kind != "fit" or res is None or res[0].best_candidate_id is None \
                    or res[0].best_parameters is None:
                continue
            best = res[0]
            lock = self._load_lock(ctx, plan, st, state, model, units) if st.lock_source else None
            params = merge_with_lock(plan.baseline, lock, best.best_parameters) if lock \
                else plan.baseline.merged(best.best_parameters)
            models = {c.case_id: builder.build(c) for c in st.cases}
            reqs = self._requests(ctx, plan, st, f"{best.best_candidate_id}{LSDYNA_CHECK_SUFFIX}", params, models,
                                  model, cctx, ledger, lock)
            targets.append((st, str(best.best_candidate_id), models, reqs))
        if not targets:
            return []
        ctx.stage_id = None
        ctx.planned = sum(len(r) for *_, r in targets)
        ctx.done = 0
        ctx.commit(events=(ctx.event(MessageCode.LSDYNA_CHECK_STARTED,
                                     detail=f"{vp.profile_id}: " + ",".join(f"{st.stage_id}.{cid}"
                                                                           for st, cid, _, _ in targets)),))
        outcomes = runner.run([r for *_, reqs in targets for r in reqs])
        if any(o.status == "cancelled" for o in outcomes):
            raise _Cancelled()
        ctx.done = len(outcomes)
        out: list[tuple[str, str]] = []
        pos = 0
        for st, cid, models, reqs in targets:
            assert st.objective is not None
            mine = outcomes[pos:pos + len(reqs)]
            pos += len(reqs)
            cases: list[CaseCheck] = []
            lines = ["case_id,solver,x,y"]
            for case, o in zip(st.cases, mine):
                geom = models[case.case_id].geometry.flexure
                obs = load_observation(self._files, *next((r.path, r.sha256) for c, r in
                                                         zip(st.cases, st.observations) if c.case_id == case.case_id),
                                       case_id=case.case_id)
                gpu = ledger.result_of(f"{ctx.run_id}.{st.stage_id}.{cid}.{case.case_id}")
                gcurve = gpu.curve(st.objective.curve) if gpu else None
                dyna = o.result if o.status == "finished" else None
                dcurve = dyna.curve(st.objective.curve) if dyna else None
                for name, c in (("gpu", gcurve), ("lsdyna", dcurve)):
                    if c is not None:
                        lines += [f"{case.case_id},{name},{_fmt(x)},{_fmt(y)}" for x, y in zip(c.x, c.y)]
                g_ev = evaluate(obs, gpu, st.objective, geom) if gpu else None
                d_ev = evaluate(obs, dyna, st.objective, geom) if dyna else None
                if dcurve is None:
                    cases.append(CaseCheck(case.case_id, "lsdyna_failed",
                                           str(o.error_code or ErrorCode.OUTPUT_MISSING),
                                           g_ev.loss if g_ev else None, None, None, metric_pairs(g_ev, d_ev)))
                elif gcurve is None:
                    cases.append(CaseCheck(case.case_id, "gpu_missing", "GPU 결과 없음", None,
                                           d_ev.loss if d_ev else None, None, metric_pairs(g_ev, d_ev)))
                else:
                    cases.append(CaseCheck(case.case_id, "compared", "", g_ev.loss if g_ev else None,
                                           d_ev.loss if d_ev else None, compare_curves(gcurve, dcurve),
                                           metric_pairs(g_ev, d_ev)))
            check = StageCheck(st.stage_id, st.test_id, cid, plan.profile.profile_id, vp.profile_id,
                               st.objective.curve, tuple(cases))
            rd = ctx.path(st.result_dir)
            self._files.write_bytes_atomic(f"{rd}/lsdyna_check_curves.csv", ("\n".join(lines) + "\n").encode("utf-8"),
                                           kind="lsdyna_check_curves")
            ref = self._files.write_json_atomic(f"{rd}/lsdyna_check.json", check, kind="lsdyna_check")
            out.append((st.stage_id, ref.sha256))
            ctx.stage_id = st.stage_id
            ctx.commit(events=(ctx.event(MessageCode.LSDYNA_CHECK_FINISHED, detail=check.summary()),))
        ctx.stage_id = None
        return out


@dataclass
class _Live:
    """Wave 실행 중인 fit Stage 하나의 가변 상태."""
    st: StagePlan
    opt: Optimizer
    lock: LockedMaterialSet | None
    models: dict[str, BuiltModel]
    obs: dict[str, ObservationSet]
    evaluations: list[CandidateEvaluation]
    budget: int
    batch: tuple[Candidate, ...] = ()
    done: bool = False
    exhausted: bool = False

    def cursor(self) -> StageCursor:
        return StageCursor(self.st.stage_id, self.batch, self.opt.snapshot(), self.budget,
                           tuple(self.evaluations), self.done)

    def unmeasured(self, ev: Evaluation) -> str:
        """테이프 시험만: 해석은 끝났는데 비교할 값을 계산하지 못한 이유. PKG 시험의 저장 결과는 그대로 둔다."""
        geo = self.models[ev.case_id].geometry
        if self.st.objective is None or (geo.tape is None and geo.dupont is None and geo.dupont_shear is None):
            return ""
        return unmeasured_reason(ev, self.st.objective)


def _ask_limit(st: StagePlan, used: int) -> int:
    """최적화기에 한 번에 청할 후보 수. 빈 칸 바로 채우기(`fill_slots`, 단계 36)면 남은 예산 전부 — 최적화기가 다음
    결과 없이 낼 수 있는 만큼(적응형 = 라운드 끝까지, 재중심 단계 = 1개)만 내고, 평가 실행기가 동시 해석 수를 지키며
    끝나는 대로 다음 잡을 넣는다. 계획 파일에 '한 회차의 해석 수'가 있으면 예전처럼 그 수씩."""
    left = st.max_evaluations - used
    return left if st.fill_slots else min(st.batch_size, left)


def _interleaved(lives: Sequence["_Live"]) -> list[tuple["_Live", Candidate]]:
    """Wave의 Stage별 제안 후보를 번갈아 늘어놓는다(Stage 1개면 제안 순서 그대로)."""
    out: list[tuple[_Live, Candidate]] = []
    for k in range(max((len(lv.batch) for lv in lives), default=0)):
        out += [(lv, lv.batch[k]) for lv in lives if k < len(lv.batch)]
    return out


class _LiveBoard:
    """라운드 안에서 후보의 케이스 잡이 모두 끝나면 그 후보의 평가를 `live/<stage>.json`에 바로 기록한다(표시용).

    모니터가 라운드 끝(tell)을 기다리지 않고 수렴 이력·곡선·파라미터를 후보마다 갱신하게 한다. 최적화기·체크포인트·
    결과 파일은 읽지 않으므로 재개·결과 바이트에 영향이 없다. 라운드마다 새로 쓰며, 모니터는 그 라운드에 제안됐지만
    아직 반영 안 된 후보만 이 파일에서 읽는다."""

    def __init__(self, files: ProjectFiles, ctx: _Ctx, reqs: Sequence[EvalRequest],
                 spans: Sequence[tuple["_Live", Candidate, int, int]],
                 evaluate_one: Callable[..., CandidateEvaluation]) -> None:
        self._files, self._ctx, self._reqs, self._spans, self._eval = files, ctx, reqs, spans, evaluate_one
        self._span_of = {reqs[j].job_id: k for k, (_, _, a, b) in enumerate(spans) for j in range(a, b)}
        self._got: dict[str, EvalOutcome] = {}
        self._done: set[int] = set()
        self._by_stage: dict[str, list[CandidateEvaluation]] = {}

    def add(self, outcome: EvalOutcome) -> None:
        k = self._span_of.get(outcome.job_id)
        if k is None or k in self._done:
            return
        self._got[outcome.job_id] = outcome
        lv, c, a, b = self._spans[k]
        reqs = self._reqs[a:b]
        if not all(r.job_id in self._got for r in reqs):
            return
        self._done.add(k)
        ce = self._eval(self._ctx, lv, c, reqs, [self._got[r.job_id] for r in reqs])
        rows = self._by_stage.setdefault(lv.st.stage_id, [])
        rows.append(ce)
        self._files.write_json_atomic(self._ctx.path(f"live/{lv.st.stage_id}.json"), list(rows), kind="evaluations")
        self._ctx.done += 1          # 진행 표시(이벤트 done_count)도 후보마다. 라운드 끝에 반영 수로 다시 맞춘다.


@dataclass
class _State:
    seq: int
    plan_hash: str
    locks: dict[str, tuple[str, str]]
    gates: list[GateDecision]
    results: dict[str, tuple[StageResult, str]] = None  # type: ignore[assignment]
    ranks: list[RankSummary] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.results is None:
            self.results = {}
        if self.ranks is None:
            self.ranks = []
