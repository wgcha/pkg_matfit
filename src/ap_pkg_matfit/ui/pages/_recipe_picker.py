"""레시피 경로 입력(목록·찾아보기)과 케이스 선택 목록 (페이지 공용 위젯)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton, QVBoxLayout, QWidget)

from ap_pkg_matfit.ui import _files
from ap_pkg_matfit.ui.view_models import to_project_relative


class RecipePicker(QWidget):
    def __init__(self, root: Path, parent: QWidget | None = None, *, stacked: bool = False) -> None:
        super().__init__(parent)
        self._root = Path(root)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("recipes/standard_2stage.yaml (프로젝트 기준 경로)")
        self.combo = QComboBox()
        self.browse_btn = QPushButton("찾아보기...")
        if stacked:   # 좁은 카드: 목록 위, 경로·찾아보기 아래
            outer = QVBoxLayout(self)
            outer.setContentsMargins(0, 0, 0, 0)
            outer.setSpacing(6)
            outer.addWidget(self.combo)
            lay = QHBoxLayout()
            outer.addLayout(lay)
        else:
            lay = QHBoxLayout(self)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.addWidget(self.combo)
        lay.addWidget(self.edit, 1)
        lay.addWidget(self.browse_btn)
        self.combo.activated.connect(self._pick)
        self.browse_btn.clicked.connect(self._browse)
        self.reload()

    def reload(self) -> None:
        self.combo.clear()
        self.combo.addItem("레시피 목록")
        self.combo.addItems(_files.list_recipes(self._root))

    def _pick(self, idx: int) -> None:
        if idx > 0:
            self.edit.setText(self.combo.itemText(idx))

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "레시피 선택", str(self._root / "recipes"),
                                              "레시피 (*.yaml *.yml *.json)")
        if path:
            self.edit.setText(to_project_relative(self._root, path))

    def path(self) -> str:
        return self.edit.text().strip()

    def set_path(self, rel: str) -> None:
        self.edit.setText(rel)


def case_list(cases: list[str]) -> QListWidget:
    w = QListWidget()
    for c in cases:
        it = QListWidgetItem(c)
        it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
        it.setCheckState(Qt.Unchecked)
        w.addItem(it)
    return w


def checked(w: QListWidget) -> tuple[str, ...]:
    return tuple(w.item(i).text() for i in range(w.count()) if w.item(i).checkState() == Qt.Checked)
