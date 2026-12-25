"""피팅 단계의 권장 평가 수(변수 수에 맞춘 시도 횟수). 순수 함수만 있다.

`plan_builder`(계획 조립)와 `speed_plan`(속도 고르기)이 함께 쓴다. `plan_builder`가 `speed_plan`을 쓰고 `run_service`는
`recipe_compiler` → `speed_plan`을 거치므로, 이 값을 `plan_builder`에 두면 `run_service`가 `plan_builder`에 닿는다
(단계 20 A2 §9.15, `tests/unit/test_layering.py::NO_REACH`). 그래서 아무것도 가져오지 않는 이 모듈에 둔다.
"""
from __future__ import annotations

DEFAULT_EVALUATIONS = 12
EVALS_PER_VARIABLE = 10


def suggested_evaluations(n_keys: int) -> int:
    """변수(재료 키) 수에 맞춘 권장 평가 수: max(12, 변수 수 × 10)."""
    return max(DEFAULT_EVALUATIONS, EVALS_PER_VARIABLE * max(int(n_keys), 0))
