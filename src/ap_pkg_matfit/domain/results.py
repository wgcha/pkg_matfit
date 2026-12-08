"""시뮬레이션 결과·단계 결과."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from .curves import CurveSeries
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
