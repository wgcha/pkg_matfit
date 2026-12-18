"""PKG 탭 재료 물성 표: 재료 키마다 기준값(ρ·ν·E·σy·Etan·침식 키)을 보여 주고 고치게 한다.

- 행 = 패키지의 재료 키(층 표 또는 가져온 패키지 연결 재료), 모델 = 층 표의 재료 모델.
- 프로젝트 기준값이 있으면 그 값을, 없으면 기본값(재료 키 이름으로 고른 일반 물성)을 채워 보여 준다.
  기본값 칸은 기울임·흐린 글씨이고, [PKG 저장] 때 기준값으로 저장된다.
- 재료 모델에 안 쓰는 칸은 잠근다(탄성: σy 이후, 탄소성: 침식 키). 필수 칸이 비면 저장하지 않는다.
- 아래 탐색 범위 표: 탐색할 수 있는 계수(고정 물성 제외)마다 초기값·하한·상한. 초기값을 고치면 범위가 바로 따라
  바뀐다(자동: ×0.5~×2, Swift 몫 α ±0.3, 모델 한계로 자름). 하한·상한을 고치면 "사용자 지정"으로 고정되고,
  두 칸을 비우면 자동으로 돌아간다. [PKG 저장] 때 사용자 지정 범위만 저장된다(stage14).
- 절대 하한·상한(선택, 한쪽만 가능): 최적화기가 범위를 옮기거나 넓혀도 절대 넘지 않는 선(stage17). 비우면 모델 한계.
  자동 범위도 이 한계로 자른다. 초기값이나 사용자 지정 범위가 한계 밖이면 저장하지 않는다.
- 재료카드 열(단계 18 L2, 계약 stage18 §9.3): 재료 키 다음 칸 = "직접 입력" 또는 연결한 카드(이름 + 값/원본 칩 + 값을
  고쳤으면 "수정됨"). 칸을 누르면 `card_clicked`(창이 카드 고르기 창을 연다). [적용]은 표만 바꾸고(PKG 미저장) 저장 때
  `link_changes()`를 창이 프로젝트에 반영한다. 값 카드 = 행 값을 카드 값으로(카드에 없는 칸은 비움), 모델 = 카드 mode.
  원본 카드 = 값 칸 잠금("카드 원본 사용"), `values()`·탐색 범위에서 빠지고 범위 표에 회색 한 줄. 연결이 없으면 예전 그대로.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace

from PySide6.QtCore import QModelIndex, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QHBoxLayout, QLabel, QPushButton, QSplitter,
                               QStyleOptionViewItem, QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.domain.hardening import law_from_params
from ap_pkg_matfit.domain.materials import ParameterSpec
from ap_pkg_matfit.domain.search_bounds import (SOURCE_KO, KeyBounds, Limit, auto_rule_text, check_bounds,
                                                key_bounds)
from ap_pkg_matfit.application.material_card_library import values_match
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.pages.material_cards_page import CardInfo, set_chip, short_keyword

RHO_SCALE = 1.0e9          # t/mm³ ↔ g/cm³(표시)
# 탐색 범위 표 열
B_LO, B_HI, B_LIM_LO, B_LIM_HI, B_SRC = 2, 3, 4, 5, 6

# (파라미터, 머리글, 표시 배율). 순서 = 열 순서.
COLUMNS: tuple[tuple[str, str, float], ...] = (
    ("rho", "ρ [g/cm³]", RHO_SCALE), ("nu", "ν", 1.0), ("static_e", "E [MPa]", 1.0),
    ("sigma_y", "σy [MPa]", 1.0), ("etan", "Etan [MPa]", 1.0),
    ("tens_stress", "인장 파단응력 [MPa]", 1.0), ("tens_strain", "인장 파단변형률", 1.0),
    ("comp_pressure", "압축 파단압력 [MPa]", 1.0), ("comp_strain", "압축 파단변형률", 1.0),
    # 경화식·동적 계수(선택). 비우면 쓰지 않는다. [경화식·동적 계수 열] 체크로 숨길 수 있다.
    ("dynamic_e", "동적 E [MPa]", 1.0),
    ("swift_k", "Swift K [MPa]", 1.0), ("swift_e0", "Swift ε0", 1.0), ("swift_n", "Swift n", 1.0),
    ("hs_sat", "HS σs [MPa]", 1.0), ("hs_m", "HS m", 1.0), ("hs_p", "HS p", 1.0),
    ("hs_weight", "Swift 몫 α", 1.0), ("curve_eps_max", "곡선 끝 εp", 1.0),
)
PARAMS = tuple(p for p, _h, _s in COLUMNS)
EROSION = ("tens_stress", "tens_strain", "comp_pressure", "comp_strain")
HARDENING = ("swift_k", "swift_e0", "swift_n", "hs_sat", "hs_m", "hs_p", "hs_weight", "curve_eps_max")
EXTRA = ("dynamic_e", *HARDENING)          # 접을 수 있는 열
MODE_NAMES = {"auto": "자동", "elastic": "탄성", "plastic": "탄소성", "plastic_erosion": "탄소성+EROSION"}
# 재료카드 열: 논리 위치는 맨 끝(물성 열 번호 2 + k 그대로), 화면에서는 재료 키 다음으로 옮긴다
C_CARD = 2 + len(COLUMNS)
RAW_MODE = "card"                          # 원본 카드 연결 행의 유효 모드(값 칸 잠금)
EXACT_TEXT_ROLE = Qt.UserRole + 1          # 카드 연결 행 칸: 보인 글과 정확한 값(표시 자릿수 반올림 없이 저장·비교)
EXACT_VALUE_ROLE = Qt.UserRole + 2
CARD_MODE_TIP = "재료카드 연결: 카드가 모델을 정함"
RAW_BG = "#F5F3FF"

# 일반 물성 기본값(교과서 수준 대표값, 사용자가 확인·수정하는 출발점). 재료 키 앞부분으로 고른다.
_DEFAULTS: tuple[tuple[str, Mapping[str, float]], ...] = (
    ("die", {"rho": 2.33e-9, "nu": 0.28, "static_e": 1.3e5, "sigma_y": 1000.0, "etan": 1000.0,
             "tens_strain": 0.01}),
    ("si", {"rho": 2.33e-9, "nu": 0.28, "static_e": 1.3e5, "sigma_y": 1000.0, "etan": 1000.0,
            "tens_strain": 0.01}),
    ("emc", {"rho": 2.0e-9, "nu": 0.3, "static_e": 2.0e4, "sigma_y": 100.0, "etan": 500.0, "tens_strain": 0.03}),
    ("mold", {"rho": 2.0e-9, "nu": 0.3, "static_e": 2.0e4, "sigma_y": 100.0, "etan": 500.0, "tens_strain": 0.03}),
    ("sub", {"rho": 1.9e-9, "nu": 0.3, "static_e": 2.5e4, "sigma_y": 200.0, "etan": 1000.0, "tens_strain": 0.03}),
    ("pcb", {"rho": 1.9e-9, "nu": 0.3, "static_e": 2.5e4, "sigma_y": 200.0, "etan": 1000.0, "tens_strain": 0.03}),
    ("solder", {"rho": 7.4e-9, "nu": 0.35, "static_e": 4.0e4, "sigma_y": 30.0, "etan": 500.0, "tens_strain": 0.2}),
    ("sn", {"rho": 7.4e-9, "nu": 0.35, "static_e": 4.0e4, "sigma_y": 30.0, "etan": 500.0, "tens_strain": 0.2}),
    ("cu", {"rho": 8.9e-9, "nu": 0.34, "static_e": 1.17e5, "sigma_y": 200.0, "etan": 1000.0, "tens_strain": 0.3}),
    ("af", {"rho": 1.2e-9, "nu": 0.35, "static_e": 3.0e3, "sigma_y": 30.0, "etan": 100.0, "tens_strain": 0.05}),
    ("underfill", {"rho": 1.7e-9, "nu": 0.3, "static_e": 8.0e3, "sigma_y": 60.0, "etan": 300.0,
                   "tens_strain": 0.03}),
)
_FALLBACK = {"rho": 2.0e-9, "nu": 0.3, "static_e": 1.0e4, "sigma_y": 100.0, "etan": 100.0, "tens_strain": 0.05}


class FullCellDelegate(theme.NumericDelegate):
    """칸 위젯(재료카드 칸 버튼 등)은 칸 전체를 쓴다(기본은 테마 `QTableView::item` 안쪽 여백을 뺀 글 영역이라 버튼이
    잘렸다). 2. 모델 › PKG 재료카드 칸과 4 › 가상검증 설계안 재료 표가 같이 쓴다."""

    def updateEditorGeometry(self, editor: QWidget, option: QStyleOptionViewItem,  # noqa: N802 (Qt 이름)
                             index: QModelIndex) -> None:
        editor.setGeometry(option.rect)


def _raw_tip(card: CardInfo) -> str:
    return (f"{card.name}: 덱에 원본 카드(MID·곡선 ID만 바꿈)가 들어가고 최적화에서는 고정 재료입니다. "
            "값을 넣으려면 재료카드 칸 → [직접 입력으로].")


def _head(param: str) -> str:
    """열 머리글에서 단위를 뺀 이름(예: "E", "Swift K")."""
    return next(h for p, h, _s in COLUMNS if p == param).split(" [")[0]


def default_props(material: str) -> Mapping[str, float]:
    key = material.lower()
    for prefix, props in _DEFAULTS:
        if key.startswith(prefix):
            return props
    return _FALLBACK


def applicable(mode: str, param: str) -> bool:
    """이 재료 모델이 쓰는 칸인가."""
    if mode == "elastic":
        return param in ("rho", "nu", "static_e", "dynamic_e")
    if mode == "plastic":
        return param not in EROSION
    return True


def required(mode: str, param: str, swift_only: bool = False) -> bool:
    """필수 칸. Swift만 쓰면 초기 항복이 K·ε0^n이라 σy는 필수가 아니다(비워야 한다)."""
    return param in ("rho", "nu", "static_e") or (mode in ("plastic", "plastic_erosion") and param == "sigma_y"
                                                   and not swift_only)


def _shown_default(mode: str, param: str) -> bool:
    """기준값이 없을 때 기본값을 채울 칸: 필수 칸 + 탄소성의 Etan + EROSION의 인장 파단변형률."""
    return (required(mode, param) or (mode in ("plastic", "plastic_erosion") and param == "etan")
            or (mode == "plastic_erosion" and param == "tens_strain"))


class MaterialTable(QWidget):
    """재료 키 × 물성 표. `set_rows`로 채우고 `values()`로 (저장할 값, 지울 키, 오류)를 얻는다.
    사용자가 기준값·탐색 범위를 고치면 `edited`를 보내고, [PKG 저장](`mark_saved`) 전까지 다시 읽어도 그 편집을 지킨다."""
    edited = Signal()                   # 사용자가 기준값이나 탐색 범위를 고쳤다(PKG 미저장)
    card_clicked = Signal(str)          # 재료카드 칸을 눌렀다(재료 키)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # 편집 중인 칸의 표를 신호 안에서 다시 만들지 않게 범위 표 갱신은 다음 이벤트 루프로 미룬다. 자식 타이머라 표와 함께
        # 지워진다(QTimer.singleShot(0, self, 함수)는 그 전에 self가 지워지면 PySide가 함수를 놓지 않아 객체가 남는다).
        self._bounds_timer = QTimer(self)
        self._bounds_timer.setSingleShot(True)
        self._bounds_timer.setInterval(0)
        self._bounds_timer.timeout.connect(self.refresh_bounds)
        self.table = theme.Table(["재료 키", "모델", *(h for _p, h, _s in COLUMNS), "재료카드"], "패키지 재료가 없습니다.")
        self.table.verticalHeader().setDefaultSectionSize(30)
        hh = self.table.horizontalHeader()
        hh.moveSection(hh.visualIndex(C_CARD), 1)     # 화면 순서: 재료 키 | 재료카드 | 모델 | 물성…
        self.table.horizontalHeaderItem(C_CARD).setToolTip("칸을 누르면 재료카드를 고르거나 직접 입력으로 돌립니다.")
        self.table.setItemDelegateForColumn(C_CARD, FullCellDelegate(self.table))
        # theme.Table은 읽기 전용·행 선택이 기본이다: 칸 단위로 고치게 연다(두 번 누르기·F2·바로 입력)
        self.table.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                   | QAbstractItemView.AnyKeyPressed | QAbstractItemView.SelectedClicked)
        self.note = QLabel("칸을 두 번 눌러 초기값(기준값)을 고치고 [PKG 저장]을 누르면 저장됩니다. 최적화는 이 값에서 "
                           "출발하며 시험 레시피 재확정은 필요 없습니다. 기울임 흐린 값은 기본값, 회색 칸은 고른 재료 "
                           "모델이 쓰지 않는 값, 빈 칸은 쓰지 않습니다. 경화식은 Swift(K·ε0·n), HS(σs·m·p, 초기 항복 σy) "
                           "또는 둘 다(+α)를 주고 Etan은 비웁니다.")
        self.extra_check = QCheckBox("경화식·동적 계수 열 보기")
        self.extra_check.setChecked(True)
        self.extra_check.toggled.connect(self._show_extra)
        self.note.setWordWrap(True)
        theme.muted(self.note)
        # 물성 표(왼쪽) | 탐색 범위 표(오른쪽): 세로 공간이 좁아 나란히 둔다. 범위 규칙은 제목 한 줄 + 툴팁.
        self.bounds_title = QLabel("탐색 범위 — 자동: 초기값 ×0.5~×2 · 하한·상한을 고치면 사용자 지정(비우면 자동) · "
                                   "절대 하한·상한: 최적화가 절대 넘지 않는 선(선택)")
        self.bounds_title.setWordWrap(True)
        self.bounds = theme.Table(["계수", "초기값", "하한", "상한", "절대 하한", "절대 상한", "범위"],
                                  "탐색할 계수가 없습니다(초기값을 넣으세요).")
        self.bounds.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.bounds.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                    | QAbstractItemView.AnyKeyPressed | QAbstractItemView.SelectedClicked)
        tip = ("최적화 스터디는 첫 후보로 초기값을 평가하고 이 범위를 탐색합니다. 자동 = 초기값 ×0.5~×2(log 눈금), "
               "Swift 몫 α는 ±0.3, 재료 모델 한계 안으로 자름. 동적 E가 비면 정적 E에서 탐색합니다. 하한·상한을 고치면 "
               "사용자 지정(굵게)으로 고정되고, 두 칸을 비우면 자동으로 돌아갑니다. 절대 하한·상한(선택, 한쪽만 가능)은 "
               "적응형 탐색이 범위를 옮기거나 넓혀도 절대 넘지 않는 선이고 자동 범위도 이 선으로 자릅니다. 비우면 재료 "
               "모델 한계. [PKG 저장] 때 저장됩니다.")
        self.bounds_title.setToolTip(tip)
        self.bounds.setToolTip(tip)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(6)
        ll.addWidget(self.extra_check)
        ll.addWidget(self.table, 1)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(6)
        rl.addWidget(self.bounds_title)
        rl.addWidget(self.bounds, 1)
        self.split = QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(left)
        self.split.addWidget(right)
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 2)
        self.split.setSizes([600, 400])                # 물성 표 : 탐색 범위 표 = 3 : 2(사용자가 끌어 바꿀 수 있다)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self.split, 1)
        lay.addWidget(self.note)
        self._rows: list[tuple[str, str]] = []
        self._loading = False
        self._specs: dict[str, ParameterSpec] = {}
        self._manual: dict[str, tuple[float, float]] = {}
        self._user_bounds: dict[str, tuple[float, float] | None] = {}   # 저장 전 범위 편집(None = 자동으로 되돌림)
        self._limits: dict[str, Limit] = {}
        self._user_limits: dict[str, Limit] = {}       # 저장 전 절대 한계 편집((None, None) = 지움)
        self._dirty = False
        self._bound_keys: list[str] = []
        self._derived: dict[str, str] = {}
        self._saved_cards: dict[str, CardInfo] = {}           # 프로젝트에 저장된 연결(재료 키 → 카드)
        self._pending_cards: dict[str, CardInfo | None] = {}  # [적용]했지만 저장 전(None = 직접 입력으로)
        self._reset: set[str] = set()                         # 다음 set_rows에서 사용자 편집을 버릴 재료(카드 적용)
        self._input_rows: list[tuple[str, str]] = []
        self._baseline: dict[str, float] = {}
        self._card_widgets: dict[str, tuple[QPushButton, QLabel, QLabel]] = {}
        self.table.itemChanged.connect(self._edited)
        self.table.cellClicked.connect(lambda r, c: self._card_cell_clicked(r) if c == C_CARD else None)
        self.bounds.itemChanged.connect(self._bound_edited)

    def _show_extra(self, on: bool) -> None:
        for p in EXTRA:
            self.table.setColumnHidden(2 + PARAMS.index(p), not on)

    # ---- 채우기
    def set_bounds_context(self, specs: Mapping[str, ParameterSpec],
                           manual: Mapping[str, tuple[float, float]],
                           limits: Mapping[str, Limit] | None = None) -> None:
        """재료 모델 파라미터(범위 규칙·한계)와 프로젝트의 사용자 지정 범위·절대 한계. `set_rows` 전에 부른다.
        아직 저장하지 않은 범위·한계 편집은 저장본 위에 다시 얹는다(다시 읽어도 잃지 않는다)."""
        self._specs = dict(specs)
        self._manual = {k: (float(lo), float(hi)) for k, (lo, hi) in manual.items()}
        for k, b in self._user_bounds.items():
            if b is None:
                self._manual.pop(k, None)
            else:
                self._manual[k] = b
        self._limits = dict(limits or {})
        for k, lim in self._user_limits.items():
            if lim == (None, None):
                self._limits.pop(k, None)
            else:
                self._limits[k] = lim

    @property
    def dirty(self) -> bool:
        """[PKG 저장] 뒤 기준값·탐색 범위를 고쳤다."""
        return self._dirty

    def mark_saved(self) -> None:
        """[PKG 저장] 뒤: 지금 값이 저장본이다(저장 전 범위 편집·카드 적용 기록을 비운다)."""
        self._user_bounds.clear()
        self._user_limits.clear()
        self._pending_cards.clear()
        self._dirty = False

    # ---- 재료카드 연결
    def set_cards(self, saved: Mapping[str, CardInfo]) -> None:
        """프로젝트에 저장된 연결(`set_rows` 전에 부른다). [적용]했지만 저장하지 않은 연결은 그 위에 남는다."""
        self._saved_cards = dict(saved)

    def card_of(self, material: str) -> CardInfo | None:
        """지금 표의 연결(저장 전 [적용] 우선)."""
        if material in self._pending_cards:
            return self._pending_cards[material]
        return self._saved_cards.get(material)

    def is_raw(self, material: str) -> bool:
        card = self.card_of(material)
        return card is not None and card.kind == "raw"

    def raw_materials(self) -> list[str]:
        return [m for m, _md in self._rows if self.is_raw(m)]

    def apply_card(self, material: str, card: CardInfo | None) -> None:
        """[적용](카드) 또는 [직접 입력으로](None): 표만 바꾼다(PKG 미저장). 카드를 적용하면 그 행의 이전 편집을 버리고
        카드 값으로 채운다(카드에 없는 칸은 비움). 저장 전 적용한 카드를 풀면 저장본 값으로 돌아가고, 저장된 연결을 풀면
        지금 칸 값을 그대로 둔다."""
        before = self.card_of(material)
        if card is not None or (before is not None and material in self._pending_cards):
            self._reset.add(material)
        if card is None and material not in self._saved_cards:
            self._pending_cards.pop(material, None)
        else:
            self._pending_cards[material] = card
        self.set_rows(self._input_rows, self._baseline)
        self._user_edit()

    def link_changes(self) -> dict[str, CardInfo | None]:
        """[PKG 저장] 때 프로젝트에 반영할 연결 변경 {재료 키: 카드(적용) | None(해제)} — 표에 있는 재료만."""
        mats = set(self.materials())
        return {m: c for m, c in self._pending_cards.items()
                if m in mats and (c is not None or m in self._saved_cards)}

    def card_ids(self) -> set[str]:
        """표가 아는 카드(저장된 연결 + 저장 전 [적용])의 card_id."""
        return {c.card_id for c in (*self._saved_cards.values(), *self._pending_cards.values()) if c is not None}

    def rename_cards(self, names: Mapping[str, str]) -> bool:
        """라이브러리에서 이름이 바뀐 카드 {card_id: 새 이름}: 카드 요약 이름과 재료카드 칸 글만 바꾼다(값·저장 전 적용·
        편집·미저장 상태는 그대로). 바뀐 것이 있으면 True."""
        def renamed(c: CardInfo | None) -> CardInfo | None:
            new = names.get(c.card_id) if c is not None else None
            return replace(c, name=new) if c is not None and new and new != c.name else c
        changed = False
        for cards in (self._saved_cards, self._pending_cards):
            for mat, card in list(cards.items()):
                new = renamed(card)
                if new is not card:
                    cards[mat] = new
                    changed = True
        if not changed:
            return False
        for r, (mat, mode) in enumerate(self._rows):
            self._card_cell(r, mat)
            card = self.card_of(mat)
            if mode == RAW_MODE and card is not None:
                self.table.item(r, 2).setToolTip(_raw_tip(card))
        self._update_card_marks()
        self._fit_card_column()
        return True

    def card_text(self, material: str) -> str:
        """재료카드 칸 글(시험·자동화용): "직접 입력" 또는 "<이름> · 값|원본" (+ " · 수정됨")."""
        card = self.card_of(material)
        if card is None:
            return "직접 입력"
        return f"{card.name} · {'원본' if card.kind == 'raw' else '값'}" + (
            " · 수정됨" if self.card_edited(material) else "")

    def card_button(self, material: str) -> QPushButton:
        return self._card_widgets[material][0]

    def raw_text(self, material: str) -> str:
        """원본 카드 행의 잠긴 값 칸 글."""
        r = self._row_of(material)
        return self.table.item(r, 2).text()

    def _row_of(self, material: str) -> int:
        return next(i for i, (m, _md) in enumerate(self._rows) if m == material)

    def _card_cell_clicked(self, r: int) -> None:
        if 0 <= r < len(self._rows):
            self.card_clicked.emit(self._rows[r][0])

    def _row_numbers(self, r: int) -> dict[str, float] | None:
        """행의 채운 칸 값(내부 단위, 고치지 않은 카드 칸은 정확한 값). 숫자가 아니면 None."""
        _mat, mode = self._rows[r]
        out: dict[str, float] = {}
        for k, (p, _h, scale) in enumerate(COLUMNS):
            it = self.table.item(r, 2 + k)
            text = it.text().strip() if it is not None else ""
            if not text or not applicable(mode, p):
                continue
            if it.data(EXACT_TEXT_ROLE) == text:
                out[p] = float(it.data(EXACT_VALUE_ROLE))
                continue
            try:
                out[p] = float(text) / scale
            except ValueError:
                return None
        return out

    def card_edited(self, material: str) -> bool:
        """값 카드 행의 지금 값이 카드 값과 다른가(상대 1e-9, 칸 집합 같음)."""
        card = self.card_of(material)
        if card is None or card.kind != "value" or material not in self.materials():
            return False
        r = self._row_of(material)
        mode = self._rows[r][1]
        cur = self._row_numbers(r)
        want = {k: v for k, v in card.values if k in PARAMS and applicable(mode, k)}
        return cur is None or not values_match(want, cur)

    def _card_cell(self, r: int, mat: str) -> None:
        """재료카드 칸: [<카드 이름> ▸ | 직접 입력 ▸] + 값/원본 칩 + 수정됨(주황)."""
        card = self.card_of(mat)
        it = QTableWidgetItem("")
        it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        self.table.setItem(r, C_CARD, it)
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(6)
        btn = QPushButton(f"{card.name if card is not None else '직접 입력'} ▸")
        btn.setStyleSheet("QPushButton{padding:1px 8px;min-height:0px;font-weight:500;}")
        btn.setToolTip("재료카드를 고르거나 직접 입력으로 돌립니다." if card is None else
                       f"{card.name} · {card.label} · {card.keyword}\n눌러서 다른 카드를 고르거나 직접 입력으로 돌립니다.")
        btn.clicked.connect(lambda _c=False, m=mat: self.card_clicked.emit(m))
        chip = QLabel("" if card is None else ("원본" if card.kind == "raw" else "값"))
        chip.setStyleSheet("padding:0px 8px;")
        set_chip(chip, "raw" if card is not None and card.kind == "raw" else "value")
        chip.setVisible(card is not None)
        mark = QLabel("수정됨")
        theme.set_tone(mark, "warning")
        mark.setToolTip("카드 값과 다릅니다(같게 되돌리면 사라집니다). 저장하면 이 프로젝트 값으로 씁니다.")
        mark.setVisible(False)
        lay.addWidget(btn)
        lay.addWidget(chip)
        lay.addWidget(mark)
        lay.addStretch(1)
        self.table.setCellWidget(r, C_CARD, box)
        self._card_widgets[mat] = (btn, chip, mark)

    def _update_card_marks(self) -> None:
        for mat, (_b, _c, mark) in self._card_widgets.items():
            mark.setVisible(self.card_edited(mat))

    def _fit_card_column(self) -> None:
        """재료카드 열 폭 = 가장 넓은 칸(버튼 + 칩 + 값 카드면 '수정됨' 자리까지 — 고칠 때 폭이 튀지 않게)."""
        w = 0
        for mat, (btn, chip, mark) in self._card_widgets.items():
            parts = [btn] + ([chip] if not chip.isHidden() else [])
            card = self.card_of(mat)
            if card is not None and card.kind == "value":
                parts.append(mark)
            for p in parts:
                p.ensurePolished()
            w = max(w, sum(p.sizeHint().width() for p in parts) + 6 * (len(parts) - 1) + 8)
        hh = self.table.horizontalHeader()
        hh.resizeSection(C_CARD, max(w + 12, hh.fontMetrics().horizontalAdvance("재료카드") + 28, 110))

    def _user_edit(self) -> None:
        self._dirty = True
        self.edited.emit()

    def _row_mode(self, material: str, layer_mode: str) -> str:
        """행의 유효 모드: 원본 카드 = "card"(값 칸 잠금), 값 카드 = 카드 mode, 연결 없음 = 층 표 모델."""
        card = self.card_of(material)
        if card is None:
            return layer_mode
        return RAW_MODE if card.kind == "raw" else card.mode

    def set_rows(self, rows: Sequence[tuple[str, str]], baseline: Mapping[str, float]) -> None:
        """rows: (재료 키, 모델). 표에서 이미 고친 값은 유지하고, 새 행·새로 쓰는 칸만 기준값 → 기본값으로 채운다.
        카드 연결 행: 저장 전 적용한 값 카드는 카드 값(카드에 없는 칸은 비움), 저장된 연결은 기준값(기본값 없음),
        원본 카드는 값 칸 잠금."""
        prev = {k: v for k, v in self._current_text().items() if k[0] not in self._reset}
        self._reset.clear()
        self._input_rows = [(m, md) for m, md in rows]
        self._baseline = dict(baseline)
        self._loading = True
        try:
            self.table.clearSpans()
            self.table.setRowCount(0)
            self._card_widgets.clear()
            self._rows = [(m, self._row_mode(m, md)) for m, md in rows]
            for r, (mat, mode) in enumerate(self._rows):
                self.table.insertRow(r)
                card = self.card_of(mat)
                model = "원본 카드" if mode == RAW_MODE else MODE_NAMES.get(mode, mode)
                for c, text in ((0, mat), (1, model)):
                    it = QTableWidgetItem(text)
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                    if c == 1 and card is not None:
                        it.setToolTip(CARD_MODE_TIP)
                    self.table.setItem(r, c, it)
                self._card_cell(r, mat)
                if mode == RAW_MODE:
                    self._fill_raw_row(r, card)  # type: ignore[arg-type]
                    continue
                pending = card is not None and mat in self._pending_cards
                card_vals = dict(card.values) if card is not None else {}
                dflt = default_props(mat)
                for k, (p, _h, scale) in enumerate(COLUMNS):
                    it = QTableWidgetItem("")
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    key = f"{mat}.{p}"
                    old = prev.get((mat, p))
                    exact: float | None = None
                    if not applicable(mode, p):
                        it.setFlags(it.flags() & ~Qt.ItemIsEditable & ~Qt.ItemIsEnabled)
                        it.setBackground(QBrush(QColor("#EEF0F3")))
                        it.setToolTip(f"{MODE_NAMES.get(mode, mode)} 모델은 이 값을 쓰지 않습니다.")
                    elif old is not None and old[1]:        # 이번 화면에서 사용자가 고친 값
                        it.setText(old[0])
                    elif pending:                           # 저장 전 적용한 값 카드: 카드 값(없는 칸은 비움)
                        if p in card_vals:
                            exact = float(card_vals[p])
                    elif key in baseline:
                        it.setText(f"{baseline[key] * scale:g}")
                        if card is not None:
                            exact = float(baseline[key])
                    elif card is None and _shown_default(mode, p) and p in dflt:
                        it.setText(f"{dflt[p] * scale:g}")
                        self._mark_default(it)
                    if exact is not None:
                        it.setText(f"{exact * scale:g}")
                        it.setData(EXACT_TEXT_ROLE, it.text())
                        it.setData(EXACT_VALUE_ROLE, exact)
                        it.setData(Qt.UserRole, "card")
                    if required(mode, p) and applicable(mode, p):
                        it.setToolTip((it.toolTip() + " " if it.toolTip() else "") + "필수 값")
                    self.table.setItem(r, 2 + k, it)
        finally:
            self._loading = False
        self._update_card_marks()
        self._fit_card_column()
        self.refresh_bounds()

    def _fill_raw_row(self, r: int, card: CardInfo) -> None:
        """원본 카드 행: 값 칸을 잠그고 한 칸으로 합쳐 "카드 원본 사용 · <키워드>"를 보인다."""
        for k in range(len(COLUMNS)):
            it = QTableWidgetItem("")
            it.setFlags(it.flags() & ~Qt.ItemIsEditable & ~Qt.ItemIsEnabled)
            it.setBackground(QBrush(QColor(RAW_BG)))
            it.setData(Qt.UserRole, "raw")
            self.table.setItem(r, 2 + k, it)
        first = self.table.item(r, 2)
        first.setText(f"카드 원본 사용 · {short_keyword(card.keyword)} (값 칸 잠금)")
        first.setToolTip(_raw_tip(card))
        self.table.setSpan(r, 2, 1, len(COLUMNS))

    @staticmethod
    def _mark_default(it: QTableWidgetItem) -> None:
        f = QFont(it.font())
        f.setItalic(True)
        it.setFont(f)
        it.setForeground(QBrush(QColor("#7A8594")))
        it.setData(Qt.UserRole, "default")
        it.setToolTip("기본값: 확인 후 고치세요. [PKG 저장] 때 기준값으로 저장됩니다.")

    def _edited(self, it: QTableWidgetItem) -> None:
        if self._loading or it.column() < 2 or it.column() >= C_CARD:
            return
        self._loading = True
        try:
            f = QFont(it.font())
            f.setItalic(False)
            it.setFont(f)
            it.setForeground(QBrush())
            it.setData(Qt.UserRole, "user")
            it.setToolTip("")
        finally:
            self._loading = False
        self.refresh_bounds()                           # 초기값을 고치면 자동 범위가 따라 바뀐다(다른 표라 바로 갱신)
        self._update_card_marks()                       # 값 카드 행: 카드 값과 다르면 "수정됨"
        self._user_edit()

    def _current_text(self) -> dict[tuple[str, str], tuple[str, bool]]:
        out: dict[tuple[str, str], tuple[str, bool]] = {}
        for r, (mat, _md) in enumerate(self._rows):
            for k, (p, _h, _s) in enumerate(COLUMNS):
                it = self.table.item(r, 2 + k)
                if it is not None:
                    out[(mat, p)] = (it.text().strip(), it.data(Qt.UserRole) == "user")
        return out

    # ---- 읽기
    def set_value(self, material: str, param: str, text: str) -> None:
        r = next(i for i, (m, _md) in enumerate(self._rows) if m == material)
        self.table.item(r, 2 + PARAMS.index(param)).setText(text)

    def cell_text(self, material: str, param: str) -> str:
        r = next(i for i, (m, _md) in enumerate(self._rows) if m == material)
        return self.table.item(r, 2 + PARAMS.index(param)).text()

    def is_default(self, material: str, param: str) -> bool:
        r = next(i for i, (m, _md) in enumerate(self._rows) if m == material)
        return self.table.item(r, 2 + PARAMS.index(param)).data(Qt.UserRole) == "default"

    def values(self) -> tuple[dict[str, float], list[str], list[str]]:
        """(저장할 기준값 {키: 값(내부 단위)}, 지울 키, 오류 메시지)."""
        vals: dict[str, float] = {}
        clear: list[str] = []
        errs: list[str] = []
        for r, (mat, mode) in enumerate(self._rows):
            if mode == RAW_MODE:
                continue                # 원본 카드 행: 값을 쓰지 않는다(값 쓰기 거부 규칙)
            has_erosion = False
            filled = {p for k, (p, _h, _s) in enumerate(COLUMNS)
                      if self.table.item(r, 2 + k) is not None and self.table.item(r, 2 + k).text().strip()
                      and applicable(mode, p)}
            swift_only = {"swift_k", "swift_e0", "swift_n"} <= filled and not filled & {"hs_sat", "hs_m", "hs_p"}
            row: dict[str, float] = {}
            for k, (p, h, scale) in enumerate(COLUMNS):
                key = f"{mat}.{p}"
                it = self.table.item(r, 2 + k)
                text = it.text().strip() if it is not None else ""
                if not applicable(mode, p):
                    continue            # 이 모델이 안 쓰는 값: 기준값에 있으면 그대로 둔다(모델을 바꿔도 보존)
                if not text:
                    if required(mode, p, swift_only):
                        errs.append(f"{mat} {h.split(' [')[0]}: 필수 값이 비었습니다")
                    else:
                        clear.append(key)
                    continue
                try:
                    v = float(it.data(EXACT_VALUE_ROLE)) if it.data(EXACT_TEXT_ROLE) == text else float(text) / scale
                except ValueError:
                    errs.append(f"{mat} {h.split(' [')[0]}: 숫자가 아닙니다({text})")
                    continue
                vals[key] = v
                row[p] = v
                has_erosion = has_erosion or p in EROSION
            if mode in ("plastic", "plastic_erosion", "auto") and set(row) & set(HARDENING):
                law_in = {p: v for p, v in row.items() if p in (*HARDENING, "sigma_y", "etan")}
                for _name, msg in law_from_params(law_in)[1]:
                    errs.append(f"{mat} 경화식: {msg}")
            if mode == "plastic_erosion" and not has_erosion:
                errs.append(f"{mat}: 탄소성+EROSION에는 파단 값(인장·압축) 중 하나 이상이 필요합니다")
        return vals, clear, errs

    # ---- 탐색 범위
    def _initial(self, r: int, p: str) -> float | None:
        it = self.table.item(r, 2 + PARAMS.index(p))
        text = it.text().strip() if it is not None and it.flags() & Qt.ItemIsEnabled else ""
        try:
            return float(text) if text else None
        except ValueError:
            return None

    def key_bounds(self) -> dict[str, tuple[ParameterSpec, KeyBounds]]:
        """표의 현재 초기값으로 계산한 탐색 범위 {키: (spec, 범위)}: 탐색 가능한 계수(고정 물성 제외)이고 초기값이 있는
        칸. 빈 칸이어도 모델이 대신 쓰는 값이 있으면(동적 E ← 정적 E) 그 값을 초기값으로 넣는다."""
        out: dict[str, tuple[ParameterSpec, KeyBounds]] = {}
        self._derived: dict[str, str] = {}
        for r, (mat, mode) in enumerate(self._rows):
            if mode in ("elastic", RAW_MODE):
                continue                                   # 탄성 모드·원본 카드 재료는 탐색하지 않는다
            for p in PARAMS:
                spec = self._specs.get(p)
                if spec is None or spec.role == "fixed" or not applicable(mode, p):
                    continue
                key = f"{mat}.{p}"
                x0 = self._initial(r, p)
                if x0 is None and spec.initial_from in PARAMS:
                    x0 = self._initial(r, spec.initial_from)
                    if x0 is not None:
                        self._derived[key] = _head(spec.initial_from)
                if x0 is None:
                    continue
                out[key] = (spec, key_bounds(spec, x0, self._manual.get(key), self._limits.get(key)))
        return out

    def refresh_bounds(self) -> None:
        kb = self.key_bounds()
        self._loading = True
        try:
            self.bounds.clearSpans()
            self.bounds.setRowCount(0)
            self._bound_keys = list(kb)
            for r, (key, (spec, b)) in enumerate(kb.items()):
                self.bounds.insertRow(r)
                mat, _, p = key.partition(".")
                unit = next(h for q, h, _s in COLUMNS if q == p).partition(" [")[2].rstrip("]")
                x0 = "-" if b.initial is None else f"{b.initial:g}"
                if key in self._derived:
                    x0 += f" (= {self._derived[key]})"
                lim_lo, lim_hi = b.limit
                cells = (f"{mat} {_head(p)}" + (f" [{unit}]" if unit else ""), x0, f"{b.lower:g}", f"{b.upper:g}",
                         "" if lim_lo is None else f"{lim_lo:g}", "" if lim_hi is None else f"{lim_hi:g}",
                         SOURCE_KO[b.source] + (f" {auto_rule_text(spec)}" if b.source == "auto" else ""))
                errs = check_bounds(key, spec, b)
                for c, text in enumerate(cells):
                    it = QTableWidgetItem(text)
                    if c not in (B_LO, B_HI, B_LIM_LO, B_LIM_HI):
                        it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                    if c in (1, B_LO, B_HI, B_LIM_LO, B_LIM_HI):
                        it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    if (b.source == "manual" and c in (B_LO, B_HI, B_SRC)) or (text and c in (B_LIM_LO, B_LIM_HI)):
                        f = QFont(it.font())
                        f.setBold(True)
                        it.setFont(f)
                    if errs:
                        it.setForeground(QBrush(QColor("#B42318")))
                        it.setToolTip(" / ".join(errs))
                    elif c == 1 and key in self._derived:
                        it.setToolTip(f"값이 비어 있어 모델이 {self._derived[key]} 값을 씁니다. 이 값에서 탐색합니다.")
                    elif c in (B_LO, B_HI):
                        it.setToolTip(f"모델 한계 {spec.lower:g} ~ {spec.upper:g}. 고치면 사용자 지정, 두 칸을 비우면 자동.")
                    elif c in (B_LIM_LO, B_LIM_HI):
                        side = "하한" if c == B_LIM_LO else "상한"
                        model = spec.lower if c == B_LIM_LO else spec.upper
                        it.setToolTip(f"최적화가 절대 넘지 않는 {side}(선택). 비우면 모델 한계 {model:g}. "
                                      "자동 범위도 이 값으로 자릅니다.")
                    self.bounds.setItem(r, c, it)
            for mat in self.raw_materials():               # 원본 카드 재료: 행 대신 회색 한 줄
                r = self.bounds.rowCount()
                self.bounds.insertRow(r)
                for c, text in ((0, f"{mat}.*"), (1, "— 원본 카드 고정: 탐색 대상 아님(최적화 피팅 키에서도 회색)")):
                    it = QTableWidgetItem(text)
                    it.setFlags(Qt.NoItemFlags)
                    it.setForeground(QBrush(QColor(theme.TEXT_FAINT)))
                    it.setData(Qt.UserRole, "raw")
                    self.bounds.setItem(r, c, it)
                self.bounds.setSpan(r, 1, 1, self.bounds.columnCount() - 1)
        finally:
            self._loading = False

    def _bound_edited(self, it: QTableWidgetItem) -> None:
        if (self._loading or it.column() not in (B_LO, B_HI, B_LIM_LO, B_LIM_HI)
                or it.row() >= len(self._bound_keys)):
            return
        if it.column() in (B_LIM_LO, B_LIM_HI):
            self._limit_edited(it.row())
            return
        r = it.row()
        key = self._bound_keys[r]
        lo_t = self.bounds.item(r, B_LO).text().strip()
        hi_t = self.bounds.item(r, B_HI).text().strip()
        if not lo_t and not hi_t:
            self._manual.pop(key, None)                    # 두 칸을 비우면 자동
            self._user_bounds[key] = None
        else:
            cur = self.key_bounds().get(key)
            try:
                lo = float(lo_t) if lo_t else (cur[1].lower if cur else float("nan"))
                hi = float(hi_t) if hi_t else (cur[1].upper if cur else float("nan"))
            except ValueError:
                self._bounds_timer.start()
                return
            self._manual[key] = (lo, hi)
            self._user_bounds[key] = (lo, hi)
        self._user_edit()
        self._bounds_timer.start()

    def _limit_edited(self, r: int) -> None:
        """절대 하한·상한 칸: 빈 칸 = 그쪽 한계 없음(모델 한계). 숫자가 아니면 되돌린다."""
        key = self._bound_keys[r]
        vals: list[float | None] = []
        for c in (B_LIM_LO, B_LIM_HI):
            t = self.bounds.item(r, c).text().strip()
            try:
                vals.append(float(t) if t else None)
            except ValueError:
                self._bounds_timer.start()
                return
        lim: Limit = (vals[0], vals[1])
        if lim == (None, None):
            self._limits.pop(key, None)
        else:
            self._limits[key] = lim
        self._user_limits[key] = lim
        self._user_edit()
        self._bounds_timer.start()

    def set_bound(self, key: str, lower: str, upper: str) -> None:
        """테스트·자동화용: 하한·상한 칸 입력(빈 문자열 둘 = 자동으로)."""
        r = self._bound_keys.index(key)
        self.bounds.item(r, B_LO).setText(lower)
        self.bounds.item(r, B_HI).setText(upper)

    def set_limit(self, key: str, lower: str, upper: str) -> None:
        """테스트·자동화용: 절대 하한·상한 칸 입력(빈 문자열 = 그쪽 한계 없음)."""
        r = self._bound_keys.index(key)
        self.bounds.item(r, B_LIM_LO).setText(lower)
        self.bounds.item(r, B_LIM_HI).setText(upper)

    def manual_bounds(self) -> tuple[dict[str, tuple[float, float]], list[str]]:
        """(저장할 사용자 지정 범위 {키: (하한, 상한)}, 오류). 표에 없는 키(값을 비운 계수)는 버린다."""
        kb = self.key_bounds()
        errs = [f"{k}{e}" for k, (spec, b) in kb.items() if b.source == "manual" for e in check_bounds("", spec, b)]
        return {k: (b.lower, b.upper) for k, (_s, b) in kb.items() if b.source == "manual"}, errs

    def search_limits(self) -> tuple[dict[str, Limit], list[str]]:
        """(저장할 절대 한계 {키: (하한|None, 상한|None)}, 오류: 한계 형식·초기값·범위가 한계 밖). 표에 없는 키는 버린다."""
        kb = self.key_bounds()
        errs = [f"{k}{e}" for k, (spec, b) in kb.items() if b.limited for e in check_bounds("", spec, b)]
        return {k: b.limit for k, (_s, b) in kb.items() if b.limited}, errs

    def materials(self) -> list[str]:
        return [m for m, _md in self._rows]

    def bound_row_texts(self) -> list[str]:
        """탐색 범위 표 행의 글(칸을 ' | '로 이음, 시험·자동화용)."""
        return [" | ".join(self.bounds.item(r, c).text() for c in range(self.bounds.columnCount())
                           if self.bounds.item(r, c) is not None) for r in range(self.bounds.rowCount())]
