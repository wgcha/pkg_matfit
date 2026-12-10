"""최적화기 `adaptive_lhs@1`: 예산을 라운드로 나눠 LHS를 돌리고 라운드마다 탐색 상자를 옮기거나 좁힌다.

규칙(계약 stage7-current P3)
- 차원별 좌표: 원래 `lower > 0`이고 `upper/lower ≥ 10`이면 log10 공간, 아니면 선형. 표본·판정·이동·축소는 이 공간에서 한다.
- 라운드 r 표본: `default_rng([seed, r])`로 현재 상자에서 n_r개 층화 LHS. 후보 ID·index는 라운드를 넘어 연속.
- 라운드의 모든 후보가 tell되면(마지막 라운드 제외) 적응한다. 전체 최선(손실 최소, 동률은 index 작은 것)의
  정규화 좌표가 가장자리 10% 안이고 확장 횟수 < 2면 그 차원만 그 방향으로 폭의 절반 이동 후 hard 경계로 자른다.
  아니면 최선점 중심으로 폭 × 0.5 축소(현재 상자 안으로 밀어 넣음). 평가된 후보가 없으면 상자 유지.
- 상자의 기준값은 원 단위(float)다. 변환 공간 값은 매번 원 단위에서 다시 계산해 snapshot→restore가 비트 동일하다.
"""
from __future__ import annotations

import json
import math
from collections.abc import Sequence

import numpy as np

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import content_hash, to_jsonable
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.optimization import Candidate, CandidateEvaluation, OptimizerState, SearchSpace

OPTIMIZER_REF = "adaptive_lhs@1"
EDGE_FRACTION = 0.1
MAX_EXPANSIONS = 2
ZOOM_FACTOR = 0.5
LOG_RATIO_MIN = 10.0


def split_budget(budget: int) -> tuple[int, ...]:
    b = int(budget)
    if b < 1:
        raise MatfitError(ErrorCode.INVALID_INPUT, "budget ≥ 1")
    n1 = math.ceil(b / 2)
    n2 = math.ceil((b - n1) / 2)
    n3 = b - n1 - n2
    return tuple(n for n in (n1, n2, n3) if n > 0)


def _check_space(space: SearchSpace) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    d = len(space.keys)
    if d == 0 or not (len(space.lower) == len(space.upper) == len(space.units) == d):
        raise MatfitError(ErrorCode.INVALID_INPUT, "탐색 공간 차원 오류")
    lo = np.asarray(space.lower, dtype=np.float64)
    hi = np.asarray(space.upper, dtype=np.float64)
    hlo = np.asarray(space.hard_lower, dtype=np.float64) if space.hard_lower else lo.copy()
    hhi = np.asarray(space.hard_upper, dtype=np.float64) if space.hard_upper else hi.copy()
    if hlo.shape != (d,) or hhi.shape != (d,):
        raise MatfitError(ErrorCode.INVALID_INPUT, "hard 경계 차원 오류")
    if not all(np.isfinite(a).all() for a in (lo, hi, hlo, hhi)) or not (hi >= lo).all():
        raise MatfitError(ErrorCode.INVALID_INPUT, "탐색 경계 오류")
    if not ((hlo <= lo).all() and (hhi >= hi).all()):
        raise MatfitError(ErrorCode.INVALID_INPUT, "hard 경계는 탐색 경계를 포함해야 한다")
    return lo, hi, hlo, hhi


class AdaptiveLhs:
    def __init__(self, space: SearchSpace, seed: int, budget: int, stage_id: str,
                 rounds: Sequence[int] | None = None) -> None:
        lo, hi, hlo, hhi = _check_space(space)
        self._space = space
        self._seed = int(seed)
        self._budget = int(budget)
        self._stage_id = stage_id
        self._rounds = tuple(int(n) for n in rounds) if rounds is not None else split_budget(self._budget)
        if not self._rounds or any(n < 1 for n in self._rounds) or sum(self._rounds) != self._budget:
            raise MatfitError(ErrorCode.INVALID_INPUT, "라운드 분할 오류")
        self._starts = tuple(int(s) for s in np.cumsum((0,) + self._rounds[:-1]))
        self._log = (lo > 0) & (hi >= LOG_RATIO_MIN * lo)
        self._hard_t = (self._t(hlo), self._t(hhi))
        self._round = 0
        self._box_lo = lo
        self._box_hi = hi
        self._expansions = 0
        self._next = 0
        self._told: dict[str, float | None] = {}
        self._history: list[dict[str, object]] = []
        self._samples: list[np.ndarray] = [self._make_samples(0)]

    # --- 좌표 변환 ---
    def _t(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        with np.errstate(divide="ignore", invalid="ignore"):
            lg = np.where(x > 0, np.log10(np.where(x > 0, x, 1.0)), -np.inf)
        return np.where(self._log, lg, x)

    def _inv(self, t: np.ndarray) -> np.ndarray:
        t = np.asarray(t, dtype=np.float64)
        out = t.copy()
        out[..., self._log] = np.power(10.0, t[..., self._log])
        return out

    @staticmethod
    def _cid(i: int) -> str:
        return f"c{i + 1:04d}"

    def _make_samples(self, r: int) -> np.ndarray:
        n = self._rounds[r]
        tlo, thi = self._t(self._box_lo), self._t(self._box_hi)
        rng = np.random.default_rng([self._seed, r])
        d = len(self._space.keys)
        out = np.empty((n, d))
        for j in range(d):
            u = (rng.permutation(n) + rng.random(n)) / n
            out[:, j] = tlo[j] + u * (thi[j] - tlo[j])
        return np.clip(self._inv(out), self._box_lo, self._box_hi)

    def _round_end(self) -> int:
        return self._starts[self._round] + self._rounds[self._round]

    def _x(self, i: int) -> np.ndarray:
        r = int(np.searchsorted(self._starts, i, side="right")) - 1
        return self._samples[r][i - self._starts[r]]

    # --- Optimizer ---
    def ask(self, limit: int) -> list[Candidate]:
        n = max(0, min(int(limit), self._round_end() - self._next))
        out = []
        for i in range(self._next, self._next + n):
            params = ParameterSet.of({k: float(v) for k, v in zip(self._space.keys, self._x(i))})
            out.append(Candidate(self._cid(i), self._stage_id, i, params))
        self._next += n
        return out

    def tell(self, batch: Sequence[CandidateEvaluation]) -> None:
        proposed = {self._cid(i) for i in range(self._next)}
        told = set(self._told)
        for ce in batch:
            if ce.candidate_id not in proposed:
                raise MatfitError(ErrorCode.INVALID_INPUT, f"제안되지 않은 후보: {ce.candidate_id}")
            if ce.candidate_id in told:
                raise MatfitError(ErrorCode.INVALID_INPUT, f"이미 tell된 후보: {ce.candidate_id}")
            told.add(ce.candidate_id)
        for ce in batch:
            ok = ce.status == "evaluated" and ce.loss is not None and math.isfinite(float(ce.loss))
            self._told[ce.candidate_id] = float(ce.loss) if ok else None  # type: ignore[arg-type]
        end = self._round_end()
        if (self._round < len(self._rounds) - 1 and self._next == end
                and all(self._cid(i) in self._told for i in range(self._starts[self._round], end))):
            self._adapt()

    def _best_index(self) -> int | None:
        best: tuple[float, int] | None = None
        for cid, loss in self._told.items():
            if loss is None:
                continue
            key = (loss, int(cid[1:]) - 1)
            if best is None or key < best:
                best = key
        return None if best is None else best[1]

    def _adapt(self) -> None:
        bi = self._best_index()
        tlo, thi = self._t(self._box_lo), self._t(self._box_hi)
        hlo, hhi = self._hard_t
        action = "keep"
        new_lo, new_hi = tlo.copy(), thi.copy()
        if bi is not None:
            tb = self._t(self._x(bi))
            w = thi - tlo
            safe_w = np.where(w > 0, w, 1.0)
            u = np.where(w > 0, (tb - tlo) / safe_w, 0.5)
            # 이미 hard 경계에 붙어 움직일 수 없는 방향은 가장자리로 보지 않는다.
            down = (u <= EDGE_FRACTION) & (tlo > hlo)
            up = (u >= 1.0 - EDGE_FRACTION) & (thi < hhi)
            if (down | up).any() and self._expansions < MAX_EXPANSIONS:
                shift = np.where(up, 0.5 * w, np.where(down, -0.5 * w, 0.0))
                new_lo = np.maximum(tlo + shift, hlo)
                new_hi = np.minimum(thi + shift, hhi)
                self._expansions += 1
                action = "expand"
            else:
                half = 0.5 * ZOOM_FACTOR * w
                new_lo = tb - half
                new_hi = tb + half
                over_lo = np.maximum(tlo - new_lo, 0.0)
                new_lo, new_hi = new_lo + over_lo, new_hi + over_lo
                over_hi = np.maximum(new_hi - thi, 0.0)
                new_lo, new_hi = new_lo - over_hi, new_hi - over_hi
                new_lo = np.maximum(new_lo, tlo)
                new_hi = np.minimum(new_hi, thi)
                action = "zoom"
        if action != "keep":
            lo_x = self._inv(new_lo)
            hi_x = self._inv(new_hi)
            # 원래 hard 경계 안(역변환 반올림 보정), lo ≤ hi
            hard_lo = np.asarray(self._space.hard_lower or self._space.lower, dtype=np.float64)
            hard_hi = np.asarray(self._space.hard_upper or self._space.upper, dtype=np.float64)
            lo_x = np.clip(lo_x, hard_lo, hard_hi)
            hi_x = np.clip(hi_x, lo_x, hard_hi)
            self._box_lo, self._box_hi = lo_x, hi_x
        self._round += 1
        self._history.append({"round": self._round - 1, "action": action,
                              "box_lower": [float(v) for v in self._box_lo],
                              "box_upper": [float(v) for v in self._box_hi]})
        self._samples.append(self._make_samples(self._round))

    def snapshot(self) -> OptimizerState:
        payload = {
            "space": to_jsonable(self._space), "budget": self._budget, "stage_id": self._stage_id,
            "rounds": list(self._rounds), "round_index": self._round,
            "box_lower": [float(v) for v in self._box_lo], "box_upper": [float(v) for v in self._box_hi],
            "expansions_used": self._expansions, "next_index": self._next,
            "told": [[cid, loss] for cid, loss in self._told.items()],
            "history": list(self._history), "samples_hash": content_hash(self._samples[-1]),
        }
        return OptimizerState(OPTIMIZER_REF, self._seed,
                              json.dumps(payload, sort_keys=True, separators=(",", ":")))

    # 진단용(테스트·UI 표시)
    @property
    def box(self) -> tuple[tuple[float, ...], tuple[float, ...]]:
        return tuple(float(v) for v in self._box_lo), tuple(float(v) for v in self._box_hi)

    @property
    def history(self) -> tuple[dict[str, object], ...]:
        return tuple(self._history)

    @property
    def expansions_used(self) -> int:
        return self._expansions


class AdaptiveLhsFactory:
    optimizer_ref = OPTIMIZER_REF

    def create(self, space: SearchSpace, seed: int, budget: int, stage_id: str) -> AdaptiveLhs:
        return AdaptiveLhs(space, seed, budget, stage_id)

    def restore(self, state: OptimizerState) -> AdaptiveLhs:
        if state.optimizer_ref != OPTIMIZER_REF:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"다른 최적화기 상태: {state.optimizer_ref}")
        p = json.loads(state.payload_json)
        s = p["space"]
        space = SearchSpace(tuple(s["keys"]), tuple(float(v) for v in s["lower"]),
                            tuple(float(v) for v in s["upper"]), tuple(s["units"]),
                            tuple(float(v) for v in s.get("hard_lower", ())),
                            tuple(float(v) for v in s.get("hard_upper", ())))
        opt = AdaptiveLhs(space, state.seed, int(p["budget"]), str(p["stage_id"]),
                          rounds=[int(n) for n in p["rounds"]])
        history = [dict(h) for h in p["history"]]
        round_index = int(p["round_index"])
        if len(history) != round_index or not 0 <= round_index < len(opt._rounds):
            raise MatfitError(ErrorCode.INVALID_INPUT, "적응 LHS 상태 불일치(라운드)")
        # 지난 라운드 표본은 라운드별 상자(history)에서 다시 만든다.
        for r, h in enumerate(history):
            opt._box_lo = np.asarray(h["box_lower"], dtype=np.float64)
            opt._box_hi = np.asarray(h["box_upper"], dtype=np.float64)
            opt._round = r + 1
            opt._samples.append(opt._make_samples(r + 1))
        opt._history = history
        opt._box_lo = np.asarray(p["box_lower"], dtype=np.float64)
        opt._box_hi = np.asarray(p["box_upper"], dtype=np.float64)
        opt._expansions = int(p["expansions_used"])
        opt._next = int(p["next_index"])
        opt._told = {str(cid): (None if loss is None else float(loss)) for cid, loss in p["told"]}
        opt._samples[-1] = opt._make_samples(round_index)
        if content_hash(opt._samples[-1]) != p["samples_hash"]:
            raise MatfitError(ErrorCode.HASH_MISMATCH, "적응 LHS 표본 해시 불일치")
        return opt
