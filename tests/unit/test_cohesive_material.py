"""점착 요소 재료(cohesive 모드, 계약 stage26 §2~§6): 필수·속도 계수 짝, 대신 쓰는 값, `*MAT_240` 카드와 판독 왕복,
다른 모드에서 `coh_*` 무시, Lock 단위 표. 값은 모두 임의 값(실제 재료값 아님)."""
from __future__ import annotations

import dataclasses

import pytest

from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.ball_layer import BALL_ONLY
from ap_pkg_matfit.domain.cohesive import COH_BASE, COH_PARAMS, COH_REQUIRED, uses_param
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import LAYER_MATERIAL_MODES
from ap_pkg_matfit.domain.materials import PARAM_UNITS, ParameterSet, static_field_hash
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import LsDynaDeckBuilder
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import (
    KW_240, Mat024ErosionEncoder, decode_cards, decoded_to_parameters,
)
from ap_pkg_matfit.infrastructure.solvers.mock import MockDeckBuilder, MockMaterialEncoder
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.lsdyna_cases import BASE, card_ctx, small_case

MODES = (("tape", "cohesive"),)
TAPE = {"rho": 1.1e-9, "nu": 0.25, "static_e": 250.0, "coh_t0": 0.5, "coh_s0": 0.6, "coh_g1c": 1.0, "coh_g2c": 2.0}
RATES = {"coh_t1": 0.05, "coh_edot_t": 2.0, "coh_s1": 0.07, "coh_g1c_inf": 1.5, "coh_edot_g1": 30.0,
         "coh_g2c_inf": 0.8}
PLATE = {"plate.rho": 1.4e-9, "plate.nu": 0.3, "plate.static_e": 3000.0}
ENC = Mat024ErosionEncoder()
CTX = card_ctx(mid_map=(("plate", 1), ("tape", 2)))
SPECS = {s.name: s for s in PlasticErosion().parameters()}


def _resolve(extra=None, rate="dynamic", drop=(), modes=MODES, mat="tape", more=None):
    p = {k: v for k, v in {**TAPE, **(extra or {})}.items() if k not in drop}
    return PlasticErosion().resolve(ParameterSet.of({f"{mat}.{k}": v for k, v in p.items()} | (more or {})), modes, rate)


def _fields(state, mat="tape"):
    return dict(next(m for m in state.materials if m.material == mat).fields)


def _paths(*a, **k) -> set[str]:
    with pytest.raises(MatfitError) as e:
        _resolve(*a, **k)
    assert e.value.code == ErrorCode.INVALID_INPUT
    return {i.path for i in e.value.issues}


# ---------------------------------------------------------------- 파라미터

def test_parameter_table():
    # 점착 요소 키 뒤에는 속도 항 두 키(cs_c·cs_p, 계약 stage29 §17)와 볼층 등가 두 키(계약 ball-layer)만 온다
    assert tuple(SPECS)[-len(COH_PARAMS) - 4:] == (*COH_PARAMS, "cs_c", "cs_p", *BALL_ONLY)
    assert all(SPECS[n].optional for n in COH_PARAMS)
    assert {n for n in COH_PARAMS if SPECS[n].role == "static"} == set(COH_REQUIRED)
    assert {n for n in COH_PARAMS if SPECS[n].role == "dynamic"} == {"coh_t1", "coh_s1", "coh_g1c_inf", "coh_g2c_inf"}
    assert {n: s.initial_from for n, s in SPECS.items() if n in COH_PARAMS and s.initial_from} == {
        "coh_e": "static_e", "coh_edot_s": "coh_edot_t", "coh_edot_g2": "coh_edot_g1"}
    assert {n for n in COH_PARAMS if SPECS[n].bound_rule == "fraction"} == {"coh_fg1", "coh_fg2"}
    assert (SPECS["coh_g1c"].unit, SPECS["coh_edot_t"].unit) == ("N/mm", "1/s")


def test_param_units_match_the_model():
    assert dict(PARAM_UNITS) == {n: s.unit for n, s in SPECS.items()}


def test_new_units_convert():
    assert U.convert(1.0, "kJ/m^2", U.FRACTURE_ENERGY) == U.convert(1.0, "mJ/mm^2", U.FRACTURE_ENERGY) == 1.0
    assert U.convert(270.0, "J/m^2", U.FRACTURE_ENERGY) == pytest.approx(0.27)
    assert U.convert(270.0, "N/m", U.FRACTURE_ENERGY) == pytest.approx(0.27)
    assert U.convert(1.0, "1/ms", U.STRAIN_RATE) == 1000.0


def test_uses_param():
    assert {n for n in SPECS if uses_param("cohesive", n)} == {*COH_BASE, *COH_PARAMS}
    for mode in ("auto", "elastic", "plastic", "plastic_erosion", "card"):
        assert {n for n in SPECS if uses_param(mode, n)} == set(SPECS) - {*COH_PARAMS, *BALL_ONLY}


def test_package_layers_do_not_take_the_mode_yet():
    assert "cohesive" not in LAYER_MATERIAL_MODES


# ---------------------------------------------------------------- resolve

@pytest.mark.parametrize("name", ["rho", "nu", "static_e", *COH_REQUIRED])
def test_required_values(name):
    assert _paths(drop=(name,)) == {f"tape.{name}"}


@pytest.mark.parametrize("given, path", [
    ({"coh_t1": 0.1}, "coh_edot_t"), ({"coh_s1": 0.1}, "coh_edot_s"), ({"coh_g1c_inf": 1.5}, "coh_edot_g1"),
    ({"coh_g2c_inf": 1.5}, "coh_edot_g2"), ({"coh_t1": 0.1, "coh_edot_s": 2.0}, "coh_edot_t"),
    ({"coh_g1c_inf": 1.5, "coh_edot_g2": 2.0}, "coh_edot_g1"),
])
def test_rate_terms_need_a_reference_rate(given, path):
    assert _paths(given) == _paths(given, rate="static") == {f"tape.{path}"}
    _resolve({"coh_t1": 0.0, "coh_s1": 0.0})                         # 0이면 속도 항이 없는 것


def test_static_drops_rate_terms_and_dynamic_uses_dyna_signs():
    f = _fields(_resolve(RATES, "static"))
    assert f == {"ro": 1.1e-9, "pr": 0.25, "e": 250.0, "emod": 250.0, "gmod": 100.0, "fg1": 0.0, "fg2": 0.0,
                 "t0": 0.5, "t1": 0.0, "edot_t": 0.0, "s0": 0.6, "s1": 0.0, "edot_s": 0.0,
                 "g1c_0": 1.0, "g1c_inf": 0.0, "edot_g1": 0.0, "g2c_0": 2.0, "g2c_inf": 0.0, "edot_g2": 0.0}
    assert f == _fields(_resolve())                                  # 속도 계수가 없으면 충격 시험도 같은 카드
    d = _fields(_resolve(RATES))
    assert {k: d[k] for k in d if d[k] != f[k]} == {
        "t0": -0.5, "t1": -0.05, "edot_t": 2.0, "s0": -0.6, "s1": -0.07, "edot_s": 2.0,         # EDOT_S ← EDOT_T
        "g1c_0": -1.0, "g1c_inf": 1.5, "edot_g1": 30.0, "g2c_0": -2.0, "g2c_inf": 0.8, "edot_g2": 30.0}


def test_stiffness_defaults():
    assert _fields(_resolve({"dynamic_e": 400.0}))["emod"] == 400.0
    assert _fields(_resolve({"dynamic_e": 400.0}, "static"))["emod"] == 250.0
    f = _fields(_resolve({"dynamic_e": 400.0, "coh_e": 5.0}))
    assert (f["e"], f["emod"], f["gmod"]) == (400.0, 5.0, 2.0)       # GMOD = EMOD / (2(1+ν))
    assert _fields(_resolve({"coh_g": 0.7, "coh_fg1": 0.2, "coh_fg2": 0.3}))["gmod"] == 0.7


def test_softest_modulus_still_reads_back():
    """`coh_e` 하한에서 계산된 GMOD(= EMOD / (2(1+ν)))도 `coh_g` 범위 안이다."""
    text = _card(_resolve({"coh_e": SPECS["coh_e"].lower, "nu": SPECS["nu"].upper}, more=PLATE))
    back = _decode(text)
    assert back.as_dict()["tape.coh_g"] == pytest.approx(1e-3 / 2.98, rel=1e-4)
    assert _card(PlasticErosion().resolve(back, MODES, "dynamic")) == text


def test_erosion_and_hardening_keys_are_ignored():
    extra = {"etan": 5.0, "swift_k": 10.0, "tens_stress": 5.0, "tens_strain": 0.1}      # 경화식도 일부만
    assert _fields(_resolve(extra)) == _fields(_resolve())


@pytest.mark.parametrize("mode", ["auto", "elastic", "plastic", "plastic_erosion"])
def test_other_modes_ignore_cohesive_keys(mode):
    base = {"sigma_y": 5.0, "tens_strain": 0.1}
    modes = (("tape", mode),)
    plain = _resolve(base, modes=modes, drop=[k for k in TAPE if k.startswith("coh_")])
    assert _fields(_resolve({**base, **RATES}, modes=modes)) == _fields(plain)
    assert _paths({**base, "coh_t0": 1e4}, modes=modes) == {"tape.coh_t0"}             # 범위 검사는 한다


def test_adherend_and_tape_in_one_state():
    st = _resolve(more=PLATE)
    assert _fields(st, "plate") == {"ro": 1.4e-9, "pr": 0.3, "e": 3000.0} and "emod" in _fields(st)
    assert (st.model_id, st.schema_version) == ("plastic_erosion@1", 1)


# ---------------------------------------------------------------- 카드

CARD = """\
$# matfit-coh 2 nu=0.25 static_e=250.0
*MAT_COHESIVE_MIXED_MODE_ELASTOPLASTIC_RATE_TITLE
tape
$#     mid        ro     roflg   intfail      emod      gmod     thick    inicrt
         2    1.1e-9         0       1.0     250.0     100.0       0.0       0.0
$#   g1c_0   g1c_inf   edot_g1        t0        t1    edot_t       fg1     lcg1c
      -1.0       1.5      30.0      -0.5     -0.05       2.0       0.2         0
$#   g2c_0   g2c_inf   edot_g2        s0        s1    edot_s       fg2     lcg2c
      -2.0       0.8      30.0      -0.6     -0.07       2.0       0.0         0
"""


def _card(state) -> str:
    return ENC.encode(state, CTX).text


def _decode(text: str) -> ParameterSet:
    return decoded_to_parameters(decode_cards(text), {1: "plate", 2: "tape"})


def test_card_text():
    text = _card(_resolve({**RATES, "coh_fg1": 0.2}, more=PLATE))
    assert text.startswith("$# matfit lsdyna-mat024-erosion/1 ") and text.endswith(CARD)
    assert text.split(CARD)[0].splitlines()[1:3] == ["*MAT_ELASTIC_TITLE", "plate"]


@pytest.mark.parametrize("extra, rate", [
    ({}, "static"), (RATES, "static"), (RATES, "dynamic"), ({"coh_t1": 0.05, "coh_edot_t": 2.0}, "dynamic"),
    ({"coh_fg1": 0.25, "coh_fg2": 0.1, "coh_e": 7.123456789, "coh_g": 3.3, "nu": 0.49, "static_e": 0.45}, "dynamic"),
])
def test_card_round_trip(extra, rate):
    text = _card(_resolve(extra, rate, more=PLATE))
    back = _decode(text)
    assert _card(PlasticErosion().resolve(back, MODES, rate)) == text
    if rate == "dynamic":
        d = back.as_dict()
        assert {k: d[f"tape.{k}"] for k in extra} == pytest.approx(extra, rel=1e-4)


@pytest.mark.parametrize("name, value", [
    ("roflg", "1"), ("intfail", "0.0"), ("intfail", "4.0"), ("thick", "0.2"), ("inicrt", "1.0"), ("lcg1c", "7"),
    ("lcg2c", "7"), ("fg1", "-0.2"), ("fg2", "-0.2"), ("t1", "0.05"), ("s1", "0.07"), ("t1", "0.0"), ("t0", "0.5"),
    ("g1c_inf", "0.0"), ("g2c_0", "2.0"), ("edot_t", "0.0"),
])
def test_unsupported_card_values_are_rejected(name, value):
    lines = _card(_resolve(RATES, more=PLATE)).splitlines()
    i = next(i for i, ln in enumerate(lines) if ln.startswith("$#") and name in ln.split())
    j = lines[i].index(name) + len(name)
    lines[i + 1] = lines[i + 1][:j - 10] + value.rjust(10) + lines[i + 1][j:]
    with pytest.raises(MatfitError) as e:
        _decode("\n".join(lines))
    assert e.value.code == ErrorCode.CARD_INVALID and name.upper() in e.value.message


def test_card_without_the_note_or_with_a_filter_card_is_rejected():
    text = _card(_resolve(more=PLATE))
    for bad in ("\n".join(ln for ln in text.splitlines() if "matfit-coh" not in ln), text + "       0.1\n",
                text.replace("nu=0.25 ", ""), text.replace("nu=0.25", "nu=x")):
        with pytest.raises(MatfitError) as e:
            _decode(bad)
        assert e.value.code == ErrorCode.CARD_INVALID
    assert KW_240 in text


def test_small_rate_coefficient_fits_the_negative_field():
    """T1은 음수로 쓰므로 부호까지 10자다 — 예전에는 `-0.0001752`만 시도해 CARD_INVALID였다."""
    text = _card(_resolve({"coh_t1": 1.7516e-4, "coh_edot_t": 2.0}, more=PLATE))
    assert "      -0.5-1.7516e-4       2.0" in text
    assert _decode(text).as_dict()["tape.coh_t1"] == 1.7516e-4


def test_mock_encoder_writes_the_fields():
    text = MockMaterialEncoder().encode(_resolve(RATES), card_ctx(solver_ref="mock@1", mid_map=(("tape", 2),))).text
    assert '"emod"' in text and "-0.05" in text


# ---------------------------------------------------------------- Lock 단위 표

SWIFT = {"emc.swift_k": 200.0, "emc.swift_e0": 0.01, "emc.swift_n": 0.2}


@pytest.mark.parametrize("solver", ["lsdyna", "mock"])
def test_deck_after_locking_hardening_coefficients(tmp_path, solver):
    """1단계에서 경화식 계수를 확정한 뒤의 덱: 예전에는 솔버의 단위 표에 계수가 없어 "정적 키 단위 누락"으로 멈췄다."""
    keys = ("die.static_e", *SWIFT)
    case = small_case(params={**BASE, **SWIFT})
    units = {k: SPECS[k.partition(".")[2]].unit for k in keys}
    sh = static_field_hash(case.material.parameters, keys, "plastic_erosion@1", 1, units)
    case = dataclasses.replace(case, locked_keys=keys, lock_static_hash=sh)
    files = LocalProjectFiles(tmp_path)
    builder = LsDynaDeckBuilder(files, ENC) if solver == "lsdyna" else \
        MockDeckBuilder(files, MockMaterialEncoder())
    deck = builder.build(case, case.setup.output_request, WorkspaceRef("x"))
    assert (tmp_path / deck.main.path).is_file()
