# 단계 7 — 사내 현재 버전 명세 반영 계약

원문: [CURRENT_VERSION.md](../CURRENT_VERSION.md)(이슈 #8 사본, 설계 자료). 공통 규칙은 [README.md](README.md)(레이어·단위·해시·오류·§6 공용 모듈/계획 표)를 그대로 따른다. 이 문서는 명세 §3~§5와 현재 코드(`feat/current-version`, 2026-12-10)의 차이, 구현 패키지 P0~P5의 공개 이름·규칙·필수 테스트를 정한다. 문서에 없는 내부 함수는 자유다.

## 1. 차이 판정

| # | 명세 항목 | 판정 | 현재 코드 근거 |
| --- | --- | --- | --- |
| A1 | CSV 인코딩(CP949/UTF-8)·구분자(쉼표/탭/공백) 자동 감지 | 없음 | `CsvCurveImporter`는 `utf-8-sig`만, 구분자는 `ImportSpec.delimiter` 지정 |
| A2 | 헤더 패턴으로 열·단위 추천(Stroke, Load, mm, N, msec) | 없음 | 열 이름을 사용자가 정확히 지정 |
| A3 | 단위·부호 변환 | 부분 | `ImportSpec.sign_*`·`units.convert` 있음. `msec`·`sec` 별칭 없음 |
| A4 | 엄격 증가 마지막 지점(추천 끝점)·수동 끝점 | 없음 | `CurveSeries.__post_init__`가 역전 곡선을 `INVALID_INPUT`으로 거부 |
| A5 | 끝점 포함 시 50% 하중 강하 → `failure_observed` | 부분 | `_register_dataset`이 `detect_failure` 호출. 잘라 낼 수 없어 역전 곡선은 도달 불가 |
| A6 | LS-PrePost `endcurve` 토큰 필터 | 없음 | — |
| A7 | 원본·SHA-256 보존 | 있음 | `inputs/raw/in-<sha12>/<원본명>`, meta `raw` |
| A8 | 케이스 추가/복제/삭제, 등록 시 trim 끝점 기록 | 없음 | `ProjectService.save(manifest)` 전체 저장만 |
| B1 | PKG 1~10층 | 부분 | 층 수 하한(1)만 검사, 상한 없음, 편집 API 없음 |
| B2 | 층별 재료 모델(auto/MAT_001/MAT_024/+EROSION) | 부분 | `plastic_erosion@1`이 재료별 자동 결정(`sigma_y` 유무)만 |
| B3 | 치수·층 편집 API, 시험별 지그 치수 | 없음 | 지그는 플러그인 상수 `JIG_PROFILES`(span 10, R 1.0) 고정 |
| C1 | 3점 굽힘 `t_end = δ_end / v_punch` | 없음 | `load.end_time` 필수 수동 입력 |
| C2 | 소형 충격 `t_end = 시험 시간폭 + gap / v0` | 없음 | 같음 |
| C3 | 충격체 R·v0·m | 부분 | v0·m은 `load`, R은 지그 상수 |
| C4 | 충격체 재질(강체/Steel/Al/Urethane/사용자)·Hourglass | 없음 | `*MAT_RIGID`만 |
| C5 | `main.k`가 `model.k`+`material.k` include, 접촉·강체 경계 | 있음 | `lsdyna/deck.py`(실행 안 `models/m-*/model.k` 공유), golden `tests/fixtures/lsdyna/three_point_small.k` |
| D | `adaptive_lhs@1` | 없음 | `lhs_search@1`만(범위 고정, 축소 없음) |
| E1 | 병렬 Stage(`parallel`, Wave 동기 라운드) | 없음 | `pipeline._run_recipe`가 Stage를 하나씩 |
| E2 | `lock_confirmation: manual`, `awaiting_lock`, `confirm_lock` | 없음 | Lock은 게이트 통과 즉시 자동 |
| E3 | 한 프로젝트에 3점·4점·충격 케이스 | 있음 | `CaseSpec.test_id`, fixture 6케이스 |
| F1 | 프로젝트 템플릿 3종 | 없음 | `tests/fixtures/make_project.py`에만 같은 값 |
| F2 | 최근 프로젝트 10개 | 없음 | — |
| F3 | 실행 프로필 고급(ncpu·동시 작업 수·레시피 저장·adaptive) | 부분 | `ExecutionProfile.ncpu/max_parallel_jobs`, 프로젝트 `config/profiles/execution/` 덮어쓰기, `save_recipe` 있음. 편집 API·UI 없음 |
| G | GUI 6탭, `ui/stage_model.py`, `test_data_page.py`, `run_gui.bat` | 부분 | 5탭(환경/모델/피팅/자동/리포트). 3D·단면 뷰어·플로차트·오버레이·수렴 있음 |
| H1 | 단위계 표기 `ton-mm-s-N-MPa-mJ` | 부분 | 식별자 `REQUIRED_UNIT_SYSTEM = "ton-mm-s-N-MPa"`(저장 파일·Lock·카드에 기록), `ENERGY = "mJ"` 상수는 있음 |
| H2 | 폰트 폴백 Malgun Gothic, NanumGothic 경고 제거 | 부분 | Qt는 `theme._font_family` 폴백 있음. matplotlib `rcParams["font.family"]`에 `NanumGothic` 고정 → 없는 PC에서 findfont 경고 |
| H3 | 제출 시 동결 플랜을 워커가 그대로 읽음 | 부분 | `_snapshot.load_plan`이 스냅샷 project·recipe로 **재컴파일** 후 해시 비교. 제출 뒤 프로필 JSON(objective·gate·mesh)·플러그인 상수가 바뀌면 `HASH_MISMATCH` |
| I | MPP binout/d3plot 판독, R16 MPP 2코어 실행 | 제외/부분 | §6 참조 |

## 2. 작업 패키지

의존 순서: **그룹 0 → 그룹 1(P1·P2·P3 병렬) → 그룹 2(P4) → 그룹 3(P5 GUI)**. 파일 소유는 겹치지 않는다. 예외는 표에 순서를 적었다. 각 패키지 완료 기준: 자기 테스트 + `.venv\Scripts\python.exe -m pytest -q` 전체 통과(기존 402개 포함) + `tests/unit/test_layering.py`·`test_module_independence.py`.

| 패키지 | 그룹 | 소유 파일 |
| --- | --- | --- |
| P0 공용 DTO | 0 | `domain/geometry.py`, `domain/specimens.py`, `domain/tests.py`, `domain/optimization.py`, `domain/units.py`, `domain/materials.py`(Protocol만), `application/events.py`, `application/ports.py` |
| P1 데이터·프로젝트 | 1 | `application/curve_table.py`(신규), `application/project_service.py`, `application/project_templates.py`(신규), `infrastructure/files/user_settings.py`(신규), `resources/profiles/execution/local_dyna_mpp.json`(신규), `dyna/run_lsdyna_mpp.bat`(신규) |
| P2 모델·덱·재료 | 1 | `plugins/test_types/*.py`, `plugins/materials/plastic_erosion.py`, `infrastructure/solvers/lsdyna/{deck,output}.py`, `infrastructure/solvers/mock.py`, `infrastructure/reporting/mat_export.py`, `infrastructure/material_sources/local_library.py`, `application/virtual_test_service.py` |
| P3 적응 LHS | 1 | `plugins/optimizers/adaptive_lhs.py`(신규) |
| P4 계획·Wave·Lock·스냅샷 | 2 | `application/{recipe_compiler,pipeline,run_service,_snapshot,approval_service}.py`, `resources/schemas/recipe-v1.schema.json`, `infrastructure/files/recipe_io.py`, `infrastructure/storage/sqlite_runs.py`, `bootstrap.py`, `cli.py`, `tests/fixtures/make_project.py`(추가만) |
| P5 GUI | 3 | `ui/**`, `tools/capture_screenshots.py`, `run_gui.bat`(신규), `tests/ui/**`, `docs/HANDOVER.md`·`docs/decisions.md`(마지막에 한 번) |

새 테스트 파일은 그 패키지 소유다. P1·P2·P3은 P0의 시그니처만 쓰고 서로의 파일을 건드리지 않는다. P1이 필요한 `bootstrap.py` 연결(`App.user_settings`)과 P3 등록 한 줄은 P4가 한다.

### P0 — 공용 DTO (그룹 0, 단독)

새 필드는 모두 기본값을 가져 기존 `project.json`·레시피·테스트가 그대로 읽힌다(`_codec.decode`는 빠진 필드를 기본값으로 채운다).

```python
# domain/geometry.py
MaterialMode = Literal["auto", "elastic", "plastic", "plastic_erosion"]
MAX_LAYERS: int = 10
@dataclass(frozen=True, slots=True)
class Layer:                       # 기존 4필드 + 
    material_model: MaterialMode = "auto"
def validate_package(pkg: PackageSpec) -> tuple[Issue, ...]          # 지금 _validate의 패키지 부분 + 1 ≤ 층 수 ≤ 10, 모드 값
def material_modes(pkg: PackageSpec) -> tuple[tuple[str, MaterialMode], ...]
    # 재료 키 정렬, "auto"인 재료는 생략. 같은 재료 키의 층끼리 모드가 다르면 INVALID_INPUT(path "package.layers[i].material_model")

# domain/specimens.py
ImpactorMaterial = Literal["rigid", "steel", "aluminum", "urethane", "custom"]
@dataclass(frozen=True, slots=True)
class ImpactorSpec:
    material: ImpactorMaterial = "rigid"
    e_mpa: float | None = None       # custom 필수, 그 외 None이면 프리셋
    nu: float | None = None
    hourglass: bool | None = None    # None → urethane만 True
@dataclass(frozen=True, slots=True)
class CaseSpec:                    # 기존 필드 + 
    jig_overrides: tuple[tuple[str, float], ...] = ()   # 키 정렬
    impactor: ImpactorSpec | None = None                # impact.compact@1 전용

# domain/tests.py
JIG_OVERRIDABLE = ("jig_length_mm", "load_span_mm", "punch_radius_mm", "support_radius_mm", "support_span_mm")
IMPACTOR_PRESETS: Mapping[str, tuple[float, float]]   # material → (E MPa, ν): steel (2.1e5, 0.30), aluminum (7.0e4, 0.33), urethane (25.0, 0.49)
def apply_jig_overrides(jig: JigProfile, overrides: tuple[tuple[str, float], ...]) -> tuple[JigProfile, tuple[Issue, ...]]
    # 키 ∉ JIG_OVERRIDABLE 또는 값 ≤ 0/비유한 → Issue(path "jig_overrides.<key>"). profile_id·initial_gap_mm은 바꾸지 않는다
def auto_end_time_s(kind: str, x_first: float, x_last: float, velocity_mm_s: float, initial_gap_mm: float) -> float
    # three_point·four_point: x_last / v   (x = 변위 mm). compact_impact: (x_last − x_first) + gap / v  (x = 시간 s). 결과 ≤ 0 → INVALID_INPUT
@dataclass(frozen=True, slots=True)
class TestSetup:                   # 기존 필드 + 
    impactor: ImpactorSpec | None = None

# domain/optimization.py — SearchSpace + 
    hard_lower: tuple[float, ...] = ()     # 비면 lower와 같음(재료 ParameterSpec 범위; 확장 상한)
    hard_upper: tuple[float, ...] = ()

# domain/materials.py — MaterialModel.resolve 시그니처 확장(기본값으로 호환)
    def resolve(self, values: ParameterSet, modes: tuple[tuple[str, str], ...] = ()) -> MaterialState: ...

# domain/units.py
UNIT_SYSTEM_LABEL: Final[str] = "ton-mm-s-N-MPa-mJ"   # 표시 전용. REQUIRED_UNIT_SYSTEM 식별자는 그대로

# application/events.py
RunStatus.AWAITING_LOCK = "awaiting_lock"            # TERMINAL 아님
MessageCode.LOCK_AWAITING = "LOCK_AWAITING"; MessageCode.LOCK_CONFIRMED = "LOCK_CONFIRMED"

# application/ports.py
StageSpec  + parallel: bool = False; lock_confirmation: Literal["auto", "manual"] = "auto"
class UserSettings(Protocol):
    def recent_projects(self) -> tuple[str, ...]: ...
    def add_recent_project(self, path: str) -> tuple[str, ...]: ...   # 맨 앞, 중복 제거(정규화 경로 대소문자 무시), 최대 10
    def get(self, key: str, default: object = None) -> object: ...
    def set(self, key: str, value: object) -> None: ...
```

필수 테스트 `tests/unit/test_stage7_dto.py`: 옛 `project.json`(새 필드 없음) decode 성공·값 기본; `validate_package` 0층·11층 오류, 10층 통과; `material_modes` 같은 재료 다른 모드 오류; `apply_jig_overrides` 허용 키 반영·금지 키(`initial_gap_mm`) 오류; `auto_end_time_s(three_point, 0, 0.3173, 100, 0.01) == 3.173e-3`, 충격 `(0, 2e-3, 1000, 0.01) == 2.01e-3`; `AWAITING_LOCK ∉ TERMINAL`. 완료 명령: `.venv\Scripts\python.exe -m pytest tests/unit/test_stage7_dto.py tests/unit -q`.

### P1 — 시험 데이터·프로젝트 편집·템플릿·설정 (그룹 1)

**`application/curve_table.py`** (순수 함수, 바이트 입력, 디스크 IO 없음)

> 2026-12-31부터 아래 규칙 1·3·4·6은 `data-table-reading.md`가 대신한다(인코딩·구분자·단위 줄, x가 커지는 구간, `monotonic_end_index` 없음).

```python
@dataclass(frozen=True, eq=False, slots=True)
class TableSniff:
    encoding: Literal["utf-8", "cp949"]; delimiter: Literal[",", "\t", "whitespace"]
    header: tuple[str, ...]; data: np.ndarray            # (n, k) float, 읽기 전용
    skipped_lines: int; stopped_at_endcurve: bool
@dataclass(frozen=True, slots=True)
class TableMapping:
    x_column: str; y_column: str; x_kind: Literal["displacement", "time"]
    x_unit: str; y_unit: str; sign_x: float = 1.0; sign_y: float = 1.0
@dataclass(frozen=True, slots=True)
class TrimInfo:
    n_raw: int; recommended_end_index: int; end_index: int      # 0 기준, 포함
    failure_index: int | None; failure_observed: bool | None
@dataclass(frozen=True, eq=False, slots=True)
class TablePreview:
    sniff: TableSniff; mapping: TableMapping | None
    x: np.ndarray; y: np.ndarray                          # 변환 후 전체(역전 구간 포함)
    trim: TrimInfo | None; issues: tuple[Issue, ...]
def decode_bytes(data: bytes) -> tuple[str, str]                  # (text, "utf-8"|"cp949")
def sniff_table(data: bytes) -> TableSniff
def recommend_mapping(sniff: TableSniff, prefer_x: Literal["displacement", "time"] = "displacement") -> TableMapping | None
def convert_columns(sniff: TableSniff, mapping: TableMapping) -> tuple[np.ndarray, np.ndarray]
def monotonic_end_index(x: np.ndarray) -> int                     # x[0..k] 엄격 증가인 최대 k
def build_curve(data: bytes, mapping: TableMapping, end_index: int | None, source_sha256: str, label: str) -> tuple[CurveSeries, TrimInfo]
def preview(data: bytes, mapping: TableMapping | None = None, prefer_x: str = "displacement") -> TablePreview
```

규칙
1. 인코딩: `utf-8-sig` 엄격 디코드, 실패하면 `cp949`. 둘 다 실패 → `INVALID_INPUT`.
2. 줄 필터: 빈 줄, `$`·`#`·`*`로 시작하는 줄은 건너뛴다. 첫 토큰이 대소문자 무시 `endcurve`인 줄에서 판독을 멈춘다(첫 곡선만, `stopped_at_endcurve=True`).
3. 구분자: 숫자 행에서 열 수가 2 이상으로 가장 일정한 것을 `,` → `\t` → 공백 순으로 고른다. 헤더는 첫 숫자 행 바로 앞의 비숫자 행(토큰 수가 같을 때). 없으면 `col1..colk`.
4. 추천: 헤더 소문자 정규식. 변위 `stroke|disp|deflection|extension|position|변위`, 시간 `time|시간`, 하중 `load|force|하중|힘`. 단위는 괄호·대괄호 안 또는 토큰: `mm, um, µm, m, s, sec→s, ms, msec→ms, N, kN`. 없으면 변위 mm, 하중 N, 시간 s. `prefer_x`의 x 열이 없으면 다른 종류로 대체한다. y 중앙값 < 0이면 `sign_y=-1`, x 마지막 < 첫 값이면 `sign_x=-1`. 하중 열이 없으면 None.
5. 변환은 `units.convert`로 고정 단위계(mm·s·N)로 바꾼 뒤 부호를 곱한다. 이 모듈 밖에서는 다른 단위가 없다.
6. `recommended_end_index = monotonic_end_index(x)`. `end_index` None이면 추천값, `end_index > 추천` 또는 `< 2` → `INVALID_INPUT`. 곡선은 `x[:end+1]`. 실패 판정은 `detect_failure(trimmed, FailureRule())`를 그대로 쓴다.
7. `CurveSeries.history`에 `import:<path>#<sha12>`, `decode:<encoding>/<delimiter>`, 열·단위·부호, `trim:0..<end>/<n_raw>`를 남긴다.

**`ProjectService` 추가 메서드** (모두 매니페스트를 다시 읽고 원자 저장 후 새 매니페스트를 돌려준다)

```python
def add_case(self, case: CaseSpec) -> ProjectManifest          # ID 형식·중복 → INVALID_INPUT; specimen 없으면 첫 패키지로 Specimen 추가(패키지 없음 → NOT_FOUND)
def copy_case(self, source_id: str, new_id: str) -> ProjectManifest   # 모든 필드 복사(dataset_id 공유: 데이터셋은 내용 주소)
def delete_case(self, case_id: str) -> ProjectManifest        # 데이터셋 파일은 지우지 않음
def update_case(self, case: CaseSpec) -> ProjectManifest
def preview_table(self, source: Path, mapping: TableMapping | None = None, case_id: str | None = None) -> TablePreview   # 쓰기 없음. case가 impact면 prefer_x="time"
def import_table(self, sources: Sequence[Path], mapping: TableMapping, case_id: str, end_indices: Sequence[int | None] = (),
                 band: BandSpec = BandSpec(), update_end_time: bool = True) -> ObservationSet
def apply_auto_end_time(self, case_id: str) -> float          # 관측 target의 첫·끝 x, load["velocity"], 지그 gap(0.01) → load["end_time"] 기록
def update_package(self, package: PackageSpec) -> ProjectManifest      # validate_package + material_modes 오류면 INVALID_INPUT(issues)
def set_jig_overrides(self, case_ids: Sequence[str], overrides: Mapping[str, float]) -> ProjectManifest
def set_impactor(self, case_ids: Sequence[str], impactor: ImpactorSpec | None) -> ProjectManifest   # impact가 아닌 케이스 → INVALID_INPUT
def set_baseline(self, values: Mapping[str, float]) -> ProjectManifest       # 병합
def set_search_bounds(self, bounds: Sequence[tuple[str, float, float]]) -> ProjectManifest
def execution_overrides(self, profile_id: str) -> Mapping[str, object]
def save_execution_overrides(self, profile_id: str, *, ncpu: int | None = None, max_parallel_jobs: int | None = None) -> ArtifactRef
    # config/profiles/execution/<id>.json 병합 저장. 값 < 1 → INVALID_INPUT. solver_command 키는 쓰지 않음. 머신 limits 상한은 카탈로그가 적용
```

- `import_table`은 원본 바이트를 지금처럼 `inputs/raw/in-<sha12>/`에 보존하고 `curve_table.build_curve`로 곡선을 만든 뒤 `_register_dataset`에 넘긴다. meta에 `"import": {"encoding", "delimiter", "mapping", "trim": [TrimInfo…]}`를 더한다(dataset_id 해시에 포함). `end_indices`가 비면 전부 추천 끝점. `update_end_time`이면 끝에 `apply_auto_end_time`.
- 기존 `import_dataset`·`CsvCurveImporter`·`ImportSpec`은 그대로 둔다(CLI 호환).

**`application/project_templates.py`**

```python
TEMPLATE_IDS = ("standard_2stage", "bending_3point", "compact_impact")
@dataclass(frozen=True, slots=True)
class ProjectTemplate:
    template_id: str; title: str; description: str; package: PackageSpec
    specimens: tuple[Specimen, ...]; cases: tuple[CaseSpec, ...]
    baseline: ParameterSet; search_bounds: tuple[tuple[str, float, float], ...]; recipe_yaml: str
def list_templates() -> tuple[ProjectTemplate, ...]
def create_project(service: ProjectService, template_id: str, project_id: str, name: str,
                   profile: str = "local_dyna") -> ProjectManifest   # init_project → save → save_recipe("recipes/<template_id>.yaml")
```
값은 지금 fixture와 같다(`pkg_a` 14×2 mm, die 0.2/emc 0.3, `jig.3pt.std@1`/`jig.impact.std@1`, BASELINE·SEARCH_BOUNDS). `standard_2stage` = fixture 레시피(검증 제외), `bending_3point` = `static_fit` 1단계, `compact_impact` = 충격 케이스 1단계(`emc.static_e` 탐색, Lock 없음). 레시피 `execution_profile`은 `profile` 인자. 데이터셋은 없다.

**`infrastructure/files/user_settings.py`**: `class JsonUserSettings(path: Path)`(UserSettings 구현), `def default_settings_path() -> Path` = 환경변수 `AP_PKG_MATFIT_SETTINGS` → `%APPDATA%\ap_pkg_matfit\settings.json` → `~/.ap_pkg_matfit/settings.json`. 임시 파일 + `os.replace`. 깨진 JSON은 `settings.json.bad`로 옮기고 빈 설정으로 시작.

**F 프로필 템플릿**: `resources/profiles/execution/local_dyna_mpp.json` = `local_dyna`와 같고 `solver_mode: "mpp"`, `ncpu: 2`, `solver_command: []`(머신 프로필이 채움). `dyna/run_lsdyna_mpp.bat`는 `mpiexec -np %NCPU% "%LSDYNA_MPP%" i=%1 memory=%2` 자리표시 예시(실행 검증 없음, 주석에 머신 프로필 연결법).

필수 테스트
- `tests/unit/test_curve_table.py`: CP949 헤더 `변위(mm),하중(N)` 판독; 탭·공백·쉼표 각각; 헤더 `Stroke(mm)`·`Load(kN)`·`Time(msec)` 추천과 kN→N·msec→s 변환; 음수 하중 → `sign_y=-1`; `endcurve` 뒤 무시·`$` 주석 무시; 0 기준 827점 합성 곡선(824에서 피크 13.35 N, 825에서 4.34 N, 826부터 x 역전) → `recommended_end_index == 825`, `failure_observed is True`, `end_index=824` → `failure_observed`가 True 아님; `end_index > 추천` 오류.
- `tests/integration/test_project_editing.py`: add/copy/delete/update 왕복과 오류 코드; `import_table` 뒤 원본 바이트·SHA 보존, meta `import.trim`, `load.end_time == x_end/v`; `update_package` 11층 오류; `set_jig_overrides` 뒤 `RunService.submit(model_only)` 성공; `save_execution_overrides` 뒤 카탈로그 값 반영과 머신 한도 적용.
- `tests/integration/test_project_templates.py`: 세 템플릿 생성 → `project.json`·레시피 존재, 레시피가 스키마 판독 통과.
- `tests/unit/test_user_settings.py`: 11개 추가 → 10개·최근 순·중복 제거, 깨진 파일 복구.

완료 명령: `.venv\Scripts\python.exe -m pytest tests/unit/test_curve_table.py tests/unit/test_user_settings.py tests/integration/test_project_editing.py tests/integration/test_project_templates.py -q` + 전체.

### P2 — 지그 치수·충격체·재료 모드·덱 (그룹 1)

1. **시험 플러그인 3종**: `validate`가 `apply_jig_overrides`의 Issue를 더하고 `setup`은 덮어쓴 지그를 `TestSetup.jig`에 넣는다. 4점은 덮어쓴 뒤 `load_span < support_span` 재검사. `impactor`는 `impact.compact@1`만 허용(다른 시험 → `INVALID_INPUT` path `impactor`). `custom`은 `e_mpa > 0`, `0 ≤ nu < 0.5` 필수. `setup`이 `TestSetup.impactor`를 채운다(None → None).
2. **`PlasticErosion.resolve(values, modes=())`**: `auto` = 지금 규칙. `elastic` = 필드 `ro, pr, e`만(→ `*MAT_001`). `plastic` = `sigma_y` 없으면 `INVALID_INPUT`(`<mat>.sigma_y`), 침식 필드 제거. `plastic_erosion` = `sigma_y` 필수, 침식 필드 유지. 알 수 없는 모드 → `INVALID_INPUT`. `MaterialState.parameters`는 입력 그대로(Lock 해시 불변). 인코더(`material_cards.py`)는 바꾸지 않는다: 필드로 키워드가 정해진다.
3. **덱(`deck.py`)**: `impactor`가 None 또는 `rigid`면 지금 출력과 **바이트 동일**(golden 유지). 그 밖에는 임팩터 파트를 `*MAT_ELASTIC`(MID 1001+, `ro = m / 임팩터 체적`, E·ν는 프리셋 또는 사용자값)으로, 초기속도는 `*INITIAL_VELOCITY_GENERATION`(파트 기준, `vz = −v0`), 변위 채널은 임팩터 상단 중심 절점의 `*DATABASE_HISTORY_NODE` + `*DATABASE_NODOUT`(`ChannelMap("impactor_displacement", "nodout", nid, "z", -1.0)`). `hourglass`가 참(None이면 urethane)이면 `*HOURGLASS`(hgid 1, ihq 6, qm 0.1)를 넣고 임팩터 PART의 `hgid=1`. 80자·탭 검사 유지. `deck_meta.json`에 `impactor` 기록.
4. **`output.py`**: `nodout` 판독 추가. 형식은 rcforc·rbdout처럼 합성 fixture 기준(`tests/fixtures/lsdyna/nodout`), 실파일 미검증이라고 모듈 문서에 적는다.
5. **Mock**: 충격 응답에 비강체 임팩터면 직렬 스프링 `k_i = E_imp · R`(N/mm)를 더한다(시험용 대리식). 강체·None은 지금 값 그대로. 재료 필드 처리는 resolve 결과를 그대로 쓰므로 모드가 자동 반영된다.
6. **모드 전파**: `VirtualTestService`는 `material_modes(package)`를 `resolve`에 넘긴다. `LsDynaMatExporter`·`LocalMaterialLibrary.register_approved`는 `ApprovedMaterialSet.material_modes`(P4가 추가, 없으면 `()`)를 넘긴다. 덱과 발행 카드가 같은 모드를 쓴다.

필수 테스트
- `tests/unit/test_material_modes.py`: 같은 값에서 auto/elastic/plastic/plastic_erosion 각각의 인코딩 키워드(`*MAT_ELASTIC_TITLE`, `*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE`, `*MAT_ADD_EROSION` 유무); plastic에서 sigma_y 누락 오류; 1층·10층 패키지 메쉬 검사 통과와 덱 생성.
- `tests/unit/test_jig_overrides.py`: span·R 덮어쓰기가 `Geometry.jigs`·`FlexureGeometry.span_mm`에 반영; 금지 키·4점 load_span ≥ span 오류; 비충격 시험의 impactor 오류.
- `tests/unit/test_lsdyna_deck_impactor.py`: rigid/None → 기존 golden 그대로; urethane → `*HOURGLASS`·PART hgid·`*INITIAL_VELOCITY_GENERATION`·nodout 채널; steel → hourglass 없음; 질량 = ro×체적(상대오차 1e-9); 모든 줄 ≤ 80자.
- 기존 `test_lsdyna_deck.py`, `test_material_cards.py`, `test_plastic_erosion.py`, `test_mock_solver.py` 무수정 통과.

완료 명령: `.venv\Scripts\python.exe -m pytest tests/unit/test_material_modes.py tests/unit/test_jig_overrides.py tests/unit/test_lsdyna_deck_impactor.py tests/unit/test_lsdyna_deck.py -q` + 전체.

### P3 — `plugins/optimizers/adaptive_lhs.py` (그룹 1)

```python
OPTIMIZER_REF = "adaptive_lhs@1"
EDGE_FRACTION = 0.1; MAX_EXPANSIONS = 2; ZOOM_FACTOR = 0.5; LOG_RATIO_MIN = 10.0
def split_budget(budget: int) -> tuple[int, ...]    # n1 = ceil(b/2), n2 = ceil((b−n1)/2), n3 = 나머지, 0 제외. 12→(6,3,3), 30→(15,8,7), 3→(2,1), 1→(1,)
class AdaptiveLhs:          # Optimizer: ask/tell/snapshot
class AdaptiveLhsFactory:   # optimizer_ref, create(space, seed, budget, stage_id), restore(state)
```

규칙
1. 좌표 변환: 차원별로 `lower > 0`이고 `upper/lower ≥ 10`이면 log10 공간, 아니면 선형. 표본·경계 판정·확장·축소는 모두 이 공간에서 한다.
2. 라운드 r의 표본: `np.random.default_rng([seed, r])`로 현재 상자에서 `n_r`개 LHS(`lhs_search`와 같은 층화 방식, 코드는 복사·import 금지). 후보 ID는 라운드를 넘어 `c0001`부터 연속, `Candidate.index`도 전역.
3. `ask(limit)`은 현재 라운드에서 아직 안 낸 것 중 `min(limit, 남은 수)`개. 라운드를 다 냈고 tell이 남았으면 `[]`(파이프라인은 항상 tell 뒤 ask하므로 생기지 않는다). 예산을 다 쓰면 `[]`.
4. tell 검증은 `lhs_search`와 같다(미제안·중복 tell → `INVALID_INPUT`). 손실은 `status == "evaluated"`인 것만 기록.
5. 라운드의 마지막 후보가 tell되면(마지막 라운드 제외) 적응: 지금까지 전체 최선 후보(손실 최소, 동률은 index 작은 것). 없으면 상자 유지. 최선점의 정규화 좌표 u가 어떤 차원에서 `u ≤ 0.1` 또는 `u ≥ 0.9`이고 확장 사용 횟수 < 2면 그 차원들만 그 방향으로 상자 폭의 절반만큼 이동(폭 유지)하고, `hard_lower/hard_upper`(비면 원래 경계)로 자른 뒤 확장 횟수 +1. 아니면 모든 차원을 최선점 중심, 폭 × 0.5로 축소하고 현재 상자 안으로 밀어 넣는다.
6. `snapshot.payload_json`(정렬 키): `space`, `budget`, `stage_id`, `rounds`, `round_index`, `box_lower/upper`(원 단위), `expansions_used`, `next_index`, `told: [[cid, loss|null], …]`, `history: [{round, action: "expand"|"zoom"|"keep", box_lower, box_upper}]`, `samples_hash`(현재 라운드 표본). `restore`는 표본을 다시 만들어 해시가 다르면 `HASH_MISMATCH`, ref가 다르면 `INVALID_INPUT`.

필수 테스트 `tests/unit/test_adaptive_lhs.py`: `split_budget` 표; 같은 seed 두 번 → 후보·스냅샷 바이트 동일; 모든 라운드 후보가 그때 상자 안·hard 경계 안; 최선이 상한 가장자리인 가짜 손실 → 다음 상자 상한 증가, 세 번째 가장자리에서도 확장은 최대 2회; 중앙 최선 → 폭 절반; 임의 지점(라운드 중간·경계)에서 snapshot→restore→이어 ask 결과가 끊기지 않은 실행과 같음; log 공간 차원(1e2~1e5) 표본 분포가 log 균등; 미제안 tell 오류. 완료 명령: `.venv\Scripts\python.exe -m pytest tests/unit/test_adaptive_lhs.py tests/unit/test_lhs_search.py tests/unit/test_module_independence.py -q`.

### P4 — 계획 표·Wave·Lock 확정·동결 플랜 (그룹 2, P0~P3 뒤)

**스키마·판독**: stage에 선택 필드 `parallel: boolean`, `lock_confirmation: enum [auto, manual]`. `recipe_io`가 `StageSpec`에 채운다(없으면 False/"auto"). `schema_version`은 1 그대로.

**컴파일러**

```python
def stage_waves(stages: Sequence[StageSpec]) -> tuple[int, ...]   # 순수: 첫 Stage 0, parallel이면 앞과 같은 Wave, 아니면 +1
StagePlan  + wave: int = 0; lock_confirmation: Literal["auto", "manual"] = "auto"
RunPlan    + material_modes: tuple[tuple[str, str], ...] = ()
```
- `StagePlan.wave = stage_waves(...)[i]`, 검증 행은 마지막 Wave + 1, model_only 행은 index와 같게.
- 오류(`INVALID_INPUT`): 첫 Stage가 `parallel`; 같은 Wave 안 Stage끼리 `lock_from` 참조; 같은 Wave 안 `material_keys` 겹침; `manual`인데 `outputs.lock` 없음.
- `material_modes(package)` 오류를 Issue로 모은다. 모드 검사: `plastic`·`plastic_erosion` 재료는 baseline에 `<mat>.sigma_y` 필수, `plastic_erosion`은 baseline에 침식 키 하나 이상, `elastic` 재료의 키는 어떤 Stage의 `material_keys`에도 올 수 없음.
- `SearchSpace.hard_lower/upper` = 재료 `ParameterSpec.lower/upper`. baseline `resolve`와 Lock 검증에 `material_modes` 전달.

**파이프라인** — Stage 직렬·병렬은 같은 Wave 실행기 하나로 돈다(§4).

```python
@dataclass(frozen=True, slots=True)
class StageCursor:
    stage_id: str; batch: tuple[Candidate, ...]; optimizer_state: OptimizerState | None
    budget_used: int; evaluations: tuple[CandidateEvaluation, ...]; done: bool
RunCheckpoint  + cursors: tuple[StageCursor, ...] = ()     # 그 Wave의 모든 fit Stage(1개 Wave도 1행)
RunCheckpoint.phase  Literal에 "awaiting_lock" 추가
```
1. `plan.stages`를 `wave`로 묶어 오름차순 실행. 라운드: 끝나지 않은 Stage마다 index 순으로 `ask(min(batch_size, 남은 예산))` → 모두 비면 종료 → `proposed` 체크포인트 → 요청을 Stage 순으로 이어 붙여 `EvaluationRunner.run` 한 번(풀 크기 `profile.max_parallel_jobs`) → Stage별 `tell` → `told` 체크포인트. 예산을 다 쓴 Stage는 그 라운드 끝에 index 순으로 `_finish_fit`(게이트·Lock·`stage_done`).
2. 기존 최상위 필드(`stage_index`, `batch`, `optimizer_state`, `budget_used`, `evaluations`)는 Wave의 첫 미완료 Stage 커서 값으로 채운다. 1-Stage Wave에서 후보·잡 ID·결과 파일은 지금과 바이트 동일. `cursors`가 빈 옛 체크포인트는 최상위 필드로 커서 1개를 만든다.
3. 이벤트: `STAGE_STARTED.detail = "<test_id> wave=<n>"`, 병렬 Wave의 `ctx.planned` = Wave 예산 합. 잡·후보 이벤트의 `stage_id`는 각 Stage.
4. Lock 확정: Wave가 끝나고 `stop`으로 막히지 않았으며 다음 Wave가 있고, 그 Wave에 `manual` + Lock을 쓴 Stage가 있으면 `awaiting_lock` 체크포인트 → `commit(status=AWAITING_LOCK, events=LOCK_AWAITING detail=lock_id)` → `execute`가 `AWAITING_LOCK`을 돌려준다(after_run 없음). 재개 때 `awaiting_lock` 체크포인트면 그 Wave의 manual Stage마다 `runs/<id>/locks/<stage_id>.confirmed.json`(Lock sha 일치)이 있어야 다음 Wave로 간다. 없으면 다시 `AWAITING_LOCK`.
5. `_requests`·`_run_models`의 `resolve`에 `plan.material_modes`.

**RunService·저장소·승인**

```python
def confirm_lock(self, run_id: RunId, stage_id: str, reviewer: str, note: str = "") -> RunSummary
    # 상태 ≠ AWAITING_LOCK → INVALID_STATE. stage가 대기 Wave의 manual Stage가 아니면 INVALID_INPUT.
    # 확인 파일 {stage_id, lock_id, sha256, reviewer, note, time_utc} 기록(결과 해시에 넣지 않음).
    # 그 Wave의 manual Stage가 모두 확인되면 store.requeue + LOCK_CONFIRMED 이벤트
@dataclass(frozen=True, slots=True)
class StageRow:
    stage_id: str; index: int; wave: int; kind: str; test_id: str; lock_confirmation: str; max_evaluations: int
def stage_table(self, run_id: RunId) -> tuple[StageRow, ...]        # 동결 플랜에서 읽기(UI 플로차트용)
```
- `resume`은 `AWAITING_LOCK`이면 `INVALID_STATE`(확정으로만 진행). `cancel`은 즉시 `CANCELLED`(sqlite `request_cancel`이 QUEUED처럼 처리).
- `SqliteRunStore.commit`이 `AWAITING_LOCK`·종료 상태를 받으면 owner·lease를 비운다. `claim_next`는 `AWAITING_LOCK`을 집지 않는다.
- `ApprovedMaterialSet` + `material_modes: tuple[tuple[str, str], ...] = ()`(동결 플랜에서 복사).
- CLI: `matfit run confirm-lock RUN_ID --stage ID --reviewer NAME [--note T]`. `run status` 종료 코드 8(비종료)에 `awaiting_lock` 포함.
- `bootstrap.py`: `AdaptiveLhsFactory` 등록, `App.user_settings: UserSettings | None = None`(`JsonUserSettings(default_settings_path())`).

**동결 플랜(H3)**: `_snapshot.load_plan`은 재컴파일하지 않는다. `snapshot/plan.json`의 `plan` 객체를 읽어 `content_hash(원본 dict) == plan_hash`를 확인(다르면 `HASH_MISMATCH`)하고 `decode(RunPlan, …)`한다. 원본 dict로 해시를 재므로 이번 변경 전에 제출된 실행도 재개된다. `run_service.model_preview`도 같은 경로.

필수 테스트
- `tests/unit/test_recipe_waves.py`: `stage_waves` 표([F,T,F,T]→0,0,1,1); 각 오류 4종; 옛 레시피 YAML(새 필드 없음) 판독·컴파일 결과의 wave = index; 모드 검사 3종.
- `tests/integration/test_parallel_stage.py`: `make_project`에 두 fit Stage가 같은 Wave(서로 다른 키, Lock 없음) → 성공, 각 Stage의 `stage_result.json`이 같은 Stage를 단독 직렬로 돌린 결과와 바이트 동일; 한 라운드의 잡이 두 Stage에 걸쳐 동시에 제출됨(`max_parallel_jobs=4` 프로필, Mock 제출 기록 순서); 라운드 중간 장애 후 재개 결과 동일.
- `tests/integration/test_lock_confirmation.py`: Stage 1 `manual` → `awaiting_lock`, 워커가 더 집지 않음, `locked_material.json` 존재; `confirm_lock` 뒤 `run_once`로 끝까지 → `auto` 실행과 결과 파일 바이트 동일; 잘못된 stage·상태 오류; 대기 중 cancel → `cancelled`; `resume` 거부.
- `tests/integration/test_snapshot_plan.py`: 제출 뒤 `config/profiles/objectives/<id>.json`·패키지 치수를 바꿔도 워커가 제출 때 플랜으로 성공(`HASH_MISMATCH` 없음); `plan.json` 변조 → `HASH_MISMATCH`.
- 기존 `test_run_two_stage`, `test_determinism`, `test_resume`, `test_crash_points`, `test_gate_block`, `test_cli*` 무수정 통과. `make_project.recipe_text`는 `parallel_impact: bool = False`, `lock_confirmation: str = "auto"`, `optimizer: str = "lhs_search@1"` 키워드만 추가(기본 출력 문자열 불변).

완료 명령: `.venv\Scripts\python.exe -m pytest tests/unit/test_recipe_waves.py tests/integration/test_parallel_stage.py tests/integration/test_lock_confirmation.py tests/integration/test_snapshot_plan.py tests/integration -q` + 전체.

### P5 — GUI 6탭 (그룹 3, 마지막)

UI는 `application`·`App` 속성(포트 타입)만 호출하고 파일을 직접 쓰지 않는다(`test_module_independence` 규칙 유지). `ui/theme.py`·`widgets.py`·`mesh_view.py`·`run_data.py`를 재사용한다.

| 탭(`MainWindow.tab_keys`) | 위젯 | 호출 |
| --- | --- | --- |
| `env` "1. 환경" | 프로필 선택(기본 `local_dyna`, `local_dyna_mpp` 포함), 최근 프로젝트(10), 새 프로젝트(위치·ID·이름, 예시는 선택), **고급** 서브탭: ncpu·최대 동시 작업 수·adaptive 체크·레시피 저장 | `check_environment`, `user_settings`, `ProjectService.init_project`(예시를 고르면 `project_templates.create_project`), `save_execution_overrides`, `save_recipe` |
| `model` "2. PKG·지그 모델" | 기존 `ModelPage` 확장: 길이·폭, 층 표(1~10행: 이름·두께·재료 키·모드 콤보 4종), 시험 종류별 지그(span·R·load span·충격 R·질량·속도·임팩터 재질), **[치수 적용·모델 생성]**, 3D·단면 뷰어 | `update_package`, `set_jig_overrides`, `set_impactor`, `update_case`(load), `RunService.submit(model_only)` |
| `data` "3. 시험 케이스·데이터" (`pages/test_data_page.py`) | 케이스 목록 추가·복제·삭제, CSV 등록, 인코딩/구분자 표시, 열·단위·부호 매핑, 추천 끝점, 끝점 스핀박스, 미리보기(유효 구간 실선·잘린 구간 점선, 실패점 표시) | `preview_table`, `import_table`, `add_case`/`copy_case`/`delete_case` |
| `stage` "4. 절차(Stage)" (`pages/stage_page.py`) | Stage 편집기(행: ID·시험·케이스·피팅 키·평가 횟수·게이트·직렬/병렬·lock 확정 auto/manual), Wave 미리보기, 기존 `FitPage`를 "단독 Stage 실행" 영역으로 포함 | `ui/stage_model.py` → `save_recipe` → `validate_recipe`, `recipe_compiler.stage_waves` |
| `monitor` "5. 실행·모니터" (`pages/monitor_page.py`) | 기존 `AutoPage`(제출) + `RunPanel`(플로차트·오버레이·수렴), 같은 Wave를 세로로 나란히 그리는 플로차트, **[결과 확정 → 다음 Stage]**(상태 `awaiting_lock`일 때만 활성, 대기 Stage마다) | `stage_table`, `confirm_lock` |
| `report` "6. 결과·리포트" | 기존 `ReportPage` | 변경 없음 |

- `MainWindow.pages`는 위 6키 + `"fit"`, `"auto"`(stage·monitor 탭에 들어간 기존 페이지)를 둔다. 기존 UI 테스트는 `test_window_pages_and_switching` 하나만 6탭 기준으로 고친다(`win.tabs.count() == 6`, `tab_keys` 순회). 나머지는 무수정 통과.
- **`ui/stage_model.py`**(Qt import 금지): `StageRow`(UI 편집용 값), `StageModel.from_recipe(dict)`, `to_recipe() -> dict`, `add/remove/move(i, ±1)`, `set_parallel(i, bool)`(첫 행 금지), `waves()`(= `stage_waves`), `issues()`(빈 ID·중복·키 겹침의 즉시 표시용, 최종 판정은 `validate_recipe`), `set_optimizer(ref)`(adaptive 체크).
- `ui/theme.py`: matplotlib `font.family`는 `font_manager`에 실제로 있는 이름만(`Malgun Gothic` → `맑은 고딕` → `DejaVu Sans`)으로 만든다. `NanumGothic` 제거. 헤더에 단위 표기 `UNIT_SYSTEM_LABEL`.
- `run_gui.bat`: `"%~dp0.venv\Scripts\python.exe" -m ap_pkg_matfit.ui %*`. `tools/capture_screenshots.py`는 6탭 화면으로 갱신.

필수 테스트
- `tests/ui/test_stage_model.py`: 레시피 dict 왕복 동일; 병렬 설정 → `waves()`; 첫 행 병렬 거부; `set_optimizer`.
- `tests/ui/test_six_tabs.py`: 6탭 제목·순서; data 탭에서 CP949 CSV 미리보기 → 추천 끝점이 스핀박스 값, 실선·점선 라인 2개; 끝점 등록 후 케이스 `dataset_id` 설정; model 탭 층 수 1로 바꿔 [치수 적용·모델 생성] → 모델 생성 성공; stage 탭에서 병렬 지정 저장 → 검증 통과; monitor 탭: manual 레시피 실행 → 버튼 활성 → 클릭 → 실행 완료; env 탭 최근 프로젝트 목록(`AP_PKG_MATFIT_SETTINGS`를 tmp로).
- `tests/ui/test_graphics.py`, `test_view_models.py`, 기존 smoke(위 1건 제외) 무수정 통과. matplotlib findfont 경고가 테스트 중 나오지 않음(`recwarn`).

완료 명령: `.venv\Scripts\python.exe -m pytest tests/ui -q` + 전체 + `tools\capture_screenshots.py` 수동 실행.

## 3. 기존 계약과 달라지는 점·호환

| 항목 | 변경 | 호환 규칙 |
| --- | --- | --- |
| 레시피 v1 스키마 | stage 선택 필드 `parallel`, `lock_confirmation` | `schema_version: 1` 유지. 기존 YAML은 그대로 판독되고 직렬·auto로 동작 |
| `CaseSpec`, `Layer`, `TestSetup`, `SearchSpace`, `StageSpec`, `StagePlan`, `RunPlan`, `RunCheckpoint`, `ApprovedMaterialSet` | 기본값 있는 필드 추가 | 옛 JSON은 기본값으로 decode. 새 필드가 해시 입력에 들어가므로 **이전 버전과 plan_hash·dataset_id·job 지문은 달라진다**(같은 버전 안 결정성은 유지). 옛 실행 재개는 동결 플랜 원본 dict 해시로 통과 |
| `MaterialModel.resolve` | `modes` 인자 추가(기본 `()`) | 기존 호출은 auto와 같다 |
| `RunStatus` | `awaiting_lock` 추가(비종료) | UI·CLI 상태 표시에 라벨 추가. 기존 상태 흐름 불변 |
| `load_plan` | 재컴파일 → 동결 플랜 decode | 플랜 해시 불일치는 스냅샷 변조일 때만 |
| `TestDefinition`의 지그 | 프로필 상수 + 케이스 덮어쓰기 | 덮어쓰기 없으면 지그·덱·golden 동일. 표준 굽힘 gap 0.01 mm 강제 유지(덮어쓰기 불가) |
| 덱 | 비강체 임팩터만 새 키워드 | 강체·None은 `model.k` 바이트 동일 |
| 단위계 | 표시 `ton-mm-s-N-MPa-mJ` | 저장 식별자 `ton-mm-s-N-MPa` 유지(프로젝트·Lock·카드·메쉬 프로필 호환). 별칭 입력은 받지 않음 |
| UI | 5탭 → 6탭 | `pages["model"/"fit"/"auto"/"report"/"env"]` 유지. 탭 수 테스트 1건만 갱신 |
| 테스트 | 402개 전부 | 위 UI 1건 외 수정 금지. 새 테스트는 별도 파일 |

## 4. 공용 모듈·계획 표 원칙

1. **직렬·병렬 차이는 표로 둔다**: `StagePlan.wave`가 유일한 표현이다. 파이프라인은 "Wave 하나를 라운드 동기로 돈다"는 경로 하나만 갖고, 직렬은 Stage 1개짜리 Wave다. `if parallel:` 같은 분기를 두지 않는다. UI의 Wave 미리보기와 컴파일러는 같은 `stage_waves`를 쓴다.
2. **평가 실행기는 하나**: 병렬 Wave도 라운드의 모든 요청을 `EvaluationRunner.run` 한 번에 넣는다. 동시성 상한·라이선스 대기·재시도·재사용·취소는 지금 실행기가 그대로 맡는다. S9·model_only·검증도 같은 실행기를 쓴다(README §6.1 그대로).
3. **Lock 확정 방식도 표 값**: `StagePlan.lock_confirmation`. manual은 "Wave 경계에서 멈춤 + 확인 파일"만 더한다. Lock 생성(`make_lock`)·검증(`verify_lock`)·병합은 auto와 같은 코드다.
4. **재료 모드는 패키지 값**: `Layer.material_model` → `material_modes(package)` → `RunPlan.material_modes` → `resolve(values, modes)` 한 경로. 덱·Mock·발행 카드·라이브러리는 같은 resolve 결과를 인코딩한다.
5. **입력 경계 한 곳**: 단위·부호·인코딩·끝점은 `curve_table`(새 경로)과 `CsvCurveImporter`(기존 경로)에서만 바꾼다. 그 뒤 DTO는 고정 단위계만 가진다.
6. **해석 시간은 데이터에서 한 번 계산해 케이스에 기록**: `auto_end_time_s` 결과를 `CaseSpec.load["end_time"]`에 쓴다. 플러그인·덱은 지금처럼 `end_time`만 읽어 숨은 계산이 없다.

### 4.1 모드별 계획 표(README §6.2 보충)

| 모드 | `StagePlan.kind` | `wave` | `lock_confirmation` | 비고 |
| --- | --- | --- | --- | --- |
| 직렬 Stage 1 → 2 | `fit`, `fit`+`lock_source` | 0, 1 | auto | 지금과 같음 |
| 병렬(독립 동시) | `fit` ×N | 같은 값 | auto | 키 겹침·같은 Wave 내 Lock 참조 금지 |
| 수동 확정 | `fit` | Wave 경계 | manual | `awaiting_lock` → `confirm_lock` → 재큐 |
| 검증 | `validate` | 마지막+1 | — | 변경 없음 |
| model_only | `model` | index | — | 변경 없음 |

## 5. 결정성·장애 점검표(P4·P3 검토용)

- 병렬 Wave의 후보 제안·tell·체크포인트 순서는 Stage index 순이다. 잡 완료 순서가 달라도 결과 파일이 같아야 한다.
- 체크포인트 `proposed`(전 Stage 배치 기록) 뒤 장애 → 같은 배치 재사용. `told` 뒤 장애 → 중복 tell 없음(`test_crash_points` 규칙을 Wave에 그대로).
- 적응 LHS의 상자 이동은 tell 안에서만 일어나므로 스냅샷 하나로 복원된다.
- `awaiting_lock` 동안 lease가 없어 다른 워커가 빼앗지 않는다. 확정은 세대 번호를 올린다.

## 6. 이번 범위에서 제외(I)와 남는 일

| 항목 | 사유 | 남는 일 |
| --- | --- | --- |
| MPP `binout`·`d3plot` 판독(`lsdyna/binout.py`) | 이 PC에 실제 R16 MPP 출력 파일이 없어 형식·채널을 검증할 수 없음 | 사내에서 굽힘 1건·충격 1건 실해석 → binout(rcforc·rbdout·nodout 블록) 판독기 + 실파일 fixture. 현재 ASCII 판독(`output.py`)은 합성 fixture 기준 그대로 |
| R16 MPP 2코어 실제 실행 | 솔버·Intel MPI·라이선스 없음 | P1의 `local_dyna_mpp.json`·`dyna/run_lsdyna_mpp.bat`를 머신 프로필(`solver_command: ["cmd", "/c", "<저장소>\\dyna\\run_lsdyna_mpp.bat", "{input}", "{memory}"]`, `ncpu: 2`)로 연결하고 환경 탭에서 점검. 고아 MPI 프로세스 Job Object(HANDOVER §3.5)는 별도 |
| nodout 실파일 형식 | 위와 같음 | P2 판독기를 실파일로 맞춤 |
| 우레탄 E·ν 프리셋, Hourglass 값 | 사내 확정값 없음 | `IMPACTOR_PRESETS`·`*HOURGLASS` 값을 검증 담당 확정 후 교체 |
