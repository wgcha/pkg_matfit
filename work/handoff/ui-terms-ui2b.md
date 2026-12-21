# UI-2b 인수인계 (ui-terms/ui2b)

## 끝난 일
- view_models: STATUS/APPROVAL/MESSAGE_LABELS = labels 재내보내기, describe_error = labels.error_text
- cli.py: 사전 4개 삭제 → domain/labels 사용. agent/messages.py: internal_error = labels.internal_error 재내보내기
- env_page·solver_profiles·report_page·library_page·widgets·theme·v1_convert·recent_projects·__main__ 문구 교체
- 테스트 문구 보정: material_propose/material_table/v1_convert_dialog 외 six_tabs·solver_profiles·ui_smoke·material_cards_ui·package_import_panel
- tests/unit/test_ui_error_text.py 추가(오류 창 형식)

## 남은 일
- 최종 세 디렉터리 전체 실행 결과 확인

## 결정·발견
- widgets.demo_banner는 run_data.DEMO_TEXT(UI-2a 소유)를 쓰지 않고 자체 DEMO_BANNER_TEXT를 쓴다.
- combo_tabs.state_tip의 상태를 화면 이름(다시 확정 필요)으로.
- tests/ui/test_lock_confirm.py::test_param_card_grade_marks는 widgets.GRADE_MARKS 변경('비물리'→'물리적으로 불가능', '한계에 붙음'→'한계에 닿음')으로 기대값 갱신 필요(UI-2a 소유 테스트라 손대지 않음).

## 다음 명령
cd /home/user/wt/ui2b && for d in unit integration ui; do QT_QPA_PLATFORM=offscreen PYTHONPATH=$PWD/src /home/user/venv/bin/python -m pytest tests/$d -q -p no:cacheprovider; done
