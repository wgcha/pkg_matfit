# 개발 계획 (이슈 #1 아키텍처, #2 시나리오 기준)

원문 설계: [ARCHITECTURE.md](ARCHITECTURE.md), [SCENARIOS.md](SCENARIOS.md). 단계별 공개 계약은 [contracts/](contracts/)에, 결정은 [decisions.md](decisions.md)에 둔다.

## 전제

- 저장소는 비어 있었고 데모 소스(`C:/Users/wangi.cha/...`)는 이 머신에 없다. 따라서 데모 이관이 아니라 설계서의 계약을 새로 구현한다. 데모 TOML 이관기는 샘플이 생길 때 추가한다.
- 이 머신에는 LS-DYNA·MPI·라이선스가 없다. 모든 실행 경로는 결정적 Mock 솔버로 검증하고, LS-DYNA 어댑터는 덱·카드 텍스트 생성(golden 테스트)과 로컬 프로세스 실행기(가짜 솔버 스크립트로 시험)까지 구현한다. 실해석 인수는 M2 이후 현장 환경에서 한다.
- 범위는 아키텍처 로드맵 M1 전체와 M2~M4 중 솔버 없이 검증 가능한 부분이다.
- 이슈 #1 §11의 확정 결정 10가지(2026-12-08 갱신)를 기준으로 한다: Python 3.11 x64, `ton-mm-s-N-MPa` 고정, Stage 1 `*MAT_024`/001 · Stage 2 `*MAT_ADD_EROSION`(인장·압축 분리), 5대 지표, ±3% 동률, 라이선스 대기 재시도, 수동 승인 기본, MatNexus 로컬 등록 우선, 로컬 MPP/SMP, 단일 exe(개발)·InnoSetup(정식).

## 단계

| 단계 | 내용 | 시나리오 | 완료 조건 |
| --- | --- | --- | --- |
| 0 | 패키지 골격, pyproject, 문서, 계약, 결정 기록, 테스트 러너 | - | `pytest` 통과, 레이어 import 규칙 테스트 |
| 1 | Domain: 단위·`CurveSeries`·보간/겹침·`build_band`·CoV·`InstrumentQC`·특징량(강성·피크·충격량·상승시간)·재료 파라미터/`MaterialState`/`LockedMaterialSet`·목적함수 `evaluate`·`compare_rank`·`check_gate` | S2, S4.4, S4.5, S5.1, S7.1 | 도메인 단위 테스트(설계서 §9 1행) |
| 2 | 시험 정의(3점·소형충격·4점 플러그인), 지그 배치, 정렬 Hexa 메쉬(절점 공유, 세트, 품질, span 중앙 gap 0.01 mm, 초기 관통) | S3.2, S8.1 | gap·관통·Jacobian·ID 중복·span 대칭 fixture 테스트 |
| 3 | Application: Registry·bootstrap, 레시피 v1(YAML/JSON+스키마)·`RecipeCompiler`→`RunPlan`, LHS `ask/tell/snapshot/restore`, Mock `SolverProvider`, `RunStore`(SQLite·이벤트 순번·체크포인트), `RunService` submit/resume/cancel/status/events, worker, Stage 1→Lock→Stage 2, 게이트 `stop` | S1, S3.1, S4, S5, S6 | Mock 통합: 결정적 재실행, Lock 정적 필드 고정, Stage 2 게이트 실패 시 승인 카드 없음, 중단 후 재개 시 완료 잡 재사용·중복 제출 없음, 취소 |
| 4 | LS-DYNA 어댑터(덱 빌더, `*MAT` 인코더, 출력 판독기, 로컬 프로세스 실행기), `ApprovalService`, `ReportRenderer`(HTML 오버레이·CSV), `MatExporter`, 발행 매니페스트, ZIP 아카이브 | S3.3, S7 | 키워드 golden, 카드 MID·필드 폭 검사, manual/preauthorized 승인, 부분/정상 발행 |
| 5 | `MaterialLibrary`(로컬 카드·승인 물성 등록), `MatNexusClient` 포트+오프라인 캐시 스텁, `VirtualTestService` 설계안 비교 | S9 | 복수 카드 비교 리포트, 실패 설계안 격리 |
| 6 | CLI 전 명령, PySide6 UI(환경·모델·피팅·자동·리포트 페이지, 이벤트 브리지), PyInstaller 단일 exe spec(개발)·InnoSetup 스크립트 초안(정식) | S1, S6.5 | CLI 종료 코드 테스트, UI offscreen 스모크 |

각 단계는 계약 확정 → 구현 → 검증 순으로 진행하고, 테스트가 통과하면 단계별로 커밋·푸시한다.

## 남는 일(이 계획 밖)

- 실제 LS-DYNA/MPI 굽힘 1건·충격 1건 인수, 출력 채널 ID 확정(설계서 §11).
- 데모 TOML 이관기와 데모 위젯 재사용.
- MatNexus 실제 API 연동, 독립 낙하 비교용 완제품 참조 덱.
- 검증 담당자가 정할 값: 오차 분모, 동률 허용대, 파손 O/X 기준.
