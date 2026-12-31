"""평가·순위·게이트 (메쉬를 모른다)."""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Literal

import numpy as np

from . import units as U
from .curves import (
    ABSORBED_ENERGY, AxisKind, CurveSeries, FailureRule, FlexureGeometry, absorbed_energy, crop, impact_features,
    load_span, metric_summary, feature_value, onset_shift_s, overlap_range, pulse_incomplete, resample_common, shift_time,
    span_slope,
)
from .errors import ErrorCode, MatfitError
from .first_failure import first_failure
from .hashing import OMIT_DEFAULT, content_hash
from .lowpass import lowpass
from .specimens import ObservationSet

if TYPE_CHECKING:
    from .results import SimulationResult, StageResult


@dataclass(frozen=True, slots=True)
class MetricSpec:
    name: str
    weight: float = 1.0
    required_pct: float = 10.0
    challenge_pct: float = 5.0


@dataclass(frozen=True, slots=True)
class ObjectiveSpec:
    objective_id: str
    curve: Literal["force_displacement", "force_time"]
    metrics: tuple[MetricSpec, ...]
    r2_weight: float = 0.5
    failure_weight: float = 0.0
    failure_required: bool = False
    min_overlap_fraction: float = 0.5
    stiffness_fraction: float = 0.2
    failure_rule: FailureRule = FailureRule()
    # F–t 시간 정렬(이슈 88). "onset" = 같은 절대 하중 수준을 처음 넘는 시점을 시험·해석에서 찾아 해석 곡선을
    # 시험 시작점으로 옮긴 뒤 R²·지표를 계산한다. 수준 = onset_force_n [N](있으면) 또는 시험 피크 × onset_fraction.
    # 기본값이면 JSON·해시에서 빠져 예전 프로필(v1)·계획 해시가 그대로다.
    time_align: Literal["none", "onset"] = field(default="none", metadata={OMIT_DEFAULT: True})
    onset_fraction: float = field(default=0.05, metadata={OMIT_DEFAULT: True})
    onset_force_n: float | None = field(default=None, metadata={OMIT_DEFAULT: True})
    # 견주는 구간. "full" = 해석 곡선 전체에서 지표를 구한다. "observed" = 시험 데이터가 있는 시간까지만 견주고 R²도 데이터의 점
    # 수로 본다: 해석은 데이터보다 길게 풀어 하중이 남은 채 끝난 데이터에서는 충격량이 어긋난다.
    # "before_failure"(하중–변위 전용) = 시험 곡선을 첫 파손(`failure_rule.drop_fraction` 강하)까지 자르고 해석도 그 변위까지만 견준다.
    compare_range: Literal["full", "observed", "before_failure"] = field(default="full", metadata={OMIT_DEFAULT: True})
    # 이 주파수 [Hz] 위의 떨림을 시험·해석 양쪽에서 지운 뒤 지표와 R²을 구한다(0 = 거르지 않음). 시작점은 거르기 전 곡선에서 맞춘다.
    lowpass_hz: float = field(default=0.0, metadata={OMIT_DEFAULT: True})
    # 강성을 읽는 하중 구간(자른 시험 곡선의 최대 하중 비율, "before_failure"와 함께만). 시험에서 두 하중을 처음 넘는 변위 구간을 정하고
    # 시험·해석 모두 그 구간의 최소제곱 기울기를 쓴다. None = 예전처럼 최대 하중의 `stiffness_fraction`까지의 점.
    stiffness_range: tuple[float, float] | None = field(default=None, metadata={OMIT_DEFAULT: True})
    # 결과에 층별 강도 계산(시험 최대 하중과 찾은 탄성계수로, 해석 없음)을 붙인다.
    strength: bool = field(default=False, metadata={OMIT_DEFAULT: True})

    def __post_init__(self) -> None:
        bad = []
        if self.time_align not in ("none", "onset"):
            bad.append(f"time_align은 none 또는 onset: {self.time_align!r}")
        if self.time_align == "onset" and self.curve != "force_time":
            bad.append("time_align onset은 force_time 곡선에서만 쓴다")
        if self.compare_range not in ("full", "observed", "before_failure"):
            bad.append(f"compare_range는 full, observed 또는 before_failure: {self.compare_range!r}")
        bad += self._before_failure_issues()
        if not (isinstance(self.onset_fraction, (int, float)) and 0.0 < self.onset_fraction < 1.0):
            bad.append(f"onset_fraction은 0과 1 사이: {self.onset_fraction!r}")
        f = self.onset_force_n
        if f is not None and not (isinstance(f, (int, float)) and math.isfinite(f) and f > 0):
            bad.append(f"onset_force_n은 양수: {f!r}")
        hz = self.lowpass_hz
        if not (isinstance(hz, (int, float)) and math.isfinite(hz) and hz >= 0):
            bad.append(f"lowpass_hz는 0 이상의 수: {hz!r}")
        elif hz and self.curve != "force_time":
            bad.append("lowpass_hz는 force_time 곡선에서만 쓴다")
        elif hz and self.compare_range != "observed":                # 두 곡선을 같은 구간으로 잘라야 끝의 처리가 같다(`lowpass`)
            bad.append("lowpass_hz는 compare_range observed와 함께 쓴다")
        if bad:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"목적함수 {self.objective_id}: " + "; ".join(bad))

    def _before_failure_issues(self) -> list[str]:
        """파손 전까지만 견주는 설정(`before_failure`·`stiffness_range`·`strength`)의 어긋남."""
        out = []
        before = self.compare_range == "before_failure"
        if before and self.curve != "force_displacement":
            out.append("compare_range before_failure는 force_displacement 곡선에서만 쓴다")
        if before and (self.failure_required or self.failure_weight > 0 or judges_failure(self)):
            out.append("compare_range before_failure에는 파손 지점의 지표·파손 일치를 넣을 수 없다")
        r = self.stiffness_range
        if r is not None:
            if not before:
                out.append("stiffness_range는 compare_range before_failure와 함께 쓴다")
            if not (isinstance(r, tuple) and len(r) == 2 and all(isinstance(v, (int, float)) for v in r)
                    and 0.0 <= r[0] < r[1] <= 1.0):
                out.append(f"stiffness_range는 0과 1 사이의 커지는 두 수: {r!r}")
        if not isinstance(self.strength, bool):
            out.append(f"strength는 true 또는 false: {self.strength!r}")
        elif self.strength and not before:
            out.append("strength는 compare_range before_failure와 함께 쓴다")
        return out


@dataclass(frozen=True, slots=True)
class MetricResult:
    name: str
    unit: str
    observed: float | None
    simulated: float | None
    rel_error_pct: float | None
    verdict: Literal["challenge_pass", "pass", "fail", "not_evaluated"]


@dataclass(frozen=True, slots=True)
class Evaluation:
    case_id: str
    metrics: tuple[MetricResult, ...]
    r2: float | None
    failure_match: bool | None
    status: Literal["evaluated", "not_evaluated"]
    loss: float | None
    notes: tuple[str, ...] = ()
    # 시간 정렬로 해석 곡선을 앞으로 당긴 양 [s](해석 시작점 − 시험 시작점). 정렬 안 하면 None(JSON에서 빠짐).
    time_shift_s: float | None = field(default=None, metadata={OMIT_DEFAULT: True})
    # 파손 전까지만 견주는 목적함수(`compare_range` before_failure)가 견준 마지막 변위 [mm]. 다른 목적함수는 None(JSON에서 빠짐).
    compare_until: float | None = field(default=None, metadata={OMIT_DEFAULT: True})


_METRIC_UNITS = {
    "stiffness": U.STIFFNESS, "max_load": U.FORCE, "failure_energy": U.ENERGY,
    "failure_stress": U.STRESS, "failure_displacement": U.LENGTH,
    "peak_force": U.FORCE, "peak_time": U.TIME, "impulse": U.IMPULSE,
    "rise_time": U.TIME, "contact_time": U.TIME, "loading_slope": U.FORCE_RATE,
    ABSORBED_ENERGY: U.ENERGY,
}
_EPS_OBS = 1e-12
FAILURE_METRICS = ("failure_energy", "failure_stress", "failure_displacement")     # 파손 지점에서만 구하는 지표


def judges_failure(spec: ObjectiveSpec) -> bool:
    """파손 지점의 값을 점수에 넣는 목적함수인가. 시험과 해석 어느 한쪽에라도 파손이 없으면 점수를 내지 못한다(`evaluate`)."""
    return any(m.weight > 0 and m.name in FAILURE_METRICS for m in spec.metrics)


def _features(curve, spec: ObjectiveSpec, geom):
    if spec.curve == "force_displacement":
        return metric_summary(curve, geom, spec.failure_rule, spec.stiffness_fraction), None
    return None, impact_features(curve)


def align_simulated(observed: CurveSeries, simulated: CurveSeries,
                    spec: ObjectiveSpec) -> tuple[CurveSeries, float | None]:
    """목적함수 정렬 설정대로 해석 곡선을 시간 이동한 곡선과 이동량. 정렬 안 하면 (원본, None)."""
    if spec.curve != "force_time" or spec.time_align != "onset":
        return simulated, None
    shift = onset_shift_s(observed, simulated, spec.time_align, spec.onset_fraction, spec.onset_force_n)
    if shift is None:
        return simulated, None
    return shift_time(simulated, shift), shift


def _common_range(obs, sim, min_fraction: float) -> tuple[float, float] | None:
    """측정·해석이 겹치는 x 구간. 측정 구간의 min_fraction보다 짧으면 None."""
    rng = overlap_range([obs, sim])
    extent = float(obs.x[-1] - obs.x[0])
    return None if rng is None or (rng[1] - rng[0]) < min_fraction * extent else rng


def _absorbed_energies(obs, sim, min_fraction: float) -> tuple[float | None, float | None]:
    """겹치는 변위 구간에서 구한 측정·해석의 흡수 에너지. F–δ 곡선이 아니거나 겹침이 짧으면 둘 다 None."""
    if obs.x_kind != AxisKind.DISPLACEMENT or sim.x_kind != AxisKind.DISPLACEMENT:
        return None, None
    rng = _common_range(obs, sim, min_fraction)
    return (None, None) if rng is None else (absorbed_energy(obs, rng), absorbed_energy(sim, rng))


@dataclass(frozen=True, slots=True)
class BeforeFailure:
    """파손 전까지만 견주는 목적함수(`compare_range` before_failure)가 시험 곡선에서 정하는 것."""
    target: CurveSeries                      # 첫 파손까지 자른 시험 곡선
    until: float                             # 첫 파손 변위 [mm](급락이 없으면 최대 하중의 변위)
    span: tuple[float, float] | None         # 강성을 읽는 변위 구간. `stiffness_range`가 없거나 정할 수 없으면 None

    def stiffness(self, curve: CurveSeries) -> float | None:
        """`span`에서 읽은 기울기. 곡선이 그 구간을 다 덮지 않으면 None."""
        return None if self.span is None else span_slope(curve, *self.span)


def before_failure(target: CurveSeries, spec: ObjectiveSpec) -> BeforeFailure:
    """시험 곡선을 첫 파손까지 자르고 강성을 읽는 변위 구간을 정한다. 평가·결과 요약·피팅 도우미가 같은 구간을 쓴다."""
    ff = first_failure(target, spec.failure_rule.drop_fraction)
    until = ff.x if ff.index > 0 else float(target.x[-1])
    span = load_span(target, *spec.stiffness_range, until) if spec.stiffness_range else None
    return BeforeFailure(crop(target, target.x[0], until), until, span)


def _simulated_break(part: CurveSeries, drop: float, failure_off: bool) -> float | None:
    """시험의 첫 파손까지 남긴 해석 곡선에서 해석이 먼저 파손한 변위(떨어지기 직전의 최대점). 파손하지 않았으면 None.

    파손을 켠 채 푼 해석은 첫 강하에서 자른다: 한 층만 먼저 깨져도 하중이 다시 올라, 그 뒤까지 견주면 탄성계수가 크게 틀린 후보의
    기울기가 우연히 맞는다. 파손을 모두 끄고 푼 해석(`SimulationResult.failure_off`)의 강하는 누르개와 시편이 부딪히며 생긴 떨림이라 하중이
    계속 올라 앞선 봉우리를 되찾는다. 끝까지 되찾지 못한 강하(= 이 구간의 최대점 뒤의 강하)만 자른다."""
    if not failure_off:
        ff = first_failure(part, drop, noisy=False)
        return ff.x if ff.dropped and ff.index > 0 else None
    peak = int(np.argmax(part.y))
    top = float(part.y[peak])
    broke = peak > 0 and top > 0 and bool((part.y[peak:] <= (1.0 - drop) * top).any())
    return float(part.x[peak]) if broke else None


def _simulated_before(cut: BeforeFailure, sim: CurveSeries, spec: ObjectiveSpec,
                      failure_off: bool) -> tuple[CurveSeries, float, str]:
    """시험의 첫 파손까지, 그 전에 해석이 먼저 파손하면 거기까지 남긴 해석 곡선 · 견준 마지막 변위 · 강성 구간을 덮지 못한
    까닭(`sim_failed_early` 해석이 먼저 파손, `sim_short` 해석이 짧게 끝남, 덮었으면 "")."""
    part = crop(sim, cut.target.x[0], cut.until)
    broke = _simulated_break(part, spec.failure_rule.drop_fraction, failure_off)
    if broke is not None:
        part = crop(part, part.x[0], broke)
    end = min(cut.until, float(part.x[-1]))
    missing = cut.span is not None and cut.stiffness(part) is None
    return part, end, "" if not missing else "sim_short" if broke is None else "sim_failed_early"


def _r2(obs, sim, min_fraction: float, n_points: int = 201) -> tuple[float | None, str | None]:
    rng = _common_range(obs, sim, min_fraction)
    if rng is None:
        return None, "insufficient_overlap"
    _, ys = resample_common([obs, sim], n_points, rng)
    ss_tot = float(((ys[0] - ys[0].mean()) ** 2).sum())
    if ss_tot == 0.0:
        return None, "r2_undefined"
    ss_res = float(((ys[0] - ys[1]) ** 2).sum())
    return 1.0 - ss_res / ss_tot, None


def _smoothed(curve: CurveSeries, start: float, cutoff_hz: float) -> CurveSeries:
    """떨림을 거른 곡선. `start`보다 늦게 시작하는 곡선은 그 앞을 하중 0으로 잇는다: 부딪힌 때부터 시작하는 해석과 그 전부터 잰
    데이터에서 거르며 앞으로 번진 충격량이 똑같이 세어지게."""
    x, y = curve.x, curve.y
    if start < x[0]:
        count = math.ceil((x[0] - start) * x.size / (x[-1] - x[0]))
        x, y = np.concatenate((np.linspace(start, x[0], count, endpoint=False), x)), np.concatenate((np.zeros(count), y))
    return replace(curve, x=x, y=lowpass(x, y, cutoff_hz))


def judged_curves(target: CurveSeries, simulated: CurveSeries, lowpass_hz: float) -> tuple[CurveSeries, CurveSeries]:
    """지표와 R²을 재는 (시험, 해석) 곡선: 시작점을 맞춘 해석(`align_simulated`)을 데이터가 있는 시간까지만 남기고, `lowpass_hz`가 0이
    아니면 두 곡선의 떨림을 거른다. 결과 화면과 리포트도 이 곡선을 그린다."""
    simulated = crop(simulated, target.x[0], target.x[-1])
    if not lowpass_hz:
        return target, simulated
    return _smoothed(target, target.x[0], lowpass_hz), _smoothed(simulated, target.x[0], lowpass_hz)


def evaluate(
    observed: ObservationSet, simulated: "SimulationResult", spec: ObjectiveSpec,
    geom: FlexureGeometry | None = None,
) -> Evaluation:
    sim_curve = simulated.curve(spec.curve)
    if sim_curve is None:
        return Evaluation(observed.case_id, (), None, None, "not_evaluated", None, ("OUTPUT_MISSING",))
    notes: list[str] = []
    shift: float | None = None
    until_data_ends = spec.compare_range == "observed"
    if spec.curve == "force_time":
        incomplete = pulse_incomplete(sim_curve)
        sim_curve, shift = align_simulated(observed.target, sim_curve, spec)
        if incomplete and not (until_data_ends and sim_curve.x[-1] >= observed.target.x[-1]):
            notes.append("sim_pulse_incomplete")       # 해석 종료시간 부족: 지표가 하한값, 종료시간을 늘린다
        if spec.time_align == "onset" and shift is None:
            notes.append("onset_not_found")
    target, r2_points, min_overlap = observed.target, 201, spec.min_overlap_fraction
    compare_until: float | None = None
    if until_data_ends:
        target, sim_curve = judged_curves(target, sim_curve, spec.lowpass_hz)
        r2_points = max(r2_points, int(target.x.size))
    cut = before_failure(target, spec) if spec.compare_range == "before_failure" else None
    if cut is not None:
        target = cut.target
        sim_curve, compare_until, missing = _simulated_before(cut, sim_curve, spec, simulated.failure_off)
        if missing:
            notes.append(missing)
        elif cut.span is not None:      # 강성 구간을 덮은 해석은 먼저 파손했어도 파손 전까지의 곡선으로 견준다
            min_overlap = 0.0
    obs_s, obs_i = _features(target, spec, geom)
    sim_s, sim_i = _features(sim_curve, spec, geom)
    if cut is not None and spec.stiffness_range is not None:
        obs_s = replace(obs_s, stiffness=cut.stiffness(target))
        sim_s = replace(sim_s, stiffness=cut.stiffness(sim_curve))
    results: list[MetricResult] = []
    for m in spec.metrics:
        if m.name == ABSORBED_ENERGY:
            o, s = _absorbed_energies(target, sim_curve, min_overlap)
        else:
            o, s = feature_value(m.name, obs_s, obs_i), feature_value(m.name, sim_s, sim_i)
        unit = _METRIC_UNITS[m.name]
        if o is None or s is None or abs(o) < _EPS_OBS:
            results.append(MetricResult(m.name, unit, o, s, None, "not_evaluated"))
            continue
        rel = 100.0 * abs(s - o) / abs(o)
        verdict = "challenge_pass" if rel <= m.challenge_pct + 1e-9 else "pass" if rel <= m.required_pct + 1e-9 else "fail"
        results.append(MetricResult(m.name, unit, o, s, rel, verdict))  # type: ignore[arg-type]
    r2, r2_note = _r2(target, sim_curve, min_overlap, r2_points)
    if r2_note:
        notes.append(r2_note)
    fmatch = None
    if cut is None and observed.failure_observed is not None and simulated.failure is not None:
        fmatch = observed.failure_observed == simulated.failure

    not_eval = False
    num = den = 0.0
    for m, r in zip(spec.metrics, results):
        if m.weight <= 0:
            continue
        if r.rel_error_pct is None:
            not_eval = True
            continue
        num += m.weight * min(r.rel_error_pct / 100.0, 10.0)
        den += m.weight
    loss = num / den if den > 0 else 0.0
    if spec.r2_weight > 0:
        if r2 is None:
            not_eval = True
        else:
            loss += spec.r2_weight * (1.0 - r2)
    if spec.failure_required and fmatch is None:
        not_eval = True
    if spec.failure_weight > 0:
        if fmatch is None:
            notes.append("failure_undetermined")
        else:
            loss += spec.failure_weight * (0.0 if fmatch else 1.0)
    if not_eval:
        return Evaluation(observed.case_id, tuple(results), r2, fmatch, "not_evaluated", None, tuple(notes),
                          shift, compare_until)
    return Evaluation(observed.case_id, tuple(results), r2, fmatch, "evaluated", loss, tuple(notes), shift,
                      compare_until)


def unmeasured_reason(ev: Evaluation, spec: ObjectiveSpec) -> str:
    """곡선은 있는데 목적함수 값을 계산하지 못한 평가의 이유 글. 계산한 평가와, 곡선이 없어 오류 코드가 이유인 평가는 ""."""
    if ev.status == "evaluated" or not ev.metrics:
        return ""
    if "sim_failed_early" in ev.notes:
        return ("해석 하중이 시험이 파손하기 전에 크게 떨어져 기울기를 읽는 구간까지 이어지지 않았습니다 — 이 재료 값의 파손값이 시험에 "
                "비해 너무 작거나, 해석 하중이 크게 떨리는지 곡선 겹쳐 보기에서 확인하세요")
    if "sim_short" in ev.notes:
        return "해석이 기울기를 읽는 변위까지 가지 못했습니다 — 해석 종료 시간을 늘리세요"
    if "insufficient_overlap" in ev.notes:
        return "해석과 시험 데이터가 겹치는 구간이 짧아 견주지 못했습니다"
    weighted = {m.name for m in spec.metrics if m.weight > 0}
    slope = next((m for m in ev.metrics if m.name == "stiffness" and m.name in weighted), None)
    if slope is not None and slope.observed is None:
        return "시험 데이터에서 최대 하중 앞의 점이 모자라 초기 강성을 계산하지 못했습니다"
    if slope is not None and slope.simulated is None:
        return ("해석의 최대 하중이 너무 일찍 나와 초기 강성을 계산할 점이 모자랍니다 — 이 재료 값이 시험에 비해 너무 약할 수 "
                "있습니다")
    return "해석과 시험 데이터를 견줄 값 가운데 계산하지 못한 것이 있습니다"


# ---------------------------------------------------------------- 순위

@dataclass(frozen=True, slots=True)
class RankEntry:
    specimen_id: str
    observed: float | None
    simulated: float | None


@dataclass(frozen=True, slots=True)
class ComparisonSet:
    set_id: str
    condition_id: str
    metric: str
    better: Literal["higher", "lower"]
    entries: tuple[RankEntry, ...]
    tie_tolerance: float = 0.03


@dataclass(frozen=True, slots=True)
class PairOutcome:
    a: str
    b: str
    outcome: Literal["agree", "inversion", "tie", "undetermined"]


@dataclass(frozen=True, slots=True)
class RankSummary:
    set_id: str
    comparable_pairs: int
    inversions: int
    ties: int
    undetermined: int
    status: Literal["evaluated", "not_evaluated"]
    pairs: tuple[PairOutcome, ...]


def is_tie(a: float, b: float, tol: float) -> bool:
    m = max(abs(a), abs(b))
    if m == 0:
        return True
    return abs(a - b) / m <= tol + 1e-12


def compare_rank(group: ComparisonSet) -> RankSummary:
    entries = sorted(group.entries, key=lambda e: e.specimen_id)
    pairs: list[PairOutcome] = []
    for i in range(len(entries)):
        for j in range(i + 1, len(entries)):
            a, b = entries[i], entries[j]
            if None in (a.observed, a.simulated, b.observed, b.simulated):
                outcome = "undetermined"
            elif is_tie(a.observed, b.observed, group.tie_tolerance) or \
                    is_tie(a.simulated, b.simulated, group.tie_tolerance):
                outcome = "tie"
            elif (a.observed > b.observed) == (a.simulated > b.simulated):
                outcome = "agree"
            else:
                outcome = "inversion"
            pairs.append(PairOutcome(a.specimen_id, b.specimen_id, outcome))  # type: ignore[arg-type]
    count = lambda k: sum(1 for p in pairs if p.outcome == k)  # noqa: E731
    comparable = count("agree") + count("inversion")
    return RankSummary(
        set_id=group.set_id, comparable_pairs=comparable, inversions=count("inversion"),
        ties=count("tie"), undetermined=count("undetermined"),
        status="evaluated" if comparable else "not_evaluated", pairs=tuple(pairs),
    )


# ---------------------------------------------------------------- 게이트

# 합격 기준 미달 사유 전부(풀린 후보 없음 `NO_VALID_CANDIDATE`는 빼고: 넘길 값이 없어 늘 멈춘다)
SHORTFALL_CODES = ("METRIC_FAIL", "METRIC_NOT_EVALUATED", "R2_BELOW", "R2_NOT_EVALUATED", "FAILURE_MISMATCH")


@dataclass(frozen=True, slots=True)
class GatePolicy:
    """`preapproved_warnings`: 정책이 `continue_with_warning`일 때 넘길 미달 사유. 비면 `SHORTFALL_CODES` 전부 — 4번 탭에서
    '기준 미달 시'를 '경고만 하고 계속'으로 고른 것이 곧 사전 승인이다(2026-12-28, 전에는 빈 값이면 늘 멈췄다)."""
    profile_id: str
    policy: Literal["stop", "continue_with_warning"]
    required_metrics: tuple[str, ...] = ()
    max_rel_error_pct: float = 10.0
    min_r2: float | None = None
    require_failure_match: bool = False
    preapproved_warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class GateReason:
    code: str
    case_id: str
    detail: str


@dataclass(frozen=True, slots=True)
class GateDecision:
    stage_id: str
    profile_id: str
    policy: str
    outcome: Literal["passed", "continue_with_warning", "stop"]
    reasons: tuple[GateReason, ...]
    result_hash: str
    lock_allowed: bool


def check_gate(result: "StageResult", policy: GatePolicy) -> GateDecision:
    reasons: list[GateReason] = []
    if result.best_candidate_id is None or not result.best_evaluations:
        reasons.append(GateReason("NO_VALID_CANDIDATE", "", f"status={result.status}"))
    else:
        for ev in result.best_evaluations:
            n_before = len(reasons)
            present = {m.name for m in ev.metrics}
            for name in policy.required_metrics:
                if name not in present:  # 요구 지표가 평가에 없으면 통과로 치지 않는다
                    reasons.append(GateReason("METRIC_NOT_EVALUATED", ev.case_id, f"{name}: 평가 없음"))
            for m in ev.metrics:
                if policy.required_metrics and m.name not in policy.required_metrics:
                    continue
                if m.verdict == "not_evaluated" or m.rel_error_pct is None:
                    reasons.append(GateReason("METRIC_NOT_EVALUATED", ev.case_id, m.name))
                elif m.rel_error_pct > policy.max_rel_error_pct:
                    reasons.append(GateReason(
                        "METRIC_FAIL", ev.case_id,
                        f"{m.name}: {m.rel_error_pct:.3f}% > {policy.max_rel_error_pct}%"))
            if ev.status == "not_evaluated" and len(reasons) == n_before:
                reasons.append(GateReason("METRIC_NOT_EVALUATED", ev.case_id, ",".join(ev.notes)))
            if policy.min_r2 is not None:
                if ev.r2 is None:
                    reasons.append(GateReason("R2_NOT_EVALUATED", ev.case_id, ""))
                elif ev.r2 < policy.min_r2:
                    reasons.append(GateReason("R2_BELOW", ev.case_id, f"{ev.r2:.4f} < {policy.min_r2}"))
            if policy.require_failure_match and ev.failure_match is not True:
                reasons.append(GateReason(
                    "FAILURE_MISMATCH", ev.case_id,
                    "undetermined" if ev.failure_match is None else "mismatch"))
    codes = {r.code for r in reasons}
    if not reasons:
        outcome = "passed"
    elif "NO_VALID_CANDIDATE" in codes or policy.policy == "stop":
        outcome = "stop"
    elif codes <= set(policy.preapproved_warnings or SHORTFALL_CODES):
        outcome = "continue_with_warning"
    else:
        outcome = "stop"
    return GateDecision(
        stage_id=result.stage_id, profile_id=policy.profile_id, policy=policy.policy,
        outcome=outcome, reasons=tuple(reasons), result_hash=content_hash(result),  # type: ignore[arg-type]
        lock_allowed=outcome != "stop",
    )
