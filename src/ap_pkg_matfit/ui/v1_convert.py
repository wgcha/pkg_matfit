"""v1 프로젝트 변환 창(단계 18 D3 §6.2): 계획 → 진행 → 결과(실패는 같은 창의 실패 쪽).

원본 폴더는 읽기만 한다. 작업(plan·convert)은 BackgroundTask(QThread)에서 돌고, 진행은 신호(queued)로 받으며, 취소는
`CancelFlag`다. 변환 객체(`bootstrap.V1Migration`)는 밖(ui/__main__)에서 받는다(이 모듈은 bootstrap을 import하지 않음).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QProgressBar, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.migrate_v1 import (CANCEL_MSG, MigrationPlan, MigrationProgress, MigrationResult,
                                                  plan_lines, progress_text, result_lines, source_blockers)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._tasks import BackgroundTask
from ap_pkg_matfit.ui.view_models import describe_error
from ap_pkg_matfit.ui.widgets import Collapsible

TITLE = "예전 버전 프로젝트 변환"
INTRO = ("이 프로젝트는 예전 버전 프로젝트입니다. 이 버전에서는 새 형식 사본으로 한 번 변환해야 열 수 있습니다.\n"
         "· 원본 폴더는 그대로 둡니다(읽기만 함). 변환한 복사본을 엽니다.\n"
         "· 시험 레시피는 PKG별 시험 모델로 바뀌고 모두 '다시 확정 필요'로 시작합니다. "
         "2. 모델의 각 시험 탭에서 [시험 레시피 확정]을 누르세요.\n"
         "· 예전 확정 모델·실행 결과는 기록으로 남아 보기만 됩니다.")
HARDLINK_TEXT = "실행 결과 파일은 복사하지 않고 같은 파일을 함께 씀(하드링크, 빠름·공간 절약)"
HARDLINK_TIP = "같은 디스크면 runs/ 결과 파일을 복사하지 않고 원본과 공유합니다. 프로그램은 공유 파일을 고치지 않습니다."
CANCEL_CONFIRM = "변환을 취소할까요? 만들던 복사본은 지웁니다."
LATE_CANCEL_NOTE = "취소하기 전에 변환이 끝나 복사본을 만들었습니다(지우지 않음). 필요 없으면 직접 지우세요."
_PAGE_PLAN, _PAGE_RUN, _PAGE_DONE, _PAGE_FAIL = range(4)
_PHASE_BASE = {"scan": 0, "copy": 0, "convert": 900, "verify": 940, "finish": 980}


class CancelFlag:
    """취소 플래그(작업 스레드가 읽고 화면 스레드가 세운다). UI 모듈은 threading을 import하지 않으므로(가드) Event와 같은
    꼴(`set`·`is_set`)의 단순 플래그다 — bool 대입·읽기는 원자적이다. 작업 스레드는 진행 콜백에서 마무리 단계에 들어선
    것을 바로 적는다(`reach`, 신호 지연 없이) — 그 뒤로는 취소를 받지 않는다(`final`)."""

    def __init__(self) -> None:
        self._on = False
        self._final = False

    def set(self) -> None:
        self._on = True

    def is_set(self) -> bool:
        return self._on

    def reach(self, phase: str) -> None:
        if phase == "finish":
            self._final = True

    def final(self) -> bool:
        """변환이 마지막 취소 확인을 지나 마무리(rename)에 들어섰는가."""
        return self._final


class _Bridge(QObject):
    """작업 스레드의 진행 콜백 → 화면 스레드(queued 연결)."""
    progressed = Signal(object)


def _bar_value(p: MigrationProgress) -> int:
    if p.phase == "copy":
        if p.bytes_total:
            return int(900 * p.bytes_done / p.bytes_total)
        return int(900 * p.done / p.total) if p.total else 0
    return _PHASE_BASE.get(p.phase, 0) + (20 if p.total and p.done >= p.total else 0)


class V1ConvertDialog(QDialog):
    """v1 → v2 복사본 변환. [복사본 열기]로 닫으면 `accepted`이고 `dest_path`가 복사본 폴더다."""

    def __init__(self, src: str | Path, migration: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        self.setModal(True)
        self.resize(860, 600)
        self.setMaximumSize(1200, 680)
        self._src = str(Path(src))
        self._mig = migration
        self.plan: MigrationPlan | None = None
        self.outcome: MigrationResult | None = None
        self.dest_path: str | None = None
        self.error: BaseException | None = None
        self._task: BackgroundTask | None = None
        self._cancel = CancelFlag()
        self._close_after = False
        self._late_cancel = False       # 취소 [예]가 되돌릴 수 없는 곳(마무리) 뒤에 왔다 → 결과 쪽에 알린다
        self._phase = ""
        self._bridge = _Bridge(self)
        self._bridge.progressed.connect(self._on_progress)
        self.confirm_cancel: Callable[[], bool] = lambda: QMessageBox.question(
            self, TITLE, CANCEL_CONFIRM, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes
        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_plan_page())
        self.pages.addWidget(self._build_run_page())
        self.pages.addWidget(self._build_done_page())
        self.pages.addWidget(self._build_fail_page())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.addWidget(self.pages)
        self.start_plan()

    # ================================================================ 1쪽(계획)
    def _build_plan_page(self) -> QWidget:
        page = QWidget()
        intro = QLabel(INTRO)
        intro.setWordWrap(True)
        self.plan_status = QLabel("원본 검사 중…")
        theme.muted(self.plan_status)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.dest_edit = QLineEdit()
        self.dest_edit.setPlaceholderText("복사본 폴더")
        self.browse_btn = QPushButton("찾아보기…")
        self.browse_btn.setAutoDefault(False)
        self.dest_msg = QLabel("")
        self.dest_msg.setWordWrap(True)
        theme.set_tone(self.dest_msg, "danger")
        self.dest_msg.hide()
        self.suggest_btn = QPushButton("제안 쓰기")
        self.suggest_btn.setAutoDefault(False)
        self.suggest_btn.hide()
        self.hardlink_check = QCheckBox(HARDLINK_TEXT)
        self.hardlink_check.setChecked(True)
        self.hardlink_check.setToolTip(HARDLINK_TIP)
        self.warn_text = QLabel("")
        self.warn_text.setWordWrap(True)
        theme.muted(self.warn_text)
        self.warn_box = Collapsible("경고 0개", self.warn_text)
        self.warn_box.hide()
        self.blockers = QLabel("")
        self.blockers.setWordWrap(True)
        theme.set_tone(self.blockers, "danger")
        self.blockers.hide()
        self.convert_btn = QPushButton("복사본으로 변환")
        self.convert_btn.setEnabled(False)
        theme.set_role("primary", self.convert_btn)
        self.plan_cancel_btn = QPushButton("취소")
        self.plan_cancel_btn.setAutoDefault(False)
        dest_row = QHBoxLayout()
        dest_row.addWidget(QLabel("복사본 위치"))
        dest_row.addWidget(self.dest_edit, 1)
        dest_row.addWidget(self.browse_btn)
        msg_row = QHBoxLayout()
        msg_row.addWidget(self.dest_msg, 1)
        msg_row.addWidget(self.suggest_btn)
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(8)
        card, cl = theme.card("변환 계획")
        cl.addWidget(self.plan_status)
        cl.addWidget(self.summary)
        bl.addWidget(intro)
        bl.addWidget(card)
        bl.addLayout(dest_row)
        bl.addLayout(msg_row)
        bl.addWidget(self.hardlink_check)
        bl.addWidget(self.blockers)
        bl.addWidget(self.warn_box)
        bl.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(body)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.convert_btn)
        buttons.addWidget(self.plan_cancel_btn)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(scroll, 1)
        lay.addLayout(buttons)
        self.dest_edit.textChanged.connect(lambda _t: self._recheck())
        self.hardlink_check.toggled.connect(lambda _on: self._recheck())
        self.browse_btn.clicked.connect(self._browse)
        self.suggest_btn.clicked.connect(self._use_suggestion)
        self.convert_btn.clicked.connect(self.start_convert)
        self.plan_cancel_btn.clicked.connect(self.reject)
        return page

    def start_plan(self) -> None:
        """1쪽을 열고 원본을 검사한다(쓰기 없음)."""
        self.plan = None
        self.error = None
        self._show_page(_PAGE_PLAN)
        self.plan_status.setText("원본 검사 중…")
        self.plan_status.show()
        self.summary.setText("")
        self.convert_btn.setEnabled(False)
        self.dest_edit.setEnabled(False)
        src = self._src
        self._run(lambda: self._mig.plan(src), self._plan_ready, self._failed)

    def _plan_ready(self, plan: MigrationPlan) -> None:
        self.plan = plan
        self.plan_status.hide()
        self.dest_edit.setEnabled(True)
        self.dest_edit.blockSignals(True)
        self.dest_edit.setText(plan.suggestion if plan.dest_exists and plan.suggestion else plan.dest)
        self.dest_edit.blockSignals(False)
        w = plan.warnings
        self.warn_text.setText("\n".join(f"· {x}" for x in w))
        self.warn_box.toggle_btn.setChecked(False)
        self.warn_box.set_title(f"경고 {len(w)}개")
        self.warn_box.setVisible(bool(w))
        self._recheck()
        self.convert_btn.setFocus()

    def dest(self) -> str:
        return self.dest_edit.text().strip()

    def _recheck(self) -> None:
        """복사본 위치·하드링크를 고칠 때마다: 이름·위치·존재·공간을 다시 본다."""
        plan = self.plan
        if plan is None:
            return
        dest = self.dest()
        problems: list[str] = list(source_blockers(plan))
        dc = None
        self.suggest_btn.hide()
        self.dest_msg.setText("")
        self.dest_msg.hide()
        if not dest or not os.path.isabs(dest):
            problems.append("복사본 위치는 전체 경로로 적으세요")
        else:
            try:
                dc = self._mig.check_dest(plan, dest, hardlink=self.hardlink_check.isChecked())
            except Exception as e:  # noqa: BLE001 - 칸 아래 빨간 글로
                problems.append(str(getattr(e, "message", e)))
            else:
                problems += dc.problems
                if dc.exists:
                    self.dest_msg.setText(f"이미 있는 폴더 — {dc.suggestion}")
                    self.dest_msg.show()
                    self.suggest_btn.show()
        same = dc.same_volume if dc is not None else plan.same_volume
        self.hardlink_check.blockSignals(True)
        if not same:
            self.hardlink_check.setChecked(False)
        elif not self.hardlink_check.isEnabled():
            self.hardlink_check.setChecked(True)
        self.hardlink_check.setEnabled(same)
        self.hardlink_check.blockSignals(False)
        self.summary.setText("\n".join(plan_lines(plan, self.hardlink_check.isChecked(), dc)))
        self.blockers.setText("\n".join(f"· {b}" for b in problems))
        self.blockers.setVisible(bool(problems))
        self.convert_btn.setEnabled(not problems and dc is not None and not dc.exists)

    def _use_suggestion(self) -> None:
        text = self.dest_msg.text()
        if " — " in text:
            self.dest_edit.setText(text.split(" — ", 1)[1])
            self.convert_btn.setFocus()

    def _browse(self) -> None:
        start = os.path.dirname(self.dest()) or os.path.dirname(self._src)
        chosen = QFileDialog.getExistingDirectory(self, "복사본을 둘 폴더", start)
        if chosen:
            name = os.path.basename(self.dest()) or f"{os.path.basename(self._src)}_v2"
            self.dest_edit.setText(os.path.join(chosen, name))

    # ================================================================ 2쪽(진행)
    def _build_run_page(self) -> QWidget:
        page = QWidget()
        self.phase_label = QLabel("")
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.run_cancel_btn = QPushButton("취소")
        self.run_cancel_btn.setAutoDefault(False)   # 진행 중 Return으로 취소하지 않는다(확인 창은 [취소]·Esc·X로만)
        card, cl = theme.card("변환 중", f"원본(읽기만): {self._src}")
        cl.addWidget(self.phase_label)
        cl.addWidget(self.bar)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.run_cancel_btn)
        cl.addLayout(row)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(card)
        lay.addStretch(1)
        self.run_cancel_btn.clicked.connect(self.request_cancel)
        return page

    def start_convert(self) -> None:
        plan = self.plan
        if plan is None or not self.convert_btn.isEnabled():
            return
        dest, hardlink = self.dest(), self.hardlink_check.isChecked()
        self._cancel = CancelFlag()
        self._close_after = False
        self._late_cancel = False
        self._phase = ""
        self._show_page(_PAGE_RUN)
        self.phase_label.setText("원본 검사")
        self.bar.setValue(0)
        self.run_cancel_btn.setEnabled(True)
        self.run_cancel_btn.setFocus()
        mig, src, cancel, emit = self._mig, self._src, self._cancel, self._bridge.progressed.emit

        def progress(p: MigrationProgress) -> None:     # 작업 스레드
            cancel.reach(p.phase)
            emit(p)
        self._run(lambda: mig.convert(src, dest, hardlink=hardlink, progress=progress, cancel=cancel.is_set),
                  self._converted, self._failed)

    def _on_progress(self, p: MigrationProgress) -> None:
        self._phase = p.phase
        self.phase_label.setText(progress_text(p))
        self.bar.setValue(_bar_value(p))
        if p.phase == "finish":
            self.run_cancel_btn.setEnabled(False)   # 마무리(rename) 중에는 취소하지 않는다

    def running(self) -> bool:
        return self._task is not None and self._task.isRunning()

    def converting(self) -> bool:
        return self.running() and self.pages.currentIndex() == _PAGE_RUN

    def _past_cancel(self) -> bool:
        """변환이 되돌릴 수 없는 곳(마무리)을 지났거나 이미 끝났는가 — 그러면 취소를 받지 않는다."""
        return not self.converting() or self._phase == "finish" or self._cancel.final()

    def request_cancel(self) -> bool:
        """[취소]·닫기(X)·Esc: 확인을 받고 취소 플래그를 세운다. 마무리 단계면 받지 않는다. 확인 창이 떠 있는 동안
        변환이 마무리에 들어섰거나 끝났으면 '예'여도 취소하지 않는다(결과 쪽을 보인다)."""
        if not self.converting():
            return True
        if self._past_cancel() or self._cancel.is_set():
            return False
        if not self.confirm_cancel():
            return False
        if self._past_cancel():             # 확인 창이 떠 있는 동안 마무리에 들어섰거나 끝났다(되돌릴 수 없음)
            self._late_cancel = True
            if self.pages.currentIndex() == _PAGE_DONE:
                self._show_late_note()
            return False
        self._cancel.set()
        self.run_cancel_btn.setEnabled(False)
        self.phase_label.setText("취소하는 중… 만들던 복사본을 지웁니다")
        return False

    # ================================================================ 3쪽(결과)
    def _build_done_page(self) -> QWidget:
        page = QWidget()
        self.done_title = QLabel("")
        self.done_title.setObjectName("cardTitle")
        self.done_title.setWordWrap(True)
        self.done_text = QLabel("")
        self.done_text.setWordWrap(True)
        self.done_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.warn_done = QLabel("")
        self.warn_done.setWordWrap(True)
        theme.muted(self.warn_done)
        self.open_btn = QPushButton("복사본 열기")
        theme.set_role("primary", self.open_btn)
        self.done_close_btn = QPushButton("닫기")
        self.done_close_btn.setAutoDefault(False)
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        card, cl = theme.card()
        cl.addWidget(self.done_title)
        cl.addWidget(self.done_text)
        bl.addWidget(card)
        bl.addWidget(self.warn_done)
        bl.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(body)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.open_btn)
        row.addWidget(self.done_close_btn)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(scroll, 1)
        lay.addLayout(row)
        self.open_btn.clicked.connect(self._open_copy)
        self.done_close_btn.clicked.connect(self.reject)
        return page

    def _converted(self, result: MigrationResult) -> None:
        self.outcome = result
        methods = self.plan.methods if self.plan is not None else ()
        lines = result_lines(result, methods)
        self._close_after = False           # 취소가 마지막 확인 뒤에 왔어도 복사본이 생겼으니 닫지 않고 결과를 보인다
        self.done_title.setText(lines[0])
        self.done_text.setText("\n".join(lines[1:]))
        if self._cancel.is_set() or self._late_cancel:
            self._show_late_note()
        w = result.warnings
        self.warn_done.setText("\n".join([f"경고 {len(w)}개", *(f"· {x}" for x in w)]) if w else "")
        self.warn_done.setVisible(bool(w))
        self._show_page(_PAGE_DONE)
        self.open_btn.setFocus()

    def _show_late_note(self) -> None:
        text = self.done_text.text()
        if LATE_CANCEL_NOTE not in text:
            self.done_text.setText(f"{LATE_CANCEL_NOTE}\n{text}")

    def _open_copy(self) -> None:
        if self.outcome is not None:
            self.dest_path = self.outcome.dest
            self.accept()

    # ================================================================ 실패
    def _build_fail_page(self) -> QWidget:
        page = QWidget()
        self.fail_text = QLabel("")
        self.fail_text.setWordWrap(True)
        self.fail_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        theme.set_tone(self.fail_text, "danger")
        self.fail_note = QLabel("")
        self.fail_note.setWordWrap(True)
        self.fail_note.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.retry_btn = QPushButton("다시 시도")
        self.fail_close_btn = QPushButton("닫기")
        self.fail_close_btn.setAutoDefault(False)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.retry_btn)
        row.addWidget(self.fail_close_btn)
        lay = QVBoxLayout(page)
        lay.addWidget(self.fail_text)
        lay.addWidget(self.fail_note)
        lay.addStretch(1)
        lay.addLayout(row)
        self.retry_btn.clicked.connect(self.start_plan)
        self.fail_close_btn.clicked.connect(self.reject)
        return page

    def _failed(self, exc: BaseException) -> None:
        self.error = exc
        self.fail_text.setText(describe_error(exc))
        notes = ["원본은 바뀌지 않았습니다."]
        tmp = dict(exc.detail).get("tmp") if isinstance(exc, MatfitError) else None
        if tmp:
            notes.append(f"남은 임시 폴더: {tmp} — 직접 지우세요")
        self.fail_note.setText("\n".join(notes))
        self._show_page(_PAGE_FAIL)
        self.retry_btn.setFocus()
        if self._close_after:
            self.reject()

    def cancelled(self) -> bool:
        return isinstance(self.error, MatfitError) and self.error.code is ErrorCode.CANCELLED \
            and self.error.message.startswith(CANCEL_MSG)

    # ================================================================ 공통
    def _show_page(self, index: int) -> None:
        """쪽을 바꾸고 그 쪽의 기본 버튼(Return)을 정한다: 계획 = [복사본으로 변환], 결과 = [복사본 열기], 실패 =
        [다시 시도], 진행 = 없음(한 창에 기본 버튼은 하나)."""
        default = {_PAGE_PLAN: self.convert_btn, _PAGE_DONE: self.open_btn, _PAGE_FAIL: self.retry_btn}.get(index)
        for b in (self.convert_btn, self.open_btn, self.retry_btn):
            b.setDefault(b is default)
        self.pages.setCurrentIndex(index)

    def _run(self, fn: Callable[[], object], ok: Callable[[Any], None], bad: Callable[[BaseException], None]) -> None:
        task = BackgroundTask(fn, self)
        task.succeeded.connect(ok)
        task.failed.connect(bad)
        self._task = task
        task.start()

    def wait(self, timeout_ms: int = 30000) -> None:
        if self._task is not None:
            self._task.wait(timeout_ms)

    def reject(self) -> None:  # noqa: D401 - Esc·[취소]·닫기(X)
        if self.converting():
            if self.request_cancel() is False and self._cancel.is_set():
                self._close_after = True
            return
        if self.running():
            self._task.wait(60000)   # 계획 검사(읽기만) 중이면 끝나기를 기다렸다 닫는다
        super().reject()

    def closeEvent(self, event: Any) -> None:  # noqa: N802 (Qt 이름)
        if self.converting():
            event.ignore()
            self.reject()
            return
        super().closeEvent(event)


__all__ = ["V1ConvertDialog", "TITLE", "CANCEL_CONFIRM", "HARDLINK_TEXT", "LATE_CANCEL_NOTE"]
