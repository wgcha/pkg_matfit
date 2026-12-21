"""피팅 페이지: 레시피의 한 단계만 담은 레시피를 recipes/_fit_<stage>.yaml로 저장해 같은 서비스로 제출."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox,
                               QSplitter, QWidget)

from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.ui import _files, theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.pages._recipe_picker import RecipePicker, case_list, checked
from ap_pkg_matfit.ui.pages.run_panel import RunPanel
from ap_pkg_matfit.ui.view_models import (RecipeDraft, build_stage_recipe, describe_error, dump_recipe,
                                          load_recipe_dict, stage_ids, to_project_relative)


class FitPage(QWidget):
    run_submitted = Signal(str)

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self._recipe: dict = {}
        self.picker = RecipePicker(app.project_root, stacked=True)
        self.load_btn = QPushButton("단계 불러오기")
        self.stage_combo = QComboBox()
        try:
            cases = [c.case_id for c in app.project_service.load().cases]
        except Exception:  # noqa: BLE001
            cases = []
        self.cases = case_list(cases)
        self.keys_edit = QLineEdit()
        self.keys_edit.setPlaceholderText("비우면 계획 파일 값: die.static_e, emc.static_e")
        self.evals_spin = QSpinBox()
        self.evals_spin.setRange(0, 100000)
        self.evals_spin.setSpecialValueText("계획 파일 값")
        self.validate_btn = QPushButton("저장 후 검사")
        self.submit_btn = QPushButton("저장 후 실행")
        theme.set_role("primary", self.submit_btn)
        self.cases.setMaximumHeight(130)
        self.evals_spin.setButtonSymbols(QSpinBox.NoButtons)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        self.panel = RunPanel(app.run_service, root=app.project_root, monitor=True)
        setup, sl = theme.card("개별 단계 피팅", "계획 파일에서 한 단계만 골라 따로 실행합니다.")
        sl.addWidget(self.picker)
        form = QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        form.addRow("단계", self.stage_combo)
        form.addRow("케이스(비우면 계획 파일 값)", self.cases)
        form.addRow("피팅 변수", self.keys_edit)
        form.addRow("최대 시도 횟수", self.evals_spin)
        sl.addLayout(form)
        row = QHBoxLayout()
        for b in (self.load_btn, self.validate_btn, self.submit_btn):
            row.addWidget(b)
        row.addStretch(1)
        sl.addLayout(row)
        sl.addWidget(self.message)
        sl.addStretch(1)
        right, rl = theme.card()
        rl.addWidget(self.panel, 1)
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(setup)
        split.addWidget(right)
        split.setSizes([360, 940])
        lay = theme.page_layout(self)
        lay.addWidget(split, 1)
        self.load_btn.clicked.connect(self.load_stages)
        self.validate_btn.clicked.connect(self.validate)
        self.submit_btn.clicked.connect(self.submit)

    def load_stages(self) -> None:
        try:
            rel = to_project_relative(self._app.project_root, self.picker.path())
            self._recipe = load_recipe_dict(_files.read_recipe_text(self._app.project_root, rel))
            self.stage_combo.clear()
            self.stage_combo.addItems(stage_ids(self._recipe))
            self.message.setText("단계를 불러왔습니다.")
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))

    def draft(self) -> RecipeDraft:
        keys = tuple(k.strip() for k in self.keys_edit.text().split(",") if k.strip())
        return RecipeDraft(self.picker.path(), self.stage_combo.currentText(), checked(self.cases), keys,
                           self.evals_spin.value() or None)

    def _save(self) -> str:
        if not self._recipe:
            self.load_stages()
        d = self.draft()
        text = dump_recipe(build_stage_recipe(self._recipe, d))
        self._app.project_service.save_recipe(d.target_path, text)
        return d.target_path

    def validate(self) -> bool:
        try:
            rel = self._save()
            issues = [i for i in self._app.run_service.validate_recipe(rel, None) if i.severity == "error"]
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            return False
        self.message.setText("검사 통과" if not issues else
                             "검사 실패:\n" + "\n".join(f"{i.path}: {i.message}" for i in issues))
        return not issues

    def submit(self) -> None:
        if not self.validate():
            return
        try:
            run_id = str(self._app.run_service.submit(RunRequest("recipe", self.draft().target_path)))
            self._app.run_service.ensure_worker()
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            return
        self.message.setText(f"실행 요청됨: {run_id}")
        self.panel.set_run(run_id)
        self.run_submitted.emit(run_id)
