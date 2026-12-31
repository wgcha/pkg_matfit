"""6번 탭의 '강도' 카드(단계 38 §8, 계약 docs/contracts/stage38-bend-goals.md): 굽힘 시험의 첫 파손 하중에서 구한 층별 인장응력.

케이스와 파손한 층을 고르고, 층마다의 값과 알림을 본다. 계산과 저장은 `BendStrengthService`가 배경 작업에서 한다. 강도를 구하는 단계가
없거나 결과가 아직 없으면 카드 전체를 숨긴다.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QTableWidgetItem, QVBoxLayout, QWidget

from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.bend_strength import MEANING_KO, SURFACE_NOTE, CaseStrength, StageStrength, load_text, stress_text
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui._tasks import BackgroundTask, start_task
from ap_pkg_matfit.ui.view_models import describe_error

NOT_PICKED = "고르지 않음"
PICK_HINT = "시험편에서 먼저 깨진 층을 고르면 그 층의 값이 강도가 되고, 나머지 층은 '이 응력까지 견딤'이 됩니다."
PICKED_NOTE = "고른 층은 저장했습니다. 리포트와 CSV에는 [물성 카드 내보내기]를 누를 때 들어갑니다."
NO_ROWS = "계산한 값이 없습니다."
_ROW_H, _MIN_ROWS, _MAX_ROWS = 30, 2, 6


class StrengthCard(QFrame):
    """한 번에 배경 작업 하나만 돌린다. 도는 동안 실행이 바뀌거나 층을 다시 고르면 끝난 뒤 이어서 하고, 앞 실행의 결과는 버린다."""

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self._service = getattr(app, "bend_strength", None)
        self._run: str | None = None
        self._stages: tuple[StageStrength, ...] = ()
        self._key = ("", "")                                    # 보고 있는 (단계, 케이스)
        self._picks: list[tuple[str, str, str, int | None]] = []     # 아직 저장하지 않은 고른 층(실행, 단계, 케이스, 층)
        self._saving = False                                    # 지금 작업이 고른 층을 저장하는가
        self._again = False                                     # 작업이 도는 동안 다시 읽을 일이 생겼다
        self._error = ""
        self._task: BackgroundTask | None = None
        self.case_combo = QComboBox()
        self.layer_combo = QComboBox()
        for combo in (self.case_combo, self.layer_combo):
            combo.setMinimumWidth(120)
            combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)      # 실행을 바꿔 이름이 길어져도 잘리지 않게
        self.table = theme.Table(("층", "재료", f"인장응력 [{U.STRESS}]", f"참고값표 범위 [{U.STRESS}]", "뜻"), NO_ROWS)
        self.table.setSelectionMode(self.table.SelectionMode.NoSelection)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.warning = QLabel("")                               # 값을 믿기 어려운 까닭
        theme.set_tone(self.warning, "warning")
        self.note = QLabel("")                                  # 하중과 값의 뜻
        theme.muted(self.note)
        for lab in (self.warning, self.note):
            lab.setWordWrap(True)

        head = QHBoxLayout()
        title = QLabel("강도")
        title.setObjectName("cardTitle")
        head.addWidget(title)
        head.addStretch(1)
        for text, combo in (("케이스", self.case_combo), ("파손한 층", self.layer_combo)):
            lab = QLabel(text)
            theme.picker(lab, combo)
            head.addWidget(lab)
            head.addWidget(combo)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 16)
        lay.setSpacing(6)
        lay.addLayout(head)
        lay.addWidget(self.table)
        lay.addWidget(self.warning)
        lay.addWidget(self.note)
        self.case_combo.activated.connect(self._case_picked)
        self.layer_combo.activated.connect(self._layer_picked)
        self.setVisible(False)

    # ---- 읽기·저장
    def show_run(self, run_id: str | None) -> None:
        """이 실행의 강도를 읽어 보인다. 강도를 구하는 단계가 없는 실행이면 None. 같은 실행이면 다 읽을 때까지 지금 표를 둔다."""
        run = run_id if self._service is not None else None
        if run != self._run:
            self._run, self._stages, self._error = run, (), ""
            self._fill()
        self._start()

    def _start(self) -> None:
        if self._task is not None:
            self._again = True
            return
        self._again = False
        run, svc, picks = self._run, self._service, tuple(self._picks)
        if run is None and not picks:
            return
        self._picks.clear()
        self._saving = bool(picks)

        def work() -> tuple[str | None, tuple[StageStrength, ...]]:
            for pick in picks:
                svc.choose(*pick)  # type: ignore[union-attr]
            return run, svc.read(run) if run is not None else ()  # type: ignore[union-attr]

        self._task = start_task(work, self, self._loaded, self._failed)

    def _loaded(self, result: object) -> None:
        run, stages = result  # type: ignore[misc]
        self._task = None
        if self._saving:
            self._error = ""
        if run == self._run and not self._picks:
            self._stages = stages
            self._fill()
        if self._again:
            self._start()

    def _failed(self, exc: object) -> None:
        """저장하지 못했으면 까닭을 보이고 저장된 상태로 다시 읽는다. 읽지 못했으면 보일 것이 없으므로 카드를 숨긴다."""
        self._task = None
        if self._saving:
            self._error = f"고른 층을 저장하지 못했습니다. {describe_error(exc)}"  # type: ignore[arg-type]
            self._start()
            return
        self._stages = ()
        self._fill()
        if self._again:
            self._start()

    # ---- 고르기
    def _cases(self) -> list[tuple[str, CaseStrength]]:
        return [(st.stage_id, c) for st in self._stages for c in st.cases]

    def _case_picked(self, index: int) -> None:
        sid, case = self._cases()[index]
        self._key, self._error = (sid, case.case_id), ""
        self._show_case()

    def _layer_picked(self, index: int) -> None:
        if self._run is not None:
            self._picks.append((self._run, *self._key, self.layer_combo.itemData(index)))
            self._start()

    # ---- 그리기
    def _fill(self) -> None:
        cases = self._cases()
        self.setVisible(bool(cases))
        many = len({sid for sid, _c in cases}) > 1
        self.case_combo.clear()
        self.case_combo.addItems([f"{sid} · {c.case_id}" if many else c.case_id for sid, c in cases])
        if cases:
            keys = [(sid, c.case_id) for sid, c in cases]
            self._key = self._key if self._key in keys else keys[0]
            self.case_combo.setCurrentIndex(keys.index(self._key))
            self._show_case()

    def _show_case(self) -> None:
        case = next(c for sid, c in self._cases() if (sid, c.case_id) == self._key)
        self.layer_combo.clear()
        self.layer_combo.addItem(NOT_PICKED, None)
        for la in case.choices():
            self.layer_combo.addItem(la.title, la.layer)
        self.layer_combo.setCurrentIndex(next((i for i, la in enumerate(case.choices(), 1) if la.layer == case.chosen), 0))
        self.layer_combo.setEnabled(bool(case.choices()))
        self.table.placeholder = case.reason or NO_ROWS
        self.table.setRowCount(len(case.layers))
        for r, la in enumerate(case.layers):
            ref = "-" if la.reference is None else f"{la.reference[0]:g} ~ {la.reference[1]:g}"
            for c, text in enumerate((la.title, la.material, stress_text(la), ref, MEANING_KO[la.meaning])):
                self.table.setItem(r, c, QTableWidgetItem(text))
        rows = min(max(len(case.layers), _MIN_ROWS), _MAX_ROWS)
        self.table.setFixedHeight(self.table.horizontalHeader().sizeHint().height() + rows * _ROW_H + 2 * self.table.frameWidth())
        self.table.viewport().update()
        warnings = [t for t in (self._error, *case.notes) if t]
        self.warning.setText("\n".join(warnings))
        self.warning.setVisible(bool(warnings))
        hint = PICKED_NOTE if case.chosen is not None else PICK_HINT if case.choices() else ""
        self.note.setText("\n".join(t for t in (f"{load_text(case)}에서 계산" if case.layers else "", hint,
                                               SURFACE_NOTE if case.layers else "") if t))


__all__ = ["NOT_PICKED", "PICKED_NOTE", "PICK_HINT", "StrengthCard"]
