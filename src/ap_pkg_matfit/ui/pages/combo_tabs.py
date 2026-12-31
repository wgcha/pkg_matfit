"""2단계 시험 탭의 '적용 PKG'·'조합 현황' 탭(단계 18 E, 계약 stage18e-recipe-split-ui.md §2).

`AppliesTable` — 행 = 프로젝트 PKG. 열 = ☑ | PKG | 구성 | 미리보기·검사 | 조합 상태 | 케이스 수. ☑(Space·클릭)를 바꾸면 바로
`set_applies`(패널: `RecipeLinkService.set_applies_to`)를 부르고, 거절되면 체크를 되돌리고 사유를 보인다. 방법 검사
(`method_issues`)의 `applies_to.<p>` 오류는 그 행을 빨간 글로. 행을 고르면 `package_selected(p)`(오른쪽 3D·검사가 그 조합).

`ComboMatrix` — 행 PKG × 열 이 탭의 방법. 칸 = 확정(녹) / 재확정 필요(주황) / 미확정(회) / —(적용 안 함), 툴팁 = 사유·해시
8자리·케이스, 고른 칸 사유는 표 아래 한 줄. 편집 없음, 여러 칸 선택. Enter·더블클릭 = `open_cell(방법, PKG)`.
[선택 조합 확정]·[모두 확정](적용 칸 중 확정 아닌 것) → `confirm_requested([(방법, PKG) …])`.

`noun` = 시험 대상을 부르는 말(기본 "PKG", 테이프는 "시편"). 코드의 이름(`packages`·`package_id`)은 어느 쪽이든 같다.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QLabel, QPushButton, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from ap_pkg_matfit.application.method_fields import merge_edits
from ap_pkg_matfit.application.recipe_combos import combo_id
from ap_pkg_matfit.domain.compression_spec import SHAPE_LABELS
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.geometry import is_compression, is_imported, is_tape
from ap_pkg_matfit.ui import combo_model as cm
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.pages.test_panel import FitTable, say
from ap_pkg_matfit.ui.view_models import describe_error

A_ON, A_PKG, A_KIND, A_PREVIEW, A_STATE, A_CASES = range(6)
APPLIES_CAPS = {A_ON: 52, A_PKG: 120, A_PREVIEW: 180}   # 긴 실패 사유는 툴팁으로(1280×720 가로 스크롤 없음)
_log = logging.getLogger(__name__)
STATE_LABEL = {"재확정 필요": "다시 확정 필요"}     # 화면 표시 이름(저장·비교 값은 그대로)
STATE_COLORS = {"확정": ("#DCFCE7", theme.SUCCESS), "재확정 필요": ("#FEF3C7", theme.WARNING),
                "미확정": ("#F3F4F6", theme.TEXT_MUTED)}
NOT_APPLIED = "—"


def package_makeup(pkg: Any) -> str:
    """구성 칸: '적층 n층' / '블록 n'(볼 배열이면 뒤에 '· 볼 배열') / '가져온 모델' / 테이프 시편 종류('DCB'·'ENF'·'듀폰 프레임') / 압축 시편 모양('원기둥'·
    '직육면체'·'원뿔대')."""
    if is_imported(pkg):
        return "가져온 모델"
    if is_tape(pkg):
        return pkg.tape.kind.upper() if pkg.tape is not None else "듀폰 프레임" if pkg.frame is not None else ""
    if is_compression(pkg):
        shape = pkg.compression.shape if pkg.compression is not None else ""
        return SHAPE_LABELS.get(shape, "").partition("(")[0]
    blocks = getattr(pkg, "blocks", ()) or ()
    tail = " · 볼 배열" if getattr(pkg, "balls", None) is not None else ""
    if len(blocks) >= 2:
        return f"블록 {len(blocks)}{tail}"
    return f"적층 {len(pkg.layers)}층{tail}"


def state_text(st: Any) -> str:
    """조합 상태 칸 글: '확정 1a2b3c4d' / '재확정 필요' / '미확정'."""
    if st is None:
        return ""
    return STATE_LABEL.get(str(st.state), str(st.state))


def state_tip(st: Any) -> str:
    parts = [st.combo_id, state_text(st)]
    if st.reason:
        parts.append(st.reason)
    parts.append(f"파일 식별값 {st.recipe_hash[:8] if st.recipe_hash else '-'}")   # v1 변환 직후 재확정 필요는 해시 없음
    parts.append(f"케이스 {', '.join(st.cases)}" if st.cases else "케이스 없음")
    return " · ".join(parts)


class _SpaceToggle(QObject):
    """표에서 Space = 고른 행의 ☑ 칸을 바꾼다(지금 칸이 다른 열이어도)."""

    def __init__(self, table: Any, col: int) -> None:
        super().__init__(table)
        self._table, self._col = table, col

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802 (Qt 이름)
        if event.type() == QEvent.KeyPress and event.key() == Qt.Key_Space:     # type: ignore[attr-defined]
            r = self._table.currentRow()
            it = self._table.item(r, self._col) if r >= 0 else None
            if it is not None and it.flags() & Qt.ItemIsUserCheckable and it.flags() & Qt.ItemIsEnabled:
                it.setCheckState(Qt.Unchecked if it.checkState() == Qt.Checked else Qt.Checked)
                return True
        return False


class AppliesTable(QWidget):
    """적용 PKG 탭. `set_applies`(새 목록 → 저장한 목록, 거절이면 예외)는 패널이 붙인다. `empty` = 대상이 하나도 없을 때
    표에 보일 글(비우면 기본 글)."""
    package_selected = Signal(str)
    changed = Signal()                       # 적용 PKG를 저장함

    def __init__(self, parent: QWidget | None = None, noun: str = "PKG", empty: str = "") -> None:
        super().__init__(parent)
        self.noun = noun
        self.set_applies: Callable[[list[str]], Sequence[str]] | None = None
        self.packages: list[str] = []
        self.applies: list[str] = []
        self._filling = False
        self.table = FitTable(("적용", noun, "구성", "미리보기·검사", "확정 상태", "케이스 수"), empty or
                              f"프로젝트에 {cm.josa(noun, '이/가')} 없습니다. 시편 설계 탭에서 만드세요.")
        self.table.set_caps(APPLIES_CAPS)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)    # 글 칸은 읽기, ☑만 Space·클릭으로
        self._space = _SpaceToggle(self.table, A_ON)
        self.table.installEventFilter(self._space)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        hint = QLabel(f"☑ = 이 시험 레시피를 그 {noun}에 적용(바꾸면 바로 저장). 케이스가 있는 {cm.josa(noun, '은/는')} 뺄 수 "
                      f"없습니다. 행을 고르면 오른쪽에 그 {noun}의 미리보기가 보입니다.")
        hint.setWordWrap(True)
        theme.muted(hint)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.addWidget(hint)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.message)
        self.table.itemChanged.connect(self._item_changed)
        self.table.currentCellChanged.connect(lambda r, *_a: self._row_changed(r))

    def load(self, packages: Sequence[Any], applies: Sequence[str], statuses: Mapping[str, Any],
             previews: Mapping[str, str], errors: Mapping[str, Sequence[str]], cases: Mapping[str, Sequence[str]],
             enabled: bool = True) -> None:
        """packages = 프로젝트 PKG(순서대로), statuses = PKG → ComboStatus(적용한 것만), previews = PKG → 미리보기 글,
        errors = PKG → 방법 검사 오류 글, cases = PKG → 그 조합 케이스."""
        keep = self.current_package()
        self.packages = [p.package_id for p in packages]
        self.applies = list(applies)
        self._filling = True
        try:
            t = self.table
            t.setRowCount(len(self.packages))
            for r, pkg in enumerate(packages):
                p = pkg.package_id
                on = p in self.applies
                st = statuses.get(p) if on else None
                errs = list(errors.get(p, ())) if on else []
                chk = QTableWidgetItem("")
                chk.setFlags((Qt.ItemIsUserCheckable | Qt.ItemIsSelectable | Qt.ItemIsEnabled) if enabled
                             else Qt.ItemIsSelectable)
                chk.setCheckState(Qt.Checked if on else Qt.Unchecked)
                chk.setData(Qt.UserRole, p)
                chk.setToolTip("Space로 켜고 끕니다.")
                ids = tuple(cases.get(p, ())) if on else ()
                vals = (p, package_makeup(pkg), previews.get(p, "") if on else "",
                        state_text(st) if on else NOT_APPLIED, str(len(ids)) if on else "")
                t.setItem(r, A_ON, chk)
                for col, v in zip((A_PKG, A_KIND, A_PREVIEW, A_STATE, A_CASES), vals):
                    it = QTableWidgetItem(v)
                    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
                    t.setItem(r, col, it)
                if st is not None:
                    fg = STATE_COLORS.get(st.state, ("", ""))[1]
                    it = t.item(r, A_STATE)
                    it.setToolTip(state_tip(st))
                    if fg:
                        it.setForeground(QColor(fg))
                t.item(r, A_CASES).setToolTip(", ".join(ids) if ids else "")
                t.item(r, A_PREVIEW).setToolTip(vals[2])
                if errs:
                    for col in range(t.columnCount()):
                        t.item(r, col).setForeground(QColor(theme.FAIL_FG))
                    t.item(r, A_PKG).setToolTip("\n".join(errs))
                    t.item(r, A_PREVIEW).setToolTip("\n".join([vals[2], *errs] if vals[2] else errs))
        finally:
            self._filling = False
        if keep in self.packages:
            self.select_package(keep)

    def current_package(self) -> str | None:
        r = self.table.currentRow()
        return self.packages[r] if 0 <= r < len(self.packages) else None

    def select_package(self, package_id: str) -> None:
        if package_id in self.packages:
            r = self.packages.index(package_id)
            self.table.setCurrentCell(r, A_PKG)
            self.table.selectRow(r)

    def set_checked(self, package_id: str, on: bool) -> None:
        """시험·캡처용: 행의 ☑을 바꾼다(바꾸면 저장된다)."""
        r = self.packages.index(package_id)
        self.table.item(r, A_ON).setCheckState(Qt.Checked if on else Qt.Unchecked)

    def _row_changed(self, r: int) -> None:
        if 0 <= r < len(self.packages) and not self._filling:
            self.package_selected.emit(self.packages[r])

    def _item_changed(self, it: QTableWidgetItem) -> None:
        if self._filling or it.column() != A_ON:
            return
        p = it.data(Qt.UserRole)
        on = it.checkState() == Qt.Checked
        if on == (p in self.applies):
            return
        new = [x for x in self.applies if x != p]
        if on:      # 프로젝트 PKG 순서 자리에 끼운다(프로젝트에 없는 것은 뒤에 그대로)
            rank = {x: i for i, x in enumerate(self.packages)}
            new = sorted([*new, p], key=lambda x: rank.get(x, len(rank)))
        try:
            if self.set_applies is None:
                raise RuntimeError(f"대상 {cm.josa(self.noun, '을/를')} 저장할 곳이 없습니다")
            saved = list(self.set_applies(new))
        except Exception as e:  # noqa: BLE001
            self._filling = True
            try:
                it.setCheckState(Qt.Unchecked if on else Qt.Checked)
            finally:
                self._filling = False
            say(self.message, describe_error(e), "danger")
            return
        self.applies = saved
        say(self.message, f"대상 {self.noun} 저장: {', '.join(saved) or '없음'}", "success")
        self.changed.emit()


class ComboMatrix(QWidget):
    """조합 현황 탭(행 PKG × 열 방법, 편집 없음, 여러 칸 선택)."""
    open_cell = Signal(str, str)                         # 방법 ID, PKG ID
    confirm_requested = Signal(list)                     # [(방법 ID, PKG ID) …]

    def __init__(self, parent: QWidget | None = None, noun: str = "PKG") -> None:
        super().__init__(parent)
        self.noun = noun
        self.packages: list[str] = []
        self.methods: list[str] = []
        self._cells: dict[tuple[int, int], Any] = {}
        self._unlinked: dict[str, tuple[str, ...]] = {}     # 조합 ID → 확정인데 연결 안 된 케이스
        self.table = theme.Table((noun,), "시험 레시피가 없습니다.")
        self.table.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)        # 편집 없음(보기·고르기만)
        self.reason = QLabel("")
        self.reason.setWordWrap(True)
        self.reason.setTextInteractionFlags(Qt.TextSelectableByMouse)
        theme.muted(self.reason)
        self.confirm_sel_btn = QPushButton(f"고른 {noun} 확정")
        self.confirm_sel_btn.setToolTip(f"고른 칸(대상으로 고른 {noun}) 중 확정 안 된 것을 확정합니다(확정했는데 확정 모델이 반영 안 된 "
                                        "케이스가 있으면 반영합니다).")
        self.confirm_all_btn = QPushButton("모두 확정")
        self.confirm_all_btn.setToolTip(f"이 탭의 모든 시험 레시피 × 대상 {noun} 중 확정 안 된 {noun}별 시험 모델을 확정합니다(확정했는데 "
                                        "확정 모델이 반영 안 된 케이스가 있으면 반영합니다).")
        hint = QLabel(f"칸을 고르고 Enter(또는 더블클릭)하면 그 시험 레시피의 대상 {noun} 행으로 갑니다. 여러 칸을 골라 확정할 수 "
                      "있습니다.")
        hint.setWordWrap(True)
        theme.muted(hint)
        row = QHBoxLayout()
        row.addWidget(self.confirm_sel_btn)
        row.addWidget(self.confirm_all_btn)
        row.addStretch(1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.addWidget(hint)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.reason)
        lay.addLayout(row)
        self.table.activated.connect(self._activated)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.confirm_sel_btn.clicked.connect(lambda: self._request(self.selected_cells()))
        self.confirm_all_btn.clicked.connect(lambda: self._request(self.all_cells()))

    def load(self, packages: Sequence[str], methods: Sequence[str], statuses: Sequence[Any],
             unlinked: Mapping[str, Sequence[str]] | None = None) -> None:
        """`unlinked` = 조합 ID → 확정인데 연결 안 된 케이스(그 칸은 "확정 · 미연결 n", 확정 버튼으로 연결)."""
        self.packages, self.methods = list(packages), list(methods)
        self._unlinked = {k: tuple(v) for k, v in (unlinked or {}).items() if v}
        by = {(s.method_id, s.package_id): s for s in statuses if s.package_id}
        t = self.table
        t.clear()
        t.setColumnCount(1 + len(self.methods))
        t.setHorizontalHeaderLabels([self.noun, *self.methods])
        t.setRowCount(len(self.packages))
        self._cells = {}
        for r, p in enumerate(self.packages):
            head = QTableWidgetItem(p)
            head.setFlags(Qt.ItemIsEnabled)
            t.setItem(r, 0, head)
            for c, m in enumerate(self.methods, start=1):
                st = by.get((m, p))
                loose = self._loose(st)
                it = QTableWidgetItem(NOT_APPLIED if st is None else
                                      f"확정 · 반영 안 됨 {len(loose)}" if loose else STATE_LABEL.get(st.state, st.state))
                it.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                if st is not None:
                    bg, fg = STATE_COLORS.get("재확정 필요" if loose else st.state, ("", ""))
                    if bg:
                        it.setBackground(QColor(bg))
                        it.setForeground(QColor(fg))
                    it.setToolTip(state_tip(st) + (f" · 확정 모델이 반영 안 된 케이스 {', '.join(loose)}" if loose else ""))
                    self._cells[(r, c)] = st
                else:
                    it.setToolTip(f"{m}은(는) {p}에 적용하지 않습니다.")
                t.setItem(r, c, it)
        self._selection_changed()

    def _loose(self, st: Any) -> tuple[str, ...]:
        """확정 칸의 연결 안 된 케이스(그 밖은 ())."""
        return self._unlinked.get(st.combo_id, ()) if st is not None and st.state == "확정" else ()

    def _todo(self, st: Any) -> bool:
        """확정 버튼이 할 일이 있는 칸: 확정이 아니거나, 확정인데 연결 안 된 케이스가 있다."""
        return st is not None and (st.state != "확정" or bool(self._loose(st)))

    def sync_buttons(self) -> None:
        """[선택 조합 확정]·[모두 확정]: 확정할 칸이 있을 때만(배경 작업이 끝난 뒤에도 다시 맞춘다)."""
        self.confirm_sel_btn.setEnabled(bool(self.selected_cells()))
        self.confirm_all_btn.setEnabled(bool(self.all_cells()))

    def cell(self, method_id: str, package_id: str) -> Any:
        """(방법, PKG) 칸의 ComboStatus(적용 안 함이면 None)."""
        try:
            key = (self.packages.index(package_id), self.methods.index(method_id) + 1)
        except ValueError:
            return None
        return self._cells.get(key)

    def select_cell(self, method_id: str, package_id: str) -> None:
        if package_id in self.packages and method_id in self.methods:
            self.table.setCurrentCell(self.packages.index(package_id), self.methods.index(method_id) + 1)

    def selected_cells(self) -> list[tuple[str, str]]:
        """고른 칸 중 적용한 조합(확정 아닌 것, 확정인데 연결 안 된 케이스가 있는 것), (방법, PKG)."""
        out = []
        for ix in self.table.selectedIndexes():
            st = self._cells.get((ix.row(), ix.column()))
            if self._todo(st):
                out.append((st.method_id, st.package_id))
        return list(dict.fromkeys(out))

    def all_cells(self) -> list[tuple[str, str]]:
        return [(st.method_id, st.package_id) for (_r, _c), st in sorted(self._cells.items()) if self._todo(st)]

    def _activated(self, index: Any) -> None:
        st = self._cells.get((index.row(), index.column()))
        if st is not None:
            self.open_cell.emit(st.method_id, st.package_id)
        elif index.column() >= 1 and 0 <= index.row() < len(self.packages):
            self.open_cell.emit(self.methods[index.column() - 1], self.packages[index.row()])

    def _selection_changed(self) -> None:
        ix = self.table.currentIndex()
        st = self._cells.get((ix.row(), ix.column())) if ix.isValid() else None
        if st is None:
            self.reason.setText("칸을 고르면 사유가 보입니다.")
        else:
            why = st.reason or ("확정 모델과 지금 조건이 같습니다" if st.state == "확정" else "아직 확정하지 않았습니다")
            h = ""
            loose = self._loose(st)
            if loose:
                h += f" · 확정 모델이 반영 안 된 케이스 {', '.join(loose)} — [고른 {self.noun} 확정]으로 반영"
            self.reason.setText(f"{st.combo_id}: {STATE_LABEL.get(st.state, st.state)} — {why}{h}")
        self.sync_buttons()

    def _request(self, cells: list[tuple[str, str]]) -> None:
        if cells:
            self.confirm_requested.emit(cells)


class ComboLinkState:
    """방법·조합 패널(굽힘·CHIT) 공통: 확정 조합인데 그 확정본에 연결 안 된 케이스(`RecipeLinkService.unlinked_cases`)를
    세고 잇는다. 확정 2단계(케이스 연결, project.json)는 배경 작업이 끝난 뒤 UI 스레드에서 돌아, 그 전에 프로세스가 끝나면
    (강제 종료 등) 스냅샷만 남는다 — 패널을 처음 읽을 때 한 번 자동으로 잇고(`recover_links`, 작업 중이면 건너뜀), 그래도
    남으면 [시험 레시피 확정]·[선택 조합 확정]·[모두 확정]이 잇는다(`RecipeLinkService.relink_combos`). 잇기를 해 봤는데
    남은 케이스(케이스 조건이 확정본과 다름)는 같은 확정본에서는 다시 세지 않는다(버튼이 할 일 없이 켜져 있지 않게)."""
    noun = "PKG"                                         # 시험 대상을 부르는 말(테이프 패널은 "시편")
    design_hint = "시편 설계 탭에서 PKG를 만드세요"      # 대상이 프로젝트에 하나도 없을 때 단계 ②의 안내

    def init_link_state(self) -> None:
        self._unlinked: dict[str, tuple[str, ...]] = {}       # 조합 ID → 확정인데 연결 안 된 케이스(셀 것만)
        self._link_tried: set[tuple[str, str, str]] = set()  # (조합 ID, 확정 해시, 케이스): 잇기를 해 봤는데 남음
        self._link_pass: set[str] = set()                    # 방금 잇기를 한 조합(다음 `read_unlinked`가 남은 것을 적는다)
        self._links_checked = False

    def read_unlinked(self, links: Any, statuses: Sequence[Any]) -> dict[str, tuple[str, ...]]:
        """조합 표를 다시 읽은 뒤: 연결 안 된 케이스를 센다(방금 잇기를 한 조합에 남은 케이스는 해 본 것으로 적고 뺀다)."""
        try:
            raw = links.unlinked_cases(statuses)
        except Exception:  # noqa: BLE001 - 표시는 보조
            _log.exception("확정 모델이 반영 안 된 케이스를 셀 수 없음")
            raw = {}
        h = {s.combo_id: s.recipe_hash or "" for s in statuses}
        for rid in self._link_pass:
            self._link_tried |= {(rid, h.get(rid, ""), c) for c in raw.get(rid, ())}
        self._link_pass = set()
        out = {rid: tuple(c for c in ids if (rid, h.get(rid, ""), c) not in self._link_tried)
               for rid, ids in raw.items()}
        self._unlinked = {rid: ids for rid, ids in out.items() if ids}
        return self._unlinked

    def linked_pass(self, results: Sequence[Any]) -> None:
        """확정 2단계(`link_combos`·`relink_combos`)를 마친 조합을 적는다(성공한 것만)."""
        self._link_pass |= {r.combo_id for r in results if r.error is None}

    def recover_links(self, links: Any, kind: str) -> str:
        """패널을 처음 읽을 때 한 번: 확정 조합에 연결 안 된 케이스가 있으면 잇는다(UI 스레드, 작업 중이면 건너뜀).
        반환 = 안내 글(한 것이 없으면 "")."""
        if self._links_checked:
            return ""
        self._links_checked = True
        if self.task_busy():  # type: ignore[attr-defined]
            return ""
        try:
            pending = links.unlinked_cases(links.combo_table(kind))
            if not pending:
                return ""
            results = links.relink_combos(kind, list(pending))
        except Exception:  # noqa: BLE001 - 다시 읽기는 막지 않는다(버튼으로 이을 수 있다)
            _log.exception("확정된 PKG 케이스 반영 복구 실패")
            return ""
        self.linked_pass(results)
        if not any(r.error is not None or r.linked for r in results):
            return ""  # 이을 수 없는 케이스뿐이면 열 때마다 안내하지 않는다
        lines, _ok = cm.confirm_lines(results, relinked=list(pending))
        return (f"확정된 {self.noun}에 확정 모델이 반영 안 된 케이스가 있어 이었습니다(확정을 마치기 전에 앱이 닫힘 등):\n"
                + "\n".join(lines))

    def save_applies(self, links: Any, kind: str, method_id: str, packages: Sequence[str]) -> Sequence[str]:
        """대상 표의 저장: 표에 보이던 목록에서 사람이 켜고 끈 것만 지금 파일의 목록에 얹는다(다른 곳에서 바꾼 대상을 되돌리지
        않는다). 이 화면이 다루지 않는 대상(`takes`: 테이프 시편, 지운 PKG)은 이때 파일에서도 빠진다."""
        ps = self._app.project_service  # type: ignore[attr-defined]
        with ps.hold_lock():
            known = [p for p in ps.load().packages if self.takes(p)]  # type: ignore[attr-defined]
            now = cm.keep_known({method_id: links.service(kind).method(method_id)}, (), known)[0][method_id]
            shown, mine = (replace(now, applies_to=tuple(x))
                           for x in (self.applies.applies, packages))  # type: ignore[attr-defined]
            return links.set_applies_to(kind, method_id, list(merge_edits(shown, mine, now)[0].applies_to))

    def valid_targets(self, method_id: str, packages: Sequence[Any]) -> tuple[str, ...]:
        """새 방법에 처음 켤 대상: `packages` 중 조합 ID를 만들 수 있는 것."""
        out = []
        for p in packages:
            try:
                combo_id(method_id, p.package_id)
            except MatfitError:
                continue
            out.append(p.package_id)
        return tuple(out)

    def fits(self, package: Any) -> bool:
        """이 탭의 새 시험 레시피가 처음에 켤 만한 대상인가. 치수로도 가리는 시험만 바꾼다."""
        return self.takes(package)  # type: ignore[attr-defined]

    def aim(self, package: Any) -> tuple[list[str], list[Exception]]:
        """새로 저장한 PKG·시편을, 대상이 하나도 없는 이 탭의 시험 레시피에 켠다(시험 레시피를 먼저 만들었을 때). 대상이 이미
        있으면 건드리지 않는다. 반환 = (켠 시험 레시피, 켜지 못한 까닭). 하나가 실패해도 나머지는 계속한다."""
        if not self.takes(package):  # type: ignore[attr-defined]
            return [], []
        app, kind = self._app, self.link_kind  # type: ignore[attr-defined]
        ps, links = app.project_service, app.recipe_links
        done: list[str] = []
        failed: list[Exception] = []
        with ps.hold_lock():
            known = [p for p in ps.load().packages if self.takes(p)]  # type: ignore[attr-defined]
            for mid in links.service(kind).methods():
                try:
                    now = links.service(kind).method(mid)
                except MatfitError:                       # 읽을 수 없는 시험 레시피는 조합 현황이 까닭을 보인다
                    continue
                targets = self.valid_targets(mid, [package])
                if targets and not cm.keep_known({mid: now}, (), known)[0][mid].applies_to:
                    try:
                        links.set_applies_to(kind, mid, targets)
                    except Exception as e:  # noqa: BLE001 - 예: 지운 PKG의 케이스가 남아 그 대상을 뺄 수 없다
                        failed.append(e)
                    else:
                        done.append(mid)
        return done, failed

    def pending_links(self, statuses: Mapping[str, Any]) -> dict[str, tuple[str, ...]]:
        """PKG → 확정인데 연결 안 된 케이스(`statuses` = PKG → ComboStatus, 이 방법 행)."""
        return {p: self._unlinked[st.combo_id] for p, st in statuses.items()
                if st.state == "확정" and self._unlinked.get(st.combo_id)}


__all__ = ["A_CASES", "A_KIND", "A_ON", "A_PKG", "A_PREVIEW", "A_STATE", "AppliesTable",
           "ComboLinkState", "ComboMatrix", "NOT_APPLIED", "STATE_COLORS", "package_makeup", "state_text", "state_tip"]
