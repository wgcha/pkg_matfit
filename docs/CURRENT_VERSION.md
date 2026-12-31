<!-- 원문: GitHub issue #8 (wgcha/pkg_matfit) 사본. 사내 현재 버전 명세. -->
# AP PKG MatFit (`pkg_matfit`) 현재 버전 상세 기술 명세서 및 인수인계 문서

이 문서는 **AP PKG 가상시험 및 재료물성 자동 역추정 워크벤치(`pkg_matfit`)**의 현재 버전 아키텍처, 구현 기능, 알고리즘, 데이터 흐름, GUI 체계 및 문제 해결 이력을 다른 LLM 및 엔지니어가 완전히 이해하고 후속 작업을 진행할 수 있도록 작성되었습니다.

---

## 1. 프로젝트 개요 및 환경
- **프로젝트 명:** AP PKG MatFit (`pkg_matfit`)
- **목적:** 패키지(PKG) 3점 굽힘 및 소형 충격 시험 데이터를 기반으로 LS-DYNA 솔버와 연동하여 재료 물성(탄소성 `*MAT_024` 및 파손 `*MAT_ADD_EROSION`)을 자동으로 역추정하는 독립형 GUI 워크벤치.
- **실행 환경:**
  - OS: Windows 10/11 x64
  - 언어/런타임: Python 3.11 (설치 폴더의 `.venv`)
  - GUI 프레임워크: PySide6 (Qt for Python), Matplotlib
  - 표준 고정 단위계: **`ton-mm-s-N-MPa-mJ`** (설계 원칙상 절대 변경 불가)
  - 로컬 솔버: LS-DYNA R16 MPP (Intel MPI 2코어 기반, `dyna/run_lsdyna_mpp.bat` 연계)
- **주요 저장소 위치:**
  - 로컬 작업 경로: 사내 PC의 작업 폴더(경로는 공개 저장소에 적지 않음)
  - 원격: 사내 GitHub 저장소의 `origin/main`(주소는 공개 저장소에 적지 않음)

---

## 2. 시스템 아키텍처 및 계층 구조
본 시스템은 도메인 독립성과 테스트 용이성을 극대화하기 위해 엄격한 **Hexagonal Architecture (Ports and Adapters)**를 따릅니다:

```
src/ap_pkg_matfit/
├── domain/                  # [순수 도메인] 외부 의존성(Qt, DB, OS) 절대 금지
│   ├── units.py             # ton-mm-s 단위계 규격 및 상수
│   ├── materials.py         # ParameterSet, LockedMaterialSet, MaterialProps
│   ├── curves.py            # CurveSeries, CurveBand, 파손 판정(detect_failure), 지표 추출
│   ├── geometry.py          # Layer, RigidCylinder, FlexureGeometry, Geometry 빌더
│   ├── mesh.py              # mesh_hexa (정렬 육면체 자동 메셔), 메쉬 품질 검사(Jacobian, 종횡비)
│   ├── tests.py             # JigProfile, CaseSpec, LoadSpec, TestSetup
│   ├── optimization.py      # Candidate, SearchSpace, EvaluatedCandidate
│   └── objectives.py        # 5대 KPI 오차, R² 곡선 일치도, 가중합 손실함수(Loss)
├── application/             # [유스케이스 오케스트레이션]
│   ├── project_service.py   # 프로젝트 생성/로드, 케이스 추가/복제/삭제, 데이터셋 관리
│   ├── project_templates.py # 표준 템플릿(standard_2stage, bending_3point, chit_impact)
│   ├── recipe_compiler.py   # 레시피 YAML → 실행 계획(RunPlan, StagePlan) 컴파일
│   ├── run_service.py       # 실행 제출, 워커 제어, 상태 모니터링, 수동 Lock 확정(confirm_lock)
│   ├── pipeline.py          # 실행 파이프라인 (Stage Wave 스케줄링, 잡 제출, 게이트 평가)
│   ├── evaluations.py       # ModelBuilder (파라미터 기반 형상·메쉬·셋업 조립)
│   └── curve_table.py       # 시험 CSV 자동 감지 판독, 단위/부호 변환, 단조증가 트리밍
├── infrastructure/          # [인프라 및 어댑터]
│   ├── solvers/lsdyna/      # LS-DYNA 키워드 생성(deck.py), MPP binout/d3plot 판독(output.py, binout.py)
│   ├── execution/           # LocalProcessExecutor (NCPU 주입, MPI 서브프로세스 제어), LocalWorker
│   ├── storage/sqlite_runs.py # SQLite 기반 실행 상태, 지표, 잡 원장(Ledger) 영구 저장
│   └── files/               # 원자적 파일 I/O, 레시피 I/O, 프로필 카탈로그
├── plugins/                 # [도메인 플러그인]
│   ├── materials/           # plastic_erosion@1 (탄소성 및 인장/압축 파손 모델)
│   ├── optimizers/          # adaptive_lhs@1·@2·@3 (적응형 다라운드 LHS, @3 = 재중심·SRSM), lhs_search@1
│   └── test_types/          # bending.3point@1, bending.4point@1, impact.compact@1
└── ui/                      # [PySide6 GUI] 비즈니스 로직 작성 금지 (UI→Application 단방향 호출)
    ├── main_window.py       # 메인 윈도우 (6대 탭 스위칭, 신호 브리지)
    ├── stage_model.py       # 순수 UI 스테이지 절차 상태 모델
    └── pages/               # 6대 탭 화면 구현체
```

---

## 3. 핵심 기능별 구현 사양

### 3.1. 시험 데이터 등록 및 파손 후 비단조 구간 자동 트리밍
- **배경 문제:** DMA 3점 굽힘 시험 등에서 시편 파손 직후 변위가 뒤로 튕기는 역전 현상 발생 $\rightarrow$ `x는 엄격 증가여야 한다` 검증 오류 유발.
- **해결 로직 (`application/curve_table.py`, `ui/pages/test_data_page.py`):**
  - **인코딩/구분자 자동 감지:** UTF-8·UTF-16·CP949(한글)·CP1252(서유럽), 쉼표/세미콜론/탭/세로줄/공백 자동 판독. 단위 줄·유럽식 소수점·빈칸 처리는 MatNexus의 시험 CSV 읽기와 같은 규칙(`docs/contracts/data-table-reading.md`).
  - **열 및 단위 자동 추천:** `mm`, `N`, `msec`, `Stroke`, `Load` 등 헤더 패턴 매칭.
  - **단조 증가 경계(추천 끝점) 자동 계산:** 단위/부호 변환을 거친 후, 기록 전체에서 변위가 커지는 구간의 마지막 지점을 자동 검출(같은 값이 이어지는 행은 눈금 안에서 나눠 놓고, 하중을 풀며 뒤로 간 행은 뺌, `domain/record_axis.py`). (예: `240702_3PT_SI_span10mm_1.csv`의 경우 825점 피크 13.35 N $\rightarrow$ **826점 4.34 N(50% 하중 강하 충족 및 단조 증가 최종점)** $\rightarrow$ 827점 변위 역전 시작 감지).
  - **50% 하중 강하 검출 연동:** 826번 점 포함 시 `failure_observed = True`로 정상 파손 판정.
  - **GUI 미리보기:** 유효 구간은 실선, 잘려 나간 반동 구간은 점선으로 표시. 사용자가 스핀박스로 끝점 수동 조절 가능. 원본 CSV 파일과 SHA-256 해시는 손상 없이 보존.

### 3.2. 파라미터 기반 지오메트리 & 정렬 Hexa 메싱 및 LS-DYNA 덱 조립
- **치수/적층 기반 모델 생성 (`domain/geometry.py`, `domain/mesh.py`):**
  - 외부 CAD/Pre-processor 없이 길이, 폭, 층별 두께(`Layer`), 지그 스팬/반경/초기 갭(0.01 mm) 파라미터로부터 즉시 3D 형상 생성.
  - 구조화된 순수 육면체(Hexahedral) 요소로 자동 분할 및 Jacobian/Aspect ratio 자체 검사.
- **PKG 층수 (1~10층) 동적 구성:**
  - 사용자가 PKG 층수를 1~10층으로 자유롭게 변경.
  - 층별로 재료명, 두께(mm), 그리고 **재료 모델 선택지**를 독립 지정:
    - `자동 (기본)`: 레시피 파라미터에 따라 자동 결정
    - `탄성 (MAT_001)`: `*MAT_ELASTIC` (비피팅 고정 층)
    - `탄소성 (MAT_024)`: `*MAT_PIECEWISE_LINEAR_PLASTICITY` (항복응력 $\sigma_y$ 필수)
    - `탄소성 + EROSION`: MAT_024에 `*MAT_ADD_EROSION` 결합
- **LS-DYNA 키워드 덱 빌더 (`infrastructure/solvers/lsdyna/deck.py`):**
  - `*CONTACT_AUTOMATIC_ONE_WAY_SURFACE_TO_SURFACE` + 옵션 카드 A·B·C 자동 생성(GPU Dyna 덱은 `*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE`).
  - 층은 완전 적분 요소 ELFORM -1(기본) 또는 1점 적분 + 아워글래스 제어.
  - 가압 지그에 `*BOUNDARY_PRESCRIBED_MOTION_RIGID` 부여.
  - `model.k` (형상/메쉬/접촉/경계)와 `material.k` (후보 물성 파라미터 카드)를 분리하여 `main.k`로 인클루드하는 고속 해석 구조.

### 3.3. 시험 연동 해석 시간 자동화
- **3점 굽힘:**
  - $t_{\text{end}} = \frac{\delta_{\text{test\_end}}}{v_{\text{punch}}}$
  - 등록된 시험 곡선의 마지막 변위(예: 0.3173 mm)와 가압 속도(100 mm/s)를 연동하여 LS-DYNA `*CONTROL_TERMINATION` 시간을 자동 산출 (3.173 ms).
- **소형 충격:**
  - 충격체 조건 확장: 반경 $R$, 초기속도 $v_0$, 질량 $m$, 재질(강체, Steel, Al, Urethane, 사용자 정의 탄성체) 지원. Urethane 변형체 쉘 적용 시 Hourglass 제어 카드 자동 삽입.
  - Thetis 충격 CSV의 시험 시간폭 + 초기 갭(0.01 mm) 주행 시간을 합산하여 해석 시간 자동 결정.

### 3.4. 물성 역추정 최적화 알고리즘
- **목적함수 (`domain/objectives.py`):**
  - $R^2$ 형상 오차 + 5대 KPI (초기 강성, 최대 하중, 파손 에너지, 파손 응력, 파손 변위) 상대오차 가중합.
- **적응형 라틴 하이퍼큐브 탐색 (`adaptive_lhs@1`):**
  - 예산을 다단계 라운드로 분할 (예: 12회 $\rightarrow$ 6, 3, 3).
  - 라운드 종료 시 최적 후보가 경계 10%에 접하면 해당 방향으로 범위를 자동 확장/이동(log 비율 스케일, 최대 2회 제한).
  - 내부 안정 수렴 시 최적점 주변으로 공간을 축소(Zoom-in) 탐색.
- **`adaptive_lhs@2`:** @1 규칙에 더해
  - 상위 20%(최소 2점)가 퍼진 범위로 차원별 축소(폭 = 1.5×범위, 현재 폭의 25~75%): 둔감한 변수는 넓게, 민감한 변수는 좁게.
  - 최선 후보의 모든 지표가 통과이고 라운드 개선이 2% 미만이면 남은 예산을 쓰지 않고 조기 종료.
  - @1 레시피·재개 상태는 그대로 동작.
- **`adaptive_lhs@3` (적응형 탐색 체크 시 기본, 계약 stage15):** @2에 더해
  - 초기점 1회 해석의 지표비(시험/해석)를 변수 공간으로 환산(굽힘 강성·최대하중 지수 1, 충격 최대하중 0.45)해 예측 최적점이 상자 안쪽 절반 밖이면 DOE 전에 상자를 옮기고 새 중심을 확인 평가(ρ 판정, 최대 2단계). 지표비 5배 초과는 멈추고 입력 확인 요청. 사용자 지정 범위는 제안만.
  - DOE 중 최선점이 가장자리면 SRSM 패닝(폭 유지, 이동 방향 반전 시 진동 감쇠 축소).
  - 진행은 모니터 "탐색 범위" 이벤트 한 줄로 표시.

### 3.5. 다단계 직렬/병렬 Stage 파이프라인 및 Lock 확정
- **다중 케이스 지원:** 한 프로젝트 내에 3점 굽힘(`bend_a_front`), 4점 굽힘, 소형 충격(`impact_a_30`) 케이스를 동시에 등록/관리.
- **병렬 Stage (동시 실행):**
  - `parallel: true`로 설정된 Stage는 선행 Stage와 동일한 **실행 묶음(Wave)**으로 그룹화되어 최적화 라운드를 동기화 진행하며, 후보 해석을 워커 풀에 병렬 제출.
- **수동/자동 Lock 확정 모드 (`lock_confirmation`):**
  - `auto`: Stage 1 통과 시 자동으로 물성을 고정하고 Stage 2로 진입.
  - `manual`: Stage 1 완료 후 `awaiting_lock` 상태로 일시 정지. 엔지니어가 결과를 검토하고 GUI의 **`[결과 확정 → 다음 Stage]`**를 눌러야 진행.

---

## 4. GUI 체계 및 6대 탭 구성

프로그램 실행: `run_gui.bat` (또는 `AP_PKG_MatFit_GUI.lnk`)

1. **`1. 환경` 탭:**
   - 실행 프로필 선택 (로컬 LS-DYNA R16 MPP 기본값), 최근 프로젝트 열기(최대 10개 기록).
   - **고급 서브탭:** 작업당 코어 수(`ncpu`), 최대 동시 작업 수 설정 및 레시피 영구 저장. 적응형 탐색(`adaptive_lhs`) 활성화 체크박스.
2. **`2. PKG·지그 모델` 탭:**
   - 공통 PKG 치수(길이, 폭), 층수(1~10층), 층별 두께 및 재료 모델 설정.
   - 시험 종류(3점/4점/충격) 선택에 따른 지그 치수(스팬, 충격R, 질량, 속도 등) 편집.
   - `[모델 생성]`(고친 치수 자동 저장)으로 즉시 `model.k` 갱신. 3D 메쉬 및 단면 뷰어.
3. **`3. 시험 케이스·데이터` 탭:**
   - 케이스 추가/복제/삭제.
   - 시험 파일(CSV)을 고르면 자동 미리보기, 인코딩/구분자/열 단위 매핑, 추천 끝점이 기본(그래프·칸으로 조정) → `[데이터 등록]`.
4. **`4. 해석 계획` 탭** (하위 탭 `[최적화 | 가상검증]`, 4·5·6번 탭의 하위 탭은 함께 바뀜):
   - **최적화:** 다단계 Stage 절차 편집기: 직렬 연결(Lock 이어받기), 병렬 연결(독립 동시 실행), 피팅 대상 파라미터, 평가 횟수, 게이트 기준 설정.
   - `[저장]`(자동 검증), `[이 계획으로 실행]`(저장·검증·제출 후 5번 탭으로). 행을 골라 `[선택 Stage만 실행]`(그 Stage만 담은 레시피로 실행).
   - **가상검증:** 설계안(PKG + 재료 키별 재료카드 덮어쓰기) × 시험 케이스를 정하고 `[가상검증 실행]`. 조합 미확정 칸은 제외로 보이고 링크로 2. 모델 조합 현황에 간다. 해석 수는 배경 미리보기로 계산, 설정은 자동 저장.
5. **`5. 실행·진행 상황` 탭:**
   - **최적화:** 실행 목록(진행 중·끝난 실행, 최신순, 가상검증 실행 제외)에서 골라 보기, `[이어서 실행]`.
   - 실시간 라운드 수렴 그래프, 최적 파라미터 트래커.
   - 직렬/병렬 파이프라인 플로차트 상태 시각화.
   - 수동 모드 시 `[결과 확정 → 다음 Stage]` 버튼 활성화.
   - **가상검증:** 가상검증 실행 목록, 설계안 × 케이스 진행 격자, 칸별 잡 로그, `[취소]`·`[재개]`(실패·취소·미실행 칸만).
6. **`6. 결과·리포트` 탭:**
   - **최적화:** 최종 시험 vs 해석 곡선 오버레이 비교. 확정된 재료 카드(`*MAT_024`, `*MAT_ADD_EROSION`) 검토 및 HTML 카드 리포트 발행.
   - **가상검증:** 케이스 × 설계안 지표 표(최대 하중·시험 최대·차이·초기 강성·상태)와 고른 케이스의 겹친 곡선(시험 데이터 = 회색 점선).

---

## 5. 알려진 문제 및 해결 기록 (Troubleshooting Log)

1. **폰트 경고 (`findfont: Font family 'NanumGothic' not found`):**
   - 시스템에 없는 나눔고딕 강제 호출 제거, 윈도우 기본 폰트(`Malgun Gothic`)로 동적 폴백 매핑 완료.
2. **LS-PrePost `endcurve` 판독 에러:**
   - 곡선 종료 주석 토큰 필터링 로직 추가 완료.
3. **스냅샷 해시 불일치 (`HASH_MISMATCH`):**
   - 모델 치수 갱신 후 제출 시, 워커가 새로 컴파일하지 않고 제출 당시 원자적으로 동결된 스냅샷 플랜을 그대로 읽어 실행하도록 수정 완료.
4. **시험 데이터와 해석 하중의 10배 차이 (`image-2.png` 사례):**
   - 시편 두께($h$)의 3제곱에 비례하는 굽힘 강성 특성상, 실리콘 단일 시편(약 0.2 mm)을 기본 템플릿의 2층 복합재(0.5 mm)로 해석하면 하중이 약 15배 과대 계산됨. 모델 탭에서 시편 층수를 1층, 실제 두께로 입력하여 해결.

---

## 6. 테스트 및 검증 현황
- **전체 테스트 스위트:** 총 **505개 테스트 전원 통과** (`pytest -q`)
  - 단위 테스트: `tests/unit/` (도메인 수학, 메셔, 단위계, 적응형 LHS 등)
  - 통합 테스트: `tests/integration/` (로컬 솔버 실행, 2단계 파이프라인, Lock 상호작용 등)
  - UI 테스트: `tests/ui/` (PySide6 가상 화면, 다이얼로그, 케이스 매니저 등)
- **아키텍처 규칙 검증:** `test_module_independence.py` 통과 (UI 계층의 프로젝트 파일 직접 쓰기 금지 등 규칙 준수 확인).
