"""5. 실행·진행 상황 탭: 하위 탭 [최적화 | 가상검증](4·5·6번 연동, `ui/modes.py`).

- 최적화: 실행 목록에서 고른 실행의 진행(`AutoPage`: 플로차트·오버레이·수렴·최적 파라미터) + 수동 Lock 확정.
  가상검증 실행은 이 목록에 나오지 않는다.
- 가상검증: 가상검증 실행 목록 + 설계안 × 케이스 진행 격자 + 칸 잡 로그(`VerifyRunsPanel`).

플로차트는 같은 Wave의 병렬 Stage를 한 열에 세로로 나란히 그린다(`run_data.pipeline_nodes`).
`awaiting_lock` 상태에서만 대기 Stage마다 [결과 확정 → 다음 Stage] 버튼이 켜진다(`RunService.confirm_lock`).
"""
from __future__ import annotations

import os

from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.modes import ModeTabs
from ap_pkg_matfit.ui.pages.auto_page import AutoPage
from ap_pkg_matfit.ui.pages.verify_runs import VerifyRunsPanel
from ap_pkg_matfit.ui.view_models import describe_error, status_label

CONFIRM_TEXT = "결과 확정 → 다음 Stage"


class MonitorPage(QWidget):
    def __init__(self, app: AppLike, auto: AutoPage | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self.auto = auto or AutoPage(app)
        self.run_id: str | None = None
        self.status: str | None = None
        self.manual_stages: list[str] = []
        self.confirm_buttons: dict[str, QPushButton] = {}
        self._labels: dict[str, QLabel] = {}
        self._confirmed: set[str] = set()

        card, ll = theme.card(spacing=6)
        self.lock_state = QLabel("")
        theme.set_badge(self.lock_state, "neutral")
        self.reviewer_edit = QLineEdit(os.environ.get("USERNAME", ""))
        self.reviewer_edit.setPlaceholderText("검토자")
        self.reviewer_edit.setMaximumWidth(160)
        self.note_edit = QLineEdit()
        self.note_edit.setPlaceholderText("확정 메모(선택)")
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.message.setVisible(False)
        theme.muted(self.message)
        title = QLabel("수동 Lock 확정")
        title.setObjectName("cardTitle")
        title.setToolTip("Lock 확정 방식이 manual인 Stage는 결과를 검토·확정해야 다음 Wave로 진행합니다.")
        self.note_edit.setMinimumWidth(360)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(title)
        head.addSpacing(16)
        head.addWidget(QLabel("검토자"))
        head.addWidget(self.reviewer_edit)
        head.addWidget(self.note_edit, 1)
        head.addWidget(self.lock_state)
        ll.addLayout(head)
        self._grid_box = QWidget()
        self._grid = QGridLayout(self._grid_box)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(10)
        self._grid.setVerticalSpacing(4)
        ll.addWidget(self._grid_box)
        ll.addWidget(self.message)
        self.lock_card = QWidget()
        hl = QVBoxLayout(self.lock_card)
        hl.setContentsMargins(16, 12, 16, 0)
        hl.addWidget(card)
        self.lock_card.setVisible(False)

        optimize = QWidget()
        ol = QVBoxLayout(optimize)
        ol.setContentsMargins(0, 0, 0, 0)
        ol.setSpacing(0)
        hl.setContentsMargins(0, 12, 0, 0)
        ol.addWidget(self.lock_card)
        auto_lay = self.auto.layout()
        if auto_lay is not None:
            auto_lay.setContentsMargins(0, 12, 0, 0)
        ol.addWidget(self.auto, 1)
        self.verify = VerifyRunsPanel(app)
        self.mode_tabs = ModeTabs(optimize, self.verify)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 8, 16, 16)
        lay.setSpacing(0)
        lay.addWidget(self.mode_tabs, 1)

    def _say(self, text: str) -> None:
        self.message.setText(text)
        self.message.setVisible(bool(text))

    @property
    def panel(self):  # noqa: ANN201 - RunPanel
        return self.auto.panel

    def selected_run(self, mode: str) -> str | None:
        """그 모드 하위 탭에서 고른 실행(최적화 = RunPanel 실행, 가상검증 = 가상검증 실행)."""
        return self.verify.run_id if mode == "verify" else self.auto.panel.run_id

    # ---- 실행 연결
    def set_run(self, run_id: str | None) -> None:
        self.run_id = run_id
        self.status = None
        self._confirmed = set()
        self._say("")
        rows = []
        if run_id:
            try:
                rows = [r for r in self._app.run_service.stage_table(run_id)
                        if r.kind == "fit" and r.lock_confirmation == "manual"]
            except Exception as e:  # noqa: BLE001 - 표시 보조
                self._say(describe_error(e))
        self.manual_stages = [r.stage_id for r in rows]
        self._rebuild(rows)
        self._sync()

    def _rebuild(self, rows) -> None:  # noqa: ANN001
        while self._grid.count():
            w = self._grid.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self.confirm_buttons.clear()
        self._labels.clear()
        for i, r in enumerate(rows):
            name = QLabel(f"{r.stage_id}")
            name.setStyleSheet("font-weight:700;")
            info = QLabel(f"Wave {r.wave} · {r.test_id} · 평가 {r.max_evaluations}회")
            theme.muted(info)
            state = QLabel("대기 전")
            theme.set_badge(state, "neutral")
            btn = QPushButton(CONFIRM_TEXT)
            theme.set_role("primary", btn)
            btn.setEnabled(False)
            btn.clicked.connect(lambda _c=False, sid=r.stage_id: self.confirm(sid))
            self._grid.addWidget(name, i, 0)
            self._grid.addWidget(info, i, 1)
            self._grid.addWidget(state, i, 2)
            self._grid.addWidget(btn, i, 3)
            self._grid.setColumnStretch(1, 1)
            self.confirm_buttons[r.stage_id] = btn
            self._labels[r.stage_id] = state
        self.lock_card.setVisible(bool(rows))

    def attach_run(self, run_id: str) -> None:
        self.auto.attach_run(run_id)
        self.set_run(run_id)

    # ---- 이벤트·상태
    def on_event(self, ev) -> None:  # noqa: ANN001
        if ev.run_id != self.run_id:
            return
        code = str(ev.message_code)
        if code in ("LOCK_AWAITING", "LOCK_CONFIRMED", "RUN_QUEUED", "RUN_FINISHED"):
            self._sync()

    def on_summary(self, s) -> None:  # noqa: ANN001
        self.auto.update_status(s)
        if s.run_id != self.run_id:
            return
        self.status = str(s.status)
        self._sync()

    def awaiting(self) -> list[str]:
        """확정을 기다리는 Stage. 이벤트로 아는 목록이 없으면(재접속 등) manual Stage 전체."""
        if self.status != "awaiting_lock":
            return []
        seen = [sid for sid in self.panel.tracker.awaiting if sid in self.confirm_buttons]
        return seen or list(self.manual_stages)

    def _sync(self) -> None:
        confirmed = {n.key.split(":", 1)[1] for n in self.panel.tracker.nodes
                     if n.key.startswith("lock:") and n.subtitle.endswith("확정됨")} | self._confirmed
        wait = set(self.awaiting()) - confirmed
        for sid, btn in self.confirm_buttons.items():
            btn.setEnabled(sid in wait)
            lab = self._labels[sid]
            if sid in wait:
                lab.setText("확정 대기")
                theme.set_badge(lab, "warning")
            elif sid in confirmed:
                lab.setText("확정됨")
                theme.set_badge(lab, "success")
            else:
                lab.setText("대기 전")
                theme.set_badge(lab, "neutral")
        if wait:
            self.lock_state.setText(f"확정 대기 {len(wait)}건")
            theme.set_badge(self.lock_state, "warning")
        else:
            self.lock_state.setText("대기 없음")
            theme.set_badge(self.lock_state, "neutral")

    # ---- 확정 (RunService로만)
    def confirm(self, stage_id: str) -> None:
        if self.run_id is None:
            return
        try:
            s = self._app.run_service.confirm_lock(self.run_id, stage_id, self.reviewer_edit.text().strip(),
                                                   self.note_edit.text().strip())
            self._app.run_service.ensure_worker()
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e))
            return
        self.status = str(s.status)
        self._confirmed.add(stage_id)
        self._say(f"{stage_id} Lock을 확정했습니다. 상태: {status_label(str(s.status))}")
        btn = self.confirm_buttons.get(stage_id)
        if btn is not None:
            btn.setEnabled(False)
        lab = self._labels.get(stage_id)
        if lab is not None:
            lab.setText("확정됨")
            theme.set_badge(lab, "success")
        self.auto.panel.on_summary(s)


__all__ = ["MonitorPage", "CONFIRM_TEXT"]
