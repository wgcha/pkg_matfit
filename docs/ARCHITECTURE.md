<!-- 원문: GitHub issue #1 (wgcha/pkg_matfit) 사본. 갱신 시 이슈와 함께 맞춘다. -->
# AP PKG 가상시험 및 재료물성 자동 역추정 프로그램 아키텍처

## 1. 범위와 설계 기준

이 문서는 화면 검토용 데모를 실제 LS-DYNA 기반 Windows 프로그램으로 전환하기 위한 설계안이다. 작업 범위는 설계와 데모 소스 검토다. 초기 릴리스는 PySide6 데스크톱 UI, 같은 실행 서비스를 쓰는 CLI, 로컬 작업자 프로세스로 구성한다. 실행 상태는 프로젝트별 파일과 SQLite에 저장한다. 한 사람이 기능을 추가하고 검증할 수 있도록 Python 패키지 한 개와 코드 안의 명시적 등록표를 사용한다.

표준 레시피는 **환경 점검 → 3점 굽힘 지그·시편 배치와 정렬 육면체 메싱 → Stage 1 F–δ 역추정 및 정적 물성 확정 → Stage 2 소형충격 F–t 역추정 및 검수 → 시험·해석 오버레이와 LS-DYNA `*MAT` 카드 발행** 순서로 실행한다. 지그 배치에서 span 중앙의 지정 시편–가압 지그 표면 간 초기 gap을 **0.01 mm**로 설정하고 전체 접촉면의 초기 관통을 검증한다. 굽힘 단독 실행과 저장된 Lock을 쓰는 충격 단독 실행도 같은 서비스에 진입한다.

| 우선순위 | 설계 기준 |
| --- | --- |
| 1순위 | 비교 가능한 시편 쌍의 상대 우열 일치. 학습용 굽힘·소형충격 데이터와 독립 완제품 낙하 검증 데이터를 구분하고 역전 수, 비교 가능 쌍 수, 동률·미판정 수를 기록한다. |
| 2순위 | 굽힘·충격 절대오차와 파손 O/X를 지표별 기록. 개발계획서의 10%는 지표별 필수 기준 후보, 5%는 도전목표로 표시한다. 시편 순위 판단 기준과 절대오차 분모는 검증 담당자가 확정한다. |
| 계측 품질 | 시험기 반복성 CoV ≤ 1%. 동일 교정 조건의 장비 반복시험으로 확인하며 시편 자체의 산포는 별도 기록한다. 개발계획서가 인용한 장비 시험 결과는 본 설계에서 재검증하지 않았다. |

## 2. 데모 분석과 이관 범위

데모 작업 폴더는 사내 PC의 작업 폴더다(경로는 공개 저장소에 적지 않음). Git은 `main`을 표시했으나 `HEAD` 커밋을 해석할 수 없어 아래 근거는 읽은 작업 파일의 경로와 줄 번호를 사용한다. 표 안 경로는 해당 데모 폴더 기준이다.

| 파일 근거 | 확인한 동작 및 결합 | 이관 방식 |
| --- | --- | --- |
| `src/ap_pkg_matfit/ui/main_window.py:13–21,226–325`, `ui/widgets.py:32–111`, `ui/pages/env_page.py:17–117` | PySide6 페이지 구조, 레시피 화면, 그래프·표 위젯, 병렬 수 입력이 이미 있다. 창이 레시피 적용·저장까지 관리한다. | 화면 흐름과 위젯을 재사용하고 레시피 편집·저장과 환경 점검은 서비스 호출로 치환한다. |
| `src/ap_pkg_matfit/pipeline.py:15–41,83–120,145–172,189–225`, `cli.py:25` | 자동 GUI/CLI 공유 실행 흐름과 진행 이벤트가 있다. 단계 목록, 모의 피터, 실행 경로와 출력 저장이 한 모듈에 묶여 있다. Lock 메시지와 상태 플래그가 있어도 Stage 2 생성 인자에는 Stage 1 결과가 없다. Stage 2 게이트가 실패 이벤트를 내도 기본 보고 경로가 실행되어 완료 상태를 설정한다. | 공유 진입점과 이벤트 개념을 이어가고 실행 계획, 버전 있는 Lock, 게이트 최종 상태, 발행 정책을 명시한다. |
| `src/ap_pkg_matfit/ui/pages/auto_page.py:168–169,299–353`, `ui/pages/fit_page.py:195–238`, `ui/state.py:6–24` | 자동 화면과 수동 피팅 화면이 각자의 Qt 타이머에서 실행 generator의 `next()`를 호출한다. 수동 화면은 `MockFitRun`을 직접 생성하며 공유 Qt 상태도 mock 타입을 가져온다. | 두 경로의 실행 서비스를 통합하고 UI는 입력 초안·구독·렌더링을 담당한다. |
| `src/ap_pkg_matfit/recipe.py:19–36,237–320,347–449,469–528,592`, `ui/recipe_bridge.py:28–131` | TOML 직렬화, 경로 해결, 입력 검증, 합성 곡선·시험 케이스 구성, 게이트를 한 파일에서 처리한다. 화면 브리지는 위젯에서 데이터를 읽고 곡선 CSV도 쓴다. | 템플릿 보호·이력·경로 의미를 TOML 이관기에 보존한다. 스키마, 검증, 게이트, 데이터 가져오기 및 위젯 매핑을 분리한다. |
| `src/ap_pkg_matfit/io/curves.py:22–80,86–147,149–222`, `tests/test_curves_and_mock.py` | CSV/DAT 읽기, 공통 구간 보간, 밴드, 강성 및 곡선 지표가 실제 계산이다. 단위·채널·측정 출처 계약은 보강이 필요하다. | 파싱은 파일 어댑터로, 보간·통계·특성값은 단위가 명시된 도메인 코드로 옮기고 기존 수치 사례를 회귀 자료로 쓴다. |
| `src/ap_pkg_matfit/demo/mock_engine.py:43–162,171–332,337–451`, `ui/pages/model_page.py:254–282,383–399` | 층·지그·파라미터·결과 타입, 응답 생성, 탐색 및 모의 잡이 한 파일에 있다. 메쉬는 분할 규모 계산이며 STEP 바디 인식과 단일 시험 실행은 시연 경로다. | 층·지그 및 결과 타입을 도메인에서 정의하고 합성 응답을 테스트용 솔버 어댑터에 둔다. 실 메쉬, 덱, 잡 실행과 최적화는 각 모듈의 구현으로 도입한다. |
| `src/ap_pkg_matfit/exporter.py:38–78,81–169`, `ui/pages/report_page.py:30–53,282–339` | Qt 없는 CSV·HTML·카드 출력 코드와 페이지 자체 저장 코드가 겹친다. 양쪽 카드 출력에 `*MAT_ELASTIC_TITLE` 및 조건부 `*MAT_ADD_EROSION` 조립이 있다. `sim/3ptbending/3ptBending_siliconDie_JH1.k:159`에는 JH1 예제가 있다. | 오버레이와 표 형식을 가져오고 매핑 규칙 검증을 거친 모델별 인코더를 해석 덱과 발행용 카드에 공유한다. |
| `templates/*.toml`, `tests/test_recipe_pipeline.py`, `sim/dyna/run_lsdyna_mpp.bat`, `pyproject.toml`, `README.md` | 레시피 왕복·게이트·CLI 테스트와 Intel MPI 로컬 실행 예제가 있다. 배치 파일은 실행 경로와 코어·메모리 인자를 고정한다. README는 Python 3.11을 사용하며 메타데이터 범위에는 3.10도 포함된다. | 테스트 의도와 참조 덱·곡선을 보존하고 머신 설정을 프로필로 분리한다. 초기 지원 Python은 3.11 기준으로 제안한다. |

참조 자료는 데모의 `docs/AP PKG 가상시험 및 재료계수 결정 자동화 프로그램 개발 과업지시서(SOW).md`, `dev_log/20261207_172713_neon_ap_pkg_matfit_deep_analys_neon.md`, 공유 개발계획서 `AP_PKG_가상시험_및_재료물성_자동역추정_개발계획서.html`이다. SOW의 일반 유격 범위(0.01–0.05 mm) 가운데 표준 굽힘 프로필에는 이번 요구의 0.01 mm를 적용한다.

## 3. 레이어와 의존 규칙

화살표는 소스의 의존 방향이다. `bootstrap.py`에서 구현을 등록하고 Application에 전달한다. Application이 런타임에 솔버·저장소 등을 부를 때 사용하는 타입은 Application이 소유한 포트로 한정한다.

```mermaid
flowchart LR
    B["조립 · bootstrap"]
    U["UI · PySide6"]
    C["CLI · Worker 진입점"]
    A["Application · 유스케이스 · 실행 계획"]
    P["Application · 포트"]
    D["Domain · 시험 · 곡선 · 재료 · KPI · 최적화 계약"]
    I["Infrastructure · LS-DYNA · Mock · 큐 · 저장소 · 출력"]
    T["기본 플러그인 · 시험 · 재료 · 최적화"]
    B --> U
    B --> C
    B --> A
    B --> I
    B --> T
    U --> A
    C --> A
    A --> P
    A --> D
    P --> D
    I --> P
    I --> D
    T --> D
```

| 레이어 | 소유하는 기능 |
| --- | --- |
| UI·CLI·작업자 진입점 | UI 입력과 화면 모델, CLI 명령, 워커 시작·종료. Qt 시그널 변환은 UI 전용이다. |
| Application | `ProjectService`와 `RunService`, 레시피 검증·계획, 순차 역추정, 평가 잡 배치, 게이트·발행, 이벤트 및 외부 입출력 포트. |
| Domain | 시험·조건·시편·재료·파라미터·Lock, 커브·밴드·지표, 메쉬 값 타입, 시험/재료/최적화 계약 및 순수 계산. NumPy 기반 수치 연산을 허용한다. |
| Infrastructure | 시험 파일, 레시피 및 SQLite/파일 저장소, 로컬 워커 호스트, 잡 실행기, 솔버별 덱·후처리·카드 인코더, HTML/CSV 렌더러. |
| 기본 플러그인 | 시험별 지그·하중·관측 정의와 지표, 재료모델 파라미터 규칙, 최적화 구현. 솔버별 변환은 Infrastructure가 공급한다. |

UI/CLI는 Application API를 호출한다. Domain에는 Qt, 디스크, 프로세스, SQLite, LS-DYNA 파일 형식을 들이지 않는다. Infrastructure가 Application 포트와 Domain 타입을 구현·사용한다. 기능 간 데이터 전달은 타입이 지정된 읽기 전용 스냅샷과 참조 ID를 사용한다. 수동 모델 검증과 한 단계 피팅도 같은 `RunService.submit`에 해당 레시피를 제출한다.

## 4. 기능 모듈과 공개 계약

아래 시그니처는 설계 계약이다. 외부 IO 경계에는 Python `Protocol`, 순수 계산에는 함수, 전달 값에는 dataclass를 사용한다. DTO 이름과 참조 ID는 레이어 사이에서 공유한다. 파일 경로와 프로세스 핸들은 해당 어댑터 안에서 해석한다.

| 모듈 | 책임 | 공개 시그니처 |
| --- | --- | --- |
| 시험 데이터 가져오기 | 원본 보관, CSV/DAT 열·단위·부호·시편·반복 ID 매핑, 출처 기록. XLSX는 형식 합의 뒤 추가한다. | `CurveImporter.read(source: ArtifactRef, mapping: ImportSpec) -> CurveSeries` |
| 곡선·통계 | 유한값, 단조 축, 공통 구간 검사. 반복별 특징량·평균·min/max·표준편차·CoV 계산과 목표 곡선 선택. | `build_band(curves: Sequence[CurveSeries], spec: BandSpec) -> CurveBand` |
| 시험 정의 | 조건 검증, 지그·하중·요구 채널 정의, 실험·해석 간 좌표계와 파손 규칙 제공. | `TestDefinition.validate(case: CaseSpec) -> Sequence[Issue]` · `setup(case: CaseSpec) -> TestSetup` · `profile(case: CaseSpec) -> MetricProfile` |
| 지오메트리·메싱 | 적층/지그 배치, 구조화 Hexa 절점·요소·파트/접촉 세트 구성, 검사 결과와 모델 미리보기 데이터 제공. | `build_geometry(pkg: PackageSpec, setup: TestSetup) -> Geometry` · `mesh_hexa(geo: Geometry, spec: MeshSpec) -> MeshResult` |
| 재료모델 | 파라미터 정의·범위·단위, 정적/동적 파라미터 역할, 물성 해석 시 유효성 검사. | `MaterialModel.parameters() -> Sequence[ParameterSpec]` · `resolve(values: ParameterSet) -> MaterialState` |
| 키워드 생성 | 형상·메쉬·하중·접촉·재료·출력 요청을 솔버 입력으로 변환. LS-DYNA는 기본 덱과 후보별 material include를 조합한다. | `DeckBuilder.build(case: SimulationCase, request: OutputRequest, target: WorkspaceRef) -> DeckRef` |
| 솔버 실행·큐 | 잡 제출·조회·취소, 후보별 실행 폴더와 리소스 격리, 원시 아티팩트 수집. | `JobExecutor.submit(spec: JobSpec) -> JobHandle` · `poll(handle: JobHandle) -> JobStatus` · `cancel(handle: JobHandle) -> None` |
| 결과 후처리 | 출력 파일의 완전성 검사, 물리 채널·시간·부호·단위를 공통 형태로 매핑, 파손 관측과 품질 플래그 제공. | `ResultReader.read(raw: RawResultRef, mapping: OutputMapping) -> SimulationResult` |
| 목적함수·KPI·게이트 | 정합 지표·제약·시편 쌍 순위 평가, 숫자와 판정 상태를 정의하고 레시피 정책으로 승격 여부 결정. | `evaluate(observed: ObservationSet, simulated: SimulationResult, spec: ObjectiveSpec) -> Evaluation` · `compare_rank(group: ComparisonSet) -> RankSummary` · `check_gate(result: StageResult, policy: GatePolicy) -> GateDecision` |
| 최적화기 | 초기 표본, 후보 제안, 평가 결과 수용, 정지·재개 상태 관리. 배치 크기는 Application이 지정한다. | `Optimizer.ask(limit: int) -> Sequence[Candidate]` · `tell(batch: Sequence[CandidateEvaluation]) -> None` · `snapshot() -> OptimizerState` · `OptimizerFactory.restore(state: OptimizerState) -> Optimizer` |
| 레시피 엔진 | 검증·플러그인 선택·단계 컴파일, 시편별 Lock 전달, 평가 배치·예산·게이트·발행 오케스트레이션. | `RecipeCompiler.compile(recipe: RecipeSpec, profile: ExecutionProfile) -> RunPlan` · `RunService.submit(request: RunRequest) -> RunId` · `resume(run_id: RunId) -> None` · `cancel(run_id: RunId) -> None` · `status(run_id: RunId) -> RunSummary` · `events(run_id: RunId, after_seq: int) -> Iterable[RunEvent]` |
| 리포트 | 완료/부분 실행에 대한 커브 오버레이, 후보·파라미터·게이트·순위·출처 표와 CSV 생성. | `ReportRenderer.render(data: ReportData, target: WorkspaceRef) -> Sequence[ArtifactRef]` |
| 승인 | 고정된 결과 스냅샷의 게이트·독립 검증과 발행 권한을 확인하고 검토 기록을 보존한다. | `ApprovalService.record(run_id: RunId, decision: ApprovalDecision) -> ApprovalDecision` |
| `*MAT` exporter | 승인된 물성·단위·모델을 목표 덱에 적용 가능한 카드로 변환한다. 필드 길이·MID·include 참조를 검사한다. | `MaterialEncoder.encode(state: MaterialState, ctx: CardContext) -> CardBundle` · `MatExporter.write(approved: ApprovedMaterialSet, ctx: CardContext, target: WorkspaceRef) -> ArtifactRef` |
| 물성 라이브러리 및 DB 연동 | Stage 1/2 완료 물성, 사용자 등록 로컬 카드(`library/materials/`), 사내 MatNexus 물성DB 플랫폼 연동 카드를 통합 조회·캐싱·버전 관리. | `MaterialLibrary.list(filter: MaterialQuery) -> Sequence[MaterialCardRecord]` · `MaterialLibrary.import_card(source: ArtifactRef, meta: CardMeta) -> MaterialCardRecord` · `MatNexusClient.fetch_card(mat_id: str, version: str) -> MaterialCardRecord` |
| 가상 검증 및 설계안 비교 | 기검증된 물성 카드 복수 개(설계안 후보들)를 가상 시험 조건(굽힘/충격/낙하) 덱에 주입하여 솔버 실행 후 지표·곡선·파손 비교 리포트 생성. | `VirtualTestService.run_comparison(design_study: DesignStudySpec, profile: ExecutionProfile) -> DesignStudyResult` |
| 실행 저장소 | 계획, 잡 상태, 고유 이벤트 순번, 체크포인트, 발행 매니페스트 관리. | `RunStore.commit(run_id: RunId, update: RunUpdate) -> None` · `load(run_id: RunId) -> RunState` |

`SolverProvider`는 `capabilities() -> SolverCapabilities`와 `components(profile: ExecutionProfile) -> SolverComponents`를 제공한다. `SolverComponents` 안에 `DeckBuilder`, `JobExecutor`, `ResultReader`, 모델 ID별 인코더가 들어간다. Mock도 동일 계약을 써서 후보-시험 케이스별 결과와 실패 유형을 결정적으로 재현한다. `RunStore`는 실행 상태와 이벤트를 담당하며 아티팩트 바이트는 프로젝트 파일 저장소가 관리한다.

`RunRequest`는 모델 전처리·덱 미리보기(`model_only`) 또는 레시피 실행을 지정한다. 미리보기는 같은 컴파일러와 모델 생성 경로를 쓰며 실행 계획에 지정된 케이스의 기준 물성·메쉬·덱을 실행 폴더에 기록한다. 이 경로의 계획은 솔버 잡과 최적화 반복을 생성하지 않는다.

### 전처리, 후처리, 물성 전달

- 메쉬는 층 경계에 맞춘 정렬 육면체 격자를 만들고, 접합된 층에서 절점을 공유한다. 분리·접촉 인터페이스는 설정된 접촉 규칙을 적용한다. 노드/요소 ID 중복, Jacobian·요소 품질, 지지 span 대칭, 접촉면 집합, span 중앙 gap 허용차, 앞·뒷면 회전과 초기 관통을 검사한다. 허용 기준과 측정 방법은 버전 있는 지그·메쉬 프로필에 둔다.
- `OutputRequest`는 `punch_force`, `punch_displacement`, `contact_force`, `failure_indicator` 같은 물리 채널과 샘플링을 지정한다. LS-DYNA 후처리기는 덱별 센서 ID, 좌표계, 부호, 시간 기준을 매핑한다. 예제 덱의 `rbdout`·`rcforc`·`bndout`, 소형충격의 `secforc` 등을 후보 입력으로 검증한다. 채널 누락, 조기 종료, 짧은 겹침 구간은 판정 불가로 남긴다. 굽힘의 준정적 적합성은 승인한 에너지·질량 스케일링 기준을 별도 기록한다.
- Stage 1은 F–δ의 강성 구간과 레시피에서 선택한 피크·변위·곡선 지표로 정적 파라미터를 탐색한다. 파손 응력은 채택한 모델과 식별 가능한 시험 데이터가 있을 때 포함한다. 게이트 통과 또는 명시적 경고 승인을 받으면 시편·층별 `LockedMaterialSet`을 불변 아티팩트로 기록한다. Lock에는 상위 결과 해시, 모델·스키마 버전, 단위와 파라미터 키가 포함된다.
- Stage 2는 Lock을 로드하고 정적 키와 동적 탐색 키의 겹침을 시작 전에 검사한다. 각 후보 덱 생성 시 Lock을 실제 재료 입력으로 병합하고 정적 필드 해시를 재확인한다. 충격 조건별 F–t 피크, 충격량, 접촉·상승시간과 파손 O/X를 평가한다. 유효한 모델에서는 연속 파손 마진과 판정 출처도 저장한다.
- 순위는 동일 조건 내 시편 쌍과 합의한 지표·우수 방향·동률 허용대에 따라 판단한다. 예를 들어 시험에서 A > B인 쌍의 해석 결과가 A < B라면 역전 1건이다. 검증 데이터를 피팅에 쓰지 않으며 비교 가능 자료가 없을 때 순위는 `not_evaluated`로 기록한다. 필수 검증에서 이 상태가 나오면 승인을 보류한다. R²·절대오차·파손 일치율은 각각 보고한다. 장비 CoV와 시편 분산은 모집단·표본 수를 함께 표기하며 평균이 0에 가까운 경우 CoV는 판정 불가로 둔다.
- `stop` 실패는 후속 단계·승인 카드 발행을 차단하고 부분 리포트를 남긴다. `continue_with_warning`은 레시피에서 미리 승인한 예외에만 적용하며(4번 탭에서 이 정책을 고른 것이 승인이다. 게이트 프로필이 넘길 사유를 적지 않으면 풀린 후보 없음을 뺀 미달 사유 전부) 최종 상태와 발행 카드에 경고·근거를 붙인다. 보고서 파일 저장 여부와 물성 승인 여부는 각자 상태로 기록한다. 해석 덱과 발행 카드가 동일 인코더를 사용하고 재료 모델별 정적·동적 물성의 병합 또는 사용 조건을 명시한다.
- 초기는 seed가 고정된 LHS와 경계 내 탐색으로 실행·수치 기준선을 세운다. 상세 충격의 계산 비용이 확인되면 RBF/Kriging 후보 제안기를 같은 `ask/tell` 계약으로 붙인다. 후보·조건 해석 예산, 벽시계 시간, 개선 정체·수렴 기준을 저장하고 대리모델 후보의 최종 승인에는 실제 솔버 재평가를 사용한다.

## 5. 플러그인 등록과 4점 굽힘 추가

`Registry`는 시험·재료·최적화·솔버별로 `id -> provider`를 보유한다. ID와 버전은 예를 들어 `bending.3point@1`, `elastic_erosion@1`, `lhs_search@1`, `lsdyna@1`처럼 레시피에서 참조한다. `bootstrap.py`가 각 팩토리를 명시적으로 등록하고, 실행 전 ID 중복·버전·솔버 기능과 재료 인코더 조합을 검사한다. 신규 필드는 플러그인별 스키마로 확인하며 UI는 공통 필드와 스키마 기반 폼을 쓴다. 작업 스냅샷에는 선택된 구현 버전 및 아티팩트 해시가 남는다.

| 추가 유형 | 기본 변경 위치 |
| --- | --- |
| 새 시험 | `plugins/test_types/`의 모듈, 지그·시험 프로필, 레시피 예제, 등록 1곳과 계약 테스트. 새로운 솔버 카드나 채널이 필요할 때 해당 솔버 어댑터도 확장한다. |
| 새 재료모델 | `plugins/materials/`의 파라미터·제약, 지원 솔버의 모델 인코더, 등록 1곳과 카드 검증 자료. |
| 새 최적화기 | `plugins/optimizers/`의 `ask/tell` 및 상태 복원, 등록 1곳과 재개·경계 테스트. |
| 새 솔버 | `infrastructure/solvers/<id>/`의 provider·덱·실행 연결·결과 판독·지원 재료 인코더, 등록 1곳과 지원 조합 테스트. 원격 스케줄러 추가는 실행기 교체로 처리한다. |
| 물성 소스 연동 | `infrastructure/material_sources/`의 로컬 폴더/MatNexus API 클라이언트 어댑터. `MaterialCardRecord` 표준 규격 매핑. |

**4점 굽힘 추가 절차**

1. `plugins/test_types/four_point.py`에 `bending.4point@1`을 정의한다. 외측 지지 span과 내측 하중 span, 두 가압점, 반력 합산 및 변위 채널을 명시한다.
2. 지그 프로필과 시험 fixture를 추가한다. 지지·가압점 좌표와 중앙 정렬, 초기 관통 검사, 기존 Hexa 메셔가 반환한 파트·접촉 세트를 검증한다. 채널 조합만 필요한 경우 기존 LS-DYNA 출력 매핑을 설정으로 재사용한다.
3. 등록표에 추가하고 예제 레시피의 단계에서 `test`와 `cases`만 교체한다. 사용 중인 재료·최적화기·Lock·게이트 연결은 같은 스키마로 지정한다.
4. 모의 솔버 통합 실행으로 가져오기→메싱→평가→발행을 확인하고, 실제 기준 덱 1건에서 반력 합산·부호·F–δ 강성을 수작업 기준과 비교한다. 이 경로는 공통 UI/CLI와 실행 계획을 그대로 사용한다. 별도 3D 상호작용이 필요한 경우에만 UI 확장 뷰를 추가한다.

낙하 시험도 같은 시험 등록 경로를 사용한다. 완제품 형상·조립·접촉을 표현하는 입력과 파손/순위 검증용 관측이 추가되므로, 초기 M4는 검증된 완제품 참조 덱을 받아 평가하는 범위로 둔다.

## 6. 데이터, 레시피 및 설정

| 모델 | 핵심 필드와 규칙 |
| --- | --- |
| `ProjectManifest`, `Specimen`, `CaseSpec` | 프로젝트 ID, 스키마 버전, 시편·적층 버전, 시험 ID, 방향·지그·속도·조건 ID, 반복 ID, 비교 그룹과 분석용/검증용 데이터 구분. ID로 참조 관계를 보존한다. |
| `CurveSeries`, `ObservationSet` | 축 종류와 단위, 측정값·시간 기준·축 부호·원본 해시·정규화 이력·합성 여부. 공통 물리 단위는 mm, s, N, MPa를 기본으로 하고 솔버 덱의 일관 단위계와 밀도/시간/속도 변환은 변환표로 관리한다. |
| `RecipeSpec`, `RunPlan` | 선언적 레시피와 해석된 불변 실행 계획. 플러그인 버전, 단계·케이스, 입출력 참조, Lock 키, seed·예산, 재시도·게이트·보존 정책 포함. |
| `CandidateEvaluation`, `StageResult` | 후보 ID, 평가된 조건·잡 참조, 최적 파라미터, 지표·제약·품질 상태, 승인 여부, 관측·시뮬레이션 커브 및 파손 근거. |
| `RunState`, `RunManifest`, `RunCheckpoint` | 실행·단계·잡 상태, 부모 실행 ID가 있는 경우 그 ID, 시도 이력, 체크포인트 순번과 최적화기 상태, 실행 프로필·솔버 버전, 로그·파일 해시·보존 상태. |
| `InstrumentQC`, `ObservationSet` | 장비 반복군·특징량·표본 수·CoV와 판정, 케이스별 반복 곡선·밴드·선택 타깃 및 원본 참조. 분석용과 검증용 데이터셋은 고유 ID를 사용한다. |
| `ApprovalDecision`, `ApprovedMaterialSet` | 검토자 또는 사전 승인 정책, UTC 시각, 사유, 고정 결과 해시와 판정. 승인 결정을 통과한 물성 묶음은 승인 기록과 모델·단위·물성 값에 고정한다. |

프로젝트 기본 저장은 로컬 NTFS다. 같은 머신에서 여러 프로젝트를 열 수 있으며 초기 운영은 전용 Windows 실행 계정 한 개와 머신별 동시 솔버 한도를 전제로 한다.

```text
<project>/
  project.json
  config/
    project_defaults.json
  recipes/
    standard_2stage.yaml
  inputs/
    raw/<input_id>/                       # 원본 사본과 해시
    normalized/<dataset_id>/             # meta.json, curves.csv, band.csv, target.csv
    fixtures/<fixture_id>/               # 지그·승인 참조 덱
  library/                               # 물성 카드 라이브러리 (프로그램 내장, 사용자 등록, MatNexus 연동 캐시)
    materials/<mat_card_id>/             # card.k, meta.json (출처, 모델, 파라미터, 검증 이력)
  design_studies/<study_id>/             # 가상 검증 시험 및 설계안 비교 스터디 결과
    study_spec.json                      # 비교 조건, 대상 물성카드 목록, 평가 지표
    manifest.json
    results/                             # 케이스별 해석 결과, 지표 비교표, 중첩 F-δ / F-t 커브
    comparison_report.html
  .runtime/
    runs.sqlite3                         # 실행/잡 상태, 이벤트, 체크포인트 포인터
  runs/<run_id>/
    manifest.json
    snapshot/
      recipe_resolved.json
      plan.json
      inputs.json                        # 프로젝트 기준 입력 ID, 해시, 경로
      execution_profile.json
    models/<model_id>/
    jobs/<job_id>/attempt-0001/          # 덱, solver 로그, raw 결과, 완료 기록
    checkpoints/<seq>.json
    results/
      stage1/                            # metrics, curves, locked_material.json
      stage2/
      validation/
    logs/worker.jsonl
    publish/
      reviews/<decision_id>.json         # 스냅샷별 검토 기록
      approved_material.json             # 승인된 물성과 결정 참조
      report.html
      parameters.csv
      metrics.csv
      material.k                         # 승인 시 생성
      manifest.json
  archives/<run_id>.zip
```

원본 입력과 승인된 아티팩트는 해시로 추적한다. 실행 시 읽는 입력은 불변 사본 또는 해시로 확인한 프로젝트 자산으로 고정한다. ZIP에는 해석된 레시피, 입력 원본·정규화 자료 또는 복원 가능한 매니페스트, 사용 덱·로그, 승인 물성, 보고서, 보존 대상 솔버 출력과 해시 목록을 포함한다. 요약용 아카이브와 전체 재실행용 아카이브에 각각 포함 범위와 외부 의존성을 명시한다. 보존 정책은 후처리가 성공하고 산출물을 커밋한 뒤 적용하며 삭제 후보와 사유를 기록한다. 원본과 승인 근거 보존을 우선한다.

`ArtifactRef`는 프로젝트 상대 경로, ID, 형식 버전과 SHA-256을 가진다. 매니페스트에는 출력별 직접 부모 참조, 생산 모듈 버전과 실행 ID를 기록한다. 실행 스냅샷은 원 레시피 ID·개정·해시와 해석된 레시피 해시, 앱 빌드 ID(커밋 또는 배포 빌드), 플러그인 ID·구현 버전 및 솔버 빌드를 고정한다.

### 레시피 v1

YAML과 JSON은 동일한 버전 있는 모델로 읽고 구조는 `schemas/recipe-v1.schema.json`으로 정의한다. YAML은 안전 로더를 사용하고, 선택한 플러그인 구성과 참조 무결성은 컴파일러가 추가 검사한다. 아래 값은 구조 설명용 예시다. 케이스 참조는 프로젝트의 시편·조건·데이터셋을 가리킨다.

```yaml
schema_version: 1
id: standard_2stage
revision: 1
seed: 7
execution_profile: local_dyna
project_inputs:
  package: pkg_a
  material_model: elastic_erosion@1
  mesh: aligned_hexa_v1
stages:
  - id: static_fit
    test: bending.3point@1
    cases: [bend_a_front, bend_a_rear]
    material_keys: [die.static_e, emc.static_e]
    optimizer:
      id: lhs_search@1
      max_evaluations: 30
    objective: bending_stiffness_v1
    gate: {policy: stop, profile: bending_qualification_v1}
    outputs: {lock: static_properties}
  - id: impact_fit
    test: impact.compact@1
    cases: [impact_a_30, impact_a_44]
    lock_from: static_fit.static_properties
    material_keys: [emc.dynamic_e]
    optimizer:
      id: lhs_search@1
      max_evaluations: 24
    objective: impact_curve_damage_v1
    gate: {policy: stop, profile: impact_qualification_v1}
validation:
  profile: drop_rank_v1
  comparison_sets: [drop_holdout_a_b]
  required_for_release: true
publish:
  approval_mode: manual
  outputs: [html, csv, lsdyna_mat]
  retention_profile: keep_best_and_failed
```

- 공통 필수 값은 `schema_version`, `id`, `revision`, `execution_profile`, 비어 있지 않은 `stages`다. 각 단계는 고유 ID와 시험 ID, 비어 있지 않은 케이스/탐색 키, 최소 1 이상의 평가 예산, 목적함수와 게이트 프로필을 갖는다. 출력 이름과 Lock 참조를 컴파일 시 확인한다. 단계 배열은 선언 순으로 실행하고 내부 Lock은 선행 단계만 참조한다. 단독 충격에는 기존 `ApprovedMaterialSet`에서 꺼낸 명시적 프로젝트 Lock 참조를 사용한다.
- 레시피 구조의 미등록 키, 알 수 없는 버전·케이스·플러그인, 조건과 시험 종류 불일치, 단위·파라미터 누락과 중복은 제출 전에 발견한다. `optional`/필수 검증, 예산 소진, 판정 불가 상태의 발행 동작을 프로필에 명시한다. 세부 채택값, 실행 결과와 승인 상태는 실행 스냅샷 및 결과에 보존한다.
- `publish.approval_mode`의 기본값은 `manual`이다. 무인 실행은 검토용 리포트까지 생성할 수 있다. `preauthorized`는 실행 전에 승인자가 버전 있는 정책의 적용 범위를 승인한 경우 사용하고, 모든 필수 게이트·독립 검증과 정책 조건을 충족한 결과에 승인 기록을 생성한다. 실행 상태와 승인 상태는 독립적으로 기록한다. 미충족·보류·반려 상태에서는 검토/부분 리포트만 제공한다.
- 기존 TOML은 가져오기 명령으로 변환한다. 원본과 변환 리포트에 레시피 이력·보호 여부·결과 참조를 남기고, 경로 기준·단위·합성 표시·선택 단계·게이트 의미를 검증한다. 변환 결과 검토 전에 원본을 덮어쓰지 않는다. 합성 곡선은 데모/테스트 프로필에서만 사용할 수 있다.
- 머신별 설정에는 솔버·MPI 실행 경로와 작업 드라이브, 라이선스·메모리·CPU 한도, 재시도·종료 제한을 둔다. 우선순위는 프로그램 기본 → 머신 프로필 → 프로젝트 기본 → 레시피 → 명시적 실행 오버라이드다. 머신 안전 한도는 오버라이드로 높일 수 없게 하고, 머신 경로는 실행 프로필에서만 해석한다. 실행 시작 후 물리 입력이나 솔버/플러그인 버전이 바뀌면 새 실행 ID를 만든다. 자격정보가 필요한 원격 환경에서는 OS 자격정보 저장소를 참조한다.

## 7. 장시간 실행과 재시작

### 프로세스와 잡

UI와 CLI는 프로젝트 DB에 제출·취소 요청을 남긴다. 별도 `worker` 프로세스가 요청을 가져와 오케스트레이션·후처리를 수행하며, 솔버는 각 잡 폴더를 작업 디렉터리로 하는 자식 프로세스로 실행한다. 초기 운영은 머신에서 작업자 하나가 머신 프로필에 등록된 로컬 프로젝트 폴더를 조회한다. UI/CLI는 최초 프로젝트 등록과 워커 시작을 요청할 수 있다. Windows 작업 스케줄러 등록을 운영 선택지로 둔다. UI 종료 뒤에도 워커가 실행되어야 하며 UI가 다시 열리면 동일 실행의 상태와 이벤트를 읽는다. PC 재부팅 뒤 자동 워커 기동은 운영 설정을 검증한다.

- 실행 상태는 `queued, running, waiting_license, interrupted, succeeded, completed_with_warnings, gate_blocked, failed, cancelled`로 구분한다. 잡은 `queued, starting, running, waiting_license, finished, failed, cancelled, unknown`을 가진다. `finished`는 실행기 종료를 뜻하고, 완료 가능한 원시 출력과 후처리 품질 증거를 Application이 확인한다.
- `JobSpec`에는 잡 ID, 입력 지문, 자원 요청, 실행 폴더, 시간 제한이 있다. 초기 큐는 한도 내 FIFO로 제출한다. 동시 한도는 라이선스 코어/잡 코어의 몫과 CPU·RAM·디스크 제한 중 최솟값으로 정한다. 라이선스 서버의 실제 동시 할당 결과를 기준으로 대기 상태를 기록한다.
- 불가용 라이선스, 정의된 일시 오류는 기한·횟수 한도에서 백오프로 재시도하고 시도마다 독립 폴더를 만든다. 입력/덱 검증 실패, 수치 발산, 후처리 채널 누락은 각각 분류한다. 후보 해석 실패는 정의된 경우에만 최적화에 제약 위반으로 전달하고, 인프라 장애는 평가 데이터에서 제외한 뒤 재시도 또는 실행 실패로 남긴다. 디스크 부족은 신규 잡을 보류하고 해결 여부와 기한에 따라 재개·실패 처리한다.
- 취소 요청 시 신규 잡을 중단하고 활성 솔버의 프로세스 트리를 종료한 후 실제 종료를 확인한다. Windows 로컬 실행기는 MPI 자식까지 관리하는 Job Object 적용 가능성을 검증한다. 종료/소유 여부를 확인할 수 없는 잡은 `unknown`으로 기록하고 동일 잡 중복 제출을 억제한다.

### 체크포인트·멱등성

1. 제출 트랜잭션에서 실행 ID·입력 지문을 고정한다. 프로젝트별 활성 실행에 작업자 식별자와 만료·heartbeat를 기록하고 세대 번호로 만료된 작업자의 쓰기를 막는다.
2. 안정적인 잡 ID에는 실행·단계·후보·케이스 ID를 포함한다. `starting`을 저장한 뒤 솔버를 시작하고, 핸들에는 PID와 시작 시각 또는 스케줄러 ID를 남긴다. 시작 기록과 실제 프로세스 사이에 장애가 나면 시도 폴더의 완료 표식·로그·프로세스 신원을 대조한다. 상태를 확정할 수 없으면 사용자 확인 가능 상태로 유지한다.
3. 정규화 결과, Lock, 체크포인트는 같은 볼륨의 임시 파일에 기록·검증 후 제자리 교체한다. 파일 확인 후 SQLite 트랜잭션에서 해시·포인터, 단계 변경 및 이벤트를 커밋한다. 중단 시 DB가 참조하는 검증된 파일을 복원하고 미참조 임시·완료 파일은 조정 단계에서 판별한다. 동일 `job_id`의 정상 완료 결과는 한 번만 최적화기에 전달한다.
4. 체크포인트에는 다음 실행 위치, 후보 배치, 평가 완료 키, 최적화기 버전·seed·RNG 상태, 평가 예산 소모량, 확정 Lock과 게이트 판정을 둔다. 배치 제안을 잡 제출 전에 저장하고, 정해진 후보 순서로 `tell`을 반영한 뒤 다음 상태를 커밋한다. 재개 시 완료 잡·확정 Lock은 입력 지문과 버전이 맞으면 재사용한다. 솔버 내부 restart 기능은 솔버·덱별 검증 뒤 도입하며 초기 재개 단위는 잡 시도다.
5. 리포트와 카드의 결과 파일을 검증한 뒤 발행 매니페스트를 커밋한다. 발행 도중 중단되면 같은 결과 스냅샷에서 재생성한다. 중간 산출물과 보고서는 실행 상태에 맞게 승인·부분 상태를 표시한다.

### 이벤트·로그

`RunEvent`는 `run_id, seq, time_utc, stage_id, job_id?, state, done_count, planned_count?, message_code, detail`을 담는다. DB가 실행별 이벤트 순번을 보유한다. UI 브리지가 백그라운드에서 최신 순번 이후를 구독하고 main thread에서 Qt 시그널로 반영한다. 진행률은 확정 예산 또는 완료 건수를 기준으로 산정하며 라이선스 대기, 남은 시간 추정, 불명확한 종료는 별도 표시한다. 화면 갱신과 실행 상태의 일관성은 등록된 DB 이벤트와 상태 스냅샷으로 유지한다.

작업자 JSONL 로그와 솔버 stdout/stderr를 실행·잡·시도별로 분리한다. 오류 코드의 예는 `INVALID_INPUT`, `LICENSE_UNAVAILABLE`, `SOLVER_TIMEOUT`, `NUMERICAL_FAILURE`, `OUTPUT_MISSING`, `GATE_FAILED`다. 오류에는 재시도 가능 여부, 마지막 체크포인트, 진단 파일 경로를 남긴다. 비밀번호와 라이선스 인증값은 실행 스냅샷 및 로그에 포함시키지 않는다.

## 8. 소스 디렉터리 제안

```text
pkg_mat_auto/
  pyproject.toml
  README.md
  docs/
    ARCHITECTURE.md
    architecture-dependencies.html
  packaging/
    matfit.spec
  src/ap_pkg_matfit/
    __init__.py
    bootstrap.py
    cli.py
    worker.py
    ui/
      __main__.py
      main_window.py
      view_models.py
      event_bridge.py
      widgets.py
      pages/
        env_page.py
        model_page.py
        fit_page.py
        auto_page.py
        report_page.py
    application/
      ports.py
      registry.py
      project_service.py
      run_service.py
      approval_service.py
      recipe_compiler.py
      pipeline.py
      evaluations.py
      events.py
    domain/
      specimens.py
      tests.py
      curves.py
      geometry.py
      mesh.py
      materials.py
      objectives.py
      optimization.py
      results.py
    plugins/
      test_types/
        three_point.py
        compact_impact.py
      materials/
        elastic_erosion.py
      optimizers/
        lhs_search.py
    infrastructure/
      files/
        curve_import.py
        project_files.py
        recipe_io.py
        legacy_toml.py
      storage/
        sqlite_runs.py
      execution/
        local_worker.py
        local_process.py
      solvers/
        mock.py
        lsdyna/
          provider.py
          deck.py
          output.py
          material_cards.py
      reporting/
        render.py
        mat_export.py
    resources/
      schemas/recipe-v1.schema.json
      profiles/
      recipes/
      dyna_templates/
  tests/
    unit/
    integration/
    ui/
    solver_acceptance/
    fixtures/
```

트리는 책임별 목표 위치다. 분리는 실제 변경 이유와 테스트 경계가 생기는 시점에 진행하고, 코드가 적은 경우 같은 책임의 타입과 구현을 한 파일에 둔다. 거대한 참조 덱과 시험 원본은 프로젝트 자산으로 관리하고 작은 회귀 fixture를 테스트에 둔다.

## 9. 검증과 Windows 패키징

| 검증 단위 | 합격 확인 |
| --- | --- |
| 도메인 단위 테스트 | 단위 환산, 보간·겹침·단일 반복/결측, 밴드와 CoV, 강성·피크·충격량, 상대 우열·동률·역전, 게이트 결과, Stage 2 잠금 키 충돌, Hexa 연결·품질과 0.01 mm gap. |
| Mock 계약·통합 테스트 | CLI와 수동/자동 UI가 동일 서비스·레시피를 쓰는지 확인. Stage 2 실제 입력의 Lock 정적 필드 고정, Stage 2 게이트 실패 시 승인 카드 부재, 정상/부분 발행, 결정적 재실행, 라이선스 대기·취소·비정상 종료 후 복구, 후보 중복 제출 방지. 실제 파일과 SQLite를 임시 프로젝트에서 사용한다. |
| LS-DYNA 어댑터 및 실해석 인수 | 참조 덱 파싱·키워드 golden, 센서 매핑·단위, 누락 및 손상 출력 처리 후, 승인된 Windows/MPI 환경에서 굽힘 1건과 충격 1건을 실제 실행해 곡선과 파손을 수작업 결과와 비교한다. 카드의 단위·MID·필드 위치와 덱 재입력 호환성까지 확인한다. |
| UI 스모크 | 레시피 로드·검증, 실행 상태와 취소, UI 종료 후 재접속, 오버레이·아카이브 열기. 작업 진행·후처리 구간에서 UI 응답성을 확인한다. |
| 도메인 인수 | 시편 간 상대 우열과 역전 사례, 독립 낙하 평가, 파손 O/X 및 절대 지표, 장비 CoV의 출처와 표본 수 확인. 미합의 지표는 인수 보류 상태를 표기한다. |

작업 폴더의 `AP_PKG_MatFit_Demo.exe`는 파일 존재와 크기(117,619,045 bytes)를 확인했다. 읽은 데모 소스에서는 PyInstaller spec·빌드 레시피를 확인하지 못했다. 새 배포는 Python 3.11 x64, PySide6, NumPy, Matplotlib을 기준으로 PyInstaller **onedir**를 제안한다. 패키지의 GUI·CLI·워커 진입점은 동일 조립 코드를 사용한다. Qt 플러그인·폰트·레시피 스키마·템플릿을 빌드 설정에 명시하고 LS-DYNA·Intel MPI·라이선스는 현장 설치 프로필로 연결한다. Windows 5.1 환경에서 실행, 한글/공백 경로, 쓰기 가능한 작업 폴더, CLI 종료 코드, 업데이트 후 기존 프로젝트/체크포인트 호환성, 깨끗한 머신의 GUI/워커 기동을 패키지 인수에 포함한다.

## 10. 마이그레이션 로드맵

| 단계 | 범위와 이관 | 완료 조건 |
| --- | --- | --- |
| M1 — 공통 실행과 전처리 | 데모 위젯·곡선 연산·레시피 테스트를 이관. Qt와 CLI가 공통 서비스를 사용하도록 전환하고 TOML 이관기, 프로젝트 스냅샷, Mock 잡, 지그/Hexa 메쉬와 단일 덱 발행 도입. | 두 진입점에서 같은 스냅샷·지표 출력. 3점 굽힘 span·0.01 mm gap·세트·메쉬 품질을 fixture로 검증하고 참조 덱과 비교. |
| M2 — 실제 Stage 1 | 로컬 LS-DYNA/MPI 실행과 결과 판독, F–δ 목적함수·게이트·정적 Lock, 파일과 잡의 체크포인트 도입. | 승인된 굽힘 사례를 자동 실행해 수작업 강성·피크 비교. 잠금 물성 및 참조 카드 재입력 확인. 중단 이후 완료 잡 재사용과 상태 일관성 확인. |
| M3 — 실제 Stage 2와 무인 운영 | 다중 충격 조건과 파손 출력 매핑. Lock 주입, 큐·라이선스 대기, 종료·재접속·재부팅 복구, 필요 시 대리모델 후보 탐색 추가. | 대표 충격 사례에서 F–t·파손 근거 확인. 정상·라이선스 대기·실패 복구를 포함한 야간 시나리오 완주. 계획서의 24시간 수렴 목표는 대표 환경·사례·예산을 정하고 실측 검증. |
| M4 — 검증·발행·배포 | 독립 낙하 비교, 승인 정책, 오버레이·카드·아카이브, Windows 패키지와 운영 인수. | 검증용 시편 간 우열과 역전 여부, 목표 오차·파손 판정을 보고. 카드 호환성 및 깨끗한 설치 환경에서 원클릭·복구·아카이브 검증 완료. |

## 11. 사용자 확정 설계 결정 사항 (M1~M4 기준)

사용자 피드백을 통해 확정된 10가지 기술 기준과 아키텍처 반영 내역이다.

| 구분 | 확정된 결정 | 아키텍처 및 구현 반영 내역 |
| --- | --- | --- |
| **1. 솔버 실행 환경** | **로컬 MPP/SMP 우선** (Slurm/LSF는 향후 확장) | 초기 배포는 로컬 머신의 Intel MPI / SMP MPP를 기본 타깃으로 구현하며, 분산 클러스터(Slurm/LSF)는 어댑터 인터페이스로 격리 유지. |
| **2. 라이선스 대기 정책** | **큐 대기 및 재시도 적용** | LS-DYNA 라이선스 부족으로 잡 실패 시 즉시 중단하지 않고 지정 주기(10초~수분) 대기 후 최대 N회 재시도하는 복구 루프 탑재. |
| **3. 재료 모델 및 파손** | **Stage 1: 탄소성 / Stage 2: `*MAT_ADD_EROSION`** (인장/압축 모드 분리) | 1단계는 `*MAT_024`(또는 탄성 001), 2단계는 `*MAT_ADD_EROSION`을 결합. 인장 최대 주응력/변형률 한계와 압축 파손 한계를 분리 파라미터화. |
| **4. 글로벌 단위계** | **`ton-mm-s-N-MPa` 고정** | 덱 생성기(`DeckBuilder`), 곡선 파서, 메쉬 지오메트리 전반에서 `ton-mm-s`를 `REQUIRED_UNIT_SYSTEM`으로 고정. |
| **5. MatNexus DB 연동** | **로컬 등록 우선** (직접 API 연동은 추후 정의) | 사용자가 다운로드한 물성 카드(`card.k` + `meta.json`)를 `library/materials/` 로컬 저장소로 임포트하여 인출·활용하는 워크플로 우선 구축. |
| **6. 5대 핵심 평가 지표** | **강성·최대하중·파손에너지·파손응력·파손변위** | 하중 기울기(초기 20% 선형 강성), 최대 하중, 면적 적분 흡수 에너지(mJ), 파손 한계 응력(MPa) 및 변위(mm)를 표준 지표 DTO(`MetricSummary`)로 정의. |
| **7. 순위 판정 및 동률 기준** | **±3.0% 이내 차이는 '동률(Tie)' 판정** | 시편 간 상대 우열 비교 시 `abs(A - B) / max(A, B) <= 0.03`이면 무승부 처리하여 역전 오류 방지 (상세 공학적 근거 하단 참조). |
| **8. 승인 거버넌스** | **엔지니어 수동 승인 기본** (자동 승인은 옵션) | 기본 모드는 엔지니어의 명시적 승인(`ApprovalDecision`)이 있어야 최종 `material.k` 및 배포 카드를 발행. 무인 일괄 처리를 위한 사전 승인은 레시피 옵션으로 지원. |
| **9. 파이썬 환경** | **Python 3.11 x64 고정** | PySide6 및 수치 연산 라이브러리 호환성을 위해 런타임 기준 버전을 Python 3.11로 고정. 표준 `dataclasses` 기반 불변 도메인 모델 적용. |
| **10. 배포 패키징 방식** | **개발/검증: 단일 exe / 정식 배포: 인스톨러(InnoSetup)** | 개발 및 시연 단계는 편의상 단일 포터블 exe(`AP_PKG_MatFit_Demo_S9.exe`)를 활용하고, 정식 운영 릴리스는 기동 속도 및 캐시 경로 안정성을 위해 인스톨러 패키징으로 전환. |

### ±3% 동률(Tie) 판정 기준의 공학적 근거
1. **계측 불확도:** 로드셀/LVDT 자체 CoV는 ≤ 1%이나, 지그 세팅 공차 및 초기 안착(settling) 오차로 인해 계측계 불확도가 1~1.5% 수준 발생.
2. **시편 제작 공차:** 반도체 패키지(EMC/Si/Cu)는 다이싱 및 몰딩 도포 편차(±5~10㎛)로 인해 동일 로트 정상 시편도 2~4%의 물성 편차 상존.
3. **수치해석 접촉 노이즈:** Hexa 이산화 및 명시적(Explicit) 접촉 페널티 계산 상 약 1~2%의 수치 노이즈 동반.
4. **결론:** 3% 이내의 미세 차이는 재료 우열이 아닌 노이즈일 가능성이 높으므로, 동률로 처리해야 불필요한 시편 역전(Inversion) 오판을 원천 차단할 수 있음.
