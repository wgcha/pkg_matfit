"""에이전트 도구 계층(단계 20): 앱 기능을 LLM 에이전트가 부를 도구로 낸다(MCP 서버는 A3).

`spec`(등급·모드·도구 정의·세션), `registry`(봉투·스키마 검사·감사 로그), `schema_rules`(세 모델 공통 스키마
부분집합), `audit`, `tools/*`(도구 구현), `toolset.build_toolset()`(명시적 등록 목록). 이 패키지는 infrastructure·
plugins·ui·bootstrap을 import하지 않는다(App은 진입점이 조립해 넘긴다).
"""
from __future__ import annotations

TOOLSET_VERSION = "0.1.0"
