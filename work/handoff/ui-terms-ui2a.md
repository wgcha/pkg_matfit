# ui-terms-ui2a 인수인계 (Impl-Frontend UI-2a)

- 브랜치 ui-terms/ui2a (기반 1e2c5f7), 작업 폴더 /home/user/wt/ui2a.
- 끝난 일: stage_page(단계 표 열 이름·콤보 값 LOCK_MODE_KO/GATE_POLICY_KO, 단계·실행 차례·계획 파일 문구), stage_pick, fit_page,
  auto_page(시작 시각은 현지 시각), monitor_page, run_panel, continue_dialog, lock_confirm, _recipe_picker, run_data 문구 교체. 관련 ui 테스트 문구 수정.
- 저장 값 유지: 콤보 itemData = auto/manual, stop/continue_with_warning, serial/parallel.
- 시험 상태: unit 기준선 5건(+ module_independence는 수정해 통과), integration 기준선 2건, ui는 타 담당 파일(material_*, v1_convert_dialog)·solver_profiles만 실패.
- 남은 일: 없음(범위 밖: ui/fit_keys.py의 '식별' 문구).
- 다음 명령: 세 디렉터리 테스트(PYTHONPATH=$PWD/src, 디렉터리별).
