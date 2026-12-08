import numpy as np
import pytest

from ap_pkg_matfit.domain.curves import (
    AxisKind, BandSpec, CurveSeries, build_band, overlap_range, resample_common,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError


def mk(x, y, **kw):
    args = dict(x_kind=AxisKind.DISPLACEMENT, y_kind=AxisKind.FORCE, x_unit="mm",
                y_unit="N", source_sha256="h")
    args.update(kw)
    return CurveSeries(x=np.array(x, float), y=np.array(y, float), **args)


@pytest.mark.parametrize("x,y,kw", [
    ([0, 1, 0.5], [0, 1, 2], {}),
    ([0, 1, 2], [0, np.nan, 2], {}),
    ([0, 1, 1], [0, 1, 2], {}),
    ([0], [0], {}),
    ([0, 1], [0, 1, 2], {}),
    ([0, 1], [0, 1], {"x_unit": "m"}),
    ([0, 1], [0, 1], {"y_unit": "kN"}),
])
def test_invalid_curves(x, y, kw):
    with pytest.raises(MatfitError) as e:
        mk(x, y, **kw)
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_read_only():
    c = mk([0, 1], [0, 1])
    assert not c.x.flags.writeable and not c.y.flags.writeable


def test_resample_common():
    a = mk([0, 2], [0, 2])
    b = mk([1, 3], [10, 30])
    assert overlap_range([a, b]) == (1.0, 2.0)
    x, ys = resample_common([a, b], n_points=3)
    assert np.allclose(x, [1.0, 1.5, 2.0])
    assert np.allclose(ys[0], [1.0, 1.5, 2.0])
    assert np.allclose(ys[1], [10.0, 15.0, 20.0])


def test_band_values():
    a = mk([0, 1], [0, 10])
    b = mk([0, 1], [0, 12])
    c = mk([0, 1], [0, 14])
    band = build_band([a, b, c], BandSpec(n_points=3))
    assert band.status == "ok" and band.n_curves == 3
    assert np.allclose(band.mean, [0, 6, 12])
    assert np.allclose(band.min, [0, 5, 10])
    assert np.allclose(band.max, [0, 7, 14])
    assert np.allclose(band.std, [0, 1, 2])  # ddof=1
    assert np.isnan(band.cov_pct[0])
    assert band.cov_pct[2] == pytest.approx(100 * 2 / 12)
    tc = band.target_curve("upper")
    assert np.allclose(tc.y, band.max)


def test_band_insufficient_overlap():
    a = mk([0, 10], [0, 1])
    b = mk([9, 19], [0, 1])
    band = build_band([a, b], BandSpec())
    assert band.status == "insufficient_overlap"
    assert band.x.size == 0
    with pytest.raises(MatfitError):
        band.target_curve("mean")


def test_band_single_replicate():
    band = build_band([mk([0, 1], [0, 5])], BandSpec(n_points=5))
    assert band.status == "single_replicate"
    assert np.isnan(band.std).all() and np.isnan(band.cov_pct).all()
    assert band.target_curve("mean").y[-1] == 5


def test_band_errors():
    with pytest.raises(MatfitError):
        build_band([], BandSpec())
    with pytest.raises(MatfitError):
        build_band([mk([0, 1], [0, 1]),
                    mk([0, 1], [0, 1], x_kind=AxisKind.TIME, x_unit="s")], BandSpec())
