"""2. 모델 > 3점굽힘·소형충격 위 단계 표시줄: 방법·조합 화면(굽힘·CHIT, 단계 18 E)은 ① 시험 조건 → ② 적용 PKG 검사
→ ③ 조합 확정(`COMBO_TITLES`), 예전 레시피 화면(조합 API 없는 지그 시험)은 ① PKG → ② 미리보기·검사 → ③ 시험 레시피 확정.

단계마다 상태 배지(✓ 완료 / ○ 아직 / ⚠ 다시 해야 함)와 짧은 글. 배지를 누르면 `clicked(step)`(0·1·2)을 낸다
(페이지가 PKG 탭으로 옮기거나 해당 버튼에 초점을 준다). 상태 계산은 패널이 하고 여기는 표시만 한다. 상태가 바뀌면
`changed`를 낸다(공통 틀이 다음 단계 버튼 하나만 파랗게 칠한다: `test_panel.TestPanelFrame.sync_primary`).
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from ap_pkg_matfit.application.recipe_combos import split_combo
from ap_pkg_matfit.application.recipe_links import link_of_kind
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import theme

DONE, TODO, REDO = "done", "todo", "redo"
_MARK = {DONE: "✓", TODO: "○", REDO: "⚠"}
_BADGE = {DONE: "success", TODO: "neutral", REDO: "warning"}
TITLES = ("① PKG", "② 미리보기·검사", "③ 시험 레시피 확정")
UNCONFIRMED, REDO_MARK = "미확정", "⚠ 재확정 필요"          # 3·4번 상태 글 머리(`RecipeLinkService.case_status`)
COMBO_TITLES = ("① 시험 조건", "② 적용 PKG 검사", "③ 조합 확정")      # 방법·조합 화면(단계 18 E, 굽힘·CHIT)


class _Step(QLabel):
    """단계 배지. 줄 폭이 모자라면 글 끝을 '…'로 줄여 보인다(`text()`·툴팁 = 전체 글, 1280 폭에서 잘림 없이)."""
    pressed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._full = ""

    def setText(self, text: str) -> None:  # noqa: N802 (Qt 이름)
        self._full = text
        QLabel.setText(self, text)
        self.updateGeometry()
        self._fit()

    def text(self) -> str:
        return self._full

    def _pad(self) -> int:
        return super().sizeHint().width() - self.fontMetrics().horizontalAdvance(QLabel.text(self))

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt 이름)
        s = super().sizeHint()
        return QSize(self._pad() + self.fontMetrics().horizontalAdvance(self._full), s.height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt 이름)
        return QSize(self._pad() + self.fontMetrics().horizontalAdvance("✓ ①…"), super().minimumSizeHint().height())

    def _fit(self) -> None:
        fm = self.fontMetrics()
        room = self.width() - self._pad()
        shown = self._full if fm.horizontalAdvance(self._full) <= room else fm.elidedText(self._full, Qt.ElideRight, room)
        if shown != QLabel.text(self):
            QLabel.setText(self, shown)

    def resizeEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt 이름)
        super().resizeEvent(event)
        self._fit()

    def mousePressEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt 이름)
        self.pressed.emit()
        super().mousePressEvent(event)


class RecipeSteps(QWidget):
    clicked = Signal(int)
    changed = Signal()

    def __init__(self, parent: QWidget | None = None, titles: tuple[str, str, str] = TITLES) -> None:
        super().__init__(parent)
        self.titles = tuple(titles)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.steps: list[_Step] = []
        self._arrows: list[QLabel] = []
        self.states: list[str] = [TODO, TODO, TODO]
        for i in range(3):
            if i:
                arrow = QLabel("→")
                theme.muted(arrow)
                lay.addWidget(arrow)
                self._arrows.append(arrow)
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
        s.setText(f"{_MARK[state]} {self.titles[step]}" + (f": {text}" if text else ""))
        s.setToolTip(" · ".join(x for x in (text, detail) if x))
        theme.set_badge(s, _BADGE[state])
        self._fit_steps()
        self.changed.emit()

    def _fit_steps(self) -> None:
        """줄 폭이 모자라면 짧은 배지는 그대로 두고 긴 배지만 나눠 줄인다(배지 최대 폭, 넘는 글은 '…')."""
        lay = self.layout()
        room = self.width() - sum(a.sizeHint().width() for a in self._arrows) - lay.spacing() * 4
        want = sorted((s.sizeHint().width(), i) for i, s in enumerate(self.steps))
        caps = [w for w, _i in sorted(want, key=lambda x: x[1])]
        if sum(caps) > room > 0:
            left = room
            for k, (w, i) in enumerate(want):
                share = left // (len(want) - k)
                caps[i] = min(w, share)
                left -= caps[i]
        for s, c in zip(self.steps, caps):
            s.setMaximumWidth(max(c, s.minimumSizeHint().width()))

    def resizeEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt 이름)
        super().resizeEvent(event)
        self._fit_steps()

    def text(self) -> str:
        """배지 글 + 툴팁(시험·캡처용)."""
        return "  →  ".join(f"{s.text()} [{s.toolTip()}]" for s in self.steps)


def recipe_status(case, stale: set[str] | frozenset[str] = frozenset()) -> str:  # noqa: ANN001 - CaseSpec
    """케이스의 확정 시험 레시피 상태 한 줄: '✓ id@hash8' / '⚠ 재확정 필요 id@hash8' / '미연결' / '-'(레시피 없는 시험).
    연결 종류(TestKind.recipe_link)의 어댑터가 자기 칸을 읽는다(`RecipeLink.status`)."""
    link = link_of_kind(TEST_KINDS.match(case.test_id))
    return link.status(case, stale) if link is not None else "-"


def case_status(app, case, stale: set[str] | frozenset[str] = frozenset()) -> str:  # noqa: ANN001
    """3·4번 상태 글(단계 18 E3): `RecipeLinkService.case_status`(연결 케이스 '✓ m--p@h8' / '⚠ 재확정 필요 m--p@h8',
    미연결 조건 케이스 '⚠ 재확정 필요 m--p' / '미확정 m--p', 그 밖 '미연결'). 연결 서비스가 없거나 조회가 실패하면
    `recipe_status`. `stale` = `stale_cases(app)`(없으면 연결 케이스 ⚠가 보이지 않는다)."""
    links = getattr(app, "recipe_links", None)
    fn = getattr(links, "case_status", None)
    if callable(fn):
        try:
            return str(fn(case, stale))
        except Exception:  # noqa: BLE001 - 상태 표시는 보조
            pass
    return recipe_status(case, stale)


def needs_confirm(status: str) -> bool:
    """상태 글이 '미확정 …' 또는 '⚠ 재확정 필요 …'인가(3단계 [2단계에서 확정])."""
    return status.startswith((UNCONFIRMED, REDO_MARK))


def combo_target(app, case) -> tuple[str, str] | None:  # noqa: ANN001
    """케이스의 조합(방법, PKG): 연결돼 있으면 연결 ID(조합일 때), 아니면 조건 × 시편 PKG(`case_combo`). 모르면 None."""
    link = link_of_kind(TEST_KINDS.match(case.test_id))
    pair = link.linked(case) if link is not None else None
    rid = pair[0] if pair is not None else None
    if rid is None:
        links = getattr(app, "recipe_links", None)
        fn = getattr(links, "case_combo", None)
        try:
            rid = fn(case) if callable(fn) else None
        except Exception:  # noqa: BLE001
            rid = None
    return split_combo(rid) if rid else None


def stale_cases(app) -> set[str]:  # noqa: ANN001 - AppLike
    """재확정이 필요한 케이스(등록된 모든 시험 레시피 연결, `App.recipe_links`). 3번 상태 열·4번 고르기 창의 ⚠.
    한 연결의 조회가 실패해도 나머지는 보인다(상태 표시는 보조)."""
    links = getattr(app, "recipe_links", None)
    out: set[str] = set()
    for kind in (links.kinds() if links is not None else ()):
        try:
            out |= set(links.stale_cases(kind))
        except Exception:  # noqa: BLE001 - 상태 표시는 보조
            pass
    return out


__all__ = ["COMBO_TITLES", "RecipeSteps", "DONE", "TODO", "REDO", "REDO_MARK", "TITLES", "UNCONFIRMED", "case_status",
           "combo_target", "needs_confirm", "recipe_status", "stale_cases"]
