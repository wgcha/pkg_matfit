"""4. 해석 계획 탭: 하위 탭 [최적화 | 가상검증](4·5·6번 연동, `ui/modes.py`).

- 최적화: 레시피의 Stage 편집기(직렬/병렬·피팅 키·평가 횟수·게이트·Lock 확정), Wave 미리보기, [선택 Stage만 실행]
  (고른 Stage 행을 그 행의 케이스·피팅 키·평가 횟수로 따로 실행, `recipes/_fit_<stage>.yaml`). 테이프 고속 단계가 있으면
  속도 고르기 칸(한 속도 카드 / 속도 항까지, `application/speed_plan`)이 단계 표를 바꾼다. 굽힘 단계가 있으면 표 아래 '맞출 목표' 줄이
  그 단계의 목적함수와 합격 기준을 함께 고르고 까닭을 한 줄로 보인다(단계 38, `domain/fit_goals`·`application/goal_advisor`).
- 가상검증: 설계안(PKG + 재료카드) × 케이스를 최적화 없이 바로 해석(`VerifyPlanPanel`).

레시피를 고르면 바로 불러와 검증한다. [저장] = 저장 + 자동 검증(결과는 버튼 옆 배지·검사 카드),
[이 계획으로 실행] = 저장 → 검증(오류면 멈춤) → `RunService.submit` → `plan_submitted`(메인 창이 5번 탭으로).
세 실행 버튼([이 계획으로 실행]·[선택 Stage만 실행]·[가상검증 실행])은 모두 `plan_submitted`를 낸다.
편집 값은 `ui/stage_model.py`(순수 모델)에 두고, 저장은 `ProjectService.save_recipe`, 최종 판정은
`RunService.validate_recipe`가 한다. Wave 번호는 컴파일러와 같은 `stage_waves`로 계산한다.
"""
from __future__ import annotations

import re
from dataclasses import replace
from functools import partial
from typing import Any, Callable, Mapping

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QSpinBox, QSplitter, QTableWidgetItem, QWidget)

from ap_pkg_matfit.application.dupont_fit import clear_curves, dupont_fit_for, speed_note
from ap_pkg_matfit.application.fit_advisor import advisor_for
from ap_pkg_matfit.application.plan_builder import (fit_cases, goals_of, new_plan_path, plan_head, plan_id, plan_target,
                                                     stage_defaults)
from ap_pkg_matfit.application.plan_draft import PlanDraft, draft_plan, next_stage
from ap_pkg_matfit.application.recipe_combos import specimen_package
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.application.speed_plan import (
    SpeedChoice, choice_note, choose_speed, current_choice, saved_stages, speed_choices, stage_role,
)
from ap_pkg_matfit.application.tape_fit import tape_fit_for
from ap_pkg_matfit.domain.errors import Issue
from ap_pkg_matfit.domain.geometry import (COMPRESSION_TESTS, FRAME_TESTS, IMPORTED_TESTS, MIXED_SPECIMEN_MSG, TAPE_TESTS,
                                            is_compression, is_imported, is_specimen, is_tape, mixed_plan_text,
                                            package_test_issue)
from ap_pkg_matfit.domain.goal_advice import GoalAdvice
from ap_pkg_matfit.domain.labels import GATE_POLICY_KO, LOCK_MODE_KO
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import _files, theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.fit_keys import recommended_keys, seen_options, suggest_keys
from ap_pkg_matfit.ui.pages._recipe_picker import RecipePicker
from ap_pkg_matfit.ui.pages.recipe_steps import case_status, stale_cases
from ap_pkg_matfit.ui.pages.stage_pick import StagePickDialog
from ap_pkg_matfit.ui.pages.verify_plan import VerifyPlanPanel
from ap_pkg_matfit.ui.run_data import Node, test_label
from ap_pkg_matfit.ui.stage_model import (suggested_evaluations, ADAPTIVE_OPTIMIZER, DEFAULT_OPTIMIZER, GATE_POLICIES, LOCK_MODES,
                                          StageModel, StageRow)
from ap_pkg_matfit.ui.modes import ModeTabs
from ap_pkg_matfit.ui.view_models import (RecipeDraft, build_stage_recipe, describe_error, dump_recipe, load_recipe_dict,
                                          to_project_relative)
from ap_pkg_matfit.ui.widgets import FlowChart

COLUMNS = ("ID", "시험", "케이스", "피팅 변수", "시도 횟수", "기준 미달 시", "실행 순서", "넘길 값 이름", "앞 단계 확정값 받기",
           "결과 확정")
C_ID, C_TEST, C_CASES, C_KEYS, C_EVALS, C_GATE, C_EXEC, C_LOCK, C_FROM, C_CONFIRM = range(len(COLUMNS))
EXEC_LABELS = ("앞 단계 다음", "앞 단계와 동시에")
BAD_ROW_BG = QColor("#fdecea")          # Lock 참조 순서 오류 행 바탕
BAD_FG = "#c62828"
GATE_LABELS = dict(GATE_POLICY_KO)
RUN_TIP = "저장 → 검사(오류면 멈춤) → 실행 요청 후 '5. 실행·진행 상황 › 최적화'에서 진행을 보여 줍니다."
NO_PLAN_TIP = "불러온 계획이 없어 실행할 수 없습니다 — 왼쪽 '계획 파일 목록'에서 계획을 고르거나 [+ 단계 추가]로 새 계획을 만드세요."
RUN_STAGE_TIP = ("고른 단계 행을 그 행의 케이스·피팅 변수·시도 횟수로 따로 실행합니다. 값을 바꿔 돌리려면 표에서 고친 뒤 "
                 "누르세요.")
RUN_STAGE_LOCKED_TIP = ("앞 단계 확정값을 받는 단계는 따로 실행할 수 없습니다 — [이 계획으로 실행]으로 전체를 "
                        "돌리세요.")
# 테이프 케이스의 판 항복 응력 확인 안내(`tape_plan._beam_warnings`, 컴파일러가 앞에 케이스를 붙인다)
_YIELD_NOTE = re.compile(r"케이스 (\S+): 판의 최대 응력이 약 (\d+) MPa로 계산됩니다 — .*")
RUN_BLOCKED = ("검사 오류가 있어 실행하지 않았습니다. 아래 '검사'의 문제를 고친 뒤 다시 누르세요.",
               "선택 단계에 검사 오류가 있어 실행하지 않았습니다")          # [이 계획으로 실행], [선택 단계만 실행]
SPLIT_HOW = "한 종류의 단계만 남기고, 나머지는 계획 파일 목록의 '새 계획'으로 만드세요."      # PKG 시험과 테이프 시험을 나누는 방법
# 속도 항까지에서 찾을 값이 재료 표에 비어 있다. [초기값 추정] 창은 저장된 계획의 방식으로 열린다
ESTIMATE_FIRST = "저장한 뒤 시편 설계 탭의 [초기값 추정]으로 시작값을 넣으세요"
SPEED_TIP = ("속도가 다른 곡선을 어떻게 쓸지 고르면 단계 표가 그 방식으로 바뀝니다(저장 전). 한 속도 카드는 그 속도의 단계 하나만 "
             "남기고 같은 값을 찾던 다른 단계는 계획에서 뺍니다 — 속도 항까지를 다시 고르면 바탕 단계가 돌아옵니다.")
GOAL_TIP = ("이 굽힘 단계에서 시험 곡선의 어디까지 맞출지 고릅니다. 고르면 그 단계의 목적함수와 합격 기준이 함께 바뀝니다(저장 전). "
            "피팅 변수를 바꾸면 기본 목표도 따라 바뀌고, 직접 고른 목표는 그대로 둡니다.")
OWN_GOAL_NOTE = "계획 파일에서 목적함수나 합격 기준을 직접 고친 단계입니다"
ADAPTIVE_TIP = "첫 해석 결과로 범위 중심 옮김 · 최적값이 범위 끝이면 그쪽으로 범위 이동 · 충분히 맞으면 일찍 끝냄"


def same_kind(pkg: Any, test: str) -> bool:
    """계획 대상(PKG·시편)과 단계 시험의 종류가 같은가: 테이프 시편 ↔ 테이프 시험, 압축 시편 ↔ 압축 시험, PKG ↔ 나머지. 가져온
    상세 모델은 압축 시험의 대상도 된다(`IMPORTED_TESTS`) — 그 재료로 피팅 변수를 검사한다."""
    return is_tape(pkg) == (test in TAPE_TESTS) and (is_compression(pkg) == (test in COMPRESSION_TESTS)
                                                     or is_imported(pkg) and test in IMPORTED_TESTS)


def kind_labels() -> dict[str, str]:
    """시험 ID → 표시 이름(설명서 `TestKind.label`). 등록이 바뀔 수 있어 부를 때마다 만든다."""
    return {k.test_id: k.label for k in TEST_KINDS.all()}


def mixed_text(tests: list[str]) -> str:
    """한 계획에 섞을 수 없는 시험(PKG·테이프, 압축·나머지)이 있으면 안내 글, 아니면 빈 글."""
    if mixed := mixed_plan_text(tests):
        return mixed
    return MIXED_SPECIMEN_MSG if len({t in COMPRESSION_TESTS for t in tests}) > 1 else ""


def spec_pkg_ids(cases: list[Any], packages: dict[str, str]) -> list[str]:
    """케이스들의 시편·PKG ID(케이스 순서, 겹침 없이)."""
    return list(dict.fromkeys(p for c in cases if (p := packages.get(c.specimen_id))))


class StagePage(QWidget):
    plan_submitted = Signal(str)       # 세 실행 버튼 중 하나로 요청 → 메인 창이 5번 탭(같은 모드)에서 보여 준다
    loads_changed = Signal()           # 저장하면서 케이스의 자동 하중을 다시 계산해 썼다 → 2번 하중 표가 다시 읽는다

    def __init__(self, app: AppLike, parent: QWidget | None = None, adaptive_default: bool = True) -> None:
        super().__init__(parent)
        self._app = app
        self.model = StageModel()
        self._loading = False
        self._dirty = False                 # 저장 안 된 편집
        self._saved_rel = ""                # 마지막으로 저장한 레시피 경로
        self._new_plan = False              # 이 화면에서 새로 만드는 계획(첫 저장 전): 저장 경로·ID·대상을 화면이 정한다
        self._speed_removed: tuple[StageRow, ...] = ()      # 속도 고르기가 계획에서 뺀 단계(다른 계획을 열거나 새로 시작할 때까지 되돌린다)
        self._speed_message = ""            # 속도를 고를 때의 안내 글(저장하면 지운다)
        self._speed_gone = ("", "")         # (시험, 속도 고르기가 계획에서 뺀 단계의 글): 고르기 칸 말풍선(`_speed_warn`)
        self._auto_open = True              # 처음 보일 때 한 번: 계획 파일이 하나뿐이면 불러온다(`_open_only_plan`)

        self.picker = RecipePicker(app.project_root, can_new=True)
        self.picker.setToolTip("계획 파일을 고르면 바로 불러옵니다. '새 계획'을 고르면 케이스가 있는 시험으로 새 계획을 만듭니다.")
        self.save_path = QLineEdit()
        self.save_path.setPlaceholderText("저장 경로(비우면 불러온 계획 파일에 덮어쓰기)")
        self.save_btn = QPushButton("저장")
        self.save_btn.setToolTip("계획 파일을 저장하고 바로 검사합니다(결과는 옆과 '검사' 카드에 표시).")
        self.run_btn = QPushButton("이 계획으로 실행")
        self.run_btn.setToolTip(NO_PLAN_TIP)
        self.run_btn.setEnabled(False)                          # 불러온 계획(단계)이 있을 때만(`update_run_stage`)
        theme.set_role("primary", self.run_btn)
        self.profile_combo = QComboBox()
        self.profile_combo.setToolTip("이 계획을 실행할 솔버 실행 설정. 1. 환경에서 고른 설정이 기본입니다(계획 파일의 execution_profile).")
        self.profile_combo.setMinimumWidth(170)
        self.lsdyna_check = QCheckBox("LS-DYNA 검증 포함")
        self.lsdyna_check.setChecked(True)
        self.lsdyna_check.setToolTip("GPU 솔버로 최적화하면 확정 재료카드를 LS-DYNA로 다시 풀어 GPU 결과와의 차이를 "
                                     "알려 줍니다(재최적화는 하지 않음). GPU 솔버 실행 설정일 때만 보입니다.")
        self.lsdyna_check.setVisible(False)
        self.verdict = QLabel("계획 파일 없음")
        theme.set_badge(self.verdict, "neutral")
        self.add_btn = QPushButton("+ 단계 추가")
        self.remove_btn = QPushButton("삭제")
        self.up_btn = QPushButton("위로")
        self.down_btn = QPushButton("아래로")
        self.pick_btn = QPushButton("케이스·피팅 변수 고르기")
        self.pick_btn.setToolTip("선택한 단계의 케이스(3. 시험 케이스·데이터 탭)와 피팅 변수(PKG 재료 × 재료 모델 파라미터)를 체크로 고릅니다. "
                                 "표의 케이스·피팅 변수 칸을 두 번 눌러도 열립니다.")
        self.adaptive_check = QCheckBox("적응형 탐색")           # 긴 설명은 툴팁(1280 폭 가로 스크롤 방지)
        self.adaptive_check.setToolTip(ADAPTIVE_TIP)
        self.adaptive_check.setChecked(adaptive_default)
        self.run_stage_btn = QPushButton("선택 단계만 실행")
        self.run_stage_btn.setToolTip(RUN_STAGE_TIP)
        self.run_stage_btn.setEnabled(False)
        self.speed_combo = QComboBox()
        self.speed_combo.setPlaceholderText("직접 고름")
        self.speed_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.speed_combo.setToolTip(SPEED_TIP)              # 고르기가 단계를 계획에서 빼면 그 안내를 앞에 붙인다(`_speed_warn`)
        self.speed_note = QLabel("")
        theme.muted(self.speed_note)
        self.speed_row = QWidget()                              # 속도 항을 단계에서 켜고 끄는 시험(`rate_by_stage`)이 있을 때만 보인다
        self.speed_row.setVisible(False)
        self.goal_combo = QComboBox()
        self.goal_combo.setPlaceholderText("직접 고름")
        self.goal_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.goal_combo.setToolTip(GOAL_TIP)
        self.goal_note = QLabel("")                             # 제안이 있으면 그 글(경고색), 없으면 목표 설명
        self.goal_note.setWordWrap(True)
        theme.muted(self.goal_note)
        self.goal_row = QWidget()                               # 목표를 고를 수 있는 시험(`TestKind.goals`, 굽힘)이 있을 때만 보인다
        self.goal_row.setVisible(False)
        self.table = theme.Table(COLUMNS, "계획 파일을 불러오면 단계가 표시됩니다.")
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                   | QAbstractItemView.AnyKeyPressed)
        self.table.verticalHeader().setDefaultSectionSize(42)
        self.wave_chart = FlowChart()
        self.wave_label = QLabel("")
        theme.muted(self.wave_label)
        self.issue_table = theme.Table(["행", "내용"], "편집 중 발견된 문제가 없습니다.")
        self.result_label = QLabel("계획 파일을 고르면 불러와 검사합니다.")
        self.result_label.setWordWrap(True)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        self.keys_warn = QLabel("")           # PKG에 없는 탐색 키(재료 키 이름이 바뀐 경우) 경고
        self.keys_warn.setWordWrap(True)
        theme.set_tone(self.keys_warn, "danger")
        self.keys_warn.setVisible(False)

        top, tl = theme.card("최적화 단계 표", "행마다 시험·케이스·피팅 변수·시도 횟수·기준 미달 시 동작을 정하고, 앞 단계와 같은 "
                                         "실행 차례에서 동시에 돌릴 단계는 실행 순서를 '앞 단계와 동시에'로 둡니다. 결과 확정이 '검토 후 확정'이면 "
                                         "결과를 검토·확정해야 다음 차례로 넘어갑니다.")
        self._table_hint = tl.itemAt(1).widget()
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.picker, 1)
        row.addWidget(self.save_path, 1)
        row.addWidget(self.save_btn)
        row.addWidget(self.verdict)
        row.addWidget(self.profile_combo)
        row.addWidget(self.lsdyna_check)
        row.addWidget(self.run_btn)
        tl.addLayout(row)
        tools = QHBoxLayout()
        tools.setSpacing(6)
        for b in (self.add_btn, self.remove_btn, self.up_btn, self.down_btn, self.pick_btn):
            tools.addWidget(b)
        tools.addSpacing(12)
        tools.addWidget(self.adaptive_check)
        tools.addStretch(1)
        tools.addWidget(self.run_stage_btn)
        tl.addLayout(tools)
        speed = QHBoxLayout(self.speed_row)
        speed.setContentsMargins(0, 0, 0, 0)
        speed.setSpacing(8)
        self.speed_label = QLabel("속도")
        speed.addWidget(self.speed_label)
        speed.addWidget(self.speed_combo)
        speed.addWidget(self.speed_note, 1)
        tl.addWidget(self.speed_row)
        tl.addWidget(self.table, 1)
        goal = QHBoxLayout(self.goal_row)
        goal.setContentsMargins(0, 0, 0, 0)
        goal.setSpacing(8)
        self.goal_label = QLabel("맞출 목표")
        goal.addWidget(self.goal_label)
        goal.addWidget(self.goal_combo)
        goal.addWidget(self.goal_note, 1)
        tl.addWidget(self.goal_row)
        tl.addWidget(self.keys_warn)
        tl.addWidget(self.message)
        wave, wl = theme.card("실행 순서 미리보기", "같은 열의 단계는 회차를 맞춰 동시에 실행합니다.",
                              spacing=6)
        wl.addWidget(self.wave_chart)
        wl.addWidget(self.wave_label)
        issues, il = theme.card("검사", spacing=6)
        il.addWidget(self.result_label)
        il.addWidget(self.issue_table, 1)
        bottom = QSplitter(Qt.Horizontal)
        bottom.setChildrenCollapsible(False)
        bottom.addWidget(wave)
        bottom.addWidget(issues)
        bottom.setSizes([620, 520])
        editor = QWidget()
        el = theme.page_layout(editor)
        el.setContentsMargins(0, 12, 0, 0)
        split = QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(top)
        split.addWidget(bottom)
        split.setSizes([430, 240])
        el.addWidget(split, 1)
        self._vsplit, self._bottom = split, bottom

        self.verify = VerifyPlanPanel(app)
        self.mode_tabs = ModeTabs(editor, self.verify)
        lay = theme.page_layout(self)
        lay.setContentsMargins(16, 8, 16, 16)
        lay.addWidget(self.mode_tabs, 1)

        self.picker.picked.connect(lambda _p: self.load_recipe())
        self.picker.new_requested.connect(self.new_plan)
        self.save_btn.clicked.connect(self.save_and_validate)
        self.run_btn.clicked.connect(self.run_plan)
        self.add_btn.clicked.connect(self.add_stage)
        self.remove_btn.clicked.connect(self.remove_stage)
        self.up_btn.clicked.connect(lambda: self.move_stage(-1))
        self.down_btn.clicked.connect(lambda: self.move_stage(1))
        self.adaptive_check.toggled.connect(self._adaptive_toggled)
        self.profile_combo.currentIndexChanged.connect(self._profile_picked)
        self.table.itemChanged.connect(self._item_changed)
        self.table.itemSelectionChanged.connect(self._row_selected)
        self.run_stage_btn.clicked.connect(self.run_selected_stage)
        self.speed_combo.activated.connect(self._speed_picked)
        self.goal_combo.activated.connect(self._goal_picked)
        self.verify.submitted.connect(self.plan_submitted)
        self.table.cellDoubleClicked.connect(self._cell_double_clicked)
        self.pick_btn.clicked.connect(lambda: self.open_picker(self._current()))
        self._refresh_preview()

    def showEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt 이름)
        super().showEvent(event)
        self._open_only_plan()
        self.mark_unknown_keys()
        self.refresh_speed()                # 3번 탭에서 데이터나 하중의 속도가 바뀌었을 수 있다
        self.refresh_goal()                 # 2·3번 탭에서 재료 값이나 데이터가 바뀌었을 수 있다

    def _open_only_plan(self) -> None:
        """처음 보일 때 아무 계획도 열지 않았고(새 계획도 아님) 계획 파일이 하나뿐이며 그 파일에 단계가 있으면 고른 것처럼 불러온다
        (템플릿 프로젝트가 '계획 파일 없음'으로 열리지 않게). 단계 없는 파일은 열지 않는다 — [+ 단계 추가]가 새 파일로 만든다."""
        if not self._auto_open:
            return
        self._auto_open = False
        if self.model.rows or self.model.recipe or self._new_plan or self.picker.path():
            return
        root = self._app.project_root
        plans = _files.list_recipes(root)
        if len(plans) != 1:
            return
        try:
            stages = load_recipe_dict(_files.read_recipe_text(root, plans[0])).get("stages")
        except Exception:  # noqa: BLE001 - 읽지 못하는 파일은 사용자가 골라 오류를 보게 둔다
            return
        if stages:
            self.picker.choose(plans[0])

    # ---- 케이스·피팅 키 고르기(직접 입력 대신 체크)
    def cases_for(self, test: str, lock_from: str = "") -> tuple[str, ...]:
        """새 Stage·시험 변경 때 자동으로 채울 케이스(`plan_builder.fit_cases`): 그 시험의 피팅 역할 케이스(3단계). 검증 역할
        케이스와 산포 대표 케이스(`<케이스>_pNN`)는 넣지 않는다(필요하면 [케이스·피팅 키 고르기]로 직접 고른다)."""
        try:
            m = self._app.project_service.load()
        except Exception:  # noqa: BLE001
            return ()
        return fit_cases(m, test, self._source_of(), lock_from=lock_from, clear=clear_curves(self._app.project_service))

    def _source_of(self):  # noqa: ANN202 - ScatterService.source_of | None
        return getattr(getattr(self._app, "scatter", None), "source_of", None)

    def _cell_double_clicked(self, row: int, col: int) -> None:
        if col in (C_CASES, C_KEYS):
            self.open_picker(row)

    def picker_dialog(self, row: int) -> StagePickDialog | None:
        """행의 케이스·피팅 키 체크 창(시험·데이터·레시피 상태 + PKG 재료 모델 파라미터)."""
        if not (0 <= row < len(self.model.rows)):
            return None
        self.sync_from_table()
        r = self.model.rows[row]
        ps = self._app.project_service
        try:
            m = ps.load()
        except Exception:  # noqa: BLE001
            m = None
        cases = [c for c in m.cases if c.test_id == r.test] if m is not None else []
        spec_pkg = {sp.specimen_id: sp.package_id for sp in m.specimens} if m is not None else {}
        stale = stale_cases(self._app)          # 4번 ⚠ 재확정 필요: 등록된 모든 시험 레시피 연결
        statuses = {c.case_id: case_status(self._app, c, stale) for c in cases}     # 조합 상태(단계 18 E3)
        role = stage_role(r)                  # 확정값을 받으면 dynamic, 충격 압축 함께 맞춤이면 joint(계약 stage29 §17)
        tape = r.test in TAPE_TESTS           # 테이프 단계에는 그 시험의 시편만, 다른 단계에는 PKG만
        comp = r.test in COMPRESSION_TESTS    # 압축 단계에는 그 시험에 쓸 수 있는 시편만(package_test_issue)
        target = self.recipe_package()
        plan_pkg = m.package(target) if m is not None and target else None
        other = plan_pkg is not None and is_tape(plan_pkg) and not tape     # 테이프 계획에 더한 PKG 단계
        if (tape or comp or other) and target not in spec_pkg_ids(cases, spec_pkg):    # 새 시편 단계: 계획 대상이 아직 PKG다
            target = next(iter(spec_pkg_ids([c for c in cases if c.case_id in r.cases] or cases, spec_pkg)), target)
        try:
            options = seen_options(r.test, ps.fit_key_options(role, target, r.test))
        except Exception:  # noqa: BLE001
            options = ()
        rated = r.test in FRAME_TESTS and bool(r.lock_from)     # 고속 값을 찾는 단계: 앞 단계의 확정값을 재료 값에 덮어 판정한다
        fit = self._tape_fit(r.test)
        judge = fit.judge if fit is not None else None
        if judge is not None and r.test in FRAME_TESTS:
            values = {**(m.baseline.as_dict() if m is not None else {}), **self._lock_values(r.lock_from)}
            judge = partial(judge, values=values, rated=rated)
        return StagePickDialog(r.stage_id, r.test, cases, stale, options, r.cases, r.material_keys, role, self,
                               source_of=self._source_of(), statuses=statuses,
                               case_packages={c.case_id: spec_pkg.get(c.specimen_id, "") for c in cases},
                               packages=[p.package_id for p in m.packages if
                                         (package_test_issue(p, r.test) is None if comp else
                                          is_tape(p) == tape and not is_compression(p) and
                                          (not tape or package_test_issue(p, r.test) is None))] if m is not None else (),
                               plan_package=self.recipe_package(), advise=self.advise_fn(row),
                               coupons=fit.coupon_kinds([c.case_id for c in cases]) if fit is not None else None,
                               judge=judge, speed_note=speed_note if rated else None, steady=self._steady())

    def _tape_fit(self, test: str):  # noqa: ANN202 - TapeFit | DupontFit | None
        """그 테이프 시험의 판정 서비스. 테이프 시험이 아니면 None."""
        if test in FRAME_TESTS:
            return dupont_fit_for(self._app, test)
        return tape_fit_for(self._app) if test in TAPE_TESTS else None

    def advise_fn(self, row: int):  # noqa: ANN201 - (케이스, 후보 키) → FitAdvice | None
        """[변수 추천] 함수(단계 22 K3): 행의 Stage ID·시험·평가 수로 `FitAdvisor.advise_plan`을 부른다. 평가 수가 변수 수
        권장값(자동)이면 예산 None(상한 = 정해지는 방향 수). 프로젝트 서비스·실행 판독기가 없으면 None."""
        advisor = advisor_for(self._app)
        if advisor is None or not (0 <= row < len(self.model.rows)):
            return None
        r = self.model.rows[row]
        spin = self.table.cellWidget(row, C_EVALS)
        n = int(spin.value()) if spin is not None else int(r.max_evaluations)
        budget = None if n == suggested_evaluations(len(r.material_keys)) else n

        def advise(case_ids: tuple[str, ...], keys: tuple[str, ...]):  # noqa: ANN202
            return advisor.advise_plan(r.stage_id, r.test, case_ids, keys, budget)
        return advise

    def open_picker(self, row: int) -> bool:
        dlg = self.picker_dialog(row)
        if dlg is None:
            self.message.setText("단계 행을 고르세요.")
            return False
        if dlg.exec() != StagePickDialog.Accepted:
            return False
        return self.apply_pick(row, dlg.checked_cases(), dlg.checked_keys())

    def apply_pick(self, row: int, cases: tuple[str, ...], keys: tuple[str, ...]) -> bool:
        """체크 결과를 행에 넣는다(평가 횟수 권장값 따라감은 sync_from_table이 한다)."""
        t = self.table
        self._loading = True
        try:
            t.item(row, C_CASES).setText(", ".join(cases))
            t.item(row, C_KEYS).setText(", ".join(keys))
        finally:
            self._loading = False
        self.sync_from_table()
        note = self.sync_package()
        self._refresh_preview()
        self._mark_dirty()
        self.mark_unknown_keys()
        if note:
            self._note(note if note.startswith("⚠") else note + " — 저장하면 반영됩니다.", note)
        return True

    def _note(self, text: str, note: str = "") -> None:
        """아래 안내 한 줄. 계획 대상 맞춤 글(`sync_package`)이 "⚠"로 시작하면(한 계획에 넣을 수 없는 케이스 — 검사가 오류로
        막는다) 빨강, 아니면 보통 글."""
        self.message.setText(text)
        theme.set_tone(self.message, "danger" if (note or text).startswith("⚠") else "")

    def recipe_package(self) -> str | None:
        """레시피 project_inputs.package(피팅 키 후보를 그 PKG 재료로 한정). 없으면 None(모든 PKG)."""
        pi = self.model.recipe.get("project_inputs") if isinstance(self.model.recipe, dict) else None
        pkg = pi.get("package") if isinstance(pi, dict) else None
        return str(pkg) if pkg else None

    def sync_package(self) -> str:
        """계획 PKG(project_inputs.package)를 Stage 케이스에 연결된 확정 시험 레시피의 PKG로 맞춘다(이슈 76).
        시험 레시피는 2. 모델에서 고른 PKG(예: 가져온 모델)로 확정되는데 계획 PKG는 템플릿의 첫 PKG로 남아 있으면
        컴파일이 형상 불일치로 막는다. 바꿨으면 안내 글, 연결 PKG가 서로 다르면 경고 글(바꾸지 않음), 아니면 ""."""
        pi = self.model.recipe.get("project_inputs")
        fn = getattr(getattr(self._app, "recipe_links", None), "plan_package", None)
        if not isinstance(pi, dict) or fn is None:
            return ""
        if mixed := mixed_text([r.test for r in self.model.rows]):
            return f"⚠ {mixed}. {SPLIT_HOW}"
        cases = tuple(c for r in self.model.rows for c in r.cases)
        old = pi.get("package")
        try:
            m = self._app.project_service.load()
            tests = [r.test for r in self.model.rows]
            target = m.package(old) if old else None
            wrong = target is not None and bool(tests) and not same_kind(target, tests[0])    # 시험의 종류를 바꿨다
            if self._new_plan or target is None or wrong:         # target이 없다 = 대상을 정하지 않았거나 그 PKG·시편을 지웠다
                pi["package"] = plan_target(m, tests, cases) or old or ""
            pick = fn(cases)
        except Exception:  # noqa: BLE001 - 보조 동작: 실패하면 컴파일 검사가 알린다
            return ""
        if pick.message:
            return f"⚠ {pick.message}"
        if pick.conflict:
            used = ", ".join(f"{pid}({', '.join(cs)})" for pid, cs in pick.cases.items())
            return (f"⚠ 단계 케이스의 시험 레시피 PKG가 서로 다릅니다: {used}. 한 계획은 PKG 하나만 씁니다 — "
                    f"같은 PKG로 확정한 케이스만 고르세요.")
        new = pick.package_id or pi.get("package")
        if new == old:
            return ""
        pi["package"] = new
        if self._new_plan or not new:
            return ""
        if old and target is None:
            return f"계획 대상 {old}이(가) 프로젝트에 없어 {new}(으)로 바꿨습니다"
        if not old or pick.package_id is None:
            return f"계획 대상을 정했습니다: {new}"
        pkg = self._app.project_service.load().package(new)
        if pkg is not None and is_specimen(pkg):
            return f"계획 대상을 확정한 시편에 맞췄습니다: {new}(이전 {old})"
        return f"계획 PKG를 시험 레시피 확정 PKG {new}로 맞췄습니다(이전 {old})"

    def refresh_end_times(self) -> str:
        """Stage 케이스 중 자동 종료 시간이 지금 공식과 다른 케이스를 다시 계산한다(충격 해석 창 1.5배, 이슈 88).
        바꿨으면 안내 글, 아니면 ""."""
        fn = getattr(getattr(self._app, "project_service", None), "refresh_auto_end_times", None)
        if fn is None:
            return ""
        try:
            changed = fn(tuple(c for r in self.model.rows for c in r.cases))
        except Exception:  # noqa: BLE001 - 보조 동작: 실패하면 종료 시간은 그대로
            return ""
        if not changed:
            return ""
        self.loads_changed.emit()
        return f"자동 종료 시간을 다시 계산했습니다({', '.join(changed)})"

    # ---- PKG에 없는 탐색 키
    def _pkg_materials(self) -> set[str] | None:
        """프로젝트 PKG의 재료 키(적층 층 재료 + 가져온 모델 연결 재료). 읽지 못하면 None(검사 생략)."""
        try:
            pkgs = self._app.project_service.load().packages
        except Exception:  # noqa: BLE001
            return None
        out: set[str] = set()
        want = self.recipe_package()
        for p in pkgs:
            if want is not None and p.package_id != want and any(x.package_id == want for x in pkgs):
                continue
            out |= {la.material for la in p.layers if la.material}
            imp = getattr(p, "imported", None)
            if imp is not None:
                out |= {lk.material for lk in imp.links if getattr(lk, "material", None)}
        return out

    def key_problems(self) -> dict[int, dict[str, str]]:
        """행 → {탐색 키: 이유}: 지금 PKG 재료 × 재료 모델 파라미터에 없거나 이 Stage에서 탐색할 수 없는 키.
        Lock 참조 Stage의 키(고정돼 넘어오는 값)는 다시 탐색할 수 없다(컴파일러 KEY_OVERLAP과 같은 규칙)."""
        cache: dict[tuple[str, str], dict[str, object]] = {}

        def opts(role: str, test: str) -> dict[str, object]:
            if (role, test) not in cache:
                try:
                    cache[role, test] = {o.key: o for o in self._app.project_service.fit_key_options(
                        role, self.recipe_package(), test)}
                except Exception:  # noqa: BLE001 - 검사는 보조 표시
                    cache[role, test] = {}
            return cache[role, test]

        try:
            pkg = self._app.project_service.load().package(self.recipe_package() or "")
        except Exception:  # noqa: BLE001 - 검사는 보조 표시
            pkg = None
        out: dict[int, dict[str, str]] = {}
        for i, r in enumerate(self.model.rows):
            if pkg is not None and not same_kind(pkg, r.test):
                continue                   # 계획 대상과 종류가 다른 단계(섞은 계획): 대상의 재료로 키를 볼 수 없다
            o = {x.key: x for x in seen_options(r.test, opts(stage_role(r), r.test).values())}
            if not o:
                continue
            locked = set(self.locked_keys(i))   # 앞 Stage 피팅 키 또는 project: Lock 파일의 keys
            bad: dict[str, str] = {}
            for k in r.material_keys:
                spec = o.get(k)
                if k in locked:            # 컴파일러 KEY_OVERLAP과 같은 규칙: Lock으로 받은 키는 다시 탐색할 수 없다
                    src_name = "프로젝트의 확정값 파일" if r.lock_from.startswith("project:") else f"앞 단계 {r.lock_from.partition('.')[0]}"
                    bad[k] = f"{src_name}에서 확정된 값이라 탐색하지 않음"
                elif spec is None:
                    bad[k] = "PKG 재료·재료 모델에 없음"
                elif not spec.enabled:  # type: ignore[attr-defined]
                    bad[k] = spec.reason  # type: ignore[attr-defined]
            if bad:
                out[i] = bad
        return out

    def unknown_keys(self) -> dict[int, list[str]]:
        return {i: list(d) for i, d in self.key_problems().items()}

    def mark_unknown_keys(self) -> None:
        """탐색 키 칸을 빨갛게 + 경고 문구. 계획 파일은 고치지 않는다(사용자가 [케이스·피팅 키 고르기]로 고친다)."""
        bad = self.key_problems()
        was = self._loading
        self._loading = True
        try:
            for i in range(self.table.rowCount()):
                it = self.table.item(i, C_KEYS)
                if it is None:
                    continue
                if i in bad:
                    it.setForeground(QColor("#c62828"))
                    it.setToolTip(" / ".join(f"{k}: {why}" for k, why in bad[i].items()))
                else:
                    it.setData(Qt.ForegroundRole, None)
                    it.setToolTip("")
        finally:
            self._loading = was
        if bad:
            mats = ", ".join(sorted(self._pkg_materials() or ()))
            rows = "; ".join(f"{self.model.rows[i].stage_id}: " + ", ".join(f"{k}({why})" for k, why in d.items())
                             for i, d in bad.items())
            self.keys_warn.setText(f"⚠ 지금 PKG 재료 모델로 탐색할 수 없는 피팅 변수 — {rows}. PKG의 재료 이름·재료 모델이 "
                                   f"바뀌었을 수 있습니다(지금 재료 이름: {mats}). [케이스·피팅 변수 고르기]로 고친 뒤 [저장]하세요. "
                                   "그대로면 실행 전 검사에서 막힙니다.")
        self.keys_warn.setVisible(bool(bad))

    def cases_changed(self) -> None:
        """3. 시험 데이터에서 케이스가 바뀌었다(삭제 등). 저장 안 한 편집이 없으면 레시피를 다시 읽고
        (삭제 때 파일의 단계 케이스도 정리된다), 편집 중이면 화면 행에서 없는 케이스만 뺀다. 가상검증 탭은 PKG·케이스
        목록만 다시 읽는다(편집 값 유지)."""
        self.verify.project_changed()
        if not self.model.rows:
            return
        if not self._dirty and self.save_path.text().strip():
            try:
                self.load_recipe()
                return
            except Exception:  # noqa: BLE001
                pass
        try:
            known = {c.case_id for c in self._app.project_service.load().cases}
        except Exception:  # noqa: BLE001
            return
        gone = sorted({c for r in self.model.rows for c in r.cases if c not in known})
        if not gone:
            return
        for r in self.model.rows:
            r.cases = tuple(c for c in r.cases if c in known)
        self.rebuild_table()
        self._mark_dirty()
        self.message.setText(f"삭제된 케이스를 단계의 케이스 열에서 뺐습니다: {', '.join(gone)} — 저장하세요.")

    def names_changed(self, packages: Mapping[str, str], cases: Mapping[str, str]) -> None:
        """2. 모델에서 PKG·시편 ID나 케이스 이름을 바꿨다(계획 파일은 이미 새 이름이다): 화면의 계획과 가상검증 설정도 옛 이름 → 새
        이름으로. 저장 안 한 편집은 그대로 둔다."""
        for r in (*self.model.rows, *self._speed_removed):
            r.cases = tuple(cases.get(c, c) for c in r.cases)
        pi = self.model.recipe.get("project_inputs")
        if isinstance(pi, dict) and pi.get("package") in packages:
            pi["package"] = packages[pi["package"]]
        if self.model.rows:
            self.rebuild_table()
        self.verify.names_changed(packages, cases)

    # ---- 불러오기·저장
    def _rel(self) -> str:
        return to_project_relative(self._app.project_root, self.picker.path())

    def load_recipe(self) -> None:
        try:
            rel = self._rel()
            recipe = load_recipe_dict(_files.read_recipe_text(self._app.project_root, rel))
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            return
        self.model = StageModel.from_recipe(recipe)
        self._new_plan = False
        ids = {r.stage_id for r in self.model.rows}          # 같은 계획을 다시 읽었으면 표에 없는 것만 남긴다
        self._speed_removed = tuple(r for r in self._speed_removed if rel == self.save_path.text().strip() and r.stage_id not in ids)
        self._speed_warn("")
        self.save_path.setText(rel)
        bare = "stages" in recipe and len(recipe) == 1      # 머리말 없이 단계만 저장된 파일: 새 계획처럼 채운다
        if bare:
            self._start_plan()
        if self.adaptive_check.isChecked():
            self.model.set_optimizer(ADAPTIVE_OPTIMIZER)
        else:
            self.adaptive_check.blockSignals(True)
            self.adaptive_check.setChecked(bool(self.model.rows) and
                                           all(r.optimizer.startswith("adaptive_lhs@") for r in self.model.rows))
            self.adaptive_check.blockSignals(False)
        self.fill_profiles()
        upgraded = self.model.upgrade_objectives()       # 예전 기본 충격 목적함수 → v2(이슈 88)
        note = self.sync_package()        # 계획 PKG를 연결 레시피 PKG로(이슈 76)
        if upgraded and not note.startswith("⚠"):
            note = " ".join(n for n in (note, f"충격 목적함수를 시작점 맞춤 방식으로 바꿨습니다"
                                              f"({', '.join(upgraded)})") if n)
        if bare and not note:
            note = "빠져 있던 계획 정보(버전·ID·대상·솔버 실행 설정)를 채웠습니다"
        self.rebuild_table()
        loaded = f"{rel}: 단계 {len(self.model.rows)}개를 불러왔습니다."
        if note and not note.startswith("⚠"):
            self.save_and_validate()      # 맞춘 PKG를 파일에도 바로 써서 검증이 그 PKG를 본다
            self.message.setText(f"{loaded} {note} — 저장했습니다.")
            return
        self._note(f"{loaded} {note}" if note else loaded, note)
        self._validate(rel, "불러옴")
        self._dirty = False

    def target_path(self) -> str:
        return self.save_path.text().strip() or (self._new_path() if self._new_plan else self._rel())

    # ---- 새 계획(계획 파일을 불러오지 않고 [+ 단계 추가])
    def _start_plan(self) -> None:
        """새 계획의 머리말(버전·ID·솔버 실행 설정 등)과 저장할 곳을 채운다. 대상은 케이스를 따라간다(`sync_package`)."""
        if not self.save_path.text().strip():
            self.save_path.setText(self._new_path())
        self.model.recipe = plan_head(plan_id(self.save_path.text()), "", self._project_default())
        self._new_plan = True
        self._speed_removed = ()
        self._speed_warn("")
        self.fill_profiles()

    def _new_path(self) -> str:
        return new_plan_path(_files.list_recipes(self._app.project_root), self.picker.path())

    def _aim_new_plan(self) -> None:
        """새 계획의 대상을 지금 단계들의 케이스에 맞춘다(피팅 변수 후보와 검사가 그 대상의 재료를 본다)."""
        if self._new_plan:
            self.sync_package()

    def _first_test(self) -> str:
        """새 계획의 첫 단계 시험: 케이스가 있는 첫 시험."""
        ids = TEST_KINDS.ids()
        return next((t for t in ids if self._new_plan and self.cases_for(t)), ids[0])

    def _validate(self, rel: str, what: str) -> bool:
        """`RunService.validate_recipe` 결과를 검사 카드와 버튼 옆 배지에 바로 보인다."""
        self._update_gpu_option(rel)
        try:
            issues = list(self._app.run_service.validate_recipe(rel, None, self.lsdyna_check.isChecked()))
        except Exception as e:  # noqa: BLE001
            self._show_verdict(f"{rel} {what} · {describe_error(e)}", "검사 오류", "danger")
            self.issue_table.setRowCount(0)
            return False
        errors = [i for i in issues if i.severity == "error"]
        if errors:
            self._show_verdict(f"{rel} {what} · 검사 실패: 오류 {len(errors)}건", f"오류 {len(errors)}건", "danger")
        else:
            self._show_verdict(f"{rel} {what} · 검사 통과", "검사 통과", "success")
        issues = self._merged_yield_notes(issues)
        self.issue_table.setRowCount(len(issues))
        for r, i in enumerate(issues):
            for c, text in enumerate((i.path, i.message)):
                it = QTableWidgetItem(text)
                it.setToolTip(text)                     # 1280 폭에서는 긴 글(고칠 곳 안내가 끝에 있다)이 줄임표로 잘린다
                self.issue_table.setItem(r, c, it)
        return not errors

    def _merged_yield_notes(self, issues: list[Issue]) -> list[Issue]:
        """"판의 항복 응력을 확인하세요"는 시편마다 나오지만 볼 값은 판 재료 하나다: 같은 판 재료끼리 응력이 가장 큰 한 줄로 합친다."""
        found = {i: (m, int(m[2])) for i in issues if (m := _YIELD_NOTE.fullmatch(i.message)) is not None}
        if len(found) < 2:
            return issues
        try:
            project = self._app.project_service.load()
        except Exception:  # noqa: BLE001 - 보조 표시: 합치지 않고 그대로 보인다
            return issues
        groups: dict[str, list[Issue]] = {}
        for i, (m, _stress) in found.items():
            case = project.case(m[1])
            pkg = project.package(specimen_package(project, case) or "") if case is not None else None
            groups.setdefault(pkg.tape.arm_material if pkg is not None and pkg.tape is not None else m[1], []).append(i)
        out = list(issues)
        for same in groups.values():
            top = max(same, key=lambda i: found[i][1])
            text = top.message
            cases = ", ".join(found[i][0][1] for i in same)
            out[out.index(same[0])] = replace(top, message=text.replace(found[top][0][1], cases, 1))
            for i in same[1:]:
                out.remove(i)
        return out

    def _update_gpu_option(self, rel: str) -> None:
        """실행 프로필이 GPU일 때만 'LS-DYNA 검증 포함'을 보인다."""
        gpu = False
        fn = getattr(self._app.run_service, "profile_for", None)
        if fn is not None:
            try:
                gpu = fn(rel).solver_mode == "gpu"
            except Exception:  # noqa: BLE001
                gpu = False
        self.lsdyna_check.setVisible(gpu)

    # ---- 실행 프로필(레시피 execution_profile)
    def _project_default(self) -> str:
        try:
            return str(self._app.project_service.load().default_profile or "")
        except Exception:  # noqa: BLE001
            return ""

    def profile_ids(self) -> list[str]:
        """고를 수 있는 실행 프로필(내장·머신 등록·프로젝트)."""
        cat = getattr(self._app, "profile_catalog", None)
        try:
            ids = [i.profile_id for i in cat.list_execution_profiles()] if cat is not None else []
        except Exception:  # noqa: BLE001
            ids = []
        return ids

    def fill_profiles(self) -> None:
        """프로필 콤보를 채우고 레시피 값(없으면 프로젝트 기본 = 1. 환경 선택)을 고른다."""
        cur = str(self.model.recipe.get("execution_profile") or "") or self._project_default()
        default = self._project_default()
        ids = self.profile_ids()
        for extra in (default, cur):
            if extra and extra not in ids:
                ids.insert(0, extra)
        c = self.profile_combo
        c.blockSignals(True)
        c.clear()
        for pid in ids:
            c.addItem(f"{pid} (기본)" if pid == default else pid, pid)
        c.setCurrentIndex(max(0, c.findData(cur)))
        c.blockSignals(False)
        self._profile_tip()

    def _profile_tip(self) -> None:
        pid = str(self.profile_combo.currentData() or "")
        tip = "이 계획을 실행할 솔버 실행 설정. 1. 환경에서 고른 설정이 기본입니다(계획 파일의 execution_profile)."
        cat = getattr(self._app, "profile_catalog", None)
        try:
            p = cat.execution(pid) if cat is not None and pid else None
        except Exception:  # noqa: BLE001
            p = None
        if p is not None:   # ncpu·동시 작업은 이 프로필 기준(1. 환경 고급 설정의 덮어쓰기 포함)
            tip += f"\n{pid}: 솔버 {p.solver_ref} · ncpu {p.ncpu} · 동시 해석 {p.max_parallel_jobs}"
        self.profile_combo.setToolTip(tip)
        self.lsdyna_check.setVisible(bool(p is not None and p.solver_mode == "gpu"))

    def _profile_picked(self, _i: int = 0) -> None:
        pid = str(self.profile_combo.currentData() or "")
        if not pid or not self.model.rows:
            return
        if self.model.recipe.get("execution_profile") != pid:
            self.model.recipe["execution_profile"] = pid
            self._mark_dirty()
        self._profile_tip()

    def set_profile(self, profile_id: str) -> bool:
        """프로필 콤보 선택(시험·캡처용 공개 진입점)."""
        i = self.profile_combo.findData(profile_id)
        if i < 0:
            return False
        self.profile_combo.setCurrentIndex(i)
        return True

    def project_profile_changed(self, old: str, new: str) -> None:
        """1. 환경에서 프로젝트 기본 프로필을 바꿨다: 이 계획이 예전 기본을 쓰고 있었으면 새 기본으로 따라간다.
        저장된 레시피 파일은 `set_default_profile`이 이미 고쳤으니 편집이 없으면 다시 읽고, 편집 중이면 화면 값만
        바꿔 저장 안 된 변경으로 표시한다([이 계획으로 실행]이 저장한 뒤 실행한다)."""
        self.verify.fill_profiles()
        follow = bool(self.model.rows) and self.model.recipe.get("execution_profile") in (old, "", None)
        if follow and new and not self._dirty and self.save_path.text().strip():
            # 서비스가 파일의 execution_profile도 새 기본으로 고쳤다 → 편집이 없으면 그대로 다시 읽는다
            self.load_recipe()
            if self.model.recipe.get("execution_profile") == new:
                return
        self.fill_profiles()
        if follow and new:
            self.set_profile(new)

    def _show_verdict(self, text: str, badge: str, tone: str) -> None:
        self.result_label.setText(text)
        theme.set_tone(self.result_label, tone)
        self.verdict.setText(badge)
        self.verdict.setToolTip(text)
        theme.set_badge(self.verdict, tone)

    def _save_recipe(self) -> str | None:
        """전체 계획을 저장만 한다(계획 PKG 맞춤·자동 종료 시간 포함, 검증 없음). 저장한 경로(실패면 None, 배지에 사유)."""
        self.sync_from_table()
        note = self.sync_package()
        ends = self.refresh_end_times()
        if ends:
            note = " ".join(n for n in (note, ends) if n)
        if note:
            self._note(note)
        try:
            rel = to_project_relative(self._app.project_root, self.target_path())
            if self._new_plan:
                self.model.recipe["id"] = plan_id(rel)
            self._app.project_service.save_recipe(rel, dump_recipe(self.model.to_recipe()))
        except Exception as e:  # noqa: BLE001
            self._show_verdict(describe_error(e), "저장 실패", "danger")
            return None
        self._dirty = False
        if self.message.text() == self._speed_message:
            self.message.setText("")      # 저장하기 전에 할 일을 알리던 글이다
        if self._new_plan:                # 이제부터는 이 파일을 불러온 것과 같다
            self._new_plan = False
            self.save_path.setText(rel)
            self.picker.set_path(rel)
        self.picker.reload()
        self._saved_rel = rel
        return rel

    def unsaved_edits(self) -> list[tuple[str, Callable[[], bool]]]:
        """창을 떠날 때 물을 저장 안 한 단계 편집: (이름, 저장하기). 단계를 넣지 않은 새 계획은 저장할 것이 없다."""
        if not self._dirty or (self._new_plan and not self.model.rows):
            return []
        return [(f"해석 계획 {self.target_path()}", lambda: self._save_recipe() is not None)]

    def save_and_validate(self) -> bool:
        """[저장]: 레시피 저장 → 자동 검증(결과는 버튼 옆 배지와 검사 카드). 계획 PKG는 연결 레시피 PKG로 맞춘다."""
        rel = self._save_recipe()
        if rel is None:
            return False
        ok = self._validate(rel, "저장")
        if ok and self.message.text() in RUN_BLOCKED and any(r.test in TAPE_TESTS for r in self.model.rows):
            self.message.setText("")                 # 실행을 막던 오류를 고쳤다(PKG 계획의 화면은 그대로 둔다)
        return ok

    # ---- [선택 Stage만 실행](예전 피팅 하위 탭 대신)
    def _stage_lock_ref(self, i: int) -> bool:
        """행 i가 앞 Stage Lock(`<stage>.<lock>`, project: 아님)을 참조하는가."""
        r = self.model.rows[i]
        return bool(r.lock_from) and not r.lock_from.startswith("project:")

    def update_run_stage(self) -> None:
        """[선택 단계만 실행] 켜짐: 단계 행을 하나 골랐고 그 행이 앞 단계 확정값을 참조하지 않을 때. [이 계획으로 실행] 켜짐: 단계가 있을 때."""
        i = self._current()
        sel = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        ok = bool(sel) and 0 <= i < len(self.model.rows)
        locked = ok and self._stage_lock_ref(i)
        self.run_stage_btn.setEnabled(ok and not locked)
        self.run_stage_btn.setToolTip(RUN_STAGE_LOCKED_TIP if locked else RUN_STAGE_TIP)
        plan = bool(self.model.rows)        # [이 계획으로 실행]: 실행할 단계가 있을 때만, 없으면 이유를 말풍선으로
        self.run_btn.setEnabled(plan)
        self.run_btn.setToolTip(RUN_TIP if plan else NO_PLAN_TIP)

    def run_selected_stage(self) -> str | None:
        """[선택 단계만 실행]: 전체 계획 저장(검증으로 막지 않음) → 고른 Stage만 담은 레시피(`recipes/_fit_<stage>.yaml`,
        덮어쓰기 없음) 저장 → 검증(오류면 멈춤, 검사 카드) → 제출 → `plan_submitted`. 제출한 run_id(실패면 None)."""
        i = self._current()
        if not (0 <= i < len(self.model.rows)):
            self.message.setText("단계 행을 고르세요.")
            return None
        src = self._save_recipe()
        if src is None:
            return None
        stage_id = self.model.rows[i].stage_id
        draft = RecipeDraft(src, stage_id)
        try:
            text = dump_recipe(build_stage_recipe(self.model.to_recipe(), draft))
            self._app.project_service.save_recipe(draft.target_path, text)
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            theme.set_tone(self.message, "danger")
            return None
        self.picker.reload()
        target = draft.target_path
        if not self._validate(target, "선택 단계"):
            self.message.setText(RUN_BLOCKED[1])
            theme.set_tone(self.message, "danger")
            return None
        try:
            run_id = str(self._app.run_service.submit(RunRequest(
                "recipe", target, lsdyna_verify=self.lsdyna_check.isChecked())))
            self._app.run_service.ensure_worker()
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            theme.set_tone(self.message, "danger")
            return None
        self.message.setText(f"실행 요청됨: {run_id} ({target}, 단계 {stage_id}). '5. 실행·진행 상황 › 최적화'에서 "
                             "진행을 봅니다.")
        theme.set_tone(self.message, "success")
        self.plan_submitted.emit(run_id)
        return run_id

    def run_plan(self) -> str | None:
        """[이 계획으로 실행]: 저장 → 검증(오류면 멈추고 이 탭에 표시) → 제출. 제출한 run_id(실패면 None)."""
        if not self.model.rows:
            self._show_verdict("실행할 단계가 없습니다. 계획 파일을 고르세요.", "계획 파일 없음", "warning")
            return None
        if not self.save_and_validate():
            self.message.setText(RUN_BLOCKED[0])
            theme.set_tone(self.message, "danger")
            return None
        try:
            run_id = str(self._app.run_service.submit(RunRequest(
                "recipe", self._saved_rel, lsdyna_verify=self.lsdyna_check.isChecked())))
            self._app.run_service.ensure_worker()
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            theme.set_tone(self.message, "danger")
            return None
        self.message.setText(f"실행 요청됨: {run_id} ({self._saved_rel}). '5. 실행·진행 상황 › 최적화'에서 진행을 봅니다.")
        theme.set_tone(self.message, "success")
        self.plan_submitted.emit(run_id)
        return run_id

    # ---- 편집
    def new_plan(self) -> None:
        """계획 파일 목록의 '새 계획': 표를 비우고 [+ 단계 추가]와 같은 초안을 만든다(저장된 계획에 없는 시험부터)."""
        self.model = StageModel()
        self.picker.set_path("")
        self.save_path.clear()
        self.add_stage()

    def add_stage(self) -> None:
        """[+ 단계 추가]: 단계가 없으면 케이스가 있는 시험을 모두 이은 초안을, 있으면 아직 계획에 없는 시험의 단계를 넣는다
        (`application/plan_draft`). 그런 시험이 없으면 앞 단계와 같은 시험의 빈 단계."""
        self.sync_from_table()
        if not self.model.recipe:
            self._start_plan()
        old = [r.stage_id for r in self.model.rows]
        draft = self._draft()
        if draft is not None:
            self.model.rows, self._speed_removed = list(draft.rows), draft.removed
            i = next((k for k, r in enumerate(self.model.rows) if r.stage_id not in old), 0)
        else:
            test = self.model.rows[-1].test if old else self._first_test()
            i = self.model.add(self._new_row(test, self.cases_for(test)))
        self._aim_new_plan()
        self.rebuild_table()
        self.table.selectRow(i)
        self._mark_dirty()
        if draft is not None:
            problems = self.message.text() if self.model.issues() else ""
            self.message.setText(" · ".join(x for x in (draft.note, problems) if x))

    def _draft(self) -> PlanDraft | None:
        """케이스가 있는 시험으로 만든 초안(단계가 있으면 이어 넣을 단계). 넣을 시험이 없거나 프로젝트를 읽지 못하면 None."""
        ps, source_of = self._app.project_service, self._source_of()
        try:
            m = ps.load()
            if self.model.rows:
                return next_stage(self.model.rows, m, self._draft_row, self.cases_for, self._speed_removed, source_of)
            planned = {c for rows in saved_stages(ps.recipe_texts()) for r in rows for c in r.cases}
            return draft_plan(m, self._draft_row, self.cases_for, planned, source_of)
        except Exception:  # noqa: BLE001 - 초안은 보조: 만들지 못하면 빈 단계를 넣는다
            return None

    def _new_row(self, test: str, cases: tuple[str, ...], keys: tuple[str, ...] = ()) -> StageRow:
        """새 단계. 피팅 변수를 넣으면 시도 횟수가 변수 수 × 10으로 따라간다."""
        obj, gate = stage_defaults(test, keys)
        return StageRow(stage_id=self.model.new_id(r.stage_id for r in self._speed_removed), test=test, cases=cases, material_keys=keys,
                        max_evaluations=suggested_evaluations(len(keys)),
                        optimizer=ADAPTIVE_OPTIMIZER if self.adaptive_check.isChecked() else DEFAULT_OPTIMIZER,
                        objective=obj, gate_profile=gate)

    # ---- 속도 고르기(한 속도 카드 / 속도 항까지, `application/speed_plan`)
    def _speed_tests(self) -> tuple[str, ...]:
        """계획에 있는, 속도 항을 단계에서 켜고 끄는 시험(계획에 나온 순서)."""
        kinds = (TEST_KINDS.get(r.test) for r in self.model.rows)
        return tuple(dict.fromkeys(k.test_id for k in kinds if k is not None and k.rate_by_stage))

    def _speed_test(self) -> str:
        """고르기 칸이 보이는 시험: 표에서 고른 줄의 시험, 그런 시험이 아니면 계획의 첫 시험. 없으면 ""."""
        tests, i = self._speed_tests(), self._current()
        picked = self.model.rows[i].test if 0 <= i < len(self.model.rows) else ""
        return picked if picked in tests else next(iter(tests), "")

    def _row_selected(self) -> None:
        self.update_run_stage()
        if len(self._speed_tests()) > 1:
            self.refresh_speed()
        if len(self._goal_rows()) > 1:
            self.refresh_goal()

    def refresh_speed(self) -> None:
        """고르기 칸을 지금 프로젝트의 속도와 단계 표에 맞춘다(표가 두 방식과 다르면 "직접 고름")."""
        test = self._speed_test()
        self.speed_row.setVisible(bool(test))
        self._sync_hint()
        if not test:
            return
        try:
            m = self._app.project_service.load()
        except Exception:  # noqa: BLE001 - 보조 표시: 프로젝트를 읽지 못하면 그대로 둔다
            return
        self.speed_label.setText(f"{TEST_KINDS.get(test).label} · 속도" if len(self._speed_tests()) > 1 else "속도")
        choices = speed_choices(m, test, self._source_of())
        now = current_choice(self.model.rows, m, test, self._source_of())
        combo = self.speed_combo
        combo.clear()
        for i, c in enumerate(choices):
            combo.addItem(c.text, c)
            combo.setItemData(i, c.reason, Qt.ToolTipRole)
            combo.model().item(i).setEnabled(c.enabled)
        combo.setCurrentIndex(-1 if now is None else choices.index(now))
        self.speed_note.setText(choice_note(now, test, self.model.rows))
        self._show_speed_tip(test)

    def _speed_picked(self, i: int) -> None:
        """고른 방식으로 단계 표를 바꾼다(저장 전). 계획에서 뺀 단계는 저장한 뒤에도 들고 있다가 속도 항까지를 다시 고르면 되돌린다."""
        self.sync_from_table()
        test, source_of = self._speed_test(), self._source_of()
        choice: SpeedChoice = self.speed_combo.itemData(i)
        try:
            m = self._app.project_service.load()
            if choice == current_choice(self.model.rows, m, test, source_of) and all(r.material_keys for r in self.model.rows if r.test == test):
                return                              # 바꿀 것이 없다(변수를 아직 고르지 않은 단계면 기본 변수를 채운다)
            rows, self._speed_removed, note = choose_speed(self.model.rows, choice, m, test, self._speed_new_row,
                                                           self._speed_removed, source_of)
        except Exception as e:  # noqa: BLE001
            self.refresh_speed()
            self.message.setText(describe_error(e))
            theme.set_tone(self.message, "danger")
            return
        kept = {r.stage_id for r in rows}
        gone = [r.stage_id for r in self.model.rows if r.stage_id not in kept]
        self.model.rows = list(rows)
        target = self.sync_package()
        self.rebuild_table()
        if len(self._speed_tests()) > 1:             # 줄이 늘거나 줄어도 방금 고른 시험을 계속 보인다
            self.table.selectRow(max(k for k, r in enumerate(self.model.rows) if r.test == test))
        self._mark_dirty()
        problems = self.message.text() if self.model.issues() else ""
        have = {*m.baseline.as_dict(), *m.manual_bounds()}
        empty = choice.group is None and self._tape_fit(test) is not None \
            and any(k not in have for r in rows if r.test == test for k in r.material_keys)
        self._speed_message = " · ".join(x for x in (note, target, ESTIMATE_FIRST if empty else "", problems) if x)
        self.message.setText(self._speed_message)
        self._speed_warn(note if gone else "", test)
        if gone:                          # 사용자가 둔 단계가 사라졌다: 초록(문제 없음) 대신 경고색
            theme.set_tone(self.message, "warning")

    def _speed_warn(self, note: str, test: str = "") -> None:
        """속도 고르기가 계획에서 뺀 단계를 고르기 칸 말풍선 맨 앞에도 적는다(다음 고르기·다른 계획을 열 때까지). "" = 지운다. 시험이 둘인
        계획에서는 고르기 칸이 그 시험(`test`)을 보일 때만 적는다."""
        self._speed_gone = (test, note)
        self._show_speed_tip(test)

    def _show_speed_tip(self, test: str) -> None:
        picked, note = self._speed_gone
        self.speed_combo.setToolTip(f"⚠ {note}\n\n{SPEED_TIP}" if note and test == picked else SPEED_TIP)

    def _sync_hint(self) -> None:
        """속도·목표 줄이 보이면 카드 머리 설명을 숨기고, 둘 다 보이면 표에 두 줄 높이를 남긴다(1280×800 창에서도 단계 표에 두 단계가 다
        보이게 자리를 바꾼다)."""
        speed, goal, t = bool(self._speed_tests()), bool(self._goal_rows()), self.table
        self._table_hint.setHidden(speed or goal)
        bars = t.horizontalHeader().sizeHint().height() + t.horizontalScrollBar().sizeHint().height() + 2 * t.frameWidth()
        t.setMinimumHeight(bars + 2 * t.verticalHeader().defaultSectionSize() if speed and goal else 0)

    # ---- 맞출 목표(굽힘 단계, 계약 stage38-bend-goals §8)
    def _goal_rows(self) -> list[int]:
        """목표를 고를 수 있는 시험의 줄 번호."""
        return [i for i, r in enumerate(self.model.rows) if goals_of(r.test)]

    def _goal_at(self) -> int:
        """'맞출 목표' 줄이 보이는 단계: 표에서 고른 줄, 목표가 없는 시험이면 목표가 있는 첫 줄. 없으면 -1."""
        rows, i = self._goal_rows(), self._current()
        return i if i in rows else next(iter(rows), -1)

    def refresh_goal(self) -> None:
        """고르기 칸과 까닭 글을 그 단계의 지금 목적함수·합격 기준에 맞춘다(직접 고친 계획이면 "직접 고름")."""
        i = self._goal_at()
        self.goal_row.setVisible(i >= 0)
        self._sync_hint()
        if i < 0:
            return
        r = self.model.rows[i]
        goals, now = goals_of(r.test), r.goal
        self.goal_label.setText(f"{r.stage_id} · 맞출 목표" if len(self._goal_rows()) > 1 else "맞출 목표")
        combo = self.goal_combo
        combo.clear()
        for k, g in enumerate(goals):
            combo.addItem(g.label, g.key)
            combo.setItemData(k, g.tip, Qt.ToolTipRole)
        combo.setCurrentIndex(-1 if now is None else goals.index(now))
        advice = self._goal_advice(i)
        self.goal_note.setText(advice[0].message if advice else OWN_GOAL_NOTE if now is None else now.tip)
        self.goal_note.setToolTip("\n".join(t for a in advice for t in (a.message, *(f"  · 다른 방법: {o}" for o in a.others))))
        theme.set_tone(self.goal_note, "warning" if advice else "")

    def _goal_advice(self, i: int) -> tuple[GoalAdvice, ...]:
        """그 단계의 제안(`GoalAdvisor.before`, 계획 검사와 같은 규칙). 피팅 변수를 고르기 전에는 목표도 정해지지 않아 묻지 않는다."""
        r, advisor = self.model.rows[i], getattr(self._app, "goal_advisor", None)
        if advisor is None or not r.material_keys:
            return ()
        try:
            return tuple(advisor.before(r.test, r.objective, r.gate_profile, r.material_keys, r.cases, self.recipe_package() or "",
                                        self.locked_keys(i)))
        except Exception:  # noqa: BLE001 - 보조 표시: 프로젝트를 읽지 못하면 목표 설명을 보인다
            return ()

    def _goal_picked(self, k: int) -> None:
        """고른 목표의 목적함수와 합격 기준을 그 단계에 넣는다(저장 전)."""
        self.sync_from_table()
        r, key = self.model.rows[self._goal_at()], str(self.goal_combo.itemData(k))
        if r.goal is not None and r.goal.key == key:
            return
        r.set_goal(key)
        self._refresh_preview()
        self._mark_dirty()

    def _draft_row(self, test: str, cases: tuple[str, ...], role: str) -> StageRow:
        """계획 초안의 단계: 피팅 변수는 변수 고르기 창이 처음 체크하는 것과 같다(`recommended_keys`)."""
        return self._speed_new_row(test, cases, role, partial(recommended_keys, steady=self._steady()))

    def _steady(self) -> frozenset[str]:
        """탄성계수가 속도에 따라 변하지 않는 재료(`KnowledgeService.steady_materials`)."""
        fn = getattr(getattr(self._app, "knowledge", None), "steady_materials", None)
        try:
            return fn(self._app.project_service.load()) if fn is not None else frozenset()
        except Exception:  # noqa: BLE001 - 추천의 보조: 분류를 읽지 못하면 거르지 않는다
            return frozenset()

    def _speed_new_row(self, test: str, cases: tuple[str, ...], role: str, pick: Callable[..., tuple[str, ...]] = suggest_keys) -> StageRow:
        """`choose_speed`가 넣는 단계: 피팅 변수는 이 속도 구분에서 케이스의 시편으로 정할 수 있는 시험 종류의 기본 변수(`pick`)."""
        ps = self._app.project_service
        m = ps.load()
        spec_pkg = {s.specimen_id: s.package_id for s in m.specimens}
        target = next(iter(spec_pkg_ids([c for c in m.cases if c.case_id in cases], spec_pkg)), None)
        fit = self._tape_fit(test)
        kinds = set(fit.coupon_kinds(cases).values()) if fit is not None else None
        options = ps.fit_key_options(role, target, test)
        return self._new_row(test, cases, pick(test, seen_options(test, options), kinds or None))

    def _current(self) -> int:
        return self.table.currentRow()

    def remove_stage(self) -> None:
        i = self._current()
        if 0 <= i < len(self.model.rows):
            self.sync_from_table()
            self.model.remove(i)
            self.rebuild_table()
            self._mark_dirty()

    def move_stage(self, delta: int) -> None:
        i = self._current()
        if 0 <= i < len(self.model.rows):
            self.sync_from_table()
            j = self.model.move(i, delta)
            self.rebuild_table()
            self.table.selectRow(j)
            self._mark_dirty()

    def set_parallel(self, i: int, value: bool) -> None:
        """표의 실행 콤보와 같은 동작(시험용 공개 진입점)."""
        combo = self.table.cellWidget(i, C_EXEC)
        combo.setCurrentIndex(1 if value else 0)

    def _adaptive_toggled(self, on: bool) -> None:
        self.sync_from_table()
        self.model.set_optimizer(ADAPTIVE_OPTIMIZER if on else DEFAULT_OPTIMIZER)
        self.rebuild_table()
        if self.model.rows:
            self._mark_dirty()

    # ---- 표 ↔ 모델
    def _combo(self, items, current: str, labels=None) -> QComboBox:  # noqa: ANN001
        c = QComboBox()
        for it in items:
            c.addItem((labels or {}).get(it, it), it)
        if c.findData(current) < 0:
            c.addItem(current, current)
        c.setCurrentIndex(c.findData(current))
        c.currentIndexChanged.connect(self._widget_changed)
        return c

    def rebuild_table(self) -> None:
        self._loading = True
        t = self.table
        for i in range(t.rowCount()):            # 바꿔 끼울 칸 위젯은 바로 숨긴다(지우기는 이벤트 루프가 해서 그 전에 겹쳐 보였다)
            for c in range(t.columnCount()):
                if (old := t.cellWidget(i, c)) is not None:
                    old.hide()
                    t.removeCellWidget(i, c)
        t.setRowCount(len(self.model.rows))
        for i, r in enumerate(self.model.rows):
            for c, v in ((C_ID, r.stage_id), (C_CASES, ", ".join(r.cases)), (C_KEYS, ", ".join(r.material_keys)),
                         (C_LOCK, r.lock_output)):
                it = QTableWidgetItem(v)
                if c in (C_CASES, C_KEYS):            # 직접 입력 대신 [케이스·피팅 키 고르기]
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                    it.setToolTip("두 번 누르면 체크로 고릅니다.")
                t.setItem(i, c, it)
            test = self._combo(TEST_KINDS.ids(), r.test, kind_labels())       # 시험 목록 = 등록된 시험 종류(보이는 글은 표시 이름)
            t.setCellWidget(i, C_TEST, test)
            spin = QSpinBox()
            spin.setRange(1, 100000)
            spin.setValue(int(r.max_evaluations))
            spin.valueChanged.connect(self._widget_changed)
            t.setCellWidget(i, C_EVALS, spin)
            t.setCellWidget(i, C_GATE, self._combo(GATE_POLICIES, r.gate_policy, GATE_LABELS))
            ex = self._combo(("serial", "parallel"), "parallel" if r.parallel else "serial",
                             {"serial": EXEC_LABELS[0], "parallel": EXEC_LABELS[1]})
            if i == 0:
                ex.model().item(1).setEnabled(False)       # 첫 단계는 병렬 불가
            t.setCellWidget(i, C_EXEC, ex)
            t.setCellWidget(i, C_CONFIRM, self._combo(LOCK_MODES, r.lock_confirmation, LOCK_MODE_KO))
            t.setCellWidget(i, C_FROM, self._lock_combo(i, r.lock_from))
        for i in range(t.rowCount()):
            t.setRowHeight(i, 42)
        self._loading = False
        self._apply_widths()
        QTimer.singleShot(0, self._apply_widths)     # 표 자동 맞춤(내용 기준) 뒤에 다시 적용
        self._refresh_preview()
        self.mark_unknown_keys()
        self.update_run_stage()

    def _apply_widths(self) -> None:
        hh = self.table.horizontalHeader()
        # 1280×720 창에서 마지막 열(Lock 확정)까지 가로 스크롤 없이 보이는 폭(긴 값은 콤보 목록·툴팁)
        for c, w in ((C_ID, 90), (C_TEST, 160), (C_CASES, 125), (C_KEYS, 125), (C_EVALS, 80), (C_GATE, 105),
                     (C_EXEC, 143), (C_LOCK, 110), (C_FROM, 140)):     # 1280 폭에서 표 가로 스크롤 없음, "테이프 고속 전단"이 다 보임
            hh.resizeSection(c, w)

    def sync_from_table(self) -> None:
        t = self.table
        for i, r in enumerate(self.model.rows):
            if i >= t.rowCount():
                break

            def txt(c: int) -> str:
                it = t.item(i, c)
                return it.text().strip() if it is not None else ""
            r.stage_id = txt(C_ID)
            r.cases = tuple(x.strip() for x in txt(C_CASES).split(",") if x.strip())
            keys = tuple(x.strip() for x in txt(C_KEYS).split(",") if x.strip())
            spin = t.cellWidget(i, C_EVALS)
            if keys != r.material_keys and spin is not None:
                # 평가 수를 손대지 않았으면(이전 권장값 그대로) 변수 수에 맞춰 권장값으로 바꾼다
                if int(spin.value()) == suggested_evaluations(len(r.material_keys)):
                    spin.blockSignals(True)
                    spin.setValue(suggested_evaluations(len(keys)))
                    spin.blockSignals(False)
            r.set_keys(keys)
            if spin is not None:
                spin.setToolTip(f"권장: max(12, 변수 {len(keys)}개 × 10) = {suggested_evaluations(len(keys))}회. "
                                "적응형 LHS는 이 횟수를 세 회차(1/2·1/4·1/4)로 나눠 진행합니다.")
            r.lock_output = txt(C_LOCK)
            fw = t.cellWidget(i, C_FROM)
            r.lock_from = str(fw.currentData() or "") if fw is not None else txt(C_FROM)
            test = t.cellWidget(i, C_TEST)
            if test is not None:
                new = str(test.currentData())
                if new != r.test:                      # 시험을 바꾸면 그 시험의 케이스로 자동 채움
                    r.cases = self.cases_for(new, r.lock_from)
                    it = t.item(i, C_CASES)
                    if it is not None:
                        was, self._loading = self._loading, True
                        it.setText(", ".join(r.cases))
                        self._loading = was
                r.set_test(new)
            spin = t.cellWidget(i, C_EVALS)
            if spin is not None:
                r.max_evaluations = int(spin.value())
            gate = t.cellWidget(i, C_GATE)
            if gate is not None:
                r.gate_policy = str(gate.currentData())
            ex = t.cellWidget(i, C_EXEC)
            if ex is not None:
                want = ex.currentData() == "parallel"
                try:
                    self.model.set_parallel(i, want)
                except ValueError as e:
                    self.message.setText(str(e))
                    ex.setCurrentIndex(0)
            cf = t.cellWidget(i, C_CONFIRM)
            if cf is not None:
                r.lock_confirmation = str(cf.currentData())

    def _item_changed(self, _item) -> None:  # noqa: ANN001
        if not self._loading:
            self.sync_from_table()
            self._aim_new_plan()
            self._refresh_lock_combos()
            self._refresh_preview()
            self._mark_dirty()
            self.mark_unknown_keys()

    def _widget_changed(self, *_a) -> None:  # noqa: ANN002
        if not self._loading:
            self.sync_from_table()
            self._aim_new_plan()
            self._refresh_lock_combos()
            self._refresh_preview()
            self._mark_dirty()
            self.mark_unknown_keys()
            self.update_run_stage()

    # ---- Lock 참조(앞 Stage의 Lock 출력 중에서 고른다)
    def lock_choices(self, i: int) -> list[str]:
        """행 i가 참조할 수 있는 Lock: 앞 Stage들의 `<Stage ID>.<Lock 출력>`."""
        return [f"{r.stage_id}.{r.lock_output}" for r in self.model.rows[:i] if r.stage_id and r.lock_output]

    def _lock_combo(self, i: int, current: str) -> QComboBox:
        c = QComboBox()
        c.addItem("없음", "")
        for ref in self.lock_choices(i):
            c.addItem(ref, ref)
        if current and c.findData(current) < 0:          # project: 참조 등 목록 밖 값은 그대로 보존
            c.addItem(f"{current} (앞 단계 아님)", current)
        c.setCurrentIndex(max(0, c.findData(current)))
        c.setToolTip(self.lock_tooltip(i, current))
        c.currentIndexChanged.connect(self._widget_changed)
        return c

    def _refresh_lock_combos(self) -> None:
        """Stage ID·Lock 출력·순서가 바뀌면 Lock 참조 목록을 다시 채운다(고른 값 유지)."""
        was = self._loading
        self._loading = True
        try:
            for i, r in enumerate(self.model.rows):
                old = self.table.cellWidget(i, C_FROM)
                want = ["", *self.lock_choices(i)]
                have = [old.itemData(k) for k in range(old.count())] if isinstance(old, QComboBox) else None
                if have is not None and have[:len(want)] == want:
                    old.setToolTip(self.lock_tooltip(i, r.lock_from))
                    continue
                self.table.setCellWidget(i, C_FROM, self._lock_combo(i, r.lock_from))
        finally:
            self._loading = was

    def locked_keys(self, i: int) -> tuple[str, ...]:
        """행 i의 Lock 참조가 고정해 넘기는 키: 앞 Stage의 피팅 키, `project:` Lock 파일이면 그 파일의 keys
        (컴파일러 KEY_OVERLAP이 보는 키와 같다)."""
        r = self.model.rows[i]
        if r.lock_from.startswith("project:"):
            lock = self._project_lock(r.lock_from)
            return tuple(lock.keys) if lock is not None else ()
        src = next((x for x in self.model.rows[:i] if r.lock_from and f"{x.stage_id}.{x.lock_output}" == r.lock_from),
                   None)
        return tuple(src.material_keys) if src is not None else ()

    def _project_lock(self, ref: str):  # noqa: ANN202 - LockedMaterialSet | None
        """`project:<경로>#sha256=…` Lock 파일. 없거나 읽지 못하면 None(해시 검사는 컴파일러가 한다)."""
        import json
        from pathlib import Path

        from ap_pkg_matfit.domain.materials import LockedMaterialSet

        f = Path(self._app.project_root) / ref[len("project:"):].partition("#")[0]
        try:
            return LockedMaterialSet.from_json(json.loads(f.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001 - 표시·화면 검사는 보조
            return None

    def _lock_values(self, ref: str) -> dict[str, float]:
        """참조 Lock의 확정 값(있으면): project: 파일 또는 마지막 실행의 그 Stage locked_material.json."""
        import json
        from pathlib import Path

        from ap_pkg_matfit.domain.materials import LockedMaterialSet

        if ref.startswith("project:"):
            lock = self._project_lock(ref)
            return {k: v for k, v in lock.values.as_dict().items() if k in lock.keys} if lock is not None else {}
        files: list[Path] = []
        sid = ref.partition(".")[0]
        idx = next((k for k, x in enumerate(self.model.rows) if x.stage_id == sid), None)
        runs = Path(self._app.project_root) / "runs"
        if idx is not None and runs.is_dir():
            files = sorted(runs.glob(f"*/results/stage{idx + 1}/locked_material.json"), reverse=True)
        for f in files:
            try:
                lock = LockedMaterialSet.from_json(json.loads(f.read_text(encoding="utf-8")))
            except Exception:  # noqa: BLE001 - 표시는 보조
                continue
            if f"{lock.stage_id}.{lock.output_name}" == ref:
                return {k: v for k, v in lock.values.as_dict().items() if k in lock.keys}
        return {}

    @staticmethod
    def _ref_text(ref: str) -> str:
        """확정값 참조의 화면 표기: `project:<경로>#sha256=…` → 경로만(파일 식별값은 뺀다)."""
        return ref[len("project:"):].partition("#")[0] if ref.startswith("project:") else ref

    def lock_tooltip(self, i: int, ref: str) -> str:
        if not ref:
            return "앞 단계의 넘길 값을 고르면 그 피팅 변수를 확정값으로 고정해 받습니다(이 단계에서는 탐색하지 않음)."
        keys = self.locked_keys(i) if i < len(self.model.rows) else ()
        vals = self._lock_values(ref)
        if vals:
            body = ", ".join(f"{k} = {v:.6g}" for k, v in sorted(vals.items()))
            return f"앞 단계 확정값 {self._ref_text(ref)}(읽기 전용, 마지막 확정): {body}"
        if keys:
            return f"앞 단계 확정값 {self._ref_text(ref)}의 고정 변수(읽기 전용): {', '.join(keys)} — 값은 실행에서 앞 단계가 확정합니다."
        return f"앞 단계 확정값 {self._ref_text(ref)}"

    def lock_problems(self) -> dict[int, str]:
        """Lock 참조가 앞 Stage의 Lock 출력이 아닌 행 → 사유(컴파일러와 같은 규칙, `StageModel.lock_order_issues`)."""
        return self.model.lock_order_issues()

    def mark_lock_rows(self) -> dict[int, str]:
        """Lock 참조 순서 오류 행을 바로 빨갛게(행 바탕·Lock 참조 칸) + 사유 툴팁. 위로/아래로 옮겨 순서가 어긋나면
        그 자리에서 보인다. 계획 파일은 고치지 않는다(사용자가 순서나 참조를 바꾼다)."""
        bad = self.lock_problems()
        was = self._loading
        self._loading = True
        try:
            for i in range(self.table.rowCount()):
                why = bad.get(i, "")
                for c in range(self.table.columnCount()):
                    it = self.table.item(i, c)
                    if it is not None:
                        it.setData(Qt.BackgroundRole, BAD_ROW_BG if why else None)
                idc = self.table.item(i, C_ID)
                if idc is not None:
                    idc.setToolTip(why)
                combo = self.table.cellWidget(i, C_FROM)
                if combo is None:
                    continue
                had = bool(combo.property("lockProblem"))
                combo.setProperty("lockProblem", why)
                if why:
                    combo.setStyleSheet(f"QComboBox {{ color: {BAD_FG}; border: 1px solid {BAD_FG}; "
                                        "background: #fdecea; }")
                    combo.setToolTip(why)
                elif had:
                    combo.setStyleSheet("")
                    combo.setToolTip(self.lock_tooltip(i, self.model.rows[i].lock_from))
        finally:
            self._loading = was
        return bad

    def set_lock_from(self, i: int, ref: str) -> bool:
        """Lock 참조 콤보 선택(시험·캡처용 공개 진입점). 목록에 없으면 False."""
        c = self.table.cellWidget(i, C_FROM)
        k = c.findData(ref) if isinstance(c, QComboBox) else -1
        if k < 0:
            return False
        c.setCurrentIndex(k)
        return True

    def _mark_dirty(self) -> None:
        """편집 뒤: 버튼 옆 배지를 '저장 안 됨'으로(검증은 [저장]·[이 계획으로 실행] 때 자동)."""
        self._dirty = True
        self.verdict.setText("저장 안 된 변경")
        self.verdict.setToolTip("[저장]하면 바로 검사합니다. [이 계획으로 실행]도 먼저 저장·검사합니다.")
        theme.set_badge(self.verdict, "warning")

    # ---- 미리보기
    def _refresh_preview(self) -> None:
        rows = self.model.rows
        waves = self.model.waves() if rows else ()
        nodes: list[Node] = []
        for i, (r, w) in enumerate(zip(rows, waves)):
            same = sum(1 for x in waves if x == w) > 1
            sub = f"{test_label(r.test)} · {r.max_evaluations}회"
            nodes.append(Node(f"s{i}", f"{w + 1}번째 차례 · {r.stage_id or '?'}", sub + (" · 동시 실행" if same else ""),
                              column=2 * w))
            if r.lock_output:
                nodes.append(Node(f"lock{i}", "결과 확정" + (" (검토 후)" if r.lock_confirmation == "manual" else ""),
                                  r.lock_output, column=2 * w + 1))
        nodes.sort(key=lambda n: n.column)
        self.wave_chart.set_nodes(nodes)
        n_w = (max(waves) + 1) if waves else 0
        self.wave_label.setText(f"단계 {len(rows)}개 · 실행 차례 {n_w}개" if rows else "단계가 없습니다.")
        problems = self.model.issues()
        self.table.setToolTip("\n".join(f"행 {i + 1}: {m}" for i, m in problems))
        for i, r in enumerate(rows):
            if (test := self.table.cellWidget(i, C_TEST)) is not None:
                test.setToolTip(f"{r.test} · 목적함수 {r.objective} · 합격 기준 세트 {r.gate_profile} · 탐색 방법 {r.optimizer}")
        self.mark_lock_rows()
        self.refresh_speed()
        self.refresh_goal()
        if problems:
            self.message.setText("편집 중 문제: " + " / ".join(f"행 {i + 1} {m}" for i, m in problems[:3]))
            theme.set_tone(self.message, "warning")
        elif rows:
            self.message.setText(f"편집 중 문제 없음 · 실행 차례 {n_w}개(최종 판정은 [저장] 때 자동 검사)")
            theme.set_tone(self.message, "success")


__all__ = ["StagePage", "COLUMNS"]
