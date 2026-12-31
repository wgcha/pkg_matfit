"""시뮬레이션 결과·단계 결과."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from .curves import CurveSeries
from .hashing import OMIT_DEFAULT
from .materials import ParameterSet

if TYPE_CHECKING:
    from .objectives import Evaluation
    from .optimization import CandidateEvaluation


@dataclass(frozen=True, slots=True)
class SimulationResult:
    case_id: str
    curves: tuple[tuple[str, CurveSeries], ...]
    failure: bool | None
    failure_source: Literal["force_drop", "solver_flag"] | None
    termination: Literal["normal", "error", "timeout", "unknown"]
    quality_flags: tuple[str, ...] = ()
    # 재료의 파손을 모두 끄고 푼 해석인가. 푼 때의 조건이라 결과에 적어 둔다: 다시 고르기는 이전 실행이 푼 결과를 쓰므로 계획의 설정으로는
    # 알 수 없다. 끈 단계가 아니면 JSON에서 빠진다(예전 결과 파일 그대로).
    failure_off: bool = field(default=False, metadata={OMIT_DEFAULT: True})

    def curve(self, name: str) -> CurveSeries | None:
        for k, c in self.curves:
            if k == name:
                return c
        return None


@dataclass(frozen=True, slots=True)
class StageResult:
    stage_id: str
    test_id: str
    best_candidate_id: str | None
    best_parameters: ParameterSet | None
    best_evaluations: tuple["Evaluation", ...]
    candidates: tuple["CandidateEvaluation", ...]
    budget_used: int
    budget_max: int
    status: Literal["completed", "no_valid_candidate", "cancelled"]
