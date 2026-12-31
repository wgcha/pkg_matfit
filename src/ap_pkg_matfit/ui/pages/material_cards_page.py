"""재료카드 화면(단계 18 L2, 계약 stage18-material-cards.md §9).

- `MaterialCardsPanel`: 1. 환경 › 재료카드 라이브러리(§9.1). 전역 목록(검색·종류·숨긴 카드) + 상세(이름·메모·숨기기).
- `CardImportDialog`: .k 가져오기 미리보기 → 고른 MID만 등록(§9.2).
- `CardPickDialog`: 2. 모델 › 시편 설계 재료 표의 '재료카드' 칸에서 재료 키에 쓸 카드 고르기(§9.3). 할당만 한다 — 가져오기 등
  라이브러리 관리는 1. 환경 한 곳([라이브러리 열기]로 그 탭에 간다, 2026-12-15 사용자 결정 B안).

저장·판정은 `MaterialCardLibrary`(application)만 한다. 화면은 이름·메모·숨김만 바꾼다(내용 불변, 삭제 = 숨기기).
오류는 창 안 문구로 보인다(모달 경고 창 없음).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtGui import Qt as GuiQt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea,
                               QSplitter, QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.material_card_library import LIBRARY_DAMAGED, card_curves
from ap_pkg_matfit.application.matnexus_import import PUBLISHED, header_notes
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.local_time import seoul_text
from ap_pkg_matfit.domain.material_cards import ELASTIC_EROSION_MODE
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.view_models import describe_error

KEY_FILTER = "LS-DYNA keyword (*.k *.key *.dyn);;모든 파일 (*)"
# 카드 단위계 콤보: 이 프로그램 단위계(기본) + 흔한 LS-DYNA 단위계(고르면 모든 행이 '가져올 수 없음')
UNIT_SYSTEMS = (U.REQUIRED_UNIT_SYSTEM, "kg-mm-ms-kN-GPa", "g-mm-ms-N-MPa", "kg-m-s-N-Pa")
KIND_FILTERS = (("종류: 전체", ""), ("값을 읽은 카드", "value"), ("원본 그대로 넣는 카드", "raw"))
LIST_COLUMNS = ("이름", "키워드", "종류", "출처", "가져온 날", "이 프로젝트에서 쓰는 재료 이름")
IMPORT_COLUMNS = ("", "MID", "키워드", "제목", "함께 묶는 것", "판정", "라이브러리 이름")
PICK_COLUMNS = ("이름", "키워드", "종류")
PICK_EMPTY_TEXT = "라이브러리에 카드가 없습니다. [라이브러리 열기]에서 .k를 가져오세요."
I_CHECK, I_MID, I_KW, I_TITLE, I_BUNDLE, I_VERDICT, I_NAME = range(7)
HARDENING_KEYS = ("swift_k", "hs_sat")
# 탄성 + 침식 값 카드(mode auto)의 종류 글(단계 27 결정 3: 층 재료 모델 이름 '탄소성+파단(요소 삭제)'과 짝)
ELASTIC_EROSION_KIND = "탄성+파단"
VALUE_USE = "최적화: 초기값·피팅 가능"
# 승인 최적화에서 등록한 값 카드(card.json fit_values): 적용 값이 카드 한 장의 E가 아니라 피팅 값 전체(단계 27 결정 1)
FIT_NOTE = "적용 값 = 승인한 최적화 결과(정적 E·동적 E 따로)."
RAW_USE = "최적화: 고정 재료(피팅 불가)"
# 4 › 가상검증은 두 종류 모두 그대로 쓴다(값 카드 = 그 값, 원본 카드 = 원본 그대로)
VERIFY_VALUE_USE = "가상검증: 값 그대로 사용"
VERIFY_RAW_USE = "가상검증: 원본 그대로 사용"
RAW_PICK_NOTE = "값 칸이 잠기고 덱에 원본(MID·곡선 ID만 바꿈)이 들어갑니다. 최적화에서는 고정 재료입니다."
OTHER_UNIT_TEXT = f"이 프로그램 단위계만 가져옵니다({U.REQUIRED_UNIT_SYSTEM})."
# 4 › 가상검증 문맥(단계 19 B §3.3): 설계안에서만 바꿔 끼움, PKG는 그대로
VERIFY_CLEAR_TIP = "이 설계안의 덮어쓰기를 빼고 PKG 기본(2. 모델 › 시편 설계 재료카드 칸)을 씁니다."
VERIFY_VALUE_PICK_NOTE = "이 설계안에서만 {material} 값을 카드 값으로 바꿔 해석합니다(PKG는 바꾸지 않음)."
VERIFY_RAW_PICK_NOTE = "이 설계안에서만 덱에 원본(MID·곡선 ID만 바꿈)이 들어갑니다(PKG는 바꾸지 않음)."
# 키워드 이름 → 번호(표시용). 모르는 키워드는 이름 그대로.
_KW_NUMBER = {
    "MAT_ELASTIC": "MAT_001", "MAT_ORTHOTROPIC_ELASTIC": "MAT_002", "MAT_PLASTIC_KINEMATIC": "MAT_003",
    "MAT_RIGID": "MAT_020", "MAT_PIECEWISE_LINEAR_PLASTICITY": "MAT_024",
    "MAT_PIECEWISE_LINEAR_PLASTICITY_LOG_INTERPOLATION": "MAT_024_LOG_INTERPOLATION",
    "MAT_MODIFIED_PIECEWISE_LINEAR_PLASTICITY": "MAT_123", "MAT_JOHNSON_HOLMQUIST_JH1": "MAT_241",
}
_CHIP_COLORS = {"value": theme.BADGES["info"], "raw": theme.BADGES["purple"], "existing": theme.BADGES["neutral"],
                "rejected": theme.BADGES["danger"]}


# ---------------------------------------------------------------- 표시 도우미

def short_keyword(keyword: str) -> str:
    """`*MAT_PIECEWISE_LINEAR_PLASTICITY_TITLE` → `MAT_024`(번호를 모르면 `*`·`_TITLE`만 뗀 이름)."""
    k = keyword.strip().lstrip("*").upper()
    if k.endswith("_TITLE"):
        k = k[:-len("_TITLE")]
    return _KW_NUMBER.get(k, k)


def value_kind(mode: str | None, values: Mapping[str, float]) -> str:
    """값 카드 종류: 탄성 · 탄성+파단(탄성 + 침식 카드, mode auto — 단계 27) · 이선형 · 경화식."""
    if mode == "elastic":
        return "탄성"
    if mode == ELASTIC_EROSION_MODE:
        return ELASTIC_EROSION_KIND
    return "경화식" if any(k in values for k in HARDENING_KEYS) else "이선형"


def kind_text(kind: str, mode: str | None = None, values: Mapping[str, float] | None = None) -> str:
    return f"값을 읽은 카드 · {value_kind(mode, values or {})}" if kind == "value" else "원본 그대로 넣는 카드"


def list_keyword(entry: Any) -> str:
    """목록 '키워드' 칸: 번호 + 묶음 요약(ADD_EROSION·곡선/표 수)."""
    text = short_keyword(entry.keyword)
    if entry.mode in ("plastic_erosion", ELASTIC_EROSION_MODE):
        text += " + ADD_EROSION"
    if entry.kind == "raw" and entry.curves:
        text += f" · 곡선·표 {len(entry.curves)}"
    return text


def wrappable(text: str) -> str:
    """긴 키워드(공백 없음)도 좁은 칸에서 줄바꿈되게 `_` 뒤에 폭 없는 공백을 넣는다(표시 전용)."""
    return text.replace("_", "_\u200b")


def source_text(entry: Any) -> str:
    origin = getattr(entry, "origin", None)
    if origin is not None:
        return f"MatNexus {origin.card_code}" + ("" if origin.status == PUBLISHED else " (초안)")
    return f"{entry.source_file} (MID {entry.source_mid})" if entry.source_file else f"MID {entry.source_mid}"


def imported_day(utc: str) -> str:
    """가져온 날 `MM-DD`(서울 날짜, 전체 시각은 툴팁)."""
    return seoul_text(utc, "%m-%d", utc[5:10]) if len(utc) >= 10 else "-"


def color_chip(it: QTableWidgetItem, key: str) -> None:
    """표 칸을 칩 색으로(값 = 파랑, 원본 = 보라, 이미 있음 = 회색, 불가 = 빨강)."""
    bg, fg, _bd = _CHIP_COLORS[key]
    it.setBackground(QBrush(QColor(bg)))
    it.setForeground(QBrush(QColor(fg)))
    f = QFont(it.font())
    f.setBold(True)
    it.setFont(f)


def chip_label(text: str = "", kind: str = "value") -> QLabel:
    lab = QLabel(text)
    set_chip(lab, kind)
    return lab


def set_chip(lab: QLabel, kind: str) -> None:
    theme.set_badge(lab, "purple" if kind == "raw" else ("info" if kind == "value" else kind))


@dataclass(frozen=True, slots=True)
class CardInfo:
    """PKG 재료 표가 쓰는 카드 요약(라이브러리 항목 또는 프로젝트 사본 card.json에서)."""
    card_id: str
    name: str
    kind: str                                   # value | raw
    keyword: str
    mode: str                                   # 값 카드 mode | 원본 카드 "card"
    values: tuple[tuple[str, float], ...] = ()

    @classmethod
    def from_entry(cls, entry: Any) -> "CardInfo":
        """values = 적용 값(`initial_values`: 승인 최적화에서 등록한 카드는 정적·동적 E 등 피팅 값, 그 밖은 카드 값)."""
        vals = getattr(entry, "initial_values", None)
        return cls(entry.card_id, entry.name, entry.kind, entry.keyword,
                   "card" if entry.kind == "raw" else str(entry.mode), tuple(entry.values if vals is None else vals))

    @property
    def label(self) -> str:
        return kind_text(self.kind, self.mode, dict(self.values))


class CappedTable(theme.Table):
    """테마 표 + 열 최대 폭(긴 이름·출처는 줄여 보이고 툴팁에 전체): 1280×720에서도 마지막 열까지 보이게."""

    def __init__(self, headers: tuple[str, ...], placeholder: str, caps: Mapping[int, int]) -> None:
        super().__init__(headers, placeholder, max_widths=caps)
        self.setTextElideMode(Qt.ElideRight)


def _ro_item(text: str, tip: bool = False) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    if tip:
        # 밖에서 온 이름이 서식(HTML)으로 읽히지 않게
        it.setToolTip(GuiQt.convertFromPlainText(text) if GuiQt.mightBeRichText(text) else text)
    return it


def _bold(it: QTableWidgetItem) -> QTableWidgetItem:
    f = QFont(it.font())
    f.setBold(True)
    it.setFont(f)
    return it


def _say(label: QLabel, text: str, tone: str = "neutral") -> None:
    label.setText(text)
    theme.set_tone(label, tone)


def _error_text(e: BaseException) -> str:
    return describe_error(e).splitlines()[0]


CARD_MISSING = "라이브러리에 없습니다(1. 환경 › 재료카드 라이브러리에서 다시 가져오세요)"
CARD_DAMAGED = "라이브러리의 카드 파일이 손상됐습니다(1. 환경 › 재료카드 라이브러리에서 다시 가져오세요)"


def card_problem(e: BaseException) -> str:
    """카드 적용 실패의 짧은 한국어 이유(오류 코드·카드 ID 없이). 모르는 실패는 서비스 문구 첫 줄."""
    if not isinstance(e, MatfitError):
        return f"적용하지 못했습니다({e})"
    if e.code == ErrorCode.NOT_FOUND:
        return CARD_MISSING
    if e.code == ErrorCode.HASH_MISMATCH or LIBRARY_DAMAGED in e.message:
        return CARD_DAMAGED
    if "단위계" in e.message:
        return f"카드 단위계가 이 프로그램 단위계({U.REQUIRED_UNIT_SYSTEM})와 다릅니다"
    if "PKG에 없는 재료 이름" in e.message:
        return "저장한 PKG에 이 재료 이름이 없습니다"
    if "연결되지 않았다" in e.message:
        return "재료카드 라이브러리가 연결되지 않았습니다"
    return f"적용하지 못했습니다({e.message.splitlines()[0]})"


def card_fail_text(material: str, card: CardInfo, e: BaseException, save: str = "PKG 저장") -> str:
    """[PKG 저장]·[시편 저장]의 카드 적용 실패 문구: 재료 키 · 카드 이름(모르면 ID) · 이유."""
    return f"{material}: 재료카드 {card.name or card.card_id} — {card_problem(e)}. [{save}]을 멈췄습니다."


# ---------------------------------------------------------------- 가져오기 창(§9.2)

class CardImportDialog(QDialog):
    """`.k` 파일 미리보기 → 고른 MID만 라이브러리에 등록. 가져온 항목은 `imported`."""

    def __init__(self, library: Any, path: str, parent: QWidget | None = None,
                 pick_file: Callable[[], str] | None = None) -> None:
        super().__init__(parent)
        self._lib = library
        self.path = str(path)
        self.pick_file = pick_file or (lambda: QFileDialog.getOpenFileName(self, "재료카드 .k 파일", "",
                                                                          KEY_FILTER)[0])
        self.imported: tuple[Any, ...] = ()
        self.rows: list[tuple[Any, str]] = []           # (미리보기 후보, 상태: value|raw|existing|rejected)
        self._loading = False
        self.setWindowTitle("재료카드 가져오기")
        self.resize(1180, 580)
        self.title = QLabel("")
        self.title.setObjectName("cardTitle")
        self.path_edit = QLineEdit()
        self.path_edit.setReadOnly(True)
        self.other_btn = QPushButton("다른 파일…")
        self.unit_combo = QComboBox()
        for u in UNIT_SYSTEMS:
            self.unit_combo.addItem(u, u)
        self.unit_hint = QLabel("이 프로그램 단위계와 같아야 가져옵니다.")
        self.unit_hint.setWordWrap(True)
        theme.muted(self.unit_hint)
        self.table = CappedTable(IMPORT_COLUMNS, "가져올 재료가 없습니다.", {I_CHECK: 40, I_KW: 240, I_TITLE: 130,
                                                                            I_BUNDLE: 190, I_VERDICT: 200})
        self.table.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        # theme.Table은 읽기 전용이 기본: 라이브러리 이름 칸만 고칠 수 있게 연다(두 번 누르기·F2·바로 입력)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
                                   | QAbstractItemView.AnyKeyPressed | QAbstractItemView.SelectedClicked)
        self.table.setMinimumHeight(180)
        rules = QLabel("값을 읽은 카드: 값을 읽어 PKG 재료 표에 채울 수 있는 카드 · 원본 그대로 넣는 카드: 읽지 못해도 덱에 그대로 넣을 수 있는 "
                       "카드(곡선·표 ID 위치를 아는 키워드) · 가져올 수 없음: 강체, 곡선·표 ID 위치를 모르는 키워드가 곡선을 "
                       "참조, 단위계 불일치 — 판정 칸에 마우스를 올리면 이유 전체가 보입니다.")
        rules.setWordWrap(True)
        theme.muted(rules)
        self.summary = QLabel("")
        theme.muted(self.summary)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.cancel_btn = QPushButton("취소")
        self.import_btn = QPushButton("가져오기 (0개)")
        theme.set_role("primary", self.import_btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)
        lay.addWidget(self.title)
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(8)
        prow = QHBoxLayout()
        prow.addWidget(self.path_edit, 1)
        prow.addWidget(self.other_btn)
        form.addRow("파일", prow)
        urow = QHBoxLayout()
        urow.addWidget(self.unit_combo)
        urow.addWidget(self.unit_hint, 1)
        form.addRow("카드 단위계", urow)
        lay.addLayout(form)
        sec = QLabel("파일 안의 재료")
        sec.setObjectName("cardTitle")
        hint = QLabel("*MAT 하나 = 라이브러리 항목 하나. 같은 MID의 ADD_EROSION·참조 곡선·표는 자동으로 함께 묶습니다.")
        hint.setWordWrap(True)
        theme.muted(hint)
        lay.addWidget(sec)
        lay.addWidget(hint)
        lay.addWidget(self.table, 1)
        lay.addWidget(rules)
        lay.addWidget(self.message)
        brow = QHBoxLayout()
        brow.addWidget(self.summary, 1)
        brow.addWidget(self.cancel_btn)
        brow.addWidget(self.import_btn)
        lay.addLayout(brow)

        self.other_btn.clicked.connect(self._other_file)
        self.unit_combo.currentIndexChanged.connect(lambda _i: self.load())
        self.table.itemChanged.connect(self._item_changed)
        self.cancel_btn.clicked.connect(self.reject)
        self.import_btn.clicked.connect(self.do_import)
        self.load()

    # ---- 미리보기
    def unit_system(self) -> str:
        return str(self.unit_combo.currentData())

    def load(self, path: str | None = None) -> None:
        if path:
            self.path = str(path)
        name = Path(self.path).name
        self.title.setText(f"재료카드 가져오기 — {name}")
        self.setWindowTitle(f"재료카드 가져오기 — {name}")
        self.path_edit.setText(self.path)
        self.path_edit.setToolTip(self.path)
        other = self.unit_system() != U.REQUIRED_UNIT_SYSTEM
        _say(self.unit_hint, OTHER_UNIT_TEXT if other else "이 프로그램 단위계와 같아야 가져옵니다.",
             "danger" if other else "neutral")
        _say(self.message, "")
        try:
            cands = tuple(self._lib.preview(Path(self.path), self.unit_system()))
        except Exception as e:  # noqa: BLE001
            cands = ()
            _say(self.message, _error_text(e), "danger")
        self.rows = []
        for c in cands:
            status = "rejected" if c.status == "rejected" else ("existing" if c.existing_card_id else c.status)
            self.rows.append((c, status))
        self._fill()

    def _existing_name(self, card_id: str) -> tuple[str, bool]:
        try:
            e = self._lib.get(card_id)
        except Exception:  # noqa: BLE001
            return card_id, False
        return e.name, bool(e.hidden)

    def _fill(self) -> None:
        self._loading = True
        try:
            self.table.setRowCount(0)
            for r, (c, status) in enumerate(self.rows):
                self.table.insertRow(r)
                check = QTableWidgetItem("")
                if status in ("value", "raw"):
                    check.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                    check.setCheckState(Qt.Checked)
                else:
                    check.setFlags(Qt.ItemIsUserCheckable)       # 체크 비활성(이미 있음·불가)
                    check.setCheckState(Qt.Unchecked)
                self.table.setItem(r, I_CHECK, check)
                bundle = ", ".join(b.lstrip("*") for b in c.bundle) or "—"
                for col, text in ((I_MID, str(c.source_mid)), (I_KW, c.keyword.lstrip("*")),
                                  (I_TITLE, c.title or "—"), (I_BUNDLE, bundle)):
                    self.table.setItem(r, col, _ro_item(text))
                verdict = _ro_item(self._verdict(c, status))
                color_chip(verdict, status)
                why = "\n".join(c.reasons) or ("값을 빠짐없이 읽었습니다." if c.status == "value" else "")
                verdict.setToolTip(why)
                self.table.setItem(r, I_VERDICT, verdict)
                if status in ("value", "raw"):
                    name = QTableWidgetItem(c.default_name)
                    name.setToolTip("두 번 눌러 고칩니다(라이브러리에 보일 이름).")
                else:
                    name = _ro_item("건너뜀" if status == "existing" else "—")
                    name.setForeground(QBrush(QColor(theme.TEXT_FAINT)))
                self.table.setItem(r, I_NAME, name)
        finally:
            self._loading = False
        self._update_summary()

    def _verdict(self, c: Any, status: str) -> str:
        if status == "value":
            return kind_text("value", c.mode, dict(c.values))
        if status == "raw":
            return "원본 그대로 넣는 카드"
        if status == "existing":
            name, hidden = self._existing_name(c.existing_card_id)
            return f"이미 있음 = {name}" + (" (숨김)" if hidden else "")
        first = c.reasons[0] if c.reasons else ""
        if first.startswith("단위계"):
            return "가져올 수 없음: 단위계"
        short = first.split("(")[0].split(":")[0].strip()
        return f"가져올 수 없음: {short[:22] + '…' if len(short) > 23 else short}"

    # ---- 고르기·요약
    def row_of(self, mid: int) -> int:
        return next(r for r, (c, _s) in enumerate(self.rows) if c.source_mid == int(mid))

    def status(self, mid: int) -> str:
        return self.rows[self.row_of(mid)][1]

    def is_checked(self, mid: int) -> bool:
        return self.table.item(self.row_of(mid), I_CHECK).checkState() == Qt.Checked

    def set_checked(self, mid: int, on: bool) -> None:
        self.table.item(self.row_of(mid), I_CHECK).setCheckState(Qt.Checked if on else Qt.Unchecked)

    def name_text(self, mid: int) -> str:
        return self.table.item(self.row_of(mid), I_NAME).text()

    def checkable(self, mid: int) -> bool:
        return bool(self.table.item(self.row_of(mid), I_CHECK).flags() & Qt.ItemIsEnabled)

    def picks(self) -> dict[int, str]:
        out: dict[int, str] = {}
        for r, (c, status) in enumerate(self.rows):
            if status in ("value", "raw") and self.table.item(r, I_CHECK).checkState() == Qt.Checked:
                out[c.source_mid] = self.table.item(r, I_NAME).text().strip()
        return out

    def counts(self) -> tuple[int, int, int]:
        """(가져옴, 건너뜀, 불가)."""
        n = len(self.picks())
        k = sum(1 for _c, s in self.rows if s == "rejected")
        return n, len(self.rows) - n - k, k

    def _item_changed(self, it: QTableWidgetItem) -> None:
        if not self._loading and it.column() in (I_CHECK, I_NAME):
            self._update_summary()

    def _update_summary(self) -> None:
        n, m, k = self.counts()
        self.summary.setText(f"{n}개 가져옴 · {m}개 건너뜀 · {k}개 불가")
        self.import_btn.setText(f"가져오기 ({n}개)")
        self.import_btn.setEnabled(n > 0)

    def _other_file(self) -> None:
        path = self.pick_file()
        if path:
            self.load(path)

    def do_import(self) -> bool:
        picks = self.picks()
        if not picks:
            return False
        try:
            self.imported = tuple(self._lib.commit(Path(self.path), self.unit_system(), picks))
        except Exception as e:  # noqa: BLE001
            _say(self.message, _error_text(e), "danger")
            return False
        self.accept()
        return True


# ---------------------------------------------------------------- 1. 환경 › 재료카드 라이브러리(§9.1)

class MaterialCardsPanel(QWidget):
    """전역 재료카드 목록 + 상세. `app.material_cards`가 None이면 비활성 + 이유 문구."""

    changed = Signal()                 # 가져오기·이름·숨김이 바뀜

    def __init__(self, app: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self._lib = getattr(app, "material_cards", None)
        self._matnexus = getattr(app, "matnexus_cards", None)
        self._entries: list[Any] = []
        self.rows: list[Any] = []                     # 표에 보이는 항목(순서 = 표 행)
        self._current: Any = None
        self._loading = False
        self.pick_file: Callable[[], str] = lambda: QFileDialog.getOpenFileName(
            self, "재료카드 .k 파일", "", KEY_FILTER)[0]
        self.run_dialog: Callable[[QDialog], Any] = lambda dlg: dlg.exec()

        # ---- 왼쪽: 목록
        self.import_btn = QPushButton(".k 가져오기…")
        theme.set_role("primary", self.import_btn)
        self.matnexus_btn = QPushButton("MatNexus에서 가져오기…")
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("이름·키워드 검색")
        self.kind_combo = QComboBox()
        for text, key in KIND_FILTERS:
            self.kind_combo.addItem(text, key)
        self.hidden_check = QCheckBox("숨긴 카드 보기")
        self.table = CappedTable(LIST_COLUMNS, "등록된 재료카드가 없습니다. [.k 가져오기…]로 LS-DYNA 재료 카드를 "
                                               "가져오세요.", {0: 140, 1: 140, 2: 120, 3: 146, 4: 76})
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setMinimumHeight(170)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.reason_label = QLabel("")
        self.reason_label.setWordWrap(True)
        theme.set_tone(self.reason_label, "danger")
        self.reason_label.setVisible(False)
        note = QLabel("삭제 = 목록에서 숨김(이미 쓴 프로젝트의 사본은 남음). 같은 내용을 다시 가져오면 같은 항목으로 합칩니다.")
        note.setWordWrap(True)
        theme.muted(note)
        # 열 폭 상한: 1280 폭에서 5열이 가로 스크롤 없이 들어가게(긴 판정 글은 줄임표 + 툴팁)
        self.kinds_table = theme.Table(["종류", "판정", "PKG 재료 표", "최적화", "가상검증"], "",
                                       max_widths={1: 220, 2: 170, 3: 150})
        for r, (k, judge, pkg, opt, verify) in enumerate((
                ("value", "MAT_001 · MAT_024 이선형 · 이 프로그램 경화식(+ADD_EROSION)",
                 "값을 채움 · 고칠 수 있음", "초기값·피팅 가능", "✓"),
                ("raw", "그 밖(예: MAT_024 LCSS 표·곡선, MAT_002)", "값 칸 잠금 · 원본 사용", "고정 재료(피팅 불가)",
                 "✓ 원본 그대로"))):
            self.kinds_table.insertRow(r)
            chip = _ro_item("값을 읽은 카드" if k == "value" else "원본 그대로 넣는 카드")
            color_chip(chip, k)
            self.kinds_table.setItem(r, 0, chip)
            for c, text in enumerate((judge, pkg, opt, verify), start=1):
                self.kinds_table.setItem(r, c, _ro_item(text, tip=True))
            if k == "raw":
                self.kinds_table.item(r, 4).setForeground(QBrush(QColor(theme.SUCCESS)))
        self.kinds_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.kinds_table.setFocusPolicy(Qt.NoFocus)
        self.kinds_table.setFixedHeight(3 * 30 + 6)
        self.kinds_table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left, ll = theme.card("재료카드 라이브러리",
                              "프로그램 공용 목록(시험기·지그 라이브러리와 같은 곳). 재료 1개 = 항목 1개. 카드 내용은 바꾸지 "
                              "않고 이름·메모만 고칩니다. 프로젝트에서 적용하면 프로젝트 폴더에 사본이 남아, 라이브러리에서 "
                              "숨겨도 그 프로젝트 결과는 다시 만들 수 있습니다.", spacing=8)
        ll.addWidget(self.reason_label)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self.import_btn)
        top.addWidget(self.matnexus_btn)
        top.addWidget(self.search_edit, 1)
        top.addWidget(self.kind_combo)
        top.addWidget(self.hidden_check)
        ll.addLayout(top)
        ll.addWidget(self.table, 1)
        ll.addWidget(self.message)
        ll.addWidget(note)
        ll.addWidget(self.kinds_table)

        # ---- 오른쪽: 상세(길면 스크롤)
        self.placeholder = QLabel("왼쪽 목록에서 카드를 고르면 내용이 보입니다.")
        theme.muted(self.placeholder)
        self.name_edit = QLineEdit()
        self.name_edit.setObjectName("cardNameEdit")
        f = QFont(self.name_edit.font())
        f.setBold(True)
        f.setPointSizeF(max(f.pointSizeF(), 9.0) + 1.5)
        self.name_edit.setFont(f)
        self.name_edit.setToolTip("이름을 고치고 Enter(또는 다른 칸 누르기)로 저장합니다.")
        self.kind_chip = chip_label()
        self.kw_label = QLabel("")
        self.mid_label = QLabel("")
        self.unit_label = QLabel("")
        self.source_label = QLabel("")
        self.origin_label = QLabel("")
        for lab in (self.source_label, self.origin_label):    # 서버에서 온 글이 서식으로 읽히지 않게
            lab.setTextFormat(Qt.PlainText)
        theme.muted(self.origin_label)
        for lab in (self.kw_label, self.mid_label, self.unit_label, self.source_label, self.origin_label):
            lab.setWordWrap(True)
            lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.use_chip = chip_label()
        self.verify_chip = chip_label("", "success")
        self.reasons_label = QLabel("")
        self.reasons_label.setWordWrap(True)
        theme.muted(self.reasons_label)
        self.values_title = QLabel("값")
        self.values_title.setObjectName("cardTitle")
        self.values_table = theme.Table(["파라미터", "값", "단위", "설명"], "값이 없습니다.")
        self.values_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.curve_title = QLabel("")
        self.curve_title.setWordWrap(True)
        theme.muted(self.curve_title)
        self.curve_canvas: Any = None
        self.curve_fig: Any = None
        self.body = QPlainTextEdit()
        self.body.setReadOnly(True)
        self.body.setLineWrapMode(QPlainTextEdit.NoWrap)
        theme.style_code(self.body)
        self.body.setMinimumHeight(180)
        self.notes_edit = QLineEdit()
        self.notes_edit.setPlaceholderText("메모(예: 리플로우 후 시편 기준)")
        self.hide_btn = QPushButton("숨기기")
        self.detail = QWidget()
        dl = QVBoxLayout(self.detail)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(self.name_edit, 1)
        head.addWidget(self.kind_chip)
        dl.addLayout(head)
        info = QFormLayout()
        info.setHorizontalSpacing(16)
        info.setVerticalSpacing(6)
        info.addRow("키워드", self.kw_label)
        info.addRow("원본 MID", self.mid_label)
        info.addRow("단위계", self.unit_label)
        info.addRow("출처", self.source_label)
        dl.addLayout(info)
        dl.addWidget(self.origin_label)
        for chip in (self.use_chip, self.verify_chip):     # 칩마다 한 줄(오른쪽 칸이 좁아도 잘리지 않게)
            urow = QHBoxLayout()
            urow.addWidget(chip)
            urow.addStretch(1)
            dl.addLayout(urow)
        dl.addWidget(self.reasons_label)
        dl.addWidget(self.values_title)
        dl.addWidget(self.values_table)
        self.curve_box = QWidget()
        cl = QVBoxLayout(self.curve_box)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(4)
        cl.addWidget(self.curve_title)
        dl.addWidget(self.curve_box)
        body_title = QLabel("카드 본문(읽기 전용)")
        theme.muted(body_title)
        dl.addWidget(body_title)
        dl.addWidget(self.body)
        nrow = QHBoxLayout()
        nrow.addWidget(QLabel("메모"))
        nrow.addWidget(self.notes_edit, 1)
        dl.addLayout(nrow)
        hrow = QHBoxLayout()
        hrow.addStretch(1)
        hrow.addWidget(self.hide_btn)
        dl.addLayout(hrow)
        dl.addStretch(1)
        inner = QWidget()
        il = QVBoxLayout(inner)
        il.setContentsMargins(0, 0, 6, 0)
        il.addWidget(self.placeholder)
        il.addWidget(self.detail)
        self.detail.setVisible(False)
        self.detail_scroll = QScrollArea()
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setFrameShape(QFrame.NoFrame)
        self.detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.detail_scroll.setWidget(inner)
        right, rl = theme.card(spacing=8)
        rl.addWidget(self.detail_scroll, 1)

        self.split = QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(left)
        self.split.addWidget(right)
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 2)
        self.split.setSizes([860, 380])
        right.setMinimumWidth(360)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.split, 1)

        self.import_btn.clicked.connect(lambda: self.import_file())
        self.matnexus_btn.clicked.connect(lambda: self.import_matnexus())
        self.search_edit.textChanged.connect(lambda _t: self._fill())
        self.kind_combo.currentIndexChanged.connect(lambda _i: self._fill())
        self.hidden_check.toggled.connect(lambda _on: self.refresh())
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.name_edit.editingFinished.connect(self._rename)
        self.notes_edit.editingFinished.connect(self._save_notes)
        self.hide_btn.clicked.connect(self.toggle_hidden)
        self._apply_available()
        self.refresh()

    # ---------------------------------------------------------------- 상태
    def available(self) -> bool:
        return self._lib is not None

    def _apply_available(self) -> None:
        on = self.available()
        for w in (self.import_btn, self.search_edit, self.kind_combo, self.hidden_check, self.table, self.detail):
            w.setEnabled(on)
        self.matnexus_btn.setEnabled(on and self._matnexus is not None)
        self.reason_label.setVisible(not on)
        self.reason_label.setText("" if on else "재료카드 라이브러리를 쓸 수 없습니다: 공용 라이브러리 폴더가 연결되지 "
                                                "않았습니다(프로그램을 다시 시작하거나 AP_PKG_MATFIT_LIBRARY 확인).")

    def showEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt 이름)
        """탭을 열면 목록·이 프로젝트 쓰임을 다시 읽는다(PKG 저장 등 다른 탭의 변경 반영)."""
        super().showEvent(event)
        self.refresh(self._current.card_id if self._current is not None else None)

    def _usage(self) -> dict[str, list[str]]:
        """card_id → 이 프로젝트에서 쓰는 재료 키(edited면 '(수정됨)')."""
        try:
            m = self._app.project_service.load()
        except Exception:  # noqa: BLE001
            return {}
        out: dict[str, list[str]] = {}
        for lk in getattr(m, "material_cards", ()):
            out.setdefault(lk.card_id, []).append(lk.material + (" (수정됨)" if lk.edited else ""))
        return out

    def _verify_usage(self) -> dict[str, tuple[str, ...]]:
        """card_id → 4 › 가상검증 저장 설정에서 그 카드로 덮어쓰는 설계안 label. 가상검증이 없거나 오류면 {}."""
        svc = getattr(self._app, "verify", None)
        if svc is None:
            return {}
        try:
            return dict(svc.card_usage())
        except Exception:  # noqa: BLE001 - 표시 보조
            return {}

    @staticmethod
    def usage_text(materials: list[str], labels: tuple[str, ...]) -> str:
        """'이 프로젝트에서 쓰는 재료 키' 칸 글: "emc, die · 가상검증: EMC_A로"(쓰임 없으면 "—")."""
        parts = [", ".join(materials)] if materials else []
        if labels:
            parts.append(f"가상검증: {', '.join(labels)}로")
        return " · ".join(parts) or "—"

    def refresh(self, select: str | None = None) -> None:
        """라이브러리를 다시 읽고 표를 채운다(`select` = 고를 card_id, None이면 지금 선택 유지)."""
        if select is None and self._current is not None:
            select = self._current.card_id
        self._entries = []
        if self.available():
            try:
                self._entries = list(self._lib.list(include_hidden=self.hidden_check.isChecked()))
            except Exception as e:  # noqa: BLE001
                _say(self.message, _error_text(e), "danger")
        self._fill(select)

    def _matches(self, e: Any) -> bool:
        kind = self.kind_combo.currentData()
        if kind and e.kind != kind:
            return False
        q = self.search_edit.text().strip().lower()
        return not q or any(q in s.lower() for s in (e.name, e.keyword, list_keyword(e)))

    def _fill(self, select: str | None = None) -> None:
        if select is None and self._current is not None:
            select = self._current.card_id
        usage = self._usage()
        verify = self._verify_usage()
        self.rows = [e for e in self._entries if self._matches(e)]
        self._loading = True
        try:
            self.table.setRowCount(0)
            pick = -1
            for r, e in enumerate(self.rows):
                self.table.insertRow(r)
                name = _bold(_ro_item(e.name + (" (숨김)" if e.hidden else ""), tip=True))
                kind = _ro_item(kind_text(e.kind, e.mode, dict(e.values)))
                color_chip(kind, e.kind)
                used = self.usage_text(usage.get(e.card_id, []), verify.get(e.card_id, ()))
                cells = (name, _ro_item(list_keyword(e), tip=True), kind, _ro_item(source_text(e), tip=True),
                         _ro_item(imported_day(e.imported_utc)), _ro_item(used, tip=True))
                cells[4].setToolTip(seoul_text(e.imported_utc))
                for c, it in enumerate(cells):
                    if e.hidden:
                        it.setForeground(QBrush(QColor(theme.TEXT_FAINT)))
                    self.table.setItem(r, c, it)
                if "(수정됨)" in used:
                    self.table.item(r, 5).setForeground(QBrush(QColor(theme.WARNING)))
                if e.card_id == select:
                    pick = r
            if pick >= 0:
                self.table.selectRow(pick)
            else:
                self.table.clearSelection()
        finally:
            self._loading = False
        self._selection_changed()

    def select(self, card_id: str) -> bool:
        r = next((i for i, e in enumerate(self.rows) if e.card_id == card_id), -1)
        if r < 0:
            return False
        self.table.selectRow(r)
        return True

    def current(self) -> Any:
        return self._current

    def _selection_changed(self) -> None:
        if self._loading:
            return
        sel = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        r = sel[0].row() if sel else -1
        self._show(self.rows[r] if 0 <= r < len(self.rows) else None)

    # ---------------------------------------------------------------- 상세
    def _show(self, e: Any) -> None:
        self._current = e
        self.placeholder.setVisible(e is None)
        self.detail.setVisible(e is not None)
        if e is None:
            return
        self._loading = True
        try:
            self.name_edit.setText(e.name)
            self.name_edit.setCursorPosition(0)          # 긴 이름은 앞부터 보이게
            self.notes_edit.setText(e.notes)
        finally:
            self._loading = False
        self.kind_chip.setText(kind_text(e.kind, e.mode, dict(e.values)))
        set_chip(self.kind_chip, e.kind)
        try:
            text = self._lib.card_text(e.card_id)
        except Exception as err:  # noqa: BLE001
            text = ""
            _say(self.message, _error_text(err), "danger")
        curves = card_curves(text) if text else ()
        self.kw_label.setText(wrappable(e.keyword))
        self.kw_label.setToolTip(e.keyword)
        kept = ", ".join(f"{c.keyword} {c.curve_id}" for c in curves) or (
            ", ".join(str(c) for c in e.curves) if e.curves else "없음")
        self.mid_label.setText(f"{e.source_mid} · 함께 보관: {kept}")
        self.unit_label.setText(e.unit_system)
        self.source_label.setText(f"{source_text(e)} · {seoul_text(e.imported_utc, '%Y-%m-%d', e.imported_utc[:10])} 가져옴 · "
                                  f"{e.card_id}")
        origin = getattr(e, "origin", None)
        self.origin_label.setVisible(origin is not None)
        self.origin_label.setText("" if origin is None else "\n".join(
            (f"{origin.material_code} {origin.material_name} · {origin.format_label}", *header_notes(origin.header))))
        self.use_chip.setText(VALUE_USE if e.kind == "value" else RAW_USE)
        set_chip(self.use_chip, e.kind)
        self.verify_chip.setText(VERIFY_VALUE_USE if e.kind == "value" else VERIFY_RAW_USE)
        why = " / ".join(e.reasons) if e.reasons else "값을 빠짐없이 읽었습니다(값을 읽은 카드)."
        if getattr(e, "fit_values", ()):
            why += f" {FIT_NOTE}"
        self.reasons_label.setText(wrappable(f"판정 근거: {why}"))
        self._show_values(e)
        self._show_curve(e, curves)
        self.body.setPlainText(text)
        self.hide_btn.setText("다시 보이기" if e.hidden else "숨기기")

    def _show_values(self, e: Any) -> None:
        on = e.kind == "value"
        self.values_title.setVisible(on)
        self.values_table.setVisible(on)
        self.values_table.setRowCount(0)
        if not on:
            return
        try:
            specs = dict(self._app.project_service.material_specs())
        except Exception:  # noqa: BLE001
            specs = {}
        vals = dict(getattr(e, "initial_values", e.values))
        order = [k for k in specs if k in vals] + sorted(k for k in vals if k not in specs)
        for r, k in enumerate(order):
            spec = specs.get(k)
            self.values_table.insertRow(r)
            cells = (k, f"{vals[k]:g}", getattr(spec, "unit", "") or "", getattr(spec, "description", "") or "")
            for c, text in enumerate(cells):
                self.values_table.setItem(r, c, _ro_item(text))
        self.values_table.setFixedHeight(32 + 30 * max(1, len(order)))

    def _show_curve(self, e: Any, curves: tuple) -> None:
        first = next((c for c in curves if c.keyword == "*DEFINE_CURVE" and len(c.points) >= 2), None)
        on = e.kind == "raw" and first is not None
        self.curve_box.setVisible(on)
        if not on:
            return
        if self.curve_canvas is None:
            from ap_pkg_matfit.ui.widgets import make_canvas
            self.curve_canvas, self.curve_fig = make_canvas(4.2, 2.4)
            self.curve_canvas.setMinimumHeight(200)
            self.curve_canvas.setMaximumHeight(240)
            self.curve_box.layout().addWidget(self.curve_canvas)
        self.curve_title.setText(f"첫 곡선 미리보기 — *DEFINE_CURVE {first.curve_id} (원본 점, 배율·오프셋 적용 전)")
        fig = self.curve_fig
        fig.clear()
        ax = fig.add_subplot(111)
        theme.style_axes(ax, grid_axis="both")
        xs = [p[0] for p in first.points]
        ys = [p[1] for p in first.points]
        ax.plot(xs, ys, color=theme.BADGES["purple"][1], marker="o", markersize=3, linewidth=1.6)
        ax.set_xlabel("가로(원본 값)")
        ax.set_ylabel("세로(원본 값)")
        self.curve_canvas.draw_idle()

    # ---------------------------------------------------------------- 이름·메모·숨기기
    def _rename(self) -> None:
        e = self._current
        if self._loading or e is None:
            return
        text = self.name_edit.text().strip()
        if text == e.name:
            return
        try:
            new = self._lib.set_name(e.card_id, text)
        except Exception as err:  # noqa: BLE001
            _say(self.message, _error_text(err), "danger")
            self._loading = True
            try:
                self.name_edit.setText(e.name)
            finally:
                self._loading = False
            return
        _say(self.message, f"이름 바꿈: {e.name} → {new.name}", "success")
        self.refresh(new.card_id)
        self.changed.emit()

    def _save_notes(self) -> None:
        e = self._current
        if self._loading or e is None or self.notes_edit.text() == e.notes:
            return
        try:
            self._lib.set_notes(e.card_id, self.notes_edit.text())
        except Exception as err:  # noqa: BLE001
            _say(self.message, _error_text(err), "danger")
            return
        _say(self.message, f"메모 저장: {e.name}", "success")
        self.refresh(e.card_id)

    def toggle_hidden(self) -> None:
        e = self._current
        if e is None:
            return
        try:
            new = self._lib.hide(e.card_id, not e.hidden)
        except Exception as err:  # noqa: BLE001
            _say(self.message, _error_text(err), "danger")
            return
        _say(self.message, f"{'숨김' if new.hidden else '다시 보임'}: {new.name}"
                           + (" — '숨긴 카드 보기'로 다시 볼 수 있습니다." if new.hidden else ""), "success")
        self._current = None if (new.hidden and not self.hidden_check.isChecked()) else new
        self.refresh(None if self._current is None else new.card_id)
        self.changed.emit()

    # ---------------------------------------------------------------- 가져오기
    def import_file(self, path: str | None = None) -> bool:
        if not self.available():
            return False
        path = path or self.pick_file()
        if not path:
            return False
        dlg = CardImportDialog(self._lib, path, self, pick_file=self.pick_file)
        self.run_dialog(dlg)
        return self._show_imported(dlg.imported)

    def import_matnexus(self) -> bool:
        """MatNexus 창을 열고, 거기서 등록한 카드를 목록에 보인다."""
        if not self.matnexus_btn.isEnabled():
            return False
        from .matnexus_dialog import MatNexusDialog
        dlg = MatNexusDialog(self._matnexus, self)
        self.run_dialog(dlg)
        return self._show_imported(tuple(dlg.registered))

    def _show_imported(self, imported: tuple[Any, ...]) -> bool:
        if not imported:
            return False
        self.search_edit.blockSignals(True)
        self.search_edit.clear()                     # 새 항목이 거름에 가리지 않게
        self.search_edit.blockSignals(False)
        self.kind_combo.blockSignals(True)
        self.kind_combo.setCurrentIndex(0)
        self.kind_combo.blockSignals(False)
        self._current = None
        self.refresh(imported[0].card_id)
        _say(self.message, f"{len(imported)}개 가져옴: {', '.join(e.name for e in imported)}", "success")
        self.changed.emit()
        return True


# ---------------------------------------------------------------- PKG 재료 표 › 카드 고르기 창(§9.3)

class CardPickDialog(QDialog):
    """재료 키 하나에 쓸 카드 고르기(할당만, 가져오기 없음). 결과: `action` = "apply"(`choice` = 항목) |
    "clear"(`clear_text` 버튼: PKG 문맥은 직접 입력으로, 가상검증 문맥은 덮어쓰기를 빼고 PKG 기본) |
    "library"(아무것도 바꾸지 않고 닫은 뒤 `library_requested`) | ""(취소).

    `context` = "pkg"(2. 모델 › 시편 설계 재료 표, 기본) | "verify"(4 › 가상검증 설계안 재료: 이 설계안에서만 바꿔 끼움)."""

    library_requested = Signal()       # [라이브러리 열기]: 1. 환경 › 재료카드 라이브러리로 가 달라(창이 탭을 바꾼다)

    def __init__(self, library: Any, material: str, current_card_id: str = "",
                 parent: QWidget | None = None, *, clear_text: str = "직접 입력으로", context: str = "pkg") -> None:
        super().__init__(parent)
        self._lib = library
        self.material = material
        self.current_card_id = current_card_id
        self.context = context
        self.action = ""
        self.choice: Any = None
        self.rows: list[Any] = []
        self.setWindowTitle(f"재료카드 고르기 — {material}")
        self.resize(640, 520)
        title = QLabel(f"재료카드 고르기 — {material}")
        title.setObjectName("cardTitle")
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("이름·키워드 검색")
        self.library_btn = QPushButton("라이브러리 열기")
        self.library_btn.setToolTip("1. 환경 › 재료카드 라이브러리로 갑니다(.k 가져오기·이름·숨기기). 이 창은 아무것도 "
                                    "적용하지 않고 닫히며, 표의 저장 전 편집은 그대로 남습니다.")
        self.table = CappedTable(PICK_COLUMNS, PICK_EMPTY_TEXT, {0: 220, 1: 220})
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setMinimumHeight(200)
        self.desc = QLabel("카드를 고르세요.")
        self.desc.setWordWrap(True)
        self.desc.setMinimumHeight(44)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.clear_btn = QPushButton(clear_text)
        self.clear_btn.setToolTip(VERIFY_CLEAR_TIP if context == "verify" else
                                  "카드 연결을 풀고 값을 직접 입력합니다(지금 값은 남습니다).")
        self.clear_btn.setEnabled(bool(current_card_id))      # 가상검증: 덮어쓰기가 있을 때만
        self.cancel_btn = QPushButton("취소")
        self.apply_btn = QPushButton("적용")
        theme.set_role("primary", self.apply_btn)
        self.apply_btn.setEnabled(False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)
        lay.addWidget(title)
        srow = QHBoxLayout()
        srow.addWidget(self.search_edit, 1)
        srow.addWidget(self.library_btn)
        lay.addLayout(srow)
        lay.addWidget(self.table, 1)
        lay.addWidget(self.desc)
        lay.addWidget(self.message)
        brow = QHBoxLayout()
        brow.addWidget(self.clear_btn)
        brow.addStretch(1)
        brow.addWidget(self.cancel_btn)
        brow.addWidget(self.apply_btn)
        lay.addLayout(brow)
        self.search_edit.textChanged.connect(lambda _t: self.refresh())
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.library_btn.clicked.connect(self.open_library)
        self.clear_btn.clicked.connect(self.choose_clear)
        self.cancel_btn.clicked.connect(self.reject)
        self.apply_btn.clicked.connect(self.choose_apply)
        self.refresh(current_card_id or None)

    def refresh(self, select: str | None = None) -> None:
        cur = self.selected()
        if select is None and cur is not None:
            select = cur.card_id
        entries: list[Any] = []
        if self._lib is not None:
            try:
                entries = list(self._lib.list())
            except Exception as e:  # noqa: BLE001
                _say(self.message, _error_text(e), "danger")
        q = self.search_edit.text().strip().lower()
        self.rows = [e for e in entries if not q or any(q in s.lower() for s in (e.name, e.keyword,
                                                                                  list_keyword(e)))]
        self.table.blockSignals(True)
        try:
            self.table.setRowCount(0)
            pick = -1
            for r, e in enumerate(self.rows):
                self.table.insertRow(r)
                kind = _ro_item(kind_text(e.kind, e.mode, dict(e.values)))
                color_chip(kind, e.kind)
                for c, it in enumerate((_bold(_ro_item(e.name)), _ro_item(list_keyword(e)), kind)):
                    self.table.setItem(r, c, it)
                if e.card_id == select:
                    pick = r
        finally:
            self.table.blockSignals(False)
        if pick >= 0:
            self.table.selectRow(pick)
        self._selection_changed()

    def select(self, card_id: str) -> bool:
        r = next((i for i, e in enumerate(self.rows) if e.card_id == card_id), -1)
        if r >= 0:
            self.table.selectRow(r)
        return r >= 0

    def selected(self) -> Any:
        sel = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        r = sel[0].row() if sel else -1
        return self.rows[r] if 0 <= r < len(self.rows) else None

    def _selection_changed(self) -> None:
        e = self.selected()
        self.apply_btn.setEnabled(e is not None)
        if e is None:
            self.desc.setText("카드를 고르세요.")
            self.desc.setStyleSheet("")
            return
        head = f"<b>{e.name}</b> · {kind_text(e.kind, e.mode, dict(e.values))}<br>"
        if e.kind == "raw":
            body = VERIFY_RAW_PICK_NOTE if self.context == "verify" else f"{self.material} {RAW_PICK_NOTE}"
            bg, _fg, bd = theme.BADGES["purple"]
        else:
            body = (VERIFY_VALUE_PICK_NOTE.format(material=self.material) if self.context == "verify" else
                    f"{self.material} 값을 카드 값으로 바꿉니다(카드에 없는 칸은 비움). 재료 모델도 카드에 맞춥니다. "
                    "고쳐 쓸 수 있고 최적화 초기값이 됩니다.")
            bg, _fg, bd = theme.BADGES["info"]
        self.desc.setText(head + body)
        self.desc.setStyleSheet(f"background:{bg};border:1px solid {bd};border-radius:6px;padding:6px 10px;")

    def choose_apply(self) -> bool:
        e = self.selected()
        if e is None:
            return False
        self.action, self.choice = "apply", e
        self.accept()
        return True

    def choose_clear(self) -> None:
        self.action, self.choice = "clear", None
        self.accept()

    def open_library(self) -> None:
        """[라이브러리 열기]: 아무것도 적용하지 않고 닫은 뒤 `library_requested`(받는 쪽이 1. 환경 탭으로 바꾼다)."""
        self.action, self.choice = "library", None
        self.reject()
        self.library_requested.emit()


__all__ = ["MaterialCardsPanel", "CardImportDialog", "CardPickDialog", "CardInfo", "kind_text", "short_keyword",
           "list_keyword", "value_kind", "UNIT_SYSTEMS", "RAW_PICK_NOTE", "OTHER_UNIT_TEXT", "PICK_EMPTY_TEXT",
           "VERIFY_VALUE_USE", "VERIFY_RAW_USE"]
