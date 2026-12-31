"""PKG·시편의 [ID 변경]·[삭제] 창(단계 41, 계약 docs/contracts/stage41-specimen-manage.md §4). PKG와 테이프·압축 시편이 같이 쓴다.

창은 서비스(`App.specimens`)를 직접 부르고, 거절되면 그 까닭을 창 안에 보인다. 끝나면 `result_`(바꾼 결과)·`deleted`(지우기 전에 쓰던
것)에 결과가 있고, 취소면 None이다. 확인 메서드가 공개라 시험은 `exec` 없이 창을 만들어 다룬다."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, TypeVar

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QCheckBox, QGridLayout, QLabel, QLineEdit, QPushButton, QWidget

from ap_pkg_matfit.application.specimen_manage import RenameResult, SpecimenUsage, new_id_problem
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.combo_model import josa
from ap_pkg_matfit.ui.pages.library_dialogs import FitDialog, button_row, dialog_layout, tell, title_label, wrapped
from ap_pkg_matfit.ui.pages.model_editors import PKG_ID_TIP
from ap_pkg_matfit.ui.view_models import describe_error

SHOWN_CASES = 6                   # 창에 적는 케이스 수(나머지는 '외 N개'와 말풍선)
T = TypeVar("T")


def _some(names: Sequence[str]) -> str:
    return ", ".join(names[:SHOWN_CASES]) + (f" 외 {len(names) - SHOWN_CASES}개" if len(names) > SHOWN_CASES else "")


def _waiting(fn: Callable[[], T]) -> T:
    """파일을 여러 개 고치는 동안 대기 커서."""
    QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        return fn()
    finally:
        QApplication.restoreOverrideCursor()


class RenameDialog(FitDialog):
    """ID 변경: 새 ID를 넣는 동안 쓸 수 있는지와 함께 바뀌는 케이스 이름을 보인다. `taken` = 프로젝트의 모든 PKG·시편 ID."""

    def __init__(self, service: Any, usage: SpecimenUsage, taken: Sequence[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._svc, self._old, self._noun = service, usage.package_id, usage.noun
        self._taken = set(taken)
        self.result_: RenameResult | None = None
        self.setWindowTitle(f"{usage.noun} ID 변경")
        self.setMinimumWidth(520)
        self.id_edit = QLineEdit(usage.package_id)
        self.id_edit.setToolTip(PKG_ID_TIP)
        self.id_edit.selectAll()
        self.names = wrapped()
        self.message = wrapped()
        self.cancel_btn, self.ok_btn = QPushButton("취소"), QPushButton("ID 변경")
        theme.set_role("primary", self.ok_btn)
        self.ok_btn.setDefault(True)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.addWidget(QLabel("지금 ID"), 0, 0)
        grid.addWidget(QLabel(usage.package_id or "(ID 없음)"), 0, 1)
        grid.addWidget(QLabel("새 ID"), 1, 0)
        grid.addWidget(self.id_edit, 1, 1)
        lay = dialog_layout(self)
        lay.addWidget(title_label(f"{usage.noun} ID 변경"))
        lay.addLayout(grid)
        lay.addWidget(self.names)
        lay.addWidget(wrapped("치수와 재료 값, 시험 데이터, 시험 레시피 확정은 그대로 이어집니다. 해석 계획과 가상검증 설계안도 새 ID를 "
                              "따라갑니다. 이미 끝난 실행의 기록에는 옛 ID가 남습니다.", muted=True))
        lay.addWidget(self.message)
        lay.addStretch(1)
        lay.addLayout(button_row(self.cancel_btn, self.ok_btn))
        self.id_edit.textChanged.connect(lambda _t: self.refresh())
        self.cancel_btn.clicked.connect(self.reject)
        self.ok_btn.clicked.connect(lambda: self.submit())
        self.refresh()

    def new_id(self) -> str:
        return self.id_edit.text().strip()

    def refresh(self) -> None:
        new, names = self.new_id(), {}
        why = "" if new == self._old else new_id_problem(new, self._taken, self._noun)
        if not why and new != self._old:
            try:
                names = self._svc.case_names(self._old, new)
            except Exception as e:  # noqa: BLE001
                why = describe_error(e)
        pairs = [f"{a} → {b}" for a, b in names.items()]
        tell(self.names, f"케이스 이름도 함께 바뀝니다: {_some(pairs)}" if pairs else "")
        self.names.setToolTip("\n".join(pairs) if len(pairs) > SHOWN_CASES else "")
        tell(self.message, why, "danger")
        self.ok_btn.setEnabled(bool(new) and new != self._old and not why)
        self.fit_window()

    def submit(self) -> bool:
        """[ID 변경]. 거절되면 까닭을 보이고 창을 그대로 둔다."""
        if not self.ok_btn.isEnabled():
            return False
        try:
            self.result_ = _waiting(lambda: self._svc.change_id(self._old, self.new_id()))
        except Exception as e:  # noqa: BLE001 - 거절 이유를 그대로 보인다(파일은 바꾸기 전 그대로다)
            tell(self.message, describe_error(e), "danger")
            self.fit_window()
            return False
        self.accept()
        return True


class DeleteDialog(FitDialog):
    """삭제: 무엇이 함께 지워지고 무엇이 남는지 보인다. 케이스가 쓰는 PKG·시편이면 케이스도 지운다고 체크해야 [삭제]가 켜진다."""

    def __init__(self, service: Any, usage: SpecimenUsage, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._svc, self._usage = service, usage
        self.deleted: SpecimenUsage | None = None
        noun, pid = usage.noun, usage.package_id
        self.setWindowTitle(f"{noun} 삭제")
        self.setMinimumWidth(520)
        n, data = len(usage.cases), len(usage.data_cases)
        self.cases_check = QCheckBox(f"이 {josa(noun, '을/를')} 쓰는 케이스 {n}개도 함께 삭제"
                                     + (f"(시험 데이터가 붙은 케이스 {data}개)" if data else ""))
        self.cases_check.setVisible(bool(n))
        self.cases_note = wrapped(f"{_some(usage.cases)}. 케이스를 남기려면 먼저 그 시험 탭의 케이스별 하중 표에서 다른 "
                                  f"{josa(noun, '으로/로')} 바꾸세요." if n else "", muted=True)
        self.cases_note.setVisible(bool(n))
        self.cases_note.setToolTip("\n".join(usage.cases) if n > SHOWN_CASES else "")
        self.notes = wrapped("\n".join(self._note_lines()))
        self.notes.setVisible(bool(self.notes.text()))
        self.message = wrapped()
        self.message.setVisible(False)
        self.cancel_btn, self.ok_btn = QPushButton("취소"), QPushButton("삭제")
        theme.set_role("danger", self.ok_btn)
        self.cancel_btn.setDefault(True)
        lay = dialog_layout(self)
        lay.addWidget(title_label(f"{noun} {pid or '(ID 없음)'} 삭제"))
        lay.addWidget(wrapped(f"{josa(noun, '을/를')} 지우면 되돌릴 수 없습니다. 재료 값과 시험 데이터 파일, 지난 실행 결과는 남습니다."))
        lay.addWidget(self.cases_check)
        lay.addWidget(self.cases_note)
        lay.addWidget(self.notes)
        lay.addWidget(self.message)
        lay.addStretch(1)
        lay.addLayout(button_row(self.cancel_btn, self.ok_btn))
        self.cases_check.toggled.connect(lambda _on: self.refresh())
        self.cancel_btn.clicked.connect(self.reject)
        self.ok_btn.clicked.connect(lambda: self.submit())
        self.refresh()

    def _note_lines(self) -> list[str]:
        """케이스가 아닌 것에 생기는 일(없으면 빈 목록)."""
        u, out = self._usage, []
        if u.methods:
            out.append("시험 레시피의 대상에서 뺍니다: " + ", ".join(f"{tab} {mid}" for tab, mid in u.methods))
        if u.plans:
            out.append(f"이 {josa(u.noun, '을/를')} 대상으로 한 해석 계획: {', '.join(u.plans)}. 열면 남은 대상으로 바뀌니 확인하세요.")
        if u.variants:
            out.append(f"이 {josa(u.noun, '을/를')} 쓰는 가상검증 설계안: {', '.join(u.variants)}. 4번 탭의 가상검증에서 다른 "
                       f"{josa(u.noun, '으로/로')} 바꾸세요.")
        return out

    def refresh(self) -> None:
        self.ok_btn.setEnabled(not self._usage.cases or self.cases_check.isChecked())
        self.ok_btn.setToolTip("" if self.ok_btn.isEnabled() else "케이스도 함께 삭제한다고 체크하면 켜집니다.")

    def submit(self) -> bool:
        """[삭제]. 거절되면 까닭을 보이고 창을 그대로 둔다."""
        if not self.ok_btn.isEnabled():
            return False
        try:
            self.deleted = _waiting(lambda: self._svc.delete(self._usage.package_id, with_cases=self.cases_check.isChecked()))
        except Exception as e:  # noqa: BLE001 - 거절 이유를 그대로 보인다(파일은 지우기 전 그대로다)
            tell(self.message, describe_error(e), "danger")
            self.fit_window()
            return False
        self.accept()
        return True


__all__ = ["DeleteDialog", "RenameDialog"]
