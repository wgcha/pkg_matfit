"""리포트 페이지: 실행 선택, 오버레이 HTML 열기, 승인(승인/보류/반려), 발행, 라이브러리·설계안 비교."""
from __future__ import annotations

from datetime import datetime, timezone

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                               QPushButton, QTabWidget, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.approval_service import ApprovalDecision, make_decision_id
from ap_pkg_matfit.ui import _files
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.pages.library_page import LibraryPanel, StudyPanel
from ap_pkg_matfit.ui.view_models import (APPROVAL_LABELS, best_candidate_errors, describe_error, parse_csv,
                                          status_label)

_APPROVABLE = ("succeeded", "completed_with_warnings")
_NOT_PUBLISHABLE = ("queued", "running", "waiting_license", "interrupted")


def _make_canvas():
    from matplotlib import rcParams
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
    from matplotlib.figure import Figure

    rcParams["font.family"] = ["Malgun Gothic", "NanumGothic", "DejaVu Sans"]
    rcParams["axes.unicode_minus"] = False
    fig = Figure(figsize=(5, 3), tight_layout=True)
    return FigureCanvasQTAgg(fig), fig


class ReportPage(QWidget):
    published = Signal(str)

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self.run_id: str | None = None
        self.run_combo = QComboBox()
        self.refresh_btn = QPushButton("새로고침")
        self.status_label = QLabel("-")
        self.path_label = QLabel("-")
        self.path_label.setWordWrap(True)
        self.open_btn = QPushButton("리포트 열기")
        self.gate_label = QLabel("")
        self.gate_label.setWordWrap(True)
        self.reviewer_edit = QLineEdit()
        self.reason_edit = QPlainTextEdit()
        self.reason_edit.setMaximumHeight(60)
        self.approve_btn = QPushButton("승인")
        self.hold_btn = QPushButton("보류")
        self.reject_btn = QPushButton("반려")
        self.publish_btn = QPushButton("발행")
        self.archive_check = QCheckBox("아카이브 포함")
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.canvas, self.figure = _make_canvas()
        self.library = LibraryPanel(app)
        self.study = StudyPanel(app)

        head = QHBoxLayout()
        head.addWidget(QLabel("실행"))
        head.addWidget(self.run_combo, 1)
        head.addWidget(self.refresh_btn)
        form = QFormLayout()
        form.addRow("상태", self.status_label)
        form.addRow("리포트", self.path_label)
        form.addRow("검토자", self.reviewer_edit)
        form.addRow("사유", self.reason_edit)
        buttons = QHBoxLayout()
        for b in (self.open_btn, self.approve_btn, self.hold_btn, self.reject_btn, self.publish_btn):
            buttons.addWidget(b)
        buttons.addWidget(self.archive_check)
        buttons.addStretch(1)
        review = QWidget()
        rl = QVBoxLayout(review)
        rl.addLayout(head)
        rl.addLayout(form)
        rl.addWidget(self.gate_label)
        rl.addLayout(buttons)
        rl.addWidget(self.message)
        rl.addWidget(self.canvas, 1)
        self.tabs = QTabWidget()
        self.tabs.addTab(review, "승인·발행")
        self.tabs.addTab(self.library, "라이브러리")
        self.tabs.addTab(self.study, "설계안 비교")
        lay = QVBoxLayout(self)
        lay.addWidget(self.tabs)

        self.refresh_btn.clicked.connect(self.refresh_runs)
        self.run_combo.activated.connect(self._combo_changed)
        self.open_btn.clicked.connect(self.open_report)
        self.approve_btn.clicked.connect(lambda: self.decide("approved"))
        self.hold_btn.clicked.connect(lambda: self.decide("held"))
        self.reject_btn.clicked.connect(lambda: self.decide("rejected"))
        self.publish_btn.clicked.connect(self.publish)
        self.refresh_runs()

    # ---- 실행 선택
    def refresh_runs(self) -> None:
        try:
            runs = list(self._app.run_service.list_runs())
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            return
        self.run_combo.blockSignals(True)
        self.run_combo.clear()
        for s in runs:
            self.run_combo.addItem(f"{s.run_id} ({status_label(str(s.status))})", s.run_id)
        idx = self.run_combo.findData(self.run_id) if self.run_id else 0
        self.run_combo.setCurrentIndex(max(idx, 0) if runs else -1)
        self.run_combo.blockSignals(False)
        if self.run_id is None and runs:
            self.set_run(self.run_combo.currentData())
        else:
            self.refresh()

    def _combo_changed(self, _idx: int) -> None:
        self.set_run(self.run_combo.currentData())

    def set_run(self, run_id: str | None) -> None:
        self.run_id = run_id
        self.library.set_run(run_id)
        if run_id is not None and self.run_combo.findData(run_id) < 0:
            self.run_combo.addItem(run_id, run_id)
        if run_id is not None:
            self.run_combo.setCurrentIndex(self.run_combo.findData(run_id))
        self.refresh()

    def refresh(self) -> None:
        """선택 실행의 상태·리포트 경로·승인 가능 여부·그래프를 갱신한다."""
        rid = self.run_id
        self.figure.clear()
        self.canvas.draw_idle()
        if rid is None:
            self.status_label.setText("-")
            self.path_label.setText("-")
            self._set_buttons(None, None)
            return
        try:
            s = self._app.run_service.status(rid)
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            return
        paths = _files.report_paths(self._app.project_root, rid)
        self.status_label.setText(f"{status_label(str(s.status))} · 승인 {APPROVAL_LABELS.get(s.approval_state, s.approval_state)}")
        self.path_label.setText(str(paths.html) if paths.html else "리포트가 아직 없습니다(실행 종료 후 자동 생성)")
        self._set_buttons(str(s.status), s.approval_state, paths.html is not None)
        self.gate_label.setText(
            "" if (s.approval_state == "approved" and paths.material_card is not None) else
            "승인 전에는 물성 카드(material.k)가 발행되지 않습니다. 검토용 리포트만 만들어집니다.")
        if paths.metrics_csv is not None:
            self._plot(_files.read_text(paths.metrics_csv))

    def _set_buttons(self, status: str | None, approval: str | None, has_report: bool = False) -> None:
        can = status in _APPROVABLE
        for b in (self.approve_btn, self.hold_btn, self.reject_btn):
            b.setEnabled(can)
        # 승인 대기(pending) 중에는 발행하지 않는다: 승인·보류·반려 결정 뒤, 또는 승인 대상이 아닌 종료 실행만.
        self.publish_btn.setEnabled(status is not None and status not in _NOT_PUBLISHABLE and approval != "pending")
        self.open_btn.setEnabled(has_report)

    def _plot(self, csv_text: str) -> None:
        data = best_candidate_errors(parse_csv(csv_text))
        ax = self.figure.add_subplot(111)
        if not data:
            ax.text(0.5, 0.5, "표시할 오차 데이터 없음", ha="center", va="center")
            ax.set_axis_off()
        else:
            labels = [f"{s}\n{lab}" for s, lab, _ in data]
            ax.bar(range(len(data)), [e for _, _, e in data])
            ax.set_xticks(range(len(data)))
            ax.set_xticklabels(labels, rotation=60, ha="right", fontsize=7)
            ax.set_ylabel("상대 오차 (%)")
            ax.set_title("단계별 최적 후보의 지표 오차")
            ax.axhline(0, color="gray", linewidth=0.8)
        self.canvas.draw_idle()

    # ---- 동작
    def open_report(self) -> None:
        if self.run_id is None:
            return
        p = _files.report_paths(self._app.project_root, self.run_id).html
        if p is None:
            self.message.setText("리포트 파일이 아직 없습니다.")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def decide(self, verdict: str) -> None:
        if self.run_id is None:
            return
        reviewer = self.reviewer_edit.text().strip()
        if not reviewer:
            self.message.setText("검토자 이름을 입력하세요.")
            return
        reason = self.reason_edit.toPlainText().strip()
        try:
            svc = self._app.approval_service
            now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            h = svc.frozen_result_hash(self.run_id)
            did = make_decision_id(now, {"run_id": self.run_id, "verdict": verdict, "reviewer": reviewer,
                                         "reason": reason})
            dec = svc.record(self.run_id, ApprovalDecision(did, self.run_id, "manual", verdict,  # type: ignore[arg-type]
                                                           reviewer, now, reason, h))
            self.message.setText(f"결정 기록: {dec.decision_id} ({dec.verdict}). 발행하면 리포트에 반영됩니다.")
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
        self.refresh()

    def publish(self) -> None:
        if self.run_id is None:
            return
        try:
            m = self._app.publish_service.publish(self.run_id, archive=self.archive_check.isChecked())
            self.message.setText(f"발행 완료({m.status_label}): 파일 {len(m.files)}개")
            self.published.emit(self.run_id)
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
        self.refresh()
