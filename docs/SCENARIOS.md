<!-- 원문: GitHub issue #2 (wgcha/pkg_matfit) 사본. 갱신 시 이슈와 함께 맞춘다. -->
# AP PKG 가상시험 및 재료물성 자동 역추정 사용 시나리오

[아키텍처 설계서](ARCHITECTURE.md)의 레이어, 계약, 프로젝트 저장 구조를 기준으로 시험·해석·승인 데이터의 흐름을 정의한다. 경로는 모두 `<project>/` 기준이며 `R`은 `runs/<run_id>/`이다. `results/stage1`과 `results/stage2`는 표준 레시피의 역할별 저장 위치다. 다이어그램은 대표 성공 흐름을 표시하고 분기·격리·복구 조건은 단계 표에 적었다.

## 1. 액터와 시나리오 목록

| 액터 | 책임과 입력 권한 |
| --- | --- |
| 시험 담당 | 원시 계측 파일, 시편·반복·시험기 ID, 교정 조건, 파손 관측을 등록한다. 시험기 품질과 시편 데이터의 출처를 확인한다. |
| 해석 엔지니어 | 프로젝트·실행 프로필과 레시피를 만들고, 케이스·타깃·지그·모델·물성 범위를 설정하며 실행·재개를 요청한다. |
| 검토·승인자 | 고정된 결과와 독립 검증 근거, 파손 기준, 카드 호환성을 검토하고 승인·보류·반려 및 사전 승인 정책을 기록한다. |
| 무인 배치 실행기 | 제출된 계획을 실행하고 잡·이벤트·체크포인트를 기록한다. 사전 승인 모드에서 승인자가 지정한 정책만 적용한다. |
| 플러그인 개발자 | 시험 정의·프로필·출력 매핑을 등록하고 공통 실행 서비스와 기준 덱에서 호환성을 검증한다. |

| ID | 이름 | 트리거 | 입력 데이터 | 출력 데이터 | 관여 모듈 |
| --- | --- | --- | --- | --- | --- |
| S1 | 신규 프로젝트·환경 설정 | 엔지니어가 새 프로젝트를 저장 | 루트·프로젝트 기본값·머신 설정 | `ProjectManifest`, `ExecutionProfile` | UI/CLI, `ProjectService`, 파일 저장소, `SolverProvider` |
| S2 | 시험 데이터 준비 | 시험 담당이 반복 파일 등록 | `ArtifactRef`, `ImportSpec`, `CaseSpec`, `BandSpec` | `CurveSeries`, `CurveBand`, `InstrumentQC`, `ObservationSet` | `CurveImporter`, Domain 곡선·통계, `ProjectService` |
| S3 | 모델·덱 검증 | 엔지니어가 모델 미리보기 실행 | `PackageSpec`, `CaseSpec`, `MeshSpec`, 기준 `ParameterSet` | `Geometry`, `MeshResult`, `DeckRef` | `RunService`, `TestDefinition`, Domain 메셔, `DeckBuilder` |
| S4 | Stage 1 굽힘 역추정 | 개별 피팅 또는 계획 단계 도달 | F–δ `ObservationSet`, 모델, 탐색 범위 | `StageResult`, `GateDecision`, `LockedMaterialSet` | 평가 서비스, `Optimizer`, 솔버 어댑터, Domain 지표 |
| S5 | Stage 2 충격 역추정 | 내부 또는 프로젝트 Lock 확인 | `LockedMaterialSet`, 조건별 F–t `ObservationSet`, 동적 키 | 충격 `StageResult`, 파손 근거, `GateDecision` | 평가 서비스, `Optimizer`, 솔버 어댑터, Domain 지표 |
| S6 | 무인 실행·복구 | 원클릭 제출 또는 중단된 실행 재개 | `RunRequest`, `RecipeSpec`, 입력 참조, 저장 체크포인트 | `RunPlan`, `RunState`, `RunEvent`, 검토용 산출물 | `RunService`, `RecipeCompiler`, worker, `RunStore` |
| S7 | 검토·승인·발행 | 실행 종료 후 결과 검토 또는 사전 승인 정책 평가 | `StageResult`, 순위·파손 근거, `ApprovalDecision` | `ApprovedMaterialSet`, 오버레이·CSV, `*MAT`, 발행 매니페스트 | `ApprovalService`, `ReportRenderer`, `MatExporter` |
| S8 | 4점 굽힘 확장 | 개발자가 시험 정의를 버전 등록 | `TestDefinition`, 지그·출력 매핑, `CaseSpec` | 추가 실행 계획, 공통 `ObservationSet`·`StageResult` | `Registry`, 시험 플러그인, 컴파일러, 공통 파이프라인 |
| S9 | 가상 검증 시험 및 설계안 비교 | 엔지니어가 복수 물성 카드를 선택하여 가상 시험 비교 요청 | `DesignStudySpec`, `MaterialCardRecord` 목록 (Stage 1/2 확정, 로컬 등록, MatNexus DB), 시험 조건 | `DesignStudyResult`, 설계안별 F–δ/F–t 커브, 비교 분석 리포트 | UI, `MaterialLibrary`, `MatNexusClient`, `VirtualTestService`, `DeckBuilder`, 솔버 실행기, `ReportRenderer` |

## 2. 시나리오별 데이터 흐름

### S1. 신규 프로젝트 생성·환경 설정

| 단계 | 입력 객체 | 레이어·처리 모듈 | 출력 객체 | 저장 위치 | 실패 시 처리 |
| --- | --- | --- | --- | --- | --- |
| S1.1 등록 | 프로젝트 경로·이름, 기본 단위·시편/조건 초안 | UI/CLI → Application `ProjectService` → Infrastructure 파일 저장소 | `ProjectManifest`, `Specimen`, `CaseSpec` 참조 | `project.json`, `config/project_defaults.json` | 쓰기 불가·프로젝트 ID 충돌이면 저장을 중단하고 입력 초안을 유지 |
| S1.2 프로필 해석 | 머신 설정, 프로젝트 기본값, 선택한 솔버 ID | `ProjectService` → `Registry`와 `SolverProvider.capabilities` | 후보 `ExecutionProfile`, `Issue` 목록 | 프로젝트에는 기본 프로필 ID 저장, 머신 값은 머신 설정 | 지원 조합·경로·MPI·용량 오류면 실해석 제출을 차단하고 수정 항목 표시 |
| S1.3 작업자 연결 | 프로젝트 ID·로컬 경로, 유효 `ExecutionProfile` | Application 초기화 → Infrastructure `local_worker`·`RunStore` | 등록 루트·작업자 준비 상태 | 머신 프로필 등록 루트, `.runtime/runs.sqlite3` | 초기화 오류 기록. 라이선스가 일시 불가하면 실행 정책의 대기·만료 적용 |

```mermaid
flowchart LR
    A["UI/CLI 프로젝트 입력"] --> B["ProjectService → ProjectManifest"]
    B --> C["Registry · SolverProvider → ExecutionProfile"]
    C --> D["local_worker · RunStore 초기화"]
```

### S2. 시험 데이터 가져오기·정제·타깃 생성

| 단계 | 입력 객체 | 레이어·처리 모듈 | 출력 객체 | 저장 위치 | 실패 시 처리 |
| --- | --- | --- | --- | --- | --- |
| S2.1 원본 등록 | CSV/DAT, `ImportSpec`, `CaseSpec` | Application `ProjectService` → Infrastructure 파일 저장소 | 원본 `ArtifactRef`, 파일 ID·SHA-256 | `inputs/raw/<input_id>/` | 읽기·복사·해시 검증 실패면 활성 입력으로 등록하지 않음 |
| S2.2 정규화 | `ArtifactRef`, 열·단위·부호·반복 매핑 | Infrastructure `CurveImporter` → Domain 곡선 검사 | `CurveSeries`와 변환 이력 | `inputs/normalized/<dataset_id>/curves.csv` 및 `meta.json` | NaN·축 오류·중복 타임스탬프 등은 항목과 원인을 기록하고 매핑 수정 뒤 재가져오기 |
| S2.3 밴드와 장비 QC | 케이스별 `CurveSeries`·`BandSpec`, 교정 반복군 | Domain `build_band`와 통계 계산 | `CurveBand`, `InstrumentQC` | `inputs/normalized/<dataset_id>/`의 `band.csv`, `meta.json` | 겹침이 부족하면 밴드·타깃 보류. 장비 CoV > 1%는 실패, 표본 부족·평균 근소는 판정 불가 |
| S2.4 타깃 확정 | `CurveBand`, `InstrumentQC`, 평균/상단/하단 선택 및 데이터 역할 | Application `ProjectService` | `ObservationSet`과 선택 타깃 `CurveSeries` | `inputs/normalized/<dataset_id>/`의 `target.csv`, `meta.json` | 필수 QC가 실패·미판정이면 운영 피팅용 데이터셋 확정을 보류 |

힘과 변위/시간의 기준 및 필터·보간 설정을 기록한다. 장비 CoV는 동일 교정 조건의 정해진 특징량에 대해 `100 × 표본 표준편차 / abs(평균)`으로 계산하며 단위는 %다. 시편 산포와 표본 수는 별도 기록한다. 시험 데이터를 정정하거나 타깃을 다시 선택하면 새 데이터셋 ID를 발급한다.

```mermaid
flowchart LR
    A["원시 파일 → ArtifactRef"] --> B["CurveImporter → CurveSeries"]
    B --> C["build_band → CurveBand"]
    Q["장비 교정 반복군"] --> D["통계 → InstrumentQC"]
    C --> E["ProjectService → ObservationSet · 타깃"]
    D --> E
```

### S3. 지그·시편 모델 구성과 키워드 덱

| 단계 | 입력 객체 | 레이어·처리 모듈 | 출력 객체 | 저장 위치 | 실패 시 처리 |
| --- | --- | --- | --- | --- | --- |
| S3.1 전처리 계획 | `RunRequest(model_only)`, `RecipeSpec`, `CaseSpec`, `PackageSpec`, `MeshSpec` | Application `RunService`·`RecipeCompiler` → `TestDefinition` | `RunPlan`, `TestSetup`, `OutputRequest` | `R/snapshot/`, `R/models/<model_id>/` | 시험·프로필 불일치 또는 미등록 지그를 진단하고 계획 생성 중단 |
| S3.2 배치·메싱 | `PackageSpec`, `TestSetup`, `MeshSpec` | Domain `build_geometry` → `mesh_hexa` | `Geometry`, `MeshResult`, 품질 검사 | `R/models/<model_id>/` | 3점 굽힘 span 중앙 gap 0.01 mm의 프로필 허용차, 초기 관통, 품질·세트 검사 실패 시 덱 생성 차단 |
| S3.3 기준 덱 | `MeshResult`, 기준 `ParameterSet`, `TestSetup`, `OutputRequest` | Domain `MaterialModel.resolve` → Application 케이스 조립 → Infrastructure `DeckBuilder` | `SimulationCase`, `OutputMapping`, `DeckRef` | `R/models/<model_id>/` | 잘못된 카드 필드, 세트 참조, 누락 채널이면 실패로 저장. 미리보기에는 솔버 잡이 없음 |

실제 피팅에서는 케이스·메쉬·템플릿·어댑터 지문이 같을 때 기준 결과를 재사용한다. 후보별 물성 include와 실행용 덱은 독립 잡 폴더에 작성한다.

```mermaid
flowchart LR
    A["CaseSpec · PackageSpec · MeshSpec"] --> B["TestDefinition → TestSetup"]
    B --> C["build_geometry → Geometry"]
    C --> D["mesh_hexa → MeshResult"]
    D --> E["DeckBuilder → DeckRef · OutputMapping"]
    M["기준 MaterialState · OutputRequest"] --> E
```

### S4. Stage 1 3점 굽힘 F–δ 역추정

| 단계 | 입력 객체 | 레이어·처리 모듈 | 출력 객체 | 저장 위치 | 실패 시 처리 |
| --- | --- | --- | --- | --- | --- |
| S4.1 후보 제안 | `RunPlan`, F–δ `ObservationSet`, `ParameterSpec`, 현재 `OptimizerState` | Application 평가 서비스 → `Optimizer.ask` | `Candidate` 배치와 제출 전 체크포인트 | `R/checkpoints/<seq>.json`, `.runtime/runs.sqlite3` | 타깃·범위 검증 실패 또는 유효 후보 없음이면 게이트 판정 근거 기록 |
| S4.2 후보 덱 | `Candidate`, `MeshResult`, `TestSetup`, `OutputRequest` | Domain `MaterialModel` → Application 케이스 조립 → Infrastructure `DeckBuilder` | `SimulationCase`, `DeckRef`, `OutputMapping` | `R/jobs/<job_id>/attempt-<nnnn>/` | 물성·덱 오류 시 해당 후보 진단. 체계적 매핑 오류는 단계 실패 |
| S4.3 해석·후처리 | `JobSpec`, `DeckRef` → `RawResultRef`, `OutputMapping` | Infrastructure `JobExecutor` → `ResultReader` | F–δ `SimulationResult`, 종료 근거, 준정적 품질 | 잡 시도 폴더와 DB | 라이선스는 기한 내 대기. 조기 종료·채널 누락은 판정 불가로 분류 |
| S4.4 평가·반복 | `ObservationSet`, `SimulationResult`, `ObjectiveSpec` | Domain `evaluate` → Application 배치 집계 → `Optimizer.tell` | `Evaluation`, `CandidateEvaluation`, 갱신 `OptimizerState` | `R/results/stage1/`, 체크포인트 | 겹침 부족·준정적 조건 미달을 기록하고 정책 적용. 인프라 오류를 최적화 손실에 섞지 않음 |
| S4.5 확정 | `StageResult`, `GatePolicy` | Domain `check_gate` → Application 결과 확정 | `GateDecision`, 허용 시 `LockedMaterialSet` | `R/results/stage1/locked_material.json`, 결과·판정 근거 | `stop`이면 Stage 2 차단과 부분 리포트. 사전 허용 경고는 근거를 Lock에 연결 |

```mermaid
flowchart LR
    A["Optimizer.ask → Candidate"] --> B["DeckBuilder → DeckRef"] --> C["JobExecutor → RawResultRef"]
    C --> D["ResultReader → SimulationResult F–δ"]
    O["ObservationSet F–δ"] --> E["evaluate → CandidateEvaluation"]
    D --> E --> F["Optimizer.tell"]
    F -->|다음 후보| A
    F -->|종료| G["StageResult · GateDecision"] -->|확정 허용| L["LockedMaterialSet"]
```

### S5. Stage 2 소형충격 F–t 역추정

| 단계 | 입력 객체 | 레이어·처리 모듈 | 출력 객체 | 저장 위치 | 실패 시 처리 |
| --- | --- | --- | --- | --- | --- |
| S5.1 Lock 확인 | `RunPlan`의 Lock 참조, `LockedMaterialSet`, F–t `ObservationSet`, 충격 `CaseSpec` | Application `RecipeCompiler`가 참조를 검증하고 평가 서비스가 단계 진입 시 실제 Lock을 읽음 | Lock이 고정된 단계 입력 | `R/snapshot/plan.json`의 참조, `R/results/stage2/`의 실제 Lock ID·해시 | 해시·시편/층·모델·단위 불일치 또는 정적/동적 키 중복이면 작업 시작 차단 |
| S5.2 후보·덱 | `Candidate`, Lock, `MeshResult`, `OutputRequest` | `Optimizer.ask` → `MaterialModel.resolve` → `DeckBuilder` | 병합된 `SimulationCase`, 조건별 `DeckRef`·`OutputMapping` | 체크포인트, 잡 시도 폴더 | 덱에 반영된 정적 필드 지문 불일치 시 단계 실패 |
| S5.3 해석·후처리 | `JobSpec`, `DeckRef` → `RawResultRef` | `JobExecutor` → `ResultReader` | F–t `SimulationResult`와 파손 관측·근거 | 잡 시도 폴더 및 DB | 일시 장애는 재시도, 필수 파손 채널 누락은 미판정 |
| S5.4 적합도·검수 | 다중 조건 `ObservationSet`, `SimulationResult`, `ObjectiveSpec` | `evaluate` → `Optimizer.tell` 반복 → `check_gate` | `CandidateEvaluation`, `StageResult`, `GateDecision` | `R/results/stage2/`, 체크포인트 | 피크·충격량·시간 및 파손 기준을 기록. 필수 조건 실패 시 승인용 발행 차단 |

```mermaid
flowchart LR
    L["S4 LockedMaterialSet"] --> B["정적 Lock + 동적 Candidate → DeckRef"]
    A["Optimizer.ask"] --> B --> C["JobExecutor · ResultReader → SimulationResult F–t"]
    O["ObservationSet F–t · 파손 관측"] --> D["evaluate → CandidateEvaluation"]
    C --> D --> E["Optimizer.tell"]
    E -->|반복| A
    E -->|종료| G["StageResult · GateDecision"]
```

### S6. 레시피 원클릭 실행과 체크포인트 재개

| 단계 | 입력 객체 | 레이어·처리 모듈 | 출력 객체 | 저장 위치 | 실패 시 처리 |
| --- | --- | --- | --- | --- | --- |
| S6.1 제출 | `RunRequest`, `RecipeSpec`, `ExecutionProfile`, 입력 `ArtifactRef` | UI/CLI → Application `RunService`·`RecipeCompiler` | `RunId`, `RunPlan`, `queued` 이벤트 | `R/snapshot/`, `R/manifest.json`, DB | 누락 입력·호환되지 않는 솔버는 제출 전 차단 |
| S6.2 무인 처리 | `RunPlan`, 잡 한도, S2 입력 | worker → Application S3→S4→S5 및 독립 검증 → `RunStore` | 잡 상태, `RunEvent`, `StageResult`, 검토용 `ReportData` | `R/models/`, `R/jobs/`, `R/results/`, `R/logs/worker.jsonl`, DB | 재시도 가능한 자원 장애는 백오프. `stop`·취소는 후속 잡을 멈추고 확정 근거 보존 |
| S6.3 단계 커밋 | `Candidate` 배치, `CandidateEvaluation`, `OptimizerState`, `GateDecision` | 평가 서비스 → 파일 저장소·`RunStore` | 불변 `RunCheckpoint`와 포인터·이벤트, 갱신 `RunState` | `R/checkpoints/<seq>.json`, DB | 파일 검증 후 DB 포인터를 커밋. 장애 후 마지막 커밋을 복원하고 미참조 파일은 대조 |
| S6.4 재개 조정 | `RunId`, `RunState`, `RunCheckpoint`, 시도 기록·프로세스 신원 | `RunService.resume` → worker·`RunStore`·`OptimizerFactory.restore` | 일치하는 완료 결과·Lock 재사용 및 남은 잡 | 같은 `R`, 새 시도는 `attempt-<nnnn>/` | 입력·구현 지문 변경은 새 실행. 소유나 종료가 불명확한 잡은 `unknown`으로 두고 중복 제출 차단 |
| S6.5 UI 재접속 | `RunId`, 마지막 표시 `seq` | UI `event_bridge` → `RunService.status/events` | 최신 `RunSummary`, 누락 `RunEvent` | DB의 상태·이벤트 순번 | 연결 실패는 재조회. UI 종료와 워커 중단은 별도 상태 |

재개 단위는 잡 시도다. 후보 배치를 먼저 고정하고 완료 잡을 `job_id`로 중복 제거한 뒤 후보 순서에 맞춰 `tell`을 한 번 반영한다. `tell` 후 커밋 전에 장애가 나면 마지막 커밋 상태로 돌아가 같은 배치를 재평가 없이 재적용한다. 이미 커밋된 배치는 다시 반영하지 않는다.

```mermaid
flowchart LR
    A["RunRequest · RecipeSpec"] --> B["RunService → RunPlan · RunId"]
    B --> C["worker → 모델 · Stage 1 · Stage 2 · 검증"]
    C --> D["RunStore → RunCheckpoint · RunState · RunEvent"]
    D --> E["UI 재접속 → 상태·누락 이벤트"]
    D -->|중단 뒤 재개| F["지문 · 완료 표식 · 잡 소유 대조"]
    F -->|일치한 실행의 남은 잡| C
    C --> G["ReportData → 검토"]
```

### S7. 검토·승인과 오버레이·LS-DYNA 카드 발행

| 단계 | 입력 객체 | 레이어·처리 모듈 | 출력 객체 | 저장 위치 | 실패 시 처리 |
| --- | --- | --- | --- | --- | --- |
| S7.1 검증·검토본 | `StageResult`, `GateDecision`, 독립 `ComparisonSet`, 입력 계보 | Domain `compare_rank` → Application 취합 → `ReportRenderer` | `RankSummary`, `ReportData`, 검토용 오버레이·CSV | `R/results/validation/`, `R/publish/` | 역전·동률·비교 불가를 구별. 필수 순위 자료 미판정은 승인 보류 |
| S7.2 승인 결정 | 고정 결과 해시, `RankSummary`, 게이트·파손 근거, 검토자/정책 | UI 또는 사전 승인 정책 → Application `ApprovalService` | `ApprovalDecision`, 승인 시 `ApprovedMaterialSet` | `R/publish/reviews/<decision_id>.json`, `R/publish/approved_material.json` | 권한·해시·기준 불일치, 보류·반려는 승인 카드 발행을 차단 |
| S7.3 발행 | `ApprovedMaterialSet`, `CardContext`, 확정 `ReportData` | `ReportRenderer` 및 `MatExporter` → `MaterialEncoder` | 승인 오버레이·CSV·`material.k`와 `ArtifactRef` | `R/publish/`의 `report.html`, `parameters.csv`, `metrics.csv`, `material.k` | 단위·MID·필드·참조 검증 실패면 발행 실패. 동일 승인 스냅샷으로 재시도 |
| S7.4 매니페스트·보관 | 발행 파일·승인 결정·부모 해시·입력 스냅샷 | Application 발행 조정 → 파일 저장소·`RunStore` | `RunManifest`와 발행 매니페스트, 선택 ZIP | `R/manifest.json`, `R/publish/manifest.json`, `archives/<run_id>.zip` | 파일과 해시가 맞을 때만 발행 매니페스트 커밋. 미완성 ZIP은 아카이브로 등록하지 않음 |

기본 `manual`은 밤새 검토용 리포트까지 생성하며 엔지니어의 수동 검토와 명시적 승인을 거쳐 최종 `material.k`를 발행한다. `preauthorized`는 사전 승인 범위와 필수 검증을 만족할 때 승인 기록부터 발행까지 무인 진행하는 옵션이다. 순위 판단 시 시편 간 차이가 **±3.0% 이내이면 '동률(Tie)'**로 처리하여 계측 불확도 및 수치해석 노이즈로 인한 역전 오판을 방지한다. 순위가 1순위이고 절대오차 5%는 도전목표다. 평가 대상 5대 핵심 지표는 **하중 기울기(강성), 최대 하중, 파손 에너지, 파손 응력, 파손 변위**다. 이 수치를 필수 게이트로 쓸지는 승인된 검증 프로필이 정한다.

```mermaid
flowchart LR
    A["StageResult · GateDecision"] --> V["ReportData · 검토 오버레이"]
    I["독립 ComparisonSet"] --> K["compare_rank → RankSummary"] --> V
    V --> B["ApprovalService → ApprovalDecision"]
    B -->|승인| C["ApprovedMaterialSet"] --> D["MatExporter → material.k"]
    C --> E["ReportRenderer → 승인 리포트 · CSV"]
    B -->|보류 · 반려| F["검토 기록 · 검토용 리포트"]
    D --> P["발행 매니페스트"]
    E --> P
```

### S8. 4점 굽힘 시험 추가

| 단계 | 입력 객체 | 레이어·처리 모듈 | 출력 객체 | 저장 위치 | 실패 시 처리 |
| --- | --- | --- | --- | --- | --- |
| S8.1 시험 등록 | 4점 지그의 내·외측 span, 하중 2점, 반력 합산 규칙 | Plugins `plugins/test_types/four_point.py` → `bootstrap.py`·Application `Registry` | `TestDefinition` 등록 `bending.4point@1` | 배포 리소스·소스, 프로젝트 제공 참조는 `inputs/fixtures/<fixture_id>/` | 버전·ID 중복이나 프로필 누락은 등록·컴파일 실패 |
| S8.2 실험 입력 접속 | `RecipeSpec`의 `test`·`cases`, `CaseSpec`, `ImportSpec` | `RecipeCompiler` → `TestDefinition.validate/profile`, S2 가져오기 | `MetricProfile`, `ObservationSet`, `RunPlan` | `recipes/`, `inputs/normalized/<dataset_id>/`, `R/snapshot/` | 내·외측 span 관계, 케이스·단위·시편, 목적함수의 지표 호환성 검사 |
| S8.3 모델 접속 | `CaseSpec`, `PackageSpec`, `MeshSpec`, 4점 출력 프로필 | `TestDefinition.setup` → S3 공통 메셔·`DeckBuilder` | `TestSetup`, `MeshResult`, `OutputRequest`·`OutputMapping`, `DeckRef` | `R/models/<model_id>/`, 솔버 잡 폴더 | 두 가압점 매핑·부호·세트 검증 실패면 덱 생성 차단. 새 채널은 어댑터 확장 후 등록 |
| S8.4 공통 평가 | `ObservationSet`, `DeckRef`, `MetricProfile` | 공통 솔버·`ResultReader`·평가 서비스 → S4의 최적화·게이트 경로 | 합산 반력 F–δ `SimulationResult`, `StageResult` | `R/results/stage1/` 및 `R/jobs/` | Mock 계약 테스트와 실 기준 덱 반력·강성 비교를 통과한 프로필만 운영에 등록 |

시험 플러그인의 삽입점은 **레시피의 시험 ID → `TestDefinition`의 검증·셋업·지표 프로필**이다. 새 물리 채널이나 카드가 필요한 경우 해당 솔버 어댑터도 바뀐다. 기존 F–δ 목적함수 또는 정적 Lock을 쓰려면 4점 프로필의 지표와 후속 단계 물성 계약이 맞는지 확인한다.

```mermaid
flowchart LR
    A["bending.4point@1"] --> B["Registry → TestDefinition"]
    R["RecipeSpec · CaseSpec"] --> C["RecipeCompiler"]
    B --> C
    C --> D["validate · profile → S2 ObservationSet"]
    C --> E["setup → S3 Geometry · MeshResult · DeckRef"]
    D --> F["공통 F–δ 평가 · 최적화"]
    E --> F --> G["StageResult · GateDecision"]
```

### S9. 검증 물성 기반 가상 검증 시험 및 설계안 비교

Stage 1(정적) 또는 Stage 2(동적)에서 검증 완료된 물성, 사용자가 직접 등록한 로컬 물성 카드(`library/materials/`), 또는 전사 **MatNexus 물성DB 플랫폼**에서 가져온 물성 카드를 단일/복수 선택하여 동일한 가상 시험 조건(3점/4점 굽힘, 소형 충격, 낙하 등)에서 솔버 해석을 수행하고, 설계안(재료 후보군) 간의 역학적 거동(F–δ 강성, 피크 하중, 에너지 흡수율, 파손 여부 및 마진)을 직접 비교·평가하는 시나리오다.

| 단계 | 입력 객체 | 레이어·처리 모듈 | 출력 객체 | 저장 위치 | 실패 시 처리 |
| --- | --- | --- | --- | --- | --- |
| S9.1 물성 카드 조회·선택 | 조회 쿼리, 선택된 물성 ID 목록 (Stage 1/2 완료, 로컬 라이브러리, MatNexus DB) | UI → Application `MaterialLibrary` / Infrastructure `MatNexusClient` | `Sequence[MaterialCardRecord]` (카드 본문, 모델 타입, 파라미터 스냅샷, 출처·검증 이력) | `library/materials/<mat_card_id>/` (로컬 캐시 및 메타데이터) | 네트워크 단절·인증 실패 시 캐시된 카드만 사용 가능 경고, 모델 호환성 불일치는 선택 차단 |
| S9.2 비교 조건 구성 | 선택 물성 카드 목록, 가상 시험 조건(`CaseSpec`), 패키지 지오메트리(`PackageSpec`), 메쉬(`MeshSpec`), 평가 지표 설정 | UI/CLI → Application `VirtualTestService` | `DesignStudySpec` (설계안 후보-조건 매트릭스, 비교 목적 지표) | `design_studies/<study_id>/study_spec.json` | 필수 지그/하중 조건 누락이나 메쉬 규격 오류 시 스터디 제출 차단 |
| S9.3 설계안별 덱 생성 및 해석 실행 | `DesignStudySpec`, `TestDefinition`, `ExecutionProfile` | `VirtualTestService` → Infrastructure `DeckBuilder` → `JobExecutor` (병렬/순차 실행) | 설계안별 `DeckRef`, `SimulationResult` 목록, 실행 로그 | `design_studies/<study_id>/results/<variant_id>/` | 특정 설계안 해석 발산/실패 시 해당 케이스는 오류 기록 후 나머지 설계안 해석 계속 진행 |
| S9.4 설계안 비교 분석 및 리포트 | 전체 `SimulationResult` 목록, 지표 산출 규칙, 기준 타깃(선택적 `ObservationSet`) | Application `VirtualTestService` → `ReportRenderer` | `DesignStudyResult`, 지표 비교표, F–δ / F–t 중첩 곡선, `comparison_report.html` | `design_studies/<study_id>/`의 `comparison_report.html`, `metrics_summary.csv`, `curves_overlay.csv` | 결과 파싱 실패 시 원시 로그 보존 및 오류 리포트 발행 |

```mermaid
flowchart LR
    subgraph S9_Sources["물성 카드 소스"]
        M1["Stage 1/2 결과\nLockedMaterialSet"]
        M2["사용자 등록 카드\nlibrary/materials/"]
        M3["MatNexus DB\nAPI Fetch"]
    end

    S9_Sources --> LIB["MaterialLibrary · MatNexusClient"]
    LIB --> REC["MaterialCardRecord 목록"]
    
    REC --> VTS["VirtualTestService"]
    COND["가상 시험 조건 · 지그 · 메쉬\nCaseSpec · PackageSpec"] --> VTS
    
    VTS --> SPEC["DesignStudySpec"]
    SPEC --> DECK["DeckBuilder → 설계안별 DeckRef"]
    DECK --> SOLV["JobExecutor (LS-DYNA / Mock)"]
    SOLV --> RES["설계안별 SimulationResult"]
    RES --> COMP["VirtualTestService 지표 추출 · 비교"]
    COMP --> REP["ReportRenderer\ncomparison_report.html · CSV"]
```

## 3. 전체 데이터 계보

```mermaid
flowchart TD
    A["원시 시험파일 · 장비 교정"] --> B["CurveSeries · CurveBand · InstrumentQC"]
    B --> C["ObservationSet · 선택 타깃"]
    C --> P["RunPlan · 실행 스냅샷"]
    R["RecipeSpec · ExecutionProfile · 앱/플러그인/솔버 빌드"] --> P
    G["PackageSpec · CaseSpec · 지그 · MeshSpec"] --> M["Geometry · MeshResult"]
    P --> M
    M --> D["Stage 1 후보 덱 · 원시 출력 · SimulationResult"]
    C --> E["Stage 1 F–δ 평가 · StageResult"]
    D --> E --> L["LockedMaterialSet"]
    L --> I["Stage 2 후보 덱 · 원시 출력 · SimulationResult"]
    M --> I
    C --> J["Stage 2 F–t 평가 · StageResult"]
    I --> J
    P --> W["RunCheckpoint · RunEvent"]
    W -.->|재개 시 완료 근거 재사용| I
    X["독립 낙하 시험·참조 덱 해석"] --> K["ComparisonSet → RankSummary"]
    E --> V["고정 결과 · GateDecision · ReportData"]
    J --> V
    K --> V
    V --> N["ApprovalDecision → ApprovedMaterialSet"]
    N --> F["LS-DYNA material.k"]
    V --> H["검토 오버레이 · CSV"]
    N --> H
    F --> Z["발행 매니페스트 · 선택 ZIP"]
    H --> Z

    %% S9 설계안 가상 검증 및 비교 경로
    subgraph S9_Path["S9 가상 검증 및 설계안 비교 흐름"]
        N -->|승인 물성 등록| LIB["MaterialLibrary"]
        USR["사용자 등록 카드"] --> LIB
        MNX["MatNexus 물성DB"] --> LIB
        LIB --> CARD["MaterialCardRecord 복수 선택"]
        CARD --> VTS["VirtualTestService (DesignStudySpec)"]
        M --> VTS
        VTS --> VJOB["설계안별 덱 및 해석 실행"]
        VJOB --> VRES["DesignStudyResult (비교 지표/곡선)"]
        VRES --> VREP["설계안 비교 리포트 (HTML/CSV)"]
    end
```

1. `snapshot/inputs.json`에 실행이 사용한 원본·정규화 데이터·fixture의 `ArtifactRef`를 기록한다. 정규화 메타데이터는 원본 SHA-256, 시편·조건·반복 ID, 단위·부호·필터·보간·QC·타깃 선택 설정을 담는다. 동일 원본에서 다른 정제 설정을 적용하면 계보는 같은 부모를 가리키되 출력 ID와 해시를 따로 저장한다.
2. 실행 스냅샷에 원본 레시피 ID·개정·SHA-256, 해석본 해시, 앱 빌드 ID, 플러그인 ID·버전, 솔버 빌드와 적용 프로필을 기록한다. 후보·케이스별 덱 및 시도 결과에 `run_id`, 단계 ID, `candidate_id`, `case_id`, `job_id`, 시도 번호를 남긴다.
3. 각 산출물의 직접 부모에 ID·SHA-256과 저장 위치를 연결한다. Stage 1 Lock은 `StageResult`와 게이트, Stage 2 덱은 Lock·메쉬·동적 후보, 승인은 고정 결과·검증·게이트, 카드에는 승인 물성·인코더 빌드·`CardContext`를 연결한다. 공통 매니페스트에서 아티팩트별 생산 모듈과 버전을 조회한다.
4. 승인 카드에서 역추적할 때 `publish/manifest.json` → `ApprovedMaterialSet`·`ApprovalDecision` → Stage 1/2 결과와 `RankSummary` → 후보 잡과 입력 스냅샷 순으로 확인한다. 바이트 해시 또는 기록된 구조의 표준 직렬화 해시를 사용하고 해시 범위를 명시한다. 보존 정책에 따라 빠진 원시 솔버 출력은 해시·사유를 남겨 추적 가능 범위와 재실행에 필요한 파일을 구분한다.

## 4. 데이터 객체 사전

불변은 **저장·커밋된 버전** 기준이다. 런타임 내부 조립물은 실행 계획에서 재구성할 수 있고, 값 변경은 새 버전 또는 새 객체로 기록한다. 파일을 함께 가리키는 객체의 참조에는 직접 부모와 해시를 연결한다.

| 이름 | 생성 모듈 | 소비 모듈 | 직렬화 형식 | 불변 여부 |
| --- | --- | --- | --- | --- |
| `ProjectManifest`, `Specimen`, `CaseSpec` | `ProjectService` | 컴파일러·시험 정의·가져오기 | `project.json` 및 참조 JSON | 초안 가변, 실행 참조 버전 고정 |
| `ExecutionProfile` | 설정 해석·`ProjectService` | 컴파일러·솔버/작업 실행기 | 머신 설정 및 실행 스냅샷 JSON | 실행본 불변 |
| `ArtifactRef` | 프로젝트 파일 저장소·출력 어댑터 | 컴파일러·파일 판독·매니페스트 | JSON 객체(ID·상대 경로·스키마·SHA-256) | 불변 |
| `ImportSpec`, `BandSpec` | 가져오기/시험 프로필 | `CurveImporter`·`build_band` | 메타데이터 JSON | 버전별 불변 |
| `CurveSeries` | `CurveImporter`·`ResultReader`·타깃 선택 | 밴드·평가·리포트 | CSV 및 단위·출처 JSON | 불변 |
| `CurveBand` | `build_band` | 타깃 선택·리포트 | 밴드 CSV 및 JSON | 불변 |
| `InstrumentQC` | 장비 반복 통계 계산 | `ProjectService`·검토 | `meta.json`의 QC 구역 | 불변 |
| `ObservationSet` | `ProjectService` | 목적함수·검증·리포트 | 메타데이터 JSON, 타깃/반복 CSV 참조 | 불변 |
| `RecipeSpec`, `RunRequest`, `RunPlan` | 레시피 편집·UI/CLI·`RecipeCompiler` | `RunService`·worker | YAML/JSON, 실행 스냅샷 JSON | 레시피 초안 가변, 저장 개정 및 실행본 불변 |
| `PackageSpec`, `MeshSpec` | 모델·프로젝트 설정 | 형상·메셔·컴파일러 | 프로젝트 또는 계획 JSON | 실행본 불변 |
| `TestDefinition`, `TestSetup`, `MetricProfile` | 시험 플러그인 | 컴파일러·형상·평가 | 정의는 등록 ID·버전, 셋업과 프로필은 JSON | 실행본 불변 |
| `ObjectiveSpec`, `GatePolicy` | 목적함수·검수 프로필과 컴파일러 | `evaluate`·`check_gate`·승인 | 레시피/실행 계획 JSON의 프로필 참조 | 실행본 불변 |
| `Issue` | 입력·환경·컴파일 검증 | UI/CLI·작업자 | 검증 응답 JSON, 실행 시 진단 로그 | 기록별 불변 |
| `Geometry`, `MeshResult` | `build_geometry`·`mesh_hexa` | UI 미리보기·`DeckBuilder` | 모델 JSON, 노드·요소 수치 배열 | 불변 |
| `ParameterSpec`, `ParameterSet`, `MaterialState` | 재료 모델·최적화 후보·Lock 병합 | 컴파일러·물성 인코더 | 모델/후보 JSON 또는 계획으로 재구성 | 값 객체 불변 |
| `SimulationCase`, `OutputRequest`, `OutputMapping` | 평가 서비스·시험 정의·덱 어댑터 | `DeckBuilder`·`ResultReader` | 계획·잡 시도 JSON | 불변 |
| `DeckRef`, `JobSpec`, `RawResultRef` | 덱 어댑터·평가 서비스·실행기 | 실행기·후처리·저장소 | 참조 JSON/DB, LS-DYNA 키워드·솔버 파일 | 시도별 불변, 잡 상태는 별도 가변 |
| `SimulationResult` | `ResultReader` | 목적함수·리포트 | 결과 JSON, 곡선 CSV | 불변 |
| `Candidate`, `Evaluation`, `CandidateEvaluation` | `Optimizer.ask`·`evaluate`·평가 서비스 | `DeckBuilder`·`Optimizer.tell`·결과 합성 | 후보/평가 JSON, 체크포인트 참조 | 불변 |
| `StageResult`, `GateDecision`, `LockedMaterialSet` | 평가 서비스·`check_gate`·단계 확정 | Stage 2·승인·리포트 | 결과·판정·Lock JSON 및 곡선 CSV | 불변 |
| `OptimizerState`, `RunCheckpoint` | `Optimizer.snapshot`·평가 서비스 | `OptimizerFactory.restore`·worker | 순번 기반 체크포인트 JSON | 커밋별 불변 |
| `RunState`, `RunEvent`, `RunSummary` | `RunStore`·`RunService` | worker·UI/CLI | SQLite 상태/이벤트, 조회 DTO | 상태 갱신, 이벤트 추가 전용, DTO는 조회 시점 값 |
| `ComparisonSet`, `RankSummary` | 검증 단계 입력 조립·`compare_rank` | 승인·리포트 | 검증 JSON, 순위 근거 CSV | 불변 |
| `ApprovalDecision`, `ApprovedMaterialSet` | `ApprovalService` | `MatExporter`·검토·이력 | 결정별 JSON, 승인 물성 JSON | 결정·승인별 불변 |
| `ReportData`, `CardContext`, `CardBundle` | 결과 조립·솔버 설정·`MaterialEncoder` | 렌더러·`MatExporter`·덱 생성 | 입력 참조 JSON, 키워드 텍스트 | 발행 대상 스냅샷 기준 불변 |
| `MaterialCardRecord` | `MaterialLibrary`·`MatNexusClient`·승인 물성 임포트 | `VirtualTestService`·`DeckBuilder` | 메타데이터 JSON 및 `card.k` 키워드 | 불변 |
| `DesignStudySpec`, `DesignStudyResult` | UI/CLI 설계안 비교 설정·`VirtualTestService` | 솔버 실행기·`ReportRenderer` | 스터디 설정 JSON, 비교 결과 JSON 및 CSV | 불변 |
| `RunManifest` | 파일 저장소·`RunStore` | 재개·검토·아카이브 | 실행 및 발행 매니페스트 JSON | 실행 메타데이터 세대 갱신, 커밋된 발행본 불변 |

`InstrumentQC`는 `CalibrationGroupId`, 특징량·단위·표본 수·CoV·판정·원본 참조를 보유한다. 장비 반복군 식별자는 프로젝트 메타데이터에 저장한다. `RunCheckpoint`는 아키텍처의 체크포인트 레코드에 부여한 이름이며 실행 지문, 순번, 다음 단계·배치, 완료 키, `OptimizerState`, 예산, Lock·게이트 참조를 가진다.
