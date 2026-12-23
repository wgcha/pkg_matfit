"""시험 레시피 라이브러리 동작 하나(단계 25, 계약 docs/contracts/stage25-recipe-library.md §8): 방법·조합 패널(3점굽힘·소형충격·
다음 시험)이 섞어 쓰는 `RecipeLibraryActions`. 상태 줄(`TestPanelFrame.library_bar`)의 글·버튼 켜짐과 [불러오기]·[vN로
바꾸기]·[라이브러리에 등록]을 맡는다. 창은 `recipe_library_dialogs.py`, 글은 `ui/recipe_library_model.py`.

패널이 하는 일(클래스 선언에서 `RecipeLibraryActions`를 맨 앞에 두고)
  1. 화면을 만들 때 `init_library(종류, 서비스)`를 첫 `_read` 전에 한 번
  2. `_read`(디스크 → 캐시) 끝에서 `read_library()` — 상태(`status`)는 여기서만 계산한다(입력할 때마다 부르지 않는다)
  3. `refresh_steps` 끝에서 `sync_library_bar()` — 글·버튼만 다시 맞춘다(계산 없음)
  4. 필요하면 다시 정의: `library_dirty`(저장 안 된 시험 레시피 편집), `flush_library`(동작 전 저장), `library_rigs`(시험기
     콤보), `show_library_method`(불러온·바꾼 방법을 다시 읽어 보이기)
서비스가 없는 조립이면 상태 줄을 숨기고, 라이브러리를 읽을 수 없으면 사유를 보인다. 어느 쪽이든 패널은 그대로 쓴다.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtWidgets import QDialog, QWidget

from ap_pkg_matfit.ui import recipe_library_model as rm
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.pages.recipe_library_dialogs import RecipeLoadDialog, RecipeRegisterDialog, RecipeUpdateDialog

_log = logging.getLogger(__name__)


class RecipeLibraryActions:
    """방법·조합 패널(`TestPanelFrame`을 이어 받은 것)에 섞는 라이브러리 동작. 두 시험 같은 글·같은 순서."""
    library_subject = "PKG"                              # 적용 대상 이름(테이프는 "시편")

    def init_library(self, kind: str, service: Any) -> None:
        """`service` = `App.recipe_library`(없으면 None)."""
        self._library: Any = service
        self._library_kind = kind
        self._library_status: Any = None                 # 지금 방법의 LibraryStatus(`read_library`)
        self._library_error = ""
        self.run_library_dialog: Callable[[QDialog], Any] = lambda dlg: dlg.exec()
        bar = self.library_bar
        bar.setVisible(service is not None)
        bar.load_btn.setToolTip(rm.LOAD_TIP)
        bar.update_btn.setToolTip("이 시험 레시피의 값을 라이브러리의 새 버전 값으로 바꿉니다(바뀌는 값을 먼저 보여 줍니다).")
        bar.load_btn.clicked.connect(lambda: self.load_from_library())
        bar.update_btn.clicked.connect(lambda: self.update_from_library())
        bar.register_btn.clicked.connect(lambda: self.register_to_library())

    # ================================================================ 패널이 바꿀 수 있는 것
    def library_dirty(self) -> bool:
        """저장 안 된 시험 레시피 편집이 있다(하중 편집은 시험 레시피가 아니다)."""
        return bool(self.unsaved)

    def flush_library(self, why: str) -> bool:
        """동작 전에 화면 편집을 저장한다(못 하면 False, 사유는 메시지 줄)."""
        return bool(self.flush(why))

    def library_rigs(self) -> tuple[list[tuple[str, str]], str]:
        """불러오기 창의 시험기 콤보 [(ID, 글)]와 지금 고른 시험기 ID(시험기를 쓰지 않는 시험은 빈 목록)."""
        return [], ""

    def show_library_method(self, method_id: str) -> None:
        """불러온·바꾼 방법을 고르고 디스크에서 다시 읽어 보인다."""
        self._method_id = method_id
        self._read()
        self._show()

    # ================================================================ 상태 줄
    def read_library(self) -> None:
        """지금 방법의 라이브러리 상태를 다시 계산한다(`_read`에서만)."""
        self._library_status, self._library_error = None, ""
        if self._library is None or not self.method_id:
            return
        try:
            self._library_status = self._library.status(self._library_kind, self.method_id)
        except Exception as e:  # noqa: BLE001 - 라이브러리가 깨져도 패널은 그대로 연다(사유만 보인다)
            _log.exception("시험 레시피 라이브러리 상태를 읽을 수 없음")
            self._library_error = rm.error_text(e)

    def sync_library_bar(self) -> None:
        """상태 줄 글과 세 버튼(작업 중에는 모두 끔)을 지금 상태로."""
        if self._library is None:
            return
        bar, status = self.library_bar, self._library_status
        has, busy = self.method_id is not None, bool(self.task_busy())
        text = rm.bar_text(status, has, self._library_kind, self._library_error)
        bar.show_text(text.plain, text.rich, text.tone, text.tip)
        bar.update_btn.setVisible(text.newer_rev is not None)
        if text.newer_rev is not None:
            bar.update_btn.setText(f"v{text.newer_rev}로 바꾸기")
        bar.update_btn.setEnabled(not busy)
        bar.load_btn.setEnabled(not busy)
        on, tip = rm.register_state(status, has, self.library_dirty(), busy, self.library_subject)
        bar.register_btn.setEnabled(on)
        bar.register_btn.setToolTip(tip)
        self._sync_register_role(on and status is not None and status.state == "changed")

    def _sync_register_role(self, want: bool) -> None:
        """파란 버튼은 화면에 하나: 확정까지 끝났고(다른 파란 버튼 없음) 라이브러리와 다른 값이 있으면 [라이브러리에 등록]."""
        other = any(b.property("role") == "primary" for b in (self.generate_btn, self.confirm_btn))
        role = "primary" if want and not other else "secondary"
        if self.library_bar.register_btn.property("role") != role:
            theme.set_role(role, self.library_bar.register_btn)

    def task_locked(self) -> list[QWidget]:
        """배경 작업 중 끄는 것에 상태 줄 버튼을 더한다."""
        return [*super().task_locked(), *self.library_bar.buttons()]  # type: ignore[misc]

    def _library_ready(self, why: str) -> bool:
        """동작을 시작해도 되는가: 작업 중이 아니고 화면 편집을 저장했다(저장한 것이 있으면 상태도 다시 읽는다)."""
        if self._library is None or self.task_busy():
            return False
        dirty = bool(self.unsaved or self.library_dirty())
        if not self.flush_library(why):
            return False
        if dirty:
            self._read()
            self._show()
        return True

    # ================================================================ 불러오기
    def load_from_library(self) -> bool:
        """[불러오기]: 화면 편집을 저장하고 창에서 고른 레시피를 새 시험 레시피로 가져온다. 첫 레시피를 고르고 '케이스별 하중'
        탭을 연다."""
        rigs, rig = self.library_rigs()                  # 먼저 읽는다: 편집을 저장하면 시험기 선택이 지금 방법의 것으로 돌아간다
        if not self._library_ready("라이브러리에서 불러오기"):
            return False
        dlg = RecipeLoadDialog(self._library, self._library_kind, rigs, rig, self.library_subject, self)
        self.run_library_dialog(dlg)
        results = dlg.results
        dlg.deleteLater()
        first = next((r.method_id for r in results if not r.error), None)
        if first is None:
            return False
        self.show_library_method(first)
        self.show_tab("loads")
        self.say_done(*rm.load_summary(results))
        return True

    # ================================================================ 새 버전으로 바꾸기
    def update_from_library(self) -> bool:
        """[vN로 바꾸기]: 바뀌는 값과 다시 확정해야 하는 조합을 창에서 확인한 뒤 지금 방법의 값을 새 버전으로 바꾼다."""
        mid = self.method_id
        if not mid or not self._library_ready("새 버전으로 바꾸기"):
            return False
        dlg = RecipeUpdateDialog(self._library, self._library_kind, mid, None, self, subject=self.library_subject)
        self.run_library_dialog(dlg)
        done = dlg.updated
        dlg.deleteLater()
        if done is None:
            return False
        self.show_library_method(mid)
        self.say_done(f"{mid}: 라이브러리 {done.recipe_id} v{done.rev} 값으로 바꿨습니다. 확인하고 [시험 레시피 확정]을 누르세요.",
                      "success")
        return True

    # ================================================================ 등록
    def register_to_library(self) -> bool:
        """[라이브러리에 등록]: 확정한 지금 방법을 라이브러리에 갱신하거나 새 레시피로 등록한다."""
        mid = self.method_id
        if not mid or not self._library_ready("라이브러리에 등록"):
            return False
        on, why = rm.register_state(self._library_status, True, self.library_dirty(), False, self.library_subject)
        if not on:                                       # 방금 저장한 편집으로 확정이 풀렸다 등
            self.say(why, "warning")
            return False
        ref = self._library_status.ref
        dlg = RecipeRegisterDialog(self._library, self._library_kind, mid, ref.recipe_id if ref is not None else "",
                                   self, subject=self.library_subject)
        self.run_library_dialog(dlg)
        done, recipe, linked = dlg.registered, dlg.recipe_id, dlg.linked
        dlg.deleteLater()
        if done is None:
            return False
        self._read()                                     # 참조·상태만 바뀌었다(값은 그대로라 폼은 다시 채우지 않는다)
        self._after_save()
        self.say_done(f"라이브러리 {recipe} v{done.rev}에 연결했습니다(값이 같아 새 버전은 만들지 않음)." if linked else
                      f"라이브러리에 {recipe} v{done.rev}을(를) 등록했습니다. 다른 프로젝트에서 [불러오기]로 쓸 수 있습니다.", "success")
        return True


__all__ = ["RecipeLibraryActions"]
