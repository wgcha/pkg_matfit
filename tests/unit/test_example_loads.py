"""예제 하중·예제 시험 데이터의 표와 재료 값(`application/example_loads.py`). 프로젝트로 하는 시험은
tests/integration/test_example_loads.py. 치수·재료 값은 모두 예시 값이다."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from ap_pkg_matfit.application import example_loads as ex
from ap_pkg_matfit.domain.compression_spec import CompressionSpecimen
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec, compression_package, tape_package
from ap_pkg_matfit.domain.material_cards import MaterialCardLink
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.tape_coupon import new_coupon
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS

KINDS = TEST_KINDS.all(include_legacy=False)
PKG = PackageSpec("pkg_a", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.6, "emc")))
# 재료 표가 빈 프로젝트에서 시험마다 정답을 옮길 재료의 시작값
START = {"pkg": {**ex._MOLD, "dynamic_e": 2.4e4}, "dcb": ex._TAPE, "enf": ex._TAPE, "dupont": ex._TAPE,      # noqa: SLF001
         "dupont_shear": ex._TAPE, "cylinder": ex._CYLINDER}                                                 # noqa: SLF001


def manifest(baseline=(), cards=()):
    return SimpleNamespace(baseline=ParameterSet.of(dict(baseline)), material_cards=tuple(cards))


# ---------------------------------------------------------------- 시험마다의 예제

def test_every_test_has_an_example():
    """새 시험 종류를 더하면 `EXAMPLES`도 채운다."""
    assert set(ex.EXAMPLES) == {k.test_id for k in KINDS}


def test_example_case_names_do_not_clash():
    names = [load.tag for e in ex.EXAMPLES.values() for load in e.loads]
    assert len(names) == len(set(names)) and all(len(n) <= 12 for n in names)


@pytest.mark.parametrize("kind", KINDS, ids=lambda k: k.test_id)
def test_the_example_loads_only_change_loads_the_test_has(kind):
    e = ex.EXAMPLES[kind.test_id]
    assert {k for load in e.loads for k, _v in load.load} <= set(dict(kind.load_defaults))
    assert any(load.role == "fit" for load in e.loads)
    assert (e.reach_mm > 0 or e.reach_ratio > 0) == (kind.x_axis == "displacement")


@pytest.mark.parametrize("kind", KINDS, ids=lambda k: k.test_id)
def test_the_answer_is_within_the_automatic_search_range(kind):
    """시작값에서 충분히 떨어져 있고, 시작값 기준 탐색 범위(0.5 ~ 2배) 안이다."""
    assert kind.first_specimens
    for name in kind.first_specimens:
        start = START[name]
        moved = {k: v / start[k] for k, v in ex.EXAMPLES[kind.test_id].answer(start).items() if k in start}
        assert moved and all(0.6 <= r <= 1.6 and abs(r - 1) >= 0.1 for k, r in moved.items()), moved


def test_the_repeats_average_to_the_answer_curve():
    assert len(ex.SCATTER) >= 3 and np.mean(ex.SCATTER) == pytest.approx(1.0)


# ---------------------------------------------------------------- 재료 표의 빈칸

def test_blank_materials_get_start_values():
    got = ex.missing_values(manifest(), PKG)
    assert {k.partition(".")[0] for k in got} == {"die", "emc"}
    assert got["emc.static_e"] == 2.0e4 and got["die.static_e"] == 1.3e5


def test_a_material_with_its_values_is_left_alone():
    base = {"die.rho": 2.3e-9, "die.nu": 0.27, "die.static_e": 1.5e5}
    got = ex.missing_values(manifest(base), PKG)
    assert not any(k.startswith("die.") for k in got) and "emc.static_e" in got


def test_a_partly_filled_material_gets_only_what_it_needs():
    """값을 일부 적은 재료에는 파손 변형률처럼 없어도 되는 값을 지어 넣지 않는다."""
    got = ex.missing_values(manifest({"emc.static_e": 1.5e4}), PKG)
    assert {k for k in got if k.startswith("emc.")} == {"emc.rho", "emc.nu"}


FULL = {f"{m}.{k}": v for m, p in (("die", ex._DIE), ("emc", ex._MOLD)) for k, v in p.items() if k != "tens_strain"}      # noqa: SLF001


def test_tests_judged_by_failure_need_a_failure_value_in_the_answer_material():
    """기본 합격 기준이 파단을 견주는 시험(굽힘·CHIT): 값이 다 있어도 파손 값이 없으면 합격 판정을 할 수 없다. 두꺼운 재료 하나만 채운다."""
    assert ex.missing_values(manifest(FULL), PKG) == {}
    assert ex.missing_values(manifest(FULL), PKG, breaks=True) == {"emc.tens_strain": 0.03}
    assert ex.missing_values(manifest({**FULL, "emc.tens_stress": 90.0}), PKG, breaks=True) == {}
    card = MaterialCardLink("emc", "card_1", "0" * 64, "value", "auto")
    assert "emc.tens_strain" not in ex.missing_values(manifest(FULL, (card,)), PKG, breaks=True)


def test_a_material_with_a_card_is_left_alone():
    card = MaterialCardLink("emc", "card_1", "0" * 64, "value", "elastic")
    assert not any(k.startswith("emc.") for k in ex.missing_values(manifest(cards=(card,)), PKG))


def test_a_missing_shear_value_follows_the_opening_value_of_the_tape():
    """연한 테이프의 전단 파괴 에너지만 비었으면 적혀 있는 인장 값에 맞춘다."""
    pkg = tape_package("enf", new_coupon("enf"))
    tape = pkg.tape.tape_material
    base = {f"{tape}.{k}": v for k, v in {"rho": 1e-9, "nu": 0.49, "static_e": 0.5, "coh_t0": 0.5, "coh_s0": 0.6,
                                          "coh_g1c": 1.2}.items()}
    got = ex.missing_values(manifest(base), pkg)
    assert {k: v for k, v in got.items() if k.startswith(f"{tape}.")} == {f"{tape}.coh_g2c": pytest.approx(4.0)}


def test_the_compression_specimen_gets_plastic_values():
    pkg = compression_package("cyl", CompressionSpecimen())
    assert {k.partition(".")[2] for k in ex.missing_values(manifest(), pkg)} >= {"static_e", "sigma_y", "etan"}


# ---------------------------------------------------------------- 정답

def test_only_the_thickest_layer_is_moved():
    start = {f"{m}.{k}": v for m, p in (("die", ex._DIE), ("emc", ex._MOLD)) for k, v in p.items()}          # noqa: SLF001
    got = ex._answer_values(manifest(start), PKG, ex.EXAMPLES["bending.3point@1"].answer, start)              # noqa: SLF001
    assert got == {"emc.static_e": pytest.approx(2.3e4)}


INFO = ex.ExampleInfo((("emc.static_e", 23000.0),), (("emc.static_e", 20000.0),), (("emc.dynamic_e", 25000.0),))
RATED = ex.ExampleInfo((("tape.coh_t0", 3.0), ("tape.coh_t1", 0.15)), (("tape.coh_t0", 2.5),))


def test_the_answer_is_read_back_from_the_dataset_file():
    meta = {"import": {"example": {"answer": [["emc.static_e", 23000.0]], "start": [["emc.static_e", 20000.0]],
                                   "unseen": [["emc.dynamic_e", 25000.0]]}}}
    assert ex.ExampleInfo.of(meta) == INFO
    assert INFO.values == {"emc.static_e": 23000.0, "emc.dynamic_e": 25000.0}


@pytest.mark.parametrize("meta", [{}, {"import": None}, {"import": {"trim": {}}}, {"import": {"example": "?"}}])
def test_other_datasets_are_not_examples(meta):
    assert ex.ExampleInfo.of(meta) is None


def test_answer_text():
    assert ex.answer_text(INFO, "bending.3point@1") == "찾아야 할 값: emc.static_e 23000(시작값 20000)"
    assert ex.answer_guide(INFO, "bending.3point@1") == (
        "찾아야 할 값: emc.static_e 23000(시작값 20000). 시험용 가상 솔버(mock_test)로 이 변수만 찾으면 이 값에 가깝게 나와야 합니다. "
        "실제 솔버로도 돌릴 수 있지만 찾은 값은 다를 수 있습니다.")
    assert "emc.static_e를 찾으세요" not in ex.answer_guide(INFO, "bending.3point@1")


def test_the_guide_of_an_impact_test_names_the_value_to_use_without_a_static_stage():
    """앞 정적 단계가 없으면 빠른 시험의 탄성계수는 찾을 수 없는 변수라, 대신 찾을 변수를 알려 준다."""
    text = ex.answer_guide(ex.ExampleInfo((("emc.dynamic_e", 24000.0),)), "impact.chit@1")
    assert "정적 단계의 확정값을 받는 단계에서 이 변수만 찾으면" in text
    assert "앞 단계가 없으면 emc.dynamic_e 대신 emc.static_e를 찾으세요." in text


def test_filled_text_names_the_cells_of_a_material_that_got_only_a_few():
    assert ex.filled_text([("die.rho", 1.0), ("die.nu", 0.3), ("die.static_e", 1.0), ("emc.tens_strain", 0.03)]) == (
        "die, emc.tens_strain")


def test_rate_values_are_counted_in_the_short_text_and_listed_in_the_long_one():
    assert ex.answer_text(RATED, "tape.impact@1") == "찾아야 할 값: tape.coh_t0 3(시작값 2.5), 속도 항 tape.coh_t1 0.15"
    assert ex.answer_guide(RATED, "tape.impact@1") == (
        "찾아야 할 값: tape.coh_t0 3(시작값 2.5), 속도 항 1개. 시험용 가상 솔버에서 한 속도 카드로 맞추면 속도 항만큼 커진 값이 나옵니다. "
        "실제 솔버로도 돌릴 수 있지만 찾은 값은 다를 수 있습니다.")


def test_a_curve_that_shows_no_value_says_so():
    none = ex.ExampleInfo(unseen=(("tape.coh_s0", 0.7),))
    assert ex.answer_guide(none, "tape.static@1") == (
        "지금 재료 값으로는 이 시험의 곡선에 나타나는 재료 값이 없습니다 — 다른 조건으로 맞춘 값을 견주는 데 쓰세요.")


@pytest.mark.parametrize(("value", "text"), [(23000.0, "23000"), (0.1500001, "0.15"), (5.0e4, "50000"), (2.4e-9, "2.4e-09")])
def test_numbers_are_short(value, text):
    assert ex.number(value) == text
