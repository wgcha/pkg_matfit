"""2. 모델 > 3점굽힘·소형충격 위 단계 표시줄: ① PKG → ② 미리보기·검사 → ③ 시험 레시피 확정.

단계마다 상태 배지(✓ 완료 / ○ 아직 / ⚠ 다시 해야 함)와 짧은 글. 배지를 누르면 `clicked(step)`(0·1·2)을 낸다
(페이지가 PKG 탭으로 옮기거나 해당 버튼에 초점을 준다). 상태 계산은 페이지가 하고 여기는 표시만 한다.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import theme

DONE, TODO, REDO = "done", "todo", "redo"
_MARK = {DONE: "✓", TODO: "○", REDO: "⚠"}
_BADGE = {DONE: "success", TODO: "neutral", REDO: "warning"}
TITLES = ("① PKG", "② 미리보기·검사", "③ 레시피 확정")


class _Step(QLabel):
    pressed = Signal()

    def mousePressEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt 이름)
        self.pressed.emit()
        super().mousePressEvent(event)


class RecipeSteps(QWidget):
    clicked = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.steps: list[_Step] = []
        self.states: list[str] = [TODO, TODO, TODO]
        for i in range(3):
            if i:
                arrow = QLabel("→")
                theme.muted(arrow)
                lay.addWidget(arrow)
            s = _Step()
            s.setCursor(Qt.PointingHandCursor)
            s.pressed.connect(lambda i=i: self.clicked.emit(i))
            self.steps.append(s)
            lay.addWidget(s)
        lay.addStretch(1)
        for i in range(3):
            self.set(i, TODO, "")

    def set(self, step: int, state: str, text: str, detail: str = "") -> None:
        """text = 배지에 보일 짧은 상태, detail = 툴팁에만(예: 예전 레시피 id@hash)."""
        self.states[step] = state
        s = self.steps[step]
        s.setText(f"{_MARK[state]} {TITLES[step]}" + (f": {text}" if text else ""))
        s.setToolTip(" · ".join(x for x in (text, detail) if x))
        theme.set_badge(s, _BADGE[state])

    def text(self) -> str:
        """배지 글 + 툴팁(시험·캡처용)."""
        return "  →  ".join(f"{s.text()} [{s.toolTip()}]" for s in self.steps)





def recipe_status(case, stale: set[str] | frozenset[str] = frozenset()) -> str:  # noqa: ANN001 - CaseSpec
    """케이스의 확정 시험 레시피 상태 한 줄: '✓ id@hash8' / '⚠ 재확정 필요 id@hash8' / '미연결' / '-'(레시피 없는 시험)."""
    kind = TEST_KINDS.match(case.test_id)
    link = kind.recipe_link if kind is not None else None    # 시험 레시피 연결 종류(TestKind)
    if link == "rig":
        rid, h = case.test_recipe_id, case.test_recipe_hash
    elif link == "bend":
        rid, h = case.bend_recipe_id, case.bend_recipe_hash
    else:
        return "-"
    if not (rid and h):
        return "미연결"
    label = f"{rid}@{h[:8]}"
    return f"⚠ 재확정 필요 {label}" if case.case_id in stale else f"✓ {label}"


__all__ = ["RecipeSteps", "DONE", "TODO", "REDO", "recipe_status"]
