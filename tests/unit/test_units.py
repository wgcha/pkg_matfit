import numpy as np
import pytest

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.units import REQUIRED_UNIT_SYSTEM, convert, require_unit_system


def test_conversions():
    assert convert(1.0, "m", "mm") == pytest.approx(1000.0)
    assert convert(5.0, "mm", "m") == pytest.approx(0.005)
    assert convert(2.0, "kN", "N") == pytest.approx(2000.0)
    assert convert(210.0, "GPa", "MPa") == pytest.approx(210000.0)
    assert convert(7850.0, "kg/m^3", "t/mm^3") == pytest.approx(7850.0e-12)
    assert convert(1.0, "kg/m^3", "t/mm^3") == pytest.approx(1e-12)
    assert convert(1.0, "J", "mJ") == pytest.approx(1000.0)
    assert convert(3.0, "m/s", "mm/s") == pytest.approx(3000.0)
    assert convert(1.0, "ms", "s") == pytest.approx(1e-3)


def test_array_conversion():
    out = convert(np.array([1.0, 2.0]), "kN", "N")
    assert np.allclose(out, [1000.0, 2000.0])


def test_dimension_mismatch_rejected():
    with pytest.raises(MatfitError) as e:
        convert(1.0, "mm", "s")
    assert e.value.code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError):
        convert(1.0, "furlong", "mm")


def test_require_unit_system():
    require_unit_system(REQUIRED_UNIT_SYSTEM)
    with pytest.raises(MatfitError) as e:
        require_unit_system("kg-m-s")
    assert e.value.code == ErrorCode.INVALID_INPUT
