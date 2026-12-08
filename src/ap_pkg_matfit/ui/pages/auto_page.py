"""자동 페이지: 레시피 로드·검증·제출·진행·취소·재개."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSplitter, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.ui import _files
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.pages._recipe_picker import RecipePicker
from ap_pkg_matfit.ui.pages.run_panel import RunPanel
from ap_pkg_matfit.ui.view_models import describe_error, to_project_relative


class AutoPage(QWidget):
    run_submitted = Signal(str)

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self.picker = RecipePicker(app.project_root)
        self.load_btn = QPushButton("불러오기")
        self.validate_btn = QPushButton("검증")
        self.submit_btn = QPushButton("제출")
        self.recipe_view = QPlainTextEdit()
        self.recipe_view.setReadOnly(True)
        self.validation_label = QLabel("레시피를 불러와 검증하세요.")
        self.validation_label.setWordWrap(True)
        self.issue_table = QTableWidget(0, 3)
        self.issue_table.setHorizontalHeaderLabels(["수준", "항목", "내용"])
        self.issue_table.horizontalHeader().setStretchLastSection(True)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.panel = RunPanel(app.run_service)
        row = QHBoxLayout()
        for b in (self.load_btn, self.validate_btn, self.submit_btn):
            row.addWidget(b)
        row.addStretch(1)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(QLabel("레시피 내용"))
        ll.addWidget(self.recipe_view, 1)
        ll.addWidget(self.validation_label)
        ll.addWidget(self.issue_table)
        split = QSplitter(Qt.Horizontal)
        split.addWidget(left)
        split.addWidget(self.panel)
        lay = QVBoxLayout(self)
        lay.addWidget(self.picker)
        lay.addLayout(row)
        lay.addWidget(self.message)
        lay.addWidget(split, 1)
        self.load_btn.clicked.connect(self.load_recipe)
        self.validate_btn.clicked.connect(self.validate)
        self.submit_btn.clicked.connect(self.submit)

    def _rel(self) -> str:
        return to_project_relative(self._app.project_root, self.picker.path())

    def load_recipe(self) -> None:
        try:
            self.recipe_view.setPlainText(_files.read_recipe_text(self._app.project_root, self._rel()))
            self.message.setText("레시피를 불러왔습니다.")
        except Exception as e:  # noqa: BLE001
            self.recipe_view.clear()
            self.message.setText(describe_error(e))

    def validate(self) -> bool:
        self.issue_table.setRowCount(0)
        try:
            issues = list(self._app.run_service.validate_recipe(self._rel(), None))
        except Exception as e:  # noqa: BLE001
            self.validation_label.setText(describe_error(e))
            return False
        errors = [i for i in issues if i.severity == "error"]
        self.validation_label.setText("검증 통과" if not errors else f"검증 실패: 오류 {len(errors)}건")
        self.issue_table.setRowCount(len(issues))
        for r, i in enumerate(issues):
            for c, v in enumerate((i.severity, i.path, i.message)):
                self.issue_table.setItem(r, c, QTableWidgetItem(v))
        return not errors

    def submit(self) -> None:
        if not self.validate():
            self.message.setText("검증을 통과해야 제출할 수 있습니다.")
            return
        try:
            run_id = str(self._app.run_service.submit(RunRequest("recipe", self._rel())))
            self._app.run_service.ensure_worker()
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            return
        self.message.setText(f"제출됨: {run_id}")
        self.panel.set_run(run_id)
        self.run_submitted.emit(run_id)

    def attach_run(self, run_id: str) -> None:
        """다른 경로(재접속·목록)에서 열린 실행을 이 화면에 연결한다."""
        self.panel.set_run(run_id)
