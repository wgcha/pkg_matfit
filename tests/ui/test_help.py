"""[도움말] 메뉴·도움말 창과 마우스 말풍선(help_tips)."""
from __future__ import annotations

import re

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QEvent, QPoint, Qt  # noqa: E402
from PySide6.QtGui import QHelpEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QAbstractSpinBox, QApplication, QComboBox,  # noqa: E402
                               QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QTableView, QTabBar, QTabWidget, QWidget)

from ap_pkg_matfit.ui import help_content as hc, help_tips  # noqa: E402
from ap_pkg_matfit.ui.help_window import CHANGES, FEATURES, GUIDE  # noqa: E402

INTERACTIVE = (QAbstractButton, QComboBox, QLineEdit, QAbstractSpinBox, QAbstractItemView, QPlainTextEdit)


@pytest.fixture
def hover(qapp, monkeypatch):
    """위젯(의 한 점)에 마우스를 멈춘 것과 같은 ToolTip 이벤트를 보내고 뜬 말풍선 글을 돌려준다(없으면 "")."""
    shown: list[str] = []

    class Tip:
        @staticmethod
        def showText(_pos, text, *_a):  # noqa: N802 (Qt 이름)
            shown.append(text)

    monkeypatch.setattr(help_tips, "QToolTip", Tip)

    def _hover(w: QWidget, pos: QPoint | None = None) -> str:
        shown.clear()
        g = w.mapToGlobal(pos or w.rect().center())
        leaf = w.window().childAt(w.window().mapFromGlobal(g)) or w.window()     # Qt가 이벤트를 주는 맨 안쪽 위젯
        QApplication.sendEvent(leaf, QHelpEvent(QEvent.ToolTip, leaf.mapFromGlobal(g), g))
        assert len(shown) <= 1, "말풍선이 두 번 떴다"
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>|&nbsp;", " ", shown[0])).strip() if shown else ""
    return _hover


@pytest.fixture
def window(make_window, qapp):
    w = make_window(interval_ms=60_000)
    w.resize(1700, 1500)            # 스크롤 없이 위쪽 칸이 모두 보이게
    for _ in range(5):
        qapp.processEvents()
    return w


def _show(window, key, qapp):
    page = window.pages[key]
    window.tabs.setCurrentWidget(page)
    for _ in range(5):
        qapp.processEvents()
    return page


def _label(page: QWidget, text: str) -> QLabel:
    return next(x for x in page.findChildren(QLabel) if x.text() == text and x.isVisible())


# ---------------------------------------------------------------- 말풍선

def test_button_bubble_has_text_and_example(window, hover):
    text = hover(window.pages["env"].create_btn)
    item = hc.items_by_id()["EnvPage.create_btn"]
    assert text.startswith(item.title) and "예시" in text


def test_label_shows_help_of_its_field(window, hover):
    """이름표 위에서는 옆 칸의 설명. 바깥 탭 묶음·카드의 설명이 가로채지 않는다."""
    assert hover(_label(window.pages["env"], "위치")).startswith(hc.items_by_id()["EnvPage.new_location"].title)


def test_header_and_tab_bubbles_are_per_column_and_tab(window, hover, qapp):
    stage = _show(window, "stage", qapp)
    head = stage.table.horizontalHeader()
    texts = [hover(head.viewport(), QPoint(head.sectionViewportPosition(i) + 6, head.height() // 2)) for i in (1, 4)]
    names = [hc.caption(str(stage.table.model().headerData(i, Qt.Horizontal))) for i in (1, 4)]
    assert [t.startswith(n) for t, n in zip(texts, names)] == [True, True] and texts[0] != texts[1]
    bar = window.tabs.tabBar()
    assert hover(bar, bar.tabRect(2).center()).startswith("3.")


def test_own_tooltip_is_kept_when_set_later(window, hover):
    """설명을 붙인 뒤에 위젯이 자기 툴팁(상태 글)을 달아도 설명과 함께 보인다. 설명과 같은 내용(`hide_own`)이면 뺀다."""
    env = window.pages["env"]
    items = hc.items_by_id()
    assert not items["EnvPage.open_btn"].hide_own and items["EnvPage.create_btn"].hide_own
    for name, seen in (("open_btn", True), ("create_btn", False)):
        getattr(env, name).setToolTip("상태 글")
        text = hover(getattr(env, name))
        assert text.startswith(items[f"EnvPage.{name}"].title) and ("지금 상태 글" in text) is seen


def test_no_bubble_on_empty_area_or_cells(window, hover, qapp):
    env = window.pages["env"]
    assert hover(env, QPoint(2, env.height() - 3)) == ""
    model = _show(window, "model", qapp)
    table = next(t for t in model.findChildren(QTableView) if t.isVisible() and t.model().rowCount() > 0)
    cell = table.visualRect(table.model().index(0, 0)).center()
    assert hover(table.viewport(), cell) == ""


def test_every_interactive_widget_has_help(window):
    """새 버튼·칸·표를 넣으면 features.yaml에도 설명을 넣는다(표 칸 안의 위젯은 머리글 설명으로 충분)."""
    missing = []
    for w in window.findChildren(QWidget):
        parent = w.parentWidget()
        if not isinstance(w, INTERACTIVE) or isinstance(w, QHeaderView) or help_tips.item_for(w) is not None:
            continue
        if isinstance(parent, (QAbstractSpinBox, QComboBox, QTabBar, QTabWidget)):       # 칸·탭 줄의 부품
            continue
        p, inner = parent, False
        while p is not None:
            inner = inner or isinstance(p, QAbstractItemView) or p.metaObject().className().startswith("QComboBoxPrivate")
            p = p.parentWidget()
        if not inner:
            missing.append((next(iter(help_tips.widget_ids(w)), type(w).__name__), getattr(w, "text", str)()))
    assert not missing


def test_every_visible_column_and_tab_has_help(window):
    missing = []
    for w in window.findChildren(QWidget):
        item = help_tips.item_for(w) if isinstance(w, (QTableView, QTabWidget)) else None
        if item is None:
            continue
        if isinstance(w, QTabWidget):
            known, names = item.tabs, [w.tabText(i) for i in range(w.count())]
        else:
            known = item.cols
            names = [str(w.model().headerData(c, Qt.Horizontal) or "") for c in range(w.model().columnCount())]
        missing += [(item.title, n) for n in names if known and hc.caption(n) and hc.caption(n) not in known]
    assert not missing


def test_dialog_gets_bubbles_when_it_becomes_active(window, hover, qapp):
    from ap_pkg_matfit.ui.pages.solver_profiles import SolverProfileDialog

    dlg = SolverProfileDialog(lambda *_a: None, window)
    dlg.show()
    qapp.focusChanged.emit(None, dlg.ncpu_spin)
    qapp.processEvents()
    assert hover(dlg.ncpu_spin).startswith(hc.items_by_id()["SolverProfileDialog.ncpu_spin"].title)
    assert hover(_label(dlg, "실행 위치")) != ""
    dlg.close()


# ---------------------------------------------------------------- 메뉴·창

def test_menu_opens_each_page(window, qapp):
    for page in (GUIDE, FEATURES, CHANGES):
        window.help_actions[page].trigger()
        assert window.help_window.isVisible() and window.help_window.pages.currentIndex() == page


def test_f1_opens_features_of_current_tab(window, qapp):
    _show(window, "data", qapp)
    window.activateWindow()
    qapp.processEvents()
    QTest.keyClick(window, Qt.Key_F1)
    hw = window.help_window
    assert hw is not None and hw.pages.currentIndex() == FEATURES
    assert hw.tab_list.currentItem().data(Qt.UserRole) == "data"


def test_search_and_open_tab_link(window, qapp):
    window.show_help(FEATURES)
    hw = window.help_window
    hw.search_edit.setText("마찰 계수")
    assert "마찰계수" in hw.features.toPlainText() and not hw.tab_list.isEnabled()
    hw.search_edit.clear()
    assert hw.tab_list.isEnabled()
    from PySide6.QtCore import QUrl

    hw.guide.anchorClicked.emit(QUrl("tab:report"))
    assert window.tabs.currentWidget() is window.pages["report"]


def test_guide_shows_one_topic_from_the_list(window, qapp):
    """왼쪽 목록에서 고른 주제만 보인다. 묶음 제목은 고를 수 없고, '한눈에 보기'의 단계를 누르면 그 주제로 간다."""
    from PySide6.QtCore import QUrl

    window.show_help(GUIDE)
    hw, nav = window.help_window, window.help_window.topic_list
    rows = {nav.item(r).data(Qt.UserRole): r for r in range(nav.count()) if nav.item(r).data(Qt.UserRole)}
    assert nav.currentItem().text() == "한눈에 보기" and "[환경 점검]을 눌러" not in hw.guide.toPlainText()
    heads = [nav.item(r) for r in range(nav.count()) if r not in rows.values()]
    assert len(heads) == 3 and not any(h.flags() & Qt.ItemIsSelectable for h in heads)
    nav.setCurrentRow(rows["new_rig"])
    text = hw.guide.toPlainText()
    assert "새 시험기 ID" in text and "막혔을 때" not in text and "압축 시편" not in text
    hw.guide.anchorClicked.emit(QUrl("topic:env"))
    assert nav.currentRow() == rows["env"] and "[환경 점검]을 눌러" in hw.guide.toPlainText()


def test_help_window_closes_with_main_window(window, qapp):
    window.show_help()
    hw = window.help_window
    window.close()
    assert not hw.isVisible()
