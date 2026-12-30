"""Application 포트(Protocol)와 포트 경계 DTO.

레시피 DTO(`RecipeSpec` 계열)와 RunStore DTO(`JobRecord`, `RunUpdate` …)는 Application이 직접 쓰므로
여기 정의하고 `infrastructure.files.recipe_io`·`infrastructure.storage.sqlite_runs`가 다시 내보낸다.
"""
from __future__ import annotations

from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Iterator, Literal, Mapping, Protocol, Sequence

from ap_pkg_matfit.domain.chit_spec import RigRecipe
from ap_pkg_matfit.domain.curves import CurveSeries
from ap_pkg_matfit.domain.dupont_spec import TapeImpactRecipe
from ap_pkg_matfit.domain.errors import ErrorCode
from ap_pkg_matfit.domain.geometry import Geometry
from ap_pkg_matfit.domain.hashing import OMIT_DEFAULT, content_hash
from ap_pkg_matfit.domain.materials import MaterialState, ParameterSet
from ap_pkg_matfit.domain.refs import RunId
from ap_pkg_matfit.domain.mesh import MeshResult, MeshSpec
from ap_pkg_matfit.domain.objectives import GatePolicy, ObjectiveSpec
from ap_pkg_matfit.domain.refs import ArtifactRef, WorkspaceRef
from ap_pkg_matfit.domain.results import SimulationResult
from ap_pkg_matfit.domain.rig import RigConfig, RigMesh, RigModel
from ap_pkg_matfit.domain.specimen_load import LoadLine
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.tests import OutputRequest, TestSetup

from .events import NewEvent, RunEvent, RunStatus

if TYPE_CHECKING:
    import numpy as np

    from ap_pkg_matfit.domain.knowledge.catalog import AliasEntry

    from .approval_service import ApprovedMaterialSet
    from .publish_service import ReportData
    from .verify_service import CellCurve, VerifyRunResult
    from .virtual_test_service import DesignStudyResult


class Clock(Protocol):
    def now_utc(self) -> str: ...


DEFAULT_LICENSE_PATTERNS: tuple[str, ...] = (r"(?i)LICENSE.*unavailable", r"(?i)No license")
# 원격 HPC 감시자(단계 23): 게이트웨이가 잡을 받았지만 SLURM에는 아직 없다는 뜻의 원격 상태
DEFAULT_WATCH_ABSENT_STATES: tuple[str, ...] = ("SUBMITTED", "QUEUED", "WAITING", "UPLOADING", "CREATED", "NEW",
                                                "ACCEPTED")


@dataclass(frozen=True, slots=True)
class ExecutionProfile:
    profile_id: str
    solver_ref: str                                    # "mock@1" | "lsdyna@1"
    executor: Literal["local_process", "in_process", "remote_gateway"] = "local_process"  # remote_gateway: 단계 21
    solver_mode: Literal["smp", "mpp", "gpu"] = "smp"
    solver_command: tuple[str, ...] = ()               # 자리표시 {input} {ncpu} {memory} {workdir} {device}
    ncpu: int = 1
    memory: str = ""
    max_parallel_jobs: int = 1
    job_timeout_s: float = 3600.0
    poll_interval_s: float = 1.0
    max_attempts: int = 3
    backoff_s: float = 30.0
    license_wait_s: float = 60.0                       # 10 ≤ 값 ≤ 600 (설계서 §11-2)
    license_max_retries: int = 10
    lease_s: float = 60.0
    synthetic_allowed: bool = False                    # False = 가상 시험 데이터를 이 설정으로 맞추면 검사에서 경고한다(막지 않는다)
    # 솔버 로그에서 라이선스 부족을 판별하는 정규식(비0 종료일 때 local_process가 사용)
    license_patterns: tuple[str, ...] = DEFAULT_LICENSE_PATTERNS
    # GPU Dyna(solver_mode="gpu", 이슈 #34). 기본값이면 JSON·해시에서 빠진다(예전 프로필·계획 해시 불변).
    gpu_device: str = field(default="", metadata={OMIT_DEFAULT: True})          # 예: cuda:1 (비우면 솔버 기본)
    gpu_precision: Literal["mixed", "fp64"] = field(default="mixed", metadata={OMIT_DEFAULT: True})
    verify_profile: str = field(default="", metadata={OMIT_DEFAULT: True})      # GPU 최적화 확정 카드 LS-DYNA 검증용 프로필 ID
    # 원격 HPC 게이트웨이(executor="remote_gateway", 단계 21). 기본값이면 JSON·해시에서 빠진다.
    # gateway_url은 머신 경로처럼 머신 프로필에서만 받는다(프로젝트 설정 불가). 개인 토큰은 프로필에 두지 않는다.
    gateway_url: str = field(default="", metadata={OMIT_DEFAULT: True})         # 예: https://<호스트>/<경로>
    gateway_app: str = field(default="lsdyna", metadata={OMIT_DEFAULT: True})   # 게이트웨이 앱 id
    # 원격 HPC 잡 전달 감시자(단계 23, executor="remote_gateway"만 읽는다). 기본값이면 JSON·해시에서 빠진다.
    watch_confirm_s: float = field(default=180.0, metadata={OMIT_DEFAULT: True})     # T1 등록 마감
    watch_confirm_checks: int = field(default=3, metadata={OMIT_DEFAULT: True})      # T1 연속 부재 확인 수
    watch_resubmit_max: int = field(default=2, metadata={OMIT_DEFAULT: True})        # 시도 폴더당 재제출(0 = 기록만)
    watch_resubmit_backoff_s: tuple[float, ...] = field(default=(60.0, 180.0), metadata={OMIT_DEFAULT: True})
    watch_progress_s: float = field(default=300.0, metadata={OMIT_DEFAULT: True})    # T2 진척 확인 간격
    watch_stall_warn_s: float = field(default=1800.0, metadata={OMIT_DEFAULT: True})  # T2 무변화 경고
    watch_pending_warn_s: float = field(default=7200.0, metadata={OMIT_DEFAULT: True})  # T3 대기 경고
    watch_absent_states: tuple[str, ...] = field(default=DEFAULT_WATCH_ABSENT_STATES, metadata={OMIT_DEFAULT: True})


# 감시자 필드 범위(계약 stage23 §6): 필드 → (최소, 최대)
_WATCH_RANGES: Mapping[str, tuple[float, float]] = MappingProxyType({
    "watch_confirm_s": (60.0, 1800.0), "watch_confirm_checks": (2, 10), "watch_resubmit_max": (0, 5),
    "watch_progress_s": (60.0, 3600.0), "watch_stall_warn_s": (300.0, 86400.0),
    "watch_pending_warn_s": (600.0, 172800.0),
})
_WATCH_INTS = ("watch_confirm_checks", "watch_resubmit_max")


def _is_num(v: object, integer: bool = False) -> bool:
    if isinstance(v, bool):
        return False
    return isinstance(v, int) if integer else isinstance(v, (int, float)) and v == v and abs(v) != float("inf")


def watch_profile_issues(p: ExecutionProfile) -> tuple[tuple[str, str], ...]:
    """감시자 필드(`watch_*`) 범위 검사 → (필드, 사유) 목록. 프로필 카탈로그와 실행 전 점검이 같이 쓴다."""
    out: list[tuple[str, str]] = []
    for name, (lo, hi) in _WATCH_RANGES.items():
        v = getattr(p, name)
        if not _is_num(v, name in _WATCH_INTS) or not (lo <= v <= hi):
            kind = "정수" if name in _WATCH_INTS else "수"
            out.append((name, f"{lo:g} ≤ {name} ≤ {hi:g}인 {kind}여야 한다: {v!r}"))
    b = p.watch_resubmit_backoff_s
    if (not isinstance(b, (tuple, list)) or not (1 <= len(b) <= 5)
            or not all(_is_num(x) and 10.0 <= x <= 1800.0 for x in b)):
        out.append(("watch_resubmit_backoff_s", f"watch_resubmit_backoff_s는 10~1800 s 값 1~5개여야 한다: {b!r}"))
    s = p.watch_absent_states
    if (not isinstance(s, (tuple, list))
            or not all(isinstance(x, str) and x.strip() and x == x.strip().upper() for x in s)):
        out.append(("watch_absent_states", f"watch_absent_states는 대문자 상태 문자열 목록이어야 한다: {s!r}"))
    return tuple(out)


NCPU_ENV = "AP_PKG_MATFIT_NCPU"   # 로컬 실행기가 솔버 프로세스에 넣는 코어 수(배치 파일이 읽는다)


def command_target(command: Sequence[str]) -> str:
    """솔버 명령에서 존재를 확인할 대상: `cmd /c <배치> ...`면 배치 경로, 아니면 첫 요소. 빈 명령은 ""."""
    cmd = [str(c) for c in command]
    if not cmd:
        return ""
    head = cmd[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
    if head in ("cmd", "cmd.exe"):
        for i, part in enumerate(cmd[1:-1], start=1):
            if part.lower() in ("/c", "/k"):
                return cmd[i + 1]
    return cmd[0]


@dataclass(frozen=True, slots=True)
class ExecutionProfileInfo:
    """실행 프로필 목록 항목(환경 탭 표시용). source: builtin(내장) | machine(머신 프로필 등록) | project."""
    profile_id: str
    source: Literal["builtin", "machine", "project"]
    solver_ref: str = ""
    solver_mode: str = "smp"
    executor: str = "local_process"
    solver_command: tuple[str, ...] = ()
    ncpu: int = 1
    memory: str = ""
    max_parallel_jobs: int = 1
    machine_override: bool = False      # 내장 id에 머신 프로필 덮어쓰기가 있다(초기화로 제거 가능)
    command_status: Literal["set", "unset", "missing", "none"] = "unset"   # none: 명령이 필요 없음(in_process)
    error: str = ""                     # 프로필을 읽지 못한 이유(있으면 나머지 값은 비어 있을 수 있다)
    gpu_device: str = ""
    gpu_precision: str = "mixed"
    verify_profile: str = ""
    gateway_url: str = ""               # 원격 HPC 게이트웨이(executor="remote_gateway")
    gateway_app: str = ""
    token_set: bool = False             # 이 컴퓨터에 게이트웨이 개인 토큰이 저장돼 있다(값은 싣지 않는다)


class ExecutionProfileStore(Protocol):
    """머신 프로필(사용자별 기본 파일 또는 `AP_PKG_MATFIT_MACHINE_PROFILE`)의 실행 프로필 등록·수정·삭제.
    구현: infrastructure.files.profiles.FileProfileCatalog."""

    def list_execution_profiles(self) -> tuple[ExecutionProfileInfo, ...]: ...

    def machine_execution_entry(self, profile_id: str) -> Mapping[str, object]:
        """머신 프로필에 등록된 원본 필드(없으면 빈 dict)."""
        ...

    def save_machine_execution(self, profile_id: str, fields: Mapping[str, object]) -> None:
        """`execution.<id>`에 필드를 병합 저장(원자적 쓰기, 다른 키 보존). 내장에 없는 id면 종류별 내장 기본값을 채운다."""
        ...

    def delete_machine_execution(self, profile_id: str) -> None:
        """머신 등록(또는 내장 id의 머신 덮어쓰기)을 지운다. 내장만 있는 id는 INVALID_STATE."""
        ...

    def machine_profile_location(self) -> str:
        """머신 프로필 파일 경로(없으면 "")."""
        ...

    def save_gateway_token(self, profile_id: str, token: str) -> None:
        """원격 HPC 게이트웨이 개인 토큰(PAT)을 이 컴퓨터의 사용자 폴더에 저장한다(빈 값이면 지운다).
        프로젝트 폴더·머신 프로필·로그에는 쓰지 않는다(단계 21)."""
        ...

    def check_gateway(self, url: str, app: str, token: str, profile_id: str = "") -> str:
        """게이트웨이 연결 시험(토큰이 비면 profile_id의 저장 토큰). 성공 문구, 실패면 MatfitError."""
        ...


@dataclass(frozen=True, slots=True)
class CardContext:
    solver_ref: str
    unit_system: str                                   # == REQUIRED_UNIT_SYSTEM
    mid_map: tuple[tuple[str, int], ...]               # 재료 키 → MID
    mid_range: tuple[int, int] = (1, 999)
    title_prefix: str = ""


@dataclass(frozen=True, slots=True)
class CardBundle:
    model_ref: str
    encoder_version: str
    text: str
    mids: tuple[tuple[str, int], ...]
    sha256: str


class MaterialEncoder(Protocol):
    model_ref: str
    encoder_version: str

    def encode(self, state: MaterialState, ctx: CardContext) -> CardBundle: ...


@dataclass(frozen=True, slots=True)
class ChannelMap:
    channel: str
    source: str
    entity_id: int
    component: str
    sign: float = 1.0
    scale: float = 1.0
    # nodout 절점이 강체 파트에 속하면 그 PID(0 = 변형체·미상). nodout이 없는 GPU 판독기는 rbdout으로 읽는다.
    # 기본값이면 JSON·해시에서 빠진다(예전 매핑 해시 불변)
    rigid_pid: int = field(default=0, metadata={OMIT_DEFAULT: True})


@dataclass(frozen=True, slots=True)
class OutputMapping:
    channels: tuple[ChannelMap, ...]
    curves: tuple[tuple[str, str, str], ...]           # (곡선 이름, x 채널, y 채널); x="time"이면 시간축


_MESH_FP: dict[int, tuple[MeshResult, str]] = {}


def _cached_mesh_fingerprint(mesh: MeshResult) -> str:
    """MeshResult.fingerprint() 메모(불변 객체이므로 id로 캐시; 참조를 쥐어 id 재사용을 막는다)."""
    hit = _MESH_FP.get(id(mesh))
    if hit is not None and hit[0] is mesh:
        return hit[1]
    if len(_MESH_FP) >= 256:
        _MESH_FP.clear()
    fp = mesh.fingerprint()
    _MESH_FP[id(mesh)] = (mesh, fp)
    return fp


@dataclass(frozen=True, eq=False, slots=True)
class SimulationCase:
    job_id: str
    case: CaseSpec
    setup: TestSetup
    geometry: Geometry
    mesh: MeshResult
    material: MaterialState
    card_context: CardContext
    locked_keys: tuple[str, ...] = ()
    lock_static_hash: str | None = None

    def input_fingerprint(self) -> str:
        return content_hash({
            "case": self.case, "setup": self.setup, "mesh": _cached_mesh_fingerprint(self.mesh),
            "material": self.material, "ctx": self.card_context,
            "lock_static_hash": self.lock_static_hash,
        })


@dataclass(frozen=True, slots=True)
class DeckRef:
    main: ArtifactRef
    includes: tuple[ArtifactRef, ...]
    output_mapping: OutputMapping
    fingerprint: str


@dataclass(frozen=True, slots=True)
class JobSpec:
    job_id: str
    workdir: WorkspaceRef
    deck: DeckRef
    ncpu: int
    memory: str
    timeout_s: float
    input_fingerprint: str


@dataclass(frozen=True, slots=True)
class JobHandle:
    job_id: str
    pid: int | None
    started_utc: str
    scheduler_id: str | None = None


class JobState(StrEnum):
    QUEUED = "queued"
    STARTING = "starting"
    RUNNING = "running"
    WAITING_LICENSE = "waiting_license"
    FINISHED = "finished"
    FAILED = "failed"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class JobStatus:
    state: JobState
    exit_code: int | None = None
    error_code: ErrorCode | None = None
    detail: str = ""


@dataclass(frozen=True, slots=True)
class RawResultRef:
    job_id: str
    workdir: WorkspaceRef
    files: tuple[ArtifactRef, ...]


class DeckBuilder(Protocol):
    def build(self, case: SimulationCase, request: OutputRequest, target: WorkspaceRef) -> DeckRef: ...


class JobExecutor(Protocol):
    def submit(self, spec: JobSpec) -> JobHandle: ...

    def poll(self, handle: JobHandle) -> JobStatus: ...

    def cancel(self, handle: JobHandle) -> None: ...


class JobSlots(Protocol):
    """PC 전체의 동시 해석 자리(단계 37). 키(솔버 실행 설정 ID)마다 동시에 도는 잡을 `limit`개까지만 허락한다 — 같은
    프로젝트의 여러 실행(최적화·가상검증)과 다른 프로젝트의 실행이 함께 나눠 쓴다. 자리 하나 = 잡 하나(`holder` =
    실행기마다 다른 접두어 + 잡 id).

    `acquire`: 자리를 잡으면 True(이미 그 잡이 쥐고 있으면 만료만 연장). `force`면 한도를 넘어도 잡는다(장애 전에 제출해
    이미 돌고 있는 잡을 다시 붙잡을 때). `renew`: 쥔 자리들의 만료 연장(만료로 지워졌으면 한도와 관계없이 다시 넣는다 —
    잡은 아직 돌고 있다). `release`: 놓기(없으면 아무 일 없음).
    자리는 `ttl_s` 안에 연장하지 않거나 쥔 프로세스가 죽으면 저절로 풀린다."""

    def acquire(self, key: str, limit: int, holder: str, ttl_s: float, force: bool = False) -> bool: ...

    def renew(self, key: str, holders: Sequence[str], ttl_s: float) -> None: ...

    def release(self, holder: str) -> None: ...


class ResultReader(Protocol):
    def read(self, raw: RawResultRef, mapping: OutputMapping) -> SimulationResult: ...


@dataclass(frozen=True, slots=True)
class SolverCapabilities:
    solver_ref: str
    tests: tuple[str, ...]
    material_models: tuple[str, ...]
    channels: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SolverComponents:
    deck_builder: DeckBuilder
    executor: JobExecutor
    reader: ResultReader
    encoders: tuple[tuple[str, MaterialEncoder], ...]


class SolverProvider(Protocol):
    solver_ref: str

    def capabilities(self) -> SolverCapabilities: ...

    def components(self, profile: ExecutionProfile) -> SolverComponents: ...


class SpecimenLoadReader(Protocol):
    """소재에 가해진 하중을 읽을 줄 아는 `SolverProvider`가 더 갖는 메서드(단계 33). 재는 하중이 소재 하중과 다른 시험
    (`TestKind.load_at_specimen` 끔)에만 부른다."""

    def specimen_load(self, case: CaseSpec, snapshot: Any | None, workdir: WorkspaceRef,
                      result: SimulationResult) -> tuple[tuple[LoadLine, ...], str]:
        """끝난 잡의 작업 폴더와 판독해 둔 결과 → (하중 이력, 무엇을 읽은 값인지). 읽지 못하면 MatfitError."""
        ...


class ProjectFiles(Protocol):     # 프로젝트 루트 기준 상대 경로만 받는다
    def write_bytes_atomic(self, rel: str, data: bytes, kind: str, format_version: int = 1) -> ArtifactRef: ...

    def write_json_atomic(self, rel: str, obj: object, kind: str) -> ArtifactRef: ...

    def read_bytes(self, rel: str, expect_sha256: str | None = None) -> bytes: ...

    def read_json(self, rel: str) -> object: ...

    def exists(self, rel: str) -> bool: ...

    def remove_dir(self, rel_dir: str, within: str) -> bool:
        """폴더 `rel_dir`을 지운다. `within` 바로 아래의 일반 폴더(실제 경로도 `within` 바로 아래 같은 이름, 링크·연결
        지점 아님)가 아니면 INVALID_INPUT(아무것도 지우지 않음), 없으면 False. 시험 레시피 삭제처럼 자기 폴더만 지우는
        곳에서 쓴다."""
        ...


class LineAppender(Protocol):
    """추가 전용 한 줄 기록(감사 로그 jsonl 등, 단계 20). 프로젝트 루트 기준 상대 POSIX 경로만 받는다.
    한 줄(줄바꿈 없음, UTF-8 ≤ 16 KiB)을 끝에 붙이고 디스크에 내린다(flush + fsync). 규칙 위반은 INVALID_INPUT."""

    def append_line(self, rel: str, line: str) -> None: ...


PROJECT_LOCK_REL = ".runtime/project.lock"     # 프로젝트 잠금 파일(프로젝트 상대, 단계 20 A2 §9.6)


class ProjectLock(Protocol):
    """프로젝트(또는 사용자 설정 폴더 예산 장부) 잠금(단계 20 A2 §9.6.1). 구현: infrastructure.files.project_lock.
    OsProjectLock(Windows `msvcrt.locking`, POSIX `fcntl.flock`). 같은 프로세스·스레드에서 재진입 가능(바깥 한 번만 OS
    잠금). `timeout_s` 안에 못 잡으면 `MatfitError(CONFLICT, retryable, detail reason=lock_timeout·waited_s·lock_path·
    holder)`."""
    path: str                       # 잠금 파일(루트 상대 POSIX)

    def hold(self, timeout_s: float) -> AbstractContextManager[None]: ...


class NullProjectLock:  # ProjectLock
    """아무것도 잡지 않는 잠금(단위 시험·잠금 없이 조립한 ProjectService 기본값)."""
    path = PROJECT_LOCK_REL

    @contextmanager
    def hold(self, timeout_s: float) -> Iterator[None]:
        yield


class AgentPolicySource(Protocol):
    """에이전트 정책 파일(`<사용자 설정 폴더>/agent_policy.json`, 단계 20 A2 §9.8). 구현:
    infrastructure.files.agent_settings.FileAgentPolicySource. 형식 검사는 application(`agent_policy.load_policy`)."""
    path: str                       # 표시용 절대 경로

    def read(self) -> bytes | None:
        """파일 내용. 파일이 없으면 None(= 기본 정책), 읽기 실패는 OSError."""
        ...


class ApprovalKeyStore(Protocol):
    """승인 서명 키(`<사용자 설정 폴더>/agent_approval.key`, 단계 20 A2 §9.9.2). 서버는 읽기만 한다(만드는 것은 GUI
    A4). 구현: infrastructure.files.agent_settings.FileApprovalKeyStore."""
    path: str                       # 표시용 절대 경로

    def read(self) -> bytes | None:
        """키 바이트(32 B). 없거나 형식이 틀리면 None(= 모든 승인 무효)."""
        ...


@dataclass(frozen=True, slots=True)
class ValidationProfile:
    """독립 검증(순위 비교) 프로필: 비교 지표와 우열 방향·동률 허용차."""
    profile_id: str
    metric: str
    better: Literal["higher", "lower"]
    tie_tolerance: float = 0.03


class ProfileCatalog(Protocol):
    def execution(self, profile_id: str) -> ExecutionProfile: ...

    def objective(self, objective_id: str) -> ObjectiveSpec: ...

    def gate(self, profile_id: str, policy: str) -> GatePolicy: ...

    def mesh(self, mesh_id: str) -> MeshSpec: ...

    def validation(self, profile_id: str) -> ValidationProfile: ...

    # 단계 20 A2 §9.7(P1이 FileProfileCatalog에 구현): 프로젝트 덮어쓰기를 건너뛴 내장 리소스 값(없으면 None).
    def builtin_gate(self, profile_id: str, policy: str) -> GatePolicy | None: ...

    def builtin_objective(self, objective_id: str) -> ObjectiveSpec | None: ...


# ---------------------------------------------------------------- 레시피 v1

@dataclass(frozen=True, slots=True)
class OptimizerSpec:
    id: str
    max_evaluations: int
    batch_size: int | None = None


@dataclass(frozen=True, slots=True)
class GateRef:
    policy: Literal["stop", "continue_with_warning"]
    profile: str


@dataclass(frozen=True, slots=True)
class StageSpec:
    id: str
    test: str
    cases: tuple[str, ...]
    material_keys: tuple[str, ...]
    optimizer: OptimizerSpec
    objective: str
    gate: GateRef
    outputs: tuple[tuple[str, str], ...] = ()
    lock_from: str | None = None
    parallel: bool = False
    lock_confirmation: Literal["auto", "manual"] = "auto"


class UserSettings(Protocol):
    """사용자별 설정(최근 프로젝트 등). 구현: infrastructure.files.user_settings.JsonUserSettings."""

    def recent_projects(self) -> tuple[str, ...]: ...

    def add_recent_project(self, path: str) -> tuple[str, ...]:
        """맨 앞에 넣고 중복 제거(정규화 경로 대소문자 무시), 최대 10개. 갱신된 목록을 돌려준다."""
        ...

    def pinned_projects(self) -> tuple[str, ...]:
        """고정 프로젝트(최근 10개 제한과 무관하게 유지)."""
        ...

    def set_project_pinned(self, path: str, pinned: bool) -> tuple[str, ...]:
        """고정/고정 해제. 갱신된 고정 목록을 돌려준다."""
        ...

    def remove_recent_project(self, path: str) -> None:
        """최근·고정 목록 모두에서 뺀다."""
        ...

    def prune_missing_projects(self) -> tuple[str, ...]:
        """project.json이 없는 경로를 최근·고정 모두에서 지우고, 지운 경로를 돌려준다."""
        ...

    def get(self, key: str, default: object = None) -> object: ...

    def set(self, key: str, value: object) -> None: ...


@dataclass(frozen=True, slots=True)
class ProjectInputs:
    package: str
    material_model: str
    mesh: str


@dataclass(frozen=True, slots=True)
class ValidationSpec:
    profile: str
    comparison_sets: tuple[str, ...]
    required_for_release: bool = False


@dataclass(frozen=True, slots=True)
class PublishSpec:
    approval_mode: Literal["manual", "preauthorized"] = "manual"
    outputs: tuple[str, ...] = ("html", "csv")
    retention_profile: str = "keep_all"
    preauthorization_policy: str | None = None


@dataclass(frozen=True, slots=True)
class RecipeSpec:
    schema_version: int
    id: str
    revision: int
    execution_profile: str
    project_inputs: ProjectInputs
    stages: tuple[StageSpec, ...]
    seed: int = 0
    validation: ValidationSpec | None = None
    publish: PublishSpec = PublishSpec()


class RecipeReader(Protocol):
    def read(self, rel_path: str) -> tuple[RecipeSpec, str]: ...   # (spec, 원본 sha256)


@dataclass(frozen=True, slots=True)
class ImportSpec:
    x_column: str
    y_column: str
    x_unit: str
    y_unit: str
    x_kind: str
    sign_x: float = 1.0
    sign_y: float = 1.0
    delimiter: str = ","
    skip_rows: int = 0
    replicate_id: str = ""


class CurveImporter(Protocol):
    def read(self, source: ArtifactRef, mapping: ImportSpec) -> CurveSeries: ...


# ---------------------------------------------------------------- RunStore

@dataclass(frozen=True, slots=True)
class JobRecord:
    job_id: str
    stage_id: str
    candidate_id: str | None
    case_id: str
    state: JobState
    attempt: int
    input_fingerprint: str
    pid: int | None
    result_path: str | None
    result_sha256: str | None
    error_code: str | None


@dataclass(frozen=True, slots=True)
class CheckpointPointer:
    seq: int
    path: str
    sha256: str


@dataclass(frozen=True, slots=True)
class RunUpdate:
    expected_generation: int
    status: RunStatus | None = None
    jobs: tuple[JobRecord, ...] = ()
    events: tuple[NewEvent, ...] = ()
    checkpoint: CheckpointPointer | None = None
    error_code: str | None = None
    approval_state: str | None = None


@dataclass(frozen=True, slots=True)
class RunState:
    run_id: str
    status: RunStatus
    plan_hash: str
    generation: int
    owner: str | None
    heartbeat_utc: str | None
    cancel_requested: bool
    last_checkpoint: CheckpointPointer | None
    jobs: tuple[JobRecord, ...]
    approval_state: str
    error_code: str | None


@dataclass(frozen=True, slots=True)
class RunSummary:
    run_id: str
    status: RunStatus
    approval_state: str
    stage_id: str | None
    done_count: int
    planned_count: int | None
    last_seq: int
    error_code: str | None
    updated_utc: str


@dataclass(frozen=True, slots=True)
class Claim:
    run_id: str
    generation: int


class WorkerLauncher(Protocol):
    """프로젝트용 worker를 UI·CLI와 분리된 프로세스로 띄운다(stage6 §2). 이미 살아 있는 worker가 있으면 아무것도 하지 않는다."""

    def launch(self, project_root: str) -> None: ...


class RunHelpers(Protocol):
    """보조 실행 프로세스(단계 37). `spawn`: 다음 대기 실행 하나를 가져가 끝내는 프로세스를 띄운다.
    `busy`: 띄운 보조 프로세스 중 아직 살아 있는 것이 있는가."""

    def spawn(self) -> None: ...

    def busy(self) -> bool: ...


class WorkerPresence(Protocol):
    """프로젝트별 worker 등록부(세대 번호 + heartbeat). WorkerRuntime.loop가 사용한다.

    `register(generation)`: launcher가 예약한 세대로 등록(세대가 이미 바뀌었으면 None),
    `generation=None`이면 살아 있는 worker가 없을 때만 새 세대를 잡는다(없으면 None, 등록 없이 실행).
    `beat`: heartbeat 갱신. 세대가 바뀌었으면 False(이 worker는 대체됨 → 다음 실행 전에 종료).
    """

    def register(self, generation: int | None) -> int | None: ...

    def beat(self, generation: int) -> bool: ...

    def release(self, generation: int) -> None: ...


class RunStore(Protocol):
    def create_run(self, run_id: str, plan_hash: str, input_fingerprint: str,
                   parent_run_id: str | None) -> None: ...

    def claim_next(self, worker_id: str) -> Claim | None: ...

    def queue_state(self) -> tuple[str | None, tuple[str, ...]]:
        """(다음 대기 실행 ID 또는 None, lease가 살아 있는 실행 중 실행 ID들). 단계 37 보조 실행 판단용."""
        ...

    def heartbeat(self, claim: Claim) -> None: ...

    def commit(self, run_id: str, update: RunUpdate) -> None: ...

    def load(self, run_id: str) -> RunState: ...

    def summary(self, run_id: str) -> RunSummary: ...

    def list_runs(self) -> Sequence[RunSummary]: ...

    def events(self, run_id: str, after_seq: int, limit: int = 1000) -> list[RunEvent]: ...

    def request_cancel(self, run_id: str) -> RunStatus: ...

    def requeue(self, run_id: str) -> None: ...


# ---------------------------------------------------------------- 단계 4: 리포트·카드 발행·아카이브

class ReportRenderer(Protocol):
    def render(self, data: "ReportData", target: WorkspaceRef) -> Sequence[ArtifactRef]: ...

    # 단계 5: 설계안 비교 리포트(comparison_report.html, metrics_summary.csv, curves_overlay.csv)
    def render_study(self, result: "DesignStudyResult", curves: Mapping[tuple[str, str], CurveSeries],
                     target: WorkspaceRef) -> Sequence[ArtifactRef]: ...

    # 단계 19b V2b: 가상검증 리포트(`<target>/report.html`, 결정적 — 시각·run_id 없음). curves = 케이스 ID → 겹칠 곡선
    def render_verify(self, result: "VerifyRunResult", curves: Mapping[str, Sequence["CellCurve"]],
                      target: WorkspaceRef) -> Sequence[ArtifactRef]: ...


class MatExporter(Protocol):
    def write(self, approved: "ApprovedMaterialSet", ctx: CardContext, target: WorkspaceRef, note: str = "") -> ArtifactRef:
        """`note` = 카드 파일 머리에 적는 주석 한 줄(영문), ""이면 적지 않는다."""
        ...


class Archiver(Protocol):
    def write(self, run_id: str, target_rel: str) -> ArtifactRef: ...


# ---------------------------------------------------------------- 단계 5: 물성 라이브러리·MatNexus

CARD_SOURCES = ("stage_result", "local", "matnexus")


@dataclass(frozen=True, slots=True)
class MaterialCardRecord:
    card_id: str                                   # "mc-" + card.k sha256[:12]
    name: str
    model_ref: str                                 # "plastic_erosion@1"
    source: Literal["stage_result", "local", "matnexus"]
    source_ref: str                                # run_id/decision_id, 원본 파일명, 또는 "<mat_id>@<version>"
    unit_system: str                               # == REQUIRED_UNIT_SYSTEM
    materials: tuple[tuple[str, int], ...]         # 재료 키 → 카드 MID
    parameters: ParameterSet | None                # 판독 불가 카드는 None
    card: ArtifactRef                              # library/materials/<card_id>/card.k
    validation_history: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CardMeta:
    name: str
    model_ref: str
    materials: tuple[tuple[str, int], ...]
    unit_system: str
    source: Literal["local", "matnexus"] = "local"
    source_ref: str = ""
    notes: str = ""


@dataclass(frozen=True, slots=True)
class MaterialQuery:
    model_ref: str | None = None
    source: str | None = None
    text: str = ""


class MaterialLibrary(Protocol):
    def list(self, filter: MaterialQuery) -> Sequence[MaterialCardRecord]: ...

    def get(self, card_id: str) -> MaterialCardRecord: ...

    def import_card(self, source: ArtifactRef, meta: CardMeta) -> MaterialCardRecord: ...

    def import_folder(self, folder: str) -> MaterialCardRecord: ...       # card.k + meta.json 한 쌍

    def register_approved(self, run_id: RunId) -> MaterialCardRecord: ...


class MatNexusClient(Protocol):
    def fetch_card(self, mat_id: str, version: str) -> MaterialCardRecord: ...


# ---------------------------------------------------------------- 단계 8: CHIT 시험기 키워드 IO

@dataclass(frozen=True, slots=True)
class RigReadResult:
    model: RigModel
    mesh: RigMesh | None


@dataclass(frozen=True, slots=True)
class RigFixedReport:
    source_sha256: str
    fixed_sha256: str
    roles_hash: str
    kept_parts: tuple[int, ...]
    dropped: tuple[tuple[str, int, str], ...]      # (종류, ID, 사유) 정렬


class RigKeywordIO(Protocol):
    """LS-DYNA rig 키워드 판독·rig_fixed.k 작성·생성 파트 model.k 작성(구현: infrastructure.solvers.lsdyna)."""

    def read(self, data: bytes, name: str,
             includes: Mapping[str, bytes] = MappingProxyType({})) -> RigReadResult: ...

    def write_fixed(self, data: bytes, includes: Mapping[str, bytes],
                    config: RigConfig) -> tuple[bytes, RigFixedReport]: ...

    def write_model(self, recipe: RigRecipe, mesh: MeshResult,
                    mid_map: tuple[tuple[str, int], ...]) -> bytes: ...
    # 단계 9: 가져온 패키지 레시피는 `write_model(..., package_source=원본 .k 바이트)`로 부른다(구현체 선택 인자).

    def write_dupont(self, recipe: TapeImpactRecipe, mesh: MeshResult,
                     mid_map: tuple[tuple[str, int], ...]) -> bytes: ...     # 테이프 고속·고속 전단 시험의 model.k


class PackageKeywordIO(Protocol):
    """사내 패키지 상세 `.k` 판독(단계 9, 계약 stage9 §2). 구현: infrastructure.solvers.lsdyna.package_reader."""

    def read_package(self, data: bytes, name: str) -> RigReadResult: ...

# ---------------------------------------------------------------- 단계 18: 재료카드 라이브러리(.k 분해·판정)

@dataclass(frozen=True, slots=True)
class ParsedMaterialCard:
    """`.k` 한 파일에서 재료(MID) 하나의 묶음과 판정(계약 stage18 §2). 구현: infrastructure.solvers.lsdyna.card_reader.

    status: value(파라미터로 손실 없이 바꿈) | raw(덱에 그대로) | rejected(이유만, 등록 안 함).
    text = 정규화 묶음 텍스트(MAT → ADD_EROSION → 곡선·표 원래 순서, LF, `*KEYWORD`/`*END` 없음, `$` 주석 보존).
    values = 값 카드 파라미터(재료 키 접두사 없음), hint = (ro·e·pr) 추정값, curves = 원본 곡선·표 ID(원래 순서),
    bundle = 묶는 블록 표시(예: "*MAT_ADD_EROSION", "*DEFINE_CURVE 12")."""
    source_mid: int
    keyword: str
    base_keyword: str
    title: str
    status: Literal["value", "raw", "rejected"]
    text: str
    mode: str | None
    values: tuple[tuple[str, float], ...]
    hint: tuple[tuple[str, float], ...]
    curves: tuple[int, ...]
    bundle: tuple[str, ...]
    reasons: tuple[str, ...]


class MaterialCardReader(Protocol):
    """LS-DYNA `.k` → 재료 하나씩의 묶음과 판정. `*INCLUDE`는 따라가지 않는다."""

    def split(self, data: bytes, source_name: str) -> tuple[ParsedMaterialCard, ...]: ...


# ---------------------------------------------------------------- 단계 31: MatNexus(사내 물성 DB) 접속

@dataclass(frozen=True, slots=True)
class MatNexusAccount:
    """서버 주소(`http(s)://호스트[:포트][/하위 경로]`)와 개인 토큰. 이 PC의 사용자 폴더에만(MatNexus 플러그인 공통 파일) 두고 로그·오류·repr에 토큰을 넣지 않는다."""
    server: str = ""
    token: str = field(default="", repr=False)

    @property
    def ready(self) -> bool:
        return bool(self.server and self.token)


@dataclass(frozen=True, slots=True)
class MatNexusReply:
    """서버의 답 그대로(상태 코드가 무엇이든). `filename` = Content-Disposition, `location` = 3xx가 가리킨 주소."""
    status: int
    body: bytes
    filename: str = ""
    location: str = ""


class MatNexusTransport(Protocol):
    """`<server>/api<path>` 호출 하나. `body`가 있으면 JSON POST. 다른 주소로 넘기는 답(3xx)을 따라가지 않는다(토큰이 그
    주소로 새지 않게). 서버에 닿지 못하면 MatfitError(NOT_FOUND)."""

    def send(self, account: MatNexusAccount, path: str, query: Mapping[str, str] | None = None,
             body: object | None = None) -> MatNexusReply: ...


class MatNexusAccountStore(Protocol):
    def load(self) -> MatNexusAccount: ...

    def save(self, account: MatNexusAccount) -> None: ...


# ---------------------------------------------------------------- v1 변환 파일 트리(단계 18 D3 §2.3)

@dataclass(frozen=True, slots=True)
class TreeFile:
    """트리 안의 일반 파일 하나. rel = 루트 기준 POSIX 상대 경로."""
    rel: str
    size: int
    mtime_ns: int
    readonly: bool
    nlink: int


@dataclass(frozen=True, slots=True)
class TreeScan:
    """폴더 트리 목록(정렬): 일반 파일, 폴더(상대 경로), 링크·연결 지점(따라가지 않음)."""
    root: str
    files: tuple[TreeFile, ...]
    dirs: tuple[str, ...]
    links: tuple[str, ...]

    def signature(self) -> tuple[tuple[str, int, int], ...]:
        """원본 불변 재확인용 (rel, size, mtime_ns)."""
        return tuple((f.rel, f.size, f.mtime_ns) for f in self.files)


@dataclass(frozen=True, slots=True)
class RuntimeProbe:
    """원본 `.runtime`을 바이트 사본으로 연 결과: 살아 있는 작업자(heartbeat 안 + pid 살아 있음), 끝나지 않은 실행,
    실행 기록의 모든 실행 ID(생성 순서)."""
    live_workers: tuple[str, ...]
    unfinished_runs: tuple[str, ...]
    runs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class StaleTmp:
    """대상 부모 폴더에 남은 같은 이름의 변환 임시 폴더. alive = 표지 파일의 pid가 이 컴퓨터에서 살아 있다(다른
    컴퓨터면 알 수 없어 True로 본다)."""
    path: str
    pid: int | None
    host: str
    same_host: bool
    alive: bool


class TreeCopier(Protocol):
    """v1 변환의 파일 트리 작업(복사·하드링크·sqlite·임시 폴더). 원본(scan·`files(read_only=True)`로 연 루트)
    아래에 쓰려는 모든 호출은 INTERNAL "원본 쓰기 금지"."""

    def scan(self, root: str) -> TreeScan: ...

    def files(self, root: str, *, read_only: bool) -> ProjectFiles: ...

    def probe_runtime(self, root: str) -> RuntimeProbe: ...

    def make_tmp(self, parent: str, name: str) -> str: ...

    def stale_tmps(self, parent: str, name: str) -> tuple[StaleTmp, ...]: ...

    def copy_file(self, src: str, dst: str, *, link: bool) -> Literal["linked", "copied"]: ...

    def copy_sqlite(self, src_db: str, dst_db: str) -> None: ...

    def cancel_runs(self, dst_db: str, run_ids: Sequence[str], detail: str) -> tuple[str, ...]: ...

    def move(self, src: str, dst: str) -> None: ...

    def rename_dir(self, src: str, dst: str) -> None: ...

    def remove_tree(self, root: str) -> None: ...

    def free_bytes(self, path: str) -> int: ...

    def same_volume(self, a: str, b: str) -> bool: ...

    def remove_marker(self, tmp: str) -> None:
        """표지 파일(.matfit-migrating) 지우기(rename 직전)."""
        ...

    def exists(self, path: str) -> bool:
        """경로가 있는가(파일·폴더·링크, Windows는 대소문자 무시)."""
        ...

    def file_sha(self, path: str) -> str:
        """파일 sha256(복사와 같은 긴 경로·잠김 재시도로 읽는다). 읽지 못하면 OSError 또는 MatfitError."""
        ...


# ---------------------------------------------------------------- 재료 지식(단계 22 K1)

@dataclass(frozen=True, slots=True)
class KnowledgeLayer:
    """카탈로그 층 하나(읽은 그대로의 dict). `layer` ∈ builtin | team | user, `label` = 화면 표시 이름(팀은 폴더 순번),
    `catalog` = catalog(.local).yaml 내용(builtin은 sources.yaml을 `sources`로 합친 것, 파일 없음 = None),
    `aliases` = aliases.local.yaml 내용(없음 = None), `read_issues` = 읽기 오류(크기 초과·yaml 오류 등, 층 거부 사유),
    `stamp` = 파일 mtime·크기(캐시 키)."""
    layer: str
    label: str
    catalog: Mapping | None = None
    aliases: Mapping | None = None
    read_issues: tuple[str, ...] = ()
    stamp: str = ""


class KnowledgeSource(Protocol):
    """카탈로그 층 읽기·사용자 별칭 쓰기. 구현: infrastructure.files.knowledge_files.FileKnowledgeSource."""

    def layers(self) -> tuple[KnowledgeLayer, ...]:
        """builtin → team(나열 순) → user 순서."""
        ...

    def stamp(self) -> str:
        """모든 층 파일의 mtime·크기를 이은 문자열(바뀌었으면 다시 읽는다)."""
        ...

    def read_aliases(self) -> tuple[Any, str, str]:
        """사용자 층 별칭 파일을 지금 다시 읽는다(쓰기 직전 합치기): (내용 | None(파일 없음), 오류 문자열, 파일 표시)."""
        ...

    def write_aliases(self, entries: tuple["AliasEntry", ...], extra: Mapping[str, Any] | None = None,
                      expect: str | None = None) -> bool:
        """사용자 층 별칭 파일 전체 교체(원자적, 실패하면 임시 파일을 지우고 예외). `extra` = 보존할 맨 위의 모르는 키,
        `expect` = 읽은 파일 표시 — 바꾸기 직전 파일이 그와 다르면 쓰지 않고 False(다시 읽어 합친다)."""
        ...

    def user_catalog_path(self) -> str:
        """사용자 카탈로그 파일 경로(안내 문구용)."""
        ...

    def read_file(self, path: str, layer: str = "user") -> KnowledgeLayer:
        """로컬 카탈로그 파일 하나를 그 층 자리로 읽는다(`matfit knowledge validate --file`)."""
        ...

    # ---- 피팅 이력(단계 22 K4 §8): 사용자 층 `history.jsonl`만(프로젝트·저장소·팀 폴더 밖)

    def history_lines(self) -> tuple[str, ...]:
        """이력 파일의 줄(해석 전 문자열, 깨진 줄 포함 그대로 — 해석·건너뛰기는 서비스). 없는 파일 → 빈 튜플.
        파일이 읽기 상한을 넘으면 끝부분만 읽는다(첫 조각 줄은 버림). 읽기 실패는 OSError."""
        ...

    def append_history(self, line: str) -> None:
        """한 줄(줄바꿈 없음, UTF-8 ≤ 4 KiB)을 끝에 붙이고 디스크에 내린다(추가 전용, 잠금 파일 없음, 고쳐 쓰지 않음).
        규칙 위반·파일 크기 상한 도달은 MatfitError, 쓰기 실패는 OSError."""
        ...

    def history_stamp(self) -> str:
        """이력 파일 mtime·크기(집계 캐시 키, 카탈로그 `stamp`와 별개)."""
        ...


class ProposalInbox(Protocol):
    """에이전트 재료 제안함(단계 22 K5 §9.4): 사용자 설정 폴더 `agent/requests/`의 kind `material_proposal` 요청 중 이
    프로젝트의 것. 에이전트 도구(`material_propose`)가 쓰고, 사람이 GUI [재료 추천] 창에서 적용·버린다 — 이 포트는
    읽기와 상태 표시만 한다(기준값·분류·별칭은 쓰지 않음)."""

    def pending(self, package_id: str | None = None) -> list[dict[str, Any]]:
        """처리 전(`pending`) 제안 요청(최신 먼저). 못 읽으면 빈 목록."""
        ...

    def mark(self, request_id: str, state: str) -> None:
        """사람이 처리함: pending → applied | dismissed."""
        ...


# ---------------------------------------------------------------- 점착 요소 확인 덱(단계 26 §9)

@dataclass(frozen=True, slots=True)
class CohesiveCheckRun:
    """요소 1개(1 × 1 mm × 두께) 확인 계산 하나: 아래 면 고정, 위 면을 `axis` 방향으로 등속 이동."""
    name: str                                          # 케이스 폴더 이름
    axis: Literal["x", "z"]                            # z = 인장(모드 I), x = 전단(모드 II)
    thickness_mm: float
    velocity_mm_s: float
    end_time_s: float
    history_dt_s: float                                # `glstat` 출력 간격
    tssfac: float                                      # 시간 간격 배율(*CONTROL_TIMESTEP)


class CohesiveCheckIO(Protocol):
    """확인 덱 글과 결과 판독. 구현: infrastructure.solvers.lsdyna.cohesive_check.LsDynaCohesiveCheck(확인 폴더 하나)."""

    def deck_text(self, run: CohesiveCheckRun) -> str:
        """`main.k` 본문(재료 카드는 같은 폴더의 `material.k`, 재료 번호 1)."""
        ...

    def occupied(self) -> bool:
        """확인 폴더에 파일이나 폴더가 하나라도 있는가(없는 폴더는 False)."""
        ...

    def result_files(self, name: str) -> tuple[str, ...]:
        """케이스 폴더의 결과 파일(`binout*`·`glstat`) 상대 경로."""
        ...

    def external_work(self, name: str) -> np.ndarray | None:
        """[[시각 s, 외부 일 N·mm], …](시각 순). 결과 파일이 없으면 None, 못 읽으면 OUTPUT_MISSING."""
        ...
