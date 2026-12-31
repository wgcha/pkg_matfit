"""5. 실행·진행 상황 › 가상검증(단계 19 B §4.2, 목업 45g): 가상검증 실행 목록 + 설계안 × 케이스 진행 격자 + 칸 잡 로그
+ [취소]·[재개].

최적화와 같은 실행기(worker)라 창을 닫아도 계속 돌고, 다시 열면 이어서 보인다. 이벤트는 메인 창이 이 실행을 감시할
때만 온다(`MainWindow.set_mode`). 격자는 `VerifyService.grid`(끝난 실행은 result.json이 칸 상태의 단일 출처)를 그린다.
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QModelIndex, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSplitter,
                               QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from ap_pkg_matfit.application.events import MessageCode
from ap_pkg_matfit.domain.local_time import seoul_text
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui import verify_model as vm
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.view_models import describe_error, is_terminal, message_label, run_time_text, status_label

RUN_COLUMNS = ("실행", "상태", "진행", "설계안 × 케이스", "시작")
R_LABEL, R_STATUS, R_DONE, R_SHAPE, R_TIME = range(5)
CORNER = "설계안 \\ 케이스"
SUBTITLE = "이 탭에는 가상검증 실행만 보입니다. 최적화·미리보기 실행은 [최적화] 탭에 있습니다."
WORKER_NOTE = "최적화와 같은 백그라운드 실행기라 창을 닫아도 계속 돌고, 다시 열면 이어서 보입니다."
EMPTY_TEXT = "아직 가상검증 실행이 없습니다. '4. 해석 계획 › 가상검증'에서 [가상검증 실행]을 누르세요."
LOG_EMPTY = "칸을 고르면 그 칸의 해석 기록을 봅니다."
FOOT_NOTE = "끝나면 6. 결과·리포트 › 가상검증에서 곡선·표를 봅니다. 실패·취소 칸만 다시 돌리려면 [이어서 실행]."
RESUME_TIP = "실패·취소·미실행 칸만 다시 풉니다(끝난 칸은 그대로 씀)"
RESUMABLE = ("interrupted", "failed", "cancelled", "completed_with_warnings")
TONE_ROLE = Qt.UserRole + 7
KEY_ROLE = Qt.UserRole + 8
REFRESH_MS = 300
_TONE_FG = {"success": theme.SUCCESS, "danger": theme.DANGER, "info": theme.ACCENT, "warning": theme.WARNING,
            "neutral": theme.TEXT_MUTED}


_LINE_BREAKS = {0x2028: "\n", 0x2029: "\n"}


def split_lines(text: str) -> tuple[str, str]:
    """칸 글 → (첫 줄, 둘째 줄). `initStyleOption`은 항목 글의 줄바꿈을 U+2028(줄 구분자)로 바꿔 넘기므로 그것(과
    U+2029 문단 구분자)도 줄바꿈으로 본다 — 안 그러면 나누지 못해 두 줄이 모두 상태색·굵게 그려진다."""
    first, _nl, second = text.translate(_LINE_BREAKS).partition("\n")
    return first, second


class TwoLineDelegate(QStyledItemDelegate):
    """격자 칸: 첫 줄(상태)은 상태색·굵게, 둘째 줄은 회색. 칸 글은 "첫 줄\\n둘째 줄"."""

    def line_styles(self, option: QStyleOptionViewItem, index: QModelIndex) -> list[tuple[str, bool, str]]:
        """그릴 줄: (글, 굵게, 색). 첫 줄 = 상태(상태색·굵게), 둘째 줄(있으면) = 회색 보통 글."""
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        first, second = split_lines(opt.text)
        tone = index.data(TONE_ROLE) or "neutral"
        lines = [(first, True, _TONE_FG.get(str(tone), theme.TEXT))]
        if second:
            lines.append((second, False, theme.TEXT_MUTED))
        return lines

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget is not None else None
        if style is not None:
            style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
        lines = self.line_styles(option, index)
        r: QRect = option.rect.adjusted(10, 4, -6, -4)
        h = r.height() // len(lines)
        painter.save()
        f = painter.font()
        for i, (text, bold, color) in enumerate(lines):
            f.setBold(bold)
            painter.setFont(f)
            painter.setPen(QPen(QColor(color)))
            top = r.top() + i * h
            height = h if i < len(lines) - 1 else r.height() - i * h
            painter.drawText(QRect(r.left(), top, r.width(), height), Qt.AlignLeft | Qt.AlignVCenter, text)
        painter.restore()


def _ro(text: str, tip: str = "") -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
    if tip:
        it.setToolTip(tip)
    return it


class VerifyRunsPanel(QWidget):
    run_selected = Signal(str)          # 목록에서 실행을 골랐다(메인 창이 이벤트 감시를 이어받는다)

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self._svc = getattr(app, "verify", None)
        self.run_id: str | None = None
        self.status: str | None = None
        self._rows: list[Any] = []
        self._labels: dict[str, str] = {}
        self._grid: Any = None
        self._cell: tuple[str, str] | None = None
        self._loading = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(REFRESH_MS)
        self._timer.timeout.connect(self._timed_refresh)

        self.run_table = theme.Table(RUN_COLUMNS, EMPTY_TEXT, max_widths={R_STATUS: 118})   # 긴 상태는 줄임표·툴팁
        self.run_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.run_table.setMinimumHeight(160)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        left, ll = theme.card("가상검증 실행", SUBTITLE, spacing=8)
        ll.addWidget(self.run_table, 1)
        note = QLabel(WORKER_NOTE)
        note.setWordWrap(True)
        theme.muted(note)
        ll.addWidget(note)

        self.title_label = QLabel("실행을 고르세요")
        self.title_label.setObjectName("cardTitle")
        self.status_badge = QLabel("-")
        theme.set_badge(self.status_badge, "neutral")
        self.meta_label = QLabel("")
        self.meta_label.setWordWrap(True)
        theme.muted(self.meta_label)
        self.cancel_btn = QPushButton("취소")
        self.cancel_btn.setToolTip("실행을 취소합니다(끝난 칸 결과는 남습니다).")
        theme.set_role("danger", self.cancel_btn)
        self.resume_btn = QPushButton("이어서 실행")
        self.resume_btn.setToolTip(RESUME_TIP)
        for b in (self.cancel_btn, self.resume_btn):
            b.setEnabled(False)
        self.grid = theme.Table([CORNER], "실행을 고르면 설계안 × 케이스 진행 격자가 보입니다.")
        self.grid.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.grid.setSelectionMode(QAbstractItemView.SingleSelection)
        self.grid.setItemDelegate(TwoLineDelegate(self.grid))
        self.grid.setItemDelegateForColumn(0, theme.NumericDelegate(self.grid))     # 설계안 이름 칸(보통 글)
        self.grid.verticalHeader().setDefaultSectionSize(50)
        self.grid.setMinimumHeight(140)
        self.log_title = QLabel("해석 기록")
        self.log_title.setStyleSheet("font-weight:700;")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setObjectName("eventLog")
        self.log.setFont(theme.mono_font(9))
        self.log.setPlaceholderText(LOG_EMPTY)
        self.log.setMinimumHeight(120)
        right, rl = theme.card(spacing=8)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(self.title_label)
        head.addWidget(self.status_badge)
        head.addStretch(1)
        head.addWidget(self.cancel_btn)
        head.addWidget(self.resume_btn)
        rl.addLayout(head)
        rl.addWidget(self.meta_label)
        gt = QLabel("진행")
        gt.setStyleSheet("font-weight:700;")
        rl.addWidget(gt)
        rl.addWidget(self.grid, 2)
        rl.addWidget(self.log_title)
        rl.addWidget(self.log, 1)
        foot = QLabel(FOOT_NOTE)
        foot.setWordWrap(True)
        theme.muted(foot)
        rl.addWidget(foot)
        rl.addWidget(self.message)

        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([560, 720])        # 목록 5열(머리글 '설계안 × 케이스' 포함)이 1280 폭에서 가로 스크롤 없이 보이게
        left.setMinimumWidth(300)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 12, 0, 0)
        lay.addWidget(split, 1)

        self.run_table.itemSelectionChanged.connect(self._row_picked)
        self.grid.cellClicked.connect(self._cell_clicked)
        self.cancel_btn.clicked.connect(self.cancel)
        self.resume_btn.clicked.connect(self.resume)

    # ---------------------------------------------------------------- 실행 목록

    def showEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt 이름)
        super().showEvent(event)
        self.refresh_runs()

    def refresh_runs(self) -> None:
        """가상검증 실행 목록을 다시 읽는다(최신이 위, 선택 유지)."""
        if self._svc is None:
            return
        try:
            rows = list(self._svc.runs())
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return
        self._labels = vm.run_labels(rows)
        self._rows = list(reversed(rows))
        t = self.run_table
        t.blockSignals(True)
        try:
            t.setRowCount(len(self._rows))
            for r, row in enumerate(self._rows):
                label = self._labels.get(row.run_id, row.run_id)
                it = _ro(label, row.run_id)
                it.setData(Qt.UserRole, row.run_id)
                t.setItem(r, R_LABEL, it)
                st = _ro(status_label(row.status), status_label(row.status))
                st.setForeground(QColor(theme.BADGES[theme.status_kind(row.status)][1]))
                t.setItem(r, R_STATUS, st)
                t.setItem(r, R_DONE, _ro(f"{row.done}/{row.planned}"))
                t.setItem(r, R_SHAPE, _ro(vm.grid_shape_text(row.n_variants, row.n_cases, row.excluded)))
                t.setItem(r, R_TIME, _ro(run_time_text(row.created_utc, row.run_id),
                                         seoul_text(row.created_utc)))
        finally:
            t.blockSignals(False)
        self._select_row(self.run_id)

    def run_ids(self) -> list[str]:
        return [str(self.run_table.item(r, R_LABEL).data(Qt.UserRole)) for r in range(self.run_table.rowCount())]

    def label_of(self, run_id: str) -> str:
        return self._labels.get(run_id, run_id)

    def _select_row(self, run_id: str | None) -> None:
        t = self.run_table
        t.blockSignals(True)
        try:
            ids = self.run_ids()
            if run_id in ids:
                t.selectRow(ids.index(run_id))
            else:
                t.clearSelection()
        finally:
            t.blockSignals(False)

    def _row_picked(self) -> None:
        rows = self.run_table.selectionModel().selectedRows()
        if not rows:
            return
        rid = str(self.run_table.item(rows[0].row(), R_LABEL).data(Qt.UserRole))
        if rid != self.run_id:
            self.run_selected.emit(rid)

    def select_run(self, run_id: str) -> None:
        """목록에서 실행을 고른 것과 같다(시험·캡처용)."""
        if run_id not in self.run_ids():
            self.refresh_runs()
        ids = self.run_ids()
        if run_id in ids:
            self.run_table.selectRow(ids.index(run_id))

    def attach_run(self, run_id: str) -> None:
        """제출·목록 선택·재접속으로 정해진 실행을 연결한다: 목록을 다시 읽고 그 행을 고르고 격자를 그린다."""
        self.run_id = run_id
        self._cell = None
        self.refresh_runs()
        self._select_row(run_id)
        self._say("")
        try:
            s = self._app.run_service.status(run_id)
            self.status = str(s.status)
        except Exception:  # noqa: BLE001
            self.status = None
        self.refresh_grid()
        g = self._grid
        if g is not None:
            first = next((c for c in g.cells if c.state == "running"), None) or \
                next((c for c in g.cells if c.state == "failed"), None)
            if first is not None:
                self.select_cell(first.variant_id, first.case_id)
            else:
                self._show_log()

    # ---------------------------------------------------------------- 격자·로그

    def refresh_grid(self) -> None:
        """격자·머리(제목·상태·메타)·버튼을 다시 그린다(고른 칸과 로그 유지)."""
        self._timer.stop()
        rid = self.run_id
        if rid is None or self._svc is None:
            self._clear()
            return
        try:
            g = self._svc.grid(rid)
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return
        self._grid = g
        self.status = g.status
        self._draw_head(g)
        t = self.grid
        cases = list(g.cases)
        t.blockSignals(True)
        try:
            t.clear()
            t.setColumnCount(1 + len(cases))
            t.setHorizontalHeaderLabels([CORNER, *cases])
            t.setRowCount(len(g.variants))
            cells = {(c.variant_id, c.case_id): c for c in g.cells}
            for r, (vid, label) in enumerate(g.variants):
                name = _ro(label, vid)
                f = name.font()
                f.setBold(True)
                name.setFont(f)
                name.setData(TONE_ROLE, "neutral")
                t.setItem(r, 0, name)
                for k, cid in enumerate(cases):
                    c = cells.get((vid, cid))
                    if c is None:
                        continue
                    first, second = vm.cell_lines(c)
                    it = _ro(f"{first}\n{second}" if second else first)
                    it.setData(TONE_ROLE, vm.cell_tone(c.state))
                    it.setData(KEY_ROLE, (vid, cid))
                    tip = [x for x in (c.reason, c.job_id and f"해석 {c.job_id}") if x]
                    it.setToolTip("\n".join(tip) or first)
                    t.setItem(r, 1 + k, it)
        finally:
            t.blockSignals(False)
        if self._cell is not None:
            self._select_grid_cell(*self._cell)
        self._show_log()

    def _clear(self) -> None:
        self._grid = None
        self.title_label.setText("실행을 고르세요")
        self.status_badge.setText("-")
        theme.set_badge(self.status_badge, "neutral")
        self.meta_label.setText("")
        self.grid.clear()
        self.grid.setColumnCount(1)
        self.grid.setHorizontalHeaderLabels([CORNER])
        self.grid.setRowCount(0)
        self.log.setPlainText("")
        for b in (self.cancel_btn, self.resume_btn):
            b.setEnabled(False)

    def _draw_head(self, g: Any) -> None:
        rid = g.run_id
        self.title_label.setText(f"{self.label_of(rid)} · 가상검증")
        self.title_label.setToolTip(rid)
        self._set_status(g.status, g.done, g.planned)
        row = next((r for r in self._rows if r.run_id == rid), None)
        excluded = sum(1 for c in g.cells if c.state == "excluded")
        meta = f"설계안 {len(g.variants)} × 케이스 {len(g.cases)}" + (f" (제외 {excluded})" if excluded else "")
        pid = row.profile_id if row is not None else ""
        if pid:
            cat = getattr(self._app, "profile_catalog", None)
            try:
                p = cat.execution(pid) if cat is not None else None
            except Exception:  # noqa: BLE001
                p = None
            meta += f" · 솔버 실행 설정 {pid}" + (f" (ncpu {p.ncpu}) · 동시 {p.max_parallel_jobs}" if p is not None else "")
        self.meta_label.setText(meta)

    def _set_status(self, status: str, done: int | None = None, planned: int | None = None) -> None:
        self.status = status
        text = status_label(status)
        if done is not None and planned:
            text += f" {done}/{planned}"
        self.status_badge.setText(text)
        theme.set_badge(self.status_badge, theme.status_kind(status))
        self.cancel_btn.setEnabled(self.run_id is not None and not is_terminal(status))
        self.resume_btn.setEnabled(self.run_id is not None and status in RESUMABLE)

    def cell_text(self, variant_id: str, case_id: str) -> str:
        """칸 글(두 줄을 \\n으로, 시험·캡처용). 없으면 ""."""
        it = self._grid_item(variant_id, case_id)
        return it.text() if it is not None else ""

    def _grid_item(self, variant_id: str, case_id: str) -> QTableWidgetItem | None:
        t = self.grid
        for r in range(t.rowCount()):
            for c in range(1, t.columnCount()):
                it = t.item(r, c)
                if it is not None and tuple(it.data(KEY_ROLE) or ()) == (variant_id, case_id):
                    return it
        return None

    def _select_grid_cell(self, variant_id: str, case_id: str) -> bool:
        it = self._grid_item(variant_id, case_id)
        if it is None:
            return False
        self.grid.blockSignals(True)
        self.grid.setCurrentItem(it)
        self.grid.blockSignals(False)
        return True

    def select_cell(self, variant_id: str, case_id: str) -> bool:
        """칸을 고른다: 그 칸의 잡 로그를 보인다."""
        if not self._select_grid_cell(variant_id, case_id):
            return False
        self._cell = (variant_id, case_id)
        self._show_log()
        return True

    def _cell_clicked(self, row: int, col: int) -> None:
        it = self.grid.item(row, col)
        key = it.data(KEY_ROLE) if it is not None else None
        if key:
            self.select_cell(*tuple(key))

    def _show_log(self) -> None:
        if self.run_id is None or self._cell is None or self._svc is None or self._grid is None:
            self.log_title.setText("해석 기록")
            self.log.setPlainText("")
            return
        vid, cid = self._cell
        label = dict(self._grid.variants).get(vid, vid)
        self.log_title.setText(f"해석 기록 — {label} · {cid}")
        try:
            events = self._svc.cell_events(self.run_id, vid, cid)
        except Exception as e:  # noqa: BLE001
            self.log.setPlainText(describe_error(e))
            return
        lines = [vm.cell_log_line(ev, message_label(ev.message_code)) for ev in events]
        state = next((c for c in self._grid.cells if (c.variant_id, c.case_id) == (vid, cid)), None)
        if state is not None and state.state == "excluded":
            lines.append(f"제외: {state.reason}")
        self.log.setPlainText("\n".join(lines))

    def log_text(self) -> str:
        return self.log.toPlainText()

    # ---------------------------------------------------------------- 이벤트·상태

    def on_event(self, ev: Any) -> None:
        if ev.run_id != self.run_id:
            return
        if ev.message_code in (MessageCode.RUN_FINISHED, MessageCode.RUN_CANCELLED):
            self._timer.start(0)
        elif not self._timer.isActive():
            self._timer.start()

    def on_summary(self, s: Any) -> None:
        mine = s.run_id == self.run_id
        planned = self._grid.planned if mine and self._grid is not None else s.planned_count
        done = min(int(s.done_count), int(planned)) if planned else int(s.done_count)
        ids = self.run_ids()
        if s.run_id in ids:             # 목록 행의 상태·진행도 같이(격자 머리와 같은 값)
            r = ids.index(s.run_id)
            st = self.run_table.item(r, R_STATUS)
            if st is not None:
                st.setText(status_label(str(s.status)))
                st.setToolTip(status_label(str(s.status)))
                st.setForeground(QColor(theme.BADGES[theme.status_kind(str(s.status))][1]))
            dn = self.run_table.item(r, R_DONE)
            if dn is not None and planned:
                dn.setText(f"{done}/{planned}")
        if not mine:
            return
        self._set_status(str(s.status), done, planned)
        if not self._timer.isActive():
            self._timer.start()

    def summary_text(self, s: Any) -> str:
        """상태 표시줄 한 줄(가상검증 실행): '<label> · 가상검증: <상태> · 진행 d/p · 설계안 <이름>'. 실행 요약의 stage_id는
        가상검증에서 설계안 ID라 '단계'로 쓰지 않는다(가상검증에는 Stage가 없다)."""
        planned = "?" if s.planned_count is None else s.planned_count
        txt = f"{self.label_of(s.run_id)} · 가상검증: {status_label(str(s.status))} · 진행 {s.done_count}/{planned}"
        if s.stage_id:
            g = self._grid
            names = dict(g.variants) if g is not None and g.run_id == s.run_id else {}
            txt += f" · 설계안 {names.get(s.stage_id, s.stage_id)}"
        if s.error_code:
            txt += f" · 오류 {s.error_code}"
        return txt

    def _timed_refresh(self) -> None:
        self.refresh_grid()
        if self.status is not None and is_terminal(self.status):
            self.refresh_runs()

    # ---------------------------------------------------------------- 동작

    def _say(self, text: str, tone: str = "") -> None:
        self.message.setText(text)
        if tone:
            theme.set_tone(self.message, tone)

    def cancel(self) -> bool:
        if self.run_id is None:
            return False
        try:
            self._app.run_service.cancel(self.run_id)
            s = self._app.run_service.status(self.run_id)
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return False
        self._say(f"취소를 요청했습니다: {self.label_of(self.run_id)} ({status_label(str(s.status))})", "warning")
        self.refresh_grid()
        self.refresh_runs()
        return True

    def resume(self) -> bool:
        if self.run_id is None:
            return False
        try:
            self._app.run_service.resume(self.run_id)
            self._app.run_service.ensure_worker()
            s = self._app.run_service.status(self.run_id)
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return False
        self._say(f"이어서 실행을 요청했습니다: {self.label_of(self.run_id)} — 실패·취소·미실행 칸만 다시 풉니다.", "success")
        self._set_status(str(s.status))
        self.refresh_grid()
        self.refresh_runs()
        return True


__all__ = ["VerifyRunsPanel", "RUN_COLUMNS", "CORNER", "EMPTY_TEXT"]
