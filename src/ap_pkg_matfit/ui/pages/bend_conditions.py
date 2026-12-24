"""위치 조건 표(2. 모델 > 3점굽힘 > 위치 조건, 단계 18 E): 굽힘 시험 레시피(방법)의 조건(`BendMethodCondition`).

조건 하나 = 한 행: 키(자동 front/rear/front_2, 만든 뒤 고정) | 전면/후면 | 굽힘선 | 스팬 이동 | 케이스 수(툴팁 = 케이스 ID).
4점 굽힘(위치 조건이 없는 시험, `TestKind.placement`)은 굽힘선·스팬 칸을 끈다. 바꾸면 바로 저장한다(`save`, 패널이
`RecipeLinkService.save_method` = 방법 저장 + 적용 PKG 케이스 조건 사본). [조건 추가] = 고른 행 복사, [조건 삭제] = 확인창 →
그 조건을 쓰는 케이스가 있으면 저장이 거절된다(사유 그대로 표시). 피팅 기준(역할)은 3단계에서 정한다. 저장은 바꾼 칸만 지금
파일에 얹는다(패널의 `save`): 도구나 다른 창이 그사이 바꾼 조건을 되돌리지 않는다.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.method_fields import SPAN_OFFSET_LIMITS
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.pages.test_panel import SHORT_ROLE, ElideCombo, FitTable, ask, say, side_label
from ap_pkg_matfit.ui.view_models import describe_error

COLUMNS = ("키", "전면/후면", "굽힘선", "스팬 이동 [mm]", "케이스 수")
SIDE_LABELS = {k: side_label(k, "가압") for k in ("front", "rear")}
LINE_LABELS = {"along_width": "폭(W) 방향 — 스팬이 길이 방향",
               "along_length": "길이(L) 방향 — 스팬이 폭 방향"}
# 닫힌 칸에 보이는 짧은 글(좁은 열에서 글 가운데가 잘리지 않게, 목록·툴팁은 위 전체 글)
SIDE_SHORT = {"front": "전면(패키지)", "rear": "후면(PCB)"}
LINE_SHORT = {"along_width": "폭(W) 방향", "along_length": "길이(L) 방향"}
CELL_KEYS = {1: "orientation", 2: "bend_line", 3: "span_offset_mm"}   # 열 → 변수 도식 칸 키
HINT = ("조건 하나가 한 위치입니다(전면 = 패키지 쪽, 후면 = PCB 쪽 가압). 바꾸면 바로 저장하고 이 조건을 쓰는 케이스에도 "
        "씁니다. 케이스는 케이스별 하중 탭에서 조건·PKG를 골라 만듭니다.")


def new_key(orientation: str, taken: set[str]) -> str:
    """새 조건 키: 방향 이름(front/rear), 겹치면 `_2`, `_3` …"""
    if orientation not in taken:
        return orientation
    n = 2
    while f"{orientation}_{n}" in taken:
        n += 1
    return f"{orientation}_{n}"


def has_placement(test_id: str) -> bool:
    """굽힘선·스팬 이동을 쓰는 시험(TestKind.placement)인가."""
    return bool(getattr(TEST_KINDS.get(test_id), "placement", False))


class MethodConditionTable(QWidget):
    """방법 조건 표. `load(method, cases)`로 채우고, 칸을 바꾸면 `save(새 방법)`을 부른다(성공하면 `changed`)."""
    changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.method: Any = None
        self.cases: dict[str, tuple[str, ...]] = {}
        self._filling = False
        self.save: Callable[[Any], Sequence[str]] | None = None      # 패널이 붙인다(방법 저장)
        self.taken: Callable[[], Sequence[str]] = tuple              # 표 말고도 이미 쓰는 키(패널이 지금 파일에서 읽는다)
        self.confirm: Callable[[str], bool] = lambda text: ask(self, "위치 조건 삭제", text)
        self.table = FitTable(COLUMNS, "조건이 없습니다. 시험 레시피를 만들거나 [조건 추가]를 누르세요.")
        self.table.set_caps({1: 120, 2: 130})          # 전면/후면·굽힘선 콤보(긴 글은 목록·툴팁)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)      # 칸 위젯으로만 고친다(키·케이스 수는 읽기)
        self.add_btn = QPushButton("조건 추가")
        self.add_btn.setToolTip("고른 조건을 복사해 새 조건을 만듭니다(ID는 자동).")
        self.delete_btn = QPushButton("조건 삭제")
        self.delete_btn.setToolTip("고른 조건을 지웁니다. 이 조건을 쓰는 케이스가 있으면 지울 수 없습니다.")
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        hint = QLabel(HINT)
        hint.setWordWrap(True)
        theme.muted(hint)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(hint)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        row.addWidget(self.add_btn)
        row.addWidget(self.delete_btn)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(self.message)
        self.add_btn.clicked.connect(lambda: self.add_condition())
        self.delete_btn.clicked.connect(lambda: self.delete_selected())

    # ---------------------------------------------------------------- 표
    def load(self, method: Any, cases: Mapping[str, Sequence[str]] | None = None) -> None:
        """방법 조건을 채운다. cases = 조건 키 → 그 조건을 쓰는 케이스 ID."""
        self.method = method
        self.cases = {k: tuple(v) for k, v in (cases or {}).items()}
        conds = tuple(method.conditions) if method is not None else ()
        placement = method is not None and has_placement(method.test_id)
        self._filling = True
        try:
            self.table.setRowCount(len(conds))
            for r, c in enumerate(conds):
                key = QTableWidgetItem(c.key)
                key.setData(Qt.UserRole, c.key)
                key.setToolTip(f"조건 ID {method.method_id}:{c.key} (만든 뒤 고정)")
                self.table.setItem(r, 0, key)
                side = ElideCombo()
                for k, v in SIDE_LABELS.items():
                    side.addItem(v, k)
                    side.setItemData(side.count() - 1, SIDE_SHORT[k], SHORT_ROLE)
                side.setCurrentIndex(side.findData(c.orientation))
                line = ElideCombo()
                for k, v in LINE_LABELS.items():
                    line.addItem(v, k)
                    line.setItemData(line.count() - 1, LINE_SHORT[k], SHORT_ROLE)
                line.setCurrentIndex(line.findData(c.bend_line))
                for cb, n in ((side, 8), (line, 10)):      # 닫힌 칸은 짧은 글, 전체 글은 목록·툴팁(1280 폭, 가로 스크롤 없이)
                    cb.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
                    cb.setMinimumContentsLength(n)
                    cb.sync_tip()
                off = QDoubleSpinBox()
                off.setRange(*SPAN_OFFSET_LIMITS)
                off.setDecimals(3)
                off.setSingleStep(0.5)
                off.setValue(float(c.span_offset_mm))
                off.setKeyboardTracking(False)
                line.setEnabled(placement)
                off.setEnabled(placement)
                if not placement:
                    line.set_hint("4점 굽힘은 굽힘선·스팬 이동을 쓰지 않습니다.")
                    off.setToolTip("4점 굽힘은 굽힘선·스팬 이동을 쓰지 않습니다.")
                ids = self.cases.get(c.key, ())
                n = QTableWidgetItem(str(len(ids)))
                n.setToolTip(", ".join(ids) if ids else "이 조건을 쓰는 케이스가 없습니다.")
                for col, w in ((1, side), (2, line), (3, off)):
                    self.table.setCellWidget(r, col, w)
                self.table.setItem(r, 4, n)
                k = c.key
                side.currentIndexChanged.connect(lambda _i, k=k: self._save_row(k))
                line.currentIndexChanged.connect(lambda _i, k=k: self._save_row(k))
                off.valueChanged.connect(lambda _v, k=k: self._save_row(k))
        finally:
            self._filling = False
        on = method is not None
        self.add_btn.setEnabled(on and bool(conds))
        self.delete_btn.setEnabled(on and len(conds) > 1)

    def keys(self) -> list[str]:
        return [c.key for c in self.method.conditions] if self.method is not None else []

    def row_of(self, key: str) -> int:
        return self.keys().index(key) if key in self.keys() else -1

    def cell_of(self, widget: Any) -> tuple[int, int]:
        """행 위젯(전면/후면·굽힘선 콤보, 스팬 이동 칸) → (행, 열). 아니면 (-1, -1)."""
        for r in range(self.table.rowCount()):
            for c in CELL_KEYS:
                if self.table.cellWidget(r, c) is widget:
                    return r, c
        return -1, -1

    def row_values(self, r: int) -> dict[str, Any] | None:
        """화면 행의 위치 조건(전면/후면·굽힘선·스팬 이동), 행이 없으면 None."""
        if not (0 <= r < self.table.rowCount()) or self.table.cellWidget(r, 1) is None:
            return None
        return {"orientation": self.table.cellWidget(r, 1).currentData(),
                "bend_line": self.table.cellWidget(r, 2).currentData(),
                "span_offset_mm": float(self.table.cellWidget(r, 3).value())}

    def shows(self, method: Any) -> bool:
        """표의 행과 칸이 `method`의 조건과 같은가(칸의 표시 정밀도 안에서)."""
        t = self.table
        keys = [t.item(r, 0).data(Qt.UserRole) if t.item(r, 0) is not None else None for r in range(t.rowCount())]
        return keys == [c.key for c in method.conditions] and all(
            self._edited(r, c) == c for r, c in enumerate(method.conditions))

    def _edited(self, r: int, cond: Any) -> Any:
        """행 `r`의 화면 값을 쓴 조건. 스팬 이동은 화면에 보이던 값 그대로면 원래 값(정확한 값, 칸 범위 밖 값)을 지킨다."""
        vals = self.row_values(r)
        if vals is None:
            return cond
        off = self.table.cellWidget(r, 3)
        shown = min(max(float(cond.span_offset_mm), off.minimum()), off.maximum())
        if abs(vals["span_offset_mm"] - shown) < 5e-4:
            vals["span_offset_mm"] = cond.span_offset_mm
        return replace(cond, **vals)

    def _save_row(self, key: str) -> bool:
        if self._filling or self.method is None:
            return False
        r = self.row_of(key)
        if r < 0:
            return False
        old = self.method.conditions[r]
        new = self._edited(r, old)
        if new == old:
            return False
        conds = tuple(new if c.key == key else c for c in self.method.conditions)
        return self._commit(replace(self.method, conditions=conds), f"저장: 조건 {key}")

    def _commit(self, method: Any, done: str) -> bool:
        """방법 저장(실패면 표를 저장본으로 되돌리고 사유). 조건 사본을 쓴 케이스가 있으면 안내에 붙인다."""
        if self.save is None:
            return False
        try:
            synced = tuple(self.save(method))
        except Exception as e:  # noqa: BLE001
            self.load(self.method, self.cases)
            self._say(describe_error(e), "danger")
            return False
        self.method = method
        note = f" — 케이스 {', '.join(synced)}에도 썼습니다" if synced else ""
        self._say(done + note + ".", "success")
        self.changed.emit()
        return True

    # ---------------------------------------------------------------- 추가·삭제
    def _selected(self) -> Any:
        r = self.table.currentRow()
        conds = self.method.conditions if self.method is not None else ()
        return conds[r] if 0 <= r < len(conds) else (conds[0] if conds else None)

    def add_condition(self) -> str | None:
        src = self._selected()
        if src is None:
            self._say("복사할 조건이 없습니다.", "danger")
            return None
        try:
            key = new_key(src.orientation, {*self.keys(), *self.taken()})
        except Exception as e:  # noqa: BLE001 - 그사이 시험 레시피가 지워짐 등
            self._say(describe_error(e), "danger")
            return None
        new = replace(src, key=key)
        if not self._commit(replace(self.method, conditions=(*self.method.conditions, new)),
                            f"조건 추가: {key} — 전면/후면·굽힘선·스팬 이동을 고르세요"):
            return None
        r = self.row_of(key)
        self.table.selectRow(r)
        self.table.setCurrentCell(r, 1)
        return key

    def delete_selected(self) -> bool:
        r = self.table.currentRow()
        if self.method is None or not (0 <= r < len(self.method.conditions)) or len(self.method.conditions) <= 1:
            return False
        key = self.method.conditions[r].key
        used = self.cases.get(key, ())
        if used:
            self._say(f"조건 {key}을(를) 쓰는 케이스가 있어 지울 수 없습니다: {', '.join(used)} — 케이스별 하중 탭에서 "
                      "그 케이스의 조건을 바꾸거나 지운 뒤 다시", "danger")
            return False
        if not self.confirm(f"조건 '{key}'을(를) 삭제할까요?"):
            return False
        conds = tuple(c for c in self.method.conditions if c.key != key)
        return self._commit(replace(self.method, conditions=conds), f"삭제: 조건 {key}")

    def _say(self, text: str, tone: str) -> None:
        say(self.message, text, tone)


__all__ = ["CELL_KEYS", "COLUMNS", "HINT", "LINE_LABELS", "LINE_SHORT", "MethodConditionTable", "SIDE_LABELS",
           "SIDE_SHORT", "has_placement", "new_key"]
