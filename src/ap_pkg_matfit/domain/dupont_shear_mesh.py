"""테이프 고속 전단 시험(세운 듀폰 지그)의 메쉬(계약 stage30-tape-shear §5). 순수 계산, 결정적.

노멀의 메쉬를 돌려 쓴다: 눕힌 좌표 (n′, a′, b′)에서 창판 → 테이프 → 지그 판을 쌓고 n = b′, a = a′, b = −n′로 세운다. 파트의 순서와
번호, 검사는 노멀과 같다. 새 면 세트는 팁이 때리는 창판 윗변의 옆면 `panel_edge` 하나다.
"""
from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from .chit_spec import IdPlan
from .dupont_shear_spec import ShearAssembly
from .dupont_stack import (
    N_SETS, SET_PANEL_TOP, SET_PLATE_BOTTOM, SET_PLATE_SEAT, SET_SUPPORT_BOTTOM, SET_SUPPORT_TOP, SET_TIP_FRONT, JigPose,
    stack_mesh,
)
from .mesh import MeshResult
from .rig import IdUse, RigPart

SET_PANEL_EDGE = N_SETS                 # 노멀이 쓰는 번호 다음


def _lay(points: np.ndarray) -> np.ndarray:
    """정준 (n, a, b) → 눕힌 (n′, a′, b′) = (−b, a, n)."""
    return points[..., [2, 1, 0]] * (-1.0, 1.0, 1.0) + 0.0      # −0.0을 0.0으로


def _place(points: np.ndarray) -> np.ndarray:
    return points[..., [2, 1, 0]] * (1.0, 1.0, -1.0) + 0.0


# 면 세트: 받침 밑면 ↔ 스테이지, 받침 앞면 ↔ 지그 판 뒷면, 지그 판 앞면 ↔ 창판 뒷면, 팁 ↔ 창판 윗변
_STANDING = JigPose(_lay, _place, "top", (
    ("support_bottom", "support_bottom", SET_SUPPORT_BOTTOM), ("support_front", "support_seat", SET_SUPPORT_TOP),
    ("plate_seat", "plate_seat", SET_PLATE_SEAT), ("plate_front", "plate_bottom", SET_PLATE_BOTTOM),
    ("panel_back", "panel_top", SET_PANEL_TOP), ("tip_front", "tip_front", SET_TIP_FRONT),
    ("panel_edge", "panel_edge", SET_PANEL_EDGE)))


def mesh_dupont_shear(asm: ShearAssembly, ids: IdPlan, rig_use: Sequence[IdUse], rig_parts: Sequence[RigPart]
                      ) -> tuple[MeshResult, IdPlan]:
    """조립 형상 → (검사를 담은 메쉬, 확정 ID 계획). 인자와 결과는 노멀의 `mesh_dupont`과 같다. `tape_pairs`의 네 띠는 왼쪽, 오른쪽,
    아래, 위 순이다."""
    return stack_mesh(asm, _STANDING, ids, rig_use, rig_parts)


__all__ = ["SET_PANEL_EDGE", "mesh_dupont_shear"]
