"""레시피 경로 입력(목록·찾아보기)과 케이스 선택 목록 (페이지 공용 위젯)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton, QVBoxLayout, QWidget)

from ap_pkg_matfit.ui import _files
from ap_pkg_matfit.ui.view_models import to_project_relative


NEW_PLAN = "새 계획"


class RecipePicker(QWidget):
    """레시피 경로 입력. 사용자가 목록·찾아보기·경로 입력(Enter·포커스 이탈)으로 고르면 `picked`를 보낸다
    (`set_path`는 코드에서 값만 채우고 보내지 않는다). `can_new` = 목록 끝에 '새 계획'을 둔다: 고르면 `new_requested`."""
    picked = Signal(str)
    new_requested = Signal()

    def __init__(self, root: Path, parent: QWidget | None = None, *, stacked: bool = False, can_new: bool = False) -> None:
        super().__init__(parent)
        self._root = Path(root)
        self._last_picked = ""
        self._can_new = can_new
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
        self.edit.editingFinished.connect(self._typed)
        self.reload()

    def reload(self) -> None:
        self.combo.clear()
        self.combo.addItem("계획 파일 목록")
        self.combo.addItems(_files.list_recipes(self._root))
        if self._can_new:
            self.combo.addItem(NEW_PLAN, NEW_PLAN)

    def _pick(self, idx: int) -> None:
        if self.combo.itemData(idx) == NEW_PLAN:
            self.new_requested.emit()
        elif idx > 0:
            self.choose(self.combo.itemText(idx))

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "계획 파일 선택", str(self._root / "recipes"),
                                              "계획 파일 (*.yaml *.yml *.json)")
        if path:
            self.choose(to_project_relative(self._root, path))

    def _typed(self) -> None:
        if self.path() and self.path() != self._last_picked:
            self.choose(self.path())

    def path(self) -> str:
        return self.edit.text().strip()

    def set_path(self, rel: str) -> None:
        self.edit.setText(rel)
        self._last_picked = rel.strip()

    def choose(self, rel: str) -> None:
        """사용자가 레시피를 고른 것과 같다(값을 채우고 `picked`를 보낸다)."""
        self.set_path(rel)
        self.picked.emit(self.path())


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
