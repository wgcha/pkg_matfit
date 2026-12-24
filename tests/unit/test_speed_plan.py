"""속도 고르기(계약 stage28-tape-impact §9.1, `application/speed_plan.py`): 묶음, 고를 수 있는 것과 처음 값, 단계 바꾸기와 되돌리기."""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from ap_pkg_matfit.application import plan_builder as PB
from ap_pkg_matfit.application import speed_plan as SP
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TAPE_STATIC, TEST_KINDS, THREE_POINT

FAST, STATIC = TAPE_IMPACT.test_id, TAPE_STATIC.test_id
PARAMS = {STATIC: {"static": ("coh_t0", "coh_g1c", "coh_s0", "coh_g2c")},
          FAST: {"static": ("coh_t0", "coh_g1c"), "dynamic": ("coh_t1", "coh_g1c_inf")}}


def _case(cid, speed=0.0, test=FAST, data=True, role="fit"):
    return CaseSpec(cid, "s", test, "jig", "front", f"ds_{cid}" if data else None, role, (("velocity", speed),))


def _project(*cases):
    return SimpleNamespace(cases=tuple(cases))


def _new_row(test, cases, role):
    keys = tuple(f"tape.{p}" for p in PARAMS[test][role])
    objective, gate = PB.stage_defaults(test)
    return PB.StageRow(f"new_{role}", test, cases, keys, PB.suggested_evaluations(len(keys)), PB.ADAPTIVE_OPTIMIZER, objective,
                       gate_profile=gate)


def _pick(rows, project, key, removed=(), test=FAST, new_row=_new_row):
    choice = next(c for c in SP.speed_choices(project, test) if c.key == key or c.text.endswith(f"· {key}"))
    assert choice.enabled
    out, held, note = SP.choose_speed(rows, choice, project, test, new_row, removed)
    assert SP.current_choice(out, project, test) == choice and not [m for _i, m in PB.StageModel({}, list(out)).issues()]
    return out, held, note


SPEEDS = [_case("f1", 1000.0), _case("f2", 2000.0), _case("f3", 3000.0)]
DCB = _case("dcb", 100.0, STATIC)


@pytest.mark.parametrize("count,static,want", [(1, False, False), (1, True, True), (2, False, True), (2, True, True),
                                               (3, False, True), (3, True, True)])
def test_what_can_be_chosen_and_the_first_choice(count, static, want):
    project = _project(*SPEEDS[:count], *([DCB] if static else []))
    *single, rates = SP.speed_choices(project, FAST)
    assert [c.text for c in single] == [f"한 속도 카드 · {v} m/s" for v in (1, 2, 3)[:count]] and all(c.enabled for c in single)
    assert rates.text == "속도 항까지 · " + ", ".join("123"[:count]) + " m/s"
    assert (rates.enabled, rates.reason) == (want, "" if want else SP.NEED_SPEEDS)
    first = SP.default_speed(SP.speed_groups(project.cases, FAST))
    assert first.case_ids == (f"f{count}",) == PB.fit_cases(project, FAST)                          # 처음 값은 언제나 가장 빠른 한 속도
    assert PB.fit_cases(project, FAST, lock_from="base.out") == ("f1", "f2", "f3")[:count]


@pytest.mark.parametrize("slow,fast,count", [(3000.0, 3450.0, 1), (1000.0, 1150.0, 1), (700.0, 805.0, 1), (3000.0, 3451.0, 2)])
def test_the_edge_of_a_group_has_no_rounding_error(slow, fast, count):
    assert len(SP.speed_groups([_case("a", slow), _case("b", fast)], FAST)) == count


def test_close_speeds_are_one_group():
    cases = [_case("c", 2350.0), _case("b", 2280.0), _case("a", 2000.0), _case("a_p50", 2000.0), _case("v", 5000.0, role="validation")]
    groups = SP.speed_groups(cases, FAST)
    assert [g.case_ids for g in groups] == [("a", "b"), ("c",)]                                     # 묶음의 가장 느린 것과 견준다
    assert groups[0].speed_mm_s == pytest.approx((2000 * 2280) ** 0.5, rel=1e-5)
    assert SP.speeds_text(groups) == "2.14, 2.35 m/s"


def test_speeds_without_data_wait():
    project = _project(_case("f1", 1000.0), _case("f2", 2000.0), _case("f3", 3000.0, data=False))
    *single, rates = SP.speed_choices(project, FAST)
    assert single[-1].text == "한 속도 카드 · 3 m/s · 데이터 없음" and single[-1].enabled
    assert rates.text == "속도 항까지 · 1, 2 m/s" and rates.enabled                                  # 데이터가 있는 속도로만 맞춘다
    assert PB.fit_cases(project, FAST) == ("f2",)
    assert PB.fit_cases(_project(_case("f1", 1000.0, data=False), _case("f3", 3000.0, data=False)), FAST) == ("f3",)


def test_the_slowest_speed_becomes_the_base_and_leaves_again():
    project = _project(*SPEEDS)
    start = (replace(_new_row(FAST, ("f3",), "static"), stage_id="fast", max_evaluations=60, lock_output="out"),)
    assert SP.current_choice(start, project, FAST).text == "한 속도 카드 · 3 m/s"
    rows, held, note = _pick(start, project, SP.RATES)
    base, fast = rows
    assert (base.test, base.cases, base.material_keys, base.lock_from) == (FAST, ("f1",), ("tape.coh_t0", "tape.coh_g1c"), "")
    assert (fast.stage_id, fast.cases, fast.material_keys) == ("fast", ("f2", "f3"), ("tape.coh_t1", "tape.coh_g1c_inf"))
    assert fast.lock_from == f"{base.stage_id}.{base.lock_output}" and held == () and note == "가장 느린 속도 1 m/s의 단계를 앞에 넣었습니다: new_static(f1)"
    back, held, note = _pick(rows, project, "3 m/s")
    assert back == start and held == (base,) and note.startswith("계획에서 뺀 단계: new_static. ")
    assert _pick(back, project, SP.RATES, held)[:2] == (rows, ())


def test_the_first_estimate_follows_the_saved_plans():
    """속도 항까지인 계획이 하나라도 있으면 속도 항까지, 아니면 최근 계획의 속도, 없으면 가장 빠른 속도(정적 데이터가 있어도)."""
    project = _project(DCB, *SPEEDS)
    choices = SP.speed_choices(project, FAST)
    one = {c: [_new_row(FAST, (c,), "static")] for c in ("f1", "f2")}
    linked = [replace(one["f1"][0], lock_output="out"),
              replace(_new_row(FAST, ("f2", "f3"), "dynamic"), lock_from="new_static.out")]
    mixed = [_new_row(FAST, ("f1", "f3"), "static")]

    def first(*plans, found=choices):
        return SP.first_choice(found, plans, project, FAST).text
    assert first() == first([_new_row(STATIC, ("dcb",), "static")]) == first(mixed) == "한 속도 카드 · 3 m/s"
    assert (first(one["f1"], one["f2"]), first(mixed, one["f2"], one["f1"])) == ("한 속도 카드 · 1 m/s", "한 속도 카드 · 2 m/s")
    assert first(one["f1"], linked) == "속도 항까지 · 1, 2, 3 m/s"
    alone = SP.speed_choices(_project(SPEEDS[0]), FAST)                                             # 속도 항까지를 고를 수 없는 창
    assert first(linked, one["f2"], found=alone) == "한 속도 카드 · 1 m/s"


def test_a_stage_of_a_faster_speed_is_not_the_base():
    """[+ 단계 추가] 뒤에 고르면 원래 단계(3 m/s)가 아니라 가장 느린 속도가 바탕이다."""
    project = _project(*SPEEDS)
    start = (replace(_new_row(FAST, ("f3",), "static"), stage_id="fast", max_evaluations=60), PB.StageRow("stage2", FAST, ("f3",)))
    rows, held, note = _pick(start, project, SP.RATES)
    assert [(r.stage_id, r.cases, r.max_evaluations) for r in rows] == [("fast", ("f1",), 60), ("stage2", ("f2", "f3"), 20)]
    assert note == "가장 느린 속도 1 m/s의 단계를 앞에 두었습니다: fast" and held == ()
    wrong = (rows[0], replace(rows[1], cases=("f1", "f2")))                                         # 바탕과 같은 속도가 섞였다
    assert SP.current_choice(wrong, project, FAST) is None and _pick(wrong, project, SP.RATES)[0] == rows


def test_only_the_base_comes_back():
    """정적 단계를 되돌릴 때 확정값 없는 고속 단계는 함께 돌아오지 않는다."""
    project = _project(DCB, *SPEEDS[1:])
    static = replace(_new_row(STATIC, ("dcb",), "static"), stage_id="tape_fit", lock_output="out")
    fast = replace(_new_row(FAST, ("f2", "f3"), "dynamic"), stage_id="fast", lock_from="tape_fit.out")
    rows, held, _ = _pick((static, fast), project, "2 m/s")
    rows, held, note = _pick((*rows, PB.StageRow("stage3", FAST, ("f3",))), project, "3 m/s", held)
    assert note == "계획에서 뺀 단계: fast" and held == (static,)
    rows, held, _ = _pick(rows, project, SP.RATES, held)
    assert [r.stage_id for r in rows] == ["tape_fit", "stage3"] and held == ()


def test_deleted_cases_do_not_come_back():
    static = replace(_new_row(STATIC, ("dcb", "gone"), "static"), stage_id="tape_fit", max_evaluations=120)
    start = (replace(_new_row(FAST, ("f3",), "static"), stage_id="fast"),)
    back = _pick(start, _project(DCB, *SPEEDS), SP.RATES, (static,))[0]
    assert (back[0].stage_id, back[0].cases, back[0].max_evaluations) == ("tape_fit", ("dcb",), 120)
    made = _pick(start, _project(*SPEEDS), SP.RATES, (static,))[0]                                  # 남은 케이스가 없다
    assert (made[0].stage_id, made[0].cases) == ("new_static", ("f1",))


def test_a_lock_that_leads_nowhere_is_not_a_choice():
    project = _project(*SPEEDS)
    base = replace(_new_row(FAST, ("f1",), "static"), lock_output="out")
    fast = replace(_new_row(FAST, ("f2", "f3"), "dynamic"), lock_from="new_static.out")
    assert SP.current_choice((base, fast), project, FAST).key == SP.RATES
    extra = replace(_new_row(FAST, ("f3",), "static"), stage_id="extra")
    for rows in ((fast,), (fast, base), (replace(base, lock_output=""), fast), (base, fast, extra)):
        assert SP.current_choice(rows, project, FAST) is None
        out = _pick(rows, project, SP.RATES)[0]
        assert [(r.stage_id, r.cases) for r in out] == [("new_static", ("f1",)), ("new_dynamic", ("f2", "f3"))]
    recipe = PB.recipe_yaml(PB.StageModel({}, [base, fast]).to_recipe())                            # 저장된 계획도 같게 읽는다
    (saved,), (broken,) = SP.saved_stages([recipe]), SP.saved_stages([recipe.replace("lock: out", "lock: other")])
    assert SP.current_choice(saved, project, FAST).key == SP.RATES and SP.current_choice(broken, project, FAST) is None


def test_evaluations_set_by_hand_stay():
    project = _project(*SPEEDS)
    for given, want in ((30, 30), (12, 20)):                                                        # 12 = 변수가 없을 때의 권장값(자동)
        rows, _, _ = _pick((PB.StageRow("fast", FAST, ("f3",), max_evaluations=given),), project, "2 m/s")
        assert rows[0].max_evaluations == want


def test_the_static_stage_leaves_and_comes_back():
    project = _project(DCB, *SPEEDS[1:])
    static = replace(_new_row(STATIC, ("dcb",), "static"), stage_id="tape_fit", max_evaluations=120, lock_output="tape_properties")
    fast = replace(_new_row(FAST, ("f2", "f3"), "dynamic"), stage_id="fast", lock_from="tape_fit.tape_properties")
    rows, held, note = _pick((static, fast), project, "2 m/s")
    assert [r.stage_id for r in rows] == ["fast"] and held == (static,)
    assert note.startswith("계획에서 뺀 정적 단계: tape_fit. ")
    rows, held, _ = _pick(rows, project, "3 m/s", held)                                            # 속도만 바꿔도 빼 둔 단계는 남는다
    assert _pick(rows, project, SP.RATES, held)[:2] == ((static, fast), ())
    made, _, _ = _pick(rows, project, SP.RATES)                                                     # 빼 둔 단계가 없으면 정적 데이터로 새로
    assert (made[0].test, made[0].cases) == (STATIC, ("dcb",)) and made[1].cases == ("f2", "f3")


def test_an_unlinked_plan_is_not_a_choice_and_gets_linked():
    project = _project(DCB, *SPEEDS)
    mixed = (replace(_new_row(FAST, ("f1", "f3"), "static"), stage_id="fast"),)
    assert SP.current_choice(mixed, project, FAST) is None
    late = (replace(_new_row(FAST, ("f3",), "static"), stage_id="fast"), PB.StageRow("dcb_fit", STATIC, ("dcb",), parallel=True))
    assert SP.current_choice(late, project, FAST) is None                                          # 두 단계가 같은 값을 따로 찾는다
    rows, _, _ = _pick(late, project, SP.RATES)
    assert [r.stage_id for r in rows] == ["dcb_fit", "fast"] and rows[0].material_keys and rows[1].lock_from.startswith("dcb_fit.")


def test_a_static_test_of_other_values_is_not_the_base():
    """ENF만 있으면 수직 강도를 정하지 못하므로 가장 느린 속도가 바탕이 된다. 계획에 있던 ENF 단계는 그대로 둔다."""
    def new_row(test, cases, role):
        row = _new_row(test, cases, role)
        return replace(row, material_keys=("tape.coh_s0", "tape.coh_g2c")) if test == STATIC else row
    project = _project(_case("enf", 100.0, STATIC), *SPEEDS)
    enf = replace(new_row(STATIC, ("enf",), "static"), stage_id="enf_fit")
    start = (enf, replace(_new_row(FAST, ("f3",), "static"), stage_id="fast"))
    rows, _, _ = _pick(start, project, SP.RATES, new_row=new_row)
    assert [r.cases for r in rows] == [("enf",), ("f1",), ("f2", "f3")]
    assert _pick(rows, project, "3 m/s", new_row=new_row)[0] == start


def test_the_lock_file_of_the_loaded_plan_comes_back():
    ref = "project:locks/a.json#sha256=" + "0" * 64
    loaded = replace(_new_row(FAST, ("f2", "f3"), "dynamic"), stage_id="fast", lock_from=ref, raw={"lock_from": ref})
    project = _project(*SPEEDS[1:])
    rows, held, _ = _pick((loaded,), project, "3 m/s")
    assert rows[0].lock_from == "" and _pick(rows, project, SP.RATES, held)[0] == (loaded,)


def test_another_test_only_has_to_turn_the_flag_on():
    # 가짜 시험 한 쌍(같은 계열 probe). 진짜 압축 시험은 단계 29 C3부터 내장 등록이라 같은 ID로 덮어쓸 수 없다
    static = replace(THREE_POINT, test_id="probe.static@1", fit_keys=(("static_e",), ()))
    impact = replace(TAPE_IMPACT, test_id="probe.impact@1", fit_keys=(("static_e", "dynamic_e"), ()))
    params = {static.test_id: {"static": ("static_e",)}, impact.test_id: {"static": ("static_e",), "dynamic": ("dynamic_e",)}}

    def new_row(test, cases, role):
        return PB.StageRow(f"new_{role}", test, cases, tuple(f"gel.{p}" for p in params[test][role]))
    for kind in (static, impact):
        TEST_KINDS.register(kind)
    try:
        project = _project(_case("press", 1.0, static.test_id), _case("hit", 1000.0, impact.test_id), DCB, *SPEEDS)
        start = (replace(new_row(impact.test_id, ("hit",), "static"), stage_id="hit_fit"),)
        assert PB.fit_cases(project, impact.test_id) == ("hit",)
        rows, held, _ = _pick(start, project, SP.RATES, test=impact.test_id, new_row=new_row)
        assert [(r.test, r.cases, r.material_keys) for r in rows] == [
            (static.test_id, ("press",), ("gel.static_e",)), (impact.test_id, ("hit",), ("gel.dynamic_e",))]
        assert _pick(rows, project, "1 m/s", held, impact.test_id, new_row)[0] == start
    finally:
        for kind in (static, impact):
            TEST_KINDS.unregister(kind.test_id)
