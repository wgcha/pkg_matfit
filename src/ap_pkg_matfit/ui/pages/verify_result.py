"""6. 결과·리포트 › 가상검증(단계 19 B §5.2, 목업 45h): 끝난 가상검증 실행의 케이스 × 설계안 지표 표 + 고른 케이스의
겹친 곡선(설계안 실선, 시험 데이터 회색 점선).

결과는 실행에 고정된 `verify/result.json`(`VerifyService.result`)과 칸 곡선(`cell_curves`)만 읽는다. 라이브러리·PKG를
나중에 바꿔도 이 결과는 그대로다. 실행 줄 오른쪽 [리포트 열기](V2b §8.2)는 `VerifyService.report`로 HTML(표 + 케이스별
겹친 곡선 + 제외 사유)을 배경 작업에서 만든 뒤 기본 브라우저로 연다(화면이 멈추지 않게).
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QItemSelection, QItemSelectionModel, Qt, QUrl
from PySide6.QtGui import QBrush, QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QHBoxLayout, QLabel, QPushButton,
                               QSplitter, QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.domain.curves import AxisKind
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui import verify_model as vm
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui._tasks import BackgroundTask
from ap_pkg_matfit.ui.view_models import describe_error, is_terminal, run_time_text, status_label
from ap_pkg_matfit.ui.widgets import demo_banner, empty_axes, make_canvas

COLUMNS = ("케이스", "설계안", "최대 하중", "시험 최대", "차이", "초기 강성 [N/mm]", "상태")
T_CASE, T_VARIANT, T_MAX, T_OBS, T_DIFF, T_STIFF, T_STATUS = range(7)
TEST_COLOR = "#9CA3AF"
WAITING = "실행이 끝나면 표·곡선이 나옵니다(진행은 5. 실행·진행 상황 › 가상검증)."
NO_RUN = "아직 가상검증 실행이 없습니다. '4. 해석 계획 › 가상검증'에서 [가상검증 실행]을 누르세요."
DATA_NOTE = "시험 데이터가 있는 케이스만 '시험 최대'·'차이'를 채웁니다."
FROZEN_NOTE = ("실행할 때의 설정(설계안·재료카드·확정 모델)을 실행에 함께 저장해, 라이브러리나 PKG를 나중에 바꿔도 "
               "이 결과는 그대로입니다.")
METRIC_NOTE = ("지표는 시험 종류별 자동: 굽힘 = 최대 하중·초기 강성·파손 변위, 충격 = 최대 힘·충격량. 충격 케이스는 "
               "힘–시간 곡선.")
CASE_ROLE = Qt.UserRole + 3
OPEN_TEXT = "리포트 열기"
OPEN_BUSY_TEXT = "리포트 만드는 중…"
OPEN_TIP = "이 실행의 HTML 리포트(케이스 × 설계안 표 + 케이스별 겹친 곡선 + 제외 사유)를 만들어 기본 브라우저로 엽니다."
OPEN_WAIT_TIP = "실행이 끝나면 리포트를 열 수 있습니다."
_TONE_FG = {"success": theme.SUCCESS, "danger": theme.DANGER, "neutral": theme.TEXT_MUTED}


class VerifyResultPanel(QWidget):
    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self._svc = getattr(app, "verify", None)
        self.run_id: str | None = None
        self._result: Any = None
        self._rows: list[vm.ResultRow] = []
        self._case: str | None = None
        self._plotted: list[tuple[str, bool]] = []
        self._loading = False
        self._statuses: dict[str, str] = {}        # run_id → 상태(실행 목록에서)
        self._report_task: BackgroundTask | None = None
        self.opened: list[str] = []                # 연 리포트 경로(시험·캡처용)

        self.run_combo = QComboBox()
        self.run_combo.setMinimumWidth(280)
        self.run_combo.setToolTip("가상검증 실행(최신이 위). 탭을 열 때마다 다시 읽습니다.")
        self.open_btn = QPushButton(OPEN_TEXT)
        self.open_btn.setEnabled(False)
        self.open_btn.setToolTip(OPEN_WAIT_TIP)
        self.demo_banner = demo_banner()
        self.table = theme.Table(COLUMNS, WAITING, max_widths={0: 140, 1: 130, 2: 84, 3: 84, 4: 84})
        self.table.setSelectionMode(QAbstractItemView.MultiSelection)
        self.table.setMinimumHeight(220)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        left, ll = theme.card(spacing=8)
        head = QHBoxLayout()
        head.setSpacing(8)
        rl_ = QLabel("실행")
        theme.muted(rl_)
        head.addWidget(rl_)
        head.addWidget(self.run_combo, 1)
        head.addSpacing(12)
        head.addWidget(self.open_btn)
        # 실행 줄 높이는 콤보 그대로(버튼 세로 여백 6→5px = 콤보 높이). 줄이 높아지면 1280×720에서 표가 줄어
        # 세로 스크롤이 생기고 상태 칸이 잘린다.
        self.open_btn.setStyleSheet("QPushButton{padding:5px 14px;}")
        ll.addLayout(head)
        ll.addWidget(self.demo_banner)
        title = QLabel("케이스 × 설계안")
        title.setStyleSheet("font-weight:700;")
        th = QHBoxLayout()
        th.addWidget(title)
        hint = QLabel("행을 고르면 오른쪽에 그 케이스 곡선")
        theme.muted(hint)
        th.addWidget(hint)
        th.addStretch(1)
        ll.addLayout(th)
        ll.addWidget(self.table, 1)
        for text in (DATA_NOTE, FROZEN_NOTE):
            n = QLabel(text)
            n.setWordWrap(True)
            theme.muted(n)
            ll.addWidget(n)
        ll.addWidget(self.message)

        self.canvas, self.figure = make_canvas(5.0, 3.6)
        self.canvas.setMinimumHeight(320)
        self.curve_title = QLabel("곡선")
        self.curve_title.setObjectName("cardTitle")
        right, rl = theme.card(spacing=8)
        rl.addWidget(self.curve_title)
        rl.addWidget(self.canvas, 1)
        mn = QLabel(METRIC_NOTE)
        mn.setWordWrap(True)
        theme.muted(mn)
        rl.addWidget(mn)

        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        # 처음 나눔: 표 쪽을 넓게(1280 폭에서 7열이 가로 스크롤 없이, 상태 칸 "실패 <code>"가 가장 긴 오류 코드까지 줄임표
        # 없이 들어가게). 곡선 그림의 크기 힌트가 커서 그냥 두면 오른쪽이 표를 최소 폭까지 밀어낸다. 그 뒤 창 크기 변화는
        # 1 : 1로 나눈다.
        split.setSizes([800, 440])
        left.setMinimumWidth(360)
        right.setMinimumWidth(320)
        self.canvas.setMinimumWidth(300)
        self.split = split
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 12, 0, 0)
        lay.addWidget(split, 1)

        self.run_combo.activated.connect(lambda _i: self.set_run(self.run_combo.currentData()))
        self.open_btn.clicked.connect(self.open_report)
        self.table.itemSelectionChanged.connect(self._row_picked)
        self._draw()

    def showEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt 이름)
        super().showEvent(event)
        self.refresh_runs()

    # ---------------------------------------------------------------- 실행 고르기

    def refresh_runs(self) -> None:
        """실행 콤보를 다시 읽는다(최신이 위). 고른 실행이 없으면 가장 최근 종료 실행을 고른다. 고른 실행은 다시 그린다."""
        if self._svc is None:
            return
        try:
            rows = list(self._svc.runs())
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            return
        labels = vm.run_labels(rows)
        self._statuses = {r.run_id: str(r.status) for r in rows}
        c = self.run_combo
        c.blockSignals(True)
        try:
            c.clear()
            for r in reversed(rows):
                c.addItem(f"{labels.get(r.run_id, r.run_id)} · {run_time_text(r.created_utc, r.run_id)} · "
                          f"{status_label(r.status)} {r.done}/{r.planned}", r.run_id)
                c.setItemData(c.count() - 1, r.run_id, Qt.ToolTipRole)
        finally:
            c.blockSignals(False)
        if self.run_id is None:
            done = next((r.run_id for r in reversed(rows) if is_terminal(r.status)), None)
            if done is not None:
                self.set_run(done)
                return
            if not rows:
                self.table.placeholder = NO_RUN
                self.table.viewport().update()
            return
        self.set_run(self.run_id)

    def set_run(self, run_id: str | None) -> None:
        """그 실행을 고르고 표·곡선을 그린다."""
        self.run_id = run_id
        c = self.run_combo
        if run_id is not None:
            i = c.findData(run_id)
            if i < 0 and self._svc is not None:
                c.addItem(run_id, run_id)
                i = c.count() - 1
            c.blockSignals(True)
            c.setCurrentIndex(i)
            c.blockSignals(False)
        self.refresh()

    def refresh(self) -> None:
        rid = self.run_id
        self._result = None
        if rid is not None and self._svc is not None:
            try:
                self._result = self._svc.result(rid)
            except Exception as e:  # noqa: BLE001
                self.message.setText(describe_error(e))
        res = self._result
        self._update_open_btn()
        self.demo_banner.setVisible(bool(res is not None and res.demo))
        self._rows = vm.result_rows(res) if res is not None else []
        self.table.placeholder = WAITING if rid is not None else NO_RUN
        self._fill_table()
        cases = [r.case_id for r in self._rows]
        if self._case not in cases:
            self._case = cases[0] if cases else None
        if self._case is not None:
            self.select_case(self._case)
        else:
            self._draw()

    def _fill_table(self) -> None:
        t = self.table
        self._loading = True
        try:
            t.clearSelection()
            t.setRowCount(len(self._rows))
            for r, row in enumerate(self._rows):
                vals = (row.case_id if row.show_case else "", row.label, row.max_text, row.obs_text, row.diff_text,
                        row.stiff_text, row.status_text)
                for c, v in enumerate(vals):
                    it = QTableWidgetItem(v)
                    it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                    it.setData(CASE_ROLE, row.case_id)
                    it.setToolTip(row.tooltip)
                    if c in (T_MAX, T_OBS, T_DIFF, T_STIFF):
                        it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    if c == T_STATUS:
                        it.setForeground(QBrush(QColor(_TONE_FG.get(row.tone, theme.TEXT))))
                    t.setItem(r, c, it)
        finally:
            self._loading = False

    # ---------------------------------------------------------------- 리포트 열기(V2b §8.2)

    def _update_open_btn(self) -> None:
        """결과가 있고 끝난 실행이면 켠다(만드는 중에는 끔). 실행 목록에 없는 실행은 결과만 본다(서비스가 다시 확인)."""
        status = self._statuses.get(self.run_id or "")
        ready = self._result is not None and (status is None or is_terminal(status))
        busy = self._report_task is not None
        self.open_btn.setEnabled(ready and not busy)
        self.open_btn.setText(OPEN_BUSY_TEXT if busy else OPEN_TEXT)
        self.open_btn.setToolTip(OPEN_TIP if ready else OPEN_WAIT_TIP)

    def open_report(self) -> bool:
        """리포트를 배경 작업에서 만들고(`VerifyService.report`, 같은 결과면 같은 바이트) 끝나면 기본 브라우저로 연다.
        오류는 아래 한 줄로 보인다. 시작했으면 True."""
        if self._svc is None or self.run_id is None or self._report_task is not None or not self.open_btn.isEnabled():
            return False
        rid, svc = self.run_id, self._svc
        task = BackgroundTask(lambda: svc.report(rid), self)
        task.succeeded.connect(self._report_ok)
        task.failed.connect(self._report_failed)
        task.finished.connect(self._report_done)
        self._report_task = task
        self._update_open_btn()
        self.message.setText("")
        self.message.setToolTip("")
        task.start()
        return True

    def _report_ok(self, ref: object) -> None:
        rel = str(getattr(ref, "path", ""))
        path = Path(self._app.project_root) / rel
        self.opened.append(str(path))
        theme.set_tone(self.message, "")
        self.message.setText(f"리포트를 열었습니다: {rel}")          # 한 줄(프로젝트 폴더 기준), 전체 경로는 툴팁
        self.message.setToolTip(str(path))
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _report_failed(self, exc: object) -> None:
        self.message.setText(describe_error(exc))  # type: ignore[arg-type]
        self.message.setToolTip("")
        theme.set_tone(self.message, "danger")

    def _report_done(self) -> None:
        task, self._report_task = self._report_task, None
        if task is not None:
            task.deleteLater()
        self._update_open_btn()

    def wait_report(self, timeout_ms: int = 10000) -> bool:
        """리포트 작업이 끝날 때까지 이벤트를 돌린다(시험·캡처용). 끝났으면 True."""
        end = time.monotonic() + timeout_ms / 1000.0
        while time.monotonic() < end:
            QApplication.processEvents()
            if self._report_task is None:
                return True
            time.sleep(0.005)
        return self._report_task is None

    def rows(self) -> list[vm.ResultRow]:
        return list(self._rows)

    def _row_picked(self) -> None:
        if self._loading:
            return
        cur = self.table.currentRow()
        if 0 <= cur < len(self._rows):
            self.select_case(self._rows[cur].case_id)

    def select_case(self, case_id: str) -> bool:
        """그 케이스 묶음 행을 모두 고르고 곡선을 그린다."""
        idx = [i for i, r in enumerate(self._rows) if r.case_id == case_id]
        if not idx:
            return False
        self._case = case_id
        t = self.table
        sel = QItemSelection()
        m = t.model()
        sel.select(m.index(idx[0], 0), m.index(idx[-1], t.columnCount() - 1))
        self._loading = True
        try:
            t.selectionModel().select(sel, QItemSelectionModel.ClearAndSelect)
        finally:
            self._loading = False
        self._draw()
        return True

    # ---------------------------------------------------------------- 곡선

    def plotted(self) -> list[tuple[str, bool]]:
        """그린 곡선 (범례, 시험 여부)."""
        return list(self._plotted)

    def _draw(self) -> None:
        fig = self.figure
        fig.clear()
        ax = fig.add_subplot(111)
        self._plotted = []
        rid, case, res = self.run_id, self._case, self._result
        if rid is None or case is None or res is None or self._svc is None:
            self.curve_title.setText("곡선")
            empty_axes(ax, WAITING if rid is not None else "실행을 고르면 케이스 곡선이 겹쳐 보입니다.")
            self.canvas.draw_idle()
            return
        try:
            curves = list(self._svc.cell_curves(rid, case))
        except Exception as e:  # noqa: BLE001
            curves = []
            self.message.setText(describe_error(e))
        time_axis = any(c.x_kind == AxisKind.TIME for c in curves)
        self.curve_title.setText(f"{case} · 하중–{'시간' if time_axis else '변위'}")
        if not curves:
            empty_axes(ax, "그릴 곡선이 없습니다(이 케이스의 완료 칸 없음).")
            self.canvas.draw_idle()
            return
        theme.style_axes(ax, grid_axis="both")
        order = {v.variant_id: i for i, v in enumerate(res.variants)}
        for c in curves:
            x = c.x * (1000.0 if time_axis and c.x_unit == "s" else 1.0)
            if c.source == "observed":
                ax.plot(x, c.y, color=TEST_COLOR, linewidth=1.6, linestyle="--", label="시험")
                self._plotted.append(("시험", True))
            else:
                color = theme.SERIES_COLORS[order.get(c.variant_id, 0) % len(theme.SERIES_COLORS)]
                ax.plot(x, c.y, color=color, linewidth=2.0, label=c.label)
                self._plotted.append((c.label, False))
        ax.set_xlabel("시간 [ms]" if time_axis else "변위 [mm]")
        ax.set_ylabel("하중 [N]")
        ax.legend(loc="best", fontsize=8, frameon=False)
        self.canvas.draw_idle()


__all__ = ["VerifyResultPanel", "COLUMNS", "WAITING"]
