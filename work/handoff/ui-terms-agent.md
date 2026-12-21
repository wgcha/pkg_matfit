# ui-terms/agent 인수인계

## 끝난 일
- agent/** 사람 문장(message·hint·title·description·속성 설명·서버 안내문 용어 대응표) 단계 23 §5 표현으로 교체
- 신규 agent/messages.py(internal_error·mode_ko·tier_ko — 통합 때 domain/labels로 바꿀 후보)
- toolset 스냅샷은 description·title을 비교하지 않으므로(compat._shape) 버전 올리지 않음(0.6.0 유지)
- 도구 설명 길이 ≤1024(OpenAI 상한) 확인: result_stage_digest가 한계 근처

## 남은 일
- agent_connect.py, cli.py 사람 출력 문장
- 전체 테스트(unit/integration/ui 따로)

## 시험 상태
- tests/unit/test_agent_*.py, tests/integration/test_agent_*.py·test_cli*.py 통과

## 발견
- application/agent_policy.py·agent_approvals.py 등의 message는 범위 밖이라 그대로(에이전트 응답에 섞여 나옴)

## 다음 명령
cd /home/user/wt/agent && QT_QPA_PLATFORM=offscreen PYTHONPATH=$PWD/src /home/user/venv/bin/python -m pytest tests/unit -q -p no:cacheprovider
