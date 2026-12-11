from __future__ import annotations

import math

import numpy as np
import pytest

from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.scatter import (
    ScatterSpec, analyze_scatter, extract_features, fit_best, fit_distribution, quantile_tag, spearman,
)


def _curve(F, xp, xe, name, n=80):
    x = np.linspace(0.0, xe, n)
    y = np.where(x <= xp, F * np.sin(np.pi / 2 * x / xp), F * (1 - 0.8 * (x - xp) / (xe - xp)))
    return CurveSeries(x, y, AxisKind.DISPLACEMENT, AxisKind.FORCE, "mm", "N", None, label=name)


def _set(n=200, seed=0, corr=False):
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        F = 1000.0 * rng.weibull(15)
        xp = 0.3 * (F / 1000.0 if corr else rng.lognormal(0, 0.05))
        out.append(_curve(F, xp, 1.25 * xp, f"r{i + 1:03d}"))
    return out


@pytest.mark.parametrize("family,draw", [
    ("normal", lambda r, n: r.normal(10.0, 2.0, n)),
    ("lognormal", lambda r, n: r.lognormal(1.0, 0.3, n)),
    ("weibull", lambda r, n: 5.0 * r.weibull(4.0, n)),
])
def test_mle_recovers_params_and_aic_picks_family(family, draw):
    v = draw(np.random.default_rng(1), 4000)
    best = fit_best("v", v)
    assert best.best.family == family
    f = fit_distribution(v, family)
    if family == "normal":
        assert f.param("mu") == pytest.approx(10.0, rel=0.02) and f.param("sigma") == pytest.approx(2.0, rel=0.05)
    elif family == "lognormal":
        assert f.param("mu") == pytest.approx(1.0, rel=0.03) and f.param("sigma") == pytest.approx(0.3, rel=0.05)
    else:
        assert f.param("shape") == pytest.approx(4.0, rel=0.05) and f.param("scale") == pytest.approx(5.0, rel=0.02)
    assert f.ks_d < 0.03 and f.ks_p > 0.01
    for q in (0.05, 0.5, 0.95):        # ppf ↔ cdf 왕복
        assert float(f.cdf(np.array([f.ppf(q)]))[0]) == pytest.approx(q, abs=1e-6)


def test_fit_errors():
    with pytest.raises(MatfitError):
        fit_distribution([1.0, 2.0], "normal")
    with pytest.raises(MatfitError):
        fit_distribution([-1.0, 2.0, 3.0], "weibull")
    with pytest.raises(MatfitError):
        fit_distribution([2.0, 2.0, 2.0], "normal")
    with pytest.raises(MatfitError):
        fit_best("v", [-1.0, 2.0, 3.0], force="lognormal")


def test_features_and_outlier():
    c = _curve(1000.0, 0.3, 0.4, "a")
    f = extract_features(c)
    assert f.peak_load == pytest.approx(1000.0, rel=1e-3) and f.peak_x == pytest.approx(0.3, abs=0.01)
    assert f.end_x == pytest.approx(0.4) and f.stiffness == pytest.approx(1000 * math.pi / 2 / 0.3, rel=0.05)
    v = list(np.random.default_rng(2).normal(100, 1, 50)) + [150.0]
    assert fit_best("v", v).outliers == (50,)


def test_representatives_hit_fitted_quantiles_and_preserve_shape():
    curves = _set()
    r = analyze_scatter(curves)
    assert len(r.replicates) == 200 and r.has_post_peak
    fpk = r.fit("peak_load")
    assert fpk.best.family == "weibull"
    tags = [rep.curve.label for rep in r.representatives]
    assert tags == ["p05", "p50", "p95"]
    peaks = []
    for rep in r.representatives:
        f = dict(rep.features)
        assert rep.curve.y.max() == pytest.approx(f["peak_load"], rel=1e-9)
        assert rep.curve.x[int(np.argmax(rep.curve.y))] == pytest.approx(f["peak_x"], rel=0.02)
        assert rep.curve.x[-1] == pytest.approx(f["end_x"], rel=1e-9)
        assert f["peak_load"] == pytest.approx(fpk.best.ppf(rep.quantile))
        assert f["peak_load"] == pytest.approx(fpk.empirical(rep.quantile), rel=0.05)
        peaks.append(f["peak_load"])
    assert peaks[0] < peaks[1] < peaks[2]
    # 독립 산포면 x는 중앙값 고정
    assert dict(r.coupling)["peak_x"] == "median"
    xs = [dict(rep.features)["peak_x"] for rep in r.representatives]
    assert xs[0] == pytest.approx(xs[2])


def test_correlated_displacement_follows_load():
    r = analyze_scatter(_set(corr=True))
    assert dict(r.coupling)["peak_x"] == "same" and dict(r.rank_corr)["peak_x"] > 0.9
    xs = [dict(rep.features)["peak_x"] for rep in r.representatives]
    assert xs[0] < xs[1] < xs[2]


def test_exclude_and_spec_validation():
    curves = _set(n=5)
    r = analyze_scatter(curves, ScatterSpec(exclude=("r001",), quantiles=(0.1, 0.9), family="normal"))
    assert r.excluded == ("r001",) and len(r.replicates) == 4
    assert all(f.best.family == "normal" for f in r.fits)
    with pytest.raises(MatfitError):
        analyze_scatter(curves, ScatterSpec(exclude=("nope",)))
    with pytest.raises(MatfitError):
        analyze_scatter(curves[:2])
    with pytest.raises(MatfitError):
        ScatterSpec(quantiles=(0.0, 0.5))
    with pytest.raises(MatfitError):
        ScatterSpec(quantiles=(0.5, 0.5))


def test_no_post_peak_and_time_axis():
    rng = np.random.default_rng(3)
    cs = []
    for i in range(20):
        F = 500 + 20 * rng.normal()
        t = np.linspace(0, 1e-3, 30)
        cs.append(CurveSeries(t, F * t / 1e-3, AxisKind.TIME, AxisKind.FORCE, "s", "N", None, label=f"r{i}"))
    r = analyze_scatter(cs)
    assert not r.has_post_peak and r.fit("stiffness") is None
    assert r.representatives[1].curve.x_kind == AxisKind.TIME


def test_quantile_tag_and_spearman():
    assert [quantile_tag(q) for q in (0.05, 0.5, 0.95, 0.975)] == ["p05", "p50", "p95", "p97_5"]
    assert spearman([1, 2, 3], [3, 2, 1]) == pytest.approx(-1.0)
