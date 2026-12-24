"""소형충격(CHIT) 서브탭("2. 모델" 안): 시험 레시피(방법)·조합 화면(단계 18 E2, 계약 docs/contracts/
stage18e-recipe-split-ui.md §2).

화면은 2단계 공통 틀(`test_panel.TestPanelFrame`: 단계 표시줄·시험 레시피 줄·하위 탭 순서·버튼·배지·3D·메쉬 검사)
위에 소형충격 칸만 채운다. 위 줄: [방법 ▾ "chit_rear · 확정 1/2"] [새 ID] [새로 만들기] [복사] [삭제],
그 아래 라이브러리 상태 줄(단계 25, `RecipeLibraryActions`).
하위 탭: 시험기(가져오기·파트 역할·인터페이스, 둘 다 바꾸면 바로 저장) → 위치 조건(조건 1개 = 방법 1개: 하중 조건·방향·
타점, [타점 적용]·[조건 추가] = `copy_method` 후 타점 적용·저장) → 지그·치수(받침판/지지·PCB·팁·메쉬·마찰 = 방법 값)
→ 케이스별 하중(조건 = 방법 ID, PKG = 그 방법 적용 PKG) → 적용 PKG(☑ 바꾸면 바로 저장) → 조합 현황(행 PKG × 열 방법).
위치 조건·지그·치수 탭 아래 = 변수 도식(공통 틀 `set_diagram`, 칸을 누르면 그 변수를 빨간 치수선으로).

저장 규칙: CHIT 폼(위치 조건·지그·치수·마찰)은 [미리보기]·[시험 레시피 확정]·방법 전환·다시 읽기 때 저장한다(그 전엔
배지 "미저장"). 저장은 `RecipeLinkService.save_method("rig", m)`로만 하고, 화면 값 = 폼 값 + 지금 시험기 설정
(`current_method`: 역할을 바꾸면 시험기 PCB 사용 여부도 따라간다, 2단계 예전 초안 규칙). 폼은 사람이 고친 칸만 지금 파일의
방법에 얹는다(`method_fields.merge_edits`, 기준 = 폼을 채운 방법 `_form_base`): 도구나 다른 창이 그사이 바꾼 칸과 폼에 없는
칸은 지킨다. 같은 칸을 양쪽에서 바꿨으면 화면 값을 쓰고 상태 줄에 알린다.
[미리보기] = PKG 탭 저장 → 폼 저장 → 적용 PKG마다 `generate_combo` + 진단(공통 `run_task`, 배경 작업). 결과는 이번 세션
동안 (방법, PKG)별로 두고, 적용 PKG 표 행을 고르면 오른쪽 3D·메쉬 검사가 그 조합을 보인다.
[시험 레시피 확정] = 이 방법 적용 PKG 중 확정이 아닌 조합에 `confirm_combos`(미리보기 없이 눌러도 된다: 백엔드가 검사).

UI는 `App.rigs`(RigService)·`App.recipe_links`(조합 조회·확정·케이스, 방법 저장)·`recipe_links.service("rig")`(방법
만들기·복사·지우기·미리보기)만 부른다. 폼 ↔ 방법 변환·즉시 검사는 `ui/chit_model.py`, 단계·배지·'변경됨' 계산은
`ui/combo_model.py`(둘 다 Qt 비의존).
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGridLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidgetItem, QPushButton, QScrollArea,
                               QSpinBox, QSplitter, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.method_fields import clash_note, merge_edits
from ap_pkg_matfit.application.recipe_combos import check_method_id, combo_id
from ap_pkg_matfit.application.rig_recipes import snapshot_dir
from ap_pkg_matfit.application.rig_service import section_force
from ap_pkg_matfit.domain.chit_diagnose import diagnose
from ap_pkg_matfit.domain.chit_geometry import rig_board_candidate
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import is_tape
from ap_pkg_matfit.domain.rig import STANDIN_RIG_ID
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import _files, chit_model as cm, combo_model as km, theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.chit_diagram import ChitDiagram
from ap_pkg_matfit.ui.mesh_view import ROLE_COLORS
from ap_pkg_matfit.ui.pages.case_loads import CaseLoadTable
from ap_pkg_matfit.ui.pages.combo_tabs import AppliesTable, ComboLinkState, ComboMatrix
from ap_pkg_matfit.ui.pages.friction_box import FrictionBox
from ap_pkg_matfit.ui.pages.recipe_library_actions import RecipeLibraryActions
from ap_pkg_matfit.ui.pages.recipe_steps import COMBO_TITLES, REDO
from ap_pkg_matfit.ui.pages.test_panel import (FIELD_WIDTH, CheckRow, PanelContext, TestPanelFrame, ask,
                                               fmt_value, load_tab_widgets, pkg_step_or_todo, say)
from ap_pkg_matfit.ui.view_models import describe_error

KIND = cm.RIG_LINK_KIND                 # 이 패널이 다루는 시험 레시피 연결 종류("rig")
PART_COLUMNS = ("PID", "이름", "요소", "절점", "외곽 크기(bbox) [mm]", "출처", "역할")
C_ROLE = len(PART_COLUMNS) - 1
# 칸 묶음 → 열(지그·위치 | PCB | 팁·메쉬). 지지/받침판은 하중 조건에 맞는 것만 보인다.
_GROUP_COLUMN = {"supports": 0, "plate": 0, "placement": 0, "pcb": 1, "tip": 2, "mesh": 2}
AUTOSAVE_MS = 400              # 인터페이스 값 변경 → 자동 저장까지 지연(연달아 바꿀 때 한 번만 저장)
DESCRIPTION = ("시험기 .k는 그대로 두고 팁·지그·PCB 위치(시험 레시피)를 정한 뒤 대상 PKG마다 [미리보기]로 검사하고 "
               "[시험 레시피 확정]으로 PKG별 시험 모델을 확정합니다.")
ID_TIP = "영문 소문자·숫자·_·-, 40자 이내, '--'·앞뒤 '-' 금지(비우면 자동)"
DROP_TAB = "시험기 고정 파일(rig_fixed) 보고"
CONFIRM_TIP = ("이 시험 레시피의 대상 PKG 중 확정 안 된 PKG별 시험 모델을 확정합니다(검사는 확정 때도 합니다). 확정 모델에 model.k·"
               "rig_fixed.k를 씁니다. 확정했는데 확정 모델이 반영 안 된 케이스가 있으면 반영합니다.")


@dataclass(frozen=True)
class ComboPreview:
    """CHIT 조합 미리보기 하나(이번 세션): 적용 PKG 표 글(`summary`), 만들었으면 ChitPreview·3D 배열·실패 위치.
    입력 오류로 못 만들었으면 preview 없음(summary의 error)."""
    package_id: str
    summary: km.PackagePreview
    preview: Any = None
    arrays: Any = None
    scene: Any = None
    issues: tuple[Any, ...] = ()


class ChitPanel(RecipeLibraryActions, ComboLinkState, TestPanelFrame):
    """소형충격(CHIT) 서브탭: 공통 틀(`TestPanelFrame`)을 시험기·위치 조건(타점)·지그·PCB·팁·하중·적용 PKG·조합 현황으로
    채운다(방법·조합 화면)."""

    def __init__(self, app: AppLike, ctx: PanelContext | None = None, parent: QWidget | None = None) -> None:
        super().__init__(ctx.label if ctx is not None and ctx.label else "소형충격", DESCRIPTION, parent,
                         titles=COMBO_TITLES)
        self._app = app
        self._ctx = ctx
        self.rigs = getattr(app, "rigs", None)
        self.links = getattr(app, "recipe_links", None)
        try:
            self.svc: Any = self.links.service(KIND) if self.links is not None else None
        except Exception:  # noqa: BLE001 - 연결 종류 없음
            self.svc = None
        self.recipes = self.svc                 # 시험 레시피(방법·조합) 서비스(RigRecipeService)
        self.tests = tuple(k.test_id for k in (ctx.kinds if ctx is not None and ctx.kinds else TEST_KINDS.all())
                           if not k.legacy and k.input_panel == "chit")
        self._method_id: str | None = None
        self._methods: dict[str, Any] = {}             # 방법 ID → 저장된 방법(읽을 수 없으면 빠짐)
        self._statuses: tuple[Any, ...] = ()           # 이 연결 종류의 조합 표(combo_table)
        self._issues_by: tuple[Any, ...] = ()          # 지금 방법 method_issues
        self._cases: tuple[Any, ...] = ()
        self.init_link_state()                         # 확정인데 연결 안 된 케이스(`ComboLinkState`)
        self._packages: tuple[Any, ...] = ()
        self._previews: dict[tuple[str, str], ComboPreview] = {}
        self._shown_pkg: str | None = None
        self._saved_values: dict[str, Any] | None = None   # 폼을 저장본에서 채운 직후 값(미저장 판정)
        self._form_base: Any = None                         # 폼을 채운 방법(사람이 고친 칸을 얹을 기준)
        self._loads_touched = False
        self._rig_pcb_hint = 0                 # 현재 시험기 역할에서 쓸 시험기 PCB(0 = 지그·PCB 생성)
        self._loading = False
        self.confirm_delete = lambda text: ask(self, "시험 레시피 삭제", text)

        # ---------------------------------------------------------- 시험 레시피 줄
        self.show_method_buttons()
        self.init_library(KIND, getattr(app, "recipe_library", None) if self.svc is not None else None)
        self.new_id_edit.setToolTip(ID_TIP)
        self.new_btn.setToolTip("시험기 탭의 시험기·위치 조건 탭의 하중 조건·방향으로 새 시험 레시피를 만듭니다(새로 생성한 파트 "
                                "치수로 채움, 프로젝트 PKG 전부 적용).")
        self.copy_btn.setToolTip("지금 시험 레시피를 새 ID로 복사합니다(비우면 <ID>_t2 …).")
        self.delete_btn.setToolTip("지금 시험 레시피를 지웁니다(쓰는 케이스가 있으면 거절).")
        self.recipe_combo.setToolTip("시험 레시피(시험 방법, 조건 1개) · 대상 PKG 중 확정한 PKG 수")

        # ---------------------------------------------------------- 시험기
        self.rig_combo = QComboBox()
        self.rig_combo.setMinimumWidth(160)
        self.rig_id_edit = QLineEdit()
        self.rig_id_edit.setPlaceholderText("새 시험기 ID(비우면 파일 이름)")
        self.import_btn = QPushButton("시험기 .k 라이브러리에 등록…")
        self.standin_btn = QPushButton("내장 표준 시험기 쓰기")
        self.standin_badge = QLabel("내장 표준 시험기")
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
        self.issue_table = theme.Table(["위치", "내용"], "파일 읽기 경고가 없습니다.")
        self.drop_table = theme.Table(["종류", "ID", "사유"], "시험 레시피를 확정하면 시험기 고정 파일(rig_fixed.k)의 "
                                                            "남긴 파트·뺀 항목 보고가 표시됩니다.")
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
        il.addRow("하중 측정 위치(센서)", self.force_combo)
        il.addRow("", self.iface_note)
        drop = QWidget()
        dl = QVBoxLayout(drop)
        dl.setContentsMargins(0, 6, 0, 0)
        dl.addWidget(self.drop_label)
        dl.addWidget(self.drop_table, 1)
        self.rig_sub = QTabWidget()
        self.rig_sub.addTab(iface, "장착·측정 설정")
        self.rig_sub.addTab(self.issue_table, "파일 읽기 경고")
        self.rig_sub.addTab(drop, DROP_TAB)
        rsplit = QSplitter(Qt.Vertical)
        rsplit.setChildrenCollapsible(False)
        rsplit.addWidget(self.part_table)
        rsplit.addWidget(self.rig_sub)
        rsplit.setSizes([330, 150])
        rl.addWidget(rsplit, 1)

        # ---------------------------------------------------------- 위치 조건: 하중 조건·방향·타점(조건 1개 = 방법 1개)
        self.load_combo = QComboBox()
        for k, v in cm.LOAD_LABELS.items():
            self.load_combo.addItem(v, k)
        self.side_combo = QComboBox()
        for k, v in cm.SIDE_LABELS.items():
            self.side_combo.addItem(v, k)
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
        # 타점 조건: 시험기·팁 고정, 지그·PCB·패키지를 충격 축에 수직인 평면에서 옮긴다
        self.point_a = self._dspin(-500.0, 500.0, 3)
        self.point_b = self._dspin(-500.0, 500.0, 3)
        for sp in (self.point_a, self.point_b):
            sp.setFixedWidth(FIELD_WIDTH)
        self.point_apply_btn = QPushButton("타점 적용")
        self.point_apply_btn.setToolTip("시험기와 팁은 그대로 두고 지그·PCB·패키지를 옮겨 팁이 이 위치를 치게 합니다"
                                        "(저장은 [미리보기]·[시험 레시피 확정] 때).")
        self.point_new_btn = QPushButton("조건 추가")
        self.point_new_btn.setToolTip("지금 시험 레시피를 복사해(새 ID 칸, 비우면 <ID>_t2 …) 새 조건(시험 레시피)을 만들고 "
                                      "위 타점을 적용해 저장합니다. 조건 삭제는 위 줄 [삭제].")
        cond_tab = QWidget()
        cdl = QVBoxLayout(cond_tab)
        cdl.setContentsMargins(0, 8, 0, 0)
        cdl.setSpacing(8)
        hint = QLabel("조건 하나 = 시험 레시피 하나입니다. 전면은 패키지 쪽을, 후면은 PCB 쪽을 팁이 칩니다. 타점은 "
                      "패키지 중심에서 팁 축까지의 거리이며, 시험기와 팁은 그대로 두고 지그·PCB·패키지를 옮깁니다.")
        hint.setWordWrap(True)
        theme.muted(hint)
        cdl.addWidget(hint)
        cform = QFormLayout()
        cform.setVerticalSpacing(6)
        cform.addRow("하중 조건", self.load_combo)
        cform.addRow("방향", self.side_combo)
        cdl.addLayout(cform)
        self.point_box = QGroupBox("타점 [mm] — 충격 축 -x면 a = Y, b = Z")
        pbl = QHBoxLayout(self.point_box)
        pbl.addWidget(QLabel("a"))
        pbl.addWidget(self.point_a)
        pbl.addWidget(QLabel("b"))
        pbl.addWidget(self.point_b)
        pbl.addWidget(self.point_apply_btn)
        pbl.addStretch(1)
        cdl.addWidget(self.point_box)
        cdl.addStretch(1)
        crow2 = QHBoxLayout()                   # 조건 버튼 줄(3점굽힘 위치 조건과 같은 자리·같은 이름)
        crow2.addWidget(self.point_new_btn)
        crow2.addStretch(1)
        cdl.addLayout(crow2)
        self.point_apply_btn.clicked.connect(lambda: self.apply_impact_point(self.point_a.value(), self.point_b.value()))
        self.point_new_btn.clicked.connect(lambda: self.add_impact_condition(self.point_a.value(),
                                                                             self.point_b.value()))

        # ---------------------------------------------------------- 지그·치수: 지그·PCB·팁·메쉬·마찰(= 방법 값)
        self.spins: dict[str, QDoubleSpinBox | QSpinBox] = {}
        self.groups: dict[str, QGroupBox] = {}
        grid = QGridLayout()                    # 1행: 세 열(지그·PCB·팁·메쉬), 2행: 마찰 묶음(앞 두 열 폭)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        cols = [QVBoxLayout() for _ in range(3)]
        for i, c in enumerate(cols):
            c.setSpacing(8)
            grid.addLayout(c, 0, i)
            grid.setColumnStretch(i, 1)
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
                sp.setFixedWidth(FIELD_WIDTH)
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
        # 지그↔시편 마찰(단계 18 D2, 방법 chit.contacts): 팁↔대상·비접합 층·후면 홈·PCB↔고정구(automatic) 접촉.
        # 세 열 아래, 앞 두 열 폭 묶음: 열 안에 두면 그 열이 넓어져 1280×720에서 팁 칸이 가로로 더 밀려나고, 세 열 전체
        # 폭이면 가로 넘침 속으로 칸 아래 글 끝이 숨는다
        self.friction = FrictionBox()
        self.friction.edited.connect(self._form_changed)
        grid.addWidget(self.friction, 1, 0, 1, 2)
        for c in cols:
            c.addStretch(1)
        for c in (self.load_combo, self.side_combo, self.rot_combo, self.tip_mat_combo):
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
        hl.addLayout(grid)
        hl.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(holder)
        self.jig_scroll = scroll                # 지그·치수 탭 스크롤(화면 시험이 가로 넘침을 잰다)
        spec_tab = QWidget()
        sl = QVBoxLayout(spec_tab)
        sl.setContentsMargins(0, 8, 0, 0)
        sl.addWidget(scroll, 1)

        # ---------------------------------------------------------- 케이스별 하중(조건 = 방법 ID, PKG = 적용 PKG)
        self.loads = CaseLoadTable(lambda c: TEST_KINDS.input_panel(c.test_id) == "chit", combo=True)
        self.loads.attach(app, self.tests)
        self.loads.attach_combo(KIND, self._condition_items, self._condition_packages, self._default_condition)
        load_tab, self.load_save_btn, self.load_message = load_tab_widgets(self.loads)

        # ---------------------------------------------------------- 적용 PKG · 조합 현황
        self.applies = AppliesTable()
        self.applies.set_applies = self._set_applies
        self.matrix = ComboMatrix()

        self.add_tab("rig", rig_tab)
        self.add_tab("conditions", cond_tab)
        self.add_tab("jig", spec_tab)
        self.add_tab("loads", load_tab)
        self.add_tab("applies", self.applies)
        self.add_tab("matrix", self.matrix)
        self.load_tab_index = self.tab_index("loads")

        # ---------------------------------------------------------- 변수 도식(위치 조건·지그·치수 탭 아래)·검사 실패 위치
        self.diagram: ChitDiagram = ChitDiagram()   # 입력 변수 도식(포커스된 칸 강조)
        self._diagram_widgets: dict[int, str] = {id(self.point_a): "point.a", id(self.point_b): "point.b",
                                                 id(self.load_combo): "load", id(self.side_combo): "side"}
        self.set_diagram(self.diagram)
        self.generate_btn.setToolTip("PKG·폼 편집을 저장하고 대상 PKG마다 형상·메쉬를 만들어 검사합니다(확정하지 않음).")
        self.confirm_btn.setToolTip(CONFIRM_TIP)
        self.deck_btn.setToolTip("고른 PKG의 최신 확정 모델 폴더(model.k·rig_fixed.k)를 엽니다.")
        self.issue_field_btn.setToolTip("지그·치수 탭에서 이 실패를 고칠 입력 칸으로 이동합니다(변수 도식에도 표시).")
        self.issue_drop_btn = QPushButton("시험기 파일에 남은 시편 파트 빼기")
        self.issue_drop_btn.setToolTip("새로 만든 팁·패키지가 두께 전체로 관통하는 시험기 고정 파트(시험기 파일에 남은 원래 "
                                       "시험품으로 보임)의 역할을 '빼기'로 바꿉니다. 역할 표에서 되돌릴 수 있습니다.")
        self.add_issue_button(self.issue_drop_btn)

        self._issues: list[Any] = []
        self.issue_list.currentRowChanged.connect(self.select_issue)
        self.check_table.cellClicked.connect(self._check_clicked)
        self.issue_field_btn.clicked.connect(self.goto_issue_field)
        self.issue_clear_btn.clicked.connect(lambda: self.select_issue(-1))
        self.issue_drop_btn.clicked.connect(self.drop_suggested_parts)
        self._set_checks(None)
        self.import_btn.clicked.connect(self._pick_rig_file)
        self.standin_btn.clicked.connect(self.use_standin)
        self.rig_combo.activated.connect(lambda _i: self.select_rig(self.rig_combo.currentData()))
        for c in (self.axis_combo, self.mount_combo, self.force_combo):
            c.currentIndexChanged.connect(lambda _i: self._interface_changed())
        for sp in self.center_spins:
            sp.valueChanged.connect(lambda _v: self._interface_changed())
        self.recipe_combo.activated.connect(lambda _i: self.select_method(self.recipe_combo.currentData()))
        self.new_btn.clicked.connect(lambda: self.new_method())
        self.copy_btn.clicked.connect(lambda: self.copy_method())
        self.delete_btn.clicked.connect(lambda: self.delete_method())
        self.loads.edited.connect(self._loads_edited)
        self.loads.cases_changed.connect(lambda _cid="": self._cases_changed(True))
        self.loads.assigned.connect(lambda _cid: self._cases_changed(False))
        self.load_save_btn.clicked.connect(self.save_loads)
        self.applies.changed.connect(self._applies_saved)
        self.applies.package_selected.connect(self.show_package)
        self.matrix.open_cell.connect(self.open_cell)
        self.matrix.confirm_requested.connect(self.confirm_cells)
        self.generate_btn.clicked.connect(self.generate)
        self.confirm_btn.clicked.connect(self.confirm)
        self.steps.clicked.connect(self._step_clicked)
        self.tabs.currentChanged.connect(self._tab_changed)
        if self.rigs is None or self.svc is None:
            for w in (self.import_btn, self.standin_btn, self.generate_btn, self.confirm_btn, self.new_btn,
                      self.copy_btn, self.delete_btn, self.point_new_btn):
                w.setEnabled(False)
            self.say("이 설치본에는 소형충격 기능이 없습니다.")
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
        return self.task_busy()

    def wait(self, timeout_ms: int = 60000) -> None:
        """배경 작업(`run_task`)이 끝날 때까지 기다린다(시험·닫기용)."""
        if self._bg is not None:
            self._bg.wait(timeout_ms)

    def _say(self, text: str, tone: str = "neutral") -> None:
        say(self.message, text, tone)

    def _set_deck(self) -> None:
        """[덱 폴더 열기] = 고른 조합(지금 방법 × 적용 PKG 표에서 고른 PKG)의 최신 확정본 폴더(model.k·rig_fixed.k)."""
        st = self._mine().get(self._shown_pkg or "")
        h = getattr(st, "recipe_hash", None)
        self.set_deck_dir(None if not h else Path(self._app.project_root) / snapshot_dir(st.combo_id, h))

    # ================================================================ 읽기(디스크 → 캐시)
    @property
    def method_id(self) -> str | None:
        return self._method_id

    def method(self) -> Any:
        """지금 방법(저장본). 없으면 None."""
        return self._methods.get(self._method_id or "")

    def takes(self, package: Any) -> bool:
        """이 화면이 다루는 대상인가(PKG와 테이프 시편은 같은 목록에 있다)."""
        return not is_tape(package)

    def _read(self) -> None:
        """방법·조합 표·케이스·PKG를 다시 읽는다(화면은 `_show`). 처음 읽을 때 한 번 확정 조합의 연결 안 된 케이스를
        잇는다(`ComboLinkState.recover_links`)."""
        if self.svc is None or self.links is None:
            return
        recovered = self.recover_links(self.links, KIND)
        if recovered:
            self._say(recovered, "warning")
        methods: dict[str, Any] = {}
        try:
            ids = self.svc.methods()
        except Exception as e:  # noqa: BLE001
            ids = ()
            self._say(describe_error(e), "danger")
        for mid in ids:
            try:
                methods[mid] = self.svc.method(mid)
            except MatfitError:
                continue                       # 읽을 수 없는 방법은 조합 현황 사유 행으로 보인다
        self._methods = methods
        if self._method_id not in methods:
            self._method_id = next(iter(methods), None)
        try:
            self._statuses = tuple(self.links.combo_table(KIND))
        except Exception:  # noqa: BLE001 - 표시는 보조
            self._statuses = ()
        self.read_unlinked(self.links, self._statuses)
        try:
            m = self._app.project_service.load()
            self._cases = tuple(m.cases)
            self._packages = tuple(p for p in m.packages if self.takes(p))
            self._methods, self._statuses = km.keep_known(methods, self._statuses, self._packages)
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
        self._issues_by = ()
        if self._method_id:
            try:
                self._issues_by = tuple(self.svc.method_issues(self._method_id))
            except MatfitError:
                self._issues_by = ()
        self.read_library()

    def _mine(self) -> dict[str, Any]:
        """지금 방법의 조합 상태(PKG → ComboStatus)."""
        return {s.package_id: s for s in self._statuses if s.method_id == self._method_id and s.package_id}

    # ---- 하중 표 조건·PKG 칸(CHIT 조건 = 방법 ID)
    def _condition_items(self) -> list[tuple[str, str]]:
        return [(mid, mid) for mid in self._methods]

    def _condition_packages(self, condition_id: str | None) -> tuple[str, ...]:
        m = self._methods.get(condition_id or "")
        return tuple(m.applies_to) if m is not None else ()

    def _default_condition(self) -> str | None:
        return self._method_id if self._method_id in self._methods else None

    # ================================================================ 화면 채우기
    def reload(self) -> None:
        """시험기 목록과 방법·조합·케이스를 다시 읽는다(선택 유지, 폼 편집은 먼저 저장)."""
        if self.rigs is None or self.svc is None:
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
        rig = cur_rig if self.rig_combo.findData(cur_rig) >= 0 else self.rig_combo.itemData(0)
        if rig:
            self.select_rig(rig, show=self.tabs.currentIndex() == self.tab_index("rig"))
        self.reload_project()

    def _show(self, form: bool = True) -> None:
        """캐시로 위 줄·탭·표·단계를 다시 채운다. form = 폼도 저장본으로(저장 실패면 False로 화면 값 유지)."""
        self._fill_methods()
        m = self.method()
        if form:
            self._load_form(m)
        else:
            self._sync_form()
        self._fill_loads()
        self._fill_applies()
        self.matrix.load([p.package_id for p in self._packages], list(self._methods), self._statuses, self._unlinked)
        on = m is not None
        for w in (self.copy_btn, self.delete_btn):
            w.setEnabled(on and not self.busy)
        applies = tuple(m.applies_to) if on else ()
        self.show_package(self._shown_pkg if self._shown_pkg in applies else (applies[0] if applies else None))
        self.refresh_steps()

    def _fill_loads(self) -> None:
        self.loads.sync_cases(self._cases)
        self.mass_warnings()
        self._loads_touched = self._loads_touched and bool(self.loads.changed_cases())
        self.load_save_btn.setEnabled(self._loads_touched)

    def sync_loads(self) -> None:
        """다른 탭이 케이스 하중을 다시 계산해 저장했다: 하중 표만 다시 읽는다(고치고 있는 칸의 글은 그대로 둔다)."""
        self._cases = tuple(self._app.project_service.load().cases)
        self._fill_loads()

    def _load_form(self, m: Any) -> None:
        """폼을 저장된 방법 값으로 채운다(방법의 시험기를 시험기 탭에서도 고른다). 방법이 없으면 폼은 그대로."""
        self._saved_values = None
        self._form_base = m
        if m is None:
            self._form_changed()
            return
        rid = m.rig.rig_id
        if self.rig_combo.findData(rid) >= 0 and self.rig_combo.currentData() != rid:
            self.select_rig(rid, show=self.tabs.currentIndex() == self.tab_index("rig"))
        self.set_values(cm.to_values(m))
        self._saved_values = self.values()
        self._form_changed()

    def _sync_form(self) -> None:
        """지금 방법이 폼을 채운 값과 다르면(도구나 다른 창이 바꿈) 폼을 지금 값으로 맞춘다. 고치던 칸이 있으면 그대로 둔다
        (저장할 때 고친 칸만 얹는다). 폼의 방법이 지워졌으면 지금 방법으로 채운다."""
        m, base = self.method(), self._form_base
        if m is base:
            return
        if m is None or base is None or m.method_id != base.method_id or (
                not self.form_dirty and cm.to_values(m) != cm.to_values(base)):
            self._load_form(m)

    def _fill_methods(self) -> None:
        cb = self.recipe_combo
        cb.blockSignals(True)
        cb.clear()
        for mid in self._methods:
            cb.addItem(km.method_label(mid, self._statuses), mid)
        if self._method_id:
            cb.setCurrentIndex(cb.findData(self._method_id))
        cb.blockSignals(False)

    def _fill_applies(self) -> None:
        m = self.method()
        mine = self._mine()
        current = self.current_method()
        previews = {}
        for pkg in self._packages:
            p = pkg.package_id
            pv = self._previews.get((self._method_id or "", p))
            previews[p] = km.preview_text(pv.summary if pv is not None else None,
                                          km.change_key(current, pkg) if current is not None else None)
        errors: dict[str, list[str]] = {}
        for i in self._issues_by:
            path = str(i.path)
            if i.severity == "error" and path.startswith("applies_to."):
                errors.setdefault(path.split(".")[1], []).append(i.message)
        cases = {p: st.cases for p, st in mine.items()}
        self.applies.load(self._packages, m.applies_to if m is not None else (), mine, previews, errors, cases,
                          enabled=m is not None)

    def _after_save(self) -> None:
        """바로 저장한 뒤(적용 PKG·시험기 역할·인터페이스): 표·단계만 다시(폼 미저장 편집은 그대로)."""
        self._sync_form()
        self._fill_methods()
        self.loads.sync_cases(self._cases)
        self.mass_warnings()
        self._fill_applies()
        self.matrix.load([p.package_id for p in self._packages], list(self._methods), self._statuses, self._unlinked)
        self._set_deck()
        self.refresh_steps()

    def _status_changed(self) -> None:
        """시험기 역할·인터페이스를 저장함 → 조합 상태(시험기 설정 변경 = 재확정 필요)·방법 검사를 다시 읽는다."""
        self._read()
        self._after_save()

    # ================================================================ 2. 모델 페이지와 주고받기(TestPanelFrame)
    def run_panels(self) -> list[Any]:
        return []

    @property
    def form_dirty(self) -> bool:
        """폼(위치 조건·지그·치수·마찰)을 저장본과 다르게 고쳤다."""
        return (self.method() is not None and self._saved_values is not None
                and not cm.same_values(self.values(), self._saved_values))

    @property
    def unsaved(self) -> bool:
        return self.form_dirty or self._loads_touched

    def reload_project(self) -> None:
        """폼·하중 편집은 먼저 저장(실패면 화면 값 유지) → 방법·조합·케이스를 다시 읽는다."""
        ok = self.flush("다시 읽기")
        self._read()
        self._show(form=ok)

    def packages_changed(self) -> None:
        self._read()
        self._show(form=False)

    def package_saved(self) -> tuple[str, ...]:
        """[PKG 저장] 뒤: 재확정 필요 조합(이 탭 모든 방법)."""
        self._read()
        self._show(form=False)
        return tuple(s.combo_id for s in self._statuses if s.state == "재확정 필요")

    # ================================================================ 저장
    def current_method(self) -> Any:
        """화면 값의 방법: 저장본 + 폼 값(미저장 편집) + 지금 시험기 설정(rigs.get(id).config, 역할을 바꾸면 시험기 PCB
        사용 여부도 따라간다 — 확정·미리보기 때 서비스가 하는 갱신과 같은 규칙). 방법이 없으면 None."""
        m = self.method()
        if m is None:
            return None
        return self._with_rig(self._merge_edits(m)[0] if self.form_dirty else m)

    def _merge_edits(self, now: Any) -> tuple[Any, tuple[str, ...]]:
        """`now`(저장된 방법)에 폼에서 사람이 고친 칸만 얹는다(`method_fields.merge_edits`). (방법, 양쪽에서 바꾼 칸)."""
        base = self._form_base
        if base is None or self._saved_values is None:
            return now, ()
        return merge_edits(base, cm.apply_values(base, cm.edited_values(self.values(), self._saved_values)), now)

    def _with_rig(self, m: Any) -> Any:
        """방법에 지금 시험기 설정을 넣는다."""
        if self.rigs is not None:
            try:
                rec = self.rigs.get(m.rig.rig_id)
            except Exception:  # noqa: BLE001 - rig 없음은 서비스 검사가 알린다
                rec = None
            if rec is not None and rec.config != m.rig:
                m = replace(m, rig=rec.config)
                board = rig_board_candidate(rec.model.parts, rec.config.roles)
                if board != m.chit.rig_board_pid:   # 역할을 바꾸면 시험기 PCB 사용 여부도 따라간다
                    m = replace(m, chit=replace(m.chit, rig_board_pid=board))
        return m

    def flush(self, why: str) -> bool:
        """저장 안 된 폼·하중 편집을 저장한다. 편집이 없거나 저장했으면 True, 값이 잘못돼 못 하면 화면 값을 두고 경고한 뒤
        False. 폼은 사람이 고친 칸만 지금 파일의 방법에 얹는다(3점굽힘의 `MethodFlow`와 같은 규칙)."""
        done: list[str] = []
        self.clash_text = ""
        try:
            m = self.method()
            if m is not None and self.form_dirty and self.links is not None and self.svc is not None:
                if m.method_id not in self.svc.methods():
                    self._say(f"⚠ {why}: {km.gone_text(m.method_id)}", "danger")
                    return False
                self._save_form(m.method_id)
                done.append(f"시험 레시피 {m.method_id}")
            if self._loads_touched:
                done += self.loads.apply(self._app.project_service)
                self._loads_touched = False
        except Exception as e:  # noqa: BLE001
            self._say(f"⚠ {why}: 편집을 저장하지 못해 화면 값을 그대로 둡니다 — {describe_error(e)}", "danger")
            return False
        if done:
            note = self.clash_text
            self.say_done(f"{why}: 저장 안 된 편집을 먼저 저장했습니다({' · '.join(done)}).", "warning")
            self.clash_text = note                  # 이어지는 작업의 끝 글에도 붙인다(이 글은 곧 덮인다)
        return True

    def _save_form(self, method_id: str) -> None:
        """폼에서 고친 칸만 지금 파일의 방법에 얹어 저장한다. 다른 곳에서 바꾼 칸이 있으면 폼도 새 값으로 다시 채운다."""
        with self._app.project_service.hold_lock():
            new, clashes = self._merge_edits(self.svc.method(method_id))
            problems = cm.check_values(self.values()) or cm.check_values(cm.to_values(new))
            if problems:
                raise MatfitError(ErrorCode.INVALID_INPUT, "입력 오류: " + " / ".join(msg for _k, msg in problems))
            self.links.save_method(KIND, self._with_rig(new))
            saved = self.svc.method(method_id)
        self.clash_text = clash_note(KIND, clashes)
        base, self._methods[method_id] = self._form_base, saved
        edits = cm.edited_values(self.values(), self._saved_values or {})
        if cm.same_values(cm.to_values(new), cm.to_values(cm.apply_values(base, edits))):
            self._form_base, self._saved_values = saved, self.values()
        else:
            self._load_form(saved)

    def _set_applies(self, packages: list[str]) -> Sequence[str]:
        if not self._method_id or self.links is None:
            raise MatfitError(ErrorCode.INVALID_INPUT, "시험 레시피를 먼저 만드세요")
        return self.save_applies(self.links, KIND, self._method_id, packages)

    def _applies_saved(self) -> None:
        self._read()
        self._after_save()

    # ================================================================ 케이스별 하중
    def _loads_edited(self) -> None:
        self._loads_touched = True
        self.load_save_btn.setEnabled(True)
        self.refresh_steps()

    def _cases_changed(self, added: bool) -> None:
        """하중 탭에서 케이스를 추가·삭제하거나 조건·PKG를 바꿈 → 케이스 수·조합 상태를 다시."""
        self._read()
        self._after_save()
        if added:
            self.cases_changed.emit()

    def reload_loads(self) -> list[str]:
        """CHIT 케이스 하중 표를 프로젝트에서 다시 읽는다(고치던 값은 버린다). 반환 = 질량 경고(`mass_warnings`)."""
        try:
            cases = self._app.project_service.load().cases
        except Exception:  # noqa: BLE001
            cases = ()
        self.loads.load(cases)
        self._loads_touched = False
        self.load_save_btn.setEnabled(False)
        warn = self.mass_warnings()
        if warn:
            say(self.load_message, self._mass_text(warn), "warning")
        return warn

    def mass_warnings(self) -> list[str]:
        """연결된 확정본 팁의 계산 질량과 10 % 넘게 다른 케이스 질량 칸에 안내를 단다. 반환 = 'id(+25%)'."""
        out: list[str] = []
        if self.svc is None:
            return out
        for c in self.loads.cases:
            mass = dict(c.load).get("mass")
            if mass is None or not (c.test_recipe_id and c.test_recipe_hash):
                continue
            try:
                tip = cm.recipe_tip_mass_g(self.svc.confirmed(c.test_recipe_id, c.test_recipe_hash).chit)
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
        return (f"⚠ 충격체 질량이 케이스에 반영된 확정 모델 팁의 계산 질량과 10 % 넘게 다릅니다: {', '.join(warn)} — "
                "해석에는 케이스 질량을 씁니다.")

    def save_loads(self) -> bool:
        """[하중 저장]: 바꾼 속도·질량·종료 시간·Time step만 케이스에 저장(시험 레시피와 무관해 재확정 불필요)."""
        svc = self._app.project_service
        try:
            done = self.loads.apply(svc)
        except Exception as e:  # noqa: BLE001
            say(self.load_message, describe_error(e), "danger")
            return False
        warn = self.reload_loads()
        text = "저장: " + " · ".join(done) if done else "바뀐 값이 없습니다."
        say(self.load_message, text + (" " + self._mass_text(warn) if warn else ""),
            "warning" if warn else "success" if done else "neutral")
        self.refresh_steps()
        return bool(done)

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
            self.show_tab("rig")
            n = len(rec.model.parts)  # type: ignore[attr-defined]
            self._say(f"가져옴: {rig_id} · 파트 {n}개 · 원본 파일 그대로 보관",  # type: ignore[attr-defined]
                      "success")
        return self.run_task("시험기 가져오기", lambda: rigs.import_rig(Path(path), rig_id), done,
                             buttons=(self.import_btn, self.standin_btn, self.new_btn, self.copy_btn, self.delete_btn,
                                      self.point_new_btn))

    def use_standin(self) -> bool:
        """내장 대역 시험기(`App.standin_rig`). 이미 가져왔으면 그것을 고른다."""
        assert self.rigs is not None
        if any(r.model.rig_id == STANDIN_RIG_ID for r in self.rigs.list()):
            self.select_rig(STANDIN_RIG_ID)
            self.show_tab("rig")
            self._say(f"내장 표준 시험기 {STANDIN_RIG_ID}(이미 가져옴)", "success")
            return True
        return self.import_rig(str(self._app.standin_rig), STANDIN_RIG_ID)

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
        self.rig_info.setText(f"{m.source_name} · {m.size_bytes / 1024:,.0f} KB · 파트 {len(m.parts)}개 "
                              f"(새로 생성 {n_rep}, 뺌 {n_drop}) · 재료 {len(m.materials)} · 접촉 {len(m.contacts)} · "
                              f"종료 시간 {m.end_time_s if m.end_time_s is not None else '-'} s")
        self._rig_pcb_hint = rig_board_candidate(m.parts, roles)
        self._fill_parts(rec)
        self._fill_interface(rec)
        t = self.issue_table
        t.setRowCount(len(m.issues))
        for r, iss in enumerate(m.issues):
            t.setItem(r, 0, QTableWidgetItem(iss.path))
            t.setItem(r, 1, QTableWidgetItem(iss.message))
        self.rig_sub.setTabText(1, f"파일 읽기 경고 ({len(m.issues)})")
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
        self._status_changed()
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
            self.force_combo.addItem(f"시험기 접촉 {c.cid} {c.title or c.keyword}", f"rig:{c.cid}")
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
        self._say("장착·측정 설정 저장(시험 레시피에는 다음 미리보기·확정부터 반영)", "success")
        self._status_changed()
        return True


    def _fill_drops(self, rig_id: str) -> None:
        """이 rig을 쓰는 최신 조합 확정본의 rig_fixed.json(제외·삭제 보고)."""
        rows: list[tuple[str, int, str]] = []
        source = ""
        for st in sorted((s for s in self._statuses if s.recipe_hash), key=lambda s: s.state != "확정"):
            base = snapshot_dir(st.combo_id, st.recipe_hash)
            rj = _files.read_project_json(self._app.project_root, f"{base}/recipe.json")
            if not rj or (rj.get("rig") or {}).get("rig_id") != rig_id:
                continue
            rep = _files.read_project_json(self._app.project_root, f"{base}/rig_fixed.json") or {}
            rows = [tuple(d) for d in rep.get("dropped", [])]  # type: ignore[misc]
            source = (f"{st.combo_id} 확정 때 남긴 파트 "
                      f"{len(rep.get('kept_parts', []))}개 · 뺀 항목 {len(rows)}건. 원본 의도와 다를 수 있으니 검토하세요.")
            break
        t = self.drop_table
        t.setRowCount(len(rows))
        for r, (kind, eid, why) in enumerate(rows):
            for c, v in enumerate((kind, eid, why)):
                t.setItem(r, c, QTableWidgetItem(str(v)))
        self.drop_label.setText(source or "확정 모델이 없어 보고가 없습니다(확정 때 rig_fixed.k를 쓰며 보고를 남깁니다).")
        self.rig_sub.setTabText(2, f"{DROP_TAB} ({len(rows)})")

    def show_rig(self, rec: Any) -> None:
        """시험기만 3D: 역할별 색(고정 회색·대체 주황·제외 빨강). 메쉬가 없으면 외곽 상자(bbox)."""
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
        kind = "경계면" if len(scene.quads) else "외곽 크기(bbox, 메쉬 없음)"
        self.view_title.setText(f"시험기 {rec.model.rig_id} · 파트 역할")
        self.view_tabs.setCurrentWidget(self.viewer)
        if self._issues:                       # 3D가 시험기 보기로 바뀌면 실패 위치 강조는 맞지 않는다
            self._set_issues([])
        self.viewer.set_faces(nodes, quads, colors, legend, label=f"{kind} {len(quads):,}",
                              home=cm.default_view(rec.config.interface.impact_axis),
                              impact_dir=cm.impact_direction(rec.config.interface.impact_axis))

    # ================================================================ 시험 레시피 초안

    # ================================================================ 방법 만들기·고르기·복사·삭제
    def select_method(self, method_id: str | None) -> bool:
        """방법 전환(지금 폼은 먼저 저장, 실패면 그대로 둔다)."""
        if not method_id or method_id == self._method_id:
            self._fill_methods()
            return False
        if not self.flush("시험 레시피 전환"):
            self._fill_methods()
            return False
        self._method_id = method_id
        self._read()
        self._show()
        return True

    def suggest_method_id(self, load_type: str | None = None, side: str | None = None) -> str:
        """새 방법 ID 기본값: 하중 조건·방향(예: comp_rear, 생략 = 위치 조건 탭 칸), 있으면 `_2` …(`_new_id`)."""
        load_type = load_type or self.load_combo.currentData()
        load = "comp" if load_type == "compression" else "bend"
        return f"{load}_{side or self.side_combo.currentData() or 'front'}"

    def _new_id(self, base: str | None) -> str | None:
        """[새 ID] 칸(비우면 base, 있으면 base_2 …, base None = 서비스 기본). 형식·중복 오류면 메시지 후 ""."""
        mid = self.new_id_edit.text().strip()
        taken = set(self._methods)
        if not mid:
            if base is None:
                return None
            mid, n = base, 1
            while mid in taken:
                n += 1
                mid = f"{base}_{n}"
        try:
            check_method_id(mid)
        except MatfitError as e:
            self._say(describe_error(e), "danger")
            return ""
        if mid in taken:
            self._say(f"이미 있는 시험 레시피 ID입니다: {mid}", "danger")
            return ""
        return mid

    def _default_applies(self, method_id: str) -> tuple[str, ...]:
        """새 방법의 적용 PKG = 조합 ID 규칙을 통과하는 프로젝트 PKG 전부(적층·가져온 모델)."""
        out = []
        for p in self._packages:
            try:
                combo_id(method_id, p.package_id)
            except MatfitError:
                continue
            out.append(p.package_id)
        return tuple(out)

    def new_method(self) -> str | None:
        """[새로 만들기]: 시험기 탭의 시험기, 위치 조건 탭의 하중 조건·방향, 프로젝트 PKG 전부(`new_method` → 저장)."""
        if self.svc is None or self.links is None:
            return None
        self._flush_interface()
        rec = self.current_rig()
        if rec is None:
            self._say("먼저 시험기를 가져오거나 고르세요.", "warning")
            return None
        # 하중 조건·방향 칸은 새 방법의 선택이다: 지금 방법에는 저장 값으로 되돌려 저장한다(다른 칸 편집은 저장)
        load, side = self.load_combo.currentData(), self.side_combo.currentData()
        if self.method() is not None and self._saved_values is not None:
            self.set_load(self._saved_values["load_type"], self._saved_values["side"])
        ok = self.flush("새 시험 레시피")
        mid = self._new_id(self.suggest_method_id(load, side)) if ok else None
        if not mid:
            self.set_load(load, side)
            return None
        try:
            m = self.svc.new_method(mid, rec.model.rig_id, load, side, applies_to=self._default_applies(mid))
            self.links.save_method(KIND, m)
        except Exception as e:  # noqa: BLE001
            self.set_load(load, side)
            self._say(describe_error(e), "danger")
            return None
        self.new_id_edit.clear()
        self._method_id = mid
        self._read()
        self._show()
        how = ("시험기 지그·PCB를 그대로 씁니다" if self._rig_pcb_hint
               else f"{rec.model.rig_id}의 새로 생성한 파트 치수로 채웠습니다")
        self.say_done(f"새 시험 레시피 {mid}: {how}. 대상 PKG {', '.join(m.applies_to) or '없음'} — [미리보기] 뒤 "
                      "[시험 레시피 확정].", "success")
        return mid

    def copy_method(self) -> str | None:
        """[복사]: 지금 방법(폼 먼저 저장)을 새 ID로(`copy_method`, 비우면 `<m>_tN`)."""
        m = self.method()
        if m is None or self.svc is None or not self.flush("복사"):
            return None
        new_id = self._new_id(None)
        if new_id == "":
            return None
        try:
            c = self.svc.copy_method(m.method_id, new_id)
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return None
        self.new_id_edit.clear()
        self._method_id = c.method_id
        self._read()
        self._show()
        self.say_done(f"{m.method_id} 복사 → {c.method_id} — 대상 PKG {', '.join(c.applies_to) or '없음'}.", "success")
        return str(c.method_id)

    def delete_method(self) -> bool:
        """[삭제]: 확인창(예/아니요, 기본 아니요) → `delete_method`(쓰는 케이스·실행이 있으면 거절, 사유 그대로)."""
        mid = self._method_id
        if not mid or self.svc is None or self.busy:
            return False
        if not self.confirm_delete(f"시험 레시피(조건) '{mid}'을(를) 삭제할까요? PKG별 확정 모델은 남고, 되돌릴 수 없습니다."):
            return False
        try:
            self.svc.delete_method(mid)
        except Exception as e:  # noqa: BLE001 - 연결된 케이스가 있으면 서비스가 거절한다(사유에 케이스 목록)
            why = e.message if isinstance(e, MatfitError) else describe_error(e)
            self._say(f"삭제하지 않았습니다: {why}", "danger")
            return False
        self._method_id = None
        self._saved_values = self._form_base = None
        self._read()
        self._show()
        if self.method() is None:
            self.viewer.canvas.clear()
        self._say(f"삭제: 시험 레시피 {mid}", "neutral")
        return True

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
            if "contacts.friction" in values:
                self.friction.set_values(values["contacts.friction"], values.get("contacts.friction_dynamic"),
                                         values.get("contacts.friction_decay", 0.0))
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
        v.update(zip(cm.FRICTION_KEYS, self.friction.values()))    # 마찰(손대지 않은 칸은 원래 값, μd = μs → 비움)
        return v

    def set_value(self, key: str, value: float) -> None:
        """칸 값 변경(시험·캡처용 공개 진입점)."""
        self.spins[key].setValue(value)

    def set_load(self, load_type: str, side: str | None = None) -> None:
        self.load_combo.setCurrentIndex(self.load_combo.findData(load_type))
        if side is not None:
            self.side_combo.setCurrentIndex(self.side_combo.findData(side))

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
        if self.method() is None:
            self._say("먼저 시험 레시피를 고르거나 만드세요.", "warning")
            return False
        if self._rig_pcb_hint:
            self._say("시험기 지그·PCB를 그대로 쓰는 레시피는 지그·PCB를 옮길 수 없어 타점을 바꿀 수 없습니다. "
                      "PCB를 '새로 생성'으로 바꿔 지그·PCB를 새로 만드세요.", "warning")
            return False
        self.set_values(cm.move_impact_point(self.values(), a, b))
        ta, tb = cm.tip_absolute(self.values())
        self._say(f"타점 ({a:g}, {b:g}) mm 적용 — 팁 축은 시험기 기준 ({ta:g}, {tb:g})에 고정, "
                  "지그·PCB·패키지를 옮겼습니다([미리보기]·[시험 레시피 확정] 때 저장).", "success")
        return True

    def add_impact_condition(self, a: float, b: float, method_id: str | None = None) -> str | None:
        """[조건 추가]: 지금 방법(폼 먼저 저장)을 `copy_method`(새 ID 칸, 비우면 `<m>_tN`)로 복사하고 타점을 적용·저장한다."""
        m = self.method()
        if m is None or self.svc is None or self.links is None:
            self._say("먼저 시험 레시피를 고르거나 만드세요.", "warning")
            return None
        if self._rig_pcb_hint:
            self.apply_impact_point(a, b)          # 안내 메시지만(시험기 지그·PCB는 옮길 수 없다)
            return None
        if not self.flush("조건 추가"):
            return None
        new_id = method_id or self._new_id(None)
        if new_id == "":
            return None
        try:
            c = self.svc.copy_method(m.method_id, new_id)
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return None
        rid = str(c.method_id)
        self.new_id_edit.clear()
        self._method_id = rid
        try:
            moved = cm.apply_values(c, cm.move_impact_point(cm.to_values(c), a, b))
            self.links.save_method(KIND, moved)
        except Exception as e:  # noqa: BLE001 - 복사본은 남는다(타점만 못 옮김)
            self._read()
            self._show()
            self._say(f"조건 추가: {rid}(복사만 함) — 타점을 저장하지 못했습니다: {describe_error(e)}", "danger")
            return rid
        self._read()
        self._show()
        self.say_done(f"조건 추가: {rid} — 타점 ({a:g}, {b:g}) mm. [미리보기] 뒤 [시험 레시피 확정], 케이스별 하중 탭 "
                      "[하중 추가]로 이 조건의 케이스를 만드세요.", "success")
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
                                 "side": self.side_combo.currentData(),
                                 "point.a": self.point_a.value(), "point.b": self.point_b.value()})
        load = self.load_combo.currentData()
        self.pocket_check.setEnabled(load == "compression" and self.side_combo.currentData() == "rear")
        problems = cm.check_values(self.values())
        if problems:
            self._say("입력 확인: " + " / ".join(m for _k, m in problems[:3]), "warning")
        if hasattr(self, "applies"):
            self._fill_applies()            # 미리보기 '변경됨'
            self.refresh_steps()

    # ================================================================ 단계 표시줄·배지·안내 띠
    def _pkg_dirty(self) -> bool:
        st = pkg_step_or_todo(self._ctx)
        return bool(st) and st[0] == REDO

    def refresh_steps(self) -> None:
        """단계 표시줄 ① 시험 조건 ② 적용 PKG 검사 ③ 조합 확정, 배지, 안내 띠(재확정 사유·시험기 설정 변경), 버튼."""
        m = self.method()
        mine = self._mine()
        applies = tuple(m.applies_to) if m is not None else ()
        cur = self.current_method()
        pkgs = {p.package_id: p for p in self._packages}
        keys = {p: km.change_key(cur, pkgs.get(p)) for p in applies} if cur is not None else {}
        previews = {p: e.summary for (mid, p), e in self._previews.items() if mid == self._method_id}
        dirty = self.unsaved
        loose = {p: v for p, v in self.pending_links(mine).items() if p in applies}
        steps = km.combo_steps(method_id=self._method_id, dirty=dirty, issues=self._issues_by,
                               pkg_dirty=self._pkg_dirty(), applies=applies, previews=previews, keys=keys,
                               statuses=mine, unlinked=loose)
        for i, s in enumerate(steps):
            self.steps.set(i, s.state, s.text, s.detail)
        badge, detail = km.combo_badge(method_id=self._method_id, dirty=dirty, applies=applies, statuses=mine)
        self.state_badge.show_state(badge, detail)
        rig_note = [f"⚠ {i.message}" for i in self._issues_by if i.severity == "warning" and str(i.path) == "rig"]
        self.show_notice([km.redo_notice([mine[p] for p in applies if p in mine]),
                          km.unlinked_notice({mine[p].combo_id: v for p, v in loose.items()}), *rig_note])
        todo = [p for p in applies if getattr(mine.get(p), "state", "") != "확정"]
        busy = self.busy
        self.generate_btn.setEnabled(m is not None and bool(applies) and not busy)
        self.confirm_btn.setEnabled(m is not None and bool(todo or loose) and not busy)
        self.confirm_btn.setToolTip(CONFIRM_TIP + (f" {km.relink_hint(sum(map(len, loose.values())))}합니다."
                                                   if loose and not todo else ""))
        self.point_new_btn.setEnabled(m is not None and not busy)
        self.sync_primary()
        self.sync_library_bar()

    # ---- 라이브러리(`RecipeLibraryActions`)
    def library_dirty(self) -> bool:
        return self.form_dirty or self.interface_pending    # 하중 편집은 시험 레시피 값이 아니다

    def flush_library(self, why: str) -> bool:
        return self._flush_interface() and self.flush(why)

    def library_rigs(self) -> tuple[list[tuple[str, str]], str]:
        cb = self.rig_combo
        return [(cb.itemData(i), cb.itemText(i)) for i in range(cb.count())], str(cb.currentData() or "")

    def show_library_method(self, method_id: str) -> None:
        self._method_id = method_id
        self.reload()                                   # 시험기가 늘었거나 설정이 바뀌었을 수 있어 시험기 목록부터

    def task_finished(self) -> None:
        """배경 작업이 켜 둔 버튼을 지금 상태로 다시 맞춘다(확정할 것이 없으면 끔)."""
        on = self.method() is not None
        for w in (self.copy_btn, self.delete_btn):
            w.setEnabled(on)
        self.matrix.sync_buttons()
        self.refresh_steps()

    def _step_clicked(self, step: int) -> None:
        if step == 0:
            self.show_tab("conditions")
        elif step == 1:
            if self._pkg_dirty():
                self.pkg_tab_requested.emit()
            else:
                self.show_tab("applies")
        else:
            self.show_tab("matrix")

    # ================================================================ 미리보기
    def _prepare(self, what: str) -> bool:
        """[미리보기]·[시험 레시피 확정] 전: PKG 탭 저장 → 인터페이스·폼·하중 저장 → 다시 읽기."""
        if self._ctx is not None:
            try:
                self._ctx.apply_package()
            except Exception as e:  # noqa: BLE001
                self._say(f"{what}: PKG를 저장하지 못했습니다 — {describe_error(e)}", "danger")
                return False
        self._flush_interface()
        if not self.flush(what):
            return False
        note = self.clash_text
        if self._ctx is not None and self._ctx.reload_project is not None:
            self._ctx.reload_project()
        else:
            self.reload_project()
        self.clash_text = note
        return self.method() is not None

    def generate(self) -> bool:
        """[미리보기]: 적용 PKG마다 `generate_combo` + 실패 진단(배경 작업). 결과는 적용 PKG 표·오른쪽."""
        if self.svc is None or self.busy or not self._prepare("미리보기"):
            return False
        m = self.method()
        if not m.applies_to:
            self.say_done("대상 PKG가 없습니다 — 대상 PKG 탭에서 켜세요.", "danger")
            return False
        svc = self.svc
        mid = m.method_id
        cur = self.current_method()
        pkgs = {p.package_id: p for p in self._packages}
        targets = [p for p in m.applies_to if p in pkgs]
        keys = {p: km.change_key(cur, pkgs[p]) for p in targets}

        def work() -> list[ComboPreview]:
            out: list[ComboPreview] = []
            for p in targets:
                try:
                    pv = svc.generate_combo(mid, p)
                except MatfitError as e:
                    why = e.issues[0].message if e.issues else e.message
                    res = km.ConditionPreview(mid, (), why)
                    out.append(ComboPreview(p, km.PackagePreview(p, (res,), keys[p])))
                    continue
                me = pv.draft.chit.mesh
                issues = () if pv.ok else tuple(diagnose(pv.checks, pv.assembly, pv.mesh, pv.rig_parts, pv.rig_scene,
                                                         pv.draft.chit.load_type, float(me.gap_tolerance_mm),
                                                         float(me.min_scaled_jacobian), float(me.max_aspect_ratio)))
                lines = tuple(km.CheckLine(c.name, bool(c.passed), c.value, cm.plain_mesh_text(c.limit),
                                            cm.plain_mesh_text(c.detail))
                              for c in pv.checks)
                res = km.ConditionPreview(mid, lines, "" if pv.ok or lines else "검사 실패")
                out.append(ComboPreview(p, km.PackagePreview(p, (res,), keys[p]), pv, cm.mesh_arrays(pv.mesh),
                                        cm.scene_arrays(pv.rig_scene), issues))
            return out

        def done(out: list[ComboPreview]) -> None:
            for e in out:
                self._previews[(mid, e.package_id)] = e
            ok = sum(1 for e in out if e.summary.passed)
            bad = [e for e in out if not e.summary.passed]
            if bad:
                self.say_done(f"미리보기 완료 · 통과 {ok}/{len(out)} · 실패 "
                              + "; ".join(f"{e.package_id} {self._fail_text(e)}" for e in bad), "danger")
            else:
                self.say_done(f"미리보기 완료 · 통과 {ok}/{len(out)} — [시험 레시피 확정] 가능", "success")
            self._fill_applies()
            first = bad[0].package_id if bad else (self._shown_pkg if self._shown_pkg in targets else targets[0])
            self.applies.select_package(first)
            self.show_package(first)
            self.refresh_steps()

        self.show_warnings([])                # 새 미리보기 때 지난 경고를 지운다
        return self.run_task("미리보기(형상·메쉬·검사)", work, done,
                             buttons=(self.new_btn, self.copy_btn, self.delete_btn, self.point_new_btn,
                                      self.import_btn, self.standin_btn))

    @staticmethod
    def _fail_text(e: ComboPreview) -> str:
        """실패 PKG 한 줄: 실패 검사 이름(한국어) 또는 입력 오류 사유."""
        cond = e.summary.conditions[0] if e.summary.conditions else None
        if cond is None:
            return ""
        bad = [cm.CHECK_LABELS.get(c.name, c.name) for c in cond.checks if not c.passed]
        return f"검사 실패 {len(bad)}건({', '.join(bad)})" if bad else cond.error

    # ---- 오른쪽: 고른 조합의 모델
    def show_package(self, package_id: str | None) -> None:
        """오른쪽 3D·메쉬 검사·실패 위치를 (지금 방법, PKG) 조합의 이번 세션 미리보기로."""
        self._shown_pkg = package_id
        self._set_deck()
        e = self._previews.get((self._method_id or "", package_id or "")) if package_id else None
        warn = [i.message for i in self._issues_by
                if i.severity == "warning" and str(i.path).startswith(f"applies_to.{package_id}.")]
        rid = f"{self._method_id}--{package_id}" if self._method_id and package_id else ""
        if e is None or e.preview is None:
            self._set_issues([])
            self.show_warnings(warn)
            if e is not None:
                why = e.summary.conditions[0].error if e.summary.conditions else ""
                self.show_checks("모델을 만들지 못했습니다(3D 없음)", [CheckRow("__error__", "입력 검사", False, "-", "", why)])
            else:
                self.show_checks(None, ())
            if e is not None or self.tabs.currentIndex() != self.tab_index("rig"):   # 미리보기 전 시험기 탭은 시험기 3D
                self.viewer.canvas.clear()
                self.viewer.info.setText(e.summary.conditions[0].error if e is not None and e.summary.conditions
                                         else "")
                self.view_title.setText(f"{rid} · {'미리보기 실패' if e is not None else '미리보기 없음'}" if rid else "")
            return
        self._show_preview(e.preview, e.arrays, e.scene)
        self._set_issues(list(e.issues))
        self.show_warnings(warn + [i.message for i in getattr(e.preview, "warnings", ())])

    # ================================================================ 확정
    def confirm(self) -> bool:
        """[시험 레시피 확정]: 이 방법 적용 PKG 중 확정이 아닌 조합에 `confirm_combos`(미리보기 없이 눌러도 된다)."""
        if self.svc is None or self.busy or not self._prepare("확정"):
            return False
        m = self.method()
        mine = self._mine()
        loose = self.pending_links(mine)
        todo = [p for p in m.applies_to if getattr(mine.get(p), "state", "") != "확정" or p in loose]
        if not todo:
            self.say_done("이 시험 레시피의 대상 PKG는 모두 확정됐습니다.", "success")
            return False
        return self.confirm_cells([(m.method_id, p) for p in todo], prepared=True)

    def confirm_cells(self, cells: Sequence[tuple[str, str]], prepared: bool = False) -> bool:
        """조합 현황 [선택 조합 확정]·[모두 확정]·[시험 레시피 확정]: 방법별로 `confirm_combos`(배경 작업). 이미 확정인
        칸(연결 안 된 케이스가 남음)은 스냅샷 없이 연결만(`relink_combos`, UI 스레드)."""
        if self.busy or not cells or self.links is None:
            return False
        if not prepared and not self._prepare("확정"):
            return False
        cells, relink = km.split_confirm(cells, self._statuses)
        groups: dict[str, list[str]] = {}
        for mid, p in cells:
            groups.setdefault(mid, []).append(p)
        links = self.links

        def work() -> list[Any]:            # 배경: 스냅샷(rig_fixed.k·model.k)만, project.json은 쓰지 않는다
            return [r for mid, ps in groups.items() for r in links.confirm_snapshots(KIND, mid, ps)]

        def done(results: list[Any]) -> None:
            # UI 스레드: 자동 연결(project.json) + 이미 확정인 칸의 연결
            results = [*links.link_combos(KIND, results), *(links.relink_combos(KIND, relink) if relink else ())]
            self.linked_pass(results)
            lines, ok = km.confirm_lines(results, relinked=relink)
            for r in results:
                if r.error is None:
                    self.recipe_confirmed.emit(r.combo_id, getattr(r.snapshot, "recipe_hash", ""))
            self._read()
            self._show(form=False)
            rig = self.rig_combo.currentData()
            if rig:
                self._fill_drops(rig)
            self.say_done("\n".join(lines), "success" if ok == len(results) else ("warning" if ok else "danger"))

        if not groups:                      # 연결만: 스냅샷을 쓰지 않아 배경 작업 없이
            done([])
            return True
        return self.run_task("확정(rig_fixed.k·model.k 쓰기)", work, done,
                             buttons=(self.new_btn, self.copy_btn, self.delete_btn, self.point_new_btn,
                                      self.import_btn, self.standin_btn, self.matrix.confirm_sel_btn,
                                      self.matrix.confirm_all_btn))

    def open_cell(self, method_id: str, package_id: str) -> None:
        """조합 현황 Enter·더블클릭: 그 방법을 고르고 적용 PKG 탭의 그 행으로."""
        if method_id != self._method_id:
            self.select_method(method_id)
        if method_id != self._method_id:
            return
        self.show_tab("applies")
        self.applies.select_package(package_id)
        self.show_package(package_id)
        self.applies.table.setFocus(Qt.OtherFocusReason)

    def _tab_changed(self, i: int) -> None:
        if i == self.tab_index("rig"):
            rec = self.current_rig()
            if rec is not None:
                self.show_rig(rec)
        elif self.view_title.text().startswith("시험기"):
            self.show_package(self._shown_pkg)

    # ------------------------------------------------------------ 3D·메쉬 검사·검사 실패 위치
    def _show_preview(self, pv: Any, arrays: Any, scene: Any) -> None:
        nodes, els, epids, parts = arrays
        sn, sq, _sp = scene
        kind = "경계면" if len(pv.rig_scene.quads) else "외곽 크기(bbox)"
        axis = pv.assembly.axis
        self.view_title.setText(f"{pv.draft.recipe_id} · {cm.LOAD_LABELS[pv.draft.chit.load_type]} · "
                                f"{cm.SIDE_LABELS.get(pv.draft.chit.side, pv.draft.chit.side)} · 충격 축 {axis}")
        self.viewer.set_chit(nodes, els, epids, parts, (sn, sq, _sp) if len(sq) else None,
                             label=f"새로 만든 요소 {len(els):,} · 고정 시험기 {kind} {len(sq):,}",
                             home=cm.default_view(axis), impact_dir=cm.impact_direction(axis),
                             back=cm.rear_view(axis))
        self.view_tabs.setCurrentWidget(self.viewer)
        self._set_checks(pv.mesh)

    def _set_checks(self, mesh: Any) -> None:
        """메쉬 검사(공통 표 항목/결과/값/기준/상세, 실패 행 강조). 실패 위치 목록은 비운다."""
        self._set_issues([])
        if mesh is None:
            self.show_warnings([])
            self.show_checks(None, ())
            return
        self.show_checks(cm.check_summary(mesh.quality),
                         [CheckRow(c.name, cm.CHECK_LABELS.get(c.name, c.name), bool(c.passed), fmt_value(c.value),
                                   cm.plain_mesh_text(c.limit), cm.plain_mesh_text(c.detail)) for c in mesh.checks])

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
        self.issue_drop_btn.setText(f"시험기 파일에 남은 시편 파트 {n_drop}개 빼기")
        self.show_issue_widgets(on)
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
        self._status_changed()
        self._say(f"시험기 파트 {', '.join(map(str, pids))}를 '빼기'로 바꿨습니다. [미리보기]를 다시 누르세요 "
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
        self.show_tab("jig")
        sp = self.spins[key]
        sp.setFocus(Qt.OtherFocusReason)
        sp.selectAll()
        self.diagram.set_focus_key(key)
        return True

    def diagram_key(self, widget: QWidget) -> str | None:
        """입력 칸 → 변수 도식 키: 지그·치수 칸(`spins`), 위치 조건의 하중 조건·방향·타점 a·b."""
        for k, sp in self.spins.items():
            if widget is sp:
                return k
        return self._diagram_widgets.get(id(widget))


__all__ = ["ChitPanel"]

