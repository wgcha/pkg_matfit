"""테이프 정적 케이스의 순수 변환(계약 stage27c-tape-tab §4)."""
from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from ap_pkg_matfit.domain.cohesive import CohesiveLaw, ModeLaw
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.tape_beam import beam_curve
from ap_pkg_matfit.domain.tape_case import arm_of, curve_of, laws_of, load_of, require_valid, tape_law
from ap_pkg_matfit.domain.tape_plan import ArmElastic, beam_case, plan_load
from ap_pkg_matfit.domain.tape_static import TapeStaticJig, build_assembly, default_coupon
from tests.fixtures.tape_cases import ARM, END_MM, tape_state

ASM = {kind: build_assembly(default_coupon(kind), TapeStaticJig()) for kind in ("dcb", "enf")}


def fields(state):
    return {m.material: dict(m.fields) for m in state.materials}


def failure(call):
    with pytest.raises(MatfitError) as e:
        call()
    return e.value


def test_material_fields_become_the_arm_and_the_two_laws():
    arm, law = laws_of(ASM["dcb"], fields(tape_state()))
    assert arm == ARM and law == CohesiveLaw(1.2e-9, ModeLaw(200.0, 5.0, 0.4, 0.2), ModeLaw(80.0, 10.0, 1.0, 0.2))
    assert arm_of({"e": 7e4, "pr": 0.33, "ro": 2.7e-9, "sigy": 270.0, "etan": 1.0}) == ArmElastic(7e4, 0.33, 2.7e-9, 270.0)


def test_missing_values_say_where_to_put_them():
    e = failure(lambda: arm_of({"pr": 0.3}))
    assert e.code is ErrorCode.INVALID_INPUT and "판 재료의 탄성계수·밀도 값이 없습니다 — 시편 설계 탭" in e.message
    e = failure(lambda: laws_of(ASM["dcb"], {"arm": fields(tape_state())["arm"]}))
    assert e.code is ErrorCode.INVALID_INPUT and "테이프 재료의 최대 응력과 파괴 에너지가 없습니다" in e.message


@pytest.mark.parametrize("rated", [{"coh_t1": 0.5, "coh_edot_t": 1.0}, {"coh_g2c_inf": 2.0, "coh_edot_g2": 10.0}])
def test_rate_terms_never_reach_the_static_test(rated):
    assert tape_law(fields(tape_state(**rated))["tape"])                                   # 정적 재료 값에서는 꺼져 있다
    e = failure(lambda: tape_law(fields(tape_state(rate="dynamic", **rated))["tape"]))
    assert e.code is ErrorCode.INTERNAL and "속도 항" in e.message


@pytest.mark.parametrize("kind", ["dcb", "enf"])
@pytest.mark.parametrize("time_s", [None, 0.0123])
def test_saved_load_gives_back_the_plan(kind, time_s):
    plan = plan_load(ASM[kind], ARM, END_MM[kind], time_s)
    back = load_of(ASM[kind], ARM, plan.velocity_mm_s, plan.time_s)
    assert back.end_mm == pytest.approx(plan.end_mm, rel=1e-14)
    assert dataclasses.replace(back, end_mm=plan.end_mm) == plan                           # 속도·시간은 저장한 값 그대로


@pytest.mark.parametrize(("velocity", "end_time", "what"), [
    (0.0, 0.03, "속도는"), (float("nan"), 0.03, "속도는"), (100.0, -1.0, "종료 시간은"), (100.0, float("inf"), "종료 시간은")])
def test_load_values_are_checked(velocity, end_time, what):
    e = failure(lambda: load_of(ASM["dcb"], ARM, velocity, end_time))
    assert e.code is ErrorCode.INVALID_INPUT and e.message.startswith(f"{what} 0보다 커야 합니다")


@pytest.mark.parametrize("kind", ["dcb", "enf"])
def test_curve_uses_the_direction_the_specimen_sees(kind):
    arm, law = laws_of(ASM[kind], fields(tape_state()))
    load = plan_load(ASM[kind], arm, END_MM[kind])
    got = curve_of(ASM[kind], arm, law, load)
    want = beam_curve(beam_case(ASM[kind], arm), law.mode1 if kind == "dcb" else law.mode2, load.end_mm)
    assert np.array_equal(got.force, want.force) and got.displacement[-1] == load.end_mm


@pytest.mark.parametrize("kind", ["dcb", "enf"])
@pytest.mark.parametrize(("changes", "what"), [({"coh_t0": 30.0}, "두께 방향(모드 I)"), ({"coh_s0": 50.0}, "전단 방향(모드 II)")])
def test_impossible_law_is_a_bad_candidate_in_both_directions(kind, changes, what):
    """시편이 보지 않는 방향이라도 재료 카드에는 두 방향이 모두 들어가므로 막는다."""
    _, law = laws_of(ASM[kind], fields(tape_state(**changes)))
    e = failure(lambda: require_valid(ASM[kind], law))
    mode = law.mode1 if "coh_t0" in changes else law.mode2
    assert e.code is ErrorCode.NUMERICAL_FAILURE and what in e.message and e.message.endswith(mode.issue(0.2))
    assert "파괴 에너지나 강성 계수를 키우거나 최대 응력을 낮추세요" in e.message
    require_valid(ASM[kind], laws_of(ASM[kind], fields(tape_state()))[1])
