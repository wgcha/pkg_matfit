# 단계 1 — Domain 계약

시나리오 S2, S4.4, S4.5, S5.1, S7.1. 공통 규칙은 [README.md](README.md). 이 단계 파일은 모두 `src/ap_pkg_matfit/domain/`에 있고 디스크·Qt·SQLite·프로세스를 쓰지 않는다.

## 1. 파일별 공개 타입·함수

### `units.py`

```python
LENGTH="mm"; TIME="s"; FORCE="N"; STRESS="MPa"; DENSITY="t/mm^3"; MASS="t"
ENERGY="mJ"; VELOCITY="mm/s"; STIFFNESS="N/mm"; IMPULSE="N*s"; DIMENSIONLESS="-"
REQUIRED_UNIT_SYSTEM: Final[str] = "ton-mm-s-N-MPa"
def convert(value: float | np.ndarray, from_unit: str, to_unit: str) -> float | np.ndarray
def require_unit_system(name: str) -> None   # 다르면 MatfitError(INVALID_INPUT)
```
변환표(같은 차원끼리만, 그 외 `INVALID_INPUT`): m/mm/µm, s/ms/µs, N/kN, Pa/kPa/MPa/GPa, kg/m^3·g/cm^3 → t/mm^3(1 kg/m³ = 1e-12 t/mm³), kg/g/t, J/mJ, N*mm/mJ, m/s/mm/s.

### `hashing.py`
```python
def to_jsonable(obj: object) -> object
def canonical_json(obj: object) -> bytes
def content_hash(obj: object) -> str           # sha256 hex
def sha256_bytes(data: bytes) -> str
def derive_seed(seed: int, stage_id: str) -> int
```

### `errors.py`
`ErrorCode(StrEnum)`(README §5 목록), `Issue(code: ErrorCode, path: str, message: str, severity: Literal["error","warning"]="error")`, `MatfitError(code, message, *, retryable=None, detail=(), issues=())` — `retryable` 미지정 시 코드 기본값.

### `refs.py`
```python
RunId = NewType("RunId", str)
@dataclass(frozen=True, slots=True)
class ArtifactRef: artifact_id: str; path: str  # 프로젝트 상대 POSIX
                   kind: str; format_version: int; sha256: str
@dataclass(frozen=True, slots=True)
class WorkspaceRef: path: str                   # 프로젝트 상대 POSIX 폴더
```

### `specimens.py`
```python
@dataclass(frozen=True, slots=True)
class Specimen: specimen_id: str; package_id: str; lot: str = ""
@dataclass(frozen=True, slots=True)
class CaseSpec:
    case_id: str; specimen_id: str; test_id: str          # "bending.3point@1"
    jig_profile_id: str; orientation: Literal["front","rear"]
    dataset_id: str | None; role: Literal["fit","validation"]
    load: tuple[tuple[str, float], ...]                   # 예 ("velocity", mm/s), ("mass", t)
    comparison_group: str = ""
@dataclass(frozen=True, slots=True)
class ObservationSet:
    dataset_id: str; case_id: str; role: Literal["fit","validation"]
    target: "CurveSeries"; band: "CurveBand | None"; replicates: tuple[str, ...]  # 원본 sha256
    failure_observed: bool | None; qc: "InstrumentQC | None"
    target_choice: Literal["mean","upper","lower"]
```

### `curves.py`

```python
class AxisKind(StrEnum): DISPLACEMENT="displacement"; TIME="time"; FORCE="force"
@dataclass(frozen=True, eq=False, slots=True)
class CurveSeries:
    x: np.ndarray; y: np.ndarray          # float64 1-D, 읽기 전용
    x_kind: AxisKind; y_kind: AxisKind    # (DISPLACEMENT|TIME, FORCE)
    x_unit: str; y_unit: str              # "mm"|"s", "N"
    source_sha256: str | None
    synthetic: bool = False
    label: str = ""                       # 시편·반복 ID
    history: tuple[str, ...] = ()         # 정규화 이력(필터·부호·단위 변환)
```
`__post_init__` 검사(`INVALID_INPUT`): 길이 ≥ 2 동일, 유한값, x 엄격 증가(중복 타임스탬프 금지), 단위가 축 종류의 `REQUIRED_UNIT_SYSTEM` 단위(DISPLACEMENT→mm, TIME→s, FORCE→N).

```python
def overlap_range(curves: Sequence[CurveSeries]) -> tuple[float, float] | None
def resample_common(curves: Sequence[CurveSeries], n_points: int = 201,
                    x_range: tuple[float, float] | None = None) -> tuple[np.ndarray, np.ndarray]  # (x, ys[k, n])
@dataclass(frozen=True, slots=True)
class BandSpec: n_points: int = 201; min_overlap_fraction: float = 0.5
                target: Literal["mean","upper","lower"] = "mean"; cov_eps: float = 1e-9
@dataclass(frozen=True, eq=False, slots=True)
class CurveBand:
    x: np.ndarray; mean: np.ndarray; min: np.ndarray; max: np.ndarray
    std: np.ndarray; cov_pct: np.ndarray   # %; |mean|<cov_eps 지점은 NaN
    n_curves: int; x_kind: AxisKind; x_unit: str; y_unit: str
    status: Literal["ok","single_replicate","insufficient_overlap"]
    source_hashes: tuple[str, ...]
    def target_curve(self, choice: str) -> CurveSeries   # mean | upper=max | lower=min
def build_band(curves: Sequence[CurveSeries], spec: BandSpec) -> CurveBand
```
규칙: 빈 입력·축 종류/단위 혼재 → `INVALID_INPUT`. 겹침 길이 < `min_overlap_fraction` × 가장 짧은 곡선 길이 → `status="insufficient_overlap"`, 배열은 빈 배열(타깃 보류). 1개 → `single_replicate`(std·cov NaN). std는 표본(ddof=1).

```python
@dataclass(frozen=True, slots=True)
class CovResult: value_pct: float | None; n: int; mean: float; std: float | None
                 status: Literal["ok","undetermined"]; reason: str
def cov_percent(values: Sequence[float], eps: float = 1e-9) -> CovResult
@dataclass(frozen=True, slots=True)
class InstrumentQC:
    calibration_group_id: str; feature: str; unit: str; n: int
    mean: float; std: float | None; cov_pct: float | None
    verdict: Literal["pass","fail","undetermined"]; reason: str; source_refs: tuple[str, ...]
def compute_instrument_qc(group_id: str, feature: str, unit: str, values: Sequence[float],
                          source_refs: Sequence[str], threshold_pct: float = 1.0,
                          min_samples: int = 3, eps: float = 1e-9) -> InstrumentQC
```
CoV = `100 × 표본표준편차 / |평균|` (%). `cov_percent`: n < 2 → `undetermined("n<2")`, |평균| < eps → `undetermined("mean≈0")`. `InstrumentQC`: n < `min_samples`(3) 또는 |평균| < eps → `undetermined`; CoV ≤ 1.0 → `pass`; 그 외 `fail`. 시편 산포는 같은 함수로 계산하되 `InstrumentQC`가 아닌 `CurveBand`/별도 기록.

**5대 지표 (설계서 §11-6)**
```python
@dataclass(frozen=True, slots=True)
class FlexureGeometry:
    span_mm: float; width_mm: float; thickness_mm: float
    load_span_mm: float | None = None      # 4점 내측 span
@dataclass(frozen=True, slots=True)
class FailureRule: drop_fraction: float = 0.5   # 피크 이후 F < (1-drop)·F_peak 이면 파손
@dataclass(frozen=True, slots=True)
class MetricSummary:
    stiffness: float | None            # N/mm, F–δ 초기 20% 구간 선형 회귀 기울기
    max_load: float | None             # N
    failure_energy: float | None       # mJ, ∫F dδ (0 → 파손 변위), 사다리꼴
    failure_stress: float | None       # MPa, 굽힘 환산식
    failure_displacement: float | None # mm
    failed: bool | None
def detect_failure(curve: CurveSeries, rule: FailureRule) -> tuple[bool | None, int | None]  # (파손 여부, 파손 지점 index)
def flexural_stress(force_n: float, geom: FlexureGeometry) -> float
def metric_summary(curve: CurveSeries, geom: FlexureGeometry | None, rule: FailureRule,
                   stiffness_fraction: float = 0.2) -> MetricSummary
```
- 강성: 피크 이전 점 중 `0 < F ≤ stiffness_fraction·F_max`인 점(원점 포함)의 최소제곱 기울기. 점 < 3 → `None`.
- 파손 지점: `detect_failure`가 찾은 하강 직전의 마지막 피크 점. 파손 없음 → `failure_energy`·`failure_stress`·`failure_displacement`는 `None`, `failed=False`. 곡선이 피크 직후 끝나 판단 불가 → `failed=None`.
- 굽힘 파손응력: 3점 `σ = 3·F·L / (2·b·h²)`, 4점 `σ = 3·F·(L − Li) / (2·b·h²)` (L 지지 span, Li 하중 span, b 폭, h 두께, 단위 mm·N → MPa). `geom=None`이면 `None`.
- `MetricSummary`는 F–δ(`x_kind=DISPLACEMENT`)에만 정의. F–t 곡선을 넣으면 `INVALID_INPUT`.

**F–t 특징량 (충격)**
```python
@dataclass(frozen=True, slots=True)
class ImpactFeatures:
    peak_force: float | None; peak_time: float | None   # N, s
    impulse: float | None                               # N·s, ∫F dt 사다리꼴(전 구간)
    rise_time: float | None                             # s, 첫 10%→첫 90% 피크 교차(선형 보간)
    contact_time: float | None                          # s, F > 0.05·F_peak 첫/마지막 교차 간격
def impact_features(curve: CurveSeries, contact_fraction: float = 0.05) -> ImpactFeatures
def feature_value(name: str, summary: MetricSummary | None, impact: ImpactFeatures | None) -> float | None
```
지표 이름(목적함수·비교에서 쓰는 문자열): `stiffness`, `max_load`, `failure_energy`, `failure_stress`, `failure_displacement`, `peak_force`, `peak_time`, `impulse`, `rise_time`, `contact_time`. 알 수 없는 이름 → `INVALID_INPUT`.

### `materials.py`
```python
@dataclass(frozen=True, slots=True)
class ParameterSpec:
    name: str; unit: str; lower: float; upper: float; default: float | None
    role: Literal["fixed","static","dynamic"]; optional: bool = False; description: str = ""
@dataclass(frozen=True, slots=True)
class ParameterSet:
    values: tuple[tuple[str, float], ...]        # 키 정렬, "<material>.<param>"
    @classmethod
    def of(cls, mapping: Mapping[str, float]) -> "ParameterSet"
    def get(self, key: str) -> float | None; def as_dict(self) -> dict[str, float]
    def subset(self, keys: Iterable[str]) -> "ParameterSet"
    def merged(self, other: "ParameterSet") -> "ParameterSet"   # other 우선
@dataclass(frozen=True, slots=True)
class MaterialProps: material: str; fields: tuple[tuple[str, float], ...]   # 모델이 정한 해석용 필드
@dataclass(frozen=True, slots=True)
class MaterialState:
    model_id: str; schema_version: int; unit_system: str     # == REQUIRED_UNIT_SYSTEM
    materials: tuple[MaterialProps, ...]; parameters: ParameterSet
class MaterialModel(Protocol):
    model_ref: str              # "plastic_erosion@1"
    schema_version: int
    def parameters(self) -> Sequence[ParameterSpec]: ...
    def resolve(self, values: ParameterSet) -> MaterialState: ...
```
`resolve` 규칙: 모든 키가 `<material>.<param>`이고 param이 `parameters()`에 있음, 필수(`optional=False`) 누락·범위 밖·NaN → `INVALID_INPUT`(Issue에 키).

**Lock**
```python
@dataclass(frozen=True, slots=True)
class LockedMaterialSet:
    lock_id: str; stage_id: str; output_name: str
    source_result_hash: str            # 상위 StageResult content_hash
    gate_outcome: str                  # GateDecision.outcome
    model_id: str; schema_version: int; unit_system: str
    units: tuple[tuple[str, str], ...] # 키 → 단위
    keys: tuple[str, ...]              # 잠근 정적 키(정렬)
    values: ParameterSet               # keys만
    static_hash: str
    warnings: tuple[str, ...] = ()
def static_field_hash(values: ParameterSet, keys: Sequence[str], model_id: str,
                      schema_version: int, units: Mapping[str, str]) -> str
def make_lock(result: "StageResult", decision: "GateDecision", output_name: str,
              keys: Sequence[str], model: MaterialModel, units: Mapping[str, str]) -> LockedMaterialSet
def verify_lock(lock: LockedMaterialSet, model: MaterialModel, units: Mapping[str, str]) -> tuple[Issue, ...]
def check_key_overlap(lock: LockedMaterialSet, dynamic_keys: Sequence[str]) -> tuple[Issue, ...]
def merge_with_lock(baseline: ParameterSet, lock: LockedMaterialSet, candidate: ParameterSet) -> ParameterSet
```
- `static_field_hash` = `content_hash({"model_id","schema_version","unit_system","units"(keys만),"values"(keys만)})`. 실행 ID·시각 미포함 → 결정적.
- `make_lock`: `decision.lock_allowed`가 거짓이면 `GATE_FAILED`. `result.best_parameters`에 키 누락 → `INVALID_INPUT`. `lock_id = "lock-" + static_hash[:16]`.
- `verify_lock`: `static_hash` 재계산 불일치, 모델·스키마·단위계·키 단위 불일치 → `LOCK_MISMATCH` Issue.
- `check_key_overlap`: 겹친 키마다 `KEY_OVERLAP` Issue (Stage 2 시작 전·컴파일 시 호출).
- `merge_with_lock`: `baseline` ← lock ← candidate 순 병합. candidate에 lock 키가 있으면 `KEY_OVERLAP`, 병합 결과로 재계산한 정적 해시가 `lock.static_hash`와 다르면 `LOCK_MISMATCH`.

### `optimization.py`
```python
@dataclass(frozen=True, slots=True)
class SearchSpace: keys: tuple[str, ...]; lower: tuple[float, ...]; upper: tuple[float, ...]; units: tuple[str, ...]
@dataclass(frozen=True, slots=True)
class Candidate: candidate_id: str; stage_id: str; index: int; parameters: ParameterSet
@dataclass(frozen=True, slots=True)
class CandidateEvaluation:
    candidate_id: str; stage_id: str; parameters: ParameterSet
    job_ids: tuple[str, ...]; evaluations: tuple["Evaluation", ...]   # 케이스 순
    status: Literal["evaluated","not_evaluated","constraint_violation"]
    loss: float | None; error_codes: tuple[str, ...] = ()
@dataclass(frozen=True, slots=True)
class OptimizerState: optimizer_ref: str; seed: int; payload_json: str   # 정규 JSON 문자열
class Optimizer(Protocol):
    def ask(self, limit: int) -> Sequence[Candidate]: ...
    def tell(self, batch: Sequence[CandidateEvaluation]) -> None: ...
    def snapshot(self) -> OptimizerState: ...
class OptimizerFactory(Protocol):
    optimizer_ref: str
    def create(self, space: SearchSpace, seed: int, budget: int, stage_id: str) -> Optimizer: ...
    def restore(self, state: OptimizerState) -> Optimizer: ...
```
후보 손실 집계(평가 서비스가 사용, 여기 정의): `aggregate_candidate(candidate, job_ids, evaluations, error_codes) -> CandidateEvaluation` — 케이스 중 하나라도 `NUMERICAL_FAILURE` → `constraint_violation`(loss=`CONSTRAINT_PENALTY=1e3`); 하나라도 `not_evaluated` → `not_evaluated`(loss None); 그 외 케이스 loss 평균.

### `results.py`
```python
@dataclass(frozen=True, slots=True)
class SimulationResult:
    case_id: str; curves: tuple[tuple[str, CurveSeries], ...]   # "force_displacement","force_time"
    failure: bool | None; failure_source: Literal["force_drop","solver_flag"] | None
    termination: Literal["normal","error","timeout","unknown"]
    quality_flags: tuple[str, ...] = ()
    def curve(self, name: str) -> CurveSeries | None
@dataclass(frozen=True, slots=True)
class StageResult:
    stage_id: str; test_id: str
    best_candidate_id: str | None; best_parameters: ParameterSet | None
    best_evaluations: tuple["Evaluation", ...]; candidates: tuple[CandidateEvaluation, ...]
    budget_used: int; budget_max: int
    status: Literal["completed","no_valid_candidate","cancelled"]
```
최적 후보 = `status="evaluated"` 중 최소 loss, 동률은 작은 `index`. `StageResult` 해시 = `content_hash(result)`.

### `objectives.py`
```python
@dataclass(frozen=True, slots=True)
class MetricSpec: name: str; weight: float = 1.0; required_pct: float = 10.0; challenge_pct: float = 5.0
@dataclass(frozen=True, slots=True)
class ObjectiveSpec:
    objective_id: str; curve: Literal["force_displacement","force_time"]
    metrics: tuple[MetricSpec, ...]; r2_weight: float = 0.5
    failure_weight: float = 0.0; failure_required: bool = False
    min_overlap_fraction: float = 0.5; stiffness_fraction: float = 0.2
    failure_rule: FailureRule = FailureRule()
@dataclass(frozen=True, slots=True)
class MetricResult:
    name: str; unit: str; observed: float | None; simulated: float | None
    rel_error_pct: float | None
    verdict: Literal["challenge_pass","pass","fail","not_evaluated"]
@dataclass(frozen=True, slots=True)
class Evaluation:
    case_id: str; metrics: tuple[MetricResult, ...]; r2: float | None
    failure_match: bool | None; status: Literal["evaluated","not_evaluated"]
    loss: float | None; notes: tuple[str, ...] = ()
def evaluate(observed: ObservationSet, simulated: SimulationResult, spec: ObjectiveSpec,
             geom: FlexureGeometry | None = None) -> Evaluation
```
- 상대오차 = `100·|sim − obs| / |obs|`(분모: 관측, 검증 담당 확정 전 기본값). |obs| < 1e-12 또는 한쪽 `None` → `not_evaluated`. ≤ challenge 5% → `challenge_pass`, ≤ required 10% → `pass`, 그 외 `fail`.
- R²: 겹침 구간을 201점 공통 보간 후 `1 − SS_res/SS_tot`(관측 기준). 겹침 비율 < `min_overlap_fraction` → `None` + note `insufficient_overlap`. SS_tot = 0 → `None`.
- 파손 일치: 둘 다 `None`이 아니면 `==`, 아니면 `None`.
- loss = `Σ wᵢ·min(relᵢ/100, 10) / Σ wᵢ + r2_weight·(1 − R²) + failure_weight·(0 if match else 1)`. 가중치 > 0 인 지표가 `not_evaluated`, `r2_weight>0`인데 R² `None`, `failure_required`인데 `failure_match is None` → `status="not_evaluated"`, loss `None`.
- 시뮬레이션에 `spec.curve` 곡선 없음 → `not_evaluated`, note `OUTPUT_MISSING`.

**순위**
```python
@dataclass(frozen=True, slots=True)
class RankEntry: specimen_id: str; observed: float | None; simulated: float | None
@dataclass(frozen=True, slots=True)
class ComparisonSet:
    set_id: str; condition_id: str; metric: str
    better: Literal["higher","lower"]; tie_tolerance: float = 0.03
    entries: tuple[RankEntry, ...]
@dataclass(frozen=True, slots=True)
class PairOutcome: a: str; b: str; outcome: Literal["agree","inversion","tie","undetermined"]
@dataclass(frozen=True, slots=True)
class RankSummary:
    set_id: str; comparable_pairs: int; inversions: int; ties: int; undetermined: int
    status: Literal["evaluated","not_evaluated"]; pairs: tuple[PairOutcome, ...]
def is_tie(a: float, b: float, tol: float) -> bool   # |a−b| / max(|a|,|b|) ≤ tol, 둘 다 0이면 True
def compare_rank(group: ComparisonSet) -> RankSummary
```
모든 시편 쌍(`specimen_id` 정렬 순 i<j): 값 누락 → `undetermined`; 관측 동률 또는 해석 동률(`is_tie`, 기본 0.03 = ±3%, 설계서 §11-7) → `tie`; 관측·해석 우열 방향 같음 → `agree`, 반대 → `inversion`. `comparable_pairs = agree + inversion`. 0이면 `status="not_evaluated"`.

**게이트**
```python
@dataclass(frozen=True, slots=True)
class GatePolicy:
    profile_id: str; policy: Literal["stop","continue_with_warning"]
    required_metrics: tuple[str, ...] = ()   # 빈 값 = 목적함수의 모든 지표
    max_rel_error_pct: float = 10.0; min_r2: float | None = None
    require_failure_match: bool = False; preapproved_warnings: tuple[str, ...] = ()
@dataclass(frozen=True, slots=True)
class GateReason: code: str; case_id: str; detail: str
    # code ∈ METRIC_FAIL, METRIC_NOT_EVALUATED, R2_BELOW, R2_NOT_EVALUATED, FAILURE_MISMATCH, NO_VALID_CANDIDATE
@dataclass(frozen=True, slots=True)
class GateDecision:
    stage_id: str; profile_id: str; policy: str
    outcome: Literal["passed","continue_with_warning","stop"]
    reasons: tuple[GateReason, ...]; result_hash: str; lock_allowed: bool
def check_gate(result: StageResult, policy: GatePolicy) -> GateDecision
```
최적 후보의 케이스별 평가로 사유를 모은다. 사유 없음 → `passed`. `NO_VALID_CANDIDATE` → 항상 `stop`. 정책 `stop`이고 사유 있음 → `stop`. 정책 `continue_with_warning`이면 모든 사유 code가 `preapproved_warnings`(비면 `SHORTFALL_CODES` = `NO_VALID_CANDIDATE`를 뺀 다섯 사유 전부)에 있을 때만 `continue_with_warning`, 아니면 `stop`. (개정 2026-12-28: 내장 게이트 프로필은 모두 빈 목록이라 전에는 '경고만 하고 계속'을 골라도 늘 멈췄다) `lock_allowed = outcome != "stop"`. `not_evaluated`는 통과로 치지 않는다.

## 2. 다른 단계와 공유하는 DTO

이 단계가 정의하고 이후 단계가 그대로 쓴다(재정의 금지): `ArtifactRef`, `WorkspaceRef`, `RunId`, `Issue`, `MatfitError`, `ErrorCode`, `CaseSpec`, `Specimen`, `ObservationSet`, `CurveSeries`, `CurveBand`, `BandSpec`, `InstrumentQC`, `MetricSummary`, `ImpactFeatures`, `FlexureGeometry`, `FailureRule`, `ParameterSpec`, `ParameterSet`, `MaterialState`, `MaterialModel`, `LockedMaterialSet`, `SearchSpace`, `Candidate`, `CandidateEvaluation`, `OptimizerState`, `Optimizer`, `OptimizerFactory`, `SimulationResult`, `StageResult`, `ObjectiveSpec`, `Evaluation`, `ComparisonSet`, `RankSummary`, `GatePolicy`, `GateDecision`.

## 3. 필수 테스트 (설계서 §9 1행 중 도메인 부분)

| 파일 | 확인 항목 |
| --- | --- |
| `tests/unit/test_units.py` | mm↔m, kN→N, GPa→MPa, kg/m³→t/mm³(1e-12), J→mJ; 차원 다른 변환 `INVALID_INPUT`; `require_unit_system("kg-m-s")` 오류 |
| `tests/unit/test_hashing.py` | 키 순서 무관 동일 해시, tuple/ndarray/StrEnum 변환, NaN→null, `derive_seed` 결정적·단계별 상이 |
| `tests/unit/test_curves.py` | 비단조·NaN·중복 x·단위 불일치 거부; 공통 구간 보간 값; 겹침 부족 → `insufficient_overlap`; 단일 반복 → `single_replicate`; 빈 입력 오류; 밴드 mean/min/max/std 수치 |
| `tests/unit/test_cov_qc.py` | CoV 수식(예 [100,101,99] → 1.0%); CoV 1.0 → pass, 1.01 → fail; n=2 → undetermined; 평균≈0 → undetermined |
| `tests/unit/test_metric_summary.py` | 선형 F=50δ → 강성 50 N/mm; 초기 20% 밖 비선형 무시; 최대하중; 파손에너지(삼각형 면적 = mJ); 3점 σ=3FL/(2bh²) 수치(F=100, L=10, b=2, h=0.5 → 3000 MPa); 4점 식; 파손 없음 → None; F–t 입력 거부 |
| `tests/unit/test_impact_features.py` | 반정현 펄스 F=A·sin(πt/T): 충격량 2AT/π, 피크, 상승시간 해석값, 접촉시간 |
| `tests/unit/test_materials_lock.py` | `ParameterSet` 정렬·병합; 정적 해시 결정적; `verify_lock` 값 변경 → `LOCK_MISMATCH`; Stage 2 키 겹침 → `KEY_OVERLAP`; `merge_with_lock` 결과에 lock 값 고정; 게이트 stop이면 `make_lock` 거부 |
| `tests/unit/test_objectives.py` | 상대오차·verdict 경계(5%, 10%); R² 완전일치 1.0; 겹침 부족 → not_evaluated; 채널 없음 → not_evaluated; 파손 일치/불일치 loss |
| `tests/unit/test_compare_rank.py` | 일치·역전 1건; `abs(A−B)/max(A,B)=0.03` → tie, 0.031 → 비교 가능; 해석 동률 → tie; 누락 → undetermined; 비교 가능 0 → `not_evaluated` |
| `tests/unit/test_gate.py` | 통과; stop 정책 실패; 사전 승인 경고만 → `continue_with_warning`; 미승인 사유 섞임 → stop; 빈 목록 + `continue_with_warning` → 미달 사유 모두 넘김; 유효 후보 없음 → stop; `lock_allowed` |

## 4. 완료 기준

```
.venv\Scripts\python.exe -m pytest tests/unit/test_units.py tests/unit/test_hashing.py tests/unit/test_curves.py tests/unit/test_cov_qc.py tests/unit/test_metric_summary.py tests/unit/test_impact_features.py tests/unit/test_materials_lock.py tests/unit/test_objectives.py tests/unit/test_compare_rank.py tests/unit/test_gate.py tests/unit/test_layering.py
```
