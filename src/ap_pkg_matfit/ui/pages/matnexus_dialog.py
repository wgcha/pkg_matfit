"""MatNexus(사내 물성 DB)에서 재료카드 가져오기 창(단계 31, 계약 stage31-matnexus.md §4).

- `MatNexusFindDialog`: 찾기 줄(검색 칸·[찾기]·[연결 설정…])과 상태 글. 시험 데이터 가져오기 창(`matnexus_curves_dialog`)과 함께 쓴다.
- `MatNexusDialog`: 재료 찾기 → 줄을 고르면 카드를 받아 판정·본문을 보임 → [라이브러리에 등록]. 창은 닫지 않아 이어서 고를 수 있다.
- `MatNexusAccountDialog`: 서버 주소와 토큰. 서버에서 확인된 것만 저장한다.

네트워크 호출은 배경에서 하고(`start_task`), 창보다 오래 사는 라이브러리 화면이 작업을 가진다. 늦게 온 답은 요청 번호로 버린다.
"""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.matnexus_service import TOKEN_PLACE
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._tasks import start_task

from .material_cards_page import CappedTable, _error_text, _ro_item, _say, chip_label, kind_text, set_chip

COLUMNS = ("재료 번호", "재료", "카드 형식", "사용 목적", "카드 번호", "상태")
EMPTY_TEXT = "재료 이름·번호나 적용 제품을 넣고 [찾기]를 누르세요. 비워 두면 최근 재료를 보입니다."
NOTHING_TEXT = "찾은 재료가 없습니다."
MORE_TEXT = "재료가 많아 일부만 보입니다. 검색어로 좁히세요."
PICK_TEXT = "카드 줄을 고르면 내용을 받아 보입니다."


class _Requests(QObject):
    """배경 호출 하나씩: 새로 부르거나 `drop`하면 앞 호출의 답은 버린다."""

    def __init__(self, parent: QWidget, owner: QObject) -> None:
        super().__init__(parent)
        self._owner = owner
        self._serial = 0
        self._handlers: tuple[Callable[[Any], None], Callable[[BaseException], None]] | None = None

    def start(self, fn: Callable[[], object], done: Callable[[Any], None],
              failed: Callable[[BaseException], None]) -> None:
        self._serial += 1
        self._handlers = (done, failed)
        serial = self._serial

        def work() -> tuple[int, object, BaseException | None]:
            try:
                return serial, fn(), None
            except Exception as e:  # noqa: BLE001 - 화면에 문구로 보인다
                return serial, None, e

        start_task(work, self._owner, self._finished, self._crashed)

    def drop(self) -> None:
        self._serial += 1
        self._handlers = None

    @property
    def busy(self) -> bool:
        return self._handlers is not None

    def _finished(self, answer: object) -> None:
        serial, result, error = answer  # type: ignore[misc]
        if serial != self._serial or self._handlers is None:
            return
        done, failed = self._handlers
        self._handlers = None
        if error is None:
            done(result)
        else:
            failed(error)

    def _crashed(self, error: object) -> None:      # `work`가 잡지 않는 것(KeyboardInterrupt 등)
        if self._handlers is not None:
            failed = self._handlers[1]
            self._handlers = None
            failed(error if isinstance(error, BaseException) else RuntimeError(str(error)))


def purpose_text(row: Any) -> str:
    """'사용 목적' 칸: 맞는 목적, 간이로만 되는 목적은 '(간이)'. 카드가 없는 재료는 모자란 물성."""
    if not row.ready:
        return f"없는 물성: {', '.join(row.missing)}" if row.missing else "받을 LS-DYNA 카드 없음"
    return ", ".join([*row.purposes, *(f"{label}(간이)" for label, _note in row.basic)])


class MatNexusAccountDialog(QDialog):
    """서버 주소·토큰 입력. [저장하고 연결]은 서버가 받아 준 것만 저장한다."""

    def __init__(self, service: Any, owner: QObject, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._service = service
        self._requests = _Requests(self, owner)
        saved = service.account()
        self.setWindowTitle("MatNexus 연결 설정")
        self.setMinimumWidth(560)
        self.server_edit = QLineEdit(saved.server)
        self.server_edit.setPlaceholderText("브라우저 주소창의 MatNexus 주소(http:// 또는 https://부터)")
        self.token_edit = QLineEdit()
        self.token_edit.setEchoMode(QLineEdit.Password)
        self.token_edit.setPlaceholderText("저장된 토큰 사용(바꿀 때만 넣기)" if saved.token else "MatNexus에서 발급한 토큰")
        note = QLabel(f"토큰은 한 사람에 하나면 됩니다. 다른 프로그램용으로 발급한 MatNexus 토큰을 넣어도 되고, 없으면 {TOKEN_PLACE}에서 "
                      "발급합니다(읽기 전용, 1년). 주소와 토큰은 이 PC의 MatNexus 공통 파일에만 저장하고, 이 파일을 읽는 MatNexus "
                      "플러그인도 함께 씁니다.")
        note.setWordWrap(True)
        theme.muted(note)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.PlainText)
        self.cancel_btn = QPushButton("취소")
        self.save_btn = QPushButton("저장하고 연결")
        theme.set_role("primary", self.save_btn)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(8)
        form.addRow("서버 주소", self.server_edit)
        form.addRow("토큰", self.token_edit)
        lay.addLayout(form)
        lay.addWidget(note)
        lay.addWidget(self.message)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.save_btn)
        lay.addLayout(row)
        self.cancel_btn.clicked.connect(self.reject)
        self.save_btn.clicked.connect(self.save)
        self.finished.connect(lambda _r: self._requests.drop())
        self.resize(self.minimumWidth(), 0)
        self._fit()

    def _fit(self) -> None:
        """줄바꿈된 안내·오류 글이 잘리지 않게 높이를 글에 맞춘다(줄이지는 않는다)."""
        self.resize(self.width(), max(self.height(), self.layout().totalHeightForWidth(self.width())))

    def save(self) -> None:
        server, token = self.server_edit.text(), self.token_edit.text()
        self.save_btn.setEnabled(False)
        _say(self.message, "연결을 확인하는 중…")
        self._requests.start(lambda: self._service.check(server, token), self._checked, self._failed)

    def _checked(self, account: Any) -> None:
        """확인이 끝났고 그 사이 [취소]하지 않았다: 저장한다(취소했으면 답을 버리므로 여기 오지 않는다)."""
        try:
            self._service.save(account)
        except Exception as e:  # noqa: BLE001
            self._failed(e)
            return
        self.accept()

    def _failed(self, e: BaseException) -> None:
        self.save_btn.setEnabled(True)
        _say(self.message, _error_text(e), "danger")
        self._fit()


class MatNexusFindDialog(QDialog):
    """찾기 줄과 배경 호출. 이어받은 창이 `_ask`(배경에서 할 일)·`_found`(답을 보이기)를 채운다."""

    def __init__(self, service: Any, owner: QWidget, title: str, hint: str) -> None:
        super().__init__(owner)
        self._service = service
        self._searching = _Requests(self, owner)
        self._fetching = _Requests(self, owner)
        self.run_dialog: Callable[[QDialog], Any] = lambda dlg: dlg.exec()
        self.setWindowTitle(title)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(hint)
        self.search_btn = QPushButton("찾기")
        self.account_btn = QPushButton("연결 설정…")
        self.status = _server_text()
        self.find_row = QHBoxLayout()
        self.find_row.addWidget(self.search_edit, 1)
        self.find_row.addWidget(self.search_btn)
        self.find_row.addSpacing(16)
        self.find_row.addWidget(self.account_btn)
        # Enter는 찾기에만: 다른 단추가 기본 단추로 눌리지 않게 한다
        for b in (self.search_btn, self.account_btn):
            b.setAutoDefault(False)
        self.search_btn.clicked.connect(self.search)
        self.search_edit.returnPressed.connect(self.search)
        self.account_btn.clicked.connect(self.open_account)
        self.finished.connect(lambda _r: (self._searching.drop(), self._fetching.drop()))

    def _ask(self) -> Callable[[], object]:
        raise NotImplementedError

    def _found(self, result: Any) -> None:
        raise NotImplementedError

    def open_account(self) -> bool:
        dlg = MatNexusAccountDialog(self._service, self.parent(), self)
        if self.run_dialog(dlg) != QDialog.Accepted:
            return False
        self._connected()
        self.search()
        return True

    def _connected(self) -> None:
        """연결을 바꾼 뒤, 다시 찾기 전."""

    def search(self) -> None:
        """찾는다. 연결 정보가 없으면 먼저 [연결 설정]을 연다(저장하면 이어서 찾는다)."""
        if not self._service.account().ready:
            self.open_account()
            return
        self.search_btn.setEnabled(False)
        _say(self.status, "MatNexus에서 찾는 중…")
        self._searching.start(self._ask(), self._search_done, self._search_failed)

    def _search_done(self, result: Any) -> None:
        self.search_btn.setEnabled(True)
        self._found(result)

    def _search_failed(self, e: BaseException) -> None:
        self.search_btn.setEnabled(True)
        _say(self.status, _error_text(e), "danger")


def _server_text() -> QLabel:
    """재료 이름 등 서버 글을 보이는 이름표: 서식(HTML)으로 읽지 않는다."""
    lab = QLabel("")
    lab.setWordWrap(True)
    lab.setTextFormat(Qt.PlainText)
    return lab


class MatNexusDialog(MatNexusFindDialog):
    """MatNexus 재료 찾기와 카드 등록. 등록한 항목은 `registered`(등록한 순서)."""

    def __init__(self, service: Any, owner: QWidget) -> None:
        super().__init__(service, owner, "MatNexus에서 재료카드 가져오기", "재료 이름·번호, 적용 제품·부품")
        self.rows: tuple[Any, ...] = ()
        self.card: Any = None
        self.registered: list[Any] = []
        self.resize(1120, 640)

        self.table = CappedTable(COLUMNS, EMPTY_TEXT, {0: 110, 1: 230, 2: 190, 3: 300, 4: 110})
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setMinimumHeight(150)
        self.chip = chip_label()
        self.verdict = _server_text()
        self.name_edit = QLineEdit()
        self.body = QPlainTextEdit()
        self.body.setReadOnly(True)
        self.body.setLineWrapMode(QPlainTextEdit.NoWrap)
        theme.style_code(self.body)
        self.close_btn = QPushButton("닫기")
        self.register_btn = QPushButton("라이브러리에 등록")
        for b in (self.close_btn, self.register_btn):
            b.setAutoDefault(False)
        theme.set_role("primary", self.register_btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(8)
        lay.addLayout(self.find_row)
        lay.addWidget(self.status)
        lower = QWidget()
        ll = QVBoxLayout(lower)
        ll.setContentsMargins(0, 4, 0, 0)
        ll.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(self.chip, 0, Qt.AlignTop)
        head.addWidget(self.verdict, 1)
        ll.addLayout(head)
        ll.addWidget(self.body, 1)
        split = QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(self.table)
        split.addWidget(lower)
        split.setSizes([260, 280])
        lay.addWidget(split, 1)
        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("라이브러리 이름"))
        bottom.addWidget(self.name_edit, 1)
        bottom.addWidget(self.close_btn)
        bottom.addWidget(self.register_btn)
        lay.addLayout(bottom)

        self.table.itemSelectionChanged.connect(self._pick)
        self.register_btn.clicked.connect(self.register)
        self.close_btn.clicked.connect(self.accept)
        self._show_card(None, PICK_TEXT)

    # ---- 찾기
    def _ask(self) -> Callable[[], object]:
        text = self.search_edit.text()
        return lambda: self._service.search(text)

    def _found(self, result: Any) -> None:
        cards = sum(1 for r in result.rows if r.ready)
        text = f"받을 수 있는 카드 {cards}개" if result.rows else NOTHING_TEXT
        _say(self.status, f"{text}. {MORE_TEXT}" if result.more else text)
        self._fill(result.rows)

    def _fill(self, rows: tuple[Any, ...]) -> None:
        self.table.blockSignals(True)
        try:
            self.table.setRowCount(0)
            self.rows = tuple(rows)
            for r, row in enumerate(self.rows):
                self.table.insertRow(r)
                state = "" if not row.ready else ("초안" if row.draft else "확정")
                for c, text in enumerate((row.material_code, row.material_name, row.format_label, purpose_text(row),
                                          row.card_code, state)):
                    it = _ro_item(text, tip=bool(text))
                    if not row.ready:
                        it.setFlags(Qt.ItemIsEnabled)              # 고를 수 없는 줄(카드 없음)
                        it.setForeground(QBrush(QColor(theme.TEXT_FAINT)))
                    elif row.draft and c == 5:
                        it.setForeground(QBrush(QColor(theme.WARNING)))
                    self.table.setItem(r, c, it)
            self.table.clearSelection()
        finally:
            self.table.blockSignals(False)
        self._fetching.drop()
        self._show_card(None, PICK_TEXT)

    # ---- 받기
    def _pick(self) -> None:
        sel = self.table.selectionModel().selectedRows()
        row = self.rows[sel[0].row()] if sel else None
        if row is None or not row.ready:
            self._fetching.drop()
            self._show_card(None, PICK_TEXT)
            return
        self._show_card(None, f"{row.material_name} · {row.card_code} 받는 중…")
        self._fetching.start(lambda: self._service.fetch(row), self._fetched, self._fetch_failed)

    def _fetched(self, card: Any) -> None:
        self._show_card(card)

    def _fetch_failed(self, e: BaseException) -> None:
        self._show_card(None, _error_text(e), "danger")

    def _show_card(self, card: Any, text: str = "", tone: str = "neutral") -> None:
        self.card = card
        ok = card is not None and not card.problem
        self.chip.setVisible(card is not None)
        self.name_edit.setEnabled(ok and card.existing is None)
        self.register_btn.setEnabled(ok and not card.registered)
        self.name_edit.setText("")
        self.body.setPlainText(card.text if card is not None else "")
        if card is None:
            _say(self.verdict, text, tone)
            return
        lines = list(card.warnings)
        if card.problem:
            self.chip.setText("등록할 수 없음")
            set_chip(self.chip, "danger")
            _say(self.verdict, card.problem, "danger")
            return
        self.chip.setText(kind_text(card.candidate.status, card.candidate.mode, dict(card.candidate.values)))
        set_chip(self.chip, card.candidate.status)
        self.name_edit.setText(card.existing.name if card.existing is not None else card.default_name)
        if card.existing is not None:
            if card.registered:
                lines.insert(0, f"이미 등록된 카드입니다: {card.existing.name}")
            elif card.damaged:
                lines.insert(0, f"이미 있는 카드의 파일이 손상됐습니다: {card.existing.name}. 등록하면 다시 씁니다.")
            elif card.existing.hidden:
                lines.insert(0, f"숨긴 카드로 이미 있습니다: {card.existing.name}. 등록하면 다시 보입니다.")
            else:
                lines.insert(0, f"같은 내용이 이미 있습니다: {card.existing.name}. 등록하면 출처(확정 상태 등)만 새로 적습니다.")
        _say(self.verdict, "\n".join(lines), "warning" if card.warnings else "neutral")

    # ---- 등록
    def register(self) -> None:
        card = self.card
        if card is None or card.problem:
            return
        try:
            entry = self._service.register(card, self.name_edit.text())
        except Exception as e:  # noqa: BLE001
            _say(self.verdict, _error_text(e), "danger")
            return
        self.registered.append(entry)
        self.name_edit.setText(entry.name)
        self.name_edit.setEnabled(False)
        self.register_btn.setEnabled(False)
        _say(self.verdict, f"라이브러리에 등록했습니다: {entry.name}", "success")
