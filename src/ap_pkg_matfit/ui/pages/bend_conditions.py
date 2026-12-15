"""위치 조건 표(2. 모델 > 3점굽힘 > 위치 조건): 굽힘선·스팬 이동을 허용하는 시험(`TestKind.placement`)의 케이스.

조건 하나 = 케이스 하나(`CaseSpec`): 전면/후면(orientation), 굽힘선(bend_line), 스팬 좌우 이동(span_offset_mm),
피팅 기준(role = fit, 해제하면 validation). 바꾸면 바로 `update_case`로 저장한다. 기본은 모든 조건이 피팅 기준.
버튼 이름·자리·삭제 확인창은 2단계 공통 틀과 같다([조건 추가]/[조건 삭제], `test_panel.ask`).
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.pages.test_panel import ask, say, side_label
from ap_pkg_matfit.ui.view_models import describe_error

COLUMNS = ("케이스", "전면/후면", "굽힘선", "스팬 이동 [mm]", "피팅 기준")
SIDE_LABELS = {k: side_label(k, "가압") for k in ("front", "rear")}
LINE_LABELS = {"along_width": "폭(W) 방향 — 스팬(span)이 길이 방향",
               "along_length": "길이(L) 방향 — 스팬(span)이 폭 방향"}
CELL_KEYS = {1: "orientation", 2: "bend_line", 3: "span_offset_mm"}   # 열 → 변수 도식 칸 키


def has_placement(case: Any) -> bool:
    """굽힘선·스팬 이동을 쓰는 시험(TestKind.placement)의 케이스인가."""
    return bool(getattr(TEST_KINDS.get(case.test_id), "placement", False))


def new_case_id(base: str, taken: set[str]) -> str:
    stem = base[:56]
    n = 2
    while f"{stem}_p{n}" in taken:
        n += 1
    return f"{stem}_p{n}"


class BendConditionTable(QWidget):
    changed = Signal()

    def __init__(self, service: Any, parent: QWidget | None = None,
                 keep: Callable[[Any], bool] = has_placement) -> None:
        super().__init__(parent)
        self._svc = service
        self._keep = keep
        self.cases: list[Any] = []
        self._filling = False
        self.confirm: Callable[[str], bool] = lambda text: ask(self, "위치 조건 삭제", text)
        self.table = theme.Table(COLUMNS, "위치 조건(케이스)이 없습니다. 케이스별 하중 탭에서 [하중 추가]로 만드세요.")
        self.add_btn = QPushButton("조건 추가")
        self.add_btn.setToolTip("고른 조건(케이스)을 복사해 새 조건을 만듭니다. 시험 데이터는 원본과 함께 씁니다.")
        self.delete_btn = QPushButton("조건 삭제")
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        hint = QLabel("조건 하나 = 케이스 하나입니다. 전면은 패키지 쪽을, 후면은 PCB 쪽을 누릅니다. 피팅 기준을 모두 "
                      "켜면 한 번에 피팅하고, 일부만 켜면 그 조건만 피팅하고 나머지는 검증에 씁니다. 복사한 조건의 시험 "
                      "데이터는 3. 시험 케이스·데이터 탭에서 바꿉니다.")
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
    def load(self, cases: Any) -> None:
        self.cases = [c for c in cases if self._keep(c)]
        self._filling = True
        self.table.setRowCount(len(self.cases))
        shared = getattr(self._svc, "dataset_shared_from", None)
        for r, c in enumerate(self.cases):
            try:
                owner = shared(c.case_id) if shared is not None else None
            except Exception:  # noqa: BLE001 - 표시는 보조
                owner = None
            it = QTableWidgetItem(f"{c.case_id} · 원본 데이터 공유" if owner else c.case_id)
            it.setData(Qt.UserRole, c.case_id)
            if owner:
                it.setToolTip(f"{owner}의 시험 데이터를 그대로 씁니다. 3. 시험 케이스·데이터에서 이 조건의 데이터를 "
                              "등록하면 원본과 분리됩니다.")
            self.table.setItem(r, 0, it)
            side = QComboBox()
            for k, v in SIDE_LABELS.items():
                side.addItem(v, k)
            side.setCurrentIndex(side.findData(c.orientation))
            line = QComboBox()
            for k, v in LINE_LABELS.items():
                line.addItem(v, k)
            line.setCurrentIndex(line.findData(c.bend_line))
            off = QDoubleSpinBox()
            off.setRange(-1000.0, 1000.0)
            off.setDecimals(3)
            off.setSingleStep(0.5)
            off.setValue(float(c.span_offset_mm))
            off.setKeyboardTracking(False)
            fit = QCheckBox()
            fit.setChecked(c.role == "fit")
            for col, w in ((1, side), (2, line), (3, off), (4, fit)):
                self.table.setCellWidget(r, col, w)
            cid = c.case_id
            side.currentIndexChanged.connect(lambda _i, cid=cid: self._save(cid))
            line.currentIndexChanged.connect(lambda _i, cid=cid: self._save(cid))
            off.valueChanged.connect(lambda _v, cid=cid: self._save(cid))
            fit.toggled.connect(lambda _b, cid=cid: self._save(cid))
        self._filling = False
        self.delete_btn.setEnabled(len(self.cases) > 1)

    def row_of(self, case_id: str) -> int:
        return next((r for r, c in enumerate(self.cases) if c.case_id == case_id), -1)

    def set_row(self, case_id: str, *, side: str | None = None, line: str | None = None,
                offset: float | None = None, fit: bool | None = None) -> None:
        """시험용: 행 위젯 값을 바꾼다(바꾸면 저장된다)."""
        r = self.row_of(case_id)
        if side is not None:
            w = self.table.cellWidget(r, 1)
            w.setCurrentIndex(w.findData(side))
        if line is not None:
            w = self.table.cellWidget(r, 2)
            w.setCurrentIndex(w.findData(line))
        if offset is not None:
            self.table.cellWidget(r, 3).setValue(offset)
        if fit is not None:
            self.table.cellWidget(r, 4).setChecked(fit)

    def cell_of(self, widget: Any) -> tuple[int, int]:
        """행 위젯(전면/후면·굽힘선 콤보, 스팬 이동 칸) → (행, 열). 아니면 (-1, -1)."""
        for r in range(self.table.rowCount()):
            for c in CELL_KEYS:
                if self.table.cellWidget(r, c) is widget:
                    return r, c
        return -1, -1

    def row_values(self, r: int) -> dict[str, Any] | None:
        """화면 행의 위치 조건(전면/후면·굽힘선·스팬 이동·피팅 기준), 행이 없으면 None."""
        return self._values(r) if 0 <= r < len(self.cases) else None

    def _values(self, r: int) -> dict[str, Any]:
        return {"orientation": self.table.cellWidget(r, 1).currentData(),
                "bend_line": self.table.cellWidget(r, 2).currentData(),
                "span_offset_mm": float(self.table.cellWidget(r, 3).value()),
                "role": "fit" if self.table.cellWidget(r, 4).isChecked() else "validation"}

    def _save(self, case_id: str) -> bool:
        if self._filling:
            return False
        r = self.row_of(case_id)
        if r < 0:
            return False
        new = replace(self.cases[r], **self._values(r))
        try:
            self._svc.update_case(new)
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return False
        self.cases[r] = new
        geo = self.geometry_problems(case_id)
        if geo:
            self._say(f"저장: {case_id} — ⚠ 이 조건으로는 모델을 만들 수 없습니다: {geo}", "danger")
        else:
            self._say(f"저장: {case_id}", "success")
        self.changed.emit()
        return True

    def geometry_problems(self, case_id: str) -> str:
        """조건의 형상 문제(스팬이 시편보다 길다 등) 한 줄, 없으면 빈 문자열."""
        fn = getattr(self._svc, "case_geometry_issues", None)
        if fn is None:
            return ""
        try:
            return " / ".join(i.message for i in fn(case_id))
        except Exception:  # noqa: BLE001 - 보조 표시
            return ""

    # ---------------------------------------------------------------- 추가·삭제
    def _selected(self) -> Any:
        r = self.table.currentRow()
        return self.cases[r] if 0 <= r < len(self.cases) else (self.cases[0] if self.cases else None)

    def add_condition(self) -> str | None:
        src = self._selected()
        if src is None:
            self._say("복사할 조건(케이스)이 없습니다.", "danger")
            return None
        try:
            taken = {c.case_id for c in self._svc.load().cases}
            cid = new_case_id(src.case_id, taken)
            self._svc.copy_case(src.case_id, cid, join_stages=True)
            self.load(self._svc.load().cases)
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return None
        self.table.selectRow(self.row_of(cid))
        note = getattr(self._svc, "recipe_joins_note", lambda: "")()
        self._say(f"조건 추가: {cid} — 전면/후면·굽힘선·스팬 이동을 고르세요.{note}", "success")
        self.changed.emit()
        return cid

    def delete_selected(self) -> bool:
        r = self.table.currentRow()
        if not (0 <= r < len(self.cases)) or len(self.cases) <= 1:
            return False
        cid = self.cases[r].case_id
        if not self.confirm(f"조건(케이스) '{cid}'을(를) 삭제할까요? 이 케이스를 쓰는 레시피 단계에서도 함께 뺍니다."):
            return False
        try:
            self._svc.delete_case(cid)
            self.load(self._svc.load().cases)
        except Exception as e:  # noqa: BLE001
            self._say(describe_error(e), "danger")
            return False
        self._say(f"삭제: {cid}." + getattr(self._svc, "recipe_refs_note", lambda: "")(), "neutral")
        self.changed.emit()
        return True

    def _say(self, text: str, tone: str) -> None:
        say(self.message, text, tone)
