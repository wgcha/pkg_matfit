"""2. 모델 하위 탭을 프로젝트에 든 시험에 맞춰 보인다(없는 시험 탭은 숨김) + 탭 줄 끝 [+ 시험] + 시험이 하나도 없을 때의 고르기 칸.

프로젝트는 시험 없이 시작한다: 안 쓰는 시험 탭은 숨기고, 필요한 시험을 [+ 시험]이나 고르기 칸(`chooser`)으로 더한다. 잘못 더한
시험은 같은 메뉴에서 뺀다(케이스도 계획 단계도 없는 시험만: `removable`). 더하고 뺄 때 하는 일은 페이지가 붙인다(`add`: 쓸 시편과
표준 시험 레시피를 함께 만든다, `remove`: 물어보고 시험 레시피와 함께 뺀다). 케이스는 만들지 않는다.
탭 인덱스는 그대로 두고 보이기만 바꾼다(다른 코드의 `*_tab_index`가 그대로 맞다).
메뉴 이름은 시험 종류 설명서(TestKind.model_tab_label), 예전 시험(legacy)만 쓰는 탭은 메뉴에 내지 않는다."""
from __future__ import annotations

from collections.abc import Callable, Mapping

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QMenu, QPushButton, QTabWidget, QToolButton

from ap_pkg_matfit.application.test_setup import removable_tests
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import theme

CHOOSE, CHOOSE_HINT = ("어떤 시험을 하나요?",
                       "누르면 쓸 시편과 표준 시험 레시피를 함께 만듭니다. 시험은 나중에 오른쪽 위 [+ 시험]에서 더하거나 뺄 수 있습니다.")


class TestTabs:
    __test__ = False                                    # pytest 수집 대상 아님

    def __init__(self, tabs: QTabWidget, service: object, index: Mapping[str, int]) -> None:
        self._tabs, self._svc, self._index = tabs, service, dict(index)
        self.button = QToolButton()
        self.button.setText("+ 시험")
        self.button.setToolTip("이 프로젝트에 시험을 추가합니다. 쓸 시편과 표준 시험 레시피가 없으면 함께 만듭니다. 케이스가 없는 시험은 "
                               "여기서 뺄 수 있습니다.")
        self.button.setPopupMode(QToolButton.InstantPopup)
        self.button.setAutoRaise(True)
        self.menu = QMenu(self.button)
        self.button.setMenu(self.menu)
        tabs.setCornerWidget(self.button, Qt.TopRightCorner)
        self.shown: tuple[str, ...] = tuple(self._index)
        self.add: Callable[[str], object] = service.enable_test       # type: ignore[attr-defined]
        self.remove: Callable[[str], object] = service.disable_test       # type: ignore[attr-defined]
        # 새로 켤 수 있는 탭(예전 시험만 쓰는 탭 제외)
        self._offer = {key: label for key, label in TEST_KINDS.model_tabs() if key in self._index}
        # 시험이 하나도 없는 프로젝트에만 보이는 고르기 칸(페이지가 시편 설계 탭 맨 위에 놓는다)
        self.chooser, lay = theme.card(CHOOSE, CHOOSE_HINT)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.choices: dict[str, QPushButton] = {}
        for key, label in self._offer.items():
            b = self.choices[key] = QPushButton(label)
            b.clicked.connect(lambda _c=False, k=key: self.enable(k))
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.chooser.setVisible(False)

    def sync(self) -> tuple[str, ...]:
        """프로젝트 시험에 맞춰 탭을 보이고/숨기고, [+ 시험] 메뉴에 없는 시험과 뺄 수 있는 시험을 둔다."""
        removable: tuple[str, ...] = ()
        try:
            shown = tuple(self._svc.project_tests())      # type: ignore[attr-defined]
            removable = removable_tests(self._svc)        # type: ignore[arg-type]
        except Exception:  # noqa: BLE001 — 읽기 실패면 전부 보인다
            shown = tuple(self._index)
        self.shown = shown
        cur = self._tabs.currentIndex()
        for key, i in self._index.items():
            self._tabs.setTabVisible(i, key in shown)
        if not self._tabs.isTabVisible(cur):
            self._tabs.setCurrentIndex(0)
        self.chooser.setVisible(not shown)
        self.menu.clear()
        for key, label in self._offer.items():
            if key not in shown:
                self.menu.addAction(label).triggered.connect(lambda _c=False, k=key: self.enable(k))
        gone = [key for key in self._index if key in removable]
        if gone and self.menu.actions():
            self.menu.addSeparator()
        labels = dict(TEST_KINDS.model_tabs(include_legacy=True))
        for key in gone:
            self.menu.addAction(f"{labels.get(key, key)} 빼기").triggered.connect(lambda _c=False, k=key: self.disable(k))
        self.button.setVisible(bool(self.menu.actions()))
        return shown

    def enable(self, key: str) -> None:
        """[+ 시험] → 시험 켜기(매니페스트 `enabled_tests`) → 탭 표시·전환(켜지 못했으면 지금 탭 그대로)."""
        self.add(key)
        if key in self.sync():
            self._tabs.setCurrentIndex(self._index[key])

    def disable(self, key: str) -> None:
        """[+ 시험] › [○○ 빼기] → 시험 끄기 → 탭 숨김(보던 탭이면 시편 설계로)."""
        self.remove(key)
        self.sync()


__all__ = ["TestTabs"]
