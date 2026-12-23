"""도움말 창([도움말] 메뉴·F1): 간단 사용 가이드 | 기능 설명(탭별 목록 + 찾기) | 업데이트 이력. 창을 띄워 둔 채 작업할 수 있다."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtWidgets import (QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QTabWidget, QTextBrowser, QVBoxLayout,
                               QWidget)

from ap_pkg_matfit import __version__
from ap_pkg_matfit.ui import help_content as hc

GUIDE, FEATURES, CHANGES = range(3)
PAGE_TITLES = ("간단 사용 가이드", "기능 설명", "버전 업데이트 이력")


def _browser() -> QTextBrowser:
    b = QTextBrowser()
    b.setOpenLinks(False)
    b.setFrameShape(QTextBrowser.NoFrame)
    b.document().setDocumentMargin(14)
    return b


class HelpWindow(QWidget):
    tab_requested = Signal(str)            # 가이드의 [이 탭 열기]: MainWindow.pages 키

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.Window)
        self.setWindowTitle(f"도움말 — AP PKG MatFit {__version__}")
        self.resize(900, 680)
        self.guide, self.features, self.changes = _browser(), _browser(), _browser()
        self.guide.setHtml(hc.guide_html())
        self.changes.setHtml(hc.changelog_html())
        self.guide.anchorClicked.connect(self._link)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("기능 찾기 (예: 끝점)")
        self.search_edit.setClearButtonEnabled(True)
        self.tab_list = QListWidget()
        self.tab_list.setFixedWidth(200)
        for t in hc.feature_tabs():
            it = QListWidgetItem(t.title)
            it.setData(Qt.UserRole, t.key)
            it.setSizeHint(QSize(0, 34))
            self.tab_list.addItem(it)
        page = QWidget()
        lay = QHBoxLayout(page)
        lay.setContentsMargins(0, 10, 0, 0)
        lay.setSpacing(10)
        left = QVBoxLayout()
        left.addWidget(self.search_edit)
        left.addWidget(self.tab_list, 1)
        self.search_edit.setFixedWidth(200)
        lay.addLayout(left)
        lay.addWidget(self.features, 1)
        self.pages = QTabWidget()
        for w, title in zip((self.guide, page, self.changes), PAGE_TITLES):
            self.pages.addTab(w, title)
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 12)
        root.addWidget(self.pages)
        self.tab_list.currentRowChanged.connect(lambda _r: self._show_features())
        self.search_edit.textChanged.connect(lambda _t: self._show_features())
        self.tab_list.setCurrentRow(0)

    def _show_features(self) -> None:
        query = self.search_edit.text().strip()
        self.tab_list.setEnabled(not query)              # 찾는 동안은 모든 탭에서 찾는다
        tab = hc.feature_tabs()[max(self.tab_list.currentRow(), 0)]
        self.features.setHtml(hc.search_html(query) if query else hc.features_html(tab)[0])

    def _link(self, url: QUrl) -> None:
        if url.scheme() == "tab":
            self.tab_requested.emit(url.path())

    def open_page(self, page: int, tab_key: str = "") -> None:
        """page를 보인다. 기능 설명이면 tab_key(지금 보는 탭)의 설명부터."""
        if page == FEATURES:
            self.search_edit.clear()
            for r in range(self.tab_list.count()):
                if self.tab_list.item(r).data(Qt.UserRole) == tab_key:
                    self.tab_list.setCurrentRow(r)
        self.pages.setCurrentIndex(page)
        self.show()
        self.raise_()
        self.activateWindow()


__all__ = ["CHANGES", "FEATURES", "GUIDE", "HelpWindow", "PAGE_TITLES"]
