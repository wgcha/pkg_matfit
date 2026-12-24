"""듀폰 지그 고속 케이스의 순수 변환(계약 stage28-tape-impact §8.1): 재료 필드·시편·시험 조건·하중 → 창판·테이프 법칙·계산기 입력.

덱 작성기·Mock·판정·화면의 어림이 같은 함수를 쓴다. 재료 필드는 `plastic_erosion@1` 결과(`MaterialState.materials`)의 이름이다.
"""
from __future__ import annotations

import math
from collections.abc import Mapping

from .cohesive import CohesiveLaw, law_from_fields
from .dupont_calc import ImpactCase
from .dupont_plate import plate_spring
from .dupont_spec import DupontSpec
from .errors import ErrorCode, MatfitError
from .specimens import ImpactorSpec
from .tape_frame import TapeFrame
from .tape_plan import ArmElastic
from .tests import IMPACTOR_PRESETS

CENTER_SHARE = 0.4                 # 창판 질량 가운데 팁과 함께 움직이는 가운데 몫(나머지는 가장자리)
PANEL_BEND = 0.0116                # 네 변을 받친 정사각 판의 가운데 처짐 = PANEL_BEND·P·a²/D


def laws_of(frame: TapeFrame, materials: Mapping[str, Mapping[str, float]]) -> tuple[ArmElastic, CohesiveLaw]:
    """{재료 이름: 필드}에서 이 시편의 창판과 테이프. 값이 없으면 INVALID_INPUT, 이 두께에서 성립하지 않는 법칙(두 방향
    가운데 하나라도)이면 NUMERICAL_FAILURE — 탐색이 나쁜 후보로 처리한다."""
    fields = materials.get(frame.panel_material, {})
    missing = [what for name, what in (("e", "탄성계수"), ("pr", "푸아송비"), ("ro", "밀도")) if name not in fields]
    if missing:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"창판 재료의 {'·'.join(missing)} 값이 없습니다 — 시편 설계 탭에서 넣으세요")
    panel = ArmElastic(fields["e"], fields["pr"], fields["ro"], fields.get("sigy"))
    law = law_from_fields(materials.get(frame.tape_material, {}))
    if law is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, "테이프 재료의 최대 응력과 파괴 에너지가 없습니다 — 시편 설계 탭에서 넣으세요")
    thickness = float(frame.tape_thickness_mm)
    for what, mode in (("두께 방향(모드 I)", law.mode1), ("전단 방향(모드 II)", law.mode2)):
        why = mode.issue(thickness)
        if why:
            raise MatfitError(ErrorCode.NUMERICAL_FAILURE, f"테이프 재료 {frame.tape_material!r}의 {what} 법칙이 두께 "
                                                           f"{thickness:g} mm에서 성립하지 않습니다: {why}")
    return panel, law


def _tip_give(tip: ImpactorSpec) -> float:
    """팁의 눌림 유연도 (1 − ν²)/E(강체는 0)."""
    if tip.material == "rigid":
        return 0.0
    preset = IMPACTOR_PRESETS.get(tip.material, (None, None))
    e, nu = (own if own is not None else known for own, known in zip((tip.e_mpa, tip.nu), preset))
    if e is None or nu is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, "팁 재질의 탄성계수와 푸아송비가 비어 있습니다 — 팁 칸에서 넣으세요")
    return (1.0 - nu ** 2) / e


def case_of(frame: TapeFrame, spec: DupontSpec, panel: ArmElastic, velocity: float, mass_t: float,
            end_time_s: float) -> ImpactCase:
    """시편·시험 조건·창판과 케이스의 하중(팁 속도 mm/s, 팁 질량 t, 종료 시간 s) → 계산기 입력."""
    weight = panel.rho * frame.panel_a_mm * frame.panel_b_mm * frame.panel_thickness_mm
    give = (1.0 - panel.nu ** 2) / panel.e_mpa
    bending = frame.panel_thickness_mm ** 3 / (12.0 * give)
    side = min(frame.tape_a_mm, frame.tape_b_mm) - frame.tape_width_mm          # 마주 보는 테이프 띠의 중심 간격(짧은 쪽)
    plate = plate_spring(frame, spec)
    return ImpactCase(
        tip_t=mass_t, center_t=CENTER_SHARE * weight, edge_t=(1.0 - CENTER_SHARE) * weight, plate_t=plate.mass_t,
        contact_stiffness=spec.tip.diameter_mm / (give + _tip_give(spec.tip.material)),            # 2·E*·반지름
        panel_stiffness=bending / (PANEL_BEND * side ** 2), plate_stiffness=plate.stiffness,
        area_mm2=frame.area_mm2, tape_mm=frame.tape_thickness_mm, velocity_mm_s=velocity, end_time_s=end_time_s)


def offset_note(spec: DupontSpec) -> str:
    """팁이나 시편이 가운데에서 벗어나 계산기가 부정확하면 알리는 글, 아니면 ""."""
    away = [f"{what} {distance:.3g} mm" for what, distance in (
        ("팁이 시편 가운데에서", math.hypot(spec.tip.offset_a_mm, spec.tip.offset_b_mm)),
        ("시편이 받침 가운데에서", math.hypot(spec.jig_plate.offset_a_mm + spec.specimen_offset_a_mm,
                                     spec.jig_plate.offset_b_mm + spec.specimen_offset_b_mm))) if distance > 1e-9]
    if not away:
        return ""
    return (f"{', '.join(away)} 벗어나 있어 테이프가 고르게 벌어진다고 보는 빠른 계산이 부정확합니다. 어림으로만 보고 정확한 값은 "
            "해석으로 확인하세요")


__all__ = ["case_of", "laws_of", "offset_note"]
