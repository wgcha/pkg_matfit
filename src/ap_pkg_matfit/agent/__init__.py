"""에이전트 도구 계층(단계 20): 앱 기능을 LLM 에이전트가 부를 도구로 낸다(MCP 서버는 A3).

`spec`(등급·모드·도구 정의·세션), `registry`(봉투·스키마 검사·감사 로그), `schema_rules`(세 모델 공통 스키마
부분집합), `audit`, `tools/*`(도구 구현), `toolset.build_toolset()`(명시적 등록 목록). 이 패키지는 infrastructure·
plugins·ui·bootstrap을 import하지 않는다(App은 진입점이 조립해 넘긴다). `mcp_server`(A3)는 공식 SDK `mcp`를
지연 import하는 stdio 서버, `schema_export`는 MCP·Gemini·OpenAI 형식 변환, `compat`은 하위 호환 스냅샷 비교,
`client_config`는 MCP 클라이언트(Gemini CLI·Codex CLI·Claude Code) 설정 병합 규칙(순수 함수), `workspace`는 세션이 연 프로젝트(§10.4:
서버는 프로그램 단위 — 프로젝트 없이 시작해 `project_open`으로 열고 바꾼다).
"""
from __future__ import annotations

TOOLSET_VERSION = "0.21.0"    # semver: 도구·선택 필드·enum 추가 = 마이너(A3 §10 하위 호환; 0.4.0 = §10.4, 0.5.0 = A2 §9,
#                               0.6.0 = 단계 22 K5 재료 지식 도구 4개, 0.7.0 = 단계 25 시험 레시피 라이브러리 도구 2개,
#                               0.8.0 = 단계 27 T2-1 package_patch의 선택 필드 `tape`,
#                               0.9.0 = 단계 27 T2-2 시험 레시피 값·하중 케이스 도구 3개,
#                               0.10.0 = 같은 단계 fit_advise 결과의 선택 칸 `start_values`(테이프 케이스),
#                               0.11.0 = material_knowledge 상세 params의 선택 칸 `estimate`(추정 항목, 단계 22 §3.10),
#                               0.12.0 = 단계 28 테이프 고속: package_get·package_patch의 선택 칸 `frame`(듀폰 프레임), 종류 tape_impact,
#                               0.13.0 = 단계 29 압축: package_get·package_patch의 선택 칸 `compression`(압축 시편),
#                               case_add의 선택 칸 test·velocity_mm_s·mass_g, fit_key_options의 선택 칸 test와 역할 joint,
#                               0.14.0 = 단계 30 테이프 고속 전단: 종류 tape_shear, `frame`의 선택 칸 panel_shift_b_mm(창판 벗어남),
#                               0.15.0 = 단계 34 오버몰드: package_get blocks[]의 칸 `overmold`,
#                               0.16.0 = scatter_make_cases의 선택 칸 `sigma`(±kσ 대표 케이스)와 결과 칸 `notes`,
#                               0.17.0 = 단계 38 굽힘 맞출 목표: plan_draft 단계의 선택 칸 `goal`, 응답 칸 goal·goal_advice·strength,
#                               0.18.0 = 단계 39 취성 재료: package_patch 층 재료 모델의 새 값 brittle,
#                               0.19.0 = 굽힘 데이터의 처음 휜 구간: data_import의 선택 칸 `remove_toe`, data_preview_table의 결과 칸 `toe`,
#                               0.20.0 = 볼층 등가 재료: package_patch 층 재료 모델의 새 값 ball_layer,
#                               0.21.0 = 볼 배열: package_get의 칸 `balls`)
