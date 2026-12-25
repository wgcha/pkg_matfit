"""듀폰 지그 고속 전단 케이스의 순수 변환과 하중 경고(계약 stage30-tape-shear §5·§6): 시편·시험 조건·재료·하중 → 계산기 입력,
판정·추정 방법, 실행 직전 경고.

재료 필드 → 창판·테이프 법칙은 두께 방향 시험과 같은 `dupont_case.laws_of`를 쓴다. 정준 좌표에서 n이 위(팁 쪽)이고 시편의 세로 b가 n을
따라 선다.
"""
from __future__ import annotations

import math

import numpy as np

from .cohesive import CohesiveLaw, ModeLaw
from .dupont_calc import ENERGY_MARGIN
from .dupont_identify import Reading
from .dupont_shear_calc import ShearCase, rough_solver, simulate
from .dupont_shear_geometry import travel_room
from .dupont_shear_spec import ShearAssembly
from .dupont_spec import DupontSpec
from .errors import ErrorCode, Issue
from .lowpass import lowpass, window_s
from .opening import Opening
from .tape_frame import TapeFrame
from .tape_plan import ArmElastic, _round

LOWPASS_HZ = 5000.0                # 지그의 울림(24 ~ 30 kHz)을 지우고 견준다. 목적함수 `tape_shear_v1`과 같은 값
STRENGTH_CAUTION = 0.1             # 강도 쪽 민감도가 이보다 작으면 추정한 강도가 부정확하다
PULSE_SENSE = 0.6                  # `judge`의 강도 민감도 ÷ `reads_both`의 사각 펄스 식(예시 조건 3,000개에서 문턱 근처의 가운데 값 0.57)
LEFT_LOAD = 0.1                    # 거른 하중이 끝에 이 몫보다 많이 남으면 떨어지지 않은 것으로 본다
PEEL_LIMIT = 0.05                  # 벌리는 일 ÷ 미끄러뜨리는 일이 이보다 크면 알린다
SIDE_STRIPS = 4                    # 옆 띠를 높이로 나누는 수

SHEAR_READING = Reading(simulate, LOWPASS_HZ, "속도나 질량을 올리세요", STRENGTH_CAUTION, ("미끄러짐", "미끄러져"), many_valleys=True,
                        rough=rough_solver)


def _strips(frame: TapeFrame) -> tuple[tuple[float, float], ...]:
    """위 띠, 옆 띠(좌우 합) `SIDE_STRIPS`개, 아래 띠의 (창판 무게중심에서 잰 높이, 넓이)."""
    a, b, w, low = frame.tape_a_mm, frame.tape_b_mm, frame.tape_width_mm, frame.panel_shift_b_mm
    part = (b - 2.0 * w) / SIDE_STRIPS
    ends = (b - w) / 2.0
    sides = tuple((b / 2.0 - w - part * (i + 0.5) - low, 2.0 * w * part) for i in range(SIDE_STRIPS))
    return ((ends - low, a * w), *sides, (-ends - low, a * w))


def _edge_stiffness(frame: TapeFrame, panel: ArmElastic, tip_mm: float) -> float:
    """창판 두께를 다 누르는 평평한 팁–창판 윗변의 강성. 팁이 창판만큼 넓으면 식이 0에 다가가므로 창판이 고르게 눌리는 값의 두 배에서
    멈춘다."""
    wide = frame.panel_a_mm
    column = (frame.panel_b_mm / 2.0 + frame.panel_shift_b_mm) / wide       # 윗변에서 테이프 중심까지 ÷ 창판 가로
    give = column + 0.5 * math.log(wide / min(tip_mm, wide)) - 0.25
    return panel.e_mpa * frame.panel_thickness_mm / max(give, 0.5 * column)


def _hole_area(o: Opening) -> float:
    return math.pi * o.diameter_mm ** 2 / 4.0 if o.shape == "circle" else o.size_a_mm * o.size_b_mm


def case_of(frame: TapeFrame, spec: DupontSpec, panel: ArmElastic, mode1: ModeLaw, velocity: float, mass_t: float,
            end_time_s: float) -> ShearCase:
    """시편·시험 조건·창판·두께 방향의 법칙과 케이스의 하중(팁 속도 mm/s, 팁 질량 t, 종료 시간 s) → 계산기 입력. 지그는 받침이 축
    방향으로 눌리는 한 줄 식이다."""
    s, p, thick = spec.supports, spec.jig_plate, frame.panel_thickness_mm
    weight = panel.rho * frame.panel_a_mm * frame.panel_b_mm * thick
    foot = 2.0 * s.width_mm * s.length_mm                                    # 받침 둘의 단면
    plate = p.material.rho * p.thickness_mm * (p.size_a_mm * p.size_b_mm - _hole_area(p.opening))
    radius = spec.tip.cap_radius_mm
    dome = None if radius is None else 4.0 / 3.0 * panel.e_mpa / (1.0 - panel.nu ** 2) * math.sqrt(radius)
    return ShearCase(
        tip_t=mass_t, panel_t=weight, panel_inertia=weight * (frame.panel_b_mm ** 2 + thick ** 2) / 12.0,
        jig_t=plate + s.material.rho * foot * s.thickness_mm / 3.0,
        contact_stiffness=_edge_stiffness(frame, panel, spec.tip.diameter_mm), dome_stiffness=dome,
        jig_stiffness=s.material.e_mpa * foot / s.thickness_mm, strips=_strips(frame),
        lever_mm=(thick + frame.tape_thickness_mm) / 2.0, tape_mm=frame.tape_thickness_mm, mode1=mode1,
        velocity_mm_s=velocity, end_time_s=end_time_s)


def reads_both(time: np.ndarray, force: np.ndarray, velocity: float, mass_t: float, end_time_s: float) -> bool:
    """이 곡선 하나로 전단 강도와 파괴 에너지를 모두 "주의" 없이 추정할 수 있는가. 처음 속도를 고를 때 쓰는 싼 어림이라 계산기로 풀지
    않고 거른 곡선의 모양만 본다(계약 §6.3).

    - 에너지: 테이프가 떨어지고(끝에 하중이 남지 않음) 충격량이 테이프를 다 떼는 에너지의 `ENERGY_MARGIN`배를 가진 팁이 잃는 양을 넘지 않는다.
    - 강도: 충격량이 같을 때 강도가 바꾸는 것은 하중이 걸린 시간뿐이라, 그 시간이 거르는 창보다 짧으면 거른 곡선에 남지 않는다. 같은
      충격량의 사각 펄스를 거른 것으로 보고 민감도(`judge`와 같은 뜻)를 어림한다."""
    seen = lowpass(time, force, LOWPASS_HZ)
    top, window = float(seen.max()), window_s(LOWPASS_HZ)
    impulse = float(((force[1:] + force[:-1]) / 2.0 * np.diff(time)).sum())
    if not (top > 0.0 and impulse > window * top) or seen[-1] > LEFT_LOAD * top:
        return False
    if impulse > (1.0 - math.sqrt(1.0 - 1.0 / ENERGY_MARGIN)) * mass_t * velocity:
        return False
    lasted = impulse / top                                                  # 거른 하중이 걸린 시간
    beyond = 1.0 - (window / lasted) ** 2                                   # 그 가운데 거르는 창이 만들지 않은 몫
    return PULSE_SENSE * math.sqrt(lasted / end_time_s * beyond * (2.0 + beyond)) >= STRENGTH_CAUTION


def offset_note(spec: DupontSpec) -> str:
    """팁이나 시편이 옆(a)으로 벗어나 계산기가 부정확하면 알리는 글, 아니면 ""."""
    away = [f"{what} 옆으로 {abs(distance):.3g} mm" for what, distance in (
        ("팁이 시편 가운데에서", spec.tip.offset_a_mm),
        ("시편이 받침 가운데에서", spec.jig_plate.offset_a_mm + spec.specimen_offset_a_mm)) if abs(distance) > 1e-9]
    if not away:
        return ""
    return (f"{', '.join(away)} 벗어나 있어 테이프가 고르게 미끄러진다고 보는 빠른 계산이 부정확합니다. 어림으로만 보고 정확한 값은 "
            "해석으로 확인하세요")


# ---------------------------------------------------------------- 하중 경고

def _warn(path: str, msg: str) -> Issue:
    return Issue(ErrorCode.INVALID_INPUT, path, msg, "warning")


def load_issues(asm: ShearAssembly, panel: ArmElastic, law: CohesiveLaw, *, velocity: float, mass_t: float,
                end_time_s: float, rated: bool) -> tuple[Issue, ...]:
    """하중과 재료가 정해져야 볼 수 있는 경고. `velocity` mm/s, `rated` = 속도 항을 켜는 단계. 빠른 계산을 하지 못하면 MatfitError."""
    out = []
    (rise, first), travel = travel_room(asm.frame, asm.spec), velocity * end_time_s
    if travel >= rise:
        until = _round(rise / velocity * (1.0 - 1e-6), math.floor)
        out.append(_warn("load.end_time", f"끝 시간까지 팁이 최대 {travel:.3g} mm 내려가 {rise:.3g} mm 아래의 {first}에 닿을 수 있습니다 — "
                                          f"끝 시간을 {until:g} s 이하로 줄이세요"))
    case = case_of(asm.frame, asm.spec, panel, law.mode1, velocity, mass_t, end_time_s)
    curve, mode = simulate(case, law.mode2, rated=rated), law.mode2
    fast = rated and mode.energy_inf is not None
    toughness = mode.energy_at(curve.rate if rated else None)
    if fast and curve.rate is None:                             # 속도를 모르면 고속 값과 정적 값 가운데 큰 쪽
        toughness = max(mode.energy, mode.energy_inf)  # type: ignore[type-var]
    need = toughness * case.area_mm2
    if case.energy_mj < ENERGY_MARGIN * need:
        mass = _round(2.0 * ENERGY_MARGIN * need / velocity ** 2, math.ceil)
        out.append(_warn("load.mass", f"충격 에너지({case.energy_mj:.4g} mJ)가 테이프를 다 떼는 데 드는 에너지({need:.4g} mJ)의 "
                                      f"{ENERGY_MARGIN:g}배보다 작아 떨어지지 않을 수 있습니다 — 다 떼려면 이 속도에서 질량을 {mass:g} t"
                                      f"({mass * 1e6:g} g) 이상으로 하세요. 떨어지지 않은 시험도 쓸 수 있지만 "
                                      f"{'고속 ' if fast else ''}파괴에너지 II는 정하기 어렵습니다"))
    elif curve.break_time is None:
        out.append(_warn("load.end_time", f"끝 시간 {end_time_s:g} s까지 테이프가 떨어지지 않습니다 — 끝 시간을 늘리세요"))
    if curve.peel_share > PEEL_LIMIT:
        out.append(_warn("frame.panel_thickness_mm", f"테이프가 벌어지는 비율이 {100 * curve.peel_share:.0f} %라 전단 값이 낮게 나올 수 "
                                                     "있습니다 — 창판을 얇게 하세요"))
    return tuple(out)


__all__ = ["LOWPASS_HZ", "SHEAR_READING", "case_of", "load_issues", "offset_note", "reads_both"]
