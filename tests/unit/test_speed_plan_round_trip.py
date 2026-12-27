"""시험이 둘인 계획에서 속도 고르기를 여러 번 오가도 처음 계획으로 돌아오는가(계약 stage30-tape-shear §7): 정적 단계를 나눠 받든 따로 받든,
어느 시험부터 바꾸고 되돌리든 단계의 자리·변수·케이스·시도 횟수가 그대로다. 시험 종류와 케이스는 `test_speed_plan_two_tests`의 것이다."""
from __future__ import annotations

import random
from dataclasses import replace

import pytest

from ap_pkg_matfit.application import plan_builder as PB
from ap_pkg_matfit.application import speed_plan as SP
from tests.fixtures.tape_impact import tape_impact_registered
from tests.fixtures.tape_shear import tape_shear_registered
from tests.unit.test_speed_plan_two_tests import MODE1, MODE2, NORMAL, RATES1, RATES2, SHEAR, STATIC, new_row, project, row

N, S = ("n2", "n3"), ("s2", "s3")
DCB, ENF = row("d", STATIC, ("dcb",), MODE1, lock_output="v"), row("e", STATIC, ("enf",), MODE2, lock_output="w")
BOTH = row("st", STATIC, ("dcb", "enf"), (*MODE1, *MODE2), lock_output="v")


def fast(normal: str, shear: str):  # noqa: ANN201
    return row("n", NORMAL, N, RATES1, lock_from=normal), row("s", SHEAR, S, RATES2, lock_from=shear)


PLANS = {
    "separate": (DCB, ENF, *fast("d.v", "e.w")),
    "separate, ENF first": (ENF, DCB, *fast("d.v", "e.w")),
    "separate, each before its own": (DCB, fast("d.v", "e.w")[0], ENF, fast("d.v", "e.w")[1]),
    "separate, own counts": (replace(DCB, max_evaluations=33), replace(ENF, max_evaluations=44, parallel=True), *fast("d.v", "e.w")),
    "separate, side by side": (DCB, replace(ENF, parallel=True), fast("d.v", "")[0], replace(fast("", "e.w")[1], parallel=True)),
    "shared": (BOTH, *fast("st.v", "st.v")),
    "shared, own count": (replace(BOTH, max_evaluations=77), *fast("st.v", "st.v")),
    "shared, count of two values": (replace(BOTH, max_evaluations=PB.suggested_evaluations(2)), *fast("st.v", "st.v")),
    "shared, fewer values": (row("st", STATIC, ("enf", "dcb"), (*MODE2, MODE1[0]), lock_output="v"), *fast("st.v", "st.v")),
    "shared, side by side": (BOTH, fast("st.v", "")[0], replace(fast("", "st.v")[1], parallel=True)),
    "one speed": (row("n", NORMAL, ("n3",), MODE1), row("s", SHEAR, ("s3",), MODE2)),
    "slow bases": (row("a", NORMAL, ("n2",), MODE1, lock_output="v"), row("n", NORMAL, ("n3",), RATES1, lock_from="a.v"),
                   row("b", SHEAR, ("s2",), MODE2, lock_output="v"), row("s", SHEAR, ("s3",), RATES2[1:], lock_from="b.v")),
}


@pytest.fixture(autouse=True)
def registered():  # noqa: ANN201
    with tape_impact_registered(), tape_shear_registered():
        yield


@pytest.mark.parametrize("name", PLANS)
def test_the_first_plan_comes_back_whatever_the_order(name):
    start = PLANS[name]
    m = project(*(() if name == "slow bases" else ("dcb", "enf")))
    first = {test: SP.current_choice(start, m, test) for test in (NORMAL, SHEAR)}
    assert all(first.values())
    rng = random.Random(name)
    for _walk in range(12):
        rows, held = start, ()
        for _step in range(10):
            test = rng.choice((NORMAL, SHEAR))
            rows, held = turn(rows, held, m, test, rng.choice([c for c in SP.speed_choices(m, test) if c.enabled]))
        for test in rng.sample((NORMAL, SHEAR), 2):
            rows, held = turn(rows, held, m, test, first[test])
        if name == "one speed":                              # 처음 계획에 없던 정적 단계는 다시 빠진다
            assert plain(rows) == plain(start)
        else:
            assert plain(rows) == plain(start) and not held
        assert not [r for r in rows if SP._AFTER in r.raw]  # noqa: SLF001 - 저장하는 계획에 자리 표시가 남지 않는다


def turn(rows, held, m, test, choice):  # noqa: ANN001, ANN201
    """화면처럼 지금 고른 것과 다를 때만 바꾼다. 다른 시험의 단계와 고른 것은 그대로여야 한다."""
    if choice == SP.current_choice(rows, m, test):
        return rows, held
    other = SHEAR if test == NORMAL else NORMAL
    out, held, note = SP.choose_speed(rows, choice, m, test, fresh(rows, held), held)
    assert SP.current_choice(out, m, test) == choice and SP.current_choice(out, m, other) == SP.current_choice(rows, m, other)
    assert not PB.StageModel({}, list(out)).issues() and note
    keys = [k for r in out for k in r.material_keys]
    assert len(keys) == len(set(keys))                       # 같은 값을 두 단계가 찾지 않는다
    assert len({r.stage_id for r in out}) == len(out)
    return out, held


def fresh(rows, held):  # noqa: ANN001, ANN201
    """화면과 같이 표와 빼 둔 단계가 쓰지 않는 ID를 준다."""
    def make(test: str, cases, role: str):  # noqa: ANN001, ANN202
        r = new_row(test, cases, role)
        keys = r.material_keys if test != SHEAR or role == "static" else RATES2
        return replace(r, stage_id=PB.StageModel({}, list(rows)).new_id(h.stage_id for h in held), material_keys=keys)
    return make


def plain(rows):  # noqa: ANN001, ANN201
    return [(r.stage_id, r.test, r.cases, r.material_keys, r.max_evaluations, r.lock_from, r.lock_output, r.parallel) for r in rows]


def test_a_value_the_user_dropped_from_the_shared_stage_stays_out():
    """줄인 정적 단계를 사람이 고쳤으면 되돌릴 때 그 시험의 값은 사람이 고친 대로 둔다."""
    m = project("dcb", "enf")
    one = next(c for c in SP.speed_choices(m, NORMAL) if c.group is not None)
    rows, held = turn(PLANS["shared"], (), m, NORMAL, one)
    rows = tuple(replace(r, material_keys=MODE2[:1]) if r.stage_id == "st" else r for r in rows)
    rows, _held = turn(rows, held, m, NORMAL, SP.speed_choices(m, NORMAL)[-1])
    assert rows[0].material_keys == (*MODE1, MODE2[0])
