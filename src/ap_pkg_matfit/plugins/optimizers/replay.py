"""최적화기 `replay@1`: 이전 실행이 푼 후보를 같은 id·값으로 차례대로 내놓는다(다시 고르기, 계약 stage38-bend-goals §6).

새 값을 만들지 않는다. 상태에 후보 목록과 이전 탐색 상자(`box_lower`·`box_upper`, 이전 탐색이 상자를 옮겼을 때만)를 담아 중단한 뒤에도
같은 순서로 이어지고, 물리 타당성 판정이 이전과 같은 상자를 본다(`run_view.box_of`)."""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.labels import internal_error
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.optimization import Candidate, CandidateEvaluation, OptimizerState, SearchSpace

OPTIMIZER_REF = "replay@1"


class Replay:
    def __init__(self, space: SearchSpace, seed: int, stage_id: str, candidates: Sequence[Candidate],
                 box: Mapping[str, tuple[float, float]] | None = None, next_index: int = 0, told: Sequence[str] = ()) -> None:
        ids = [c.candidate_id for c in candidates]
        if len(set(ids)) != len(ids):
            raise MatfitError(ErrorCode.INVALID_INPUT, internal_error("다시 고를 후보 ID 중복"))
        self._space = space
        self._seed = int(seed)
        self._stage_id = stage_id
        self._candidates = tuple(candidates)
        self._box = {k: (float(box[k][0]), float(box[k][1])) for k in space.keys} \
            if box and all(k in box for k in space.keys) else {}
        self._next = int(next_index)
        self._told = list(told)

    def ask(self, limit: int) -> list[Candidate]:
        out = self._candidates[self._next:self._next + max(0, int(limit))]
        self._next += len(out)
        return list(out)

    def tell(self, batch: Sequence[CandidateEvaluation]) -> None:
        proposed = {c.candidate_id for c in self._candidates[:self._next]}
        for ce in batch:
            if ce.candidate_id not in proposed or ce.candidate_id in self._told:
                raise MatfitError(ErrorCode.INVALID_INPUT, internal_error(f"제안되지 않았거나 이미 tell된 후보: {ce.candidate_id}"))
            self._told.append(ce.candidate_id)

    def snapshot(self) -> OptimizerState:
        payload: dict[str, object] = {
            "space": to_jsonable(self._space), "stage_id": self._stage_id, "next_index": self._next, "told": list(self._told),
            "candidates": [[c.candidate_id, c.index, [[k, v] for k, v in c.parameters.values]] for c in self._candidates]}
        if self._box:
            payload["box_lower"] = [self._box[k][0] for k in self._space.keys]
            payload["box_upper"] = [self._box[k][1] for k in self._space.keys]
        return OptimizerState(OPTIMIZER_REF, self._seed, json.dumps(payload, sort_keys=True, separators=(",", ":")))


class ReplayFactory:
    optimizer_ref = OPTIMIZER_REF

    def create(self, space: SearchSpace, seed: int, budget: int, stage_id: str) -> Replay:
        raise MatfitError(ErrorCode.INVALID_STATE, "이전 실행의 후보 없이 다시 고를 수 없습니다")

    def replay(self, space: SearchSpace, seed: int, stage_id: str, candidates: Sequence[Candidate],
               box: Mapping[str, tuple[float, float]] | None = None) -> Replay:
        """이전 실행의 후보로 만든다(`create`는 후보를 받을 수 없어 쓰지 않는다)."""
        return Replay(space, seed, stage_id, candidates, box)

    def restore(self, state: OptimizerState) -> Replay:
        if state.optimizer_ref != OPTIMIZER_REF:
            raise MatfitError(ErrorCode.INVALID_INPUT, internal_error(f"다른 탐색 방법 상태: {state.optimizer_ref}"))
        p = json.loads(state.payload_json)
        space, stage_id = SearchSpace.from_jsonable(p["space"]), str(p["stage_id"])
        candidates = [Candidate(str(cid), stage_id, int(i), ParameterSet.of({str(k): float(v) for k, v in values}))
                      for cid, i, values in p["candidates"]]
        box = dict(zip(space.keys, zip(p["box_lower"], p["box_upper"]))) if "box_lower" in p else None
        return Replay(space, state.seed, stage_id, candidates, box, int(p["next_index"]), [str(t) for t in p["told"]])
