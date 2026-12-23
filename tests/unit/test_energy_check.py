"""운동 에너지 비율 점검(계약 stage27-tape-static §4): 비율 계산과 5 % 경계."""
from __future__ import annotations

import numpy as np
import pytest

from ap_pkg_matfit.domain.energy_check import EnergyHistory, energy_flags, kinetic_ratio
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError


def hist(kinetic, internal, hourglass=None, time=None):
    n = len(kinetic)
    return EnergyHistory(np.arange(n) if time is None else time, kinetic, internal, [0.0] * n if hourglass is None else hourglass)


def test_ratio_is_the_largest_after_t_from():
    h = hist([5.0, 5.0, 2.0, 3.0], [0.0, 10.0, 60.0, 80.0], [0.0, 0.0, 20.0, 40.0])
    assert kinetic_ratio(h, 2.0) == pytest.approx(3.0 / 120.0, abs=1e-12)             # 분모 = 내부 + 아워글라스
    assert kinetic_ratio(h, 1.0) == pytest.approx(0.5, abs=1e-12)                     # t_from에 닿은 기록도 본다
    assert kinetic_ratio(h, 0.0) == pytest.approx(0.5, abs=1e-12)                     # 에너지가 0인 첫 기록은 뺀다


def test_no_record_to_judge():
    assert kinetic_ratio(hist([1.0, 1.0], [1.0, 1.0]), 5.0) is None
    assert kinetic_ratio(hist([1.0, 1.0], [0.0, 0.0]), 0.0) is None
    assert energy_flags(hist([1.0, 1.0], [0.0, 0.0]), 0.0) == ()


@pytest.mark.parametrize(("kinetic", "flags"), [(5.0 * (1 - 1e-6), ()), (5.0, ()), (5.0 * (1 + 1e-6), ("kinetic_energy_high",))])
def test_flag_on_both_sides_of_five_percent(kinetic, flags):
    h = hist([0.0, kinetic], [0.0, 70.0], [0.0, 30.0])
    assert energy_flags(h, 0.5) == flags


def test_limit_can_be_changed():
    h = hist([0.0, 3.0], [0.0, 100.0])
    assert energy_flags(h, 0.0, limit=0.02) == ("kinetic_energy_high",) and energy_flags(h, 0.0) == ()


def test_history_is_a_frozen_copy_of_equal_lengths():
    k = np.array([1.0, 2.0])
    h = hist(k, [1.0, 1.0])
    k[0] = 9.0
    assert h.kinetic[0] == 1.0 and not h.kinetic.flags.writeable
    with pytest.raises(MatfitError) as e:
        hist([1.0, 2.0], [1.0])
    assert e.value.code is ErrorCode.INVALID_INPUT
