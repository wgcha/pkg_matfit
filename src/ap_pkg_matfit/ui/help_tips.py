"""말풍선 도움말: 화면의 버튼·칸·표 머리글·탭에 마우스를 대면 `features.yaml`의 설명과 예시를 보여 준다.

페이지 코드는 고치지 않는다. 위젯이 어느 클래스의 어느 속성인지(`클래스.속성`, `widget_ids`)로 설명을 찾으므로 새 버튼은
`features.yaml`에 한 항목만 더하면 된다.

- 설명이 있는 위젯에는 필터를 단다(`attach` 때). 위젯이 자기 툴팁을 가지면 이벤트를 먼저 처리하기 때문이다. 원래 툴팁은
  지우지 않고 말풍선의 '지금' 줄에 붙인다(상태 글·꺼진 이유 등). 설명과 같은 내용이면 `hide_own`으로 뺀다.
- 이름표·표 머리글·나중에 만들어진 위젯: Qt가 처리하지 않은 ToolTip 이벤트를 부모로 올려 창까지 보내므로 창 필터가 받아
  커서 아래 위젯을 찾는다(앱 전체 필터는 모든 이벤트마다 파이썬을 부르므로 쓰지 않는다).
- 표 칸은 원래 툴팁만(설명은 머리글에). 입력 칸 왼쪽의 이름표는 그 칸의 설명을 보여 준다.
- 대화상자는 활성 창이 될 때 붙인다(`focusChanged`).
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import replace

import shiboken6
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt
from PySide6.QtWidgets import (QAbstractItemView, QAbstractSpinBox, QApplication, QComboBox,
                               QFormLayout, QHeaderView, QLabel, QLayout, QLineEdit, QTabBar, QTabWidget, QToolTip,
                               QWidget)

from ap_pkg_matfit.ui import help_content as hc

_PKG = "ap_pkg_matfit."
_FIELDS = (QComboBox, QLineEdit, QAbstractSpinBox)


def _hits(owner: object, w: QWidget) -> Iterator[str]:
    """owner의 속성 중 w가 있는 자리: 'name', dict 'name.키'(안쪽 dict도 마지막 키)·'name.*'(키가 그때그때 다를 때),
    목록 'name.번호'."""
    for name, v in list(vars(owner).items()):
        if v is w:
            yield name
        elif isinstance(v, dict):
            for k, x in list(v.items()):
                if x is w:
                    yield from (f"{name}.{k}", f"{name}.*")
                elif isinstance(x, dict):
                    yield from (f"{name}.{k2}" for k2, y in list(x.items()) if y is w)
                elif isinstance(x, (list, tuple)):
                    yield from (f"{name}.{i}" for i, y in enumerate(x) if y is w)
        elif isinstance(v, (list, tuple)):
            yield from (f"{name}.{i}" for i, y in enumerate(v) if y is w)


def _class_names(o: object) -> list[str]:
    return [c.__name__ for c in type(o).__mro__ if c.__module__.startswith(_PKG)]


def widget_ids(w: QWidget) -> Iterator[str]:
    """w의 자리 이름 후보(가까운 부모부터). 부모가 가진 도우미 객체(위젯이 아닌 앱 클래스)의 속성도 본다."""
    p = w.parentWidget()
    while p is not None:
        names = _class_names(p)
        if names:
            yield from (f"{c}.{h}" for h in _hits(p, w) for c in names)
            for v in list(vars(p).values()):
                if not isinstance(v, QWidget) and type(v).__module__.startswith(_PKG + "ui.") and hasattr(v, "__dict__"):
                    yield from (f"{c}.{h}" for h in _hits(v, w) for c in _class_names(v))
        if p.isWindow():
            break
        p = p.parentWidget()


def item_for(w: QWidget) -> hc.HelpItem | None:
    """이 위젯 자리에 적힌 설명(부모로 올라가지 않음)."""
    known = hc.items_by_id()
    return next((known[i] for i in widget_ids(w) if i in known), None)


def _layouts(lay: QLayout | None) -> Iterator[QLayout]:
    if lay is not None:
        yield lay
        for i in range(lay.count()):
            yield from _layouts(lay.itemAt(i).layout())


def _widgets(lay: QLayout) -> Iterator[QWidget]:
    for i in range(lay.count()):
        it = lay.itemAt(i)
        if it.widget() is not None:
            yield it.widget()
        elif it.layout() is not None:
            yield from _widgets(it.layout())


def field_of_label(label: QWidget) -> QWidget | None:
    """이름표 옆의 입력 칸: 폼 줄의 칸(칸이 여러 개인 줄은 첫 칸), 가로줄이면 바로 다음 입력 칸."""
    p = label.parentWidget()
    for lay in _layouts(p.layout() if p is not None else None):
        i = lay.indexOf(label)
        if i < 0:
            continue
        if isinstance(lay, QFormLayout):
            row, role = lay.getItemPosition(i)
            it = lay.itemAt(row, QFormLayout.FieldRole) if role == QFormLayout.LabelRole else None
            if it is None:
                return None
            return it.widget() or (next(_widgets(it.layout()), None) if it.layout() is not None else None)
        nxt = lay.itemAt(i + 1).widget() if i + 1 < lay.count() else None
        return nxt if isinstance(nxt, _FIELDS) else None
    return None


def find(window: QWidget, global_pos: QPoint) -> tuple[hc.HelpItem, QWidget, QRect] | None:
    """커서 자리의 (설명, 기준 위젯, 기준 위젯 안 영역). 영역을 벗어나면 말풍선이 닫힌다."""
    w = window.childAt(window.mapFromGlobal(global_pos))
    leaf = w
    while w is not None and not w.isWindow():
        hit = _at(w, w.mapFromGlobal(global_pos))
        if hit is not None:
            return hit if hit[0] is not None else None       # type: ignore[return-value]
        if w is leaf and isinstance(w, QLabel):
            f = field_of_label(w)
            it = item_for(f) if f is not None else None
            if it is not None:
                return it, w, w.rect()
        w = w.parentWidget()
    return None


def _named(subs: Mapping[str, hc.HelpItem], text: str) -> hc.HelpItem | None:
    """화면 글자로 찾은 머리글·탭 설명(제목은 화면에 보이는 그대로)."""
    name = hc.caption(text)
    return replace(subs[name], title=name) if name in subs else None


def _at(w: QWidget, pos: QPoint) -> tuple[hc.HelpItem | None, QWidget, QRect] | None:
    """w 자리의 설명. None = 없음(부모를 본다), (None, …) = 여기서 멈춤(표 칸 위에는 말풍선을 띄우지 않는다)."""
    if isinstance(w, QTabBar):
        i = w.tabAt(pos)
        it = item_for(w.parentWidget()) if i >= 0 and w.parentWidget() is not None else None
        sub = _named(it.tabs, w.tabText(i)) if it is not None else None
        return (sub, w, w.tabRect(i)) if sub is not None else None
    head = w if isinstance(w, QHeaderView) else w.parentWidget()
    if isinstance(head, QHeaderView) and head.orientation() == Qt.Horizontal:
        i = head.logicalIndexAt(pos)
        table = head.parentWidget()
        it = item_for(table) if i >= 0 and table is not None else None
        if it is None:
            return None
        sub = _named(it.cols, str(head.model().headerData(i, Qt.Horizontal) or ""))
        area = QRect(head.sectionViewportPosition(i), 0, head.sectionSize(i), head.height())
        return (sub or it, w, area)
    view = w if isinstance(w, QAbstractItemView) else w.parentWidget()
    if isinstance(view, QAbstractItemView) and w is view.viewport() and view.indexAt(pos).isValid():
        return None, w, w.rect()
    it = None if isinstance(w, QTabWidget) else item_for(w)     # 탭 묶음의 설명은 탭 글자에만(빈 자리에는 띄우지 않음)
    return (it, w, w.rect()) if it is not None else None


def tip_html(it: hc.HelpItem, w: QWidget) -> str:
    own = w.toolTip().strip()
    show_own = own and (not it.hide_own or not w.isEnabled())
    return hc.bubble_html(it.title, it.text, it.example, own if show_own else "")


class HelpTips(QObject):
    """창에 붙이는 말풍선 도우미(창의 자식). `attach`는 여러 번 불러도 된다."""

    def __init__(self, window: QWidget) -> None:
        super().__init__(window)
        self._window = window
        self.attach(window)
        app = QApplication.instance()
        if app is not None:
            app.focusChanged.connect(self._focus_changed)

    def attach(self, window: QWidget) -> None:
        """창 필터 + 설명이 있는 위젯의 필터(그 위젯에 나중에 자기 툴팁이 생겨도 설명이 먼저 보인다)."""
        window.installEventFilter(self)
        for w in window.findChildren(QWidget):
            if item_for(w) is not None:
                w.installEventFilter(self)

    def _focus_changed(self, _old: QWidget | None, now: QWidget | None) -> None:
        """이 창이 띄운 대화상자가 활성이 되면 거기에도 붙인다."""
        dlg = now.window() if now is not None and shiboken6.isValid(now) else None
        if dlg is None or dlg is self._window or dlg.property("helpTips"):
            return
        p = dlg.parentWidget()
        while p is not None and p.window() is not self._window:     # 대화상자가 띄운 대화상자까지
            p = p.window().parentWidget()
        if p is not None:
            dlg.setProperty("helpTips", True)
            self.attach(dlg)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802 (Qt 이름)
        if event.type() != QEvent.ToolTip or not isinstance(obj, QWidget):
            return False
        # 필터를 단 위젯이 아니라 커서 아래 위젯부터 찾는다: 이벤트는 부모로 올라오므로 이름표·표 머리글 위에서도
        # 바깥 표·탭 묶음의 필터가 불린다.
        pos = event.globalPos()                              # type: ignore[attr-defined]
        hit = find(obj.window(), pos)
        if hit is None:
            return False
        it, w, area = hit
        QToolTip.showText(pos, tip_html(it, w), w, area)
        return True


__all__ = ["HelpTips", "field_of_label", "find", "item_for", "tip_html", "widget_ids"]
