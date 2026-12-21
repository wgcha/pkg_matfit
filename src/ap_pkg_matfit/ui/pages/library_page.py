"""라이브러리(물성 카드)와 설계안 비교 패널. 보고서 페이지의 하위 탭으로 쓴다."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSplitter,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.ports import MaterialQuery
from ap_pkg_matfit.domain.labels import ERROR_CODE_KO, label
from ap_pkg_matfit.ui import _files, theme
from ap_pkg_matfit.ui import run_data as rd
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui._tasks import BackgroundTask
from ap_pkg_matfit.ui.view_models import describe_error, parse_study_spec
from ap_pkg_matfit.ui.widgets import empty_axes, make_canvas


_VARIANT_STATUS_KO = {"ok": "성공", "partial": "일부 성공", "failed": "실패", "not_evaluated": "계산 못 함"}

class LibraryPanel(QWidget):
    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self.run_id: str | None = None
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("이름·출처 검색")
        self.refresh_btn = QPushButton("검색")
        self.import_btn = QPushButton("폴더에서 가져오기...")
        self.register_btn = QPushButton("승인 결과를 라이브러리에 등록")
        self.register_btn.setToolTip("'승인·내보내기' 탭에서 고른 실행의 승인된 물성을 라이브러리 카드로 등록합니다.")
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.table = theme.Table(["카드 ID", "이름", "모델", "출처", "읽기"],
                                 "라이브러리가 비어 있습니다. 폴더에서 가져오거나 승인 결과를 등록하세요.")
        theme.set_role("primary", self.register_btn)
        theme.muted(self.message)
        self.detail_title = QLabel("카드를 선택하세요")
        self.detail_title.setObjectName("cardTitle")
        self.detail_meta = QLabel("")
        self.detail_meta.setWordWrap(True)
        theme.muted(self.detail_meta)
        self.detail_table = theme.Table(["파라미터", "값"], "읽은 값이 없습니다.")
        self.detail_canvas, self.detail_fig = make_canvas(3, 2.4)
        row = QHBoxLayout()
        for w in (self.filter_edit, self.refresh_btn, self.import_btn, self.register_btn):
            row.addWidget(w)
        main, ml = theme.card("설계안 비교 카드(이 프로젝트)")
        # 단계 18 L2 §9.4: 전역 재료카드 라이브러리(1번 탭)와 이름이 겹치지 않게 한 줄 안내
        self.pointer = QLabel("공용 재료카드 라이브러리는 1. 환경 › 재료카드 라이브러리")
        theme.muted(self.pointer)
        ml.addWidget(self.pointer)
        ml.addLayout(row)
        ml.addWidget(self.message)
        ml.addWidget(self.table, 1)
        side, sl = theme.card(spacing=8)
        sl.addWidget(self.detail_title)
        sl.addWidget(self.detail_meta)
        sl.addWidget(self.detail_table, 1)
        sl.addWidget(self.detail_canvas, 1)
        side.setFixedWidth(360)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 12, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(main, 1)
        lay.addWidget(side)
        self._records: list = []
        self.table.itemSelectionChanged.connect(self._show_selected)
        self.refresh_btn.clicked.connect(self.refresh)
        self.import_btn.clicked.connect(self._import_folder)
        self.register_btn.clicked.connect(self.register_run)
        self.refresh()

    def set_run(self, run_id: str | None) -> None:
        self.run_id = run_id

    def refresh(self) -> None:
        try:
            recs = list(self._app.library.list(MaterialQuery(None, None, self.filter_edit.text().strip())))
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            return
        self._records = recs
        self.table.setRowCount(len(recs))
        for r, rec in enumerate(recs):
            vals = (rec.card_id, rec.name, rec.model_ref, rec.source,
                    "읽음" if rec.parameters is not None else "값을 읽을 수 없음")
            for c, v in enumerate(vals):
                self.table.setItem(r, c, QTableWidgetItem(v))

    def _show_selected(self) -> None:
        """선택 카드(들)의 파라미터 요약. 여러 장을 고르면 같은 키 값을 막대로 겹쳐 비교한다."""
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        recs = [self._records[r] for r in rows if r < len(self._records)]
        self.detail_fig.clear()
        ax = self.detail_fig.add_subplot(111)
        if not recs:
            self.detail_title.setText("카드를 선택하세요")
            self.detail_meta.setText("")
            self.detail_table.setRowCount(0)
            empty_axes(ax, "카드를 선택하면 파라미터를 비교합니다.")
            self.detail_canvas.draw_idle()
            return
        rec = recs[0]
        short = [x.name if len(x.name) <= 16 else x.name[:15] + "…" for x in recs]
        self.detail_title.setText(rec.name if len(recs) == 1 else f"카드 {len(recs)}장 비교")
        self.detail_meta.setText(f"{rec.card_id} · {rec.model_ref} · 출처 {rec.source}" if len(recs) == 1
                                 else " · ".join(x.card_id for x in recs))
        params = [dict(x.parameters.values) if x.parameters is not None else {} for x in recs]
        allk = sorted({k for d in params for k in d})
        self.detail_table.setColumnCount(1 + len(recs))
        self.detail_table.setHorizontalHeaderLabels(["파라미터", *short])
        self.detail_table.setRowCount(len(allk))
        for r, k in enumerate(allk):
            self.detail_table.setItem(r, 0, QTableWidgetItem(k))
            for c, d in enumerate(params):
                self.detail_table.setItem(r, 1 + c, QTableWidgetItem(f"{d[k]:.6g}" if k in d else "-"))
        keys = sorted({k for x in recs if x.parameters is not None for k, v in x.parameters.values
                       if k.endswith("_e")})
        if not keys:
            empty_axes(ax, "비교할 탄성계수 변수가 없습니다.")
        else:
            theme.style_axes(ax, grid_axis="x")
            h = 0.8 / len(recs)
            for i, x in enumerate(recs):
                d = dict(x.parameters.values) if x.parameters is not None else {}
                ax.barh([j + i * h for j in range(len(keys))], [d.get(k, 0.0) for k in keys], height=h,
                        color=theme.SERIES_COLORS[i % len(theme.SERIES_COLORS)], label=short[i])
            ax.set_yticks([j + 0.4 - h / 2 for j in range(len(keys))])
            ax.set_yticklabels(keys)
            from matplotlib.ticker import FuncFormatter

            ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _p: f"{v / 1000:g}k"))
            ax.set_xlabel("MPa")
            ax.set_title("탄성계수 비교")
            ax.legend(loc="upper right", fontsize=7)
        self.detail_canvas.draw_idle()

    def import_folder(self, folder: str) -> None:
        try:
            rec = self._app.library.import_folder(folder)
            self.message.setText(f"등록: {rec.card_id} ({rec.name})")
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
        self.refresh()

    def _import_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "card.k와 meta.json이 있는 폴더")
        if d:
            self.import_folder(d)

    def register_run(self) -> None:
        if not self.run_id:
            self.message.setText("실행을 먼저 선택하세요.")
            return
        try:
            rec = self._app.library.register_approved(self.run_id)
            self.message.setText(f"승인 물성 등록: {rec.card_id}")
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
        self.refresh()


class StudyPanel(QWidget):
    """설계안 비교(S9): DesignStudySpec JSON을 읽어 백그라운드 스레드에서 run_comparison."""

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self._task: BackgroundTask | None = None
        self._study_id: str | None = None
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("study.json")
        self.browse_btn = QPushButton("찾아보기...")
        self.run_btn = QPushButton("설계안 비교 실행")
        self.open_btn = QPushButton("비교 리포트 열기")
        self.open_btn.setEnabled(False)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.table = theme.Table(["설계안", "상태", "오류", "카드", "패키지"],
                                 "study.json을 고르면 설계안이 표시됩니다(설계안별 패키지 선택 가능).")
        self._spec = None                      # 불러온 DesignStudySpec(설계안별 패키지 편집 대상)
        self.load_btn = QPushButton("불러오기")
        self.metric_table = theme.Table(["지표", "단위"], "지표 값이 여기에 표시됩니다(최고값 강조).")
        theme.set_role("primary", self.run_btn)
        theme.muted(self.message)
        self.curve_canvas, self.curve_fig = make_canvas(4, 3)
        self.bar_canvas, self.bar_fig = make_canvas(4, 3)
        row = QHBoxLayout()
        row.addWidget(self.path_edit, 1)
        for b in (self.browse_btn, self.load_btn, self.run_btn, self.open_btn):
            row.addWidget(b)
        top, tl = theme.card("설계안 가상 비교", "같은 시험 조건에서 물성 카드·패키지(설계안)별 해석 결과를 겹쳐 봅니다. "
                                             "패키지 칸에서 설계안마다 다른 패키지(적층·가져온 모델)를 고를 수 있습니다.")
        tl.addLayout(row)
        tl.addWidget(self.message)
        tables, tbl = theme.card(spacing=8)
        tbl.addWidget(self.table, 2)
        tbl.addWidget(self.metric_table, 3)
        charts, cl = theme.card(spacing=8)
        cl.addWidget(self.curve_canvas, 1)
        cl.addWidget(self.bar_canvas, 1)
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(tables)
        split.addWidget(charts)
        split.setSizes([520, 700])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 12, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(top)
        lay.addWidget(split, 1)
        self._draw_study(None)
        self.browse_btn.clicked.connect(self._browse)
        self.load_btn.clicked.connect(self.load_spec)
        self.run_btn.clicked.connect(self.run_study)
        self.open_btn.clicked.connect(self._open_report)

    def _browse(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "설계안 비교 입력", str(self._app.project_root), "JSON (*.json)")
        if p:
            self.path_edit.setText(p)
            self.load_spec()

    def load_spec(self) -> bool:
        """study.json → 설계안 표(설계안별 패키지 콤보: 스터디 기본 또는 프로젝트 패키지)."""
        try:
            spec = parse_study_spec(_files.read_json_file(self.path_edit.text().strip()))
            pkgs = self._app.project_service.load().packages
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            return False
        self._spec = spec
        self.table.setRowCount(len(spec.variants))
        for r, v in enumerate(spec.variants):
            combo = QComboBox()
            combo.addItem(f"기본 ({spec.package_id})", None)
            for p in pkgs:
                tag = "가져온 모델" if getattr(p, "kind", "layered") == "imported" else "적층"
                combo.addItem(f"{p.package_id} · {tag}", p.package_id)
            combo.setCurrentIndex(max(0, combo.findData(v.package_id)) if v.package_id else 0)
            self.table.setItem(r, 0, QTableWidgetItem(v.variant_id))
            self.table.setCellWidget(r, 4, combo)
            for c, val in ((1, "대기 중"), (2, ""), (3, ", ".join(v.card_ids))):
                self.table.setItem(r, c, QTableWidgetItem(val))
        self.message.setText(f"불러옴: {spec.study_id} · 설계안 {len(spec.variants)}개")
        return True

    def set_variant_package(self, row: int, package_id: str | None) -> None:
        combo = self.table.cellWidget(row, 4)
        if combo is not None:
            combo.setCurrentIndex(max(0, combo.findData(package_id)) if package_id else 0)

    def _edited_spec(self):  # noqa: ANN202
        """불러온 사양 + 표의 설계안별 패키지 선택."""
        from dataclasses import replace as with_fields
        spec = self._spec
        if spec is None:
            return None
        variants = []
        for r, v in enumerate(spec.variants):
            combo = self.table.cellWidget(r, 4)
            pid = combo.currentData() if combo is not None else v.package_id
            variants.append(with_fields(v, package_id=pid or None))
        return with_fields(spec, variants=tuple(variants))

    def run_study(self) -> None:
        if self._task is not None and self._task.isRunning():
            return
        try:
            if self._spec is None:          # 표를 거치지 않고 파일 그대로(설계안 패키지 = JSON 값)
                spec = parse_study_spec(_files.read_json_file(self.path_edit.text().strip()))
            else:
                spec = self._edited_spec()
            self._spec = spec                   # 표의 패키지 선택을 반영한 사양(재실행 때 유지)
            pid = spec.profile_id or self._app.project_service.load().default_profile
            profile = self._app.profile_catalog.execution(pid)
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            return
        svc = self._app.virtual_test_service
        self._study_id = spec.study_id
        self.run_btn.setEnabled(False)
        self.message.setText("설계안 비교 실행 중...")
        self._task = BackgroundTask(lambda: svc.run_comparison(spec, profile), self)
        self._task.succeeded.connect(self._done)
        self._task.failed.connect(self._failed)
        self._task.finished.connect(lambda: self.run_btn.setEnabled(True))
        self._task.start()

    def wait(self, timeout_ms: int = 10000) -> None:
        if self._task is not None:
            self._task.wait(timeout_ms)

    def _done(self, result: object) -> None:
        variants = result.variants  # type: ignore[attr-defined]
        base_pkg = self._spec.package_id if self._spec is not None else ""
        self.table.setRowCount(len(variants))
        for r, v in enumerate(variants):
            self.table.removeCellWidget(r, 4)
            pkg = getattr(v, "package_id", None) or base_pkg
            for c, val in enumerate((v.variant_id, label(_VARIANT_STATUS_KO, v.status), ", ".join(label(ERROR_CODE_KO, e) for e in v.error_codes), ", ".join(v.card_ids), pkg)):
                self.table.setItem(r, c, QTableWidgetItem(val))
        self.open_btn.setEnabled(_files.study_report_path(self._app.project_root, self._study_id or "") is not None)
        try:
            self._draw_study(rd.read_study(Path(self._app.project_root), self._study_id or ""))
        except Exception as e:  # noqa: BLE001 - 그래프는 보조 표시
            self.message.setText(describe_error(e))
        self.message.setText(f"비교 완료: {self._study_id}")

    def _draw_study(self, sd: rd.StudyData | None) -> None:
        """설계안별 곡선 오버레이 + 5대 지표 그룹 막대(최대값 대비 %) + 최고값 강조 표."""
        self.curve_fig.clear()
        self.bar_fig.clear()
        ax = self.curve_fig.add_subplot(111)
        bx = self.bar_fig.add_subplot(111)
        if sd is None or not sd.variants:
            empty_axes(ax, "설계안별 곡선이 여기에 겹쳐 표시됩니다.")
            empty_axes(bx, "5대 지표 비교 막대가 여기에 표시됩니다.")
            self.curve_canvas.draw_idle()
            self.bar_canvas.draw_idle()
            return
        colors = {v: theme.SERIES_COLORS[i % len(theme.SERIES_COLORS)] for i, v in enumerate(sd.variants)}
        theme.style_axes(ax, grid_axis="both")
        for v, (x, y) in sorted(sd.curves.items()):
            ax.plot(x, y, color=colors[v], linewidth=2, label=v)
        ax.set_xlabel(sd.x_label)
        ax.set_ylabel("하중 [N]")
        ax.set_title(f"설계안별 곡선 · {sd.case_id}")
        ax.legend(loc="best")
        metrics = [m for m in rd.FIVE_METRICS if m in sd.metrics] + sorted(m for m in sd.metrics
                                                                            if m not in rd.FIVE_METRICS)
        theme.style_axes(bx, grid_axis="y")
        n = max(1, len(sd.variants))
        w = 0.8 / n
        for i, v in enumerate(sd.variants):
            vals = []
            for m in metrics:
                mx = max((abs(x) for x in sd.metrics[m].values()), default=0.0) or 1.0
                vals.append(100.0 * sd.metrics[m].get(v, 0.0) / mx)
            bx.bar([j + i * w for j in range(len(metrics))], vals, width=w, color=colors[v], label=v)
        bx.set_xticks([j + 0.4 - w / 2 for j in range(len(metrics))])
        bx.set_xticklabels([rd.METRIC_KO.get(m, m) for m in metrics], fontsize=7.5)
        bx.set_ylabel("최대값 대비 (%)")
        bx.set_ylim(0, 128)
        bx.set_yticks([0, 25, 50, 75, 100])
        bx.set_title("5대 지표 비교(설계안 중 최대값 = 100%)")
        bx.legend(loc="upper center", ncol=n)
        self.curve_canvas.draw_idle()
        self.bar_canvas.draw_idle()
        # 지표 표: 행=지표, 열=설계안, 최고값 굵게·강조색
        self.metric_table.setColumnCount(2 + len(sd.variants))
        self.metric_table.setHorizontalHeaderLabels(["지표", "단위", *sd.variants])
        self.metric_table.setRowCount(len(metrics))
        bold = QFont()
        bold.setBold(True)
        for r, m in enumerate(metrics):
            self.metric_table.setItem(r, 0, QTableWidgetItem(rd.METRIC_KO.get(m, m)))
            self.metric_table.setItem(r, 1, QTableWidgetItem(sd.units.get(m, "")))
            vals = sd.metrics[m]
            top = max(vals.values()) if vals else None
            for c, v in enumerate(sd.variants):
                it = QTableWidgetItem(f"{vals[v]:.4g}" if v in vals else "-")
                if top is not None and vals.get(v) == top:
                    it.setFont(bold)
                    it.setForeground(QColor(theme.ACCENT_PRESSED))
                    it.setBackground(QColor(theme.ACCENT_SOFT))
                self.metric_table.setItem(r, 2 + c, it)

    def _failed(self, exc: object) -> None:
        self.message.setText(describe_error(exc))  # type: ignore[arg-type]

    def _open_report(self) -> None:
        p = _files.study_report_path(Path(self._app.project_root), self._study_id or "")
        if p is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))
