from __future__ import annotations

import random

import pytest

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import (
    Mat024ErosionEncoder, decode_cards, decoded_to_parameters, format_field,
)
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.lsdyna_cases import BASE, card_ctx

ENC = Mat024ErosionEncoder()


def _encode(extra: dict | None = None, **ctx):
    state = PlasticErosion().resolve(ParameterSet.of({**BASE, **(extra or {})}))
    return ENC.encode(state, card_ctx(**ctx))


def _data_lines(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln and not ln.startswith(("$", "*"))]


def _block(text: str, keyword: str, title: str | None = None) -> list[str]:
    lines = text.splitlines()
    out = []
    for i, ln in enumerate(lines):
        if ln == keyword and (title is None or lines[i + 1] == title):
            j = i + 1
            while j < len(lines) and not lines[j].startswith("*"):
                if not lines[j].startswith("$"):
                    out.append(lines[j])
                j += 1
            return out
    return out


def _fields(line: str) -> list[str]:
    return [line[i:i + 10].strip() for i in range(0, len(line), 10)]


def test_elastic_vs_plastic_selection():
    text = _encode().text
    assert text.count("*MAT_ELASTIC_TITLE") == 2 and "*MAT_PIECEWISE" not in text
    text = _encode({"emc.sigma_y": 50.0, "emc.etan": 1000.0}).text
    assert text.count("*MAT_ELASTIC_TITLE") == 1 and text.count("*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE") == 1
    card = _block(text, "*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE", "emc")
    assert card[0] == "emc"
    f = _fields(card[1])
    assert f[0] == "2" and float(f[4]) == 50.0 and float(f[5]) == 1000.0   # MID … SIGY ETAN
    assert len(card) == 5  # 제목 + 카드 4줄


def test_erosion_conditional_and_field_positions():
    assert "*MAT_ADD_EROSION" not in _encode().text
    text = _encode({"emc.tens_stress": 80.0, "emc.tens_strain": 0.03, "emc.comp_pressure": 300.0,
                    "emc.comp_strain": 0.2}).text
    assert text.count("*MAT_ADD_EROSION") == 1
    c1, c2 = _block(text, "*MAT_ADD_EROSION")
    f1, f2 = _fields(c1), _fields(c2)
    assert f1[0] == "2"                                   # MID
    assert float(f1[2]) == 300.0                          # MXPRES ← comp_pressure
    assert float(f1[3]) == -0.2                           # MNEPS ← −comp_strain
    assert float(f1[6]) == 1.0 and float(f1[7]) == 1.0    # NUMFIP, NCS
    assert float(f2[1]) == 80.0                           # SIGP1 ← tens_stress
    assert float(f2[3]) == 0.03                           # MXEPS ← tens_strain
    assert float(f2[0]) == 0.0 and float(f2[2]) == 0.0


def test_all_fields_ten_wide():
    text = _encode({"die.sigma_y": 900.0, "emc.tens_strain": 0.03}).text
    for ln in _data_lines(text):
        if ln in ("die", "emc"):
            continue
        assert len(ln) % 10 == 0 and len(ln) <= 80 and "\t" not in ln, ln


def test_format_field_numbers():
    assert format_field(1) == "         1"
    assert format_field(130000.0) == "  130000.0"
    assert format_field(2.33e-9) == "   2.33e-9"
    assert float(format_field(1.234567891e12)) == pytest.approx(1.234567891e12, rel=1e-4)
    assert format_field(-1.25e-12) == "-1.25e-12".rjust(10)
    assert float(format_field(0.1 + 0.2)) == pytest.approx(0.3)
    for bad in (float("nan"), float("inf"), 1.23456789e-300, 12345678901):
        with pytest.raises(MatfitError) as e:
            format_field(bad)
        assert e.value.code == ErrorCode.CARD_INVALID


def _plain_form(v: float) -> str | None:
    """지수 표기를 더하기 전의 규칙: 유효숫자 7자리부터 줄인 `g` 표기(안 되면 None)."""
    for p in range(7, 0, -1):
        s = f"{v:.{p}g}"
        if "e" in s:
            mant, exp = s.split("e")
            s = f"{mant}e{int(exp)}"
        elif "." not in s and len(s) <= 8:
            s += ".0"
        if len(s) <= 10 and abs(float(s) - v) <= 1e-4 * abs(v):
            return s.rjust(10)
    return None


def test_format_field_covers_the_working_range_without_changing_old_text():
    assert format_field(-1.7516e-4) == "-1.7516e-4" and format_field(-1.23456e-10) == "-12346e-14"
    rng = random.Random(26)
    new = 0
    for _ in range(20_000):
        v = rng.choice((1, -1)) * 10 ** rng.uniform(-12, 12)
        s, old = format_field(v), _plain_form(v)
        assert len(s) == 10 and abs(float(s) - v) <= 1e-4 * abs(v), v
        assert old is None or s == old, v
        new += old is None
    assert 0 < new < 4_000
    for bad in (-1.23456e-100, -1.23456e300):
        with pytest.raises(MatfitError):
            format_field(bad)


def test_mid_range_and_duplicates_rejected():
    for ctx in ({"mid_map": (("die", 1), ("emc", 1))},
                {"mid_map": (("die", 1), ("emc", 1000))},
                {"mid_map": (("die", 1), ("emc", 2), ("lid", 3))}):   # 층 재료 lid의 물성이 없다
        with pytest.raises(MatfitError) as e:
            _encode(**ctx)
        assert e.value.code == ErrorCode.CARD_INVALID
    # 패키지(MID 표)에 없는 재료는 카드에 쓰지 않는다(층을 줄인 뒤 기준값에만 남은 키)
    only_die = _encode(mid_map=(("die", 1),))
    assert only_die.mids == (("die", 1),) and "emc" not in only_die.text
    with pytest.raises(MatfitError) as e:
        _encode(unit_system="kg-m-s")
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_bundle_hash_and_mids():
    b = _encode()
    from ap_pkg_matfit.domain.hashing import sha256_bytes
    assert b.sha256 == sha256_bytes(b.text.encode("utf-8"))
    assert b.mids == (("die", 1), ("emc", 2)) and b.encoder_version == "lsdyna-mat024-erosion/1"


def test_decode_roundtrip():
    extra = {"die.sigma_y": 900.0, "die.etan": 500.0, "emc.tens_stress": 80.0, "emc.tens_strain": 0.03,
             "emc.comp_pressure": 300.0, "emc.comp_strain": 0.2}
    b = _encode(extra)
    cards = decode_cards(b.text)
    assert [(c.mid, c.title, c.keyword) for c in cards] == [
        (1, "die", "*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE"), (2, "emc", "*MAT_ELASTIC_TITLE"),
        (2, "", "*MAT_ADD_EROSION")]
    params = decoded_to_parameters(cards, {1: "die", 2: "emc"})
    assert params.as_dict() == pytest.approx({**BASE, **extra})
    again = ENC.encode(PlasticErosion().resolve(params), card_ctx())
    assert again.text == b.text
