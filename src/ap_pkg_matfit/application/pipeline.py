"""Stage 1 → Lock → Stage 2 → 검증 파이프라인 (RunPlan 행을 순서대로 실행)."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Callable, Literal

from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.curves import (
    AxisKind, CurveSeries, FailureRule, feature_value, impact_features, metric_summary,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import canonical_json, sha256_bytes
from ap_pkg_matfit.domain.materials import (
    LockedMaterialSet, MaterialModel, ParameterSet, check_key_overlap, make_lock, merge_with_lock,
    verify_lock,
)
from ap_pkg_matfit.domain.objectives import (
    ComparisonSet, Evaluation, GateDecision, RankEntry, RankSummary, check_gate, compare_rank, evaluate,
)
from ap_pkg_matfit.domain.optimization import (
    Candidate, CandidateEvaluation, Optimizer, OptimizerFactory, OptimizerState, aggregate_candidate,
)
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.results import SimulationResult, StageResult
from ap_pkg_matfit.domain.specimens import ObservationSet

from ._codec import decode
from ._snapshot import load_plan, run_dir
from .evaluations import BuiltModel, EvalOutcome, EvalRequest, EvaluationRunner, ModelBuilder
from .events import MessageCode, NewEvent, RunStatus
from .ports import (
    CardContext, CheckpointPointer, Claim, Clock, JobHandle, JobRecord, JobState, ProfileCatalog,
    ProjectFiles, RunStore, RunUpdate, SimulationCase, SolverComponents, _cached_mesh_fingerprint,
)
from .project_service import load_observation
from .recipe_compiler import RunPlan, StagePlan
from .registry import Registry


@dataclass(frozen=True, slots=True)
class RunCheckpoint:
    run_id: str
    seq: int
    plan_hash: str
    stage_index: int
    stage_id: str
    phase: Literal["proposed", "told", "stage_done"]
    batch: tuple[Candidate, ...]
    completed_job_ids: tuple[str, ...]
    optimizer_state: OptimizerState | None
    budget_used: int
    locks: tuple[tuple[str, str, str], ...]          # (output, lock_id, sha256)
    gate_decisions: tuple[GateDecision, ...]
    evaluations: tuple[CandidateEvaluation, ...]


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
        if rec is None or rec.state != JobState.FINISHED or rec.input_fingerprint != fingerprint:
            return None
        if not rec.result_path or not self._ctx.files.exists(rec.result_path):
            return None
        result = self.result_of(job_id)
        self._ctx.commit(events=(self._ctx.event(MessageCode.JOB_REUSED, job_id=job_id, state="finished"),))
        return EvalOutcome(job_id, "finished", result, None, rec.attempt, fingerprint, reused=True)

    def prior(self, job_id: str) -> tuple[int, JobState, str] | None:
        """장애 전 기록된 마지막 시도 (attempt, state, fingerprint) — 재개 시 시도 번호 연속·조정용."""
        rec = self._records.get(job_id)
        return None if rec is None else (rec.attempt, rec.state, rec.input_fingerprint)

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
                                detail=f"attempt={attempt}"),)
            if ctx.waiting_license:
                status, ctx.waiting_license = RunStatus.RUNNING, False
        elif state == JobState.WAITING_LICENSE:
            events = (ctx.event(MessageCode.LICENSE_WAIT, job_id=job_id, state=state.value,
                                detail=f"attempt={attempt}"),)
            status, ctx.waiting_license = RunStatus.WAITING_LICENSE, True
        elif state == JobState.FINISHED:
            events = (ctx.event(MessageCode.JOB_FINISHED, job_id=job_id, state=state.value),)
        elif state in (JobState.FAILED, JobState.CANCELLED, JobState.UNKNOWN):
            detail = f"{code or ''} attempt={attempt}" + ("" if outcome is not None else " retry")
            events = (ctx.event(MessageCode.JOB_FAILED, job_id=job_id, state=state.value, detail=detail),)
        ctx.commit(status=status, jobs=(rec,), events=events)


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
            return feature_value(metric, None, impact_features(curve))
        return feature_value(metric, metric_summary(curve, geom, FailureRule()), None)
    except MatfitError:
        return None


class RunExecutor:
    def __init__(self, registry: Registry, files: ProjectFiles, store: RunStore, catalog: ProfileCatalog,
                 clock: Clock, sleep: Callable[[float], None]) -> None:
        self._registry = registry
        self._files = files
        self._store = store
        self._catalog = catalog
        self._clock = clock
        self._sleep = sleep

    # ================================================================ 진입

    def execute(self, claim: Claim) -> RunStatus:
        ctx = _Ctx(claim.run_id, claim, self._store, self._files, self._clock)
        state = self._store.load(claim.run_id)
        try:
            plan = load_plan(self._files, self._registry, self._catalog, claim.run_id, state.plan_hash)
        except MatfitError as e:
            return self._fail(ctx, e.code, e.message)
        resumed = state.last_checkpoint is not None or bool(state.jobs)
        ctx.commit(status=RunStatus.RUNNING,
                   events=(ctx.event(MessageCode.RUN_STARTED, state="running",
                                     detail=f"mode={plan.mode}" + (" resume" if resumed else "")),))
        cp: RunCheckpoint | None = None
        if state.last_checkpoint is not None:
            ptr = state.last_checkpoint
            cp = decode(RunCheckpoint, json.loads(self._files.read_bytes(ptr.path, ptr.sha256)))
            if cp.plan_hash != state.plan_hash:
                return self._fail(ctx, ErrorCode.HASH_MISMATCH, "체크포인트 계획 해시 불일치")
        try:
            if plan.mode == "model_only":
                return self._run_models(ctx, plan)
            return self._run_recipe(ctx, plan, cp, state.last_checkpoint.seq if state.last_checkpoint else 0)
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
        mats = sorted({la.material for la in plan.package.layers})
        return CardContext(plan.profile.solver_ref, U.REQUIRED_UNIT_SYSTEM,
                           tuple((m, i + 1) for i, m in enumerate(mats)))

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
        builder = ModelBuilder(self._registry, plan.package, plan.mesh)
        material = self._model(plan).resolve(plan.baseline)
        cctx = self._card_context(plan)
        ctx.planned = len(plan.stages)
        for st in plan.stages:
            if self._cancel_requested(ctx):
                raise _Cancelled()
            ctx.stage_id = st.stage_id
            built = builder.build(st.cases[0])
            target = ctx.path(f"{st.result_dir}/{built.model_id}")
            mesh = built.mesh
            self._files.write_json_atomic(f"{target}/model_summary.json", {
                "model_id": built.model_id, "fingerprint": built.fingerprint, "case": built.case,
                "setup": built.setup, "package": plan.package, "mesh_spec": plan.mesh,
                "mesh_fingerprint": _cached_mesh_fingerprint(mesh), "quality": mesh.quality, "checks": mesh.checks,
                "parts": mesh.parts, "layer_z": built.geometry.layer_z, "jigs": built.geometry.jigs,
                "flexure": built.geometry.flexure,
            }, kind="model_summary")
            sc = SimulationCase(built.model_id, built.case, built.setup, built.geometry, built.mesh,
                                material, cctx)
            comps.deck_builder.build(sc, built.setup.output_request, WorkspaceRef(target))
            ctx.done += 1
            ctx.commit(events=(ctx.event(MessageCode.MODEL_WRITTEN, detail=built.model_id),))
        ctx.stage_id = None
        ctx.commit(status=RunStatus.SUCCEEDED,
                   events=(ctx.event(MessageCode.RUN_FINISHED, state="succeeded"),))
        return RunStatus.SUCCEEDED

    # ================================================================ recipe

    def _run_recipe(self, ctx: _Ctx, plan: RunPlan, cp: RunCheckpoint | None, last_seq: int) -> RunStatus:
        comps = self._components(plan)
        model = self._model(plan)
        builder = ModelBuilder(self._registry, plan.package, plan.mesh)
        ledger = _Ledger(ctx)
        runner = EvaluationRunner(comps, plan.profile, self._files, self._clock, self._heartbeat_sleep(ctx),
                                  ledger, should_cancel=lambda: self._cancel_requested(ctx))
        cctx = self._card_context(plan)
        units = dict(plan.units)
        state = _State(seq=last_seq, plan_hash=plan.plan_hash(),
                       locks={o: (lid, sha) for o, lid, sha in (cp.locks if cp else ())},
                       gates=list(cp.gate_decisions) if cp else [])
        start = 0
        if cp is not None:
            start = cp.stage_index + 1 if cp.phase == "stage_done" else cp.stage_index
        # 이미 끝난 단계 결과 읽기
        for st in plan.stages[:start]:
            if st.kind == "fit":
                state.results[st.stage_id] = self._read_stage_result(ctx, st)
            elif st.kind == "validate":
                data = self._files.read_json(ctx.path(f"{st.result_dir}/rank_summary.json"))
                state.ranks = [decode(RankSummary, r) for r in data["rank_summaries"]]  # type: ignore[index]
        blocked = any(g.outcome == "stop" for g in state.gates)
        if not blocked:
            for st in plan.stages[start:]:
                resume = cp if (cp is not None and cp.stage_index == st.index and cp.phase != "stage_done") \
                    else None
                if st.kind == "fit":
                    decision = self._run_fit(ctx, plan, st, resume, state, comps, model, builder, ledger,
                                             runner, cctx, units)
                    if decision.outcome == "stop":
                        blocked = True
                        break
                elif st.kind == "validate":
                    self._run_validation(ctx, plan, st, state, model, builder, ledger, runner, cctx)
        # 고정 결과
        frozen = {
            "stage_results": [{"stage_id": sid, "sha256": sha} for sid, (_, sha) in state.results.items()],
            "gate_decisions": state.gates,
            "rank_summaries": state.ranks,
            "locks": [{"output": o, "lock_id": lid, "sha256": sha} for o, (lid, sha) in sorted(state.locks.items())],
            "validation_required": plan.validation_required,
        }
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

    def _read_stage_result(self, ctx: _Ctx, st: StagePlan) -> tuple[StageResult, str]:
        data = self._files.read_bytes(ctx.path(f"{st.result_dir}/stage_result.json"))
        return decode(StageResult, json.loads(data)), sha256_bytes(data)

    def _checkpoint(self, ctx: _Ctx, plan: RunPlan, state: "_State", st: StagePlan, phase: str,
                    batch: tuple[Candidate, ...], opt: Optimizer | None, budget: int,
                    evaluations: list[CandidateEvaluation], completed: tuple[str, ...] = ()) -> None:
        state.seq += 1
        cp = RunCheckpoint(
            run_id=ctx.run_id, seq=state.seq, plan_hash=state.plan_hash, stage_index=st.index,
            stage_id=st.stage_id, phase=phase, batch=batch,  # type: ignore[arg-type]
            completed_job_ids=completed, optimizer_state=opt.snapshot() if opt is not None else None,
            budget_used=budget,
            locks=tuple((o, lid, sha) for o, (lid, sha) in sorted(state.locks.items())),
            gate_decisions=tuple(state.gates), evaluations=tuple(evaluations),
        )
        ref = self._files.write_json_atomic(ctx.path(f"checkpoints/{state.seq:06d}.json"), cp, kind="checkpoint")
        ctx.commit(checkpoint=CheckpointPointer(state.seq, ref.path, ref.sha256),
                   events=(ctx.event(MessageCode.CHECKPOINT_COMMITTED, detail=f"{phase} seq={state.seq}"),))

    def _load_lock(self, ctx: _Ctx, plan: RunPlan, st: StagePlan, state: "_State",
                   model: MaterialModel, units: dict[str, str]) -> LockedMaterialSet:
        src = st.lock_source
        assert src is not None
        if src.kind == "internal":
            sid, _, output = src.ref.partition(".")
            source_stage = next(s for s in plan.stages if s.stage_id == sid)
            if src.ref not in state.locks:
                raise MatfitError(ErrorCode.LOCK_MISMATCH, f"Lock {src.ref}가 아직 확정되지 않았다")
            _, sha = state.locks[src.ref]
            raw = self._files.read_bytes(ctx.path(f"{source_stage.result_dir}/locked_material.json"), sha)
        else:
            raw = self._files.read_bytes(src.ref, src.sha256)
        lock = LockedMaterialSet.from_json(json.loads(raw))
        issues = verify_lock(lock, model, units)
        if issues:
            raise MatfitError(ErrorCode.LOCK_MISMATCH, "Lock 검증 실패", issues=issues)
        assert st.search is not None
        overlap = check_key_overlap(lock, st.search.keys)
        if overlap:
            raise MatfitError(ErrorCode.KEY_OVERLAP, "Lock 키와 탐색 키 겹침", issues=overlap)
        return lock

    def _requests(self, ctx: _Ctx, st: StagePlan, candidate_id: str, params: ParameterSet,
                  models: dict[str, BuiltModel], model: MaterialModel, cctx: CardContext, ledger: _Ledger,
                  lock: LockedMaterialSet | None) -> list[EvalRequest]:
        material = model.resolve(params)
        out = []
        for case in st.cases:
            local = f"{st.stage_id}.{candidate_id}.{case.case_id}"
            job_id = f"{ctx.run_id}.{local}"
            ws = ctx.path(f"jobs/{local}")
            ledger.register(job_id, st.stage_id, candidate_id, case.case_id, ws)
            out.append(EvalRequest(job_id, models[case.case_id], material, cctx, WorkspaceRef(ws),
                                   locked_keys=lock.keys if lock else (),
                                   lock_static_hash=lock.static_hash if lock else None))
        return out

    def _check_outcomes(self, outcomes: list[EvalOutcome]) -> None:
        if any(o.status == "cancelled" for o in outcomes):
            raise _Cancelled()
        for o in outcomes:
            if o.status == "failed" and o.error_code == ErrorCode.LICENSE_UNAVAILABLE:
                raise _RunFailed(ErrorCode.LICENSE_UNAVAILABLE, f"라이선스 재시도 초과: {o.job_id}")

    def _run_fit(self, ctx: _Ctx, plan: RunPlan, st: StagePlan, cp: RunCheckpoint | None, state: "_State",
                 comps: SolverComponents, model: MaterialModel, builder: ModelBuilder, ledger: _Ledger,
                 runner: EvaluationRunner, cctx: CardContext, units: dict[str, str]) -> GateDecision:
        assert st.search is not None and st.objective is not None and st.gate is not None
        ctx.stage_id = st.stage_id
        ctx.planned = st.max_evaluations
        factory: OptimizerFactory = self._registry.get("optimizer", st.optimizer_ref)  # type: ignore[assignment,arg-type]
        lock = self._load_lock(ctx, plan, st, state, model, units) if st.lock_source else None
        models = {c.case_id: builder.build(c) for c in st.cases}
        obs: dict[str, ObservationSet] = {
            c.case_id: load_observation(self._files, ref.path, ref.sha256) for c, ref in zip(st.cases, st.observations)}
        if cp is None:
            opt = factory.create(st.search, st.seed, st.max_evaluations, st.stage_id)
            evaluations: list[CandidateEvaluation] = []
            budget = 0
            pending_batch: tuple[Candidate, ...] = ()
            ctx.done = 0
            ctx.commit(events=(ctx.event(MessageCode.STAGE_STARTED, detail=st.test_id),))
        else:
            assert cp.optimizer_state is not None
            opt = factory.restore(cp.optimizer_state)
            evaluations = list(cp.evaluations)
            budget = cp.budget_used
            pending_batch = cp.batch if cp.phase == "proposed" else ()
            ctx.done = budget
        base = plan.baseline

        def merged(c: Candidate) -> ParameterSet:
            return merge_with_lock(base, lock, c.parameters) if lock else base.merged(c.parameters)

        while True:
            if pending_batch:
                batch = pending_batch
                pending_batch = ()
            else:
                if budget >= st.max_evaluations:
                    break
                if self._cancel_requested(ctx):
                    raise _Cancelled()
                batch = tuple(opt.ask(min(st.batch_size, st.max_evaluations - budget)))
                if not batch:
                    break
                self._checkpoint(ctx, plan, state, st, "proposed", batch, opt, budget, evaluations)
                ctx.commit(events=(ctx.event(MessageCode.BATCH_PROPOSED,
                                             detail=",".join(c.candidate_id for c in batch)),))
            reqs: list[EvalRequest] = []
            spans: list[tuple[Candidate, int, int]] = []
            for c in batch:
                r = self._requests(ctx, st, c.candidate_id, merged(c), models, model, cctx, ledger, lock)
                spans.append((c, len(reqs), len(reqs) + len(r)))
                reqs.extend(r)
            outcomes = runner.run(reqs)
            self._check_outcomes(outcomes)
            batch_evals: list[CandidateEvaluation] = []
            for c, a, b in spans:
                evs: list[Evaluation] = []
                codes: list[str] = []
                for case, o in zip(st.cases, outcomes[a:b]):
                    if o.status == "finished" and o.result is not None:
                        evs.append(evaluate(obs[case.case_id], o.result, st.objective,
                                            models[case.case_id].geometry.flexure))
                    else:
                        code = str(o.error_code or ErrorCode.INTERNAL)
                        codes.append(code)
                        evs.append(Evaluation(case.case_id, (), None, None, "not_evaluated", None, (code,)))
                local_ids = [r.job_id[len(ctx.run_id) + 1:] for r in reqs[a:b]]
                batch_evals.append(aggregate_candidate(c, local_ids, evs, codes))
            opt.tell(batch_evals)
            evaluations.extend(batch_evals)
            budget += len(batch)
            ctx.done = budget
            self._checkpoint(ctx, plan, state, st, "told", batch, opt, budget, evaluations,
                             completed=tuple(o.job_id for o in outcomes if o.status == "finished"))
        return self._finish_fit(ctx, plan, st, state, evaluations, budget, model, units, ledger, obs, opt)

    def _finish_fit(self, ctx: _Ctx, plan: RunPlan, st: StagePlan, state: "_State",
                    evaluations: list[CandidateEvaluation], budget: int, model: MaterialModel,
                    units: dict[str, str], ledger: _Ledger, obs: dict[str, ObservationSet],
                    opt: Optimizer) -> GateDecision:
        assert st.gate is not None and st.objective is not None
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
                if curve is not None:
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
        self._checkpoint(ctx, plan, state, st, "stage_done", (), opt, budget, evaluations)
        ctx.commit(events=(ctx.event(MessageCode.STAGE_FINISHED, detail=f"{result.status} gate={decision.outcome}"),))
        return decision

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
        reqs = self._requests(ctx, st, "c0001", final, models, model, cctx, ledger, None)
        outcomes = runner.run(reqs)
        self._check_outcomes(outcomes)
        ctx.done = len(outcomes)
        obs = {c.case_id: load_observation(self._files, ref.path, ref.sha256)
               for c, ref in zip(st.cases, st.observations)}
        by_case = {c.case_id: (c, o) for c, o in zip(st.cases, outcomes)}
        ranks: list[RankSummary] = []
        for cs in plan.comparison_sets:
            entries = []
            for c, o in by_case.values():
                if c.comparison_group != cs.set_id:
                    continue
                geom = models[c.case_id].geometry.flexure
                curve_name = models[c.case_id].profile.curve
                observed = _metric_of(obs[c.case_id].target, cs.metric, geom)
                sim = o.result.curve(curve_name) if (o.status == "finished" and o.result) else None
                entries.append(RankEntry(c.specimen_id, observed, _metric_of(sim, cs.metric, geom)))
            group = ComparisonSet(cs.set_id, cs.condition_id, cs.metric, cs.better, tuple(entries),
                                  cs.tie_tolerance)
            ranks.append(compare_rank(group))
        state.ranks = ranks
        self._files.write_json_atomic(ctx.path(f"{st.result_dir}/rank_summary.json"),
                                      {"final_parameters": final, "rank_summaries": ranks},
                                      kind="rank_summary")
        self._checkpoint(ctx, plan, state, st, "stage_done", (), None, len(outcomes), [])
        ctx.commit(events=(ctx.event(MessageCode.VALIDATION_FINISHED,
                                     detail=",".join(f"{r.set_id}:{r.status}" for r in ranks)),))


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
