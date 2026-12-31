"""PKG·지그 모델 탭의 편집 위젯: 패키지 치수·층 표, 시험 종류별 지그 치수·충격체·케이스 하중 조건.

화면 값을 DTO(`PackageSpec`, 지그 덮어쓰기 dict, `ImpactorSpec`, `CaseSpec.load`)로 모아 서비스에 넘긴다.
값 검사는 서비스(`update_package`·`set_jig_overrides`·`set_impactor`·`update_case`)가 한다.
"""
from __future__ import annotations

import math
import re
from dataclasses import replace
from typing import Any, Callable, Mapping

from PySide6.QtCore import QModelIndex, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton, QSpinBox, QStyleOptionViewItem, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.method_fields import JIG_LIMITS
from ap_pkg_matfit.domain.ball_layer import BALL_LAYER
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.geometry import (MAX_BLOCKS, MAX_LAYERS, Block, Layer, PackageSpec, block_centers,
                                           block_layer_indices, block_z_ranges, material_modes, mold_indices,
                                           package_balls, package_height, validate_package)
from ap_pkg_matfit.domain.material_modes import BRITTLE, MODE_KO
from ap_pkg_matfit.domain.pkg_mesh import (
    DEFAULT_PKG_ELEMENT, PKG_ELEMENT_LABELS, PKG_MESH_LABELS, PKG_MESH_LIMITS, PkgMesh, own_values, resolve_mesh,
)
from ap_pkg_matfit.domain.specimens import ImpactorSpec
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.pages.ball_array_box import BallArrayBox
from ap_pkg_matfit.ui.pages.friction_box import FrictionBox, align_form_labels, in_range
from ap_pkg_matfit.ui.pages.test_panel import FIELD_WIDTH
from ap_pkg_matfit.ui.pkg_mesh_note import mesh_note
from ap_pkg_matfit.ui.pkg_preview import fmt_mm, overlap_targets
from ap_pkg_matfit.ui.pages.case_loads import CaseLoadTable  # noqa: E402 - 예전 import 경로 호환

MODE_LABELS = {"auto": "자동", "elastic": "탄성 MAT_001", BRITTLE: MODE_KO[BRITTLE], "plastic": "탄소성 MAT_024",
               "plastic_erosion": "탄소성+파단(요소 삭제)", BALL_LAYER: MODE_KO[BALL_LAYER]}
IMPACTOR_LABELS = {"rigid": "강체", "steel": "Steel", "aluminum": "Al", "urethane": "Urethane", "custom": "사용자"}
DEFAULT_TEXT = "기본(솔버 실행 설정)"
JIG_MATERIAL_LABELS = {"steel": "Steel(탄성)", "aluminum": "Al(탄성)", "rigid": "강체"}


def jig_groups(owns: Callable[[str], bool] | None = None) -> dict[str, tuple[str, tuple[tuple[str, str], ...]]]:
    """공용 지그 편집기 묶음: 시험 ID → (제목, 지그 덮어쓰기 키와 라벨). 시험 종류 설명서(TestKind)의
    `input_panel == "jig"`이고 지그 칸이 있는 시험만(CHIT 지그·팁 치수는 시험 레시피가 소유).
    `owns`를 주면 그 편집기가 가진 시험만(2단계 시험 탭마다 편집기 하나)."""
    return {k.test_id: (k.jig_title, k.jig_fields) for k in TEST_KINDS.all()
            if k.input_panel == "jig" and k.jig_fields and (owns is None or owns(k.test_id))}


def kind_of(test_id: str) -> str:
    """케이스가 속한 공용 지그 편집기 묶음 키(시험 ID), 없으면 ""."""
    return test_id if test_id in jig_groups() else ""


_ZERO = "지그 값 0은 솔버 실행 설정 기본값"
JIG_ZERO_HINT = f"{_ZERO}입니다."


def jig_default_hint(groups: Mapping[str, tuple[str, tuple[tuple[str, str], ...]]],
                     defaults: Callable[[str], Mapping[str, float]] | None) -> str:
    """'0 = 프로필 기본값' 안내: 묶음(시험)마다 기본 지그 프로필 값(시험 종류 설명서·플러그인 프로필에서)을 붙인다.
    값을 모르면 일반 문구만(다른 시험에 굽힘 값을 보이지 않는다)."""
    parts: list[str] = []
    for test_id, (title, fields) in groups.items():
        try:
            vals = dict(defaults(test_id)) if defaults is not None else {}
        except Exception:  # noqa: BLE001 - 안내는 보조 표시
            vals = {}
        items = []
        for key, label in fields:
            if key not in vals:
                continue
            name, _, unit = label.partition(" [")
            items.append(f"{name} {vals[key]:g}" + (f" {unit.rstrip(']')}" if unit else ""))
        if items:
            parts.append((f"{title}: " if len(groups) > 1 else "") + " · ".join(items))
    return f"{_ZERO}({' / '.join(parts)})입니다." if parts else JIG_ZERO_HINT


def _uses_jig_editor(test_id: str) -> bool:
    """케이스 지그·하중을 공용 지그·하중 편집기가 보이는가(전용 패널이 가진 시험은 제외)."""
    return TEST_KINDS.input_panel(test_id) == "jig"


UNIT_MM = " [mm]"


def unit_title(title: str, labels: Any) -> tuple[str, list[str]]:
    """묶음 제목에 단위를 한 번만: 칸 라벨이 모두 ' [mm]'로 끝나면 제목 뒤로 옮긴다(두 시험 같은 칸 모양)."""
    labels = list(labels)
    if labels and all(lab.endswith(UNIT_MM) for lab in labels):
        return title + UNIT_MM, [lab[: -len(UNIT_MM)] for lab in labels]
    return title, labels


def _dspin(lo: float, hi: float, decimals: int = 3, special: str | None = None) -> QDoubleSpinBox:
    sp = QDoubleSpinBox()
    sp.setRange(lo, hi)
    sp.setDecimals(decimals)
    sp.setKeyboardTracking(False)
    if special:
        sp.setSpecialValueText(special)
    return sp


BLOCK_COLUMNS = ("블록", "이름", "길이 L", "폭 W", "층 수", "놓이는 곳", "dx", "dy", "허용 범위")
C_NO, C_NAME, C_L, C_W, C_N, C_ON, C_DX, C_DY, C_RANGE = range(9)
_BLOCK_ROW_H = 38            # 블록 표 행 높이: 칸(38 − 격자 1) − 위아래 여백 2·2 ≥ 놓이는 곳 콤보 32
_BLOCK_WIDTHS = (44, 78, 60, 60, 66, 138, 56, 56)       # 마지막 열(허용 범위)은 남은 폭
BLOCK_KEYS = {"name": C_NAME, "length_mm": C_L, "width_mm": C_W, "offset_x_mm": C_DX, "offset_y_mm": C_DY,
              "L": C_L, "W": C_W, "dx": C_DX, "dy": C_DY}
_FIELD_COL = {"name": C_NAME, "length_mm": C_L, "width_mm": C_W, "offset_x_mm": C_DX, "offset_y_mm": C_DY}
_LAYER_COL = {"name": 1, "thickness_mm": 2, "material": 3}
BASE_TEXT = "바닥(기준)"
UP_DOWN_TIP = ("고른 층을 표에서 한 칸 옮깁니다(층 1 = PCB에 붙는 맨 아래 층). 순서가 바뀌면 형상이 바뀌어 저장 뒤 시험 레시피를 "
               "다시 확정해야 합니다.")
UP_DOWN_TIP_BLOCK = "고른 층을 이 블록 안에서 한 칸 옮깁니다. 층 1 = 놓이는 블록 윗면(블록 1은 PCB)에 닿는 층."
OVERMOLD_TEXT = "오버몰드(다이를 감싸는 몰딩)"
MOLD_TIP = ("몰딩은 '놓이는 곳'으로 고른 블록 위에서 몰딩 평면과 겹치는 블록을 모두 감쌉니다. 나란히 놓은 다이 둘이나 "
            "쌓은 다이 둘도 됩니다. 일부만 감싸려면 '놓이는 곳'이나 몰딩의 길이·폭·dx·dy를 바꾸세요.")
_MOLD_ROLE = Qt.UserRole            # 블록 번호 칸: 오버몰드를 켰는가
_MOLD_MEMO_ROLE = Qt.UserRole + 1   # 블록 번호 칸: 켜기 전 값과 켠 직후 값(끄면 되돌리기용)
_BLOCK_PATH = re.compile(r"^package\.blocks\[(\d+)\](?:\.(\w+))?$")
_LAYER_PATH = re.compile(r"^package\.layers\[(\d+)\]\.(\w+)$")


class _CellWidgetDelegate(theme.NumericDelegate):     # 테마 표 대리자(숫자 정렬·실패 칸)를 그대로 쓴다
    """칸 위젯(층 수 스핀·놓이는 곳 콤보)은 칸 전체를 쓴다. 기본은 글 영역(테마 `QTableView::item` 안쪽 여백 4·8 px을 뺀
    칸)에 맞춰 콤보(32 px)가 잘리고 스핀이 눌렸다. 글 칸 편집기는 그대로(다른 표와 같게)."""

    def updateEditorGeometry(self, editor: QWidget, option: QStyleOptionViewItem,  # noqa: N802 (Qt 이름)
                             index: QModelIndex) -> None:
        view = self.parent()
        if isinstance(view, QTableWidget) and view.cellWidget(index.row(), index.column()) is editor:
            editor.setGeometry(option.rect)
            return
        super().updateEditorGeometry(editor, option, index)


class _BlockTable(theme.Table):
    """블록 표: 열 폭을 고정(내용 맞춤 대신)해 좁은 왼쪽 칸에서도 9열이 한눈에 보이게 한다. 칸 위젯은 칸 전체를 쓴다."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.setItemDelegate(_CellWidgetDelegate(self))

    def _fit_columns(self) -> None:
        self._fit_pending = False
        hh = self.horizontalHeader()
        for c, w in enumerate(_BLOCK_WIDTHS):
            hh.resizeSection(c, w)


def _num(text: str) -> float:
    """표 칸 글 → 숫자(숫자가 아니면 NaN → 검사가 빨간 칸으로 알린다)."""
    try:
        return float(str(text).strip())
    except ValueError:
        return float("nan")


def _package_errors(pkg: PackageSpec) -> tuple[Issue, ...]:
    """`validate_package` + `material_modes`(같은 재료 키 = 같은 재료 모델) 오류."""
    issues = list(validate_package(pkg))
    try:
        material_modes(pkg)
    except MatfitError as e:
        issues.extend(e.issues or (Issue(e.code, "package", e.message),))
    return tuple(i for i in issues if i.severity == "error")


PKG_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
PKG_ID_MAX = 21                 # 새 PKG·시편 ID 최대 글자 수(조합 ID 규칙, ProjectService.update_package와 같다)
PKG_ID_TIP = f"영문 소문자·숫자·_·-, 첫 글자는 소문자나 숫자, {PKG_ID_MAX}자 이내"


def check_package_id(package_id: str, taken: set[str], what: str = "PKG") -> str:
    """새 ID 검사: 형식·길이·중복. what = 글에 쓰는 이름("PKG" | "시편"). 문제가 없으면 "", 있으면 안내 글."""
    if not package_id:
        return f"새 {what} ID를 입력하세요(예: pkg_b)."
    if not PKG_ID_RE.fullmatch(package_id):
        return f"{what} ID 형식 오류: {package_id!r} — {PKG_ID_TIP}"
    if len(package_id) > PKG_ID_MAX:
        return f"{what} ID는 {PKG_ID_MAX}자 이내여야 합니다({len(package_id)}자)."
    if package_id in taken:
        return f"이미 있는 {what} ID입니다: {package_id}"
    return ""


def issue_summary(issues: tuple[Issue, ...] | list[Issue]) -> str:
    """검사 결과 한 줄: 첫 문구 + " 외 N건"(없으면 "")."""
    if not issues:
        return ""
    return issues[0].message + (f" 외 {len(issues) - 1}건" if len(issues) > 1 else "")


class PackageEditor(QWidget):
    """패키지 길이·폭과 층 표(1~10행: 이름·두께·재료 키·재료 모델) + 복합재(블록) 수.

    블록 수 1 = 예전 화면 그대로. 2 이상(블록 모드) = 길이·폭·층 수 폼 행을 숨기고 블록 표(이름·L·W·층 수·놓이는 곳·dx·dy·
    허용 범위)와 고른 블록의 층 표를 보인다. 층 표(`table`)는 늘 고른 블록의 층이고, 나머지 블록 층은 `_block_layers`에 둔다.
    블록 모드에서는 편집마다 `validate_package`·`material_modes`를 돌려 `issues`(빨간 칸)를 바꾸고 `issues_changed`를 낸다."""

    layers_changed = Signal()        # 재료 키·재료 모델·층 수가 바뀜(재료 물성 표 갱신용)
    edited = Signal()                # 사용자가 칸을 고침(load·블록 고르기 중에는 내지 않음)
    issues_changed = Signal()        # 블록 모드 실시간 검사 결과(`issues`)가 바뀜
    block_selected = Signal(int)     # 층 표에 보이는 블록이 바뀜

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.package_id = ""
        self.issues: tuple[Issue, ...] = ()
        self.load_changed = False        # 읽을 때 블록 1개 PKG를 1블록으로 바꿈(저장하면 blocks 키가 빠짐)
        self._block_layers: list[list[Layer]] = []
        self._sel = 0
        self._stash: dict[int, tuple[dict[str, Any], list[Layer]]] = {}   # 줄인 블록(저장 전 다시 늘리면 되살림)
        self._quiet = 0                  # >0: 코드가 칸을 채우는 중(편집 신호 없음)
        self._card_notes: dict[str, str] = {}   # 재료 키 → 재료 모델 칸 툴팁(재료카드 연결, 단계 18 L2)
        # PKG가 없어 끈 숫자 칸과 표도 흐리게
        self.setStyleSheet(f"QAbstractSpinBox:disabled,QTableView:disabled{{color:{theme.TEXT_FAINT};}}")
        self.package_label = QLabel("-")
        self.package_label.setObjectName("cardTitle")
        self.length_spin = _dspin(0.1, 1000.0)
        self.width_spin = _dspin(0.1, 1000.0)
        self.layers_spin = QSpinBox()
        self.layers_spin.setRange(1, MAX_LAYERS)
        self.blocks_spin = QSpinBox()
        self.blocks_spin.setRange(1, MAX_BLOCKS)
        self.blocks_spin.setToolTip("1 = 지금처럼 한 덩어리 적층. 2 이상이면 블록(복합재)마다 크기·위치·층을 정합니다.")
        for sp in (self.length_spin, self.width_spin, self.layers_spin, self.blocks_spin):
            sp.setMaximumWidth(180)
        self.total_label = QLabel("")
        theme.muted(self.total_label)
        self.table = theme.Table(["층", "이름", "두께 [mm]", "재료 이름", "재료 모델"], "층이 없습니다.")
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                   | QAbstractItemView.AnyKeyPressed)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.blocks_hint = QLabel("블록 1 = 바닥 기준(외곽 = PKG 외곽). 블록 2부터 놓이는 블록 윗면에 올리고 TIED로 묶습니다.")
        self.blocks_hint.setWordWrap(True)
        theme.muted(self.blocks_hint)
        self.blocks_hint.setVisible(False)
        brow = QHBoxLayout()
        brow.setSpacing(10)
        brow.addWidget(self.blocks_spin)
        brow.addWidget(self.blocks_hint, 1)
        self.form = QFormLayout()
        self.form.setHorizontalSpacing(12)
        self.form.setVerticalSpacing(6)
        self.form.addRow("패키지", self.package_label)
        self.form.addRow(f"복합재(블록) 수 (1~{MAX_BLOCKS})", brow)
        self.form.addRow("길이 [mm]", self.length_spin)
        self.form.addRow("폭 [mm]", self.width_spin)
        self.form.addRow("층 수 (1~10)", self.layers_spin)
        # ---- 블록 표(블록 모드만)
        self.block_table = _BlockTable(BLOCK_COLUMNS, "블록이 없습니다.")
        self.block_table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                         | QAbstractItemView.AnyKeyPressed)
        self.block_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.block_table.verticalHeader().setDefaultSectionSize(_BLOCK_ROW_H)
        self.block_table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        btitle = QLabel("블록")
        btitle.setObjectName("cardTitle")
        bhint = QLabel("행을 고르면 아래에 그 블록의 층이 나옵니다. 길이·폭·dx·dy 단위 mm, dx·dy = 놓이는 블록 중심에서 "
                       "이 블록 중심까지. 블록 사이는 TIED로 묶습니다.")
        bhint.setWordWrap(True)
        theme.muted(bhint)
        self.overmold_check = QCheckBox(OVERMOLD_TEXT)     # 고른 블록에 적용
        self.overmold_note = QLabel("")
        self.overmold_note.setWordWrap(True)
        theme.muted(self.overmold_note)
        orow = QHBoxLayout()
        orow.setSpacing(10)
        orow.addWidget(self.overmold_check)
        orow.addWidget(self.overmold_note, 1)
        self.block_summary = QLabel("")
        theme.muted(self.block_summary)
        # 실시간 검사 한 줄(첫 문구 + " 외 N건"): 아래 표를 고칠 때는 카드 맨 위의 결과 글이 안 보일 수 있어 표 바로 밑에도 보인다
        self.issue_label = QLabel("")
        self.issue_label.setWordWrap(True)
        theme.set_tone(self.issue_label, "danger")
        self.issue_label.setVisible(False)
        self.block_box = QWidget()
        bl = QVBoxLayout(self.block_box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(4)
        bh = QHBoxLayout()
        bh.setSpacing(10)
        bh.addWidget(btitle)
        bh.addWidget(bhint, 1)
        bl.addLayout(bh)
        bl.addWidget(self.block_table)
        bl.addLayout(orow)
        bl.addWidget(self.block_summary)
        bl.addWidget(self.issue_label)
        self.block_box.setVisible(False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addLayout(self.form)
        lay.addWidget(self.block_box)
        hint = QLabel("재료 모델: 자동은 재료 계수로 결정, 탄성은 *MAT_001, 탄성+파단(취성)은 소성 없이 "
                      "인장 파단응력에 닿으면 깨지는 모델(*MAT_001 + *MAT_ADD_EROSION), 탄소성은 *MAT_024, "
                      "탄소성+파단(요소 삭제)은 *MAT_024 + *MAT_ADD_EROSION, 볼층 등가(방향별)는 솔더 볼 배열을 층 하나로 "
                      "바꾼 모델(*MAT_002). 같은 재료 이름의 층은 같은 모델이어야 합니다.")
        hint.setWordWrap(True)
        theme.muted(hint)
        self.layer_hint = QLabel("층 1 = 아래(놓이는 블록 윗면에 닿는 층, 블록 1은 PCB). 층 수는 블록 표의 '층 수' 칸으로 "
                                 "바꿉니다. 블록 안 층은 지금처럼 접합(절점 공유), 블록 사이만 TIED. 층 이름은 PKG 전체에서 "
                                 "유일, 같은 재료 이름은 블록이 달라도 같은 재료 모델.")
        self.layer_hint.setWordWrap(True)
        theme.muted(self.layer_hint)
        self.layer_hint.setVisible(False)
        self.layer_title = QLabel("")
        self.layer_title.setObjectName("cardTitle")
        self.layer_title.setContentsMargins(0, 0, 8, 0)     # 제목 뒤 여백은 제목과 함께 숨는다(1블록 줄 = 예전 그대로)
        self.layer_title.setVisible(False)
        self.up_btn = QPushButton("▲ 위로")
        self.down_btn = QPushButton("▼ 아래로")
        for b in (self.up_btn, self.down_btn):
            b.setToolTip(UP_DOWN_TIP)
        self.up_btn.clicked.connect(lambda: self.move_layer(self.table.currentRow(), -1))
        self.down_btn.clicked.connect(lambda: self.move_layer(self.table.currentRow(), +1))
        mrow = QHBoxLayout()
        mrow.addWidget(self.layer_title)
        mrow.addWidget(QLabel("층 순서"))
        mrow.addWidget(self.up_btn)
        mrow.addWidget(self.down_btn)
        mrow.addStretch(1)
        lay.addLayout(mrow)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.total_label)
        self.ball_box = BallArrayBox()          # 볼 배열은 PKG 맨 아래 층(블록 1의 층 1)의 것이라 그 층이 보일 때만 보인다
        lay.addWidget(self.ball_box)
        lay.addWidget(self.layer_hint)
        lay.addWidget(hint)
        self._check_timer = QTimer(self)        # 편집을 모아 한 번 검사(0 ms 단발)
        self._check_timer.setSingleShot(True)
        self._check_timer.setInterval(0)
        self._check_timer.timeout.connect(self.check_now)
        self.layers_spin.valueChanged.connect(self.set_layer_count)
        self.blocks_spin.valueChanged.connect(self.set_block_count)
        self.table.itemChanged.connect(self._layer_item_changed)
        self.table.itemChanged.connect(lambda it: self.layers_changed.emit() if it.column() == 3 else None)
        self.block_table.itemChanged.connect(self._block_item_changed)
        self.block_table.currentCellChanged.connect(lambda r, _c, _pr, _pc: self._current_block_changed(r))
        self.overmold_check.toggled.connect(lambda on: self.set_overmold(self._sel, on))
        self.ball_box.changed.connect(self._emit_edited)
        self.length_spin.valueChanged.connect(lambda v: self._spin_to_block(C_L, v))
        self.width_spin.valueChanged.connect(lambda v: self._spin_to_block(C_W, v))

    # ================================================================ 상태
    @property
    def block_mode(self) -> bool:
        return self.block_table.rowCount() >= 2

    def block_count(self) -> int:
        return max(1, self.block_table.rowCount())

    @property
    def selected_block(self) -> int:
        return self._sel if self.block_mode else 0

    def _emit_edited(self) -> None:
        if self._quiet:
            return
        self.edited.emit()
        self.schedule_check()

    def schedule_check(self) -> None:
        self._check_timer.start()

    # ================================================================ 읽기
    def load(self, pkg: PackageSpec | None) -> None:
        if pkg is None:
            return
        self._quiet += 1
        try:
            self.package_id = pkg.package_id
            self.package_label.setText(pkg.package_id or "-")
            self._stash.clear()
            self.load_changed = len(pkg.blocks) == 1          # 블록 1개 = 1블록으로 읽는다(저장 때 blocks 키 빠짐)
            self.length_spin.setValue(pkg.length_mm)
            self.width_spin.setValue(pkg.width_mm)
            self.block_table.setRowCount(0)
            self._block_layers = []
            self._sel = 0
            if len(pkg.blocks) >= 2:
                groups = block_layer_indices(pkg)
                self._block_layers = [[replace(pkg.layers[i], block=0) for i in g] for g in groups]
                for k, b in enumerate(pkg.blocks):
                    self._add_block_row(k, {"name": b.name, "length_mm": b.length_mm, "width_mm": b.width_mm,
                                            "on_block": b.on_block, "offset_x_mm": b.offset_x_mm,
                                            "offset_y_mm": b.offset_y_mm, "overmold": b.overmold}, len(groups[k]))
                self._fill_layers(self._block_layers[0])
                self.block_table.setCurrentCell(0, C_NAME)
            else:
                self._fill_layers([replace(la, block=0) for la in pkg.layers])
            self._set_spin(self.blocks_spin, max(1, len(pkg.blocks) if len(pkg.blocks) >= 2 else 1))
            self._set_spin(self.layers_spin, self.table.rowCount())
            self.ball_box.load(pkg.balls)
            self._apply_mode()
        finally:
            self._quiet -= 1
        self.issues = ()
        self._update_total()
        self.layers_changed.emit()
        self.check_now()

    @staticmethod
    def _set_spin(sp: QSpinBox, v: int) -> None:
        sp.blockSignals(True)
        sp.setValue(int(v))
        sp.blockSignals(False)

    # ================================================================ 층 표(고른 블록)
    def _append(self, la: Layer) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        no = QTableWidgetItem(str(r + 1))
        no.setFlags(no.flags() & ~Qt.ItemIsEditable)
        self.table.setItem(r, 0, no)
        name = QTableWidgetItem(la.name)
        name.setData(Qt.UserRole, la)                  # 원래 Layer(bonded_to_below 보존)
        self.table.setItem(r, 1, name)
        self.table.setItem(r, 2, QTableWidgetItem(f"{la.thickness_mm:g}"))
        self.table.setItem(r, 3, QTableWidgetItem(la.material))
        mode = QComboBox()
        for k, v in MODE_LABELS.items():
            mode.addItem(v, k)
        mode.setCurrentIndex(max(0, mode.findData(la.material_model)))
        mode.setToolTip(self._card_notes.get(la.material, ""))
        mode.currentIndexChanged.connect(lambda _i: (self.layers_changed.emit(), self._emit_edited()))
        self.table.setCellWidget(r, 4, mode)
        self.table.setRowHeight(r, 32)

    def _fill_layers(self, layers: list[Layer]) -> None:
        self.table.blockSignals(True)
        try:
            self.table.setRowCount(0)
            for la in layers:
                self._append(la)
        finally:
            self.table.blockSignals(False)

    def _table_layers(self, block: int = 0) -> list[Layer]:
        out = []
        for r in range(self.table.rowCount()):
            def cell(c: int) -> str:
                it = self.table.item(r, c)
                return it.text().strip() if it is not None else ""
            name = self.table.item(r, 1)
            orig = name.data(Qt.UserRole) if name is not None else None
            bonded = orig.bonded_to_below if isinstance(orig, Layer) else True
            combo = self.table.cellWidget(r, 4)
            out.append(Layer(cell(1), _num(cell(2)), cell(3), bonded, str(combo.currentData()) if combo else "auto",
                             block))
        return out

    def block_layers(self) -> list[list[Layer]]:
        """블록별 층(Layer.block = 0). 1블록 모드면 [층 표]."""
        if not self.block_mode:
            return [self._table_layers(0)]
        return [self._table_layers(0) if k == self._sel else list(ls) for k, ls in enumerate(self._block_layers)]

    def _layer_item_changed(self, _it: QTableWidgetItem) -> None:
        self._update_total()
        self._emit_edited()

    def _new_layer_name(self, block: int, taken: set[str]) -> str:
        n = 1
        while f"b{block + 1}_layer{n}" in taken:
            n += 1
        return f"b{block + 1}_layer{n}"

    def set_layer_count(self, n: int) -> None:
        """고른 블록(1블록 모드면 PKG)의 층 수. 새 층은 그 블록 마지막 층의 두께·재료·모델을 복사한다."""
        n = max(1, min(MAX_LAYERS, int(n)))
        changed = self.table.rowCount() != n
        while self.table.rowCount() > n:
            self.table.removeRow(self.table.rowCount() - 1)
        while self.table.rowCount() < n:
            mine = self._table_layers()
            if self.block_mode:
                last = mine[-1] if mine else self._seed_layer(self._sel)
                taken = {la.name for ls in self.block_layers() for la in ls}
                name = self._new_layer_name(self._sel, taken)
            else:
                last = mine[-1] if mine else Layer("layer1", 0.1, "emc")
                name = f"layer{self.table.rowCount() + 1}"
            self._append(Layer(name, last.thickness_mm, last.material, True, last.material_model))
        if self.layers_spin.value() != n:
            self._set_spin(self.layers_spin, n)
        if self.block_mode:
            self._set_count_spin(self._sel, n)
        self._update_total()
        self.layers_changed.emit()
        if changed:
            self._emit_edited()

    def move_layer(self, row: int, delta: int) -> bool:
        """층 `row`를 `delta`(-1 = 표에서 위, +1 = 아래)만큼 옮긴다(블록 모드면 고른 블록 안에서만).
        이름·두께·재료·모델이 함께 옮겨진다."""
        layers = self._table_layers(0)             # 행의 원래 Layer(UserRole)로 bonded_to_below를 지킨다
        dst = row + delta
        if not (0 <= row < len(layers) and 0 <= dst < len(layers)):
            return False
        layers[row], layers[dst] = layers[dst], layers[row]
        self._fill_layers(layers)
        self.table.setCurrentCell(dst, 1)
        self._update_total()
        self.layers_changed.emit()
        self._emit_edited()
        return True

    def set_mode(self, row: int, mode: str) -> None:
        combo = self.table.cellWidget(row, 4)
        combo.setCurrentIndex(combo.findData(mode))

    def set_material_mode(self, material: str, mode: str) -> bool:
        """재료 키가 `material`인 모든 층(블록 모드면 다른 블록 층도)의 재료 모델을 `mode`로(값 카드 [적용]).
        고른 블록 층은 `set_mode`(모델 칸)로 바꾼다. 바뀐 층이 있으면 True."""
        changed = False
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 3)
            combo = self.table.cellWidget(r, 4)
            if it is not None and it.text().strip() == material and combo is not None \
                    and combo.currentData() != mode and combo.findData(mode) >= 0:
                self.set_mode(r, mode)
                changed = True
        if self.block_mode:
            other = False
            for k, ls in enumerate(self._block_layers):
                if k == self._sel:
                    continue
                new = [replace(la, material_model=mode) if la.material == material and la.material_model != mode
                       else la for la in ls]
                if new != ls:
                    self._block_layers[k] = new
                    other = True
            if other:
                self.layers_changed.emit()
                self._emit_edited()
            changed = changed or other
        return changed

    def material_modes(self, material: str) -> tuple[str, ...]:
        """재료 키가 `material`인 층들의 재료 모델(`layers()` 순서, 블록 모드면 모든 블록). 값 카드 [적용] 전 모드 기억용."""
        return tuple(la.material_model for la in self.layers() if la.material == material)

    def restore_material_modes(self, material: str, modes: tuple[str, ...]) -> bool:
        """`material_modes`로 기억한 모드로 되돌린다(그 재료의 k번째 층 = modes[k]). 그 재료 층 수가 바뀌었거나 모드가
        하나뿐이면 첫 모드로 전부(`set_material_mode`). 바뀐 층이 있으면 True."""
        if not modes:
            return False
        if len(set(modes)) == 1 or len(modes) != len(self.material_modes(material)):
            return self.set_material_mode(material, modes[0])
        todo = iter(modes)
        changed = other = False
        for k in range(len(self._block_layers) if self.block_mode else 1):
            if self.block_mode and k != self._sel:
                ls = self._block_layers[k]
                new = [replace(la, material_model=next(todo)) if la.material == material else la for la in ls]
                if new != ls:
                    self._block_layers[k] = new
                    other = True
                continue
            for r in range(self.table.rowCount()):
                it = self.table.item(r, 3)
                if it is None or it.text().strip() != material:
                    continue
                mode = next(todo)
                combo = self.table.cellWidget(r, 4)
                if combo is not None and combo.currentData() != mode and combo.findData(mode) >= 0:
                    self.set_mode(r, mode)
                    changed = True
        if other:
            self.layers_changed.emit()
            self._emit_edited()
        return changed or other

    def set_card_notes(self, notes: Mapping[str, str]) -> None:
        """재료 키 → 재료 모델 칸 툴팁(재료카드 연결: 카드가 모델을 정함). 층 모델 값은 바꾸지 않는다."""
        self._card_notes = dict(notes)
        for r in range(self.table.rowCount()):
            combo = self.table.cellWidget(r, 4)
            if combo is not None:
                combo.setToolTip(self._card_note(r))

    def _card_note(self, r: int) -> str:
        it = self.table.item(r, 3)
        return self._card_notes.get(it.text().strip(), "") if it is not None else ""

    def set_cell(self, row: int, col: int, text: str) -> None:
        self.table.item(row, col).setText(text)

    def layers(self) -> list[Layer]:
        """PKG 층(블록 모드면 블록 순서로 평탄화하고 Layer.block을 붙인다)."""
        if not self.block_mode:
            return self._table_layers(0)
        return [replace(la, block=k) for k, ls in enumerate(self.block_layers()) for la in ls]

    def material_rows(self) -> list[tuple[str, str]]:
        """(재료 키, 재료 모델) 처음 나온 순서, 중복 없음(블록 모드면 모든 블록의 층)."""
        out: dict[str, str] = {}
        for la in self.layers():
            if la.material and la.material not in out:
                out[la.material] = la.material_model
        return list(out.items())

    def package(self) -> PackageSpec:
        if not self.block_mode:
            return PackageSpec(self.package_id, float(self.length_spin.value()), float(self.width_spin.value()),
                               tuple(self.layers()), balls=self.ball_box.value())
        blocks = tuple(self._row_block(k) for k in range(self.block_table.rowCount()))
        return PackageSpec(self.package_id, blocks[0].length_mm, blocks[0].width_mm, tuple(self.layers()),
                           blocks=blocks, balls=self.ball_box.value())

    # ================================================================ 블록 표
    def _btext(self, k: int, col: int) -> str:
        it = self.block_table.item(k, col)
        return it.text().strip() if it is not None else ""

    def on_combo(self, k: int) -> QComboBox | None:
        """블록 표 (k, 놓이는 곳) 칸의 콤보(블록 1은 없음)."""
        w = self.block_table.cellWidget(k, C_ON)
        return w.findChild(QComboBox) if w is not None else None

    _on_combo = on_combo

    def count_spin(self, k: int) -> QSpinBox | None:
        """블록 표 (k, 층 수) 칸의 스핀."""
        w = self.block_table.cellWidget(k, C_N)
        return w.findChild(QSpinBox) if w is not None else None

    def _row_block(self, k: int) -> Block:
        if k == 0:
            return Block(self._btext(0, C_NAME), _num(self._btext(0, C_L)), _num(self._btext(0, C_W)))
        combo = self._on_combo(k)
        on = int(combo.currentData()) if combo is not None and combo.currentData() is not None else k - 1
        return Block(self._btext(k, C_NAME), _num(self._btext(k, C_L)), _num(self._btext(k, C_W)), on,
                     _num(self._btext(k, C_DX)), _num(self._btext(k, C_DY)), self.is_overmold(k))

    def _row_values(self, k: int) -> dict[str, Any]:
        b = self._row_block(k)
        return {"name": self._btext(k, C_NAME), "length_text": self._btext(k, C_L), "width_text": self._btext(k, C_W),
                "on_block": b.on_block, "dx_text": self._btext(k, C_DX), "dy_text": self._btext(k, C_DY),
                "overmold": b.overmold, "overmold_memo": self.block_table.item(k, C_NO).data(_MOLD_MEMO_ROLE)}

    def is_overmold(self, k: int) -> bool:
        it = self.block_table.item(k, C_NO)
        return k > 0 and it is not None and bool(it.data(_MOLD_ROLE))

    def set_overmold(self, k: int, on: bool) -> None:
        """블록 k를 몰딩으로 켜거나 끈다. 켤 때 다이 위에 올려 둔 블록이면 기판(블록 1과 크기가 같은 블록 중 맨 위) 위로 내리고
        그 높이만큼 두껍게 하며(전체 높이와 다이 위 두께는 그대로, 나란하거나 쌓인 다이를 모두 감싼다), 다이를 감싸지 못하는
        크기면 기판 크기로 맞춘다. 켠 뒤 고치지 않고 끄면 켜기 전 값으로 돌아간다."""
        if self._quiet or not self.block_mode or not (0 < k < self.block_table.rowCount()) or on == self.is_overmold(k):
            self._update_overmold()
            return
        self.select_block(k)
        no = self.block_table.item(k, C_NO)
        self._quiet += 1
        try:
            before = self._mold_values(k)
            memo = no.data(_MOLD_MEMO_ROLE)
            no.setData(_MOLD_ROLE, on)
            if on:
                self._fit_mold(k)
                no.setData(_MOLD_MEMO_ROLE, (before, self._mold_values(k)))
            else:
                if memo and tuple(memo[1]) == before:
                    self._set_mold_values(k, tuple(memo[0]))
                no.setData(_MOLD_MEMO_ROLE, None)
        finally:
            self._quiet -= 1
        self._update_ranges()
        self._update_total()
        self._emit_edited()

    def _mold_values(self, k: int) -> tuple[Any, ...]:
        """켤 때 자동으로 바꾸는 값: 놓이는 곳, L·W·dx·dy 글, 첫 층 두께 글."""
        t = self.table.item(0, 2)
        return (self._row_block(k).on_block, *(self._btext(k, c) for c in (C_L, C_W, C_DX, C_DY)),
                t.text().strip() if t is not None else "")

    def _set_mold_values(self, k: int, vals: tuple[Any, ...]) -> None:
        combo = self._on_combo(k)
        if combo is not None:
            combo.setCurrentIndex(max(0, combo.findData(vals[0])))
        for c, text in zip((C_L, C_W, C_DX, C_DY), vals[1:5]):
            self.block_table.item(k, c).setText(text)
        if self.table.item(0, 2) is not None:
            self.table.item(0, 2).setText(vals[5])

    def _fit_mold(self, k: int) -> None:
        """오버몰드를 켠 블록 k의 놓이는 곳·두께·크기를 다이를 감싸게 맞춘다(이미 감싸면 그대로)."""
        pkg = self.package()
        blocks = pkg.blocks
        p, L, W, dx, dy, t0 = self._mold_values(k)
        zr = block_z_ranges(pkg)

        def dies(base: int) -> list[int]:
            """`base` 위에 놓인 다이와 그 위에 쌓인 블록(몰딩 k와 k 위의 블록 제외)."""
            out: list[int] = []
            for j in range(1, len(blocks)):
                if j != k and ((blocks[j].on_block == base and not blocks[j].overmold) or blocks[j].on_block in out):
                    out.append(j)
            return out

        lift = 0.0
        def full_size(j: int) -> bool:
            return (blocks[j].length_mm, blocks[j].width_mm) == (blocks[0].length_mm, blocks[0].width_mm)

        if p > 0 and not dies(p) and not full_size(p):                      # 다이 위에 올려 둔 몰딩: 기판 위로 내린다
            p = blocks[p].on_block
            while p > 0 and not full_size(p):                               # 블록 1과 크기가 같은 블록(솔더 볼층 위 기판 등)까지만
                p = blocks[p].on_block
            lift = zr[k][0] - zr[p][1]
        inner = dies(p)
        base = blocks[p]
        thick = zr[k][1] - zr[k][0] + lift
        if inner and lift == 0.0:
            need = max(zr[j][1] for j in inner) - zr[p][1]
            if math.isfinite(need) and thick <= need + 1e-9:                # 다이보다 얇다: 적은 두께를 다이 위 두께로 본다
                lift = need
        if inner and math.isfinite(lift) and lift > 0 and math.isfinite(_num(t0)):
            t0 = f"{round(_num(t0) + lift, 9):g}"
        moved = tuple(replace(b, on_block=p) if j == k else b for j, b in enumerate(blocks))
        centers = block_centers(replace(pkg, blocks=moved))
        me = moved[k]
        around = all(abs(centers[j][a] - centers[k][a]) + sj / 2 <= sk / 2 + 1e-9
                     for j in inner for a, sj, sk in ((0, blocks[j].length_mm, me.length_mm),
                                                      (1, blocks[j].width_mm, me.width_mm)))
        larger = all(me.length_mm * me.width_mm > blocks[j].length_mm * blocks[j].width_mm for j in inner)
        if inner and not (around and larger):
            L, W, dx, dy = f"{base.length_mm:g}", f"{base.width_mm:g}", "0", "0"
        self._set_mold_values(k, (p, L, W, dx, dy, t0))

    def _update_overmold(self) -> None:
        """고른 블록의 오버몰드 칸 상태와 설명(몰딩 두께·다이 위 두께, 또는 몰딩 안에 있음)."""
        k, tip = self._sel, ""                                  # 말풍선 설명은 도움말(features.yaml)에
        note = "켜면 이 블록이 기판 위 다이(하나 또는 여러 개)를 감쌉니다."
        on, usable = self.is_overmold(k), k > 0
        pkg = self.package()
        inside = mold_indices(pkg)
        if k == 0:
            note, tip = "블록 2 이상(기판 위 몰딩)을 고르면 켤 수 있습니다.", "블록 1은 기판(바닥)이라 몰딩으로 쓰지 않습니다."
        elif inside[k] >= 0 and not on:
            usable = False
            note = f"블록 {inside[k] + 1} 몰딩 안에 있습니다."
            tip = f"블록 {inside[k] + 1}이 이 블록을 감쌉니다. 맞닿은 면은 절점을 공유합니다."
        elif on:
            zr = block_z_ranges(pkg)
            tops = [zr[j][1] for j, m in enumerate(inside) if m == k]
            over = zr[k][1] - max(tops) if tops else float("nan")
            p = pkg.blocks[k].on_block
            wrapped = ", ".join(str(j + 1) for j, m in enumerate(inside) if m == k)
            note = (f"감싸는 블록: {wrapped or '없음'} · 몰딩 두께 {fmt_mm(zr[k][1] - zr[k][0])} mm(블록 {p + 1} 윗면부터)")
            tip = MOLD_TIP
            if math.isfinite(over):
                note += " · 다이 윗면이 드러남" if abs(over) <= 1e-9 else f" · 다이 위 {fmt_mm(over)} mm" if over > 0 else ""
        self.overmold_check.blockSignals(True)
        self.overmold_check.setChecked(on)
        self.overmold_check.blockSignals(False)
        self.overmold_check.setEnabled(usable)
        self.overmold_check.setToolTip(tip)
        if self.overmold_note.text() != note:
            self.overmold_note.setText(note)
            self._sync_min_height()                             # 줄 수가 바뀔 수 있다

    def _add_block_row(self, k: int, v: dict[str, Any], n_layers: int) -> None:
        """블록 표 행 k를 만든다(편집 신호 없음). v: name, length_mm/width_mm 또는 *_text, on_block, offset/dx_text."""
        t = self.block_table
        t.blockSignals(True)
        try:
            t.insertRow(k)
            no = QTableWidgetItem(str(k + 1))
            no.setFlags(no.flags() & ~Qt.ItemIsEditable)
            no.setData(_MOLD_ROLE, k > 0 and bool(v.get("overmold", False)))
            no.setData(_MOLD_MEMO_ROLE, v.get("overmold_memo"))
            t.setItem(k, C_NO, no)
            t.setItem(k, C_NAME, QTableWidgetItem(str(v.get("name", ""))))

            def txt(key: str, num: str) -> str:
                if key in v:
                    return str(v[key])
                x = v.get(num, 0.0)
                return f"{float(x):g}"
            t.setItem(k, C_L, QTableWidgetItem(txt("length_text", "length_mm")))
            t.setItem(k, C_W, QTableWidgetItem(txt("width_text", "width_mm")))
            t.setItem(k, C_N, QTableWidgetItem(""))
            holder = QWidget()
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(4, 4, 4, 4)       # 칸 배경(빨간 칸)이 스핀 둘레로 보이게
            spin = QSpinBox()
            spin.setRange(1, MAX_LAYERS)
            spin.setValue(max(1, min(MAX_LAYERS, int(n_layers))))
            spin.setToolTip("이 블록의 층 수(1~10). 바꾸면 이 블록이 선택되고 층이 늘거나 줍니다.")
            spin.valueChanged.connect(lambda val, sp=spin: self._count_changed(sp, val))
            hl.addWidget(spin)
            holder.setAutoFillBackground(False)
            t.setCellWidget(k, C_N, holder)
            ro = Qt.ItemIsSelectable | Qt.ItemIsEnabled
            if k == 0:
                base = QTableWidgetItem(BASE_TEXT)
                base.setFlags(ro)
                t.setItem(k, C_ON, base)
                for col in (C_DX, C_DY):
                    it = QTableWidgetItem("0")
                    it.setFlags(ro)
                    it.setForeground(QColor(theme.TEXT_FAINT))
                    it.setToolTip("블록 1은 PKG 외곽(바닥 기준)이라 위치가 0입니다.")
                    t.setItem(k, col, it)
                rng = QTableWidgetItem("—")
            else:
                t.setItem(k, C_ON, QTableWidgetItem(""))
                combo = QComboBox()
                for j in range(k):
                    combo.addItem(f"블록 {j + 1} 윗면", j)
                on = v.get("on_block", k - 1)
                combo.setCurrentIndex(max(0, combo.findData(on if isinstance(on, int) and 0 <= on < k else k - 1)))
                combo.setToolTip("이 블록이 놓이는 블록(그 블록 윗면, dx·dy는 그 블록 중심 기준)")
                combo.currentIndexChanged.connect(lambda _i: self._on_block_changed())
                box = QWidget()                     # 콤보 높이(32)가 칸을 넘지 않게 여백 둔 칸 위젯에 담는다
                bl = QHBoxLayout(box)
                bl.setContentsMargins(3, 2, 3, 2)
                bl.addWidget(combo)
                t.setCellWidget(k, C_ON, box)
                t.setItem(k, C_DX, QTableWidgetItem(txt("dx_text", "offset_x_mm")))
                t.setItem(k, C_DY, QTableWidgetItem(txt("dy_text", "offset_y_mm")))
                rng = QTableWidgetItem("")
            rng.setFlags(ro)
            t.setItem(k, C_RANGE, rng)
            t.setRowHeight(k, _BLOCK_ROW_H)
        finally:
            t.blockSignals(False)
        self._fit_block_table()

    def _fit_block_table(self) -> None:
        t = self.block_table
        h = t.horizontalHeader().height() if t.horizontalHeader().isVisible() else 0
        h = max(h, t.horizontalHeader().sizeHint().height())
        t.setFixedHeight(h + _BLOCK_ROW_H * max(t.rowCount(), 1) + 2 * t.frameWidth() + 2)

    def _set_count_spin(self, k: int, n: int) -> None:
        sp = self.count_spin(k)
        if sp is not None and sp.value() != n:
            self._set_spin(sp, n)

    def _count_changed(self, spin: QSpinBox, val: int) -> None:
        k = next((r for r in range(self.block_table.rowCount()) if self.count_spin(r) is spin), -1)
        if k < 0 or self._quiet:
            return
        self.select_block(k)
        self.set_layer_count(val)

    def _on_block_changed(self) -> None:
        if self._quiet:
            return
        self._update_ranges()
        self._emit_edited()

    def _block_item_changed(self, it: QTableWidgetItem) -> None:
        if self._quiet:
            return
        r, c = it.row(), it.column()
        if r == 0 and c in (C_L, C_W):          # 블록 1 = PKG 외곽: 숨긴 길이·폭 스핀과 맞춘다
            v = _num(it.text())
            sp = self.length_spin if c == C_L else self.width_spin
            if math.isfinite(v) and sp.minimum() <= v <= sp.maximum():
                self._quiet += 1
                try:
                    sp.setValue(v)
                finally:
                    self._quiet -= 1
        if c == C_NAME and r == self._sel:
            self._update_title()
        if c in (C_L, C_W, C_DX, C_DY):
            self._update_ranges()
        self._emit_edited()

    def _spin_to_block(self, col: int, v: float) -> None:
        if self._quiet:
            return
        if not self.block_mode:
            self.schedule_check()                # 볼 수가 길이·폭을 따라 바뀐다
            return
        it = self.block_table.item(0, col)
        if it is not None and _num(it.text()) != v:
            it.setText(f"{v:g}")

    def set_block_cell(self, k: int, key: str, text: str) -> None:
        """블록 표 칸을 바꾼다(키: name·length_mm·width_mm·offset_x_mm·offset_y_mm, 또는 layers = 층 수, on_block)."""
        if key == "layers":
            sp = self.count_spin(k)
            if sp is not None:
                sp.setValue(int(text))
            return
        if key == "on_block":
            combo = self._on_combo(k)
            if combo is not None:
                combo.setCurrentIndex(combo.findData(int(text)))
            return
        self.block_table.item(k, BLOCK_KEYS[key]).setText(str(text))

    def _current_block_changed(self, r: int) -> None:
        if not self._quiet and r >= 0:
            self.select_block(r)

    def select_block(self, k: int) -> None:
        """층 표에 블록 k의 층을 보인다(지금 표는 상태에 저장). 미저장 표시를 남기지 않는다."""
        if not self.block_mode or not (0 <= k < self.block_table.rowCount()):
            return
        if k != self._sel:
            self._block_layers[self._sel] = self._table_layers(0)
            self._sel = k
            self._fill_layers(self._block_layers[k])
            self._set_spin(self.layers_spin, self.table.rowCount())
        if self.block_table.currentRow() != k:
            self.block_table.blockSignals(True)
            self.block_table.setCurrentCell(k, C_NAME)
            self.block_table.blockSignals(False)
        self._update_title()
        self._update_total()
        self._paint()
        self.block_selected.emit(k)

    def _last_layer(self, p: int) -> Layer:
        """블록 p의 마지막 층(없으면 블록 1의 마지막 층, 그것도 없으면 기본 층)."""
        layers = self.block_layers()
        src = layers[p] if 0 <= p < len(layers) and layers[p] else (layers[0] if layers and layers[0] else [])
        return src[-1] if src else Layer("layer1", 0.1, "emc")

    def _seed_layer(self, k: int) -> Layer:
        """블록 k 첫 층의 두께·재료·모델 출처: 블록 k가 놓이는 블록의 마지막 층."""
        combo = self._on_combo(k) if k > 0 else None
        p = int(combo.currentData()) if combo is not None else max(0, k - 1)
        return self._last_layer(p)

    def set_block_count(self, n: int) -> None:
        """복합재(블록) 수. 늘리면 새 블록(이름 block{k+1}, 놓이는 곳 = 바로 앞 블록, L·W = 그 블록의 1/2,
        dx = dy = 0, 층 1개)을 고르고, 줄이면 뒤 블록부터 지운다(확인창 없음, 저장 전 다시 늘리면 되살림)."""
        n = max(1, min(MAX_BLOCKS, int(n)))
        cur = self.block_count()
        if n == cur:
            self._set_spin(self.blocks_spin, n)
            return
        self._quiet += 1
        try:
            if cur == 1:                                 # 블록 모드로: 지금 층 = 블록 1의 층
                base = [replace(la, block=0) for la in self._table_layers(0)]
                self._block_layers = [base]
                self._sel = 0
                v0 = self._stash.pop(0, None)
                name0 = v0[0].get("name", "block1") if v0 else "block1"
                self._add_block_row(0, {"name": name0, "length_mm": self.length_spin.value(),
                                        "width_mm": self.width_spin.value()}, len(base))
            while self.block_table.rowCount() < n:
                k = self.block_table.rowCount()
                stashed = self._stash.pop(k, None)
                if stashed is not None:
                    vals, layers = stashed
                else:
                    p = k - 1
                    pl, pw = _num(self._btext(p, C_L)), _num(self._btext(p, C_W))
                    vals = {"name": f"block{k + 1}", "on_block": p,
                            "length_text": f"{pl / 2:g}" if math.isfinite(pl) else "",
                            "width_text": f"{pw / 2:g}" if math.isfinite(pw) else "", "dx_text": "0", "dy_text": "0"}
                    seed = self._last_layer(p)              # 놓이는 블록(p = 바로 앞 블록)의 마지막 층
                    taken = {la.name for ls in self.block_layers() for la in ls}
                    layers = [Layer(self._new_layer_name(k, taken), seed.thickness_mm, seed.material, True,
                                    seed.material_model)]
                self._block_layers.append([replace(la, block=0) for la in layers])
                self._add_block_row(k, vals, len(layers))
            while self.block_table.rowCount() > max(n, 1):
                k = self.block_table.rowCount() - 1
                if self._sel == k:
                    self._switch_quiet(k - 1)
                layers = self._block_layers.pop()
                vals = self._row_values(k)
                if k == 0:
                    vals = {"name": self._btext(0, C_NAME)}
                self._stash[k] = (vals, layers)
                if n == 1 and k == 1:            # 1블록으로: 블록 1의 층·외곽만 남긴다
                    self._leave_block_mode()
                    break
                self.block_table.blockSignals(True)
                self.block_table.removeRow(k)
                self.block_table.blockSignals(False)
            self._fit_block_table()
            self._set_spin(self.blocks_spin, n)
            self._apply_mode()
        finally:
            self._quiet -= 1
        if n > cur:
            self.select_block(n - 1)
        elif self.block_mode:
            self.select_block(min(self._sel, n - 1))
        self._set_spin(self.layers_spin, self.table.rowCount())
        self._update_ranges()
        self._update_total()
        self.layers_changed.emit()
        self._emit_edited()

    def _switch_quiet(self, k: int) -> None:
        self._block_layers[self._sel] = self._table_layers(0)
        self._sel = k
        self._fill_layers(self._block_layers[k])

    def _leave_block_mode(self) -> None:
        """블록 수 1: 블록 1의 층·외곽(L·W)만 남기고 블록 표를 비운다(지운 블록 1 이름은 되살림용으로 보관)."""
        if self._sel != 0:
            self._switch_quiet(0)
        self._stash[0] = ({"name": self._btext(0, C_NAME)}, [])
        for sp, col in ((self.length_spin, C_L), (self.width_spin, C_W)):
            v = _num(self._btext(0, col))
            if math.isfinite(v) and sp.minimum() <= v <= sp.maximum():
                sp.setValue(v)
        base = self._table_layers(0)
        self.block_table.blockSignals(True)
        self.block_table.setRowCount(0)
        self.block_table.blockSignals(False)
        self._block_layers = []
        self._sel = 0
        self._fill_layers(base)

    def _apply_mode(self) -> None:
        on = self.block_mode
        for w in (self.length_spin, self.width_spin, self.layers_spin):
            self.form.setRowVisible(w, not on)
        self.blocks_hint.setVisible(on)
        self.block_box.setVisible(on)
        self.layer_title.setVisible(on)
        self.layer_hint.setVisible(on)
        for b in (self.up_btn, self.down_btn):
            b.setToolTip(UP_DOWN_TIP_BLOCK if on else UP_DOWN_TIP)
        self.table.setMinimumHeight(136 if on else 0)
        self._update_title()
        self._sync_min_height()

    def _sync_min_height(self) -> None:
        """블록 모드는 위젯이 많다: 감싼 칸(QStackedWidget의 줄바꿈 글 높이 계산)이 블록 표를 겹치게 줄이지 않도록 지금 폭에서
        필요한 최소 높이를 둔다(줄바꿈 글은 그 폭의 높이, 나머지는 최소 높이). 1블록 모드는 예전처럼 0."""
        if not self.block_mode:
            if self.minimumHeight():
                self.setMinimumHeight(0)
            return
        lay = self.layout()
        m = lay.contentsMargins()
        inner = max(self.width(), 360) - m.left() - m.right()
        h, n = m.top() + m.bottom(), 0
        for i in range(lay.count()):
            it = lay.itemAt(i)
            if it.isEmpty():
                continue
            h += it.heightForWidth(inner) if it.hasHeightForWidth() else it.minimumSize().height()
            n += 1
        h += lay.spacing() * max(n - 1, 0)
        if h != self.minimumHeight():
            self.setMinimumHeight(h)

    def resizeEvent(self, event) -> None:  # noqa: ANN001, N802 (Qt 이름)
        super().resizeEvent(event)
        if self.block_mode:
            self._sync_min_height()

    def _update_title(self) -> None:
        self.ball_box.setVisible(self.selected_block == 0)
        if self.block_mode:
            self.layer_title.setText(f"블록 {self._sel + 1} · {self._btext(self._sel, C_NAME) or '?'} 의 층")

    def _limits(self, k: int) -> tuple[float, float]:
        """블록 k 중심 허용 반폭 ((Lp − L)/2, (Wp − W)/2). 값이 없으면 NaN."""
        b = self._row_block(k)
        p = b.on_block
        if not (0 <= p < k):
            return float("nan"), float("nan")
        return ((_num(self._btext(p, C_L)) - b.length_mm) / 2, (_num(self._btext(p, C_W)) - b.width_mm) / 2)

    def _update_ranges(self) -> None:
        """허용 범위 칸 = ±(Lp − L)/2 · ±(Wp − W)/2(놓이는 곳·크기가 바뀔 때마다)."""
        t = self.block_table
        t.blockSignals(True)
        try:
            for k in range(1, t.rowCount()):
                ax, ay = self._limits(k)
                it = t.item(k, C_RANGE)
                if it is None:
                    continue
                if math.isfinite(ax) and math.isfinite(ay) and ax >= 0 and ay >= 0:
                    it.setText(f"±{fmt_mm(ax)} · ±{fmt_mm(ay)}")
                    it.setToolTip(f"dx {fmt_mm(-ax)} ~ {fmt_mm(ax)} mm · dy {fmt_mm(-ay)} ~ {fmt_mm(ay)} mm")
                else:
                    it.setText("—")
                    it.setToolTip("놓이는 블록보다 크거나 값이 없습니다.")
                it.setData(Qt.ForegroundRole, None)
                it.setData(theme.FAIL_ROLE, None)
        finally:
            t.blockSignals(False)

    # ================================================================ 실시간 검사(블록 모드)
    def check_now(self) -> tuple[Issue, ...]:
        """`validate_package` + `material_modes` → `issues`(오류만), 빨간 칸, `issues_changed`. 1블록 모드는 검사 없음."""
        self._check_timer.stop()
        old = self.issues
        self.issues = _package_errors(self.package()) if self.block_mode else ()
        self._update_ranges()
        self._paint()
        self._update_total()
        self._update_issue_label()
        self._show_balls()
        if self.issues != old or self.block_mode:
            self.issues_changed.emit()
        return self.issues

    def preview_issues(self) -> tuple[Issue, ...]:
        """미리보기 제목·배치 검사 칩용 검사 결과(오류만). 블록 모드 = `issues`(실시간 검사). 1블록 = 같은 검사를 지금 값으로
        돌린 결과 — `issues`·빨간 칸·[PKG 저장]은 건드리지 않는다(1블록은 지금처럼 저장 때 오류 표시)."""
        if self.block_mode:
            return self.issues
        try:
            return _package_errors(self.package())
        except Exception:  # noqa: BLE001 - 미리보기는 보조 표시
            return ()

    def _show_balls(self) -> None:
        """볼 배열 칸의 오류와 볼 수(1블록에서도 고칠 때마다 바로 보인다)."""
        pkg = self.package()
        self.ball_box.set_base(pkg.length_mm, pkg.width_mm)
        if pkg.balls is not None:
            issues = self.preview_issues()
            self.ball_box.show_state(issues, None if issues else package_balls(pkg))
        self._sync_min_height()

    def _update_issue_label(self) -> None:
        """표 바로 밑 검사 한 줄(블록 모드·오류 있을 때만). 글·보임이 바뀌면 최소 높이를 다시 맞춘다(줄 수가 바뀜)."""
        text = issue_summary(self.issues) if self.block_mode else ""
        if text == self.issue_label.text() and self.issue_label.isVisibleTo(self.block_box) == bool(text):
            return
        self.issue_label.setText(text)
        self.issue_label.setToolTip("\n".join(dict.fromkeys(i.message for i in self.issues)) if text else "")
        self.issue_label.setVisible(bool(text))
        self._sync_min_height()

    def _paint(self) -> None:
        """issues → 칠할 칸(배경 FAIL_BG, 글 FAIL_FG, 툴팁 = 검사 문구). 콤보는 툴팁만. 경로로만 구분한다."""
        bt, lt = self.block_table, self.table
        bt.blockSignals(True)
        lt.blockSignals(True)
        try:
            for k in range(bt.rowCount()):
                for col in (C_NAME, C_L, C_W, C_N, C_DX, C_DY):
                    it = bt.item(k, col)
                    if it is None or (k == 0 and col in (C_DX, C_DY)):
                        continue
                    it.setData(Qt.BackgroundRole, None)
                    it.setData(Qt.ForegroundRole, None)
                    it.setData(theme.FAIL_ROLE, None)
                    it.setToolTip("")
                combo = self._on_combo(k)
                if combo is not None:
                    combo.setToolTip("이 블록이 놓이는 블록(그 블록 윗면, dx·dy는 그 블록 중심 기준)")
                sp = self.count_spin(k)
                if sp is not None:
                    sp.setToolTip("이 블록의 층 수(1~10). 바꾸면 이 블록이 선택되고 층이 늘거나 줍니다.")
            for r in range(lt.rowCount()):
                for col in (1, 2, 3):
                    it = lt.item(r, col)
                    if it is not None:
                        it.setData(Qt.BackgroundRole, None)
                        it.setData(Qt.ForegroundRole, None)
                        it.setData(theme.FAIL_ROLE, None)
                        it.setToolTip("")
                combo = lt.cellWidget(r, 4)
                if combo is not None:
                    combo.setToolTip(self._card_note(r))
            if not self.block_mode or not self.issues:
                return
            marks = self._marks()
            for (where, r, col), msgs in marks.items():
                tip = "\n".join(dict.fromkeys(msgs))
                table = bt if where == "block" else lt
                if where == "block" and col == C_RANGE:
                    it = bt.item(r, col)
                    if it is not None:
                        it.setText(" · ".join(dict.fromkeys(msgs)))
                        it.setForeground(QColor(theme.FAIL_FG))
                        it.setData(theme.FAIL_ROLE, True)      # 선택 행에서도 빨간 글이 보이게
                    continue
                if where == "block" and col == C_ON:
                    combo = self._on_combo(r)
                    if combo is not None:
                        combo.setToolTip(tip)
                    continue
                if where == "layer" and col == 4:
                    combo = lt.cellWidget(r, 4)
                    if combo is not None:
                        combo.setToolTip(tip)
                    continue
                it = table.item(r, col)
                if it is None:
                    continue
                it.setBackground(QColor(theme.FAIL_BG))
                it.setForeground(QColor(theme.FAIL_FG))
                it.setData(theme.FAIL_ROLE, True)
                it.setToolTip(tip)
                if where == "block" and col == C_N:
                    sp = self.count_spin(r)
                    if sp is not None:
                        sp.setToolTip(tip)
        finally:
            bt.blockSignals(False)
            lt.blockSignals(False)

    def _marks(self) -> dict[tuple[str, int, int], list[str]]:
        """검사 경로 → 칠할 칸 {("block"|"layer", 행, 열): [문구]} (계약 stage16c §3)."""
        pkg = self.package()
        blocks = pkg.blocks
        flat = [(k, r) for k, ls in enumerate(self.block_layers()) for r in range(len(ls))]
        out: dict[tuple[str, int, int], list[str]] = {}

        def mark(where: str, r: int, col: int, msg: str) -> None:
            out.setdefault((where, r, col), []).append(msg)

        def layer_cell(i: int, col: int, msg: str) -> None:
            if not (0 <= i < len(flat)):
                return
            k, r = flat[i]
            if k == self._sel:
                mark("layer", r, col, msg)
            else:
                mark("block", k, C_N, f"블록 {k + 1} 층 {r + 1}: {msg}")

        for iss in self.issues:
            path, msg = iss.path, iss.message
            m = _BLOCK_PATH.match(path)
            if m:
                i, field = int(m.group(1)), m.group(2) or ""
                if field in _FIELD_COL:
                    if i == 0 and field in ("offset_x_mm", "offset_y_mm"):
                        continue
                    mark("block", i, _FIELD_COL[field], msg)
                    if field in ("offset_x_mm", "offset_y_mm") and i < len(blocks):
                        lim = self._limits(i)[0 if field == "offset_x_mm" else 1]
                        axis = "dx" if field == "offset_x_mm" else "dy"
                        off = getattr(blocks[i], field)
                        mark("block", i, C_RANGE, f"{axis} 숫자가 아님" if not math.isfinite(off)
                             else f"|{axis}| ≤ {fmt_mm(lim)} 초과" if math.isfinite(lim) else f"{axis} 범위 밖")
                elif field == "on_block":
                    mark("block", i, C_ON, msg)
                elif field == "overmold":
                    mark("block", i, C_L, msg)
                    mark("block", i, C_W, msg)
                    inside = mold_indices(pkg)
                    mark("block", i, C_RANGE, "몰딩 안 몰딩" if inside[i] >= 0 else "다이가 밖으로 나감" if i in inside
                         else "감쌀 다이 없음")
                elif not field:
                    if overlap_targets(pkg, i):
                        mark("block", i, C_DX, msg)
                        mark("block", i, C_DY, msg)
                        mark("block", i, C_RANGE, "겹침")
                    else:
                        mark("block", i, C_N, msg)
                continue
            if path == "package.blocks":               # 블록 이름 중복 등: 같은 이름 칸 모두
                names = [b.name for b in blocks]
                for k, nm in enumerate(names):
                    if names.count(nm) > 1:
                        mark("block", k, C_NAME, msg)
                continue
            if path in ("package.length_mm", "package.width_mm"):
                mark("block", 0, C_L if path.endswith("length_mm") else C_W, msg)
                continue
            m = _LAYER_PATH.match(path)
            if m:
                i, field = int(m.group(1)), m.group(2)
                layer_cell(i, {"material_model": 4}.get(field, _LAYER_COL.get(field, 1)), msg)
                continue
            if path == "package.layers":               # 층 이름 중복: 중복 이름 칸
                names = [la.name for la in pkg.layers]
                for i, nm in enumerate(names):
                    if names.count(nm) > 1:
                        layer_cell(i, 1, msg)
        return out

    def _update_total(self) -> None:
        try:
            if not self.block_mode:
                t = sum(la.thickness_mm for la in self.layers())
                self.total_label.setText(f"총 두께 {t:g} mm · 층 {self.table.rowCount()}개")
                return
            mine = self._table_layers(0)
            t = sum(la.thickness_mm for la in mine)
            self.total_label.setText(f"블록 {self._sel + 1} 두께 {t:g} mm · 층 {len(mine)}개")
            pkg = self.package()
            try:
                h = f"{package_height(pkg):.2f} mm"
            except Exception:  # noqa: BLE001 - 값이 비었을 때
                h = "?"
            self._update_overmold()
            self.block_summary.setText(f"외곽 {fmt_mm(pkg.length_mm)} × {fmt_mm(pkg.width_mm)} mm(블록 1) · 총 높이 {h} · "
                                       f"블록 {len(pkg.blocks)}개 · 층 {len(pkg.layers)}개")
        except Exception:  # noqa: BLE001 - 표시 보조
            self.total_label.setText("")


class JigEditor(QWidget):
    """시험 종류별 지그 치수(덮어쓰기, 0 = 프로필 기본), 충격체 재질, 케이스별 하중 조건(속도·질량).
    묶음·칸은 시험 종류 설명서(TestKind.jig_title·jig_fields)에서 만든다. 지그 재질 칸은 `elastic_jig`,
    충격체 칸은 `impactor`인 첫 시험 묶음에 둔다. `owns`(시험 ID → bool)는 이 편집기가 가진 시험(기본 = 공용
    편집기 시험 전부). 하중 표(`loads`)는 이 위젯 밖 '케이스별 하중' 탭에 놓는다(공통 틀)."""
    edited = Signal()                # 사용자가 칸을 고침(load 중에는 내지 않음)

    def __init__(self, parent: QWidget | None = None, owns: Callable[[str], bool] | None = None,
                 defaults: Callable[[str], Mapping[str, float]] | None = None) -> None:
        super().__init__(parent)
        self._owns = owns or _uses_jig_editor
        self._defaults = defaults            # 시험 ID → 프로필 기본값(예: ProjectService.jig_defaults)
        self._loading = False
        self._touched: set[str] = set()  # load 뒤 고친 지그 종류(하중 표 편집은 넣지 않는다)
        self.cases: list[Any] = []
        self.spins: dict[str, dict[str, QDoubleSpinBox]] = {}
        self.groups: dict[str, QGroupBox] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.jig_groups = jig_groups(self._owns)
        self.support_mat_combo = QComboBox()
        self.punch_mat_combo = QComboBox()
        for cb in (self.support_mat_combo, self.punch_mat_combo):
            for k, v in JIG_MATERIAL_LABELS.items():
                cb.addItem(v, k)
        self.impactor_combo = QComboBox()
        for k, v in IMPACTOR_LABELS.items():
            self.impactor_combo.addItem(v, k)
        self.e_spin = _dspin(0.0, 1.0e7, 1, "프리셋")
        self.nu_spin = _dspin(0.0, 0.499, 3, "프리셋")
        self.hourglass_check = QCheckBox("아워글래스(Hourglass) 제어(비우면 Urethane만)")
        self.hourglass_check.setTristate(True)
        self.hourglass_check.setCheckState(Qt.PartiallyChecked)
        self._material_group = self._first_group("elastic_jig")
        self._impactor_group = self._first_group("impactor")
        top = QHBoxLayout()
        top.setSpacing(8)
        for kind, (title, keys) in self.jig_groups.items():
            gtitle, labels = unit_title(title, [lab for _k, lab in keys])
            box = QGroupBox(gtitle)
            form = QFormLayout(box)
            form.setVerticalSpacing(4)
            form.setHorizontalSpacing(8)
            self.spins[kind] = {}
            for (key, _lab), lab in zip(keys, labels):
                sp = _dspin(*JIG_LIMITS, 3, DEFAULT_TEXT)
                sp.setFixedWidth(FIELD_WIDTH)
                self.spins[kind][key] = sp
                form.addRow(lab, sp)
            if kind == self._material_group:
                form.addRow("받침 재질", self.support_mat_combo)
                form.addRow("압자 재질", self.punch_mat_combo)
            if kind == self._impactor_group:
                form.addRow("충격체 재질", self.impactor_combo)
                form.addRow("E [MPa]", self.e_spin)
                form.addRow("ν", self.nu_spin)
                form.addRow(self.hourglass_check)
            self.groups[kind] = box
            top.addWidget(box, 1)
        for sp in (self.e_spin, self.nu_spin):
            sp.setFixedWidth(FIELD_WIDTH)
        lay.addLayout(top)
        # 하중 표: 이 편집기 시험의 케이스만(전용 패널 시험(CHIT)의 하중은 그 패널이 소유). 놓는 자리는 패널이 정한다.
        self.loads = CaseLoadTable(lambda c: self._owns(c.test_id))
        self.load_table = self.loads.table
        self.hint = QLabel(jig_default_hint(self.jig_groups, self._defaults))
        self.hint.setWordWrap(True)
        theme.muted(self.hint)
        lay.addWidget(self.hint)
        lay.addStretch(1)
        def emit(kind: str) -> Callable[..., None]:
            return lambda *_a: self._emit_edited(kind)
        for kind, group in self.spins.items():
            for sp in group.values():
                sp.valueChanged.connect(emit(kind))
        for cb in (self.support_mat_combo, self.punch_mat_combo):
            cb.currentIndexChanged.connect(emit(self._material_group))
        self.impactor_combo.currentIndexChanged.connect(emit(self._impactor_group))
        for sp in (self.e_spin, self.nu_spin):
            sp.valueChanged.connect(emit(self._impactor_group))
        self.hourglass_check.stateChanged.connect(emit(self._impactor_group))
        self.loads.edited.connect(emit(""))

    def _first_group(self, flag: str) -> str:
        return next((tid for tid in self.jig_groups if getattr(TEST_KINDS.get(tid), flag, False)), "")

    def _emit_edited(self, kind: str = "") -> None:
        if not self._loading:
            if kind:
                self._touched.add(kind)
            self.edited.emit()

    @property
    def jig_touched(self) -> bool:
        """load 뒤 지그 치수·재질·충격체 칸을 고쳤다(하중 표 편집은 아니다)."""
        return bool(self._touched)

    def jig_edited_for(self, link_kind: str | None) -> bool:
        """load 뒤 그 시험 레시피 연결(TestKind.recipe_link) 시험의 지그 칸을 고쳤다(재확정 대상)."""
        return link_kind is not None and any(getattr(TEST_KINDS.get(k), "recipe_link", None) == link_kind
                                             for k in self._touched)

    @property
    def bend_jig_edited(self) -> bool:
        """load 뒤 굽힘 지그 치수·재질을 고쳤다(굽힘 시험 레시피 재확정 대상: TestKind.recipe_link == "bend").
        하중(속도·질량·종료 시간)만 고친 것은 아니다."""
        return self.jig_edited_for("bend")

    def load(self, cases) -> None:  # noqa: ANN001
        self._loading = True
        try:
            self._load(cases)
        finally:
            self._loading = False

    def _load(self, cases) -> None:  # noqa: ANN001
        self.cases = list(cases)
        self._touched.clear()
        for kind, box in self.groups.items():
            mine = [c for c in self.cases if c.test_id == kind]
            box.setVisible(bool(mine))
            ov = dict(mine[0].jig_overrides) if mine else {}
            for key, sp in self.spins[kind].items():
                sp.setValue(float(ov.get(key, 0.0)))
            if kind == self._material_group:
                sm = mine[0].support_material if mine else "steel"
                pm = mine[0].punch_material if mine else "steel"
                self.support_mat_combo.setCurrentIndex(max(0, self.support_mat_combo.findData(sm)))
                self.punch_mat_combo.setCurrentIndex(max(0, self.punch_mat_combo.findData(pm)))
            if kind == self._impactor_group:
                imp = mine[0].impactor if mine else None
                spec = imp or ImpactorSpec()
                self.impactor_combo.setCurrentIndex(max(0, self.impactor_combo.findData(spec.material)))
                self.e_spin.setValue(spec.e_mpa or 0.0)
                self.nu_spin.setValue(spec.nu or 0.0)
                self.hourglass_check.setCheckState(
                    Qt.PartiallyChecked if spec.hourglass is None else (Qt.Checked if spec.hourglass else Qt.Unchecked))
        self.loads.load(self.cases)

    def overrides(self, kind: str) -> dict[str, float]:
        return {k: float(sp.value()) for k, sp in self.spins[kind].items() if sp.value() > 0}

    def jig_materials(self) -> tuple[str, str]:
        return str(self.support_mat_combo.currentData()), str(self.punch_mat_combo.currentData())

    def impactor(self) -> ImpactorSpec | None:
        mat = str(self.impactor_combo.currentData())
        st = self.hourglass_check.checkState()
        hg = None if st == Qt.PartiallyChecked else st == Qt.Checked
        e = self.e_spin.value() or None
        nu = self.nu_spin.value() or None
        if mat == "rigid" and hg is None and e is None and nu is None:
            return None                   # 강체·기본 = 지정 없음(덱 바이트 동일)
        return ImpactorSpec(mat, e, nu, hg)  # type: ignore[arg-type]

    def changed_cases(self) -> list[Any]:
        return self.loads.changed_cases()

    def sync_cases(self, cases) -> None:  # noqa: ANN001
        """케이스 목록만 다시 맞춘다. 화면의 지그 치수·재질·충격체 값과 남은 케이스의 하중 입력은 그대로 둔다
        (`load`는 첫 케이스 저장값으로 칸을 덮어쓴다)."""
        self._loading = True
        try:
            self.cases = list(cases)
            for kind, box in self.groups.items():
                box.setVisible(any(c.test_id == kind for c in self.cases))
            self.loads.sync_cases(self.cases)
        finally:
            self._loading = False

    def apply(self, service) -> list[str]:  # noqa: ANN001 - ProjectService
        """지그 덮어쓰기(종류별 통째 교체) → 충격체 → 하중 조건. 바꾼 내용 요약을 돌려준다.

        편집기를 읽은 뒤 지운 케이스(2단계 조건 삭제·3단계 케이스 삭제)는 빼고 저장한다. 그래도 케이스를
        못 찾으면(NOT_FOUND) 화면 값은 두고 케이스 목록만 다시 읽은 뒤 오류를 올린다 — 다음 저장은 된다."""
        live = service.load().cases
        ids = {c.case_id for c in live}
        if any(c.case_id not in ids for c in self.cases):
            self.sync_cases([c for c in self.cases if c.case_id in ids])
        try:
            return self._apply(service)
        except MatfitError as e:
            if e.code == ErrorCode.NOT_FOUND:
                self.sync_cases(service.load().cases)
            raise

    def _apply(self, service) -> list[str]:  # noqa: ANN001
        done: list[str] = []
        for kind, (title, _keys) in self.jig_groups.items():
            ids = [c.case_id for c in self.cases if c.test_id == kind]
            if not ids:
                continue
            ov = self.overrides(kind)
            service.set_jig_overrides(ids, ov)
            done.append(f"{title} {len(ids)}건" + (f"({', '.join(ov)})" if ov else "(기본)"))
            if kind == self._impactor_group:
                service.set_impactor(ids, self.impactor())
            if kind == self._material_group:
                sm, pm = self.jig_materials()
                service.set_jig_materials(ids, sm, pm)
                done.append(f"지그 재질 받침 {JIG_MATERIAL_LABELS[sm]} · 압자 {JIG_MATERIAL_LABELS[pm]}")
        done.extend(self.loads.apply(service))
        return done


class BendMethodEditor(QWidget):
    """굽힘 시험 레시피(방법) 지그·치수(단계 18 E): 시험(3점/4점, 그 방법 케이스가 없을 때만 바꿈), 지그 칸(덮어쓰기,
    0 = 프로필 기본, 묶음은 `jig_groups` 그대로), 받침·압자 재질(`elastic_jig` 시험), 지그↔시편 마찰(`FrictionBox` →
    `BendMethod.friction_*`), 패키지 메쉬 크기(`BendMethod.pkg_mesh`: 메쉬 설정에서 바꾼 칸만)와 요소 계산 방식(`pkg_element`). 칸을 고치면 `edited`; 저장은
    패널이 한다([미리보기]·[시험 레시피 확정]·방법 전환·다시 읽기 때 `method()`를 저장). 손대지 않은 칸은 읽은 값(정확한 float)을 그대로 돌려준다(해시 그대로)."""
    edited = Signal()

    def __init__(self, tests: tuple[str, ...], parent: QWidget | None = None,
                 defaults: Callable[[str], Mapping[str, float]] | None = None,
                 mesh_of: Callable[[str], Any] | None = None, targets: Callable[[], Any] = tuple) -> None:
        """`mesh_of` = 메쉬 설정 ID → `MeshSpec`(없거나 읽지 못하면 메쉬 크기 칸을 끈다), `targets` = 요소 수를 어림할 PKG들."""
        super().__init__(parent)
        self._mesh_of, self._targets = mesh_of, targets
        self._mesh_base: Any = None
        self._method: Any = None
        self._loading = False
        self._dirty = False
        self.tests = tuple(tests)
        self.test_combo = QComboBox()
        for tid in self.tests:
            k = TEST_KINDS.get(tid)
            self.test_combo.addItem(k.label if k is not None else tid, tid)
        self.mesh_label = QLabel("")
        theme.muted(self.mesh_label)
        self.mesh_label.setToolTip("메쉬를 만드는 방식입니다. 요소 크기는 아래 '패키지 메쉬 크기'에서 바꿉니다.")
        self.jig_groups = jig_groups(lambda t: t in self.tests)
        self.spins: dict[str, dict[str, QDoubleSpinBox]] = {}
        self.groups: dict[str, QGroupBox] = {}
        self.support_mat_combo = QComboBox()
        self.punch_mat_combo = QComboBox()
        for cb in (self.support_mat_combo, self.punch_mat_combo):
            for k, v in JIG_MATERIAL_LABELS.items():
                cb.addItem(v, k)
        self._material_group = next((t for t in self.jig_groups if getattr(TEST_KINDS.get(t), "elastic_jig", False)), "")
        jig_col = QVBoxLayout()
        jig_col.setContentsMargins(0, 0, 0, 0)
        labels: list[QLabel] = []
        for tid, (title, keys) in self.jig_groups.items():
            gtitle, labs = unit_title(title, [lab for _k, lab in keys])
            box = QGroupBox(gtitle)
            form = QFormLayout(box)
            form.setVerticalSpacing(4)
            form.setHorizontalSpacing(8)
            self.spins[tid] = {}
            for (key, _lab), lab in zip(keys, labs):
                sp = _dspin(*JIG_LIMITS, 3, DEFAULT_TEXT)
                sp.setFixedWidth(FIELD_WIDTH)
                self.spins[tid][key] = sp
                form.addRow(lab, sp)
            if tid == self._material_group:
                form.addRow("받침 재질", self.support_mat_combo)
                form.addRow("압자 재질", self.punch_mat_combo)
            for r in range(form.rowCount()):
                item = form.itemAt(r, QFormLayout.LabelRole)
                if item is not None and isinstance(item.widget(), QLabel):
                    labels.append(item.widget())
            self.groups[tid] = box
            jig_col.addWidget(box)
        self.mesh_box = QGroupBox("패키지 메쉬 크기 [mm]")
        mesh_form = QFormLayout(self.mesh_box)
        mesh_form.setVerticalSpacing(4)
        mesh_form.setHorizontalSpacing(8)
        self.mesh_spins: dict[str, QDoubleSpinBox | QSpinBox] = {}
        for key, lab in PKG_MESH_LABELS.items():
            lo, hi = PKG_MESH_LIMITS[key]
            box_: QDoubleSpinBox | QSpinBox
            if key == "min_elements_per_layer":
                box_ = QSpinBox()
                box_.setRange(int(lo), int(hi))
                box_.setKeyboardTracking(False)
            else:
                box_ = _dspin(lo, hi, 1 if key == "max_aspect_ratio" else 3)
                box_.setSingleStep(5.0 if key == "max_aspect_ratio" else 0.05)
            box_.setFixedWidth(FIELD_WIDTH)
            self.mesh_spins[key] = box_
            name = QLabel(lab)
            labels.append(name)
            mesh_form.addRow(name, box_)
        self.element_combo = QComboBox()
        for value, text in PKG_ELEMENT_LABELS.items():
            self.element_combo.addItem(text, value)
        name = QLabel("요소 계산 방식")
        labels.append(name)
        mesh_form.addRow(name, self.element_combo)
        self.mesh_note = QLabel("")
        self.mesh_note.setWordWrap(True)
        mesh_form.addRow(self.mesh_note)
        jig_col.addWidget(self.mesh_box)
        self.friction = FrictionBox()                   # 지그 묶음 아래 같은 열(칸 왼쪽 끝을 맞춘다)
        align_form_labels(labels + self.friction.labels())
        jig_col.addWidget(self.friction)
        self.warn_label = QLabel("")
        self.warn_label.setWordWrap(True)
        theme.set_tone(self.warn_label, "warning")
        self.warn_label.setVisible(False)
        self.hint = QLabel(jig_default_hint(self.jig_groups, defaults))
        self.hint.setWordWrap(True)
        theme.muted(self.hint)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(QLabel("시험"))
        head.addWidget(self.test_combo)
        head.addWidget(self.mesh_label, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addLayout(head)
        lay.addWidget(self.warn_label)
        lay.addLayout(jig_col)
        lay.addWidget(self.hint)
        lay.addStretch(1)
        for group in self.spins.values():
            for sp in group.values():
                sp.valueChanged.connect(lambda *_a: self._changed())
        for cb in (self.support_mat_combo, self.punch_mat_combo):
            cb.currentIndexChanged.connect(lambda *_a: self._changed())
        self.friction.edited.connect(self._changed)
        for sp in self.mesh_spins.values():
            sp.valueChanged.connect(lambda *_a: self._mesh_changed())
        self.element_combo.currentIndexChanged.connect(lambda *_a: self._mesh_changed())
        self.test_combo.currentIndexChanged.connect(lambda *_a: self._test_changed())
        self.load(None)

    # ---------------------------------------------------------------- 값
    @property
    def dirty(self) -> bool:
        """load 뒤 칸을 고쳤다(아직 저장 안 함)."""
        return self._dirty

    def current_test(self) -> str:
        return str(self.test_combo.currentData() or (self.tests[0] if self.tests else ""))

    def load(self, method: Any, has_cases: bool = False) -> None:
        """방법 값을 칸에 채운다(`edited` 없음). method None이면 칸을 끈다."""
        self._loading = True
        try:
            self._method = method
            self._dirty = False
            on = method is not None
            for w in (self.test_combo, self.support_mat_combo, self.punch_mat_combo, self.friction):
                w.setEnabled(on)
            self._load_mesh(method)
            if not on:
                self.mesh_label.setText("")
                self.warn_label.setVisible(False)
                self._show_group(self.current_test())
                for group in self.spins.values():
                    for sp in group.values():
                        sp.setEnabled(False)
                return
            i = self.test_combo.findData(method.test_id)
            if i >= 0:
                self.test_combo.setCurrentIndex(i)
            self.test_combo.setEnabled(not has_cases)
            self.test_combo.setToolTip("이 시험 레시피를 쓰는 케이스가 있어 시험을 바꿀 수 없습니다." if has_cases else
                                       "3점·4점 굽힘(케이스가 없을 때만 바꿉니다).")
            ov = dict(method.jig_overrides)
            for tid, group in self.spins.items():
                for key, sp in group.items():
                    sp.setEnabled(True)
                    sp.setValue(float(ov.get(key, 0.0)) if tid == method.test_id else 0.0)
            for cb, v in ((self.support_mat_combo, method.support_material),
                          (self.punch_mat_combo, method.punch_material)):
                cb.setCurrentIndex(max(0, cb.findData(v)))
            self.friction.set_values(method.friction_static, method.friction_dynamic, method.friction_decay)
            self.mesh_label.setText(f"메쉬 설정: {method.mesh_id}")
            self.refresh_mesh_note()
            own = [c.key for c in method.conditions if any(
                getattr(c, f) is not None for f in ("jig_profile_id", "jig_overrides", "support_material",
                                                    "punch_material", "friction_static", "friction_dynamic",
                                                    "friction_decay"))]
            self.warn_label.setText(f"⚠ 조건 {', '.join(own)}에 예전 버전 프로젝트에서 옮긴 별도 지그·마찰 값이 있습니다(이 칸보다 우선)."
                                    if own else "")
            self.warn_label.setVisible(bool(own))
            self._show_group(method.test_id)
        finally:
            self._loading = False

    def method(self) -> Any:
        """화면 값을 쓴 방법(손대지 않았으면 읽은 방법 그대로). 읽은 방법이 없으면 None."""
        m = self._method
        if m is None or not self._dirty:
            return m
        tid = self.current_test()
        same = tid == m.test_id
        kind = TEST_KINDS.get(tid)
        old = dict(m.jig_overrides) if same else {}
        ov: dict[str, float] = {}
        for key, sp in self.spins.get(tid, {}).items():
            v = float(sp.value())
            if v <= 0:
                continue
            o = old.get(key)
            ov[key] = float(o) if o is not None and abs(in_range(sp, float(o)) - v) <= 5e-4 else v
        if tid == self._material_group:
            sm, pm = str(self.support_mat_combo.currentData()), str(self.punch_mat_combo.currentData())
        else:
            sm, pm = (m.support_material, m.punch_material) if same else ("rigid", "rigid")
        fs, fd, dc = self.friction.values()
        return replace(m, test_id=tid, jig_profile_id=m.jig_profile_id if same or kind is None else kind.default_jig,
                       jig_overrides=tuple(sorted(ov.items())), support_material=sm, punch_material=pm,
                       friction_static=fs, friction_dynamic=fd, friction_decay=dc, pkg_mesh=self._pkg_mesh(m),
                       pkg_element=str(self.element_combo.currentData()))

    def mark_saved(self, method: Any) -> None:
        """저장한 방법을 기준으로(칸은 그대로) 미저장 표시를 지운다."""
        self._method = method
        self._dirty = False

    # ---------------------------------------------------------------- 패키지 메쉬 크기
    def _load_mesh(self, method: Any) -> None:
        """메쉬 설정에 방법 값을 얹어 칸을 채운다. 메쉬 설정을 읽을 수 없으면 칸을 끈다."""
        self._mesh_base = None
        if method is not None and self._mesh_of is not None:
            try:
                self._mesh_base = self._mesh_of(method.mesh_id)
            except MatfitError:
                pass                                    # 없는 메쉬 설정: 저장·미리보기가 까닭을 알린다
        self.mesh_box.setEnabled(self._mesh_base is not None)
        self.mesh_note.setText("")
        element = DEFAULT_PKG_ELEMENT if method is None else method.pkg_element
        self.element_combo.setCurrentIndex(max(0, self.element_combo.findData(element)))
        if self._mesh_base is not None:
            now = resolve_mesh(self._mesh_base, method.pkg_mesh)
            for key, sp in self.mesh_spins.items():
                sp.setValue(getattr(now, key))

    def _pkg_mesh(self, m: Any) -> PkgMesh:
        """화면의 메쉬 크기(메쉬 설정과 같은 칸은 비움). 손대지 않은 칸은 읽은 값 그대로."""
        if self._mesh_base is None:
            return m.pkg_mesh
        old = resolve_mesh(self._mesh_base, m.pkg_mesh)
        vals: dict[str, Any] = {}
        for key, sp in self.mesh_spins.items():
            o, v = getattr(old, key), sp.value()
            digits = 0 if isinstance(sp, QSpinBox) else sp.decimals()
            vals[key] = o if abs(in_range(sp, o) - v) <= 0.5 * 10.0 ** -digits else v
        return own_values(self._mesh_base, PkgMesh(**vals))

    def refresh_mesh_note(self) -> None:
        """대상 PKG의 요소 수 어림과 경고(칸·대상·위치 조건이 바뀔 때)."""
        if self._mesh_base is None or self._method is None:
            return

        def sizes(spec: Any) -> tuple[float, float, float, int]:
            return spec.target_size_x_mm, spec.target_size_y_mm, spec.max_size_z_mm, spec.min_elements_per_layer

        now = resolve_mesh(self._mesh_base, self._pkg_mesh(self._method))
        swaps = {c.bend_line == "along_length" for c in self._method.conditions} or {False}
        text, warned = mesh_note(tuple(self._targets()), sizes(now), sizes(self._mesh_base), now.max_aspect_ratio,
                                 swaps=swaps, bending=self.element_combo.currentData() == "one_point")
        self.mesh_note.setText(text or "대상 PKG를 켜면 요소 수를 보입니다")
        theme.set_tone(self.mesh_note, "warning" if warned else "")

    def _mesh_changed(self) -> None:
        if not self._loading:
            self.refresh_mesh_note()
        self._changed()

    # ---------------------------------------------------------------- 내부
    def _show_group(self, tid: str) -> None:
        for t, box in self.groups.items():
            box.setVisible(t == tid)

    def _test_changed(self) -> None:
        self._show_group(self.current_test())
        self._changed()

    def _changed(self, *_a: object) -> None:
        if self._loading or self._method is None:
            return
        self._dirty = True
        self.edited.emit()


__all__ = ["PackageEditor", "JigEditor", "BendMethodEditor", "CaseLoadTable", "MODE_LABELS", "IMPACTOR_LABELS", "JIG_ZERO_HINT", "jig_groups",
           "jig_default_hint", "kind_of"]
