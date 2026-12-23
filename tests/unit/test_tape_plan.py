"""DCB·ENF의 하중 시간, 시간 간격 추정, 덱 점검(계약 stage27-tape-static §4). 재료값은 모두 일반 예시값이다."""
from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest

from ap_pkg_matfit.domain.cohesive import CohesiveLaw, ModeLaw
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.mesh import CheckResult
from ap_pkg_matfit.domain.tape_beam import support_length
from ap_pkg_matfit.domain.tape_mesh import mesh_assembly
from ap_pkg_matfit.domain.tape_plan import (
    ArmElastic,
    TapeLoad,
    arm_period,
    beam_case,
    carried_energy,
    carried_mass,
    deck_issues,
    element_length_limit,
    estimate_steps,
    plan_load,
    velocity_curve,
)
from ap_pkg_matfit.domain.tape_static import (
    DcbJig,
    EnfJig,
    TapeMeshSpec,
    TapeStaticJig,
    build_assembly,
    default_coupon,
)

ARM = ArmElastic(70000.0, 0.33, 2.7e-9, yield_mpa=1000.0)
SOFT = ModeLaw(7.7, 0.48, 0.5, 0.3)                 # 연질: K 38.5 N/mm³
STRONG = ModeLaw(80.0, 15.0, 1.0, 0.2)              # 구조용: K 400 N/mm³
LAW = {"dcb": CohesiveLaw(1.1e-9, SOFT, STRONG), "enf": CohesiveLaw(1.1e-9, STRONG, STRONG)}
END = {"dcb": 15.0, "enf": 1.9}


def setup(kind, *, jig=None, **coupon):
    asm = build_assembly(dataclasses.replace(default_coupon(kind), **coupon), jig or TapeStaticJig())
    return asm, mesh_assembly(asm)


BASE = {kind: setup(kind) for kind in ("dcb", "enf")}


# ---------------------------------------------------------------- 하중 시간

def test_arm_period_against_the_beam_formulas():
    """외팔보 (βL)² = 3.51602, 단순 지지 보 π². 기본 시편은 T1 1.013 ms·1.444 ms, 하중 시간 0.0304 s·0.0217 s."""
    wave = math.sqrt(70000.0 * 3.0 ** 2 / (12 * 2.7e-9))
    dcb, enf = BASE["dcb"][0], BASE["enf"][0]
    assert arm_period(dcb, ARM) == pytest.approx(2 * math.pi * 50.0 ** 2 / (3.516015 * wave), rel=1e-6)
    assert arm_period(enf, ARM) == pytest.approx(2 * math.pi * 100.0 ** 2 / (math.pi ** 2 * wave), rel=1e-12)
    assert plan_load(dcb, ARM, 15.0).time_s == pytest.approx(30 * arm_period(dcb, ARM)) == pytest.approx(0.0304, rel=2e-3)
    assert plan_load(enf, ARM, 1.9).time_s == pytest.approx(15 * arm_period(enf, ARM)) == pytest.approx(0.02166, rel=1e-3)


@pytest.mark.parametrize(("arm", "text"), [
    (dataclasses.replace(ARM, e_mpa=0.0), "탄성계수"), (dataclasses.replace(ARM, rho=math.nan), "밀도"),
    (dataclasses.replace(ARM, nu=0.5), "푸아송비")])
def test_bad_arm_values_are_rejected(arm, text):
    with pytest.raises(MatfitError) as e:
        arm_period(BASE["dcb"][0], arm)
    assert e.value.code is ErrorCode.INVALID_INPUT and text in e.value.message


@pytest.mark.parametrize("time_s", [None, 0.1])
def test_velocity_curve_reaches_the_end_displacement(time_s):
    load = plan_load(BASE["dcb"][0], ARM, 15.0, time_s)
    t, v = np.array(velocity_curve(load)).T
    assert len(t) == 12 and t[0] == v[0] == 0.0 and v.max() == v[-1] == 1.0
    assert t[-1] == load.time_s == (time_s or load.time_s) and t[-2] == pytest.approx(0.1 * load.time_s)
    assert (np.diff(t) > 0).all() and (np.diff(v[:11]) > 0).all()
    moved = np.concatenate(([0.0], np.cumsum(np.diff(t) * (v[1:] + v[:-1]) / 2))) * load.velocity_mm_s
    assert moved[-1] == pytest.approx(15.0, rel=1e-12)                              # 계약 허용은 0.5 %
    # 끝 변위의 비율에 닿는 시각: 일정 구간은 정확하고, 램프 안은 cos과 11점 꺾은선의 차이만 있다
    for f in (0.0, 0.01, 0.03, 0.1, 0.5, 1.0):
        at = load.time_at(f)
        i = int(np.clip(np.searchsorted(t, at) - 1, 0, len(t) - 2))
        s = at - t[i]
        slope = (v[i + 1] - v[i]) / (t[i + 1] - t[i])
        assert (moved[i] + load.velocity_mm_s * (v[i] * s + slope * s ** 2 / 2)) / 15.0 == pytest.approx(f, abs=5e-4)
    assert load.time_at(0.1) == pytest.approx(0.145 * load.time_s)


# ---------------------------------------------------------------- 끌려가는 지그의 운동 에너지

def test_carried_mass_is_the_driven_jig():
    """DCB는 반폭 블록 둘(20 × 12.5 × 12 mm 강철)이 절반 속도로, ENF는 반원 껍질 누름 롤러(반지름 3.5 ~ 5 mm)가 처방 속도로."""
    block = 7.85e-9 * 20 * 12.5 * 12
    assert carried_mass(*BASE["dcb"]) == pytest.approx(2 * block / 4, rel=1e-9)
    ring = 7.85e-9 * math.pi / 2 * (5.0 ** 2 - 3.5 ** 2) * 15.0
    assert carried_mass(*BASE["enf"]) == pytest.approx(ring, rel=0.03)                         # 다각형으로 나눈 만큼 작다
    light = setup("dcb", jig=TapeStaticJig(dcb=DcbJig(material="aluminum")))
    assert carried_mass(*light) / carried_mass(*BASE["dcb"]) == pytest.approx(2.7 / 7.85, rel=1e-9)
    steel = setup("enf", jig=TapeStaticJig(enf=EnfJig(material="steel")))
    assert carried_mass(*steel) == pytest.approx(carried_mass(*BASE["enf"]), rel=1e-12)        # 강체 롤러도 강철 밀도다


def test_carried_energy_follows_the_prescribed_velocity():
    """기본 DCB: 속도 519 mm/s, 블록 하나 2.355e-5 t(반폭) → 2 × ½·m·(v/2)² = 1.589 mJ. 동적 해석에서 뺀 값과 같다."""
    load = plan_load(BASE["dcb"][0], ARM, 15.0)
    at = np.array([0.0, 0.05, 0.1, 0.5, 1.0, 1.2]) * load.time_s
    got = carried_energy(load, carried_mass(*BASE["dcb"]), at)
    assert got == pytest.approx(1.589 * np.array([0.0, 0.25, 1.0, 1.0, 1.0, 1.0]), rel=1e-3)


# ---------------------------------------------------------------- 시간 간격

def solid_dt(edge, e=70000.0, nu=0.33, rho=2.7e-9):
    return edge / math.sqrt(e * (1 - nu) / ((1 + nu) * (1 - 2 * nu) * rho))


@pytest.mark.parametrize(("kind", "steps"), [("dcb", 209_310), ("enf", 149_132)])
def test_default_steps(kind, steps):
    asm, mesh = BASE[kind]
    est = estimate_steps(asm, mesh, ARM, LAW[kind], plan_load(asm, ARM, END[kind]))
    assert est.part == "arm_lower" and est.dt_s == pytest.approx(0.9 * solid_dt(1.0), rel=1e-9)
    assert est.steps == pytest.approx(steps, abs=1) and est.dt2ms_hint is None and est.mass_added == 0.0


def test_part_that_sets_the_time_step():
    asm, mesh = BASE["enf"]
    load = plan_load(asm, ARM, 1.9)
    stiff = CohesiveLaw(1.1e-9, ModeLaw(7e4, 15.0, 1.0), ModeLaw(2.5e4, 15.0, 1.0))
    est = estimate_steps(asm, mesh, ARM, stiff, load)
    assert est.part == "tape" and est.dt_s == pytest.approx(0.9 * 0.2 * math.sqrt(1.1e-9 / 7e4), rel=1e-12)
    asm, mesh = setup("enf", crack_length_mm=45.0, tape_thickness_mm=0.05)
    est = estimate_steps(asm, mesh, ARM, LAW["enf"], load)
    assert est.part == "insert" and est.dt_s == pytest.approx(0.9 * solid_dt(0.05, 500.0, 0.4, 2.2e-9), rel=1e-9)
    asm, mesh = setup("enf", jig=TapeStaticJig(enf=EnfJig(material="steel")))
    assert estimate_steps(asm, mesh, ARM, LAW["enf"], load).part == "support_left"             # 강체 롤러면 팔이 정한다


def test_mass_scaling():
    """기본 ENF의 반폭 질량: 팔 2.43e-5 t, 테이프 2.0625e-7 t, 필름 2.475e-7 t. DT2MS −2e-7 s는 팔에만 걸린다."""
    asm, mesh = BASE["enf"]
    load = plan_load(asm, ARM, 1.9)
    arm, tape, film = 2.7e-9 * 120 * 12.5 * 6, 1.1e-9 * 75 * 12.5 * 0.2, 2.2e-9 * 45 * 12.5 * 0.2
    ratio = (2e-7 / solid_dt(1.0)) ** 2 - 1.0
    est = estimate_steps(asm, mesh, ARM, LAW["enf"], load, -2e-7)
    assert est.dt_s == pytest.approx(1.8e-7, rel=1e-12) and est.steps == math.ceil(load.time_s / 1.8e-7)
    assert est.mass_added == pytest.approx(ratio * arm / (arm + tape + film), rel=1e-9)
    small = estimate_steps(asm, mesh, ARM, LAW["enf"], load, -1e-8)                            # 필요 없는 요소는 그대로
    assert small.mass_added == 0.0 and small.dt_s == pytest.approx(0.9 * solid_dt(1.0))
    every = estimate_steps(asm, mesh, ARM, LAW["enf"], load, 2e-7)                             # 양수: 모든 요소
    t_tape, t_film = 0.2 * math.sqrt(1.1e-9 / 80.0), solid_dt(0.2, 500.0, 0.4, 2.2e-9)
    total = ratio * arm + ((2e-7 / t_tape) ** 2 - 1) * tape + ((2e-7 / t_film) ** 2 - 1) * film
    assert every.mass_added == pytest.approx(total / (arm + tape + film), rel=1e-9) and every.dt_s == pytest.approx(1.8e-7)


STIFF_TAPE = CohesiveLaw(1.1e-9, ModeLaw(7e4, 15.0, 1.0), ModeLaw(7e4, 15.0, 1.0))
THIN_TAPE = setup("enf", tape_thickness_mm=0.05)


def test_hint_brings_the_steps_under_the_limit():
    """얇고 뻣뻣한 테이프: 테이프만 무거워져 질량은 0.7 %만 는다."""
    asm, mesh = THIN_TAPE
    load = plan_load(asm, ARM, 1.9)
    est = estimate_steps(asm, mesh, ARM, STIFF_TAPE, load)
    assert est.steps > 2_000_000 and est.part == "tape" and est.dt2ms_hint == -1.3e-8 and 0.0 < est.mass_added < 0.01
    after = estimate_steps(asm, mesh, ARM, STIFF_TAPE, load, est.dt2ms_hint)
    assert after.steps <= 2_000_000 and after.dt2ms_hint is None and after.mass_added == est.mass_added


def test_no_hint_when_it_would_add_too_much_mass():
    asm, mesh = BASE["enf"]
    est = estimate_steps(asm, mesh, ARM, LAW["enf"], plan_load(asm, ARM, 1.9, time_s=0.5))     # 팔 질량이 2배 넘게 는다
    assert est.steps > 2_000_000 and est.dt2ms_hint is None and est.mass_added == 0.0


# ---------------------------------------------------------------- 덱 점검

def issues(kind="dcb", *, base=None, arm=ARM, law=None, end=None, time_s=None, dt2ms=None):
    asm, mesh = base or BASE[kind]
    return deck_issues(asm, mesh, arm, law or LAW[kind], plan_load(asm, arm, END[kind] if end is None else end, time_s), dt2ms)


def test_beam_case_uses_the_assembly():
    d, e = beam_case(BASE["dcb"][0], ARM), beam_case(BASE["enf"][0], ARM)
    assert (d.kind, d.e_mpa, d.width_mm, d.arm_mm, d.tape_mm, d.crack_mm, d.bonded_mm, d.half_span_mm) == (
        "dcb", 70000.0, 25.0, 3.0, 0.2, 50.0, 90.0, 0.0)
    assert (e.kind, e.crack_mm, e.bonded_mm, e.half_span_mm) == ("enf", 35.0, 75.0, 50.0)


@pytest.mark.parametrize("kind", ["dcb", "enf"])
def test_defaults_have_nothing_to_report(kind):
    assert issues(kind) == ()


def errors_of(found):
    assert found and all(i.code is ErrorCode.INVALID_INPUT and i.severity == "error" for i in found)
    return [(i.path, i.message) for i in found]


@pytest.mark.parametrize(("law", "path", "text"), [
    (CohesiveLaw(1.1e-9, ModeLaw(7.7, 5.5, 0.5, 0.3), STRONG), "tape", "모드 I"),               # 탄성 에너지 > 파괴 에너지
    (CohesiveLaw(1.1e-9, SOFT, ModeLaw(80.0, 15.0, 1.0, 0.8)), "tape", "0.71875"),              # fg < 1 − T²t/(2·G·에너지)
    (CohesiveLaw(1.1e-9, dataclasses.replace(SOFT, strength_rate=0.1, edot_strength=1.0), STRONG), "tape", "속도 항"),
    (CohesiveLaw(1.1e-9, SOFT, dataclasses.replace(STRONG, energy_inf=2.0, edot_energy=1.0)), "tape", "속도 항"),
])
def test_law_errors(law, path, text):
    ((got, msg),) = errors_of(issues(law=law))
    assert got == path and text in msg.replace("0.7188", "0.71875")


def test_law_depends_on_the_tape_thickness_of_this_coupon():
    """같은 재료라도 두꺼운 테이프에서는 최대 응력까지의 탄성 에너지가 커져 성립하지 않는다."""
    law = CohesiveLaw(1.1e-9, SOFT, STRONG)
    assert issues(law=law) == ()
    thick = setup("dcb", tape_thickness_mm=0.6, length_mm=200.0)
    ((_, msg),) = errors_of(issues(base=thick, law=law))
    assert "모드 II" in msg and "0.6 mm" in msg


def test_other_errors():
    asm, mesh = BASE["dcb"]
    load = plan_load(asm, ARM, 15.0)
    ((path, msg),) = errors_of(deck_issues(asm, mesh, ARM, None, load))
    assert path == "tape.mode" and "cohesive" in msg
    for end in (0.0, -3.0, math.nan):
        ((path, msg),) = errors_of(issues(end=end))
        assert path == "load.end_mm" and f"{end:g} mm" in msg
    for time in (0.0, -1.0, math.inf):
        ((path, _),) = errors_of(issues(time_s=time))
        assert path == "load.time_s"
    ((path, _),) = errors_of(issues(dt2ms=math.nan))
    assert path == "load.dt2ms"
    broken = dataclasses.replace(mesh, checks=(*mesh.checks, CheckResult("aspect_ratio", False, 99.0, "<= 20", "")))
    ((path, msg),) = errors_of(deck_issues(asm, broken, ARM, LAW["dcb"], load))
    assert path == "mesh" and "aspect_ratio" in msg
    several = deck_issues(asm, broken, ARM, None, TapeLoad(0.0, 0.0, 0.0, 1e-3), 1e-7)
    assert [p for p, _ in errors_of(several)] == ["mesh", "load.end_mm", "load.time_s", "tape.mode"]


@pytest.mark.parametrize(("kind", "kw", "path", "texts"), [
    ("dcb", {"arm": dataclasses.replace(ARM, yield_mpa=None)}, "arm.yield", ("149 MPa", "항복 응력보다 낮은지")),
    ("dcb", {"arm": dataclasses.replace(ARM, yield_mpa=140.0)}, "arm.yield", ("149 MPa", "140 MPa", "4개로")),
    ("dcb", {"time_s": 0.02}, "load.time_s", ("0.02 s", "19.7배", "0.0304 s", "30배")),
    ("enf", {"time_s": 0.02}, "load.time_s", ("13.9배", "0.0217 s", "15배")),
    ("dcb", {"dt2ms": -2e-7}, "load.dt2ms", ("-2e-07 s", "늘어", "크기를 줄이세요")),
    ("dcb", {"dt2ms": 1.6e-7}, "load.dt2ms", ("양수", "음수로")),
    ("enf", {"time_s": 0.5}, "load.dt2ms", ("3,443,", "하중 시간을 0.0217 s로", "길이 방향 요소", "5% 넘게 늘어")),
    ("enf", {"base": THIN_TAPE, "law": STIFF_TAPE}, "load.dt2ms", ("3,838,", "팔을 두껍게", "-1.3e-08 s로", "0.7% 증가")),
    ("enf", {"end": 0.8}, "load.end_mm", ("0.8 mm", "자라지 않아")),
    ("dcb", {"end": 20.0}, "load.end_mm", ("20 mm", "끝까지", "90 mm")),
    ("dcb", {"base": setup("dcb", crack_length_mm=125.0), "end": 48.0}, "load.end_mm", ("0.42배", "46 mm 이하")),
])
def test_each_warning_names_the_value_and_the_change(kind, kw, path, texts):
    (issue, *more) = [i for i in issues(kind, **kw) if i.path == path]
    assert (issue.code, issue.severity) == (ErrorCode.INVALID_INPUT, "warning")
    assert all(t in issue.message for t in texts), issue.message


def test_advice_on_steps_really_reduces_them():
    """경고가 말하는 방법마다 스텝이 준다. 끝 변위는 하중 시간이 팔의 진동 주기로 정해져 스텝 수를 바꾸지 않는다."""
    def steps(end=15.0, time_s=None, elements=4, size=1.0, **coupon):
        asm, mesh = setup("dcb", jig=TapeStaticJig(mesh=TapeMeshSpec(size_x_mm=size, arm_elements=elements)),
                          **{"length_mm": 230.0, "crack_length_mm": 110.0, "arm_thickness_mm": 1.0, **coupon})
        load = plan_load(asm, ARM, end, time_s)
        (msg,) = [i.message for i in deck_issues(asm, mesh, ARM, LAW["dcb"], load) if i.path == "load.dt2ms"] or [""]
        return estimate_steps(asm, mesh, ARM, LAW["dcb"], load).steps, msg

    base, msg = steps()
    assert "4개에서 2개로" in msg and "팔을 두껍게 하거나 균열 길이를 줄이기" in msg and "DT2MS를" not in msg
    assert "요소 크기" not in msg and steps(size=2.0)[0] == base                                # 두께 방향 변이 더 짧다
    assert steps(elements=2)[0] < 0.6 * base and steps(arm_thickness_mm=1.5)[0] < 0.6 * base
    assert steps(crack_length_mm=90.0)[0] < 0.8 * base and steps(end=5.0)[0] == base
    assert "두께 방향" not in steps(elements=2)[1]                                              # 2개가 최소다
    long, msg = steps(time_s=2.0, elements=2, arm_thickness_mm=3.0)
    assert "하중 시간을 0.122 s로" in msg and "길이 방향 요소 크기를 1 mm보다" in msg and "팔을 두껍게" not in msg
    assert steps(time_s=0.122, elements=2, arm_thickness_mm=3.0) == (pytest.approx(0.061 * long, rel=1e-3), "")
    assert steps(time_s=2.0, elements=2, arm_thickness_mm=3.0, size=1.5)[0] < 0.75 * long


def test_allowed_values_just_inside_the_limits():
    assert issues(time_s=plan_load(BASE["dcb"][0], ARM, 15.0).time_s) == ()                    # 정확히 30배
    assert issues(dt2ms=-1.64e-7) == ()                                                        # 질량 증가 5 % 미만
    assert issues(dt2ms=0.0) == ()                                                             # 0 = 쓰지 않음
    four = setup("dcb", jig=TapeStaticJig(mesh=TapeMeshSpec(arm_elements=4)))
    (msg,) = [i.message for i in issues(base=four, arm=dataclasses.replace(ARM, yield_mpa=140.0))]
    assert "요소 수" not in msg                                                                # 이미 4개면 권하지 않는다


def test_element_length_rule():
    """권장 상한 = min((E·G/T²)^¼·h^¾/4, (1/λ)/1.5). 강한 접착제에서 1 mm 요소면 알리고, 권장값이면 조용하다."""
    case = beam_case(BASE["dcb"][0], ARM)
    strong = ModeLaw(5000.0, 60.0, 0.4, 0.1)
    damage = (70000.0 * 0.4 / 60.0 ** 2) ** 0.25 * 3.0 ** 0.75 / 4
    limit = element_length_limit(case, strong)
    assert limit == pytest.approx(damage) and limit < support_length(case, strong) / 1.5
    stiff = ModeLaw(1e5, 5.0, 1.0)
    assert element_length_limit(case, stiff) == pytest.approx(support_length(case, stiff) / 1.5)
    law = CohesiveLaw(1.1e-9, strong, STRONG)
    (issue,) = [i for i in issues(law=law, end=3.0) if i.path == "jig.mesh.size_x_mm"]
    assert "1 mm" in issue.message and "0.952 mm" in issue.message and "0.95 mm 이하로" in issue.message
    finer = setup("dcb", jig=TapeStaticJig(mesh=TapeMeshSpec(size_x_mm=0.95)))
    assert [i.path for i in issues(base=finer, law=law, end=3.0)] == []


def test_unsolved_preview_is_reported(monkeypatch):
    from ap_pkg_matfit.domain import tape_plan

    real = tape_plan.beam_curve
    monkeypatch.setattr(tape_plan, "beam_curve", lambda *a, **k: dataclasses.replace(real(*a, **k), converged=False))
    (issue,) = issues()
    assert issue.severity == "warning" and "참고용" in issue.message
