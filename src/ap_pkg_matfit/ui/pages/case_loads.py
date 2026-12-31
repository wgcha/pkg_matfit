"""케이스별 하중 표(2. 모델 > 시험 탭 > 케이스별 하중, 두 시험 같은 모양).

케이스(하중 조건) 하나 = 한 행: 속도·질량·종료 시간·Time step(DT2MS)을 고친 뒤 [하중 저장]으로 저장한다.
케이스 추가·삭제도 여기서 한다(3. 시험 케이스·데이터는 이 목록에 시험 데이터를 할당만 한다).

- [하중 추가]: 고른 행(없으면 첫 행)의 케이스를 `dataclasses.replace`로 복사한다(위치 조건·시험 레시피 연결·조건 참조
  그대로, 시험 데이터는 비움). 표가 비었으면 시험 종류 설명서(TestKind)의 기본 하중으로 새로 만든다.
- [예제 하중 추가](방법 화면, `example_btn` — 자리는 [하중 저장] 줄, `test_panel.load_tab_widgets`): 고른 조건의 예제 하중 케이스와
  예제 시험 데이터(가상 곡선)를 만든다(`ExampleLoadService.add`).
- [하중 삭제]: 고른 행 전부(확인창). 레시피 단계에서도 뺀다(`ProjectService.delete_case`).
- 일괄 편집: 열을 고르고 값을 넣어 고른 행(없으면 전체)의 칸을 한 번에 바꾼다(저장은 [하중 저장]).
- 방법 화면(`combo=True`): 조건("key · m")·PKG 칸 콤보(`CellCombo`) — 목록에서 고르면 바로, 키·휠로 옮기면 Enter·초점
  이동·잠시 멈춤 때 한 번 `assign_case`. 표를 다시 채울 때 칸 콤보를 다시 써 초점을 지킨다.
- Time step = 하중 키 `dt2ms`(*CONTROL_TIMESTEP DT2MS, s). 음수 = mass scaling. 비우면 지정 안 함(굽힘 덱 0,
  소형충격은 시험기 .k 값 그대로). 시험 레시피와 무관(다시 확정 불필요).
- 읽기 전용 칸: 질량은 케이스 하중에 `mass`가 없을 때, 속도는 연결 어댑터가 `auto_load`로 계산하는 시험일 때(계약
  stage27c-tape-tab.md §4.1). 이런 칸은 저장할 때 읽지 않는다.
- 저장은 사람이 고친 칸만 저장된 케이스에 얹는다: 도구(`case_set`)나 다른 창이 그사이 바꾼 하중을 표의 옛 값으로 되돌리지 않는다.
- 케이스마다 방식을 고르는 시험(`modes=True`, 압축: 준정적·충격, `RecipeLink.per_case_test`): 시편 칸 다음에 "방식" 칸 콤보가
  하나 더 생기고 추가 줄의 [방식 ▾](`new_test`)가 보인다. 칸을 바꾸면 `ProjectService.set_case_test`(데이터가 붙은 케이스는 거절
  글). 질량 칸은 그 행 시험의 기본 하중에 질량이 있을 때만 열린다(`TestKind.load_defaults`). 행마다 말풍선은 시험의 가로축
  (`TestKind.x_axis`)별 글(`mode_tips`)이다. 이 칸이 없는 표(굽힘·CHIT·테이프)는 그대로다.
"""
from __future__ import annotations

import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any, Callable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.case_names import assigned_name, mentions, next_case_id
from ap_pkg_matfit.application.example_loads import filled_text
from ap_pkg_matfit.application.first_specimens import NEW_PACKAGE
from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS, assign_needs_confirm, link_for
from ap_pkg_matfit.domain.errors import ErrorCode, Issue, MatfitError
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.domain.tests import DT2MS_KEY
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.combo_model import josa
from ap_pkg_matfit.ui.pages.test_panel import CellCombo, ElideCombo, FitTable, ask

G_PER_TON = 1.0e6                 # 질량 칸은 g으로 보이고 받는다. 케이스·덱에는 ton(해석 단위계)으로 저장
COLUMNS = ("케이스", "시험", "속도 [mm/s]", "질량 [g]", "종료 시간 [s]", "Time step [s]")
COL = {"velocity": 2, "mass": 3, "end_time": 4, DT2MS_KEY: 5}
# 방법·조합 화면(단계 18 E): 조건(m:key)·PKG 콤보 칸(바꾸면 바로 `assign_case`)
COMBO_COLUMNS = ("케이스", "조건", "PKG", "속도 [mm/s]", "질량 [g]", "종료 시간 [s]", "Time step [s]")
COMBO_COL = {"velocity": 3, "mass": 4, "end_time": 5, DT2MS_KEY: 6}
C_CASE, C_COND, C_PKG = 0, 1, 2
C_MODE = 3                        # 케이스마다 방식을 고르는 표(`modes=True`)의 방식 칸. 그 뒤 숫자 열은 하나씩 밀린다
MODE_HEAD = "방식"
# 표 머리글(7열을 1280 폭 왼쪽 카드에 가로 스크롤 없이: 숫자 열은 두 줄) · 열 폭 상한(칸 콤보 열, 숫자 열은 두 줄 머리글
# 폭까지 좁혀 조건 칸("front · bend_std")·케이스 칸을 넓힌다. 긴 케이스 ID는 툴팁)
COMBO_HEADS = ("케이스", "조건", "PKG", "속도\n[mm/s]", "질량\n[g]", "종료\n시간 [s]", "Time\nstep [s]")
# 종료 시간 상한은 CHIT 값("0.00026")까지(값은 툴팁에도). 마지막 열(Time step) 머리글이 모자라면 FitTable이 여유 있는 열에서 덜어낸다
COMBO_CAPS = {0: 104, C_COND: 128, C_PKG: 72, 3: 68, 4: 56, 5: 84}
NO_CONDITION = "-"
BULK_KEYS = (("velocity", "속도 [mm/s]"), ("mass", "질량 [g]"), ("end_time", "종료 시간 [s]"),
             (DT2MS_KEY, "Time step [s]"))
LOAD_LABELS = {key: label.partition(" [")[0] for key, label in BULK_KEYS}      # 고치는 하중 칸 → 이름
LOAD_HEADS = dict(BULK_KEYS)                                                     # 하중 칸 → 단위를 붙인 이름(오류 글)
TIMESTEP_TIP = ("Time step(DT2MS, *CONTROL_TIMESTEP) [s]. 음수면 mass scaling: 시간 간격이 |값|×TSSFAC보다 작은 요소에만 "
                "질량을 더해 그 간격을 지킵니다. 비우면 지정 안 함(굽힘 0 = 끔, 소형충격은 시험기 .k 값 그대로).")
RENAME_TIP = "두 번 누르면 이름을 바꿀 수 있습니다."
TIMESTEP_OFF_TIP = "이 시험은 Time step(DT2MS)을 덱에 넣지 않습니다."
VELOCITY_AUTO_TIP = "끝 변위와 종료 시간에서 계산합니다"
MASS_TIP = "충격체 질량 [g]. 해석(덱)에는 ton으로 바꿔 넣습니다(1 g = 1e-6 ton)."
_log = logging.getLogger(__name__)


def condition_text(condition_id: str | None) -> str:
    """조건 칸 글: 굽힘 조건 `m:key` → "key · m"(좁은 칸에서도 조건 키가 먼저 보이게), CHIT 조건(방법 ID)은 그대로."""
    if not condition_id:
        return NO_CONDITION
    m, sep, key = condition_id.partition(":")
    return f"{key} · {m}" if sep and key else condition_id


def _condition_name(condition_id: str | None) -> str:
    """새 케이스 이름에 쓰는 조건 이름: 굽힘 `m:key` → key, CHIT은 방법 ID."""
    return (condition_id or "").partition(":")[2] or condition_id or ""


def _num(text: str) -> float:
    try:
        return float(text)
    except ValueError:
        return float("nan")


def _fmt(v: float) -> str:
    return f"{v:g}"


def _timestep_editable(test_id: str) -> bool:
    return bool(getattr(TEST_KINDS.get(test_id), "mass_scaling", False))


def _velocity_auto(case: Any) -> bool:
    """속도를 연결 어댑터가 계산하는 케이스인가(`RecipeLink.auto_velocity`)."""
    link = link_for(case)
    return link is not None and link.auto_velocity


def _load_state(case: Any) -> tuple[dict[str, float], bool]:
    return dict(case.load), bool(case.end_time_manual)


def _with_edits(case: Any, edits: Mapping[str, float | None]) -> Any:
    """케이스에 고친 칸(`CaseLoadTable._edits`)만 얹은 사본. 종료 시간을 비우면 자동, Time step을 비우면 지정 안 함."""
    load, manual = _load_state(case)
    for key, value in edits.items():
        if key == "end_time":
            manual = value is not None
        if value is not None:
            load[key] = value
        elif key == DT2MS_KEY:
            load.pop(key, None)
        elif key != "end_time":
            load[key] = math.nan
    return replace(case, load=tuple(sorted(load.items())), end_time_manual=manual)


def _load_issues(case: Any, auto: bool, edits: Mapping[str, float | None] | None = None,
                 typed: Mapping[str, str] | None = None) -> list[tuple[str, str]]:
    """저장할 하중의 잘못된 칸 (하중 키, 까닭), 칸 순서. `auto` = 속도를 프로그램이 계산하는 시험(속도는 사람이 고칠 수 없어 보지
    않는다). `edits` = 표에서 고친 칸(빈 칸 None, 숫자 아님 NaN — 둘을 가른다), `typed` = 넣은 글(까닭에 그대로 보인다)."""
    load, manual = _load_state(case)
    edits, typed = edits or {}, typed or {}
    out: list[tuple[str, str]] = []

    def check(key: str, positive: bool, empty: str, note: str = "") -> None:
        v = load.get(key, math.nan)
        text = typed.get(key, "")
        if math.isnan(v):
            why = empty if (key in edits and edits[key] is None) or not text else f"숫자여야 합니다(넣은 글 '{text}'{note})"
        elif math.isinf(v):
            why = f"유한한 숫자여야 합니다(넣은 글 '{text}')" if text else "유한한 숫자여야 합니다"
        elif positive and v <= 0:
            why = f"0보다 큰 숫자여야 합니다(넣은 값 {text or _fmt(v * (G_PER_TON if key == 'mass' else 1.0))})"
        else:
            return
        out.append((key, why))
    if not auto:
        check("velocity", True, "비었습니다(꼭 넣어야 합니다)")
    if "mass" in load:
        check("mass", True, "비었습니다(이 케이스는 꼭 넣어야 합니다)")
    if manual:
        check("end_time", True, "비었습니다(비우면 자동)")
    if DT2MS_KEY in load:
        check(DT2MS_KEY, False, "비었습니다(비우면 지정 안 함)", " — 음수 = 질량 스케일링(mass scaling)")
    return out


def _issues_text(case_id: str, issues: Sequence[tuple[str, str]]) -> str:
    """"케이스 cyl_i1 · 질량 [g]: 비었습니다 …" — 어느 케이스의 어느 칸인지 먼저."""
    return " · ".join(f"케이스 {case_id}의 {LOAD_HEADS[key]}: {why}" for key, why in issues)


def _check_load(case: Any, auto: bool) -> None:
    """저장할 하중 검사(`_load_issues`, 무한대·숫자 아님도 막는다). 잘못된 칸이 있으면 INVALID_INPUT(경로 = load.<칸>)."""
    issues = _load_issues(case, auto)
    if issues:
        raise MatfitError(ErrorCode.INVALID_INPUT, _issues_text(case.case_id, issues),
                          issues=tuple(Issue(ErrorCode.INVALID_INPUT, f"load.{k}", why) for k, why in issues))


def _both_changed(shown: Any, fresh: Any, new: Any, edits: Mapping[str, float | None]) -> list[str]:
    """표에서 고친 칸 중 표를 읽은 뒤 다른 곳에서도 다르게 바꾼 칸의 이름(자동으로 다시 계산된 종료 시간은 빼고)."""
    (old, _m), (now, manual), (mine, _n) = map(_load_state, (shown, fresh, new))
    return [LOAD_LABELS[k] for k in edits if now.get(k) not in (old.get(k), mine.get(k)) and (k != "end_time" or manual)]


class CaseLoadTable(QWidget):
    """케이스별 하중 표(속도·질량·종료 시간·Time step 편집). `keep`으로 보일 케이스를 고른다.

    종료 시간은 기본이 자동(시험 데이터 끝점으로 계산)이고, 값을 넣으면 그 값으로 고정한다(`end_time_manual`:
    데이터 등록·하중 저장·시험 레시피 연결 때 다시 계산하지 않음). 칸을 비우면 자동으로 돌아간다.
    `attach(app, tests)`를 부르면 [하중 추가]·[하중 삭제]가 보인다(없으면 편집 표만)."""
    edited = Signal()
    cases_changed = Signal(str)          # 케이스를 추가·삭제함(인자 = 고를 케이스 ID, 없으면 "")
    notice = Signal(str, str)            # 안내 한 줄(글, 색: success·warning·danger·neutral)
    END_TIP_AUTO = "자동: 시험 데이터 끝점으로 계산합니다. 값을 넣으면 그 값으로 고정합니다."
    END_TIP_MANUAL = "직접 정한 값(데이터 등록·시험 레시피 반영 때 다시 계산하지 않음). 칸을 비우면 자동으로 돌아갑니다."

    materials_filled = Signal()          # [예제 하중 추가]가 재료 표의 빈칸에 시작값을 넣음(시편 설계 탭을 다시 읽게)
    assigned = Signal(str)               # 조건·PKG 칸이나 이름을 바꿔 케이스를 저장함(방법 화면, 인자 = 케이스 ID)
    case_renamed = Signal(str, str)      # 케이스 이름을 바꿔 저장함(옛 이름, 새 이름). `assigned`보다 먼저 낸다

    def __init__(self, keep: Callable[[Any], bool] = lambda _c: True, parent: QWidget | None = None,
                 combo: bool = False, noun: str = "PKG", modes: bool = False) -> None:
        super().__init__(parent)
        self.noun = noun                     # 방법 화면에서 시험 대상을 부르는 말(테이프는 "시편")
        self._keep = keep
        self._loading = False
        self._app: Any = None
        self._tests: tuple[str, ...] = ()
        self.combo = combo                   # 방법·조합 화면(조건·PKG 칸)
        self.modes = modes and combo         # 케이스마다 방식(같은 탭의 시험)을 고르는 칸
        self.col = dict(COMBO_COL if combo else COL)
        if self.modes:
            self.col = {k: v + 1 for k, v in self.col.items()}
        # 방식 칸이 있는 표의 행 말풍선: 시험 가로축("displacement"·"time") → {하중 칸: 글}. 종료 시간 글은 자동일 때의 글이다
        self.mode_tips: Mapping[str, Mapping[str, str]] = {}
        self._marked: dict[tuple[str, str], str] = {}    # 저장 전 검사로 빨갛게 한 칸 (케이스, 하중 키) → 원래 말풍선
        self._kind = ""                      # 방법 화면: 연결 종류(굽힘 "bend")
        self._conditions: Callable[[], list[tuple[str, str]]] = lambda: []      # (조건 ID, 글)
        self._packages: Callable[[str], tuple[str, ...]] = lambda _cond: ()     # 조건 ID → 그 방법 적용 PKG
        self._default_condition: Callable[[], str | None] = lambda: None
        self._spec_pkg: dict[str, str] = {}
        self.cases: list[Any] = []
        self._shown: list[dict[int, str]] = []        # 행마다 불러온 글(사람이 고친 칸 판정)
        self._names: dict[str, str] = {}              # 이름을 바꿔 저장했지만 표에는 아직 옛 이름인 케이스 → 새 이름
        self.confirm: Callable[[str], bool] = lambda text: ask(self, "하중(케이스) 삭제", text)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        # ---- 추가·삭제(attach 뒤에만 보인다)
        self.new_id = QLineEdit()
        self.new_id.setPlaceholderText("새 케이스 ID (비우면 자동)")
        self.new_test = QComboBox()
        self.new_cond = ElideCombo()             # 방법 화면: 새 케이스 조건(기본 = 지금 방법 첫 조건)
        self.new_cond.set_hint("새 하중 케이스의 위치 조건(조건 · 시험 레시피)")
        self.new_pkg = ElideCombo()              # 방법 화면: 새 케이스 PKG(그 방법의 적용 PKG)
        self.new_pkg.set_hint(f"새 하중 케이스의 {noun}(조건의 시험 레시피가 적용된 {noun})")
        for w in (self.new_cond, self.new_pkg):
            w.setVisible(combo)
            w.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            w.setMinimumContentsLength(9)
        self.add_btn = QPushButton("하중 추가")
        self.add_btn.setToolTip("고른 행의 케이스(위치 조건·시험 레시피 연결)를 복사해 새 하중 케이스를 만듭니다. 시험 데이터는 "
                                "비어 있으니 3. 시험 케이스·데이터에서 할당하세요. 표가 비었으면 기본 하중으로 만듭니다.")
        self.delete_btn = QPushButton("하중 삭제")
        self.delete_btn.setToolTip("고른 행의 케이스를 삭제합니다(여러 행 가능, 해석 계획의 단계에서도 뺍니다).")
        self.example_btn = QPushButton("예제 하중 추가")
        self.example_btn.setToolTip("기능을 시험해 볼 하중 케이스와 가상 시험 데이터를 만듭니다(위에서 고른 조건의 시험, 확정한 "
                                    f"{noun}만). 실제 시험값이 아닙니다.")
        self.example_btn.setVisible(False)
        self.edit_row = QWidget()
        er = QHBoxLayout(self.edit_row)
        er.setContentsMargins(0, 0, 0, 0)
        er.setSpacing(6)
        er.addWidget(self.new_id, 1)
        er.addWidget(self.new_test)
        er.addWidget(self.new_cond)
        er.addWidget(self.new_pkg)
        er.addWidget(self.add_btn)
        er.addWidget(self.delete_btn)
        self.edit_row.setVisible(False)
        # ---- 표
        if combo:      # 방법 화면은 7열: 두 줄 머리글 + 열 폭 상한(1280 폭 왼쪽 카드에 가로 스크롤 없이)
            heads = [noun if i == C_PKG else h for i, h in enumerate(COMBO_HEADS)]
            if self.modes:
                heads.insert(C_MODE, MODE_HEAD)
            self.table = FitTable(heads, "케이스가 없습니다. [하중 추가]로 만드세요.")
            self.table.set_caps(COMBO_CAPS, grow=C_CASE)
            self.table.setTextElideMode(Qt.ElideMiddle)      # 좁은 칸에서도 이름 끝의 PKG가 보이게(front_…mple)
        else:
            self.table = theme.Table(list(COLUMNS), "케이스가 없습니다. [하중 추가]로 만드세요.")
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                   | QAbstractItemView.AnyKeyPressed)
        head = self.table.horizontalHeaderItem(self.col[DT2MS_KEY])
        if head is not None:
            head.setToolTip(TIMESTEP_TIP)
        # ---- 일괄 편집
        self.bulk_key = QComboBox()
        for key, label in BULK_KEYS:
            self.bulk_key.addItem(label, key)
        self.bulk_value = QLineEdit()
        self.bulk_value.setPlaceholderText("값 (비우면 자동·지정 안 함)")
        self.bulk_btn = QPushButton("선택 행에 적용")
        self.bulk_btn.setToolTip("고른 행(없으면 전체)의 그 열을 이 값으로 바꿉니다. 저장은 [하중 저장]으로 합니다.")
        bulk = QHBoxLayout()
        bulk.setSpacing(6)
        bulk.addWidget(QLabel("일괄 편집"))
        bulk.addWidget(self.bulk_key)
        bulk.addWidget(self.bulk_value, 1)
        bulk.addWidget(self.bulk_btn)
        # 표 아래 설명은 굽힘·소형충격 글이다. 다른 시험의 패널은 `hint.setText`로 바꾼다
        hint = self.hint = QLabel("속도·질량·Time step은 케이스별 하중 조건입니다(시험 레시피와 무관, 다시 확정 불필요). 질량은 g으로 "
                                  "넣고 해석에는 ton으로 들어갑니다. Time step은 "
                                  "DT2MS로, 음수면 mass scaling이 걸립니다(비우면 굽힘 0, 소형충격은 시험기 .k 값). 종료 시간은 시험 "
                                  "데이터가 있으면 저장할 때 끝점으로 다시 계산합니다(굽힘 δ_end / v, 충격 시험 시간폭 + gap / v0). "
                                  "종료 시간에 값을 넣으면 그 값으로 고정하고, 비우면 자동으로 돌아갑니다.")
        hint.setWordWrap(True)
        theme.muted(hint)
        lay.addWidget(self.edit_row)
        lay.addWidget(self.table, 1)
        lay.addLayout(bulk)
        lay.addWidget(hint)
        self.table.itemChanged.connect(self._item_changed)
        if self.modes:                   # 고른 행의 방식을 추가 줄 [방식 ▾]에도(그 행을 복사하면 같은 방식)
            self.table.itemSelectionChanged.connect(self._follow_mode)
            self.new_test.setToolTip("새 하중 케이스의 방식(시험)입니다. 고른 행이 있으면 그 행의 방식으로 바뀝니다.")
        self.add_btn.clicked.connect(lambda: self.add_load_case())
        self.delete_btn.clicked.connect(lambda: self.delete_selected())
        self.example_btn.clicked.connect(lambda: self.add_examples())
        self.bulk_btn.clicked.connect(lambda: self.bulk_apply())
        self.new_cond.currentIndexChanged.connect(lambda _i: self._fill_new_pkg())

    # ---------------------------------------------------------------- 연결
    def attach(self, app: Any, tests: tuple[str, ...]) -> None:
        """[하중 추가]·[하중 삭제]를 켠다. tests = 새 케이스에 쓸 수 있는 시험 ID(이 탭의 시험, 첫 값이 기본)."""
        self._app = app
        self._tests = tuple(tests)
        self.new_test.clear()
        for tid, label in self._mode_labels():
            self.new_test.addItem(label, tid)
            self.new_test.setItemData(self.new_test.count() - 1, self._full_label(tid), Qt.ToolTipRole)
        self.new_test.setVisible(len(self._tests) > 1 and (self.modes or not self.combo))
        self.edit_row.setVisible(bool(self._tests))

    def attach_combo(self, kind: str, conditions: Callable[[], list[tuple[str, str]]],
                     packages: Callable[[str], tuple[str, ...]], default_condition: Callable[[], str | None]) -> None:
        """방법 화면: 조건 목록(이 탭 모든 방법의 `m:key`), 조건 → 적용 PKG, 기본 조건(지금 방법 첫 조건)."""
        self._kind = kind
        self._conditions, self._packages, self._default_condition = conditions, packages, default_condition
        self.example_btn.setVisible(getattr(self._app, "example_loads", None) is not None)
        self.refresh_new_row()

    def refresh_new_row(self) -> None:
        """추가 줄의 [조건 ▾]·[PKG ▾]를 다시 채운다(기본 = 지금 방법 첫 조건)."""
        if not self.combo:
            return
        keep = self.new_cond.currentData()
        want = self._default_condition()
        self.new_cond.blockSignals(True)
        self.new_cond.clear()
        for cid, text in self._conditions():
            self.new_cond.addItem(text, cid)
        i = self.new_cond.findData(want) if want else -1
        if i < 0 and keep:
            i = self.new_cond.findData(keep)
        self.new_cond.setCurrentIndex(max(i, 0) if self.new_cond.count() else -1)
        self.new_cond.blockSignals(False)
        self.new_cond.sync_tip()
        self._fill_new_pkg()

    def _fill_new_pkg(self) -> None:
        keep = self.new_pkg.currentData()
        cond = self.new_cond.currentData()
        self.new_pkg.clear()
        for p in (self._packages(cond) if cond else ()):
            self.new_pkg.addItem(p, p)
        i = self.new_pkg.findData(keep)
        if i >= 0:
            self.new_pkg.setCurrentIndex(i)

    def _end_tip(self, text: str, manual: bool, case: Any = None) -> str:
        """종료 시간 칸 툴팁: 값(좁은 열에서 잘려도 보이게) + 자동·직접 안내(방식 칸이 있는 표는 그 행 방식의 자동 글)."""
        auto = self._row_tip(case, "end_time") or self.END_TIP_AUTO
        return (f"{text} s — " if text else "") + (self.END_TIP_MANUAL if manual else auto)

    def _row_tip(self, case: Any, key: str) -> str:
        """방식 칸이 있는 표에서 그 행 시험(가로축)의 하중 칸 말풍선. 없으면 빈 글."""
        k = TEST_KINDS.get(case.test_id) if case is not None and self.modes else None
        return self.mode_tips.get(k.x_axis, {}).get(key, "") if k is not None else ""

    def _mass_on(self, case: Any) -> bool:
        """질량 칸을 고칠 수 있는가: 방식 칸이 있는 표는 그 시험의 기본 하중에 질량이 있을 때(충격), 아니면 케이스 하중에
        질량이 있을 때."""
        if self.modes:
            k = TEST_KINDS.get(case.test_id)
            return k is not None and "mass" in dict(k.load_defaults)
        return "mass" in dict(case.load)

    def _item_changed(self, it: object = None) -> None:
        if self._loading:
            return
        if isinstance(it, QTableWidgetItem) and it.column() == C_CASE:
            if it.row() < len(self.cases) and it.text().strip() != self.cases[it.row()].case_id:      # 편집 칸이 닫힌 뒤에 다시 채운다
                QTimer.singleShot(0, self, lambda old=self.cases[it.row()].case_id, new=it.text().strip(): self.rename_case(old, new))
            return
        if isinstance(it, QTableWidgetItem) and it.data(theme.FAIL_ROLE) and it.row() < len(self.cases):
            key = next((k for k, c in self.col.items() if c == it.column()), None)     # 빨간 칸을 고치기 시작했다
            if key is not None:
                self.clear_marks((self.cases[it.row()].case_id, key))
        if isinstance(it, QTableWidgetItem) and it.column() == self.col["end_time"]:
            r, text = it.row(), it.text().strip()       # 고친 값도 툴팁에(새로 넣은 값 = 직접 정한 값)
            was = r < len(self.cases) and bool(getattr(self.cases[r], "end_time_manual", False))
            shown = self._shown[r].get(it.column(), "") if r < len(self._shown) else None
            self._loading = True
            try:
                it.setToolTip(self._end_tip(text, bool(text) and (was or text != shown),
                                            self.cases[r] if r < len(self.cases) else None))
            finally:
                self._loading = False
        self.edited.emit()

    def load(self, cases) -> None:  # noqa: ANN001
        """표를 케이스로 채운다. 방법 화면의 조건·PKG 칸 콤보는 있던 것을 다시 쓰고 내용만 바꾼다(초점·열린 목록 유지),
        칸 콤보에 초점이 있었으면 같은 케이스의 같은 칸으로 초점을 옮긴다(행이 밀렸을 때). 키·휠로 옮겨 두고 아직 정하지
        않은 칸은 먼저 정한다(`commit_pending`: 다시 채우면 칸이 저장값으로 돌아가 옮긴 값을 잃는다) — 그때 저장했으면
        넘겨받은 목록 대신 저장본을 읽어 채운다."""
        if self.commit_pending() and self._app is not None:
            cases = self._app.project_service.load().cases
        self._marked.clear()                             # 칸을 새로 만든다(빨간 칸 표시는 다음 저장 검사가 다시 단다)
        self._loading = True
        focus = self._focused_cell() if self.combo else None
        focus = focus and (self._now(focus[0]), focus[1])
        if self.combo:
            self._read_specimens()
        try:
            self.cases = [c for c in cases if self._keep(c)]
            self._names.clear()
            self._shown = []
            t = self.table
            t.setRowCount(len(self.cases))
            for r, c in enumerate(self.cases):
                ld = dict(c.load)
                end = f"{ld.get('end_time', 0.0):.4g}"
                ts = _fmt(ld[DT2MS_KEY]) if DT2MS_KEY in ld else ""
                mass = _fmt(ld["mass"] * G_PER_TON) if "mass" in ld else ""
                vel = _fmt(ld["velocity"]) if "velocity" in ld else ""
                self._shown.append({self.col["velocity"]: vel, self.col["mass"]: mass, self.col["end_time"]: end,
                                    self.col[DT2MS_KEY]: ts})
                vals = ((c.case_id, "", "", vel, mass, end, ts)          # 조건·PKG = 칸 콤보(글은 콤보가 보인다)
                        if self.combo else (c.case_id, c.test_id, vel, mass, end, ts))
                if self.modes:
                    vals = (*vals[:C_MODE], "", *vals[C_MODE:])            # 방식 = 칸 콤보
                ts_ok, vel_auto, mass_on = _timestep_editable(c.test_id), _velocity_auto(c), self._mass_on(c)
                fixed = (*(() if self._renamer else (C_CASE,)), *(self._cell_cols() if self.combo else (1,)))
                for col, v in enumerate(vals):
                    it = QTableWidgetItem(v)
                    if col in fixed or (col == self.col["mass"] and not mass_on) \
                            or (col == self.col["velocity"] and vel_auto) or (col == self.col[DT2MS_KEY] and not ts_ok):
                        it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                    if col == self.col["end_time"]:
                        manual = bool(getattr(c, "end_time_manual", False))
                        it.setToolTip(self._end_tip(end, manual, c))
                        font = it.font()
                        font.setBold(manual)
                        it.setFont(font)
                    if col == self.col[DT2MS_KEY]:
                        it.setToolTip(self._row_tip(c, DT2MS_KEY) or (TIMESTEP_TIP if ts_ok else TIMESTEP_OFF_TIP))
                    if col == self.col["mass"] and (mass_on or (self.modes and "mass" in ld)):
                        it.setToolTip(self._row_tip(c, "mass") or MASS_TIP)
                        if not mass_on:                       # 쓰지 않는 방식에 남은 값(다른 방식으로 바꿀 때 되살린다)
                            it.setForeground(QColor(theme.TEXT_MUTED))
                    if col == self.col["velocity"] and (vel_auto or self._row_tip(c, "velocity")):
                        it.setToolTip(VELOCITY_AUTO_TIP if vel_auto else self._row_tip(c, "velocity"))
                    if col == C_CASE:
                        it.setToolTip(c.case_id + (f"\n{RENAME_TIP}" if self._renamer else ""))
                    t.setItem(r, col, it)
                if self.combo:
                    self._combo_cells(r, c)
                if self.modes:
                    self._mode_cell(r, c)
        finally:
            self._loading = False
        if focus is not None:
            self._restore_focus(*focus)
        self.delete_btn.setEnabled(bool(self.cases))
        self.refresh_new_row()

    @property
    def _renamer(self) -> Any:
        """케이스 이름을 바꾸는 서비스(방법 화면만, 없으면 None)."""
        return getattr(self._app, "specimens", None) if self.combo else None

    def _cell_cols(self) -> tuple[int, ...]:
        """칸 콤보 열: 조건·대상(+ 방식)."""
        return (C_COND, C_PKG, C_MODE) if self.modes else (C_COND, C_PKG)

    def _focused_cell(self) -> tuple[str, int] | None:
        """초점이 있는 칸 콤보의 (케이스 ID, 열). 없으면 None."""
        w = QApplication.focusWidget()
        for r in range(min(self.table.rowCount(), len(self.cases))):
            for col in self._cell_cols():
                if w is not None and w is self.table.cellWidget(r, col):
                    return self.cases[r].case_id, col
        return None

    def _restore_focus(self, case_id: str, col: int) -> None:
        r = next((i for i, c in enumerate(self.cases) if c.case_id == case_id), -1)
        w = self.table.cellWidget(r, col) if r >= 0 else None
        if w is not None and not w.hasFocus():
            w.setFocus(Qt.OtherFocusReason)

    # ---------------------------------------------------------------- 방법 화면: 조건·PKG 칸
    def _case_package(self, case: Any) -> str | None:
        return self._spec_pkg.get(case.specimen_id)

    def _read_specimens(self) -> None:
        """시편 → PKG(조건·PKG 칸, load마다 한 번 읽는다)."""
        try:
            m = self._app.project_service.load() if self._app is not None else None
        except Exception:  # noqa: BLE001 - 표시는 보조
            m = None
        self._spec_pkg = {sp.specimen_id: sp.package_id for sp in m.specimens} if m is not None else {}

    def _linkable(self, case: Any) -> bool:
        k = TEST_KINDS.get(case.test_id)
        return bool(self._kind) and k is not None and k.recipe_link == self._kind

    def _cell_combo(self, r: int, col: int) -> CellCombo:
        """(r, col) 칸 콤보: 있으면 그것(내용만 바꾼다 — 초점·열린 목록 유지), 없으면 새로 만들어 단다."""
        w = self.table.cellWidget(r, col)
        if isinstance(w, CellCombo):
            return w
        w = CellCombo()
        w.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        w.setMinimumContentsLength(8 if col == C_COND else 4 if self.modes and col == C_MODE else 5)
        w.case_id = ""                                   # 이 칸의 케이스(행이 밀려도 콤보가 안다)
        w.committed.connect(lambda w=w, col=col: self._cell_changed(w.case_id, col))
        self.table.setCellWidget(r, col, w)
        return w

    def _combo_cells(self, r: int, case: Any) -> None:
        """조건 칸 = 이 탭 모든 방법의 조건 콤보("key · m", CHIT는 방법 ID), PKG 칸 = 그 조건 방법의 적용 PKG 콤보. 목록에서
        고르면 바로, 키·휠로 옮기면 Enter·초점 나감·잠시 멈춤 때 한 번 `assign_case`(`CellCombo`)."""
        cond = self._cell_combo(r, C_COND)
        pkg = self._cell_combo(r, C_PKG)
        cond.case_id = pkg.case_id = case.case_id
        conds = self._conditions() if self._linkable(case) else []
        cond.blockSignals(True)
        cond.clear()
        if not case.condition_id or case.condition_id not in [cid for cid, _t in conds]:
            cond.addItem(condition_text(case.condition_id), case.condition_id)
        for cid, text in conds:
            cond.addItem(text, cid)
        cond.setCurrentIndex(max(cond.findData(case.condition_id), 0))
        cond.blockSignals(False)
        cond.pending = False
        cur_p = self._case_package(case)
        self._fill_pkg_combo(pkg, case.condition_id, cur_p)
        pkg.pending = False
        ok = self._linkable(case) and bool(conds)
        cond.setEnabled(ok)
        pkg.setEnabled(ok and bool(case.condition_id))
        n = self.noun
        tip = (f"조건(조건 · 시험 레시피)을 바꾸면 그 조건 값을 이 케이스에 쓰고, 확정된 {n}이면 확정 모델을 바로 반영합니다(화살표로 "
               "옮기면 Enter·다른 칸으로 옮길 때 저장)." if ok else "이 시험은 시험 레시피 조건을 쓰지 않습니다.")
        cond.set_hint(tip)
        spec = n if n == "시편" else f"{n} 시편"
        pkg.set_hint(f"{josa(n, '을/를')} 바꾸면 그 {spec}으로 옮기고, 확정된 {n}이면 확정 모델을 바로 반영합니다(화살표로 옮기면 "
                     "Enter·다른 칸으로 옮길 때 저장)." if ok else tip)

    # ---------------------------------------------------------------- 방식 칸(modes)
    def _mode_cell(self, r: int, case: Any) -> None:
        """방식 칸 = 이 탭에서 고를 수 있는 시험(설명서 이름) 콤보. 바꾸면 `set_case_test`(목록에서 고르면 바로, 키·휠은
        `CellCombo` 규칙). 시험 데이터가 붙은 케이스도 칸은 열어 두고 바꾸면 거절 글을 보인다(왜 안 되는지 알 수 있게)."""
        w = self._cell_combo(r, C_MODE)
        w.case_id = case.case_id
        w.blockSignals(True)
        w.clear()
        for tid, label in self._mode_labels():
            w.addItem(label, tid)
        if w.findData(case.test_id) < 0:
            w.addItem(case.test_id, case.test_id)
        w.setCurrentIndex(w.findData(case.test_id))
        w.blockSignals(False)
        w.pending = False
        tip = ("시험 데이터가 붙어 있어 방식을 바꿀 수 없습니다(데이터의 가로축이 방식마다 다릅니다) — [하중 추가]로 새 케이스를 "
               "만드세요." if case.dataset_id else
               "이 케이스의 방식입니다. 바꾸면 속도·종료 시간은 그 방식의 처음 값으로 돌아가고 질량·Time step은 남습니다(시험 "
               "레시피 확정은 그대로).")
        w.set_hint(f"{self._full_label(case.test_id)} — {tip}")

    def _mode_labels(self) -> list[tuple[str, str]]:
        """(시험 ID, 보일 이름). 방식 표(`modes`)는 모든 이름에 같은 낱말(탭 이름, 예: 준정적 압축·충격 압축의 '압축')을
        빼고 짧게 보인다 — 좁은 왼쪽 카드에서 칸이 잘리지 않게. 온전한 이름은 툴팁. 다른 표는 설명서 이름 그대로."""
        names = [self._full_label(t) for t in self._tests]
        if not self.modes or len(names) < 2:
            return list(zip(self._tests, names))
        common = set.intersection(*(set(n.split()) for n in names))
        short = [" ".join(w for w in n.split() if w not in common) or n for n in names]
        return list(zip(self._tests, short))

    @staticmethod
    def _full_label(test_id: str) -> str:
        k = TEST_KINDS.get(test_id)
        return k.label if k is not None else test_id

    def _follow_mode(self) -> None:
        rows = self.selected_rows()
        if rows and not self._loading:
            i = self.new_test.findData(self.cases[rows[0]].test_id)
            if i >= 0:
                self.new_test.setCurrentIndex(i)

    def _set_mode(self, case_id: str, test_id: Any, reload: bool = False) -> bool:
        """케이스 방식 바꾸기(`ProjectService.set_case_test`). 먼저 서비스와 같은 판정(`check_case_test`)으로 거절될 바꾸기
        (시험 데이터가 붙은 케이스 등)인지 보고, 거절이면 글을 보이고 칸을 저장값으로 돌린 뒤 아무것도 저장하지 않는다(고치던
        하중 글자는 칸에 남는다). 받을 바꾸기면 저장 안 한 하중 편집을 먼저 저장한다(그 행의 속도·종료 시간이 새 방식의 값으로
        잘못 들어가지 않게). 바꿨으면 True(안내 줄도). 거절·실패면 글을 보이고 칸을 저장값으로 돌린다."""
        r = self._row_of(case_id)
        case = self.cases[r] if r >= 0 else None
        if case is None or not test_id or test_id == case.test_id or self._app is None:
            return False
        from ap_pkg_matfit.ui.view_models import describe_error
        svc = self._app.project_service
        try:
            svc.check_case_test(case_id, str(test_id))
        except Exception as e:  # noqa: BLE001
            self.notice.emit(describe_error(e), "danger")
            self._reload_keep_typed()
            return False
        ok = self._flush()
        if ok:
            try:
                svc.set_case_test(case_id, str(test_id))
            except Exception as e:  # noqa: BLE001
                self.notice.emit(describe_error(e), "danger")
                ok = False
        if reload or not ok:
            self._reload_keep_typed()
        if not ok:
            return False
        k = TEST_KINDS.get(str(test_id))
        notes = " ".join(n for n in (getattr(svc, "recipe_refs_note", lambda: "")(),
                                     getattr(svc, "recipe_joins_note", lambda: "")()) if n.strip())
        self.notice.emit(f"{case_id}: 방식을 {k.label if k is not None else test_id}(으)로 바꿔 저장했습니다 — 속도·종료 "
                         f"시간이 그 방식의 처음 값이 됐으니 확인하세요.{(' ' + notes.strip()) if notes else ''}", "success")
        return True

    def _fill_pkg_combo(self, combo: QComboBox, condition_id: str | None, current: str | None) -> None:
        combo.blockSignals(True)
        combo.clear()
        pkgs = tuple(self._packages(condition_id)) if condition_id else ()
        for p in pkgs:
            combo.addItem(p, p)
        if current and current not in pkgs:
            combo.insertItem(0, f"{current} (적용 안 함)", current)
        i = combo.findData(current)
        combo.setCurrentIndex(i if i >= 0 else (0 if combo.count() else -1))
        combo.blockSignals(False)

    def commit_pending(self) -> list[str]:
        """키·휠로 옮겨 두고 아직 정하지 않은 칸 콤보(`CellCombo.pending`, 멈춤 `SETTLE_MS` 전)를 지금 정한다: 표를 다시
        채우기 전(`load`)·표가 숨을 때(창 닫기·탭 전환, `hideEvent`). 표는 다시 채우지 않고(부른 쪽이 채운다) 바뀜 알림
        (`assigned`)은 지금 하던 일이 끝난 뒤에 낸다. 반환 = 저장한 케이스 ID."""
        if not self.combo or self._loading or self._app is None:
            return []
        done: list[str] = []
        for r in range(self.table.rowCount()):
            for col in self._cell_cols():
                w = self.table.cellWidget(r, col)
                if isinstance(w, CellCombo) and w.pending:
                    w.discard()
                    cid = self._now(w.case_id)                           # 앞 칸(조건)이 이름을 바꿨을 수 있다
                    if col != C_MODE:
                        cid = self._assign(cid, col)
                    elif not self._set_mode(cid, w.currentData()):
                        cid = ""
                    if cid:
                        done.append(cid)
        if self._names:                  # 표가 숨을 때는 부른 쪽이 다시 채우지 않는다: 옛 이름을 남기지 않는다
            QTimer.singleShot(0, self, lambda: self._reload_keep_typed() if self._names else None)
        for cid in dict.fromkeys(self._now(cid) for cid in done):
            QTimer.singleShot(0, self, lambda cid=cid: self.assigned.emit(cid))
        return done

    def hideEvent(self, event: Any) -> None:  # noqa: N802 (Qt 이름)
        self.commit_pending()            # 창 닫기·탭 전환: 멈춤(1초)을 기다리지 않고 옮긴 칸을 정한다
        super().hideEvent(event)

    def _cell_changed(self, case_id: str, col: int) -> None:
        """칸 콤보 값을 정함(`CellCombo.committed`) → `assign_case`(조건·PKG가 저장값과 같으면 아무것도 하지 않음) 또는 방식
        바꾸기 → 표 다시 채우기·`assigned`."""
        if self._loading or self._app is None:
            return
        if col == C_MODE:
            r = next((i for i, c in enumerate(self.cases) if c.case_id == case_id), -1)
            w = self.table.cellWidget(r, C_MODE) if r >= 0 else None
            if w is not None and self._set_mode(case_id, w.currentData(), reload=True):
                self.assigned.emit(case_id)
            return
        if cid := self._assign(case_id, col, reload=True):
            self.assigned.emit(cid)

    def _now(self, case_id: str) -> str:
        """표의 케이스 이름 → 지금 저장된 이름(표를 다시 채우기 전에 이름을 바꿨을 수 있다)."""
        return self._names.get(case_id, case_id)

    def _row_of(self, case_id: str) -> int:
        """지금 저장된 이름이 `case_id`인 행(없으면 -1)."""
        return next((i for i, c in enumerate(self.cases) if self._now(c.case_id) == case_id), -1)

    def _assign(self, case_id: str, col: int, reload: bool = False) -> str:
        """(케이스, 칸)의 조건·PKG 칸 값으로 `assign_case`. 저장했으면 그 케이스의 이름(이름에 든 조건·PKG가 따라 바뀐 새 이름, 안내
        줄도), 아니면 "". `reload`면 표를 저장본으로 다시 채운다(실패·되돌림 때도)."""
        r = self._row_of(case_id)
        if r < 0:
            return ""
        cond_w = self.table.cellWidget(r, C_COND)
        pkg_w = self.table.cellWidget(r, C_PKG)
        cond = cond_w.currentData() if cond_w is not None else None
        if not cond:
            return ""
        p = pkg_w.currentData() if pkg_w is not None else None
        case = self.cases[r]
        if cond == case.condition_id and p == self._case_package(case):
            return ""                         # 고른 값이 저장값 그대로(목록에서 같은 항목을 다시 고름 등)
        pkgs = tuple(self._packages(cond))
        if col == C_COND or p not in pkgs:      # 조건을 바꾸면 그 방법 적용 PKG 중 지금 PKG(없으면 첫 PKG)
            p = p if p in pkgs else (pkgs[0] if pkgs else None)
        if p is None:
            self.notice.emit(f"조건 {cond}의 시험 레시피에 대상 {josa(self.noun, '이/가')} 없습니다 — 대상 {self.noun} "
                             "탭에서 켜세요.", "danger")
            if reload:
                self._reload_keep_typed()
            return ""
        from ap_pkg_matfit.ui.view_models import describe_error
        try:
            note = self._app.recipe_links.assign_case(case_id, cond, p)
        except Exception as e:  # noqa: BLE001
            self.notice.emit(describe_error(e), "danger")
            if reload:
                self._reload_keep_typed()
            return ""
        name = self._follow_name(case_id, (_condition_name(case.condition_id), self._case_package(case) or ""),
                                 (_condition_name(cond), p))
        if reload:
            self._reload_keep_typed()
        text = f"{name}: 조건 {condition_text(cond)} · {self.noun} {p}" + (f" — {note}" if note else "")
        if name != case_id:
            text = f"{text.rstrip('.')}. 케이스 이름도 {case_id}에서 바꿨습니다."
        self.notice.emit(text, "warning" if assign_needs_confirm(note) else "success")
        return name

    # ---------------------------------------------------------------- 케이스 이름
    def _follow_name(self, case_id: str, before: tuple[str, str], after: tuple[str, str]) -> str:
        """케이스의 (조건 이름, 대상)을 바꿔 저장한 뒤: 이름에 든 옛 조건·대상을 새 것으로 바꾼다. 반환 = 지금 이름."""
        if self._renamer is None:
            return case_id
        try:
            name = assigned_name(case_id, before, after, {c.case_id for c in self._app.project_service.load().cases})
            if name != case_id:
                self._save_name(case_id, name)
            return name
        except Exception:  # noqa: BLE001 - 조건·대상은 이미 저장했다. 이름은 칸에서 고칠 수 있다
            _log.exception("케이스 이름을 바꾸지 못함: %s", case_id)
            return case_id

    def _save_name(self, old: str, new: str) -> None:
        self._renamer.rename_case(old, new)
        self._names[next((k for k, v in self._names.items() if v == old), old)] = new
        self.case_renamed.emit(old, new)

    def rename_case(self, old: str, new: str) -> bool:
        """[케이스] 칸에서 고친 이름으로 바꿔 저장한다. 쓸 수 없는 이름이면 까닭을 보이고 칸을 되돌린다. 고치던 하중 글자는 남는다."""
        if self._renamer is None:
            return False
        from ap_pkg_matfit.ui.view_models import describe_error
        self.commit_pending()
        old = self._now(old)
        ok = old != new
        if ok:
            try:
                self._save_name(old, new)
            except Exception as e:  # noqa: BLE001
                self.notice.emit(f"케이스 이름을 바꾸지 않았습니다 — {describe_error(e)}", "danger")
                ok = False
        self._reload_keep_typed()
        if ok:
            self.notice.emit(f"케이스 이름을 바꿨습니다: {old} → {new}.", "success")
            self.assigned.emit(new)
        return ok

    def _reload_keep_typed(self) -> None:
        if self._app is not None:
            self.sync_cases(self._app.project_service.load().cases)

    def sync_cases(self, cases) -> None:  # noqa: ANN001
        """케이스 목록만 다시 맞춘다(조건 삭제·확정 뒤 등). 사람이 고친 칸(불러온 글과 다른 칸)의 글자만 그대로 두고, 안 고친
        칸은 새 저장값을 보인다 — 확정 뒤 다시 계산된 종료 시간이 옛 글로 남으면 [하중 저장]이 그 값을 직접 정한 값으로 저장한다."""
        if self.commit_pending() and self._app is not None:
            cases = self._app.project_service.load().cases
        typed: dict[str, dict[int, str]] = {}
        for r, c in enumerate(self.cases):
            for col in self.col.values():
                if self._changed_text(r, col) is not None:
                    typed.setdefault(self._now(c.case_id), {})[col] = self.table.item(r, col).text()
        self.load(cases)
        self._loading = True
        try:
            for r, c in enumerate(self.cases):
                for col, text in typed.get(c.case_id, {}).items():
                    it = self.table.item(r, col)
                    if it is not None and it.text() != text and it.flags() & Qt.ItemIsEditable:
                        it.setText(text)
        finally:
            self._loading = False

    def mark_cell(self, case_id: str, key: str, tooltip: str, color: str | None = None) -> None:
        """칸에 안내(툴팁·글자색)를 단다. 편집 신호는 내지 않는다."""
        col = self.col[key]
        self._loading = True
        try:
            for r, c in enumerate(self.cases):
                it = self.table.item(r, col)
                if c.case_id == case_id and it is not None:
                    it.setToolTip(tooltip)
                    if color:
                        it.setForeground(QColor(color))
        finally:
            self._loading = False

    def set_cell(self, case_id: str, key: str, text: str) -> None:
        col = self.col[key]
        for r, c in enumerate(self.cases):
            if c.case_id == case_id:
                self.table.item(r, col).setText(text)

    def _changed_text(self, r: int, col: int) -> str | None:
        """불러온 글과 다르면 지금 글(앞뒤 공백 제거), 같으면 None."""
        it = self.table.item(r, col)
        if it is None or r >= len(self._shown):
            return None
        text = it.text().strip()
        return text if text != self._shown[r].get(col, "") else None

    def _edits(self, r: int) -> dict[str, float | None]:
        """행 `r`에서 사람이 고친 칸 → 저장 단위의 값(빈 칸 = None, 숫자가 아닌 글 = NaN). 안 고친 칸은 없다(저장 값 그대로:
        단위 변환 반올림도 없다)."""
        case = self.cases[r]
        out: dict[str, float | None] = {}
        for key in LOAD_LABELS:
            text = self._changed_text(r, self.col[key])
            if text is None or (key == "velocity" and _velocity_auto(case)) or (key == "mass" and not self._mass_on(case)):
                continue
            out[key] = None if not text else _num(text) / (G_PER_TON if key == "mass" else 1.0)
        return out

    def changed_cases(self) -> list[Any]:
        """표에서 속도·질량·종료 시간·Time step을 바꾼 케이스(새 CaseSpec). 종료 시간을 넣으면 `end_time_manual`=True,
        비우면 False(자동). Time step을 비우면 하중에서 `dt2ms` 키를 뺀다(지정 안 함)."""
        rows = ((c, _with_edits(c, self._edits(r))) for r, c in enumerate(self.cases))
        return [new for c, new in rows if _load_state(new) != _load_state(c)]

    def apply(self, service) -> list[str]:  # noqa: ANN001 - ProjectService
        """표에서 고친 칸만 저장된 최신 케이스에 얹어 저장한다(그사이 도구나 다른 창이 바꾼 하중, 다시 계산된 종료 시간은 지킨다).
        종료 시간이 자동이고 시험 데이터가 있으면 다시 계산한다."""
        done: list[str] = []
        changed = {c.case_id for c in self.changed_cases()}
        self.check_rows(changed)              # 하나라도 잘못되면 아무것도 쓰지 않고 그 칸을 빨갛게
        for r, c in enumerate(self.cases):
            if c.case_id not in changed:
                continue
            edits, auto = self._edits(r), _velocity_auto(c)
            cid = self._now(c.case_id)
            with service.hold_lock():
                fresh = service.load().case(cid)
                new = _with_edits(fresh or c, edits)
                _check_load(new, auto)
                if fresh is None:
                    continue                  # 그사이 지운 케이스: 저장할 곳이 없다
                service.update_case(new)
            manual = bool(new.end_time_manual)
            note = f"{cid} 하중"
            if manual:
                note += "(종료 시간 직접)"
            if fresh.dataset_id and (auto or not manual):      # 속도를 계산하는 시험은 직접 정한 종료 시간에 속도를 맞춘다
                try:
                    service.apply_auto_end_time(cid)
                    note += "" if manual else "(종료 시간 재계산)"
                except MatfitError:
                    pass                  # 레시피 미연결 등: 종료 시간은 그대로
            both = _both_changed(c, fresh, new, edits)
            if both:
                note += f"(다른 곳에서도 바꾼 {', '.join(both)}: 화면 값으로 저장)"
            done.append(note)
        return done

    def check_rows(self, case_ids: set[str]) -> None:
        """고친 행(`case_ids`)의 하중 검사(저장 전, 쓰지 않음): 잘못된 칸을 빨갛게 하고 까닭을 말풍선에 단 뒤 첫 칸으로 옮기고
        INVALID_INPUT(글 = 어느 케이스의 어느 칸인지와 까닭). 문제가 없으면 표시를 지운다."""
        self.clear_marks()
        found: list[tuple[int, str, str]] = []
        for r, c in enumerate(self.cases):
            if c.case_id not in case_ids:
                continue
            edits = self._edits(r)
            typed = {k: self.table.item(r, self.col[k]).text().strip() for k in edits if self.table.item(r, self.col[k])}
            found += [(r, k, why) for k, why in _load_issues(_with_edits(c, edits), _velocity_auto(c), edits, typed)]
        if not found:
            return
        self._loading = True
        try:
            for r, k, why in found:
                it = self.table.item(r, self.col[k])
                if it is None:
                    continue
                self._marked[(self.cases[r].case_id, k)] = it.toolTip()
                it.setBackground(QColor(theme.FAIL_BG))
                it.setForeground(QColor(theme.FAIL_FG))
                it.setData(theme.FAIL_ROLE, True)
                it.setToolTip(f"{why}\n{it.toolTip()}" if it.toolTip() else why)
        finally:
            self._loading = False
        r0, k0, _w = found[0]
        self.table.setCurrentCell(r0, self.col[k0])
        self.table.scrollToItem(self.table.item(r0, self.col[k0]))
        by_case: dict[str, list[tuple[str, str]]] = {}
        for r, k, why in found:
            by_case.setdefault(self.cases[r].case_id, []).append((k, why))
        raise MatfitError(ErrorCode.INVALID_INPUT, " / ".join(_issues_text(cid, v) for cid, v in by_case.items()),
                          issues=tuple(Issue(ErrorCode.INVALID_INPUT, f"{cid}.load.{k}", why)
                                       for cid, v in by_case.items() for k, why in v))

    def marked(self) -> dict[tuple[str, str], str]:
        """빨갛게 표시한 칸 {(케이스 ID, 하중 키): 까닭 말풍선}(시험·자동화용)."""
        out = {}
        for (cid, k) in self._marked:
            r = next((i for i, c in enumerate(self.cases) if c.case_id == cid), -1)
            it = self.table.item(r, self.col[k]) if r >= 0 else None
            if it is not None and it.data(theme.FAIL_ROLE):
                out[(cid, k)] = it.toolTip()
        return out

    def clear_marks(self, only: tuple[str, str] | None = None) -> None:
        """빨간 칸 표시를 지운다(`only` = 그 칸만, 고치기 시작한 칸)."""
        keys = [only] if only is not None else list(self._marked)
        self._loading, was = True, self._loading
        try:
            for cid, k in keys:
                tip = self._marked.pop((cid, k), None)
                r = next((i for i, c in enumerate(self.cases) if c.case_id == cid), -1)
                it = self.table.item(r, self.col[k]) if r >= 0 else None
                if it is None or tip is None:
                    continue
                it.setBackground(QBrush())
                it.setForeground(QBrush())
                it.setData(theme.FAIL_ROLE, None)
                it.setToolTip(tip)
        finally:
            self._loading = was

    def select_case(self, case_id: str) -> None:
        r = next((i for i, c in enumerate(self.cases) if c.case_id == case_id), -1)
        if r >= 0:
            self.table.selectRow(r)

    # ---------------------------------------------------------------- 일괄 편집
    def selected_rows(self) -> list[int]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [r for r in rows if 0 <= r < len(self.cases)]

    def bulk_apply(self, key: str | None = None, text: str | None = None) -> int:
        """고른 행(없으면 전체)의 `key` 열을 `text`로 바꾼다(편집 가능한 칸만). 반환 = 바꾼 칸 수."""
        key = key or str(self.bulk_key.currentData())
        text = (self.bulk_value.text() if text is None else text).strip()
        if text:
            if not math.isfinite(_num(text)):
                self.notice.emit(f"일괄 편집 값이 숫자가 아닙니다: {text!r}", "danger")
                return 0
        col = self.col[key]
        rows = self.selected_rows() or list(range(len(self.cases)))
        n = 0
        for r in rows:
            it = self.table.item(r, col)
            if it is None or not it.flags() & Qt.ItemIsEditable:
                continue
            if it.text() != text:
                it.setText(text)            # itemChanged → edited
            n += 1
        label = dict(BULK_KEYS)[key]
        if n:
            self.notice.emit(f"{n}개 행의 {label}을(를) {text or '빈 칸'}(으)로 바꿨습니다 — [하중 저장]으로 저장하세요.",
                             "warning")
        else:
            self.notice.emit(f"{label}을(를) 바꿀 수 있는 행이 없습니다.", "neutral")
        return n

    # ---------------------------------------------------------------- 추가·삭제
    def _current(self) -> Any:
        r = self.table.currentRow()
        rows = self.selected_rows()
        if rows:
            r = rows[0]
        return self.cases[r] if 0 <= r < len(self.cases) else (self.cases[0] if self.cases else None)

    def _flush(self) -> bool:
        """추가·삭제 전에 저장 안 한 하중 편집을 저장한다(실패면 False, 안내)."""
        if not self.changed_cases():
            return True
        try:
            self.apply(self._app.project_service)
        except Exception as e:  # noqa: BLE001
            from ap_pkg_matfit.ui.view_models import describe_error
            self.notice.emit(f"저장 안 한 하중 편집을 먼저 저장하지 못했습니다 — {describe_error(e)}", "danger")
            return False
        return True

    def add_load_case(self) -> str | None:
        """[하중 추가]: 새 케이스 ID(비우면 자동)로 케이스를 만든다. 반환 = 새 케이스 ID(실패면 None)."""
        if self.combo and self._app is not None:
            return self._add_combo_case()
        if self._app is None or not self._tests:
            return None
        from ap_pkg_matfit.ui.view_models import describe_error
        if not self._flush():
            return None
        svc = self._app.project_service
        test = str(self.new_test.currentData() or self._tests[0])
        src = self._current()
        try:
            m = svc.load()
            taken = {c.case_id for c in m.cases}
            if src is not None and src.test_id == test:
                cid = self.new_id.text().strip() or next_case_id(src.case_id, taken)
                # 위치 조건·지그·시험 레시피 연결·조건 참조는 그대로(replace), 시험 데이터만 비운다
                case = replace(src, case_id=cid, dataset_id=None)
            else:
                kind = TEST_KINDS.require(test)
                cid = self.new_id.text().strip() or next_case_id(f"{kind.family}_case", taken)
                spec = m.specimens[0].specimen_id if m.specimens else "spec_a"
                # 조합 API가 없는 종류(공용 지그 시험): 기본 방향 front, 연결 없음(계약 stage18d3 §5.1)
                case = CaseSpec(cid, spec, test, kind.default_jig, "front", None, "fit",  # type: ignore[arg-type]
                                kind.load_defaults)
            svc.add_case(case, join_stages=True)
            note = getattr(svc, "recipe_joins_note", lambda: "")()
        except Exception as e:  # noqa: BLE001
            self.notice.emit(describe_error(e), "danger")
            return None
        self.new_id.clear()
        self.sync_cases(svc.load().cases)
        self.select_case(cid)
        self.notice.emit(f"하중 추가: {cid} — 속도·종료 시간·Time step을 고친 뒤 [하중 저장], 시험 데이터는 "
                         f"3. 시험 케이스·데이터에서 할당하세요.{note}", "success")
        self.cases_changed.emit(cid)
        return cid

    def _add_combo_case(self) -> str | None:
        """방법 화면 [하중 추가]: 고른 행이 있으면 그 하중을 복사(데이터·연결 비움)한 뒤 조건·PKG를 적용(`assign_case`).
        고른 조건·대상이 그 행과 다르거나 그 행의 이름이 다른 PKG를 가리키면 ID는 행이 아니라 고른 조건·대상에서 짓는다. 고른 행이 없으면 조건의 새 케이스(`case_for_condition`, 시편 = `specimen_for(PKG)`) → 추가 → 자동 연결(`autolink_new_case`):
        확정된 조합이면 바로 연결, 아니면 "조합 m--p 미확정 — [시험 레시피 확정]" 안내."""
        from ap_pkg_matfit.ui.view_models import describe_error
        cond = self.new_cond.currentData()
        p = self.new_pkg.currentData()
        if not cond or not p:
            self.notice.emit(f"조건과 {josa(self.noun, '을/를')} 고르세요(조건이 없으면 시험 레시피부터 만드세요).", "danger")
            return None
        if not self._flush():
            return None
        svc = self._app.project_service
        links = self._app.recipe_links
        rows = self.selected_rows()
        src = self.cases[rows[0]] if rows else None
        key = _condition_name(cond)
        tab_link = RECIPE_LINKS.get(self._kind)
        naming = tab_link.new_case_id if tab_link is not None else ""   # 새 케이스 ID 짓는 법(`RecipeLink.new_case_id`)
        added = ""                                       # 추가한 뒤 실패해도 남는 케이스(조건 새 케이스: 연결만 못 함)
        copied = ""                                      # 조건·PKG를 아직 못 쓴 복사본(실패하면 지운다)
        specs: set[str] | None = None                    # 추가 전 시편(되돌릴 때 새로 생긴 빈 시편을 지운다)
        try:
            m0 = svc.load()
            taken = {c.case_id for c in m0.cases}
            specs = {sp.specimen_id for sp in m0.specimens}
            tag = self._new_case_tag(src)
            if src is not None and self._linkable(src):
                other = (naming == "target_tag" or src.condition_id != cond or self._case_package(src) != p
                         or self._misnamed(src.case_id, p, m0))
                cid = self.new_id.text().strip() or (self._combo_case_id(naming, key, p, taken, tag) if other
                                                     else next_case_id(src.case_id, taken))
                link = link_for(src)
                case = replace(src, case_id=cid, dataset_id=None)
                if link is not None:
                    case = self._as_new_mode(link.with_link(case, None, None))
                # 레시피 단계에는 조건·PKG를 쓴 뒤에 넣는다(되돌릴 때 레시피 파일을 다시 쓰지 않게)
                svc.add_case(case, join_stages=False)
                copied = cid
                note = links.assign_case(cid, cond, p)
                copied = ""
                note = self._join_stages(svc, cid, note)
            else:
                cid = self.new_id.text().strip() or self._combo_case_id(naming, key, p, taken, tag)
                case = self._as_new_mode(links.case_for_condition(self._kind, cond, cid, svc.specimen_for(p)))
                svc.add_case(case, join_stages=True)
                added = cid
                note = links.autolink_new_case(cid).strip()
        except Exception as e:  # noqa: BLE001
            if not added:
                self._undo_add(svc, copied, specs)       # 옛 조건·PKG 그대로인 복사본·새 빈 시편을 남기지 않는다
                self.notice.emit(f"하중을 추가하지 않았습니다 — {describe_error(e)}", "danger")
                return None
            note = f"확정 모델 자동 반영 못 함: {describe_error(e)}"     # 케이스는 조건 케이스로 남는다(미연결)
        self.new_id.clear()
        self.sync_cases(svc.load().cases)
        self.select_case(cid)
        head = f"하중 추가: {cid}(조건 {condition_text(cond)} · {self.noun} {p})" + (f" — {note}" if note else "")
        self.notice.emit(head.rstrip(".") + ". 시험 데이터는 3. 시험 케이스·데이터에서 할당하세요.",
                         "warning" if assign_needs_confirm(note) or "못 함" in note else "success")
        self.cases_changed.emit(cid)
        return cid

    def add_examples(self) -> tuple[str, ...]:
        """[예제 하중 추가]: 고른 조건의 예제 하중 케이스와 예제 시험 데이터를 만든다. 대상 = 고른 PKG, 대상이 여럿이어도 한 계획에 쓰는
        연결(테이프·압축)은 그 조건의 대상 모두. 반환 = 데이터를 넣은 케이스 ID(하나도 없으면 빈 튜플)."""
        from ap_pkg_matfit.ui.view_models import describe_error
        cond, p = self.new_cond.currentData(), self.new_pkg.currentData()
        if not cond or not p:
            self.notice.emit(f"먼저 [새로 만들기]로 시험 레시피를 만들고 확정하세요 — 예제 하중은 확정한 {self.noun}별 시험 모델로 만듭니다.",
                             "warning")
            return ()
        if not self._flush():
            return ()
        link = RECIPE_LINKS.get(self._kind)
        targets = self._packages(cond) if link is not None and link.by_materials else (p,)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            done = self._app.example_loads.add(self._kind, cond, targets)
        except MatfitError as e:
            todo = e.code == ErrorCode.INVALID_STATE         # 오류가 아니라 먼저 할 일(시험 레시피 확정)
            self.notice.emit(e.message if todo else describe_error(e), "warning" if todo else "danger")
            return ()
        except Exception as e:  # noqa: BLE001
            self.notice.emit(describe_error(e), "danger")
            return ()
        finally:
            QApplication.restoreOverrideCursor()
        self.sync_cases(self._app.project_service.load().cases)
        if done.filled:
            self.select_case(done.filled[0])
            self.cases_changed.emit(done.filled[0])
        if done.materials:
            self.materials_filled.emit()
        self.notice.emit(self._example_note(done), "success" if done.filled else "neutral")
        return done.filled

    def _example_note(self, done: Any) -> str:
        """[예제 하중 추가]가 한 일(`ExampleResult`)."""
        late = [c for c in done.filled if c not in done.added]
        out = [f"예제 하중 추가: {', '.join(done.added)}"] if done.added else []
        if late:
            out.append(f"예제 데이터를 넣음: {', '.join(late)}")
        if done.kept:
            out.append(f"이미 있어 그대로 둠: {', '.join(done.kept)}")
        if done.waiting:
            out.append(f"확정 전이라 건너뜀: {', '.join(done.waiting)}")
        if done.materials:
            out.append(f"재료 표의 빈칸에 시작값을 넣음: {filled_text(done.materials)}")
        if done.filled:
            out.append("가상 시험 데이터와 찾아야 할 값은 3. 시험 케이스·데이터에 있습니다")
        return ". ".join(out) + "."

    @staticmethod
    def _misnamed(case_id: str, package_id: str, m: Any) -> bool:
        """이름에 든 PKG·시편 ID가 그 케이스의 것이 아닌가(대상을 바꾸기 전 이름이 남은 케이스). 새 프로젝트의 처음 PKG ID는 지웠어도 본다."""
        others = {q.package_id for q in m.packages} | {NEW_PACKAGE.package_id}
        return not mentions(case_id, package_id) and any(mentions(case_id, q) for q in others)

    def _as_new_mode(self, case: Any) -> Any:
        """방식 칸이 있는 표: 새 케이스를 추가 줄 [방식 ▾]의 시험으로(`RecipeLink.retarget`, 데이터가 없는 새 케이스라 늘 됨)."""
        test = self.new_test.currentData() if self.modes else None
        link = link_for(case)
        return link.retarget(case, str(test)) if test and link is not None and test != case.test_id else case

    def _new_case_tag(self, src: Any) -> str:
        """새 케이스가 될 방식(추가 줄 [방식 ▾], 없으면 고른 행의 시험)의 ID 기호(`TestKind.case_tag`)."""
        test = (self.new_test.currentData() if self.modes else None) or (src.test_id if src is not None else "")
        kind = TEST_KINDS.get(str(test)) if test else None
        return kind.case_tag if kind is not None else ""

    @staticmethod
    def _combo_case_id(naming: str, key: str, package_id: str, taken: set[str], tag: str = "") -> str:
        """조건·대상에서 지은 새 케이스 ID(`tape_std_enf`, 있으면 뒤에 번호). 연결이 `new_case_id == "target"`이면(테이프 고속:
        조건 이름이 길다) 시편 이름만 쓴다(`dupont`, `dupont_l2`: 표의 좁은 칸에서도 끝의 번호가 보이게. 조건은 옆 칸에 있다).
        "target_tag"면 시편 + 방식 기호 + 1부터 빈 번호(압축 `cyl_s1`·`cyl_i1`, 기호가 없으면 `cyl_1`)."""
        if naming == "target_tag":
            stem = f"{package_id[:52]}_{tag}"
            n = 1
            while f"{stem}{n}" in taken:
                n += 1
            return f"{stem}{n}"
        stem = package_id[:56] if naming == "target" else f"{key}_{package_id}"[:56]
        return stem if stem not in taken else next_case_id(stem, taken)

    @staticmethod
    def _join_stages(svc: Any, case_id: str, note: str) -> str:
        """[하중 추가] 복사본에 조건·PKG를 쓴 뒤: 같은 시험의 레시피 단계에 넣는다(못 넣어도 케이스는 남기고 안내)."""
        try:
            joined = svc.join_stages(case_id).strip()
        except Exception as e:  # noqa: BLE001
            from ap_pkg_matfit.ui.view_models import describe_error
            joined = f"해석 계획의 단계에 넣지 못함: {describe_error(e)}"
        return " ".join(x for x in (note, joined) if x)

    @staticmethod
    def _undo_add(svc: Any, case_id: str, specimens: set[str] | None) -> None:
        """[하중 추가]가 실패했을 때: 조건·PKG를 쓰지 못한 복사본을 지우고(레시피 단계에는 아직 넣지 않았다), 이번에 새로
        생겨 아무 케이스도 쓰지 않는 시편(`specimen_for`)을 지운다 — project.json·레시피 파일이 추가 전과 같게."""
        try:
            if case_id and svc.load().case(case_id) is not None:
                svc.delete_case(case_id)
            if specimens is not None:
                svc.drop_unused_specimens({sp.specimen_id for sp in svc.load().specimens} - specimens)
        except Exception:  # noqa: BLE001 - 되돌리기도 실패하면 원래 오류를 알린다
            _log.exception("하중 추가 되돌리기 실패: %s", case_id)

    def delete_selected(self) -> list[str]:
        """[하중 삭제]: 고른 행의 케이스를 지운다(확인창). 반환 = 지운 케이스 ID."""
        if self._app is None:
            return []
        from ap_pkg_matfit.ui.view_models import describe_error
        ids = [self.cases[r].case_id for r in self.selected_rows()]
        if not ids:
            cur = self.table.currentRow()
            ids = [self.cases[cur].case_id] if 0 <= cur < len(self.cases) else []
        if not ids:
            self.notice.emit("삭제할 행을 고르세요.", "neutral")
            return []
        if not self.confirm(f"케이스 {', '.join(ids)}을(를) 삭제할까요? 이 케이스를 쓰는 해석 계획의 단계에서도 함께 뺍니다"
                            "(시험 데이터 파일은 남습니다)."):
            return []
        svc = self._app.project_service
        done: list[str] = []
        notes: list[str] = []
        try:
            for cid in ids:
                svc.delete_case(cid)
                done.append(cid)
                notes.append(getattr(svc, "recipe_refs_note", lambda: "")())
        except Exception as e:  # noqa: BLE001
            self.notice.emit(describe_error(e), "danger")
        finally:
            if done:
                self.sync_cases(svc.load().cases)
        if done:
            self.notice.emit(f"삭제: {', '.join(done)}." + "".join(n for n in notes if n), "neutral")
            self.cases_changed.emit("")
        return done


__all__ = ["CaseLoadTable", "COLUMNS", "COL", "COMBO_CAPS", "COMBO_COLUMNS", "COMBO_COL", "COMBO_HEADS", "C_COND", "C_MODE", "C_PKG",
           "BULK_KEYS", "MODE_HEAD",
           "NO_CONDITION", "TIMESTEP_TIP", "condition_text", "next_case_id"]
