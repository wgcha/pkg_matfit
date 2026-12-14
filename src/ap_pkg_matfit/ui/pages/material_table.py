"""PKG 탭 재료 물성 표: 재료 키마다 기준값(ρ·ν·E·σy·Etan·침식 키)을 보여 주고 고치게 한다.

- 행 = 패키지의 재료 키(층 표 또는 가져온 패키지 연결 재료), 모델 = 층 표의 재료 모델.
- 프로젝트 기준값이 있으면 그 값을, 없으면 기본값(재료 키 이름으로 고른 일반 물성)을 채워 보여 준다.
  기본값 칸은 기울임·흐린 글씨이고, [PKG 저장] 때 기준값으로 저장된다.
- 재료 모델에 안 쓰는 칸은 잠근다(탄성: σy 이후, 탄소성: 침식 키). 필수 칸이 비면 저장하지 않는다.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import QAbstractItemView, QCheckBox, QLabel, QTableWidgetItem, QVBoxLayout, QWidget

from ap_pkg_matfit.domain.hardening import law_from_params
from ap_pkg_matfit.ui import theme

RHO_SCALE = 1.0e9          # t/mm³ ↔ g/cm³(표시)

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
    """재료 키 × 물성 표. `set_rows`로 채우고 `values()`로 (저장할 값, 지울 키, 오류)를 얻는다."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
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
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(self.extra_check)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.note)
        self._rows: list[tuple[str, str]] = []
        self._loading = False
        self.table.itemChanged.connect(self._edited)

    def _show_extra(self, on: bool) -> None:
        for p in EXTRA:
            self.table.setColumnHidden(2 + PARAMS.index(p), not on)

    # ---- 채우기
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
