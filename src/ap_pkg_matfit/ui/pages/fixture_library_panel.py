"""시험기·지그 전역 라이브러리 등록 화면(1. 환경 탭). 저장은 `FixtureLibrary`로만 한다.

라이브러리는 프로그램 단위(프로젝트 밖)다. 프로젝트는 등록된 항목을 참조만 한다. 지그·시험기는 LS-DYNA .k만
받는다(STEP 지그는 사내 전처리기에서 .k로 메싱해 등록).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.view_models import describe_error

COLUMNS = ("ID", "종류", "출처", "파트", "메쉬", "원본 파일")
KIND_TEXT = {"rig": "시험기", "jig": "지그"}
ORIGIN_TEXT = {"builtin": "내장", "library": "등록"}
KEY_FILTER = "LS-DYNA keyword (*.k *.key *.dyn);;모든 파일 (*)"


def safe_id(stem: str) -> str:
    s = re.sub(r"[^a-z0-9_-]+", "_", stem.lower()).strip("_-")
    return (s or "item")[:64]


class FixtureLibraryPanel(QWidget):
    """목록(시험기·지그) + 등록(.k)·목록에서 빼기. 내장 항목은 뺄 수 없다."""

    changed = Signal()

    def __init__(self, library: object, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._lib = library
        self.rows: list[tuple[str, str, str]] = []        # (kind, origin, id)
        self.confirm: Callable[[str], bool] = lambda text: QMessageBox.question(
            self, "시험기·지그 라이브러리", text) == QMessageBox.Yes
        self.pick_file: Callable[[], str] = lambda: QFileDialog.getOpenFileName(
            self, "등록할 LS-DYNA 키워드 파일", "", KEY_FILTER)[0]
        self.table = theme.Table(COLUMNS, "등록된 시험기·지그가 없습니다.")
        self.table.setMinimumHeight(260)
        self.kind_combo = QComboBox()
        self.kind_combo.addItem("시험기", "rig")
        self.kind_combo.addItem("지그", "jig")
        self.id_edit = QLineEdit()
        self.id_edit.setPlaceholderText("ID(비우면 파일 이름)")
        self.add_btn = QPushButton("등록(.k)...")
        self.remove_btn = QPushButton("목록에서 빼기")
        theme.set_role("primary", self.add_btn)
        self.location_label = QLabel("")
        self.location_label.setWordWrap(True)
        self.location_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        theme.muted(self.location_label)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        card, cl = theme.card(
            "시험기·지그 라이브러리",
            "이 컴퓨터의 모든 프로젝트가 함께 쓰는 시험기·지그입니다. 프로젝트는 여기 등록된 항목을 골라 쓰고, "
            "역할·장착·측정 설정 변경은 그 프로젝트에만 저장됩니다. .k만 등록할 수 있습니다(STEP은 전처리기에서 .k로 "
            "메싱한 뒤 등록). 같은 ID로 다시 등록할 수 없고, 빼도 원본 파일은 지우지 않습니다.", spacing=8)
        cl.addWidget(self.table, 1)
        row = QHBoxLayout()
        row.addWidget(self.kind_combo)
        row.addWidget(self.id_edit, 1)
        row.addWidget(self.add_btn)
        row.addStretch(1)
        row.addWidget(self.remove_btn)
        cl.addLayout(row)
        cl.addWidget(self.location_label)
        cl.addWidget(self.message)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(card, 1)
        self.add_btn.clicked.connect(lambda: self.register_file(self.pick_file()))
        self.remove_btn.clicked.connect(self.remove_selected)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.refresh()

    # ---------------------------------------------------------------- 목록
    def available(self) -> bool:
        return self._lib is not None and hasattr(self._lib, "entries")

    def set_library(self, library: object) -> None:
        self._lib = library
        self.refresh()

    def refresh(self, select: tuple[str, str] | None = None) -> None:
        self.rows = []
        self.table.setRowCount(0)
        if not self.available():
            self.location_label.setText("라이브러리를 쓸 수 없습니다.")
            self._selection_changed()
            return
        root = getattr(getattr(self._lib, "files", None), "root", "")
        self.location_label.setText(f"저장 위치: {root}" if root else "")
        entries = []
        try:
            for kind in ("rig", "jig"):
                entries += list(self._lib.entries(kind))          # type: ignore[union-attr]
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
        self.table.setRowCount(len(entries))
        for r, e in enumerate(entries):
            m = e.record.model
            self.rows.append((e.kind, e.origin, m.rig_id))
            cells = (m.rig_id, KIND_TEXT[e.kind], ORIGIN_TEXT.get(e.origin, e.origin), str(len(m.parts)),
                     "있음" if m.has_mesh else "없음", m.source_name)
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                if c == 0:
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                if c == 5:
                    it.setToolTip(f"파일 식별값(sha256): {m.sha256}")
                self.table.setItem(r, c, it)
            if select == (e.kind, m.rig_id):
                self.table.selectRow(r)
        self._selection_changed()

    def current(self) -> tuple[str, str, str] | None:
        r = self.table.currentRow()
        sel = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not sel or r < 0 or r >= len(self.rows):
            return None
        return self.rows[r]

    def _selection_changed(self) -> None:
        cur = self.current()
        self.remove_btn.setEnabled(bool(cur and cur[1] != "builtin"))
        self.add_btn.setEnabled(self.available())

    # ---------------------------------------------------------------- 등록·빼기
    def register_file(self, path: str, kind: str | None = None, item_id: str | None = None) -> bool:
        if not path or not self.available():
            return False
        kind = kind or str(self.kind_combo.currentData())
        item_id = item_id or self.id_edit.text().strip() or safe_id(Path(path).stem)
        try:
            rec = self._lib.register(kind, Path(path), item_id)   # type: ignore[union-attr]
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            theme.set_tone(self.message, "danger")
            return False
        self.id_edit.clear()
        self.message.setText(f"등록: {KIND_TEXT[kind]} {item_id} · 파트 {len(rec.model.parts)}개")
        theme.set_tone(self.message, "success")
        self.refresh(select=(kind, item_id))
        self.changed.emit()
        return True

    def remove_selected(self) -> bool:
        cur = self.current()
        if cur is None or cur[1] == "builtin":
            return False
        kind, _origin, item_id = cur
        if not self.confirm(f"{KIND_TEXT[kind]} '{item_id}'을(를) 라이브러리 목록에서 뺄까요?\n"
                            "원본 파일은 남고, 이미 확정한 시험 레시피는 확정 당시 사본으로 계속 쓸 수 있습니다. "
                            "같은 ID로는 다시 등록할 수 없습니다."):
            return False
        try:
            self._lib.remove(kind, item_id)                      # type: ignore[union-attr]
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            theme.set_tone(self.message, "danger")
            return False
        self.message.setText(f"목록에서 뺌: {item_id}")
        theme.set_tone(self.message, "neutral")
        self.refresh()
        self.changed.emit()
        return True
