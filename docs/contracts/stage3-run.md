# 단계 3 — Application 실행 계약 (Registry·레시피·LHS·Mock·RunStore·RunService·worker)

시나리오 S1, S3.1, S4, S5, S6. 단계 1·2 DTO를 그대로 쓴다. 이 단계에서 정의한 포트 경계 DTO는 `application/ports.py`에 둔다.

## 1. 파일별 공개 타입·함수

### `plugins/materials/plastic_erosion.py` — `plastic_erosion@1` (설계서 §11-3)
Stage 1 탄소성(`*MAT_024`, `sigma_y` 없으면 탄성 `*MAT_001`), Stage 2 `*MAT_ADD_EROSION` 인장·압축 분리. 파라미터(재료마다 `<material>.<name>`):

| name | 단위 | role | optional | 해석 필드 | 범위 기본 |
| --- | --- | --- | --- | --- | --- |
| `rho` | t/mm³ | fixed | | `ro` | 1e-10–1e-7 |
| `nu` | - | fixed | | `pr` | 0–0.49 |
| `static_e` | MPa | static | | `e` (Stage 1) | 1e2–5e5 |
| `sigma_y` | MPa | static | 예 | `sigy` (없으면 탄성 001) | 1–1e4 |
| `etan` | MPa | static | 예 | `etan` | 0–1e5 |
| `dynamic_e` | MPa | dynamic | 예 | `e` 대체(있으면) | 1e2–5e5 |
| `tens_stress` | MPa | dynamic | 예 | `sigp1` 인장 최대 주응력 | 1–1e4 |
| `tens_strain` | - | dynamic | 예 | `mxeps` 인장 최대 주변형률 | 1e-4–1 |
| `comp_pressure` | MPa | dynamic | 예 | `mxpres` 압축 한계 압력 | 1–1e5 |
| `comp_strain` | - | dynamic | 예 | `mneps` = −값 (최소 주변형률) | 1e-4–1 |

점접착제·테이프처럼 `nu` ≥ 0.45인 재료는 `static_e`·`dynamic_e`를 1e-3, `tens_stress`를 1e-2 MPa까지 받는다(단계 22 §3.9).

`resolve`: `e = dynamic_e`가 있으면 그것, 없으면 `static_e`. `etan`은 `sigma_y` 없이 오면 `INVALID_INPUT`. 침식 필드는 값이 있고 > 0인 것만 `MaterialProps.fields`에 넣는다. 레시피 §6 예시 키(`die.static_e`, `emc.static_e`, `emc.dynamic_e`)가 그대로 유효하다.

### `plugins/optimizers/lhs_search.py` — `lhs_search@1`
```python
class LhsSearchFactory:  # OptimizerFactory
    optimizer_ref = "lhs_search@1"
    def create(self, space, seed, budget, stage_id) -> "LhsSearch"
    def restore(self, state: OptimizerState) -> "LhsSearch"
class LhsSearch:  # Optimizer
    def ask(self, limit: int) -> list[Candidate]; def tell(self, batch) -> None; def snapshot(self) -> OptimizerState
```
`create`에서 `np.random.default_rng(seed)`로 `budget`개 LHS 표본을 경계 안에 한 번 만든다(배치 크기와 무관). `ask(limit)`은 다음 `min(limit, 남은 수)`개를 `c0001…` ID로 돌려준다. `tell`: 제안되지 않았거나 이미 tell된 ID → `INVALID_INPUT`. `snapshot.payload_json` = `{space, budget, stage_id, next_index, told: [...], samples_hash}`; `restore`는 seed로 표본을 재생성하고 `samples_hash` 불일치면 `HASH_MISMATCH`.

### `application/ports.py` (포트와 포트 경계 DTO)
```python
class Clock(Protocol):
    def now_utc(self) -> str: ...
@dataclass(frozen=True, slots=True)
class ExecutionProfile:
    profile_id: str; solver_ref: str                  # "mock@1" | "lsdyna@1"
    executor: Literal["local_process","in_process"] = "local_process"   # 클러스터(slurm/lsf)는 예약, 구현 없음
    solver_mode: Literal["smp","mpp"] = "smp"
    solver_command: tuple[str, ...] = ()              # 자리표시 {input} {ncpu} {memory}
    ncpu: int = 1; memory: str = ""
    max_parallel_jobs: int = 1; job_timeout_s: float = 3600.0; poll_interval_s: float = 1.0
    max_attempts: int = 3; backoff_s: float = 30.0
    license_wait_s: float = 60.0                      # 10 ≤ 값 ≤ 600 (설계서 §11-2)
    license_max_retries: int = 10
    lease_s: float = 60.0; synthetic_allowed: bool = False
@dataclass(frozen=True, slots=True)
class CardContext:
    solver_ref: str; unit_system: str                 # == REQUIRED_UNIT_SYSTEM
    mid_map: tuple[tuple[str, int], ...]              # 재료 키 → MID
    mid_range: tuple[int, int] = (1, 999); title_prefix: str = ""
@dataclass(frozen=True, slots=True)
class CardBundle: model_ref: str; encoder_version: str; text: str
                  mids: tuple[tuple[str, int], ...]; sha256: str
class MaterialEncoder(Protocol):
    model_ref: str; encoder_version: str
    def encode(self, state: MaterialState, ctx: CardContext) -> CardBundle: ...
@dataclass(frozen=True, slots=True)
class ChannelMap: channel: str; source: str; entity_id: int; component: str; sign: float = 1.0; scale: float = 1.0
@dataclass(frozen=True, slots=True)
class OutputMapping: channels: tuple[ChannelMap, ...]
                     curves: tuple[tuple[str, str, str], ...]   # (곡선 이름, x 채널, y 채널); x="time"이면 시간축
@dataclass(frozen=True, eq=False, slots=True)
class SimulationCase:
    job_id: str; case: CaseSpec; setup: TestSetup; geometry: Geometry; mesh: MeshResult
    material: MaterialState; card_context: CardContext
    locked_keys: tuple[str, ...] = (); lock_static_hash: str | None = None
    def input_fingerprint(self) -> str   # content_hash(case, setup, mesh.fingerprint, material, ctx, lock_static_hash)
@dataclass(frozen=True, slots=True)
class DeckRef: main: ArtifactRef; includes: tuple[ArtifactRef, ...]; output_mapping: OutputMapping; fingerprint: str
@dataclass(frozen=True, slots=True)
class JobSpec: job_id: str; workdir: WorkspaceRef; deck: DeckRef; ncpu: int; memory: str
               timeout_s: float; input_fingerprint: str
@dataclass(frozen=True, slots=True)
class JobHandle: job_id: str; pid: int | None; started_utc: str; scheduler_id: str | None = None
class JobState(StrEnum): QUEUED="queued"; STARTING="starting"; RUNNING="running"; WAITING_LICENSE="waiting_license"
                         FINISHED="finished"; FAILED="failed"; CANCELLED="cancelled"; UNKNOWN="unknown"
@dataclass(frozen=True, slots=True)
class JobStatus: state: JobState; exit_code: int | None = None; error_code: ErrorCode | None = None; detail: str = ""
@dataclass(frozen=True, slots=True)
class RawResultRef: job_id: str; workdir: WorkspaceRef; files: tuple[ArtifactRef, ...]
class DeckBuilder(Protocol):
    def build(self, case: SimulationCase, request: OutputRequest, target: WorkspaceRef) -> DeckRef: ...
class JobExecutor(Protocol):
    def submit(self, spec: JobSpec) -> JobHandle: ...
    def poll(self, handle: JobHandle) -> JobStatus: ...
    def cancel(self, handle: JobHandle) -> None: ...
class ResultReader(Protocol):
    def read(self, raw: RawResultRef, mapping: OutputMapping) -> SimulationResult: ...
@dataclass(frozen=True, slots=True)
class SolverCapabilities: solver_ref: str; tests: tuple[str, ...]; material_models: tuple[str, ...]; channels: tuple[str, ...]
@dataclass(frozen=True, slots=True)
class SolverComponents: deck_builder: DeckBuilder; executor: JobExecutor; reader: ResultReader
                        encoders: tuple[tuple[str, MaterialEncoder], ...]
class SolverProvider(Protocol):
    solver_ref: str
    def capabilities(self) -> SolverCapabilities: ...
    def components(self, profile: ExecutionProfile) -> SolverComponents: ...
class ProjectFiles(Protocol):     # 프로젝트 루트 기준 상대 경로만 받는다
    def write_bytes_atomic(self, rel: str, data: bytes, kind: str, format_version: int = 1) -> ArtifactRef: ...
    def write_json_atomic(self, rel: str, obj: object, kind: str) -> ArtifactRef: ...   # canonical_json + 개행
    def read_bytes(self, rel: str, expect_sha256: str | None = None) -> bytes: ...      # 불일치 HASH_MISMATCH
    def read_json(self, rel: str) -> object: ...
    def exists(self, rel: str) -> bool: ...
class ProfileCatalog(Protocol):
    def execution(self, profile_id: str) -> ExecutionProfile: ...
    def objective(self, objective_id: str) -> ObjectiveSpec: ...
    def gate(self, profile_id: str, policy: str) -> GatePolicy: ...
    def mesh(self, mesh_id: str) -> MeshSpec: ...
    def validation(self, profile_id: str) -> "ValidationProfile": ...
class RecipeReader(Protocol):
    def read(self, rel_path: str) -> tuple["RecipeSpec", str]: ...   # (spec, 원본 sha256); 스키마 오류 INVALID_INPUT
class CurveImporter(Protocol):
    def read(self, source: ArtifactRef, mapping: "ImportSpec") -> CurveSeries: ...
class RunStore(Protocol): ...   # 아래 §RunStore
```
`ImportSpec(x_column, y_column, x_unit, y_unit, x_kind, sign_x=1.0, sign_y=1.0, delimiter=",", skip_rows=0, replicate_id="")`도 여기 둔다.

### `application/registry.py`
```python
Kind = Literal["test","material","optimizer","solver"]
class Registry:
    def register(self, kind: Kind, ref: str, provider: object) -> None   # 중복 REGISTRY_CONFLICT, 형식 오류 INVALID_INPUT
    def get(self, kind: Kind, ref: str) -> object                        # 없음 NOT_FOUND
    def refs(self, kind: Kind) -> tuple[str, ...]
    def check_combination(self, solver_ref: str, test_ref: str, material_ref: str) -> Sequence[Issue]
```
`check_combination`: 솔버 capabilities에 시험·재료가 있고 해당 재료 인코더가 components에 있는지.

### `bootstrap.py`
```python
@dataclass(frozen=True)
class AppOverrides: clock: Clock | None = None; sleep: Callable[[float], None] | None = None
                    mock_options: "MockOptions | None" = None
@dataclass(frozen=True)
class App: project_root: Path; registry: Registry; project_service: ProjectService
           run_service: RunService; worker: "WorkerRuntime"
           approval_service: object | None = None; publish_service: object | None = None   # 단계 4
           library: object | None = None; matnexus: object | None = None
           virtual_test_service: object | None = None                                    # 단계 5
def build_app(project_root: Path, profile: str | None = None, overrides: AppOverrides | None = None) -> App
```
등록(명시 목록): 시험 3종, `plastic_erosion@1`, `lhs_search@1`, `mock@1`(단계 4에서 `lsdyna@1` 추가). `profile`은 기본 실행 프로필 오버라이드(없으면 프로젝트 기본).

### 레시피 v1: `infrastructure/files/recipe_io.py` + `resources/schemas/recipe-v1.schema.json`
```python
@dataclass(frozen=True, slots=True)
class OptimizerSpec: id: str; max_evaluations: int; batch_size: int | None = None
@dataclass(frozen=True, slots=True)
class GateRef: policy: Literal["stop","continue_with_warning"]; profile: str
@dataclass(frozen=True, slots=True)
class StageSpec: id: str; test: str; cases: tuple[str, ...]; material_keys: tuple[str, ...]
                 optimizer: OptimizerSpec; objective: str; gate: GateRef
                 outputs: tuple[tuple[str, str], ...] = (); lock_from: str | None = None
@dataclass(frozen=True, slots=True)
class ProjectInputs: package: str; material_model: str; mesh: str
@dataclass(frozen=True, slots=True)
class ValidationSpec: profile: str; comparison_sets: tuple[str, ...]; required_for_release: bool = False
@dataclass(frozen=True, slots=True)
class PublishSpec: approval_mode: Literal["manual","preauthorized"] = "manual"
                   outputs: tuple[str, ...] = ("html","csv"); retention_profile: str = "keep_all"
                   preauthorization_policy: str | None = None
@dataclass(frozen=True, slots=True)
class RecipeSpec: schema_version: int; id: str; revision: int; execution_profile: str
                  project_inputs: ProjectInputs; stages: tuple[StageSpec, ...]
                  seed: int = 0; validation: ValidationSpec | None = None; publish: PublishSpec = PublishSpec()
class YamlJsonRecipeReader:  # RecipeReader
def load_recipe_text(text: str, fmt: Literal["yaml","json"]) -> RecipeSpec   # yaml.safe_load, jsonschema 검증
```
스키마: 모든 객체 `additionalProperties: false`. 필수 `schema_version`(const 1)·`id`·`revision`(≥1)·`execution_profile`·`project_inputs`(package, material_model, mesh)·`stages`(minItems 1). 단계 필수 `id, test, cases(minItems 1), material_keys(minItems 1), optimizer{id, max_evaluations ≥ 1}, objective, gate{policy enum, profile}`. `outputs.lock`, `lock_from`(패턴 `^[a-z0-9_-]+\.[a-z0-9_]+$` 또는 `^project:[^#]+#sha256=[0-9a-f]{64}$`), `validation`, `publish.approval_mode` enum `manual|preauthorized`(기본 manual), `publish.outputs` 항목 enum `html|csv|lsdyna_mat`. **설계서 §6 YAML 예시가 수정 없이 검증을 통과해야 한다**(`tests/fixtures/recipes/standard_2stage.yaml`로 복사해 사용).

### `application/recipe_compiler.py`
```python
@dataclass(frozen=True, slots=True)
class LockSource: kind: Literal["internal","project"]; ref: str; sha256: str | None
@dataclass(frozen=True, slots=True)
class ReusePolicy: models: bool = True; jobs: bool = True
@dataclass(frozen=True, eq=False, slots=True)
class StagePlan:
    stage_id: str; index: int; kind: Literal["model","fit","validate","compare"]
    test_id: str; cases: tuple[CaseSpec, ...]; observations: tuple[ArtifactRef, ...]
    search: SearchSpace | None; optimizer_ref: str | None; max_evaluations: int; batch_size: int
    seed: int; objective: ObjectiveSpec | None; gate: GatePolicy | None
    lock_output: str | None; lock_source: LockSource | None
    result_dir: str                       # "results/stage1", "results/validation", "models"
    reuse: ReusePolicy = ReusePolicy()
@dataclass(frozen=True, eq=False, slots=True)
class RunPlan:
    mode: Literal["recipe","model_only"]
    recipe_id: str; recipe_revision: int; recipe_sha256: str; seed: int
    profile: ExecutionProfile; package: PackageSpec; mesh: MeshSpec
    material_model_ref: str; baseline: ParameterSet; units: tuple[tuple[str, str], ...]
    stages: tuple[StagePlan, ...]; comparison_sets: tuple[ComparisonSet, ...]
    validation_required: bool; publish: PublishSpec
    plugin_refs: tuple[str, ...]; app_build: str
    def plan_hash(self) -> str            # content_hash(self) — run_id·시각 없음
class RecipeCompiler:
    def __init__(self, registry: Registry, project: "ProjectManifest", catalog: ProfileCatalog, files: ProjectFiles)
    def compile(self, recipe: RecipeSpec, profile: ExecutionProfile, *, recipe_sha256: str,
                mode: Literal["recipe","model_only"] = "recipe", case_ids: Sequence[str] = ()) -> RunPlan
```
컴파일 검사(모두 모아 `MatfitError(INVALID_INPUT, issues=…)`, 단일 원인 코드가 있으면 그 코드): 미등록 플러그인 `NOT_FOUND`; 케이스 없음; 케이스 `test_id` ≠ 단계 `test`; `TestDefinition.validate` Issue; `material_keys`가 모델 파라미터가 아니거나 role이 단계와 안 맞음(Stage에 lock_from 없으면 static, 있으면 dynamic); 단계 ID 중복; `lock_from` 내부 참조가 **선행** 단계의 `outputs.lock`이 아님; `project:` Lock 파일 없음·sha256 불일치 `HASH_MISMATCH`; Lock 키와 동적 키 겹침 `KEY_OVERLAP`; 솔버 조합 Issue; fit 케이스 관측 데이터셋 없음; 관측 `synthetic`인데 `profile.synthetic_allowed=False`(2026-12-28부터 오류가 아니라 경고); 검증 케이스가 피팅 케이스와 겹침; 필수 QC 실패. 단계 seed = `derive_seed(recipe.seed, stage_id)`, `batch_size` 기본 = `profile.max_parallel_jobs`. model_only는 `case_ids`(없으면 모든 단계 케이스)의 `kind="model"` 행만 만든다.

### `application/evaluations.py` (공용 모델·평가 실행기, README §6.1)
```python
@dataclass(frozen=True, eq=False, slots=True)
class BuiltModel: model_id: str; case: CaseSpec; setup: TestSetup; geometry: Geometry
                  mesh: MeshResult; profile: MetricProfile; fingerprint: str
class ModelBuilder:
    def __init__(self, registry: Registry, package: PackageSpec, mesh_spec: MeshSpec)
    def build(self, case: CaseSpec) -> BuiltModel   # validate→setup→build_geometry→mesh_hexa; 실패 MESH_INVALID; fingerprint 캐시
@dataclass(frozen=True, eq=False, slots=True)
class EvalRequest: job_id: str; model: BuiltModel; material: MaterialState; card_context: CardContext
                   workspace: WorkspaceRef; locked_keys: tuple[str, ...] = (); lock_static_hash: str | None = None
@dataclass(frozen=True, slots=True)
class EvalOutcome: job_id: str; status: Literal["finished","failed","not_evaluated","cancelled"]
                   result: SimulationResult | None; error_code: ErrorCode | None
                   attempts: int; input_fingerprint: str; reused: bool = False
class JobLedger(Protocol):
    def reusable(self, job_id: str, fingerprint: str) -> EvalOutcome | None: ...
    def record(self, job_id: str, state: JobState, attempt: int, fingerprint: str,
               handle: JobHandle | None = None, outcome: EvalOutcome | None = None) -> None: ...
class EvaluationRunner:
    def __init__(self, components: SolverComponents, profile: ExecutionProfile, files: ProjectFiles,
                 clock: Clock, sleep: Callable[[float], None], ledger: JobLedger | None = None,
                 should_cancel: Callable[[], bool] = lambda: False)
    def run(self, requests: Sequence[EvalRequest]) -> list[EvalOutcome]   # 입력 순서 유지
```
규칙: 잡마다 `ledger.reusable`이 있으면 재사용(제출 없음). 아니면 `attempt-<n>/`에 `DeckBuilder.build` → `record(STARTING)` → `submit` → `poll`(동시 ≤ `max_parallel_jobs`, 폴 간 `sleep(poll_interval_s)`) → `ResultReader.read` → 실패 판정 `detect_failure(curve, model.profile.failure_rule)`로 `SimulationResult.failure` 채움. 오류 분류: `LICENSE_UNAVAILABLE` → 잡 `waiting_license`, `sleep(license_wait_s)` 후 재시도, `license_max_retries` 초과 시 `failed`(실행은 `failed`); `SOLVER_TIMEOUT` → `backoff_s` 후 `max_attempts`까지, 초과 시 `not_evaluated`; `NUMERICAL_FAILURE` → `failed`(후보 제약 위반); `OUTPUT_MISSING` → `not_evaluated`. 매 시도는 새 폴더. `should_cancel()` 참이면 신규 제출 중단, 활성 핸들 `cancel` 후 `cancelled`.

### `infrastructure/solvers/mock.py` — `mock@1`
```python
@dataclass(frozen=True, slots=True)
class MockOptions:
    fail_jobs: tuple[tuple[str, ErrorCode], ...] = ()   # job_id 부분문자열 → 주입 오류
    license_busy_polls: int = 0                         # 처음 n회 submit을 LICENSE_UNAVAILABLE
    crash_after_jobs: int | None = None                 # n번째 결과 기록 뒤 InjectedCrash
    on_submit: Callable[[str], None] | None = None      # 테스트 훅(취소 등)
class InjectedCrash(RuntimeError): ...
class MockSolverProvider:  # SolverProvider, solver_ref="mock@1", executor in_process
def mock_response(case: SimulationCase) -> SimulationResultPayload   # 순수 함수
```
- DeckBuilder: 잡 폴더에 `deck.json`(SimulationCase의 케이스·셋업·메쉬 fingerprint·`MaterialState`·`locked_keys`·`lock_static_hash`·재계산 정적 해시)과 `material.json`(Mock `MaterialEncoder`, `CardBundle.text` = 정규 JSON) 기록.
- Executor: submit 시 동기 계산 → `result.json` + `done.json`, poll은 즉시 `finished`. 제출마다 `runs/<run_id>/mock_submissions.jsonl`(또는 workspace 상위)에 `job_id` 한 줄 추가(중복 제출 검사용).
- 응답 모델(결정적): 층별 `e`로 굽힘 강성 EI(평행축 정리) → 3점 `k = 48EI/L³`, 4점 `k = 48EI/(L³·(3a/L − 4a³/L³))`(a = (L−Li)/2) 근사. F–δ 101점, `F = kδ(1 − 0.05(δ/δ_end)²)`, `sigma_y`가 있으면 항복 이후 기울기 `k·etan/e`. 파손: 최대 굽힘 변형률 `6hδ/L²`가 `tens_strain`을 넘으면 그 점 이후 F=0. 충격: `ω = √(k/m)`, `F = m·v·ω·sin(ωt)`(0 ≤ t ≤ π/ω, 201점), 최대 처짐이 파손 변형 처짐을 넘으면 그 시각 이후 F=0; `force_displacement`도 함께 낸다.
- ResultReader: `result.json` 판독, 곡선 누락 → `OUTPUT_MISSING`.

### `infrastructure/files/project_files.py`, `profiles.py`, `curve_import.py`
`LocalProjectFiles(root)`: 원자적 쓰기 = 같은 폴더 `.<name>.tmp-<uuid>` 쓰기 → `flush`+`os.fsync` → 해시 재확인 → `os.replace`. `FileProfileCatalog`: `resources/profiles/{execution,objectives,gates,meshes,validation}/<id>.json`, 프로젝트 `config/profiles/...`가 같은 ID를 덮어씀. 내장 프로필: `mock_test`(mock@1, synthetic_allowed), `local_dyna`(lsdyna@1), `bending_stiffness_v1`(force_displacement; stiffness·max_load·failure_displacement), `impact_curve_damage_v1`(force_time; peak_force·impulse·rise_time·contact_time, failure_required), `bending_qualification_v1`, `impact_qualification_v1`, `aligned_hexa_v1`, `drop_rank_v1`(metric·better·tie_tolerance 0.03). `CsvCurveImporter`: CSV/DAT, 열 매핑·부호·단위 변환 후 `CurveSeries`(history 기록).

### `application/project_service.py`
```python
@dataclass(frozen=True, slots=True)
class ProjectManifest: schema_version: int; project_id: str; name: str; unit_system: str
    packages: tuple[PackageSpec, ...]; specimens: tuple[Specimen, ...]; cases: tuple[CaseSpec, ...]
    baseline: ParameterSet; search_bounds: tuple[tuple[str, float, float], ...]; default_profile: str
class ProjectService:
    def init_project(self, project_id: str, name: str) -> ProjectManifest        # project.json, config/, recipes/, inputs/, library/, .runtime/
    def load(self) -> ProjectManifest
    def import_dataset(self, sources: Sequence[Path], mapping: ImportSpec, case_id: str,
                       band: BandSpec = BandSpec(), qc_group: str | None = None,
                       qc_values: Sequence[float] = ()) -> ObservationSet
    def observation(self, case_id: str) -> ObservationSet
    def check_environment(self, profile_id: str) -> Sequence[Issue]
```
`import_dataset`: 원본을 `inputs/raw/<input_id>/`에 복사·해시 → 정규화 → `build_band` → `InstrumentQC` → `inputs/normalized/<dataset_id>/{curves.csv,band.csv,target.csv,meta.json}`. 프로젝트 `unit_system` ≠ `REQUIRED_UNIT_SYSTEM` → `INVALID_INPUT`.

### 실행 상태·이벤트: `application/events.py`
```python
class RunStatus(StrEnum): QUEUED; RUNNING; WAITING_LICENSE; INTERRUPTED; SUCCEEDED
                          COMPLETED_WITH_WARNINGS; GATE_BLOCKED; FAILED; CANCELLED   # 값 = 소문자 이름
TERMINAL = {SUCCEEDED, COMPLETED_WITH_WARNINGS, GATE_BLOCKED, FAILED, CANCELLED}
class MessageCode(StrEnum): RUN_QUEUED, RUN_STARTED, MODEL_WRITTEN, STAGE_STARTED, BATCH_PROPOSED,
    JOB_STARTED, JOB_REUSED, JOB_FINISHED, JOB_FAILED, LICENSE_WAIT, CHECKPOINT_COMMITTED, GATE_DECIDED,
    LOCK_WRITTEN, STAGE_FINISHED, VALIDATION_FINISHED, RUN_FINISHED, RUN_CANCELLED, RUN_INTERRUPTED,
    REPORT_WRITTEN, APPROVAL_RECORDED, PUBLISHED
@dataclass(frozen=True, slots=True)
class RunEvent: run_id: str; seq: int; time_utc: str; stage_id: str | None; job_id: str | None
                state: str; done_count: int; planned_count: int | None; message_code: MessageCode; detail: str
@dataclass(frozen=True, slots=True)
class NewEvent: stage_id: str | None; job_id: str | None; state: str; done_count: int
                planned_count: int | None; message_code: MessageCode; detail: str = ""
```
상태 전이: `queued → running ⇄ waiting_license → {succeeded, completed_with_warnings, gate_blocked, failed, cancelled}`; `running → interrupted`(예외·lease 만료) `→ queued`(resume). `completed_with_warnings` = 어떤 게이트가 `continue_with_warning`. `gate_blocked` = 어떤 게이트 `stop`(후속 단계 미실행). 승인 상태는 별도 열(`none|pending|approved|held|rejected`).

### RunStore: `infrastructure/storage/sqlite_runs.py` (`SqliteRunStore`, `.runtime/runs.sqlite3`)
```python
@dataclass(frozen=True, slots=True)
class JobRecord: job_id: str; stage_id: str; candidate_id: str | None; case_id: str; state: JobState
                 attempt: int; input_fingerprint: str; pid: int | None; result_path: str | None
                 result_sha256: str | None; error_code: str | None
@dataclass(frozen=True, slots=True)
class CheckpointPointer: seq: int; path: str; sha256: str
@dataclass(frozen=True, slots=True)
class RunUpdate: expected_generation: int; status: RunStatus | None = None; jobs: tuple[JobRecord, ...] = ()
                 events: tuple[NewEvent, ...] = (); checkpoint: CheckpointPointer | None = None
                 error_code: str | None = None; approval_state: str | None = None
@dataclass(frozen=True, slots=True)
class RunState: run_id: str; status: RunStatus; plan_hash: str; generation: int; owner: str | None
                heartbeat_utc: str | None; cancel_requested: bool; last_checkpoint: CheckpointPointer | None
                jobs: tuple[JobRecord, ...]; approval_state: str; error_code: str | None
@dataclass(frozen=True, slots=True)
class RunSummary: run_id: str; status: RunStatus; approval_state: str; stage_id: str | None
                  done_count: int; planned_count: int | None; last_seq: int; error_code: str | None; updated_utc: str
@dataclass(frozen=True, slots=True)
class Claim: run_id: str; generation: int
class RunStore(Protocol):  # ports.py
    def create_run(self, run_id: str, plan_hash: str, input_fingerprint: str, parent_run_id: str | None) -> None
    def claim_next(self, worker_id: str) -> Claim | None
    def heartbeat(self, claim: Claim) -> None
    def commit(self, run_id: str, update: RunUpdate) -> None
    def load(self, run_id: str) -> RunState
    def summary(self, run_id: str) -> RunSummary
    def list_runs(self) -> Sequence[RunSummary]
    def events(self, run_id: str, after_seq: int, limit: int = 1000) -> list[RunEvent]
    def request_cancel(self, run_id: str) -> RunStatus
    def requeue(self, run_id: str) -> None
```
테이블: `runs(run_id PK, plan_hash, input_fingerprint, parent_run_id, status, approval_state, generation INT, owner, heartbeat_utc, lease_expires_utc, cancel_requested INT, last_checkpoint_seq, error_code, created_utc, updated_utc)`, `jobs(run_id, job_id, stage_id, candidate_id, case_id, state, attempt, input_fingerprint, pid, started_utc, finished_utc, result_path, result_sha256, error_code, PK(run_id, job_id))`, `events(run_id, seq, time_utc, stage_id, job_id, state, done_count, planned_count, message_code, detail, PK(run_id, seq))`, `checkpoints(run_id, seq, path, sha256, created_utc, PK(run_id, seq))`. 규칙: WAL, 모든 쓰기는 `BEGIN IMMEDIATE` 트랜잭션 하나; `commit`은 `generation = expected_generation`이 아니면 `STALE_WORKER`로 롤백; 이벤트 seq = 실행별 `max(seq)+1`을 같은 트랜잭션에서 부여(1부터, 빈틈 없음); `claim_next`는 `queued` 또는 `running|waiting_license`이면서 `lease_expires_utc < now`인 실행(후자는 먼저 `interrupted` 이벤트) 중 생성순 첫 건을 잡고 `generation += 1`, owner·lease 갱신; 종료 상태 커밋 시 owner 해제. 시각은 주입한 `Clock`.

### 체크포인트 `runs/<run_id>/checkpoints/<seq:06d>.json` (`RunCheckpoint`)
```python
@dataclass(frozen=True, slots=True)
class RunCheckpoint: run_id: str; seq: int; plan_hash: str; stage_index: int; stage_id: str
    phase: Literal["proposed","told","stage_done"]; batch: tuple[Candidate, ...]
    completed_job_ids: tuple[str, ...]; optimizer_state: OptimizerState | None
    budget_used: int; locks: tuple[tuple[str, str, str], ...]   # (output, lock_id, sha256)
    gate_decisions: tuple[GateDecision, ...]; evaluations: tuple[CandidateEvaluation, ...]
```
순서: `ask` → 체크포인트(`proposed`) 커밋 → 잡 실행(완료마다 jobs 행 커밋) → 후보 순서대로 `tell` 1회 → 체크포인트(`told`) 커밋. 단계 끝: `StageResult`·`check_gate`·Lock 파일 → `stage_done`. 파일 먼저 원자적 기록 후 DB 포인터·이벤트 커밋.

### `application/pipeline.py`
```python
class RunExecutor:
    def __init__(self, ...): ...   # registry, files, store, catalog, clock, sleep, components 조회
    def execute(self, claim: Claim) -> RunStatus
```
단계 산출: `results/stageN/{stage_result.json, evaluations.json, gate.json, best_curves.csv, locked_material.json(outputs.lock)}`, `results/validation/rank_summary.json`, `results/frozen_result.json`(`{stage_result hashes, gate decisions, rank summaries, lock hashes}`, 해시는 승인에 사용). Stage 2 진입 시 Lock을 읽어 `verify_lock`·`check_key_overlap`, 후보마다 `merge_with_lock` → `resolve` → `EvalRequest(locked_keys, lock_static_hash)`. 게이트 `stop` → 후속 단계·검증 건너뜀, `gate_blocked`. `required_for_release` 검증이 `not_evaluated`여도 실행 상태는 바뀌지 않고 승인 단계(단계 4)에서 보류된다. 재개: 마지막 체크포인트 로드 → `OptimizerFactory.restore` → `proposed`면 같은 배치를 재사용(완료 잡은 `JobLedger.reusable`로 재제출 없이), `told`면 다음 `ask`. 이미 `told`된 배치는 다시 `tell`하지 않는다.

### `application/run_service.py`
```python
@dataclass(frozen=True, slots=True)
class RunRequest: mode: Literal["recipe","model_only"]; recipe_path: str
                  profile_id: str | None = None; case_ids: tuple[str, ...] = (); parent_run_id: str | None = None
class RunService:
    def submit(self, request: RunRequest) -> RunId
    def resume(self, run_id: RunId) -> None      # interrupted·failed(retryable) → queued; 그 외 INVALID_STATE
    def cancel(self, run_id: RunId) -> None      # queued → cancelled 즉시; 실행 중 → cancel_requested
    def status(self, run_id: RunId) -> RunSummary
    def events(self, run_id: RunId, after_seq: int) -> Iterable[RunEvent]
    def list_runs(self) -> Sequence[RunSummary]
    def validate_recipe(self, recipe_path: str, profile_id: str | None = None) -> Sequence[Issue]
    def ensure_worker(self) -> None              # 포트 WorkerLauncher(단계 6)로 워커 프로세스 시작 요청; 없으면 무동작
```
`submit`: 레시피 읽기 → 프로필 결정(요청 > 레시피 > 프로젝트 기본) → 컴파일 → `runs/<run_id>/snapshot/{recipe_resolved.json, plan.json, inputs.json, execution_profile.json}`, `manifest.json` 원자적 기록 → `create_run` + `RUN_QUEUED`. 없는 실행 → `NOT_FOUND`.

### `worker.py`
```python
class WorkerRuntime:
    def run_once(self) -> RunId | None   # 하나 claim → RunExecutor.execute. 예외 시 interrupted(INTERNAL) 기록 후 재발생
    def loop(self, poll_interval_s: float = 2.0, max_idle_s: float | None = None,
             stop: Callable[[], bool] = lambda: False) -> None
def main(argv: Sequence[str] | None = None) -> int     # `python -m ap_pkg_matfit.worker --project P`
```
heartbeat는 커밋·폴링 때 `store.heartbeat`.

## 2. 공유 DTO
정의(단계 4~6 재사용): `ports.py`의 모든 DTO·Protocol, `RunRequest`, `RunPlan`, `StagePlan`, `LockSource`, `RunStatus`, `RunEvent`, `MessageCode`, `RunSummary`, `RunState`, `RunUpdate`, `JobRecord`, `RunCheckpoint`, `Claim`, `ProjectManifest`, `RecipeSpec` 계열, `BuiltModel`, `EvalRequest`, `EvalOutcome`, `EvaluationRunner`, `ModelBuilder`, `MockOptions`, `App`, `AppOverrides`. 단계 1·2 DTO는 참조만.

## 3. 필수 테스트

통합 fixture `tests/fixtures/make_project.py::make_project(tmp_path, true_params, n_cases)`: 프로젝트 생성, `mock_response`로 "참값" 곡선을 만들어 `synthetic=True` 데이터셋 등록, `mock_test` 프로필, §6 레시피 사본(케이스·키는 fixture 이름 그대로).

| 파일 | 확인 항목 |
| --- | --- |
| `tests/unit/test_registry.py` | 중복 `REGISTRY_CONFLICT`, 미등록 `NOT_FOUND`, ref 형식, 조합 검사 |
| `tests/unit/test_recipe_io.py` | §6 YAML 그대로 통과; JSON 동치 → 같은 `RecipeSpec`; 미등록 키·잘못된 policy·빈 stages 거부; 기본 approval_mode=manual |
| `tests/unit/test_recipe_compiler.py` | 알 수 없는 케이스·플러그인; 시험 불일치; lock_from 후행 참조 거부; 키 겹침 `KEY_OVERLAP`; 합성 데이터 + 비합성 프로필 거부; plan_hash 결정적; model_only 행만 생성 |
| `tests/unit/test_plastic_erosion.py` | 파라미터 표·역할; `dynamic_e` 우선; `etan` 단독 거부; 침식 필드 조건부; 범위 밖 `INVALID_INPUT` |
| `tests/unit/test_lhs_search.py` | 같은 seed 같은 표본; 경계 안·층화(각 구간 1개); 배치 크기 달라도 표본 순서 동일; snapshot→restore 후 ask 동일; 중복 tell 오류 |
| `tests/unit/test_mock_solver.py` | 같은 입력 같은 곡선; E 증가 → 강성 증가; 파손 주입·`fail_jobs`·`license_busy_polls`·`crash_after_jobs` |
| `tests/unit/test_sqlite_runs.py` | 이벤트 seq 1부터 연속·(run_id,seq) 유일; 다른 세대 commit `STALE_WORKER`; lease 만료 claim → interrupted 이벤트·세대 증가; 체크포인트 포인터 |
| `tests/unit/test_project_files.py` | 원자적 쓰기(중간 실패 시 원본 유지), 해시 불일치 읽기 `HASH_MISMATCH` |
| `tests/unit/test_evaluation_runner.py` | 가짜 clock/sleep: 라이선스 2회 대기 후 성공(잡 `waiting_license` 기록, sleep 인자 = `license_wait_s`); 재시도 초과 `failed`; OUTPUT_MISSING → not_evaluated; 재사용 시 submit 없음 |
| `tests/unit/test_module_independence.py` | README §6.3 import 금지 규칙 |
| `tests/integration/test_run_two_stage.py` | submit→`run_once` → `succeeded`; Stage 1 Lock 파일 생성; **Stage 2 모든 잡 `deck.json`의 정적 필드(`die.static_e`, `emc.static_e`)가 Lock 값과 같고 `static_hash` 일치**; 이벤트 seq 연속 |
| `tests/integration/test_determinism.py` | 같은 레시피·seed 두 번 실행 → `stage_result.json`·`locked_material.json`·`frozen_result.json` 바이트 동일 |
| `tests/integration/test_gate_block.py` | Stage 2 게이트 불가능 기준 → `gate_blocked`, `publish/approved_material.json`·`publish/material.k` 없음; Stage 1 stop → Stage 2 잡 0건 |
| `tests/integration/test_resume.py` | `crash_after_jobs`로 Stage 1 배치 중간 예외 → `interrupted` → `resume` → `succeeded`; `mock_submissions.jsonl`에 job_id 중복 없음; 결과가 무중단 실행과 바이트 동일; lease 만료 경로도 같은 결과 |
| `tests/integration/test_cancel.py` | queued 취소 → 즉시 `cancelled`; `on_submit` 훅으로 실행 중 취소 → 신규 제출 중단, `cancelled`, `RUN_CANCELLED` 이벤트 |
| `tests/integration/test_model_only.py` | `models/<model_id>/`에 모델 요약·기준 덱, 잡 0건, `succeeded`; 관통 유발 프로필 → `failed`(`MESH_INVALID`) |

## 4. 완료 기준
```
.venv\Scripts\python.exe -m pytest tests/unit
.venv\Scripts\python.exe -m pytest tests/integration
```

## 5. 개정 (단계 3 검증 반영)
구현 이탈 중 수용한 것:
- `RecipeSpec` 계열·`RunStore` DTO(`JobRecord`·`RunUpdate`·`RunState`·`RunSummary`·`Claim`·`CheckpointPointer`)는 `application/ports.py`에 정의하고 `sqlite_runs.py`가 다시 내보낸다(Application이 Infrastructure를 import하지 않게). `RunCheckpoint`는 `application/pipeline.py`.
- `ValidationProfile`(검증 프로필 DTO)을 `ports.py`에 신설, `ProfileCatalog.validation()`이 돌려준다.
- `CandidateEvaluation.job_ids`는 `run_id`를 뺀 로컬 ID(`<stage>.<cand>.<case>`) — 실행 간 결과 파일 바이트 동일성을 위해.
- `MockOptions.crash_after_jobs`는 n건 완료 폴링 뒤 **다음 submit 시작 시점**에 `InjectedCrash`를 던진다. 다른 장애 지점(제출 직후·tell 직후·체크포인트 파일 기록 뒤 DB 커밋 전·Lock 기록 뒤)은 `tests/integration/test_crash_points.py`가 monkeypatch로 주입한다.
- 프로필 우선순위: 요청 > `build_app(profile)` > 레시피 > 프로젝트 기본(설계 판단 보류 — 아래 위험 참조).
- 완료 실행(`succeeded`·`completed_with_warnings`)의 `approval_state`는 `pending`, `gate_blocked`는 `none`.
- DTO 역직렬화는 개별 `from_json` 대신 `application/_codec.decode`(타입 힌트 기반 범용 디코더).
- `tests/conftest.py`: 기본 pytest 임시 루트에 접근할 수 없으면 `<repo>/.pytest_tmp`를 쓴다.

검증에서 추가한 규칙:
- 재개 시 잡 시도 번호는 이전 기록에서 이어간다(같은 시도 폴더 재사용 금지). `JobLedger`의 선택적 메서드 `prior(job_id) -> (attempt, state, fingerprint) | None`.
- 이전 시도가 `starting|running|queued|unknown`(제출 후 장애)이고 지문이 같으면 그 시도 폴더의 출력을 `ResultReader`로 판독해 완료로 채택하고 재제출하지 않는다. 판독할 수 없으면 그 시도를 `unknown`으로 기록하고 새 시도로 제출한다(in_process 기준; `local_process`의 살아 있는 프로세스 신원 대조는 단계 4).
- `EvaluationRunner`에 넘기는 `sleep`은 대기 뒤 `RunStore.heartbeat(claim)`을 호출한다(세대 불일치면 `STALE_WORKER`로 중단).
