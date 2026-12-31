"""시편 설계 탭의 라이브러리 동작(단계 39, 계약 docs/contracts/stage39-specimen-library.md §7): `ModelPage`가 섞어 쓰는
`SpecimenLibraryActions`. 상태 줄(`library_bar`)의 글·버튼 켜짐과 [불러오기]·[vN로 바꾸기]·[라이브러리에 등록]을 맡는다. 시험 탭의 시험
레시피 라이브러리와 같은 모양·이름·순서다. 창은 `specimen_library_dialogs.py`, 글은 `ui/specimen_library_model.py`.

페이지가 하는 일
  1. `init_library(서비스)`를 화면을 만들 때 한 번
  2. 시편 설계 탭을 다시 채우거나 다른 PKG·시편을 열 때 `read_library()` — 상태는 여기서만 계산한다
  3. `refresh_steps`에서 `sync_library_bar()` — 글·버튼만 다시 맞춘다(계산 없음)
서비스가 없는 조립이면 상태 줄을 숨기고, 라이브러리를 읽을 수 없으면 사유를 보인다. 어느 쪽이든 페이지는 그대로 쓴다.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtWidgets import QDialog

from ap_pkg_matfit.ui import recipe_library_model as rm
from ap_pkg_matfit.ui import specimen_library_model as sm
from ap_pkg_matfit.ui.pages.material_table import COLUMNS
from ap_pkg_matfit.ui.pages.specimen_library_dialogs import SpecimenLoadDialog, SpecimenRegisterDialog, SpecimenUpdateDialog
from ap_pkg_matfit.ui.pages.test_panel import LibraryBar, say

_log = logging.getLogger(__name__)


class SpecimenLibraryBar(LibraryBar):
    """시편 라이브러리 상태 줄. 시험 레시피의 것과 모양은 같고 도움말 글만 따로다."""


class SpecimenLibraryActions:
    """시편 설계 탭(`ModelPage`)에 섞는 라이브러리 동작. PKG 쪽과 시편 쪽이 같은 상태 줄을 쓴다."""

    def init_library(self, service: Any) -> None:
        """`service` = `App.specimen_library`(없으면 None)."""
        self._library: Any = service
        self._library_status: Any = None                 # 연 PKG·시편의 SpecimenStatus(`read_library`, 저장본이 없으면 None)
        self._library_error = ""
        self.run_library_dialog: Callable[[QDialog], Any] = lambda dlg: dlg.exec()
        self.library_bar = bar = SpecimenLibraryBar()
        bar.setVisible(service is not None)
        bar.load_btn.setToolTip(sm.LOAD_TIP)
        bar.load_btn.clicked.connect(lambda: self.load_from_library())
        bar.update_btn.clicked.connect(lambda: self.update_from_library())
        bar.register_btn.clicked.connect(lambda: self.register_to_library())

    # ================================================================ 상태 줄
    def read_library(self) -> None:
        """연 PKG·시편의 라이브러리 상태를 다시 계산해 상태 줄에 보인다."""
        self._library_status, self._library_error = None, ""
        if self._library is None:
            return
        try:
            pid = self.library_id
            if pid and self._app.project_service.load().package(pid) is not None:
                self._library_status = self._library.status(pid)
        except Exception as e:  # noqa: BLE001 - 라이브러리가 깨져도 시편 설계 탭은 그대로 쓴다(사유만 보인다)
            _log.exception("시편 라이브러리 상태를 읽을 수 없음")
            self._library_error = rm.error_text(e)
        self.sync_library_bar()

    def sync_library_bar(self) -> None:
        """상태 줄 글과 세 버튼을 지금 상태로."""
        if self._library is None:
            return
        bar, status, what = self.library_bar, self._library_status, sm.noun(self._side)
        text = sm.bar_text(status, self._side, self._library_labels(), "" if self._no_project else self._library_error)
        bar.show_text(text.plain, text.rich, text.tone, text.tip)
        bar.update_btn.setVisible(text.newer_rev is not None)
        if text.newer_rev is not None:
            bar.update_btn.setText(f"v{text.newer_rev}로 바꾸기")
        bar.update_btn.setToolTip(sm.UPDATE_TIP.format(what))
        bar.load_btn.setEnabled(not self._no_project)
        bar.load_btn.setToolTip(self._no_project or sm.LOAD_TIP)
        on, tip = sm.register_state(status, self._side, self.unsaved_package(), self._no_project)
        bar.register_btn.setEnabled(on)
        bar.register_btn.setToolTip(tip)

    def _library_labels(self) -> dict[str, rm.ValueLabel]:
        """바뀐 값의 이름표. 재료 종류는 참고값표의 이름으로 보인다."""
        def family_name(family_id: str) -> str:
            kn = getattr(self._app, "knowledge", None)
            found = kn.family(family_id) if kn is not None else None
            return found.label_ko if found is not None else family_id
        return sm.value_labels(COLUMNS, family_name)

    def _settled(self) -> bool:
        """가져온 PKG의 미뤄 둔 자동 저장을 먼저 끝낸다(값이 잘못돼 못 하면 False, 사유는 그 화면의 메시지 줄)."""
        return self._side != "pkg" or bool(self.import_panel.flush())

    # ================================================================ 불러오기
    def load_from_library(self) -> bool:
        """[불러오기]: 창에서 고른 것을 새 PKG·시편으로 가져오고 하나를 연다. 고치던 편집은 그대로 두고, 그때는 열지 않는다."""
        if self._library is None or self._no_project or not self._settled():
            return False
        sides = [(key, self.side_buttons[key].text()) for key in self.side_buttons]
        dlg = SpecimenLoadDialog(self._library, self._library_labels(), sides, self._side, self)
        self.run_library_dialog(dlg)
        results = dlg.results
        dlg.deleteLater()
        if not any(not r.error for r in results):
            self.read_library()                          # 숨기기로 목록만 바뀌었을 수 있다
            return False
        self.show_loaded([r.package for r in results if not r.error], *sm.load_summary(results))
        return True

    # ================================================================ 새 버전으로 바꾸기
    def update_from_library(self) -> bool:
        """[vN로 바꾸기]: 바뀌는 값과 다시 확정해야 하는 조합을 창에서 확인한 뒤 연 PKG·시편을 새 버전으로 바꾼다."""
        status, pid = self._library_status, self.library_id
        if not self._settled() or status is None or status.ref is None or not self._leave(f"라이브러리 {status.ref.recipe_id} v{status.latest_rev}"):
            return False
        before = self._app.project_service.load().package(pid)
        dlg = SpecimenUpdateDialog(self._library, self._library_labels(), pid, None, sm.noun(self._side), self)
        self.run_library_dialog(dlg)
        done = dlg.updated
        dlg.deleteLater()
        if done is None:
            return False
        self.show_updated(pid, before, f"{pid}: 라이브러리 {done.recipe_id} v{done.rev} 값으로 바꿨습니다.")
        return True

    # ================================================================ 등록
    def register_to_library(self) -> bool:
        """[라이브러리에 등록]: 저장된 PKG·시편을 라이브러리에 갱신하거나 새 시편으로 등록한다."""
        if not self._settled():
            return False
        self.read_library()                              # 그새 다른 창에서 바뀌었을 수 있다
        on, why = sm.register_state(self._library_status, self._side, self.unsaved_package(), self._no_project)
        if self._library is None or not on:
            say(self.pkg_message, why, "warning")
            return False
        ref = self._library_status.ref
        dlg = SpecimenRegisterDialog(self._library, self._library_labels(), self.library_id, ref.recipe_id if ref is not None else "",
                                     sm.noun(self._side), self)
        self.run_library_dialog(dlg)
        done, name, linked = dlg.registered, dlg.recipe_id, dlg.linked
        dlg.deleteLater()
        self.read_library()
        if done is None:
            return False
        say(self.pkg_message, f"라이브러리 {name} v{done.rev}에 연결했습니다(값이 같아 새 버전은 만들지 않음)." if linked else
            f"라이브러리에 {name} v{done.rev}을(를) 등록했습니다. 다른 프로젝트에서 [불러오기]로 쓸 수 있습니다.", "success")
        return True


__all__ = ["SpecimenLibraryActions", "SpecimenLibraryBar"]
