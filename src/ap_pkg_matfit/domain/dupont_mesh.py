"""테이프 고속 시험(듀폰 지그)의 육면체 메쉬와 검사, 만들기 전 요소 수 어림(계약 stage28-tape-impact §6). 순수 계산, 결정적.

창판 → 테이프 → 지그 판은 `build_stack` 하나로 쌓아 테이프 위아래 절점을 두 판과 나눠 쓴다. 원형 구멍 둘레는 `opening_mesh`의
고리가 채운다. 받침과 팁은 따로 만들고 접촉으로 잇는다. 대칭은 쓰지 않는다(전체 모델). 만드는 일은 방향이 다른 시험과 함께 쓰는
`dupont_stack`이 한다.
파트·절점·요소의 순서: 받침 왼쪽·오른쪽, 지그 판, 창판, 테이프, 팁. 테이프의 절점은 모두 두 판의 절점이다.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

from .chit_spec import IdPlan
from .dupont_spec import DupontAssembly, DupontSpec
from .dupont_stack import (
    MID_FIXTURE_OFFSET,
    N_CONTACTS,
    N_SETS,
    PARTS,
    SET_PANEL_TOP,
    SET_PLATE_BOTTOM,
    SET_PLATE_SEAT,
    SET_RIG_MOUNT,
    SET_SENSOR_PARTS,
    SET_SUPPORT_BOTTOM,
    SET_SUPPORT_TOP,
    SET_TAPE_PAIRS,
    SET_TIP_FRONT,
    SET_TIP_HISTORY,
    JigPose,
    id_counts,
    stack_mesh,
)
from .mesh import MeshResult
from .rig import IdUse, RigPart
from .rig_blocks import tip_mesh_plan
from .tape_frame import TapeFrame

_TOL = 1e-9


def _same(points: np.ndarray) -> np.ndarray:
    return points


# 지그 판을 받침 위에 눕힌다: 눕힌 좌표가 그대로 정준 좌표다
_LYING = JigPose(_same, _same, "bottom", (
    ("support_bottom", "support_bottom", SET_SUPPORT_BOTTOM), ("support_top", "support_seat", SET_SUPPORT_TOP),
    ("plate_seat", "plate_seat", SET_PLATE_SEAT), ("plate_bottom", "plate_bottom", SET_PLATE_BOTTOM),
    ("panel_top", "panel_top", SET_PANEL_TOP), ("tip_front", "tip_front", SET_TIP_FRONT)))


def element_estimate(frame: TapeFrame, spec: DupontSpec) -> dict[str, float]:
    """메쉬를 만들지 않고 어림한 요소 수: 그 수를 정하는 메쉬 칸 → 요소 수. 격자를 끊는 자리마다 더해지는 몇 줄은 빼고 뚫린 자리는
    찬 것으로 센다. 값은 모두 범위 안이어야 한다."""
    m, plate, sup, tip = spec.mesh, spec.jig_plate, spec.supports, spec.tip
    strip = m.tape_width_elements * _cells(frame.tape_width_mm / m.tape_width_elements, m.metal_size_mm)

    def lines(length: float) -> int:            # 테이프 띠 둘이 지나가는 방향의 칸 수
        return _cells(max(length - 2.0 * frame.tape_width_mm, 0.0), m.metal_size_mm) + 2 * strip

    na, nb = lines(frame.tape_a_mm), lines(frame.tape_b_mm)
    tip_plan = tip_mesh_plan(tip.diameter_mm, tip.length_mm, tip.cap_radius_mm, m.tip_spec())
    return {
        "metal_size_mm": float(m.plate_layers * lines(plate.size_a_mm) * lines(plate.size_b_mm)
                               + m.panel_layers * lines(frame.panel_a_mm) * lines(frame.panel_b_mm)),
        "tape_width_elements": float(na * nb - (na - 2 * strip) * (nb - 2 * strip)),
        "support_size_mm": 2.0 * math.prod(_cells(v, m.support_size_mm)
                                           for v in (sup.thickness_mm, sup.width_mm, sup.length_mm)),
        "tip_axial_size_mm": float(tip_plan.elements)}


def _cells(length: float, size: float) -> int:
    return max(1, math.ceil(length / size - _TOL))


def mesh_dupont(asm: DupontAssembly, ids: IdPlan, rig_use: Sequence[IdUse], rig_parts: Sequence[RigPart]
                ) -> tuple[MeshResult, IdPlan]:
    """조립 형상 → (검사를 담은 메쉬, 확정 ID 계획). `rig_parts`는 시험기 고정 파트다(겹침 검사). 요소 수는 `dupont_geometry.check`가
    먼저 막는다. `tape_pairs`는 테이프 네 띠의 가운데마다 (창판 절점, 지그 판 절점)을 차례로 담는다."""
    return stack_mesh(asm, _LYING, ids, rig_use, rig_parts)


__all__ = ["MID_FIXTURE_OFFSET", "N_CONTACTS", "N_SETS", "PARTS", "SET_PANEL_TOP", "SET_PLATE_BOTTOM",
           "SET_PLATE_SEAT", "SET_RIG_MOUNT", "SET_SENSOR_PARTS", "SET_SUPPORT_BOTTOM", "SET_SUPPORT_TOP",
           "SET_TAPE_PAIRS", "SET_TIP_FRONT", "SET_TIP_HISTORY", "element_estimate", "id_counts", "mesh_dupont"]
