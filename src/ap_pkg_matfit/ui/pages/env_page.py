"""환경 페이지: 프로젝트 열기·프로필 선택·환경 점검."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.view_models import describe_error


class EnvPage(QWidget):
    project_open_requested = Signal(str)

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self.path_label = QLabel(str(app.project_root))
        self.project_label = QLabel("-")
        self.profile_combo = QComboBox()
        self.profile_combo.setEditable(True)
        self.check_btn = QPushButton("환경 점검")
        self.open_btn = QPushButton("프로젝트 열기...")
        self.result_label = QLabel("아직 점검하지 않았습니다.")
        self.result_label.setWordWrap(True)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["수준", "코드", "항목", "내용"])
        self.table.horizontalHeader().setStretchLastSection(True)
        form = QFormLayout()
        form.addRow("프로젝트 폴더", self.path_label)
        form.addRow("프로젝트", self.project_label)
        form.addRow("실행 프로필", self.profile_combo)
        row = QHBoxLayout()
        row.addWidget(self.check_btn)
        row.addWidget(self.open_btn)
        row.addStretch(1)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addLayout(row)
        lay.addWidget(self.result_label)
        lay.addWidget(self.table, 1)
        self.check_btn.clicked.connect(self.check)
        self.open_btn.clicked.connect(self._choose_project)
        self.refresh()

    def refresh(self) -> None:
        profiles = ["mock_test", "local_dyna"]
        try:
            m = self._app.project_service.load()
            self.project_label.setText(f"{m.name} ({m.project_id})")
            if m.default_profile and m.default_profile not in profiles:
                profiles.insert(0, m.default_profile)
            default = m.default_profile
        except Exception as e:  # noqa: BLE001
            self.project_label.setText(describe_error(e))
            default = profiles[0]
        self.profile_combo.clear()
        self.profile_combo.addItems(profiles)
        self.profile_combo.setCurrentText(default)

    def profile_id(self) -> str:
        return self.profile_combo.currentText().strip()

    def check(self) -> None:
        self.table.setRowCount(0)
        try:
            issues = list(self._app.project_service.check_environment(self.profile_id()))
        except Exception as e:  # noqa: BLE001
            self.result_label.setText(describe_error(e))
            return
        errors = [i for i in issues if i.severity == "error"]
        self.result_label.setText("환경 점검 통과: 문제가 없습니다." if not issues else
                                  f"문제 {len(errors)}건, 경고 {len(issues) - len(errors)}건")
        self.table.setRowCount(len(issues))
        for r, i in enumerate(issues):
            for c, v in enumerate((i.severity, str(i.code), i.path, i.message)):
                self.table.setItem(r, c, QTableWidgetItem(v))

    def _choose_project(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "프로젝트 폴더 선택", str(self._app.project_root))
        if d:
            self.project_open_requested.emit(d)
