"""`glstat` 에너지 판독(계약 stage27-tape-static §4): 만든 ASCII 글과 binout 사전."""
from __future__ import annotations

import numpy as np
import pytest

from ap_pkg_matfit.domain.energy_check import energy_flags, kinetic_ratio
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.infrastructure.solvers.lsdyna.energies import binout_energies, parse_glstat_energies
from ap_pkg_matfit.infrastructure.solvers.lsdyna.lsda import read_lsda
from tests.fixtures.lsda_writer import lsda_bytes

ROWS = [(0.0, 0.0, 0.0, 0.0), (0.01, 4.0, 60.0, 20.0), (0.02, 6.0, 90.0, 30.0)]      # 시각, 운동, 내부, 아워글라스


def ascii_block(t, k, i, h):
    return "\n".join([
        " dt of cycle        1 is controlled by solid           1 of part           1", "",
        f" time........................... {t:13.5E}", f" time step...................... {1e-7:13.5E}",
        f" kinetic energy................. {k:13.5E}", f" internal energy................ {i:13.5E}",
        f" stonewall energy............... {0.0:13.5E}", f" hourglass energy .............. {h:13.5E}",
        f" sliding interface energy....... {0.1:13.5E}", f" external work.................. {k + i + h:13.5E}",
        f" eroded kinetic energy.......... {77.0:13.5E}", f" eroded internal energy......... {88.0:13.5E}",
        f" eroded hourglass energy........ {99.0:13.5E}", f" total energy................... {k + i + h:13.5E}", ""])


def binout(rows, names=("kinetic_energy", "internal_energy", "hourglass_energy")):
    tree = {}
    for n, (t, *values) in enumerate(rows, 1):
        tree[f"/glstat/d{n:06d}/time"] = [t]
        tree |= {f"/glstat/d{n:06d}/{name}": [v] for name, v in zip(names, values)}
    return tree


@pytest.mark.parametrize("read", [
    lambda rows: parse_glstat_energies("\n".join(ascii_block(*r) for r in rows)),
    lambda rows: binout_energies(read_lsda([lsda_bytes(binout(rows))])),
])
def test_both_sources_give_the_same_history(read):
    h = read(ROWS)
    assert np.column_stack((h.time, h.kinetic, h.internal, h.hourglass)) == pytest.approx(np.array(ROWS))   # eroded 줄은 안 섞인다
    assert kinetic_ratio(h, 0.005) == pytest.approx(0.05, abs=1e-6)
    assert read(list(reversed(ROWS))).time.tolist() == [0.0, 0.01, 0.02]
    assert energy_flags(read([(0.0, 0.0, 0.0, 0.0), (0.01, 5.1, 80.0, 20.0)]), 0.005) == ("kinetic_energy_high",)
    assert energy_flags(read([(0.0, 0.0, 0.0, 0.0), (0.01, 4.9, 80.0, 20.0)]), 0.005) == ()


def test_energies_of_a_diverged_run_are_kept_for_the_check():
    """LS-DYNA가 적은 NaN은 읽어서 점검이 알리게 한다(기록을 빼면 남은 값만으로 통과한다)."""
    text = "\n".join(ascii_block(*r) for r in [*ROWS, (0.03, float("nan"), 90.0, 30.0)])
    for h in (parse_glstat_energies(text), binout_energies(binout([*ROWS, (0.03, float("nan"), 90.0, 30.0)]))):
        assert len(h.time) == 4 and energy_flags(h, 0.005) == ("energy_invalid",)


def test_hourglass_energy_may_be_absent():
    rows = [r[:3] for r in ROWS]
    assert binout_energies(binout(rows)).hourglass.tolist() == [0.0, 0.0, 0.0]
    text = "\n".join(ln for r in ROWS for ln in ascii_block(*r).splitlines() if "hourglass" not in ln)
    assert parse_glstat_energies(text).hourglass.tolist() == [0.0, 0.0, 0.0]


def test_unusable_output_is_reported():
    assert binout_energies({"/rcforc/d000001/time": np.array([0.0])}) is None
    with pytest.raises(MatfitError) as e:
        binout_energies(binout(ROWS, ("ke", "ie", "hg")))
    assert e.value.code is ErrorCode.OUTPUT_MISSING and "hg, ie, ke, time" in e.value.message
    for text in ("", " time...........................   1.0E-03\n", " time........................... ****\n"):
        with pytest.raises(MatfitError) as e:
            parse_glstat_energies(text)
        assert e.value.code is ErrorCode.OUTPUT_MISSING
