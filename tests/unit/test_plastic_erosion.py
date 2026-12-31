from __future__ import annotations

import pytest

from ap_pkg_matfit.domain.cohesive import COH_PARAMS
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion

BASE = {"die.rho": 2.33e-9, "die.nu": 0.28, "die.static_e": 1.3e5}


def _fields(state, mat):
    return dict(next(m for m in state.materials if m.material == mat).fields)


def test_parameter_table_and_roles():
    specs = {s.name: s for s in PlasticErosion().parameters()}
    assert list(specs) == ["rho", "nu", "static_e", "sigma_y", "etan", "dynamic_e", "tens_stress",
                           "tens_strain", "comp_pressure", "comp_strain", "swift_k", "swift_e0", "swift_n",
                           "hs_sat", "hs_m", "hs_p", "hs_weight", "curve_eps_max", *COH_PARAMS, "cs_c", "cs_p",
                           "ball_fill", "ball_eta"]
    specs = {n: s for n, s in specs.items() if n not in COH_PARAMS}       # 점착 요소: test_cohesive_material
    assert {n for n, s in specs.items() if s.role == "fixed"} == {"rho", "nu", "curve_eps_max", "ball_fill"}
    assert {n for n, s in specs.items() if s.role == "static"} == {
        "static_e", "sigma_y", "etan", "swift_k", "swift_e0", "swift_n", "hs_sat", "hs_m", "hs_p", "hs_weight"}
    assert {n for n, s in specs.items() if s.role == "dynamic"} == {
        "dynamic_e", "tens_stress", "tens_strain", "comp_pressure", "comp_strain", "cs_c", "cs_p", "ball_eta"}
    assert {n for n, s in specs.items() if not s.optional} == {"rho", "nu", "static_e"}
    assert specs["rho"].unit == "t/mm^3" and specs["static_e"].unit == "MPa" and specs["nu"].unit == "-"
    assert (specs["nu"].lower, specs["nu"].upper) == (0.0, 0.49)
    assert (specs["static_e"].lower, specs["static_e"].upper) == (1e2, 5e5)


def test_elastic_resolve_fields():
    st = PlasticErosion().resolve(ParameterSet.of(BASE))
    assert st.model_id == "plastic_erosion@1" and st.unit_system == "ton-mm-s-N-MPa"
    assert _fields(st, "die") == {"ro": 2.33e-9, "pr": 0.28, "e": 1.3e5}


def test_dynamic_e_overrides_static():
    st = PlasticErosion().resolve(ParameterSet.of({**BASE, "die.dynamic_e": 2.0e5}))
    assert _fields(st, "die")["e"] == 2.0e5


def test_plastic_fields():
    st = PlasticErosion().resolve(ParameterSet.of({**BASE, "die.sigma_y": 100.0, "die.etan": 50.0}))
    f = _fields(st, "die")
    assert f["sigy"] == 100.0 and f["etan"] == 50.0


def test_etan_without_sigma_y_rejected():
    with pytest.raises(MatfitError) as e:
        PlasticErosion().resolve(ParameterSet.of({**BASE, "die.etan": 50.0}))
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_erosion_fields_conditional():
    st = PlasticErosion().resolve(ParameterSet.of(BASE))
    assert not {"sigp1", "mxeps", "mxpres", "mneps"} & set(_fields(st, "die"))
    st = PlasticErosion().resolve(ParameterSet.of({
        **BASE, "die.tens_stress": 80.0, "die.tens_strain": 0.02, "die.comp_pressure": 300.0,
        "die.comp_strain": 0.05}))
    f = _fields(st, "die")
    assert f["sigp1"] == 80.0 and f["mxeps"] == 0.02 and f["mxpres"] == 300.0 and f["mneps"] == -0.05


@pytest.mark.parametrize("key,value", [("die.static_e", 1.0), ("die.nu", 0.6), ("die.tens_strain", 2.0)])
def test_out_of_range_rejected(key, value):
    with pytest.raises(MatfitError) as e:
        PlasticErosion().resolve(ParameterSet.of({**BASE, key: value}))
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_missing_required_and_unknown_key_rejected():
    for bad in ({"die.rho": 2e-9, "die.nu": 0.3}, {**BASE, "die.unknown": 1.0}):
        with pytest.raises(MatfitError) as e:
            PlasticErosion().resolve(ParameterSet.of(bad))
        assert e.value.code == ErrorCode.INVALID_INPUT


def test_recipe_example_keys_valid():
    vals = {**BASE, "emc.rho": 2e-9, "emc.nu": 0.3, "emc.static_e": 2e4, "emc.dynamic_e": 3e4}
    st = PlasticErosion().resolve(ParameterSet.of(vals))
    assert [m.material for m in st.materials] == ["die", "emc"]
