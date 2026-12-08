"""라이브러리(물성 카드)와 설계안 비교 패널. 보고서 페이지의 하위 탭으로 쓴다."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.ports import MaterialQuery
from ap_pkg_matfit.ui import _files
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui._tasks import BackgroundTask
from ap_pkg_matfit.ui.view_models import describe_error, parse_study_spec


class LibraryPanel(QWidget):
    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self.run_id: str | None = None
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("이름·출처 검색")
        self.refresh_btn = QPushButton("검색")
        self.import_btn = QPushButton("폴더에서 가져오기...")
        self.register_btn = QPushButton("승인된 실행 등록")
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["카드 ID", "이름", "모델", "출처", "판독"])
        self.table.horizontalHeader().setStretchLastSection(True)
        row = QHBoxLayout()
        for w in (self.filter_edit, self.refresh_btn, self.import_btn, self.register_btn):
            row.addWidget(w)
        lay = QVBoxLayout(self)
        lay.addLayout(row)
        lay.addWidget(self.message)
        lay.addWidget(self.table, 1)
        self.refresh_btn.clicked.connect(self.refresh)
        self.import_btn.clicked.connect(self._import_folder)
        self.register_btn.clicked.connect(self.register_run)
        self.refresh()

    def set_run(self, run_id: str | None) -> None:
        self.run_id = run_id

    def refresh(self) -> None:
        try:
            recs = list(self._app.library.list(MaterialQuery(None, None, self.filter_edit.text().strip())))
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            return
        self.table.setRowCount(len(recs))
        for r, rec in enumerate(recs):
            vals = (rec.card_id, rec.name, rec.model_ref, rec.source,
                    "판독 가능" if rec.parameters is not None else "판독 불가")
            for c, v in enumerate(vals):
                self.table.setItem(r, c, QTableWidgetItem(v))

    def import_folder(self, folder: str) -> None:
        try:
            rec = self._app.library.import_folder(folder)
            self.message.setText(f"등록: {rec.card_id} ({rec.name})")
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
        self.refresh()

    def _import_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "card.k와 meta.json이 있는 폴더")
        if d:
            self.import_folder(d)

    def register_run(self) -> None:
        if not self.run_id:
            self.message.setText("실행을 먼저 선택하세요.")
            return
        try:
            rec = self._app.library.register_approved(self.run_id)
            self.message.setText(f"승인 물성 등록: {rec.card_id}")
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
        self.refresh()


class StudyPanel(QWidget):
    """설계안 비교(S9): DesignStudySpec JSON을 읽어 백그라운드 스레드에서 run_comparison."""

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self._task: BackgroundTask | None = None
        self._study_id: str | None = None
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("study.json")
        self.browse_btn = QPushButton("찾아보기...")
        self.run_btn = QPushButton("비교 실행")
        self.open_btn = QPushButton("비교 리포트 열기")
        self.open_btn.setEnabled(False)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["설계안", "상태", "오류 코드", "카드"])
        self.table.horizontalHeader().setStretchLastSection(True)
        row = QHBoxLayout()
        row.addWidget(self.path_edit, 1)
        for b in (self.browse_btn, self.run_btn, self.open_btn):
            row.addWidget(b)
        lay = QVBoxLayout(self)
        lay.addLayout(row)
        lay.addWidget(self.message)
        lay.addWidget(self.table, 1)
        self.browse_btn.clicked.connect(self._browse)
        self.run_btn.clicked.connect(self.run_study)
        self.open_btn.clicked.connect(self._open_report)

    def _browse(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "설계안 비교 입력", str(self._app.project_root), "JSON (*.json)")
        if p:
            self.path_edit.setText(p)

    def run_study(self) -> None:
        if self._task is not None and self._task.isRunning():
            return
        try:
            spec = parse_study_spec(_files.read_json_file(self.path_edit.text().strip()))
            pid = spec.profile_id or self._app.project_service.load().default_profile
            profile = self._app.profile_catalog.execution(pid)
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            return
        svc = self._app.virtual_test_service
        self._study_id = spec.study_id
        self.run_btn.setEnabled(False)
        self.message.setText("비교 실행 중...")
        self._task = BackgroundTask(lambda: svc.run_comparison(spec, profile), self)
        self._task.succeeded.connect(self._done)
        self._task.failed.connect(self._failed)
        self._task.finished.connect(lambda: self.run_btn.setEnabled(True))
        self._task.start()

    def wait(self, timeout_ms: int = 10000) -> None:
        if self._task is not None:
            self._task.wait(timeout_ms)

    def _done(self, result: object) -> None:
        variants = result.variants  # type: ignore[attr-defined]
        self.table.setRowCount(len(variants))
        for r, v in enumerate(variants):
            for c, val in enumerate((v.variant_id, v.status, ", ".join(v.error_codes), ", ".join(v.card_ids))):
                self.table.setItem(r, c, QTableWidgetItem(val))
        self.open_btn.setEnabled(_files.study_report_path(self._app.project_root, self._study_id or "") is not None)
        self.message.setText(f"비교 완료: {self._study_id}")

    def _failed(self, exc: object) -> None:
        self.message.setText(describe_error(exc))  # type: ignore[arg-type]

    def _open_report(self) -> None:
        p = _files.study_report_path(Path(self._app.project_root), self._study_id or "")
        if p is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))
