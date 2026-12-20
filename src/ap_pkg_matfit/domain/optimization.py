"""최적화 DTO·Protocol·후보 손실 집계."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, Protocol, Sequence

import numpy as np

from .errors import ErrorCode
from .hashing import OMIT_DEFAULT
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
    # 초기값 기준 탐색(stage14). 비면 예전 동작(초기점 없음·예전 log 규칙). 기본값이면 JSON·해시에서 빠진다.
    initial: tuple[float, ...] = field(default=(), metadata={OMIT_DEFAULT: True})    # 첫 후보 = 초기값 점
    log_scale: tuple[bool, ...] = field(default=(), metadata={OMIT_DEFAULT: True})   # 차원별 log 눈금
    sources: tuple[str, ...] = field(default=(), metadata={OMIT_DEFAULT: True})      # auto|manual|model(기록용)
    # 물리 스케일 재중심(stage15) 변수 종류(ParameterSpec.scale_kind). 비면 재중심 안 함.
    kinds: tuple[str, ...] = field(default=(), metadata={OMIT_DEFAULT: True})
    # 사용자 절대 한계가 hard_*를 좁힌 쪽(stage17, 기록·안내용): "" | "lower" | "upper" | "both". 비면 hard = 모델 한계.
    limited: tuple[str, ...] = field(default=(), metadata={OMIT_DEFAULT: True})
    # 절대 한계 출처(단계 22 K1): 차원별 (하한, 상한) 각 "" | "user" | "catalog". 카탈로그 한계가 없으면 빈 튜플.
    limit_origins: tuple[tuple[str, str], ...] = field(default=(), metadata={OMIT_DEFAULT: True})
    # 탐색 범위 출처 표시(manifest `bound_origins`): 차원별 "" | "catalog" | "history". 모두 빈 값이면 빈 튜플.
    origins: tuple[str, ...] = field(default=(), metadata={OMIT_DEFAULT: True})

    @classmethod
    def from_jsonable(cls, s: dict) -> "SearchSpace":
        """최적화기 상태(snapshot)의 `space`를 되읽는다(예전 상태에는 새 필드가 없다)."""
        return cls(tuple(s["keys"]), tuple(float(v) for v in s["lower"]), tuple(float(v) for v in s["upper"]),
                   tuple(s["units"]), tuple(float(v) for v in s.get("hard_lower", ())),
                   tuple(float(v) for v in s.get("hard_upper", ())),
                   tuple(float(v) for v in s.get("initial", ())), tuple(bool(v) for v in s.get("log_scale", ())),
                   tuple(str(v) for v in s.get("sources", ())), tuple(str(v) for v in s.get("kinds", ())),
                   tuple(str(v) for v in s.get("limited", ())),
                   tuple((str(v[0]), str(v[1])) for v in s.get("limit_origins", ())),
                   tuple(str(v) for v in s.get("origins", ())))

    def limit_sides(self) -> tuple[tuple[bool, ...], tuple[bool, ...]]:
        """(하한이 절대 한계(사용자·카탈로그)인 차원, 상한이 절대 한계인 차원). 없으면 모두 False."""
        lim = self.limited if len(self.limited) == len(self.keys) else ("",) * len(self.keys)
        return (tuple(v in ("lower", "both") for v in lim), tuple(v in ("upper", "both") for v in lim))

    def log_mask(self) -> tuple[bool, ...]:
        """차원별 log 눈금: `log_scale`이 있으면 그것(하한 > 0일 때만), 없으면 예전 규칙(하한 > 0, 상한/하한 ≥ 10)."""
        if len(self.log_scale) == len(self.keys):
            return tuple(bool(f) and lo > 0 for f, lo in zip(self.log_scale, self.lower))
        return tuple(lo > 0 and hi >= 10.0 * lo for lo, hi in zip(self.lower, self.upper))


def with_initial(space: SearchSpace, samples: "np.ndarray") -> "np.ndarray":
    """`space.initial`이 있으면 첫 표본을 초기값 점으로 바꾼다(초기값을 반드시 평가). 없으면 그대로."""
    if len(space.initial) != len(space.keys) or len(samples) == 0:
        return samples
    out = samples.copy()
    out[0] = np.clip(np.asarray(space.initial, dtype=np.float64),
                     np.asarray(space.lower, dtype=np.float64), np.asarray(space.upper, dtype=np.float64))
    return out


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
