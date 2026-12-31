"""[기울기로 다시 고르기] 확인 창(단계 38 §6·§8, 계약 docs/contracts/stage38-bend-goals.md): 이미 푼 후보에서 다시 고른 결과를 보이고
새 실행을 낸다.

- 표: 지금 최적 후보와 새 최적 후보의 재료 값·기울기 오차(`RunService.preview_repick`).
- 아래 글: 다시 견준 후보 수와 뺀 수, 새 해석이 없다는 것, 이어서 푸는 단계, LS-DYNA 확인, 층별 강도, 계획 파일은 그대로라는 것.
- [실행]을 누르면 `RunService.repick_run` → 새 실행 id(`run_id`). 두 계산 모두 결과 파일을 다시 읽으므로 배경 작업에서 한다.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QHeaderView, QLabel, QTableWidgetItem, QVBoxLayout, QWidget

from ap_pkg_matfit.application.recipe_compiler import VALIDATION_STAGE_ID
from ap_pkg_matfit.application.repick import PickedCandidate
from ap_pkg_matfit.application.run_service import RepickPreview
from ap_pkg_matfit.domain.fit_goals import STRENGTH
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._tasks import start_task
from ap_pkg_matfit.ui.view_models import describe_error
from ap_pkg_matfit.ui.widgets import _fmt

COLUMNS = ("값", "지금 최적", "새 최적")
READING, SENDING = "이미 푼 후보를 다시 견주는 중입니다…", "새 실행을 만드는 중입니다…"
NO_CURRENT = "없음"
_ROW_H, _MAX_ROWS = 32, 9


def _error_text(p: PickedCandidate) -> str:
    return "계산 못 함" if p.error_pct is None else f"{p.error_pct:.1f} %"


def preview_lines(pv: RepickPreview) -> list[str]:
    """표 아래에 적는 글: 해석이 드는 일과 들지 않는 일."""
    whole = pv.used + pv.skipped
    used = f"{whole}개 가운데 {pv.used}개를" if pv.skipped else f"{pv.used}개를 모두"
    after = ["검증" if s == VALIDATION_STAGE_ID else s for s in pv.next_stages]
    lines = [f"이미 푼 후보 {used} 다시 견줍니다. 이 단계의 새 해석은 0회입니다", *pv.notes,
             f"새 값으로 이어서 해석하는 단계: {', '.join(after)}" if after else "이어서 해석하는 단계는 없습니다"]
    if pv.lsdyna_check:
        lines.append("새 값을 LS-DYNA로 한 번 더 풀어 확인합니다(이 해석은 새로 듭니다)")
    if pv.goal == STRENGTH.key:
        lines.append("층별 강도도 함께 계산합니다(해석이 들지 않음). 6번 탭 '강도'에서 봅니다")
    return [*lines, "이전 실행과 계획 파일은 바뀌지 않습니다"]


class RepickDialog(QDialog):
    def __init__(self, run_service, parent_run_id: str, stage_id: str, goal: str = STRENGTH.key,      # noqa: ANN001
                 units: Mapping[str, str] | None = None, parent: QWidget | None = None) -> None:
        """`units` = 재료 값 → 단위(실행 계획의 탐색 변수)."""
        super().__init__(parent)
        self.setWindowTitle(f"기울기로 다시 고르기 — {stage_id}")
        self.setMinimumWidth(620)
        self._svc, self._args, self._units = run_service, (parent_run_id, stage_id, goal), dict(units or {})
        self._sending = False                     # 새 실행을 만드는 동안에는 닫지 않는다
        self.preview: RepickPreview | None = None
        self.run_id: str | None = None
        intro = QLabel("이전 실행이 푼 후보를 시험이 파손하기 전까지의 기울기로 다시 견주어 가장 잘 맞는 것을 고릅니다. 고른 값은 새 실행의 "
                       "결과로 남습니다.")
        intro.setWordWrap(True)
        theme.muted(intro)
        self.table = theme.Table(COLUMNS, READING)
        self.table.setSelectionMode(self.table.SelectionMode.NoSelection)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for c in (1, 2):
            self.table.horizontalHeaderItem(c).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.notes = QLabel("")
        self.notes.setWordWrap(True)
        self.error = QLabel("")
        self.error.setWordWrap(True)
        self.error.setVisible(False)
        theme.set_tone(self.error, "danger")
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.run_btn = self.buttons.button(QDialogButtonBox.Ok)
        self.run_btn.setText("실행")
        self.buttons.button(QDialogButtonBox.Cancel).setText("닫기")
        theme.set_role("primary", self.run_btn)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)
        for w in (intro, self.table, self.notes, self.error):
            lay.addWidget(w)
        lay.addStretch(1)
        lay.addWidget(self.buttons)
        self._fit_table(3)
        self.buttons.accepted.connect(self.submit)
        self.buttons.rejected.connect(self.reject)
        self._start(self._svc.preview_repick, self._show)

    def _start(self, fn: Callable[..., object], done: Callable[[object], None]) -> None:
        """이 창이 먼저 닫혀도 되게 작업은 창을 연 화면의 자식으로 둔다."""
        self.run_btn.setEnabled(False)
        self.error.setVisible(False)
        args = self._args
        start_task(lambda: fn(*args), self.parent() or self, done, self._failed)

    def _failed(self, exc: object) -> None:
        self._sending = False
        self.table.placeholder = ""
        self.table.viewport().update()
        self.error.setText(describe_error(exc))  # type: ignore[arg-type]
        self.error.setVisible(True)
        self.notes.setText("" if self.preview is None else _bullets(preview_lines(self.preview)))
        self.run_btn.setEnabled(self.preview is not None)

    def _show(self, preview: object) -> None:
        pv: RepickPreview = preview  # type: ignore[assignment]
        self.preview = pv
        before, now = pv.before, dict(pv.before.values) if pv.before is not None else {}
        rows = [("후보", NO_CURRENT if before is None else before.candidate_id, pv.after.candidate_id)]
        for k, v in pv.after.values:
            unit = self._units.get(k, "")
            rows.append((f"{k} [{unit}]" if unit else k, _fmt(now[k]) if k in now else NO_CURRENT, _fmt(v)))
        rows.append(("기울기 오차", NO_CURRENT if before is None else _error_text(before), _error_text(pv.after)))
        self.table.setRowCount(len(rows))
        for r, cells in enumerate(rows):
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                if c:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(r, c, it)
        self._fit_table(len(rows))
        self.notes.setText(_bullets(preview_lines(pv)))
        self.run_btn.setEnabled(True)
        self.adjustSize()

    def _fit_table(self, rows: int) -> None:
        self.table.setFixedHeight(self.table.horizontalHeader().sizeHint().height() + min(rows, _MAX_ROWS) * _ROW_H
                                  + 2 * self.table.frameWidth())

    def submit(self) -> None:
        if self.preview is None or self._sending:
            return
        self._sending = True
        self.notes.setText(SENDING)
        self._start(self._svc.repick_run, self._sent)

    def _sent(self, run_id: object) -> None:
        self._sending = False
        self.run_id = str(run_id)
        self.accept()

    def reject(self) -> None:
        if not self._sending:
            super().reject()


def _bullets(lines: list[str]) -> str:
    return "\n".join(f"· {t}" for t in lines)


__all__ = ["COLUMNS", "NO_CURRENT", "RepickDialog", "preview_lines"]
