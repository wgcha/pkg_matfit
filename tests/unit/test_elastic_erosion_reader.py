"""단계 27: 탄성 + 침식 카드(`*MAT_ELASTIC`/`*MAT_001` + 값 있는 `*MAT_ADD_EROSION`)를 값 카드(mode auto)로 판정
(계약 stage27 §1·§2·§5.1). 합성 값만 쓴다."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.application.material_card_library import CardEntry
from ap_pkg_matfit.application.ports import CardContext
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.material_cards import ELASTIC_EROSION_MODE, VALUE_MODES
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.infrastructure.solvers.lsdyna.card_reader import LsDynaMaterialCardReader
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.material_card_files import ERODING_C

Z = "       0.0"
MAT = "*MAT_ELASTIC\n       601   7.8e-09  210000.0       0.3\n"


def _split(text: str) -> dict[int, object]:
    return {c.source_mid: c for c in LsDynaMaterialCardReader().split(text.encode("utf-8"), "ee.k")}


def _erosion(mid: int, card1: str = f"{Z}{Z}{Z}{Z}{Z}{Z}", card2: str = f"{Z}{Z}{Z}      0.05",
             extra: str = "") -> str:
    """`*MAT_ADD_EROSION` 블록: card1 = EXCL 뒤 6칸(MXPRES·MNEPS·EFFEPS·VOLEPS·NUMFIP·NCS), card2 = 카드 2."""
    return f"*MAT_ADD_EROSION\n{mid:>10d}{Z}{card1}\n{card2}\n{extra}"


def _one(text: str, mid: int = 601):
    return _split(text)[mid]


# ---------------------------------------------------------------- §1.1 판정 표

def test_elastic_with_mxeps_is_value_auto():
    c = _one(MAT + _erosion(601))
    assert (c.status, c.mode, c.reasons) == ("value", "auto", ())
    assert dict(c.values) == {"rho": 7.8e-9, "nu": 0.3, "static_e": 210000.0, "tens_strain": 0.05}
    assert c.bundle == ("*MAT_ADD_EROSION",) and dict(c.hint) == {"ro": 7.8e-9, "e": 210000.0, "pr": 0.3}


def test_mat001_title_with_all_four_criteria():
    text = ("*MAT_001_TITLE\nfour\n       602   2.0e-09   15000.0      0.35\n"
            "*MAT_ADD_EROSION\n       602       0.0     120.0     -0.06       0.0       0.0       1.0       1.0\n"
            "       0.0      45.0       0.0      0.04       0.0       0.0       0.0       0.0\n")
    c = _one(text, 602)
    assert (c.status, c.mode, c.title) == ("value", "auto", "four")
    assert dict(c.values) == {"rho": 2.0e-9, "nu": 0.35, "static_e": 15000.0, "comp_pressure": 120.0,
                              "comp_strain": pytest.approx(0.06), "tens_stress": 45.0, "tens_strain": 0.04}
    PlasticErosion().resolve(ParameterSet.of({f"m.{k}": v for k, v in c.values}), (("m", c.mode),))


@pytest.mark.parametrize("numfip", ["          ", "       0.0", "       1.0"])
def test_numfip_default_values_stay_value(numfip):
    c = _one(MAT + _erosion(601, card1=f"{Z}{Z}{Z}{Z}{numfip}{Z}"))
    assert (c.status, c.mode) == ("value", "auto")


def test_numfip_two_is_raw():
    c = _one(MAT + _erosion(601, card1=f"{Z}{Z}{Z}{Z}       2.0{Z}"))
    assert c.status == "raw" and "NUMFIP" in c.reasons[-1] and "읽기 도구가 버리는 칸 값 있음" in c.reasons[-1]


@pytest.mark.parametrize("name,text", [
    ("EFFEPS", MAT + _erosion(601, card1=f"{Z}{Z}       0.2{Z}{Z}{Z}")),
    ("SIGVM", MAT + _erosion(601, card2=f"{Z}{Z}     300.0      0.05")),
    ("FAILTM", MAT + _erosion(601, card2=f"{Z}{Z}{Z}      0.05{Z}{Z}{Z}     0.001")),
    ("EXCL", "*MAT_ELASTIC\n       601   7.8e-09  210000.0       0.3\n*MAT_ADD_EROSION\n"
             f"       601     999.0{Z}{Z}{Z}{Z}{Z}{Z}\n{Z}{Z}{Z}      0.05\n"),
    ("DA", "*MAT_ELASTIC\n       601   7.8e-09  210000.0       0.3       0.1\n" + _erosion(601)),
])
def test_dropped_fields_are_raw_with_field_name(name, text):
    c = _one(text)
    assert c.status == "raw" and name in c.reasons[-1], c.reasons


def test_all_erosion_zero_stays_elastic():
    c = _one(MAT + _erosion(601, card2=f"{Z}{Z}{Z}{Z}"))
    assert (c.status, c.mode) == ("value", "elastic")
    assert dict(c.values) == {"rho": 7.8e-9, "nu": 0.3, "static_e": 210000.0}


def test_comma_format_beyond_seven_digits_is_raw():
    c = _one("*MAT_ELASTIC\n603,7.8e-9,210000.0,0.3\n*MAT_ADD_EROSION\n603,0.0,0.0,0.0\n0.0,0.0,0.0,0.0312345678\n",
             603)
    assert c.status == "raw" and "왕복 검사 불일치" in c.reasons[-1] and "tens_strain" in c.reasons[-1]


def test_hardening_comment_in_elastic_block_is_raw():
    text = ("*MAT_ELASTIC\n       604   7.8e-09  210000.0       0.3\n$# matfit-hr 604 kind=swift\n"
            "$# matfit-hr 604 hr_swift_k=500.0\n" + _erosion(604))
    assert _one(text, 604).status == "raw"


def test_third_card_and_two_erosions_rejected():
    third = _one(MAT + _erosion(601, extra="       1.0\n"))
    assert third.status == "rejected" and "3번째 카드" in third.reasons[0]
    two = _one(MAT + _erosion(601) + _erosion(601))
    assert two.status == "rejected"


def test_mat024_with_erosion_unchanged():
    c = _split(ERODING_C)[103]
    assert (c.status, c.mode) == ("value", "plastic_erosion")


# ---------------------------------------------------------------- §1.3 바이트 왕복

P = {"die.rho": 2.33e-9, "die.nu": 0.28, "die.static_e": 125000.0,
     "emc.rho": 1.9e-9, "emc.nu": 0.3, "emc.static_e": 21234.5678, "emc.tens_strain": 0.0312345,
     "emc.comp_strain": 0.05}
MODES = (("die", "elastic"), ("emc", "auto"))
CTX = CardContext("lsdyna@1", U.REQUIRED_UNIT_SYSTEM, (("die", 1), ("emc", 2)))


def _deck(values: dict[str, float], rate: str) -> str:
    return Mat024ErosionEncoder().encode(PlasticErosion().resolve(ParameterSet.of(values), MODES, rate), CTX).text


@pytest.mark.parametrize("rate,extra", [("dynamic", {"emc.dynamic_e": 18765.4321}), ("dynamic", {}),
                                        ("static", {"emc.dynamic_e": 18765.4321})])
def test_optimizer_deck_round_trips_byte_identical(rate, extra):
    t = _deck({**P, **extra}, rate)
    cards = _split(t)
    emc = cards[2]
    assert (emc.status, emc.mode, emc.title) == ("value", "auto", "emc")
    lines = t.split("\n")
    start = lines.index("*MAT_ELASTIC_TITLE", lines.index("*MAT_ELASTIC_TITLE") + 1)
    assert emc.text == "\n".join(lines[start:]).rstrip("\n") + "\n"          # card.k = 그 재료의 MAT + ADD_EROSION
    v = {f"emc.{k}": x for k, x in emc.values}
    assert "emc.dynamic_e" not in v and set(v) == {"emc.rho", "emc.nu", "emc.static_e", "emc.tens_strain",
                                                   "emc.comp_strain"}
    die = {k: x for k, x in P.items() if k.startswith("die.")}
    assert _deck({**die, **v}, rate) == t                                     # 바이트 동일(멱등 실수 표기)


# ---------------------------------------------------------------- §1.2 mode 상수·card.json 형식

def test_value_modes_include_auto():
    assert ELASTIC_EROSION_MODE == "auto" and "auto" in VALUE_MODES
    assert VALUE_MODES[:3] == ("elastic", "plastic", "plastic_erosion")


def _meta(**kw) -> dict:
    base = {"schema": 1, "card_id": "mc-0123456789ab", "sha256": "0" * 64, "name": "x", "notes": "",
            "hidden": False, "kind": "value", "keyword": "*MAT_ELASTIC", "base_keyword": "*MAT_ELASTIC",
            "source_file": "a.k", "source_mid": 1, "unit_system": U.REQUIRED_UNIT_SYSTEM, "imported_utc": "",
            "mode": "auto", "values": {"rho": 1e-9, "nu": 0.3, "static_e": 1e4, "tens_strain": 0.1}, "hint": {},
            "curves": [], "reasons": []}
    return {**base, **kw}


def test_card_entry_accepts_value_auto_and_rejects_bad_pairs():
    assert CardEntry.from_json(_meta()).mode == "auto"
    for bad in (_meta(kind="raw", mode="auto", values={}), _meta(kind="value", mode="card")):
        with pytest.raises(MatfitError):
            CardEntry.from_json(bad)


def test_card_json_bytes_unchanged_without_fit_values():
    """fit_values가 없는 항목(예전·가져온 카드)의 card.json 바이트는 그대로다(결정 1: 비면 쓰지 않음)."""
    from ap_pkg_matfit.domain.hashing import canonical_json
    for meta in (_meta(), _meta(kind="value", mode="elastic", values={"rho": 1e-9, "nu": 0.3, "static_e": 1e4}),
                 _meta(kind="raw", mode=None, values={})):
        e = CardEntry.from_json(meta)
        assert e.fit_values == () and "fit_values" not in e.as_json()
        assert canonical_json(e.as_json()) == canonical_json(meta)
    fit = {"rho": 1e-9, "nu": 0.3, "static_e": 1e4, "dynamic_e": 1.2e4, "tens_strain": 0.1}
    e = CardEntry.from_json(_meta(fit_values=fit))
    assert dict(e.fit_values) == fit and dict(e.initial_values) == fit and e.as_json()["fit_values"] == fit
    assert dict(CardEntry.from_json(_meta()).initial_values) == _meta()["values"]
    with pytest.raises(MatfitError):
        CardEntry.from_json(_meta(fit_values={"static_e": float("inf")}))
