"""모델 페이지: 케이스 선택 → model_only 제출, 메쉬 검사 결과 표."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget

from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.ui import _files
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.pages._recipe_picker import RecipePicker, case_list, checked
from ap_pkg_matfit.ui.pages.run_panel import RunPanel
from ap_pkg_matfit.ui.view_models import describe_error, to_project_relative


class ModelPage(QWidget):
    run_submitted = Signal(str)

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self.picker = RecipePicker(app.project_root)
        try:
            cases = [c.case_id for c in app.project_service.load().cases]
        except Exception:  # noqa: BLE001
            cases = []
        self.cases = case_list(cases)
        self.submit_btn = QPushButton("모델 생성(model_only)")
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.panel = RunPanel(app.run_service)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["모델", "케이스", "노드", "요소", "최소 Jacobian", "최대 종횡비", "검사"])
        self.table.horizontalHeader().setStretchLastSection(True)
        top = QHBoxLayout()
        top.addWidget(self.cases, 1)
        right = QVBoxLayout()
        right.addWidget(self.submit_btn)
        right.addStretch(1)
        top.addLayout(right)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("레시피(프로젝트 입력·메쉬 설정 출처)"))
        lay.addWidget(self.picker)
        lay.addWidget(QLabel("케이스 선택(비우면 첫 케이스)"))
        lay.addLayout(top)
        lay.addWidget(self.message)
        lay.addWidget(self.panel)
        lay.addWidget(self.table, 1)
        self.submit_btn.clicked.connect(self.submit)
        self.panel.finished.connect(self._on_finished)

    def submit(self) -> None:
        try:
            req = RunRequest("model_only", to_project_relative(self._app.project_root, self.picker.path()),
                             case_ids=checked(self.cases))
            run_id = str(self._app.run_service.submit(req))
            self._app.run_service.ensure_worker()
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            return
        self.message.setText(f"제출됨: {run_id}")
        self.table.setRowCount(0)
        self.panel.set_run(run_id)
        self.run_submitted.emit(run_id)

    def _on_finished(self, run_id: str, status: str) -> None:
        self.show_results(run_id)
        if status != "succeeded":
            self.message.setText(f"모델 생성이 {status}로 끝났습니다. 아래 이벤트 로그를 확인하세요.")

    def show_results(self, run_id: str) -> None:
        summaries = _files.read_model_summaries(self._app.project_root, run_id)
        self.table.setRowCount(len(summaries))
        for r, s in enumerate(summaries):
            checks = s.get("checks", [])
            failed = [c["name"] for c in checks if not c.get("passed")]
            q = s.get("quality", {})
            vals = (s["model_id"], s.get("case", {}).get("case_id", ""), q.get("n_nodes", ""),
                    q.get("n_elements", ""), f"{q.get('min_scaled_jacobian', float('nan')):.3f}",
                    f"{q.get('max_aspect_ratio', float('nan')):.2f}",
                    "통과" if not failed else "실패: " + ", ".join(failed))
            for c, v in enumerate(vals):
                self.table.setItem(r, c, QTableWidgetItem(str(v)))
