# 사용 시나리오별 화면 (Mock 솔버)

`tools/capture_screenshots.py`로 다시 만들 수 있다. 데모 프로젝트(합성 시험 곡선, Mock 솔버)로 실행한 화면이며 수치는 실제 재료값이 아니다.

| 시나리오 | 화면 |
| --- | --- |
| S1 환경 점검 | ![](S1_env_check.png) |
| S3 모델·덱 검증(model_only): 내장 3D 메쉬 뷰어·검사 배지 | ![](S3_model_mesh_check.png) |
| S3 xz 단면(층·지그·span·gap 치수) | ![](S3_model_section.png) |
| S4 Stage 1 개별 피팅 설정 | ![](S4_fit_stage1_setup.png) |
| S4 Stage 1 개별 피팅 완료 | ![](S4_fit_stage1_done.png) |
| S6 레시피 불러오기·검증 | ![](S6_auto_recipe_validated.png) |
| S6 실행 중(플로차트 진행·오버레이·수렴 이력) | ![](S6_auto_running.png) |
| S5·S6 2단계 원클릭 실행 완료 | ![](S5_S6_auto_two_stage_done.png) |
| S7 승인 전(KPI 카드·승인 스테퍼, 발행 버튼 비활성) | ![](S7_report_before_approval.png) |
| S7 승인·발행 완료 | ![](S7_report_approved_published.png) |
| S7 발행 리포트 HTML | ![](S7_report_html.png) |
| S9 물성 카드 라이브러리 | ![](S9_library_cards.png) |
| S9 설계안 비교 실행 | ![](S9_design_study.png) |
| S9 설계안 비교 리포트 HTML | ![](S9_comparison_report_html.png) |

발행된 카드 예시: [S7_material.k](S7_material.k).

화면이 없는 시나리오: S2 시험 데이터 가져오기는 CLI(`matfit data import`), S8 4점 굽힘 추가는 개발자 작업(플러그인 등록)이다.
