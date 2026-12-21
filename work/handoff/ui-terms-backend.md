# ui-terms/backend 인수인계

## 끝난 일
- domain/labels.py 신규(공개 이름: RUN_STATUS_KO, MESSAGE_KO, APPROVAL_KO, GATE_OUTCOME_KO, GATE_POLICY_KO, GATE_REASON_KO, RANK_OUTCOME_KO, LOCK_MODE_KO, SEVERITY_KO, REPORT_STATUS_KO, ERROR_CODE_KO, label, error_text, internal_error) + tests/unit/test_labels.py
- 리포트 HTML(infrastructure/reporting/render.py) 한글화: 상태·승인·합격 판정·순위 비교·표 머리·경고 문장. 데이터 CSV 키/값은 그대로
- application/domain/infrastructure/plugins/worker/bootstrap 문자열 대체(규칙 기반 + 수작업), 내부 오류는 internal_error로 묶음
- GRADE_KO·LAYER_KO(domain/knowledge) 계약 표현으로 변경(UI가 자동으로 따라감)

## 남은 일
- (완료) 세 디렉터리 테스트: 기준선 실패 외 통과
- UI 담당: ui/view_models.py 가 labels를 가져다 쓰고, 서비스가 돌려주는 상태 값 "확정/재확정 필요/미확정"(PKG별 확정 상태)은 저장·비교 값이라 이번에 바꾸지 않음 → 화면 표시만 UI에서 바꿀 것

## 결정·발견
- "재확정 필요" 상태 값은 ui/combo_model.py 등이 == 로 비교하므로 서비스 쪽 값은 그대로 둠
- 게이트웨이(원격 HPC 게이트웨이)는 제품 용어라 유지. "객체가 아니다"(JSON 형식 오류)도 유지
- "S9 파생:" 은 v1 변환 때 저장되는 글자를 정규식이 읽으므로 유지

## 다음 명령
cd /home/user/wt/backend && find . -name __pycache__ -prune -exec rm -rf {} + ; for d in unit integration ui; do QT_QPA_PLATFORM=offscreen PYTHONPATH=$PWD/src /home/user/venv/bin/python -m pytest tests/$d -q -p no:cacheprovider; done

## 추가 발견
- domain/chit_mesh.py 메쉬 검사 문구("rig" 포함)는 recipe.json에 저장돼 계획 해시에 들어가므로 바꾸지 않음(UI가 표시할 때 바꿔야 함). GateReason detail("평가 없음")도 저장값이라 리포트 표시 때만 바꿈
- 범위 밖 테스트 문구만 수정: tests/ui/(case_loads_ui, lock_confirm, material_propose, material_table, recipe_split_ui, stage_model, stage_pick_advice, v1_convert_dialog), tests/integration/test_cli.py 등
