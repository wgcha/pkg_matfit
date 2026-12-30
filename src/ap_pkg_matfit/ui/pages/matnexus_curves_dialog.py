"""MatNexus(사내 물성 DB)에서 시험 데이터 가져오기 창(단계 32, 계약 stage32-matnexus-curves.md §3).

시험 찾기 → 줄을 고르면(반복 시험은 여러 줄) 곡선을 한 건씩 받아 겹쳐 보임 → [가져오기]. 받은 곡선은 `curves`에 남고, 끝점·단위 확인과
등록은 3번 탭이 파일을 고른 때와 같이 한다.
"""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QSplitter, QVBoxLayout,
                               QWidget)

from ap_pkg_matfit.application.matnexus_curves import mixed, opposite, x_kind_of
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.widgets import empty_axes, make_canvas

from .material_cards_page import CappedTable, _error_text, _ro_item, _say
from .matnexus_dialog import MatNexusFindDialog, _server_text

COLUMNS = ("시험 번호", "재료", "시편", "시편 규격", "시험 종류", "조건", "시험일", "비고")
C_NOTE = COLUMNS.index("비고")
ALL_TYPES = "모든 시험 종류"
EMPTY_TEXT = "재료·시편 이름이나 시험 번호를 넣고 [찾기]를 누르세요. 비워 두면 최근 시험을 보입니다."
MORE_TEXT = "시험이 많아 일부만 보입니다. 시험 종류나 검색어로 좁히세요."
PICK_TEXT = "시험 줄을 고르면 곡선을 받아 보입니다. 같은 조건의 반복 시험은 Ctrl·Shift로 함께 고르세요."
X_TEXT = {"displacement": ("변위", "mm", 1e3), "time": ("시간", "s", 1.0)}
MAX_LEGEND = 10
MAX_LINES = 4


def _few(lines: list[str]) -> list[str]:
    """시험을 많이 골라도 그래프가 눌리지 않게 몇 줄만."""
    return lines if len(lines) <= MAX_LINES else [*lines[:MAX_LINES], f"… 외 {len(lines) - MAX_LINES}건"]


class MatNexusCurvesDialog(MatNexusFindDialog):
    """`test_id` = 데이터를 넣을 케이스의 시험. [가져오기]로 닫으면 `curves`에 고른 시험의 곡선이 표 순서로 남는다."""

    def __init__(self, service: Any, owner: QWidget, test_id: str) -> None:
        super().__init__(service, owner, "MatNexus에서 시험 데이터 가져오기", "재료·시편 이름, 시험 번호, 파일 이름")
        self._test_id = test_id
        self._x_kind = x_kind_of(test_id)
        self.rows: tuple[Any, ...] = ()
        self._got: dict[tuple[str, str, str], Any] = {}         # (시험, 가로축, 하중) → 받은 곡선
        self._errors: dict[tuple[str, str, str], str] = {}      # 받지 못한 까닭. 고른 것 가운데 있으면 더 묻지 않는다
        self._round = 0                                         # 다시 찾으면 그 전에 묻던 곡선은 버린다
        self._chosen: dict[str, str] = {}                       # 사용자가 직접 고른 채널("x_channels" | "y_channels" → 키)
        self.curves: tuple[Any, ...] = ()
        self.resize(1120, 720)

        self.type_combo = QComboBox()
        self.type_combo.addItem(ALL_TYPES, None)                # 처음 찾기 전: 케이스의 시험에 맞는 종류를 서비스가 고른다
        self.find_row.insertWidget(1, self.type_combo)
        self.table = CappedTable(COLUMNS, EMPTY_TEXT, {0: 100, 1: 160, 2: 170, 3: 140, 4: 100, 5: 230, 6: 104})
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setMinimumHeight(150)
        self.verdict = _server_text()
        self.canvas, self.figure = make_canvas(6, 2.6)
        self.x_label, self.x_combo = QLabel("가로축"), QComboBox()
        self.y_label, self.y_combo = QLabel("하중"), QComboBox()
        for combo in (self.type_combo, self.x_combo, self.y_combo):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.reduced_check = QCheckBox("점을 줄인 곡선도 가져오기")
        self.retry_btn = QPushButton("다시 받기")
        self.close_btn = QPushButton("닫기")
        self.import_btn = QPushButton("가져오기")
        for b in (self.retry_btn, self.close_btn, self.import_btn):
            b.setAutoDefault(False)
        theme.set_role("primary", self.import_btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(8)
        lay.addLayout(self.find_row)
        lay.addWidget(self.status)
        lower = QWidget()
        ll = QVBoxLayout(lower)
        ll.setContentsMargins(0, 4, 0, 0)
        ll.setSpacing(8)
        ll.addWidget(self.verdict)
        ll.addWidget(self.canvas, 1)
        split = QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(self.table)
        split.addWidget(lower)
        split.setSizes([280, 320])
        lay.addWidget(split, 1)
        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        for w in (self.x_label, self.x_combo, self.y_label, self.y_combo, self.reduced_check):
            bottom.addWidget(w)
        bottom.addStretch(1)
        bottom.addWidget(self.retry_btn)
        bottom.addWidget(self.close_btn)
        bottom.addWidget(self.import_btn)
        lay.addLayout(bottom)

        self.type_combo.activated.connect(lambda _i: self.search())
        self.table.itemSelectionChanged.connect(self._picked)
        self.x_combo.activated.connect(lambda _i: self._choose("x_channels", self.x_combo))
        self.y_combo.activated.connect(lambda _i: self._choose("y_channels", self.y_combo))
        self.retry_btn.clicked.connect(self._retry)
        self.reduced_check.toggled.connect(lambda _on: self._show())
        self.close_btn.clicked.connect(self.reject)
        self.import_btn.clicked.connect(self.take)
        self._show()
        if service.account().ready:
            self.search()

    # ---- 찾기
    def _connected(self) -> None:
        """다른 서버일 수 있다: 시험 종류와 채널을 처음처럼 다시 고르게 한다."""
        self._chosen.clear()
        self.type_combo.clear()
        self.type_combo.addItem(ALL_TYPES, None)

    def _ask(self) -> Callable[[], object]:
        text, type_key = self.search_edit.text(), self.type_combo.currentData()
        return lambda: self._service.search(text, self._test_id, type_key)

    def _found(self, result: Any) -> None:
        self.type_combo.clear()
        self.type_combo.addItem(ALL_TYPES, "")
        for key, label in result.types:
            self.type_combo.addItem(label, key)
        self.type_combo.setCurrentIndex(max(self.type_combo.findData(result.type_key), 0))
        text = f"시험 {len(result.rows)}건" if result.rows else "찾은 시험이 없습니다"
        if result.without:
            text += f" (하중–{X_TEXT[self._x_kind][0]} 기록이 없는 {result.without}건은 뺌)"
        _say(self.status, f"{text}. {MORE_TEXT}" if result.more else f"{text}.")
        self._fill(result.rows)

    def _fill(self, rows: tuple[Any, ...]) -> None:
        self._round += 1
        self._got.clear()
        self.table.blockSignals(True)
        try:
            self.table.setRowCount(0)
            self.rows = tuple(rows)
            for r, run in enumerate(self.rows):
                self.table.insertRow(r)
                note = f"사용 보류: {run.hold}" if run.hold else run.origin
                for c, text in enumerate((run.code, run.material, run.specimen, run.standard, run.type_label,
                                          ", ".join(f"{k} {v}" for k, v in run.conditions), run.tested, note)):
                    it = _ro_item(text, tip=bool(text))
                    if not run.ready:
                        it.setFlags(Qt.ItemIsEnabled)              # 고를 수 없는 줄(MatNexus에서 사용 보류)
                        it.setForeground(QBrush(QColor(theme.TEXT_FAINT)))
                    elif c == C_NOTE:
                        it.setForeground(QBrush(QColor(theme.WARNING)))
                    self.table.setItem(r, c, it)
            self.table.clearSelection()
        finally:
            self.table.blockSignals(False)
        self._picked()

    # ---- 고르기·받기(한 건씩)
    def picked(self) -> list[Any]:
        rows = sorted(i.row() for i in self.table.selectionModel().selectedRows())
        return [self.rows[r] for r in rows if self.rows[r].ready]

    def _picked(self) -> None:
        runs = self.picked()
        self._errors.clear()
        self.reduced_check.setChecked(False)                        # 줄인 곡선을 쓸지는 고를 때마다 정한다
        for combo, lab, name in ((self.x_combo, self.x_label, "x_channels"), (self.y_combo, self.y_label, "y_channels")):
            shared = [c for c in (getattr(runs[0], name) if runs else ()) if all(c in getattr(r, name) for r in runs)]
            combo.clear()
            for key, label in shared:
                combo.addItem(label, key)
            combo.setCurrentIndex(max(combo.findData(self._chosen.get(name, "")), 0) if shared else -1)
            for w in (combo, lab):
                w.setVisible(len(shared) > 1)                       # 고를 것이 있을 때만
        self._next()

    def _choose(self, name: str, combo: QComboBox) -> None:
        self._chosen[name] = combo.currentData()
        self._retry()

    def _retry(self) -> None:
        self._errors.clear()
        self.reduced_check.setChecked(False)
        self._next()

    def _key(self, run: Any) -> tuple[str, str, str]:
        return run.run_id, self.x_combo.currentData(), self.y_combo.currentData()

    def _next(self) -> None:
        """고른 시험 가운데 아직 받지 않은 것 하나를 받는다. 받는 중이면 끝난 뒤에 다시 온다(서버에는 한 번에 한 건만 묻는다)."""
        if self._fetching.busy:
            self._show()
            return
        runs = self.picked()
        run = next((r for r in runs if self._key(r) not in self._got), None)
        if run is not None and None not in self._key(run) and not self._failed(runs):
            key, asked = self._key(run), self._round

            def got(curve: Any) -> None:
                if asked == self._round:
                    self._got[key] = curve
                self._next()

            def failed(e: BaseException) -> None:
                if asked == self._round:
                    self._errors[key] = _error_text(e)
                self._next()

            self._fetching.start(lambda: self._service.fetch(run, self._test_id, key[1], key[2]), got, failed)
        self._show()

    def _failed(self, runs: list[Any]) -> str:
        """고른 시험 가운데 받지 못한 것의 까닭."""
        run = next((r for r in runs if self._key(r) in self._errors), None)
        return "" if run is None else f"{run.code}: {self._errors[self._key(run)]}" if len(runs) > 1 else self._errors[self._key(run)]

    # ---- 보이기
    def _show(self) -> None:
        runs = self.picked()
        got = [c for c in (self._got.get(self._key(r)) for r in runs) if c is not None]
        good = [c for c in got if not c.problem]
        reduced = any(c.reduced for c in good)
        self.reduced_check.setVisible(reduced)
        self.retry_btn.setVisible(bool(self._failed(runs)))
        done = bool(runs) and len(good) == len(runs) and not opposite(good)
        self.import_btn.setEnabled(done and (not reduced or self.reduced_check.isChecked()))
        self.import_btn.setText(f"{len(runs)}개 가져오기" if len(runs) > 1 else "가져오기")
        self._say_state(runs, got)
        self._draw(good)

    def _say_state(self, runs: list[Any], got: list[Any]) -> None:
        if not runs:
            _say(self.verdict, PICK_TEXT)
            return
        if None in self._key(runs[0]):
            _say(self.verdict, "고른 시험들이 함께 가진 가로축·하중 기록이 없습니다. 같은 종류의 시험만 고르세요.", "danger")
            return
        if error := self._failed(runs):
            _say(self.verdict, error, "danger")
            return

        def named(c: Any, text: str) -> str:
            return f"{c.run.code}: {text}" if len(runs) > 1 else text

        problems = [named(c, c.problem) for c in got if c.problem]
        if problems:
            _say(self.verdict, "\n".join(["가져올 수 없는 시험이 있습니다.", *_few(problems)] if len(runs) > 1 else problems), "danger")
            return
        if other := opposite(got):
            _say(self.verdict, f"{other}. 부호가 같은 시험끼리 나누어 가져오세요.", "danger")
            return
        lines = _few([named(c, c.reduced) for c in got if c.reduced])
        if lines:
            lines.append("빠르게 기록한 시험은 최대 하중이나 하중이 오르는 구간이 달라질 수 있습니다. 그래도 쓰려면 아래 [점을 줄인 곡선도 "
                         "가져오기]를 켜고, 모든 점이 필요하면 MatNexus에서 원본 파일을 내려받아 [찾아보기...]로 넣으세요.")
        lines += _few([named(c, w) for c in got for w in c.warnings])
        first = [r for r in runs if r.x_channels[0][0] != self.x_combo.currentData()]
        if first and self._chosen.get("x_channels") != self.x_combo.currentData():
            lines.append(f"{first[0].x_channels[0][1]} 기록이 없는 시험이 섞여 있어 {self.x_combo.currentText()}(으)로 맞췄습니다.")
        if other := mixed(runs):
            lines.append(f"{other}. 한 케이스에는 같은 조건의 반복 시험만 넣으세요.")
        if len(got) < len(runs):
            _say(self.verdict, "\n".join([f"곡선을 받는 중… ({len(got)}/{len(runs)})", *lines]))
        else:
            points = ", ".join(_few([named(c, f"점 {len(c.x):,}개") for c in got]))
            _say(self.verdict, "\n".join(lines) or f"받았습니다 — {points}", "warning" if lines else "neutral")

    def _draw(self, curves: list[Any]) -> None:
        self.figure.clear()
        ax = self.figure.add_subplot(111)
        if not curves:
            empty_axes(ax, "")
        else:
            name, unit, factor = X_TEXT[self._x_kind]
            for c in curves:
                ax.plot([v * factor for v in c.x], c.y, linewidth=1.4, label=c.run.code)
            theme.style_axes(ax, grid_axis="both")
            ax.set_xlabel(f"{name} [{unit}]")
            ax.set_ylabel("하중 [N]")
            if len(curves) <= MAX_LEGEND:
                ax.legend(loc="best", fontsize=7.5)
        self.canvas.draw_idle()

    def take(self) -> None:
        self.curves = tuple(self._got[self._key(r)] for r in self.picked())
        self.accept()
