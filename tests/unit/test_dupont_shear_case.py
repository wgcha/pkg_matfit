"""듀폰 지그 고속 전단 케이스의 변환·판정·추정·하중 경고(계약 stage30-tape-shear §5·§6). 치수·재료는 모두 일반 예시값이다."""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from ap_pkg_matfit.domain.cohesive import CohesiveLaw, ModeLaw
from ap_pkg_matfit.domain.dupont_identify import RATED, STATIC, estimate, judge
from ap_pkg_matfit.domain.dupont_shear_calc import ShearCase, simulate
from ap_pkg_matfit.domain.dupont_shear_case import SHEAR_READING, case_of, load_issues, offset_note
from ap_pkg_matfit.domain.dupont_shear_spec import default_shear_spec
from ap_pkg_matfit.domain.opening import Opening
from ap_pkg_matfit.domain.tape_frame import new_frame
from ap_pkg_matfit.domain.tape_plan import ArmElastic

SPEC = default_shear_spec()
FRAME = replace(new_frame(), tape_a_mm=23.0, tape_b_mm=23.0, panel_shift_b_mm=5.0)
PANEL = ArmElastic(7.0e4, 0.33, 2.7e-9)
EXAMPLE = CohesiveLaw(1.2e-9, ModeLaw(200.0, 3.0, 0.15, 0.0, 0.3, 2.0, 0.25, 2.0),
                      ModeLaw(200.0 / 2.8, 6.0, 0.5, 0.0, 0.6, 2.0, 0.75, 2.0))


def tip(radius: float | None = None, diameter: float = 20.0):
    return replace(SPEC, tip=replace(SPEC.tip, diameter_mm=diameter, cap_radius_mm=radius))


def hit(velocity: float, spec=SPEC, frame=FRAME, mass_t: float = 2.0e-4, end_s: float = 1.0e-3) -> ShearCase:
    return case_of(frame, spec, PANEL, EXAMPLE.mode1, velocity, mass_t, end_s)


# ---------------------------------------------------------------- 형상 → 계산기 입력

def test_default_layout_becomes_masses_and_springs():
    case = hit(2000.0)
    assert (case.tip_t, case.velocity_mm_s, case.end_time_s) == (2e-4, 2000.0, 1e-3)
    assert (case.tape_mm, case.mode1) == (0.1, EXAMPLE.mode1)
    assert case.lever_mm == pytest.approx(1.55) and case.dome_stiffness is None
    assert case.panel_t == pytest.approx(9.9225e-6) and case.panel_inertia == pytest.approx(9.9225e-6 * 1234 / 12)
    # 지그: 2·E·폭·깊이/높이, 판 + 받침 둘/3 → 27.8 kHz
    assert case.jig_stiffness == pytest.approx(5.108e6, rel=1e-3) and case.jig_t == pytest.approx(1.673e-4, rel=1e-3)
    assert (case.jig_stiffness / case.jig_t) ** 0.5 / 6283.2 == pytest.approx(27.8, abs=0.1)
    rect = replace(SPEC, jig_plate=replace(SPEC.jig_plate, opening=Opening("rect", size_a_mm=10.0, size_b_mm=12.0)))
    assert hit(2000.0, rect).jig_t - case.jig_t == pytest.approx(7.85e-9 * 5.0 * (np.pi * 15.0 ** 2 / 4 - 120.0))


@pytest.mark.parametrize("frame", [FRAME, replace(FRAME, tape_a_mm=30.0, tape_width_mm=3.0, panel_shift_b_mm=-2.0)])
def test_strips_are_the_tape(frame):
    """띠의 넓이 합 = 테이프 넓이, 넓이의 중심 = 창판 중심에서 벗어난 거리만큼 아래, 관성 = 사각 테두리의 식."""
    y, area = np.array(hit(2000.0, frame=frame).strips).T
    a, b, w = frame.tape_a_mm, frame.tape_b_mm, frame.tape_width_mm
    assert area.sum() == pytest.approx(frame.area_mm2) and y @ area / area.sum() == pytest.approx(-frame.panel_shift_b_mm)
    second = (a * b ** 3 - (a - 2 * w) * (b - 2 * w) ** 3) / 12
    assert area @ (y + frame.panel_shift_b_mm) ** 2 == pytest.approx(second, rel=0.04)


@pytest.mark.parametrize(("diameter", "shift", "want"), [(20.0, 5.0, 1.460), (10.0, 5.0, 0.931), (20.0, 0.0, 1.934)])
def test_the_edge_stiffness_follows_the_plane_stress_solution(diameter, shift, want):
    """`want` = 평면응력 유한요소의 강성 ÷ (탄성계수 × 두께)."""
    got = hit(2000.0, tip(diameter=diameter), replace(FRAME, panel_shift_b_mm=shift)).contact_stiffness
    assert got / (7.0e4 * 3.0) == pytest.approx(want, rel=0.1)


def test_wide_panels_and_tips_keep_a_finite_stiffness():
    wide = replace(FRAME, panel_a_mm=120.0)
    found = [hit(2000.0, tip(diameter=d), wide).contact_stiffness for d in (20.0, 60.0, 119.0, 120.0, 200.0)]
    assert found == sorted(found) and 0 < found[-1] < 7.0e4 * 3.0 * 2 * 120.0 / 22.5 * 1.001


def test_a_round_tip_is_softer():
    assert hit(2000.0, tip(50.0)).dome_stiffness == pytest.approx(4 / 3 * 7.0e4 / (1 - 0.33 ** 2) * 50.0 ** 0.5)
    rates = [simulate(hit(2000.0, tip(r)), EXAMPLE.mode2, rated=False).rate for r in (10.0, 50.0, 200.0, None)]
    assert rates == sorted(rates)


def test_only_a_sideways_offset_is_noted():
    assert offset_note(SPEC) == ""                           # 판과 시편을 위로 올린 거리는 계산기가 담는다
    assert "팁이 시편 가운데에서 옆으로 3 mm 벗어나" in offset_note(replace(SPEC, tip=replace(SPEC.tip, offset_a_mm=-3.0)))
    assert "시편이 받침 가운데에서 옆으로 1 mm" in offset_note(replace(SPEC, specimen_offset_a_mm=1.0))


# ---------------------------------------------------------------- 판정(계약 §6.3의 표)

# 속도, 속도 항 → 민감도(강도, 에너지), 판정
TABLE = {(1000.0, False): ((0.27, 0.69), ("yes", "caution")), (2000.0, False): ((0.14, 0.35), ("yes", "yes")),
         (3000.0, False): ((0.05, 0.21), ("caution", "yes")), (1000.0, True): ((0.95, 1.23), ("yes", "caution")),
         (2000.0, True): ((0.05, 0.25), ("caution", "yes")), (3000.0, True): ((0.02, 0.25), ("caution", "yes"))}


@pytest.mark.parametrize(("velocity", "rated"), TABLE)
def test_judgement_table(velocity, rated):
    senses, levels = TABLE[velocity, rated]
    found = judge(hit(velocity), EXAMPLE.mode2, rated=rated, how=SHEAR_READING)
    assert [s.rms for s in found.senses] == pytest.approx(senses, rel=0.15, abs=0.01)
    assert found.levels == tuple(zip(RATED if rated else STATIC, levels))
    if levels[0] == "caution":
        assert "더 느린 속도의 곡선으로 추정하세요" in found.notes[0][1]


def test_the_reasons_speak_of_sliding():
    weak = judge(hit(300.0), EXAMPLE.mode2, rated=False, how=SHEAR_READING)
    assert weak.levels[1] == ("energy", "no") and "파단 미끄러짐의" in dict(weak.notes)["energy"]
    mixed = judge(hit(500.0, mass_t=5.0e-4), EXAMPLE.mode2, rated=True, how=SHEAR_READING)
    assert mixed.levels[1] == ("energy_inf", "no")
    assert "따로 정하기 어렵습니다. 속도나 질량을 올리세요" in dict(mixed.notes)["energy_inf"]


# ---------------------------------------------------------------- 추정

def measured(case: ShearCase, law: ModeLaw, seed: int, rated: bool):
    """계산기 곡선 + 최대 하중의 1 % 잡음. 닿기 50 µs 전부터 잰다."""
    curve = simulate(case, law, rated=rated)
    t = np.linspace(-5.0e-5, case.end_time_s, 1051)
    y = np.interp(t, curve.time, curve.force)
    return t, y + np.random.default_rng(seed).normal(0.0, 0.01 * y.max(), t.size)


@pytest.mark.parametrize("radius", [None, 50.0])
@pytest.mark.parametrize(("velocity", "rated"), TABLE)
def test_both_values_come_back(velocity, rated, radius):
    case, law, keys = hit(velocity, tip(radius)), EXAMPLE.mode2, RATED if rated else STATIC
    for seed in range(2):
        found = estimate(case, law, *measured(case, law, seed, rated), keys, SHEAR_READING)
        value = {name: v / getattr(law, name) for name, v in found.values}
        assert value[keys[0]] == pytest.approx(1.0, abs=0.10) and value[keys[1]] == pytest.approx(1.0, abs=0.05)
        assert found.error < 0.015 and not found.reference_only


def test_a_wrong_ringing_of_the_jig_does_not_move_the_values():
    """데이터의 지그가 계산기보다 18 % 낮게 울려도 거르면 곡선이 맞고 두 값이 그대로다. 거르지 않으면 곡선이 맞지 않는다."""
    case, law = hit(1000.0), EXAMPLE.mode2
    data = measured(replace(case, jig_t=case.jig_t * 1.5), law, 0, False)
    as_is = replace(SHEAR_READING, lowpass_hz=0.0)
    smooth, raw = (estimate(case, law, *data, STATIC, how) for how in (SHEAR_READING, as_is))
    assert [v / getattr(law, name) for name, v in smooth.values] == pytest.approx([1.0, 1.0], abs=0.03)
    assert smooth.error < 0.01 and raw.reference_only


# ---------------------------------------------------------------- 하중 경고

def warnings(*, velocity=2000.0, mass_t=2.0e-4, end_time_s=1.0e-3, rated=False, frame=FRAME, spec=SPEC) -> dict[str, str]:
    """경고의 (칸, 글). 처음 배치는 창판 윗변이 지그 판 윗변보다 10.5 mm 높다."""
    asm = SimpleNamespace(frame=frame, spec=spec)
    found = load_issues(asm, PANEL, EXAMPLE, velocity=velocity, mass_t=mass_t, end_time_s=end_time_s, rated=rated)
    assert all(i.severity == "warning" for i in found)
    return {i.path: i.message for i in found}


def test_default_load_has_no_warning():
    assert warnings() == {} and warnings(velocity=3000.0, rated=True) == {}


def test_the_tip_may_reach_the_jig():
    assert warnings(velocity=3000.0, end_time_s=3.4e-3) == {}
    text = warnings(velocity=3000.0, end_time_s=4.0e-3)["load.end_time"]
    assert "최대 12 mm 내려가 10.5 mm 아래의 지그에 닿을 수 있습니다" in text and "0.0034 s 이하로 줄이세요" in text


def test_the_tip_may_reach_a_tall_support_first():
    """받침 윗변 52, 창판 윗변 57.5: 팁의 길에 있는 받침은 5.5 mm 아래, 옆으로 비킨 받침이면 지그 판이 10.5 mm 아래다."""
    def text(span: float, end_time_s: float):
        spec = replace(SPEC, supports=replace(SPEC.supports, thickness_mm=52.0, span_mm=span))
        return warnings(velocity=3000.0, end_time_s=end_time_s, spec=spec).get("load.end_time")

    told = text(30.0, 2.5e-3)
    assert "최대 7.5 mm 내려가 5.5 mm 아래의 받침에 닿을 수 있습니다" in told and "0.0018 s 이하로 줄이세요" in told
    assert text(30.0, 1.8e-3) is None and text(50.0, 2.5e-3) is None


def test_a_weak_or_short_hit_is_told():
    text = warnings(velocity=1000.0)["load.mass"]            # ½mv² 100 mJ, 1.5·G2C·168 mm² = 126 mJ
    assert "(84 mJ)의 1.5배보다 작아" in text and "0.00026 t(260 g) 이상" in text
    assert warnings(velocity=1000.0, mass_t=2.6e-4) == {}
    assert "고속 파괴에너지 II" in warnings(velocity=1000.0, rated=True)["load.mass"]
    assert "떨어지지 않습니다 — 끝 시간을 늘리세요" in warnings(end_time_s=8.0e-5)["load.end_time"]


def test_a_thick_panel_opens_the_tape():
    thick = replace(FRAME, panel_thickness_mm=10.0)
    text = warnings(velocity=1000.0, frame=thick)["frame.panel_thickness_mm"]
    assert "벌어지는 비율이 7 %라" in text and "창판을 얇게 하세요" in text
