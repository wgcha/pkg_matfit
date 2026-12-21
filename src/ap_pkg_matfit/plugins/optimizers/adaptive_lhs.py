"""최적화기 `adaptive_lhs@1`: 예산을 라운드로 나눠 LHS를 돌리고 라운드마다 탐색 상자를 옮기거나 좁힌다.

규칙(계약 stage7-current P3)
- 차원별 좌표: 원래 `lower > 0`이고 `upper/lower ≥ 10`이면 log10 공간, 아니면 선형. 표본·판정·이동·축소는 이 공간에서 한다.
  공간에 `log_scale`이 있으면(초기값 기준 자동 범위, stage14) 그 차원 플래그를 쓴다.
- 공간에 `initial`이 있으면 첫 라운드 첫 후보(c0001)는 초기값 점이다(stage14).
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
from ap_pkg_matfit.domain.optimization import (Candidate, CandidateEvaluation, OptimizerState, SearchSpace,
                                                 with_initial)
from ap_pkg_matfit.domain.prescale import (MAX_STEPS, MIN_PROBE_BUDGET, ShiftJudgement, ShiftPlan, judge_shift,
                                           metric_errors, plan_shift, shape_problem, stop_reason, widen_toward)
from ap_pkg_matfit.domain.labels import internal_error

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
    _seed_initial = True     # 첫 라운드 첫 표본 = 초기값 점(@3 재중심에서는 초기점을 따로 먼저 평가)

    def __init__(self, space: SearchSpace, seed: int, budget: int, stage_id: str,
                 rounds: Sequence[int] | None = None) -> None:
        lo, hi, hlo, hhi = _check_space(space)
        self._space = space
        self._seed = int(seed)
        self._budget = int(budget)
        self._stage_id = stage_id
        self._rounds = tuple(int(n) for n in rounds) if rounds is not None else split_budget(self._budget)
        if not self._rounds or any(n < 1 for n in self._rounds) or sum(self._rounds) != self._budget:
            raise MatfitError(ErrorCode.INVALID_INPUT, internal_error("회차 분할 오류"))
        self._starts = tuple(int(s) for s in np.cumsum((0,) + self._rounds[:-1]))
        self._log = np.asarray(space.log_mask(), dtype=bool)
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
        out = np.clip(self._inv(out), self._box_lo, self._box_hi)
        return with_initial(self._space, out) if r == 0 and self._seed_initial else out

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
        self._record(batch)
        end = self._round_end()
        if (self._round < len(self._rounds) - 1 and self._next == end
                and all(self._cid(i) in self._told for i in range(self._starts[self._round], end))):
            self._adapt()

    def _record(self, batch: Sequence[CandidateEvaluation]) -> None:
        proposed = {self._cid(i) for i in range(self._next)}
        told = set(self._told)
        for ce in batch:
            if ce.candidate_id not in proposed:
                raise MatfitError(ErrorCode.INVALID_INPUT, internal_error(f"제안되지 않은 후보: {ce.candidate_id}"))
            if ce.candidate_id in told:
                raise MatfitError(ErrorCode.INVALID_INPUT, internal_error(f"이미 tell된 후보: {ce.candidate_id}"))
            told.add(ce.candidate_id)
        for ce in batch:
            ok = ce.status == "evaluated" and ce.loss is not None and math.isfinite(float(ce.loss))
            self._told[ce.candidate_id] = float(ce.loss) if ok else None  # type: ignore[arg-type]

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
            raise MatfitError(ErrorCode.INVALID_INPUT, internal_error(f"다른 탐색 방법 상태: {state.optimizer_ref}"))
        p = json.loads(state.payload_json)
        s = p["space"]
        space = SearchSpace.from_jsonable(s)
        opt = AdaptiveLhs(space, state.seed, int(p["budget"]), str(p["stage_id"]),
                          rounds=[int(n) for n in p["rounds"]])
        history = [dict(h) for h in p["history"]]
        round_index = int(p["round_index"])
        if len(history) != round_index or not 0 <= round_index < len(opt._rounds):
            raise MatfitError(ErrorCode.INVALID_INPUT, internal_error("적응 LHS 상태 불일치(회차)"))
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
            raise MatfitError(ErrorCode.HASH_MISMATCH, internal_error("적응 LHS 표본 해시 불일치"))
        return opt


# ---------------------------------------------------------------- adaptive_lhs@2
# @1에 수렴 장치 두 가지를 더한다(@1 결과·재개는 그대로 둔다). 같은 것: 예산 라운드 분할(1/2 → 1/4 → 1/4),
# 라운드별 층화 LHS, log 공간 규칙, 가장자리 10% 확장(최대 2회).
# 1. 상위 k점 기반 축소: 확장이 아니면, 지금까지 평가된 점 중 손실 상위 k = max(2, ⌈0.2·n⌉)개가 퍼진 범위로
#    차원마다 새 상자를 정한다. 폭 = clip(1.5 × 상위 k점 범위, 0.25 × 현재 폭, 0.75 × 현재 폭).
#    손실이 둔감한 변수는 넓게, 민감한 변수는 좁게 남는다. 상자는 최선점을 포함하고 현재 상자 안에 있다.
# 2. 조기 종료: 라운드가 끝났을 때 (a) 최선 후보의 모든 지표 판정이 통과(pass·challenge_pass)이고
#    (b) 이번 라운드의 최선 손실 개선이 직전 최선의 2% 미만이면 남은 예산을 쓰지 않고 끝낸다(ask가 빈 목록).
#    첫 라운드 뒤에는 비교할 직전 값이 없어 멈추지 않는다.

OPTIMIZER_REF_V2 = "adaptive_lhs@2"
TOP_FRACTION = 0.2
SPAN_PAD = 1.5
MIN_WIDTH = 0.25
MAX_WIDTH = 0.75
STALL_REL = 0.02
_PASS = ("pass", "challenge_pass")


def _passes(ce: CandidateEvaluation) -> bool:
    """후보의 모든 케이스·지표 판정이 통과인가(지표가 하나도 없으면 아니다)."""
    if ce.status != "evaluated" or not ce.evaluations:
        return False
    verdicts = [m.verdict for ev in ce.evaluations for m in ev.metrics]
    return bool(verdicts) and all(v in _PASS for v in verdicts)


class AdaptiveLhs2(AdaptiveLhs):
    def __init__(self, space: SearchSpace, seed: int, budget: int, stage_id: str,
                 rounds: Sequence[int] | None = None) -> None:
        super().__init__(space, seed, budget, stage_id, rounds)
        self._passed: set[str] = set()
        self._round_best: list[float | None] = []      # 라운드가 끝날 때의 전체 최선 손실
        self._stopped = False

    def ask(self, limit: int) -> list[Candidate]:
        if self._stopped:
            return []
        return super().ask(limit)

    def tell(self, batch: Sequence[CandidateEvaluation]) -> None:
        for ce in batch:
            if _passes(ce):
                self._passed.add(ce.candidate_id)
        super().tell(batch)

    def _adapt(self) -> None:
        if not self._early_stop():
            self._move()

    def _early_stop(self) -> bool:
        bi = self._best_index()
        best = None if bi is None else self._told[self._cid(bi)]
        prev = self._round_best[-1] if self._round_best else None
        self._round_best.append(best)
        if (bi is not None and prev is not None and best is not None and self._cid(bi) in self._passed
                and prev - best <= STALL_REL * max(abs(prev), 1e-300)):
            self._stopped = True
            self._round += 1
            self._history.append({"round": self._round - 1, "action": "stop",
                                  "box_lower": [float(v) for v in self._box_lo],
                                  "box_upper": [float(v) for v in self._box_hi]})
            self._samples.append(self._make_samples(self._round))
            return True
        return False

    def _move(self) -> None:
        before_lo, before_hi = self._box_lo.copy(), self._box_hi.copy()
        super()._adapt()
        h = self._history[-1]
        if h["action"] == "zoom":
            self._topk_zoom(h, before_lo, before_hi)

    def _topk_zoom(self, h: dict[str, object], prev_lo: np.ndarray, prev_hi: np.ndarray) -> None:
        """@1의 최선점 중심 축소를 상위 k점 범위 기반 차원별 축소로 바꾼다(이번 라운드 표본도 다시 만든다)."""
        valid = sorted((loss, int(cid[1:]) - 1) for cid, loss in self._told.items() if loss is not None)
        top = [i for _l, i in valid[:max(2, math.ceil(TOP_FRACTION * len(valid)))]]
        if len(top) < 2:
            return                                          # @1 축소 그대로
        tlo, thi = self._t(prev_lo), self._t(prev_hi)
        w = thi - tlo
        pts = np.array([self._t(self._x(i)) for i in top])
        tb = pts[0]
        width = np.clip(SPAN_PAD * (pts.max(axis=0) - pts.min(axis=0)), MIN_WIDTH * w, MAX_WIDTH * w)
        c = (pts.max(axis=0) + pts.min(axis=0)) / 2
        new_lo, new_hi = c - width / 2, c + width / 2
        sh = np.minimum(tb - new_lo, 0.0) + np.maximum(tb - new_hi, 0.0)     # 최선점 포함
        new_lo, new_hi = new_lo + sh, new_hi + sh
        over_lo = np.maximum(tlo - new_lo, 0.0)                              # 현재 상자 안으로
        new_lo, new_hi = new_lo + over_lo, new_hi + over_lo
        over_hi = np.maximum(new_hi - thi, 0.0)
        new_lo, new_hi = new_lo - over_hi, new_hi - over_hi
        new_lo, new_hi = np.maximum(new_lo, tlo), np.minimum(new_hi, thi)
        lo_x, hi_x = self._inv(new_lo), self._inv(new_hi)
        hard_lo = np.asarray(self._space.hard_lower or self._space.lower, dtype=np.float64)
        hard_hi = np.asarray(self._space.hard_upper or self._space.upper, dtype=np.float64)
        lo_x = np.clip(lo_x, hard_lo, hard_hi)
        hi_x = np.clip(hi_x, lo_x, hard_hi)
        self._box_lo, self._box_hi = lo_x, hi_x
        h.update(action="zoom_topk", box_lower=[float(v) for v in lo_x], box_upper=[float(v) for v in hi_x],
                 top_k=len(top))
        self._samples[-1] = self._make_samples(self._round)

    @property
    def stopped(self) -> bool:
        return self._stopped

    def snapshot(self) -> OptimizerState:
        base = json.loads(super().snapshot().payload_json)
        base.update(passed=sorted(self._passed), round_best=list(self._round_best), stopped=self._stopped)
        return OptimizerState(OPTIMIZER_REF_V2, self._seed, json.dumps(base, sort_keys=True, separators=(",", ":")))


class AdaptiveLhs2Factory:
    optimizer_ref = OPTIMIZER_REF_V2

    def create(self, space: SearchSpace, seed: int, budget: int, stage_id: str) -> AdaptiveLhs2:
        return AdaptiveLhs2(space, seed, budget, stage_id)

    def restore(self, state: OptimizerState) -> AdaptiveLhs2:
        if state.optimizer_ref != OPTIMIZER_REF_V2:
            raise MatfitError(ErrorCode.INVALID_INPUT, internal_error(f"다른 탐색 방법 상태: {state.optimizer_ref}"))
        p = json.loads(state.payload_json)
        inner = AdaptiveLhsFactory().restore(OptimizerState(OPTIMIZER_REF, state.seed, state.payload_json))
        opt = AdaptiveLhs2.__new__(AdaptiveLhs2)
        opt.__dict__.update(inner.__dict__)
        opt._passed = set(p.get("passed", ()))
        opt._round_best = [None if v is None else float(v) for v in p.get("round_best", ())]
        opt._stopped = bool(p.get("stopped", False))
        return opt


# ---------------------------------------------------------------- adaptive_lhs@3
# @2(상위 k점 축소·조기 종료)에 문헌 기반 범위 이동 두 가지를 더한다(계약 stage15, @1·@2 결과·재개는 그대로).
# 1. 물리 스케일 재중심(DOE 전): 공간에 초기값·출처·변수 종류(kinds)가 있고 자동 범위 키가 있으며 예산 ≥ 8이면
#    초기점(c0001)만 먼저 평가한다. 지표비 → 변수 공간 예측 이동(domain.prescale)이 상자 안쪽 절반 밖이면
#    상자를 옮기고 새 중심을 확인 평가한다(ρ ≥ 0.5 채택·실측 지수로 2단계, 0.25 ≤ ρ < 0.5 부분 채택,
#    ρ < 0.25 되돌림 후 이동 방향으로만 넓힘). 최대 2단계. 지표비 5배 초과면 멈춘다(ask가 빈 목록).
#    남은 예산(예산 − 재중심 평가 수)을 1/2 → 1/4 → 1/4 라운드로 나눠 옮긴 상자에서 LHS를 돈다.
#    재중심 평가도 모두 예산에 들어가고 최선점 후보가 된다.
# 2. SRSM 이동(Stander & Craig 2002): 라운드 끝 최선점이 가장자리(정규화 이동 |d| ≥ 0.8, hard에 붙지 않음)면
#    모든 차원을 최선점 중심으로 옮기고 폭은 λ = η + |d|(γ − η)배(가장자리 차원은 |d| = 1로 보아 λ = γ:
#    γ_pan = 1이면 폭 유지, η = 0.6: 안쪽 차원은 축소). 같은 축 이동 방향이 반전되면(c = d·d_prev < 0) γ가 γ_osc = 0.6 쪽으로 줄어
#    진동을 감쇠한다. 가장자리가 아니면 @2의 상위 k점 축소. 확장 횟수 제한은 없다(라운드 수 = 2회 적응).
# 진행 기록은 take_notes()로 한 줄씩 내보낸다(모니터 "탐색 범위 이동" 이벤트).

OPTIMIZER_REF_V3 = "adaptive_lhs@3"
GAMMA_PAN = 1.0
GAMMA_OSC = 0.6
ETA = 0.6
EDGE_D = 1.0 - 2.0 * EDGE_FRACTION
LIMIT_TOUCH = 0.01          # 최선점이 절대 한계에서 (현재 상자 폭 × 1%) 안이면 "붙음"(변환 좌표)


class AdaptiveLhs3(AdaptiveLhs2):
    def __init__(self, space: SearchSpace, seed: int, budget: int, stage_id: str,
                 rounds: Sequence[int] | None = None) -> None:
        super().__init__(space, seed, budget, stage_id, rounds)
        d = len(space.keys)
        self._notes: list[str] = []
        self._probes: list[np.ndarray] = []
        self._probe_log: list[dict[str, object]] = []
        self._phase = "doe"
        self._steps = 0
        self._slopes: dict[str, float] = {}
        self._e_center: dict[str, float] = {}
        self._prev_box: tuple[np.ndarray, np.ndarray] | None = None
        self._kind_shift: dict[str, float] = {}
        self._applied = np.zeros(d)
        self._d_prev = np.zeros(d)
        self._round_boxes: list[tuple[np.ndarray, np.ndarray]] = [(self._box_lo.copy(), self._box_hi.copy())]
        self._initial_seen = False
        self._expansions = MAX_EXPANSIONS        # @1식 반 폭 확장은 쓰지 않는다(가장자리는 _pan)
        if rounds is None and self._probe_mode():
            self._phase = "probe"
            self._seed_initial = False
            self._samples = [self._make_samples(0)]
            self._probes = [np.clip(np.asarray(space.initial, dtype=np.float64), self._box_lo, self._box_hi)]

    # --- 재중심 단계 ---
    def _scale_info(self) -> bool:
        sp, d = self._space, len(self._space.keys)
        return len(sp.initial) == d and len(sp.kinds) == d and len(sp.sources) == d

    def _probe_mode(self) -> bool:
        if not self._scale_info() or self._budget < MIN_PROBE_BUDGET:
            return False
        sp = self._space
        return any(k and src == "auto" and lg for k, src, lg in zip(sp.kinds, sp.sources, self._log))

    def _x(self, i: int) -> np.ndarray:
        if i < len(self._probes):
            return self._probes[i]
        return super()._x(i)

    def ask(self, limit: int) -> list[Candidate]:
        if self._stopped:
            return []
        if self._phase == "probe":
            if int(limit) < 1 or self._next >= len(self._probes):
                return []
            i = self._next
            self._next += 1
            params = ParameterSet.of({k: float(v) for k, v in zip(self._space.keys, self._x(i))})
            return [Candidate(self._cid(i), self._stage_id, i, params)]
        return super().ask(limit)

    def tell(self, batch: Sequence[CandidateEvaluation]) -> None:
        if self._phase != "probe":
            first = next((ce for ce in batch if ce.candidate_id == self._cid(0)), None)
            super().tell(batch)
            if first is not None and not self._probes and not self._initial_seen:
                self._initial_seen = True
                self._initial_notes(first)
            return
        for ce in batch:
            if _passes(ce):
                self._passed.add(ce.candidate_id)
        self._record(batch)
        cid = self._cid(self._next - 1)
        ce = next((c for c in batch if c.candidate_id == cid), None)
        if ce is not None:
            self._probe_step(ce)

    def _plan(self, point_t: np.ndarray, errors: dict[str, float], *, step: int, check_stop: bool,
              movable: Sequence[bool] | None = None) -> ShiftPlan:
        sp = self._space
        mv = [s == "auto" for s in sp.sources] if movable is None else list(movable)
        hlo, hhi = self._hard_t
        return plan_shift(sp.keys, sp.kinds, [bool(v) for v in self._log], mv, point_t, self._t(self._box_lo),
                          self._t(self._box_hi), hlo, hhi, errors, slopes=self._slopes, step=step,
                          check_stop=check_stop, limited=sp.limit_sides())

    def _initial_notes(self, ce: CandidateEvaluation) -> None:
        """재중심을 쓰지 않을 때(자동 범위 없음·예산 < 8): 초기점 결과로 제안·경고만 낸다(상자는 그대로)."""
        if not self._scale_info() or shape_problem(ce.status, ce.evaluations):
            return
        errors = metric_errors(ce.evaluations)
        plan = self._plan(self._t(self._x(0)), errors, step=1, check_stop=False,
                          movable=[False] * len(self._space.keys))
        self._notes.extend(n for n in plan.notes if not n.startswith("범위 유지:"))
        kinds = sorted({k for k in self._space.kinds if k})
        why = stop_reason(errors, kinds)
        if why:
            self._notes.append(f"경고: {why}")

    def _probe_step(self, ce: CandidateEvaluation) -> None:
        errors = metric_errors(ce.evaluations)
        shape = shape_problem(ce.status, ce.evaluations)
        point_t = self._t(self._probes[-1])
        if self._steps == 0:
            if shape:
                self._notes.append(f"범위 유지: 초기점 {shape} — 스케일로 고칠 문제가 아니라 옮기지 않습니다"
                                   "(케이스·계획 파일 확인)")
                self._start_doe("shape")
                return
            plan = self._plan(point_t, errors, step=1, check_stop=True)
            self._notes.extend(plan.notes)
            if plan.action == "stop":
                self._stopped = True
                self._phase = "stopped"
                self._probe_log.append({"event": "stop", "errors": errors})
                return
            if plan.action != "move":
                self._start_doe(plan.action)
                return
            self._apply_move(plan, errors)
            return
        # 확인 평가
        if shape:
            j = ShiftJudgement("revert", None, {}, f"범위 이동 되돌림: 새 중심 {shape} — 원래 상자에서 이동 "
                                                   "방향으로만 넓힘(케이스 확인)")
        else:
            j = judge_shift(self._e_center, errors, self._kind_shift, self._slopes)
        self._notes.append(j.note)
        self._probe_log.append({"event": "judge", "step": self._steps, "verdict": j.verdict, "rho": j.rho,
                                "errors": errors})
        if j.verdict == "revert":
            assert self._prev_box is not None
            plo, phi = self._prev_box
            hlo, hhi = self._hard_t
            lo_t, hi_t = widen_toward(self._t(plo), self._t(phi), self._applied, hlo, hhi)
            moved = self._applied != 0.0
            self._set_box(np.where(moved, self._inv(np.asarray(lo_t)), plo),
                          np.where(moved, self._inv(np.asarray(hi_t)), phi))
            self._start_doe("revert")
            return
        self._slopes.update(j.slopes)
        self._e_center = errors
        if j.verdict == "partial" or self._steps >= MAX_STEPS:
            self._start_doe(j.verdict)
            return
        plan = self._plan(point_t, errors, step=self._steps + 1, check_stop=False)
        self._notes.extend(n for n in plan.notes if n.startswith(("범위 이동", "물리 한계", "절대 한계")))
        if plan.action != "move":
            self._start_doe("accept")
            return
        self._apply_move(plan, errors)

    def _set_box(self, lo_x: np.ndarray, hi_x: np.ndarray) -> None:
        hard_lo = np.asarray(self._space.hard_lower or self._space.lower, dtype=np.float64)
        hard_hi = np.asarray(self._space.hard_upper or self._space.upper, dtype=np.float64)
        lo_x = np.clip(np.asarray(lo_x, dtype=np.float64), hard_lo, hard_hi)
        self._box_lo, self._box_hi = lo_x, np.clip(np.asarray(hi_x, dtype=np.float64), lo_x, hard_hi)

    def _apply_move(self, plan: ShiftPlan, errors: dict[str, float]) -> None:
        moved = np.asarray(plan.applied) != 0.0
        self._prev_box = (self._box_lo.copy(), self._box_hi.copy())
        self._set_box(np.where(moved, self._inv(np.asarray(plan.box_lo)), self._box_lo),
                      np.where(moved, self._inv(np.asarray(plan.box_hi)), self._box_hi))
        point = np.where(moved, self._inv(np.asarray(plan.point)), self._probes[-1])
        self._probes.append(np.clip(point, self._box_lo, self._box_hi))
        self._applied = np.asarray(plan.applied, dtype=np.float64)
        self._d_prev = np.sign(self._applied)    # DOE 첫 이동의 반전(진동) 판정 기준
        self._kind_shift = dict(plan.kind_shift)
        self._e_center = dict(errors)
        self._steps += 1
        self._probe_log.append({"event": "move", "step": self._steps, "errors": dict(errors),
                                "kind_shift": dict(plan.kind_shift),
                                "box_lower": [float(v) for v in self._box_lo],
                                "box_upper": [float(v) for v in self._box_hi]})

    def _start_doe(self, reason: str) -> None:
        self._phase = "doe"
        n0 = len(self._probes)
        self._rounds = split_budget(self._budget - n0)
        self._starts = tuple(n0 + int(s) for s in np.cumsum((0,) + self._rounds[:-1]))
        self._round = 0
        self._round_boxes = [(self._box_lo.copy(), self._box_hi.copy())]
        self._samples = [self._make_samples(0)]
        self._probe_log.append({"event": "doe", "reason": reason, "probes": n0,
                                "box_lower": [float(v) for v in self._box_lo],
                                "box_upper": [float(v) for v in self._box_hi]})

    # --- DOE 라운드 이동(SRSM) ---
    def _early_stop(self) -> bool:
        if super()._early_stop():
            self._round_boxes.append((self._box_lo.copy(), self._box_hi.copy()))
            self._notes.append(f"조기 종료: 최적 후보가 모든 지표 기준을 통과하고 회차 개선이 "
                               f"{STALL_REL:.0%} 미만")
            return True
        return False

    def _move(self) -> None:
        bi = self._best_index()
        if bi is not None:
            self._limit_note(self._t(self._x(bi)))
        if bi is not None and self._pan(self._t(self._x(bi))):
            return
        super()._move()
        self._round_boxes.append((self._box_lo.copy(), self._box_hi.copy()))

    def _limit_note(self, tb: np.ndarray) -> None:
        """라운드 끝 최선점이 사용자 절대 한계(stage17)에 붙어 있으면 기록한다(그 방향으로는 더 옮기지 않는다)."""
        lim_lo, lim_hi = (np.asarray(m, dtype=bool) for m in self._space.limit_sides())
        if not (lim_lo.any() or lim_hi.any()):
            return
        hlo, hhi = self._hard_t
        tol = LIMIT_TOUCH * (self._t(self._box_hi) - self._t(self._box_lo))
        with np.errstate(invalid="ignore"):
            at_lo = lim_lo & np.isfinite(hlo) & (tb - hlo <= tol)
            at_hi = lim_hi & np.isfinite(hhi) & (hhi - tb <= tol)
        if not (at_lo | at_hi).any():
            return
        keys = ", ".join(f"{k} {'상한' if h else '하한'}" for k, lo_, h in zip(self._space.keys, at_lo, at_hi)
                         if lo_ or h)
        self._notes.append(f"절대 한계에 붙음: {keys} — 그 방향으로는 더 옮기지 않습니다. 현재 최적값이 계속 붙어 있으면 "
                           "한계 값이 맞는지 확인하세요")

    def _pan(self, tb: np.ndarray) -> bool:
        tlo, thi = self._t(self._box_lo), self._t(self._box_hi)
        hlo, hhi = self._hard_t
        w = thi - tlo
        safe_w = np.where(w > 0, w, 1.0)
        dvec = np.where(w > 0, np.clip((tb - 0.5 * (tlo + thi)) / (0.5 * safe_w), -1.0, 1.0), 0.0)
        edge = ((dvec <= -EDGE_D) & (tlo > hlo)) | ((dvec >= EDGE_D) & (thi < hhi))
        prev = self._d_prev
        c = dvec * prev
        self._d_prev = dvec
        if not edge.any():
            return False
        # 직전 이동 정보가 없는 축은 반전 근거가 없으므로 순수 패닝(ĉ = 1)으로 본다.
        ch = np.where(prev == 0.0, 1.0, np.sign(c) * np.sqrt(np.abs(c)))
        gamma = 0.5 * (GAMMA_PAN * (1.0 + ch) + GAMMA_OSC * (1.0 - ch))
        # 가장자리 축은 경계에 닿은 것으로 보고(|d| = 1) λ = γ: 반전이 없으면 폭 유지(γ_pan = 1), 있으면 γ_osc.
        width = (ETA + np.where(edge, 1.0, np.abs(dvec)) * (gamma - ETA)) * w
        span = hhi - hlo
        new_lo = np.where(width >= span, hlo, np.minimum(np.maximum(tb - 0.5 * width, hlo), hhi - width))
        new_hi = np.where(width >= span, hhi, new_lo + width)
        self._set_box(self._inv(new_lo), self._inv(new_hi))
        osc = bool((edge & (c < 0)).any())
        action = "pan_osc" if osc else "pan"
        self._round += 1
        self._history.append({"round": self._round - 1, "action": action,
                              "box_lower": [float(v) for v in self._box_lo],
                              "box_upper": [float(v) for v in self._box_hi]})
        self._round_boxes.append((self._box_lo.copy(), self._box_hi.copy()))
        self._samples.append(self._make_samples(self._round))
        keys = ", ".join(f"{k} {'↑' if dv > 0 else '↓'}" for k, dv, e in zip(self._space.keys, dvec, edge) if e)
        self._notes.append(f"DOE {self._round}회차 끝: 현재 최적값이 탐색 범위 끝({keys}) → 현재 최적값 중심으로 이동"
                           + (f"(이동 방향 반전 → 진동 감쇠 축소 γ {GAMMA_OSC:g})" if osc else "(폭 유지)"))
        return True

    def take_notes(self) -> tuple[str, ...]:
        """지난 tell 이후 생긴 진행 기록(한국어 한 줄씩)을 내보내고 비운다."""
        out = tuple(self._notes)
        self._notes.clear()
        return out

    @property
    def phase(self) -> str:
        return self._phase

    @property
    def probe_log(self) -> tuple[dict[str, object], ...]:
        return tuple(self._probe_log)

    def snapshot(self) -> OptimizerState:
        def arr(a: np.ndarray) -> list[float]:
            return [float(v) for v in a]

        payload = {
            "space": to_jsonable(self._space), "budget": self._budget, "stage_id": self._stage_id,
            "phase": self._phase, "probes": [arr(p) for p in self._probes], "steps": self._steps,
            "slopes": dict(self._slopes), "e_center": dict(self._e_center),
            "prev_box": None if self._prev_box is None else [arr(self._prev_box[0]), arr(self._prev_box[1])],
            "kind_shift": dict(self._kind_shift), "applied": arr(self._applied), "d_prev": arr(self._d_prev),
            "probe_log": list(self._probe_log), "initial_seen": self._initial_seen,
            "rounds": list(self._rounds), "starts": list(self._starts), "round_index": self._round,
            "round_boxes": [[arr(lo), arr(hi)] for lo, hi in self._round_boxes],
            "box_lower": arr(self._box_lo), "box_upper": arr(self._box_hi), "next_index": self._next,
            "told": [[cid, loss] for cid, loss in self._told.items()], "history": list(self._history),
            "passed": sorted(self._passed), "round_best": list(self._round_best), "stopped": self._stopped,
            "samples_hash": content_hash(self._samples[-1]),
        }
        return OptimizerState(OPTIMIZER_REF_V3, self._seed,
                              json.dumps(payload, sort_keys=True, separators=(",", ":")))


class AdaptiveLhs3Factory:
    optimizer_ref = OPTIMIZER_REF_V3

    def create(self, space: SearchSpace, seed: int, budget: int, stage_id: str) -> AdaptiveLhs3:
        return AdaptiveLhs3(space, seed, budget, stage_id)

    def restore(self, state: OptimizerState) -> AdaptiveLhs3:
        if state.optimizer_ref != OPTIMIZER_REF_V3:
            raise MatfitError(ErrorCode.INVALID_INPUT, internal_error(f"다른 탐색 방법 상태: {state.optimizer_ref}"))
        p = json.loads(state.payload_json)
        opt = AdaptiveLhs3(SearchSpace.from_jsonable(p["space"]), state.seed, int(p["budget"]), str(p["stage_id"]))

        def arr(v: object) -> np.ndarray:
            return np.asarray(v, dtype=np.float64)

        opt._phase = str(p["phase"])
        opt._probes = [arr(x) for x in p["probes"]]
        opt._steps = int(p["steps"])
        opt._slopes = {str(k): float(v) for k, v in p["slopes"].items()}
        opt._e_center = {str(k): float(v) for k, v in p["e_center"].items()}
        opt._prev_box = None if p["prev_box"] is None else (arr(p["prev_box"][0]), arr(p["prev_box"][1]))
        opt._kind_shift = {str(k): float(v) for k, v in p["kind_shift"].items()}
        opt._applied = arr(p["applied"])
        opt._d_prev = arr(p["d_prev"])
        opt._probe_log = [dict(x) for x in p["probe_log"]]
        opt._initial_seen = bool(p["initial_seen"])
        opt._rounds = tuple(int(n) for n in p["rounds"])
        opt._starts = tuple(int(n) for n in p["starts"])
        opt._round = int(p["round_index"])
        opt._round_boxes = [(arr(lo), arr(hi)) for lo, hi in p["round_boxes"]]
        if len(opt._round_boxes) != opt._round + 1 or not 0 <= opt._round < len(opt._rounds):
            raise MatfitError(ErrorCode.INVALID_INPUT, internal_error("적응 LHS@3 상태 불일치(회차)"))
        opt._samples = []
        for r, (lo, hi) in enumerate(opt._round_boxes):
            opt._box_lo, opt._box_hi = lo, hi
            opt._samples.append(opt._make_samples(r))
        opt._box_lo, opt._box_hi = arr(p["box_lower"]), arr(p["box_upper"])
        opt._next = int(p["next_index"])
        opt._told = {str(cid): (None if loss is None else float(loss)) for cid, loss in p["told"]}
        opt._history = [dict(h) for h in p["history"]]
        opt._passed = set(p["passed"])
        opt._round_best = [None if v is None else float(v) for v in p["round_best"]]
        opt._stopped = bool(p["stopped"])
        if content_hash(opt._samples[-1]) != p["samples_hash"]:
            raise MatfitError(ErrorCode.HASH_MISMATCH, internal_error("적응 LHS@3 표본 해시 불일치"))
        return opt
