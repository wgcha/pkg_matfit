# 단계 5 — 물성 라이브러리·MatNexus 포트·설계안 비교(S9) 계약

시나리오 S9. MatNexus는 **로컬 등록 우선**(설계서 §11-5): 사용자가 내려받은 `card.k` + `meta.json`을 `library/materials/`로 임포트한다. API 클라이언트는 포트만 두고 구현하지 않는다. 설계안 비교는 단계 3의 `ModelBuilder`·`EvaluationRunner`와 단계 1의 지표 계산을 그대로 쓴다(README §6).

## 1. 파일별 공개 타입·함수

### `application/ports.py` 추가
```python
@dataclass(frozen=True, slots=True)
class MaterialCardRecord:
    card_id: str                                   # "mc-" + card.k sha256[:12]
    name: str; model_ref: str                      # "plastic_erosion@1"
    source: Literal["stage_result","local","matnexus"]
    source_ref: str                                # run_id/decision_id, 원본 파일명, 또는 "<mat_id>@<version>"
    unit_system: str                               # == REQUIRED_UNIT_SYSTEM
    materials: tuple[tuple[str, int], ...]         # 재료 키 → 카드 MID
    parameters: ParameterSet | None                # 판독 불가 카드는 None
    card: ArtifactRef                              # library/materials/<card_id>/card.k
    validation_history: tuple[str, ...] = ()
@dataclass(frozen=True, slots=True)
class CardMeta: name: str; model_ref: str; materials: tuple[tuple[str, int], ...]
                unit_system: str; source: Literal["local","matnexus"] = "local"
                source_ref: str = ""; notes: str = ""
@dataclass(frozen=True, slots=True)
class MaterialQuery: model_ref: str | None = None; source: str | None = None; text: str = ""
class MaterialLibrary(Protocol):
    def list(self, filter: MaterialQuery) -> Sequence[MaterialCardRecord]: ...
    def get(self, card_id: str) -> MaterialCardRecord: ...
    def import_card(self, source: ArtifactRef, meta: CardMeta) -> MaterialCardRecord: ...
    def import_folder(self, folder: str) -> MaterialCardRecord: ...       # card.k + meta.json 한 쌍
    def register_approved(self, run_id: RunId) -> MaterialCardRecord: ...
class MatNexusClient(Protocol):
    def fetch_card(self, mat_id: str, version: str) -> MaterialCardRecord: ...
```

### `infrastructure/material_sources/local_library.py` — `LocalMaterialLibrary(MaterialLibrary)`
- 저장: `library/materials/<card_id>/card.k`(바이트 그대로), `meta.json`(`MaterialCardRecord` JSON). 둘 다 원자적 쓰기.
- `import_card`: `meta.unit_system ≠ REQUIRED_UNIT_SYSTEM` → `INVALID_INPUT`; 모델 미등록 `NOT_FOUND`; 텍스트를 단계 4 `decode_cards` → `decoded_to_parameters`(meta의 `materials` MID 매핑)로 판독, 실패 또는 모델 외 키워드면 `parameters=None`과 `validation_history=("decode_failed: …",)`로 등록(실행 시 해당 설계안만 실패). 같은 `card_id`가 이미 있으면 기존 레코드 반환(멱등).
- `import_folder`: `folder/card.k`와 `folder/meta.json`(키: `name, model_ref, materials{key: mid}, unit_system, source, source_ref, notes`) 읽어 `import_card`. MatNexus에서 내려받은 폴더도 이 경로(`source="matnexus"`).
- `register_approved`: `runs/<run_id>/publish/approved_material.json` + `publish/material.k` → `source="stage_result"`, `source_ref="<run_id>/<decision_id>"`, `parameters` = 승인 파라미터. 승인 기록 없음 → `APPROVAL_DENIED`.
- `list`: 모든 `meta.json`을 읽어 필터(모델·출처·이름/ID 부분 일치), `card_id` 정렬.

### `infrastructure/material_sources/matnexus.py` — `OfflineMatNexusClient(MatNexusClient)`
`fetch_card(mat_id, version)`: `library/matnexus_cache/<mat_id>@<version>/`(`card.k` + `meta.json`)만 본다. 있으면 `LocalMaterialLibrary.import_folder`로 라이브러리에 등록하고 레코드 반환, 없으면 `MatfitError(OFFLINE_CACHE_MISS)`. 네트워크 호출 없음.

### `application/virtual_test_service.py`
```python
@dataclass(frozen=True, slots=True)
class DesignVariant: variant_id: str; card_ids: tuple[str, ...]; label: str = ""
@dataclass(frozen=True, slots=True)
class DesignStudySpec:
    study_id: str; test_id: str; case_ids: tuple[str, ...]; package_id: str; mesh_id: str
    variants: tuple[DesignVariant, ...]                 # 1개 이상, variant_id 유일
    metrics: tuple[str, ...]                            # 단계 1 지표 이름
    objective_id: str | None = None                     # 기준 관측이 있는 케이스에 evaluate
    profile_id: str | None = None
@dataclass(frozen=True, slots=True)
class VariantCaseResult: case_id: str; status: Literal["ok","failed","not_evaluated"]
    error_code: str | None; summary: MetricSummary | None; impact: ImpactFeatures | None
    values: tuple[tuple[str, float | None], ...]        # metrics 순서
    evaluation: Evaluation | None; curve: ArtifactRef | None
@dataclass(frozen=True, slots=True)
class VariantResult: variant_id: str; status: Literal["ok","partial","failed"]
    error_codes: tuple[str, ...]; card_ids: tuple[str, ...]; cases: tuple[VariantCaseResult, ...]
@dataclass(frozen=True, slots=True)
class DesignStudyResult: study_id: str; spec_hash: str; variants: tuple[VariantResult, ...]
                         artifacts: tuple[ArtifactRef, ...]
class VirtualTestService:
    def __init__(self, registry: Registry, project: ProjectManifest, library: MaterialLibrary,
                 catalog: ProfileCatalog, files: ProjectFiles, renderer: "ReportRenderer",
                 clock: Clock, sleep: Callable[[float], None])
    def run_comparison(self, design_study: DesignStudySpec, profile: ExecutionProfile) -> DesignStudyResult
```
동작(README §6.2 `compare` 행):
1. 검증(`INVALID_INPUT`, 스터디 전체 차단): ID 형식, 케이스 존재·`test_id` 일치, 패키지·메쉬 프로필 존재, 지표 이름 유효, `variant_id` 중복, 솔버 조합. `design_studies/<study_id>/study_spec.json` 기록(`spec_hash = content_hash(spec)`).
2. 케이스별 `ModelBuilder.build`(모델은 설계안 간 공유). 메쉬 실패는 스터디 전체 `MESH_INVALID`.
3. 설계안별 파라미터: 프로젝트 `baseline` ← 각 카드 `parameters`(카드 순서대로, 뒤가 우선). 카드 없음·`parameters=None`·모델 불일치·단위계 불일치·`resolve` 실패 → **그 설계안만** `failed`(해당 오류 코드), 나머지 진행.
4. `EvaluationRunner(ledger=None).run(...)`: `job_id = <study_id>.<variant_id>.<case_id>`, workspace `design_studies/<study_id>/results/<variant_id>/<case_id>/`. 잡 실패(`NUMERICAL_FAILURE` 등)는 그 케이스 `failed`, 설계안은 일부 실패 시 `partial`, 전부 실패 시 `failed`. 예외가 다른 설계안으로 번지지 않는다.
5. 곡선별 `metric_summary`(F–δ) / `impact_features`(F–t) → `values`. `objective_id`와 해당 케이스 `ObservationSet`이 있으면 `evaluate`.
6. 산출: `results/<variant_id>/<case_id>/curve.csv`, `design_studies/<study_id>/{comparison_report.html, metrics_summary.csv, curves_overlay.csv, manifest.json}`. 렌더는 단계 4 `ReportRenderer`에 추가한 `render_study(result: DesignStudyResult, curves: Mapping[tuple[str, str], CurveSeries], target: WorkspaceRef) -> Sequence[ArtifactRef]`(같은 SVG 오버레이 코드, 실패 설계안은 오류 코드 행으로 표시).
- `metrics_summary.csv` 열: `variant_id,case_id,metric,value,unit,status,error_code`.
- `curves_overlay.csv` 열(긴 형식): `variant_id,case_id,curve,x,y,x_unit,y_unit`.
- 실행은 호출 프로세스에서 동기로 진행한다(UI는 백그라운드 스레드에서 호출). 결과 재사용 없음(v1).

### `bootstrap.py` 갱신
`App.library = LocalMaterialLibrary(...)`, `App.matnexus = OfflineMatNexusClient(...)`, `App.virtual_test_service = VirtualTestService(...)`.

## 2. 공유 DTO
정의: `MaterialCardRecord`, `CardMeta`, `MaterialQuery`, `MaterialLibrary`, `MatNexusClient`, `DesignVariant`, `DesignStudySpec`, `VariantCaseResult`, `VariantResult`, `DesignStudyResult`. 사용: 단계 1(`ParameterSet`, `MetricSummary`, `ImpactFeatures`, `Evaluation`), 단계 3(`ModelBuilder`, `EvaluationRunner`, `EvalRequest`, `ExecutionProfile`, `ProjectFiles`, `ProfileCatalog`), 단계 4(`decode_cards`, `decoded_to_parameters`, `ReportRenderer`, `ApprovedMaterialSet`).

## 3. 필수 테스트

| 파일 | 확인 항목 |
| --- | --- |
| `tests/unit/test_local_library.py` | `import_card` → 폴더·`meta.json`·`card_id` 규칙; 같은 카드 재임포트 멱등; `import_folder`(card.k+meta.json); 단위계 불일치 거부; 판독 불가 카드 `parameters=None`; `list` 필터; `register_approved` 승인 없으면 `APPROVAL_DENIED` |
| `tests/unit/test_matnexus_offline.py` | 캐시 있음 → 라이브러리 등록(`source="matnexus"`); 캐시 없음 → `OFFLINE_CACHE_MISS`; 네트워크 모듈(`urllib`, `http`, `socket`) 미사용 |
| `tests/integration/test_design_study.py` | Mock: 카드 3개(E 다름) 비교 → 강성 순서가 E 순서와 일치; `comparison_report.html`(SVG 포함, 외부 참조 없음)·`metrics_summary.csv`·`curves_overlay.csv` 열·행 수; `fail_jobs`로 한 설계안 `NUMERICAL_FAILURE` → 그 설계안만 `failed`, 나머지 `ok`; 판독 불가 카드 설계안 격리; Stage 2 승인 물성 `register_approved` 후 설계안으로 사용 |
| `tests/unit/test_module_independence.py` | (단계 3 파일에 항목 추가) `virtual_test_service` ↛ `pipeline` |

## 4. 완료 기준
```
.venv\Scripts\python.exe -m pytest tests/unit/test_local_library.py tests/unit/test_matnexus_offline.py tests/integration/test_design_study.py
.venv\Scripts\python.exe -m pytest tests/unit tests/integration
```

## 5. 개정 (단계 5 구현)

- `VirtualTestService.__init__`의 `project`는 `ProjectManifest` 또는 `Callable[[], ProjectManifest]`도 받는다. `bootstrap`은 `ProjectService.load`를 넘겨 `run_comparison` 호출 시점의 매니페스트를 쓴다(`build_app` 뒤 케이스·데이터셋 변경 반영).
- 설계안 단위 실패 코드: 카드 없음(라이브러리 미등록) `NOT_FOUND`, `parameters=None` `CARD_INVALID`, 빈 `card_ids`·카드 간 모델 불일치·`check_combination` 불일치·단위계 불일치·**카드 재료가 패키지 층 재료에 없음(호환 불가)** `INVALID_INPUT`, `resolve` 실패는 그 코드. 이 경우 잡을 제출하지 않는다(선택 차단). 예외는 그 설계안만 `failed(INTERNAL)`.
- `not_evaluated` 케이스(OUTPUT_MISSING·SOLVER_TIMEOUT)는 설계안 상태 계산에서 실패로 센다(`partial`/`failed`).
- 지표: 결과의 첫 F–δ 곡선 → `metric_summary`(목적함수가 있으면 그 `failure_rule`·`stiffness_fraction`, 없으면 기본), 첫 F–t 곡선 → `impact_features`. 중첩 곡선은 시험 프로필 곡선(`force_displacement`|`force_time`) 하나. `curve.csv` 열 `curve,x,y,x_unit,y_unit`(결과의 모든 곡선).
- `study_spec.json` = `{"spec", "spec_hash", "execution_profile"}`. `manifest.json` = `{study_id, spec_hash, created_utc, profile_id, solver_ref, variants[{variant_id,status,error_codes,card_ids}], files}`. `DesignStudyResult.artifacts` 마지막이 `manifest.json`.
- `spec.profile_id`가 있으면 인자 프로필 ID와 같아야 한다(아니면 `INVALID_INPUT`).
- 라이브러리 카드 판독: 키워드 별칭 `*MAT_024[_TITLE]`·`*MAT_PIECEWISE_LINEAR_PLASTICITY[_TITLE]`·`*MAT_001[_TITLE]`·`*MAT_ELASTIC[_TITLE]`·`*MAT_ADD_EROSION`, 구조 키워드 `*KEYWORD`·`*END`만 허용(그 밖은 `decode_failed`). MID 대조: 카드 MID ⊆ `meta.materials`, 모든 meta 재료에 본체(024/001) 키워드 1개. 판독 기록 `validation_history`: `source_sha256:<원본>`, `decoded: …` 또는 `decode_failed: …`, 단독 `resolve` 실패는 `resolve_warning: …`(기준값과 병합해 쓰는 부분 카드 허용).
- `import_card(source)`: `source.path`는 프로젝트 상대 또는 절대 경로(내려받은 위치), `source.sha256`이 비어 있지 않으면 대조(`HASH_MISMATCH`). `source_ref` 기본값 = 원본 파일명. `import_folder`의 meta.json 추가 키는 무시.
- `register_approved`: 최신 결정이 `approved`이고 `approved_material.json`의 `decision_id`·`result_hash`가 최신 결정·현재 `frozen_result.json`과 같을 때만(아니면 `APPROVAL_DENIED`). 카드 바이트는 현재 발행 매니페스트가 같은 결정으로 기록한 `publish/material.k`, 없으면 같은 `Mat024ErosionEncoder`로 재생성(재료 → MID 1..n, 이름순). `materials`는 카드 제목(재료 이름)에서 읽는다.
- `OfflineMatNexusClient.fetch_card`: `mat_id`·`version`은 `^[A-Za-z0-9_.-]{1,64}$`(`..` 금지) 아니면 `INVALID_INPUT`. 캐시 meta.json의 `source`·`source_ref`는 `matnexus`·`<mat_id>@<version>`으로 덮는다.
- `ReportRenderer.render_study`가 `comparison_report.html`·`metrics_summary.csv`·`curves_overlay.csv` 셋을 쓴다. SVG는 리포트와 같은 `_plot_svg`(설계안별 색 클래스 `v0..v7`).
- (단계 5 검증 후속) `import_card`·`import_folder`의 상대 경로는 프로젝트 안만 허용: `..`·드라이브 상대(`C:x`)·빈 경로는 `INVALID_INPUT`. 절대 경로(내려받은 위치)는 그대로 읽어 `library/materials/<card_id>/card.k`로 바이트 복사한다.
- (단계 5 검증 후속) 설계안 하나에서 예외로 `failed`가 되면 그 설계안의 앞선 케이스 곡선도 `curves_overlay.csv`·리포트 중첩에서 뺀다(설계안이 끝까지 성공했을 때만 반영).
- (단계 4 §6 보강) 무효 승인 물성 이동: 보존본(`reviews/<decision_id>.approved_material.superseded.json`)을 쓰고 해시를 확인한 뒤에만 원본을 지운다(중단 시 둘 다 남고 재발행이 같은 바이트로 이어서 처리). 같은 이름의 보존본이 다른 바이트면 덮어쓰지 않고 `<decision_id>.<sha256 앞 12자>.approved_material.superseded.json`에 둔다. 파일 이름으로 쓸 수 없는 `decision_id`는 `unknown`. 매니페스트 이력은 직전 이력과 바이트가 같으면 새로 만들지 않는다(재실행 멱등).
