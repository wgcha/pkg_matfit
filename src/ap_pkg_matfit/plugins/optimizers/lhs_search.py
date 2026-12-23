"""최적화기 `lhs_search@1`: seed로 한 번 만든 LHS 표본을 순서대로 제안한다."""
from __future__ import annotations

import json
from collections.abc import Sequence

import numpy as np

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import content_hash, to_jsonable
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.optimization import (Candidate, CandidateEvaluation, OptimizerState, SearchSpace,
                                                 with_initial)
from ap_pkg_matfit.domain.labels import internal_error

OPTIMIZER_REF = "lhs_search@1"


def _samples(space: SearchSpace, seed: int, budget: int) -> np.ndarray:
    if budget < 1:
        raise MatfitError(ErrorCode.INVALID_INPUT, "budget ≥ 1")
    d = len(space.keys)
    if d == 0 or not (len(space.lower) == len(space.upper) == d):
        raise MatfitError(ErrorCode.INVALID_INPUT, "탐색 공간 차원 오류")
    lo = np.asarray(space.lower, dtype=np.float64)
    hi = np.asarray(space.upper, dtype=np.float64)
    if not (np.isfinite(lo).all() and np.isfinite(hi).all() and (hi >= lo).all()):
        raise MatfitError(ErrorCode.INVALID_INPUT, "탐색 경계 오류")
    rng = np.random.default_rng(seed)
    # lhs_search@1은 원래 선형이었다: log 눈금은 log_scale을 준 새 계획에서만
    log = np.asarray(space.log_mask() if space.log_scale else (False,) * d, dtype=bool)
    tlo = np.where(log, np.log10(np.where(log, lo, 1.0)), lo)
    thi = np.where(log, np.log10(np.where(log, hi, 1.0)), hi)
    out = np.empty((budget, d))
    for j in range(d):
        u = (rng.permutation(budget) + rng.random(budget)) / budget
        out[:, j] = tlo[j] + u * (thi[j] - tlo[j])
    if log.any():                                     # 예전(선형) 공간은 비트 동일하게 둔다
        out[:, log] = np.power(10.0, out[:, log])
        out = np.clip(out, lo, hi)
    return with_initial(space, out)


class LhsSearch:
    def __init__(self, space: SearchSpace, seed: int, budget: int, stage_id: str,
                 next_index: int = 0, told: Sequence[str] = ()) -> None:
        self._space = space
        self._seed = int(seed)
        self._budget = int(budget)
        self._stage_id = stage_id
        self._x = _samples(space, self._seed, self._budget)
        self._hash = content_hash(self._x)
        self._next = int(next_index)
        self._told: list[str] = list(told)

    @staticmethod
    def _cid(i: int) -> str:
        return f"c{i + 1:04d}"

    def ask(self, limit: int) -> list[Candidate]:
        n = max(0, min(int(limit), self._budget - self._next))
        out = []
        for i in range(self._next, self._next + n):
            params = ParameterSet.of({k: float(v) for k, v in zip(self._space.keys, self._x[i])})
            out.append(Candidate(self._cid(i), self._stage_id, i, params))
        self._next += n
        return out

    def tell(self, batch: Sequence[CandidateEvaluation]) -> None:
        proposed = {self._cid(i) for i in range(self._next)}
        told = set(self._told)
        for ce in batch:
            if ce.candidate_id not in proposed:
                raise MatfitError(ErrorCode.INVALID_INPUT, internal_error(f"제안되지 않은 후보: {ce.candidate_id}"))
            if ce.candidate_id in told:
                raise MatfitError(ErrorCode.INVALID_INPUT, internal_error(f"이미 tell된 후보: {ce.candidate_id}"))
            told.add(ce.candidate_id)
        self._told.extend(ce.candidate_id for ce in batch)

    def snapshot(self) -> OptimizerState:
        payload = {"space": to_jsonable(self._space), "budget": self._budget,
                   "stage_id": self._stage_id, "next_index": self._next,
                   "told": list(self._told), "samples_hash": self._hash}
        return OptimizerState(OPTIMIZER_REF, self._seed,
                              json.dumps(payload, sort_keys=True, separators=(",", ":")))


class LhsSearchFactory:
    optimizer_ref = OPTIMIZER_REF

    def create(self, space: SearchSpace, seed: int, budget: int, stage_id: str) -> LhsSearch:
        return LhsSearch(space, seed, budget, stage_id)

    def restore(self, state: OptimizerState) -> LhsSearch:
        if state.optimizer_ref != OPTIMIZER_REF:
            raise MatfitError(ErrorCode.INVALID_INPUT, internal_error(f"다른 탐색 방법 상태: {state.optimizer_ref}"))
        p = json.loads(state.payload_json)
        s = p["space"]
        space = SearchSpace.from_jsonable(s)
        opt = LhsSearch(space, state.seed, int(p["budget"]), str(p["stage_id"]),
                        int(p["next_index"]), [str(t) for t in p["told"]])
        if opt._hash != p["samples_hash"]:
            raise MatfitError(ErrorCode.HASH_MISMATCH, internal_error("LHS 표본 해시 불일치"))
        return opt
