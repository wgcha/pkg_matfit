"""실행·진행 상황 화면: 실행 목록(진행 중·끝난 실행, 최신순)에서 고르면 진행(플로차트·오버레이·수렴·최적 파라미터)과
취소·이어서 실행을 보여 준다. 새 실행은 '4. 최적화 계획' 탭의 [이 계획으로 실행]으로 요청한다."""
from __future__ import annotations

from datetime import datetime, timezone

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QAbstractItemView, QLabel, QSplitter, QTableWidgetItem, QWidget

from ap_pkg_matfit.application.fit_advisor import advisor_for
from ap_pkg_matfit.ui import run_data as rd
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.pages.run_panel import RunPanel
from ap_pkg_matfit.ui.view_models import describe_error, status_label

MODE_KO = {"recipe": "최적화", "model_only": "모델 생성"}
RUN_COLUMNS = ("시작 시각", "계획 파일", "종류", "상태")
C_TIME, C_RECIPE, C_MODE, C_STATUS = range(len(RUN_COLUMNS))


def _local(dt):  # noqa: ANN001, ANN202 - datetime(UTC) → 현지 시각 글
    return dt.replace(tzinfo=timezone.utc).astimezone().strftime("%m-%d %H:%M")


def _time_text(utc: str, run_id: str) -> str:
    """'2026-12-11T09:00:00...Z'(UTC) → 현지 시각 '12-11 18:00'. 없으면 run_id의 시각 부분. 읽지 못하면 UTC 그대로."""
    if len(utc) >= 16:
        try:
            return _local(datetime.strptime(utc[:16], "%Y-%m-%dT%H:%M"))
        except ValueError:
            return f"{utc[5:10]} {utc[11:16]}"
    part = run_id.split("-")[1] if run_id.count("-") >= 2 else ""
    if len(part) >= 13:                                  # 20261211T090000Z
        try:
            return _local(datetime.strptime(part[:13], "%Y%m%dT%H%M"))
        except ValueError:
            return f"{part[4:6]}-{part[6:8]} {part[9:11]}:{part[11:13]}"
    return run_id


class AutoPage(QWidget):
    run_selected = Signal(str)          # 목록에서 실행을 골랐다(메인 창이 이벤트 감시를 이어받는다)

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self.run_table = theme.Table(list(RUN_COLUMNS), "아직 실행이 없습니다. '4. 최적화 계획'에서 "
                                                         "[이 계획으로 실행]을 누르세요.")
        self.run_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.run_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.run_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        advisor = advisor_for(app)          # 변수 판별 한 줄
        self.panel = RunPanel(app.run_service, root=app.project_root, monitor=True,
                              advisor=advisor.monitor_advice if advisor is not None else None)
        left, ll = theme.card("실행 목록", "최신순. 고르면 오른쪽에 그 실행의 진행·결과를 보여 줍니다.", spacing=6)
        ll.addWidget(self.run_table, 1)
        ll.addWidget(self.message)
        right, rl = theme.card()
        rl.addWidget(self.panel, 1)
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([390, 1000])
        lay = theme.page_layout(self)
        lay.addWidget(split, 1)
        self.run_table.itemSelectionChanged.connect(self._row_picked)
        self.refresh_runs()

    # ---- 실행 목록
    def refresh_runs(self) -> None:
        """실행 목록을 다시 읽는다(최신순, 선택 유지)."""
        root = self._app.project_root
        try:
            runs = list(self._app.run_service.list_runs())
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            return
        rows = [(rd.run_brief(root, s.run_id), s) for s in reversed(runs)]   # list_runs는 요청 순 → 최신이 위
        t = self.run_table
        t.blockSignals(True)
        t.setRowCount(len(rows))
        for r, (b, s) in enumerate(rows):
            recipe = b.recipe_id or b.recipe_path or "-"
            vals = (_time_text(b.created_utc, s.run_id), recipe, MODE_KO.get(b.mode, b.mode or "-"),
                    status_label(str(s.status)))
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                it.setToolTip(f"{s.run_id}\n{b.recipe_path}")
                if c == C_TIME:
                    it.setData(Qt.UserRole, s.run_id)
                t.setItem(r, c, it)
        t.blockSignals(False)
        self._select_row(self.panel.run_id)
        self._fit_columns()
        QTimer.singleShot(0, self._fit_columns)          # 표 자동 맞춤(내용 기준) 뒤에 다시 적용

    def _fit_columns(self) -> None:
        hh = self.run_table.horizontalHeader()
        hh.setStretchLastSection(True)
        for c, w in ((C_TIME, 88), (C_RECIPE, 104), (C_MODE, 64)):
            hh.resizeSection(c, w)

    def run_ids(self) -> list[str]:
        return [str(self.run_table.item(r, C_TIME).data(Qt.UserRole)) for r in range(self.run_table.rowCount())]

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
        run_id = str(self.run_table.item(rows[0].row(), C_TIME).data(Qt.UserRole))
        if run_id != self.panel.run_id:
            self.run_selected.emit(run_id)

    def select_run(self, run_id: str) -> None:
        """목록에서 실행을 고른 것과 같다(시험·캡처용 공개 진입점)."""
        ids = self.run_ids()
        if run_id not in ids:
            self.refresh_runs()
            ids = self.run_ids()
        if run_id in ids:
            self.run_table.selectRow(ids.index(run_id))

    def update_status(self, s) -> None:  # noqa: ANN001 - RunSummary
        """상태 요약이 바뀌면 목록의 그 줄 상태 칸만 고친다."""
        ids = self.run_ids()
        if s.run_id in ids:
            it = self.run_table.item(ids.index(s.run_id), C_STATUS)
            if it is not None:
                it.setText(status_label(str(s.status)))

    def attach_run(self, run_id: str) -> None:
        """실행 요청·재접속·목록 선택으로 정해진 실행을 이 화면에 연결한다(목록 선택도 맞춘다)."""
        self.panel.set_run(run_id)
        if run_id not in self.run_ids():
            self.refresh_runs()
        self._select_row(run_id)
        self.message.setText("")

    def showEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt 이름)
        super().showEvent(event)
        self.refresh_runs()
