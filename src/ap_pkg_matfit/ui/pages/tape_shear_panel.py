"""테이프 고속 전단 시험 탭(`TapeShearPanel`, 계약 stage30-tape-shear §8): 듀폰 지그를 세워 창판의 윗변을 때리는 시험의 시험 레시피.

하위 탭·단추·흐름은 노멀 탭(`TapeImpactPanel`)과 같고 지그·치수 폼, 도식, 어림 줄의 계산만 다르다.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ap_pkg_matfit.application.dupont_layout import SHEAR
from ap_pkg_matfit.ui.pages import tape_impact_panel as normal
from ap_pkg_matfit.ui.pages.tape_impact_panel import TapeImpactPanel
from ap_pkg_matfit.ui.pages.tape_shear_editor import TapeShearEditor
from ap_pkg_matfit.ui.tape_impact_model import LoadEstimate
from ap_pkg_matfit.ui.tape_shear_diagram import TapeShearDiagram
from ap_pkg_matfit.ui.tape_shear_model import estimate

FIXES: Mapping[str, tuple[str | None, str | None, str]] = {
    **normal.FIXES,
    "penetration": ("jig", "supports.span_mm", "부품이 겹친 채 시작합니다 — 받침 중심 간격과 팁 지름, 위치를 확인하세요."),
}


class TapeShearPanel(TapeImpactPanel):
    """방법·대상 시험 탭(테이프 고속 전단)."""
    fixes = FIXES
    dupont = SHEAR
    editor_type, diagram_type = TapeShearEditor, TapeShearDiagram

    def first_targets(self, packages: Sequence[Any]) -> Sequence[Any]:
        """창판을 벗어나게 붙인 전단용 시편이 있으면 그것만 처음에 켠다(나머지는 사람이 켠다)."""
        return [p for p in packages if p.frame.panel_shift_b_mm] or packages

    def load_estimate(self, *load: Any) -> LoadEstimate:
        return estimate(*load)


__all__ = ["FIXES", "TapeShearPanel"]
