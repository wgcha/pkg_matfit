"""소형충격(CHIT) 서브탭("2. 모델" 안)과 최적화 계획 탭의 케이스 ↔ 시험 레시피 연결 표.

흐름: 시험기 .k 가져오기(또는 대역 시험기) → 파트 역할(고정/대체/제외)·인터페이스(둘 다 바꾸면 바로 저장) →
[새 시험 레시피] → 지지/받침판/PCB/패키지 위치/팁/메쉬 칸 → [미리보기](3D: 고정 시험기 회색 + 생성 파트 색,
검사) → [시험 레시피 확정](불변 스냅샷; 미리보기가 최신이 아니면 생성·검사부터 하고, 검사 실패면 확정하지 않음).

UI는 `App.rigs`(RigService)·`App.rig_recipes`(RigRecipeService)·`ProjectService.link_rig_recipe`만 부른다.
폼 ↔ 초안 변환·즉시 검사는 `ui/chit_model.py`(Qt 비의존). 생성(~0.5 s)·확정(model.k 쓰기)·가져오기는
`BackgroundTask`(QThread)로 돌리고 진행 표시를 띄운다.
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGridLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QProgressBar, QPushButton, QScrollArea,
                               QListWidget, QListWidgetItem, QSpinBox, QSplitter, QTableWidgetItem, QTabWidget,
                               QVBoxLayout, QWidget)

from ap_pkg_matfit.application.rig_recipes import snapshot_dir
from ap_pkg_matfit.application.rig_service import section_force
from ap_pkg_matfit.domain.chit_diagnose import diagnose
from ap_pkg_matfit.domain.chit_geometry import rig_board_candidate
from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import _files, chit_model as cm, theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui._tasks import BackgroundTask
from ap_pkg_matfit.ui.chit_diagram import ChitDiagram
from ap_pkg_matfit.ui.mesh_view import ROLE_COLORS, MeshViewer
from ap_pkg_matfit.ui.pages.model_editors import CaseLoadTable
from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO, TODO, RecipeSteps
from ap_pkg_matfit.ui.view_models import describe_error

STANDIN_ID = "chit_standin"
PART_COLUMNS = ("PID", "이름", "요소", "절점", "bbox 치수 [mm]", "출처", "역할")
C_ROLE = len(PART_COLUMNS) - 1
# 칸 묶음 → 열(지그·위치 | PCB | 팁·메쉬). 지지/받침판은 하중 조건에 맞는 것만 보인다.
_GROUP_COLUMN = {"supports": 0, "plate": 0, "placement": 0, "pcb": 1, "tip": 2, "mesh": 2}
AUTOSAVE_MS = 400              # 인터페이스 값 변경 → 자동 저장까지 지연(연달아 바꿀 때 한 번만 저장)


def link_key(recipe_id: str, recipe_hash: str) -> str:
    """연결 콤보 항목 값(`id|hash`)."""
    return f"{recipe_id}|{recipe_hash}"


def _time_text(ts: float | None) -> str:
    return _dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S") if ts else "-"


class ChitPanel(QWidget):
    """시험기(CHIT) 서브탭."""
    recipe_confirmed = Signal(str, str)        # recipe_id, recipe_hash
    pkg_tab_requested = Signal()                # 단계 표시줄 ① PKG를 누름

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self.rigs = getattr(app, "rigs", None)
        self.recipes = getattr(app, "rig_recipes", None)
        self._task: BackgroundTask | None = None
        self._pending: tuple[str, Callable[[object], None]] = ("", lambda _r: None)
        self._draft: Any = None                # 현재 초안(RigRecipeDraft)
        self._rig_pcb_hint = 0                 # 현재 시험기 역할에서 쓸 시험기 PCB(0 = 지그·PCB 생성)
        self._preview: Any = None               # 마지막 ChitPreview
        self._preview_values: dict[str, Any] | None = None
        self._confirmed: Any = None             # 현재 레시피의 최신 확정(RigRecipe)
        self._confirmed_values: dict[str, Any] | None = None
        self._pkg_hashes: dict[str, str] = {}   # 지금 프로젝트 PKG 형상 해시(reload_packages가 채움)
        self._preview_pkg: str | None = None    # 미리보기를 만들 때의 PKG 형상 해시
        self._stale_cases: tuple[str, ...] = ()  # PKG가 바뀐 확정본에 연결된 chit 케이스
        self._loading = False

        # ---------------------------------------------------------- 시험기
        self.rig_combo = QComboBox()
        self.rig_combo.setMinimumWidth(160)
        self.rig_id_edit = QLineEdit()
        self.rig_id_edit.setPlaceholderText("새 rig ID(비우면 파일 이름)")
        self.import_btn = QPushButton("시험기 .k 라이브러리에 등록…")
        self.standin_btn = QPushButton("대역 시험기 사용")
        self.standin_badge = QLabel("대역 시험기")
        theme.set_badge(self.standin_badge, "info")
        self.mesh_badge = QLabel("메쉬 없음 — 검토만 가능, 실행 불가")
        theme.set_badge(self.mesh_badge, "danger")
        for b in (self.standin_badge, self.mesh_badge):
            b.setVisible(False)
        self.rig_info = QLabel("시험기를 가져오세요.")
        theme.muted(self.rig_info)
        self.part_table = theme.Table(PART_COLUMNS, "시험기를 가져오면 파트가 표시됩니다.")
        self.part_table.verticalHeader().setDefaultSectionSize(32)
        self.axis_combo = QComboBox()
        for a in ("-x", "+x", "-y", "+y", "-z", "+z"):
            self.axis_combo.addItem(a, a)
        self.mount_combo = QComboBox()
        self.center_spins = [self._dspin(-1.0e5, 1.0e5, 3) for _ in range(3)]
        self.force_combo = QComboBox()
        self.iface_note = QLabel("값을 바꾸면 바로 저장됩니다.")
        theme.muted(self.iface_note)
        self._iface_filling = False
        self._iface_rig: str | None = None     # 자동 저장을 기다리는 인터페이스의 rig
        self._iface_timer = QTimer(self)
        self._iface_timer.setSingleShot(True)
        self._iface_timer.setInterval(AUTOSAVE_MS)
        self._iface_timer.timeout.connect(self._flush_interface)
        self._confirm_after = False             # [시험 레시피 확정]이 먼저 미리보기를 만드는 중
        self.issue_table = theme.Table(["위치", "내용"], "판독 경고가 없습니다.")
        self.drop_table = theme.Table(["종류", "ID", "사유"], "시험 레시피를 확정하면 rig_fixed.k 제외·삭제 보고가 표시됩니다.")
        self.drop_label = QLabel("")
        theme.muted(self.drop_label)
        self.drop_label.setWordWrap(True)

        rig_tab = QWidget()
        rl = QVBoxLayout(rig_tab)
        rl.setContentsMargins(0, 8, 0, 0)
        rl.setSpacing(8)
        r1 = QHBoxLayout()
        r1.setSpacing(6)
        r1.addWidget(QLabel("시험기"))
        r1.addWidget(self.rig_combo, 1)
        r1.addWidget(self.standin_btn)
        r1.addWidget(self.import_btn)
        rl.addLayout(r1)
        r2 = QHBoxLayout()
        r2.setSpacing(6)
        r2.addWidget(self.rig_id_edit, 1)
        r2.addWidget(self.standin_badge)
        r2.addWidget(self.mesh_badge)
        rl.addLayout(r2)
        rl.addWidget(self.rig_info)
        iface = QWidget()
        il = QFormLayout(iface)
        il.setContentsMargins(4, 8, 4, 4)
        il.setVerticalSpacing(6)
        il.addRow("충격 축", self.axis_combo)
        il.addRow("장착 파트", self.mount_combo)
        crow = QHBoxLayout()
        for lab, sp in zip("xyz", self.center_spins):
            crow.addWidget(QLabel(lab))
            crow.addWidget(sp, 1)
        il.addRow("장착 중심 [mm]", crow)
        il.addRow("힘 채널", self.force_combo)
        il.addRow("", self.iface_note)
        drop = QWidget()
        dl = QVBoxLayout(drop)
        dl.setContentsMargins(0, 6, 0, 0)
        dl.addWidget(self.drop_label)
        dl.addWidget(self.drop_table, 1)
        self.rig_sub = QTabWidget()
        self.rig_sub.addTab(iface, "인터페이스")
        self.rig_sub.addTab(self.issue_table, "판독 경고")
        self.rig_sub.addTab(drop, "rig_fixed 제외·삭제")
        rsplit = QSplitter(Qt.Vertical)
        rsplit.setChildrenCollapsible(False)
        rsplit.addWidget(self.part_table)
        rsplit.addWidget(self.rig_sub)
        rsplit.setSizes([330, 150])
        rl.addWidget(rsplit, 1)

        # ---------------------------------------------------------- 지그·PCB·팁
        self.recipe_combo = QComboBox()
        self.recipe_combo.setMinimumWidth(170)
        self.new_id_edit = QLineEdit()
        self.new_id_edit.setPlaceholderText("새 레시피 ID (비우면 자동)")
        self.new_id_edit.setMinimumWidth(170)
        self.new_id_edit.setToolTip("영문 소문자·숫자·_·-만, 첫 글자는 소문자나 숫자, 64자 이내")
        self.new_btn = QPushButton("새 시험 레시피")
        self.new_btn.setToolTip("현재 시험기·하중 조건으로 새 시험 레시피 초안을 만듭니다(대체 파트 치수로 채움).")
        self.load_combo = QComboBox()
        for k, v in cm.LOAD_LABELS.items():
            self.load_combo.addItem(v, k)
        self.side_combo = QComboBox()
        for k, v in cm.SIDE_LABELS.items():
            self.side_combo.addItem(v, k)
        self.package_combo = QComboBox()        # 단계 9: 시험 레시피 패키지(적층·가져온 모델)
        self.package_combo.setToolTip("시험 레시피가 쓰는 패키지. 가져온 모델(.k)은 2. 모델 > PKG 탭에서 만듭니다.")
        self.rot_combo = QComboBox()
        self.rot_combo.addItem("0°", 0)
        self.rot_combo.addItem("90°", 90)
        self.tip_mat_combo = QComboBox()
        for k, v in cm.TIP_MATERIALS.items():
            self.tip_mat_combo.addItem(v, k)
        self.tip_mesh_label = QLabel("-")
        self.tip_mesh_label.setWordWrap(True)
        self.tip_mesh_label.setToolTip("팁 곡면(타격면)이 매끄럽도록 원주·반경 분할을 '곡면 요소'·'곡면 각도' 중 "
                                       "작은 크기에 맞춰 자동으로 늘리고(직접 넣은 분할보다 작아지지 않음), "
                                       "축 방향은 '앞면 첫 층'에서 1.25배씩 '팁 축 방향' 크기까지 키웁니다. "
                                       "Δt는 팁 최소 길이 / 팁 재질 파속 추정이며, 모델 전체 Δt는 가장 작은 요소가 정합니다.")
        self.tip_mass_label = QLabel("-")
        self.tip_mass_label.setToolTip("지름·길이·곡률 R로 만든 팁 체적 × 재질 밀도(강체는 Steel 밀도). "
                                       "해석에 쓰는 질량은 케이스의 충격체 질량입니다.")
        self.pocket_check = QCheckBox("후면 홈(음각)")
        self.spins: dict[str, QDoubleSpinBox | QSpinBox] = {}
        self.groups: dict[str, QGroupBox] = {}
        grid = QHBoxLayout()
        grid.setSpacing(8)
        cols = [QVBoxLayout() for _ in range(3)]
        for c in cols:
            c.setSpacing(8)
            grid.addLayout(c, 1)
        for gk, title, fields in cm.GROUPS:
            box = QGroupBox(title)
            form = QFormLayout(box)
            form.setVerticalSpacing(4)
            form.setHorizontalSpacing(8)
            if gk == "tip":                  # 재질을 먼저 고른다(밀도 → 계산 질량)
                form.addRow("재질", self.tip_mat_combo)
            for f in fields:
                sp: QDoubleSpinBox | QSpinBox
                if f.integer:
                    sp = QSpinBox()
                    sp.setRange(int(f.lo), int(f.hi))
                    sp.setKeyboardTracking(False)
                else:
                    sp = self._dspin(f.lo, f.hi, f.decimals)
                sp.setMaximumWidth(96)
                sp.valueChanged.connect(self._form_changed)
                self.spins[f.key] = sp
                form.addRow(f.label, sp)
            if gk == "plate":
                form.addRow("", self.pocket_check)
            if gk == "placement":
                form.addRow("회전", self.rot_combo)
            if gk == "tip":
                form.addRow("계산 질량", self.tip_mass_label)
            if gk == "mesh":
                form.addRow(self.tip_mesh_label)
            self.groups[gk] = box
            cols[_GROUP_COLUMN[gk]].addWidget(box)
        for c in cols:
            c.addStretch(1)
        for c in (self.load_combo, self.side_combo, self.rot_combo, self.tip_mat_combo, self.package_combo):
            c.currentIndexChanged.connect(self._form_changed)
        self.pocket_check.toggled.connect(self._form_changed)
        holder = QWidget()
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(0, 0, 4, 0)
        self.rig_board_note = QLabel("")       # 시험기 지그·PCB를 그대로 쓸 때 안내(그때 지그·PCB 칸은 숨긴다)
        self.rig_board_note.setWordWrap(True)
        theme.set_badge(self.rig_board_note, "info")
        self.rig_board_note.setVisible(False)
        hl.addWidget(self.rig_board_note)
        # 타점 조건: 시험기·팁 고정, 지그·PCB·패키지를 충격 축에 수직인 평면에서 옮긴다
        self.point_a = self._dspin(-500.0, 500.0, 3)
        self.point_b = self._dspin(-500.0, 500.0, 3)
        for sp in (self.point_a, self.point_b):
            sp.setMaximumWidth(96)
        self.point_apply_btn = QPushButton("타점 적용")
        self.point_apply_btn.setToolTip("시험기와 팁은 그대로 두고 지그·PCB·패키지를 옮겨 팁이 이 위치를 치게 합니다.")
        self.point_new_btn = QPushButton("이 타점으로 조건 추가")
        self.point_new_btn.setToolTip("현재 초안을 복사해 새 시험 레시피(조건)를 만들고 타점을 적용합니다. "
                                      "확정하면 같은 방향의 케이스에 자동으로 연결합니다.")
        self.point_box = QGroupBox("타점 조건 — 패키지 중심에서 팁 축까지 [mm] (충격 축 -x면 a = Y, b = Z)")
        pbl = QHBoxLayout(self.point_box)
        pbl.addWidget(QLabel("a"))
        pbl.addWidget(self.point_a)
        pbl.addWidget(QLabel("b"))
        pbl.addWidget(self.point_b)
        pbl.addWidget(self.point_apply_btn)
        pbl.addWidget(self.point_new_btn)
        pbl.addStretch(1)
        hl.addWidget(self.point_box)
        self.point_apply_btn.clicked.connect(lambda: self.apply_impact_point(self.point_a.value(), self.point_b.value()))
        self.point_new_btn.clicked.connect(lambda: self.add_impact_condition(self.point_a.value(),
                                                                             self.point_b.value()))
        hl.addLayout(grid)
        self.diagram = ChitDiagram()            # 입력 변수 도식(포커스된 칸 강조)
        dbox = QGroupBox("변수 도식 — 칸을 누르면 그 값이 빨간 치수선으로 표시됩니다")
        dl = QVBoxLayout(dbox)
        dl.setContentsMargins(6, 6, 6, 6)
        dl.addWidget(self.diagram)
        hl.addWidget(dbox)
        hl.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(holder)
        self.generate_btn = QPushButton("미리보기")
        self.generate_btn.setToolTip("형상·메쉬를 만들어 3D와 메쉬 검사 결과를 봅니다(확정하지 않음).")
        self.confirm_btn = QPushButton("시험 레시피 확정")
        theme.set_role("primary", self.confirm_btn)
        self.confirm_btn.setEnabled(False)
        self.state_badge = QLabel("초안 없음")
        theme.set_badge(self.state_badge, "neutral")
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setMaximumWidth(140)
        self.progress.setMaximumHeight(14)
        self.progress.setTextVisible(False)
        self.progress.setVisible(False)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        self.pkg_notice = QLabel("")            # PKG 변경 안내 띠(확정본·미리보기가 지금 PKG와 다를 때)
        self.pkg_notice.setWordWrap(True)
        theme.set_tone(self.pkg_notice, "warning")
        self.pkg_notice.setVisible(False)
        self.steps = RecipeSteps()              # ① PKG → ② 미리보기·검사 → ③ 시험 레시피 확정
        self.steps.clicked.connect(self._step_clicked)

        spec_tab = QWidget()
        sl = QVBoxLayout(spec_tab)
        sl.setContentsMargins(0, 8, 0, 0)
        sl.setSpacing(8)
        s1 = QHBoxLayout()
        s1.setSpacing(6)
        s1.addWidget(QLabel("시험 레시피"))
        s1.addWidget(self.recipe_combo, 1)
        s1.addWidget(self.new_id_edit)
        s1.addWidget(self.new_btn)
        sl.addLayout(s1)
        s2 = QHBoxLayout()
        s2.setSpacing(6)
        s2.addWidget(QLabel("하중 조건"))
        s2.addWidget(self.load_combo, 1)
        s2.addWidget(self.side_combo, 1)
        s2.addWidget(QLabel("패키지"))
        s2.addWidget(self.package_combo, 1)
        sl.addLayout(s2)
        sl.addWidget(scroll, 1)

        # ---------------------------------------------------------- 확정 목록
        self.confirmed_table = theme.Table(["시험 레시피", "해시", "확정 시각", "조건", "연결 케이스"],
                                           "확정된 시험 레시피가 없습니다.")
        list_tab = QWidget()
        ll = QVBoxLayout(list_tab)
        ll.setContentsMargins(0, 8, 0, 0)
        hint = QLabel("확정본은 불변 스냅샷입니다(test_recipes/<id>/<hash12>/). 확정하면 같은 방향 케이스에 자동 연결, 바꾸려면 '3. 시험 케이스·데이터'에서.")
        hint.setWordWrap(True)
        theme.muted(hint)
        ll.addWidget(hint)
        ll.addWidget(self.confirmed_table, 1)

        # ---------------------------------------------------------- 케이스별 하중 조건(팁 초기 속도·질량)
        self.loads = CaseLoadTable(lambda c: TEST_KINDS.input_panel(c.test_id) == "chit")   # 이 패널이 가진 시험(TestKind)
        self.load_save_btn = QPushButton("하중 저장")
        self.load_save_btn.setEnabled(False)
        self.load_message = QLabel("")
        self.load_message.setWordWrap(True)
        theme.muted(self.load_message)
        load_tab = QWidget()
        ldl = QVBoxLayout(load_tab)
        ldl.setContentsMargins(0, 8, 0, 0)
        ldl.addWidget(self.loads, 1)
        lrow = QHBoxLayout()
        lrow.addWidget(self.load_save_btn)
        lrow.addWidget(self.load_message, 1)
        ldl.addLayout(lrow)
        self.loads.edited.connect(lambda: self.load_save_btn.setEnabled(bool(self.loads.changed_cases())))
        self.load_save_btn.clicked.connect(self.save_loads)

        self.tabs = QTabWidget()
        self.tabs.addTab(rig_tab, "① 시험기 가져오기·역할")
        self.tabs.addTab(spec_tab, "② 지그·PCB·팁")
        self.tabs.addTab(list_tab, "③ 확정 목록")
        self.load_tab_index = self.tabs.addTab(load_tab, "케이스별 하중 조건")
        setup, setl = theme.card("소형충격(CHIT)", "시험기 .k는 고정 · 팁·지그·PCB·패키지만 파라미터 → 생성·검사 → "
                                              "확정한 시험 레시피 위에서 물성 최적화", spacing=8)
        setl.insertWidget(0, self.steps)
        setl.addWidget(self.tabs, 1)
        brow = QHBoxLayout()
        brow.setSpacing(8)
        brow.addWidget(self.generate_btn)
        brow.addWidget(self.confirm_btn)
        brow.addWidget(self.progress)
        brow.addWidget(self.state_badge)
        brow.addStretch(1)
        setl.addWidget(self.pkg_notice)
        setl.addLayout(brow)
        setl.addWidget(self.message)

        # ---------------------------------------------------------- 3D·검사
        self.viewer = MeshViewer()
        self.viewer.canvas.empty_text = "시험기를 고르거나 [미리보기]를 누르면 3D가 표시됩니다."
        view, vl = theme.card(spacing=8)
        vh = QHBoxLayout()
        self.view_title = QLabel("3D 미리보기")
        self.view_title.setObjectName("cardTitle")
        vh.addWidget(self.view_title)
        vh.addStretch(1)
        vl.addLayout(vh)
        vl.addWidget(self.viewer, 1)
        self.check_summary = QLabel("검사 결과 없음")
        theme.muted(self.check_summary)
        self.checks_box = QWidget()
        self.checks_grid = QGridLayout(self.checks_box)
        self.checks_grid.setContentsMargins(0, 0, 0, 0)
        self.checks_grid.setHorizontalSpacing(6)
        self.checks_grid.setVerticalSpacing(6)
        self.check_table = theme.Table(["항목", "결과", "값", "기준", "상세"], "미리보기를 생성하면 검사 결과가 표시됩니다.")
        checks, cl = theme.card("메쉬 검사", spacing=6)
        cl.addWidget(self.check_summary)
        cl.addWidget(self.checks_box)
        cl.addWidget(self.check_table, 1)
        self.check_table.setMinimumHeight(110)
        self.issue_list = QListWidget()         # 실패 위치(누르면 3D 강조·가이드)
        self.issue_list.setMaximumHeight(72)
        self.issue_list.setVisible(False)
        self.issue_guide = QLabel("")
        self.issue_guide.setWordWrap(True)
        self.issue_guide.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.issue_guide.setVisible(False)
        self.issue_field_btn = QPushButton("고칠 칸으로")
        self.issue_field_btn.setToolTip("② 탭에서 이 실패를 고칠 입력 칸으로 이동합니다(도식에도 표시).")
        self.issue_clear_btn = QPushButton("강조 해제")
        self.issue_drop_btn = QPushButton("시험품으로 보이는 파트 제외")
        self.issue_drop_btn.setToolTip("생성 팁·패키지가 두께 전체로 관통하는 시험기 고정 파트(시험기 파일에 남은 원래 "
                                       "시험품으로 보임)의 역할을 '제외'로 바꿉니다. 역할 표에서 되돌릴 수 있습니다.")
        theme.set_role("primary", self.issue_drop_btn)
        ib = QHBoxLayout()
        ib.setSpacing(6)
        ib.addWidget(self.issue_field_btn)
        ib.addWidget(self.issue_clear_btn)
        ib.addWidget(self.issue_drop_btn)
        ib.addStretch(1)
        self.issue_bar = QWidget()
        self.issue_bar.setLayout(ib)
        ib.setContentsMargins(0, 0, 0, 0)
        self.issue_bar.setVisible(False)
        cl.addWidget(self.issue_list)
        cl.addWidget(self.issue_guide)
        cl.addWidget(self.issue_bar)
        right = QSplitter(Qt.Vertical)
        right.setChildrenCollapsible(False)
        right.addWidget(view)
        right.addWidget(checks)
        right.setSizes([520, 360])
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(setup)
        split.addWidget(right)
        split.setSizes([740, 620])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.addWidget(split, 1)

        self._issues: list[Any] = []
        self.issue_list.currentRowChanged.connect(self.select_issue)
        self.check_table.cellClicked.connect(self._check_clicked)
        self.issue_field_btn.clicked.connect(self.goto_issue_field)
        self.issue_clear_btn.clicked.connect(lambda: self.select_issue(-1))
        self.issue_drop_btn.clicked.connect(self.drop_suggested_parts)
        QApplication.instance().focusChanged.connect(self._focus_changed)  # type: ignore[union-attr]
        self._set_checks(None)
        self.import_btn.clicked.connect(self._pick_rig_file)
        self.standin_btn.clicked.connect(self.use_standin)
        self.rig_combo.activated.connect(lambda _i: self.select_rig(self.rig_combo.currentData()))
        for c in (self.axis_combo, self.mount_combo, self.force_combo):
            c.currentIndexChanged.connect(lambda _i: self._interface_changed())
        for sp in self.center_spins:
            sp.valueChanged.connect(lambda _v: self._interface_changed())
        self.recipe_combo.activated.connect(lambda _i: self.select_recipe(self.recipe_combo.currentData()))
        self.new_btn.clicked.connect(lambda: self.new_draft(self.new_id_edit.text().strip() or self.suggest_recipe_id()))
        self.generate_btn.clicked.connect(self.generate)
        self.confirm_btn.clicked.connect(self.confirm)
        self.tabs.currentChanged.connect(self._tab_changed)
        if self.rigs is None or self.recipes is None:
            for w in (self.import_btn, self.standin_btn, self.generate_btn, self.new_btn):
                w.setEnabled(False)
            self.message.setText("이 앱 구성에는 시험기(CHIT) 서비스가 없습니다.")
            return
        self.reload()

    # ================================================================ 공통
    @staticmethod
    def _dspin(lo: float, hi: float, decimals: int) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setRange(lo, hi)
        sp.setDecimals(decimals)
        sp.setKeyboardTracking(False)
        return sp

    @property
    def busy(self) -> bool:
        return self._task is not None and self._task.isRunning()

    def wait(self, timeout_ms: int = 60000) -> None:
        if self._task is not None:
            self._task.wait(timeout_ms)

    def _run(self, what: str, fn: Callable[[], object], done: Callable[[object], None]) -> bool:
        """서비스 호출을 QThread에서 실행하고 진행 표시를 띄운다. 이미 실행 중이면 False."""
        if self.busy:
            return False
        self._say(f"{what} 중…", "neutral")
        self.progress.setVisible(True)
        for w in (self.generate_btn, self.confirm_btn, self.import_btn, self.standin_btn, self.new_btn):
            w.setEnabled(False)
        task = BackgroundTask(fn, self)
        self._pending = (what, done)
        # 바운드 메서드로 연결해야 결과 처리가 UI 스레드(큐 연결)에서 돈다
        task.succeeded.connect(self._task_ok)
        task.failed.connect(self._task_failed)
        task.finished.connect(self._task_finished)
        self._task = task
        task.start()
        return True

    def _task_ok(self, result: object) -> None:
        self._pending[1](result)

    def _task_failed(self, exc: object) -> None:
        self._confirm_after = False
        self._say(f"{self._pending[0]} 실패\n{describe_error(exc)}", "danger")  # type: ignore[arg-type]

    def _task_finished(self) -> None:
        self.progress.setVisible(False)
        for w in (self.generate_btn, self.import_btn, self.standin_btn, self.new_btn):
            w.setEnabled(True)
        self._update_state()
        if self._confirm_after:                # [시험 레시피 확정]이 만든 미리보기 → 이어서 확정
            self._confirm_after = False
            if self._task is not None:
                self._task.wait()
            self._confirm_checked()

    def _say(self, text: str, tone: str = "neutral") -> None:
        self.message.setText(text)
        theme.set_tone(self.message, tone if tone != "neutral" else "")

    def reload(self) -> None:
        """rig·레시피 목록을 다시 읽는다(선택 유지)."""
        if self.rigs is None or self.recipes is None:
            return
        cur_rig = self.rig_combo.currentData()
        self.rig_combo.blockSignals(True)
        self.rig_combo.clear()
        origin = getattr(self.rigs, "origin", None)
        tag = {"builtin": " (내장)", "library": " (라이브러리)", "project": " (프로젝트)"}
        for rec in self.rigs.list():
            rid = rec.model.rig_id
            self.rig_combo.addItem(rid + (tag.get(origin(rid), "") if origin else ""), rid)
        self.rig_combo.blockSignals(False)
        self.reload_packages()
        self.reload_loads()
        cur_recipe = self.recipe_combo.currentData()
        self._reload_recipes()
        self._reload_confirmed()
        rig = cur_rig if self.rig_combo.findData(cur_rig) >= 0 else self.rig_combo.itemData(0)
        if rig:
            self.select_rig(rig, show=self.tabs.currentIndex() == 0)
        rid = cur_recipe if self.recipe_combo.findData(cur_recipe) >= 0 else self.recipe_combo.itemData(0)
        if rid and self._draft is None:
            self.select_recipe(rid)

    def reload_loads(self) -> list[str]:
        """CHIT 케이스 하중 표를 프로젝트에서 다시 읽는다(고치던 값은 버린다). 반환 = 질량 경고(`mass_warnings`)."""
        try:
            cases = self._app.project_service.load().cases
        except Exception:  # noqa: BLE001
            cases = ()
        self.loads.load(cases)
        self.load_save_btn.setEnabled(False)
        warn = self.mass_warnings()
        if warn:
            self.load_message.setText(self._mass_text(warn))
            theme.set_tone(self.load_message, "warning")
        return warn

    def mass_warnings(self) -> list[str]:
        """연결된 확정 레시피 팁의 계산 질량과 10 % 넘게 다른 케이스 질량 칸에 안내를 단다. 반환 = 'id(+25%)'."""
        out: list[str] = []
        if self.recipes is None:
            return out
        for c in self.loads.cases:
            mass = dict(c.load).get("mass")
            if mass is None or not (c.test_recipe_id and c.test_recipe_hash):
                continue
            try:
                tip = cm.recipe_tip_mass_g(self.recipes.confirmed(c.test_recipe_id, c.test_recipe_hash).chit)
            except Exception:  # noqa: BLE001 - 안내는 보조
                continue
            diff = cm.mass_mismatch(float(mass), tip)
            if diff is None or tip is None:
                continue
            self.loads.mark_cell(c.case_id, "mass", f"팁 계산 질량 {tip:.2f} g과 {diff:+.0%} 다릅니다(케이스 "
                                 f"{float(mass) * 1e6:.2f} g). 해석에는 케이스 질량을 씁니다 — 실제 충격체 질량인지 "
                                 "확인하세요.", "#b26a00")
            out.append(f"{c.case_id}({diff:+.0%})")
        return out

    @staticmethod
    def _mass_text(warn: list[str]) -> str:
        return (f"⚠ 충격체 질량이 연결된 레시피 팁의 계산 질량과 10 % 넘게 다릅니다: {', '.join(warn)} — "
                "해석에는 케이스 질량을 씁니다.")

    def save_loads(self) -> bool:
        """[하중 저장]: 바꾼 속도·질량·종료 시간만 케이스에 저장(시험 레시피와 무관해 재확정 불필요)."""
        try:
            done = self.loads.apply(self._app.project_service)
        except Exception as e:  # noqa: BLE001
            self.load_message.setText(describe_error(e))
            theme.set_tone(self.load_message, "danger")
            return False
        warn = self.reload_loads()
        text = "저장: " + " · ".join(done) if done else "바뀐 값이 없습니다."
        self.load_message.setText(text + (" " + self._mass_text(warn) if warn else ""))
        theme.set_tone(self.load_message, "warning" if warn else "success" if done else "neutral")
        return bool(done)

    def reload_packages(self) -> None:
        """프로젝트 패키지 목록(적층·가져온 모델). 선택 유지, 없으면 첫 패키지."""
        cur = self.package_combo.currentData()
        try:
            pkgs = self._app.project_service.load().packages
        except Exception:  # noqa: BLE001
            pkgs = ()
        self._pkg_hashes = {}
        for p in pkgs:
            try:
                self._pkg_hashes[p.package_id] = package_geometry_hash(p)
            except Exception:  # noqa: BLE001 - 해시 못 내면 비교에서 '다름'
                pass
        self.package_combo.blockSignals(True)
        self.package_combo.clear()
        for p in pkgs:
            tag = "가져온 모델" if getattr(p, "kind", "layered") == "imported" else "적층"
            self.package_combo.addItem(f"{p.package_id} ({tag})", p.package_id)
        i = self.package_combo.findData(cur)
        self.package_combo.setCurrentIndex(i if i >= 0 else 0)
        self.package_combo.blockSignals(False)
        try:
            self._stale_cases = tuple(self.recipes.stale_cases()) if self.recipes is not None else ()
        except Exception:  # noqa: BLE001 - 안내는 보조 표시
            self._stale_cases = ()
        if hasattr(self, "state_badge"):
            self._update_state()

    def refresh_pkg_state(self) -> tuple[str, ...]:
        """[PKG 저장] 뒤: PKG 해시를 다시 읽고 상태·안내 띠를 갱신. 재확정이 필요한 대상(케이스·레시피)을 돌려준다."""
        self.reload_packages()
        out = list(self._stale_cases)
        if self._confirmed_pkg_stale():
            out.append(f"레시피 {self._confirmed.recipe_id}")
        if self._preview_pkg_stale():
            self._say("PKG가 바뀌었습니다 — [미리보기]를 누르면 새 PKG로 다시 만듭니다.", "warning")
        return tuple(out)

    def _confirmed_pkg_stale(self) -> bool:
        """현재 레시피의 최신 확정본이 지금 PKG 형상과 다른가."""
        c = self._confirmed
        return bool(c is not None and self._pkg_hashes.get(c.package.package_id) != c.package_geometry_hash)

    def _linked_cases(self, recipe_id: str) -> list[str]:
        try:
            return [c.case_id for c in self._app.project_service.load().cases if c.test_recipe_id == recipe_id]
        except Exception:  # noqa: BLE001
            return []

    def _preview_pkg_stale(self) -> bool:
        pv = self._preview
        return bool(pv is not None and self._preview_pkg != self._pkg_hashes.get(pv.draft.package_id))

    def set_package(self, package_id: str) -> None:
        i = self.package_combo.findData(package_id)
        if i < 0:
            self.reload_packages()
            i = self.package_combo.findData(package_id)
        if i >= 0:
            self.package_combo.setCurrentIndex(i)

    # ================================================================ 시험기
    def _pick_rig_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "시험기 LS-DYNA 키워드 파일", str(self._app.project_root),
                                              "LS-DYNA keyword (*.k *.key *.dyn);;모든 파일 (*)")
        if path:
            self.import_rig(path, self.rig_id_edit.text().strip() or cm.safe_rig_id(Path(path).stem))

    def import_rig(self, path: str, rig_id: str) -> bool:
        assert self.rigs is not None
        rigs = self.rigs

        def done(rec: object) -> None:
            self.reload()
            self.select_rig(rec.model.rig_id)  # type: ignore[attr-defined]
            self.tabs.setCurrentIndex(0)
            n = len(rec.model.parts)  # type: ignore[attr-defined]
            self._say(f"가져옴: {rig_id} · 파트 {n}개 · 원본 바이트 보존(sha {rec.model.sha256[:12]})",  # type: ignore[attr-defined]
                      "success")
        return self._run("시험기 가져오기", lambda: rigs.import_rig(Path(path), rig_id), done)

    def use_standin(self) -> bool:
        """내장 대역 시험기(`App.standin_rig`). 이미 가져왔으면 그것을 고른다."""
        assert self.rigs is not None
        if any(r.model.rig_id == STANDIN_ID for r in self.rigs.list()):
            self.select_rig(STANDIN_ID)
            self.tabs.setCurrentIndex(0)
            self._say(f"대역 시험기 {STANDIN_ID}(이미 가져옴)", "success")
            return True
        return self.import_rig(str(self._app.standin_rig), STANDIN_ID)

    def current_rig(self) -> Any:
        rid = self.rig_combo.currentData()
        return self.rigs.get(rid) if (rid and self.rigs is not None) else None

    def select_rig(self, rig_id: str | None, show: bool = True) -> None:
        if not rig_id or self.rigs is None:
            return
        self._flush_interface()                # 칸을 다시 채우기 전에 앞 시험기의 변경을 저장
        i = self.rig_combo.findData(rig_id)
        if i >= 0:
            self.rig_combo.setCurrentIndex(i)
        try:
            rec = self.rigs.get(rig_id)
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return
        m = rec.model
        self.standin_badge.setVisible(bool(m.standin))
        self.mesh_badge.setVisible(not m.has_mesh)
        roles = dict(rec.config.roles)
        n_rep = sum(1 for r in roles.values() if r == "replace")
        n_drop = sum(1 for r in roles.values() if r == "drop")
        self.rig_info.setText(f"{m.source_name} · {m.size_bytes / 1024:,.0f} KB · sha {m.sha256[:12]} · 파트 {len(m.parts)}개 "
                              f"(대체 {n_rep}, 제외 {n_drop}) · 재료 {len(m.materials)} · 접촉 {len(m.contacts)} · "
                              f"종료 시간 {m.end_time_s if m.end_time_s is not None else '-'} s")
        self._rig_pcb_hint = rig_board_candidate(m.parts, roles)
        self._fill_parts(rec)
        self._fill_interface(rec)
        t = self.issue_table
        t.setRowCount(len(m.issues))
        for r, iss in enumerate(m.issues):
            t.setItem(r, 0, QTableWidgetItem(iss.path))
            t.setItem(r, 1, QTableWidgetItem(iss.message))
        self.rig_sub.setTabText(1, f"판독 경고 ({len(m.issues)})")
        self._fill_drops(rig_id)
        self._update_visibility()
        if show:
            self.show_rig(rec)

    def _fill_parts(self, rec: Any) -> None:
        t = self.part_table
        rows = cm.part_rows(rec.model, rec.config)
        for r in range(t.rowCount()):                  # 옛 콤보는 지연 삭제라 즉시 숨긴다(잔상 방지)
            w = t.cellWidget(r, C_ROLE)
            if w is not None:
                w.hide()
                t.removeCellWidget(r, C_ROLE)
        t.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, v in enumerate(row[:-1]):
                t.setItem(r, c, QTableWidgetItem(str(v)))
            combo = QComboBox()
            for k, lab in cm.ROLE_LABELS.items():
                combo.addItem(lab, k)
            combo.setCurrentIndex(max(0, combo.findData(row[-1])))
            combo.currentIndexChanged.connect(lambda _i, pid=row[0], cb=combo: self._role_picked(pid, cb.currentData()))
            t.setCellWidget(r, C_ROLE, combo)
            t.setRowHeight(r, 32)
        QTimer.singleShot(0, self._part_widths)
        self._part_widths()

    def _part_widths(self) -> None:
        hh = self.part_table.horizontalHeader()
        for c, w in enumerate((82, 130, 62, 62, 150, 56)):
            hh.resizeSection(c, w)

    def role_combo(self, pid: int) -> QComboBox | None:
        for r in range(self.part_table.rowCount()):
            it = self.part_table.item(r, 0)
            if it is not None and it.text() == str(pid):
                return self.part_table.cellWidget(r, C_ROLE)  # type: ignore[return-value]
        return None

    def _role_picked(self, pid: int, role: str) -> None:
        # set_role이 표(보낸 콤보 포함)를 다시 만들므로 시그널 처리 밖에서 저장한다
        QTimer.singleShot(0, lambda: self.set_role(pid, role))

    def set_role(self, pid: int, role: str) -> bool:
        """역할 콤보 변경 → 즉시 저장(`RigService.set_roles`). 오류면 표를 되돌린다."""
        rec = self.current_rig()
        if rec is None or self.rigs is None:
            return False
        old_mount = rec.config.interface.mount_pid
        try:
            rec = self.rigs.set_roles(rec.model.rig_id, {int(pid): role})
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            self.select_rig(rec.model.rig_id)
            return False
        new_mount = rec.config.interface.mount_pid
        moved = (f" 장착 파트를 {old_mount} → {new_mount or '없음'}(으)로 바꿨습니다."
                 if new_mount != old_mount else "")
        self._say(f"역할 저장: PID {pid} → {cm.ROLE_LABELS.get(role, role)}.{moved} "
                  "(시험 레시피에는 다음 미리보기·확정부터 반영)", "success" if new_mount else "warning")
        self.select_rig(rec.model.rig_id, show=True)
        self._update_state()
        return True

    def _fill_interface(self, rec: Any) -> None:
        self._iface_filling = True
        try:
            self._fill_interface_values(rec)
        finally:
            self._iface_filling = False

    def _fill_interface_values(self, rec: Any) -> None:
        m, ifc = rec.model, rec.config.interface
        roles = dict(rec.config.roles)
        self.axis_combo.setCurrentIndex(max(0, self.axis_combo.findData(ifc.impact_axis)))
        self.mount_combo.clear()
        for p in sorted(m.parts, key=lambda q: q.pid):
            if roles.get(p.pid) == "fixed":
                self.mount_combo.addItem(f"{p.pid} {p.name.strip()}", p.pid)
        self.mount_combo.setCurrentIndex(max(0, self.mount_combo.findData(ifc.mount_pid)))
        for sp, v in zip(self.center_spins, ifc.mount_center):
            sp.setValue(float(v))
        self.force_combo.clear()
        for p in sorted(m.parts, key=lambda q: q.pid):     # 센서 파트만 자른 단면력(secforc)
            if roles.get(p.pid) == "fixed" and ("SENSOR" in p.name.upper() or
                                                (ifc.force.contact == "section" and ifc.force.entity_id == p.pid)):
                self.force_combo.addItem(f"센서 단면 {p.pid} {p.name.strip()}", f"section:{p.pid}")
        for c in sorted(m.contacts, key=lambda k: k.cid):
            self.force_combo.addItem(f"rig 접촉 {c.cid} {c.title or c.keyword}", f"rig:{c.cid}")
        self.force_combo.addItem("팁 접촉(생성)", "tip:0")
        f = ifc.force
        key = f"{f.contact}:{f.entity_id}" if f.contact in ("rig", "section") else "tip:0"
        self.force_combo.setCurrentIndex(max(0, self.force_combo.findData(key)))

    def _interface_changed(self) -> None:
        """인터페이스 칸 변경 → 잠시 뒤 자동 저장(연달아 바꾸면 한 번만)."""
        if self._iface_filling or self.rigs is None:
            return
        rid = self.rig_combo.currentData()
        if not rid:
            return
        if self._iface_rig not in (None, rid):
            self._flush_interface()
        self._iface_rig = rid
        self._iface_timer.start()

    @property
    def interface_pending(self) -> bool:
        return self._iface_timer.isActive()

    def _flush_interface(self) -> bool:
        """기다리는 인터페이스 자동 저장을 지금 한다(없으면 아무것도 안 함)."""
        self._iface_timer.stop()
        rid, self._iface_rig = self._iface_rig, None
        if rid is None:
            return True
        return self.save_interface(rid)

    def save_interface(self, rig_id: str | None = None) -> bool:
        """인터페이스 칸 값을 저장(`RigService.set_interface`). 값을 바꾸면 자동으로 불린다."""
        if self.rigs is None:
            return False
        try:
            rec = self.rigs.get(rig_id) if rig_id else self.current_rig()
        except Exception:  # noqa: BLE001 - 없는 rig
            rec = None
        if rec is None:
            return False
        ifc = rec.config.interface
        contact, _sep, eid = str(self.force_combo.currentData() or "tip:0").partition(":")
        axis = str(self.axis_combo.currentData())
        if contact == "section" and (ifc.force.contact, ifc.force.entity_id) != ("section", int(eid)):
            force = section_force(rec.model, int(eid), axis[1], ifc.force.sign)   # 평면은 rig 원본 단면에서
        else:
            force = replace(ifc.force, contact=contact, entity_id=int(eid), component=axis[1],
                            section_plane=ifc.force.section_plane if contact == "section" else ())
        new = replace(ifc, impact_axis=axis, mount_pid=int(self.mount_combo.currentData() or 0),
                      mount_center=tuple(float(s.value()) for s in self.center_spins), force=force)
        try:
            self.rigs.set_interface(rec.model.rig_id, new)
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return False
        self._say("인터페이스 저장(시험 레시피에는 다음 미리보기·확정부터 반영)", "success")
        self._update_state()
        return True

    def _fill_drops(self, rig_id: str) -> None:
        """이 rig을 쓰는 최신 확정 시험 레시피의 rig_fixed.json(제외·삭제 보고)."""
        rows: list[tuple[str, int, str]] = []
        source = ""
        if self.recipes is not None:
            for s in self.recipes.list():
                if not s.latest_hash:
                    continue
                base = snapshot_dir(s.recipe_id, s.latest_hash)
                rj = _files.read_project_json(self._app.project_root, f"{base}/recipe.json")
                if not rj or (rj.get("rig") or {}).get("rig_id") != rig_id:
                    continue
                rep = _files.read_project_json(self._app.project_root, f"{base}/rig_fixed.json") or {}
                rows = [tuple(d) for d in rep.get("dropped", [])]  # type: ignore[misc]
                source = (f"{cm.recipe_label(s.recipe_id, s.latest_hash)} 확정 기준 · 유지 파트 "
                          f"{len(rep.get('kept_parts', []))}개 · 삭제 {len(rows)}건. 원본 의도와 다를 수 있으니 검토하세요.")
                break
        t = self.drop_table
        t.setRowCount(len(rows))
        for r, (kind, eid, why) in enumerate(rows):
            for c, v in enumerate((kind, eid, why)):
                t.setItem(r, c, QTableWidgetItem(str(v)))
        self.drop_label.setText(source or "확정본이 없어 보고가 없습니다(확정 때 rig_fixed.k를 쓰며 보고를 남깁니다).")
        self.rig_sub.setTabText(2, f"rig_fixed 제외·삭제 ({len(rows)})")

    def show_rig(self, rec: Any) -> None:
        """시험기만 3D: 역할별 색(고정 회색·대체 주황·제외 빨강). 메쉬가 없으면 bbox 상자."""
        if self.rigs is None:
            return
        try:
            scene = self.rigs.scene(rec.model.rig_id, roles=("fixed", "replace", "drop"))
        except Exception as e:  # noqa: BLE001 - 보조 표시
            self.viewer.canvas.clear()
            self.viewer.info.setText(describe_error(e))
            return
        nodes, quads, pids = cm.scene_arrays(scene)
        roles = dict(rec.config.roles)
        colors = [ROLE_COLORS.get(roles.get(int(p), "fixed"), ROLE_COLORS["fixed"]) for p in pids]
        legend = [(f"{cm.ROLE_LABELS[k]} 파트", ROLE_COLORS[k]) for k in ("fixed", "replace", "drop")
                  if k in roles.values()]
        kind = "경계면" if len(scene.quads) else "bbox 상자(메쉬 없음)"
        self.view_title.setText(f"시험기 {rec.model.rig_id} · 파트 역할")
        if self._issues:                       # 3D가 시험기 보기로 바뀌면 실패 위치 강조는 맞지 않는다
            self._set_issues([])
        self.viewer.set_faces(nodes, quads, colors, legend, label=f"{kind} {len(quads):,}",
                              home=cm.default_view(rec.config.interface.impact_axis),
                              impact_dir=cm.impact_direction(rec.config.interface.impact_axis))

    # ================================================================ 시험 레시피 초안
    def _reload_recipes(self) -> None:
        assert self.recipes is not None
        self.recipe_combo.blockSignals(True)
        self.recipe_combo.clear()
        for s in self.recipes.list():
            tag = "확정 " + str(len(s.confirmed)) if s.confirmed else "초안"
            self.recipe_combo.addItem(f"{s.recipe_id}  ({tag})", s.recipe_id)
        self.recipe_combo.blockSignals(False)
        if self._draft is not None:
            i = self.recipe_combo.findData(self._draft.recipe_id)
            if i >= 0:
                self.recipe_combo.setCurrentIndex(i)

    def _reload_confirmed(self) -> None:
        assert self.recipes is not None
        try:
            cases = self._app.project_service.load().cases
        except Exception:  # noqa: BLE001
            cases = ()
        rows = []
        for s in self.recipes.list():
            for h in reversed(s.confirmed):
                base = snapshot_dir(s.recipe_id, h)
                rj = _files.read_project_json(self._app.project_root, f"{base}/recipe.json") or {}
                ch = rj.get("chit") or {}
                cond = f"{cm.LOAD_LABELS.get(ch.get('load_type'), '-')} · {ch.get('side', '-')}"
                used = [c.case_id for c in cases if c.test_recipe_id == s.recipe_id and c.test_recipe_hash == h]
                ts = _files.project_file_mtime(self._app.project_root, f"{base}/recipe.json")
                rows.append((s.recipe_id + (" (최신)" if h == s.latest_hash else ""), h[:12], _time_text(ts), cond,
                             ", ".join(used) or "-"))
        t = self.confirmed_table
        t.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                it = QTableWidgetItem(v)
                it.setToolTip(v)
                t.setItem(r, c, it)
        QTimer.singleShot(0, lambda: [t.horizontalHeader().resizeSection(c, w)
                                      for c, w in enumerate((160, 104, 146, 150))])
        self.tabs.setTabText(2, f"③ 확정 목록 ({len(rows)})")

    def suggest_recipe_id(self) -> str:
        """하중 조건으로 비어 있는 레시피 ID(예: comp_front_01)."""
        load = "comp" if self.load_combo.currentData() == "compression" else "bend"
        side = str(self.side_combo.currentData() or "front")
        taken = {self.recipe_combo.itemData(i) for i in range(self.recipe_combo.count())}
        n = 1
        while f"{load}_{side}_{n:02d}" in taken:
            n += 1
        return f"{load}_{side}_{n:02d}"

    def new_draft(self, recipe_id: str) -> bool:
        """현재 rig·하중 조건으로 새 초안(rig 대체 파트 bbox에서 초기 치수) → 저장."""
        self._flush_interface()
        rec = self.current_rig()
        if self.recipes is None or rec is None:
            self._say("먼저 시험기를 고르세요.", "warning")
            return False
        try:
            pkgs = self._app.project_service.load().packages
            if not pkgs:
                raise ValueError("프로젝트에 패키지가 없습니다")
            pid = self.package_combo.currentData() or pkgs[0].package_id
            d = self.recipes.new_draft(recipe_id, rec.model.rig_id, pid,
                                       self.load_combo.currentData(), self.side_combo.currentData())
            self.recipes.save_draft(d)
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return False
        self._draft = None
        self._reload_recipes()
        self.select_recipe(recipe_id)
        self.new_id_edit.clear()
        how = ("시험기 지그·PCB를 그대로 씁니다" if self._rig_pcb_hint
               else f"{rec.model.rig_id}의 대체 파트 치수로 채웠습니다")
        self._say(f"새 시험 레시피 {recipe_id}(초안): {how}.", "success")
        return True

    def select_recipe(self, recipe_id: str | None) -> None:
        if not recipe_id or self.recipes is None:
            return
        try:
            draft = self.recipes.draft(recipe_id)
        except Exception:  # noqa: BLE001 - 초안이 없으면 최신 확정본에서
            try:
                r = self.recipes.confirmed(recipe_id)
            except Exception as e:  # noqa: BLE001
                self._say(describe_error(e), "danger")
                return
            from ap_pkg_matfit.domain.chit_spec import RigRecipeDraft
            draft = RigRecipeDraft(r.recipe_id, r.rig, r.package.package_id, r.chit)
        self._draft = draft
        i = self.recipe_combo.findData(recipe_id)
        if i >= 0:
            self.recipe_combo.setCurrentIndex(i)
        try:
            self._confirmed = self.recipes.confirmed(recipe_id)
        except Exception:  # noqa: BLE001 - 미확정
            self._confirmed = None
        self._confirmed_values = (None if self._confirmed is None else
                                  cm.to_values(replace(draft, chit=self._confirmed.chit)))
        self._preview = None
        self._preview_values = None
        self.package_combo.blockSignals(True)
        self.set_package(draft.package_id)
        self.package_combo.blockSignals(False)
        self.set_values(cm.to_values(draft))
        if self.rig_combo.findData(draft.rig.rig_id) >= 0 and self.rig_combo.currentData() != draft.rig.rig_id:
            self.select_rig(draft.rig.rig_id, show=False)
        self._update_state()

    # ---- 폼
    def set_values(self, values: dict[str, Any]) -> None:
        self._loading = True
        try:
            for k, sp in self.spins.items():
                if k in values:
                    sp.setValue(values[k])
            self.load_combo.setCurrentIndex(max(0, self.load_combo.findData(values.get("load_type"))))
            self.side_combo.setCurrentIndex(max(0, self.side_combo.findData(values.get("side"))))
            self.rot_combo.setCurrentIndex(max(0, self.rot_combo.findData(values.get("placement.rotation_deg", 0))))
            self.tip_mat_combo.setCurrentIndex(max(0, self.tip_mat_combo.findData(values.get("tip.material"))))
            self.pocket_check.setChecked(bool(values.get("plate.pocket", True)))
        finally:
            self._loading = False
        self._form_changed()

    def values(self) -> dict[str, Any]:
        v: dict[str, Any] = {k: (int(sp.value()) if isinstance(sp, QSpinBox) else float(sp.value()))
                             for k, sp in self.spins.items()}
        v["load_type"] = self.load_combo.currentData()
        v["side"] = self.side_combo.currentData()
        v["placement.rotation_deg"] = int(self.rot_combo.currentData() or 0)
        v["tip.material"] = self.tip_mat_combo.currentData()
        v["plate.pocket"] = self.pocket_check.isChecked()
        return v

    def set_value(self, key: str, value: float) -> None:
        """칸 값 변경(시험·캡처용 공개 진입점)."""
        self.spins[key].setValue(value)

    def set_load(self, load_type: str, side: str | None = None) -> None:
        self.load_combo.setCurrentIndex(self.load_combo.findData(load_type))
        if side is not None:
            self.side_combo.setCurrentIndex(self.side_combo.findData(side))

    def current_draft(self) -> Any:
        """폼 값 + 현재 rig 역할·인터페이스(rigs.get(id).config)를 반영한 초안."""
        if self._draft is None:
            return None
        d = cm.apply_values(self._draft, self.values())
        pid = self.package_combo.currentData()
        if pid and pid != d.package_id:
            d = replace(d, package_id=pid)
        if self.rigs is not None:
            try:
                rec = self.rigs.get(d.rig.rig_id)
            except Exception:  # noqa: BLE001 - rig 없음은 서비스 검사가 알린다
                rec = None
            if rec is not None:
                d = replace(d, rig=rec.config)
                board = rig_board_candidate(rec.model.parts, rec.config.roles)
                if board != d.chit.rig_board_pid:   # 역할을 바꾸면 시험기 PCB 사용 여부도 따라간다
                    d = replace(d, chit=replace(d.chit, rig_board_pid=board))
        return d

    def _update_tip_mass(self) -> None:
        v = self.values()
        m = cm.tip_mass_g(v)
        if m is None or m <= 0:
            self.tip_mass_label.setText("-")
            return
        vol = cm.tip_volume_mm3(float(v["tip.diameter_mm"]), float(v["tip.length_mm"]), float(v["tip.cap_radius_mm"]))
        self.tip_mass_label.setText(f"{m:.2f} g  (체적 {vol:,.0f} mm³)")

    def _update_visibility(self) -> None:
        """하중 조건·시험기 PCB 사용 여부에 맞춰 지그·PCB 칸을 보이거나 숨긴다."""
        load = self.load_combo.currentData()
        rig_pcb = self._rig_pcb_hint
        self.diagram.set_mode(str(load), bool(rig_pcb))
        self.groups["supports"].setVisible(load == "bending" and not rig_pcb)
        self.groups["plate"].setVisible(load == "compression" and not rig_pcb)
        self.groups["pcb"].setVisible(not rig_pcb)
        self.rig_board_note.setVisible(bool(rig_pcb))
        if rig_pcb:
            self.rig_board_note.setText(f"시험기 지그·PCB 사용: PCB 파트 {rig_pcb}에 패키지를 붙이고 팁만 새로 만듭니다. "
                                        "지그·PCB 조립(TIED 등)은 시험기 원본을 그대로 씁니다.")

    # ---- 타점 조건
    def apply_impact_point(self, a: float, b: float) -> bool:
        """시험기·팁 고정, 지그·PCB·패키지 이동으로 타점을 (a, b)에 맞춘다(폼만 바꾼다, 저장은 미리보기·확정 때)."""
        if self._draft is None:
            self._say("먼저 시험 레시피를 고르거나 만드세요.", "warning")
            return False
        if self._rig_pcb_hint:
            self._say("시험기 지그·PCB를 그대로 쓰는 레시피는 지그·PCB를 옮길 수 없어 타점을 바꿀 수 없습니다. "
                      "PCB를 '대체'로 바꿔 지그·PCB를 생성하세요.", "warning")
            return False
        self.set_values(cm.move_impact_point(self.values(), a, b))
        ta, tb = cm.tip_absolute(self.values())
        self._say(f"타점 ({a:g}, {b:g}) mm 적용 — 팁 축은 시험기 기준 ({ta:g}, {tb:g})에 고정, "
                  "지그·PCB·패키지를 옮겼습니다.", "success")
        return True

    def add_impact_condition(self, a: float, b: float, recipe_id: str | None = None) -> str | None:
        """현재 초안을 새 레시피(조건)로 복사하고 타점을 적용·저장한다."""
        if self._draft is None or self.recipes is None:
            self._say("먼저 시험 레시피를 고르거나 만드세요.", "warning")
            return None
        if self._rig_pcb_hint:
            self.apply_impact_point(a, b)          # 안내 메시지만(시험기 지그·PCB는 옮길 수 없다)
            return None
        taken = {self.recipe_combo.itemData(i) for i in range(self.recipe_combo.count())}
        base = self._draft.recipe_id[:56]
        n = 2
        while f"{base}_t{n}" in taken:
            n += 1
        rid = recipe_id or f"{base}_t{n}"
        try:
            cur = self.current_draft()
            moved = cm.apply_values(cur, cm.move_impact_point(cm.to_values(cur), a, b))
            self.recipes.save_draft(replace(moved, recipe_id=rid))
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return None
        self._draft = None
        self._reload_recipes()
        self.select_recipe(rid)
        self._say(f"조건 추가: {rid} — 타점 ({a:g}, {b:g}) mm. 미리보기·확정 뒤 '3. 시험 케이스·데이터'에서 "
                  "이 조건의 케이스를 만들어 연결하세요.", "success")
        return rid

    def _sync_point(self) -> None:
        a, b = cm.impact_point(self.values())
        for sp, v in ((self.point_a, a), (self.point_b, b)):
            sp.blockSignals(True)
            sp.setValue(v)
            sp.blockSignals(False)
        self.point_box.setEnabled(not self._rig_pcb_hint)

    def _form_changed(self, *_a: object) -> None:
        if self._loading:
            return
        self._sync_point()
        self._update_tip_mass()
        self.tip_mesh_label.setText(cm.tip_mesh_summary(self.values()))
        self._update_visibility()
        self.diagram.set_values({**{k: sp.value() for k, sp in self.spins.items()},
                                 "side": self.side_combo.currentData()})
        load = self.load_combo.currentData()
        self.pocket_check.setEnabled(load == "compression" and self.side_combo.currentData() == "rear")
        problems = cm.check_values(self.values())
        if problems:
            self._say("입력 확인: " + " / ".join(m for _k, m in problems[:3]), "warning")
        self._update_state()

    def _rig_changed_since(self, rig_cfg: Any) -> bool:
        if self.rigs is None or rig_cfg is None:
            return False
        try:
            return self.rigs.get(rig_cfg.rig_id).config != rig_cfg
        except Exception:  # noqa: BLE001
            return True

    def _update_state(self) -> None:
        """상태 배지(확정됨/미확정 변경/미확정 초안)와 확정 버튼 활성."""
        if self._draft is None:
            self.state_badge.setText("초안 없음")
            theme.set_badge(self.state_badge, "neutral")
            self.confirm_btn.setEnabled(False)
            self._update_steps(False, False)
            return
        vals = self.values()
        pkg_stale = self._confirmed_pkg_stale()
        if self._confirmed is not None:
            same = (self._confirmed_values is not None and cm.same_values(vals, self._confirmed_values)
                    and self._package_is(self._confirmed.package.package_id)
                    and not self._rig_changed_since(self._confirmed.rig))
            if same and pkg_stale:
                same = False
                self.state_badge.setText("PKG 변경 · 재확정 필요")
                theme.set_badge(self.state_badge, "warning")
            elif same:
                self.state_badge.setText(f"확정됨 · {self._confirmed.recipe_hash[:12]}")
                theme.set_badge(self.state_badge, "success")
            else:
                self.state_badge.setText("미확정 변경")
                theme.set_badge(self.state_badge, "warning")
        else:
            same = False
            self.state_badge.setText("미확정 초안")
            theme.set_badge(self.state_badge, "neutral")
        fresh = self._preview_fresh(vals)
        self._update_pkg_notice(pkg_stale, changed=self._confirmed is not None and not same and not pkg_stale)
        self._update_steps(same, fresh)
        self.confirm_btn.setEnabled(not same and not self.busy)
        self.confirm_btn.setToolTip("이미 확정된 값입니다." if same else (
            "검사를 통과한 미리보기로 확정합니다." if fresh and self._preview.ok else
            "미리보기가 최신이 아니면 형상·메쉬 생성과 검사부터 하고, 통과하면 확정합니다."))

    def _update_steps(self, same: bool, fresh: bool) -> None:
        """단계 표시줄 ①PKG ②미리보기·검사 ③확정(PKG 저장 여부 ①은 2. 모델 페이지가 덮어쓴다)."""
        st = self.steps
        pid = (self._draft.package_id if self._draft is not None else self.package_combo.currentData()) or ""
        if pid in self._pkg_hashes:
            st.set(0, DONE, "저장됨", pid)
        else:
            st.set(0, TODO, "PKG 탭에서 저장")
        c = self._confirmed
        old = f"{c.recipe_id}@{c.recipe_hash[:8]}" if c is not None else ""
        if self._draft is None:
            st.set(1, TODO, "레시피 고르기")
        elif fresh and self._preview.ok:
            st.set(1, DONE, "통과")
        elif fresh:
            bad = sum(1 for k in self._preview.checks if not k.passed)
            st.set(1, REDO, f"검사 실패 {bad}건", "값을 고친 뒤 다시 [미리보기]")
        elif same:
            st.set(1, DONE, "통과(확정 때)")
        elif self._preview is not None or c is not None:
            st.set(1, REDO, "변경됨·다시 필요")
        else:
            st.set(1, TODO, "[미리보기]")
        if same:
            st.set(2, DONE, f"확정됨 {old}")
        elif c is not None:
            st.set(2, REDO, "재확정 필요", f"예전 레시피: {old}")
        else:
            st.set(2, TODO, "미확정")

    def _step_clicked(self, step: int) -> None:
        if step == 1:
            self.tabs.setCurrentIndex(1)
            self.generate_btn.setFocus()
        elif step == 2:
            self.confirm_btn.setFocus()
        else:
            self.pkg_tab_requested.emit()

    def _update_pkg_notice(self, pkg_stale: bool, changed: bool = False) -> None:
        """PKG·시험기 변수 변경 안내 띠 + [미리보기] 강조."""
        parts: list[str] = []
        if changed:
            parts.append(f"⚠ 시험기 변수가 확정 때와 달라 시험 레시피를 다시 확정해야 합니다"
                         f"(예전 레시피: {self._confirmed.recipe_id}@{self._confirmed.recipe_hash[:8]}). "
                         "[미리보기]로 확인한 뒤 [시험 레시피 확정]을 누르세요.")
        if pkg_stale:
            parts.append(f"⚠ PKG가 시험 레시피 {self._confirmed.recipe_id} 확정 때와 다릅니다. "
                         "[미리보기]로 새 PKG를 확인하고 [시험 레시피 확정]을 다시 누르세요"
                         "(그 전에는 최적화 실행이 막힙니다).")
        elif self._stale_cases:
            try:
                cases = {c.case_id: c for c in self._app.project_service.load().cases}
            except Exception:  # noqa: BLE001
                cases = {}
            which = [f"{cid} → {cases[cid].test_recipe_id}@{(cases[cid].test_recipe_hash or '')[:8]}"
                     if cid in cases else cid for cid in self._stale_cases]
            parts.append(f"⚠ PKG나 시험기 설정이 바뀌어 확정본과 맞지 않는 케이스: {', '.join(which)} — 위 '시험 레시피'에서 "
                         "그 레시피를 골라 [미리보기] → [시험 레시피 확정]을 하세요.")
        if self._preview_pkg_stale():
            parts.append("지금 3D 미리보기는 이전 PKG로 만든 것입니다 — [미리보기]를 누르면 새 PKG로 다시 만듭니다.")
        if (pkg_stale or changed) and self._confirmed is not None:
            linked = self._linked_cases(self._confirmed.recipe_id)
            if linked:
                parts.append(f"다시 확정하면 연결된 케이스({', '.join(linked)})는 새 확정본으로 옮겨집니다.")
        self.pkg_notice.setText(" ".join(parts))
        self.pkg_notice.setVisible(bool(parts))
        theme.set_role("primary" if (pkg_stale or changed or self._preview_pkg_stale()) else "secondary",
                       self.generate_btn)

    def _preview_fresh(self, vals: dict[str, Any]) -> bool:
        """마지막 미리보기가 지금 폼 값·시험기 설정·PKG 형상과 같은가."""
        return bool(self._preview is not None and self._preview_values is not None
                    and cm.same_values(vals, self._preview_values)
                    and self._package_is(self._preview.draft.package_id)
                    and not self._rig_changed_since(self._preview.draft.rig)
                    and not self._preview_pkg_stale())

    def _package_is(self, package_id: str) -> bool:
        """패키지 콤보가 그 패키지인가(콤보만 바꿔도 '미확정 변경'으로 보고 재확정할 수 있게)."""
        cur = self.package_combo.currentData()
        return not cur or cur == package_id

    def _already_confirmed(self, vals: dict[str, Any]) -> bool:
        return bool(self._confirmed is not None and self._confirmed_values is not None
                    and cm.same_values(vals, self._confirmed_values)
                    and self._package_is(self._confirmed.package.package_id)
                    and not self._rig_changed_since(self._confirmed.rig)
                    and not self._confirmed_pkg_stale())

    # ---- 생성·확정
    def generate(self) -> bool:
        """[미리보기]: 폼 → 초안 저장 → 형상·메쉬·검사 미리보기(QThread)."""
        if self.recipes is None:
            return False
        self._flush_interface()
        d = self.current_draft()
        if d is None:                         # 레시피가 없으면 하중 조건으로 초안을 만들고 이어서 생성
            if self.current_rig() is None:
                self._say("먼저 시험기를 가져오거나 고르세요.", "warning")
                return False
            if not self.new_draft(self.suggest_recipe_id()):
                return False
            d = self.current_draft()
            if d is None:
                return False
        vals = self.values()
        problems = cm.check_values(vals)
        if problems:
            self._say("입력 오류: " + " / ".join(m for _k, m in problems), "danger")
            return False
        recipes = self.recipes
        pkg_hash = self._pkg_hashes.get(d.package_id)

        def work() -> object:
            recipes.save_draft(d)
            pv = recipes.generate(d)
            m = d.chit.mesh
            issues = [] if pv.ok else diagnose(pv.checks, pv.assembly, pv.mesh, pv.rig_parts, pv.rig_scene,
                                               d.chit.load_type, float(m.gap_tolerance_mm),
                                               float(m.min_scaled_jacobian), float(m.max_aspect_ratio))
            return pv, cm.mesh_arrays(pv.mesh), cm.scene_arrays(pv.rig_scene), issues

        def done(res: object) -> None:
            pv, arrays, scene, issues = res  # type: ignore[misc]
            self._draft = pv.draft
            self._preview = pv
            self._preview_values = vals
            self._preview_pkg = pkg_hash
            self._show_preview(pv, arrays, scene)
            self._set_issues(issues)
            bad = [cm.CHECK_LABELS.get(c.name, c.name) for c in pv.checks if not c.passed]
            if self._confirm_after and not pv.ok:
                self._confirm_after = False
                self._say(f"확정하지 않았습니다: 메쉬 검사 실패 {len(bad)}건({', '.join(bad)}) — 값을 고친 뒤 "
                          "다시 확정하세요.", "danger")
            else:
                self._say("미리보기 완료 · 검사 " + ("전부 통과 — [시험 레시피 확정] 가능" if pv.ok
                                                     else f"실패 {len(bad)}건({', '.join(bad)}) — 값을 고친 뒤 "
                                                          "다시 생성하세요"),
                          "success" if pv.ok else "danger")
            self._reload_recipes()
        return self._run("미리보기 생성(형상·메쉬·검사)", work, done)

    def _show_preview(self, pv: Any, arrays: Any, scene: Any) -> None:
        nodes, els, epids, parts = arrays
        sn, sq, _sp = scene
        kind = "경계면" if len(pv.rig_scene.quads) else "bbox 상자"
        axis = pv.assembly.axis
        self.view_title.setText(f"{pv.draft.recipe_id} · {cm.LOAD_LABELS[pv.draft.chit.load_type]} · "
                                f"{pv.draft.chit.side} · 충격 축 {axis}")
        self.viewer.set_chit(nodes, els, epids, parts, (sn, sq, _sp) if len(sq) else None,
                             label=f"생성 요소 {len(els):,} · 고정 시험기 {kind} {len(sq):,}",
                             home=cm.default_view(axis), impact_dir=cm.impact_direction(axis),
                             back=cm.rear_view(axis))
        self._set_checks(pv.mesh)

    def _set_checks(self, mesh: Any) -> None:
        while self.checks_grid.count():
            w = self.checks_grid.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self.check_table.setRowCount(0)
        self._set_issues([])
        if mesh is None:
            self.check_summary.setText("검사 결과 없음")
            return
        self.check_summary.setText(cm.check_summary(mesh.quality))
        checks = list(mesh.checks)
        for i, c in enumerate(checks):
            lab = QLabel(f"{'✓' if c.passed else '✕'}  {cm.CHECK_LABELS.get(c.name, c.name)}")
            lab.setToolTip(f"{c.name}: 값 {c.value} · 기준 {c.limit} {c.detail}")
            theme.set_badge(lab, "success" if c.passed else "danger")
            self.checks_grid.addWidget(lab, i // 5, i % 5)
        t = self.check_table
        t.setRowCount(len(checks))
        for r, c in enumerate(checks):
            val = "-" if c.value is None else f"{c.value:.4g}"
            for col, v in enumerate((cm.CHECK_LABELS.get(c.name, c.name), "통과" if c.passed else "실패", val,
                                     c.limit, c.detail)):
                it = QTableWidgetItem(v)
                it.setToolTip(v)
                it.setData(Qt.UserRole, c.name)
                t.setItem(r, col, it)
        QTimer.singleShot(0, self._check_widths)

    # ------------------------------------------------------------ 검사 실패 위치·가이드

    def _set_issues(self, issues: list[Any]) -> None:
        self._issues = list(issues)
        self.issue_list.blockSignals(True)
        self.issue_list.clear()
        for i in self._issues:
            amt = "" if i.amount is None else (f" · {i.amount:.3g} mm" if i.check != "scaled_jacobian"
                                               and i.check != "aspect_ratio" else f" · {int(i.amount)}개")
            it = QListWidgetItem(f"✕ {cm.CHECK_LABELS.get(i.check, i.check)} · {i.title}{amt}")
            it.setToolTip(i.guide)
            self.issue_list.addItem(it)
        self.issue_list.setCurrentRow(-1)
        self.issue_list.blockSignals(False)
        on = bool(self._issues)
        n_drop = len(self.suggested_drops())
        self.issue_drop_btn.setVisible(n_drop > 0)
        self.issue_drop_btn.setText(f"시험품으로 보이는 파트 {n_drop}개 제외")
        self.issue_list.setVisible(on)
        self.issue_guide.setVisible(on)
        self.issue_bar.setVisible(on)
        self.issue_guide.setText("실패 위치를 누르면 3D에서 빨갛게 강조하고 수정 방법을 보여 줍니다." if on else "")
        theme.set_tone(self.issue_guide, "")
        self.viewer.canvas.set_highlight()
        if on:
            self.select_issue(0)

    def suggested_drops(self) -> list[int]:
        return sorted({p for i in self._issues if getattr(i, "suggest_drop", False) for p in i.rig_pids})

    def drop_suggested_parts(self) -> bool:
        """'제외' 권고 시험기 파트를 한 번에 제외(이슈 23: 시험기 파일에 남은 원래 시험품)."""
        pids = self.suggested_drops()
        rec = self.current_rig()
        if not pids or rec is None or self.rigs is None:
            return False
        try:
            self.rigs.set_roles(rec.model.rig_id, {p: "drop" for p in pids})
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return False
        self.select_rig(rec.model.rig_id, show=True)
        self._update_state()
        self._say(f"시험기 파트 {', '.join(map(str, pids))}를 '제외'로 바꿨습니다. [미리보기]를 다시 누르세요 "
                  "(역할 표에서 되돌릴 수 있음).", "success")
        return True

    def select_issue(self, row: int) -> None:
        """실패 위치 선택 → 3D 강조(영역 상자·관련 파트)·영역 확대, 가이드 표시. -1이면 해제."""
        cv = self.viewer.canvas
        if row < 0 or row >= len(self._issues):
            self.issue_list.blockSignals(True)
            self.issue_list.setCurrentRow(-1)
            self.issue_list.blockSignals(False)
            cv.set_highlight()
            cv.fit()
            self.issue_field_btn.setEnabled(False)
            return
        if self.issue_list.currentRow() != row:
            self.issue_list.blockSignals(True)
            self.issue_list.setCurrentRow(row)
            self.issue_list.blockSignals(False)
        i = self._issues[row]
        boxes = [(i.lo, i.hi)] if i.lo is not None and i.hi is not None else []
        cv.set_highlight(boxes, i.parts, i.rig_pids)
        where = ""
        if i.lo is not None and i.hi is not None:
            c = [(a + b) / 2 for a, b in zip(i.lo, i.hi)]
            where = f"\n위치(전역 중심): ({c[0]:.2f}, {c[1]:.2f}, {c[2]:.2f}) mm"
        fields = [f for f in i.fields if f in self.spins and not self.spins[f].isHidden()]
        flab = ", ".join(cm.field_label(f) for f in fields[:3])
        self.issue_guide.setText(f"{i.guide}{where}" + (f"\n고칠 칸: {flab}" if flab else ""))
        theme.set_tone(self.issue_guide, "danger")
        self.issue_field_btn.setEnabled(bool(fields))

    def _check_clicked(self, row: int, _col: int) -> None:
        it = self.check_table.item(row, 0)
        name = it.data(Qt.UserRole) if it is not None else None
        k = next((n for n, i in enumerate(self._issues) if i.check == name), -1)
        if k >= 0:
            self.select_issue(k)

    def goto_issue_field(self) -> bool:
        row = self.issue_list.currentRow()
        if row < 0 or row >= len(self._issues):
            return False
        key = next((f for f in self._issues[row].fields if f in self.spins and not self.spins[f].isHidden()), None)
        if key is None:
            return False
        self.tabs.setCurrentIndex(1)
        sp = self.spins[key]
        sp.setFocus(Qt.OtherFocusReason)
        sp.selectAll()
        self.diagram.set_focus_key(key)
        return True

    def _focus_changed(self, _old: Any, new: Any) -> None:
        """입력 칸 포커스 → 도식에서 그 변수 강조."""
        w = new
        while w is not None and w is not self:
            for k, sp in self.spins.items():
                if w is sp:
                    self.diagram.set_focus_key(k)
                    return
            w = w.parentWidget()

    def _check_widths(self) -> None:
        hh = self.check_table.horizontalHeader()
        for c, w in enumerate((120, 52, 70, 190)):
            hh.resizeSection(c, w)

    def confirm(self) -> bool:
        """[시험 레시피 확정]: 미리보기가 최신이 아니면 생성·검사부터(QThread) 하고, 통과하면 이어서 확정한다.
        검사 실패·입력 오류면 확정하지 않고 이유를 보인다. 작업을 시작했으면 True."""
        if self.recipes is None or self._draft is None or self.busy:
            return False
        self._flush_interface()
        vals = self.values()
        if self._already_confirmed(vals):
            self._say("이미 확정된 값입니다(바꾼 값이 없습니다).", "warning")
            return False
        if self._preview_fresh(vals):
            return self._confirm_checked()
        self._confirm_after = True
        if not self.generate():
            self._confirm_after = False
            return False
        return True

    def _confirm_checked(self) -> bool:
        """최신 미리보기의 검사 결과를 보고 확정한다(실패면 이유만 보인다)."""
        if self.recipes is None or self._draft is None:
            return False
        vals = self.values()
        if not self._preview_fresh(vals):
            self._say("미리보기가 최신이 아닙니다. 다시 [시험 레시피 확정]을 누르세요.", "warning")
            return False
        if not self._preview.ok:
            bad = [cm.CHECK_LABELS.get(c.name, c.name) for c in self._preview.checks if not c.passed]
            self._say(f"확정하지 않았습니다: 메쉬 검사 실패 {len(bad)}건({', '.join(bad)}).", "danger")
            return False
        recipes, rid = self.recipes, self._draft.recipe_id
        vals = self.values()

        def done(r: object) -> None:
            link_err = ""
            try:
                moved = recipes.autolink(r)   # 같은 방향 미연결·옛 확정본·PKG 불일치 케이스를 새 확정본에 연결
            except Exception as e:  # noqa: BLE001 - 연결은 '3. 시험 케이스·데이터' 탭에서도 할 수 있다
                moved = ()
                link_err = describe_error(e)
            self._confirmed = r
            self._confirmed_values = vals
            h = r.recipe_hash  # type: ignore[attr-defined]
            ts = _files.project_file_mtime(self._app.project_root, f"{snapshot_dir(rid, h)}/recipe.json")
            self._reload_recipes()
            self._reload_confirmed()
            rig = self.rig_combo.currentData()
            if rig:
                self._fill_drops(rig)
            link = (f"케이스 자동 연결 실패: {link_err} — '3. 시험 케이스·데이터'에서 연결하세요." if link_err else
                    f"케이스 {', '.join(moved)}에 연결했습니다." if moved else
                    "연결할 같은 방향 케이스가 없습니다('3. 시험 케이스·데이터'에서 케이스를 만들거나 연결).")
            kept = tuple(getattr(self._app.project_service, "last_end_time_kept", ())) if moved else ()
            if kept:
                link += f" 직접 정한 종료 시간은 그대로 두었습니다({', '.join(kept)})."
            unmatched = tuple(getattr(recipes, "last_unmatched", ()))
            if unmatched:
                link += (f" 방향이 다른 미연결 케이스 {', '.join(unmatched)}는 그 방향 확정 레시피가 없어 연결하지 "
                         "않았습니다 — 그 방향 레시피를 확정하거나 '3. 시험 케이스·데이터'에서 방향을 바꿔 연결하세요.")
            self.reload_packages()
            self._say(f"확정: {cm.recipe_label(rid, h)} · 해시 {h[:12]} · {_time_text(ts)} · {link}",
                      "warning" if link_err or unmatched else "success")
            self.recipe_confirmed.emit(rid, h)
        return self._run("시험 레시피 확정(rig_fixed.k·model.k 쓰기)", lambda: recipes.confirm(rid), done)

    def _tab_changed(self, i: int) -> None:
        if i == 0:
            rec = self.current_rig()
            if rec is not None:
                self.show_rig(rec)
        elif self._preview is not None and self.view_title.text().startswith("시험기"):
            pv = self._preview
            self._show_preview(pv, cm.mesh_arrays(pv.mesh), cm.scene_arrays(pv.rig_scene))


class ChitLinkTable(QWidget):
    """최적화 계획 탭: chit 케이스 ↔ 확정 시험 레시피(`id@hash8`) 연결 표. 미연결은 검증 오류로 표시한다."""
    linked = Signal(str)

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self.recipes = getattr(app, "rig_recipes", None)
        self._loading = False
        self.table = theme.Table(["케이스", "방향", "시험 레시피", "상태"], "impact.chit@1 케이스가 없습니다.")
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.message)

    def chit_cases(self) -> list[Any]:
        try:
            return [c for c in self._app.project_service.load().cases if c.test_id == "impact.chit@1"]
        except Exception:  # noqa: BLE001
            return []

    def refresh(self) -> None:
        cases = self.chit_cases()
        summaries = list(self.recipes.list()) if self.recipes is not None else []
        latest = {s.recipe_id: s.latest_hash for s in summaries}
        self._loading = True
        t = self.table
        for r in range(t.rowCount()):                  # 옛 셀 위젯은 지연 삭제라 즉시 숨긴다(잔상 방지)
            for col in (2, 3):
                w = t.cellWidget(r, col)
                if w is not None:
                    w.hide()
                    t.removeCellWidget(r, col)
        t.setRowCount(len(cases))
        for r, c in enumerate(cases):
            t.setItem(r, 0, QTableWidgetItem(c.case_id))
            t.setItem(r, 1, QTableWidgetItem(c.orientation))
            combo = QComboBox()
            linked = bool(c.test_recipe_id and c.test_recipe_hash)
            if not linked:
                combo.addItem("(연결 안 됨)", None)
            for s in summaries:
                for h in reversed(s.confirmed):
                    tag = " · 최신" if h == s.latest_hash else ""
                    combo.addItem(cm.recipe_label(s.recipe_id, h) + tag, link_key(s.recipe_id, h))
            if linked:
                key = link_key(c.test_recipe_id, c.test_recipe_hash)
                if combo.findData(key) < 0:
                    combo.addItem(cm.recipe_label(c.test_recipe_id, c.test_recipe_hash) + " (목록에 없음)", key)
                combo.setCurrentIndex(combo.findData(key))
            combo.currentIndexChanged.connect(lambda _i, cid=c.case_id, cb=combo: self._picked(cid, cb.currentData()))
            t.setCellWidget(r, 2, combo)
            st = QLabel()
            if not linked:
                st.setText("✕ 미연결 — 검증 오류")
                theme.set_badge(st, "danger")
            elif latest.get(c.test_recipe_id) not in (None, c.test_recipe_hash):
                st.setText("새 확정본 있음")
                theme.set_badge(st, "warning")
            else:
                st.setText("✓ 연결됨")
                theme.set_badge(st, "success")
            cell = QWidget()
            cl = QHBoxLayout(cell)
            cl.setContentsMargins(6, 2, 6, 2)
            cl.addWidget(st)
            cl.addStretch(1)
            t.setCellWidget(r, 3, cell)
            t.setRowHeight(r, 40)
        hh = t.horizontalHeader()
        for col, w in ((0, 78), (1, 56), (2, 200)):
            hh.resizeSection(col, w)
        self._loading = False
        bad = cm.unlinked_chit_cases(cases)
        if bad:
            self.message.setText(f"미연결 chit 케이스 {len(bad)}개({', '.join(bad)}): 실행 검증에서 오류가 납니다.")
            theme.set_tone(self.message, "danger")
        elif cases:
            self.message.setText("모든 chit 케이스가 확정 시험 레시피에 연결돼 있습니다.")
            theme.set_tone(self.message, "success")

    def link(self, case_ids: list[str], recipe_id: str, recipe_hash: str | None = None) -> bool:
        try:
            self._app.project_service.link_rig_recipe(case_ids, recipe_id, recipe_hash)
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            theme.set_tone(self.message, "danger")
            return False
        self.refresh()
        self.message.setText(f"연결: {', '.join(case_ids)} → {cm.recipe_label(recipe_id, recipe_hash)}"
                             if recipe_hash else f"연결: {', '.join(case_ids)} → {recipe_id}(최신 확정본)")
        theme.set_tone(self.message, "success")
        for cid in case_ids:
            self.linked.emit(cid)
        return True

    def _picked(self, case_id: str, data: object) -> None:
        if self._loading or not data:
            return
        rid, _sep, h = str(data).partition("|")
        # 보낸 콤보를 refresh가 바꾸므로 시그널 처리 밖에서 연결한다
        QTimer.singleShot(0, lambda: self.link([case_id], rid, h or None))


__all__ = ["ChitPanel", "ChitLinkTable", "STANDIN_ID"]
