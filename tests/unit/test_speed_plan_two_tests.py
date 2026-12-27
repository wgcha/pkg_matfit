"""한 계획에 노멀과 전단이 함께 있을 때의 속도 고르기(계약 stage30-tape-shear §7의 표): 바탕이 되는 정적 시편, 정적 단계 나눠 받기, 시험이
하나일 때와 둘일 때."""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from ap_pkg_matfit.application import plan_builder as PB
from ap_pkg_matfit.application import speed_plan as SP
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TAPE_SHEAR, TAPE_STATIC
from tests.fixtures.tape_impact import tape_impact_registered
from tests.fixtures.tape_shear import tape_shear_registered

NORMAL, SHEAR, STATIC = TAPE_IMPACT.test_id, TAPE_SHEAR.test_id, TAPE_STATIC.test_id
MODE1, MODE2 = ("tape.coh_t0", "tape.coh_g1c"), ("tape.coh_s0", "tape.coh_g2c")
RATES1, RATES2 = ("tape.coh_t1", "tape.coh_g1c_inf"), ("tape.coh_s1", "tape.coh_g2c_inf")
KEYS = {(NORMAL, "static"): MODE1, (NORMAL, "dynamic"): RATES1, (SHEAR, "static"): MODE2, (SHEAR, "dynamic"): RATES2}


@pytest.fixture(autouse=True)
def registered():  # noqa: ANN201
    with tape_impact_registered(), tape_shear_registered():
        yield


def project(*static: str):  # noqa: ANN201
    """노멀 n2·n3, 전단 s2·s3과 데이터가 있는 정적 케이스(`dcb`·`enf`, 시편 이름도 같다)."""
    def case(cid: str, test: str, speed: float) -> CaseSpec:
        return CaseSpec(cid, cid, test, "jig", "front", f"ds_{cid}", "fit", (("velocity", speed),))
    cases = [case("n2", NORMAL, 2000.0), case("n3", NORMAL, 3000.0), case("s2", SHEAR, 2000.0), case("s3", SHEAR, 3000.0),
             *(case(c, STATIC, 0.1) for c in static)]
    packages = {c.case_id: SimpleNamespace(package_id=c.case_id, tape=SimpleNamespace(kind=c.case_id) if c.test_id == STATIC else None)
                for c in cases}
    return SimpleNamespace(cases=tuple(cases), package=packages.get,
                           specimens=tuple(SimpleNamespace(specimen_id=c, package_id=c) for c in packages))


def row(stage_id: str, test: str, cases, keys, **more):  # noqa: ANN001, ANN003, ANN201
    objective, gate = PB.stage_defaults(test)
    return replace(PB.StageRow(stage_id, test, tuple(cases), tuple(keys), PB.suggested_evaluations(len(keys)), PB.ADAPTIVE_OPTIMIZER,
                               objective, gate_profile=gate), **more)


def new_row(test: str, cases, role: str):  # noqa: ANN001, ANN201
    """화면과 같이 정적 단계는 케이스의 시편이 정하는 값만 고른다."""
    keys = KEYS.get((test, role)) or (*(MODE1 if "dcb" in cases else ()), *(MODE2 if "enf" in cases else ()))
    return row(f"new_{test}_{role}", test, cases, keys)


def choose(rows, m, test: str, key: str, removed=()):  # noqa: ANN001, ANN201
    choice = next(c for c in SP.speed_choices(m, test) if c.key == key or c.text.endswith(f"· {key}"))
    assert choice.enabled
    out, held, note = SP.choose_speed(rows, choice, m, test, new_row, removed)
    assert SP.current_choice(out, m, test) == choice and not [text for _i, text in PB.StageModel({}, list(out)).issues()]
    return out, held, note


def found(rows) -> dict[str, tuple]:  # noqa: ANN001
    return {r.stage_id: (r.cases, r.material_keys, r.lock_from) for r in rows}


@pytest.mark.parametrize("static, normal, shear", [((), False, False), (("dcb",), True, False), (("enf",), False, True),
                                                   (("dcb", "enf"), True, True)])
def test_only_a_coupon_of_the_same_direction_is_a_base(static, normal, shear):
    m = project(*static)
    one = SimpleNamespace(**{**vars(m), "cases": tuple(c for c in m.cases if c.case_id not in ("n3", "s3"))})      # 속도가 하나뿐이다
    for test, want in ((NORMAL, normal), (SHEAR, shear)):
        assert SP.speed_choices(one, test)[-1].enabled == want
        rows, _held, _note = choose((row("fast", test, ("n3",) if test == NORMAL else ("s3",), KEYS[test, "static"]),), m, test, SP.RATES)
        assert (rows[0].test == STATIC) == want and rows[1].lock_from.startswith(rows[0].stage_id)


def test_a_shared_static_stage_loses_only_the_values_of_the_chosen_test():
    m = project("dcb", "enf")
    shared = row("static", STATIC, ("dcb", "enf"), (*MODE1, *MODE2), lock_output="v")
    both = (shared, row("n", NORMAL, ("n2", "n3"), RATES1, lock_from="static.v"), row("s", SHEAR, ("s2", "s3"), RATES2, lock_from="static.v"))
    one, held, note = choose(both, m, SHEAR, "2 m/s")
    assert found(one) == {"static": (("dcb",), MODE1, ""), "n": found(both)["n"], "s": (("s2",), MODE2, "")}
    assert one[0].max_evaluations == PB.suggested_evaluations(2) and "정적 단계: static에서 전단 강도와 파괴 에너지 II만 뺐습니다" in note
    again, _held, _note = choose(one, m, SHEAR, SP.RATES, held)                     # 되돌리면 정적 단계 하나를 다시 나눠 받는다
    assert found(again) == found(both) and again[0].max_evaluations == PB.suggested_evaluations(4)
    first, held, _note = choose(both, m, NORMAL, "3 m/s")
    assert found(first) == {"static": (("enf",), MODE2, ""), "n": (("n3",), MODE1, ""), "s": found(both)["s"]}


def test_two_one_speed_cards_and_one_of_them_with_a_static_base():
    """둘 다 한 속도면 정적 단계가 빠지고, 한쪽만 되돌리면 그쪽 값만 찾는 정적 단계가 온다."""
    m = project("dcb", "enf")
    cards = (row("n", NORMAL, ("n3",), MODE1), row("s", SHEAR, ("s3",), MODE2))
    rows, _held, _note = choose(cards, m, SHEAR, SP.RATES)
    assert [(r.test, r.cases, r.material_keys) for r in rows] == [
        (NORMAL, ("n3",), MODE1), (STATIC, ("enf",), MODE2), (SHEAR, ("s2", "s3"), RATES2)]
    assert SP.current_choice(rows, m, NORMAL).text == "한 속도 카드 · 3 m/s"
    back, held, _note = choose(rows, m, SHEAR, "3 m/s")
    assert found(back) == found(cards) and [r.test for r in held] == [STATIC]


def test_without_static_data_each_test_has_its_own_slow_base():
    m = project()
    rows, held, _note = choose((row("n", NORMAL, ("n3",), MODE1), row("s", SHEAR, ("s3",), MODE2)), m, NORMAL, SP.RATES)
    rows, held, _note = choose(rows, m, SHEAR, SP.RATES, held)
    assert [(r.test, r.cases) for r in rows] == [(NORMAL, ("n2",)), (NORMAL, ("n3",)), (SHEAR, ("s2",)), (SHEAR, ("s3",))]
    rows, held, _note = choose(rows, m, NORMAL, "3 m/s", held)
    assert [r.test for r in rows] == [NORMAL, SHEAR, SHEAR] and [r.cases for r in held] == [("n2",)]
    rows, held, _note = choose(rows, m, SHEAR, "2 m/s", held)                       # 전단을 고쳐도 노멀이 빼 둔 단계는 남는다
    assert ("n2",) in [r.cases for r in held] and [r.cases for r in rows] == [("n3",), ("s2",)]
