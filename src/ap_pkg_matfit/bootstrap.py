"""유일한 조립 지점: 구현을 만들고 Registry에 명시 목록으로 등록해 App을 돌려준다."""
from __future__ import annotations

import contextlib
import json
import logging
import os
import sys
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from ap_pkg_matfit.agent.workspace import ProjectPeek
from ap_pkg_matfit.application.agent_journal import AgentJournal
from ap_pkg_matfit.application.approval_service import ApprovalService
from ap_pkg_matfit.application.agent_approvals import AgentProposalInbox
from ap_pkg_matfit.application.agent_policy import path_key
from ap_pkg_matfit.application.bend_strength import BendStrengthService
from ap_pkg_matfit.application.knowledge_service import KnowledgeService
from ap_pkg_matfit.application.package_import import PackageImportService, package_mesh_loader
from ap_pkg_matfit.application.pipeline import RunExecutor
from ap_pkg_matfit.application import project_templates
from ap_pkg_matfit.application.agent_policy import BUDGET_LOCK_REL
from ap_pkg_matfit.application.ports import (
    Clock, ExecutionProfile, LineAppender, ProfileCatalog, ProjectFiles, ProjectLock, UserSettings, WorkerLauncher,
    WorkerPresence,
)
from ap_pkg_matfit.application.migrate_v1 import (DestCheck, MigrationPlan, MigrationProgress, MigrationResult, V2Check,
                                                  check_dest, convert_v1, plan_v1, read_schema)
from ap_pkg_matfit.application.project_service import PROJECT_FILE, ProjectService, check_schema
from ap_pkg_matfit.application.scatter_service import ScatterService
from ap_pkg_matfit.application.publish_service import PublishService
from ap_pkg_matfit.application.registry import Registry
from ap_pkg_matfit.application.bend_recipes import BEND_LINK, BendRecipeService
from ap_pkg_matfit.application.cohesive_check import CohesiveCheckService
from ap_pkg_matfit.application.compression_recipes import COMPRESSION_LINK, CompressionRecipeService
from ap_pkg_matfit.application.example_loads import ExampleLoadService
from ap_pkg_matfit.application.goal_advisor import GoalAdvisor
from ap_pkg_matfit.application.material_card_library import MaterialCardLibrary
from ap_pkg_matfit.application.matnexus_curves import MatNexusCurves
from ap_pkg_matfit.application.matnexus_import import MatNexusImport
from ap_pkg_matfit.application.recipe_library import RecipeLibraryService
from ap_pkg_matfit.application.recipe_library_store import LOCK_REL as RECIPE_LIBRARY_LOCK_REL
from ap_pkg_matfit.application.recipe_library_store import RecipeLibraryStore
from ap_pkg_matfit.application.recipe_links import RecipeLinkService
from ap_pkg_matfit.application.rig_recipes import RIG_LINK, RigRecipeService
from ap_pkg_matfit.application.rig_library import FixtureLibrary, ProjectRigs, default_library_root
from ap_pkg_matfit.application.run_reader import RunReader
from ap_pkg_matfit.application.run_service import RunService
from ap_pkg_matfit.application.specimen_library import SPECIMEN_SPACE, SpecimenLibraryService
from ap_pkg_matfit.application.specimen_library_builtin import builtin_specimens
from ap_pkg_matfit.application.specimen_manage import SpecimenManager
from ap_pkg_matfit.application.tape_impact_recipes import TAPE_IMPACT_LINK, TapeImpactRecipeService
from ap_pkg_matfit.application.tape_recipes import TAPE_LINK, TapeRecipeService
from ap_pkg_matfit.application.tape_shear_recipes import TAPE_SHEAR_LINK, TapeShearRecipeService
from ap_pkg_matfit.application.verify_service import VerifyService
from ap_pkg_matfit.application.virtual_test_service import VirtualTestService
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.rig import STANDIN_RIG_ID
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.infrastructure.execution.frozen_app import is_frozen, local_data_dir, update_waiting  # noqa: F401 - cli가 쓴다
from ap_pkg_matfit.infrastructure.execution.job_slots import SLOTS_DB_NAME, SqliteJobSlots
from ap_pkg_matfit.infrastructure.execution.local_worker import LocalRunHelpers, LocalWorkerLauncher
from ap_pkg_matfit.infrastructure.files.agent_settings import (
    FileAgentPolicySource, FileApprovalKeyStore, read_run_statuses,
)
from ap_pkg_matfit.infrastructure.files.curve_import import CsvCurveImporter
from ap_pkg_matfit.infrastructure.files.knowledge_files import FileKnowledgeSource, builtin_knowledge_dir
from ap_pkg_matfit.infrastructure.files.line_append import LocalLineAppender
from ap_pkg_matfit.infrastructure.files.profiles import (
    FileProfileCatalog, batch_command, default_mpp_batch, machine_profile_explicit, machine_profile_path,
)
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.files.project_lock import OsProjectLock
from ap_pkg_matfit.infrastructure.files.replacing import read_bytes
from ap_pkg_matfit.infrastructure.files.version_guard import (
    GuardedProjectFiles, NewerProject, ProjectVersionGuard, backup_user_settings,
)
from ap_pkg_matfit.infrastructure.files.tree_copier import LocalTreeCopier, _ReadOnlyFiles
from ap_pkg_matfit.infrastructure.files.recipe_library_files import load_builtin_recipes
from ap_pkg_matfit.infrastructure.files.recipe_io import (YamlJsonRecipeReader, join_case_refs, package_plan_refs,
                                                         prune_case_refs, rename_plan_refs, retarget_profile_refs)
from ap_pkg_matfit.infrastructure.files.user_settings import (
    JsonUserSettings, ReadOnlyUserSettings, default_settings_path,
)
from ap_pkg_matfit.infrastructure.material_sources.local_library import LocalMaterialLibrary
from ap_pkg_matfit.infrastructure.material_sources.matnexus import OfflineMatNexusClient
from ap_pkg_matfit.infrastructure.material_sources.matnexus_http import (
    MatNexusAccountFile, UrllibMatNexusTransport, default_account_path,
)
from ap_pkg_matfit.infrastructure.reporting.archive import ZipArchiver
from ap_pkg_matfit.infrastructure.reporting.mat_export import LsDynaMatExporter
from ap_pkg_matfit.infrastructure.reporting.render import HtmlReportRenderer
from ap_pkg_matfit.infrastructure.solvers.lsdyna.card_reader import LsDynaMaterialCardReader
from ap_pkg_matfit.infrastructure.solvers.lsdyna.cohesive_check import LsDynaCohesiveCheck
from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import LsDynaRigIO
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
from ap_pkg_matfit.infrastructure.solvers.lsdyna.provider import LsDynaProvider
from ap_pkg_matfit.infrastructure.solvers.mock import MockOptions, MockSolverProvider, mock_response, payload_curves
from ap_pkg_matfit.infrastructure.storage.sqlite_runs import SqliteRunStore
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from ap_pkg_matfit.plugins.optimizers.adaptive_lhs import AdaptiveLhsFactory
from ap_pkg_matfit.plugins.optimizers.adaptive_lhs import AdaptiveLhs2Factory
from ap_pkg_matfit.plugins.optimizers.adaptive_lhs import AdaptiveLhs3Factory
from ap_pkg_matfit.plugins.optimizers.replay import ReplayFactory
from ap_pkg_matfit.plugins.optimizers.lhs_search import LhsSearchFactory
from ap_pkg_matfit.plugins.test_types.chit_impact import ChitImpact
from ap_pkg_matfit.plugins.test_types.compact_impact import CompactImpact
from ap_pkg_matfit.plugins.test_types.compression_impact import CompressionImpact
from ap_pkg_matfit.plugins.test_types.compression_static import CompressionStatic
from ap_pkg_matfit.plugins.test_types.four_point import FourPointBending
from ap_pkg_matfit.plugins.test_types.tape_impact import TapeImpact
from ap_pkg_matfit.plugins.test_types.tape_shear import TapeShear
from ap_pkg_matfit.plugins.test_types.tape_static import TapeStatic
from ap_pkg_matfit.domain.labels import internal_error
from ap_pkg_matfit.plugins.test_types.three_point import ThreePointBending
from ap_pkg_matfit.worker import WorkerRuntime


_log = logging.getLogger(__name__)

AGENT_CREATED_REL = "agent/created.json"  # 에이전트가 만든 프로젝트 출처(§9.11)
STANDIN_RIG = Path(__file__).resolve().parent / "resources" / "rigs" / STANDIN_RIG_ID / "rig.k"


class _SystemClock:
    def now_utc(self) -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@dataclass(frozen=True)
class AppOverrides:
    clock: Clock | None = None
    sleep: Callable[[float], None] | None = None
    mock_options: MockOptions | None = None
    # 별도 worker 프로세스 launcher. None이면 LocalWorkerLauncher(launch_worker=True일 때).
    worker_launcher: WorkerLauncher | None = None
    # False면 launcher를 연결하지 않는다(시험·`--no-worker`): ensure_worker()는 아무것도 하지 않는다.
    launch_worker: bool = True
    # 시험기·지그·재료카드·시험 레시피 전역 라이브러리 루트. None이면 AP_PKG_MATFIT_LIBRARY → 사용자 설정 폴더/library.
    library_root: Path | None = None
    # 프로젝트 잠금 holder 라벨(단계 20 A2 §9.6.1): "gui"·"mcp"·"cli"·"worker". 잠금 대기 초과 메시지에 보인다.
    lock_label: str = "cli"


@dataclass(frozen=True)
class App:
    project_root: Path
    registry: Registry
    project_service: ProjectService
    run_service: RunService
    worker: WorkerRuntime
    approval_service: object | None = None      # 단계 4: ApprovalService
    publish_service: object | None = None       # 단계 4: PublishService
    library: object | None = None               # 단계 5
    matnexus: object | None = None              # 단계 5
    virtual_test_service: object | None = None  # 단계 5
    profile_catalog: ProfileCatalog | None = None  # 프로필 조회(설계안 비교의 ExecutionProfile 등)
    user_settings: UserSettings | None = None   # 사용자별 설정(최근 프로젝트 등)
    rigs: ProjectRigs | None = None             # 단계 8: 시험기(rig) — 프로젝트 복사본 + 전역 라이브러리 참조
    fixture_library: FixtureLibrary | None = None  # 시험기·지그 전역 라이브러리(프로그램 단위)
    rig_recipes: RigRecipeService | None = None  # 단계 8: CHIT 시험 레시피 초안·미리보기·확정
    standin_rig: Path = STANDIN_RIG             # 단계 8: 대역 시험기 rig.k(내장 리소스)
    packages: PackageImportService | None = None  # 단계 9: 가져온 패키지(kind=imported)
    scatter: ScatterService | None = None       # 단계 10: 반복 시험 산포 분석·분위 대표 케이스
    bend_recipes: BendRecipeService | None = None  # 단계 13: 굽힘 시험 레시피 확정
    recipe_links: RecipeLinkService | None = None  # 시험 레시피 연결 공통 조회(재확정 상태·새 케이스 연결)
    material_cards: MaterialCardLibrary | None = None  # 단계 18: 재료카드 전역 라이브러리(시험기 라이브러리와 같은 루트)
    verify: VerifyService | None = None         # 단계 19: 가상검증(설계안 × 케이스, 실행 모드 verify)
    run_reader: RunReader | None = None         # 단계 20: 실행 결과 판독·요약(에이전트 읽기 도구)
    line_appender: LineAppender | None = None   # 단계 20: 추가 전용 한 줄 기록(에이전트 감사 로그)
    clock: Clock | None = None                  # 조립에 쓴 시계(감사 로그 시각, 시험은 FakeClock)
    agent_journal: AgentJournal | None = None   # 단계 20 A3: 에이전트 작업 일지(agent/journal.jsonl·state.json)
    project_lock: ProjectLock | None = None     # 단계 20 A2: 프로젝트 잠금(.runtime/project.lock, ProjectService와 같은 것)
    project_files: ProjectFiles | None = None   # 단계 20 A2: 프로젝트 파일 접근(에이전트 실행 출처 runs/<id>/agent.json 등)
    knowledge: KnowledgeService | None = None   # 단계 22 K1: 재료 계열 카탈로그·물리 타당성 판정
    recipe_library: RecipeLibraryService | None = None  # 단계 25: 시험 레시피 전역 라이브러리(같은 루트의 test_recipes/)
    specimen_library: SpecimenLibraryService | None = None  # 단계 40: 시편 전역 라이브러리(같은 루트의 specimens/)
    version_guard: ProjectVersionGuard | None = None   # 버전 기록·백업·더 새 버전 프로젝트 저장 막기
    example_loads: ExampleLoadService | None = None    # 기능을 시험해 볼 예제 하중·예제 시험 데이터(가상 곡선)
    matnexus_cards: MatNexusImport | None = None       # 단계 31: MatNexus 서버에서 해석 카드를 받아 재료카드 라이브러리에 등록
    matnexus_curves: MatNexusCurves | None = None      # 단계 32: MatNexus의 시험 곡선을 받아 시험 데이터로 넣기
    goal_advisor: GoalAdvisor | None = None            # 단계 38: 굽힘 '맞출 목표' 제안(실행 전·후)
    bend_strength: BendStrengthService | None = None   # 단계 38: 굽힘 시험의 첫 파손 하중에서 구한 층별 강도
    specimens: SpecimenManager | None = None           # 단계 41: PKG·시편 ID 바꾸기·복사·삭제


def _register_test(reg: Registry, test: object) -> None:
    """시험 플러그인과 그 설명서(TestKind)를 함께 등록한다. 설명서가 화면 목록·기본값·솔버 지원 목록을 정한다."""
    kind = getattr(test, "kind", None)
    ref = getattr(test, "test_ref", None)
    if kind is None or kind.test_id != ref:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"시험 플러그인 {ref!r}의 설명서(kind)가 없거나 ID가 다르다")
    TEST_KINDS.register(kind)            # 이미 같은 설명서가 있으면 그대로
    reg.register("test", ref, test)


def build_registry(files: LocalProjectFiles, mock_options: MockOptions | None, clock: Clock) -> Registry:
    reg = Registry()
    for t in (ThreePointBending(), FourPointBending(), CompactImpact(), ChitImpact(), TapeStatic()):
        _register_test(reg, t)
    for tape in (TapeImpact(), TapeShear()):
        if TEST_KINDS.get(tape.test_ref) is not None:         # 설명서가 켜졌을 때만
            _register_test(reg, tape)
    reg.register("material", PlasticErosion.model_ref, PlasticErosion())
    for t in (CompressionStatic(), CompressionImpact()):     # 준정적·충격 압축: 설명서가 켜졌을 때만(단계 29 C3가 내장 목록에 넣음)
        if TEST_KINDS.get(t.test_ref) is not None:
            _register_test(reg, t)
    reg.register("optimizer", LhsSearchFactory.optimizer_ref, LhsSearchFactory())
    reg.register("optimizer", AdaptiveLhsFactory.optimizer_ref, AdaptiveLhsFactory())
    reg.register("optimizer", AdaptiveLhs2Factory.optimizer_ref, AdaptiveLhs2Factory())
    reg.register("optimizer", AdaptiveLhs3Factory.optimizer_ref, AdaptiveLhs3Factory())
    reg.register("optimizer", ReplayFactory.optimizer_ref, ReplayFactory())      # 다시 고르기 실행만 쓴다
    reg.register("solver", MockSolverProvider.solver_ref, MockSolverProvider(files, mock_options, clock))
    reg.register("solver", LsDynaProvider.solver_ref, LsDynaProvider(files, clock))
    return reg


def _default_profile(root: Path, catalog: FileProfileCatalog, profile: str | None) -> ExecutionProfile:
    """lease 등 작업자 수준 값에 쓸 기본 프로필: build_app 인자 → 프로젝트 기본 → 프로그램 기본."""
    pid = profile
    if pid is None and (root / "project.json").is_file():
        try:
            pid = json.loads(read_bytes(root / "project.json").decode("utf-8")).get("default_profile")
        except (OSError, json.JSONDecodeError):
            pid = None
    if pid:
        try:
            return catalog.execution(pid)
        except MatfitError:
            pass
    return ExecutionProfile(profile_id="program_default", solver_ref="mock@1")


def _remover(root: Path) -> Callable[[str], None]:
    def remove(rel: str) -> None:
        p = root.joinpath(*rel.split("/"))
        if p.is_file():
            p.unlink()
    return remove


def _save_copy(path: str, data: bytes) -> None:
    """사용자가 저장 창에서 고른 자리에 쓴다. 임시 파일로 쓰고 바꾸므로 쓰다 실패해도 그 자리에 있던 파일이 상하지 않는다."""
    target = Path(path)
    tmp = target.with_name(f".{os.getpid()}.save.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def project_schema(root: Path) -> int | None:
    """폴더 project.json의 schema_version(없으면 None, 깨진 JSON·정수 아님 → INVALID_INPUT). 폴더를 만들지 않는다."""
    return read_schema(LocalProjectFiles(Path(root)))


def newer_project(root: Path) -> NewerProject | None:
    """더 새 버전에서 저장해서 이 버전이 저장하면 값이 사라지는 프로젝트인가(읽기만, 폴더를 만들지 않는다)."""
    return ProjectVersionGuard(Path(root)).newer_project()


def _ensure_openable(root: Path) -> None:
    """열기 게이트(단계 18 D3 §1.3): v1 → MIGRATION_REQUIRED, 모르는 스키마 → INVALID_INPUT. `.runtime`·전역
    라이브러리를 건드리기 전에 막는다. project.json이 없으면 통과(새 폴더·`project init`)."""
    schema = project_schema(root)
    if schema is not None:
        check_schema(schema)


def _recipe_library_store(files: LocalProjectFiles, label: str, clock: Clock) -> RecipeLibraryStore:
    """시험 레시피 전역 라이브러리 저장소(단계 25). 만들 때 라이브러리 폴더를 읽거나 쓰지 않는다(폴더 문제는 쓸 때
    오류로 알린다). 프로그램 기본 레시피를 읽을 수 없으면 경고를 남기고 등록한 레시피만 쓴다 — 앱 시작을 막지 않는다."""
    lock = OsProjectLock(files.root, label, RECIPE_LIBRARY_LOCK_REL)
    try:
        return RecipeLibraryStore(files, lock, clock, load_builtin_recipes())
    except MatfitError as e:
        _log.warning("기본 시험 레시피를 쓸 수 없다(등록한 레시피만 보인다): %s", e.message)
        return RecipeLibraryStore(files, lock, clock, ())


def _specimen_library_store(files: LocalProjectFiles, label: str, clock: Clock) -> RecipeLibraryStore:
    """시편 전역 라이브러리 저장소(단계 40). 만들 때 폴더를 읽거나 쓰지 않는다."""
    return RecipeLibraryStore(files, OsProjectLock(files.root, label, SPECIMEN_SPACE.lock_rel), clock, builtin_specimens(),
                              SPECIMEN_SPACE)


def build_app(project_root: Path, profile: str | None = None, overrides: AppOverrides | None = None) -> App:
    """`profile`은 프로그램 기본 실행 프로필(레시피·프로젝트 기본보다 낮은 우선순위)."""
    _ensure_openable(Path(project_root).resolve())
    ov = overrides or AppOverrides()
    root = Path(project_root).resolve()
    clock: Clock = ov.clock or _SystemClock()
    sleep = ov.sleep or time.sleep
    version_guard = ProjectVersionGuard(root)          # 버전이 바뀌면 첫 저장 전에 백업(deploy-version-guard)
    files = GuardedProjectFiles(root, version_guard)
    # 머신 프로필: 환경 변수(없으면 오류) → 사용자별 기본 파일(없으면 '머신 프로필 없음'). worker 프로세스도
    # 같은 환경을 물려받아 같은 파일을 읽는다. local_dyna_mpp 명령이 비면 저장소 dyna/run_lsdyna_mpp.bat.
    mpp_bat = default_mpp_batch()
    catalog = FileProfileCatalog(root, machine_file=machine_profile_path(),
                                 machine_optional=not machine_profile_explicit(),
                                 default_mpp_command=batch_command(mpp_bat) if mpp_bat else ())
    registry = build_registry(files, ov.mock_options, clock)
    store = SqliteRunStore(root / ".runtime" / "runs.sqlite3", clock,
                           lease_s=_default_profile(root, catalog, profile).lease_s)
    lock = OsProjectLock(root, ov.lock_label)          # project.json 저장 공통 잠금(GUI·CLI·MCP, 단계 20 A2)
    projects = ProjectService(files, CsvCurveImporter(files), catalog, registry, lock=lock)
    rig_io = LsDynaRigIO()
    # 시험기·지그 전역 라이브러리(프로그램 단위). 프로젝트는 참조만 한다(application/rig_library.py).
    library_files = LocalProjectFiles(ov.library_root or default_library_root(default_settings_path()))
    fixture_library = FixtureLibrary(library_files, rig_io)
    # 재료카드 전역 라이브러리(같은 루트의 materials/). 적용한 카드는 프로젝트 사본을 쓴다(단계 18).
    # 인코더 = 발행 카드(publish/material.k)와 같은 것: 등록한 카드의 fit_values 확인용(단계 27 결정 1)
    material_cards = MaterialCardLibrary(library_files, LsDynaMaterialCardReader(), clock,
                                         registry.get("material", PlasticErosion.model_ref),  # type: ignore[arg-type]
                                         Mat024ErosionEncoder())
    projects.attach_material_cards(material_cards)
    try:
        fixture_library.ensure_builtin(STANDIN_RIG_ID, STANDIN_RIG)
    except (MatfitError, OSError):
        pass                                   # 내장 항목 갱신 실패는 치명적이지 않다(목록에서 빠질 뿐)
    rigs = ProjectRigs(files, rig_io, fixture_library)
    try:
        rigs.migrate_to_library()              # 예전 프로젝트 복사본 → 라이브러리(복사만, 원본 유지)
    except (MatfitError, OSError):
        pass
    rig_recipes = RigRecipeService(files, rigs, rig_io, projects)  # type: ignore[arg-type]
    projects.attach_chit(rigs, rig_recipes, STANDIN_RIG)   # 템플릿 chit_impact용
    # 시험 레시피 연결 종류 → 확정 서비스(컴파일 검사·S9 파생·재확정 상태가 쓴다)
    tape_recipes = TapeRecipeService(files, projects)
    tape_impact_recipes = TapeImpactRecipeService(files, rigs, rig_io, projects)  # type: ignore[arg-type]
    tape_shear_recipes = TapeShearRecipeService(files, rigs, rig_io, projects)  # type: ignore[arg-type]
    links = RecipeLinkService(files, registry, projects, {
        RIG_LINK.kind: rig_recipes, TAPE_LINK.kind: tape_recipes, TAPE_IMPACT_LINK.kind: tape_impact_recipes,
        TAPE_SHEAR_LINK.kind: tape_shear_recipes})
    projects.attach_recipe_tabs(links.recipe_tabs)          # 시험 레시피만 있는 시험의 탭도 보인다
    projects.attach_recipe_pruner(prune_case_refs)          # 케이스 삭제 → 레시피 단계 참조 정리
    projects.attach_recipe_joiner(join_case_refs)           # 케이스 추가 → 같은 시험의 피팅 단계에 넣기
    projects.attach_profile_retargeter(retarget_profile_refs)  # 기본 프로필 변경 → 예전 기본을 쓰던 레시피도
    local_launcher = LocalWorkerLauncher(root, profile)
    presence: WorkerPresence = local_launcher.registry  # 프로젝트 worker 등록부(세대·heartbeat)
    launcher: WorkerLauncher | None = (ov.worker_launcher or local_launcher) if ov.launch_worker else None
    # 재료 계열 카탈로그(단계 22 K1): 기본(저장소) < 팀(설정 knowledge_dirs, 읽기 전용) < 사용자(설정 폴더 knowledge/)
    reader = RunReader(files, store)
    knowledge = KnowledgeService(knowledge_source(), projects, reader, registry, files=files)
    projects.attach_family_ids(knowledge.family_ids)
    projects.attach_default_limits(knowledge.manifest_default_limits)
    # 단계 22 K5 §9.4: 에이전트 재료 제안함(사용자 설정 폴더 agent/requests/, 이 프로젝트 키) → PKG 표 알림 띠
    knowledge.attach_proposals(AgentProposalInbox(LocalProjectFiles(user_settings_dir()), path_key(root), clock))
    runs = RunService(registry, files, store, catalog, YamlJsonRecipeReader(files), projects, clock,
                      default_profile=profile, launcher=launcher, project_root=str(root), links=links,
                      knowledge=knowledge)
    # 시험 레시피 삭제 거절: 끝나지 않은 실행의 동결 계획이 그 확정 스냅샷을 쓰면(worker가 실행 중에 읽는다)
    rig_recipes.attach_run_usage(lambda rid: runs.runs_using_snapshot(str(RIG_LINK.plan_field), rid))
    tape_recipes.attach_run_usage(lambda rid: runs.runs_using_snapshot(str(TAPE_LINK.plan_field), rid))
    tape_impact_recipes.attach_run_usage(lambda rid: runs.runs_using_snapshot(str(TAPE_IMPACT_LINK.plan_field), rid))
    tape_shear_recipes.attach_run_usage(lambda rid: runs.runs_using_snapshot(str(TAPE_SHEAR_LINK.plan_field), rid))
    bend_recipes = BendRecipeService(files, registry, projects, catalog)   # catalog: 방법 메쉬 설정(단계 18)
    links.attach(BEND_LINK.kind, bend_recipes)
    projects.attach_method_friction(bend_recipes.follow_case_friction)   # 조건 케이스 마찰 → 방법(단계 18 D2, E 전까지)
    compression_recipes = CompressionRecipeService(files, projects)      # 압축 시험 레시피(단계 29)
    compression_recipes.attach_run_usage(lambda rid: runs.runs_using_snapshot(str(COMPRESSION_LINK.plan_field), rid))
    links.attach(COMPRESSION_LINK.kind, compression_recipes)
    # 시험 레시피 전역 라이브러리(단계 25): 시험기 라이브러리와 같은 루트. 확정 서비스는 links에서 찾는다
    recipe_library = RecipeLibraryService(_recipe_library_store(library_files, ov.lock_label, clock), links, rigs,
                                          projects)
    # 예제 하중·시험 데이터: 곡선은 시험용 가상 솔버로 계산한다
    examples = ExampleLoadService(files, registry, catalog, projects, links,
                                  lambda case, snapshot: payload_curves(mock_response(case, snapshot), synthetic=True))
    approvals = ApprovalService(files, store, registry, catalog, clock)
    encoder = Mat024ErosionEncoder()
    exporter = LsDynaMatExporter(files, lambda ref: registry.get("material", ref),  # type: ignore[arg-type,return-value]
                                 lambda ref: encoder if ref == encoder.model_ref else _no_encoder(ref))
    publisher = PublishService(files, store, registry, catalog, clock, HtmlReportRenderer(files), exporter,
                               ZipArchiver(files), remove_file=_remover(root), save_copy=_save_copy)
    approvals.attach_plausibility(knowledge.check_run)
    approvals.attach_history(knowledge.record_decision)     # 단계 22 K4: 사람 수동 승인 → 피팅 이력(사용자 설정 폴더)
    publisher.attach_plausibility(knowledge.report)
    strength = BendStrengthService(files, store, registry, catalog, knowledge)
    publisher.attach_strength(strength.read)
    goals = GoalAdvisor(files, registry, store, catalog, projects)
    reader.attach_goals(goals.after, strength.read)

    def after_run(run_id: str) -> None:
        """종료 실행: 사전 승인 정책 평가(레시피 옵션) → 검토/부분 리포트(승인 시 카드) 발행."""
        for step in (approvals.evaluate_preauthorization, publisher.publish):
            try:
                step(run_id)  # type: ignore[arg-type]
            except MatfitError as e:
                if e.code != ErrorCode.INVALID_STATE:
                    raise

    # PC 전체의 동시 해석 자리(단계 37): 같은 솔버 실행 설정을 쓰는 실행·프로젝트가 '최대 동시 작업 수'를 나눠 쓴다.
    # 로컬 데이터 폴더(%LOCALAPPDATA%): 로밍·네트워크로 옮겨질 수 있는 사용자 설정 폴더에 SQLite를 두지 않는다
    slots = SqliteJobSlots(local_data_dir() / SLOTS_DB_NAME)
    executor = RunExecutor(registry, files, store, catalog, clock, sleep, slots=slots)
    # 보조 실행 프로세스(단계 37): 실행 하나를 도는 동안 다음 대기 실행(예: 가상검증 뒤 최적화)을 함께 돌린다
    helpers = LocalRunHelpers(root, profile) if ov.launch_worker else None
    worker = WorkerRuntime(store, executor, sleep=sleep, after_run=after_run, presence=presence,
                           helpers=helpers, run_slots=_run_slots_reader(files))
    library = LocalMaterialLibrary(files, registry)
    matnexus = OfflineMatNexusClient(files, library)
    # 프로젝트 매니페스트는 호출 시점에 읽는다(build_app 뒤 케이스·데이터셋이 바뀌어도 최신값 사용)
    studies = VirtualTestService(registry, projects.load, library, catalog, files, HtmlReportRenderer(files),
                                 clock, sleep, links=links, package_mesh=package_mesh_loader(files), slots=slots)
    packages = PackageImportService(files, rig_io, projects)
    specimen_library = SpecimenLibraryService(_specimen_library_store(library_files, ov.lock_label, clock), projects, packages,
                                              material_cards, links)
    lines = LocalLineAppender(root)
    matnexus_server = UrllibMatNexusTransport(), MatNexusAccountFile(default_account_path())
    return App(root, registry, projects, runs, worker, approval_service=approvals, publish_service=publisher,
               library=library, matnexus=matnexus, virtual_test_service=studies, profile_catalog=catalog,
               user_settings=JsonUserSettings(default_settings_path()), rigs=rigs, rig_recipes=rig_recipes,
               standin_rig=STANDIN_RIG, packages=packages, fixture_library=fixture_library,
               scatter=ScatterService(files, projects), bend_recipes=bend_recipes, recipe_links=links,
               material_cards=material_cards,
               verify=VerifyService(registry, files, store, catalog, projects, links, clock, default_profile=profile,
                                    renderer=HtmlReportRenderer(files)),
               run_reader=reader, line_appender=lines, clock=clock,
               agent_journal=AgentJournal(files, lines, clock), project_lock=lock, project_files=files,
               knowledge=knowledge, recipe_library=recipe_library, specimen_library=specimen_library,
               version_guard=version_guard, example_loads=examples,
               matnexus_cards=MatNexusImport(material_cards, *matnexus_server), matnexus_curves=MatNexusCurves(*matnexus_server),
               goal_advisor=goals, bend_strength=strength,
               specimens=SpecimenManager(files, projects, links, package_plan_refs, rename_plan_refs))


def backup_settings_on_update() -> Path | None:
    """다른 버전으로 처음 켰으면 사용자 설정 폴더를 백업한다(GUI 시작 때 한 번). 만든 백업 폴더 또는 None."""
    return backup_user_settings(default_settings_path().parent)


def build_user_settings() -> UserSettings:
    """프로젝트 없이 사용자별 설정(최근 프로젝트 등)을 연다(GUI와 같은 규칙: 깨진 파일은 `.bad`로 바꾼다). 읽기만 할
    곳(에이전트·`matfit agent connect`)은 `build_user_settings_reader`."""
    return JsonUserSettings(default_settings_path())


def build_user_settings_reader() -> ReadOnlyUserSettings:
    """프로젝트 없이 사용자별 설정의 최근·고정 프로젝트 목록을 읽기만 한다(`matfit agent connect`의 예전 연결 정리 대상
    목록, 단계 20 §10.5). 못 읽는 파일은 빈 목록 + `problem()` — 이름을 바꾸거나 쓰지 않는다(GUI 동작은 그대로)."""
    return ReadOnlyUserSettings(default_settings_path())


def knowledge_source() -> FileKnowledgeSource:
    """재료 계열 카탈로그 파일 층(단계 22 §3.1): 기본 `resources/knowledge/`, 팀 = 설정 키 `knowledge_dirs`(절대 경로
    목록, 읽기 전용), 사용자 = 설정 폴더 `knowledge/`. 설정은 읽기만 한다(깨진 설정 파일도 이름을 바꾸지 않음)."""
    teams = ReadOnlyUserSettings(default_settings_path()).get("knowledge_dirs", [])
    return FileKnowledgeSource(builtin_knowledge_dir(), user_settings_dir() / "knowledge",
                               teams if isinstance(teams, list) else [])


class _MaterialModelOnly:
    """프로젝트 없는 카탈로그 서비스용 레지스트리(재료 모델 파라미터만: 카탈로그 검사에 쓴다)."""

    def get(self, kind: str, ref: str) -> object:
        if kind == "material" and str(ref) == PlasticErosion.model_ref:
            return PlasticErosion()
        raise MatfitError(ErrorCode.NOT_FOUND, f"등록되지 않은 {kind}: {ref}")


def build_knowledge() -> KnowledgeService:
    """프로젝트 없이 병합 카탈로그만 읽는 서비스(`matfit knowledge families·validate`). 분류·실행 판정은 쓰지 않는다."""
    return KnowledgeService(knowledge_source(), None, None, _MaterialModelOnly())  # type: ignore[arg-type]


def _run_slots_reader(files: ProjectFiles) -> Callable[[str], tuple[str, int]]:
    """실행 → (솔버 실행 설정 ID, 최대 동시 작업 수): 제출 때 고정한 `runs/<id>/snapshot/execution_profile.json`.
    스냅샷은 바뀌지 않으므로 실행마다 한 번만 읽는다. 읽지 못하면 ("", 1) — 보조 실행을 띄우지 않는 쪽."""
    seen: dict[str, tuple[str, int]] = {}

    def read(run_id: str) -> tuple[str, int]:
        if run_id not in seen:
            try:
                prof = files.read_json(f"runs/{run_id}/snapshot/execution_profile.json")
                val = (str(prof.get("profile_id") or ""), max(1, int(prof.get("max_parallel_jobs") or 1)))
            except (MatfitError, OSError, ValueError, TypeError, AttributeError):
                return "", 1                      # 아직 안 쓴 스냅샷일 수 있다: 기억하지 않고 다음에 다시
            seen[run_id] = val
        return seen[run_id]

    return read


def user_settings_dir() -> Path:
    """사용자 설정 폴더(`settings.json`이 있는 곳: AP_PKG_MATFIT_SETTINGS의 폴더 → %APPDATA%\\ap_pkg_matfit →
    ~/.ap_pkg_matfit). 에이전트의 프로젝트 없는 감사 로그·Gemini 연결 기록이 `agent/` 아래에 있다(단계 20 §10.4)."""
    return default_settings_path().parent


class AgentProgram:
    """에이전트 작업 공간의 프로그램 단위 기능(단계 20 §10.4, `agent.workspace.ProgramHost` 구현): 프로젝트 열기,
    GUI 최근 프로젝트 목록(사용자 설정, 읽기 전용 — 깨진 파일도 이름을 바꾸지 않음), project.json 요약, 프로젝트 없이
    부른 도구의 감사 기록기(사용자 설정 폴더 기준 `agent/audit.jsonl`)·시계, 프로그램 레지스트리(registry_list). 만들
    때 파일을 쓰지 않는다.

    단계 20 A2(§9.3.7·§9.8·§9.9): 정책 파일 `agent_policy`·승인 키 `approval_keys`(읽기만)·사용자 설정 폴더 기준 파일
    `agent_files`(`agent/` 아래만 씀: 장부·승인 요청·사람 요청)·예산 잠금 `budget_lock`(`agent/budget.lock`)·다른 프로젝트
    실행 상태 `run_states`(읽기 전용), 새 프로젝트 `create_project`·`profile_exists`·`default_profile`·
    `remember_project`."""

    def __init__(self, profile: str | None = None, overrides: AppOverrides | None = None,
                 settings_path: Path | None = None) -> None:
        path = Path(settings_path) if settings_path is not None else default_settings_path()
        self.settings_dir = path.parent
        self._settings = ReadOnlyUserSettings(path)
        self._profile = profile
        self._overrides = overrides
        self.clock: Clock = (overrides.clock if overrides is not None and overrides.clock is not None
                             else _SystemClock())
        self.line_appender: LineAppender = LocalLineAppender(self.settings_dir)
        self._registry: Registry | None = None
        self._settings_path = path
        label = overrides.lock_label if overrides is not None else AppOverrides().lock_label
        self.agent_policy = FileAgentPolicySource(self.settings_dir)
        self.approval_keys = FileApprovalKeyStore(self.settings_dir)
        self.agent_files: ProjectFiles = LocalProjectFiles(self.settings_dir)
        self.budget_lock: ProjectLock = OsProjectLock(self.settings_dir, label, BUDGET_LOCK_REL)
        self._knowledge: KnowledgeService | None = None

    def knowledge(self) -> KnowledgeService:
        """프로젝트 없이 병합 카탈로그·피팅 이력만 읽는 서비스(단계 22 K5 `material_knowledge`, `build_knowledge`와 같음).
        처음 부를 때 만들고 그 뒤 재사용한다(카탈로그 파일이 바뀌면 서비스가 다시 읽는다). 아무것도 쓰지 않는다."""
        if self._knowledge is None:
            self._knowledge = build_knowledge()
        return self._knowledge

    @property
    def default_profile(self) -> str | None:
        """프로그램 기본 실행 프로필(`matfit mcp --profile`), 없으면 None."""
        return self._profile

    @property
    def registry(self) -> Registry:
        if self._registry is None:     # 등록 목록만 쓴다(솔버 제공자는 파일을 읽지 않음)
            self._registry = build_registry(_ReadOnlyFiles(self.settings_dir), None, self.clock)  # type: ignore[arg-type]
        return self._registry

    def recent_projects(self) -> tuple[str, ...]:
        return self._settings.recent_projects()

    def pinned_projects(self) -> tuple[str, ...]:
        return self._settings.pinned_projects()

    def settings_problem(self) -> str | None:
        """사용자 설정 파일을 못 읽으면 사유(그때 목록은 빈 것), 아니면 None."""
        return self._settings.problem()

    def peek_project(self, path: str) -> ProjectPeek:
        p = Path(path)
        try:
            exists = p.is_dir()
            is_project = exists and (p / PROJECT_FILE).is_file()
        except OSError:
            exists = is_project = False
        data: object = None
        if is_project:
            try:
                data = json.loads(read_bytes(p / PROJECT_FILE).decode("utf-8-sig"))
            except (OSError, ValueError):
                data = None
        meta = data if isinstance(data, dict) else {}
        name, pid = meta.get("name"), meta.get("project_id")
        return ProjectPeek(str(path), exists, is_project, name if isinstance(name, str) else None,
                           pid if isinstance(pid, str) else None)

    def open_project(self, root: Path) -> App:
        """폴더·project.json 확인 → 조립(v1 → MIGRATION_REQUIRED) → ProjectService로 읽힘. 조립 중 표준 출력은 표준
        오류로(MCP stdio). 최근 프로젝트 목록은 바꾸지 않는다."""
        root = Path(root).resolve()
        if not root.is_dir() or not (root / PROJECT_FILE).is_file():
            why = "폴더 없음" if not root.is_dir() else f"{PROJECT_FILE} 없음"
            raise MatfitError(ErrorCode.NOT_FOUND, f"matfit 프로젝트 폴더가 아니다: {root} ({why})",
                              issues=(Issue(ErrorCode.NOT_FOUND, "path", why),))
        with contextlib.redirect_stdout(sys.stderr):
            app = build_app(root, self._profile, self._overrides)
            app.project_service.load()
        return app

    # -------------------------------------------------------------- 단계 20 A2

    def run_states(self, refs: Iterable[tuple[str, str]]) -> dict[tuple[str, str], str | None]:
        """(project_root, run_id) → 실행 상태. 각 프로젝트 실행 색인을 읽기 전용으로(못 읽으면 None, §9.8.4)."""
        by_root: dict[str, list[str]] = {}
        for root, run_id in refs:
            by_root.setdefault(str(root), []).append(str(run_id))
        out: dict[tuple[str, str], str | None] = {}
        for root, ids in by_root.items():
            states = read_run_statuses(root, ids)
            for run_id in ids:
                out[(root, run_id)] = states.get(run_id)
        return out

    def profile_exists(self, profile_id: str, root: Path | None = None) -> bool:
        """실행 프로필이 있는가(내장·머신 프로필, `root`를 주면 그 폴더 `config/profiles`도). 파일을 쓰지 않는다."""
        mpp_bat = default_mpp_batch()
        base = Path(root) if root is not None else self.settings_dir / ".no_project"
        catalog = FileProfileCatalog(base, machine_file=machine_profile_path(),
                                     machine_optional=not machine_profile_explicit(),
                                     default_mpp_command=batch_command(mpp_bat) if mpp_bat else ())
        try:
            catalog.execution(profile_id)
        except MatfitError:
            return False
        return True

    def create_project(self, root: Path, template_id: str, project_id: str, name: str, profile_id: str,
                       provenance: Mapping[str, Any]) -> None:
        """템플릿 새 프로젝트(GUI의 '예시로 시작'과 같은 서비스): 폴더 만들기(없을 때, 부모는 있어야 함) → 조립
        (worker 없이) → `project_templates.create_project` → `agent/created.json` = `provenance`(§9.11). 빈 폴더·허용
        폴더 검사는 도구가 먼저 한다. 실패해도 반쯤 만든 폴더를 지우지 않는다(§9.3.7)."""
        root = Path(root)
        root.mkdir(exist_ok=True)
        ov = replace(self._overrides or AppOverrides(), launch_worker=False)
        with contextlib.redirect_stdout(sys.stderr):
            app = build_app(root, self._profile, ov)
            project_templates.create_project(app.project_service, template_id, project_id, name, profile_id,
                                             links=app.recipe_links)
        LocalProjectFiles(root.resolve()).write_json_atomic(AGENT_CREATED_REL, dict(provenance),
                                                            kind="agent_created")

    def remember_project(self, path: str | Path) -> bool:
        """GUI 최근 프로젝트 맨 앞에 더한다. 사용자 설정을 못 읽으면(`settings_problem`) 쓰지 않고 False."""
        if ReadOnlyUserSettings(self._settings_path).problem() is not None:
            return False
        try:
            JsonUserSettings(self._settings_path).add_recent_project(str(path))
        except (OSError, ValueError, MatfitError):
            return False
        return True


def build_agent_host(profile: str | None = None, overrides: AppOverrides | None = None) -> AgentProgram:
    """에이전트 작업 공간 호스트(`matfit mcp`·`matfit tools call`, 단계 20 §10.4)."""
    return AgentProgram(profile, overrides)


def build_material_cards(library_root: Path | None = None, clock: Clock | None = None) -> MaterialCardLibrary:
    """프로젝트 없이 재료카드 전역 라이브러리만 조립한다(`matfit cards …`). 루트: 인자 → AP_PKG_MATFIT_LIBRARY →
    사용자 설정 폴더/library."""
    root = Path(library_root) if library_root is not None else default_library_root(default_settings_path())
    return MaterialCardLibrary(LocalProjectFiles(root), LsDynaMaterialCardReader(), clock or _SystemClock(),
                               PlasticErosion(), Mat024ErosionEncoder())


def build_cohesive_check(folder: Path) -> CohesiveCheckService:
    """점착 요소 1개 확인 덱(`matfit cohesive …`, 단계 26 §9). `folder` = 확인 폴더(프로젝트가 아님)."""
    files = LocalProjectFiles(Path(folder))
    return CohesiveCheckService(files, LsDynaCohesiveCheck(files), PlasticErosion(), Mat024ErosionEncoder(),
                                build_knowledge())


def build_v2_check(root: Path, library_root: Path | None = None) -> V2Check:
    """v1 변환 검사용 서비스 묶음(v2 load·방법 검사·조합 표). SqliteRunStore를 만들지 않고 `ensure_builtin`·
    `migrate_to_library`를 부르지 않는다(전역 라이브러리는 읽기만)."""
    root = Path(root)
    files = LocalProjectFiles(root)
    clock = _SystemClock()
    catalog = FileProfileCatalog(root, machine_file=machine_profile_path(), machine_optional=True)
    registry = build_registry(files, None, clock)
    projects = ProjectService(files, CsvCurveImporter(files), catalog, registry)
    rig_io = LsDynaRigIO()
    library = FixtureLibrary(_ReadOnlyFiles(Path(library_root or default_library_root(default_settings_path()))), rig_io)
    rigs = ProjectRigs(files, rig_io, library)
    rig_recipes = RigRecipeService(files, rigs, rig_io, projects)  # type: ignore[arg-type]
    projects.attach_chit(rigs, rig_recipes, STANDIN_RIG)
    tape_impact = TapeImpactRecipeService(files, rigs, rig_io, projects)  # type: ignore[arg-type]
    links = RecipeLinkService(files, registry, projects, {
        RIG_LINK.kind: rig_recipes, TAPE_LINK.kind: TapeRecipeService(files, projects),
        TAPE_IMPACT_LINK.kind: tape_impact,
        TAPE_SHEAR_LINK.kind: TapeShearRecipeService(files, rigs, rig_io, projects)})  # type: ignore[arg-type]
    bend = BendRecipeService(files, registry, projects, catalog)
    links.attach(BEND_LINK.kind, bend)
    links.attach(COMPRESSION_LINK.kind, CompressionRecipeService(files, projects))
    return V2Check(projects, links, bend, rig_recipes)


class _MigrationEnv:
    """`MigrationEnv`: 복사기·레지스트리(읽기 전용 파일)·카탈로그(메쉬 읽기)·v2 검사 묶음."""

    def __init__(self, library_root: Path | None) -> None:
        self.copier = LocalTreeCopier()
        self._library_root = library_root

    def registry(self, root: str) -> Registry:
        return build_registry(_ReadOnlyFiles(Path(root)), None, _SystemClock())  # type: ignore[arg-type]

    def catalog(self, root: str) -> ProfileCatalog:
        return FileProfileCatalog(Path(root))

    def check(self, root: str) -> V2Check:
        return build_v2_check(Path(root), self._library_root)

    def recipes(self, root: str) -> YamlJsonRecipeReader:
        return YamlJsonRecipeReader(_ReadOnlyFiles(Path(root)))  # type: ignore[arg-type]


@dataclass(frozen=True)
class V1Migration:
    """v1 → v2 복사본 변환(화면·CLI는 이것만 부른다, 단계 18 D3 §2.1)."""
    env: _MigrationEnv

    def plan(self, src: str | Path, dest: str | Path | None = None, *, hardlink: bool = True) -> MigrationPlan:
        return plan_v1(str(src), str(dest) if dest else None, env=self.env, hardlink=hardlink)

    def check_dest(self, plan: MigrationPlan, dest: str | Path, *, hardlink: bool = True) -> DestCheck:
        return check_dest(plan, str(dest), self.env.copier, hardlink)

    def convert(self, src: str | Path, dest: str | Path | None = None, *, hardlink: bool = True,
                progress: Callable[[MigrationProgress], None] | None = None,
                cancel: Callable[[], bool] | None = None) -> MigrationResult:
        return convert_v1(str(src), self.env.copier, str(dest) if dest else None, env=self.env, hardlink=hardlink,
                          progress=progress, cancel=cancel)


def build_v1_migration(library_root: Path | None = None) -> V1Migration:
    return V1Migration(_MigrationEnv(library_root))


def _no_encoder(ref: str):
    raise MatfitError(ErrorCode.NOT_FOUND, internal_error(f"lsdyna@1에 {ref} 인코더가 없음"))
