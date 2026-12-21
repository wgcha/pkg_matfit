# ui-terms/agent 인수인계

## 끝난 일
- agent/** 사람 문장·도구 title/description/속성 설명·서버 안내문(용어 대응표 포함) 교체
- agent_connect.py, cli.py 사람 출력(상태·승인·진행 기록·오류 표시명 한글, 개발 문서 번호 제거)
- 신규 agent/messages.py(internal_error·mode_ko·tier_ko), cli.py 안 작은 사전(_RUN_STATUS_KO 등; 통합 때 domain/labels로 교체)
- toolset 스냅샷은 description/title 비교 안 함 → 버전 0.6.0 유지, 스냅샷 파일 불변

## 시험 상태
- unit·integration·ui 모두 기준선 실패 외 통과(통합 1건은 문구 수정으로 해결)

## 남은 일
- 없음(통합 시 labels 교체, application/agent_policy 등 범위 밖 문구는 담당 확인)
