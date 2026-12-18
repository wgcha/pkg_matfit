"""Stage 편집기의 순수 모델(Qt 비의존): 레시피 dict ↔ 편집 행, Wave 미리보기, 즉시 표시용 문제 목록.

최종 판정은 `RunService.validate_recipe`가 한다. Wave 번호는 컴파일러와 같은 `stage_waves`로 계산한다.
구현은 `application/plan_builder.py`로 옮겼고(단계 20 A2 §9.5, 에이전트 헤드리스 계획 조립과 공유) 여기서는 같은 객체를
다시 내보낸다(`ui.stage_model.StageModel is plan_builder.StageModel`) — 화면·시험의 import와 동작은 그대로다.
"""
from __future__ import annotations

from ap_pkg_matfit.application.plan_builder import (  # noqa: F401 - 재내보내기
    ADAPTIVE_OPTIMIZER, DEFAULT_EVALUATIONS, DEFAULT_OPTIMIZER, EVALS_PER_VARIABLE, GATE_POLICIES, LOCK_MODES,
    SUPERSEDED_OBJECTIVES, StageModel, StageRow, _keys_text, stage_waves, suggested_evaluations,
)

__all__ = ["StageRow", "StageModel", "DEFAULT_OPTIMIZER", "ADAPTIVE_OPTIMIZER", "GATE_POLICIES", "LOCK_MODES",
           "SUPERSEDED_OBJECTIVES", "_keys_text", "DEFAULT_EVALUATIONS", "EVALS_PER_VARIABLE", "suggested_evaluations"]
