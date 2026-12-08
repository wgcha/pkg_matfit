"""환경 페이지: 프로젝트 열기·프로필 선택·환경 점검."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.ui import run_data as rd
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.view_models import describe_error
from ap_pkg_matfit.ui.widgets import check_icon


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
        theme.set_role("primary", self.check_btn)
        self.open_btn = QPushButton("프로젝트 열기...")
        self.result_label = QLabel("아직 점검하지 않았습니다.")
        theme.set_badge(self.result_label, "neutral")
        self.table = theme.Table(["수준", "코드", "항목", "내용"], "점검에서 발견된 문제가 여기에 표시됩니다.")
        theme.muted(self.path_label)
        self.project_label.setObjectName("cardTitle")
        proj, pl = theme.card("프로젝트")
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(8)
        form.addRow("프로젝트 폴더", self.path_label)
        form.addRow("프로젝트", self.project_label)
        form.addRow("실행 프로필", self.profile_combo)
        pl.addLayout(form)
        row = QHBoxLayout()
        row.addWidget(self.check_btn)
        row.addWidget(self.open_btn)
        row.addStretch(1)
        row.addWidget(self.result_label)
        pl.addLayout(row)
        checklist, cl = theme.card("점검 항목", "프로필이 이 컴퓨터에서 실행 가능한지 항목별로 확인합니다.")
        grid = QHBoxLayout()
        grid.setSpacing(10)
        self.check_items: dict[str, tuple[QFrame, QLabel, QLabel]] = {}
        for key, title, _ in rd.ENV_GROUPS:
            box = QFrame()
            box.setObjectName("kpiCard")
            bl = QHBoxLayout(box)
            bl.setContentsMargins(12, 10, 12, 10)
            icon = check_icon(None)
            txt = QVBoxLayout()
            txt.setSpacing(0)
            name = QLabel(title)
            name.setStyleSheet("font-weight:700;")
            detail = QLabel("점검 전")
            detail.setWordWrap(True)
            theme.muted(detail)
            txt.addWidget(name)
            txt.addWidget(detail)
            bl.addWidget(icon)
            bl.addLayout(txt, 1)
            grid.addWidget(box, 1)
            self.check_items[key] = (box, icon, detail)
        cl.addLayout(grid)
        details, dl = theme.card("세부 문제")
        dl.addWidget(self.table, 1)
        lay = theme.page_layout(self)
        lay.addWidget(proj)
        lay.addWidget(checklist)
        lay.addWidget(details, 1)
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
        self._show_groups(issues)
        theme.set_badge(self.result_label, "success" if not issues else ("danger" if errors else "warning"))
        self.result_label.setText("환경 점검 통과: 문제가 없습니다." if not issues else
                                  f"문제 {len(errors)}건, 경고 {len(issues) - len(errors)}건")
        self.table.setRowCount(len(issues))
        for r, i in enumerate(issues):
            for c, v in enumerate((i.severity, str(i.code), i.path, i.message)):
                self.table.setItem(r, c, QTableWidgetItem(v))

    def _show_groups(self, issues: list) -> None:
        for key, _title, items in rd.env_groups(issues):
            box, icon, detail = self.check_items[key]
            bad = any(i.severity == "error" for i in items)
            ok = not items
            new_icon = check_icon(True if ok else (False if bad else None))
            if not ok and not bad:
                new_icon.setText("!")
                bg, fg, _ = theme.BADGES["warning"]
                new_icon.setStyleSheet(f"background:{bg};color:{fg};border-radius:13px;font-weight:700;")
            box.layout().replaceWidget(icon, new_icon)
            icon.deleteLater()
            self.check_items[key] = (box, new_icon, detail)
            detail.setText("통과" if ok else "; ".join(f"{i.path}: {i.message}" for i in items[:2]))

    def _choose_project(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "프로젝트 폴더 선택", str(self._app.project_root))
        if d:
            self.project_open_requested.emit(d)
