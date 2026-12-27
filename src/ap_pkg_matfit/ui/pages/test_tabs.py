"""2. 모델 하위 탭을 프로젝트에 든 시험에 맞춰 보인다(없는 시험 탭은 숨김) + 탭 줄 끝 [+ 시험].

템플릿은 출발점일 뿐이다: 안 쓰는 시험 탭은 숨기고, 필요하면 [+ 시험]으로 켠다. 켤 때 하는 일은 페이지가 붙인다(`add`: 쓸 시편이
하나도 없으면 처음 시편을 함께 만든다). 케이스·레시피는 만들지 않는다.
탭 인덱스는 그대로 두고 보이기만 바꾼다(다른 코드의 `*_tab_index`가 그대로 맞다).
메뉴 이름은 시험 종류 설명서(TestKind.model_tab_label), 예전 시험(legacy)만 쓰는 탭은 메뉴에 내지 않는다."""
from __future__ import annotations

from collections.abc import Callable, Mapping

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMenu, QTabWidget, QToolButton

from ap_pkg_matfit.domain.test_kinds import TEST_KINDS


class TestTabs:
    __test__ = False                                    # pytest 수집 대상 아님

    def __init__(self, tabs: QTabWidget, service: object, index: Mapping[str, int]) -> None:
        self._tabs, self._svc, self._index = tabs, service, dict(index)
        self.button = QToolButton()
        self.button.setText("+ 시험")
        self.button.setToolTip("이 프로젝트에 시험을 추가합니다. 쓸 시편이 없으면 처음 치수로 함께 만듭니다.")
        self.button.setPopupMode(QToolButton.InstantPopup)
        self.button.setAutoRaise(True)
        self.menu = QMenu(self.button)
        self.button.setMenu(self.menu)
        tabs.setCornerWidget(self.button, Qt.TopRightCorner)
        self.shown: tuple[str, ...] = tuple(self._index)
        self.add: Callable[[str], object] = service.enable_test       # type: ignore[attr-defined]

    def sync(self) -> tuple[str, ...]:
        """프로젝트 시험에 맞춰 탭을 보이고/숨기고, [+ 시험] 메뉴에 없는 시험만 둔다."""
        try:
            shown = tuple(self._svc.project_tests())      # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 — 읽기 실패면 전부 보인다
            shown = tuple(self._index)
        self.shown = shown
        cur = self._tabs.currentIndex()
        for key, i in self._index.items():
            self._tabs.setTabVisible(i, key in shown)
        if not self._tabs.isTabVisible(cur):
            self._tabs.setCurrentIndex(0)
        self.menu.clear()
        labels = dict(TEST_KINDS.model_tabs(include_legacy=True))
        offer = dict(TEST_KINDS.model_tabs())              # 새로 켤 수 있는 탭(예전 시험만 쓰는 탭 제외)
        for key in self._index:
            if key not in shown and key in offer:
                act = self.menu.addAction(labels.get(key, key))
                act.triggered.connect(lambda _c=False, k=key: self.enable(k))
        self.button.setVisible(bool(self.menu.actions()))
        return shown

    def enable(self, key: str) -> None:
        """[+ 시험] → 시험 켜기(매니페스트 `enabled_tests`) → 탭 표시·전환(켜지 못했으면 지금 탭 그대로)."""
        self.add(key)
        if key in self.sync():
            self._tabs.setCurrentIndex(self._index[key])
