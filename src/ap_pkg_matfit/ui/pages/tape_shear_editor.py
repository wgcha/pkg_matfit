"""테이프 고속 전단 시험 레시피의 '지그·치수' 폼(`TapeShearEditor`, 계약 stage30-tape-shear §8). 노멀의 `TapeImpactEditor`와 같은 칸을 같은
순서로 두고 전단에서 정해진 네 칸(받침·팁의 앞뒤 위치, 팁의 재질, 지그 판의 고정 방법)만 뺐다. 지그 판이 서 있으므로 지그 판·구멍·시편의
"위치 b"는 "높이 위치"다(값 검사의 글과 같은 말).
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from PySide6.QtWidgets import QLabel, QWidget

from ap_pkg_matfit.application.dupont_layout import SHEAR
from ap_pkg_matfit.ui.pages import tape_impact_editor as normal
from ap_pkg_matfit.ui.pages.tape_impact_editor import TapeImpactEditor

FIXED = ("supports.offset_b_mm", "contacts.board", "tip.material", "tip.offset_b_mm")      # 한 가지 값만 받는 칸(화면에 없다)
HEIGHT = "높이 위치"
LABELS: Mapping[str, str] = {"supports.length_mm": "깊이", "jig_plate.offset_b_mm": HEIGHT, "specimen_offset_b_mm": HEIGHT}
GROUPS: dict[str, tuple[str, tuple[tuple[str, str, tuple[Any, ...]], ...]]] = {
    part: (title, tuple((key, LABELS.get(key, label), choices) for key, label, choices in rows if key not in FIXED))
    for part, (title, rows) in normal.GROUPS.items()}
BASE_HINT = ("위치 a는 가로, 높이 위치는 위가 +입니다. 받침은 스테이지 중심, 지그 판은 받침의 가운데, 구멍과 시편은 지그 판 중심, 팁은 "
             "시편 중심에서 잽니다. 앞뒤 자리는 창판 두께의 가운데가 팁의 축에 오게 자동으로 맞춥니다. 테이프와 창판의 치수는 시편 설계 "
             "탭에서 고칩니다.")
FRICTION_TIP = "팁과 창판 사이의 마찰입니다. 떨어진 창판이 지그 판에 닿을 때도 씁니다."


class TapeShearEditor(TapeImpactEditor):
    """쓰는 방법은 `TapeImpactEditor`와 같다."""
    dupont = SHEAR
    groups = GROUPS
    base_hint, friction_tip = BASE_HINT, FRICTION_TIP

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        label = self.opening.form.labelForField(self.opening.spins["offset_b_mm"])
        if isinstance(label, QLabel):
            label.setText(HEIGHT)


__all__ = ["BASE_HINT", "FIXED", "GROUPS", "TapeShearEditor"]
