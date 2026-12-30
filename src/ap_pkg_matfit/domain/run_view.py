"""실행 폴더 산출물의 순수 판독 규칙(디스크 IO 없음): 후보 파싱, 탐색 상자, 진행 중 단계 현황, best-so-far,
경계 비율, 식별성 표본(첫 DOE), 해석 곡선 선택·표시 정렬.

화면(`ui/run_data.py`, Path로 읽음)과 에이전트 결과 요약(`application/run_reader.py`, `ProjectFiles` 포트로 읽음)이
같은 규칙을 쓰도록 파일에서 읽은 값(JSON dict·list)만 받는다(단계 20 §1·§6.2). `ui/run_data.py`는 이 이름들을 다시
내보낸다(기존 import·동작 불변).
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Mapping, Sequence

import numpy as np

from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries, onset_shift_s, pulse_incomplete, shift_time
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.objectives import judged_curves
from ap_pkg_matfit.domain.optimization import SearchSpace

AT_BOUND_FRACTION = 0.01        # 탐색 범위의 1% 이내 = 경계에 붙음(화면 배지·에이전트 요약 AT_BOUND 공통)


def as_float(v: object) -> float:
    """숫자로 읽을 수 없으면 NaN."""
    try:
        return float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return float("nan")


_f = as_float


# ---------------------------------------------------------------- 후보

@dataclass
class Candidate:
    candidate_id: str
    loss: float
    params: dict[str, float]
    job_ids: tuple[str, ...]
    status: str
    # 케이스별 평가 원본(JSON dict, 결과 요약용). 비교·repr에서 빠진다(화면 동작 불변).
    evaluations: tuple[Mapping[str, Any], ...] = field(default=(), compare=False, repr=False)


def plan_stage(plan: Mapping[str, Any] | None, stage_id: str) -> dict[str, Any] | None:
    return next((s for s in (plan or {}).get("stages", []) if s.get("stage_id") == stage_id), None)


def candidates_of(items: Sequence[Mapping[str, Any]], stage_id: str) -> list[Candidate]:
    """평가 목록(evaluations.json·체크포인트 커서·live 파일의 CandidateEvaluation JSON) → 후보(candidate_id 순)."""
    out = []
    for c in items:
        if c.get("stage_id", stage_id) != stage_id:
            continue
        vals = (c.get("parameters") or {}).get("values") or []
        evs = tuple(e for e in (c.get("evaluations") or ()) if isinstance(e, Mapping))
        out.append(Candidate(str(c.get("candidate_id")), _f(c.get("loss")), {str(k): _f(v) for k, v in vals},
                             tuple(c.get("job_ids") or ()), str(c.get("status", "")), evs))
    return sorted(out, key=lambda c: c.candidate_id)


@dataclass
class StageLive:
    """실행 중 단계 현황: 반영된 후보(`cands`), 지금 평가 중인 후보(`pending`, 아직 loss 없음),
    최적화기의 현재 탐색 상자(`box`: 키 → (하한, 상한), 적응형 탐색만), 쓴 평가 수·예산.
    `queued`: 제안됐지만 잡이 아직 하나도 시작 안 한 후보(동시 해석 칸을 기다림). 읽는 쪽이 잡 시작 여부를 알려 줄 때만
    채우고, 알려 주지 않으면 제안된 후보는 모두 `pending`이다(단계 33)."""
    cands: list[Candidate] = field(default_factory=list)
    pending: list[Candidate] = field(default_factory=list)
    box: dict[str, tuple[float, float]] = field(default_factory=dict)
    used: int = 0
    budget: int = 0
    queued: list[Candidate] = field(default_factory=list)


def box_of(state: Any) -> dict[str, tuple[float, float]]:
    """최적화기 스냅샷의 현재 탐색 상자(adaptive_lhs `box_lower`·`box_upper`). 없으면 빈 dict."""
    try:
        p = json.loads(state["payload_json"]) if isinstance(state, dict) else None
        keys = (p.get("space") or {}).get("keys") or []
        lo, hi = p["box_lower"], p["box_upper"]
        return {str(k): (float(a), float(b)) for k, a, b in zip(keys, lo, hi)}
    except (KeyError, TypeError, ValueError, AttributeError):
        return {}


def pending_jobs(stage_id: str, candidate_id: str, stage: Mapping[str, Any]) -> tuple[str, ...]:
    """평가 중 후보의 잡 id(실행 폴더 jobs/ 아래 이름): `<stage>.<candidate>.<case>`(파이프라인 `_requests`와 같음)."""
    return tuple(f"{stage_id}.{candidate_id}.{c.get('case_id')}" for c in stage.get("cases") or []
                 if isinstance(c, Mapping) and c.get("case_id"))


def _cursor_of(cp: Mapping[str, Any], sid: str) -> tuple[Mapping[str, Any] | None, bool]:
    """체크포인트에서 그 단계 커서(Wave 체크포인트의 `cursors`, 없으면 최상위 필드)와 커서 목록이 있는지."""
    cursors = [c for c in cp.get("cursors") or [] if isinstance(c, dict)]
    cur = next((c for c in cursors if c.get("stage_id") == sid), None)
    if cur is None and cp.get("stage_id") == sid:
        cur = cp                                         # 예전 체크포인트(커서 없음): 최상위 필드
    return cur, bool(cursors)


def stage_live_from(stage: Mapping[str, Any], evaluations: Any, checkpoints: Iterable[Any],
                    read_live: Callable[[], Any], started: Callable[[str], bool] | None = None) -> StageLive:
    """단계 현황(읽기 규칙). `evaluations` = 결과 폴더 evaluations.json(없으면 None) — 있으면 완료 단계.
    진행 중이면 `checkpoints`(최신 것부터, 읽지 못한 것은 None)에서 처음 만나는 그 단계 커서의 반영된 후보·제안됐지만
    아직 반영 안 된 후보(평가 중)·탐색 상자를 읽고, 라운드 안에서 케이스가 다 끝난 후보는 `read_live()`(그 단계
    `live/<stage>.json`)에서 가져온다. 최신 Wave 체크포인트에 그 단계가 없으면 아직 시작 전.
    `started(job_id)`를 주면 잡이 하나도 시작 안 한 평가 중 후보는 `queued`로 나눈다(한 라운드를 한 번에 제안하므로
    제안 = 해석 중이 아니다, 단계 33)."""
    sid = str(stage.get("stage_id"))
    mx = _f(stage.get("max_evaluations"))
    budget = int(mx) if math.isfinite(mx) else 0
    if isinstance(evaluations, list):
        cands = candidates_of(evaluations, sid)
        return StageLive(cands, [], {}, len(cands), budget)
    for cp in checkpoints:
        if not isinstance(cp, dict):
            continue
        cur, has_cursors = _cursor_of(cp, sid)
        if cur is None:
            if has_cursors:                              # 최신 Wave에 없고 결과도 없음 = 아직 시작 전
                return StageLive(budget=budget)
            continue
        cands = candidates_of(cur.get("evaluations") or [], sid)
        told = {c.candidate_id for c in cands}
        batch = [c for c in candidates_of(cur.get("batch") or [], sid) if c.candidate_id not in told]
        # 라운드 안에서 케이스가 다 끝난 후보: 파이프라인이 후보마다 live/<stage>.json에 남긴 평가(표시용)
        live = read_live()
        ids = {c.candidate_id for c in batch}
        done = [c for c in candidates_of(live if isinstance(live, list) else [], sid) if c.candidate_id in ids]
        cands = sorted(cands + done, key=lambda c: c.candidate_id)
        finished = {c.candidate_id for c in done}
        waiting = [Candidate(c.candidate_id, float("nan"), c.params, pending_jobs(sid, c.candidate_id, stage),
                             "running") for c in batch if c.candidate_id not in finished]
        going = {c.candidate_id for c in waiting if started is None or any(started(j) for j in c.job_ids)}
        pending = [c for c in waiting if c.candidate_id in going]
        queued = [replace(c, status="queued") for c in waiting if c.candidate_id not in going]
        used = int(_f(cur.get("budget_used"))) if math.isfinite(_f(cur.get("budget_used"))) else len(told)
        return StageLive(cands, pending, box_of(cur.get("optimizer_state")), used + len(done), budget, queued)
    return StageLive(budget=budget)


def last_optimizer_state(stage_id: str, checkpoints: Iterable[Any]) -> dict[str, Any] | None:
    """그 단계의 마지막 최적화기 스냅샷(JSON dict): 최신 체크포인트부터 그 단계 커서에 optimizer_state가 있는 첫 값
    (완료 단계도). 없으면 None."""
    for cp in checkpoints:
        if not isinstance(cp, dict):
            continue
        cur, _ = _cursor_of(cp, stage_id)
        state = None if cur is None else cur.get("optimizer_state")
        if isinstance(state, dict):
            return state
    return None


def last_box(stage_id: str, checkpoints: Iterable[Any]) -> dict[str, tuple[float, float]]:
    """그 단계의 마지막 탐색 상자: `last_optimizer_state`의 상자. 적응형 탐색이 아니면(스냅샷에 상자 없음) 빈 dict —
    그 자리에서 멈춰 나머지 체크포인트를 읽지 않는다."""
    state = last_optimizer_state(stage_id, checkpoints)
    return {} if state is None else box_of(state)


# ---------------------------------------------------------------- 식별성 표본(첫 DOE)

BASIS_LHS_ALL = "lhs_all"            # lhs_search@*: 고정 상자 LHS 후보 전부
BASIS_INITIAL_DOE = "initial_doe"    # adaptive_lhs@*: 시작 상자의 첫 DOE 라운드
BASIS_UNKNOWN = "unknown"            # 그 밖의 최적화기·판독 불가(표본 부족으로 본다)


@dataclass(frozen=True)
class DoeSample:
    """식별성 표본(단계 20 §6.3): 후보 index(`c0001` → 0) 구간 [start, stop)에서 `skip`을 뺀 것(stop None = 끝까지,
    `basis` unknown이면 없음). `box` = 표본을 뽑은 상자(키 → (하한, 상한)), `log_keys` = 그 상자를 log10 좌표로 나눠
    뽑은 키(정규화도 그 좌표에서)."""
    basis: str
    box: dict[str, tuple[float, float]] = field(default_factory=dict)
    log_keys: frozenset[str] = frozenset()
    start: int = 0
    stop: int | None = None
    skip: frozenset[int] = frozenset()

    def has(self, candidate_id: str) -> bool:
        if self.basis == BASIS_UNKNOWN:
            return False
        i = candidate_index(candidate_id)
        return i is not None and i >= self.start and (self.stop is None or i < self.stop) and i not in self.skip


def candidate_index(candidate_id: str) -> int | None:
    """최적화기 후보 ID(`c0001`, index + 1)의 index. 형식이 다르면 None."""
    s = str(candidate_id)
    return int(s[1:]) - 1 if len(s) > 1 and s[0] == "c" and s[1:].isdigit() and int(s[1:]) > 0 else None


def _space_box(space: Mapping[str, Any], lower: Sequence[Any], upper: Sequence[Any],
               log: Sequence[bool]) -> tuple[dict[str, tuple[float, float]], frozenset[str]]:
    keys = [str(k) for k in space.get("keys") or []]
    if not keys or not (len(lower) == len(upper) == len(keys)):
        raise ValueError("상자 차원 오류")
    box = {k: (float(a), float(b)) for k, a, b in zip(keys, lower, upper)}
    return box, frozenset(k for k, lg in zip(keys, log) if lg)


def _log_mask(space: Mapping[str, Any], legacy: bool) -> tuple[bool, ...]:
    """최적화기의 log 눈금 규칙(`SearchSpace.log_mask`). `legacy`(lhs_search@1): log_scale이 없으면 모두 선형."""
    sp = SearchSpace.from_jsonable(dict(space))
    if legacy and not sp.log_scale:
        return (False,) * len(sp.keys)
    return sp.log_mask()


def doe_sample(stage: Mapping[str, Any] | None, state: Any) -> DoeSample:
    """식별성 표본 규칙(단계 20 §6.3·§8.1). 공간을 고르게 채운 표본만 쓴다(적응형 탐색의 수축 라운드는 뺀다).
    - `lhs_search@*`: 평가된 후보 전부, 상자 = 계획 탐색 범위(`stage.search`).
    - `adaptive_lhs@*`: 최적화기 스냅샷(`state`, 체크포인트 커서의 optimizer_state)의 첫 라운드 —
      index [s, s + rounds[0])(s = starts[0], @1·@2는 0). 상자 = round_boxes[0](@3, 재중심 뒤 DOE 시작 상자) 또는
      공간 lower·upper(@1·@2). 첫 라운드 첫 표본이 초기값 점(`starts[0] == 0`이고 공간에 initial)이면 뺀다. @3 재중심
      평가(초기점·확인)는 starts[0] 앞이라 빠진다. 재중심 중(phase probe)·재중심에서 멈춤(stopped)이면 빈 표본.
    - 그 밖의 최적화기, 스냅샷이 없거나 읽지 못함 → unknown(표본 없음)."""
    st = stage or {}
    ref = str(st.get("optimizer_ref") or "")
    try:
        if ref.startswith("lhs_search@"):
            space = st.get("search") or {}
            box, logs = _space_box(space, space.get("lower") or [], space.get("upper") or [],
                                   _log_mask(space, legacy=True))
            return DoeSample(BASIS_LHS_ALL, box, logs)
        if ref.startswith("adaptive_lhs@") and isinstance(state, dict):
            p = json.loads(state["payload_json"])
            space = p["space"]
            log = _log_mask(space, legacy=False)
            rounds = [int(n) for n in p["rounds"]]
            if "starts" in p:                                    # @3
                lo, hi = p["round_boxes"][0]
                box, logs = _space_box(space, lo, hi, log)
                start = int(p["starts"][0])
                if p.get("phase", "doe") != "doe":               # 재중심 중이거나 멈춤: DOE 전
                    return DoeSample(BASIS_INITIAL_DOE, box, logs, start, start)
            else:                                                # @1·@2
                box, logs = _space_box(space, space["lower"], space["upper"], log)
                start = 0
            seeded = start == 0 and len(space.get("initial") or ()) == len(box)
            return DoeSample(BASIS_INITIAL_DOE, box, logs, start, start + rounds[0],
                             frozenset({0}) if seeded else frozenset())
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        pass
    return DoeSample(BASIS_UNKNOWN)


def best_of(cands: Sequence[Candidate]) -> Candidate | None:
    ok = [c for c in cands if np.isfinite(c.loss)]
    return min(ok, key=lambda c: (c.loss, c.candidate_id)) if ok else None


def best_so_far(losses: Sequence[float]) -> list[float]:
    out, cur = [], float("inf")
    for v in losses:
        if np.isfinite(v):
            cur = min(cur, v)
        out.append(cur if np.isfinite(cur) else float("nan"))
    return out


# ---------------------------------------------------------------- 경계 비율

def bound_fraction(value: float, lower: float | None, upper: float | None) -> float | None:
    """(value − lower)/(upper − lower). 범위가 없거나 뒤집혔거나 값이 유한하지 않으면 None."""
    if lower is None or upper is None or not upper > lower or not math.isfinite(value):
        return None
    return (value - lower) / (upper - lower)


def near_bound(fraction: float | None, tol: float = AT_BOUND_FRACTION) -> bool:
    """경계 비율이 tol 이하이거나 1 − tol 이상이면(범위 밖 포함) 경계에 붙음."""
    return fraction is not None and (fraction <= tol or fraction >= 1.0 - tol)


@dataclass
class ParamRow:
    key: str
    value: float
    unit: str
    lower: float | None
    upper: float | None
    box: tuple[float, float] | None = None          # 최적화기의 현재 탐색 상자(적응형 탐색, 실행 중)
    pending: tuple[float, ...] = ()                 # 지금 평가 중인 후보들의 값
    evaluating: bool = False                        # value가 최적값이 아니라 평가 중 후보 값(아직 반영된 후보 없음)
    grade: str = ""                                 # 물리 타당성 등급(단계 22 K1): "" | caution | at_limit | unphysical
    grade_tip: str = ""                             # 등급 툴팁(범위·한계·출처)

    def frac(self, v: float) -> float | None:
        return bound_fraction(v, self.lower, self.upper)

    @property
    def fraction(self) -> float | None:
        return self.frac(self.value)

    @property
    def at_bound(self) -> bool:
        """탐색 범위의 1% 이내로 경계에 붙었는가(평가 중 값은 판정하지 않음)."""
        return not self.evaluating and near_bound(self.fraction)


def param_rows(stage: Mapping[str, Any] | None, best: Candidate | None,
               explored: Sequence[Candidate] = (), *, box: Mapping[str, tuple[float, float]] | None = None,
               pending: Sequence[Candidate] = ()) -> list[ParamRow]:
    """범위 = 계획 탐색 범위 ∪ 현재 탐색 상자 ∪ 실제로 평가한 점·평가 중인 점(적응형 탐색이 상자를 옮기면 계획 범위
    밖도 탐색한다, stage15). 반영된 후보가 아직 없으면 평가 중 첫 후보의 값을 보여 준다(`evaluating`)."""
    shown = best if best is not None else (pending[0] if pending else None)
    if shown is None:
        return []
    s = (stage or {}).get("search") or {}
    keys = list(s.get("keys") or [])
    units = list(s.get("units") or [])
    box = box or {}
    rows = []
    for k in sorted(shown.params):
        pv = tuple(c.params[k] for c in pending if k in c.params and math.isfinite(c.params[k]))
        if k in keys:
            i = keys.index(k)
            lo, hi = _f(s["lower"][i]), _f(s["upper"][i])
            b = box.get(k)
            vals = [c.params[k] for c in (*explored, *pending) if k in c.params and math.isfinite(c.params[k])]
            vals += [v for v in (b or ()) if math.isfinite(v)]
            if vals and math.isfinite(lo) and math.isfinite(hi):
                lo, hi = min(lo, *vals), max(hi, *vals)
            rows.append(ParamRow(k, shown.params[k], str(units[i]) if i < len(units) else "", lo, hi, b, pv,
                                 best is None))
        else:
            rows.append(ParamRow(k, shown.params[k], "", None, None, None, pv, best is None))
    return rows


# ---------------------------------------------------------------- 곡선

@dataclass
class Observation:
    case_id: str
    x_kind: str
    x_unit: str
    y_unit: str
    x: np.ndarray
    mean: np.ndarray
    lo: np.ndarray
    hi: np.ndarray
    synthetic: bool = False
    target: tuple[np.ndarray, np.ndarray] | None = None      # 목적함수가 견주는 곡선(여러 벌이면 평균이 아닐 수 있다). None = `mean`


def curve_from_result(result: Any, x_kind: str = "") -> tuple[np.ndarray, np.ndarray] | None:
    """simulation_result.json(dict)에서 x_kind가 맞는 곡선(없으면 첫 곡선)의 (x, y). 곡선이 없으면 None."""
    if not (isinstance(result, dict) and result.get("curves")):
        return None
    cs = [c for _, c in result["curves"]]
    c = next((c for c in cs if c.get("x_kind") == x_kind), cs[0])
    return np.asarray(c.get("x", []), dtype=float), np.asarray(c.get("y", []), dtype=float)


def case_of_job(job_id: str) -> str:
    return job_id.rsplit(".", 1)[-1]


@dataclass(frozen=True)
class AlignedCurve:
    """모니터 표시용 해석 F–t 곡선: 목적함수 시간 정렬을 적용한 (x, y), 당긴 양 [s](정렬 안 하면 None),
    펄스가 끝나기 전에 해석이 끝났는지(종료 시간 부족)."""
    xy: tuple[np.ndarray, np.ndarray]
    shift_s: float | None = None
    incomplete: bool = False


def _time_curve(x: np.ndarray, y: np.ndarray) -> CurveSeries | None:
    try:
        return CurveSeries(np.asarray(x, dtype=float), np.asarray(y, dtype=float), AxisKind.TIME, AxisKind.FORCE,
                           "s", "N", None)
    except MatfitError:
        return None


def _onset(objective: Mapping[str, Any], observed: CurveSeries, simulated: CurveSeries) -> float | None:
    """평가와 같은 규칙으로 해석 곡선을 앞으로 당길 시간 [s]. 구할 수 없으면 None."""
    force = objective.get("onset_force_n")
    try:
        return onset_shift_s(observed, simulated, "onset", float(objective.get("onset_fraction", 0.05)),
                             float(force) if force is not None else None)
    except (MatfitError, TypeError, ValueError):
        return None


def align_for_display(stage: Mapping[str, Any] | None, obs: "Observation | None",
                      xy: tuple[np.ndarray, np.ndarray]) -> AlignedCurve:
    """Stage 목적함수(계획 스냅샷)가 F–t 시작점 정렬이면 평가와 같은 규칙(`onset_shift_s`)으로 해석 곡선을 옮긴다
    (이슈 88). F–δ·정렬 안 함·곡선 이상이면 그대로."""
    obj = (stage or {}).get("objective") or {}
    if not isinstance(obj, Mapping) or obj.get("curve") != "force_time":
        return AlignedCurve(xy)
    sim = _time_curve(*xy)
    if sim is None:
        return AlignedCurve(xy)
    incomplete = pulse_incomplete(sim)
    if obs is None or obj.get("time_align", "none") != "onset" or obs.x_kind != "time":
        return AlignedCurve(xy, None, incomplete)
    ob = _time_curve(obs.x, obs.mean)
    if ob is None:
        return AlignedCurve(xy, None, incomplete)
    shift = _onset(obj, ob, sim)
    if shift is None:
        return AlignedCurve(xy, None, incomplete)
    x = np.asarray(xy[0], dtype=float) - shift
    if obj.get("compare_range") == "observed" and x[-1] >= ob.x[-1]:     # 데이터가 있는 시간까지만 견준다: 해석은 충분히 길다
        incomplete = False
    return AlignedCurve((x, xy[1]), shift, incomplete)


@dataclass(frozen=True)
class FilteredCurves:
    """떨림을 거른 뒤 견주는 단계의 그림 자료. 해석 곡선은 후보 ID로 찾고, 거르지 않은 곡선은 시작점만 맞춘 것이다."""
    lowpass_hz: float
    test: tuple[np.ndarray, np.ndarray]
    simulated: dict[str, tuple[np.ndarray, np.ndarray]]
    raw_test: tuple[np.ndarray, np.ndarray]
    raw_simulated: dict[str, tuple[np.ndarray, np.ndarray]]


def judging_stage(plan: Mapping[str, Any] | None, stage: Mapping[str, Any] | None, case_id: str) -> Mapping[str, Any] | None:
    """이 케이스의 지표를 재는 목적함수가 든 단계: 피팅 단계는 자기 자신, 검증 단계는 같은 시험의 마지막 피팅 단계(리포트의 검증 절과
    같다)."""
    if stage is None or stage.get("kind") != "validate":
        return stage
    test = next((c.get("test_id") for c in stage.get("cases") or () if str(c.get("case_id")) == case_id), None)
    return next((s for s in reversed((plan or {}).get("stages") or ()) if s.get("kind") == "fit" and s.get("test_id") == test), None)


def filtered_for_display(stage: Mapping[str, Any] | None, obs: Observation | None,
                         curves: Mapping[str, tuple[np.ndarray, np.ndarray]]) -> FilteredCurves | None:
    """목적함수가 곡선을 거르는 단계(`lowpass_hz`)면 평가와 같은 순서로(시작점 맞춤 → 자르기 → 거르기) 만든 곡선. 이미 시작점을 맞춘
    곡선을 주어도 결과가 같다. 거르지 않는 단계거나 시험 곡선이 없으면 None."""
    obj = (stage or {}).get("objective") or {}
    hz = float(obj.get("lowpass_hz") or 0.0)
    test = _time_curve(*(obs.target or (obs.x, obs.mean))) if hz and obs is not None and obs.x_kind == "time" else None
    if test is None:
        return None
    simulated, raw = {}, {}
    for cid, xy in curves.items():
        sim = _time_curve(*xy)
        if sim is None:
            continue
        shift = _onset(obj, test, sim) if obj.get("time_align") == "onset" else None
        moved = sim if shift is None else shift_time(sim, shift)
        smooth = judged_curves(test, moved, hz)[1]
        simulated[cid], raw[cid] = (smooth.x, smooth.y), (moved.x, moved.y)
    smooth = judged_curves(test, test, hz)[0]
    return FilteredCurves(hz, (smooth.x, smooth.y), simulated, (test.x, test.y), raw)
