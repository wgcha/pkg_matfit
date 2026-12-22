"""[추가 탐색…] 대화상자(stage17 B): 끝난 실행의 한 단계를 이전 최선점 중심 새 범위로 이어서 탐색하는 새 실행을 낸다.

- 단계: 최선 후보가 있는 fit 단계(기본 = 게이트를 통과하지 못한 첫 단계, 없으면 마지막 단계).
- 표: 계수, 이전 탐색 범위(계획 ∪ 평가점), 최선값(새 첫 후보), 새 하한·상한, 판정(가장자리 → 이동 / 안쪽 → 좁힘 /
  한계에 막힘). 판정 문구와 가져올 앞 단계를 아래에 보여 준다.
- 예산: 기본 = 이전 예산. [실행]을 누르면 `RunService.continue_run` → 새 실행 id(`run_id`).
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QSpinBox, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from ap_pkg_matfit.domain.continuation import STATUS_KO, plain_note
from ap_pkg_matfit.domain.labels import GATE_OUTCOME_KO
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.view_models import describe_error

GATE_KO = {**GATE_OUTCOME_KO, "pass": "통과", "warn": "경고", "warning": "경고", "-": "-"}
_STOP = ("stop",)


def _g(v: float) -> str:
    return f"{v:.4g}"


class ContinueDialog(QDialog):
    def __init__(self, run_service, parent_run_id: str, parent: QWidget | None = None) -> None:  # noqa: ANN001
        super().__init__(parent)
        self.setWindowTitle("추가 탐색 — 이전 최적값 중심 새 범위로 이어서 실행")
        self.setMinimumWidth(760)
        self._svc = run_service
        self._parent_run = parent_run_id
        self.run_id: str | None = None
        intro = QLabel("이전 실행의 최적값을 새 실행의 첫 후보로 삼고, 최적값이 탐색 범위 가장자리였던 계수는 그 방향으로 "
                       "옮기고 안쪽이었던 계수는 좁힙니다. 절대 한계는 넘지 않습니다. 앞 단계 결과·확정값은 다시 풀지 않고 "
                       "가져오며, 해석 입력이 같으면 첫 후보도 다시 풀지 않습니다.")
        intro.setWordWrap(True)
        theme.muted(intro)
        self.stage_combo = QComboBox()
        self.budget_spin = QSpinBox()
        self.budget_spin.setRange(1, 9999)
        self.budget_spin.setMaximumWidth(120)
        self.table = theme.Table(["계수", "이전 탐색 범위", "최적값(첫 후보)", "새 하한", "새 상한", "판정"],
                                 "추가 탐색할 수 있는 단계가 없습니다.")
        self.notes = QLabel("")
        self.notes.setWordWrap(True)
        theme.muted(self.notes)
        self.error = QLabel("")
        self.error.setWordWrap(True)
        theme.set_tone(self.error, "danger")
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.run_btn = self.buttons.button(QDialogButtonBox.Ok)
        self.run_btn.setText("실행")
        self.buttons.button(QDialogButtonBox.Cancel).setText("닫기")
        theme.set_role("primary", self.run_btn)
        row = QHBoxLayout()
        row.addWidget(QLabel("단계"))
        row.addWidget(self.stage_combo, 1)
        row.addSpacing(16)
        row.addWidget(QLabel("시도 횟수 한도"))
        row.addWidget(self.budget_spin)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)
        lay.addWidget(intro)
        lay.addLayout(row)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.notes)
        lay.addWidget(self.error)
        lay.addWidget(self.buttons)
        self.buttons.accepted.connect(self.submit)
        self.buttons.rejected.connect(self.reject)
        self.stage_combo.currentIndexChanged.connect(self._stage_picked)
        self._load_stages()

    def _load_stages(self) -> None:
        try:
            stages = self._svc.continue_stages(self._parent_run)
        except Exception as e:  # noqa: BLE001
            stages = ()
            self.error.setText(describe_error(e))
        self.stage_combo.blockSignals(True)
        for st in stages:
            self.stage_combo.addItem(f"{st.stage_id} · {st.test_id} · 합격 판정 {GATE_KO.get(st.gate, st.gate)}",
                                     (st.stage_id, st.budget))
        failed = next((i for i, st in enumerate(stages) if st.gate in _STOP), len(stages) - 1)
        self.stage_combo.setCurrentIndex(max(failed, 0) if stages else -1)
        self.stage_combo.blockSignals(False)
        self.run_btn.setEnabled(bool(stages))
        if stages:
            self._stage_picked()

    def _stage_picked(self) -> None:
        data = self.stage_combo.currentData()
        if not data:
            return
        sid, budget = data
        self.budget_spin.setValue(int(budget))
        self.error.setText("")
        try:
            pv = self._svc.preview_continue(self._parent_run, sid)
        except Exception as e:  # noqa: BLE001
            self.table.setRowCount(0)
            self.notes.setText("")
            self.error.setText(describe_error(e))
            self.run_btn.setEnabled(False)
            return
        self.run_btn.setEnabled(True)
        self.table.setRowCount(len(pv.box.keys))
        for r, k in enumerate(pv.box.keys):
            arrow = (" ↑" if k.direction > 0 else " ↓" if k.direction < 0 else "") if k.status != "inside" else ""
            cells = (f"{k.key} [{k.unit}]", f"{_g(k.explored_lower)} ~ {_g(k.explored_upper)}", _g(k.best),
                     _g(k.lower), _g(k.upper), STATUS_KO[k.status] + arrow)
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                if c in (2, 3, 4):
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if k.status == "limit" and c == 5:
                    it.setToolTip("최적값이 절대 한계·모델 범위에 붙어 있어 더 옮길 수 없습니다. 한계 값이 맞는지 확인하세요.")
                self.table.setItem(r, c, it)
        lines = [plain_note(n).removeprefix("추가 탐색: ") for n in pv.box.notes if not n.startswith("새 범위:")]
        lines.append(f"첫 후보 = 이전 {pv.best_candidate_id}")
        if pv.carried:
            lines.append("다시 풀지 않고 가져오는 단계: " + ", ".join(pv.carried))
        self.notes.setText("\n".join(lines))

    def submit(self) -> None:
        data = self.stage_combo.currentData()
        if not data:
            return
        try:
            self.run_id = str(self._svc.continue_run(self._parent_run, data[0], int(self.budget_spin.value())))
        except Exception as e:  # noqa: BLE001
            self.error.setText(describe_error(e))
            return
        self.accept()
