"""시험 케이스·데이터 탭: 케이스 추가·복제·삭제, 시험 CSV 등록(인코딩·구분자 자동 판독, 열·단위·부호 매핑,
추천 끝점이 기본 끝점·스핀박스/그래프 클릭으로 조정), 파일을 고르면 자동 미리보기(유효 구간 실선·잘린 구간
점선·파손점·추천 끝점), [데이터 등록]. 여러 파일(동일 조건 반복 시험)은 한 번에 골라 같은 매핑으로 등록하며
끝점은 파일마다 추천 끝점을 쓴다. 오른쪽 [산포 분석] 탭은 반복 곡선의 분포 맞춤·분위 대표 케이스(scatter_panel).

판독·변환·끝점·파손 판정은 `ProjectService.preview_table`/`import_table`(application/curve_table)이 한다.
이 화면은 그 결과를 보여 주고 사용자가 고른 매핑·끝점을 넘길 뿐이다.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QSpinBox, QSplitter, QTableWidgetItem, QTabWidget, QWidget)

from ap_pkg_matfit.application.curve_table import TableMapping
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.pages.chit_panel import ChitLinkTable
from ap_pkg_matfit.ui.pages.recipe_steps import recipe_status
from ap_pkg_matfit.ui.pages.scatter_panel import ScatterPanel
from ap_pkg_matfit.ui.view_models import describe_error
from ap_pkg_matfit.ui.widgets import empty_axes, make_canvas

TESTS = ("bending.3point@1", "bending.4point@1", "impact.compact@1", "impact.chit@1")
_JIG_BY_TEST = {"bending.3point@1": "jig.3pt.std@1", "bending.4point@1": "jig.4pt.std@1",
                "impact.compact@1": "jig.impact.std@1", "impact.chit@1": "jig.chit@1"}
# 새 케이스의 하중 조건 초깃값(화면에서 바꾸고, 종료 시간은 데이터 등록 때 자동 계산된다)
_LOAD_DEFAULTS = {"bending": (("end_time", 0.015), ("velocity", 100.0)),
                  "impact": (("end_time", 0.001), ("mass", 1e-5), ("velocity", 1000.0)),
                  "chit": (("end_time", 2.6e-4), ("mass", 5.6e-6), ("velocity", 2500.0))}
X_UNITS = {"displacement": ("mm", "um", "m"), "time": ("s", "ms")}
Y_UNITS = ("N", "kN")
DELIM_KO = {",": "쉼표", "\t": "탭", "whitespace": "공백"}
X_KIND_KO = {"displacement": "변위", "time": "시간"}
VALID_COLOR = "#2563EB"
CUT_COLOR = "#9CA3AF"
REG_COLOR = "#15803D"            # 등록된 곡선(미리보기 파랑과 구분)
REG_CLOUD = "#86A897"
REG_OVERLAY = "#B8BEC7"          # 미리보기 아래 깔리는 등록 곡선(회색 실선)
MAX_REG_CURVES = 200


def _test_short(test_id: str) -> str:
    return {"bending.3point@1": "3점 굽힘", "bending.4point@1": "4점 굽힘",
            "impact.compact@1": "소형 충격", "impact.chit@1": "CHIT 충격"}.get(test_id, test_id)


def draw_trim_preview(fig, x: np.ndarray | None, y: np.ndarray | None, end: int, recommended: int,
                      failure_index: int | None, x_kind: str = "displacement", title: str = "",
                      registered=()) -> None:  # noqa: ANN001 - Sequence[CurveSeries]
    """새 파일(미등록) 미리보기: 유효 구간(0..end) 색 파선, 잘린 구간(end..) 회색 점선, 추천 끝점·파손점.
    케이스에 이미 등록된 곡선이 있으면 회색 실선으로 아래에 깐다(미리보기 선은 정확히 2개)."""
    fig.clear()
    ax = fig.add_subplot(111)
    if x is None or y is None or len(x) == 0:
        empty_axes(ax, "CSV 파일을 고르면 미리보기가 표시됩니다.")
        return
    for i, c in enumerate(tuple(registered)[:MAX_REG_CURVES]):
        ax.plot(c.x, c.y, "-", color=REG_OVERLAY, linewidth=1.0, alpha=0.9, zorder=1,
                label=f"등록됨 {len(registered)}개" if i == 0 else None)
    n = len(x)
    end = max(0, min(int(end), n - 1))
    ax.plot(x[: end + 1], y[: end + 1], "--", color=VALID_COLOR, linewidth=1.9, zorder=3,
            label=f"미리보기(미등록) 0..{end}")
    ax.plot(x[end:], y[end:], ":", color=CUT_COLOR, linewidth=1.3, zorder=2, label=f"잘린 구간 {end}..{n - 1}")
    r = max(0, min(int(recommended), n - 1))
    ax.scatter([x[r]], [y[r]], s=46, marker="D", color="#F59E0B", zorder=5, label=f"추천 끝점 {r}")
    if failure_index is not None and 0 <= failure_index < n:
        ax.scatter([x[failure_index]], [y[failure_index]], s=70, marker="x", color="#DC2626", linewidths=2,
                   zorder=6, label=f"파손(피크) {failure_index}")
    theme.style_axes(ax, grid_axis="both")
    unit = "mm" if x_kind == "displacement" else "s"
    ax.set_xlabel(f"{X_KIND_KO.get(x_kind, x_kind)} [{unit}]")
    ax.set_ylabel("하중 [N]")
    if title:
        ax.set_title(title)
    ax.legend(loc="best", fontsize=7.5)


def draw_registered(fig, curves, title: str = "", message: str = "") -> None:
    """케이스에 등록된 곡선: 1개면 실선, 여러 개면 반복 곡선 묶음(가는 선) + 점별 평균(굵은 선)."""
    fig.clear()
    ax = fig.add_subplot(111)
    if not curves:
        empty_axes(ax, message or "등록된 데이터가 없습니다. 파일을 고르면 미리보기가 표시됩니다.")
        return
    if len(curves) == 1:
        c = curves[0]
        ax.plot(c.x, c.y, "-", color=REG_COLOR, linewidth=1.8, label="등록된 곡선")
    else:
        for i, c in enumerate(curves[:MAX_REG_CURVES]):
            ax.plot(c.x, c.y, "-", color=REG_CLOUD, linewidth=0.7, alpha=0.8,
                    label=f"등록된 곡선 {len(curves)}개" if i == 0 else None)
        xmax = min(float(np.max(c.x)) for c in curves)
        grid = np.linspace(0.0, xmax, 200)
        mean = np.mean([np.interp(grid, c.x, c.y) for c in curves], axis=0)
        ax.plot(grid, mean, "-", color=REG_COLOR, linewidth=2.0, label="점별 평균")
    theme.style_axes(ax, grid_axis="both")
    kind = curves[0].x_kind.value
    ax.set_xlabel(f"{X_KIND_KO.get(kind, kind)} [{curves[0].x_unit}]")
    ax.set_ylabel(f"하중 [{curves[0].y_unit}]")
    if title:
        ax.set_title(title)
    ax.legend(loc="best", fontsize=7.5)


class TestDataPage(QWidget):
    project_changed = Signal()

    __test__ = False                  # pytest 수집 대상 아님(이름이 Test로 시작)

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self.preview = None
        self._mapping_loading = False
        self.view_mode = "empty"                 # 그래프 상태: registered(등록됨) | preview(미등록 미리보기) | empty
        self._registered: tuple = ()

        # ---- 케이스
        self.case_table = theme.Table(["케이스", "시험", "역할", "데이터셋", "종료 시간 [s]", "시험 레시피"],
                                      "케이스가 없습니다. [추가]로 만드세요.")
        self.new_id = QLineEdit()
        self.new_id.setPlaceholderText("새 케이스 ID (예: bend_b_front)")
        self.new_test = QComboBox()
        for t in TESTS:
            self.new_test.addItem(_test_short(t), t)
        self.add_btn = QPushButton("추가")
        self.copy_btn = QPushButton("복제")
        self.delete_btn = QPushButton("삭제")
        theme.set_role("danger", self.delete_btn)
        self.case_message = QLabel("")
        self.case_message.setWordWrap(True)
        theme.muted(self.case_message)

        # ---- 데이터 등록
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("시험 CSV/TXT 파일 (CP949·UTF-8, 쉼표·탭·공백 자동 판독)")
        self.browse_btn = QPushButton("찾아보기...")
        self.browse_btn.setToolTip("파일을 여러 개 고르면(동일 조건 반복 시험) 한 번에 등록합니다.")
        self._sources: list[str] = []           # 등록할 파일(첫 파일로 미리보기)
        self.files_label = QLabel("")
        theme.muted(self.files_label)
        self._shown_path = ""                   # 마지막으로 미리보기를 띄운 파일(같은 경로면 다시 읽지 않음)
        self.sniff_label = QLabel("판독 전")
        theme.set_badge(self.sniff_label, "neutral")
        self.x_col = QComboBox()
        self.y_col = QComboBox()
        self.x_kind = QComboBox()
        for k in ("displacement", "time"):
            self.x_kind.addItem(X_KIND_KO[k], k)
        self.x_unit = QComboBox()
        self.y_unit = QComboBox()
        self.y_unit.addItems(Y_UNITS)
        self.flip_x = QCheckBox("x 부호 반전")
        self.flip_y = QCheckBox("하중 부호 반전")
        self.end_spin = QSpinBox()
        self.end_spin.setRange(0, 0)
        self.end_spin.setEnabled(False)
        self.end_spin.setToolTip("추천 끝점이 기본입니다. 칸에서 바꾸거나 그래프를 클릭해 끝점을 옮길 수 있습니다.")
        self.trim_label = QLabel("")
        self.trim_label.setWordWrap(True)
        self.import_btn = QPushButton("데이터 등록")
        self.import_btn.setToolTip("끝점(기본 = 추천 끝점, 바꿨으면 그 값)까지 잘라 선택 케이스에 등록합니다.")
        theme.set_role("primary", self.import_btn)
        self.import_btn.setEnabled(False)
        self.replace_btn = QPushButton("교체...")      # 등록된 케이스에 새 파일을 미리볼 때만 보인다
        self.replace_btn.setToolTip("기존 등록 곡선을 버리고 새 파일로 바꿉니다(확인 창을 거칩니다).")
        self.replace_btn.setVisible(False)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        self.view_badge = QLabel("")             # 그래프가 등록된 데이터인지 새 파일 미리보기인지
        self.view_badge.setVisible(False)
        self.canvas, self.figure = make_canvas(6, 3.4)
        draw_trim_preview(self.figure, None, None, 0, 0, None)

        cases, cl = theme.card("시험 케이스", "케이스를 고른 뒤 오른쪽에서 시험 데이터를 등록합니다. "
                                          "종료 시간은 등록 때 데이터 끝점으로 자동 계산됩니다.")
        cl.addWidget(self.case_table, 1)
        add_row = QHBoxLayout()
        add_row.setSpacing(6)
        add_row.addWidget(self.new_id, 1)
        add_row.addWidget(self.new_test)
        cl.addLayout(add_row)
        btns = QHBoxLayout()
        for b in (self.add_btn, self.copy_btn, self.delete_btn):
            btns.addWidget(b)
        btns.addStretch(1)
        cl.addLayout(btns)
        cl.addWidget(self.case_message)
        # CHIT 케이스 ↔ 확정 시험 레시피(2단계 확정이 같은 방향 케이스에 자동 연결, 바꿀 때만 여기서)
        self.chit_links = ChitLinkTable(app)
        self.chit_links.setMinimumHeight(120)
        self.chit_title = QLabel("CHIT 케이스 ↔ 시험 레시피(바꿀 때만)")
        self.chit_title.setStyleSheet("font-weight:700;")
        cl.addWidget(self.chit_title)
        cl.addWidget(self.chit_links)
        self.chit_links.linked.connect(lambda _c: self.refresh_cases())

        data, dl = theme.card("시험 데이터 등록", spacing=8)
        frow = QHBoxLayout()
        frow.setSpacing(6)
        frow.addWidget(self.path_edit, 1)
        frow.addWidget(self.browse_btn)
        dl.addLayout(frow)
        dl.addWidget(self.files_label)
        dl.addWidget(self.sniff_label)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        for col, (lab, w) in enumerate((("x 열", self.x_col), ("x 종류", self.x_kind), ("x 단위", self.x_unit))):
            grid.addWidget(QLabel(lab), 0, 2 * col)
            grid.addWidget(w, 0, 2 * col + 1)
        for col, (lab, w) in enumerate((("하중 열", self.y_col), ("하중 단위", self.y_unit))):
            grid.addWidget(QLabel(lab), 1, 2 * col)
            grid.addWidget(w, 1, 2 * col + 1)
        flips = QHBoxLayout()
        flips.addWidget(self.flip_x)
        flips.addWidget(self.flip_y)
        grid.addLayout(flips, 1, 4, 1, 2)
        for c in (1, 3, 5):
            grid.setColumnStretch(c, 1)
        dl.addLayout(grid)
        end_row = QHBoxLayout()
        end_row.setSpacing(8)
        form = QFormLayout()
        form.addRow("끝점(0 기준, 포함)", self.end_spin)
        end_row.addLayout(form)
        end_row.addWidget(self.trim_label, 1)
        end_row.addWidget(self.replace_btn)
        end_row.addWidget(self.import_btn)
        dl.addLayout(end_row)
        dl.addWidget(self.view_badge, 0, Qt.AlignLeft)
        dl.addWidget(self.canvas, 1)
        dl.addWidget(self.message)

        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        self.scatter = ScatterPanel(app)
        scatter_card, sl = theme.card("산포 분석", "동일 조건 반복 시험의 특징량 분포를 맞추고 하한·중앙·상한 대표 커브를 "
                                              "만듭니다. 대표 케이스마다 피팅하면 물성카드가 한 장씩 나옵니다.")
        sl.addWidget(self.scatter, 1)
        self.right_tabs = QTabWidget()
        self.right_tabs.addTab(data, "데이터 등록")
        self.right_tabs.addTab(scatter_card, "산포 분석")
        split.addWidget(cases)
        split.addWidget(self.right_tabs)
        split.setSizes([430, 850])
        lay = theme.page_layout(self)
        lay.addWidget(split, 1)

        self.add_btn.clicked.connect(self.add_case)
        self.copy_btn.clicked.connect(self.copy_case)
        self.delete_btn.clicked.connect(self.delete_case)
        self.browse_btn.clicked.connect(self._browse)
        self.path_edit.editingFinished.connect(self._path_typed)
        self.import_btn.clicked.connect(lambda: self.import_selected())
        self.replace_btn.clicked.connect(self.replace_selected)
        self.end_spin.valueChanged.connect(lambda _v: self._redraw())
        self.canvas.mpl_connect("button_press_event", self._canvas_clicked)
        for w in (self.x_col, self.y_col, self.x_unit, self.y_unit):
            w.activated.connect(lambda _i: self._mapping_changed())
        self.x_kind.activated.connect(lambda _i: self._kind_changed())
        for c in (self.flip_x, self.flip_y):
            c.toggled.connect(lambda _b: self._mapping_changed())
        self.case_table.itemSelectionChanged.connect(self._case_selected)
        self.right_tabs.currentChanged.connect(lambda _i: self._sync_scatter())
        self.scatter.cases_created.connect(self._scatter_cases_created)
        self.refresh_cases()

    # ---------------------------------------------------------------- 케이스
    def refresh_cases(self, select: str | None = None) -> None:
        keep = select or self.case_id()
        try:
            cases = self._app.project_service.load().cases
        except Exception as e:  # noqa: BLE001
            self.case_message.setText(describe_error(e))
            cases = ()
        t = self.case_table
        stale = self._stale_cases()
        t.blockSignals(True)
        t.setRowCount(len(cases))
        for r, c in enumerate(cases):
            end_t = dict(c.load).get("end_time")
            owner = self.shared_from(c.case_id)
            data = f"원본 데이터 공유({owner})" if owner else (c.dataset_id or "")[:16] or "없음"
            vals = (c.case_id, _test_short(c.test_id), "피팅" if c.role == "fit" else "검증",
                    data, "" if end_t is None else f"{end_t:.4g}",
                    recipe_status(c, stale))
            for col, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if col == 0:
                    it.setData(Qt.UserRole, c.test_id)
                if col == 3 and owner:
                    it.setToolTip(f"{owner}의 시험 데이터({c.dataset_id})를 그대로 씁니다(케이스 복제). 이 케이스에 "
                                  "데이터를 등록하면 원본과 분리된 새 데이터셋을 만듭니다.")
                    it.setForeground(QColor("#b26a00"))
                t.setItem(r, col, it)
        t.blockSignals(False)
        hh = t.horizontalHeader()
        for col, w in ((0, 110), (1, 70), (2, 48), (3, 96), (4, 78), (5, 170)):
            hh.resizeSection(col, w)
        self.chit_links.refresh()
        show = bool(self.chit_links.chit_cases())
        self.chit_links.setVisible(show)
        self.chit_title.setVisible(show)
        row = next((r for r in range(t.rowCount()) if t.item(r, 0).text() == keep), 0 if cases else -1)
        if row >= 0:
            t.selectRow(row)

    def shared_from(self, case_id: str) -> str | None:
        """복제로 다른 케이스 데이터셋을 공유 중이면 원본 케이스 ID."""
        fn = getattr(self._app.project_service, "dataset_shared_from", None)
        try:
            return fn(case_id) if fn is not None else None
        except Exception:  # noqa: BLE001 - 표시는 보조
            return None

    def _stale_cases(self) -> set[str]:
        out: set[str] = set()
        for svc in (getattr(self._app, "rig_recipes", None), getattr(self._app, "bend_recipes", None)):
            try:
                out |= set(svc.stale_cases()) if svc is not None else set()
            except Exception:  # noqa: BLE001 - 상태 표시는 보조
                pass
        return out

    def case_id(self) -> str | None:
        r = self.case_table.currentRow()
        if r < 0 or self.case_table.item(r, 0) is None:
            return None
        return self.case_table.item(r, 0).text()

    def select_case(self, case_id: str) -> None:
        self.refresh_cases(case_id)

    def _case_test(self) -> str:
        r = self.case_table.currentRow()
        it = self.case_table.item(r, 0) if r >= 0 else None
        return str(it.data(Qt.UserRole)) if it is not None else ""

    def _case_selected(self) -> None:
        """케이스 클릭: 등록된 데이터가 있으면 그것을, 없으면 고른 파일 미리보기(미등록)를 보여 준다."""
        cid = self.case_id()
        self.show_registered(cid)
        if self.path_edit.text().strip():       # 아직 등록 안 한 파일이 있으면 그 미리보기(등록 곡선 위에 겹침)
            self.load_preview()
        self._sync_scatter()

    def show_registered(self, case_id: str | None) -> bool:
        """케이스에 등록된 곡선을 그린다(등록됨 배지). 데이터셋이 없으면 False(그래프는 빈 상태)."""
        curves: tuple = ()
        if case_id:
            try:
                curves = tuple(self._app.project_service.dataset_curves(case_id))
            except Exception:  # noqa: BLE001 - 데이터셋 없음 = 미등록
                curves = ()
        self._registered = curves
        self.view_mode = "registered" if curves else "empty"
        self.end_spin.setEnabled(False)
        self._sync_buttons(False)
        self.trim_label.setText("")
        if not self.path_edit.text().strip():   # 내려놓은 파일의 판독 결과가 남아 보이지 않게
            self.sniff_label.setText("판독 전")
            theme.set_badge(self.sniff_label, "neutral")
        self._redraw()
        return bool(curves)

    def _sync_buttons(self, can_import: bool) -> None:
        """등록된 케이스면 기본 동작이 [이 케이스에 추가], 교체는 [교체...](확인 창)."""
        has = bool(self._registered)
        self.import_btn.setText("이 케이스에 추가" if has and can_import else "데이터 등록")
        self.import_btn.setEnabled(can_import)
        self.replace_btn.setVisible(has and can_import)

    def _set_view_badge(self, text: str, kind: str) -> None:
        self.view_badge.setText(text)
        self.view_badge.setVisible(bool(text))
        theme.set_badge(self.view_badge, kind)

    def _sync_scatter(self) -> None:
        """산포 분석 탭이 보일 때만 선택 케이스로 분석(200개 곡선도 탭 전환 때 한 번)."""
        if self.right_tabs.currentIndex() == 1:
            self.scatter.set_case(self.case_id())

    def show_scatter(self) -> None:
        self.right_tabs.setCurrentIndex(1)

    def _scatter_cases_created(self, first: str) -> None:
        self.refresh_cases(self.scatter.case_id or first)
        self.project_changed.emit()

    def add_case(self) -> None:
        cid = self.new_id.text().strip()
        test = str(self.new_test.currentData())
        try:
            m = self._app.project_service.load()
            spec = m.specimens[0].specimen_id if m.specimens else "spec_a"
            chit = test == "impact.chit@1"
            load = _LOAD_DEFAULTS["chit" if chit else "impact" if test.startswith("impact") else "bending"]
            side = self._chit_default_side() if chit else "front"
            self._app.project_service.add_case(CaseSpec(cid, spec, test, _JIG_BY_TEST[test],  # type: ignore[arg-type]
                                                        side, None, "fit", load))
            note = self._app.project_service.recipe_joins_note()
            if chit:
                note += self._link_only_recipe(cid)
        except Exception as e:  # noqa: BLE001
            self.case_message.setText(describe_error(e))
            return
        self.case_message.setText(f"케이스 {cid}를 추가했습니다.{note}")
        self.new_id.clear()
        self.refresh_cases(cid)
        self.project_changed.emit()

    def _chit_default_side(self) -> str:
        """새 chit 케이스 방향: 프로젝트의 확정 CHIT 레시피 방향이 하나로 정해지면 그 방향, 아니면 rear."""
        recipes = getattr(self._app, "rig_recipes", None)
        try:
            sides = recipes.confirmed_sides() if recipes is not None else set()
        except Exception:  # noqa: BLE001 - 기본값으로 진행
            sides = set()
        return next(iter(sides)) if len(sides) == 1 else "rear"

    def _link_only_recipe(self, cid: str) -> str:
        """확정 시험 레시피가 하나뿐이면 새 chit 케이스를 그 최신 확정본에 연결한다(여럿이면 안내만)."""
        recipes = getattr(self._app, "rig_recipes", None)
        done = [r for r in (recipes.list() if recipes is not None else ()) if r.latest_hash]
        if len(done) != 1:
            return " 소형충격 탭에서 시험 레시피를 연결하세요."
        self._app.project_service.link_rig_recipe([cid], done[0].recipe_id, done[0].latest_hash)
        return f" 시험 레시피 {done[0].recipe_id}에 연결했습니다."

    def copy_case(self) -> None:
        src = self.case_id()
        new = self.new_id.text().strip() or (f"{src}_copy" if src else "")
        if not src:
            self.case_message.setText("복제할 케이스를 고르세요.")
            return
        try:
            self._app.project_service.copy_case(src, new, join_stages=True)
        except Exception as e:  # noqa: BLE001
            self.case_message.setText(describe_error(e))
            return
        note = self._app.project_service.recipe_joins_note()
        self.case_message.setText(f"{src} → {new} 복제(데이터셋 공유).{note}")
        self.new_id.clear()
        self.refresh_cases(new)
        self.project_changed.emit()

    def delete_case(self) -> None:
        cid = self.case_id()
        if not cid:
            return
        try:
            self._app.project_service.delete_case(cid)
        except Exception as e:  # noqa: BLE001
            self.case_message.setText(describe_error(e))
            return
        self.case_message.setText(f"케이스 {cid}를 삭제했습니다(데이터셋 파일은 남습니다)."
                                  + self._app.project_service.recipe_refs_note())
        self.refresh_cases()
        self.project_changed.emit()

    # ---------------------------------------------------------------- 데이터
    def _browse(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "시험 데이터 선택(여러 개 가능)", str(self._app.project_root),
                                                "표 데이터 (*.csv *.txt *.dat);;모든 파일 (*)")
        if paths:
            self.set_sources(paths)

    def _path_typed(self) -> None:
        src = self.path_edit.text().strip()
        if src and src != self._shown_path:
            self._set_files([src])
            self.load_preview()

    def set_source(self, path: str) -> bool:
        """파일 선택 = 미리보기 자동 표시(추천 끝점이 기본 끝점)."""
        return self.set_sources([str(path)])

    def set_sources(self, paths) -> bool:  # noqa: ANN001 - Sequence[str | Path]
        """여러 파일 선택: 첫 파일로 미리보기, 등록은 전부(파일마다 추천 끝점)."""
        self._set_files([str(p) for p in sorted(paths, key=lambda p: str(p))])
        self.path_edit.setText(self._sources[0] if self._sources else "")
        return self.load_preview()

    def _set_files(self, paths: list[str]) -> None:
        self._sources = paths
        n = len(paths)
        self.files_label.setText("" if n <= 1 else
                                 f"파일 {n}개 선택 · 첫 파일로 미리보기 · 매핑은 모두 같게, 끝점은 파일마다 추천 끝점")

    def _canvas_clicked(self, event) -> None:  # noqa: ANN001 - matplotlib MouseEvent
        """그래프 클릭 → 가장 가까운 점(유효 범위 안)으로 끝점을 옮긴다."""
        pv = self.preview
        if pv is None or pv.trim is None or event.inaxes is None or event.xdata is None or not self.end_spin.isEnabled():
            return
        hi = self.end_spin.maximum()
        xs = np.asarray(pv.x[: hi + 1], dtype=float)
        if xs.size == 0:
            return
        self.set_end(int(np.argmin(np.abs(xs - float(event.xdata)))))

    def set_end(self, index: int) -> None:
        """끝점 변경(그래프 클릭·시험용 공개 진입점). 범위 밖이면 가장 가까운 끝으로."""
        self.end_spin.setValue(max(self.end_spin.minimum(), min(self.end_spin.maximum(), int(index))))

    def mapping(self) -> TableMapping | None:
        if self.x_col.count() == 0 or self.y_col.count() == 0:
            return None
        return TableMapping(self.x_col.currentText(), self.y_col.currentText(), str(self.x_kind.currentData()),
                            self.x_unit.currentText(), self.y_unit.currentText(),
                            sign_x=-1.0 if self.flip_x.isChecked() else 1.0,
                            sign_y=-1.0 if self.flip_y.isChecked() else 1.0)

    def load_preview(self, mapping: TableMapping | None = None) -> bool:
        src = self.path_edit.text().strip()
        if not src:
            self.message.setText("파일을 고르세요.")
            return False
        self._shown_path = src
        try:
            pv = self._app.project_service.preview_table(Path(src), mapping, self.case_id())
        except Exception as e:  # noqa: BLE001
            self.preview = None
            self.message.setText(describe_error(e))
            self._sync_buttons(False)
            self._redraw()
            return False
        self.preview = pv
        self.view_mode = "preview"
        sn = pv.sniff
        self.sniff_label.setText(f"인코딩 {sn.encoding.upper()} · 구분자 {DELIM_KO.get(sn.delimiter, sn.delimiter)} · "
                                 f"{sn.data.shape[0]}행 × {sn.data.shape[1]}열 · 건너뛴 줄 {sn.skipped_lines}"
                                 + (" · endcurve에서 멈춤" if sn.stopped_at_endcurve else ""))
        theme.set_badge(self.sniff_label, "info")
        self._fill_mapping(pv)
        if pv.trim is not None:
            self.end_spin.blockSignals(True)
            self.end_spin.setRange(2, max(2, pv.trim.recommended_end_index))
            self.end_spin.setValue(pv.trim.recommended_end_index)
            self.end_spin.blockSignals(False)
        self.end_spin.setEnabled(pv.trim is not None and len(self._sources) <= 1)
        self._sync_buttons(pv.trim is not None and self.case_id() is not None)
        errs = [i for i in pv.issues if i.severity == "error"]
        self.message.setText("; ".join(f"{i.path}: {i.message}" for i in pv.issues) if pv.issues else
                             "판독 완료. 끝점은 추천 끝점이 기본입니다(칸이나 그래프 클릭으로 조정). "
                             f"열·단위·부호를 확인하고 [{self.import_btn.text()}]을 누르세요.")
        theme.set_tone(self.message, "danger" if errs else "")
        self._redraw()
        return True

    def _fill_mapping(self, pv) -> None:  # noqa: ANN001
        self._mapping_loading = True
        try:
            header = list(pv.sniff.header)
            mp = pv.mapping
            for combo in (self.x_col, self.y_col):
                combo.clear()
                combo.addItems(header)
            if mp is not None:
                self.x_col.setCurrentText(mp.x_column)
                self.y_col.setCurrentText(mp.y_column)
                self.x_kind.setCurrentIndex(self.x_kind.findData(mp.x_kind))
                self._fill_x_units(mp.x_kind, mp.x_unit)
                if self.y_unit.findText(mp.y_unit) < 0:
                    self.y_unit.addItem(mp.y_unit)
                self.y_unit.setCurrentText(mp.y_unit)
                self.flip_x.setChecked(mp.sign_x < 0)
                self.flip_y.setChecked(mp.sign_y < 0)
            else:
                self._fill_x_units(str(self.x_kind.currentData()), None)
        finally:
            self._mapping_loading = False

    def _fill_x_units(self, kind: str, unit: str | None) -> None:
        self.x_unit.clear()
        self.x_unit.addItems(X_UNITS.get(kind, ()))
        if unit:
            if self.x_unit.findText(unit) < 0:
                self.x_unit.addItem(unit)
            self.x_unit.setCurrentText(unit)

    def _kind_changed(self) -> None:
        self._fill_x_units(str(self.x_kind.currentData()), None)
        self._mapping_changed()

    def _mapping_changed(self) -> None:
        if self._mapping_loading or self.preview is None:
            return
        self.load_preview(self.mapping())

    def _redraw(self) -> None:
        cid = self.case_id() or ""
        if self.view_mode != "preview":
            curves = self._registered if self.view_mode == "registered" else ()
            ds = ""
            if curves:
                case = self._app.project_service.load().case(cid)
                ds = (case.dataset_id or "")[:16] if case is not None else ""
                self._set_view_badge(f"등록됨 · {cid} · 곡선 {len(curves)}개 · 데이터셋 {ds}", "success")
                self.message.setText("이 케이스에 등록된 데이터입니다. 새 파일을 고르면 미리보기(미등록)로 바뀝니다.")
                theme.set_tone(self.message, "")
            else:
                self._set_view_badge(f"미등록 · {cid}" if cid else "", "neutral")
            draw_registered(self.figure, curves, f"{cid} · 등록된 데이터" if curves else "")
            self.canvas.draw_idle()
            return
        pv = self.preview
        name = Path(self.path_edit.text()).name
        reg = f" · 등록됨 {len(self._registered)}개 위에 겹침" if self._registered else ""
        self._set_view_badge(f"미리보기 · 미등록 · {name} → {cid}{reg}", "warning")
        if pv is None or pv.trim is None:
            draw_trim_preview(self.figure, None, None, 0, 0, None)
            self.trim_label.setText("")
        else:
            tr = pv.trim
            end = self.end_spin.value()
            kind = pv.mapping.x_kind if pv.mapping is not None else "displacement"
            fail = tr.failure_index if end >= tr.recommended_end_index else None
            draw_trim_preview(self.figure, pv.x, pv.y, end, tr.recommended_end_index, fail, kind,
                              f"미리보기(미등록) · {name} → {cid}", self._registered)
            obs = {True: "관측됨", False: "없음", None: "판정 불가"}[tr.failure_observed]
            self.trim_label.setText(f"원본 {tr.n_raw}점 · 추천 끝점 {tr.recommended_end_index} · 선택 {end} "
                                    f"(잘림 {tr.n_raw - 1 - end}점) · 파손(추천 끝점 기준) {obs}")
        self.canvas.draw_idle()

    def _confirm_replace(self, cid: str, n_old: int) -> bool:
        """교체 확인(시험에서 바꿔 끼운다)."""
        ans = QMessageBox.question(self, "등록 데이터 교체",
                                   f"{cid}에 등록된 곡선 {n_old}개를 새 파일로 바꿉니다. 계속할까요?\n"
                                   "(이전 데이터셋 파일은 프로젝트에 남습니다.)",
                                   QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        return ans == QMessageBox.Yes

    def replace_selected(self) -> None:
        cid = self.case_id()
        if cid and self._registered and not self._confirm_replace(cid, len(self._registered)):
            self.message.setText("교체를 취소했습니다.")
            theme.set_tone(self.message, "")
            return
        self.import_selected(append=False)

    def import_selected(self, append: bool | None = None) -> None:
        """기본: 등록된 케이스면 기존 곡선에 추가, 아니면 새로 등록. append=False = 교체(확인은 호출자)."""
        if append is None:
            append = bool(self._registered)
        n_old = len(self._registered)
        cid = self.case_id()
        owner = self.shared_from(cid) if cid else None
        if owner:                  # 원본 데이터 공유 중: 덧붙이지 않고 이 케이스용 새 데이터셋(서비스도 같은 규칙)
            append, n_old = False, 0
        mp = self.mapping()
        src = self.path_edit.text().strip()
        if not (cid and mp and src):
            self.message.setText("케이스·파일·매핑을 확인하세요.")
            return
        many = len(self._sources) > 1
        try:
            if many:
                obs = self._app.project_service.import_table([Path(p) for p in self._sources], mp, cid,
                                                             append=append)
            else:
                obs = self._app.project_service.import_table([Path(src)], mp, cid, [self.end_spin.value()],
                                                             append=append)
            end_t = dict(self._app.project_service.load().case(cid).load).get("end_time")
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            theme.set_tone(self.message, "danger")
            return
        ends = f"파일 {len(self._sources)}개(추천 끝점)" if many else f"끝점 {self.end_spin.value()}"
        how = (f"추가(기존 {n_old}개 + 새 {len(self._sources) if many else 1}개)" if append and n_old else
               f"교체(기존 {n_old}개)" if n_old else
               f"새 데이터셋 등록({owner}와 공유하던 데이터에서 분리)" if owner else "등록")
        self.message.setText(f"{how} 완료: {cid} ← 데이터셋 {obs.dataset_id[:16]} · {ends} · 파손 관측 "
                             f"{'예' if obs.failure_observed else '아니오'} · 해석 종료 시간 {end_t:.4g} s"
                             + (" · [산포 분석] 탭에서 대표 커브를 만들 수 있습니다." if many else ""))
        theme.set_tone(self.message, "success")
        msg = self.message.text()
        self.path_edit.clear()                   # 등록한 파일은 내려놓는다(다른 케이스 클릭 때 다시 겹치지 않게)
        self._set_files([])
        self._shown_path = ""
        self.preview = None
        self.refresh_cases(cid)
        self.show_registered(cid)
        self.message.setText(msg)
        theme.set_tone(self.message, "success")
        self.project_changed.emit()


__all__ = ["TestDataPage", "draw_registered", "draw_trim_preview"]
