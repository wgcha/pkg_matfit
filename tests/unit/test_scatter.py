from __future__ import annotations

import math

import numpy as np
import pytest

from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.scatter import (
    Level, ScatterSpec, analyze_scatter, extract_features, fit_best, fit_distribution, quantile_tag, sigma_quantile,
    spearman, tag_label,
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
    r = analyze_scatter(curves, ScatterSpec(quantiles=(0.05, 0.5, 0.95)))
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
    assert peaks[0] < peaks[1] < peaks[2] and r.notes == ()          # 5~95 %는 시험 200개의 범위 안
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


# ---------------------------------------------------------------- 시그마 자리

def test_default_is_plus_minus_three_sigma_and_the_median():
    levels = ScatterSpec().levels
    assert [lv.sigma for lv in levels] == [-3.0, 0.0, 3.0]
    assert [lv.tag for lv in levels] == ["lo3s", "p50", "hi3s"] and [lv.label for lv in levels] == ["-3σ", "중앙", "+3σ"]
    assert [lv.quantile for lv in levels] == pytest.approx([0.0013498980316301, 0.5, 0.9986501019683699], rel=1e-12)
    assert [lv.tag for lv in ScatterSpec(sigma=2.5).levels] == ["lo2_5s", "p50", "hi2_5s"]
    assert ScatterSpec(sigma=1.645).levels[0].quantile == pytest.approx(0.05, abs=2e-4)
    assert [tag_label(t) for t in ("lo3s", "hi2_5s", "p05", "p97_5")] == ["-3σ", "+2.5σ", "P05", "P97_5"]
    assert Level(0.05).mirrored().quantile == pytest.approx(0.95)
    for bad in (0.0, -3.0, 7.0, float("nan")):
        with pytest.raises(MatfitError):
            ScatterSpec(sigma=bad)


def test_sigma_value_per_family():
    v = np.random.default_rng(4).lognormal(math.log(100.0), 0.1, 12)
    normal = fit_best("v", v, force="normal")
    s = float(np.std(v, ddof=1))
    assert normal.at_sigma(3.0) == pytest.approx(float(v.mean()) + 3 * s)           # 평균 + 3·표본표준편차
    assert normal.at_sigma(-3.0) == pytest.approx(normal.mean * (1 - 3 * normal.cov_pct / 100))   # 화면의 평균·CoV로 검산
    logn = fit_best("v", v, force="lognormal")
    lv = np.log(v)
    assert logn.at_sigma(-3.0) == pytest.approx(math.exp(lv.mean() - 3 * lv.std(ddof=1)))
    wei = fit_best("v", v, force="weibull")
    for z in (-3.0, 0.0, 3.0):
        assert float(wei.best.cdf(np.array([wei.at_sigma(z)]))[0]) == pytest.approx(sigma_quantile(z), rel=1e-6)
    assert wei.at_sigma(-3.0) > 0 and logn.at_sigma(-6.0) > 0                        # 하중이 음수가 되지 않는다
    same = fit_best("v", [5.0, 5.0, 5.0])
    assert same.at_sigma(-3.0) == same.at_sigma(3.0) == 5.0


def test_sigma_representatives_follow_sign_of_coupling():
    r = analyze_scatter(_set(n=40, corr=True), ScatterSpec(sigma=2.0, family="normal"))
    f = [dict(rep.features) for rep in r.representatives]
    assert dict(r.coupling)["peak_x"] == "same"
    for name in ("peak_load", "peak_x", "end_x"):
        assert [d[name] for d in f] == pytest.approx([r.fit(name).at_sigma(z) for z in (-2.0, 0.0, 2.0)])
    down = [_curve(1000.0 + 10 * i, 0.4 - 0.004 * i, 1.25 * (0.4 - 0.004 * i), f"r{i}") for i in range(20)]
    r = analyze_scatter(down, ScatterSpec(family="normal"))
    assert dict(r.coupling)["peak_x"] == "opposite"
    f = [dict(rep.features) for rep in r.representatives]
    assert f[0]["peak_x"] == pytest.approx(r.fit("peak_x").at_sigma(3.0)) and f[0]["peak_x"] > f[2]["peak_x"]


def test_notes_say_when_the_value_is_outside_the_tests():
    r = analyze_scatter(_set(n=10))
    assert len(r.notes) == 1 and r.notes[0].startswith("-3σ·+3σ 최대하중은 시험 10개의 범위(")
    v = r.fit("peak_load").values
    assert dict(r.representatives[0].features)["peak_load"] < min(v) < max(v) < dict(r.representatives[2].features)["peak_load"]
    # 최대하중 위치만 하중을 따라가고 끝 위치는 중앙값에 머물면 +3σ의 뒤 구간이 눌린다
    ends = [0.36, 0.33, 0.35, 0.34, 0.345, 0.335, 0.355, 0.35, 0.34, 0.36]
    cs = [_curve(1000.0 + 20 * i, 0.28 + 0.005 * i, e, f"r{i}") for i, e in enumerate(ends)]
    r = analyze_scatter(cs, ScatterSpec(family="normal"))
    assert dict(r.coupling) == {"end_x": "median", "peak_x": "same"}
    assert any(n.startswith("+3σ 대표 커브는 최대하중 뒤 구간이") for n in r.notes)
    assert np.all(np.diff(r.representatives[2].curve.x) > 0)


def test_wide_scatter_below_zero_names_the_level():
    cs = [_curve(F, 0.3, 0.4, f"r{i}") for i, F in enumerate((40.0, 100.0, 160.0, 70.0, 130.0))]
    with pytest.raises(MatfitError, match="-3σ: 최대하중이나 그 위치가 0 이하") as e:
        analyze_scatter(cs, ScatterSpec(family="normal"))
    assert "시그마를 줄이거나" in e.value.message
    r = analyze_scatter(cs, ScatterSpec(family="lognormal"))
    assert dict(r.representatives[0].features)["peak_load"] > 0
