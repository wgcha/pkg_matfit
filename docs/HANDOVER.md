# 이관 안내: 계산 로직 현황과 다듬을 곳

사내로 옮겨 다듬을 사람이 먼저 읽는 문서다. 무엇이 검증됐고 무엇을 아직 믿으면 안 되는지, 어디를 고치면 되는지를 적는다. 기준 시점은 2026-12-08, `main`(PR #3 병합 직후)이다.

관련 문서: 설계 [ARCHITECTURE.md](ARCHITECTURE.md), 시나리오 [SCENARIOS.md](SCENARIOS.md), 계획 [PLAN.md](PLAN.md), 결정 기록 [decisions.md](decisions.md), 단계별 계약 [contracts/](contracts/).

## 1. 한 줄 요약

뼈대(데이터 흐름, 통계·지표, 메쉬, 물성 고정, 재개, 승인·발행)는 테스트와 독립 검토로 확인했다. 역추정의 품질을 좌우하는 두 가지, **최적화기**와 **실제 LS-DYNA 연동**은 아직 약하거나 검증되지 않았다. 지금 나오는 물성값은 설계에 쓰면 안 된다.

## 2. 검증된 부분

단계마다 구현과 별도로 검토자가 코드를 읽고 손계산·장애 주입으로 확인했다. 테스트는 `pytest` 402개다.

| 영역 | 확인한 내용 | 코드 | 테스트 |
| --- | --- | --- | --- |
| 곡선 통계 | 공통 구간 보간, 밴드(평균·min·max·표본 표준편차), CoV = 100×s/\|평균\|, 평균≈0·표본<3은 판정 불가 | `domain/curves.py` | `tests/unit/test_curves.py`, `test_cov_qc.py` |
| 5대 지표 | 강성, 최대하중, 파손에너지(사다리꼴 적분, mJ), 파손응력(3점 3FL/(2bh²), 4점 3F(L−Li)/(2bh²)), 파손변위. 손계산과 일치 | `domain/curves.py` | `test_metric_summary.py` |
| 충격 특징량 | 충격량 ∫F dt, 상승시간 10–90%, 접촉시간 | `domain/curves.py` | `test_impact_features.py` |
| 순위 판정 | \|A−B\|/max(A,B) ≤ 0.03이면 동률, 역전·비교 가능 쌍·미판정 구분. 경계값 포함 확인 | `domain/objectives.py` | `test_compare_rank.py` |
| 게이트 | `stop`/`continue_with_warning`, 필수 지표가 빠지면 통과시키지 않음 | `domain/objectives.py` | `test_gate.py` |
| 물성 고정(Lock) | 정적 필드 해시, 범위 밖 값 변조 감지, 정적·동적 키 겹침 차단, Stage 2 덱 입력에 같은 값이 들어가는지 재확인 | `domain/materials.py`, `application/evaluations.py` | `test_materials_lock.py`, `tests/integration/test_run_two_stage.py` |
| 메쉬 | 정렬 Hexa, 접합층 절점 공유, ID 유일, scaled Jacobian > 0, span 대칭, span 중앙 gap 0.01 mm(오차 1e-12 이내), 초기 관통 없음 | `domain/geometry.py`, `domain/mesh.py` | `test_mesh_hexa.py`, `test_mesh_checks.py` |
| 재개·멱등성 | 제출 직후·tell 직후·체크포인트 기록 후 DB 커밋 전에 강제 중단해도 중복 제출·중복 반영 없음, 결과 바이트 동일 | `application/pipeline.py`, `infrastructure/storage/sqlite_runs.py` | `tests/integration/test_crash_points.py`, `test_determinism.py` |
| 승인·발행 | 수동 승인 없이는 `material.k` 없음, 결과가 바뀌면 이전 승인 무효, 승인 근거 보존 | `application/approval_service.py`, `publish_service.py` | `tests/integration/test_publish.py` |
| `*MAT` 카드 | `*MAT_024`/`*MAT_001`, `*MAT_ADD_EROSION`(인장 SIGP1·MXEPS, 압축 MXPRES·MNEPS) 필드 위치와 10자 폭을 매뉴얼 기준으로 확인. 덱과 발행 카드가 같은 인코더 | `infrastructure/solvers/lsdyna/material_cards.py` | `test_material_cards.py`, `test_lsdyna_deck.py` |

## 3. 약한 부분과 다듬는 방법

우선순위 순이다.

### 3.1 최적화기가 단순하다 (효과 가장 큼)

- 현황: `plugins/optimizers/lhs_search.py`는 seed 고정 LHS로 범위 안을 고르게 찍고 그중 최선을 고른다. 찍은 점 주변을 좁혀 가지 않는다. 해석 30회로는 파라미터 정밀도가 낮다.
- 다듬기: `Optimizer` 계약(`ask/tell/snapshot`, `OptimizerFactory.restore`)은 그대로 두고 새 플러그인을 추가한다. 권장 순서는 (1) 범위 축소 반복(LS-OPT의 Sequential with Domain Reduction과 같은 발상: 배치마다 최선점 주변으로 범위를 줄임), (2) RBF/Kriging 대리모델 후보 제안. 대리모델이 고른 최종 후보는 실제 솔버로 다시 평가한다(설계서 §4).
- 추가 위치: `plugins/optimizers/<새 파일>.py` + `bootstrap.py` 등록 1줄 + 재개·경계 테스트(`tests/unit/test_lhs_search.py`를 본보기로).

### 3.2 실제 솔버로 검증된 적이 없다

- 현황: 모든 실행 검증은 `infrastructure/solvers/mock.py`(닫힌 형태의 보·스프링 수식)를 상대로 했다. LS-DYNA 쪽은 덱·카드 텍스트 생성과 프로세스 실행기까지만 가짜 솔버 스크립트로 시험했다.
- 가장 어긋나기 쉬운 곳: `infrastructure/solvers/lsdyna/output.py`. rcforc/rbdout 판독은 합성 fixture 형식 기준이다. 실제 파일의 열 구성, 채널 ID, 부호(rcforc는 master 측 사용), 시간 기준을 실파일로 맞춰야 한다.
- 그다음 확인할 것: 접촉 초기화(지지 원통 최상점과 시편 하면이 gap 0으로 맞닿아 있음), 굽힘의 준정적 조건(에너지 비·질량 스케일링 기준은 아직 기록만 하고 판정하지 않음), 덱이 실제 솔버에서 오류 없이 도는지.
- 방법: 결과를 이미 아는 굽힘 1건을 `local_dyna` 프로필로 돌려 수작업 강성·피크와 비교한다. 그다음 충격 1건. 설계서 §9 "LS-DYNA 어댑터 및 실해석 인수" 행이 기준이다.

### 3.3 지표 정의 일부가 임시다

| 항목 | 현재 규칙 | 문제 | 고칠 곳 |
| --- | --- | --- | --- |
| 강성 | 0 < F ≤ 0.2·F_max 구간 최소제곱, 원점 (0,0) 강제 포함 | 초기 유격(toe)이 있으면 낮게 나옴(검산 예: 실제 100 → 94.7) | `domain/curves.py`의 강성 계산. 토 보정 또는 원점 제외 |
| 파손점 | 피크 후 50% 하중 강하 직전의 첫 전역 피크 | 하중이 평탄하게 유지되다 파손되는 곡선에서 변위·에너지가 작게 나옴 | `domain/curves.py`의 `detect_failure` |
| 에너지 적분 | 곡선 시작점부터 | 곡선이 x>0에서 시작하면 0부터가 아님 | 같은 파일 |
| 상대오차 분모 | 관측값 | 검증 담당자 확정 필요 | `domain/objectives.py`의 `evaluate` |
| 동률 허용대 | 0.03 | 확정값(이슈 #1 §11-7) | 변경 불필요 |

### 3.4 시험 모델 단순화

- 프로젝트 템플릿(`application/project_templates.py`)은 표준 2단계(정적 굽힘 Lock → CHIT, 패키지 `pkg_pop` 공용), 3점 굽힘, CHIT 세 가지다. 간이 소형충격(`impact.compact@1`) 템플릿은 2026-12-14 사용자 요청으로 뺐고, 시험 유형은 예전 프로젝트 호환용으로 남겼다.
- 소형충격(`plugins/test_types/compact_impact.py`)은 3점 지지에 초기속도 강체 임팩터를 얹은 형태다. 실제 지그와 다르면 플러그인의 `setup`과 지그 프로필을 고친다.
- 지그 치수(반지름 1.0, span 10.0), gap 허용차 1e-4 mm는 fixture 값이다. 실제 값은 `resources/profiles/`의 지그 프로필 또는 프로젝트의 `config/profiles/`에 둔다. 표준 굽힘 gap 0.01 mm는 코드에서 강제한다.
- 관통 검사는 절점 기준이다. 지그 위치가 메쉬 꺾임선에서 벗어나게 되면 면–면 검사를 추가한다(`domain/mesh.py`의 `check_mesh`).
- 낙하 시험은 "검증된 완제품 참조 덱을 받아 평가" 범위이며 덱 입력은 아직 없다. 순위 검증은 프로젝트 케이스의 `comparison_group`으로 묶는다.

### 3.5 운영·실행기

- 로컬 실행기(`infrastructure/execution/local_process.py`)는 `taskkill /T`로 트리를 종료한다. 부모가 먼저 끝난 고아 MPI 자식은 못 잡는다. Windows Job Object 적용이 남았다(설계서 §7).
- 재개 시 살아 있는 이전 솔버 프로세스의 PID 신원 대조는 하지 않는다.
- 자동으로 띄운 worker는 기본 idle 종료가 없어 계속 떠 있다(프로젝트당 하나). `matfit worker --max-idle S`로 직접 띄우면 제한할 수 있다.
- 솔버 로그는 UTF-8로 읽는다. cp949 한글 로그는 깨지지만 라이선스 판별 정규식은 ASCII라 영향이 없다.
- 취소 요청 확인이 폴링마다 전체 잡을 읽는다. 잡 수천 개 규모에서는 느려진다(`application/pipeline.py`의 `_cancel_requested`).

### 3.6 하지 않은 것

- PyInstaller 단일 exe와 InnoSetup 설치본의 실제 빌드(`packaging/`의 스펙은 정적 검사만).
- MatNexus 카드 개정 확인(등록한 카드의 최신판 알림). 카드 찾기·받기는 단계 31([계약](contracts/stage31-matnexus.md)), 시험 데이터 가져오기는 단계 32([계약](contracts/stage32-matnexus-curves.md))에서 됨. 실제 서버 접속은 사내 확인이 필요하다.
- 데모 TOML 레시피 이관기, XLSX 시험 데이터.
- 전체 재실행용 아카이브(현재 ZIP은 요약 범위).

## 4. 사내 환경에서 실행하기

```powershell
pymanager exec -V:3.11 -m venv .venv          # Python 3.11 x64 (py -3.11 도 가능)
.\.venv\Scripts\python.exe -m pip install -e ".[dev,ui]"
.\.venv\Scripts\python.exe -m pytest          # 약 3~4분
.\.venv\Scripts\matfit-gui.exe --project D:\proj
.\run_gui.bat --project D:\proj                # 같은 GUI(저장소 .venv 사용)
```

LS-DYNA 없이 흐름을 보려면 실행 프로필 `mock_test`를 쓴다. Mock·합성 데이터 결과는 실제 물성이 아니다.

실제 솔버 경로는 머신 프로필에서만 받는다(프로젝트 설정·레시피에 쓰면 오류). 보통은 GUI로 등록한다.

- **GUI 등록**: 1. 환경 > 하위 탭 "솔버 실행 프로필"(`ui/pages/solver_profiles.py`). 목록(프로필·종류 SMP/MPP/Mock·출처 내장/등록·상태 명령 설정됨/미설정/파일 없음·명령 요약)과 [등록...]·[수정...]·[삭제](내장 id의 머신 덮어쓰기는 [초기화])·[이 프로필 사용]. 등록 대화상자는 프로필 ID(영소문자·숫자·`_`), 종류, 솔버 .exe/.bat/.cmd, MPP .exe면 mpiexec, 코어·메모리·최대 동시 작업 수를 받고 명령을 자동으로 만든다: 배치 → `cmd /c <bat> i={input}`, SMP exe → `<exe> i={input} ncpu={ncpu} memory={memory}`, MPP exe → `<mpiexec> -localonly -np {ncpu} <exe> i={input} memory={memory}`("명령 직접 편집"으로 한 줄에 인자 하나씩 고칠 수 있음). 파일이 없으면 한 번 경고하고 다시 [저장]하면 그대로 저장. 1번 탭의 실행 프로필 콤보도 이 목록(내장 + 등록 + 프로젝트 전용)으로 채운다.
- **저장 API**: `ExecutionProfileStore` 포트(`application/ports.py`) = `FileProfileCatalog.list_execution_profiles / save_machine_execution / delete_machine_execution / machine_execution_entry`. `execution.<id>`에 병합 저장(임시 파일 + `os.replace`), `defaults`·`limits`·다른 항목은 보존. 내장에 없는 새 id는 종류에 맞는 내장(`local_dyna`/`local_dyna_mpp`)의 solver_ref·executor·license_patterns 등을 복사해 저장한다.
- **머신 프로필 위치**: `AP_PKG_MATFIT_MACHINE_PROFILE`(지정했는데 파일이 없으면 오류) → 없으면 `%APPDATA%\ap_pkg_matfit\machine_profile.json`(APPDATA가 없으면 `~/.ap_pkg_matfit/`, 사용자 설정과 같은 폴더; 파일이 없으면 "머신 프로필 없음"). worker 프로세스는 같은 환경을 물려받아 `build_app`에서 같은 규칙으로 같은 파일을 읽는다. 시험은 `tests/conftest.py`가 APPDATA를 임시 폴더로 바꾸고, 캡처 스크립트도 작업 폴더로 돌린다.
- **코어 수 전달**: 로컬 실행기는 솔버 프로세스 환경에 `AP_PKG_MATFIT_NCPU=<프로필 ncpu>`를 항상 넣는다(기존 환경 상속). 배치는 이 값으로 `-np`를 정한다.
- **사내 MPP 배치**: `dyna/run_lsdyna_mpp.bat`(ANSYS v252 LS-DYNA R16.1 MPP, Intel MPI, ASCII·CRLF). 인자를 그대로 솔버에 넘기고(`i=main.k`), `-np %AP_PKG_MATFIT_NCPU%`(기본 2), 메모리는 배치 안 `memory=230m` 고정. 내장 `local_dyna_mpp`에 명령이 없으면 카탈로그가 이 배치를 찾아(`bootstrap`이 `default_mpp_batch()` → frozen 실행 파일 옆 `dyna/` 또는 저장소 루트) `["cmd","/c","<배치 절대경로>","i={input}"]`로 쓴다. 못 찾으면 미설정 그대로. 이 PC에서는 LS-DYNA가 없어 실제 실행은 검증하지 않았다.
- 환경 점검은 `cmd /c <배치>` 형태면 배치 파일 존재를, 아니면 첫 요소(실행 파일 또는 PATH)를 확인한다. 캡처 10a·10b(`MATFIT_CAPTURE_ONLY=solver`), 시험 `tests/unit/test_machine_profile_store.py`, `tests/ui/test_solver_profiles.py`.

JSON으로 직접 쓰는 형식(위 파일 또는 환경 변수로 지정한 파일):

```json
{
  "execution": {
    "local_dyna": {
      "solver_command": ["C:\\LSDYNA\\ls-dyna_smp_d.exe", "i={input}", "ncpu={ncpu}", "memory={memory}"]
    }
  },
  "limits": { "max_parallel_jobs": 2 }
}
```

```powershell
$env:AP_PKG_MATFIT_MACHINE_PROFILE = "D:\matfit\machine_profile.json"
```

`{input}`은 덱 파일, `{ncpu}`·`{memory}`는 프로필 값으로 바뀐다. MPP는 `solver_command`를 `mpiexec ...` 형태로 쓴다. `limits`는 레시피나 실행 요청으로 높일 수 없는 상한이다. 설정 후 GUI 환경 탭 또는 `check_environment`에서 `local_dyna`가 통과하는지 본다. 라이선스 부족은 `license_patterns` 정규식으로 로그에서 판별해 `license_wait_s` 간격으로 `license_max_retries`회까지 재시도한다(`resources/profiles/execution/local_dyna.json`).

### 4.1 GUI 6탭 (단계 7)

| 탭 | 하는 일 | 서비스 호출 |
| --- | --- | --- |
| 1. 환경 | 프로필 선택·환경 점검, 솔버 실행 프로필 등록·수정·삭제(하위 탭), 최근 프로젝트(고정 항목 위 + 최근 10개, 이름·경로·없는 경로 회색 "(없음)", 열기·고정/고정 해제·목록에서 제거·없는 경로 정리), 템플릿 4종으로 [새 프로젝트 만들기](위치(상위 폴더, 기본 = 지금 프로젝트의 상위) + ID → `위치\ID` 폴더를 만들고 그 안에 생성, 위치 끝 이름이 ID와 같으면 그 폴더를 씀, 비어 있지 않거나 이미 프로젝트·프로젝트 안 위치는 거절, 만들 폴더 미리보기). 고급: 작업당 코어·최대 동시 작업 수(프로젝트 덮어쓰기), 적응형 탐색(`adaptive_lhs@1`) 체크, [설정 저장] 하나로 실행 설정 + (레시피를 골랐으면) 레시피 최적화기 반영 | `check_environment`, `user_settings`, `project_folder.target_dir`·`make_dir`, `project_templates.create_project`, `save_execution_overrides`, `save_recipe` |
| 2. 모델(시편 설계 / 3점굽힘 / 소형충격 / 테이프 정적) | 시편 설계는 PKG·테이프 시편 두 쪽(두 종류가 있을 때만 단추가 보임). PKG: 길이·폭, 층 1~10(이름·두께·재료 키·재료 모델 자동/MAT_001/MAT_024/+EROSION), 시험 종류별 지그 치수(0 = 프로필 기본), 충격체 재질, 케이스별 속도·질량, 3점굽힘 위치 조건(조건 = 케이스: 앞/뒤·굽힘선 along_width/along_length·스팬 이동 span_offset_mm·피팅 기준 = role fit) → [모델 생성](고친 치수를 자동 저장한 뒤 model_only 제출), 3D·xz 단면. 테이프 시편(`CouponEditor`): DCB·ENF 치수·판과 테이프 재료, 옆면 그림, 재료 표는 PKG와 함께 씀(`MaterialTable.set_view`), [초기값 추정]. 테이프 정적은 §4.4 | `update_package`(PKG·시편), `App.specimens`(ID 변경·복사·삭제, 단계 41), `set_jig_overrides`(종류별 통째 교체), `set_impactor`, `update_case`, `submit(model_only)` |
| 3. 시험 케이스·데이터 | 케이스 추가·복제·삭제, CSV(UTF-8·UTF-16·CP949·CP1252, 쉼표·세미콜론·탭·세로줄·공백) 판독(파일을 고르면 자동 미리보기), 열·단위·부호 매핑, 끝점 = 추천 끝점이 기본(스핀박스·그래프 클릭으로 조정), 유효 구간 실선·잘린 구간 점선·파손점, [데이터 등록] 시 종료 시간 자동 | `preview_table`, `import_table`, `add_case`/`copy_case`/`delete_case` |
| 4. 해석 계획 | 하위 탭 [최적화 | 가상검증](4·5·6번이 함께 바뀜, `MainWindow.mode`·`ui/modes.py`). **최적화**: 레시피를 고르면 자동으로 불러와 검증. Stage 표 편집(시험·케이스·키·평가 횟수·게이트·직렬/병렬·Lock 출력/참조·Lock 확정), Wave 미리보기, [저장](저장 + 자동 검증, 결과는 버튼 옆 배지·검사 카드), [이 계획으로 실행](저장 → 검증, 오류면 멈춤 → 제출 → 5번 탭으로 이동해 그 실행 선택), [선택 Stage만 실행](행을 고르면 켜짐, 앞 Stage Lock 참조 행은 꺼짐 → `recipes/_fit_<stage>.yaml`). **가상검증**(`VerifyPlanPanel`): 설계안 표(이름·PKG·재료·해석 수), 설계안별 재료카드 덮어쓰기(카드 고르기 창, 가져오기 없음), 시험 케이스 체크·조합 확정 상태(링크 → 2. 모델 조합 현황), 실행 프로필, 해석 n회(배경 미리보기 400 ms 디바운스), [가상검증 실행]. 설정은 400 ms 뒤 자동 저장(구조 오류 없을 때) + 실행 때 저장 | `ui/stage_model.py` → `save_recipe` → `validate_recipe` → `submit`, `stage_waves`; `VerifyService.preview`·`save_study`·`submit` |
| 5. 실행·진행 상황 | **최적화**: 실행 목록(가상검증 실행 제외, 진행 중·끝난 실행 최신순, 시작 시각·레시피·종류·상태; 고르면 그 실행을 보여 주고 이벤트를 처음부터 이어받음), 플로차트(같은 Wave는 한 열에 세로로), 오버레이·수렴·최적 파라미터, [취소]·[이어서 실행], `awaiting_lock`일 때 [결과 확정 → 다음 Stage]. **가상검증**(`VerifyRunsPanel`): 가상검증 실행 목록(`v-MMDD-nn`), 설계안 × 케이스 진행 격자(칸 두 줄·색), 칸 잡 로그, [취소]·[재개] | `list_runs`, `events`, `stage_table`, `confirm_lock`, `resume`; `VerifyService.runs`·`grid`·`cell_events` |
| 6. 결과·리포트 | **최적화**: 리포트(KPI·오버레이·승인·[물성 카드 내보내기]=발행). 탭을 열면 실행 목록·상태 자동 갱신(새로고침 버튼 없음, 가상검증 실행 제외). **가상검증**(`VerifyResultPanel`): 실행 고르기, 케이스 × 설계안 지표 표(최대 하중·시험 최대·차이·초기 강성·상태), 고른 케이스의 겹친 곡선(시험 = 회색 점선). 옛 '설계안 비교 카드'·'설계안 비교' 하위 탭은 단계 19 B에서 지웠다(S9 백엔드·CLI는 남음) | `VerifyService.result`·`cell_curves` |

- 버튼 정리(2026-12-11): 연달아 누르던 버튼은 하나로, 누를 필요 없던 버튼은 자동으로, 이름은 결과가 보이게. 자동 저장은 값 변경 400 ms 뒤(디바운스) — CHIT 인터페이스(`ChitPanel._interface_changed`), 가져온 패키지 연결·장착면·배치(`PackageImportPanel._form_changed`, [모델 생성] 때도 저장). 4번 탭 레시피 선택은 `RecipePicker.picked`(목록·찾아보기·경로 입력 Enter/포커스 이탈). 메인 창 `StagePage.plan_submitted` → `MainWindow.show_run`, `AutoPage.run_selected` → `attach_run(run_id, 0)`.

- 화면 캡처: `.venv\Scripts\python.exe tools\capture_screenshots.py` → `docs/screenshots/current/`(Mock 데모, offscreen).
- 사용자 설정(최근 프로젝트·고정 프로젝트 `pinned_projects`·적응형 체크)은 `%APPDATA%\ap_pkg_matfit\settings.json`. 시험·캡처는 `AP_PKG_MATFIT_SETTINGS`로 임시 파일을 쓴다.
- 최근 프로젝트: 표시 도우미는 `ui/recent_projects.py`(1번 탭 카드·자동 열기 공용). 상단 헤더 메뉴는 사용자 요청으로 뺐다(카드에서 열기·고정·제거·정리). project.json이 없는 폴더는 최근 목록에 기록하지 않는다. `--project`를 생략하면 현재 폴더가 프로젝트면 그것, 아니면 최근 목록에서 project.json이 있는 가장 최근 프로젝트, 없으면 현재 폴더. 캡처 09a(`MATFIT_CAPTURE_ONLY=recent`), 시험 `tests/ui/test_recent_projects.py`. `matfit gui`는 항상 `--project`를 넘기므로 자동 열기는 `run_gui.bat`/`python -m ap_pkg_matfit.ui`에서만 적용된다.
- matplotlib 폰트는 설치된 것만(`Malgun Gothic` → `맑은 고딕` → `DejaVu Sans`), 수식 눈금은 DejaVu Sans(U+2212 글리프).
### 4.2 CHIT 시험기 화면 (단계 8, 계약 `contracts/stage8-chit.md` Q6)

- 2. 모델 탭 → 하위 탭 "소형충격"(CHIT)(`ui/pages/chit_panel.py`, 계산 없는 보조는 `ui/chit_model.py`).
  - ① 시험기 가져오기·역할: `.k` 가져오기 또는 [대역 시험기 사용](`App.standin_rig`). 파트 표(PID·이름·요소·절점·bbox·출처·역할 콤보: 고정/대체/제외, 바꾸면 즉시 `rigs.set_roles`), 인터페이스(충격 축·장착 파트·중심·하중 측정 → 값을 바꾸면 400 ms 뒤 자동 `rigs.set_interface`, 저장 버튼 없음), 판독 경고, 최신 확정본 `rig_fixed.json`의 제외·삭제 보고. 메쉬 없는 요약본은 "메쉬 없음 — 검토만 가능, 실행 불가" 배지.
  - ② 지그·PCB·팁: [새 시험 레시피](초안), 하중(압축/굽힘)·면(front/rear), 지지 L/R·받침판·PCB·패키지 위치·팁·메쉬 크기 파라미터. 케이스 질량·속도는 기존 케이스 하중 표 그대로.
  - [미리보기 생성](`rig_recipes.generate`, QThread, 약 0.6 s) → 3D(고정 시험기 회색 = `rigs.scene` 실제 경계면, 메쉬 없으면 bbox 상자 / 생성 파트 색, 범례, 충격 방향 화살표, 시험기 표시·생성 파트만 확대·분해 보기·장착면 쪽 시점), 메쉬 검사 표. [시험 레시피 확정](QThread, 약 1 s): 미리보기가 최신이 아니면 생성·검사부터 하고(같은 QThread 도우미로 연달아), 검사 실패면 확정하지 않고 실패 항목을 보인다 → ③ 확정 목록(해시·시각·조건·연결 케이스). 확정 뒤 값을 바꾸면 "미확정 변경".
- 4. 해석 계획 › 최적화: chit 케이스가 있으면 "CHIT 케이스 ↔ 시험 레시피" 표(`link_rig_recipe`). 미연결은 "✕ 미연결 — 검증 오류", 최신이 아닌 해시는 "새 확정본 있음".
- 캡처 08a~08g(`MATFIT_CAPTURE_ONLY=chit`로 CHIT 장면만). 시험: `tests/ui/test_chit_panel.py`, `tests/ui/test_chit_model.py`.
- 남은 일: 케이스 연결 해제 API가 없어 화면에서도 해제 불가(다른 확정본으로 바꾸기만). 제외·삭제 보고는 확정 전에는 볼 수 없다(미리보기 API 없음). 분해 보기·장착면 쪽 시점은 표시 전용이다.
- 터미널 점검 스윕 `tools/chit_sweep.py`(GUI 없이 4조건 × 파라미터 변화, 표는 스크립트 안 `PARAMS`):
  ```powershell
  .venv\Scripts\python.exe tools\chit_sweep.py --work D:\chit_sweep                     # 형상·메쉬·검사(약 1.5분, 130건)
  .venv\Scripts\python.exe tools\chit_sweep.py --work D:\chit_sweep --stage deck --quick # + 레시피 확정·LS-DYNA 덱
  .venv\Scripts\python.exe tools\chit_sweep.py --work D:\chit_sweep --stage run --quick --rig D:\rig\chit.k --profile local_dyna_mpp --timeout-s 1800
  ```
  `<work>\<시각>\report.md`(요약·findings, 시험기 경로·치수·재료값 없음 — 이슈에 붙이기용)와 `report.json`(전체). 종료 코드 0 통과 / 1 실패·finding / 2 스크립트 오류. `--conditions comp-front,bend-rear`, 출력이 깨지면 `$env:PYTHONIOENCODING="utf-8"`. 대역 시험기(v3, CHIT 표준 5파트)는 판독 경고가 없다. deck·run 단계는 케이스당 약 25 MB(확정 스냅샷과 덱의 model.k)를 쓰므로 전체(130건)보다 `--quick`·`--conditions`를 권장. 시험: `tests/integration/test_chit_sweep_tool.py`.

### 4.3 가져온 패키지 `.k` (단계 9, 계약 `contracts/stage9-package-import.md`)

- 2. 모델 탭 → PKG → "만드는 방법: 상세 모델 가져오기(패키지 .k)"(`ui/pages/package_import_panel.py`). [패키지 .k 가져오기] → 요약·판독 경고, 파트 표(원본 재료, 재료 연결 콤보: 최적화 재료 키 또는 "원본 카드 유지"), 장착면(자동 + 6방향, 면적·세그먼트 수), 회전(90°)·오프셋, 3D(장착면 주황). 연결·장착면·배치는 바꾸면 400 ms 뒤 자동 저장(적용 버튼 없음, [모델 생성] 때도 저장), 저장 뒤 시험 레시피는 다시 확정해야 한다. [PKG 저장]으로 PKG만 저장할 수 있다.
- 시험기(CHIT) 탭 ② "패키지" 콤보로 새 초안의 패키지를 고른다(적층/가져온 모델). 설계안별 패키지는 4. 해석 계획 › 가상검증 설계안 표의 PKG 칸에서 고른다(단계 19 B, 옛 6번 설계안 비교 화면 대신; CLI `matfit study run`의 JSON `variants[].package_id`는 그대로).
- CLI: `matfit package import PATH --id ID`, `matfit package links ID PID=KEY|PID=keep ...`, `matfit package place ID --mount -z --rotation 90 --offset-x 0.5`.
- 백엔드: 판독 `infrastructure/solvers/lsdyna/package_reader.py`(SHELL·BEAM·TSHELL·DISCRETE·`*INCLUDE`·tet10 거부), 카드 재번호 `package_writer.py`, 도메인 `domain/package_import.py`(장착면 검출·국소 좌표·재번호 순위), 서비스 `application/package_import.py`(원본은 `inputs/packages/<id>/`에 보관, 해시 = 원본 sha256 + 연결·장착면·배치). 가져온 패키지는 CHIT 전용(3점 굽힘·소형충격은 `INVALID_INPUT`).
- 검증은 합성 모델(`tests/fixtures/package_models.py`, 가상 치수·가상 물성)과 Mock으로만 했다. Mock은 부피 가중 E·ν의 한 층으로 근사한다. 캡처 11a·11b(`MATFIT_CAPTURE_ONLY=pkgimport`), 시험 `tests/unit/test_package_import_domain.py`, `tests/integration/test_package_import_chit.py`, `tests/integration/test_design_study_packages.py`, `tests/ui/test_package_import_panel.py`.
- 실제 사내 파일에서 확인할 것: 단위(ton-mm-s 가정, 다르면 판독 경고만), 장착면 자동 검출(솔더볼 끝면이 평면 허용 오차 안에 있는지 — 아니면 허용 오차 지정), 지원하지 않는 접촉 세트 유형(5·6·7은 버리고 경고), `*MAT` 긴 형식·`*PART_COMPOSITE`, eosid/tmid가 있는 파트(현재 `INVALID_INPUT`), 큰 모델의 판독·미리보기 시간(경계면 전부 그림).

- 남은 일: 패키지에서 뺀 재료의 baseline 키가 남아 있으면 model_only가 Mock에서 `CARD_INVALID: MID 매핑 없음`(1층 패키지 등). baseline 키를 지우는 API가 없다(`set_baseline`은 병합만). 지그·하중 화면은 종류별로 첫 케이스의 덮어쓰기 값을 보여 주고 적용하면 그 종류 전 케이스를 같은 값으로 바꾼다.

### 4.4 테이프 정적 시험 DCB·ENF (단계 27, 계약 `contracts/stage27-tape-static.md`·`stage27b-coupon-tab.md`·`stage27c-tape-tab.md`)

- 상태: 시편 저장 → 시험 레시피 확정 → 케이스·데이터 → 피팅 → 승인·발행이 화면·CLI·에이전트 도구에서 Mock으로 끝까지 된다(`tests/ui/test_tape_e2e.py`, `tests/integration/test_tape_template.py`). 가장 빠른 확인은 템플릿 `tape_static`으로 새 프로젝트를 만들어 바로 실행하는 것이다.
- 화면: 2. 모델 → "테이프 정적"(`ui/pages/tape_panel.py`, 지그 칸 `tape_jig_editor.py`, 도식·옆면 `ui/tape_jig_diagram.py`·`tape_model.py`). 3점굽힘과 같은 흐름(`ui/pages/method_flow.py`)을 쓴다. 시편 설계 탭의 [초기값 추정]은 `ui/pages/tape_estimate.py`(단추는 `material_table.py`)다.
- 계산: 형상·메쉬·하중 `domain/tape_*.py`, 확정본 `application/tape_recipes.py`(저장·확정 공통 부분은 `method_store.py`), 변수 판정과 추정 `application/tape_fit.py`, 덱 `infrastructure/solvers/lsdyna/tape_deck.py`.
- 실제 LS-DYNA로는 아직 돌리지 않았다. 계약 stage27-tape-static §9의 확인 항목(하중 부호, 판의 강성 등)을 먼저 본다. 덱은 `tools/tape_static_decks.py`로 만든다.
- 테이프 시편의 가상검증, 장비가 휜 양의 보정, 듀폰 시험과 속도 계수는 이번에 하지 않았다. 연한 점착제의 모드 II 값은 ENF로 정하기 어렵다고 알리고 입력값을 쓴다.
- 캡처 48(시편 설계)·49(테이프 정적)·50(추정·변수·결과): `MATFIT_CAPTURE_ONLY=coupon`·`tape`·`tape-fit`.

## 5. 코드 읽는 순서

1. `docs/contracts/README.md`: 레이어 규칙, 단위(ton-mm-s-N-MPa), 해시·ID, 오류 코드.
2. `domain/`: 순수 계산. numpy와 표준 라이브러리만 쓴다. 여기가 "계산 로직"이다.
3. `application/evaluations.py`와 `pipeline.py`: 후보 → 덱 → 잡 → 판독 → 평가 → tell 한 바퀴. Stage 1, Stage 2, model_only, 설계안 비교(S9)가 같은 실행기를 쓴다.
4. `infrastructure/solvers/`: `mock.py`와 `lsdyna/`. 같은 `SolverProvider` 계약이다.
5. `bootstrap.py`: 플러그인·구현 등록이 전부 여기 있다.

레이어 의존 규칙은 `tests/unit/test_layering.py`가 강제한다. `domain`에 파일·프로세스·Qt·SQLite를 들이면 테스트가 실패한다.

기능을 더할 때 바꾸는 곳은 설계서 §5 표와 같다. 새 시험은 `plugins/test_types/`, 새 재료모델은 `plugins/materials/` + 솔버 인코더, 새 최적화기는 `plugins/optimizers/`, 그리고 `bootstrap.py` 등록 1줄이다.

## 6. 확정이 필요한 값 (검증 담당자)

- 상대오차 분모와 시험 조건별 가중.
- 파손 O/X 기준과 파손점 정의.
- 강성 구간 정의(토 보정 여부).
- 지그 실제 치수와 gap 허용차, 메쉬 품질 한도.
- 5%/10% 기준을 필수 게이트로 쓸지(현재는 프로필 값).
- LS-DYNA 출력 채널 ID·부호(실해석 인수 때).
