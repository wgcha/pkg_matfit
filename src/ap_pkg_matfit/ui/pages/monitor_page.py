"""5. 실행·진행 상황 탭: 하위 탭 [최적화 | 가상검증](4·5·6번 연동, `ui/modes.py`).

- 최적화: 실행 목록에서 고른 실행의 진행(`AutoPage`: 플로차트·오버레이·수렴·최적 파라미터) + 수동 Lock 확정.
  가상검증 실행은 이 목록에 나오지 않는다.
- 가상검증: 가상검증 실행 목록 + 설계안 × 케이스 진행 격자 + 칸 잡 로그(`VerifyRunsPanel`).

플로차트는 같은 Wave의 병렬 Stage를 한 열에 세로로 나란히 그린다(`run_data.pipeline_nodes`).
`awaiting_lock` 상태에서만 대기 Stage마다 [결과 확정 → 다음 Stage] 버튼이 켜진다(`RunService.confirm_lock`).
확정 줄 = manual Stage ∪ 물리 타당성 판정으로 수동 확정이 된 자동 Lock Stage(`StageRow.guard_lock`, 단계 22 K1:
"물리 타당성 확인 필요"). `stage_table`은 대기 중 파이프라인이 실제로 기다리는(LOCK_AWAITING) Stage도 guard 줄로 준다
(안전망 — 사람이 늘 GUI에서 진행할 수 있다). 판정이 주의 이상이거나 등급과 별도로 이유가 필요하면(guard Stage·판정할
수 없음, `RunService.lock_note_reason`) 버튼이 `LockConfirmDialog`(이유 필수, 비물리면 확정 불가)를 연다.
"""
from __future__ import annotations

import os

from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from ap_pkg_matfit.domain.knowledge.plausibility import GUARD_GRADES
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.modes import ModeTabs
from ap_pkg_matfit.ui.pages.auto_page import AutoPage
from ap_pkg_matfit.ui.pages.verify_runs import VerifyRunsPanel
from ap_pkg_matfit.ui.pages.lock_confirm import LockConfirmDialog
from ap_pkg_matfit.ui.run_data import AWAITING
from ap_pkg_matfit.ui.view_models import describe_error, status_label

CONFIRM_TEXT = "결과 확정 → 다음 Stage"
GUARD_TEXT = "물리 타당성 확인 필요"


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
        self.guard_stages: list[str] = []
        self._targets: list[str] = []       # 대기 Wave 확정 대상(RunService.lock_targets — confirm_lock과 같은 목록)
        # 확정 창 열기(시험은 바꿔 끼운다): 창 → 확정이면 이유, 취소면 None
        self.open_dialog = lambda dlg: dlg.note() if dlg.exec() else None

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
        title.setToolTip("Lock 확정 방식이 manual인 Stage와 물리 타당성 판정이 주의 이상인 자동 Lock Stage는 결과를 "
                         "검토·확정해야 다음 Wave로 진행합니다.")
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
        self._load_rows(force=True)
        self._sync()

    def _lock_rows(self) -> list:
        if not self.run_id:
            return []
        try:
            return [r for r in self._app.run_service.stage_table(self.run_id)
                    if r.kind == "fit" and (r.lock_confirmation == "manual" or getattr(r, "guard_lock", False))]
        except Exception as e:  # noqa: BLE001 - 표시 보조
            self._say(describe_error(e))
            return []

    def _load_rows(self, force: bool = False) -> None:
        """확정 줄(manual ∪ guard)을 다시 읽는다. guard 줄은 Stage가 끝나야 생기므로 대기 이벤트 때도 부른다."""
        self._targets = self._lock_targets()
        rows = self._lock_rows()
        ids = [r.stage_id for r in rows]
        guard = [r.stage_id for r in rows if r.lock_confirmation != "manual"]
        if not force and ids == self.manual_stages and guard == self.guard_stages:
            return
        self.manual_stages = ids
        self.guard_stages = guard
        self._rebuild(rows)

    def _lock_targets(self) -> list[str]:
        if not self.run_id or self.status != "awaiting_lock":
            return []
        try:
            return list(self._app.run_service.lock_targets(self.run_id))
        except Exception:  # noqa: BLE001 - 표시 보조(없으면 이벤트로 아는 목록)
            return []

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
            guard = r.lock_confirmation != "manual"
            info = QLabel(f"Wave {r.wave} · {r.test_id} · 평가 {r.max_evaluations}회"
                          + (f" · {GUARD_TEXT}" if guard else ""))
            theme.muted(info)
            if guard:
                info.setToolTip("자동 Lock Stage지만 물리 타당성 판정이 주의 이상이거나 판정할 수 없어 사람이 이유를 "
                                "적어 확정해야 다음 Wave로 진행합니다.")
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
        if code == "LOCK_AWAITING" and ev.stage_id:
            self._confirmed.discard(ev.stage_id)     # 다시 기다리면(확정 기록이 받아지지 않음) 다시 확정할 수 있다
        if code in ("LOCK_AWAITING", "PLAUSIBILITY_CHECKED"):
            self._load_rows()
        if code in ("LOCK_AWAITING", "LOCK_CONFIRMED", "RUN_QUEUED", "RUN_FINISHED"):
            self._sync()

    def on_summary(self, s) -> None:  # noqa: ANN001
        self.auto.update_status(s)
        if s.run_id != self.run_id:
            return
        self.status = str(s.status)
        if self.status == "awaiting_lock":
            self._load_rows()
        self._sync()

    def awaiting(self) -> list[str]:
        """확정을 기다리는 Stage: 이벤트로 아는 대기(LOCK_AWAITING) ∪ 서비스가 말하는 대기 Wave 확정 대상
        (`RunService.lock_targets`, 파이프라인 대기와 어긋나도 사람이 진행할 수 있게). 둘 다 없으면(재접속 등) 확정 줄 전체."""
        if self.status != "awaiting_lock":
            return []
        seen = [sid for sid in self.panel.tracker.awaiting if sid in self.confirm_buttons]
        seen += [sid for sid in self._targets if sid in self.confirm_buttons and sid not in seen]
        return seen or list(self.manual_stages)

    def _sync(self) -> None:
        confirmed = {n.key.split(":", 1)[1] for n in self.panel.tracker.nodes
                     if n.key.startswith("lock:") and n.subtitle.endswith("확정됨")
                     and n.state != AWAITING} | self._confirmed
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
        note = self.note_edit.text().strip()
        try:
            verdict = self._app.run_service.lock_verdict(self.run_id, stage_id)
        except Exception:  # noqa: BLE001 - 판정은 confirm_lock이 다시 한다
            verdict = None
        try:
            why = self._app.run_service.lock_note_reason(self.run_id, stage_id)
        except Exception:  # noqa: BLE001 - 이유 규칙도 confirm_lock이 다시 본다
            why = ""
        if (verdict is not None and verdict.worst in GUARD_GRADES) or why:
            dlg = LockConfirmDialog(stage_id, verdict, self, why=why)
            if note:
                dlg.note_edit.setPlainText(note)
            got = self.open_dialog(dlg)
            dlg.deleteLater()
            if got is None:
                self._say("확정을 취소했습니다.")
                return
            note = got
        try:
            s = self._app.run_service.confirm_lock(self.run_id, stage_id, self.reviewer_edit.text().strip(), note)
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


__all__ = ["MonitorPage", "CONFIRM_TEXT", "GUARD_TEXT"]
