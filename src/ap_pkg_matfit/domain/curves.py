"""곡선·밴드·CoV·QC·5대 지표·충격 특징량 (모드 무관 공용 계산)."""
from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Sequence

import numpy as np

from . import units as U
from .errors import ErrorCode, MatfitError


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


def detect_failure(curve: CurveSeries, rule: FailureRule) -> tuple[bool | None, int | None]:
    y = curve.y
    run_max = np.maximum.accumulate(y)
    threshold = (1.0 - rule.drop_fraction) * run_max[:-1]
    drops = np.nonzero((y[1:] < threshold) & (run_max[:-1] > 0))[0]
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


# ---------------------------------------------------------------- F–t 특징량

@dataclass(frozen=True, slots=True)
class ImpactFeatures:
    peak_force: float | None
    peak_time: float | None
    impulse: float | None
    rise_time: float | None
    contact_time: float | None


def _cross_up(x: np.ndarray, y: np.ndarray, level: float, stop: int) -> float | None:
    """x[0..stop]에서 y가 처음 level 이상이 되는 x(선형 보간)."""
    for i in range(stop + 1):
        if y[i] >= level:
            if i == 0:
                return float(x[0])
            t = (level - y[i - 1]) / (y[i] - y[i - 1])
            return float(x[i - 1] + t * (x[i] - x[i - 1]))
    return None


def impact_features(curve: CurveSeries, contact_fraction: float = 0.05) -> ImpactFeatures:
    if curve.x_kind != AxisKind.TIME:
        raise _invalid("F–t 곡선(x=TIME)만 허용")
    x, y = curve.x, curve.y
    ipk = int(np.argmax(y))
    fpk = float(y[ipk])
    impulse = float(_trapz(y, x))
    rise = contact = None
    if fpk > 0:
        t10 = _cross_up(x, y, 0.1 * fpk, ipk)
        t90 = _cross_up(x, y, 0.9 * fpk, ipk)
        if t10 is not None and t90 is not None:
            rise = t90 - t10
        thr = contact_fraction * fpk
        above = np.nonzero(y > thr)[0]
        if above.size:
            i, j = int(above[0]), int(above[-1])
            t0 = float(x[0]) if i == 0 else float(
                x[i - 1] + (thr - y[i - 1]) / (y[i] - y[i - 1]) * (x[i] - x[i - 1]))
            t1 = float(x[-1]) if j == x.size - 1 else float(
                x[j] + (y[j] - thr) / (y[j] - y[j + 1]) * (x[j + 1] - x[j]))
            contact = t1 - t0
    return ImpactFeatures(fpk, float(x[ipk]), impulse, rise, contact)


_SUMMARY_NAMES = ("stiffness", "max_load", "failure_energy", "failure_stress", "failure_displacement")
_IMPACT_NAMES = ("peak_force", "peak_time", "impulse", "rise_time", "contact_time")


def feature_value(name: str, summary: MetricSummary | None, impact: ImpactFeatures | None) -> float | None:
    if name in _SUMMARY_NAMES:
        return None if summary is None else getattr(summary, name)
    if name in _IMPACT_NAMES:
        return None if impact is None else getattr(impact, name)
    raise _invalid(f"알 수 없는 지표 이름: {name!r}")


