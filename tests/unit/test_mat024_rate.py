"""속도 항 `cs_c`·`cs_p`(Cowper–Symonds, `*MAT_024` 둘째 카드 C·P, 계약 stage29-compression §17): 파라미터 표, 짝 규칙·범위,
어느 재료·속도 구분에서 필드가 실리는가, 카드 인코딩(값이 없으면 지금 카드와 같은 글자), 경화식 카드(LCSS 곡선)와 함께, 판독 왕복
(발행 카드 → 라이브러리 값), 재료카드 가져오기(단계 18)는 C·P가 있는 카드를 지금처럼 원본 카드로 둔다.

값은 교과서 수준(알루미늄 합금 C 6500 /s·p 4, Jones, *Structural Impact*)."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hardening import RATE_KEYS, RATE_PAIR_MSG, rate_factor
from ap_pkg_matfit.domain.materials import PARAM_UNITS, ParameterSet
from ap_pkg_matfit.infrastructure.solvers.lsdyna.card_reader import LsDynaMaterialCardReader
from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import (
    KW_024, LCSS_BASE, Mat024ErosionEncoder, decode_cards, decoded_to_parameters,
)
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.lsdyna_cases import BASE, card_ctx

ENC = Mat024ErosionEncoder()
MODEL = PlasticErosion()
SPECS = {s.name: s for s in MODEL.parameters()}
PLASTIC = {"emc.sigma_y": 250.0, "emc.etan": 700.0}
SWIFT = {"emc.swift_k": 500.0, "emc.swift_e0": 0.01, "emc.swift_n": 0.2}
RATE = {"emc.cs_c": 6500.0, "emc.cs_p": 4.0}


def _fields(values: dict, modes=(), rate: str = "dynamic") -> dict[str, float]:  # noqa: ANN001
    state = MODEL.resolve(ParameterSet.of({**BASE, **values}), modes, rate)
    return dict(next(m for m in state.materials if m.material == "emc").fields)


def _text(values: dict, rate: str = "dynamic") -> str:
    return ENC.encode(MODEL.resolve(ParameterSet.of({**BASE, **values}), (), rate), card_ctx()).text


def _second_card(text: str) -> list[str]:
    """emc `*MAT_024`의 둘째 카드(C P LCSS LCSR VP) 칸 글자."""
    lines = text.splitlines()
    i = next(i for i, ln in enumerate(lines) if ln == KW_024 and lines[i + 1] == "emc")
    data = [ln for ln in lines[i + 2:] if not ln.startswith("$")]
    return [data[1][j:j + 10].strip() for j in range(0, 50, 10)]


def _issues(values: dict, modes=()) -> dict[str, str]:  # noqa: ANN001
    with pytest.raises(MatfitError) as e:
        MODEL.resolve(ParameterSet.of({**BASE, **values}), modes)
    assert e.value.code is ErrorCode.INVALID_INPUT
    return {i.path: i.message for i in e.value.issues}


# ---------------------------------------------------------------- 파라미터 표·배율

def test_rate_keys_are_optional_dynamic_and_near_the_end():
    assert tuple(SPECS)[-4:-2] == RATE_KEYS == ("cs_c", "cs_p")
    c, p = SPECS["cs_c"], SPECS["cs_p"]
    assert (c.unit, c.lower, c.upper, c.default, c.role, c.optional) == ("1/s", 1e-2, 1e8, None, "dynamic", True)
    assert (p.unit, p.lower, p.upper, p.default, p.role, p.optional) == ("-", 0.5, 20.0, None, "dynamic", True)
    assert (c.bound_rule, c.scale_kind, c.initial_from) == (p.bound_rule, p.scale_kind, p.initial_from) == ("ratio", "", "")
    assert (PARAM_UNITS["cs_c"], PARAM_UNITS["cs_p"]) == ("1/s", "-")


def test_rate_factor():
    assert rate_factor(500.0, 0.0, 0.0) == rate_factor(0.0, 6500.0, 4.0) == rate_factor(-1.0, 6500.0, 4.0) == 1.0
    assert rate_factor(6500.0, 6500.0, 4.0) == 2.0                       # ε̇ = C면 β = 2
    assert rate_factor(500.0, 6500.0, 4.0) == pytest.approx(1.0 + (500.0 / 6500.0) ** 0.25)
    assert rate_factor(500.0, 6500.0, 4.0) == pytest.approx(1.527, abs=1e-3)


# ---------------------------------------------------------------- 짝 규칙·범위

@pytest.mark.parametrize("given", ["cs_c", "cs_p"])
def test_one_of_the_pair_is_an_error_on_that_key(given):
    got = _issues({**PLASTIC, f"emc.{given}": RATE[f"emc.{given}"]})
    assert got == {f"emc.{given}": RATE_PAIR_MSG}
    assert "cs_c" in RATE_PAIR_MSG and "cs_p" in RATE_PAIR_MSG and "함께" in RATE_PAIR_MSG


@pytest.mark.parametrize("key, value", [("cs_c", 0.0), ("cs_c", 1e9), ("cs_p", 0.3), ("cs_p", 25.0)])
def test_out_of_model_range(key, value):
    got = _issues({**PLASTIC, **RATE, f"emc.{key}": value})
    assert set(got) == {f"emc.{key}"} and got[f"emc.{key}"].startswith("범위 밖")


# ---------------------------------------------------------------- 필드: 충격으로 푼 *MAT_024 재료에만

def test_fields_only_for_dynamic_plastic_cards():
    with_rate = _fields({**PLASTIC, **RATE})
    assert (with_rate["c"], with_rate["p"]) == (6500.0, 4.0)
    plain = _fields(PLASTIC)
    assert "c" not in plain and "p" not in plain
    assert {k: v for k, v in with_rate.items() if k not in ("c", "p")} == plain
    assert _fields({**PLASTIC, **RATE}, rate="static") == _fields(PLASTIC, rate="static")      # 준정적 단계
    swift = _fields({**SWIFT, **RATE})                                                       # 경화식 재료
    assert (swift["c"], swift["p"]) == (6500.0, 4.0)


@pytest.mark.parametrize("modes, values", [
    ((("emc", "elastic"),), {**PLASTIC, **RATE}),                 # 탄성 모드: *MAT_001
    ((), RATE),                                                   # 항복 값이 없는 auto 재료: *MAT_001
])
def test_rate_keys_are_ignored_where_the_card_has_no_rate_fields(modes, values):
    got = _fields(values, modes)
    assert "c" not in got and "p" not in got and "sigy" not in got


def test_cohesive_and_raw_card_materials_ignore_rate_keys():
    coh = {"emc.coh_t0": 5.0, "emc.coh_s0": 5.0, "emc.coh_g1c": 0.5, "emc.coh_g2c": 1.0}
    got = _fields({**coh, **RATE}, (("emc", "cohesive"),))
    assert "c" not in got and "p" not in got and got == _fields(coh, (("emc", "cohesive"),))
    state = MODEL.resolve(ParameterSet.of({**BASE, **RATE, "emc.cs_p": 99.0}), (("emc", "card"),))   # 검사도 안 한다
    assert [m.material for m in state.materials] == ["die"]


# ---------------------------------------------------------------- 카드: 값이 없으면 지금 글자 그대로

def test_bilinear_card_writes_c_and_p():
    assert _second_card(_text({**PLASTIC, **RATE})) == ["6500.0", "4.0", "0", "0", "0.0"]
    assert _second_card(_text(PLASTIC)) == ["0.0", "0.0", "0", "0", "0.0"]


def test_without_rate_values_the_card_is_unchanged():
    plain = _text(PLASTIC)
    assert _text({**PLASTIC, **RATE}, rate="static") == plain           # 준정적으로 풀면 C·P가 없다
    with_rate = _text({**PLASTIC, **RATE})
    diff = [(a, b) for a, b in zip(plain.splitlines(), with_rate.splitlines()) if a != b]
    assert len(plain.splitlines()) == len(with_rate.splitlines()) and len(diff) == 1     # 둘째 카드 한 줄만 다르다
    assert diff[0][0] == "       0.0       0.0         0         0       0.0"


def test_hardening_curve_card_carries_c_and_p_and_keeps_the_curve():
    plain, with_rate = _text(SWIFT), _text({**SWIFT, **RATE})
    lcid = str(LCSS_BASE + 2)
    assert _second_card(with_rate) == ["6500.0", "4.0", lcid, "0", "0.0"]
    assert _second_card(plain) == ["0.0", "0.0", lcid, "0", "0.0"]
    diff = [i for i, (a, b) in enumerate(zip(plain.splitlines(), with_rate.splitlines())) if a != b]
    assert len(diff) == 1 and "*DEFINE_CURVE" in with_rate                # 곡선(LCSS)은 그대로, C·P가 곡선 전체에 걸린다


# ---------------------------------------------------------------- 판독 왕복

@pytest.mark.parametrize("values", [PLASTIC, SWIFT])
def test_published_card_reads_back_the_rate_keys(values):
    params = {**BASE, **values, **RATE}
    got = decoded_to_parameters(decode_cards(_text({**values, **RATE})), {1: "die", 2: "emc"}).as_dict()
    assert {k: got[k] for k in RATE} == RATE
    assert MODEL.resolve(ParameterSet.of(got)).materials == MODEL.resolve(ParameterSet.of(params)).materials
    plain = decoded_to_parameters(decode_cards(_text(values)), {1: "die", 2: "emc"}).as_dict()
    assert not any(k.endswith(RATE_KEYS) for k in plain)                 # 0이면 넣지 않는다(예전 카드 판독 그대로)


def test_a_card_with_only_one_of_c_and_p_is_invalid():
    text = _text({**PLASTIC, **RATE}).replace("    6500.0       4.0", "    6500.0       0.0")
    with pytest.raises(MatfitError) as e:
        decoded_to_parameters(decode_cards(text), {1: "die", 2: "emc"})
    assert e.value.code is ErrorCode.CARD_INVALID and "C·P 중 하나만" in e.value.message


def test_card_import_still_keeps_a_rate_card_as_raw():
    """재료카드 가져오기(단계 18 판독기)는 바꾸지 않는다(§17): C·P가 0이 아닌 카드는 지금처럼 원본 카드다."""
    reader = LsDynaMaterialCardReader()
    rated = {c.source_mid: c for c in reader.split(_text({**PLASTIC, **RATE}).encode("utf-8"), "rate.k")}
    plain = {c.source_mid: c for c in reader.split(_text(PLASTIC).encode("utf-8"), "plain.k")}
    assert (rated[2].status, plain[2].status) == ("raw", "value")
