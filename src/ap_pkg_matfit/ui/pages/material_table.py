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
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QLabel, QSplitter, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from ap_pkg_matfit.domain.hardening import law_from_params
from ap_pkg_matfit.domain.materials import ParameterSpec
from ap_pkg_matfit.domain.search_bounds import (SOURCE_KO, KeyBounds, Limit, auto_rule_text, check_bounds,
                                                key_bounds)
from ap_pkg_matfit.ui import theme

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

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # 편집 중인 칸의 표를 신호 안에서 다시 만들지 않게 범위 표 갱신은 다음 이벤트 루프로 미룬다. 자식 타이머라 표와 함께
        # 지워진다(QTimer.singleShot(0, self, 함수)는 그 전에 self가 지워지면 PySide가 함수를 놓지 않아 객체가 남는다).
        self._bounds_timer = QTimer(self)
        self._bounds_timer.setSingleShot(True)
        self._bounds_timer.setInterval(0)
        self._bounds_timer.timeout.connect(self.refresh_bounds)
        self.table = theme.Table(["재료 키", "모델", *(h for _p, h, _s in COLUMNS)], "패키지 재료가 없습니다.")
        self.table.verticalHeader().setDefaultSectionSize(30)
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
        self.table.itemChanged.connect(self._edited)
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
        """[PKG 저장] 뒤: 지금 값이 저장본이다(저장 전 범위 편집 기록을 비운다)."""
        self._user_bounds.clear()
        self._user_limits.clear()
        self._dirty = False

    def _user_edit(self) -> None:
        self._dirty = True
        self.edited.emit()

    def set_rows(self, rows: Sequence[tuple[str, str]], baseline: Mapping[str, float]) -> None:
        """rows: (재료 키, 모델). 표에서 이미 고친 값은 유지하고, 새 행·새로 쓰는 칸만 기준값 → 기본값으로 채운다."""
        prev = self._current_text()
        self._loading = True
        try:
            self.table.setRowCount(0)
            self._rows = [(m, md) for m, md in rows]
            for r, (mat, mode) in enumerate(self._rows):
                self.table.insertRow(r)
                for c, text in ((0, mat), (1, MODE_NAMES.get(mode, mode))):
                    it = QTableWidgetItem(text)
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                    self.table.setItem(r, c, it)
                dflt = default_props(mat)
                for k, (p, _h, scale) in enumerate(COLUMNS):
                    it = QTableWidgetItem("")
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    key = f"{mat}.{p}"
                    old = prev.get((mat, p))
                    if not applicable(mode, p):
                        it.setFlags(it.flags() & ~Qt.ItemIsEditable & ~Qt.ItemIsEnabled)
                        it.setBackground(QBrush(QColor("#EEF0F3")))
                        it.setToolTip(f"{MODE_NAMES.get(mode, mode)} 모델은 이 값을 쓰지 않습니다.")
                    elif old is not None and old[1]:        # 이번 화면에서 사용자가 고친 값
                        it.setText(old[0])
                    elif key in baseline:
                        it.setText(f"{baseline[key] * scale:g}")
                    elif _shown_default(mode, p) and p in dflt:
                        it.setText(f"{dflt[p] * scale:g}")
                        self._mark_default(it)
                    if required(mode, p) and applicable(mode, p):
                        it.setToolTip((it.toolTip() + " " if it.toolTip() else "") + "필수 값")
                    self.table.setItem(r, 2 + k, it)
        finally:
            self._loading = False
        self.refresh_bounds()

    @staticmethod
    def _mark_default(it: QTableWidgetItem) -> None:
        f = QFont(it.font())
        f.setItalic(True)
        it.setFont(f)
        it.setForeground(QBrush(QColor("#7A8594")))
        it.setData(Qt.UserRole, "default")
        it.setToolTip("기본값: 확인 후 고치세요. [PKG 저장] 때 기준값으로 저장됩니다.")

    def _edited(self, it: QTableWidgetItem) -> None:
        if self._loading or it.column() < 2:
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
                    v = float(text) / scale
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
            if mode == "elastic":
                continue                                   # 탄성 모드 재료는 탐색하지 않는다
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
