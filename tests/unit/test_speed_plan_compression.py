"""충격 압축의 속도 고르기(계약 stage29-compression §17, stage28-tape-impact §9.1 공용 규칙, C3b).

기본은 한 속도 카드(가장 빠른 묶음, σy·Etan, 속도 항 없음). 속도가 다른 곡선이 2개 이상이면 "속도 항까지"를 고를 수 있다:
준정적 압축 데이터가 있으면 그 단계가 바탕(①)이고 충격 단계가 확정값을 받아 C·p를 찾는다. 충격 곡선만 여러 속도면 바탕 없이 한
단계가 모든 속도로 σy·Etan·C(속도 3개 이상이면 p도)를 함께 찾는다(`TestKind.rate_base` "joint"). 가장 느린 충격 단계를 바탕(④)으로
쓰지 않는다. 시험 이름으로 가르지 않는다(설명서 칸)."""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from ap_pkg_matfit.application import plan_builder as PB
from ap_pkg_matfit.application import speed_plan as SP
from ap_pkg_matfit.application.evaluations import stage_rate
from ap_pkg_matfit.application.speed_scope import one_speed_kinds, speed_scope
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import COMPRESSION_IMPACT, COMPRESSION_STATIC, TAPE_IMPACT

HIT, PRESS = COMPRESSION_IMPACT.test_id, COMPRESSION_STATIC.test_id
PARAMS = {PRESS: {"static": ("sigma_y", "etan")},
          HIT: {"static": ("sigma_y", "etan"), "dynamic": ("cs_c", "cs_p")}}


def _case(cid, speed, test=HIT, data=True):
    return CaseSpec(cid, "s", test, "jig", "front", f"ds_{cid}" if data else None, "fit", (("velocity", speed),))


def _project(*cases):
    return SimpleNamespace(cases=tuple(cases))


def _new_row(test, cases, role):
    keys = tuple(f"al.{p}" for p in PARAMS[test].get(role, ()))
    objective, gate = PB.stage_defaults(test)
    return PB.StageRow(f"new_{role}", test, cases, keys, PB.suggested_evaluations(len(keys)), PB.ADAPTIVE_OPTIMIZER, objective,
                       gate_profile=gate)


def _pick(rows, project, key, removed=()):
    choice = next(c for c in SP.speed_choices(project, HIT) if c.key == key or c.text.endswith(f"· {key}"))
    assert choice.enabled
    out, held, note = SP.choose_speed(rows, choice, project, HIT, _new_row, removed)
    assert SP.current_choice(out, project, HIT) == choice and not [m for _i, m in PB.StageModel({}, list(out)).issues()]
    return out, held, note


SLOW, MID, FAST = _case("h25", 2500.0), _case("h5", 5000.0), _case("h10", 10000.0)
STATIC = _case("press", 100.0, PRESS)
START = (replace(_new_row(HIT, ("h5",), "static"), stage_id="impact_fit", lock_output="impact"),)


def test_the_kind_turns_on_the_shared_choice():
    k = COMPRESSION_IMPACT
    assert (k.rate_by_stage, k.rate_params, k.rate_base, TAPE_IMPACT.rate_base) == (True, ("cs_c", "cs_p"), "joint", "slowest")
    assert len(k.rate_labels) == len(k.rate_params) and all(k.speed_values)
    assert k.finds_rates(("al.sigma_y", "al.cs_c")) and not k.finds_rates(("al.sigma_y", "al.etan"))


@pytest.mark.parametrize("cases,want", [((MID,), False), ((MID, STATIC), True), ((SLOW, MID), True), ((SLOW, MID, FAST), True)])
def test_rates_need_two_speeds_counting_the_quasi_static_curve(cases, want):
    *single, rates = SP.speed_choices(_project(*cases), HIT)
    assert all(c.enabled for c in single) and single[-1].text.startswith("한 속도 카드 · ")
    assert (rates.enabled, rates.reason) == (want, "" if want else SP.NEED_SPEEDS)


def test_the_default_is_one_speed_card_of_the_fastest_curve():
    project = _project(SLOW, MID, FAST, STATIC)
    assert PB.fit_cases(project, HIT) == ("h10",)
    assert SP.current_choice(START, _project(SLOW, MID), HIT).text == "한 속도 카드 · 5 m/s"
    assert SP.choice_note(SP.current_choice(START, _project(SLOW, MID), HIT), HIT) == \
        "이 속도의 곡선만으로 항복 응력·경화 기울기(σy·Etan) 값을 정합니다(속도 항 없음)"


def test_two_impact_speeds_fit_together_with_p_fixed():
    project = _project(SLOW, MID)
    rows, held, note = _pick(START, project, SP.RATES)
    (stage,) = rows
    assert (stage.stage_id, stage.cases, stage.lock_from, stage.material_keys) == (
        "impact_fit", ("h25", "h5"), "", ("al.sigma_y", "al.etan", "al.cs_c"))
    assert stage.max_evaluations == PB.suggested_evaluations(3) and held == ()
    assert note == "2.5, 5 m/s 곡선을 한 단계에서 함께 맞추도록 바꿨습니다(속도 항 p는 고정)"
    assert SP.stage_role(stage) == "joint" and SP.stage_role(START[0]) == "static"
    assert SP.choice_note(SP.current_choice(rows, project, HIT), HIT, rows) == (
        "속도가 다른 곡선을 한 단계에서 함께 맞춥니다(찾는 값: 항복 응력·경화 기울기(σy·Etan), 속도 항 C)"
        " · 속도 항 p는 재료 값(없으면 참고값표의 값)으로 고정")
    assert SP.choice_note(SP.current_choice(rows, project, HIT), HIT) == "앞 단계에서 찾은 값은 그대로 두고 속도 항 C·p만 더 찾습니다"
    back, held, _ = _pick(rows, project, "5 m/s")                                                    # 한 속도로 돌아가면 그대로
    assert back[0].material_keys == START[0].material_keys and back[0].cases == ("h5",) and held == ()
    assert _pick(back, project, SP.RATES)[0] == rows


def test_three_impact_speeds_also_find_p():
    project = _project(SLOW, MID, FAST)
    (stage,), _held, note = _pick(START, project, SP.RATES)
    assert stage.cases == ("h25", "h5", "h10") and stage.material_keys == ("al.sigma_y", "al.etan", "al.cs_c", "al.cs_p")
    assert note == "2.5, 5, 10 m/s 곡선을 한 단계에서 함께 맞추도록 바꿨습니다"
    assert "고정" not in SP.choice_note(SP.current_choice((stage,), project, HIT), HIT, (stage,))
    assert [SP.joint_rate_count(n, COMPRESSION_IMPACT) for n in (1, 2, 3, 4)] == [0, 1, 2, 2]


def test_the_slowest_impact_curve_is_never_the_base():
    """테이프는 가장 느린 속도 단계를 바탕(④)으로 두지만 압축은 함께 맞춤이다(Cowper–Symonds는 어느 속도에서도 강도를 올린다)."""
    project = _project(SLOW, MID, FAST)
    slow = replace(_new_row(HIT, ("h25",), "static"), stage_id="slow_fit", lock_output="out")
    fast = replace(_new_row(HIT, ("h5", "h10"), "dynamic"), stage_id="impact_fit", lock_from="slow_fit.out")
    assert SP.current_choice((slow, fast), project, HIT) is None                                     # 테이프 모양은 직접 고름
    rows, _held, note = _pick((slow, fast), project, SP.RATES)
    assert [(r.stage_id, r.cases, r.lock_from) for r in rows] == [("impact_fit", ("h25", "h5", "h10"), "")]
    assert note.startswith("계획에서 뺀 단계: slow_fit · ")
    one, held, _ = _pick(rows, project, "2.5 m/s")
    assert held == () and [r.cases for r in one] == [("h25",)]                                       # 바탕으로 되돌릴 단계가 없다


def test_a_quasi_static_curve_is_the_base():
    project = _project(STATIC, MID)
    rows, held, note = _pick(START, project, SP.RATES)
    base, impact = rows
    assert (base.test, base.cases, base.material_keys, base.lock_from) == (PRESS, ("press",), ("al.sigma_y", "al.etan"), "")
    assert (impact.stage_id, impact.cases, impact.material_keys) == ("impact_fit", ("h5",), ("al.cs_c", "al.cs_p"))
    assert impact.lock_from == f"{base.stage_id}.{base.lock_output}" and held == ()
    assert note == "정적 값을 찾는 단계를 앞에 넣었습니다: new_static(press)"
    assert SP.choice_note(SP.current_choice(rows, project, HIT), HIT, rows) == "앞 단계에서 찾은 값은 그대로 두고 속도 항 C·p만 더 찾습니다"
    joint = (replace(START[0], cases=("h5",), material_keys=("al.sigma_y", "al.etan", "al.cs_c")),)
    assert SP.current_choice(joint, _project(STATIC, SLOW, MID), HIT) is None                       # 준정적이 있으면 바탕 모양이 기본


def _press_e_only(test, cases, role):
    """준정적 압축의 σy·Etan은 기준값이 있을 때만 기본 변수다(`TestKind.fit_keys` 둘째 칸): 기준값이 없으면 준정적 새 단계는 static_e만."""
    if test != PRESS:
        return _new_row(test, cases, role)
    keys = ("al.static_e",) if role == "static" else ()
    return replace(_new_row(test, cases, role), material_keys=keys, max_evaluations=PB.suggested_evaluations(len(keys)))


@pytest.mark.parametrize("impact", [(SLOW, MID), (MID,)], ids=["two_speeds", "one_speed"])
def test_a_quasi_static_base_also_finds_the_impact_static_values(impact):
    """준정적 새 단계가 static_e만 고르더라도 바탕은 준정적이다: 충격 압축이 정하는 σy·Etan(정적 시험도 정하는 것)을 찾게 하고 충격
    단계는 그 확정값을 받아 속도 항만 찾는다. 함께 맞춤으로 준정적 곡선을 버리지 않는다(고친 뒤 "속도 항까지"로 읽힌다). static_e는
    충격 압축이 정하지 않는 값이라 바탕에서 뺀다(크로스헤드 변위로는 작게 나와 [변수 추천]도 고르지 않는다 — 재료 값을 쓴다)."""
    project = _project(STATIC, *impact)
    choice = next(c for c in SP.speed_choices(project, HIT) if c.key == SP.RATES)
    rows, held, note = SP.choose_speed(START, choice, project, HIT, _press_e_only)
    base, stage = rows
    assert (base.test, base.cases, base.lock_from) == (PRESS, ("press",), "")
    assert base.material_keys == ("al.sigma_y", "al.etan") and base.max_evaluations == PB.suggested_evaluations(2)
    assert stage.cases == tuple(c.case_id for c in impact) and stage.material_keys == ("al.cs_c", "al.cs_p")
    assert stage.lock_from == f"{base.stage_id}.{base.lock_output}" and held == ()
    assert note == "정적 값을 찾는 단계를 앞에 넣었습니다: new_static(press)"
    assert SP.current_choice(rows, project, HIT) == choice and not [m for _i, m in PB.StageModel({}, list(rows)).issues()]
    one = next(c for c in SP.speed_choices(project, HIT) if c.text.endswith("· 5 m/s"))             # 한 속도로 갔다가 돌아와도 같다
    back, held, _ = SP.choose_speed(rows, one, project, HIT, _press_e_only)
    assert [r.test for r in back] == [HIT] and held == (base,)
    assert SP.choose_speed(back, choice, project, HIT, _press_e_only, held)[0] == rows


def test_a_quasi_static_stage_in_the_plan_is_the_base_even_without_the_impact_values():
    """계획에 있는 준정적 단계가 static_e만 찾아도 바탕이다: σy·Etan을 찾게 하고(static_e는 뺌, 시도 횟수는 권장값이면 따라감) 그 글을 단다."""
    project = _project(STATIC, SLOW, MID)
    press = replace(_press_e_only(PRESS, ("press",), "static"), stage_id="press_fit")
    plan = (press, START[0])
    assert SP.current_choice(plan, project, HIT).text == "한 속도 카드 · 5 m/s"                     # static_e만 찾는 준정적은 한 속도를 바꾸지 않는다
    choice = next(c for c in SP.speed_choices(project, HIT) if c.key == SP.RATES)
    rows, held, note = SP.choose_speed(plan, choice, project, HIT, _press_e_only)
    base, stage = rows
    assert (base.stage_id, base.material_keys, base.max_evaluations) == (
        "press_fit", ("al.sigma_y", "al.etan"), PB.suggested_evaluations(2))
    assert (stage.cases, stage.lock_from, stage.material_keys) == (("h25", "h5"), f"press_fit.{base.lock_output}", ("al.cs_c", "al.cs_p"))
    assert note == ("앞 단계의 확정값을 받도록 바꿨습니다(정적 단계: press_fit) · press_fit에서 항복 응력·경화 기울기(σy·Etan)도 "
                    "찾습니다(static_e는 뺐습니다)")
    assert SP.current_choice(rows, project, HIT) == choice and held == ()


def _press_all(test, cases, role):
    """기준값이 있으면 준정적 새 단계의 기본 변수는 static_e·σy·Etan이다(`TestKind.fit_keys` 두 칸 모두)."""
    if test != PRESS:
        return _new_row(test, cases, role)
    keys = ("al.static_e", "al.sigma_y", "al.etan") if role == "static" else ()
    return replace(_new_row(test, cases, role), material_keys=keys, max_evaluations=PB.suggested_evaluations(len(keys)))


def test_the_quasi_static_base_does_not_find_static_e():
    """QA: 속도 칸이 만드는 준정적 바탕 단계에는 static_e가 없다 — 기준값이 있어 기본 변수가 static_e·σy·Etan이어도 뺀다. 사용자가
    고른 준정적 단계(이미 σy·Etan을 찾는다)는 고른 대로 두고, 빼면 충격 압축이 정하는 값이 남지 않는 단계는 빼지 않는다. 테이프
    고속("slowest")의 정적 단계는 손대지 않는다(시험 이름이 아니라 설명서의 `rate_base`·`fit_keys`로 정한다)."""
    project = _project(STATIC, SLOW, MID)
    choice = next(c for c in SP.speed_choices(project, HIT) if c.key == SP.RATES)
    rows, _held, note = SP.choose_speed(START, choice, project, HIT, _press_all)
    assert rows[0].material_keys == ("al.sigma_y", "al.etan") and rows[0].max_evaluations == PB.suggested_evaluations(2)
    assert note == "정적 값을 찾는 단계를 앞에 넣었습니다: new_static(press)"
    mine = replace(_press_all(PRESS, ("press",), "static"), stage_id="press_fit")                    # 사용자가 static_e까지 고름
    rows, _held, note = SP.choose_speed((mine, START[0]), choice, project, HIT, _press_all)
    assert rows[0].material_keys == mine.material_keys and note == "앞 단계의 확정값을 받도록 바꿨습니다(정적 단계: press_fit)"

    def no_impact_static(test, cases, role):                                                       # 충격 압축의 정적 기본 변수가 없다
        return replace(_new_row(test, cases, role), material_keys=()) if test == HIT else _press_e_only(test, cases, role)
    e_only = replace(_press_e_only(PRESS, ("press",), "static"), stage_id="press_fit")
    assert SP._joint_base(e_only, COMPRESSION_IMPACT, no_impact_static) == e_only                    # 남는 것이 없으면 그대로
    tape_static = replace(e_only, test="tape.static@1", material_keys=("tape.coh_t0", "tape.static_e"))
    assert SP._joint_base(tape_static, TAPE_IMPACT, _press_all, fresh=True) == tape_static


def test_a_mixed_stage_without_rate_values_is_not_a_joint_fit():
    project = _project(SLOW, MID)
    mixed = (replace(START[0], cases=("h25", "h5")),)                                                # 속도 항 없이 두 속도를 섞음
    assert SP.current_choice(mixed, project, HIT) is None and SP.stage_role(mixed[0]) == "static"
    one = (replace(START[0], cases=("h5",), material_keys=("al.sigma_y", "al.cs_c")),)              # 한 속도에 속도 값
    assert SP.current_choice(one, project, HIT) is None and SP.stage_role(one[0]) == "joint"
    saved = SP.saved_stages([PB.recipe_yaml(PB.StageModel({}, list(_pick(START, project, SP.RATES)[0])).to_recipe())])
    assert SP.current_choice(saved[0], project, HIT).key == SP.RATES                                # 저장된 계획도 같게 읽는다


def test_a_joint_fit_is_not_a_one_speed_plan():
    """함께 맞춤 단계는 확정값을 받지 않지만 속도 값을 찾으므로 한 속도 계획이 아니고(재료 표의 속도 값을 남긴다), 속도 항을 켠 채
    푼다(시험 이름과 무관한 규칙)."""
    joint = ("al.sigma_y", "al.etan", "al.cs_c")
    assert one_speed_kinds([(HIT, None)]) == (COMPRESSION_IMPACT,) == one_speed_kinds([(HIT, None, ("al.sigma_y",))])
    assert one_speed_kinds([(HIT, None, joint)]) == () == one_speed_kinds([(HIT, "a.b", ("al.cs_c",))])
    assert one_speed_kinds([(TAPE_IMPACT.test_id, None, ("tape.coh_t1",))]) == ()
    assert [stage_rate(HIT, None), stage_rate(HIT, None, joint), stage_rate(HIT, "a.b")] == ["static", "dynamic", "dynamic"]
    plan = {"baseline": {"values": []}, "stages": [
        {"kind": "fit", "test_id": HIT, "lock_source": None, "search": {"keys": list(joint)},
         "cases": [{"load": [["velocity", 2500.0]]}, {"load": [["velocity", 5000.0]]}]}]}
    assert speed_scope(plan) == ""
    plan["stages"][0]["search"]["keys"] = ["al.sigma_y", "al.etan"]
    plan["stages"][0]["cases"] = [{"load": [["velocity", 5000.0]]}]
    assert speed_scope(plan) == "이 카드는 시험 속도 5 m/s 곡선만으로 맞췄고 속도 항이 없습니다. 다른 속도에서는 맞지 않을 수 있습니다"


def test_agent_drafts_put_every_speed_in_a_joint_stage():
    project = _project(SLOW, MID, FAST, STATIC)
    drafts = [PB.StageDraft("impact_fit", HIT, material_keys=("al.sigma_y", "al.etan", "al.cs_c"))]
    assert PB._draft_cases(project, drafts, 0, None) == ("h25", "h5", "h10")
    drafts = [PB.StageDraft("impact_fit", HIT, material_keys=("al.sigma_y", "al.etan"))]
    assert PB._draft_cases(project, drafts, 0, None) == ("h10",)                                     # 한 속도 카드는 가장 빠른 것
