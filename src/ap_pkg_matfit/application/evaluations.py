"""공용 모델 조립·평가 실행기 (README §6.1). Stage 1/2·검증·model_only·S9가 같은 경로를 쓴다."""
from __future__ import annotations

import dataclasses
import uuid
from collections import deque
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Callable, Iterable, Literal, Mapping, Protocol, Sequence

from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.curves import detect_failure
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import Geometry, PackageSpec, build_geometry
from ap_pkg_matfit.domain.hashing import content_hash
from ap_pkg_matfit.domain.labels import MESH_CHECK_KO, label
from ap_pkg_matfit.domain.materials import MaterialState
from ap_pkg_matfit.domain.mesh import MeshResult, MeshSpec, mesh_hexa
from ap_pkg_matfit.domain.pkg_mesh import resolve_mesh
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.domain.results import SimulationResult
from ap_pkg_matfit.domain.rig import RigMesh
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.domain.tests import MetricProfile, TestDefinition, TestSetup

from .ports import (
    CardContext, Clock, ExecutionProfile, JobHandle, JobSlots, JobSpec, JobState, ProjectFiles,
    RawResultRef, SimulationCase, SolverComponents, _cached_mesh_fingerprint,
)
from .recipe_links import link_card_context, link_for, snapshots_by_key
from .registry import Registry


@dataclass(frozen=True, eq=False, slots=True)
class BuiltModel:
    model_id: str
    case: CaseSpec
    setup: TestSetup
    geometry: Geometry
    mesh: MeshResult
    profile: MetricProfile
    fingerprint: str


def mesh_invalid(mesh: MeshResult) -> MatfitError:
    """통과하지 못한 메쉬 검사 → 오류. 글에는 검사의 한글 이름, `issues`의 path에는 검사 코드를 적는다."""
    bad = tuple(Issue(ErrorCode.MESH_INVALID, c.name, f"{c.detail} (한도 {c.limit})")
                for c in mesh.checks if not c.passed)
    return MatfitError(ErrorCode.MESH_INVALID, "메쉬 검사 실패: " + ", ".join(label(MESH_CHECK_KO, i.path) for i in bad),
                       issues=bad)


class ModelBuilder:
    """케이스 → (형상, 메쉬). `recipes`의 값은 모델을 확정 스냅샷에서 만드는 시험 레시피 연결
    (`RecipeLink.builds_model`, 예: CHIT 시험기 레시피)의 스냅샷이다. 그런 케이스는 연결 어댑터가 조립한다.
    사전의 키는 보지 않고 스냅샷의 (recipe_id, recipe_hash)로 찾는다(`recipe_links.snapshot_key`)."""

    def __init__(self, registry: Registry, package: PackageSpec, mesh_spec: MeshSpec,
                 recipes: Mapping[Any, Any] = MappingProxyType({}),
                 package_mesh: Callable[[PackageSpec], RigMesh] | None = None) -> None:
        self._registry = registry
        self._package = package
        self._spec = mesh_spec
        self._recipes = snapshots_by_key(recipes.values())
        self._package_mesh = package_mesh     # 단계 9: kind=imported 원본 메쉬 로더
        self._cache: dict[str, tuple[Geometry, MeshResult, str]] = {}

    @property
    def package(self) -> PackageSpec:
        return self._package

    @property
    def package_mesh(self) -> Callable[[PackageSpec], RigMesh] | None:
        return self._package_mesh

    def cached(self, key: str, make: Callable[[], tuple[Geometry, MeshResult, str]]
               ) -> tuple[Geometry, MeshResult, str]:
        """(형상, 메쉬, 지문)을 키로 한 번만 만든다(연결 어댑터 조립 경로도 같은 캐시)."""
        if key not in self._cache:
            self._cache[key] = make()
        return self._cache[key]

    def snapshot_for(self, case: CaseSpec) -> Any | None:
        """모델을 스냅샷에서 만드는 연결 케이스의 확정 스냅샷(플랜에 없으면 NOT_FOUND). 다른 시험은 None."""
        link = link_for(case)
        if link is None or not link.builds_model:
            return None
        rid, h = link.fields(case)
        r = self._recipes.get((rid or "", h or ""))
        if r is None:
            raise MatfitError(ErrorCode.NOT_FOUND,
                              f"케이스 {case.case_id}의 {link.label}가 플랜에 없다: {rid}@{(h or '')[:12]}")
        return r

    def card_context(self, base: CardContext, case: CaseSpec) -> CardContext:
        """케이스 카드 컨텍스트: 스냅샷 연결이면 그 스냅샷 기준(`RecipeLink.card_context`), 아니면 base."""
        link = link_for(case)
        if link is None or not link.builds_model:
            return base
        return link_card_context(link, base, self.snapshot_for(case))

    def build(self, case: CaseSpec) -> BuiltModel:
        test: TestDefinition = self._registry.get("test", case.test_id)  # type: ignore[assignment]
        issues = tuple(test.validate(case))
        if issues:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"케이스 {case.case_id} 검사 실패", issues=issues)
        setup = test.setup(case)
        profile = test.profile(case)
        link = link_for(case)
        if link is not None and link.builds_model:
            return link.build_model(self, case, setup, profile)
        spec = resolve_mesh(self._spec, case.pkg_mesh)          # 시험 레시피에서 고친 패키지 메쉬 크기
        key = content_hash({"setup": dataclasses.replace(setup, case_id=""),
                            "package": self._package, "mesh_spec": spec})

        def make() -> tuple[Geometry, MeshResult, str]:
            geo = build_geometry(self._package, setup)
            mesh = mesh_hexa(geo, spec)
            if not mesh.ok:
                raise mesh_invalid(mesh)
            return geo, mesh, content_hash({"key": key, "mesh": _cached_mesh_fingerprint(mesh)})

        geo, mesh, fp = self.cached(key, make)
        return BuiltModel("m-" + fp[:12], case, setup, geo, mesh, profile, fp)


@dataclass(frozen=True, eq=False, slots=True)
class EvalRequest:
    job_id: str
    model: BuiltModel
    material: MaterialState
    card_context: CardContext
    workspace: WorkspaceRef
    locked_keys: tuple[str, ...] = ()
    lock_static_hash: str | None = None
    failure_off: bool = False            # 재료의 파손을 모두 끈 입력(`SimulationResult.failure_off`에 적는다)


@dataclass(frozen=True, slots=True)
class EvalOutcome:
    job_id: str
    status: Literal["finished", "failed", "not_evaluated", "cancelled"]
    result: SimulationResult | None
    error_code: ErrorCode | None
    attempts: int
    input_fingerprint: str
    reused: bool = False
    detail: str = ""          # 실패 사유 한 줄(판독기·실행기 메시지). 표시 전용


class JobLedger(Protocol):
    def reusable(self, job_id: str, fingerprint: str) -> EvalOutcome | None: ...

    def record(self, job_id: str, state: JobState, attempt: int, fingerprint: str,
               handle: JobHandle | None = None, outcome: EvalOutcome | None = None) -> None: ...


def material_rate(test_id: str) -> str:
    """시험 → 재료 속도 구분(TestKind.rate): 충격 시험은 "dynamic"(dynamic_e), 그 밖(굽힘 등 준정적)은 "static"(static_e).
    모르는 시험은 "static". 최적화 파이프라인과 설계 스터디가 같이 쓴다."""
    k = TEST_KINDS.match(test_id)
    return k.rate if k is not None else "static"


def stage_rate(test_id: str, lock_source: object | None, keys: Iterable[str] = ()) -> str:
    """피팅 단계의 재료 속도 구분. `TestKind.rate_by_stage`인 시험은 앞 단계 확정값(`lock_source`)이 없는 단계에서 속도 항을 끄고
    ("static") 정적 값을 찾는다. 다만 그 단계가 속도 값(`rate_params`)을 함께 찾으면(`keys` = 찾는 키, 속도 항까지의 함께 맞춤) 속도
    항이 실려야 하므로 끄지 않는다. 다른 시험과 확정값이 있는 단계는 `material_rate`다."""
    k = TEST_KINDS.match(test_id)
    if k is not None and k.rate_by_stage and lock_source is None and not k.finds_rates(keys):
        return "static"
    return material_rate(test_id)


def _mid_card_context(solver_ref: str, package: PackageSpec) -> CardContext:
    """재료 키(층 재료 이름 정렬) → MID 1..n. 해석 덱과 발행 카드가 같은 매핑을 쓴다."""
    mats = sorted({la.material for la in package.layers})
    return CardContext(solver_ref, U.REQUIRED_UNIT_SYSTEM, tuple((m, i + 1) for i, m in enumerate(mats)))


def simulation_case(req: EvalRequest) -> SimulationCase:
    m = req.model
    return SimulationCase(
        job_id=req.job_id, case=m.case, setup=m.setup, geometry=m.geometry, mesh=m.mesh,
        material=req.material, card_context=req.card_context,
        locked_keys=req.locked_keys, lock_static_hash=req.lock_static_hash,
    )


_IN_FLIGHT = (JobState.STARTING, JobState.RUNNING, JobState.QUEUED, JobState.UNKNOWN)


@dataclass(slots=True)
class _Slot:
    index: int
    attempt: int
    handle: JobHandle
    workdir: WorkspaceRef


class EvaluationRunner:
    def __init__(self, components: SolverComponents, profile: ExecutionProfile, files: ProjectFiles,
                 clock: Clock, sleep: Callable[[float], None], ledger: JobLedger | None = None,
                 should_cancel: Callable[[], bool] = lambda: False, slots: JobSlots | None = None) -> None:
        """`slots`: PC 전체의 동시 해석 자리(단계 37). 주면 잡마다 솔버 실행 설정 ID를 키로 자리를 잡아야 제출하고,
        끝나면 놓는다 — 같은 설정을 쓰는 다른 실행·프로젝트와 '최대 동시 작업 수'를 나눠 쓴다. 없으면 이 실행 안에서만 센다."""
        self._c = components
        self._p = profile
        self._files = files
        self._clock = clock
        self._sleep = sleep
        self._ledger = ledger
        self._should_cancel = should_cancel
        self._slots = slots
        self._held: set[str] = set()
        # 자리 주인 이름 = 실행기마다 다른 접두어 + 잡 id(다른 실행·프로젝트에 같은 잡 id가 있어도 섞이지 않게)
        self._holder_prefix = f"{uuid.uuid4().hex[:12]}:"

    # -------------------------------------------------------------- PC 전체 자리(단계 37)

    def _slot_ttl(self) -> float:
        """자리 만료: 쥔 쪽이 연장하지 못하는 가장 긴 구간(라이선스 대기·원격 업로드)보다 넉넉히."""
        return max(2.0 * float(self._p.lease_s), 300.0)

    def _take_slot(self, job_id: str, force: bool = False) -> bool:
        if self._slots is None:
            return True
        ok = self._slots.acquire(self._p.profile_id, int(self._p.max_parallel_jobs),
                                 self._holder_prefix + job_id, self._slot_ttl(), force=force)
        if ok:
            self._held.add(job_id)
        return ok

    def _free_slot(self, job_id: str) -> None:
        if self._slots is not None and job_id in self._held:
            self._held.discard(job_id)
            self._slots.release(self._holder_prefix + job_id)

    def _renew_slots(self) -> None:
        if self._slots is not None and self._held:
            self._slots.renew(self._p.profile_id, [self._holder_prefix + j for j in sorted(self._held)],
                              self._slot_ttl())

    # -------------------------------------------------------------- 내부

    def _record(self, req: EvalRequest, state: JobState, attempt: int, fp: str,
                handle: JobHandle | None = None, outcome: EvalOutcome | None = None) -> None:
        if self._ledger is not None:
            self._ledger.record(req.job_id, state, attempt, fp, handle, outcome)

    def _finish(self, req: EvalRequest, fp: str, attempt: int, status: str,
                result: SimulationResult | None, code: ErrorCode | None,
                handle: JobHandle | None = None, detail: str = "") -> EvalOutcome:
        out = EvalOutcome(req.job_id, status, result, code, attempt, fp, detail=detail)  # type: ignore[arg-type]
        state = {"finished": JobState.FINISHED, "cancelled": JobState.CANCELLED}.get(status, JobState.FAILED)
        self._record(req, state, attempt, fp, handle, out)
        return out

    def _flush_notes(self) -> None:
        """실행기 감시 메모(선택 메서드 `drain_notes`, 단계 23 원격 HPC)를 ledger 선택 메서드 `note`로 넘긴다."""
        drain = getattr(self._c.executor, "drain_notes", None)
        if drain is None:
            return
        notes = drain()
        note = getattr(self._ledger, "note", None)
        if note is None:
            return
        for job_id, text in notes:
            note(job_id, text)

    def _note(self, job_id: str, text: str) -> None:
        """실행기 사유 한 줄을 감시 메모로(감시 메모를 내는 실행기에서만 — 로컬 실행기 기록은 그대로)."""
        note = getattr(self._ledger, "note", None)
        if text and note is not None and getattr(self._c.executor, "drain_notes", None) is not None:
            note(job_id, text)

    def _prior(self, job_id: str) -> tuple[int, JobState, str] | None:
        """이전 실행(장애 전)의 마지막 시도 (attempt, state, fingerprint). 선택적 ledger 메서드 `prior`."""
        fn = getattr(self._ledger, "prior", None)
        return fn(job_id) if fn is not None else None

    def _reconcile(self, req: EvalRequest, fp: str, attempt: int) -> EvalOutcome | None:
        """제출 기록 후 장애로 상태를 모르는 시도: 시도 폴더의 완료 출력이 판독되면 채택(재제출 없음).

        판독할 수 없으면 그 시도를 `unknown`으로 남기고 None(호출자가 새 시도 폴더로 제출)."""
        workdir = WorkspaceRef(f"{req.workspace.path}/attempt-{attempt:04d}")
        try:
            deck = self._c.deck_builder.build(simulation_case(req), req.model.setup.output_request, workdir)
            result = self._read(req, _Slot(-1, attempt, JobHandle(req.job_id, None, ""), workdir),
                                deck.output_mapping)
        except MatfitError:
            self._record(req, JobState.UNKNOWN, attempt, fp)
            return None
        return self._finish(req, fp, attempt, "finished", result, None)

    def _adopt(self, req: EvalRequest, index: int, fp: str, attempt: int, mappings: dict) -> _Slot | None:
        """장애 전 제출해 아직 끝나지 않은 원격 잡을 다시 붙잡는다(실행기 선택 메서드 `adopt(spec)`, 단계 21).
        같은 설계점을 다시 제출(중복 해석)하지 않으려는 것. 붙잡지 못하면 None(호출자가 새 시도로 제출)."""
        fn = getattr(self._c.executor, "adopt", None)
        if fn is None:
            return None
        workdir = WorkspaceRef(f"{req.workspace.path}/attempt-{attempt:04d}")
        try:
            deck = self._c.deck_builder.build(simulation_case(req), req.model.setup.output_request, workdir)
        except MatfitError:
            return None
        spec = JobSpec(req.job_id, workdir, deck, self._p.ncpu, self._p.memory, self._p.job_timeout_s, fp)
        handle = fn(spec)
        if handle is None:
            return None
        mappings[index] = deck.output_mapping
        self._take_slot(req.job_id, force=True)        # 이미 도는 잡: 한도를 넘어도 자리를 센다
        self._record(req, JobState.RUNNING, attempt, fp, handle)
        return _Slot(index, attempt, handle, workdir)

    def _read(self, req: EvalRequest, slot: _Slot, mapping) -> SimulationResult:
        raw = RawResultRef(req.job_id, slot.workdir, ())
        result = self._c.reader.read(raw, mapping)
        if result.termination != "normal":   # 조기 종료 등: 판정 불가(설계서 §4, S4.3) — 평가에 쓰지 않음
            raise MatfitError(ErrorCode.OUTPUT_MISSING,
                              f"{req.job_id}: 종료 {result.termination} {','.join(result.quality_flags)} → 판정 불가")
        if result.failure_source != "solver_flag":
            curve = result.curve(req.model.profile.curve)
            if curve is not None:
                failed, _ = detect_failure(curve, req.model.profile.failure_rule)
                result = dataclasses.replace(result, failure=failed,
                                             failure_source="force_drop" if failed else None)
        return dataclasses.replace(result, failure_off=True) if req.failure_off else result

    # -------------------------------------------------------------- 공개

    def run(self, requests: Sequence[EvalRequest]) -> list[EvalOutcome]:
        try:
            return self._run(requests)
        finally:
            for job_id in sorted(self._held):      # 예외로 끝나도 자리를 남기지 않는다
                self._free_slot(job_id)

    def _run(self, requests: Sequence[EvalRequest]) -> list[EvalOutcome]:
        n = len(requests)
        outcomes: list[EvalOutcome | None] = [None] * n
        fps = [simulation_case(r).input_fingerprint() for r in requests]
        pending: deque[int] = deque()
        attempts = [0] * n
        mappings: dict[int, object] = {}
        active: list[_Slot] = []
        for i, r in enumerate(requests):
            reused = self._ledger.reusable(r.job_id, fps[i]) if self._ledger is not None else None
            if reused is not None:
                outcomes[i] = dataclasses.replace(reused, reused=True)
                continue
            prior = self._prior(r.job_id)
            if prior is not None:
                p_attempt, p_state, p_fp = prior
                attempts[i] = p_attempt  # 재개 후 시도는 새 폴더(attempt+1)
                if p_fp == fps[i] and p_state in _IN_FLIGHT:
                    done = self._reconcile(r, fps[i], p_attempt)
                    if done is not None:
                        outcomes[i] = done
                        continue
                    slot = self._adopt(r, i, fps[i], p_attempt, mappings)
                    if slot is not None:
                        active.append(slot)
                        continue
            pending.append(i)
        license_retries = [0] * n
        cancelled = False
        limit = max(1, int(self._p.max_parallel_jobs))

        while pending or active:
            progressed = False
            waiting = False
            self._renew_slots()
            for slot in list(active):
                req = requests[slot.index]
                i = slot.index
                status = self._c.executor.poll(slot.handle)
                if status.state in (JobState.RUNNING, JobState.STARTING, JobState.QUEUED,
                                    JobState.WAITING_LICENSE):
                    waiting = True
                    continue
                progressed = True
                active.remove(slot)
                self._free_slot(req.job_id)
                if status.state == JobState.FINISHED:
                    try:
                        result = self._read(req, slot, mappings[i])
                    except MatfitError as e:
                        st = "failed" if e.code == ErrorCode.NUMERICAL_FAILURE else "not_evaluated"
                        outcomes[i] = self._finish(req, fps[i], slot.attempt, st, None, e.code, slot.handle,
                                                   e.message)
                    else:
                        outcomes[i] = self._finish(req, fps[i], slot.attempt, "finished", result, None,
                                                   slot.handle)
                    continue
                if status.state == JobState.CANCELLED:
                    outcomes[i] = self._finish(req, fps[i], slot.attempt, "cancelled", None,
                                               ErrorCode.CANCELLED, slot.handle)
                    continue
                code = status.error_code
                if code == ErrorCode.LICENSE_UNAVAILABLE:
                    license_retries[i] += 1
                    if license_retries[i] > self._p.license_max_retries:
                        outcomes[i] = self._finish(req, fps[i], slot.attempt, "failed", None, code,
                                                   slot.handle)
                    else:
                        self._record(req, JobState.WAITING_LICENSE, slot.attempt, fps[i], slot.handle)
                        self._flush_notes()
                        self._note(req.job_id, status.detail)
                        self._sleep(self._p.license_wait_s)
                        pending.appendleft(i)
                elif code == ErrorCode.SOLVER_TIMEOUT:
                    if attempts[i] < self._p.max_attempts:
                        self._record(req, JobState.FAILED, slot.attempt, fps[i], slot.handle)
                        self._sleep(self._p.backoff_s)
                        pending.appendleft(i)
                    else:
                        outcomes[i] = self._finish(req, fps[i], slot.attempt, "not_evaluated", None, code,
                                                   slot.handle)
                elif code == ErrorCode.OUTPUT_MISSING:
                    outcomes[i] = self._finish(req, fps[i], slot.attempt, "not_evaluated", None, code,
                                               slot.handle, status.detail)
                elif code == ErrorCode.NUMERICAL_FAILURE:
                    outcomes[i] = self._finish(req, fps[i], slot.attempt, "failed", None, code, slot.handle,
                                               status.detail)
                else:  # UNKNOWN 등: 분류 불가
                    outcomes[i] = self._finish(req, fps[i], slot.attempt, "failed", None,
                                               code or ErrorCode.INTERNAL, slot.handle, status.detail)
            self._flush_notes()

            if not cancelled and (pending or active) and self._should_cancel():
                cancelled = True
            if cancelled:
                for slot in active:
                    self._c.executor.cancel(slot.handle)
                    self._free_slot(requests[slot.index].job_id)
                    outcomes[slot.index] = self._finish(requests[slot.index], fps[slot.index],
                                                        slot.attempt, "cancelled", None,
                                                        ErrorCode.CANCELLED, slot.handle)
                active.clear()
                while pending:
                    i = pending.popleft()
                    outcomes[i] = EvalOutcome(requests[i].job_id, "cancelled", None, ErrorCode.CANCELLED,
                                              attempts[i], fps[i])
                break

            while pending and len(active) < limit:
                if self._should_cancel():
                    cancelled = True
                    break
                if not self._take_slot(requests[pending[0]].job_id):
                    waiting = True         # 같은 솔버 실행 설정의 다른 실행이 PC 전체 자리를 다 쓰는 중: 다음 조회 때 다시
                    break
                i = pending.popleft()
                req = requests[i]
                attempts[i] += 1
                attempt = attempts[i]
                workdir = WorkspaceRef(f"{req.workspace.path}/attempt-{attempt:04d}")
                try:
                    deck = self._c.deck_builder.build(simulation_case(req), req.model.setup.output_request,
                                                      workdir)
                except MatfitError as e:
                    self._free_slot(req.job_id)
                    outcomes[i] = self._finish(req, fps[i], attempt, "failed", None, e.code, detail=e.message)
                    progressed = True
                    continue
                mappings[i] = deck.output_mapping
                spec = JobSpec(req.job_id, workdir, deck, self._p.ncpu, self._p.memory,
                               self._p.job_timeout_s, fps[i])
                self._record(req, JobState.STARTING, attempt, fps[i])
                try:
                    handle = self._c.executor.submit(spec)
                except MatfitError as e:
                    self._free_slot(req.job_id)
                    outcomes[i] = self._finish(req, fps[i], attempt, "failed", None, e.code, detail=e.message)
                    progressed = True
                    continue
                self._record(req, JobState.RUNNING, attempt, fps[i], handle)
                active.append(_Slot(i, attempt, handle, workdir))
            self._flush_notes()
            if cancelled:
                continue
            if waiting and not progressed:
                self._sleep(self._p.poll_interval_s)
        return [o for o in outcomes]  # type: ignore[misc]
