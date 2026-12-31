"""반복 시험 산포 분석: 특징량 분포 맞춤과 분위 대표 커브 (순수 계산, NumPy만).

동일 조건 n회 시험 곡선에서 시편별 특징량을 뽑고, 정규·로그정규·Weibull(2모수)을 MLE로 맞춰
AIC로 고른다. 대표 커브는 '특징량 분위 + 중앙 형상 스케일'로 만든다.

- 형상: 곡선을 피크 기준 2구간으로 정규화한다. s∈[s0,1]은 x/x_pk, s∈[1,2]는
  1+(x-x_pk)/(x_end-x_pk), v = y/F_pk. 모든 시편의 v를 공통 s 격자에서 점별 중앙값으로 묶는다.
- 대표 커브 자리는 `ScatterSpec.sigma`(±kσ와 중앙, 기본 3)나 `quantiles`(직접 적은 분위)로 정한다. kσ는 정규 분포의
  kσ와 같은 확률 Φ(±k)의 분위라 로그정규·Weibull에도 뜻이 같다(±3σ = 0.135 %·99.865 %). 정규면 평균 ± k·표본표준편차다.
- 분위 q 대표 커브: F_pk(q), x_pk(q), x_end(q)를 각자 맞춘 분포의 분위로 구하고 형상을 되돌린다.
  x_pk·x_end는 F_pk와의 Spearman 순위상관이 유의(|ρ| ≥ 1.96/√(n-1))할 때만 따라 움직인다:
  양이면 q, 음이면 1-q 분위. 유의하지 않으면 중앙값(0.5 분위)을 쓴다(잡음으로 방향이 뒤집히지 않게).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from typing import Literal, Sequence

import numpy as np

from .curves import AxisKind, CurveSeries, _trapz
from .errors import ErrorCode, MatfitError

Family = Literal["normal", "lognormal", "weibull"]
FitFamily = Literal["normal", "lognormal", "weibull", "constant"]   # constant = 산포 0(퇴화)
FAMILIES: tuple[Family, ...] = ("normal", "lognormal", "weibull")
FEATURES = ("peak_load", "peak_x", "end_x", "stiffness", "energy")
SHAPE_FEATURES = ("peak_load", "peak_x", "end_x")
MIN_REPLICATES = 3
SIGMA_DEFAULT = 3.0
SIGMA_RANGE = (0.1, 6.0)
TAIL_WARN = 0.2             # 대표 커브의 피크 뒤 길이가 시험 중앙값의 이 비율보다 짧으면 알린다


def _invalid(msg: str) -> MatfitError:
    return MatfitError(ErrorCode.INVALID_INPUT, msg)


# ---------------------------------------------------------------- 특징량

@dataclass(frozen=True, slots=True)
class CurveFeatures:
    replicate: str
    peak_load: float
    peak_x: float
    end_x: float
    stiffness: float | None     # x=변위일 때만(N/mm), 피크 이전 0<F≤20%·Fmax 원점 포함 최소제곱
    energy: float               # 끝까지 적분(x=변위면 mJ, 시간이면 N·s)

    def get(self, name: str) -> float | None:
        return getattr(self, name)


def extract_features(curve: CurveSeries, stiffness_fraction: float = 0.2) -> CurveFeatures:
    x, y = curve.x, curve.y
    ipk = int(np.argmax(y))
    fpk = float(y[ipk])
    if fpk <= 0:
        raise _invalid(f"{curve.label or '곡선'}: 최대하중이 0 이하")
    stiffness = None
    if curve.x_kind == AxisKind.DISPLACEMENT:
        sel = np.nonzero((y[: ipk + 1] > 0) & (y[: ipk + 1] <= stiffness_fraction * fpk))[0]
        xs = np.concatenate(([0.0], x[sel]))
        ys = np.concatenate(([0.0], y[sel]))
        if xs.size >= 3:
            dx = xs - xs.mean()
            den = float((dx * dx).sum())
            if den > 0:
                stiffness = float((dx * (ys - ys.mean())).sum() / den)
    return CurveFeatures(curve.label, fpk, float(x[ipk]), float(x[-1]), stiffness,
                         float(_trapz(y, x)))


# ---------------------------------------------------------------- 분포

def _norm_cdf(z: np.ndarray) -> np.ndarray:
    return 0.5 * (1.0 + np.vectorize(math.erf)(np.asarray(z, dtype=float) / math.sqrt(2.0)))


def sigma_quantile(z: float) -> float:
    """표준정규 누적확률 Φ(z). -3 → 0.00135, +3 → 0.99865."""
    return 0.5 * math.erfc(-z / math.sqrt(2.0))


def _norm_ppf(q: float) -> float:
    if not 0.0 < q < 1.0:
        raise _invalid(f"분위는 0과 1 사이여야 한다: {q}")
    lo, hi = -12.0, 12.0
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if 0.5 * (1.0 + math.erf(mid / math.sqrt(2.0))) < q:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _ks_pvalue(d: float, n: int) -> float:
    """Kolmogorov 분포 근사(Stephens 보정). 모수를 같은 데이터로 추정했으므로 보수적이지 않다(참고값)."""
    en = math.sqrt(n)
    lam = (en + 0.12 + 0.11 / en) * d
    if lam < 1e-3:
        return 1.0
    s = sum(2.0 * (-1) ** (k - 1) * math.exp(-2.0 * k * k * lam * lam) for k in range(1, 101))
    return float(min(1.0, max(0.0, s)))


@dataclass(frozen=True, slots=True)
class DistFit:
    family: FitFamily
    params: tuple[tuple[str, float], ...]
    loglik: float
    aic: float
    ks_d: float
    ks_p: float

    def param(self, name: str) -> float:
        return dict(self.params)[name]

    def cdf(self, v: np.ndarray) -> np.ndarray:
        v = np.asarray(v, dtype=float)
        p = dict(self.params)
        if self.family == "constant":
            return np.where(v >= p["value"], 1.0, 0.0)
        if self.family == "normal":
            return _norm_cdf((v - p["mu"]) / p["sigma"])
        if self.family == "lognormal":
            with np.errstate(divide="ignore", invalid="ignore"):
                z = (np.log(np.where(v > 0, v, np.nan)) - p["mu"]) / p["sigma"]
            return np.where(v > 0, _norm_cdf(np.nan_to_num(z)), 0.0)
        out = 1.0 - np.exp(-np.power(np.clip(v, 0.0, None) / p["scale"], p["shape"]))
        return np.where(v > 0, out, 0.0)

    def ppf(self, q: float) -> float:
        p = dict(self.params)
        if self.family == "constant":
            return p["value"]
        if self.family == "normal":
            return p["mu"] + p["sigma"] * _norm_ppf(q)
        if self.family == "lognormal":
            return math.exp(p["mu"] + p["sigma"] * _norm_ppf(q))
        if not 0.0 < q < 1.0:
            raise _invalid(f"분위는 0과 1 사이여야 한다: {q}")
        return p["scale"] * (-math.log1p(-q)) ** (1.0 / p["shape"])

    def pdf(self, v: np.ndarray) -> np.ndarray:
        v = np.asarray(v, dtype=float)
        p = dict(self.params)
        if self.family == "constant":
            return np.zeros_like(v)
        if self.family == "normal":
            z = (v - p["mu"]) / p["sigma"]
            return np.exp(-0.5 * z * z) / (p["sigma"] * math.sqrt(2 * math.pi))
        pos = np.where(v > 0, v, np.nan)
        if self.family == "lognormal":
            z = (np.log(pos) - p["mu"]) / p["sigma"]
            out = np.exp(-0.5 * z * z) / (pos * p["sigma"] * math.sqrt(2 * math.pi))
        else:
            k, lam = p["shape"], p["scale"]
            out = (k / lam) * (pos / lam) ** (k - 1) * np.exp(-((pos / lam) ** k))
        return np.nan_to_num(out)


def _weibull_mle(v: np.ndarray) -> tuple[float, float]:
    lv = np.log(v)
    mlv = float(lv.mean())

    def g(k: float) -> float:
        w = np.exp(k * (lv - lv.max()))           # 넘침 방지 척도
        return float((w * lv).sum() / w.sum()) - 1.0 / k - mlv

    lo, hi = 1e-3, 1.0
    while g(hi) < 0 and hi < 1e4:
        hi *= 2.0
    if g(hi) < 0:
        raise _invalid("Weibull 맞춤 실패(산포가 너무 작다)")
    for _ in range(200):
        mid = math.sqrt(lo * hi)
        if g(mid) < 0:
            lo = mid
        else:
            hi = mid
    k = math.sqrt(lo * hi)
    lam = float(np.exp(lv.max()) * (np.exp(k * (lv - lv.max())).mean()) ** (1.0 / k))
    return k, lam


def fit_distribution(values: Sequence[float], family: Family) -> DistFit:
    v = np.asarray(values, dtype=float)
    n = v.size
    if n < MIN_REPLICATES:
        raise _invalid(f"분포 맞춤에는 값이 {MIN_REPLICATES}개 이상 필요하다(현재 {n})")
    if not np.isfinite(v).all():
        raise _invalid("값에 NaN/inf가 있다")
    if family in ("lognormal", "weibull") and (v <= 0).any():
        raise _invalid(f"{family}는 양수 값만 맞출 수 있다")
    if float(v.std()) <= 1e-12 * max(1.0, float(np.abs(v).mean())):
        raise _invalid("값의 산포가 0이라 분포를 맞출 수 없다")
    if family == "normal":
        mu, sigma = float(v.mean()), float(v.std())
        ll = float(-0.5 * n * math.log(2 * math.pi * sigma * sigma) - 0.5 * n)
        params = (("mu", mu), ("sigma", sigma))
    elif family == "lognormal":
        lv = np.log(v)
        mu, sigma = float(lv.mean()), float(lv.std())
        ll = float(-0.5 * n * math.log(2 * math.pi * sigma * sigma) - 0.5 * n - lv.sum())
        params = (("mu", mu), ("sigma", sigma))
    elif family == "weibull":
        k, lam = _weibull_mle(v)
        z = v / lam
        ll = float(n * math.log(k / lam) + (k - 1) * np.log(z).sum() - np.power(z, k).sum())
        params = (("shape", k), ("scale", lam))
    else:
        raise _invalid(f"알 수 없는 분포: {family!r}")
    tmp = DistFit(family, params, ll, 2 * 2 - 2 * ll, 0.0, 1.0)
    s = np.sort(v)
    c = tmp.cdf(s)
    i = np.arange(1, n + 1)
    d = float(max((i / n - c).max(), (c - (i - 1) / n).max()))
    return DistFit(family, params, ll, tmp.aic, d, _ks_pvalue(d, n))


@dataclass(frozen=True, slots=True)
class FeatureFit:
    name: str
    values: tuple[float, ...]
    fits: tuple[DistFit, ...]
    best: DistFit
    outliers: tuple[int, ...]           # robust z(MAD) > 3.5 인 위치(값 순서 = replicates 순서)

    @property
    def mean(self) -> float:
        return float(np.mean(self.values))

    @property
    def cov_pct(self) -> float:
        m = self.mean
        return float("nan") if abs(m) < 1e-12 else 100.0 * float(np.std(self.values, ddof=1)) / abs(m)

    def empirical(self, q: float) -> float:
        return float(np.quantile(np.asarray(self.values), q))

    def at_sigma(self, z: float) -> float:
        """zσ 자리의 값. 정규·로그정규는 표본표준편차(n-1)로 펼친다(화면의 평균·CoV로 검산한 값과 같다).
        Weibull은 같은 확률 Φ(z)의 분위."""
        p = dict(self.best.params)
        if self.best.family in ("normal", "lognormal"):
            n = len(self.values)
            v = p["mu"] + z * p["sigma"] * math.sqrt(n / (n - 1))
            return v if self.best.family == "normal" else math.exp(v)
        return self.best.ppf(sigma_quantile(z))

    def at(self, level: "Level") -> float:
        return self.best.ppf(level.quantile) if level.sigma is None else self.at_sigma(level.sigma)


def _outliers(v: np.ndarray, z: float = 3.5) -> tuple[int, ...]:
    med = float(np.median(v))
    mad = float(np.median(np.abs(v - med)))
    if mad <= 0:
        return ()
    rz = 0.6745 * (v - med) / mad
    return tuple(int(i) for i in np.nonzero(np.abs(rz) > z)[0])


def fit_best(name: str, values: Sequence[float], families: Sequence[Family] = FAMILIES,
             force: Family | None = None) -> FeatureFit:
    v = np.asarray(values, dtype=float)
    if v.size >= MIN_REPLICATES and np.isfinite(v).all() and float(v.std()) <= 1e-12 * max(1.0, float(np.abs(v).mean())):
        const = DistFit("constant", (("value", float(v.mean())),), 0.0, 0.0, 0.0, 1.0)
        return FeatureFit(name, tuple(float(a) for a in v), (const,), const, ())
    fits: list[DistFit] = []
    for fam in families:
        try:
            fits.append(fit_distribution(v, fam))
        except MatfitError:
            if fam == force:
                raise
    if not fits:
        raise _invalid(f"{name}: 맞출 수 있는 분포가 없다")
    if force is not None:
        best = next((f for f in fits if f.family == force), None)
        if best is None:
            raise _invalid(f"{name}: {force} 분포가 후보에 없다")
    else:
        best = min(fits, key=lambda f: f.aic)
    return FeatureFit(name, tuple(float(a) for a in v), tuple(fits), best, _outliers(v))


# ---------------------------------------------------------------- 형상·대표 커브

@dataclass(frozen=True, slots=True)
class Level:
    """대표 커브 하나의 자리: 분위 또는 부호 있는 σ 배수."""
    quantile: float
    sigma: float | None = None          # None = 분위로 정한 자리, 0 = 중앙

    @property
    def tag(self) -> str:
        """케이스 이름 꼬리표. 분위 p05·p97_5, σ lo3s·hi2_5s(중앙은 p50)."""
        if not self.sigma:
            return quantile_tag(self.quantile)
        return ("lo" if self.sigma < 0 else "hi") + f"{abs(self.sigma):g}".replace(".", "_") + "s"

    @property
    def label(self) -> str:
        return "중앙" if self.sigma == 0 else tag_label(self.tag)

    def mirrored(self) -> "Level":
        return Level(1.0 - self.quantile, None if self.sigma is None else -self.sigma)

    def median(self) -> "Level":
        return Level(0.5, None if self.sigma is None else 0.0)


@dataclass(frozen=True, slots=True)
class ScatterSpec:
    quantiles: tuple[float, ...] | None = None      # 직접 적은 분위(0~1). None = ±sigma와 중앙
    sigma: float = SIGMA_DEFAULT                    # quantiles를 적으면 쓰지 않는다
    families: tuple[Family, ...] = FAMILIES
    family: Family | None = None        # None = 특징량별 AIC 최소
    n_points: int = 201
    exclude: tuple[str, ...] = ()        # 제외할 replicate 이름

    def __post_init__(self) -> None:
        if self.quantiles is None:
            lo, hi = SIGMA_RANGE
            if not lo <= self.sigma <= hi:
                raise _invalid(f"시그마는 {lo:g}~{hi:g} 사이 값이어야 한다: {self.sigma:g}")
        else:
            if not self.quantiles or any(not 0.0 < q < 1.0 for q in self.quantiles):
                raise _invalid("분위는 0과 1 사이 값이어야 한다")
            if len(set(self.quantiles)) != len(self.quantiles):
                raise _invalid("분위가 중복됐다")
        if self.n_points < 11:
            raise _invalid("n_points는 11 이상")
        bad = [f for f in self.families if f not in FAMILIES]
        if bad or not self.families:
            raise _invalid(f"알 수 없는 분포: {bad}")

    @property
    def levels(self) -> tuple[Level, ...]:
        if self.quantiles is not None:
            return tuple(Level(q) for q in self.quantiles)
        return tuple(Level(sigma_quantile(z), z) for z in (-self.sigma, 0.0, self.sigma))


@dataclass(frozen=True, eq=False, slots=True)
class Representative:
    level: Level
    curve: CurveSeries
    features: tuple[tuple[str, float], ...]   # 분포 분위로 정한 peak_load·peak_x·end_x

    @property
    def quantile(self) -> float:
        return self.level.quantile

    @property
    def tag(self) -> str:
        return self.level.tag

    @property
    def label(self) -> str:
        return self.level.label


@dataclass(frozen=True, eq=False, slots=True)
class ScatterResult:
    replicates: tuple[str, ...]          # 분석에 쓴 시편(제외 반영)
    excluded: tuple[str, ...]
    features: tuple[CurveFeatures, ...]
    fits: tuple[FeatureFit, ...]
    shape_s: np.ndarray
    shape_v: np.ndarray                  # 점별 중앙 정규 형상
    shape_lo: np.ndarray                 # 정규 형상 5·95 백분위(표시용)
    shape_hi: np.ndarray
    has_post_peak: bool
    rank_corr: tuple[tuple[str, float], ...]   # peak_load와 peak_x·end_x 의 Spearman
    coupling: tuple[tuple[str, str], ...]      # peak_x·end_x 분위 규칙: "same" | "opposite" | "median"
    representatives: tuple[Representative, ...]
    x_kind: AxisKind
    x_unit: str
    y_unit: str
    notes: tuple[str, ...] = ()          # 사용자에게 알릴 점(시험 범위 밖 추정, 눌린 끝 구간)

    def fit(self, name: str) -> FeatureFit | None:
        return next((f for f in self.fits if f.name == name), None)


def _ranks(v: np.ndarray) -> np.ndarray:
    order = np.argsort(v, kind="mergesort")
    r = np.empty(v.size)
    r[order] = np.arange(v.size, dtype=float)
    # 동순위 평균
    for val in np.unique(v):
        m = v == val
        if m.sum() > 1:
            r[m] = r[m].mean()
    return r


def spearman(a: Sequence[float], b: Sequence[float]) -> float:
    ra, rb = _ranks(np.asarray(a, float)), _ranks(np.asarray(b, float))
    da, db = ra - ra.mean(), rb - rb.mean()
    den = math.sqrt(float((da * da).sum() * (db * db).sum()))
    return 0.0 if den == 0 else float((da * db).sum() / den)


def _to_s(c: CurveSeries, f: CurveFeatures, post: bool) -> tuple[np.ndarray, np.ndarray]:
    x, y = c.x, c.y
    ipk = int(np.argmax(y))
    pre_x, pre_y = x[: ipk + 1], y[: ipk + 1]
    s = pre_x / f.peak_x
    v = pre_y / f.peak_load
    if post and ipk < x.size - 1 and f.end_x > f.peak_x:
        s = np.concatenate((s, 1.0 + (x[ipk + 1:] - f.peak_x) / (f.end_x - f.peak_x)))
        v = np.concatenate((v, y[ipk + 1:] / f.peak_load))
    return s, v


def analyze_scatter(curves: Sequence[CurveSeries], spec: ScatterSpec = ScatterSpec()) -> ScatterResult:
    if not curves:
        raise _invalid("곡선이 없다")
    first = curves[0]
    for c in curves:
        if (c.x_kind, c.y_kind, c.x_unit, c.y_unit) != (first.x_kind, first.y_kind, first.x_unit, first.y_unit):
            raise _invalid("축 종류/단위가 섞여 있다")
    names = [c.label or f"r{i + 1:02d}" for i, c in enumerate(curves)]
    unknown = sorted(set(spec.exclude) - set(names))
    if unknown:
        raise _invalid(f"없는 시편을 제외하려 했다: {unknown}")
    keep = [i for i, n in enumerate(names) if n not in spec.exclude]
    if len(keep) < MIN_REPLICATES:
        raise _invalid(f"산포 분석에는 시편이 {MIN_REPLICATES}개 이상 필요하다(현재 {len(keep)})")
    cs = [curves[i] for i in keep]
    feats = tuple(extract_features(c) for c in cs)
    feats = tuple(replace(f, replicate=names[i]) for i, f in zip(keep, feats))
    if any(f.peak_x <= 0 for f in feats):
        raise _invalid("최대하중 위치 x가 0 이하인 시편이 있다(원점 정렬 필요)")

    fits: list[FeatureFit] = []
    for name in FEATURES:
        vals = [f.get(name) for f in feats]
        if any(v is None for v in vals):
            continue
        try:
            fits.append(fit_best(name, vals, spec.families, spec.family))   # type: ignore[arg-type]
        except MatfitError:
            if name in SHAPE_FEATURES and name != "end_x":
                raise
    by = {f.name: f for f in fits}

    post = all(f.end_x > f.peak_x * (1 + 1e-6) for f in feats) and "end_x" in by
    s0 = max(float(c.x[0]) / f.peak_x for c, f in zip(cs, feats))
    s1 = 2.0 if post else 1.0
    grid = np.linspace(s0, s1, spec.n_points)
    vs = np.empty((len(cs), grid.size))
    for k, (c, f) in enumerate(zip(cs, feats)):
        s, v = _to_s(c, f, post)
        vs[k] = np.interp(grid, s, v)
    shape = np.median(vs, axis=0)
    lo, hi = np.percentile(vs, 5, axis=0), np.percentile(vs, 95, axis=0)

    rc = {k: spearman([f.peak_load for f in feats], [f.get(k) for f in feats]) for k in ("peak_x", "end_x")}
    crit = 1.96 / math.sqrt(len(feats) - 1)
    coupling = {k: ("median" if abs(r) < crit else "same" if r > 0 else "opposite") for k, r in rc.items()}

    def x_level(k: str, lv: Level) -> Level:
        return {"same": lv, "opposite": lv.mirrored(), "median": lv.median()}[coupling[k]]

    reps: list[Representative] = []
    squeezed: list[str] = []
    tail = float(np.median([f.end_x / f.peak_x - 1.0 for f in feats]))
    for lv in spec.levels:
        fq = by["peak_load"].at(lv)
        xq = by["peak_x"].at(x_level("peak_x", lv))
        if fq <= 0 or xq <= 0:
            raise _invalid(f"{lv.label}: 최대하중이나 그 위치가 0 이하로 나와 대표 커브를 만들 수 없다"
                           f"({'시그마를 줄이거나 ' if lv.sigma else ''}분포를 로그정규·Weibull로 바꿔 본다)")
        if post:
            eq = by["end_x"].at(x_level("end_x", lv))
            if eq / xq - 1.0 < TAIL_WARN * tail:
                squeezed.append(lv.label)
            eq = max(eq, xq * (1 + 1e-3))             # 끝이 피크보다 앞서지 않게
            x = np.where(grid <= 1.0, grid * xq, xq + (grid - 1.0) * (eq - xq))
        else:
            eq = xq
            x = grid * xq
        y = shape * fq
        tag = lv.tag
        curve = CurveSeries(x=x, y=y, x_kind=first.x_kind, y_kind=AxisKind.FORCE, x_unit=first.x_unit,
                            y_unit=first.y_unit, source_sha256=None, synthetic=any(c.synthetic for c in cs),
                            label=tag, history=(f"scatter:{tag}:shape_median_scaled",))
        reps.append(Representative(lv, curve, (("peak_load", fq), ("peak_x", xq), ("end_x", eq))))
    return ScatterResult(
        replicates=tuple(names[i] for i in keep),
        excluded=tuple(n for n in names if n in spec.exclude),
        features=feats, fits=tuple(fits), shape_s=grid, shape_v=shape, shape_lo=lo, shape_hi=hi,
        has_post_peak=post, rank_corr=tuple(sorted(rc.items())), coupling=tuple(sorted(coupling.items())),
        representatives=tuple(reps),
        x_kind=first.x_kind, x_unit=first.x_unit, y_unit=first.y_unit,
        notes=_notes(reps, by["peak_load"], squeezed, first.y_unit),
    )


def _notes(reps: Sequence[Representative], peak: FeatureFit, squeezed: Sequence[str], unit: str) -> tuple[str, ...]:
    out = []
    lo, hi = min(peak.values), max(peak.values)
    far = [r.label for r in reps if not lo * (1 - 1e-9) <= dict(r.features)["peak_load"] <= hi * (1 + 1e-9)]
    if far:
        out.append(f"{'·'.join(far)} 최대하중은 시험 {len(peak.values)}개의 범위({lo:.4g}~{hi:.4g} {unit}) 밖이라 "
                   "맞춘 분포로 추정한 값입니다.")
    if squeezed:
        out.append(f"{'·'.join(squeezed)} 대표 커브는 최대하중 뒤 구간이 시험보다 크게 짧습니다(최대하중 위치와 끝 위치를 "
                   "따로 추정한 결과).")
    return tuple(out)


_SIGMA_TAG = re.compile(r"(lo|hi)(\d+(?:_\d+)?)s")


def tag_label(tag: str) -> str:
    """꼬리표의 화면 이름: lo3s → '-3σ', hi2_5s → '+2.5σ', p05 → 'P05'."""
    m = _SIGMA_TAG.fullmatch(tag)
    if m is None:
        return tag.upper()
    return ("-" if m.group(1) == "lo" else "+") + m.group(2).replace("_", ".") + "σ"


def quantile_tag(q: float) -> str:
    """0.05 → 'p05', 0.5 → 'p50', 0.975 → 'p97_5'."""
    pct = q * 100
    if abs(pct - round(pct)) < 1e-9:
        return f"p{int(round(pct)):02d}"
    return ("p" + f"{pct:.3f}".rstrip("0").rstrip(".")).replace(".", "_")
