"""2단계 시험 패널 공통 틀(`TestPanelFrame`): 3점굽힘·소형충격·새 시험 탭이 같은 자리·이름·순서·문구로 보이게 한다.

왼쪽 카드(위에서 아래로)
  머리글: 제목(TestKind 탭 이름) + 한 문장 설명
  단계 표시줄: ① PKG → ② 미리보기·검사 → ③ 시험 레시피 확정(`RecipeSteps`)
  시험 레시피 줄: 콤보 + 새 ID 칸 + [새 시험 레시피]
  라이브러리 상태 줄(`library_bar`, 방법 화면만): 글 + [vN로 바꾸기](새 버전이 있을 때만) [불러오기] [라이브러리에 등록]
  하위 탭(채운 칸만, 이 순서 `TAB_ORDER`): 시험기 → 위치 조건 → 지그·치수 → 케이스별 하중 → 적용 PKG → 조합 현황
  변수 도식(`set_diagram`, 위치 조건·지그·치수 탭일 때만 탭 아래에, 칸을 누르면 그 변수를 빨간 치수선으로)
  재확정 안내 띠(`notice`, 문구 틀 `stale_notice`)
  버튼 줄: [미리보기] [시험 레시피 확정] 진행 막대 · 상태 배지(`StatusBadge`)
  메시지(`say`: 성공·경고·오류 색) · 진행 로그(접힘, 있는 시험만)
오른쪽: "3D 미리보기"(3D / 보조 보기 탭, [덱 폴더 열기]) + "메쉬 검사"(항목/결과/값/기준/상세, 요약 줄, 실패 행 강조,
  실패 위치 목록·안내·[고칠 칸으로]).

파란(주) 버튼은 단계 표시줄의 다음 단계 하나다: ②가 끝나지 않았으면 [미리보기], ②가 끝나고 ③이 남았으면
[시험 레시피 확정], 다 끝났으면 없다(꺼진 버튼은 강조하지 않는다). 두 시험 같은 규칙.

시험별 패널은 이 틀을 이어 받아 슬롯만 채운다: `add_tab(key, 위젯)`, `set_diagram(도식)`·`diagram_key(위젯)`,
`set_side_view(위젯, 이름)`, `set_log(위젯)`, `add_issue_button(버튼)`, 그리고 상태 계산 결과를 `steps`·`state_badge`·`notice`·`show_checks`·`say`로 보인다.
2. 모델 페이지와 주고받는 것(`PanelContext`·`reload_project`·`package_saved`·`refresh_steps`·`unsaved`·
`run_panels`)은 docs/contracts/test-kind.md §6.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QApplication, QComboBox, QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QMessageBox, QProgressBar, QPushButton, QSizePolicy, QSplitter, QStyle,
                               QStyleOptionComboBox, QStylePainter, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._tasks import BackgroundTask
from ap_pkg_matfit.ui.mesh_view import MeshViewer
from ap_pkg_matfit.ui.pages.recipe_steps import DONE, TITLES, TODO, RecipeSteps
from ap_pkg_matfit.ui.variable_diagram import MIN_HEIGHT as DIAGRAM_MIN_HEIGHT
from ap_pkg_matfit.ui.variable_diagram import VariableDiagram
from ap_pkg_matfit.ui.widgets import Collapsible

TAB_ORDER = ("rig", "conditions", "jig", "loads", "applies", "matrix")
TAB_LABELS = {"rig": "시험기", "conditions": "위치 조건", "jig": "지그·치수", "loads": "케이스별 하중",
              "applies": "대상 PKG", "matrix": "PKG별 확정 현황"}
DIAGRAM_TABS = ("conditions", "jig")          # 변수 도식이 보이는 하위 탭
DIAGRAM_TITLE = "변수 도식 — 칸을 누르면 그 값이 빨간 치수선으로 표시됩니다"
TABS_MIN_HEIGHT = 150       # 도식이 보일 때 하위 탭 최소 높이
DIAGRAM_HEIGHT = 290         # 변수 도식 기본 높이(왼쪽 카드가 낮으면 45%까지 줄인다, 사용자가 끌면 그 높이)
FIELD_WIDTH = 104            # 숫자 칸 고정 폭(두 시험 같게, 단위는 묶음 제목 "[mm]")
LEFT_MIN_WIDTH = 560         # 왼쪽 카드 최소 폭(두 시험 같게)
SPLIT_SIZES = (680, 700)     # 왼쪽·오른쪽 폭 비율(창 크기를 바꿔도 유지, 사용자가 끌면 그 폭)
SIDE_NAMES = {"front": "전면", "rear": "후면"}
CHECK_COLUMNS = ("항목", "결과", "값", "기준", "상세")
_CHECK_WIDTHS = (170, 52, 90, 150)
BADGES = {"confirmed": ("확정됨", "success"), "changed": ("확정 안 한 변경", "warning"), "redo": ("다시 확정 필요", "warning"),
          "draft": ("확정 전 입력", "neutral"), "unsaved": ("미저장", "warning"), "none": ("초안 없음", "neutral"),
          # 방법·조합 화면(단계 18 E): 확정됨 k/n · 미확정 · 시험 레시피 없음
          "combo_done": ("확정됨", "success"), "combo_part": ("확정됨", "neutral"), "combo_none": ("미확정", "neutral"),
          "no_method": ("시험 레시피 없음", "neutral")}


def empty_text(subject: str) -> str:
    """빈 상태 문구(두 시험 같게): 주어(조사 포함, 예: '3D 모델이')를 넣어 '[미리보기]를 누르면 …가 표시됩니다.'"""
    return f"[미리보기]를 누르면 {subject} 표시됩니다."


def say(label: QLabel, text: str, tone: str = "neutral") -> None:
    """메시지 한 줄을 상태색으로 보인다(success·warning·danger, neutral = 기본색). 두 시험 같은 도우미."""
    label.setText(text)
    theme.set_tone(label, "" if tone == "neutral" else tone)


def side_label(side: str, action: str) -> str:
    """전면·후면 표기(두 시험 같게): '전면(패키지 쪽 가압)', '후면(PCB 쪽 충격)'."""
    return f"{SIDE_NAMES.get(side, side)}({'패키지' if side == 'front' else 'PCB'} 쪽 {action})"


def stale_notice(what: str, old: str = "", cases: Sequence[str] = (), why: Sequence[str] = ()) -> str:
    """재확정 안내 띠 문구 틀(두 시험 같게). what = 바뀐 것(PKG, 시험기 변수, 지그·위치 조건 …)."""
    who = f"(케이스 {', '.join(cases)})" if cases else ""
    reason = f" — {'; '.join(why)}" if why else ""
    prev = f" 예전 시험 레시피: {old}." if old else ""
    return (f"⚠ {what} 변경으로 시험 레시피를 다시 확정해야 합니다{who}{reason}.{prev} [미리보기]로 확인한 뒤 "
            "[시험 레시피 확정]을 누르세요(바로 눌러도 미리보기·검사부터 합니다). 다시 확정하기 전에는 최적화 실행이 막힙니다.")


def ask(parent: QWidget, title: str, text: str) -> bool:
    """되돌리기 어려운 동작(삭제 등) 확인창. 두 시험 같은 동작: [예]/[아니요], 기본은 [아니요]."""
    return QMessageBox.question(parent, title, text, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) == QMessageBox.Yes


def ask_save(parent: QWidget, title: str, text: str) -> str:
    """저장 안 한 편집을 어떻게 할지 묻는 창: "save" | "discard" | "cancel"(기본은 [취소])."""
    box = QMessageBox(QMessageBox.Question, title, text,
                      QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, parent)
    for button, label in ((QMessageBox.Save, "저장"), (QMessageBox.Discard, "버림"), (QMessageBox.Cancel, "취소")):
        box.button(button).setText(label)
    box.setDefaultButton(QMessageBox.Cancel)
    return {QMessageBox.Save: "save", QMessageBox.Discard: "discard"}.get(box.exec(), "cancel")


@dataclass(frozen=True)
class CheckRow:
    """메쉬 검사 표 한 행(항목/결과/값/기준/상세). name = 검사 키(실패 위치·고칠 칸 찾기용)."""
    name: str
    label: str
    passed: bool
    value: str = "-"
    limit: str = ""
    detail: str = ""


def fmt_value(v: Any) -> str:
    """검사 값 표시(없으면 '-')."""
    if v is None:
        return "-"
    try:
        return f"{float(v):.4g}"
    except (TypeError, ValueError):
        return str(v)


@dataclass
class PanelContext:
    """2. 모델 페이지가 시험 패널에 주는 것(패널은 PKG 탭을 직접 만지지 않는다)."""
    app: Any
    tab: str = ""                                   # 모델 하위 탭 키(TestKind.model_tab)
    label: str = ""                                 # 탭 이름 = 머리글 제목
    kinds: tuple[Any, ...] = ()                     # 이 탭의 시험 설명서(TestKind, 등록 순서)
    owns: Callable[[str], bool] | None = None       # 공용 지그 패널이 지그·하중을 가진 시험 ID(None = kinds)
    pkg_step: Callable[[], tuple[str, ...]] | None = None    # ① PKG 단계 상태(PKG 탭 편집값 vs 저장본)
    apply_package: Callable[[], None] = lambda: None          # [미리보기] 전에 PKG 탭 값을 저장(실패면 예외)
    reload_project: Callable[[], None] | None = None          # 페이지 전체 다시 읽기(None = 이 패널만)
    extra: dict[str, Any] = field(default_factory=dict)


class StatusBadge(QLabel):
    """시험 레시피 상태 배지(두 시험 같은 글·색): 확정됨 · hash / 미확정 변경 / 재확정 필요 / 미확정 초안 / 미저장 /
    초안 없음. 상태 계산은 패널이 하고(RecipeLink 상태·화면 값 비교) 여기는 표시만 한다."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.state = ""
        self.show_state("none")

    def show_state(self, state: str, detail: str = "") -> None:
        text, kind = BADGES[state]
        self.state = state
        self.setText(f"{text} · {detail}" if detail else text)
        theme.set_badge(self, kind)


class LibraryBar(QFrame):
    """시험 레시피 라이브러리 상태 줄(두 시험 같은 자리·이름·글, 단계 25): 글 한 줄(좁으면 줄바꿈) + [vN로 바꾸기](새 버전이
    있을 때만) + [불러오기] + [라이브러리에 등록]. 글·켜짐은 패널의 `RecipeLibraryActions`가 정하고 여기는 표시만 한다."""
    TONES = {"": (theme.SURFACE_ALT, theme.BORDER), "info": (theme.ACCENT_SOFT, "#BFDBFE"),
             "warning": ("#FFFBEB", "#FDE68A")}

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("libraryBar")
        self.text = ""                                   # 보이는 글(꾸밈 없이)
        self.tone: str | None = None
        self.label = QLabel("")
        self.label.setTextFormat(Qt.RichText)
        self.label.setWordWrap(True)
        self.label.setMinimumWidth(120)
        self.update_btn = QPushButton("새 버전으로 바꾸기")
        self.update_btn.setVisible(False)
        self.load_btn = QPushButton("불러오기")
        self.register_btn = QPushButton("라이브러리에 등록")
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 5, 6, 5)
        row.setSpacing(6)
        row.addWidget(self.label, 1)
        for b in self.buttons():
            row.addWidget(b)
        self.show_text("", "")

    def buttons(self) -> list[QPushButton]:
        return [self.update_btn, self.load_btn, self.register_btn]

    def show_text(self, plain: str, rich: str, tone: str = "", tip: str = "") -> None:
        """글(plain = 그대로, rich = 굵은 글·줄바꿈 자리를 넣은 글)과 바탕색(""·info·warning), 도구 설명."""
        self.text = plain
        self.label.setText(rich)
        self.label.setToolTip(tip)
        if tone != self.tone:
            self.tone = tone
            bg, border = self.TONES[tone]
            self.setStyleSheet(f"QFrame#libraryBar {{ background:{bg}; border:1px solid {border}; border-radius:6px; }}")


class TestPanelFrame(QWidget):
    """2단계 시험 패널 공통 틀. 시험별 패널(굽힘 등 공용 지그 패널, 소형충격 CHIT 패널)이 이어 받는다."""
    __test__ = False                                    # pytest 수집 대상 아님

    recipe_confirmed = Signal(str, str)                 # recipe_id, recipe_hash
    pkg_tab_requested = Signal()                        # 단계 표시줄 ① PKG를 누름
    run_submitted = Signal(str)                         # 미리보기 실행을 제출함(실행 감시용)
    cases_changed = Signal()                            # 케이스를 추가·삭제함(3·4단계 목록 갱신용)
    case_renamed = Signal(str, str)                     # 하중 표에서 케이스 이름을 바꿔 저장함(옛 이름, 새 이름)

    def __init__(self, title: str, description: str, parent: QWidget | None = None,
                 titles: tuple[str, str, str] = TITLES) -> None:
        super().__init__(parent)
        self._tab_keys: list[str] = []
        self._deck_dir: Path | None = None
        self._bg: BackgroundTask | None = None           # `run_task` 배경 작업
        self._bg_pending: tuple[str, Callable[[Any], None], list[QWidget]] | None = None
        # ---------------------------------------------------------- 왼쪽: 머리글·단계·레시피 줄·하위 탭·버튼
        self.title_label = QLabel(title)
        self.title_label.setObjectName("cardTitle")
        self.description = QLabel(description)
        self.description.setObjectName("cardHint")
        self.description.setWordWrap(True)
        self.steps = RecipeSteps(titles=titles)          # ① PKG → ② 미리보기·검사 → ③ 시험 레시피 확정(시험별 이름)
        self.recipe_combo = QComboBox()
        self.recipe_combo.setMinimumWidth(170)
        self.new_id_edit = QLineEdit()
        self.new_id_edit.setPlaceholderText("새 시험 레시피 ID (비우면 자동)")
        self.new_id_edit.setMinimumWidth(150)
        self.new_id_edit.setToolTip("영문 소문자·숫자·_·-만, 첫 글자는 소문자나 숫자, 64자 이내")
        self.new_btn = QPushButton("새 시험 레시피")
        self.copy_btn = QPushButton("복사")              # 방법 화면만 보인다(`show_method_buttons`)
        self.delete_btn = QPushButton("삭제")
        for b in (self.copy_btn, self.delete_btn):
            b.setVisible(False)
        self.library_bar = LibraryBar()                  # 시험 레시피 라이브러리(방법 화면이 켠다: `RecipeLibraryActions`)
        self.library_bar.setVisible(False)
        self.tabs = QTabWidget()
        self.diagram: VariableDiagram | None = None     # 변수 도식(`set_diagram`)
        self.diagram_box: QGroupBox | None = None
        self.tab_split = QSplitter(Qt.Vertical)          # 하위 탭 | 변수 도식(위치 조건·지그·치수 탭일 때)
        self.tab_split.setChildrenCollapsible(False)
        self.tab_split.addWidget(self.tabs)
        self._user_diagram_split = False
        self.notice = QLabel("")                         # 재확정 안내 띠(PKG·지그·위치·시험기 변경)
        self.notice.setWordWrap(True)
        theme.set_tone(self.notice, "warning")
        self.notice.setVisible(False)
        self.generate_btn = QPushButton("미리보기")
        self.confirm_btn = QPushButton("시험 레시피 확정")
        self.confirm_btn.setEnabled(False)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setMaximumWidth(140)
        self.progress.setMaximumHeight(14)
        self.progress.setTextVisible(False)
        self.progress.setVisible(False)
        self.state_badge = StatusBadge()
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        self.log_section: Collapsible | None = None

        setup, sl = theme.card(spacing=8)
        setup.setMinimumWidth(LEFT_MIN_WIDTH)
        sl.addWidget(self.title_label)
        sl.addWidget(self.description)
        sl.addWidget(self.steps)
        top = QHBoxLayout()
        top.setSpacing(6)
        top.addWidget(QLabel("시험 레시피"))
        top.addWidget(self.recipe_combo, 1)
        top.addWidget(self.new_id_edit)
        top.addWidget(self.new_btn)
        top.addWidget(self.copy_btn)
        top.addWidget(self.delete_btn)
        sl.addLayout(top)
        sl.addWidget(self.library_bar)
        sl.addWidget(self.tab_split, 1)
        sl.addWidget(self.notice)
        brow = QHBoxLayout()
        brow.setSpacing(8)
        brow.addWidget(self.generate_btn)
        brow.addWidget(self.confirm_btn)
        brow.addWidget(self.progress)
        brow.addWidget(self.state_badge)
        brow.addStretch(1)
        sl.addLayout(brow)
        sl.addWidget(self.message)
        self._log_holder = QVBoxLayout()
        self._log_holder.setContentsMargins(0, 0, 0, 0)
        sl.addLayout(self._log_holder)

        # ---------------------------------------------------------- 오른쪽: 3D 미리보기·메쉬 검사
        self.viewer = MeshViewer()
        self.viewer.canvas.empty_text = empty_text("3D 모델이")
        self.view_title = QLabel("")                    # 지금 3D에 보이는 것(케이스·레시피·시험기)
        self.view_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)   # 긴 글이 오른쪽 폭을 넓히지 않게
        self.view_title.setWordWrap(True)                # 좁으면 잘리지 않고 다음 줄로
        theme.muted(self.view_title)
        self.model_combo = QComboBox()                  # 미리보기 모델이 여럿일 때만 보인다
        self.model_combo.setVisible(False)
        self.model_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.model_combo.setMinimumContentsLength(22)
        self.deck_btn = QPushButton("확정 모델 폴더 열기")
        self.deck_btn.setEnabled(False)
        self.deck_btn.setToolTip("지금 보이는 모델의 해석 입력(.k) 폴더를 엽니다.")
        self.view_tabs = QTabWidget()
        self.view_tabs.addTab(self.viewer, "3D")
        view, vl = theme.card(spacing=8)
        vh = QHBoxLayout()
        vt = QLabel("3D 미리보기")
        vt.setObjectName("cardTitle")
        vh.addWidget(vt)
        vh.addWidget(self.view_title, 1)
        vh.addWidget(self.model_combo)
        vh.addWidget(self.deck_btn)
        vl.addLayout(vh)
        vl.addWidget(self.view_tabs, 1)
        self.check_summary = QLabel("검사 결과 없음")
        self.check_summary.setWordWrap(True)
        theme.muted(self.check_summary)
        self.warn_label = QLabel("")                   # 검사 실패가 아닌 형상 경고(블록 PKG 등), 없으면 숨김
        self.warn_label.setWordWrap(True)
        self.warn_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        theme.set_tone(self.warn_label, "warning")
        self.warn_label.setVisible(False)
        self.check_table = theme.Table(CHECK_COLUMNS, empty_text("검사 결과가"))
        self.check_table.setMinimumHeight(110)
        self.issue_list = QListWidget()                 # 실패 위치(누르면 강조·안내)
        self.issue_list.setMaximumHeight(72)
        self.issue_guide = QLabel("")
        self.issue_guide.setWordWrap(True)
        self.issue_guide.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.issue_field_btn = QPushButton("고칠 칸으로")
        self.issue_field_btn.setToolTip("이 실패를 고칠 입력 칸으로 이동합니다.")
        self.issue_clear_btn = QPushButton("강조 해제")
        self._issue_row = QHBoxLayout()
        self._issue_row.setContentsMargins(0, 0, 0, 0)
        self._issue_row.setSpacing(6)
        self._issue_row.addWidget(self.issue_field_btn)
        self._issue_row.addWidget(self.issue_clear_btn)
        self._issue_row.addStretch(1)
        self.issue_bar = QWidget()
        self.issue_bar.setLayout(self._issue_row)
        for w in (self.issue_list, self.issue_guide, self.issue_bar):
            w.setVisible(False)
        checks, cl = theme.card("메쉬 검사", spacing=6)
        cl.addWidget(self.check_summary)
        cl.addWidget(self.warn_label)
        cl.addWidget(self.check_table, 1)
        cl.addWidget(self.issue_list)
        cl.addWidget(self.issue_guide)
        cl.addWidget(self.issue_bar)
        right = QSplitter(Qt.Vertical)
        right.setChildrenCollapsible(False)
        right.addWidget(view)
        right.addWidget(checks)
        right.setSizes([520, 360])
        self.split = QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(setup)
        self.split.addWidget(right)
        self.split.setSizes(list(SPLIT_SIZES))
        self._user_split = False                        # 사용자가 가운데 경계를 끌면 그 폭을 지킨다
        self.split.splitterMoved.connect(lambda *_a: setattr(self, "_user_split", True))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.addWidget(self.split, 1)

        self.deck_btn.clicked.connect(self._open_deck)
        self.steps.changed.connect(self.sync_primary)
        for b in (self.generate_btn, self.confirm_btn):
            b.installEventFilter(self)
        self.sync_primary()

    # ================================================================ 슬롯
    def add_tab(self, key: str, widget: QWidget, label: str | None = None) -> int:
        """하위 탭 칸을 채운다. 공통 순서(`TAB_ORDER`) 자리에 끼우고 이름은 공통 이름(`TAB_LABELS`)."""
        rank = TAB_ORDER.index(key)
        pos = sum(1 for k in self._tab_keys if TAB_ORDER.index(k) < rank)
        self._tab_keys.insert(pos, key)
        return self.tabs.insertTab(pos, widget, label or TAB_LABELS[key])

    def tab_index(self, key: str) -> int:
        """하위 탭 칸의 위치(없으면 -1)."""
        return self._tab_keys.index(key) if key in self._tab_keys else -1

    def tab_keys(self) -> tuple[str, ...]:
        return tuple(self._tab_keys)

    def show_tab(self, key: str) -> None:
        i = self.tab_index(key)
        if i >= 0:
            self.tabs.setCurrentIndex(i)

    def set_tab_count(self, key: str, n: int) -> None:
        """탭 이름 뒤에 개수(예: '조합 현황 (2)')."""
        i = self.tab_index(key)
        if i >= 0:
            self.tabs.setTabText(i, f"{TAB_LABELS[key]} ({n})")

    def set_side_view(self, widget: QWidget, label: str) -> int:
        """3D 옆 보조 보기 탭(굽힘 '단면')."""
        return self.view_tabs.addTab(widget, label)

    def set_diagram(self, diagram: VariableDiagram) -> None:
        """변수 도식(두 시험 같은 자리·제목): '위치 조건'·'지그·치수' 탭일 때 하위 탭 아래에 보인다. 입력 칸에
        포커스가 가면 `diagram_key`(시험별)가 돌려준 칸을 도식에서 강조한다. 탭과 도식 사이 경계는 끌어 바꾼다."""
        self.diagram = diagram
        box = QGroupBox(DIAGRAM_TITLE)
        bl = QVBoxLayout(box)
        bl.setContentsMargins(6, 6, 6, 6)
        bl.addWidget(diagram, 1)
        box.setMinimumHeight(DIAGRAM_MIN_HEIGHT + 30)
        self.diagram_box = box
        # 도식이 보이는 탭(위치 조건·지그·치수)은 스크롤·표라 낮아도 된다: 다른 탭(시험기 등)의 최소 높이가 도식
        # 아래로 페이지를 밀어 내지 않게 하위 탭 최소 높이를 낮춘다(도식이 없는 탭에서는 탭이 전체 높이를 쓴다)
        self.tabs.setMinimumHeight(TABS_MIN_HEIGHT)
        self.tab_split.addWidget(box)
        self.tab_split.setStretchFactor(0, 1)
        self.tab_split.setStretchFactor(1, 0)
        self.tab_split.splitterMoved.connect(lambda *_a: setattr(self, "_user_diagram_split", True))
        self.tabs.currentChanged.connect(lambda _i: self._sync_diagram())
        self.tab_split.installEventFilter(self)                 # 높이가 바뀌면 도식 기본 높이를 다시 맞춘다
        QApplication.instance().focusChanged.connect(self._focus_changed)  # type: ignore[union-attr]
        self._sync_diagram()

    def diagram_key(self, widget: QWidget) -> str | None:
        """입력 위젯 → 변수 도식에서 강조할 칸 키(시험별 패널이 채운다, 없으면 None)."""
        return None

    def _focus_changed(self, _old: Any, new: Any) -> None:
        """입력 칸 포커스 → 변수 도식에서 그 변수를 강조한다(스핀 상자 안 글칸이면 부모를 거슬러 찾는다)."""
        if self.diagram is None:
            return
        w = new
        while w is not None and w is not self:
            key = self.diagram_key(w)
            if key:
                self.diagram.set_focus_key(key)
                return
            w = w.parentWidget()

    def _sync_diagram(self) -> None:
        """변수 도식은 위치 조건·지그·치수 탭에서만 보인다."""
        if self.diagram_box is None:
            return
        keys = self.tab_keys()
        i = self.tabs.currentIndex()
        on = 0 <= i < len(keys) and keys[i] in DIAGRAM_TABS
        self.diagram_box.setVisible(on)
        if on:
            self._fit_diagram()

    def _fit_diagram(self) -> None:
        """도식 기본 높이: `DIAGRAM_HEIGHT`, 카드가 낮으면(노트북 화면) 탭·도식 합의 45%(최소 도식 최소 높이)."""
        if self._user_diagram_split or self.diagram_box is None or not self.diagram_box.isVisible():
            return
        total = sum(self.tab_split.sizes())
        if total <= 0:
            return
        d = int(max(self.diagram_box.minimumHeight(), min(DIAGRAM_HEIGHT, total * 0.45)))
        self.tab_split.setSizes([total - d, d])

    def set_log(self, widget: QWidget, title: str = "진행 로그") -> Collapsible:
        """버튼 줄 아래 접힌 진행 로그(미리보기 실행 이벤트 등)."""
        self.log_section = Collapsible(title, widget, expanded=False)
        self._log_holder.addWidget(self.log_section)
        return self.log_section

    def add_issue_button(self, button: QPushButton) -> None:
        """실패 위치 줄에 시험 전용 버튼을 더한다([고칠 칸으로]·[강조 해제] 뒤)."""
        self._issue_row.insertWidget(self._issue_row.count() - 1, button)

    # ================================================================ 표시 도우미
    clash_text = ""                 # 저장할 때 다른 곳의 변경과 겹친 칸의 안내(다음 `say_done`에 한 번 붙인다)

    def say(self, text: str, tone: str = "neutral") -> None:
        say(self.message, text, tone)

    def say_done(self, text: str, tone: str = "neutral") -> None:
        """작업을 마친 글. 그 작업이 먼저 저장한 값 중 다른 곳에서도 바꾼 칸이 있었으면 한 줄로 붙인다."""
        note, self.clash_text = self.clash_text, ""
        self.say(f"{text}\n⚠ {note}" if note else text, "warning" if note and tone == "success" else tone)

    def set_busy(self, on: bool) -> None:
        self.progress.setVisible(bool(on))

    def show_notice(self, parts: Sequence[str]) -> None:
        """재확정 안내 띠(비우면 숨김)."""
        self.notice.setText(" ".join(p for p in parts if p))
        self.notice.setVisible(any(parts))

    def set_deck_dir(self, path: Path | None) -> None:
        """[덱 폴더 열기]가 열 폴더(없으면 꺼짐)."""
        self._deck_dir = Path(path) if path is not None else None
        self.deck_btn.setEnabled(self._deck_dir is not None)

    def _open_deck(self) -> None:
        if self._deck_dir is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._deck_dir)))

    def show_checks(self, summary: str | None, rows: Sequence[CheckRow]) -> None:
        """메쉬 검사 표(항목/결과/값/기준/상세)와 요약 줄. 실패 행은 빨간 바탕. summary None = 결과 없음."""
        t = self.check_table
        t.setRowCount(len(rows))
        for r, c in enumerate(rows):
            for col, v in enumerate((c.label, "통과" if c.passed else "실패", c.value, c.limit, c.detail)):
                it = QTableWidgetItem(str(v))
                it.setToolTip(str(v))
                it.setData(Qt.UserRole, c.name)
                if not c.passed:
                    it.setBackground(QColor(theme.FAIL_BG))
                    it.setForeground(QColor(theme.FAIL_FG))
                t.setItem(r, col, it)
        bad = sum(1 for c in rows if not c.passed)
        if summary is None and not rows:
            self.check_summary.setText("검사 결과 없음")
            theme.set_tone(self.check_summary, "")
        else:
            head = (f"검사 {len(rows)}개 전부 통과" if not bad else f"검사 실패 {bad}건 / {len(rows)}개")
            say(self.check_summary, head + (f" · {summary}" if summary else ""), "danger" if bad else "success")
        QTimer.singleShot(0, self._check_widths)

    def show_warnings(self, msgs: Sequence[str]) -> None:
        """메쉬 검사 카드의 경고 줄(검사 실패는 아님: 보 이론 근사, 가압선·팁이 블록 모서리에 걸림 등). 빈 목록이면 숨김."""
        uniq = list(dict.fromkeys(str(m) for m in msgs if m))
        self.warn_label.setText("\n".join(f"⚠ {m}" for m in uniq))
        self.warn_label.setVisible(bool(uniq))

    def _check_widths(self) -> None:
        hh = self.check_table.horizontalHeader()
        for c, w in enumerate(_CHECK_WIDTHS):
            hh.resizeSection(c, w)

    def show_issue_widgets(self, on: bool) -> None:
        for w in (self.issue_list, self.issue_guide, self.issue_bar):
            w.setVisible(bool(on))

    def show_method_buttons(self) -> None:
        """시험 레시피 줄을 방법 화면 모양으로: [방법 ▾] [새 ID] [새로 만들기] [복사] [삭제](단계 18 E)."""
        self.new_btn.setText("새로 만들기")
        self.new_id_edit.setPlaceholderText("새 ID")
        self.recipe_combo.setMinimumWidth(150)
        self.new_id_edit.setMinimumWidth(80)
        self.new_id_edit.setMaximumWidth(96)                # 남는 폭은 [방법 ▾](글 "bend_std · 확정 2/3"이 잘리지 않게)
        for b in (self.copy_btn, self.delete_btn):
            b.setVisible(True)

    # ================================================================ 배경 작업(공통 run_task)
    def task_busy(self) -> bool:
        """`run_task` 작업이 돌고 있거나 끝난 뒤 결과 처리(UI 스레드)가 아직 남았다."""
        return self._bg_pending is not None or (self._bg is not None and self._bg.isRunning())

    def task_locked(self) -> list[QWidget]:
        """작업 중 끄는 편집 영역: 하위 탭 내용 전부. 바로 저장하는 표·칸(위치 조건 표·적용 PKG 체크·하중 표 조건·PKG 칸·
        [하중 추가] 등)이 배경 작업과 같은 파일(project.json·method.json)을 겹쳐 쓰지 않게 한다. 탭 줄은 그대로(볼 수는 있다)."""
        return [self.tabs.widget(i) for i in range(self.tabs.count())]

    def run_task(self, what: str, fn: Callable[[], Any], done: Callable[[Any], None],
                 buttons: Sequence[QWidget] = ()) -> bool:
        """서비스 호출 `fn`을 배경 스레드에서 돌리고(진행 막대, [미리보기]·[시험 레시피 확정]·`buttons`·하위 탭 내용
        (`task_locked`)은 끈다) 끝나면 UI 스레드에서 `done(결과)`. 실패면 메시지 줄에 오류. 이미 작업 중이면 False.
        `fn`은 project.json을 쓰지 않는다(쓰기는 `done`에서, UI 스레드)."""
        if self.task_busy():
            return False
        self.say(f"{what} 중…")
        self.set_busy(True)
        off = [w for w in (self.generate_btn, self.confirm_btn, *buttons, *self.task_locked()) if w.isEnabled()]
        for w in off:
            w.setEnabled(False)
        task = BackgroundTask(fn, self)
        self._bg_pending = (what, done, off)
        # 바운드 메서드로 연결해야 결과 처리가 UI 스레드(큐 연결)에서 돈다
        task.succeeded.connect(self._bg_ok)
        task.failed.connect(self._bg_failed)
        task.finished.connect(self._bg_finished)
        self._bg = task
        task.start()
        return True

    def _bg_ok(self, result: object) -> None:
        if self._bg_pending is not None:
            self._bg_pending[1](result)

    def _bg_failed(self, exc: object) -> None:
        from ap_pkg_matfit.ui.view_models import describe_error
        what = self._bg_pending[0] if self._bg_pending is not None else "작업"
        self.say(f"{what} 실패 — {describe_error(exc)}", "danger")  # type: ignore[arg-type]

    def _bg_finished(self) -> None:
        self.set_busy(False)
        pending, self._bg_pending = self._bg_pending, None
        for w in (pending[2] if pending is not None else ()):
            w.setEnabled(True)
        self.task_finished()

    def task_finished(self) -> None:
        """`run_task`가 끝난 뒤(버튼을 다시 켠 뒤) 패널이 상태를 다시 맞춘다."""

    # ================================================================ 주 버튼(다음 단계 하나만 파랗게)
    def sync_primary(self) -> None:
        st = self.steps.states
        nxt = self.generate_btn if st[1] != DONE else self.confirm_btn if st[2] != DONE else None
        for b in (self.generate_btn, self.confirm_btn):
            role = "primary" if (b is nxt and b.isEnabled()) else "secondary"
            if b.property("role") != role:
                theme.set_role(role, b)

    def resizeEvent(self, event: QEvent) -> None:
        """왼쪽·오른쪽 폭을 두 시험 같은 비율(`SPLIT_SIZES`)로 — 칸 내용(크기 힌트)에 따라 달라지지 않게."""
        super().resizeEvent(event)
        total = sum(self.split.sizes())
        if not self._user_split and total > 0:
            left = round(total * SPLIT_SIZES[0] / sum(SPLIT_SIZES))
            self.split.setSizes([left, total - left])

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.EnabledChange and obj in (self.generate_btn, self.confirm_btn):
            self.sync_primary()
        elif event.type() == QEvent.Resize and obj is self.tab_split:
            self._fit_diagram()
        return super().eventFilter(obj, event)

    # ================================================================ 2. 모델 페이지와 주고받기(기본 = 할 일 없음)
    def reload_project(self) -> None:
        """프로젝트를 다시 읽는다(편집 중 값은 먼저 저장하거나 지키는 것은 패널 몫)."""

    def packages_changed(self) -> None:
        """PKG 목록이 바뀌었다(가져온 모델 연결 등)."""

    def package_saved(self) -> tuple[str, ...]:
        """[PKG 저장] 뒤: 재확정이 필요한 대상(케이스·레시피)."""
        return ()

    def refresh_steps(self) -> None:
        """단계 표시줄·배지를 다시 계산한다(① PKG는 `PanelContext.pkg_step`)."""

    @property
    def unsaved(self) -> bool:
        """아직 프로젝트에 저장되지 않은 편집이 있다."""
        return False

    def run_panels(self) -> list[Any]:
        """이 패널의 실행 진행 위젯(RunPanel, 실행 이벤트를 받는다)."""
        return []


class _CellDelegate(theme.NumericDelegate):
    """칸 위젯(`setCellWidget` 콤보·숫자 칸)은 칸 전체에 놓는다(테마 칸 여백만큼 줄어 좁은 열에서 글이 잘리지 않게)."""

    def updateEditorGeometry(self, editor: QWidget, option: Any, index: Any) -> None:  # noqa: N802 (Qt 이름)
        view = self.parent()
        if view is not None and view.indexWidget(index) is editor:
            editor.setGeometry(option.rect)
        else:
            super().updateEditorGeometry(editor, option, index)


# 칸 위젯은 행 높이(30) 안에 들어가게 작은 여백(테마 입력 칸 여백·최소 높이는 표 밖 입력 칸용)
CELL_QSS = ("QComboBox, QAbstractSpinBox { padding: 1px 4px; min-height: 0px; } "
            "QComboBox::drop-down { width: 16px; }")


SHORT_ROLE = Qt.UserRole + 1     # 콤보 항목의 짧은 글(닫힌 칸에 보인다, 목록·툴팁은 전체 글)
SETTLE_MS = 1000                 # 칸 콤보: 키·휠로 옮긴 뒤 이만큼 멈추면 그 값으로 정한다(`CellCombo`)


class ElideCombo(QComboBox):
    """좁은 칸의 콤보: 닫힌 칸 글 = 항목의 짧은 글(`SHORT_ROLE`, 없으면 전체 글)을 칸 폭에 맞춰 가운데를 '…'로 줄인다(앞의
    키와 끝이 함께 보이게, 끝을 자르지 않음). 목록은 전체 글, 툴팁 = 전체 글(+ `set_hint` 설명)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._hint = ""
        self.currentIndexChanged.connect(lambda _i: self.sync_tip())

    def set_hint(self, text: str) -> None:
        """툴팁에서 전체 글 다음 줄에 붙는 설명(바꾸면 무엇이 되는지 등)."""
        self._hint = text
        self.sync_tip()

    def sync_tip(self) -> None:
        """툴팁 = 지금 항목의 전체 글 + 설명(신호를 막고 채운 뒤 부른다)."""
        self.setToolTip("\n".join(t for t in (self.currentText(), self._hint) if t))

    def shown_text(self) -> str:
        """지금 닫힌 칸에 보이는 글(줄임 적용)."""
        opt = QStyleOptionComboBox()
        self.initStyleOption(opt)
        short = self.currentData(SHORT_ROLE)
        text = str(short) if short else opt.currentText
        room = self.style().subControlRect(QStyle.CC_ComboBox, opt, QStyle.SC_ComboBoxEditField, self).width() - 2
        return self.fontMetrics().elidedText(text, Qt.ElideMiddle, max(room, 0))

    def paintEvent(self, _event: QEvent) -> None:  # noqa: N802 (Qt 이름)
        p = QStylePainter(self)
        opt = QStyleOptionComboBox()
        self.initStyleOption(opt)
        p.drawComplexControl(QStyle.CC_ComboBox, opt)
        opt.currentText = self.shown_text()
        p.drawControl(QStyle.CE_ComboBoxLabel, opt)


class CellCombo(ElideCombo):
    """표 칸 콤보(바꾸면 바로 저장하는 칸): 목록에서 고르거나(마우스·Enter) 코드로 바꾸면 바로 `committed`. 닫힌 콤보에서
    화살표·글자 키·휠로 옮기는 동안은 정하지 않고(중간 값마다 저장·표 다시 그리기를 하지 않게) Enter·초점 나감·
    `SETTLE_MS` 멈춤 중 먼저 오는 때 한 번 `committed`."""
    committed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._nav = False             # 지금 바뀜이 닫힌 콤보의 키·휠 이동
        self.pending = False          # 옮겼지만 아직 정하지 않음
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(SETTLE_MS)
        self._settle.timeout.connect(self.commit)
        self.currentIndexChanged.connect(self._index_changed)

    def _index_changed(self, _i: int) -> None:
        self.pending = True
        if self._nav:
            self._settle.start()
        else:
            self.commit()

    def commit(self) -> None:
        """옮겨 둔 값을 정한다(`committed`, 정할 것이 없으면 아무것도 하지 않음)."""
        self._settle.stop()
        if self.pending:
            self.pending = False
            self.committed.emit()

    def discard(self) -> None:
        """옮겨 둔 값을 정할 것이 없다고 적는다(`committed` 없이 — 표가 직접 저장할 때: `CaseLoadTable.commit_pending`)."""
        self._settle.stop()
        self.pending = False

    def keyPressEvent(self, event: Any) -> None:  # noqa: N802 (Qt 이름)
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and self.pending:
            self.commit()
            event.accept()
            return
        self._nav = True
        try:
            super().keyPressEvent(event)
        finally:
            self._nav = False

    def wheelEvent(self, event: Any) -> None:  # noqa: N802 (Qt 이름)
        self._nav = True
        try:
            super().wheelEvent(event)
        finally:
            self._nav = False

    def focusOutEvent(self, event: Any) -> None:  # noqa: N802 (Qt 이름)
        super().focusOutEvent(event)
        if self.pending and event.reason() != Qt.PopupFocusReason:
            QTimer.singleShot(0, self, self.commit)     # 초점 이동이 끝난 뒤(정하면 표를 다시 채운다)


class FitTable(theme.Table):
    """테마 표 + 열 폭 상한(`caps` = {열: 최대 폭}): 칸 위젯(콤보) 열이 왼쪽 카드 폭(1280 창)을 넘겨 가로 스크롤이 생기지
    않게 한다. 긴 글은 콤보 목록·툴팁으로 본다. 나머지는 테마 표와 같은 내용 맞춤(마지막 열 stretch). 칸 위젯은 칸 전체·
    작은 여백(`CELL_QSS`). `grow` 열은 마지막 열이 제 글을 다 보이고도 남는 폭만큼 상한을 넘겨 넓힌다."""
    caps: dict[int, int] = {}
    grow: int | None = None

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.setItemDelegate(_CellDelegate(self))
        self.setStyleSheet(CELL_QSS)

    def set_caps(self, caps: dict[int, int], grow: int | None = None) -> None:
        self.caps, self.grow = dict(caps), grow
        self._fit_columns()

    def _schedule_fit(self, *_args: object) -> None:
        if not self._fit_pending:        # 표가 먼저 지워지면 예약도 버린다(문맥 객체 = 표)
            self._fit_pending = True
            QTimer.singleShot(0, self, self._fit_columns)

    def _fit_columns(self) -> None:
        self._fit_pending = False
        n = self.columnCount()
        hh = self.horizontalHeader()
        for c in range(max(n - 1, 0)):
            self.resizeColumnToContents(c)
            w = min(max(hh.sectionSize(c) + 12, 72), 360)
            hh.resizeSection(c, min(w, self.caps.get(c, w)))
        if self.grow is not None and self.grow < n - 1:      # 남는 폭은 이름이 잘린 열에 준다(글 폭까지만)
            g = self.grow
            spare = (self.viewport().width() - sum(hh.sectionSize(c) for c in range(n - 1))
                     - max(self.sizeHintForColumn(n - 1), hh.sectionSizeHint(n - 1)))
            want = min(max(self.sizeHintForColumn(g), hh.sectionSizeHint(g)) + 12, 360)
            if spare > 0 and want > hh.sectionSize(g):
                hh.resizeSection(g, min(want, hh.sectionSize(g) + spare))
        if n and self.caps:          # 늘린 마지막 열이 기본 폭(100)에 걸려 가로 스크롤이 생기지 않게 남은 폭으로
            rest = self.viewport().width() - sum(hh.sectionSize(c) for c in range(n - 1))
            short = hh.sectionSizeHint(n - 1) - rest
            if rest > 0 and short > 0:   # 마지막 열 머리글이 잘리면: 내용·머리글보다 넓은 열(여유)에서 덜어낸다
                slack = {c: hh.sectionSize(c) - max(self.sizeHintForColumn(c), hh.sectionSizeHint(c))
                         for c in range(n - 1)}
                for c in sorted(slack, key=lambda c: -slack[c]):
                    take = min(short, slack[c])
                    if take <= 0:
                        break
                    hh.resizeSection(c, hh.sectionSize(c) - take)
                    short -= take
                rest = self.viewport().width() - sum(hh.sectionSize(c) for c in range(n - 1))
            if 0 < rest < hh.sectionSize(n - 1):
                hh.resizeSection(n - 1, max(rest, hh.minimumSectionSize()))

    def resizeEvent(self, event: QEvent) -> None:  # noqa: N802 (Qt 이름)
        super().resizeEvent(event)
        if self.caps:
            self._schedule_fit()


class _SaveEmphasis(QObject):
    """[하중 저장]은 저장할 하중 편집이 있을 때만 켜진다: 켜지면 강조색(primary)으로 — 하중 미저장은 하중 쪽에서만 알린다(①
    시험 조건 단계는 시험 레시피 편집만 본다). 단추의 자식이라 단추와 함께 지워진다."""

    def __init__(self, button: QPushButton) -> None:
        super().__init__(button)
        button.installEventFilter(self)
        self.eventFilter(button, QEvent(QEvent.EnabledChange))

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802 (Qt 이름)
        if event.type() == QEvent.EnabledChange and isinstance(obj, QPushButton):
            role = "primary" if obj.isEnabled() else "secondary"
            if obj.property("role") != role:
                theme.set_role(role, obj)
        return False


def load_tab_widgets(loads: QWidget) -> tuple[QWidget, QPushButton, QLabel]:
    """'케이스별 하중' 탭(모든 시험 같은 모양): [하중 저장]·[예제 하중 추가](표의 `example_btn`) + 메시지 줄(표의 안내 `notice`·
    저장 오류도 여기 보인다) + 하중 표(`CaseLoadTable`: [하중 추가]·[하중 삭제]·일괄 편집). 저장 줄은 1280×720에서 스크롤 없이 보이게
    표 위에 둔다(시편 설계의 [PKG 저장]·[시편 저장]과 같은 자리)."""
    tab = QWidget()
    lay = QVBoxLayout(tab)
    lay.setContentsMargins(0, 8, 0, 0)
    save = QPushButton("하중 저장")
    save.setEnabled(False)
    save.setToolTip("바꾼 속도·질량·종료 시간·Time step만 케이스에 저장합니다(시험 레시피와 무관, 다시 확정 불필요).")
    msg = QLabel("")
    msg.setWordWrap(True)
    theme.muted(msg)
    notice = getattr(loads, "notice", None)
    if notice is not None:
        notice.connect(lambda text, tone: say(msg, text, tone))
    _SaveEmphasis(save)
    row = QHBoxLayout()
    row.addWidget(save, 0, Qt.AlignTop)
    example = getattr(loads, "example_btn", None)
    if example is not None:
        row.addWidget(example, 0, Qt.AlignTop)
    row.addWidget(msg, 1)
    lay.addLayout(row)
    lay.addWidget(loads, 1)
    return tab, save, msg


def pkg_step_or_todo(ctx: PanelContext | None) -> tuple[str, ...] | None:
    """페이지가 준 ① PKG 상태(없으면 None)."""
    if ctx is None or ctx.pkg_step is None:
        return None
    try:
        return ctx.pkg_step()
    except Exception:  # noqa: BLE001 - 단계 표시는 보조
        return (TODO, "시편 설계 탭에서 저장")


__all__ = ["BADGES", "DIAGRAM_TABS", "DIAGRAM_TITLE", "FIELD_WIDTH", "CellCombo", "ElideCombo", "FitTable", "SETTLE_MS",
           "SHORT_ROLE", "LEFT_MIN_WIDTH", "LibraryBar", "SIDE_NAMES", "TAB_LABELS", "TAB_ORDER", "CheckRow",
           "PanelContext", "StatusBadge", "TestPanelFrame", "ask", "empty_text", "fmt_value", "load_tab_widgets",
           "pkg_step_or_todo", "say", "side_label", "stale_notice"]
