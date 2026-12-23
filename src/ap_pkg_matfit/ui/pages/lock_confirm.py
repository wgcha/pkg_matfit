"""Lock 확정 창(단계 22 K1 §5.7): 물리 타당성 판정이 주의 이상인 Stage의 [결과 확정 → 다음 Stage]가 연다.

표 키 | 값 | 범위 | 한계(출처) | 등급 | 원인, 이유 입력(필수), 상온 가정 줄. 비물리면 확정 단추가 늘 꺼지고 안내 문구를
보인다(확정은 RunService.confirm_lock이 다시 판정한다 — 이 창은 표시·입력만). 판정 등급과 별도로 이유가 필요한
Stage(물리 타당성 guard Stage·판정할 수 없음, `RunService.lock_note_reason`)도 이 창을 열고 그 까닭(`why`)을 보인다."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QPushButton, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from ap_pkg_matfit.application.knowledge_service import UNPHYSICAL_GUIDE
from ap_pkg_matfit.domain.knowledge.catalog import LAYER_KO
from ap_pkg_matfit.domain.knowledge.plausibility import (
    GRADE_KO, ROOM_TEMPERATURE_KO, Finding, Grade, Verdict, causes_for, fmt, grade_rank, limit_mark, summary_text,
)
from ap_pkg_matfit.ui import theme

COLUMNS = ("변수", "값", "범위", "한계(출처)", "판정", "원인")
UNPHYSICAL_TEXT = UNPHYSICAL_GUIDE
NOTE_HINT = "확정 이유(필수): 값이 맞다고 본 근거를 적어 주세요"
# 등급 색(칸 배경): 주의 호박, 한계에 붙음 주황, 비물리 빨강
GRADE_BG = {Grade.CAUTION: "#FEF3C7", Grade.AT_LIMIT: "#FFEDD5", Grade.UNPHYSICAL: "#FEE2E2"}
GRADE_FG = {Grade.CAUTION: "#92400E", Grade.AT_LIMIT: "#9A3412", Grade.UNPHYSICAL: "#B42318"}


def _limit_text(f: Finding) -> str:
    if f.limit is None:
        return "-"
    src = ", ".join(f.limit_src)
    layer = LAYER_KO.get(f.limit_layer, f.limit_layer)
    return f"{fmt(f.limit[0])} ~ {fmt(f.limit[1])} ({layer}{': ' + src if src else ''}){limit_mark(f)}"


def rows_of(verdict: Verdict) -> list[tuple[str, str, str, str, Grade, str]]:
    """표 행(키 순): 주의 이상 키마다 (키, 값, 범위, 한계(출처), 등급, 원인)."""
    out = []
    for key, g in sorted(verdict.key_grades().items()):
        if grade_rank(g) < grade_rank(Grade.CAUTION):
            continue
        fs = [f for f in verdict.findings if f.key == key]
        f0 = next((f for f in fs if f.range is not None), fs[0])
        unit = f" {f0.unit}" if f0.unit and f0.unit != "-" else ""
        rng = f"{fmt(f0.range[0])} ~ {fmt(f0.range[1])}" if f0.range else "-"
        lim = _limit_text(next((f for f in fs if f.limit is not None), f0))
        if f0.ratio_to:
            rng, lim = f"{rng} (÷ {f0.ratio_to})", f"{lim} (÷ {f0.ratio_to})"
        causes = " · ".join(c.short or c.text for c in causes_for(verdict, key)) or "-"
        out.append((key, f"{fmt(f0.value)}{unit}", rng, lim, g, causes))
    return out


class LockConfirmDialog(QDialog):
    """판정 표 + 이유 입력. `note()` = 입력한 이유. 비물리면 확정 단추가 꺼진다."""

    def __init__(self, stage_id: str, verdict: Verdict | None, parent: QWidget | None = None, *,
                 why: str = "") -> None:
        super().__init__(parent)
        judged = verdict is not None
        verdict = verdict if verdict is not None else Verdict(Grade.UNCLASSIFIED)
        self.verdict = verdict
        self.setWindowTitle(f"물리 타당성 확인 — {stage_id}")
        self.resize(860, 420)
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        head = QLabel(f"{stage_id} 결과의 물리 타당성: {GRADE_KO[verdict.worst]} · {summary_text(verdict)}" if judged
                      else f"{stage_id} 결과의 물리 타당성: 판정하지 못함")
        head.setObjectName("cardTitle")
        head.setWordWrap(True)
        self.head = head
        self.why = QLabel(f"{why}. 확정하려면 이유를 적어 주세요." if why else "")
        self.why.setWordWrap(True)
        self.why.setVisible(bool(why))
        theme.set_tone(self.why, "warning")
        self.table = theme.Table(list(COLUMNS), "주의 이상인 변수가 없습니다.")
        self.table.setWordWrap(True)
        for r, (key, val, rng, lim, g, cause) in enumerate(rows_of(verdict)):
            self.table.insertRow(r)
            for c, text in enumerate((key, val, rng, lim, GRADE_KO[g], cause)):
                it = QTableWidgetItem(text)
                it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                if c == 4:
                    it.setBackground(QBrush(QColor(GRADE_BG.get(g, "#FFFFFF"))))
                    it.setForeground(QBrush(QColor(GRADE_FG.get(g, theme.TEXT))))
                if c in (3, 5):
                    it.setToolTip(text)
                self.table.setItem(r, c, it)
        self.table.resizeColumnsToContents()
        self.temperature = QLabel(f"{ROOM_TEMPERATURE_KO}(온도에 따른 변화는 판정하지 않습니다).")
        theme.muted(self.temperature)
        unc = ", ".join(verdict.unclassified)
        self.unclassified = QLabel(f"종류 미지정 재료(판정 안 함): {unc}" if unc else "")
        self.unclassified.setVisible(bool(unc))
        theme.muted(self.unclassified)
        self.guide = QLabel(UNPHYSICAL_TEXT)
        self.guide.setWordWrap(True)
        theme.set_tone(self.guide, "danger")
        self.unphysical = verdict.worst == Grade.UNPHYSICAL
        self.guide.setVisible(self.unphysical)
        self.note_edit = QPlainTextEdit()
        self.note_edit.setPlaceholderText(NOTE_HINT)
        self.note_edit.setMaximumHeight(72)
        self.note_edit.setEnabled(not self.unphysical)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.confirm_btn: QPushButton = self.buttons.button(QDialogButtonBox.Ok)
        self.confirm_btn.setText("결과 확정")
        self.buttons.button(QDialogButtonBox.Cancel).setText("취소")
        theme.set_role("primary", self.confirm_btn)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.note_edit.textChanged.connect(self._sync)
        lay.addWidget(head)
        lay.addWidget(self.why)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.temperature)
        lay.addWidget(self.unclassified)
        lay.addWidget(self.guide)
        lay.addWidget(QLabel("확정 이유"))
        lay.addWidget(self.note_edit)
        lay.addWidget(self.buttons)
        self._sync()

    def note(self) -> str:
        return self.note_edit.toPlainText().strip()

    def _sync(self) -> None:
        ok = not self.unphysical and bool(self.note())
        self.confirm_btn.setEnabled(ok)
        self.confirm_btn.setToolTip("" if ok else ("물리적으로 불가능한 값은 확정할 수 없습니다." if self.unphysical
                                                   else "확정 이유를 적어야 확정할 수 있습니다."))

    def row_texts(self) -> list[str]:
        """표 행 글(칸을 ' | '로 이음, 시험·자동화용)."""
        return [" | ".join(self.table.item(r, c).text() for c in range(self.table.columnCount()))
                for r in range(self.table.rowCount())]


__all__ = ["LockConfirmDialog", "UNPHYSICAL_TEXT", "rows_of"]
