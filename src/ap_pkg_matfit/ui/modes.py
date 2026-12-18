"""4·5·6번 하위 탭 [최적화 | 가상검증](단계 19 B §1.2). 세 페이지가 같은 모드 탭을 두고 메인 창(`MainWindow.mode`)이
연동한다: 한 곳에서 바꾸면 셋이 같이 바뀐다. 1·2·3번은 두 모드가 같이 쓰는 자산이라 모드 탭이 없다."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QSizePolicy, QTabWidget, QWidget

MODES = ("optimize", "verify")
MODE_TITLES = {"optimize": "최적화", "verify": "가상검증"}
LINK_TIP = "4·5·6번 하위 탭은 연동됩니다 — 한 곳에서 바꾸면 셋이 같이 바뀝니다."


class ModeTabs(QTabWidget):
    """하위 탭 0 = 최적화, 1 = 가상검증. `mode_changed`는 사용자가 탭을 바꿨을 때만 낸다(`set_mode`는 조용히).

    안 보이는 하위 탭은 크기 정책을 Ignored로 둬 그 최소 크기가 보이는 탭 높이·폭을 늘리지 않게 한다(1280×720에서
    가상검증 탭이 최적화 탭의 최소 높이 때문에 페이지 스크롤되지 않게).
    """

    mode_changed = Signal(str)

    def __init__(self, optimize: QWidget, verify: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("modeTabs")
        self.addTab(optimize, MODE_TITLES["optimize"])
        self.addTab(verify, MODE_TITLES["verify"])
        self.tabBar().setToolTip(LINK_TIP)
        self._policies = [QSizePolicy(w.sizePolicy()) for w in (optimize, verify)]   # 보이는 탭은 원래 정책으로
        self.currentChanged.connect(self._changed)
        self._fit_current()

    def _fit_current(self) -> None:
        cur = self.currentIndex()
        for i, pol in enumerate(self._policies):
            self.widget(i).setSizePolicy(pol if i == cur else QSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored))
        self.updateGeometry()

    def _changed(self, index: int) -> None:
        self._fit_current()
        if 0 <= index < len(MODES):
            self.mode_changed.emit(MODES[index])

    def mode(self) -> str:
        return MODES[max(0, self.currentIndex())]

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"알 수 없는 모드: {mode!r}")
        self.blockSignals(True)
        try:
            self.setCurrentIndex(MODES.index(mode))
        finally:
            self.blockSignals(False)
        self._fit_current()


__all__ = ["MODES", "MODE_TITLES", "LINK_TIP", "ModeTabs"]
