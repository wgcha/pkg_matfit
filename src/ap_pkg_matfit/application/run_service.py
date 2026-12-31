"""실행 제출·상태·취소·재개 (UI·CLI 공용 진입점)."""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Iterable, Literal, Sequence

import numpy as np

from ap_pkg_matfit.domain.continuation import ContinueBox, plan_continue
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.fit_goals import FitGoal, goal_by_key, goal_of, judges_before_failure
from ap_pkg_matfit.domain.hashing import content_hash
from ap_pkg_matfit.domain.material_modes import failure_keys
from ap_pkg_matfit.domain.nondefault import NondefaultReport
from ap_pkg_matfit.domain.objectives import GateDecision
from ap_pkg_matfit.domain.results import StageResult
from ap_pkg_matfit.domain.refs import RunId
from ap_pkg_matfit.domain.rig import RigScene
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS

from .legacy_record import V1_RUN_MESSAGE, MigrationCache
from .nondefault import plan_flags as _plan_flags
from .nondefault import safe_plan_flags, snapshot_nondefault
from . import repick
from ._codec import decode
from ._snapshot import load_any_plan, load_plan, run_dir, run_mode, write_snapshot
from .events import TERMINAL, MessageCode, NewEvent, RunEvent, RunStatus
from .pipeline import (
    RunCheckpoint, carried_box, confirmation_valid, guard_lock_stages, lock_confirmation_path, manual_lock_stages,
    run_ancestors, stage_origin_run, wave_of_checkpoint,
)
from .ports import (
    Clock, ExecutionProfile, ProfileCatalog, ProjectFiles, PublishSpec, RecipeReader, RecipeSpec, RunStore, RunSummary,
    RunUpdate, WorkerLauncher,
)
from .case_names import current_names
from .project_service import ProjectManifest, ProjectService
from .recipe_combos import specimen_package
from .recipe_compiler import REPLAY_REF, Continuation, RecipeCompiler, RunPlan, StagePlan, stage_waves
from .registry import Registry
from .verify_plan import VerifyPlan
from .knowledge_service import GUARD_NOTE_REQUIRED, confirmation_block, guard_denial

if TYPE_CHECKING:
    from ap_pkg_matfit.domain.knowledge.catalog import KnowledgeBasis
    from ap_pkg_matfit.domain.knowledge.plausibility import Verdict

    from .knowledge_service import KnowledgeService

__all__ = ["RunRequest", "RunService", "ModelPreview", "StageRow", "stage_waves", "ContinueStage", "ContinuePreview",
           "RepickPreview"]

_RETRYABLE = {str(ErrorCode.LICENSE_UNAVAILABLE), str(ErrorCode.SOLVER_TIMEOUT)}
# Lock 확정 이유가 필요한 까닭(판정 등급과 별도, 단계 22 K1 §5.6)
GUARD_STAGE_NOTE = "실행 때 물리 타당성 판정으로 사람 확정이 필요해진 단계입니다"
UNJUDGED_NOTE = "물리 타당성을 판정할 수 없습니다"
_EVENT_PAGE = 1000
# 추가 탐색(stage17 B)을 시작할 수 있는 끝난 실행
_CONTINUABLE = (RunStatus.SUCCEEDED, RunStatus.COMPLETED_WITH_WARNINGS, RunStatus.GATE_BLOCKED)
REPICK_NEEDS_REVIEW = "다시 고른 결과는 자동으로 승인하지 않습니다. 6번 탭에서 검토하고 승인하세요"


def _to(label: str) -> str:
    """따옴표로 묶은 이름에 받침에 맞는 '으로/로'를 붙인다."""
    tail = (ord(label[-1]) - ord("가")) % 28 if "가" <= label[-1] <= "힣" else 0
    return f"'{label}'{'로' if tail in (0, 8) else '으로'}"               # 8 = ㄹ 받침


def _reviewed(publish: PublishSpec) -> PublishSpec:
    """사람이 검토하고 승인하는 내보내기 설정(내보낼 것은 그대로)."""
    return replace(publish, approval_mode="manual", preauthorization_policy=None)


def _unfinished(s: RunSummary) -> bool:
    """끝나지 않았거나(대기·실행 중·라이선스 대기·중단·Lock 확정 대기) 이어서 실행할 수 있는(`resume`이 받는 실패) 실행."""
    status = RunStatus(str(s.status))
    return status not in TERMINAL or (status == RunStatus.FAILED and s.error_code in _RETRYABLE)


@dataclass(frozen=True, slots=True)
class RunRequest:
    mode: Literal["recipe", "model_only"]
    recipe_path: str
    profile_id: str | None = None
    case_ids: tuple[str, ...] = ()
    parent_run_id: str | None = None
    # GPU 솔버 실행 설정로 최적화하면 확정 카드를 LS-DYNA로 검증해 차이를 고지한다(기본 포함, False면 생략)
    lsdyna_verify: bool = True


def _run_id(now_utc: str) -> str:
    digits = now_utc[:19].replace("-", "").replace(":", "")
    return f"run-{digits}Z-{uuid.uuid4().hex[:6]}"


@dataclass(frozen=True, slots=True)
class ModelPreview:
    """화면 표시용 메쉬: nodes (N,3), elements (M,8) 노드 행 인덱스, 요소별 part id, (part_id, 이름, 역할, 재료)."""
    model_id: str
    nodes: np.ndarray
    elements: np.ndarray
    element_part_ids: np.ndarray
    parts: tuple[tuple[int, str, str, str | None], ...]
    rig_scene: RigScene | None = None      # chit: 시험 레시피 fixed rig 파트(bbox 상자, 회색 배경용)


@dataclass(frozen=True, slots=True)
class ContinueStage:
    """추가 탐색할 수 있는 이전 실행의 fit Stage(최선 후보가 있는 것)."""
    stage_id: str
    test_id: str
    gate: str                   # 이전 게이트 결과(pass·warn·stop …, 없으면 "-")
    budget: int                 # 이전 예산
    best_candidate_id: str


@dataclass(frozen=True, slots=True)
class ContinuePreview:
    """추가 탐색 미리보기: 키별 이전 탐색 범위·최선값·새 범위·판정, 가져올 Stage, 기본 예산."""
    parent_run_id: str
    stage_id: str
    best_candidate_id: str
    budget: int
    box: ContinueBox
    carried: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RepickPreview:
    """다시 고르기 미리보기(계약 stage38-bend-goals §6): 쓸 후보와 뺀 후보 수, 지금 최적과 새 최적, 이어서 새로 푸는 단계."""
    run_id: str
    stage_id: str
    goal: str                                # 새 목표의 이름(`FitGoal.key`)
    used: int                                # 다시 계산하는 후보 수(새 해석 0회)
    skipped: int                             # 해석 결과가 없거나 읽을 수 없어 뺀 후보 수
    before: repick.PickedCandidate | None    # 지금 최적 후보(없던 실행이면 None)
    after: repick.PickedCandidate            # 새 목표로 고른 후보
    next_stages: tuple[str, ...]             # 새 확정값으로 이어서 해석하는 뒤 단계
    lsdyna_check: bool                       # GPU 실행이라 확정한 값을 LS-DYNA로도 확인한다(해석이 든다)
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _LockWave:
    """대기 Wave의 확정 대상(`RunService._lock_wave`)."""
    plan: "RunPlan"
    wave: int
    need: tuple["StagePlan", ...]          # 확정해야 다시 큐에 들어가는 Stage(index 순)
    guard_ids: frozenset[str]              # 그 가운데 manual이 아닌 것(물리 타당성 guard·파이프라인 대기): 이유 필수
    locks: dict[str, tuple[str, str]]


@dataclass(frozen=True, slots=True)
class StageRow:
    """동결 플랜의 Stage 행(UI 플로차트·Wave 표시용)."""
    stage_id: str
    index: int
    wave: int
    kind: str
    test_id: str
    lock_confirmation: str
    max_evaluations: int
    guard_lock: bool = False      # 물리 타당성 판정으로 자동 Lock이 수동 확정이 됨(단계 22 K1, plausibility.json)


class RunService:
    def __init__(self, registry: Registry, files: ProjectFiles, store: RunStore, catalog: ProfileCatalog,
                 recipes: RecipeReader, project_service: ProjectService, clock: Clock,
                 default_profile: str | None = None, launcher: WorkerLauncher | None = None,
                 project_root: str = "", links: object | None = None, *,
                 knowledge: "KnowledgeService | None" = None) -> None:
        # links: RecipeLinkService(연결 종류 → 확정 서비스). 컴파일러의 시험 레시피 연결 검사가 쓴다.
        # knowledge(단계 22 K1): 컴파일 때 카탈로그 한계·계획 근거, Lock 확정 때 물리 타당성 판정. 없으면 예전과 같다.
        self._knowledge = knowledge
        self._links = links
        self._migration = MigrationCache(files)     # v1 변환 기록(단계 18 D3 §4.8)
        self._registry = registry
        self._files = files
        self._store = store
        self._catalog = catalog
        self._recipes = recipes
        self._projects = project_service
        self._clock = clock
        self._default_profile = default_profile
        self._launcher = launcher
        self._root = project_root
        self._last_warnings: tuple[Issue, ...] = ()

    def _basis(self, project) -> "KnowledgeBasis | None":  # noqa: ANN001
        """지금 manifest 확정 분류 + 병합 카탈로그 → 계획 근거(분류가 없으면 None — 계획 바이트 불변)."""
        if self._knowledge is None or not project.material_families:
            return None
        return self._knowledge.basis_for(project)

    def _rate_starts(self, project) -> dict:  # noqa: ANN001
        """분류된 재료의 속도 항 참고값(`KnowledgeService.rate_starts`). 속도 항을 찾는 계획에만 쓰인다."""
        if self._knowledge is None or not project.material_families:
            return {}
        try:
            return self._knowledge.rate_starts(project)
        except MatfitError:
            return {}

    def _profile(self, recipe: RecipeSpec, profile_id: str | None) -> ExecutionProfile:
        # 설계서 §6: 프로그램 기본(build_app profile) → 프로젝트 기본 → 레시피 → 실행 요청의 명시적 오버라이드.
        # 머신 프로필 값·안전 한도는 카탈로그가 프로필 해석 때 적용한다.
        pid = profile_id or recipe.execution_profile or self._projects.load().default_profile \
            or self._default_profile
        if not pid:
            raise MatfitError(ErrorCode.INVALID_INPUT, "솔버 실행 설정이 정해지지 않았다")
        return self._catalog.execution(pid)

    def _compile(self, request: RunRequest) -> tuple[RecipeSpec, str, ExecutionProfile, RunPlan]:
        # 최적화·모델 생성만 받는다. 가상검증은 VerifyService.submit(단계 19) — verify RunPlan을 저장하면 worker가 못 읽는다
        if request.mode not in ("recipe", "model_only"):
            raise MatfitError(ErrorCode.INVALID_INPUT,
                              f"알 수 없는 실행 모드: {request.mode!r} (recipe·model_only, 가상검증은 VerifyService)",
                              issues=(Issue(ErrorCode.INVALID_INPUT, "mode", "recipe·model_only만"),))
        recipe, sha = self._recipes.read(request.recipe_path)
        profile = self._profile(recipe, request.profile_id)
        project = self._projects.load()
        services = getattr(self._links, "services", None) or {}
        compiler = RecipeCompiler(self._registry, project, self._catalog, self._files, services,
                                  knowledge=self._basis(project), rate_starts=self._rate_starts(project))
        plan = compiler.compile(recipe, profile, recipe_sha256=sha, mode=request.mode, case_ids=request.case_ids)
        self._last_warnings = compiler.warnings
        verify = self._verify_profile(profile, request)
        if verify is not None:
            plan = replace(plan, verify_profile=verify)
        return recipe, sha, profile, plan

    def compile_plan(self, recipe_path: str, profile_id: str | None = None, case_ids: Sequence[str] = (),
                     mode: Literal["recipe", "model_only"] = "recipe", lsdyna_verify: bool = True,
                     ) -> tuple[RunPlan, ExecutionProfile, tuple[Issue, ...]]:
        """제출 없이 `submit`과 같은 컴파일(단계 20 A2 §9.5): (계획, 실행 프로필, 경고 Issue). 컴파일 오류는 MatfitError
        (issues). 에이전트 `plan_validate`·`plan_draft`·`run_submit` 비용 추정이 쓴다."""
        _recipe, _sha, profile, plan = self._compile(RunRequest(mode, recipe_path, profile_id, tuple(case_ids),
                                                                lsdyna_verify=lsdyna_verify))
        return plan, profile, tuple(self._last_warnings)

    def plan_flags(self, plan: RunPlan) -> NondefaultReport:
        """계획의 `NONDEFAULT_*` 플래그(§9.7.2, 지금 프로젝트 기준). 계산이 실패하면 플래그 없음 + `error`."""
        return safe_plan_flags(lambda: _plan_flags(plan, self._projects.load(), self._catalog, self._registry,
                                                   self._projects.auto_end_time))

    def _freeze_nondefault(self, run_id: str, plan: RunPlan, project: object) -> None:
        """제출 때 `runs/<id>/snapshot/nondefault.json`(GUI·CLI·에이전트 실행 모두). 실패해도 제출을 막지 않는다."""
        snapshot_nondefault(self._files, run_id, lambda: _plan_flags(
            plan, project, self._catalog, self._registry, self._projects.auto_end_time))  # type: ignore[arg-type]

    def compile_models(self, recipe_path: str, case_ids: Sequence[str]) -> RunPlan:
        """제출 없이 model_only 계획만 컴파일한다(굽힘 시험 레시피 확정이 같은 패키지·메쉬·케이스 검사를 쓰도록)."""
        return self._compile(RunRequest("model_only", recipe_path, case_ids=tuple(case_ids)))[3]

    def _verify_profile(self, profile: ExecutionProfile, request: RunRequest) -> ExecutionProfile | None:
        """GPU 솔버 실행 설정 최적화(recipe)면 확정 카드 LS-DYNA 검증용 솔버 실행 설정을 해석한다. 미포함 선택·CPU 프로필이면 None."""
        if request.mode != "recipe" or profile.solver_mode != "gpu" or not request.lsdyna_verify:
            return None
        vid = profile.verify_profile
        if not vid:
            raise MatfitError(ErrorCode.INVALID_INPUT,
                              f"GPU 솔버 실행 설정 {profile.profile_id}에 LS-DYNA 검증용 솔버 실행 설정이 없다: 솔버 실행 설정에서 지정하거나 "
                              "'LS-DYNA 검증 포함'을 끄세요")
        verify = self._catalog.execution(vid)
        if verify.solver_mode == "gpu" or verify.solver_ref != profile.solver_ref:
            raise MatfitError(ErrorCode.INVALID_INPUT,
                              f"LS-DYNA 검증용 솔버 실행 설정 {vid}는 {profile.solver_ref} CPU(SMP·MPP) 솔버 실행 설정이어야 한다")
        return verify

    def submit(self, request: RunRequest) -> RunId:
        recipe, sha, profile, plan = self._compile(request)
        project = self._projects.load()
        now = self._clock.now_utc()
        run_id = _run_id(now)
        write_snapshot(self._files, run_id, recipe=recipe, recipe_sha256=sha, recipe_path=request.recipe_path,
                       profile=profile, project=project, plan=plan, mode=request.mode,
                       case_ids=request.case_ids, parent_run_id=request.parent_run_id, created_utc=now)
        self._freeze_nondefault(run_id, plan, project)
        fingerprint = content_hash({"recipe_sha256": sha, "project": project,
                                    "observations": [r for s in plan.stages for r in s.observations]})
        self._store.create_run(run_id, plan.plan_hash(), fingerprint, request.parent_run_id)
        return RunId(run_id)

    def _block_v1(self, run_id: RunId | str) -> None:
        """v1에서 변환한 실행(변환 기록 `migration.json`의 runs_v1)은 보기만 된다(단계 18 D3 §4.8) → INVALID_STATE."""
        record = self._migration.get()
        if record is not None and str(run_id) in record.runs_v1:
            raise MatfitError(ErrorCode.INVALID_STATE, V1_RUN_MESSAGE)

    def resume(self, run_id: RunId) -> None:
        self._block_v1(run_id)
        st = self._store.load(run_id)
        if self.run_mode(run_id) == "verify":       # 가상검증(단계 19 §4.5): 실패·취소·미실행 칸만 다시 푼다
            if st.status in (RunStatus.INTERRUPTED, RunStatus.FAILED, RunStatus.CANCELLED,
                             RunStatus.COMPLETED_WITH_WARNINGS):
                self._store.requeue(run_id)
                return
            if st.status == RunStatus.SUCCEEDED:
                raise MatfitError(ErrorCode.INVALID_STATE, "다시 풀 칸이 없다")
            raise MatfitError(ErrorCode.INVALID_STATE, f"재개할 수 없는 상태: {st.status}")
        if st.status == RunStatus.INTERRUPTED or (
                st.status == RunStatus.FAILED and st.error_code in _RETRYABLE):
            self._store.requeue(run_id)
            return
        raise MatfitError(ErrorCode.INVALID_STATE, f"재개할 수 없는 상태: {st.status}")

    def _frozen_plan(self, run_id: str) -> RunPlan:
        return load_plan(self._files, self._registry, self._catalog, run_id, self._store.load(run_id).plan_hash)

    def run_mode(self, run_id: RunId) -> str:
        """실행 종류(`manifest.json`의 mode: recipe·model_only·verify). 못 읽으면 ""."""
        return run_mode(self._files, str(run_id))

    def stage_table(self, run_id: RunId) -> tuple[StageRow, ...]:
        """제출 때 동결한 계획의 Stage 행(index 순). 실행이 없으면 NOT_FOUND. 가상검증 실행은 ()."""
        if self.run_mode(run_id) == "verify":
            self._store.load(str(run_id))       # 없으면 NOT_FOUND
            return ()
        plan = self._frozen_plan(str(run_id))
        recompute = self._store.load(str(run_id)).status == RunStatus.AWAITING_LOCK
        guard = {s.stage_id for w in {s.wave for s in plan.stages}
                 for s in self._guard_stages(str(run_id), plan, w, recompute=recompute)}
        if recompute:       # 안전망: 파이프라인이 실제로 기다리는 auto Lock Stage도 확정 줄(guard)이 된다
            guard |= {s.stage_id for s in self._awaited_stages(str(run_id), plan) if s.lock_confirmation != "manual"}
        return tuple(StageRow(s.stage_id, s.index, s.wave, s.kind, s.test_id, s.lock_confirmation,
                              s.max_evaluations, s.stage_id in guard) for s in plan.stages)

    def _awaited_ids(self, rid: str) -> tuple[str, ...]:
        """파이프라인이 기다린다고 알린 Stage: 마지막 LOCK_AWAITING 묶음(`_await_lock`이 한 커밋에 쓴다)."""
        group: list[str] = []
        prev = False
        after = 0
        while True:
            batch = self._store.events(rid, after, _EVENT_PAGE)
            for e in batch:
                if str(e.message_code) == MessageCode.LOCK_AWAITING:
                    if not prev:
                        group = []
                    if e.stage_id and e.stage_id not in group:
                        group.append(e.stage_id)
                    prev = True
                else:
                    prev = False
            if len(batch) < _EVENT_PAGE:
                return tuple(group)
            after = batch[-1].seq

    def _awaited_stages(self, rid: str, plan: RunPlan, wave: int | None = None) -> tuple[StagePlan, ...]:
        """대기 중인 실행에서 파이프라인이 실제로 기다리는(LOCK_AWAITING) Lock fit Stage(index 순, `wave`가 있으면 그
        Wave만). 서비스 판정과 어긋나도(§5.6 안전망) 모니터·`confirm_lock`이 이 Stage를 확정 대상으로 본다."""
        ids = set(self._awaited_ids(rid))
        return tuple(s for s in plan.stages if s.stage_id in ids and s.kind == "fit" and s.lock_output is not None
                     and (wave is None or s.wave == wave))

    def _guard_stages(self, rid: str, plan: RunPlan, wave: int, *, recompute: bool = True) -> tuple[StagePlan, ...]:
        """그 Wave에서 물리 타당성 때문에 사람 확정이 필요한 auto Lock Stage(단계 22 K1, fail closed): 판정 파일
        (`guard_lock_stages` — 못 읽음·어긋남·빠짐도 확정 필요) ∪ Lock을 쓴 Stage를 실행 자료로 다시 판정한 것
        (`KnowledgeService.plan_guard_required` — 판정 파일을 고쳐도 빠지지 않음, 추가 탐색에서 가져온 Stage도)."""
        out = list(guard_lock_stages(self._files, rid, plan, wave))
        if recompute and self._knowledge is not None and plan.knowledge is not None:
            for s in plan.stages:
                if (s in out or s.wave != wave or s.kind != "fit" or s.lock_confirmation != "auto"
                        or s.lock_output is None
                        or not self._files.exists(f"{run_dir(rid)}/{s.result_dir}/locked_material.json")):
                    continue
                if self._knowledge.plan_guard_required(rid, s.stage_id):
                    out.append(s)
        return tuple(sorted(out, key=lambda s: s.index))

    def lock_verdict(self, run_id: RunId, stage_id: str) -> "Verdict | None":
        """Lock 확정 창의 판정(지금 근거 + 원인). 분류·카탈로그가 없으면 None."""
        if self._knowledge is None:
            return None
        return self._knowledge.check_stage(str(run_id), stage_id)

    def value_verdict(self, run_id: RunId, stage_id: str, values: dict[str, float]) -> "Verdict | None":
        """모니터 파라미터 카드의 등급 판정(계획 근거, 원인 없음). 계획 근거가 없으면 None."""
        if self._knowledge is None:
            return None
        return self._knowledge.grade_details(str(run_id), stage_id, values)

    def _lock_wave(self, rid: str) -> "_LockWave":
        """대기 Wave의 확정 대상: manual ∪ guard(판정 파일·다시 판정) ∪ 파이프라인이 기다리는 Stage(LOCK_AWAITING)."""
        st = self._store.load(rid)
        if st.status != RunStatus.AWAITING_LOCK:
            raise MatfitError(ErrorCode.INVALID_STATE, f"결과 확정 대기 상태가 아니다: {st.status}")
        if st.last_checkpoint is None:
            raise MatfitError(ErrorCode.INVALID_STATE, "대기 중간 저장 지점이 없다")
        ptr = st.last_checkpoint
        cp: RunCheckpoint = decode(RunCheckpoint, json.loads(self._files.read_bytes(ptr.path, ptr.sha256)))
        plan = self._frozen_plan(rid)
        wave = wave_of_checkpoint(plan, cp)
        manual = manual_lock_stages(plan, wave)
        extra = {s.stage_id for s in (*self._guard_stages(rid, plan, wave), *self._awaited_stages(rid, plan, wave))
                 if s not in manual}
        need = manual + tuple(s for s in plan.stages if s.stage_id in extra)
        return _LockWave(plan, wave, need, frozenset(extra), {o: (lid, sha) for o, lid, sha in cp.locks})

    def _judge(self, rid: str, stage_id: str) -> "tuple[Verdict | None, str]":
        """사람 확정 지점의 판정(지금 근거)과 판정할 수 없는 이유(`KnowledgeService.judge_stage` — 판정 불가 단일 상태,
        §5.6). 분류·카탈로그가 없으면 (None, "")."""
        if self._knowledge is None:
            return None, ""
        try:
            return self._knowledge.judge_stage(rid, stage_id)
        except Exception as e:  # noqa: BLE001 - 판정할 수 없음
            return None, f"판정 중 오류({type(e).__name__})"

    def _note_need(self, rid: str, stage: StagePlan, guard_ids: frozenset[str],
                   problem: str | None = None) -> tuple[str, bool]:
        """판정 등급(`guard_denial`)과 별도로 확정 이유가 필요한 까닭과 사람만인가(§5.6): 판정할 수 없음(`_judge` — 받은
        Lock·최선을 못 읽음, 판정 오류, 계획 근거 다시 판정 오류; manual Stage도) → 이유 + 사람만, 파이프라인이 물리
        타당성 때문에 기다리는 auto Lock Stage → 이유 + 사람만(파이프라인 `confirmation_valid`가 guard Stage에 사람
        검토자·이유를 요구 — 지금 근거 판정이 정상이어도). `problem`이 None이면 여기서 판정한다."""
        if problem is None:
            problem = self._judge(rid, stage.stage_id)[1]
        if problem:
            return f"{UNJUDGED_NOTE} — {problem}", True
        if stage.stage_id in guard_ids:
            return GUARD_STAGE_NOTE, True
        return "", False

    def lock_targets(self, run_id: RunId) -> tuple[str, ...]:
        """대기 Wave에서 확정해야 다시 큐에 들어가는 Stage(manual ∪ guard ∪ 파이프라인이 기다리는 Stage, index 순 —
        `confirm_lock`과 같은 목록). 대기 중이 아니면 ()."""
        try:
            return tuple(s.stage_id for s in self._lock_wave(str(run_id)).need)
        except MatfitError:
            return ()

    def lock_note_reason(self, run_id: RunId, stage_id: str) -> str:
        """Lock 확정 창: 판정 등급과 별도로 이유가 필요한 까닭(guard Stage·판정할 수 없음, `confirm_lock`과 같은 규칙).
        대기 중이 아니거나 대상이 아니거나 필요 없으면 ""."""
        rid = str(run_id)
        try:
            lw = self._lock_wave(rid)
        except MatfitError:
            return ""
        stage = next((s for s in lw.plan.stages if s.stage_id == stage_id and s.wave == lw.wave), None)
        return "" if stage is None else self._note_need(rid, stage, lw.guard_ids)[0]

    def confirm_lock(self, run_id: RunId, stage_id: str, reviewer: str, note: str = "") -> RunSummary:
        """`awaiting_lock` 실행의 대기 Wave Lock을 확인한다(확정 기록에 이 실행 `run_id`). 대기 Wave의 확정 대상
        (manual ∪ 물리 타당성 guard ∪ 파이프라인이 기다리는 Stage)이 모두 유효하게 확인되면(`confirmation_valid` —
        파이프라인과 같은 검사, 가져온 Stage는 조상 실행 기록도) 실행을 다시 큐에 넣는다(세대 번호 증가, 워커가 다음
        Wave부터 이어 간다)."""
        rid = str(run_id)
        st = self._store.load(rid)
        if st.status != RunStatus.AWAITING_LOCK:
            raise MatfitError(ErrorCode.INVALID_STATE, f"결과 확정 대기 상태가 아니다: {st.status}")
        if not reviewer or not reviewer.strip():
            raise MatfitError(ErrorCode.INVALID_INPUT, "검토자가 없다")
        lw = self._lock_wave(rid)
        plan, wave, need, locks = lw.plan, lw.wave, lw.need, lw.locks
        # 판정 파일과 무관하게 그 Wave의 Lock Stage는 확정 대상이 될 수 있다(판정은 아래에서 지금 근거로 다시 한다)
        lockable = need + tuple(s for s in plan.stages if s.wave == wave and s.kind == "fit"
                                and s.lock_output is not None and s not in need)
        target = next((s for s in lockable if s.stage_id == stage_id), None)
        if target is None or f"{target.stage_id}.{target.lock_output}" not in locks:
            raise MatfitError(ErrorCode.INVALID_INPUT,
                              f"대기 중인 검토 후 확정(manual) 단계가 아니다: {stage_id} "
                              f"(대상: {', '.join(s.stage_id for s in need) or '-'})")
        # 물리 타당성(단계 22 K1 §5.6): 지금 근거로 다시 판정한다(판정 파일을 고쳐도 우회되지 않음). 판정 계산이 실패한
        # 모든 경로는 하나의 "판정 불가"(problem) — 아래 `_note_need`가 이유 필수 + 사람만으로 받는다(manual Stage도)
        verdict, problem = self._judge(rid, stage_id)
        denial = guard_denial(verdict, reviewer, note)
        if denial is not None:
            raise denial
        why, human_only = self._note_need(rid, target, lw.guard_ids, problem)
        if why and human_only and reviewer.strip().startswith("agent:"):
            judged = None if problem else verdict
            raise MatfitError(ErrorCode.APPROVAL_DENIED, f"{why}: 사람만 결과 확정할 수 있습니다",
                              detail=(("reason", "PLAUSIBILITY_HUMAN_ONLY"),
                                      ("worst", str(judged.worst) if judged is not None else "unjudged"),
                                      ("keys", ",".join(judged.flagged()) if judged is not None else "")))
        if why and not note.strip():
            raise MatfitError(ErrorCode.INVALID_INPUT, f"{why}: 확정 이유를 적어 주세요",
                              issues=(Issue(ErrorCode.INVALID_INPUT, "note", GUARD_NOTE_REQUIRED),),
                              detail=(("reason", "PLAUSIBILITY_NOTE"),
                                      ("worst", str(verdict.worst) if verdict is not None else "unjudged"),
                                      ("keys", ",".join(verdict.flagged()) if verdict is not None else "")))
        lock_id, sha = locks[f"{target.stage_id}.{target.lock_output}"]
        now = self._clock.now_utc()
        body: dict[str, object] = {"stage_id": stage_id, "lock_id": lock_id, "sha256": sha, "reviewer": reviewer,
                                   "note": note, "time_utc": now, "run_id": rid}
        if verdict is not None:
            body["plausibility"] = confirmation_block(verdict)
        self._files.write_json_atomic(lock_confirmation_path(rid, stage_id), body, kind="lock_confirmation")
        summ = self._store.summary(rid)
        self._store.commit(rid, RunUpdate(st.generation, events=(NewEvent(
            stage_id, None, st.status.value, summ.done_count, summ.planned_count, MessageCode.LOCK_CONFIRMED,
            f"{lock_id} reviewer={reviewer}"),)))
        if self._knowledge is not None:
            self._knowledge.record_decision("lock", rid, stage_id, reviewer)
        carried = plan.carried_ids()
        ancestors = run_ancestors(self._files, self._store, rid) if carried else ()

        def confirmed(s: StagePlan) -> bool:
            entry = locks.get(f"{s.stage_id}.{s.lock_output}")
            if entry is None:
                return True
            rel = lock_confirmation_path(rid, s.stage_id)
            try:
                data = self._files.read_json(rel) if self._files.exists(rel) else None
            except (MatfitError, ValueError):
                return False
            grade = None              # 조상 기록은 기록 당시 등급 ≥ 지금 요구 등급(파이프라인 Wave 경계와 같은 검사)
            if s.stage_id in carried and s.stage_id in lw.guard_ids and self._knowledge is not None:
                grade = self._knowledge.plan_guard_grade(rid, s.stage_id)
            return confirmation_valid(data, run_id=rid, stage_id=s.stage_id, lock_id=entry[0], sha256=entry[1],
                                      need_reason=s.stage_id in lw.guard_ids,
                                      ancestors=ancestors if s.stage_id in carried else (), need_grade=grade)

        if all(confirmed(s) for s in need):
            self._store.requeue(rid)
        return self._store.summary(rid)

    # -------------------------------------------------------------- 추가 탐색(stage17 B)
    def _parent_plan(self, run_id: str, what: str = "추가 탐색할") -> RunPlan:
        st = self._store.load(run_id)
        if st.status not in _CONTINUABLE:
            raise MatfitError(ErrorCode.INVALID_STATE, f"끝난 실행만 {what} 수 있다(지금 {st.status.value})")
        plan = self._frozen_plan(run_id)
        if plan.mode != "recipe":
            raise MatfitError(ErrorCode.INVALID_INPUT, f"모델 생성 실행은 {what} 수 없다")
        return plan

    def _stage_file(self, run_id: str, st: StagePlan, name: str) -> object | None:
        rel = f"{run_dir(run_id)}/{st.result_dir}/{name}"
        return self._files.read_json(rel) if self._files.exists(rel) else None

    def _stage_result(self, run_id: str, st: StagePlan) -> StageResult | None:
        data = self._stage_file(run_id, st, "stage_result.json")
        return None if data is None else decode(StageResult, data)

    def _gate(self, run_id: str, st: StagePlan) -> GateDecision | None:
        data = self._stage_file(run_id, st, "gate.json")
        return None if data is None else decode(GateDecision, data)

    def continue_stages(self, run_id: RunId) -> tuple[ContinueStage, ...]:
        """추가 탐색할 수 있는 Stage(index 순): 끝난 실행의 fit Stage 중 최선 후보가 있는 것."""
        self._block_v1(run_id)
        rid = str(run_id)
        plan = self._parent_plan(rid)
        out = []
        for st in plan.stages:
            if st.kind != "fit" or st.search is None:
                continue
            res = self._stage_result(rid, st)
            if res is None or res.best_candidate_id is None or res.best_parameters is None:
                continue
            gate = self._gate(rid, st)
            out.append(ContinueStage(st.stage_id, st.test_id, gate.outcome if gate else "-", st.max_evaluations,
                                     res.best_candidate_id))
        return tuple(out)

    def _continue_plan(self, run_id: str, stage_id: str, budget: int | None
                       ) -> tuple[RecipeSpec, str, str, ExecutionProfile, RunPlan, ContinuePreview]:
        pplan = self._parent_plan(run_id)
        pst = next((s for s in pplan.stages if s.stage_id == stage_id), None)
        if pst is None or pst.kind != "fit" or pst.search is None:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"추가 탐색할 fit 단계가 아니다: {stage_id}")
        res = self._stage_result(run_id, pst)
        if res is None or res.best_candidate_id is None or res.best_parameters is None:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"이전 실행 {stage_id}에 최적 후보가 없다")
        snap = self._files.read_json(f"{run_dir(run_id)}/snapshot/recipe_resolved.json")
        recipe: RecipeSpec = decode(RecipeSpec, snap["recipe"])  # type: ignore[index]
        sha, recipe_path = str(snap["recipe_sha256"]), str(snap["recipe_path"])  # type: ignore[index]
        prof = self._files.read_json(f"{run_dir(run_id)}/snapshot/execution_profile.json")
        profile = self._catalog.execution(str(prof["profile_id"]))  # type: ignore[index]
        # 이전 실행의 레시피(동결본)를 지금 프로젝트(기준값·절대 한계·데이터)로 다시 컴파일한다
        services = getattr(self._links, "services", None) or {}
        project = self._projects.load()
        compiler = RecipeCompiler(self._registry, project, self._catalog, self._files, services,
                                  knowledge=self._basis(project), rate_starts=self._rate_starts(project))
        plan = compiler.compile(self._on_current_names(recipe, pplan.stages, project), profile, recipe_sha256=sha, mode="recipe")
        self._last_warnings = compiler.warnings
        verify = self._verify_profile(profile, RunRequest("recipe", recipe_path))
        if verify is not None:
            plan = replace(plan, verify_profile=verify)
        if [s.stage_id for s in plan.stages] != [s.stage_id for s in pplan.stages]:
            raise MatfitError(ErrorCode.INVALID_INPUT, "계획 파일의 단계 구성이 이전 실행과 다르다")
        tst = next(s for s in plan.stages if s.stage_id == stage_id)
        if tst.search is None or tst.search.keys != pst.search.keys:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"{stage_id} 탐색 변수가 이전 실행과 다르다")
        keys = tst.search.keys

        def vec(ps) -> list[float]:  # noqa: ANN001
            d = ps.as_dict()
            return [float(d[k]) for k in keys]
        points = [(vec(c.parameters), float(c.loss)) for c in res.candidates
                  if c.status == "evaluated" and c.loss is not None and all(k in c.parameters.as_dict() for k in keys)]
        box = plan_continue(tst.search, pst.search.lower, pst.search.upper, points, vec(res.best_parameters))
        n = int(budget) if budget is not None else pst.max_evaluations
        if n < 1:
            raise MatfitError(ErrorCode.INVALID_INPUT, "시도 횟수 한도는 1 이상이어야 한다")
        space = replace(tst.search, lower=box.lower, upper=box.upper, initial=box.best,
                        sources=("continued",) * len(keys))
        new_t = replace(tst, search=space, max_evaluations=n)
        carried = self._carried(run_id, pplan, plan, tst)
        notes = box.notes
        if carried:
            notes += (self._carried_note(carried),)
        cont = Continuation(run_id, stage_id, res.best_candidate_id, carried, notes)
        plan = replace(plan, stages=tuple(new_t if s.stage_id == stage_id else s for s in plan.stages),
                       continuation=cont)
        preview = ContinuePreview(run_id, stage_id, res.best_candidate_id, n, box,
                                  tuple(sid for sid, _d in carried))
        return recipe, sha, recipe_path, profile, plan, preview

    def _on_current_names(self, recipe: RecipeSpec, before: Sequence[StagePlan], project: ProjectManifest) -> RecipeSpec:
        """이전 실행의 계획을 지금 이름으로: 실행 뒤에 PKG·시편 ID나 케이스 이름을 바꿨으면 계획의 케이스와 대상을 따라 바꾼다."""
        names = current_names([c for st in before for c in st.cases], project.cases)
        if names:
            recipe = replace(recipe, stages=tuple(replace(st, cases=tuple(names.get(c, c) for c in st.cases))
                                                  for st in recipe.stages))
        if project.package(recipe.project_inputs.package) is not None:
            return recipe
        ids = {c for st in recipe.stages for c in st.cases}
        now = self._links.plan_package(ids).package_id if self._links is not None else None
        now = now or next((p for c in project.cases if c.case_id in ids and (p := specimen_package(project, c))), None)
        return replace(recipe, project_inputs=replace(recipe.project_inputs, package=now)) if now else recipe

    @staticmethod
    def _carried_note(carried: Sequence[tuple[str, str]]) -> str:
        return "이전 실행에서 가져옴(다시 풀지 않음): " + ", ".join(sid for sid, _d in carried)

    def _carried(self, run_id: str, pplan: RunPlan, plan: RunPlan, target: StagePlan) -> tuple[tuple[str, str], ...]:
        """앞 Wave 전부 + 같은 Wave의 다른 Stage는 이전 실행 결과를 그대로 가져온다: (stage_id, 이전 결과 폴더). 가져올 결과가
        없거나 합격 기준에서 멈췄던 Stage가 있으면 오류."""
        carried: list[tuple[str, str]] = []
        for s in plan.stages:
            if s.stage_id == target.stage_id or s.wave > target.wave:
                continue
            ps = next(p for p in pplan.stages if p.stage_id == s.stage_id)
            if s.result_dir != ps.result_dir or s.kind != ps.kind:
                raise MatfitError(ErrorCode.INVALID_INPUT, f"계획 파일의 단계 {s.stage_id}가 이전 실행과 다르다")
            if s.kind == "fit":
                if self._stage_result(run_id, ps) is None:
                    raise MatfitError(ErrorCode.INVALID_INPUT,
                                      f"앞 단계 {s.stage_id} 결과가 이전 실행에 없다 — 그 단계부터 추가 탐색하세요")
                gate = self._gate(run_id, ps)
                if gate is None or gate.outcome == "stop":
                    raise MatfitError(ErrorCode.INVALID_INPUT,
                                      f"단계 {s.stage_id}가 이전 실행에서 합격 기준을 통과하지 못했다 — 그 단계를 먼저 "
                                      "추가 탐색하세요")
                if ps.lock_output is not None and self._stage_file(run_id, ps, "locked_material.json") is None:
                    raise MatfitError(ErrorCode.INVALID_INPUT,
                                      f"앞 단계 {s.stage_id}의 확정값이 이전 실행에 없다 — 그 단계부터 추가 탐색하세요")
            elif s.kind == "validate" and self._stage_file(run_id, ps, "rank_summary.json") is None:
                raise MatfitError(ErrorCode.INVALID_INPUT, f"앞 단계 {s.stage_id} 결과가 이전 실행에 없다")
            carried.append((s.stage_id, ps.result_dir))
        return tuple(carried)

    def preview_continue(self, run_id: RunId, stage_id: str, budget: int | None = None) -> ContinuePreview:
        """추가 탐색 미리보기(제출 안 함): 새 범위·판정·가져올 Stage·기본 예산."""
        return self._continue_plan(str(run_id), stage_id, budget)[5]

    def continue_run(self, run_id: RunId, stage_id: str, budget: int | None = None) -> RunId:
        """추가 탐색 실행 제출: 이전 최선점 중심 새 범위로 `stage_id`를 다시 탐색한다(앞 단계 결과·Lock은 가져옴).
        예산 기본값 = 이전 예산. 새 실행의 parent_run_id = `run_id`."""
        self._block_v1(run_id)
        rid = str(run_id)
        recipe, sha, recipe_path, profile, plan, _p = self._continue_plan(rid, stage_id, budget)
        return self._submit_child(rid, recipe, sha, recipe_path, profile, plan, self._projects.load(), {})

    # ---------------------------------------------------------------- 다시 고르기(계약 stage38-bend-goals §6)

    def _repick_goal(self, st: StagePlan, key: str) -> FitGoal:
        kind = TEST_KINDS.match(st.test_id)
        goal = goal_by_key(kind.goals if kind is not None else (), key)
        if goal is None or not judges_before_failure(goal):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"단계 {st.stage_id}는 '{key}' 목표로 다시 고를 수 없다 — 굽힘 단계를 '기울기만'이나 "
                                                       "'기울기와 강도'로만 다시 고른다")
        assert kind is not None and st.objective is not None and st.gate is not None
        if goal_of(kind.goals, st.objective.objective_id, st.gate.profile_id) is goal:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"단계 {st.stage_id}는 이미 '{goal.label}' 목표로 맞췄다")
        return goal

    def _parent_inputs(self, run_id: str) -> ProjectManifest:
        """이전 실행을 제출할 때의 프로젝트(동결 계획과 같은 때의 값). 읽지 못하면 지금 프로젝트."""
        try:
            data = self._files.read_json(f"{run_dir(run_id)}/snapshot/inputs.json")
            project: ProjectManifest = decode(ProjectManifest, data["project"])      # type: ignore[index]
            return project
        except (MatfitError, KeyError, TypeError, ValueError):
            return self._projects.load()

    def _repick_plan(self, run_id: str, stage_id: str, key: str) -> tuple[RecipeSpec, str, str, RunPlan, RepickPreview]:
        """이전 실행의 동결 계획에서 그 단계의 목표만 바꾼 계획(다시 컴파일하지 않는다)과 미리보기.

        승인 방식은 언제나 '검토 후 승인'으로 둔다: 자동 승인 기준은 원래 목표로 허가받은 것이라, 결과를 보고 목표를 낮춘 실행까지 사람
        없이 승인하면 안 된다. 스냅샷의 계획도 같이 바꿔 이 실행에서 이어 가는 추가 탐색도 사람이 승인한다."""
        pplan = self._parent_plan(run_id, "다시 고를")
        pst = next((s for s in pplan.stages if s.stage_id == stage_id), None)
        if pst is None or pst.kind != "fit" or pst.search is None or pst.gate is None:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"다시 고를 피팅 단계가 아니다: {stage_id}")
        goal = self._repick_goal(pst, key)
        if broken := failure_keys(pst.search.keys):
            raise MatfitError(ErrorCode.INVALID_INPUT, f"단계 {stage_id}는 파손값({', '.join(broken)})도 찾아 기울기로 다시 고를 수 없다 — "
                                                       "기울기만 견주면 파손값이 정해지지 않는다")
        origin = stage_origin_run(self._files, self._store, run_id, stage_id) or run_id
        past = repick.past_stage(self._files, self._store, run_id, origin, pst)
        if past is None or not past.candidates:
            raise MatfitError(ErrorCode.INVALID_STATE, f"이전 실행 {stage_id}에 다시 쓸 해석 결과가 남아 있지 않다 — 새로 실행하세요")
        if pplan.knowledge is not None and carried_box(self._files, self._store, run_id, stage_id) is None:
            raise MatfitError(ErrorCode.INVALID_STATE, f"이전 실행 {stage_id}의 탐색 범위를 읽지 못해 물리 타당성을 판정할 수 없다 — 새로 "
                                                       "실행하세요")
        objective = self._catalog.objective(goal.objective)
        gate = replace(self._catalog.gate(goal.gate, pst.gate.policy), policy=pst.gate.policy)
        scored = repick.rescore(self._files, pst, past, objective)
        after = repick.picked(repick.best_of(scored))
        if after is None:
            raise MatfitError(ErrorCode.INVALID_STATE, f"이전 실행 {stage_id}의 후보에서 기울기를 계산하지 못했다 — '맞출 목표'를 바꿔 새로 "
                                                       "실행하세요")
        before = repick.picked(next((e for e in scored if e.candidate_id == past.best_id), None))
        carried = self._carried(run_id, pplan, pplan, pst)
        notes: tuple[str, ...] = (f"목표를 {_to(goal.label)} 바꿈",)
        if past.skipped:
            notes += (f"해석 결과가 없거나 읽을 수 없어 뺀 후보 {past.skipped}개",)
        if carried:
            notes += (self._carried_note(carried),)
        new = replace(pst, objective=objective, gate=gate, optimizer_ref=REPLAY_REF, max_evaluations=len(past.candidates))
        plan = replace(pplan, stages=tuple(new if s.stage_id == stage_id else s for s in pplan.stages),
                       plugin_refs=tuple(sorted({*pplan.plugin_refs, REPLAY_REF})),
                       publish=_reviewed(pplan.publish),
                       continuation=Continuation(run_id, stage_id, past.best_id or "", carried, notes, repick=True))
        snap = self._files.read_json(f"{run_dir(run_id)}/snapshot/recipe_resolved.json")
        recipe: RecipeSpec = decode(RecipeSpec, snap["recipe"])  # type: ignore[index]
        # 스냅샷의 계획에도 새 목표를 적는다: 이 실행에서 [추가 탐색…]을 하면 새 목표로 이어진다(탐색 방법은 원래대로)
        recipe = replace(recipe, publish=_reviewed(recipe.publish), stages=tuple(
            replace(s, objective=goal.objective, gate=replace(s.gate, profile=goal.gate)) if s.id == stage_id else s
            for s in recipe.stages))
        if pplan.publish.approval_mode == "preauthorized":
            notes += (REPICK_NEEDS_REVIEW,)
        if after.error_pct is not None and after.error_pct > gate.max_rel_error_pct and gate.policy == "stop":
            notes += (f"새 후보도 합격 기준({gate.max_rel_error_pct:g} %)을 넘어 이 단계에서 멈춥니다",)
        preview = RepickPreview(run_id, stage_id, goal.key, len(past.candidates), past.skipped, before, after,
                                tuple(s.stage_id for s in pplan.stages if s.wave > pst.wave), pplan.verify_profile is not None, notes)
        return recipe, str(snap["recipe_sha256"]), str(snap["recipe_path"]), plan, preview  # type: ignore[index]

    def preview_repick(self, run_id: RunId, stage_id: str, goal: str = "slope_strength") -> RepickPreview:
        """다시 고르기 미리보기(제출 안 함): 이전 실행이 푼 후보를 새 목표로 다시 계산한 결과와 이어서 풀 단계."""
        self._block_v1(run_id)
        return self._repick_plan(str(run_id), stage_id, goal)[4]

    def repick_run(self, run_id: RunId, stage_id: str, goal: str = "slope_strength") -> RunId:
        """다시 고르기 실행 제출: `stage_id`의 후보를 새 해석 없이 새 목표로 다시 계산해 고르고, 뒤 단계는 새 확정값으로 이어서
        해석한다. 프로젝트의 계획 파일은 바꾸지 않는다. 새 실행의 parent_run_id = `run_id`."""
        self._block_v1(run_id)
        rid = str(run_id)
        recipe, sha, recipe_path, plan, _p = self._repick_plan(rid, stage_id, goal)
        return self._submit_child(rid, recipe, sha, recipe_path, plan.profile, plan, self._parent_inputs(rid), {"goal": goal})

    def _submit_child(self, parent: str, recipe: RecipeSpec, sha: str, recipe_path: str, profile: ExecutionProfile,
                      plan: RunPlan, project: ProjectManifest, extra: dict[str, str]) -> RunId:
        """이전 실행에서 이어지는 실행(추가 탐색·다시 고르기)의 스냅샷을 쓰고 제출한다."""
        now = self._clock.now_utc()
        new_id = _run_id(now)
        write_snapshot(self._files, new_id, recipe=recipe, recipe_sha256=sha, recipe_path=recipe_path,
                       profile=profile, project=project, plan=plan, mode="recipe", case_ids=(),
                       parent_run_id=parent, created_utc=now)
        self._freeze_nondefault(new_id, plan, project)
        fingerprint = content_hash({"recipe_sha256": sha, "project": project,
                                    "observations": [r for s in plan.stages for r in s.observations],
                                    "continuation": plan.continuation, **extra})
        self._store.create_run(new_id, plan.plan_hash(), fingerprint, parent)
        return RunId(new_id)

    def cancel(self, run_id: RunId) -> None:
        self._store.request_cancel(run_id)

    def status(self, run_id: RunId) -> RunSummary:
        return self._store.summary(run_id)

    def events(self, run_id: RunId, after_seq: int) -> Iterable[RunEvent]:
        self._store.summary(run_id)  # 없으면 NOT_FOUND
        return self._store.events(run_id, after_seq)

    def list_runs(self) -> Sequence[RunSummary]:
        return self._store.list_runs()

    def runs_using_snapshot(self, plan_field: str, recipe_id: str) -> tuple[str, ...]:
        """끝나지 않았거나 이어서 실행할 수 있는 실행 가운데, 동결 계획의 `plan_field`(시험 레시피 연결의 스냅샷 칸, 예:
        `rig_recipes`)에 `recipe_id`의 확정 스냅샷이 실린 실행 id(제출 순). 그런 실행은 worker가 실행 중에 그 레시피
        폴더의 스냅샷 파일을 읽는다(레시피를 지우면 NOT_FOUND로 실패). 동결 계획을 읽지 못하는 실행은 건너뛴다."""
        out = []
        for s in self.list_runs():
            if not _unfinished(s):
                continue
            try:
                plan: RunPlan | VerifyPlan = load_any_plan(self._files, s.run_id, self._store.load(s.run_id).plan_hash)
            except MatfitError:
                continue
            if any(getattr(r, "recipe_id", None) == recipe_id for r in getattr(plan, plan_field, ())):
                out.append(s.run_id)
        return tuple(out)

    def model_preview(self, run_id: RunId, model_id: str) -> "ModelPreview":
        """읽기 전용 조회: 실행 스냅샷의 계획으로 모델 메쉬를 다시 만들어 표시용 배열을 돌려준다(쓰기 없음)."""
        from .evaluations import ModelBuilder   # 표시용 조회에서만 필요

        plan_hash = self._files.read_json(f"{run_dir(str(run_id))}/snapshot/plan.json")["plan_hash"]  # type: ignore[index]
        plan = load_plan(self._files, self._registry, self._catalog, str(run_id), str(plan_hash))
        from .package_import import package_mesh_loader
        from .recipe_links import link_for
        builder = ModelBuilder(self._registry, plan.package, plan.mesh, plan.link_snapshots(),
                               package_mesh=package_mesh_loader(self._files))
        for st in plan.stages:
            for case in st.cases:
                built = builder.build(case)
                if built.model_id != model_id:
                    continue
                m = built.mesh
                order = np.argsort(m.node_ids)
                idx = order[np.searchsorted(m.node_ids, m.elements, sorter=order)]
                parts = tuple((p.part_id, p.name, p.role, p.material) for p in m.parts)
                snapshot = builder.snapshot_for(case)
                link = link_for(case)
                scene = link.preview_scene(snapshot) if snapshot is not None and link is not None else None
                return ModelPreview(model_id, np.array(m.nodes), idx.astype(np.int64),
                                    np.array(m.element_part_ids), parts, scene)
        raise MatfitError(ErrorCode.NOT_FOUND, f"모델 없음: {model_id}")

    def profile_for(self, recipe_path: str, profile_id: str | None = None) -> ExecutionProfile:
        """이 레시피를 실행할 때 쓰일 실행 프로필(실행 요청 → 레시피 → 프로젝트 기본 → 프로그램 기본)."""
        recipe, _ = self._recipes.read(recipe_path)
        return self._profile(recipe, profile_id)

    def validate_recipe(self, recipe_path: str, profile_id: str | None = None,
                        lsdyna_verify: bool = True) -> Sequence[Issue]:
        """컴파일 오류 Issue. 오류가 없으면 경고 Issue(severity "warning", 예 `chit.rig_mesh_missing`)만."""
        try:
            self._compile(RunRequest("recipe", recipe_path, profile_id, lsdyna_verify=lsdyna_verify))
        except MatfitError as e:
            return e.issues or (Issue(e.code, "recipe", e.message),)
        return tuple(self._last_warnings)

    @property
    def last_warnings(self) -> tuple[Issue, ...]:
        """마지막 컴파일(submit·validate_recipe)의 경고."""
        return tuple(self._last_warnings)

    @property
    def has_worker_launcher(self) -> bool:
        """별도 worker 프로세스를 띄우는 launcher가 연결돼 있는지(없으면 ensure_worker는 아무것도 하지 않는다)."""
        return self._launcher is not None

    def ensure_worker(self) -> None:
        """프로젝트 worker 프로세스가 없으면 띄운다(이미 살아 있으면 그대로). launcher가 없으면 아무것도 하지 않는다."""
        if self._launcher is not None:
            self._launcher.launch(self._root)
