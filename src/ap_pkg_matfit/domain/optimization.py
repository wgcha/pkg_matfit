"""최적화 DTO·Protocol·후보 손실 집계."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol, Sequence

from .errors import ErrorCode
from .materials import ParameterSet

if TYPE_CHECKING:
    from .objectives import Evaluation

CONSTRAINT_PENALTY = 1e3


@dataclass(frozen=True, slots=True)
class SearchSpace:
    keys: tuple[str, ...]
    lower: tuple[float, ...]
    upper: tuple[float, ...]
    units: tuple[str, ...]
    hard_lower: tuple[float, ...] = ()   # 비면 lower와 같음(재료 ParameterSpec 범위; 확장 상한)
    hard_upper: tuple[float, ...] = ()


@dataclass(frozen=True, slots=True)
class Candidate:
    candidate_id: str
    stage_id: str
    index: int
    parameters: ParameterSet


@dataclass(frozen=True, slots=True)
class CandidateEvaluation:
    candidate_id: str
    stage_id: str
    parameters: ParameterSet
    job_ids: tuple[str, ...]
    evaluations: tuple["Evaluation", ...]
    status: Literal["evaluated", "not_evaluated", "constraint_violation"]
    loss: float | None
    error_codes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class OptimizerState:
    optimizer_ref: str
    seed: int
    payload_json: str


class Optimizer(Protocol):
    def ask(self, limit: int) -> Sequence[Candidate]: ...

    def tell(self, batch: Sequence[CandidateEvaluation]) -> None: ...

    def snapshot(self) -> OptimizerState: ...


class OptimizerFactory(Protocol):
    optimizer_ref: str

    def create(self, space: SearchSpace, seed: int, budget: int, stage_id: str) -> Optimizer: ...

    def restore(self, state: OptimizerState) -> Optimizer: ...


def aggregate_candidate(
    candidate: Candidate, job_ids: Sequence[str],
    evaluations: Sequence["Evaluation"], error_codes: Sequence[str],
) -> CandidateEvaluation:
    def make(status: str, loss: float | None) -> CandidateEvaluation:
        return CandidateEvaluation(
            candidate_id=candidate.candidate_id, stage_id=candidate.stage_id,
            parameters=candidate.parameters, job_ids=tuple(job_ids),
            evaluations=tuple(evaluations), status=status,  # type: ignore[arg-type]
            loss=loss, error_codes=tuple(error_codes),
        )

    if ErrorCode.NUMERICAL_FAILURE in error_codes:
        return make("constraint_violation", CONSTRAINT_PENALTY)
    if not evaluations or any(e.status != "evaluated" or e.loss is None for e in evaluations):
        return make("not_evaluated", None)
    return make("evaluated", sum(e.loss for e in evaluations) / len(evaluations))  # type: ignore[misc]
