"""시험 케이스·데이터 탭: 2. 모델 케이스별 하중에서 만든 케이스 목록에 시험 CSV 등록(할당)(인코딩·구분자 자동 판독, 열·단위·부호 매핑,
추천 끝점이 기본 끝점·스핀박스/그래프 클릭으로 조정), 파일을 고르면 자동 미리보기(유효 구간 실선·잘린 구간
점선·파손점·추천 끝점), [데이터 등록]. 여러 파일(동일 조건 반복 시험)은 한 번에 골라 같은 매핑으로 등록하며
끝점은 파일마다 추천 끝점을 쓴다. 오른쪽 [산포 분석] 탭은 반복 곡선의 분포 맞춤·분위 대표 케이스(scatter_panel).

판독·변환·끝점·파손 판정은 `ProjectService.preview_table`/`import_table`(application/curve_table)이 한다.
이 화면은 그 결과를 보여 주고 사용자가 고른 매핑·끝점을 넘길 뿐이다.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PySide6.QtCore import QModelIndex, QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox, QSplitter,
                               QStyleOptionViewItem, QTableWidgetItem, QTabWidget, QWidget)

from ap_pkg_matfit.application.curve_table import TableMapping, without_toe
from ap_pkg_matfit.application.example_loads import ExampleInfo, answer_guide, answer_text, filled_text
from ap_pkg_matfit.application.matnexus_curves import write_tables
from ap_pkg_matfit.domain.curves import CurveSeries
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import COMPRESSION_TESTS, TAPE_TESTS, is_specimen
from ap_pkg_matfit.domain.record_axis import MIN_POINTS, AxisRows
from ap_pkg_matfit.domain.test_kinds import TAPE_SHEAR, TEST_KINDS
from ap_pkg_matfit.domain.toe import Toe
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.pages.combo_tabs import package_makeup
from ap_pkg_matfit.ui.pages.matnexus_curves_dialog import MatNexusCurvesDialog
from ap_pkg_matfit.ui.pages.recipe_steps import case_status, combo_target, needs_confirm, stale_cases, status_display
from ap_pkg_matfit.ui.pages.scatter_panel import ScatterPanel
from ap_pkg_matfit.ui.pages.test_panel import FitTable
from ap_pkg_matfit.ui.view_models import describe_error
from ap_pkg_matfit.ui.widgets import empty_axes, make_canvas

# 시험 표시 이름은 시험 종류 설명서(TEST_KINDS)에서 읽는다. 새 케이스·하중은 2. 모델 > 케이스별 하중이 만든다
# (종료 시간은 데이터 등록 때 자동 계산된다).
X_UNITS = {"displacement": ("mm", "um", "m"), "time": ("s", "ms", "us")}
UNIT_KO = {"us": "µs"}           # 화면 글(없으면 이름 그대로)
Y_UNITS = ("N", "kN")
DELIM_KO = {",": "쉼표", ";": "세미콜론", "\t": "탭", "|": "세로줄(|)", "whitespace": "공백"}
X_KIND_KO = {"displacement": "변위", "time": "시간"}
VALID_COLOR = "#2563EB"
CUT_COLOR = "#9CA3AF"
REG_COLOR = "#15803D"            # 등록된 곡선(미리보기 파랑과 구분)
REG_CLOUD = "#86A897"
REG_OVERLAY = "#B8BEC7"          # 미리보기 아래 깔리는 등록 곡선(회색 실선)
MAX_REG_CURVES = 200


def _test_short(test_id: str) -> str:
    k = TEST_KINDS.get(test_id)
    return k.label if k is not None else test_id


def _impact_record(test_id: str) -> bool:
    """충격 기록을 넣는 시험인가(테이프 고속): 끝점을 기록 끝까지 옮길 수 있고, 하중의 가장 큰 점을 파손으로 보지 않는다."""
    k = TEST_KINDS.get(test_id)
    return k is not None and k.impact_record


def _shows_failure(test_id: str) -> bool:
    """데이터 미리보기·등록 글에 파손(하중 최고점 뒤 급락)을 보이는 시험인가: 충격 기록(하중이 늘 0으로 돌아온다)과 파손이 없는
    시험(`TestKind.shows_failure`, 압축)은 보이지 않는다."""
    k = TEST_KINDS.get(test_id)
    return k is None or (k.shows_failure and not k.impact_record)


def draw_trim_preview(fig, x: np.ndarray | None, y: np.ndarray | None, end: int, recommended: int,
                      failure_index: int | None, x_kind: str = "displacement", title: str = "",
                      registered=(), axis: AxisRows | None = None,  # noqa: ANN001 - Sequence[CurveSeries]
                      without: CurveSeries | None = None, shift: float = 0.0) -> None:
    """새 파일(미등록) 미리보기: 쓸 점(`axis`, end까지) 색 파선, 버린 구간 회색 점선, 추천 끝점·파손점. 중간이나 앞에서 뺀 행이 있으면
    회색 점선은 기록 전체를 그린다. `without` = 처음 휜 구간을 없앤 곡선(0점을 `shift`만큼 옮김): 색 파선이 이 곡선이 되고 회색 점선은
    기록 전체를 원래 자리에 그린다.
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
    if axis is None:
        used_x, used_y, whole = x[: end + 1], y[: end + 1], False
    else:
        keep = axis.rows <= end
        used_x, used_y = axis.x[keep], axis.y[keep]
        whole = bool(axis.other_runs or axis.back)
    if without is not None:
        used_x, used_y, whole = without.x, without.y, True
    ax.plot(used_x, used_y, "--", color=VALID_COLOR, linewidth=1.9, zorder=3, label=f"미리보기(미등록) 0..{end}")
    cut = 0 if whole else end
    ax.plot(x[cut:], y[cut:], ":", color=CUT_COLOR, linewidth=1.3, zorder=2,
            label="원본 기록" if whole else f"버린 구간 {end}..{n - 1}")
    r = max(0, min(int(recommended), n - 1))
    ax.scatter([x[r] - shift], [y[r]], s=46, marker="D", color="#F59E0B", zorder=5, label=f"추천 끝점 {r}")
    if failure_index is not None and 0 <= failure_index < n:
        ax.scatter([x[failure_index] - shift], [y[failure_index]], s=70, marker="x", color="#DC2626", linewidths=2,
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


CASES_EMPTY = "케이스가 없습니다. 2. 모델 > 시험 탭 > 케이스별 하중에서 [하중 추가]로 만드세요."
CASE_COLUMNS = ("케이스", "시험", "역할", "시험 데이터", "종료 시간 [s]", "시험 레시피")
CASE_HEADS = ("케이스", "시험", "역할", "시험 데이터", "종료\n시간 [s]", "시험 레시피")    # 머리글(좁은 열은 두 줄)
C_CASE, C_TEST, C_ROLE, C_DATA, C_END, C_RECIPE = range(len(CASE_COLUMNS))
# 1280 창에서 가로 스크롤 없음(긴 상태 글은 툴팁과 표 아래 상태 줄). 산포 분석 탭(넓은 오른쪽)에서도 상태 열이 남는다.
CASE_CAPS = {C_CASE: 110, C_TEST: 82, C_ROLE: 56, C_DATA: 80, C_END: 70}
TAPE_CAPS = {**CASE_CAPS, C_TEST: 98, C_DATA: 92, C_END: 84}     # 테이프·압축 시편의 케이스가 있을 때(시험 이름·종료 시간이 길다)
SHEAR_CAPS = {**TAPE_CAPS, C_TEST: 126}         # "테이프 고속 전단"이 잘려 "테이프 고속"과 헷갈리지 않게
ROLES = (("fit", "피팅"), ("validation", "검증"))
ROLE_TIP = ("피팅 = 4. 해석 계획 › 최적화의 단계가 맞추는 케이스, 검증 = 맞춘 물성을 확인만 하는 케이스(가상검증은 역할과 "
            "관계없이 케이스를 고릅니다). 칸을 더블클릭하거나 F2로 고르면 바로 저장합니다.")
JUMP_TEXT = "2. 모델 탭에서 확정"
JUMP_TIP = "2. 모델 › 그 시험 탭 › {noun}별 확정 현황에서 이 케이스의 {noun}별 시험 모델(시험 레시피 × {noun}) 칸을 고릅니다."
SPLIT = (660, 590)           # 왼쪽 케이스 표·오른쪽 데이터 등록 폭(산포 분석 탭은 오른쪽 최소 폭만큼 넓어진다)


class _RoleDelegate(theme.NumericDelegate):
    """역할 칸 편집기 = 피팅/검증 콤보(F2·더블클릭, 화살표로 고르고 Enter). 다른 칸은 테마 표 그대로."""

    def createEditor(self, parent: QWidget, option: QStyleOptionViewItem, index: QModelIndex) -> QWidget:  # noqa: N802
        if index.column() != C_ROLE:
            return super().createEditor(parent, option, index)
        cb = QComboBox(parent)
        for key, label in ROLES:
            cb.addItem(label, key)
        return cb

    def setEditorData(self, editor: QWidget, index: QModelIndex) -> None:  # noqa: N802
        if index.column() == C_ROLE and isinstance(editor, QComboBox):
            editor.setCurrentIndex(max(editor.findData(index.data(Qt.UserRole)), 0))
            return
        super().setEditorData(editor, index)

    def setModelData(self, editor: QWidget, model, index: QModelIndex) -> None:  # noqa: N802, ANN001
        if index.column() == C_ROLE and isinstance(editor, QComboBox):
            model.setData(index, editor.currentData(), Qt.UserRole)
            model.setData(index, editor.currentText(), Qt.DisplayRole)
            return
        super().setModelData(editor, model, index)

    def updateEditorGeometry(self, editor: QWidget, option: QStyleOptionViewItem,  # noqa: N802
                             index: QModelIndex) -> None:
        if index.column() == C_ROLE:
            editor.setGeometry(option.rect)          # 칸 전체(글 여백 안쪽이면 콤보가 잘린다)
            return
        super().updateEditorGeometry(editor, option, index)


class _CurrentPageTabs(QTabWidget):
    """오른쪽 탭: 최소 폭 = 지금 탭 페이지의 최소 폭. 숨은 산포 분석 탭의 넓은 최소 폭이 데이터 등록 때 왼쪽 케이스 표를
    좁히지 않게 한다(탭을 바꾸면 나눔이 그 탭의 최소 폭을 다시 지킨다)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.currentChanged.connect(lambda _i: self.updateGeometry())

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt 이름)
        base = super().minimumSizeHint()
        page = self.currentWidget()
        if page is None:
            return base
        widest = max((self.widget(i).minimumSizeHint().width() for i in range(self.count())), default=0)
        frame = max(base.width() - widest, 0)
        return QSize(max(page.minimumSizeHint().width() + frame, self.tabBar().minimumSizeHint().width()),
                     base.height())


class _WrapLabel(QLabel):
    """여러 줄로 나뉜 글의 높이를 최소 높이로 알리는 이름표: 낮은 창에서 위의 그래프와 겹치지 않고 화면이 스크롤된다."""

    def __init__(self) -> None:
        super().__init__("")
        self.setWordWrap(True)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt 이름)
        s = super().minimumSizeHint()
        return QSize(s.width(), max(s.height(), self.heightForWidth(self.width())))

    def resizeEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt 이름)
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.updateGeometry()


class TestDataPage(QWidget):
    project_changed = Signal()
    combo_requested = Signal(str, str, str)     # [2단계에서 확정]: 시험 ID, 시험 레시피(방법) ID, PKG ID

    __test__ = False                  # pytest 수집 대상 아님(이름이 Test로 시작)

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self.preview = None
        self._mapping_loading = False
        self.view_mode = "empty"                 # 그래프 상태: registered(등록됨) | preview(미등록 미리보기) | empty
        self._registered: tuple = ()
        self._example: ExampleInfo | None = None        # 고른 케이스의 데이터가 예제 데이터면 그 정답

        # ---- 케이스
        # 케이스(하중 조건) 추가·삭제는 2. 모델 > 시험 탭 > 케이스별 하중에서 한다. 여기는 그 목록에 데이터를 할당한다.
        self.case_table = FitTable(CASE_HEADS, CASES_EMPTY)
        # 역할 칸만 편집(피팅/검증 콤보: F2·더블클릭·고른 칸 클릭), 다른 칸은 읽기(항목 플래그)
        self.case_table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                        | QAbstractItemView.SelectedClicked)
        self.case_table.setItemDelegate(_RoleDelegate(self.case_table))
        self.case_table.set_caps(CASE_CAPS)
        self._filling = False
        self._status: dict[str, str] = {}                       # 케이스 → 시험 레시피 상태 글(case_status)
        self._cases: dict[str, object] = {}                     # 케이스 → CaseSpec(표에 보인 것)
        self._load_gap: tuple[str, str] | None = None           # 하중을 맞추지 못한 등록의 (케이스, 등록 완료 글)
        self._target: tuple[str, str, str] | None = None        # 고른 케이스의 (시험, 방법, PKG): [2단계에서 확정]
        # 고른 케이스의 시험 레시피 상태(긴 조합 ID도 다 보이게) + 미확정·재확정 필요면 [2단계에서 확정]
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.jump_btn = QPushButton(JUMP_TEXT)
        self.jump_btn.setToolTip(JUMP_TIP.format(noun="PKG"))
        self.jump_btn.setVisible(False)
        self.case_message = QLabel("")
        self.case_message.setWordWrap(True)
        theme.muted(self.case_message)

        # ---- 데이터 등록
        self.note_label = QLabel("")            # 고른 케이스의 시험에 어떤 하중·변위를 넣는지(시험 종류의 `data_note`)
        self.note_label.setWordWrap(True)
        theme.muted(self.note_label)
        self.note_label.setVisible(False)
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("시험 CSV/TXT 파일 (CP949·UTF-8, 쉼표·탭·공백 자동 인식)")
        self.browse_btn = QPushButton("찾아보기...")
        self.browse_btn.setToolTip("파일을 여러 개 고르면(동일 조건 반복 시험) 한 번에 등록합니다.")
        self.matnexus_btn = QPushButton("MatNexus에서 가져오기…")
        self.matnexus_btn.setEnabled(False)
        self._matnexus = getattr(app, "matnexus_curves", None)
        self._matnexus_files: TemporaryDirectory[str] | None = None      # 받은 곡선을 적은 표 파일(등록하면 프로젝트에 사본이 남는다)
        self.run_dialog = lambda dlg: dlg.exec()
        self.example_btn = QPushButton("예제 데이터 넣기")     # 실제 시험 데이터가 없는 케이스에서만 보인다
        self.example_btn.setToolTip("기능을 시험해 볼 가상 시험 데이터를 이 케이스의 하중(속도·질량)으로 만들어 넣습니다. 실제 시험값이 "
                                    "아니며, 실제 파일을 등록하면 지워집니다.")
        self.example_btn.setVisible(False)
        self._sources: list[str] = []           # 등록할 파일(첫 파일로 미리보기)
        self.files_label = QLabel("")
        theme.muted(self.files_label)
        self._shown_path = ""                   # 마지막으로 미리보기를 띄운 파일(같은 경로면 다시 읽지 않음)
        self.sniff_label = QLabel("읽기 전")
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
        self.toe_box = QCheckBox("처음 휜 구간 보정")     # 굽힘 데이터를 미리볼 때만 보인다(TestKind.toe)
        self.toe_box.setToolTip("시편이 자리 잡는 동안 하중이 휘어 오르는 앞부분을 곡선마다 찾아 없앱니다. 곧게 오르는 구간의 직선을 하중 0까지 "
                                "늘려 만나는 변위를 새 0점으로 삼습니다. 해석 곡선은 처음부터 곧은데 시험만 휠 때 켜세요. "
                                "원본 파일은 그대로 보관합니다.")
        self.toe_label = QLabel("")
        self.toe_label.setWordWrap(True)
        theme.muted(self.toe_label)
        self._toe: Toe | None = None                  # 미리보는 파일에서 찾은 휜 구간(볼 시험이 아니면 None)
        self.import_btn = QPushButton("데이터 등록")
        self.import_btn.setToolTip("끝점(기본 = 추천 끝점, 바꿨으면 그 값)까지 잘라 선택 케이스에 등록합니다.")
        theme.set_role("primary", self.import_btn)
        self.import_btn.setEnabled(False)
        self.replace_btn = QPushButton("교체...")      # 등록된 케이스에 새 파일을 미리볼 때만 보인다
        self.replace_btn.setToolTip("기존 등록 곡선을 버리고 새 파일로 바꿉니다(확인 창을 거칩니다).")
        self.replace_btn.setVisible(False)
        self.message = _WrapLabel()
        theme.muted(self.message)
        self.view_badge = QLabel("")             # 그래프가 등록된 데이터인지 새 파일 미리보기인지
        theme.set_badge(self.view_badge, "neutral")     # 만들 때 배지로 둬야 처음 보일 때부터 안쪽 여백이 있다
        self.view_badge.setVisible(False)
        self.canvas, self.figure = make_canvas(6, 3.4)
        draw_trim_preview(self.figure, None, None, 0, 0, None)

        cases, cl = theme.card("시험 케이스", "2. 모델 > 시험 탭 > 케이스별 하중에서 만든 케이스입니다. 케이스를 고른 뒤 "
                                          "오른쪽에서 시험 데이터를 등록(할당)합니다. 종료 시간은 등록 때 데이터 끝점으로 "
                                          "자동 계산됩니다.")
        cl.addWidget(self.case_table, 1)
        srow = QHBoxLayout()
        srow.setSpacing(8)
        srow.addWidget(self.status_label, 1)
        srow.addWidget(self.jump_btn, 0, Qt.AlignTop)
        cl.addLayout(srow)
        cl.addWidget(self.case_message)

        data, dl = theme.card("시험 데이터 등록", spacing=8)
        dl.addWidget(self.note_label)
        frow = QHBoxLayout()
        frow.setSpacing(6)
        frow.addWidget(self.path_edit, 1)
        frow.addWidget(self.browse_btn)
        frow.addWidget(self.matnexus_btn)
        frow.addWidget(self.example_btn)
        dl.addLayout(frow)
        dl.addWidget(self.files_label)
        dl.addWidget(self.sniff_label)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        for col, (lab, w) in enumerate((("x 열", self.x_col), ("가로축(변위·시간)", self.x_kind), ("x 단위", self.x_unit))):
            grid.addWidget(QLabel(lab), 0, 2 * col)
            grid.addWidget(w, 0, 2 * col + 1)
        for col, (lab, w) in enumerate((("하중 열", self.y_col), ("하중 단위", self.y_unit))):
            grid.addWidget(QLabel(lab), 1, 2 * col)
            grid.addWidget(w, 1, 2 * col + 1)
        flips = QHBoxLayout()
        flips.setSpacing(12)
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
        toe_row = QHBoxLayout()
        toe_row.setSpacing(8)
        toe_row.addWidget(self.toe_box)
        toe_row.addWidget(self.toe_label, 1)
        dl.addLayout(toe_row)
        self._show_toe(None)
        dl.addWidget(self.view_badge, 0, Qt.AlignLeft)
        dl.addWidget(self.canvas, 1)
        dl.addWidget(self.message)

        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        self.scatter = ScatterPanel(app)
        scatter_card, sl = theme.card("산포 분석", "동일 조건 반복 시험의 곡선 지표 분포를 맞추고 하한·중앙·상한 대표 커브를 "
                                              "만듭니다. 대표 케이스마다 피팅하면 물성카드가 한 장씩 나옵니다.")
        sl.addWidget(self.scatter, 1)
        self.right_tabs = _CurrentPageTabs()
        self.right_tabs.addTab(data, "데이터 등록")
        self.right_tabs.addTab(scatter_card, "산포 분석")
        split.addWidget(cases)
        split.addWidget(self.right_tabs)
        split.setSizes(list(SPLIT))
        lay = theme.page_layout(self)
        lay.addWidget(split, 1)

        self.browse_btn.clicked.connect(self._browse)
        self.matnexus_btn.clicked.connect(lambda: self.pick_matnexus())
        self.path_edit.editingFinished.connect(self._path_typed)
        self.example_btn.clicked.connect(lambda: self.fill_example())
        self.import_btn.clicked.connect(lambda: self.import_selected())
        self.replace_btn.clicked.connect(self.replace_selected)
        self.end_spin.valueChanged.connect(lambda _v: self._redraw())
        self.toe_box.toggled.connect(lambda _b: self._redraw())
        self.canvas.mpl_connect("button_press_event", self._canvas_clicked)
        for w in (self.x_col, self.y_col, self.x_unit, self.y_unit):
            w.activated.connect(lambda _i: self._mapping_changed())
        self.x_kind.activated.connect(lambda _i: self._kind_changed())
        for c in (self.flip_x, self.flip_y):
            c.toggled.connect(lambda _b: self._mapping_changed())
        self.case_table.itemSelectionChanged.connect(self._case_selected)
        self.case_table.itemChanged.connect(self._item_changed)
        self.jump_btn.clicked.connect(self.request_confirm)
        self.right_tabs.currentChanged.connect(lambda _i: self._sync_scatter())
        self.scatter.cases_created.connect(self._scatter_cases_created)
        self.refresh_cases()

    # ---------------------------------------------------------------- 케이스
    def refresh_cases(self, select: str | None = None) -> None:
        """케이스 표: 케이스 | 시험 | 역할(피팅/검증 콤보) | 데이터셋 | 종료 시간 | 시험 레시피 상태(`case_status`)."""
        keep = select or self.case_id()
        coupons: dict[str, str] = {}            # 시편 지정 → "시편 dcb_demo (DCB)"·"시편 cyl_demo (원기둥)"(테이프·압축 시편만)
        try:
            m = self._app.project_service.load()
            cases = m.cases
            kinds = {p.package_id: package_makeup(p) for p in m.packages if is_specimen(p)}
            coupons = {s.specimen_id: f"시편 {s.package_id} ({kinds[s.package_id]})" for s in m.specimens if s.package_id in kinds}
        except Exception as e:  # noqa: BLE001
            self.case_message.setText(describe_error(e))
            cases = ()
        t = self.case_table
        caps = TAPE_CAPS if any(c.test_id in (*TAPE_TESTS, *COMPRESSION_TESTS) for c in cases) else CASE_CAPS
        if any(c.test_id == TAPE_SHEAR.test_id for c in cases):
            caps = SHEAR_CAPS
        grow = C_CASE if any(_impact_record(c.test_id) for c in cases) else None
        if (caps, grow) != (t.caps, t.grow):
            t.set_caps(caps, grow)
        stale = stale_cases(self._app)          # 연결 케이스 ⚠(등록된 모든 연결)
        self._status = {c.case_id: case_status(self._app, c, stale) for c in cases}
        self._cases = {c.case_id: c for c in cases}
        t.blockSignals(True)
        self._filling = True
        t.setRowCount(len(cases))
        for r, c in enumerate(cases):
            end_t = dict(c.load).get("end_time")
            owner = self.shared_from(c.case_id)
            example = self.example_info(c.case_id)
            data = (f"원본 케이스와 같은 데이터 사용({owner})" if owner else "예제" if example is not None
                    else (c.dataset_id or "")[:16] or "없음")
            status = self._status[c.case_id]
            vals = (c.case_id, _test_short(c.test_id), "피팅" if c.role == "fit" else "검증",
                    data, "" if end_t is None else f"{end_t:.4g}", status_display(status))
            for col, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if col == C_ROLE:
                    it.setData(Qt.UserRole, c.role)
                    it.setToolTip(ROLE_TIP)
                else:
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                if col == C_CASE:
                    it.setData(Qt.UserRole, c.test_id)
                if col in (C_CASE, C_RECIPE):
                    it.setToolTip(f"{v}\n{coupons[c.specimen_id]}" if col == C_CASE and c.specimen_id in coupons else v)
                if col == C_DATA and owner:
                    it.setToolTip(f"{owner}의 시험 데이터({c.dataset_id})를 그대로 씁니다(케이스 복사). 이 케이스에 "
                                  "데이터를 등록하면 원본과 분리된 새 시험 데이터를 만듭니다.")
                    it.setForeground(QColor("#b26a00"))
                elif col == C_DATA and example is not None:
                    it.setToolTip(f"예제 데이터(가상 곡선, 실제 시험값 아님)\n{answer_text(example, c.test_id)}")
                if col == C_RECIPE and needs_confirm(status):
                    it.setForeground(QColor(theme.WARNING))
                t.setItem(r, col, it)
        self._filling = False
        t.blockSignals(False)
        row = next((r for r in range(t.rowCount()) if t.item(r, 0).text() == keep), 0 if cases else -1)
        if row >= 0:
            t.selectRow(row)
        self._show_status()

    def _item_changed(self, it: QTableWidgetItem) -> None:
        """역할 칸 편집(콤보 → Enter) → 저장."""
        if self._filling or it.column() != C_ROLE:
            return
        cid_item = self.case_table.item(it.row(), C_CASE)
        role = it.data(Qt.UserRole)
        case = self._cases.get(cid_item.text()) if cid_item is not None else None
        if case is not None and role and role != getattr(case, "role", None):
            self.set_role(case.case_id, str(role))

    def set_role(self, case_id: str, role: str) -> bool:
        """역할 콤보 → 케이스 역할 저장(피팅/검증). 실패하면 콤보를 저장값으로 되돌린다."""
        ps = self._app.project_service
        try:
            case = ps.load().case(case_id)
            if case is None:
                raise ValueError(f"알 수 없는 케이스: {case_id}")
            if case.role != role:
                ps.update_case(replace(case, role=role))
        except Exception as e:  # noqa: BLE001
            self.case_message.setText(describe_error(e))
            theme.set_tone(self.case_message, "danger")
            self.refresh_cases(case_id)
            return False
        self.case_message.setText(f"{case_id} 역할: {dict(ROLES).get(role, role)}(저장함)")
        theme.set_tone(self.case_message, "success")
        self._cases[case_id] = ps.load().case(case_id)
        it = self.case_table.item(self._row_of(case_id), C_ROLE)
        if it is not None:
            self._filling = True
            try:
                it.setText(dict(ROLES).get(role, role))
                it.setData(Qt.UserRole, role)
            finally:
                self._filling = False
        self.project_changed.emit()
        return True

    def _row_of(self, case_id: str) -> int:
        t = self.case_table
        return next((r for r in range(t.rowCount()) if t.item(r, 0) is not None and t.item(r, 0).text() == case_id), -1)

    def status_text(self, case_id: str) -> str:
        """시험 레시피 열 글(시험·캡처용)."""
        return self._status.get(case_id, "")

    def _show_status(self) -> None:
        """고른 케이스의 시험 레시피 상태 줄 + 미확정·재확정 필요면 [2단계에서 확정]."""
        cid = self.case_id()
        status = self._status.get(cid or "", "")
        case = self._cases.get(cid or "")
        target = combo_target(self._app, case) if case is not None and needs_confirm(status) else None
        self._target = (case.test_id, *target) if target is not None and case is not None else None
        noun = "시편" if case is not None and case.test_id in (*TAPE_TESTS, *COMPRESSION_TESTS) else "PKG"
        kind = TEST_KINDS.get(case.test_id) if case is not None else None
        self.note_label.setText(kind.data_note if kind is not None else "")
        self.note_label.setVisible(bool(self.note_label.text()))
        self._show_files_label()
        self.jump_btn.setToolTip(JUMP_TIP.format(noun=noun))
        if not cid:
            self.status_label.setText("")
        else:
            again = "다시 " if status.startswith("⚠") else ""
            more = (f" — 2. 모델 › {noun}별 확정 현황에서 {target[0]}--{target[1]}을(를) {again}확정하면 이 케이스에 반영됩니다."
                    if target is not None else "")
            self.status_label.setText(f"{cid}: 시험 레시피 {status_display(status) or '-'}{more}")
            theme.set_tone(self.status_label, "warning" if needs_confirm(status) else "")
        self.jump_btn.setVisible(self._target is not None)

    def request_confirm(self) -> bool:
        """[2단계에서 확정]: 고른 케이스의 조합 칸으로(창이 2. 모델 › 그 시험 탭 › 조합 현황으로 옮긴다)."""
        if self._target is None:
            return False
        self.combo_requested.emit(*self._target)
        return True

    def showEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt 이름)
        """탭을 열 때 시험 레시피 상태를 다시(2단계에서 PKG·시험 레시피를 고친 뒤 ⚠·미확정이 바로 보이게)."""
        super().showEvent(event)
        if self._cases:
            self.refresh_cases()
        self._drop_solved_gap()

    def _drop_solved_gap(self) -> None:
        """등록할 때 하중을 맞추지 못한 까닭이 풀렸으면(판 재료 값을 넣음 등) 그 안내를 지운다."""
        if self._load_gap is None:
            return
        cid, done = self._load_gap
        if self.message.text().startswith(done) and self._app.project_service.auto_end_time(cid) is None:
            return                          # 아직 그대로다
        self._load_gap = None
        if self.message.text().startswith(done):
            self.message.setText(done)
            theme.set_tone(self.message, "warning" if "⚠" in done else "success")

    def shared_from(self, case_id: str) -> str | None:
        """복제로 다른 케이스 데이터셋을 공유 중이면 원본 케이스 ID."""
        fn = getattr(self._app.project_service, "dataset_shared_from", None)
        try:
            return fn(case_id) if fn is not None else None
        except Exception:  # noqa: BLE001 - 표시는 보조
            return None

    def example_info(self, case_id: str) -> ExampleInfo | None:
        """케이스의 데이터가 [예제 데이터 넣기]·[예제 하중 추가]로 만든 것이면 그 정답, 아니면 None."""
        service = getattr(self._app, "example_loads", None)
        try:
            return service.info(case_id) if service is not None else None
        except Exception:  # noqa: BLE001 - 표시는 보조
            return None

    def fill_example(self) -> bool:
        """[예제 데이터 넣기]: 고른 케이스에 그 하중으로 만든 가상 시험 데이터를 넣는다."""
        cid = self.case_id()
        if not cid:
            return False
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            done = self._app.example_loads.fill(cid)
        except MatfitError as e:
            todo = e.code == ErrorCode.INVALID_STATE         # 오류가 아니라 먼저 할 일(시험 레시피 확정)
            self.message.setText(e.message if todo else describe_error(e))
            theme.set_tone(self.message, "warning" if todo else "danger")
            return False
        finally:
            QApplication.restoreOverrideCursor()
        self._drop_file()
        self.refresh_cases(cid)
        self.show_registered(cid)
        if done.materials:
            self.message.setText(f"{self.message.text()}\n재료 표의 빈칸에 시작값을 넣었습니다: {filled_text(done.materials)}.")
        self.project_changed.emit()
        return True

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
        self._show_status()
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
        self._example = self.example_info(case_id) if case_id and curves else None
        self.view_mode = "registered" if curves else "empty"
        self.end_spin.setEnabled(False)
        self._sync_buttons(False)
        self.trim_label.setText("")
        if not self.path_edit.text().strip():   # 내려놓은 파일의 판독 결과가 남아 보이지 않게
            self.sniff_label.setText("읽기 전")
            theme.set_badge(self.sniff_label, "neutral")
        self._redraw()
        return bool(curves)

    def _sync_buttons(self, can_import: bool) -> None:
        """등록된 케이스면 기본 동작이 [이 케이스에 추가], 교체는 [교체...](확인 창)."""
        has = bool(self._registered) and self._example is None      # 예제 데이터에는 덧붙이지 않는다(서비스도 같은 규칙)
        self.example_btn.setVisible(getattr(self._app, "example_loads", None) is not None and self.case_id() is not None
                                    and (not self._registered or self._example is not None))
        self.matnexus_btn.setEnabled(self._matnexus is not None and self.case_id() is not None)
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

    # ---------------------------------------------------------------- 데이터
    def _browse(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "시험 데이터 선택(여러 개 가능)", str(self._app.project_root),
                                                "표 데이터 (*.csv *.txt *.dat);;모든 파일 (*)")
        if paths:
            self.set_sources(paths)

    def pick_matnexus(self) -> bool:
        """MatNexus에서 고른 시험의 곡선을 표 파일로 받아 파일을 고른 때와 같이 미리보기한다. 가져온 것이 없으면 False."""
        case = self._cases.get(self.case_id() or "")
        if case is None or self._matnexus is None:
            return False
        dlg = MatNexusCurvesDialog(self._matnexus, self, case.test_id)
        self.run_dialog(dlg)
        curves = dlg.curves
        dlg.deleteLater()                       # 받은 곡선과 그래프를 들고 있다
        if not curves:
            return False
        folder = TemporaryDirectory(prefix="matfit_matnexus_", ignore_cleanup_errors=True)
        try:
            files = write_tables(curves, Path(folder.name))
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            theme.set_tone(self.message, "danger")
            return False
        old, self._matnexus_files = self._matnexus_files, folder
        shown = self.set_sources(files)
        if old is not None:
            old.cleanup()
        return shown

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
                                 f"파일 {n}개 선택 · 첫 파일로 미리보기 · 열 지정은 모두 같게, 끝점은 파일마다 추천 끝점")
        self._show_files_label()

    def _show_files_label(self) -> None:
        """충격 기록은 안내 글과 등록 결과가 길고, 굽힘은 휜 구간 보정 줄이 더 있다: 낮은 창에서 그래프가 눌리지 않게 빈 줄은 접는다."""
        self.files_label.setVisible(bool(self.files_label.text()) or not (self._impact_case() or self._toe_case()))

    def _canvas_clicked(self, event) -> None:  # noqa: ANN001 - matplotlib MouseEvent
        """그래프 클릭 → 가장 가까운 점(유효 범위 안)으로 끝점을 옮긴다."""
        pv = self.preview
        if pv is None or pv.trim is None or pv.axis is None or event.inaxes is None or event.xdata is None or not self.end_spin.isEnabled():
            return
        at = float(event.xdata) + (self._toe.zero if self._toe_cut() else 0.0)     # 보정한 곡선은 0점을 옮겨 그렸다
        self.set_end(int(pv.axis.rows[np.argmin(np.abs(pv.axis.x - at))]))

    def set_end(self, index: int) -> None:
        """끝점 변경(그래프 클릭·시험용 공개 진입점). 범위 밖이면 가장 가까운 끝으로."""
        self.end_spin.setValue(max(self.end_spin.minimum(), min(self.end_spin.maximum(), int(index))))

    def _impact_case(self) -> bool:
        case = self._cases.get(self.case_id() or "")
        return case is not None and _impact_record(case.test_id)

    def _toe_case(self) -> bool:
        """고른 케이스가 처음 휜 구간을 보정할 수 있는 시험(굽힘)인가."""
        case = self._cases.get(self.case_id() or "")
        kind = TEST_KINDS.get(case.test_id) if case is not None else None
        return kind is not None and kind.toe

    def _failure_shown(self) -> bool:
        """고른 케이스의 시험이 파손을 보이는가(`_shows_failure`)."""
        case = self._cases.get(self.case_id() or "")
        return case is None or _shows_failure(case.test_id)

    def mapping(self) -> TableMapping | None:
        if self.x_col.count() == 0 or self.y_col.count() == 0:
            return None
        return TableMapping(self.x_col.currentText(), self.y_col.currentText(), str(self.x_kind.currentData()),
                            str(self.x_unit.currentData()), self.y_unit.currentText(),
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
                                 + (" · 파일의 끝 표시(endcurve)에서 읽기를 멈춤" if sn.stopped_at_endcurve else ""))
        theme.set_badge(self.sniff_label, "info")
        self._fill_mapping(pv)
        if pv.trim is not None:
            self.end_spin.blockSignals(True)
            last = int(pv.axis.rows[-1]) if self._impact_case() else pv.trim.recommended_end_index
            self.end_spin.setRange(int(pv.axis.rows[MIN_POINTS - 1]), last)
            self.end_spin.setValue(pv.trim.recommended_end_index)
            self.end_spin.blockSignals(False)
        self.end_spin.setEnabled(pv.trim is not None and len(self._sources) <= 1)
        self._sync_buttons(pv.trim is not None and self.case_id() is not None)
        errs = [i for i in pv.issues if i.severity == "error"]
        self.message.setText("; ".join(f"{i.path}: {i.message}" for i in pv.issues) if pv.issues else
                             "읽기 완료. 끝점은 추천 끝점이 기본입니다(칸이나 그래프 클릭으로 조정). "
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
        for u in X_UNITS.get(kind, ()):
            self.x_unit.addItem(UNIT_KO.get(u, u), u)
        if unit:
            if self.x_unit.findData(unit) < 0:
                self.x_unit.addItem(unit, unit)
            self.x_unit.setCurrentIndex(self.x_unit.findData(unit))

    def _kind_changed(self) -> None:
        self._fill_x_units(str(self.x_kind.currentData()), None)
        self._mapping_changed()

    def _mapping_changed(self) -> None:
        if self._mapping_loading or self.preview is None:
            return
        self.load_preview(self.mapping())

    def _toe_text(self, cid: str, before: str) -> str:
        """등록된 곡선에서 처음 휜 구간을 없앤 폭. 없애지 않았으면 빈 글."""
        mm = self._app.project_service.toe_shifts(cid)
        if not mm:
            return ""
        lo, hi = f"{min(mm):.3g}", f"{max(mm):.3g}"
        return f"{before}처음 휜 구간 보정 {lo if lo == hi else f'{lo}~{hi}'} mm" + (f"(곡선 {len(mm)}개)" if len(mm) > 1 else "")

    def _toe_cut(self) -> bool:
        """지금 미리보기가 처음 휜 구간을 없앤 곡선인가."""
        return self._toe is not None and self._toe.status == "found" and self.toe_box.isChecked()

    def _show_toe(self, toe: Toe | None) -> None:
        """휜 구간 보정 줄: 굽힘 데이터의 미리보기가 아니면(None) 감춘다."""
        self._toe = toe
        self.toe_box.setVisible(toe is not None)
        self.toe_label.setVisible(toe is not None)
        if toe is None:
            return
        many, on = len(self._sources) > 1, self.toe_box.isChecked()
        if toe.status == "none":
            text = "처음부터 곧게 올라 보정할 것이 없습니다"
        elif toe.status == "unclear":
            text = "곧게 오르는 구간이 뚜렷하지 않아 보정하지 않습니다(끝점과 잡음 확인)"
        elif on:
            text = f"{toe.line_from:.3g} mm까지 휨 · 0점을 {toe.zero:.3g} mm 옮김(회색 점선 = 원본)"
        else:
            text = f"{toe.line_from:.3g} mm까지 휨 · 켜면 0점을 {toe.zero:.3g} mm 옮김"
        self.toe_label.setText(("첫 파일: " if many else "") + text + (" · 등록할 때 파일마다 따로 찾음" if many and on else ""))

    def _redraw(self) -> None:
        cid = self.case_id() or ""
        toe = without = None
        pv = self.preview if self.view_mode == "preview" else None
        if self._toe_case() and pv is not None and pv.trim is not None and pv.mapping.x_kind == "displacement":
            toe, without = without_toe(pv.axis, self.end_spin.value())
        self._show_toe(toe)
        self.message.setToolTip("")
        if self.view_mode != "preview":
            curves = self._registered if self.view_mode == "registered" else ()
            ds = ""
            if curves:
                case = self._app.project_service.load().case(cid)
                ds = (case.dataset_id or "")[:16] if case is not None else ""
                if self._example is not None and case is not None:
                    self._set_view_badge(f"예제 데이터(가상) · {cid} · 곡선 {len(curves)}개", "info")
                    self.message.setText(f"실제 시험값이 아닌 가상 곡선입니다. {answer_guide(self._example, case.test_id)}")
                    self.message.setToolTip(answer_text(self._example, case.test_id))
                else:
                    self._set_view_badge(f"등록됨 · {cid} · 곡선 {len(curves)}개 · 시험 데이터 {ds}", "success")
                    self.message.setText(f"이 케이스에 등록된 데이터입니다{self._toe_text(cid, ', ')}. 새 파일을 고르면 미리보기(미등록)로 바뀝니다.")
                theme.set_tone(self.message, "")
            else:
                self._set_view_badge(f"미등록 · {cid}" if cid else "", "neutral")
            draw_registered(self.figure, curves, f"{cid} · 등록된 데이터" if curves else "")
            self.canvas.draw_idle()
            return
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
            shown = self._failure_shown()
            fail = tr.failure_index if end >= tr.recommended_end_index and shown else None
            draw_trim_preview(self.figure, pv.x, pv.y, end, tr.recommended_end_index, fail, kind,
                              f"미리보기(미등록) · {name} → {cid}", self._registered, pv.axis,
                              *((without, toe.zero) if self._toe_cut() else ()))
            obs = {True: "관측됨", False: "없음", None: "판정 불가"}[tr.failure_observed]
            used = int(np.count_nonzero(pv.axis.rows <= end))
            self.trim_label.setToolTip("" if used == end + 1 and not pv.axis.tied else
                                       f"끝점까지 {end + 1:,}행 가운데 {used:,}행을 씁니다. 움직이기 전에 같은 x가 이어진 행과 뒤로 간 행은 "
                                       "빼고, 움직이는 동안 같은 x가 이어진 행은 다음 눈금까지 고르게 나눠 놓습니다.")
            self.trim_label.setText(f"원본 {tr.n_raw}점 · 추천 끝점 {tr.recommended_end_index} · 선택 {end} "
                                    f"(잘림 {tr.n_raw - 1 - end}점)"
                                    + (f" · 파손(추천 끝점 기준) {obs}" if shown else ""))
        self.canvas.draw_idle()

    def _confirm_replace(self, cid: str, n_old: int) -> bool:
        """교체 확인(시험에서 바꿔 끼운다)."""
        ans = QMessageBox.question(self, "등록 데이터 교체",
                                   f"{cid}에 등록된 곡선 {n_old}개를 새 파일로 바꿉니다. 계속할까요?\n"
                                   "(이전 시험 데이터 파일은 프로젝트에 남습니다.)",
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
        example = self._example is not None          # 예제 데이터는 실제 파일로 바꾼다(섞지 않음, 서비스도 같은 규칙)
        if append is None:
            append = bool(self._registered) and not example
        n_old = 0 if example else len(self._registered)
        cid = self.case_id()
        owner = self.shared_from(cid) if cid else None
        if owner:                  # 원본 데이터 공유 중: 덧붙이지 않고 이 케이스용 새 데이터셋(서비스도 같은 규칙)
            append, n_old = False, 0
        mp = self.mapping()
        src = self.path_edit.text().strip()
        if not (cid and mp and src):
            self.message.setText("케이스·파일·열 지정을 확인하세요.")
            return
        many = len(self._sources) > 1
        try:
            if many:
                obs = self._app.project_service.import_table([Path(p) for p in self._sources], mp, cid,
                                                             append=append, toe=self.toe_box.isChecked())
            else:
                obs = self._app.project_service.import_table([Path(src)], mp, cid, [self.end_spin.value()],
                                                             append=append, toe=self.toe_box.isChecked())
            end_t = dict(self._app.project_service.load().case(cid).load).get("end_time")
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            theme.set_tone(self.message, "danger")
            return
        gap = str(getattr(self._app.project_service, "last_load_gap", ""))      # 등록은 됐지만 하중은 못 맞춘 이유
        notes = tuple(getattr(self._app.project_service, "last_data_notes", ()))    # 사용자가 고쳐야 할 데이터 문제(파일마다)
        ends = f"파일 {len(self._sources)}개(추천 끝점)" if many else f"끝점 {self.end_spin.value()}"
        how = (f"추가(기존 {n_old}개 + 새 {len(self._sources) if many else 1}개)" if append and n_old else
               f"교체(기존 {n_old}개)" if n_old else
               f"새 시험 데이터로 등록({owner}와 공유하던 데이터에서 분리)" if owner else
               "등록(예제 데이터는 뺌)" if example else "등록")
        failed = f" · 파손 관측 {'예' if obs.failure_observed else '아니오'}" if self._failure_shown() else ""
        self.message.setText(f"{how} 완료: {cid} ← 시험 데이터 {obs.dataset_id[:16]} · {ends}{failed}"
                             + self._toe_text(cid, " · ")
                             + ("" if gap or end_t is None else f" · 해석 종료 시간 {end_t:.4g} s")
                             + (" · [산포 분석] 탭에서 대표 커브를 만들 수 있습니다." if many else "")
                             + "".join(f"\n⚠ {n}" for n in notes))
        msg = self.message.text()
        self._drop_file()                        # 등록한 파일은 내려놓는다(다른 케이스 클릭 때 다시 겹치지 않게)
        self.refresh_cases(cid)
        self.show_registered(cid)
        self._load_gap = (cid, msg) if gap else None
        self.message.setText(f"{msg}\n⚠ 하중은 아직 데이터에 맞추지 못해 예전 값 그대로입니다: {gap}" if gap else msg)
        theme.set_tone(self.message, "warning" if gap or notes else "success")
        self.project_changed.emit()

    def _drop_file(self) -> None:
        """고른 파일과 그 미리보기를 내려놓는다."""
        self.path_edit.clear()
        self._set_files([])
        self._shown_path = ""
        self.preview = None
        if self._matnexus_files is not None:
            self._matnexus_files.cleanup()
            self._matnexus_files = None


__all__ = ["TestDataPage", "draw_registered", "draw_trim_preview"]
