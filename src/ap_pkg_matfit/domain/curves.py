"""곡선·밴드·CoV·QC·5대 지표·충격 특징량 (모드 무관 공용 계산)."""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Literal, Sequence

import numpy as np

from . import units as U
from .errors import ErrorCode, MatfitError
from .hashing import OMIT_DEFAULT


_trapz = getattr(np, "trapezoid", None) or getattr(np, "trapz")


def _invalid(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg)


class AxisKind(StrEnum):
    DISPLACEMENT = "displacement"
    TIME = "time"
    FORCE = "force"


_AXIS_UNIT = {AxisKind.DISPLACEMENT: U.LENGTH, AxisKind.TIME: U.TIME, AxisKind.FORCE: U.FORCE}


def _frozen_copy(a: np.ndarray) -> np.ndarray:
    out = np.array(a, dtype=np.float64, copy=True)
    out.flags.writeable = False
    return out


@dataclass(frozen=True, eq=False, slots=True)
class CurveSeries:
    x: np.ndarray
    y: np.ndarray
    x_kind: AxisKind
    y_kind: AxisKind
    x_unit: str
    y_unit: str
    source_sha256: str | None
    synthetic: bool = False
    label: str = ""
    history: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        x = np.array(self.x, dtype=np.float64, copy=True)
        y = np.array(self.y, dtype=np.float64, copy=True)
        if x.ndim != 1 or y.ndim != 1 or x.shape != y.shape:
            raise _invalid("곡선 x, y는 같은 길이의 1-D 배열이어야 한다")
        if x.size < 2:
            raise _invalid("곡선은 점이 2개 이상이어야 한다")
        if not (np.isfinite(x).all() and np.isfinite(y).all()):
            raise _invalid("곡선에 NaN/inf가 있다")
        if not (np.diff(x) > 0).all():
            raise _invalid("x는 엄격 증가여야 한다(비단조/중복 x)")
        if self.x_kind not in (AxisKind.DISPLACEMENT, AxisKind.TIME) or self.y_kind != AxisKind.FORCE:
            raise _invalid("축 종류는 (DISPLACEMENT|TIME, FORCE)여야 한다")
        if self.x_unit != _AXIS_UNIT[self.x_kind] or self.y_unit != _AXIS_UNIT[self.y_kind]:
            raise _invalid(f"축 단위 불일치: {self.x_unit!r}, {self.y_unit!r}")
        x.flags.writeable = False
        y.flags.writeable = False
        object.__setattr__(self, "x", x)
        object.__setattr__(self, "y", y)


def overlap_range(curves: Sequence[CurveSeries]) -> tuple[float, float] | None:
    if not curves:
        return None
    lo = max(float(c.x[0]) for c in curves)
    hi = min(float(c.x[-1]) for c in curves)
    if hi <= lo:
        return None
    return lo, hi


def resample_common(
    curves: Sequence[CurveSeries],
    n_points: int = 201,
    x_range: tuple[float, float] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    if not curves:
        raise _invalid("곡선이 없다")
    rng = x_range if x_range is not None else overlap_range(curves)
    if rng is None:
        raise _invalid("공통 x 구간이 없다")
    x = np.linspace(rng[0], rng[1], n_points)
    ys = np.vstack([np.interp(x, c.x, c.y) for c in curves])
    return x, ys


@dataclass(frozen=True, slots=True)
class BandSpec:
    n_points: int = 201
    min_overlap_fraction: float = 0.5
    target: Literal["mean", "upper", "lower"] = "mean"
    cov_eps: float = 1e-9


@dataclass(frozen=True, eq=False, slots=True)
class CurveBand:
    x: np.ndarray
    mean: np.ndarray
    min: np.ndarray
    max: np.ndarray
    std: np.ndarray
    cov_pct: np.ndarray
    n_curves: int
    x_kind: AxisKind
    x_unit: str
    y_unit: str
    status: Literal["ok", "single_replicate", "insufficient_overlap"]
    source_hashes: tuple[str, ...]

    def __post_init__(self) -> None:
        for name in ("x", "mean", "min", "max", "std", "cov_pct"):
            object.__setattr__(self, name, _frozen_copy(getattr(self, name)))

    def target_curve(self, choice: str) -> CurveSeries:
        if self.status == "insufficient_overlap" or self.x.size < 2:
            raise _invalid("겹침 부족 밴드는 타깃 곡선을 만들 수 없다")
        arrays = {"mean": self.mean, "upper": self.max, "lower": self.min}
        if choice not in arrays:
            raise _invalid(f"알 수 없는 타깃 선택: {choice!r}")
        return CurveSeries(
            x=self.x, y=arrays[choice], x_kind=self.x_kind, y_kind=AxisKind.FORCE,
            x_unit=self.x_unit, y_unit=self.y_unit, source_sha256=None,
            label=f"band_{choice}", history=(f"band:{choice}",),
        )


def build_band(curves: Sequence[CurveSeries], spec: BandSpec) -> CurveBand:
    if not curves:
        raise _invalid("밴드 입력 곡선이 없다")
    first = curves[0]
    for c in curves:
        if (c.x_kind, c.y_kind, c.x_unit, c.y_unit) != (first.x_kind, first.y_kind, first.x_unit, first.y_unit):
            raise _invalid("축 종류/단위가 섞여 있다")
    hashes = tuple(sorted(c.source_sha256 for c in curves if c.source_sha256))
    empty = np.empty(0)

    def make(status: str, x, mean, mn, mx, std, cov) -> CurveBand:
        return CurveBand(
            x=x, mean=mean, min=mn, max=mx, std=std, cov_pct=cov, n_curves=len(curves),
            x_kind=first.x_kind, x_unit=first.x_unit, y_unit=first.y_unit,
            status=status, source_hashes=hashes,  # type: ignore[arg-type]
        )

    if len(curves) == 1:
        x, ys = resample_common(curves, spec.n_points, (float(first.x[0]), float(first.x[-1])))
        nan = np.full(x.shape, np.nan)
        return make("single_replicate", x, ys[0], ys[0], ys[0], nan, nan)
    rng = overlap_range(curves)
    shortest = min(float(c.x[-1] - c.x[0]) for c in curves)
    if rng is None or (rng[1] - rng[0]) < spec.min_overlap_fraction * shortest:
        return make("insufficient_overlap", empty, empty, empty, empty, empty, empty)
    x, ys = resample_common(curves, spec.n_points, rng)
    mean = ys.mean(axis=0)
    std = ys.std(axis=0, ddof=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        cov = np.where(np.abs(mean) < spec.cov_eps, np.nan, 100.0 * std / np.abs(mean))
    return make("ok", x, mean, ys.min(axis=0), ys.max(axis=0), std, cov)


@dataclass(frozen=True, slots=True)
class CovResult:
    value_pct: float | None
    n: int
    mean: float
    std: float | None
    status: Literal["ok", "undetermined"]
    reason: str


def cov_percent(values: Sequence[float], eps: float = 1e-9) -> CovResult:
    arr = np.asarray(values, dtype=np.float64)
    n = int(arr.size)
    mean = float(arr.mean()) if n else math.nan
    if n < 2:
        return CovResult(None, n, mean, None, "undetermined", "n<2")
    std = float(arr.std(ddof=1))
    if abs(mean) < eps:
        return CovResult(None, n, mean, std, "undetermined", "mean≈0")
    return CovResult(100.0 * std / abs(mean), n, mean, std, "ok", "")


@dataclass(frozen=True, slots=True)
class InstrumentQC:
    calibration_group_id: str
    feature: str
    unit: str
    n: int
    mean: float
    std: float | None
    cov_pct: float | None
    verdict: Literal["pass", "fail", "undetermined"]
    reason: str
    source_refs: tuple[str, ...]


def compute_instrument_qc(
    group_id: str, feature: str, unit: str, values: Sequence[float],
    source_refs: Sequence[str], threshold_pct: float = 1.0,
    min_samples: int = 3, eps: float = 1e-9,
) -> InstrumentQC:
    cov = cov_percent(values, eps)
    refs = tuple(source_refs)

    def qc(verdict: str, reason: str) -> InstrumentQC:
        return InstrumentQC(group_id, feature, unit, cov.n, cov.mean, cov.std, cov.value_pct,
                            verdict, reason, refs)  # type: ignore[arg-type]

    if cov.n < min_samples:
        return qc("undetermined", f"n<{min_samples}")
    if cov.value_pct is None:
        return qc("undetermined", cov.reason)
    if cov.value_pct <= threshold_pct + 1e-12:
        return qc("pass", "")
    return qc("fail", f"CoV {cov.value_pct:.3f}% > {threshold_pct}%")


# ---------------------------------------------------------------- 5대 지표

@dataclass(frozen=True, slots=True)
class FlexureGeometry:
    span_mm: float
    width_mm: float
    thickness_mm: float
    load_span_mm: float | None = None


@dataclass(frozen=True, slots=True)
class FailureRule:
    drop_fraction: float = 0.5


@dataclass(frozen=True, slots=True)
class MetricSummary:
    stiffness: float | None
    max_load: float | None
    failure_energy: float | None
    failure_stress: float | None
    failure_displacement: float | None
    failed: bool | None


REAL_PEAK = 0.05       # 곡선 전체의 최대 하중에서 이 몫이 안 되는 봉우리는 파손으로 보지 않는다(하중이 걸리기 전의 잡음)


def detect_failure(curve: CurveSeries, rule: FailureRule) -> tuple[bool | None, int | None]:
    """하중이 지금까지의 최대에서 `drop_fraction` 넘게 떨어진 첫 곳의 (파손 여부, 최고점 번호)."""
    y = curve.y
    run_max = np.maximum.accumulate(y)
    threshold = (1.0 - rule.drop_fraction) * run_max[:-1]
    drops = np.nonzero((y[1:] < threshold) & (run_max[:-1] > max(REAL_PEAK * float(run_max[-1]), 0.0)))[0]
    if drops.size:
        i = int(drops[0])  # y[i+1]가 첫 하강점; 직전 구간의 마지막 피크
        idx = int(np.argmax(y[: i + 1]))
        return True, idx
    if int(np.argmax(y)) == y.size - 1:
        return None, None
    return False, None


def flexural_stress(force_n: float, geom: FlexureGeometry) -> float:
    span = geom.span_mm if geom.load_span_mm is None else geom.span_mm - geom.load_span_mm
    return 3.0 * force_n * span / (2.0 * geom.width_mm * geom.thickness_mm**2)


def _require_fd(curve: CurveSeries) -> None:
    if curve.x_kind != AxisKind.DISPLACEMENT:
        raise _invalid("F–δ 곡선(x=DISPLACEMENT)만 허용")


def metric_summary(
    curve: CurveSeries, geom: FlexureGeometry | None, rule: FailureRule,
    stiffness_fraction: float = 0.2,
) -> MetricSummary:
    _require_fd(curve)
    x, y = curve.x, curve.y
    ipk = int(np.argmax(y))
    fmax = float(y[ipk])
    # 강성: 피크 이전 0 < F <= frac*Fmax 점 + 원점의 최소제곱 기울기
    sel = np.nonzero((y[: ipk + 1] > 0) & (y[: ipk + 1] <= stiffness_fraction * fmax))[0]
    xs = np.concatenate(([0.0], x[sel]))
    ys = np.concatenate(([0.0], y[sel]))
    stiffness: float | None = None
    if xs.size >= 3:
        dx = xs - xs.mean()
        denom = float((dx * dx).sum())
        if denom > 0:
            stiffness = float((dx * (ys - ys.mean())).sum() / denom)
    failed, idx = detect_failure(curve, rule)
    energy = stress = fdisp = None
    if failed and idx is not None:
        fdisp = float(x[idx])
        energy = float(_trapz(y[: idx + 1], x[: idx + 1]))
        if geom is not None:
            stress = flexural_stress(float(y[idx]), geom)
    return MetricSummary(stiffness, fmax, energy, stress, fdisp, failed)


def load_span(curve: CurveSeries, lo: float, hi: float, until: float | None = None) -> tuple[float, float] | None:
    """`until`까지(없으면 곡선 끝까지)의 최대 하중의 `lo`·`hi` 비율을 처음 넘는 변위 (xa, xb)(선형 보간). 최대 하중이 양수가 아니거나
    두 변위가 벌어지지 않으면 None."""
    part = curve if until is None else crop(curve, float(curve.x[0]), float(until))
    peak = int(np.argmax(part.y))
    top = float(part.y[peak])
    if not top > 0:
        return None
    xa, xb = (_cross_up(part.x, part.y, f * top, peak) for f in (lo, hi))
    return (xa, xb) if xa is not None and xb is not None and xb > xa else None


def span_slope(curve: CurveSeries, xa: float, xb: float, n_points: int = 101) -> float | None:
    """변위 xa ~ xb의 최소제곱 기울기(절편 자유, 등간격 보간 점). 곡선이 그 구간을 다 덮지 않으면 None."""
    eps = 1e-9 * max(abs(xa), abs(xb), xb - xa)
    if not xb > xa or curve.x[0] > xa + eps or curve.x[-1] < xb - eps:
        return None
    x = np.linspace(xa, xb, n_points)
    dx = x - x.mean()
    y = np.interp(x, curve.x, curve.y)
    return float((dx * (y - y.mean())).sum() / (dx * dx).sum())


def absorbed_energy(curve: CurveSeries, x_range: tuple[float, float] | None = None) -> float:
    """흡수 에너지 ∫F dδ [mJ](사다리꼴). 하중이 끝까지 떨어지지 않는 곡선에도 값이 있다(`failure_energy`와 다름).
    `x_range`는 곡선 안의 구간이고 양 끝 하중은 선형 보간한다. 없으면 곡선 전체."""
    _require_fd(curve)
    x, y = curve.x, curve.y
    if x_range is not None:
        lo, hi = float(x_range[0]), float(x_range[1])
        if not x[0] <= lo < hi <= x[-1]:
            raise _invalid(f"흡수 에너지 구간 {lo:g} ~ {hi:g}는 곡선의 변위 구간 {x[0]:g} ~ {x[-1]:g} 안이어야 한다")
        inside = (x > lo) & (x < hi)
        ends = np.interp((lo, hi), x, y)
        x = np.concatenate(([lo], x[inside], [hi]))
        y = np.concatenate((ends[:1], y[inside], ends[1:]))
    return float(_trapz(y, x))


# ---------------------------------------------------------------- F–t 특징량

@dataclass(frozen=True, slots=True)
class ImpactFeatures:
    peak_force: float | None
    peak_time: float | None
    impulse: float | None
    rise_time: float | None
    contact_time: float | None
    # 상승 기울기 = 자기 피크 10%→50% 첫 통과 사이 평균 dF/dt [N/s](초기 접촉 강성 대용). 기본값이면 JSON에서 빠짐.
    loading_slope: float | None = field(default=None, metadata={OMIT_DEFAULT: True})


def _cross_up(x: np.ndarray, y: np.ndarray, level: float, stop: int) -> float | None:
    """x[0..stop]에서 y가 처음 level 이상이 되는 x(선형 보간)."""
    for i in range(stop + 1):
        if y[i] >= level:
            if i == 0:
                return float(x[0])
            t = (level - y[i - 1]) / (y[i] - y[i - 1])
            return float(x[i - 1] + t * (x[i] - x[i - 1]))
    return None


SLOPE_FRACTIONS = (0.1, 0.5)     # 상승 기울기 구간(자기 피크 비율)
CONTACT_FRACTION = 0.05          # 접촉 시간·펄스 완료 판정 문턱(자기 피크 비율)


def impact_features(curve: CurveSeries, contact_fraction: float = CONTACT_FRACTION) -> ImpactFeatures:
    if curve.x_kind != AxisKind.TIME:
        raise _invalid("F–t 곡선(x=TIME)만 허용")
    x, y = curve.x, curve.y
    ipk = int(np.argmax(y))
    fpk = float(y[ipk])
    impulse = float(_trapz(y, x))
    rise = contact = slope = None
    if fpk > 0:
        t10 = _cross_up(x, y, 0.1 * fpk, ipk)
        t90 = _cross_up(x, y, 0.9 * fpk, ipk)
        if t10 is not None and t90 is not None:
            rise = t90 - t10
        lo, hi = SLOPE_FRACTIONS
        ta = _cross_up(x, y, lo * fpk, ipk)
        tb = _cross_up(x, y, hi * fpk, ipk)
        if ta is not None and tb is not None and tb > ta:
            slope = (hi - lo) * fpk / (tb - ta)
        thr = contact_fraction * fpk
        above = np.nonzero(y > thr)[0]
        if above.size:
            i, j = int(above[0]), int(above[-1])
            t0 = float(x[0]) if i == 0 else float(
                x[i - 1] + (thr - y[i - 1]) / (y[i] - y[i - 1]) * (x[i] - x[i - 1]))
            t1 = float(x[-1]) if j == x.size - 1 else float(
                x[j] + (y[j] - thr) / (y[j] - y[j + 1]) * (x[j + 1] - x[j]))
            contact = t1 - t0
    return ImpactFeatures(fpk, float(x[ipk]), impulse, rise, contact, slope)


# ---------------------------------------------------------------- F–t 시간 정렬(이슈 88)

def onset_time(curve: CurveSeries, level: float) -> float | None:
    """y가 처음 `level` 이상이 되는 x(선형 보간). 끝까지 못 넘으면 None. 시험기 트리거처럼 같은 절대 하중
    수준을 시험·해석 양쪽에 적용해 시작점을 맞추는 데 쓴다."""
    if not (math.isfinite(level) and level > 0):
        raise _invalid(f"시작점 문턱은 양수여야 한다: {level!r}")
    return _cross_up(curve.x, curve.y, float(level), int(curve.x.size) - 1)


def shift_time(curve: CurveSeries, shift_s: float) -> CurveSeries:
    """x에서 `shift_s`를 뺀 곡선(해석 곡선을 시험 시작점으로 당길 때 양수). 처리 이력에 남긴다."""
    if curve.x_kind != AxisKind.TIME:
        raise _invalid("시간 이동은 F–t 곡선만")
    return replace(curve, x=curve.x - float(shift_s), history=(*curve.history, f"time_shift:{-float(shift_s):+.6g}s"))


def crop(curve: CurveSeries, lo: float, hi: float) -> CurveSeries:
    """x가 lo ~ hi인 부분(양 끝 하중은 선형 보간). 곡선 밖으로는 늘리지 않고, 겹치지 않으면 그대로 돌려준다."""
    lo, hi = max(float(lo), float(curve.x[0])), min(float(hi), float(curve.x[-1]))
    if not lo < hi:
        return curve
    inside = (curve.x > lo) & (curve.x < hi)
    ends = np.interp((lo, hi), curve.x, curve.y)
    return replace(curve, x=np.concatenate(([lo], curve.x[inside], [hi])),
                   y=np.concatenate((ends[:1], curve.y[inside], ends[1:])))


def onset_shift_s(observed: CurveSeries, simulated: CurveSeries, time_align: str = "onset",
                  onset_fraction: float = 0.05, onset_force_n: float | None = None) -> float | None:
    """해석 곡선을 시험 시작점에 맞추려면 앞으로 당길 시간 [s](해석 시작점 − 시험 시작점).
    시작점 = 같은 절대 하중 수준(`onset_force_n`, 없으면 시험 피크 × `onset_fraction`)을 처음 넘는 시점.
    정렬 안 함(`time_align` none)·F–t 아님·어느 쪽이든 수준을 못 넘으면 None.
    목적함수 평가(`objectives.align_simulated`)와 화면(모니터)이 같은 함수를 쓴다."""
    if time_align != "onset" or observed.x_kind != AxisKind.TIME or simulated.x_kind != AxisKind.TIME:
        return None
    if onset_force_n is not None:
        level = float(onset_force_n)
    else:
        peak = float(observed.y.max())
        if not peak > 0:
            return None
        level = float(onset_fraction) * peak
    t_obs, t_sim = onset_time(observed, level), onset_time(simulated, level)
    if t_obs is None or t_sim is None:
        return None
    return t_sim - t_obs


def pulse_incomplete(curve: CurveSeries, fraction: float = CONTACT_FRACTION) -> bool:
    """F–t 펄스가 끝나기 전에 곡선이 끝났는가(마지막 하중 > 자기 피크 × fraction). 해석 종료시간 부족 신호."""
    if curve.x_kind != AxisKind.TIME:
        return False
    fpk = float(np.max(curve.y))
    return fpk > 0 and float(curve.y[-1]) > fraction * fpk


_SUMMARY_NAMES = ("stiffness", "max_load", "failure_energy", "failure_stress", "failure_displacement")
_IMPACT_NAMES = ("peak_force", "peak_time", "impulse", "rise_time", "contact_time", "loading_slope")
ABSORBED_ENERGY = "absorbed_energy"      # 요약 묶음이 아니라 곡선에서 바로 구하는 지표


def feature_value(name: str, summary: MetricSummary | None, impact: ImpactFeatures | None,
                  curve: CurveSeries | None = None) -> float | None:
    if name == ABSORBED_ENERGY:          # F–δ 곡선에만 있다
        return None if curve is None or curve.x_kind != AxisKind.DISPLACEMENT else absorbed_energy(curve)
    if name in _SUMMARY_NAMES:
        return None if summary is None else getattr(summary, name)
    if name in _IMPACT_NAMES:
        return None if impact is None else getattr(impact, name)
    raise _invalid(f"알 수 없는 지표 이름: {name!r}")


