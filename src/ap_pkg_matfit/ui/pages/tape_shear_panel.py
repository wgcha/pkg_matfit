"""테이프 고속 전단 시험 탭(`TapeShearPanel`, 계약 stage30-tape-shear §8): 듀폰 지그를 세워 창판의 윗변을 때리는 시험의 시험 레시피.

하위 탭·단추·흐름은 노멀 탭(`TapeImpactPanel`)과 같고 지그·치수 폼, 도식, 어림 줄의 계산만 다르다.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from ap_pkg_matfit.application.dupont_layout import SHEAR
from ap_pkg_matfit.domain.dupont_shear_geometry import MAKE_FRAME, MIN_RISE_MM, suits
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.pages import tape_impact_panel as normal
from ap_pkg_matfit.ui.pages.recipe_steps import TODO
from ap_pkg_matfit.ui.pages.tape_impact_panel import TapeImpactPanel
from ap_pkg_matfit.ui.pages.tape_shear_editor import TapeShearEditor
from ap_pkg_matfit.ui.pages.test_panel import PanelContext
from ap_pkg_matfit.ui.tape_impact_model import LoadEstimate
from ap_pkg_matfit.ui.tape_shear_diagram import TapeShearDiagram
from ap_pkg_matfit.ui.tape_shear_model import estimate

FIXES: Mapping[str, tuple[str | None, str | None, str]] = {
    **normal.FIXES,
    "penetration": ("jig", "supports.span_mm", "부품이 겹친 채 시작합니다 — 받침 중심 간격과 팁 지름, 위치를 확인하세요."),
}
DESIGN_HINT = f"창판이 지그 위로 {MIN_RISE_MM:g} mm 이상 나오는 전단용 시편이 없습니다. {MAKE_FRAME}"
# 시편 설계에 새로 여는 전단용 시편: (ID, 처음 치수). 나머지는 새 듀폰 프레임과 같다
NEW_SPECIMEN = ("dupont_shear", {"tape_a_mm": 23.0, "tape_b_mm": 23.0, "panel_shift_b_mm": 5.0})
# 팁이 지그나 받침을 먼저 때린다는 글의 칸
RISE_PATHS = (".frame.panel_shift_b_mm", ".spec.specimen_offset_b_mm", ".spec.supports.span_mm", ".spec.supports.thickness_mm")


class TapeShearPanel(TapeImpactPanel):
    """방법·대상 시험 탭(테이프 고속 전단)."""
    fixes = FIXES
    dupont = SHEAR
    editor_type, diagram_type = TapeShearEditor, TapeShearDiagram
    design_hint = DESIGN_HINT
    targets_text = f"창판이 지그 위로 {MIN_RISE_MM:g} mm 이상 나올 수 있는 듀폰 프레임 시편만"

    def __init__(self, ctx: PanelContext, parent: QWidget | None = None) -> None:
        super().__init__(ctx, parent)
        self.make_frame_btn.setToolTip("시편 설계 탭에 전단용 치수를 넣은 새 듀폰 프레임을 엽니다. [시편 저장]을 누르면 만들어집니다.")
        why = QLabel(DESIGN_HINT)                            # 노멀 시편이 보이는데 왜 만들라고 하는지
        why.setWordWrap(True)
        theme.set_tone(why, "warning")
        row: QHBoxLayout = self._empty_row.layout()          # type: ignore[assignment]
        row.insertWidget(1, why, 1)
        row.setStretch(2, 0)                                 # 단추 옆 빈칸 대신 글이 남은 폭을 다 쓴다

    def first_targets(self, packages: Sequence[Any]) -> Sequence[Any]:
        """창판이 지그 위로 넉넉히 나올 수 있는 시편만 처음에 켠다. 창판을 벗어나게 붙인 전단용 시편이 있으면 그것만 켠다(나머지는 사람이
        켠다)."""
        ready = [p for p in packages if suits(p.frame)]
        return [p for p in ready if p.frame.panel_shift_b_mm] or ready

    def new_specimen(self) -> tuple[str, Mapping[str, float]] | None:
        """시편 설계 탭으로 갈 때 새로 만들 시편. 쓸 시편이 있으면 None(그 시편을 연다)."""
        return None if self.usable_packages() else NEW_SPECIMEN

    def refresh_steps(self) -> None:
        """쓸 시편이 없거나 팁이 지그를 먼저 때릴 배치면 확정하기 전에 안내 띠로 알린다."""
        super().refresh_steps()
        if self.method() is None:
            return
        if self.usable_packages():
            notes = [i.message for i in self._issues_by if str(i.path).startswith("applies_to.") and str(i.path).endswith(RISE_PATHS)]
        else:
            notes = [self.design_hint]
            self.steps.set(1, TODO, "전단용 시편 없음", self.design_hint)
        if notes:
            self.show_notice([self.notice.text(), *(f"⚠ {text}" for text in notes)])

    def load_estimate(self, *load: Any) -> LoadEstimate:
        return estimate(*load)


__all__ = ["FIXES", "TapeShearPanel"]
