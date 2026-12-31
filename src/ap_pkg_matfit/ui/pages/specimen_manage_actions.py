"""시편 설계 탭(`ModelPage`)에 섞는 만들기·복사·ID 변경·삭제(단계 41, 계약 docs/contracts/stage41-specimen-manage.md §4).

PKG(적층·가져온 .k), 테이프 시편, 압축 시편이 같은 줄([고르기 ▾] [새 ID] [새로 만들기] [복사] [ID 변경] [삭제])과 같은 창을 쓴다. ID를 바꾸거나
지우기 전에는 저장 안 한 편집을 먼저 정리하고(시편 = 저장/버림/취소를 묻는다, 시험 탭 = 저장한다), 끝나면 프로젝트를 다시 읽어 남은 것을 연다.
바뀐 이름은 `names_changed`로 다른 단계의 화면에 알린다(3·4번 탭의 저장 안 한 값도 따라가게).
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from PySide6.QtCore import SignalInstance
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLineEdit, QPushButton

from ap_pkg_matfit.application.first_specimens import FIRST, NEW_PACKAGE, free_id
from ap_pkg_matfit.domain.geometry import is_imported, is_specimen
from ap_pkg_matfit.ui.pages.model_editors import PKG_ID_TIP, check_package_id
from ap_pkg_matfit.ui.pages.specimen_manage_dialogs import DeleteDialog, RenameDialog
from ap_pkg_matfit.ui.pages.test_panel import say
from ap_pkg_matfit.ui.view_models import describe_error

RENAME, DELETE = "ID 변경", "삭제"      # `_leave`에 넘기는 말: 다른 것을 여는 것이 아니라 지금 것의 ID를 바꾸거나 지운다
NO_ID = "(ID 없음)"              # 예전에 ID 없이 저장된 PKG를 부르는 말
NAME_IT = "이 PKG는 ID가 없습니다. '새 PKG ID' 칸에 ID를 넣고 [PKG 저장]을 누르세요."
NO_PACKAGE = "PKG가 없습니다. [새로 만들기]를 누르세요."
NEW_TIP = "두 층 PKG를 만들어 저장합니다. 새 PKG ID를 비우면 자동으로 정합니다."
COPY_TIP = "지금 PKG(저장본)를 새 ID로 복사해 저장합니다. 새 PKG ID를 비우면 자동으로 정합니다."
RENAME_TIP = "지금 {}의 ID를 바꿉니다. 치수, 재료, 시험 데이터, 확정한 시험 레시피는 그대로 이어집니다."
DELETE_TIP = "지금 {}을(를) 지웁니다. 어디에 쓰이는지 먼저 보여 줍니다."


class SpecimenManageActions:
    """`ModelPage`에 섞는다. 시편 편집기는 자기 [ID 변경]·[삭제]에서 이 메서드를 부른다(`editor.ask_rename`·`editor.ask_delete`)."""

    def init_manage(self) -> QHBoxLayout:
        """PKG 줄의 단추를 만든다. 반환 = [새 ID] [새로 만들기] [복사] [ID 변경] [삭제]."""
        self.run_manage_dialog: Callable[[QDialog], Any] = lambda dlg: dlg.exec()
        self.pkg_new_id = QLineEdit()
        self.pkg_new_id.setPlaceholderText("새 PKG ID")
        self.pkg_new_id.setToolTip(PKG_ID_TIP)
        self.pkg_new_id.setMinimumWidth(80)
        self.pkg_new_id.setMaximumWidth(140)
        self.pkg_new_btn, self.pkg_copy_btn, self.pkg_rename_btn, self.pkg_delete_btn = (
            QPushButton(t) for t in ("새로 만들기", "복사", "ID 변경", "삭제"))
        row = QHBoxLayout()
        row.setSpacing(6)
        for w in (self.pkg_new_id, *self.manage_buttons()):
            row.addWidget(w)
        self.pkg_new_btn.clicked.connect(lambda: self.new_package())
        self.pkg_copy_btn.clicked.connect(lambda: self.copy_package())
        self.pkg_rename_btn.clicked.connect(lambda: self.rename_open())
        self.pkg_delete_btn.clicked.connect(lambda: self.delete_open())
        return row

    def manage_buttons(self) -> tuple[QPushButton, ...]:
        return self.pkg_new_btn, self.pkg_copy_btn, self.pkg_rename_btn, self.pkg_delete_btn

    def sync_manage(self) -> None:
        """PKG 줄의 단추: 프로젝트가 있으면 만들 수 있고, 나머지는 PKG가 있을 때만."""
        for b, tip in zip(self.manage_buttons(), (NEW_TIP, COPY_TIP, RENAME_TIP.format("PKG"), DELETE_TIP.format("PKG"))):
            b.setToolTip(self._no_project or tip)
            b.setEnabled(not self._no_project and (b is self.pkg_new_btn or self._has["pkg"]))

    @property
    def manage_id(self) -> str | None:
        """[복사]·[ID 변경]·[삭제]가 다루는 것 = 화면에 보이는 PKG나 시편의 ID(ID 없이 저장된 옛 PKG는 "", 연 것이 없으면 None)."""
        ed = self._specimen_editor()
        return (ed.coupon_id or None) if ed is not None else self.library_id or self._pkg_id

    def _tell(self, text: str, tone: str) -> None:
        """단추 결과 한 줄: 시편은 편집기의 안내 줄, PKG는 카드의 메시지 줄."""
        ed = self._specimen_editor()
        if ed is not None:
            ed.tell(text, tone)
        else:
            say(self.pkg_message, text, tone)

    # ================================================================ 만들기·복사(PKG)
    def new_package(self) -> str | None:
        """[새로 만들기]: 처음 치수의 두 층 PKG를 만들어 저장하고 편집기에 연다. 저장 안 한 편집이 있으면 먼저 묻는다."""
        m = self._load_or_tell()
        new = self._free_pkg_id(m, FIRST["pkg"].base) if m is not None else None
        if new is None or not self._leave("새 PKG"):
            return None
        return self._add_package(new, lambda: self._app.project_service.update_package(replace(NEW_PACKAGE, package_id=new)), False,
                                 f"PKG {new}을(를) 만들었습니다. 치수와 재료 값을 확인하고 [PKG 저장]을 누르세요.")

    def copy_package(self) -> str | None:
        """[복사]: 지금 PKG(저장본)를 새 ID로 복사해 저장하고 그 PKG를 연다. 미저장 편집이 있으면 먼저 저장하라고 안내한다(복사는
        저장본 기준). 가져온 PKG는 원본 파일까지 복사한다."""
        m = self._load_or_tell()
        src = m.package(self.manage_id) if m is not None and self.manage_id is not None else None
        why = ("" if m is None else NO_PACKAGE if src is None else NAME_IT if not src.package_id else
               f"PKG {src.package_id} 편집을 먼저 [PKG 저장]하세요(복사는 저장본 기준)." if self.unsaved_package() else "")
        if why:
            say(self.pkg_message, why, "danger")
        if m is None or why or not self._settled():
            return None
        new = self._free_pkg_id(m, src.package_id)
        if new is None:
            return None
        return self._add_package(new, lambda: self._app.specimens.copy(src.package_id, new), is_imported(src),
                                 f"PKG 복사: {src.package_id} → {new}(저장됨).", " 시험 탭 '대상 PKG'에서 켜세요.")

    def _load_or_tell(self) -> Any:
        try:
            return self._app.project_service.load()
        except Exception as e:  # noqa: BLE001
            self._tell(describe_error(e), "danger")
            return None

    def _free_pkg_id(self, m: Any, base: str) -> str | None:
        """[새 PKG ID] 칸(비우면 base, 있으면 base_2 …). 쓸 수 없으면 이유를 보이고 None."""
        new = self.pkg_new_id.text().strip() or free_id(base, {p.package_id for p in m.packages})
        why = check_package_id(new, {p.package_id for p in m.packages if not is_specimen(p)})
        if why:
            say(self.pkg_message, why, "danger")
        return None if why else new

    def _add_package(self, new: str, save: Callable[[], Any], imported: bool, done: str, hint: str = "") -> str | None:
        """새 PKG를 저장하고 연다. `imported` = 가져온 PKG인가, `hint` = 대상으로 켠 시험 레시피가 없을 때의 안내."""
        try:
            save()
        except Exception as e:  # noqa: BLE001 - 거절 이유를 그대로 보인다
            say(self.pkg_message, describe_error(e), "danger")
            return None
        self.pkg_new_id.clear()
        note = self._aim_recipes(new)
        self._show_package(new, imported)
        say(self.pkg_message, done + (note or hint), "success")
        return new

    def _show_package(self, package_id: str, imported: bool) -> None:
        """저장된 PKG를 열고 프로젝트를 다시 읽는다(저장 안 한 편집이 없을 때 부른다)."""
        self._pkg_id = package_id
        if imported:
            self.import_panel.package_id = package_id
        self.kind_combo.setCurrentIndex(self.kind_combo.findData("imported" if imported else "layered"))
        self.reload_project()

    # ================================================================ ID 변경·삭제(모든 쪽)
    def rename_open(self) -> str | None:
        """[ID 변경]: 창에서 새 ID를 받아 바꾸고 그대로 연다. 케이스 이름·대상·계획도 따라간다. 반환 = 새 ID."""
        pid = self._ready_to_manage(RENAME)
        if pid is None:
            return None
        try:
            dlg = RenameDialog(self._app.specimens, self._app.specimens.usage(pid),
                               [p.package_id for p in self._app.project_service.load().packages], self)
        except Exception as e:  # noqa: BLE001
            self._tell(describe_error(e), "danger")
            return None
        self.run_manage_dialog(dlg)
        done = dlg.result_
        dlg.deleteLater()
        if done is None:
            return None
        ed = self._specimen_editor()
        if ed is not None:
            ed.renamed(pid, done.package_id)
        else:
            if self._pkg_id == pid:
                self._pkg_id = done.package_id
            if self.import_panel.package_id == pid:
                self.import_panel.package_id = done.package_id
        self._changed({pid: done.package_id}, dict(done.cases))
        text = f"{pid or NO_ID}의 ID를 {done.package_id}(으)로 바꿨습니다."
        if done.cases:
            text += f" 케이스 이름 {len(done.cases)}개도 함께 바꿨습니다."
        if done.unlinked:
            text += f" 확정한 시험 모델을 읽을 수 없어 다시 확정해야 하는 케이스: {', '.join(done.unlinked)}."
        self._tell(text, "warning" if done.unlinked else "success")
        return done.package_id

    def delete_open(self) -> bool:
        """[삭제]: 어디에 쓰이는지 보이는 창에서 확인하고 지운 뒤 남은 것을 연다."""
        pid = self._ready_to_manage(DELETE)
        if pid is None:
            return False
        try:
            usage = self._app.specimens.usage(pid)
        except Exception as e:  # noqa: BLE001
            self._tell(describe_error(e), "danger")
            return False
        dlg = DeleteDialog(self._app.specimens, usage, self)
        self.run_manage_dialog(dlg)
        done = dlg.deleted
        dlg.deleteLater()
        if done is None:
            return False
        self._changed({}, {})
        self._tell(f"{done.noun} {pid or NO_ID}을(를) 삭제했습니다." + (f" 케이스 {len(done.cases)}개도 함께 지웠습니다." if done.cases else ""),
                   "success")
        return True

    def _ready_to_manage(self, what: str) -> str | None:
        """ID 변경·삭제 전에 저장 안 한 것을 정리한다. 반환 = 다룰 ID(할 수 없거나 그만두면 None)."""
        pid = self.manage_id
        if pid is None or self._no_project or not self._settled():
            return None
        if any(getattr(p, "task_busy", lambda: False)() for p in self.test_panels.values()):
            self._tell("시험 탭에서 미리보기나 확정이 끝난 뒤에 다시 누르세요.", "warning")
            return None
        for key, p in self.test_panels.items():            # 고치던 하중·지그 값은 옛 이름의 케이스를 가리킨다: 먼저 저장한다
            flush = getattr(p, "flush", None) or getattr(p, "flush_jig_edits", None)
            if flush is not None and getattr(p, "unsaved", False) and not flush(what):
                self._tell(f"{self.sub_tabs.tabText(self.tab_index[key])} 탭의 편집을 저장하지 못했습니다. 그 탭에서 값을 고친 뒤 다시 누르세요.",
                           "danger")
                return None
        edited = self.unsaved_package()
        if not self._leave(what):
            return None
        if edited:
            self._reload_side()                            # 버렸으면 칸을 저장본으로
        return pid if self.manage_id == pid else None      # 버린 새 시편처럼 그사이 없어졌다

    def _changed(self, packages: dict[str, str], cases: dict[str, str]) -> None:
        """ID를 바꾸거나 지운 뒤: 프로젝트를 다시 읽고 남은 것을 연 다음 다른 화면에 알린다."""
        self._modes_before_card.clear()
        self.reload_project()
        if not self._specimen_side() and self._pkg_id is not None:
            self._open_saved("pkg", self._pkg_id)          # 만드는 방법(적층·가져오기)이 다른 PKG가 남았을 수 있다
        self.names_changed.emit(packages, cases)
        self.cases_changed.emit()

    names_changed: SignalInstance
    cases_changed: SignalInstance


__all__ = ["DELETE", "DELETE_TIP", "NAME_IT", "NO_ID", "NO_PACKAGE", "RENAME", "RENAME_TIP", "SpecimenManageActions"]
