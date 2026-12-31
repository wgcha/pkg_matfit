# 단계 2 — 시험 정의·지그·정렬 Hexa 메쉬 계약

시나리오 S3.2, S8.1. 단계 1 DTO([stage1-domain.md](stage1-domain.md))를 그대로 쓴다. 좌표계: **x = 길이(span) 방향, y = 폭, z = 두께(위 +)**. 시편 하면 z=0, 길이 중앙 x=0, 폭 0 ≤ y ≤ width. 단위 mm.

## 1. 파일별 공개 타입·함수

### `domain/tests.py`
```python
@dataclass(frozen=True, slots=True)
class JigProfile:
    profile_id: str                         # "jig.3pt.std@1"
    kind: Literal["three_point","four_point","compact_impact"]
    support_radius_mm: float; support_span_mm: float
    punch_radius_mm: float                  # 가압 지그(충격은 임팩터) 반지름
    load_span_mm: float | None = None       # 4점 내측 하중 span
    jig_length_mm: float = 0.0              # y 방향 길이, 0이면 시편 폭 + 2 mm
    initial_gap_mm: float = 0.01            # span 중앙 가압 지그–시편 상면
    gap_tolerance_mm: float = 1e-4
    penetration_tolerance_mm: float = 1e-6
    symmetry_tolerance_mm: float = 1e-6
    arc_divisions: int = 16                 # 반원호 분할(짝수)
    radial_thickness_fraction: float = 0.2  # 지그 셸 두께 = 반지름 × 비율
@dataclass(frozen=True, slots=True)
class LoadSpec:
    kind: Literal["prescribed_velocity","initial_velocity"]
    velocity_mm_s: float; end_time_s: float
    impactor_mass_t: float | None = None     # initial_velocity만
@dataclass(frozen=True, slots=True)
class ChannelRequest: name: str; sampling_dt_s: float
    # name ∈ punch_force, punch_displacement, contact_force, impactor_displacement, failure_indicator
@dataclass(frozen=True, slots=True)
class OutputRequest: channels: tuple[ChannelRequest, ...]
@dataclass(frozen=True, slots=True)
class MetricProfile:
    test_id: str; curve: Literal["force_displacement","force_time"]
    curves: tuple[str, ...]                 # 이 시험이 만드는 곡선 이름
    metrics: tuple[str, ...]                # 사용 가능한 지표 이름(stage1 목록)
    failure_rule: FailureRule
@dataclass(frozen=True, slots=True)
class TestSetup:
    test_id: str; case_id: str; jig: JigProfile; load: LoadSpec
    output_request: OutputRequest; orientation: Literal["front","rear"]
    flexure: FlexureGeometry | None          # 파손응력 환산용(span·load_span; 폭·두께는 build_geometry가 채움)
class TestDefinition(Protocol):
    test_ref: str                            # "bending.3point@1"
    def validate(self, case: CaseSpec) -> Sequence[Issue]: ...
    def setup(self, case: CaseSpec) -> TestSetup: ...
    def profile(self, case: CaseSpec) -> MetricProfile: ...
```

### `domain/geometry.py`
```python
@dataclass(frozen=True, slots=True)
class Layer: name: str; thickness_mm: float; material: str   # material = 재료 키 접두("die","emc")
              bonded_to_below: bool = True
@dataclass(frozen=True, slots=True)
class PackageSpec:
    package_id: str; length_mm: float; width_mm: float
    layers: tuple[Layer, ...]                # 아래→위 (front 기준)
@dataclass(frozen=True, slots=True)
class RigidCylinder:
    name: str                                # support_left, support_right, punch, punch_left, punch_right, impactor
    role: Literal["support","punch"]
    center_x: float; center_z: float; radius: float; y_min: float; y_max: float
@dataclass(frozen=True, slots=True)
class Geometry:
    package_id: str; test_id: str; orientation: str
    layers: tuple[Layer, ...]                # 배치 방향 적용 후 아래→위
    layer_z: tuple[float, ...]               # 층 경계 z (len = 층 수 + 1)
    length_mm: float; width_mm: float
    jigs: tuple[RigidCylinder, ...]; initial_gap_mm: float
    flexure: FlexureGeometry
def build_geometry(pkg: PackageSpec, setup: TestSetup) -> Geometry
```
규칙:
- `orientation="rear"`이면 층 순서를 뒤집는다(앞·뒷면 회전).
- 지지 원통: 중심 `x = ±support_span/2`, `z = −support_radius` (시편 하면에 접함, gap 0).
- 가압 원통: 3점·충격 `x = 0`; 4점 `x = ±load_span/2`. 중심 `z = 총두께 + initial_gap_mm + punch_radius`.
- 검증(`INVALID_INPUT`): 두께·길이·폭 > 0, `support_span < length`, 4점 `0 < load_span < support_span`, 층 1개 이상, 재료 키 형식.
- `flexure = FlexureGeometry(span=support_span, width, thickness=총두께, load_span)`.

### `domain/mesh.py`
```python
@dataclass(frozen=True, slots=True)
class MeshSpec:
    mesh_id: str = "aligned_hexa_v1"; unit_system: str = REQUIRED_UNIT_SYSTEM
    target_size_x_mm: float = 0.25; target_size_y_mm: float = 0.5
    max_size_z_mm: float = 0.1; min_elements_per_layer: int = 2
    max_aspect_ratio: float = 20.0; min_scaled_jacobian: float = 0.0
@dataclass(frozen=True, slots=True)
class PartInfo: part_id: int; name: str; role: Literal["layer","jig"]
                material: str | None; jig_name: str | None
@dataclass(frozen=True, eq=False, slots=True)
class SegmentSet: set_id: int; name: str; segments: np.ndarray   # (K,4) node id, 바깥 법선 오른손 순서
@dataclass(frozen=True, eq=False, slots=True)
class NodeSet: set_id: int; name: str; node_ids: np.ndarray
@dataclass(frozen=True, slots=True)
class MeshQuality: n_nodes: int; n_elements: int; min_scaled_jacobian: float; max_aspect_ratio: float
@dataclass(frozen=True, slots=True)
class CheckResult: name: str; passed: bool; value: float | None; limit: str; detail: str
@dataclass(frozen=True, eq=False, slots=True)
class MeshResult:
    nodes: np.ndarray; node_ids: np.ndarray            # (N,3) float64 mm, (N,) int64 1부터
    elements: np.ndarray; element_ids: np.ndarray      # (M,8) node id, (M,) int64 1부터
    element_part_ids: np.ndarray                       # (M,)
    parts: tuple[PartInfo, ...]; segment_sets: tuple[SegmentSet, ...]; node_sets: tuple[NodeSet, ...]
    quality: MeshQuality; checks: tuple[CheckResult, ...]
    @property
    def ok(self) -> bool                                # 모든 check 통과
    def fingerprint(self) -> str                        # 배열 바이트 + parts·sets의 sha256
def mesh_hexa(geo: Geometry, spec: MeshSpec) -> MeshResult
def check_mesh(mesh: MeshResult, geo: Geometry, spec: MeshSpec) -> tuple[CheckResult, ...]
def scaled_jacobians(nodes: np.ndarray, elements: np.ndarray) -> np.ndarray   # 요소별 8 꼭짓점 최소값
def aspect_ratios(nodes: np.ndarray, elements: np.ndarray) -> np.ndarray      # 최대 변/최소 변
```

**메쉬 생성 규칙**
- 시편: 구조화 격자. x 절점선은 꺾임점 `{−L/2, −span/2, (−load_span/2), 0, (+load_span/2), +span/2, +L/2}`을 반드시 포함하고 각 구간을 `ceil(구간/target_size_x)`로 균등 분할. y는 `ceil(width/target_size_y)` 균등. z는 층 경계를 모두 포함하고 층마다 `max(min_elements_per_layer, ceil(t/max_size_z))` 균등.
- 접합층(`bonded_to_below=True`): 경계 z 절점을 위·아래 층이 공유. 비접합 경계: 절점을 복제하고 `interface_<아래층>_<위층>_lower/_upper` 세그먼트 세트를 만든다.
- 요소 절점 순서: LS-DYNA hexa(n1–n4 하면 반시계, +z에서 볼 때; n5–n8 상면) → Jacobian 양수.
- 파트 ID: 층 `1..n`(아래→위), 지그 `101..`(`jigs` 순서). 재료가 같은 층도 파트는 층별.
- **지그 표현: 강체 원통을 hexa 반원 셸(시편을 향한 180° 호, 반경 방향 1요소, 두께 = 반지름×0.2, y 방향은 시편 y 분할과 같은 수)로 메쉬한다.** 근거: `*MAT_RIGID` 파트와 `*CONTACT_AUTOMATIC_…SURFACE_TO_SURFACE` 세그먼트를 시편과 같은 메셔·세트 경로로 만들고, 해석적 강체 표면 키워드에 덱을 묶지 않기 위해서다. `arc_divisions`는 짝수로 강제해 호의 가장 가까운 절점이 정확히 원통 최하점(가압)·최상점(지지)에 놓인다.
- 노드 ID·요소 ID는 1부터 연속, 시편 먼저, 지그 다음.
- 세트: 세그먼트 `specimen_top`(1), `specimen_bottom`(2), `<jig>_surface`(11부터, 호의 바깥면), 비접합 인터페이스(51부터). 노드 세트 `<jig>_nodes`(101부터).

**검사(`check_mesh`, `mesh_hexa`가 결과에 담음)**

| name | 통과 조건 |
| --- | --- |
| `unit_system` | `spec.unit_system == REQUIRED_UNIT_SYSTEM` |
| `unique_ids` | 노드·요소 ID 중복 없음, 요소가 참조하는 노드 모두 존재 |
| `jacobian_positive` | 모든 요소 scaled Jacobian > `min_scaled_jacobian`(0) |
| `aspect_ratio` | 최대 종횡비 ≤ `max_aspect_ratio` |
| `shared_interface_nodes` | 접합 경계마다 아래층 상면 절점 집합 = 위층 하면 절점 집합 |
| `span_symmetry` | `|x_support_left + x_support_right| ≤ symmetry_tol`, 시편 x 중심 0, 3점·충격 가압 x=0, 4점 가압 쌍 대칭 |
| `mid_span_gap` | 각 가압 지그: 원통 최하 절점 z − 같은 x의 시편 상면 z 가 `initial_gap_mm ± gap_tolerance_mm` (기본 0.01 ± 1e-4 mm) |
| `initial_penetration` | 모든 시편 표면 절점의 각 원통 축 거리 ≥ `radius − penetration_tol`; 모든 지그 표면 절점이 시편 상자 내부(`z_bot+tol < z < z_top−tol` 이고 x 범위 안)에 없음 |
| `contact_sets` | `specimen_top`, `specimen_bottom`, 지그별 `_surface` 세트가 비어 있지 않음 |

`MeshResult.ok`가 거짓이면 이후 단계의 `ModelBuilder`가 `MatfitError(MESH_INVALID, issues=실패 check들)`을 던져 덱 생성을 막는다.

### `plugins/test_types/three_point.py`, `four_point.py`, `compact_impact.py`
각 모듈은 클래스 하나와 내장 지그 프로필 매핑을 둔다(다른 test_types 모듈 import 금지).
```python
JIG_PROFILES: Mapping[str, JigProfile]
class ThreePointBending:   test_ref = "bending.3point@1"
class FourPointBending:    test_ref = "bending.4point@1"
class CompactImpact:       test_ref = "impact.compact@1"
```

| 항목 | `bending.3point@1` | `bending.4point@1` | `impact.compact@1` |
| --- | --- | --- | --- |
| 기본 프로필 | `jig.3pt.std@1`: 지지 R 1.0, span 10.0, 가압 R 1.0 | `jig.4pt.std@1`: 지지 R 1.0, span 10.0, load_span 5.0, 가압 R 1.0 | `jig.impact.std@1`: 지지 R 1.0, span 10.0, 임팩터 R 1.0 |
| `case.load` 필수 키 | `velocity`(mm/s, >0), `end_time`(s) | 같음 | `velocity`(mm/s), `mass`(t), `end_time`(s) |
| `LoadSpec.kind` | prescribed_velocity | prescribed_velocity(두 가압 지그 같은 강체 운동) | initial_velocity |
| 출력 채널 | punch_force, punch_displacement | punch_force(두 가압점 반력 합산), punch_displacement | contact_force, impactor_displacement |
| 곡선·`MetricProfile.curve` | force_displacement | force_displacement | force_time (+ force_displacement) |
| 지표 | 5대 지표 | 5대 지표(파손응력 4점 식) | peak_force, impulse, rise_time, contact_time + 5대 지표 |

모든 프로필 `initial_gap_mm=0.01`. 수치는 fixture 기본값이며 현장 지그 치수로 교체한다(설계서 §11 형상 확정 전). `validate` Issue: 시험 ID 불일치, 알 수 없는 지그 프로필, 필수 load 키 누락·비양수, 프로필 종류와 시험 불일치, 4점 `load_span ≥ support_span`. 모두 `INVALID_INPUT` code.

## 2. 공유 DTO

정의(이후 단계 재사용): `JigProfile`, `LoadSpec`, `ChannelRequest`, `OutputRequest`, `MetricProfile`, `TestSetup`, `TestDefinition`, `Layer`, `PackageSpec`, `RigidCylinder`, `Geometry`, `MeshSpec`, `PartInfo`, `SegmentSet`, `NodeSet`, `MeshQuality`, `CheckResult`, `MeshResult`.
사용(단계 1): `CaseSpec`, `Issue`, `MatfitError`, `FlexureGeometry`, `FailureRule`, `REQUIRED_UNIT_SYSTEM`, `content_hash`.

## 3. 필수 테스트

공통 fixture(`tests/unit/conftest.py`): `small_pkg` = length 14, width 2, layers `die`(0.2) / `emc`(0.3), 3점 기본 프로필, `MeshSpec(target_size_x=0.5, target_size_y=1.0, max_size_z=0.1)`.

| 파일 | 확인 항목 |
| --- | --- |
| `tests/unit/test_test_types.py` | 세 플러그인 `validate` 정상/누락 키/잘못된 프로필; 4점 load_span ≥ span Issue; `setup`의 LoadSpec 종류·채널; `profile` 곡선 이름; 모듈 간 import 없음 |
| `tests/unit/test_geometry.py` | 3점 지그 좌표(지지 ±5, 가압 z = 0.5+0.01+1.0); rear에서 층 순서 반전; 4점 두 가압점; 잘못된 치수 `INVALID_INPUT` |
| `tests/unit/test_mesh_hexa.py` | 노드/요소 ID 유일·연속; 모든 scaled Jacobian > 0; 종횡비 ≤ 한도; z 절점 레벨 수 = Σ층 분할 + 1; 접합 경계 절점 공유; 비접합 시 절점 복제와 인터페이스 세트; x=0, ±span/2 절점선 존재; 파트 ID 규칙; 세트 비어 있지 않음; `fingerprint` 결정적 |
| `tests/unit/test_mesh_checks.py` | span 중앙 gap = 0.01 ± 1e-4 통과; gap 0.012 프로필 불일치 → `mid_span_gap` 실패; 가압 원통을 0.02 mm 내려 관통 → `initial_penetration` 실패; 지지 비대칭 → `span_symmetry` 실패; 요소 절점 순서 뒤집기 → `jacobian_positive` 실패; 노드 ID 중복 배열 → `unique_ids` 실패; 단위계 다름 → `unit_system` 실패; 4점·충격 지그도 gap·관통 통과 |

## 3a. 개정 (2026-12-08, 단계 2 검증)

1. `Geometry`에 마지막 필드 `jig: JigProfile`(사용한 프로필)을 추가한다. `mesh_hexa`는 `geo.jig.arc_divisions`·`radial_thickness_fraction`으로 지그 셸을 만들고(홀수 분할은 `INVALID_INPUT`), `check_mesh`는 `geo.jig`의 `gap_tolerance_mm`·`penetration_tolerance_mm`·`symmetry_tolerance_mm`을 쓴다(모듈 기본값 사용 금지). `build_geometry`는 세 허용차가 음수·비유한이면 `INVALID_INPUT`.
2. `mid_span_gap`은 실측 gap을 `geo.jig.initial_gap_mm ± geo.jig.gap_tolerance_mm`과 비교한다. `domain/tests.py`에 `STANDARD_BENDING_GAP_MM = 0.01`을 두고, `bending.3point@1`·`bending.4point@1`의 `validate`는 프로필 `initial_gap_mm != 0.01`이면 `INVALID_INPUT` Issue(path `jig_profile_id`)를 낸다. `impact.compact@1`은 강제하지 않는다.
3. 세 플러그인의 공통 검증(시험 ID, 프로필 존재·종류, gap, 필수 load 키 양수)은 `domain/tests.py`의 `validate_case(case, *, test_ref, profiles, kind, load_keys, required_gap_mm=None, jig_check=None)` 하나로 옮긴다. 4점 load_span 검사는 `jig_check`로 넘긴다. Issue 순서·문구는 이전과 같다. 플러그인 간 import 금지는 유지.
4. `aspect_ratio`는 `max_aspect_ratio × (1 + 1e-9)`까지 통과(한도와 기하적으로 같은 종횡비의 부동소수 오차 실패 방지).

## 4. 완료 기준

```
.venv\Scripts\python.exe -m pytest tests/unit/test_test_types.py tests/unit/test_geometry.py tests/unit/test_mesh_hexa.py tests/unit/test_mesh_checks.py tests/unit/test_layering.py
.venv\Scripts\python.exe -m pytest tests/unit
```
