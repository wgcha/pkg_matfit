"""자동 페이지: 레시피 로드·검증·제출·진행·취소·재개."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSplitter, QTableWidgetItem,
                               QWidget)

from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.ui import _files, theme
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
        theme.set_role("primary", self.submit_btn)
        self.recipe_view = QPlainTextEdit()
        self.recipe_view.setReadOnly(True)
        theme.style_code(self.recipe_view, "레시피를 선택하고 [불러오기]를 누르세요.")
        self.validation_label = QLabel("레시피를 불러와 검증하세요.")
        self.validation_label.setWordWrap(True)
        self.issue_table = theme.Table(["수준", "항목", "내용"], "검증 문제가 없습니다.")
        self.issue_table.setMaximumHeight(150)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        self.panel = RunPanel(app.run_service, root=app.project_root, monitor=True)
        top, tl = theme.card("원클릭 자동 실행")
        top.setToolTip("레시피의 모든 단계(Stage 1 → Lock → Stage 2 → 검증)를 순서대로 실행합니다.")
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.picker, 1)
        for b in (self.load_btn, self.validate_btn, self.submit_btn):
            row.addWidget(b)
        tl.addLayout(row)
        tl.addWidget(self.message)
        left, ll = theme.card("레시피")
        ll.addWidget(self.recipe_view, 1)
        ll.addWidget(self.validation_label)
        ll.addWidget(self.issue_table)
        right, rl = theme.card()
        rl.addWidget(self.panel, 1)
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([300, 1000])
        lay = theme.page_layout(self)
        lay.addWidget(top)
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
        theme.set_tone(self.validation_label, "success" if not errors else "danger")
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
