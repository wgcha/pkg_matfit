"""도움말 창([도움말] 메뉴·F1): 간단 사용 가이드(주제 목록) | 기능 설명(탭별 목록 + 찾기) | 업데이트 이력. 창을 띄워 둔 채 작업할 수 있다."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QTabWidget, QTextBrowser, QVBoxLayout,
                               QWidget)

from ap_pkg_matfit import __version__
from ap_pkg_matfit.ui import help_content as hc

GUIDE, FEATURES, CHANGES = range(3)
NAV_WIDTH = 200
PAGE_TITLES = ("간단 사용 가이드", "기능 설명", "버전 업데이트 이력")


def _browser() -> QTextBrowser:
    b = QTextBrowser()
    b.setOpenLinks(False)
    b.setFrameShape(QTextBrowser.NoFrame)
    b.document().setDocumentMargin(14)
    return b


def _nav() -> QListWidget:
    """왼쪽 목록(가이드 주제, 기능 설명 탭)."""
    w = QListWidget()
    w.setFixedWidth(NAV_WIDTH)
    return w


def _nav_item(nav: QListWidget, text: str, key: str) -> None:
    it = QListWidgetItem(text)
    it.setData(Qt.UserRole, key)
    it.setSizeHint(QSize(0, 34))
    nav.addItem(it)


def _nav_head(nav: QListWidget, text: str) -> None:
    """목록의 묶음 제목(고를 수 없다)."""
    it = QListWidgetItem(text)
    it.setFlags(Qt.NoItemFlags)
    f = it.font()
    f.setBold(True)
    it.setFont(f)
    it.setForeground(QColor(hc.MUTED))
    it.setSizeHint(QSize(0, 30))
    nav.addItem(it)


def _select(nav: QListWidget, key: str) -> None:
    for r in range(nav.count()):
        if nav.item(r).data(Qt.UserRole) == key:
            nav.setCurrentRow(r)


def _beside(left: QWidget | QVBoxLayout, right: QWidget) -> QWidget:
    page = QWidget()
    lay = QHBoxLayout(page)
    lay.setContentsMargins(0, 10, 0, 0)
    lay.setSpacing(10)
    if isinstance(left, QVBoxLayout):
        lay.addLayout(left)
    else:
        lay.addWidget(left)
    lay.addWidget(right, 1)
    return page


class HelpWindow(QWidget):
    tab_requested = Signal(str)            # 가이드의 [이 탭 열기]: MainWindow.pages 키

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.Window)
        self.setWindowTitle(f"도움말 — AP PKG MatFit {__version__}")
        self.resize(900, 680)
        self.guide, self.features, self.changes = _browser(), _browser(), _browser()
        self.changes.setHtml(hc.changelog_html())
        self.guide.anchorClicked.connect(self._link)
        self.topic_list = _nav()
        group = ""
        for topic in hc.guide_topics():
            if topic.group != group:
                group = topic.group
                _nav_head(self.topic_list, group)
            _nav_item(self.topic_list, topic.label, topic.key)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("기능 찾기 (예: 끝점)")
        self.search_edit.setClearButtonEnabled(True)
        self.tab_list = _nav()
        for t in hc.feature_tabs():
            _nav_item(self.tab_list, t.title, t.key)
        left = QVBoxLayout()
        left.addWidget(self.search_edit)
        left.addWidget(self.tab_list, 1)
        self.search_edit.setFixedWidth(NAV_WIDTH)
        self.pages = QTabWidget()
        for w, title in zip((_beside(self.topic_list, self.guide), _beside(left, self.features), self.changes), PAGE_TITLES):
            self.pages.addTab(w, title)
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 12)
        root.addWidget(self.pages)
        self.tab_list.currentRowChanged.connect(lambda _r: self._show_features())
        self.search_edit.textChanged.connect(lambda _t: self._show_features())
        self.tab_list.setCurrentRow(0)
        self.topic_list.currentItemChanged.connect(lambda _now, _before: self._show_topic())
        _select(self.topic_list, hc.guide_topics()[0].key)

    def _show_topic(self) -> None:
        it = self.topic_list.currentItem()
        key = it.data(Qt.UserRole) if it is not None else None
        for topic in hc.guide_topics():
            if topic.key == key:
                self.guide.setHtml(topic.html)

    def _show_features(self) -> None:
        query = self.search_edit.text().strip()
        self.tab_list.setEnabled(not query)              # 찾는 동안은 모든 탭에서 찾는다
        tab = hc.feature_tabs()[max(self.tab_list.currentRow(), 0)]
        self.features.setHtml(hc.search_html(query) if query else hc.features_html(tab)[0])

    def _link(self, url: QUrl) -> None:
        if url.scheme() == "tab":
            self.tab_requested.emit(url.path())
        elif url.scheme() == "topic":                     # '한눈에 보기'에서 고른 단계
            _select(self.topic_list, url.path())

    def open_page(self, page: int, tab_key: str = "") -> None:
        """page를 보인다. 기능 설명이면 tab_key(지금 보는 탭)의 설명부터."""
        if page == FEATURES:
            self.search_edit.clear()
            _select(self.tab_list, tab_key)
        self.pages.setCurrentIndex(page)
        self.show()
        self.raise_()
        self.activateWindow()


__all__ = ["CHANGES", "FEATURES", "GUIDE", "HelpWindow", "PAGE_TITLES"]
