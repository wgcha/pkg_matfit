# 단계 4 — LS-DYNA 어댑터·승인·리포트·발행 계약

시나리오 S3.3, S7. LS-DYNA 실행 파일·MPI가 없으므로 덱/카드는 golden 텍스트, 실행기는 가짜 솔버 스크립트로 검증한다. 포트·DTO는 [stage3-run.md](stage3-run.md) `ports.py` 것을 그대로 구현한다.

## 1. 파일별 공개 타입·함수

### `infrastructure/solvers/lsdyna/provider.py`
```python
class LsDynaProvider:  # SolverProvider, solver_ref = "lsdyna@1"
    def capabilities(self) -> SolverCapabilities  # tests: 3종, material_models: ("plastic_erosion@1",)
    def components(self, profile: ExecutionProfile) -> SolverComponents
```
`profile.executor`는 `"local_process"`만 지원. 클러스터(Slurm/LSF)는 `JobExecutor` Protocol 뒤에 둘 어댑터로 예약하고 구현하지 않는다(설계서 §11-1): 다른 값이면 `components`가 `INVALID_INPUT`.

### `deck.py` — `LsDynaDeckBuilder(DeckBuilder)`
`build(case, request, target)` 산출(모두 `target` = `jobs/<…>/attempt-<n>/` 또는 `models/<model_id>/`):
- `model.k`(메쉬·파트·지그·접촉·하중·출력; 모델 fingerprint가 같으면 `models/<model_id>/model.k` 한 번만 쓰고 공유), `material.k`(후보 재료, `MaterialEncoder` 출력), `main.k`:
```
*KEYWORD
*INCLUDE
<model.k 상대 경로, 슬래시, ≤ 78자; 넘으면 model.k를 잡 폴더에 복사>
*INCLUDE
material.k
*END
```
- (2026-12-31부터 굽힘의 LS-DYNA 덱은 요소·접촉·에너지 카드가 다르다: bend-deck-elements.md. 아래는 GPU Dyna 덱과 간이 소형충격 덱의 순서다.)
- `model.k` 키워드 순서(golden 고정): `*KEYWORD`, `*TITLE`, `*CONTROL_TERMINATION`(ENDTIM = `load.end_time_s`), `*CONTROL_TIMESTEP`(TSSFAC 0.9, DT2MS = `load.dt2ms_s`, 지정 안 함이면 0), `*DATABASE_RCFORC`(DT = punch/contact 채널 `sampling_dt_s`), `*DATABASE_RBDOUT`(DT), `*NODE`, `*ELEMENT_SOLID`, `*SECTION_SOLID`(SECID 1 시편 ELFORM 1, SECID 2 지그 ELFORM 1), `*PART`(층 PID 1..n: SECID 1, MID = `card_context.mid_map[layer.material]`; 지그 PID 101..: SECID 2, MID 1001..), `*MAT_RIGID`(지그 MID 1001.., RO/E/PR 강철 7.85e-9/2.1e5/0.3; 지지 `CMO=1, CON1=7, CON2=7`; 가압 `CMO=1, CON1=4(x,y 구속), CON2=7`; 충격 임팩터는 RO = 질량/메쉬 체적), `*SET_SEGMENT`(메쉬 세트 ID·이름 그대로), `*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE`(지그마다: SSID = `<jig>_surface`, MSID = 지지는 `specimen_bottom`, 가압은 `specimen_top`, SSTYP=MSTYP=0), `*DEFINE_CURVE`(속도 이력, 굽힘), `*BOUNDARY_PRESCRIBED_MOTION_RIGID`(가압 PID, DOF=3, VAD=0, LCID, SF = −velocity; 4점은 두 가압 PID 각각), `*INITIAL_VELOCITY_RIGID_BODY`(충격 임팩터 VZ = −velocity), `*END`.
- 고정 폭: `*NODE` = `i8,3e16.0(=16자),i8,i8`; `*ELEMENT_SOLID` = `eid(8) pid(8)` + 8 절점(각 8) 한 줄(10×8); 카드 필드 10자. 탭 금지, 줄 ≤ 80자, 숫자는 `format_field`. 주석 줄 `$#` 헤더 포함.
- 검사: `card_context.unit_system == REQUIRED_UNIT_SYSTEM`, `case.mesh.ok`, 모든 층 재료가 `mid_map`에 있음, ID가 필드 폭에 들어감 → 실패 시 `INVALID_INPUT`/`CARD_INVALID`.
- `OutputMapping`(이 모듈이 시험별로 만듦): `punch_force` ← rcforc, 가압 접촉 ID, z, sign −1(4점은 두 접촉 합산); `punch_displacement` ← rbdout, 가압 PID, z 변위, sign −1; `contact_force`/`impactor_displacement`는 임팩터. 곡선 `force_displacement`=(punch_displacement, punch_force), `force_time`=("time", contact_force). 채널 ID·부호는 실해석 인수 때 확정(설계서 §11), 현재는 이 규칙이 기준.

### `material_cards.py`
```python
def format_field(value: float | int | str, width: int = 10) -> str
class Mat024ErosionEncoder:  # MaterialEncoder, model_ref = "plastic_erosion@1", encoder_version = "lsdyna-mat024-erosion/1"
    def encode(self, state: MaterialState, ctx: CardContext) -> CardBundle
@dataclass(frozen=True, slots=True)
class DecodedCard: mid: int; title: str; keyword: str; values: tuple[tuple[str, float], ...]
def decode_cards(text: str) -> tuple[DecodedCard, ...]    # 단계 5 라이브러리 판독
def decoded_to_parameters(cards: Sequence[DecodedCard], mid_to_material: Mapping[int, str]) -> ParameterSet
```
- 재료마다 `sigma_y` 있음 → `*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE`(카드1 `MID RO E PR SIGY ETAN FAIL TDEL`, 카드2 `C P LCSS LCSR VP`, 카드3·4 EPS/ES 8개 0), 없음 → `*MAT_ELASTIC_TITLE`(`MID RO E PR DA DB K`). 제목 줄 = `title_prefix + material`.
- 침식 필드가 하나라도 있으면 `*MAT_ADD_EROSION`(카드1 `MID EXCL MXPRES MNEPS EFFEPS VOLEPS NUMFIP NCS`, 카드2 `MNPRES SIGP1 SIGVM MXEPS EPSSH SIGTH IMPULSE FAILTM`): `comp_pressure→MXPRES`, `comp_strain→MNEPS(음수)`, `tens_stress→SIGP1`, `tens_strain→MXEPS`, 나머지 0, `NUMFIP=1.0`, `NCS=1.0`. 없으면 이 키워드를 쓰지 않는다.
- `format_field`: 정수는 오른쪽 정렬; 실수는 `f"{v:.7g}"`부터 유효숫자를 줄여 10자에 맞추고 상대오차 ≤ 1e-4 유지, 불가 → `CARD_INVALID`. NaN/inf → `CARD_INVALID`.
- MID: `ctx.mid_map`의 모든 값이 `ctx.mid_range` 안, 중복 없음, 상태의 모든 재료가 매핑에 있음 → 아니면 `CARD_INVALID`. `unit_system` 검사.
- `CardBundle.sha256` = 텍스트 UTF-8 해시. 해석 덱 `material.k`와 발행 `publish/material.k`는 이 함수 하나로 만든다.

### `output.py` — `LsDynaResultReader(ResultReader)`
```python
def parse_rcforc(text: str) -> dict[tuple[str, int], np.ndarray]   # (master|slave, 접촉 ID) → (T, 4) [t, fx, fy, fz]
def parse_rbdout(text: str) -> dict[int, np.ndarray]               # 강체 PID → (T, 4) [t, dx, dy, dz]
```
지원 형식(ASCII, 최소 부분집합, fixture로 고정): rcforc 데이터 줄 `^\s*(master|slave)\s+(\d+)\s+time\s+(\S+)\s+x\s+(\S+)\s+y\s+(\S+)\s+z\s+(\S+)`; rbdout은 `time\s*=\s*(\S+)`로 시각, `rigid body\s+(\d+)`로 PID, 이어지는 `displacements:` 다음 수치 3개(x y z) 판독. ASCII 파일이 없으면 rcforc·nodout·rbdout 모두 MPP `binout*`에서 읽는다(rbdout은 `global_dx/dy/dz`). `read`: `OutputMapping` 채널별 시계열 → 부호·배율 → 시간 공통화(겹치는 시각 교집합, 선형 보간) → `CurveSeries`(mm, N, s). 파일 또는 엔티티 없음 → `MatfitError(OUTPUT_MISSING)`; 시각이 `end_time` 90% 전에 끝남 → `termination="error"`, `quality_flags=("early_termination",)`; `d3hsp`/`messag`에 `E r r o r   t e r m i n a t i o n` → `NUMERICAL_FAILURE`.

### `infrastructure/execution/local_process.py` — `LocalProcessExecutor(JobExecutor)`
- `submit`: `profile.solver_command` 자리표시 치환(`{input}`=`main.k`, `{ncpu}`, `{memory}`; `solver_mode="mpp"`면 명령에 `mpiexec -np {ncpu}` 포함은 프로필 책임) → `subprocess.Popen(cmd, cwd=잡 폴더, stdout=solver.stdout.log, stderr=solver.stderr.log, creationflags=CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW(Windows))`(12-14: 콘솔 창 없이, 트리 종료 `taskkill`도 `CREATE_NO_WINDOW`). `JobHandle(pid, started_utc)`. 시작 실패 → `FAILED`.
- `poll`: 실행 중이면 `RUNNING`; 경과 > `timeout_s` → 트리 종료 후 `FAILED(SOLVER_TIMEOUT)`; 종료 코드 0 → `FINISHED`; 로그에 라이선스 문자열(`profile`의 `license_patterns`, 기본 `"LICENSE"` + `"unavailable"`/`"No license"`) → `FAILED(LICENSE_UNAVAILABLE)`; 그 외 비0 → `FAILED(NUMERICAL_FAILURE)`. 종료 시 `done.json`(exit_code, 시각, pid) 기록.
- `cancel`/트리 종료: Windows `taskkill /PID <pid> /T /F`, POSIX `os.killpg`; 종료 확인(최대 10 s) 실패 → `UNKNOWN`.

### `application/approval_service.py`
```python
@dataclass(frozen=True, slots=True)
class ApprovalDecision: decision_id: str; run_id: str; mode: Literal["manual","preauthorized"]
    verdict: Literal["approved","held","rejected"]; reviewer: str; time_utc: str; reason: str
    result_hash: str; policy_id: str | None = None; warnings: tuple[str, ...] = ()
@dataclass(frozen=True, slots=True)
class ApprovedMaterialSet: run_id: str; decision_id: str; model_ref: str; unit_system: str
    parameters: ParameterSet; units: tuple[tuple[str, str], ...]; lock_ids: tuple[str, ...]
    result_hash: str; warnings: tuple[str, ...]
class ApprovalService:
    def record(self, run_id: RunId, decision: ApprovalDecision) -> ApprovalDecision
    def evaluate_preauthorization(self, run_id: RunId) -> ApprovalDecision   # worker가 실행 끝에 호출
    def frozen_result_hash(self, run_id: RunId) -> str
```
규칙: `decision.result_hash` ≠ `results/frozen_result.json` 해시 → `HASH_MISMATCH`. `approved` 조건: 실행 `succeeded|completed_with_warnings`, 모든 게이트 ≠ `stop`, `validation_required`면 모든 `RankSummary.status="evaluated"`; 미충족 → `APPROVAL_DENIED`(기록하지 않음). `held`·`rejected`는 언제든 기록. 기록: `publish/reviews/<decision_id>.json`; `approved`면 `publish/approved_material.json`(`ApprovedMaterialSet`: 최종 병합 파라미터 = baseline ← Lock ← Stage 2 최적), DB `approval_state`·`APPROVAL_RECORDED` 이벤트. 기본은 `manual`(설계서 §11-8): worker는 검토용 리포트까지만. `preauthorized`는 레시피 `publish.approval_mode`가 그 값이고 `preauthorization_policy` 프로필이 있을 때만; 조건 충족 → `approved`(reviewer `policy:<id>`), 아니면 `held`.

### `application/publish_service.py`
```python
@dataclass(frozen=True, slots=True)
class CurveOverlay: case_id: str; observed: CurveSeries | None; simulated: CurveSeries | None; band: CurveBand | None
@dataclass(frozen=True, slots=True)
class StageReport: stage_id: str; gate: GateDecision | None; best: CandidateEvaluation | None
                   candidates: tuple[CandidateEvaluation, ...]; summaries: tuple[tuple[str, MetricSummary], ...]
                   overlays: tuple[CurveOverlay, ...]
@dataclass(frozen=True, slots=True)
class ReportData: run_id: str; status_label: Literal["approved","review","partial"]; run_status: str
                  stages: tuple[StageReport, ...]; ranks: tuple[RankSummary, ...]
                  approval: ApprovalDecision | None; inputs: tuple[ArtifactRef, ...]; warnings: tuple[str, ...]
@dataclass(frozen=True, slots=True)
class PublishManifest: run_id: str; status_label: str; files: tuple[ArtifactRef, ...]
                       decision_id: str | None; result_hash: str; parents: tuple[ArtifactRef, ...]
class PublishService:
    def publish(self, run_id: RunId, archive: bool = False) -> PublishManifest
```
`ports.py` 추가: `ReportRenderer.render(data: ReportData, target: WorkspaceRef) -> Sequence[ArtifactRef]`, `MatExporter.write(approved: ApprovedMaterialSet, ctx: CardContext, target: WorkspaceRef) -> ArtifactRef`, `Archiver.write(run_id: str, target_rel: str) -> ArtifactRef`.
규칙: `status_label` = 승인 있음 `approved`, 종료 상태 succeeded/completed_with_warnings이고 승인 없음 `review`, 그 외 `partial`. 리포트·CSV는 항상. `material.k`는 `approved`이고 레시피 `outputs`에 `lsdyna_mat`이 있을 때만. 모든 파일 기록·해시 확인 뒤 `publish/manifest.json` 원자적 기록, `PUBLISHED` 이벤트. 같은 결과 스냅샷으로 다시 부르면 같은 바이트(시각은 매니페스트에만).

### `infrastructure/reporting/render.py` — `HtmlReportRenderer`
`report.html`: 자체 포함(외부 `src`/`href`/`<script>` 없음), 단계별 인라인 `<svg>` 오버레이(관측 `<polyline>`, 밴드 `<polygon>`, 해석 `<polyline>`, 축 눈금·단위 라벨), 상태 라벨(approved/review/partial), 게이트 사유, 5대 지표 표, 순위 표(비교 가능 쌍·역전·동률·미판정), 입력 해시. `parameters.csv` 열: `stage_id,candidate_id,is_best,key,value,unit,role`. `metrics.csv` 열: `stage_id,candidate_id,case_id,metric,unit,observed,simulated,rel_error_pct,verdict,r2,failure_match`. UTF-8, `\n`, 후보·키 정렬. 소재 하중을 읽었으면 `specimen_load.csv`도 쓴다([단계 33](stage33-specimen-load.md)).

### `infrastructure/reporting/mat_export.py` — `LsDynaMatExporter`
`write`: `ApprovedMaterialSet` → 모델 `resolve` → 솔버 components의 같은 `MaterialEncoder.encode` → `publish/material.k`. `unit_system` 불일치 `CARD_INVALID`.

### `infrastructure/reporting/archive.py` — `ZipArchiver`
`archives/<run_id>.zip`: `manifest.json`, `snapshot/`, `results/`, `publish/`, `logs/`, 잡 시도 폴더의 `main.k`·`material.k`·`*.log`·`done.json`(원시 대용량 출력 제외), 최상위 `hashes.json`(경로→sha256, 범위 "summary"). 임시 파일에 쓰고 `os.replace`; 완료 전 실패 시 등록 안 함. 전체 재실행용 아카이브는 범위 밖.

## 2. 공유 DTO
정의: `ApprovalDecision`, `ApprovedMaterialSet`, `ReportData`, `StageReport`, `CurveOverlay`, `PublishManifest`, `DecodedCard`, 포트 `ReportRenderer`·`MatExporter`·`Archiver`. 사용: 단계 1(`MetricSummary`, `RankSummary`, `GateDecision`, `ParameterSet`), 단계 2(`MeshResult`, `TestSetup`), 단계 3(`SimulationCase`, `DeckRef`, `OutputMapping`, `CardContext`, `CardBundle`, `MaterialEncoder`, `JobSpec`, `JobHandle`, `JobStatus`, `RawResultRef`, `ExecutionProfile`).

## 3. 필수 테스트

| 파일 | 확인 항목 |
| --- | --- |
| `tests/unit/test_lsdyna_deck.py` | small_pkg 3점 `model.k` = `tests/fixtures/lsdyna/three_point_small.k` golden 일치; 필수 키워드 존재·순서; 줄 ≤ 80자·탭 없음; `*NODE`/`*ELEMENT_SOLID` 열 폭; 4점 두 가압 PID, 충격 `*INITIAL_VELOCITY_RIGID_BODY`; 단위계 불일치 거부; `main.k` include 경로 |
| `tests/unit/test_material_cards.py` | 탄성(001)·탄소성(024) 선택; 침식 조건부, 인장/압축 필드 위치(MNEPS 음수); 모든 필드 10자; 큰/작은 수 포맷·불가 시 `CARD_INVALID`; MID 범위 밖·중복 거부; `decode_cards` 왕복 |
| `tests/unit/test_lsdyna_output.py` | rcforc/rbdout fixture 판독; 부호·합산; `force_displacement` 구성; 채널 누락 `OUTPUT_MISSING`; 조기 종료 플래그; Error termination → `NUMERICAL_FAILURE` |
| `tests/integration/test_local_process.py` | `tests/fixtures/fake_lsdyna.py`(rcforc/rbdout 생성, `--sleep`, `--child`, `--exit`, `--license-error` 옵션): 정상 `finished`+`done.json`; 타임아웃 → 자식 포함 트리 종료·`SOLVER_TIMEOUT`; 비0 종료; 라이선스 문자열 → `LICENSE_UNAVAILABLE`; cancel |
| `tests/integration/test_lsdyna_fake_run.py` | `lsdyna@1` + 가짜 솔버로 model_only와 Stage 1 1후보 실행 → `SimulationResult` 곡선 |
| `tests/unit/test_approval_service.py` | manual approved/held/rejected 기록; 해시 불일치 `HASH_MISMATCH`; gate_blocked 승인 `APPROVAL_DENIED`; 필수 검증 `not_evaluated` 승인 거부; preauthorized 충족/미충족 |
| `tests/unit/test_report_render.py` | HTML 파싱 가능·외부 참조 없음·`<svg>` 수 = 오버레이 수; CSV 헤더·행 수 |
| `tests/unit/test_mat_export.py` | `publish/material.k` 바이트 = 같은 상태의 해석 덱 `material.k` |
| `tests/integration/test_publish.py` | Mock 2단계 + manual 승인 → `publish` → `material.k`·매니페스트 해시 검증·ZIP `hashes.json`; 승인 전 publish → `review`, material.k 없음; gate_blocked → `partial`, material.k 없음; preauthorized 레시피 → 무인 승인·발행; 같은 스냅샷 재발행 바이트 동일 |

## 4. 완료 기준
```
.venv\Scripts\python.exe -m pytest tests/unit/test_lsdyna_deck.py tests/unit/test_material_cards.py tests/unit/test_lsdyna_output.py tests/unit/test_approval_service.py tests/unit/test_report_render.py tests/unit/test_mat_export.py
.venv\Scripts\python.exe -m pytest tests/unit tests/integration
```

## 5. 개정 (stage 4 구현 중 결정)

- `ReportData`에 `units`·`roles` 필드 추가(기본 `()`): `parameters.csv` 단위·role 열용.
- `approval_service.make_decision_id(time_utc, body)` 보조 함수 공개(결정 ID 생성 규칙 일원화). 결정 순서는 `publish/reviews/index.json`에 유지, 최신 결정이 유효.
- 사전 승인 정책 파일 위치: `config/profiles/preauthorization/<policy_id>.json` (`allow_warnings` 등).
- `PublishService.__init__`에 `remove_file`(선택) 추가: 보류·반려 후 재발행 시 이전 `publish/material.k` 제거. 매니페스트 파일은 `{"manifest", "published_utc"}`.
- `WorkerRuntime(after_run=...)`: 종료 실행에 대해 `evaluate_preauthorization` → `publish` 호출(`INVALID_STATE`는 무시). 취소·실패 실행도 `partial` 리포트를 쓰므로 `REPORT_WRITTEN`·`PUBLISHED` 이벤트가 실행 이벤트 뒤에 붙는다.
- 머신 프로필: 환경변수 `AP_PKG_MATFIT_MACHINE_PROFILE` JSON(`defaults`, `execution.<id>`, `limits`). 병합 builtin → machine defaults → machine execution → 프로젝트 설정 → 레시피 → 명시 override; `limits`(ncpu, max_parallel_jobs, job_timeout_s, max_attempts, license_max_retries)는 어느 override로도 올릴 수 없는 상한. 내장 `local_dyna`의 `solver_command`는 `[]`(경로는 머신 프로필에서).
- LS-DYNA 덱: 잡 폴더에 `deck_meta.json`(end_time_s 등, 리더의 조기 종료 판정용). `runs/<R>/jobs/...` 대상은 `model.k`를 `runs/<R>/models/m-<key12>/model.k`에 공유하고 상대 include(78자 초과 시 잡 폴더 복사). rcforc는 master 측 값을 쓴다.
- `local_process`: 시작 실패(실행 파일 없음) → `FAILED(NOT_FOUND)`. 재개 시 로컬 프로세스 생존 확인은 미구현(기존 재개 규칙 그대로).
- (독립 검증 반영) `ApprovalService.record`: `mode="preauthorized"` 결정은 레시피 `approval_mode=preauthorized`이고 `policy_id`가 레시피 지정 정책과 같을 때만 받는다(아니면 `APPROVAL_DENIED`); 그 `approved`는 정책 조건(정책 파일 존재·`allow_warnings`)도 다시 검사한다. 수동 `record`로 정책 승인을 위조해 우회할 수 없다.
- (독립 검증 반영) 리더가 `termination != "normal"`(조기 종료 등)을 돌려주면 `EvaluationRunner`는 그 결과를 평가에 쓰지 않고 `not_evaluated(OUTPUT_MISSING)`로 남긴다(설계서 §4 "조기 종료는 판정 불가").
- 반려·보류·결과 변경 뒤 재발행에서 `publish/material.k`는 지우지만 `publish/reviews/*`와 `approved_material.json`(승인 근거)은 보존한다. 이전 발행 매니페스트는 덮어쓴다(이력은 `PUBLISHED` 이벤트에만 남음).

## 6. 개정 (단계 5 진입 전 검증 후속)

- **사전 승인 정책 스냅샷**: `RunService.submit`이 사전 승인 레시피의 정책 파일(`config/profiles/preauthorization/<id>.json`)을 `runs/<R>/snapshot/preauthorization_policy.json`에 바이트 그대로 복사하고 `manifest.json`의 `preauthorization_policy: {policy_id, path, sha256}`로 해시를 고정한다(정책 없으면 `null`). 승인 평가·`record` 재검사는 스냅샷만 읽는다(해시 불일치·ID 불일치·없음 → `held`/`APPROVAL_DENIED`). 제출 뒤 프로젝트 정책 변경·삭제·생성은 그 실행에 영향 없음.
- **무효 승인 물성 처리**(§5 마지막 항목 대체): 발행 시 유효한 승인이 없는데(반려·보류·결과 변경) `publish/approved_material.json`이 있으면 바이트 그대로 `publish/reviews/<decision_id>.approved_material.superseded.json`으로 옮기고 원본은 지운다(`remove_file`). 매니페스트를 덮어쓰기 전 이전 것을 `publish/history/<seq:04d>_manifest.json`(1부터)으로 보존한다.
- **아카이브**: `publish/`는 `publish/manifest.json`과 그 `files`에 적힌 파일만 담는다(해시 대조, 다르면 `HASH_MISMATCH`). 무효본·이력·이전 결정 파일은 제외.
- **local_process**: 종료 코드 0이어도 덱 `OutputMapping` 채널의 출력 파일(`rcforc`·`rbdout`)이 하나라도 없고 로그가 `license_patterns`에 맞으면 `FAILED(LICENSE_UNAVAILABLE)`(재시도 가능). 라이선스 문구가 없으면 종전대로 `FINISHED`(리더가 `OUTPUT_MISSING`).
- **머신 경로**: `solver_command`는 내장 실행 프로필·머신 프로필(`defaults`, `execution.<id>`)에서만 받는다. 프로젝트 `config/profiles/execution/<id>.json`에 있으면 `FileProfileCatalog.execution`이 `INVALID_INPUT`(Issue path `solver_command`), `config/project_defaults.json` 어디든 있으면 `check_environment` Issue(`project_defaults.solver_command`), 레시피 어디든 있으면 `load_recipe_text`가 `INVALID_INPUT`(Issue path = 키 경로). `check_environment`는 카탈로그 오류의 `issues`를 그대로 돌려준다.
