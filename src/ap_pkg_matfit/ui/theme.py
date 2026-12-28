"""UI 시각 테마: 팔레트·폰트·QSS와 공용 꾸밈 위젯(카드·배지·표·이벤트 로그 강조).

앱 시작(`ui/__main__.py`), 화면 캡처(`tools/capture_screenshots.py`), UI 시험(`tests/ui/conftest.py`)이
모두 `apply_theme(app)` 하나로 같은 모양을 쓴다. 동작·텍스트는 바꾸지 않고 표시만 다룬다.
"""
from __future__ import annotations

from typing import Iterable, Mapping

from PySide6.QtCore import QModelIndex, QRect, Qt, QTimer
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QPainter, QPalette, QSyntaxHighlighter, QTextCharFormat,
                           QTextDocument)
from PySide6.QtWidgets import (QAbstractItemView, QAbstractSpinBox, QApplication, QFrame, QHeaderView, QLabel, QLineEdit,
                               QPlainTextEdit, QStyle, QStyleOptionViewItem, QStyledItemDelegate, QTableWidget, QVBoxLayout,
                               QWidget)

# ---------------------------------------------------------------- 색
BG = "#F3F4F6"
SURFACE = "#FFFFFF"
SURFACE_ALT = "#F9FAFB"
BORDER = "#E5E7EB"
BORDER_STRONG = "#D1D5DB"
TEXT = "#111827"
TEXT_MUTED = "#6B7280"
TEXT_FAINT = "#9CA3AF"
ACCENT = "#2563EB"
ACCENT_HOVER = "#1D4ED8"
ACCENT_PRESSED = "#1E40AF"
ACCENT_SOFT = "#EFF6FF"
ACCENT_SOFT2 = "#DBEAFE"
SUCCESS = "#15803D"
WARNING = "#B45309"
DANGER = "#DC2626"
# 실패(빨간 칸) 배경·글: 메쉬 검사 실패 행, PKG 블록 표·층 표 검사 칸(스핀에는 QSS 대신 표 항목 배경만 칠한다)
FAIL_BG = "#FEE2E2"
FAIL_FG = "#B91C1C"

# 그래프용 강조색 계열 팔레트(진한 → 옅은 블루, 이후 보조색).
CHART_COLORS = ("#2563EB", "#93C5FD", "#1E3A8A", "#60A5FA", "#0EA5E9", "#64748B")
# 설계안·카드처럼 서로 구별해야 하는 계열(HTML 비교 리포트와 같은 순서).
SERIES_COLORS = ("#2563EB", "#F59E0B", "#10B981", "#8B5CF6", "#EF4444", "#0EA5E9", "#64748B", "#EC4899")

# 배지 종류별 (배경, 글자, 테두리)
BADGES: Mapping[str, tuple[str, str, str]] = {
    "success": ("#DCFCE7", "#166534", "#BBF7D0"),
    "warning": ("#FEF3C7", "#92400E", "#FDE68A"),
    "danger": ("#FEE2E2", "#991B1B", "#FECACA"),
    "info": ("#DBEAFE", "#1E40AF", "#BFDBFE"),
    "neutral": ("#F3F4F6", "#374151", "#E5E7EB"),
    "purple": ("#F3E8FF", "#6B21A8", "#E9D5FF"),     # 재료카드 '원본 카드' 칩
}

_STATUS_KIND = {
    "succeeded": "success", "approved": "success",
    "completed_with_warnings": "warning", "waiting_license": "warning", "interrupted": "warning", "held": "warning",
    "pending": "warning", "awaiting_lock": "warning",
    "failed": "danger", "gate_blocked": "danger", "rejected": "danger",
    "queued": "info", "running": "info",
    "cancelled": "neutral", "none": "neutral",
}


def status_kind(status: str | None) -> str:
    """실행·승인 상태 코드 → 배지 종류(success·warning·danger·info·neutral)."""
    return _STATUS_KIND.get(str(status), "neutral") if status else "neutral"


def _font_family() -> str:
    fams = set(QFontDatabase.families())
    for f in ("Malgun Gothic", "맑은 고딕", "Segoe UI"):
        if f in fams:
            return f
    return QApplication.font().family()


def _mono_family() -> str:
    fams = set(QFontDatabase.families())
    for f in ("Consolas", "Cascadia Mono", "D2Coding", "Courier New"):
        if f in fams:
            return f
    return "monospace"


def mono_font(point_size: float = 9) -> QFont:
    f = QFont()
    f.setFamilies([_mono_family(), _font_family()])   # 한글은 본문 폰트로 대체
    f.setPointSizeF(point_size)
    f.setStyleHint(QFont.Monospace)
    return f


def _badge_qss() -> str:
    out = []
    for kind, (bg, fg, bd) in BADGES.items():
        out.append(f'QLabel[badge="{kind}"]{{background:{bg};color:{fg};border:1px solid {bd};'
                   f'border-radius:10px;padding:2px 10px;font-weight:600;}}')
    return "\n".join(out)


def stylesheet() -> str:
    return f"""
QWidget {{ color:{TEXT}; }}
QMainWindow, QWidget#appBody {{ background:{BG}; }}
QToolTip {{ background:{SURFACE}; color:{TEXT}; border:1px solid {BORDER_STRONG}; padding:4px 8px; }}

/* 헤더 바 */
QFrame#appHeader {{ background:{SURFACE}; border:none; border-bottom:1px solid {BORDER}; }}
QLabel#appTitle {{ font-size:14pt; font-weight:700; color:{TEXT}; }}
QLabel#appMark {{ background:{ACCENT}; color:white; border-radius:6px; font-weight:700; font-size:10pt;
                  min-width:28px; max-width:28px; min-height:28px; max-height:28px; qproperty-alignment:AlignCenter; }}
QLabel#appProject {{ font-size:10pt; font-weight:600; color:{TEXT}; }}
QLabel#appPath {{ color:{TEXT_MUTED}; font-size:9pt; }}
QToolButton#helpButton {{ background:{SURFACE}; color:{TEXT}; border:1px solid {BORDER_STRONG}; border-radius:6px;
                         padding:6px 22px 6px 12px; font-weight:600; }}
QToolButton#helpButton:hover {{ background:{SURFACE_ALT}; border-color:{TEXT_FAINT}; }}
QToolButton#helpButton::menu-indicator {{ subcontrol-position:right center; right:8px; }}
QMenu#helpMenu {{ background:{SURFACE}; border:1px solid {BORDER_STRONG}; padding:4px; }}
QMenu#helpMenu::item {{ padding:6px 18px; border-radius:4px; }}
QMenu#helpMenu::item:selected {{ background:{ACCENT_SOFT2}; color:{TEXT}; }}

/* 탭(밑줄 강조형) */
QTabWidget::pane {{ border:none; background:transparent; }}
QTabWidget#mainTabs::pane {{ border-top:1px solid {BORDER}; }}
QScrollArea#pageScroll, QScrollArea#pageScroll > QWidget > QWidget {{ background:transparent; }}
QTabWidget::tab-bar {{ left:12px; }}
QTabBar {{ background:transparent; qproperty-drawBase:0; }}
QTabBar::tab {{ background:transparent; color:{TEXT_MUTED}; padding:9px 18px; margin-right:2px;
               border:none; border-bottom:2px solid transparent; font-weight:600; }}
QTabBar::tab:hover {{ color:{TEXT}; border-bottom:2px solid {BORDER_STRONG}; }}
QTabBar::tab:selected {{ color:{ACCENT}; border-bottom:2px solid {ACCENT}; }}
QTabWidget#mainTabs > QTabBar {{ background:{SURFACE}; }}
QTabWidget#mainTabs > QTabBar::tab {{ padding:10px 22px; font-size:10.5pt; }}

/* 카드 */
QFrame#card {{ background:{SURFACE}; border:1px solid {BORDER}; border-radius:8px; }}
QFrame#card QLabel {{ background:transparent; }}
QLabel#cardTitle {{ font-size:11pt; font-weight:700; color:{TEXT}; }}
QLabel#cardHint {{ color:{TEXT_MUTED}; }}
QLabel[muted="true"] {{ color:{TEXT_MUTED}; }}
QLabel[tone="success"] {{ color:{SUCCESS}; font-weight:700; }}
QLabel[tone="danger"] {{ color:{DANGER}; font-weight:700; }}
QLabel[tone="warning"] {{ color:{WARNING}; font-weight:700; }}
QLabel[note="true"] {{ color:{WARNING}; background:#FFFBEB; border:1px solid #FDE68A; border-radius:6px;
                       padding:6px 10px; }}
QLabel#pageTitle {{ font-size:15pt; font-weight:700; }}

/* 버튼: 기본=외곽선, primary=채움, danger=빨강 외곽선 */
QPushButton {{ background:{SURFACE}; color:{TEXT}; border:1px solid {BORDER_STRONG}; border-radius:6px;
               padding:6px 14px; min-height:20px; font-weight:600; }}
QPushButton:hover {{ background:{SURFACE_ALT}; border-color:{TEXT_FAINT}; }}
QPushButton:pressed {{ background:{BORDER}; }}
QPushButton:focus {{ border-color:{ACCENT}; }}
QPushButton:disabled {{ background:{BG}; color:{TEXT_FAINT}; border-color:{BORDER}; }}
QPushButton[role="primary"] {{ background:{ACCENT}; color:white; border:1px solid {ACCENT}; }}
QPushButton[role="primary"]:hover {{ background:{ACCENT_HOVER}; border-color:{ACCENT_HOVER}; }}
QPushButton[role="primary"]:pressed {{ background:{ACCENT_PRESSED}; }}
QPushButton[role="primary"]:disabled {{ background:#BFDBFE; color:#F8FAFC; border-color:#BFDBFE; }}
QPushButton[role="danger"] {{ background:{SURFACE}; color:{DANGER}; border:1px solid #FCA5A5; }}
QPushButton[role="danger"]:hover {{ background:#FEF2F2; border-color:{DANGER}; }}
QPushButton[role="danger"]:disabled {{ color:#FCA5A5; border-color:#FEE2E2; background:{SURFACE}; }}

/* 입력 */
QLineEdit, QComboBox, QPlainTextEdit, QTextEdit, QListWidget {{
    background:{SURFACE}; border:1px solid {BORDER_STRONG}; border-radius:6px;
    selection-background-color:{ACCENT_SOFT2}; selection-color:{TEXT}; }}
QLineEdit, QComboBox {{ padding:5px 8px; min-height:20px; }}
/* QSpinBox·QDoubleSpinBox는 기본 스타일(테두리 QSS를 주면 화살표 버튼이 깨진다) */
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus, QListWidget:focus {{ border-color:{ACCENT}; }}
QLineEdit:disabled, QComboBox:disabled {{ background:{BG}; color:{TEXT_FAINT}; }}
QLineEdit[fail="true"], QComboBox[fail="true"] {{ background:{FAIL_BG}; color:{FAIL_FG}; }}
QComboBox::drop-down {{ border:none; width:24px; }}
/* 보기 고르기(5·6번 탭의 단계·케이스, `picker`): 무엇을 보고 있는지 눈에 띄게 — 큰 굵은 글자 + 강조색 */
QLabel[picker="true"] {{ font-size:10.5pt; font-weight:700; color:{TEXT}; }}
QComboBox[picker="true"] {{ font-size:11pt; font-weight:700; color:{ACCENT_PRESSED}; background:{ACCENT_SOFT};
    border:2px solid {ACCENT}; border-radius:6px; padding:4px 8px; }}
QComboBox[picker="true"]:hover {{ background:{ACCENT_SOFT2}; }}
QComboBox[picker="true"]:disabled {{ background:{BG}; color:{TEXT_FAINT}; border-color:{BORDER_STRONG}; }}
QComboBox QAbstractItemView {{ border:1px solid {BORDER_STRONG}; background:{SURFACE};
    selection-background-color:{ACCENT_SOFT2}; selection-color:{TEXT}; outline:0; }}
QListWidget {{ padding:4px; outline:0; }}
QListWidget::item {{ padding:3px 4px; border-radius:4px; }}
QListWidget::item:hover {{ background:{SURFACE_ALT}; }}
QListWidget::item:selected {{ background:{ACCENT_SOFT}; color:{TEXT}; }}
QCheckBox {{ spacing:6px; }}
QPlainTextEdit {{ padding:6px; }}
QPlainTextEdit#eventLog, QPlainTextEdit#codeView {{ background:{SURFACE_ALT}; border:1px solid {BORDER};
    color:#374151; }}

/* 표 */
QTableView {{ background:{SURFACE}; alternate-background-color:{SURFACE_ALT}; border:1px solid {BORDER};
              border-radius:6px; gridline-color:#F1F2F4; selection-background-color:{ACCENT_SOFT2};
              selection-color:{TEXT}; outline:0; }}
QTableView::item {{ padding:4px 8px; }}
QHeaderView {{ background:transparent; }}
QHeaderView::section {{ background:#F3F4F6; color:#374151; font-weight:700; border:none;
                        border-bottom:1px solid {BORDER}; border-right:1px solid {BORDER}; padding:6px 8px; }}
QHeaderView::section:last {{ border-right:none; }}
QTableCornerButton::section {{ background:#F3F4F6; border:none; }}

/* 진행률(얇고 둥글게) */
QProgressBar {{ background:{BORDER}; border:none; border-radius:3px; max-height:6px; min-height:6px; }}
QProgressBar::chunk {{ background:{ACCENT}; border-radius:3px; }}

/* 스플리터·스크롤바 */
QSplitter::handle {{ background:transparent; }}
QSplitter::handle:horizontal {{ width:12px; }}
QSplitter::handle:vertical {{ height:12px; }}
QScrollBar:vertical {{ background:transparent; width:10px; margin:2px; }}
QScrollBar::handle:vertical {{ background:{BORDER_STRONG}; border-radius:3px; min-height:24px; }}
QScrollBar::handle:vertical:hover {{ background:{TEXT_FAINT}; }}
QScrollBar:horizontal {{ background:transparent; height:10px; margin:2px; }}
QScrollBar::handle:horizontal {{ background:{BORDER_STRONG}; border-radius:3px; min-width:24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width:0; height:0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background:transparent; }}

/* 상태 표시줄 */
QStatusBar {{ background:{SURFACE}; border-top:1px solid {BORDER}; color:{TEXT_MUTED}; }}
QStatusBar::item {{ border:none; }}

/* 데모 띠·KPI·접이식 */
QLabel#demoBanner {{ background:#FFF7ED; color:#9A3412; border:1px solid #FDBA74; border-radius:6px;
                     padding:5px 12px; font-weight:700; }}
QFrame#agentBand {{ background:#FFF7ED; border:1px solid #FDBA74; border-radius:6px; }}
QLabel#agentBandText {{ color:#9A3412; font-weight:700; background:transparent; }}
QFrame#kpiCard {{ background:{SURFACE}; border:1px solid {BORDER}; border-radius:8px; }}
QLabel#kpiName {{ color:{TEXT_MUTED}; font-weight:600; }}
QLabel#kpiValue {{ font-size:14pt; font-weight:700; color:{TEXT}; }}
QToolButton#collapseToggle {{ border:none; background:transparent; font-weight:700; color:#374151; padding:2px 0; }}
QToolButton#collapseToggle:hover {{ color:{ACCENT}; }}
QToolButton[role="seg"] {{ background:{SURFACE}; border:1px solid {BORDER_STRONG}; padding:4px 10px; border-radius:6px; }}
QToolButton[role="seg"]:checked {{ background:{ACCENT_SOFT2}; border-color:{ACCENT}; color:{ACCENT_PRESSED}; }}
QToolButton[role="seg"]:disabled {{ background:{BG}; color:{TEXT_FAINT}; border-color:{BORDER}; }}

{_badge_qss()}
"""


def _palette() -> QPalette:
    p = QPalette()
    p.setColor(QPalette.Window, QColor(BG))
    p.setColor(QPalette.WindowText, QColor(TEXT))
    p.setColor(QPalette.Base, QColor(SURFACE))
    p.setColor(QPalette.AlternateBase, QColor(SURFACE_ALT))
    p.setColor(QPalette.Text, QColor(TEXT))
    p.setColor(QPalette.Button, QColor(SURFACE))
    p.setColor(QPalette.ButtonText, QColor(TEXT))
    p.setColor(QPalette.Highlight, QColor(ACCENT))
    p.setColor(QPalette.HighlightedText, QColor("#FFFFFF"))
    p.setColor(QPalette.PlaceholderText, QColor(TEXT_FAINT))
    p.setColor(QPalette.ToolTipBase, QColor(SURFACE))
    p.setColor(QPalette.ToolTipText, QColor(TEXT))
    p.setColor(QPalette.Link, QColor(ACCENT))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor(TEXT_FAINT))
    return p


def apply_theme(app: QApplication) -> None:
    """Fusion 스타일 + 밝은 팔레트 + 본문 폰트(Malgun Gothic 10pt, 없으면 Segoe UI) + QSS."""
    app.setStyle("Fusion")
    app.setPalette(_palette())
    font = QFont(_font_family())
    font.setPointSize(10)
    font.setHintingPreference(QFont.PreferNoHinting)
    app.setFont(font)
    app.setStyleSheet(stylesheet())


# ---------------------------------------------------------------- 꾸밈 도우미

def _repolish(w: QWidget) -> None:
    st = w.style()
    st.unpolish(w)
    st.polish(w)
    w.update()


def set_role(role: str, *buttons: QWidget) -> None:
    """버튼 역할: primary(강조색 채움)·danger(빨강 외곽선)·기본(외곽선)."""
    for b in buttons:
        b.setProperty("role", role)
        _repolish(b)


def set_badge(label: QLabel, kind: str) -> None:
    """라벨을 상태 배지로 표시한다(텍스트는 그대로)."""
    if label.property("badge") != kind:
        label.setProperty("badge", kind)
        _repolish(label)


def set_tone(label: QLabel, tone: str) -> None:
    """라벨 글자색만 상태색으로(성공·경고·실패)."""
    label.setProperty("tone", tone)
    _repolish(label)


FIELD_FAIL = "fail_reason"            # 빨간 입력 칸(`mark_field`)의 동적 속성: 까닭 글(비면 보통 칸)


def _paint_fail(w: QWidget, on: bool) -> None:
    """칸 바탕을 실패색으로(on) 또는 되돌린다. 스핀은 테두리 QSS 없이(화살표가 깨진다) 스핀과 그 안 줄 입력의 팔레트를, 줄
    입력·콤보는 앱 QSS가 바탕을 정해 팔레트가 먹지 않으므로 `fail` 속성 QSS를 쓴다."""
    if not isinstance(w, QAbstractSpinBox):
        w.setProperty("fail", on)
        _repolish(w)
        return
    for t in (w, *w.findChildren(QLineEdit)):
        if on:
            pal = t.palette()
            pal.setColor(QPalette.Base, QColor(FAIL_BG))
            pal.setColor(QPalette.Text, QColor(FAIL_FG))
            t.setPalette(pal)
        else:
            t.setPalette(QPalette())        # 앱 팔레트로


def mark_field(w: QWidget, reason: str) -> None:
    """입력 칸(스핀·줄 입력·콤보)을 빨갛게 하고 말풍선 앞에 까닭을 붙인다. 원래 말풍선은 `unmark_field`가 되돌린다. reason이
    비면 `unmark_field`."""
    if not reason:
        unmark_field(w)
        return
    if not w.property(FIELD_FAIL):
        w.setProperty("fail_tip", w.toolTip())
        _paint_fail(w, True)
    w.setProperty(FIELD_FAIL, reason)
    base = w.property("fail_tip") or ""
    w.setToolTip(f"오류: {reason}" + (f"\n\n{base}" if base else ""))


def unmark_field(w: QWidget) -> None:
    """`mark_field`를 푼다(빨간 칸이 아니면 아무것도 하지 않는다)."""
    if not w.property(FIELD_FAIL):
        return
    w.setProperty(FIELD_FAIL, "")
    _paint_fail(w, False)
    w.setToolTip(w.property("fail_tip") or "")


def picker(label: QLabel, combo: QWidget) -> None:
    """보기 고르기(단계·케이스 등, 그래프가 무엇을 보이는지 정하는 콤보)와 그 이름표: 큰 굵은 글자·강조색 테두리.
    5번 실행 현황과 6번 결과의 단계·케이스 고르기가 같은 모양이다."""
    for w in (label, combo):
        w.setProperty("picker", True)
        _repolish(w)


def muted(*labels: QLabel) -> None:
    for lab in labels:
        lab.setProperty("muted", True)
        _repolish(lab)


def card(title: str | None = None, hint: str | None = None, *, spacing: int = 10) -> tuple[QFrame, QVBoxLayout]:
    """흰 카드 패널(둥근 모서리·얇은 테두리)과 그 안쪽 세로 레이아웃."""
    frame = QFrame()
    frame.setObjectName("card")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(16, 14, 16, 16)
    lay.setSpacing(spacing)
    if title:
        t = QLabel(title)
        t.setObjectName("cardTitle")
        lay.addWidget(t)
    if hint:
        h = QLabel(hint)
        h.setObjectName("cardHint")
        h.setWordWrap(True)
        lay.addWidget(h)
    return frame, lay


def page_layout(widget: QWidget) -> QVBoxLayout:
    lay = QVBoxLayout(widget)
    lay.setContentsMargins(16, 16, 16, 16)
    lay.setSpacing(12)
    return lay


# ---------------------------------------------------------------- 표

FAIL_ROLE = Qt.UserRole + 50          # 이 역할이 참인 칸은 선택된 행에서도 실패 배경(FAIL_BG)을 그대로 보인다


class NumericDelegate(QStyledItemDelegate):
    """숫자로 읽히는 칸은 오른쪽 정렬. 실패 칸(FAIL_ROLE)은 선택 강조 대신 칸 배경을 보인다."""

    def initStyleOption(self, option: QStyleOptionViewItem, index: QModelIndex) -> None:  # noqa: N802
        super().initStyleOption(option, index)
        if index.data(FAIL_ROLE):
            option.state &= ~QStyle.State_Selected
        txt = option.text.strip()
        if txt:
            try:
                float(txt)
            except ValueError:
                return
            option.displayAlignment = Qt.AlignRight | Qt.AlignVCenter


class Table(QTableWidget):
    """테마 표: 교차 행 색·행 번호 숨김·내용 맞춤 열 너비(마지막 열 stretch)·숫자 오른쪽 정렬·빈 표 안내."""

    def __init__(self, headers: Iterable[str], placeholder: str = "표시할 항목이 없습니다.",
                 parent: QWidget | None = None, max_widths: Mapping[int, int] | None = None) -> None:
        hs = list(headers)
        super().__init__(0, len(hs), parent)
        self._max_widths = dict(max_widths or {})   # 열별 최대 폭(긴 글은 줄임표, 툴팁에 전체)
        self.fit_margin = 12                        # 열 너비 = 내용 폭 + 이 여유
        self.setHorizontalHeaderLabels(hs)
        self.placeholder = placeholder
        self.setAlternatingRowColors(True)
        self.setShowGrid(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setWordWrap(False)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(30)
        hh = self.horizontalHeader()
        hh.setStretchLastSection(True)
        hh.setSectionResizeMode(QHeaderView.Interactive)
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hh.setHighlightSections(False)
        self.setItemDelegate(NumericDelegate(self))
        self._fit_pending = False
        m = self.model()
        m.rowsInserted.connect(self._schedule_fit)
        m.dataChanged.connect(self._schedule_fit)
        m.modelReset.connect(self._schedule_fit)
        self._fit_columns()

    def _schedule_fit(self, *_args: object) -> None:
        if not self._fit_pending:       # 문맥 객체 = 표: 그 전에 표가 지워지면 예약도 버린다
            self._fit_pending = True
            QTimer.singleShot(0, self, self._fit_columns)

    def _fit_columns(self) -> None:
        self._fit_pending = False
        n = self.columnCount()
        hh = self.horizontalHeader()
        for c in range(max(n - 1, 0)):
            self.resizeColumnToContents(c)
            hh.resizeSection(c, min(max(hh.sectionSize(c) + self.fit_margin, 72), 360, self._max_widths.get(c, 360)))

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt 이름)
        super().paintEvent(event)
        if self.rowCount() == 0 and self.placeholder:
            p = QPainter(self.viewport())
            p.setPen(QColor(TEXT_FAINT))
            r: QRect = self.viewport().rect().adjusted(12, 12, -12, -12)
            p.drawText(r, Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, self.placeholder)
            p.end()


# ---------------------------------------------------------------- 이벤트 로그

# 주요 이벤트(단계 시작·게이트 판정·완료 등)만 색으로 강조한다. 텍스트는 바꾸지 않는다.
_LOG_RULES: tuple[tuple[tuple[str, ...], str, bool], ...] = (
    (("해석 실패", "실행 중단", "실행 취소"), DANGER, True),
    (("합격 판정",), "#7C3AED", True),
    (("단계 시작", "실행 시작"), ACCENT, True),
    (("단계 완료", "실행 종료", "검증 완료", "리포트 작성", "물성 카드 내보내기 완료", "승인 기록"), SUCCESS, True),
    (("라이선스 대기",), WARNING, False),
)


class EventLogHighlighter(QSyntaxHighlighter):
    def __init__(self, doc: QTextDocument) -> None:
        super().__init__(doc)
        self._seq = QTextCharFormat()
        self._seq.setForeground(QColor(TEXT_FAINT))
        self._dim = QTextCharFormat()
        self._dim.setForeground(QColor("#4B5563"))
        self._fmts = []
        for keys, color, bold in _LOG_RULES:
            f = QTextCharFormat()
            f.setForeground(QColor(color))
            if bold:
                f.setFontWeight(QFont.Bold)
            self._fmts.append((keys, f))

    def highlightBlock(self, text: str) -> None:  # noqa: N802 (Qt 이름)
        self.setFormat(0, len(text), self._dim)
        end = text.find("]")
        if text.startswith("[") and end > 0:
            self.setFormat(0, end + 1, self._seq)
        head = text[end + 1:] if end > 0 else text
        for keys, fmt in self._fmts:
            for k in keys:
                if head.lstrip().startswith(k):
                    self.setFormat(0, len(text), fmt)
                    self.setFormat(0, end + 1, self._seq)
                    return


def style_log(edit: QPlainTextEdit, placeholder: str = "") -> EventLogHighlighter:
    edit.setObjectName("eventLog")
    edit.setFont(mono_font(9))
    edit.setLineWrapMode(QPlainTextEdit.NoWrap)
    if placeholder:
        edit.setPlaceholderText(placeholder)
    return EventLogHighlighter(edit.document())


def style_code(edit: QPlainTextEdit, placeholder: str = "") -> None:
    edit.setObjectName("codeView")
    edit.setFont(mono_font(9))
    if placeholder:
        edit.setPlaceholderText(placeholder)


# ---------------------------------------------------------------- matplotlib

def style_axes(ax, *, grid_axis: str = "y") -> None:
    """옅은 그리드·상/우 테두리 제거·차분한 축 색."""
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(BORDER_STRONG)
    ax.tick_params(colors="#4B5563", labelsize=8, length=0)
    ax.set_axisbelow(True)
    ax.grid(True, axis=grid_axis, color="#E5E7EB", linewidth=0.8)
    ax.set_facecolor(SURFACE)


_MPL_READY = False
MPL_FONT_CANDIDATES = ("Malgun Gothic", "맑은 고딕", "DejaVu Sans")


def mpl_font_families() -> list[str]:
    """matplotlib에 실제로 등록된 폰트 이름만 후보 순서대로(없는 폰트를 넣으면 findfont 경고가 난다)."""
    from matplotlib import font_manager

    have = {f.name for f in font_manager.fontManager.ttflist}
    fams = [f for f in MPL_FONT_CANDIDATES if f in have]
    return fams or ["DejaVu Sans"]


def configure_matplotlib() -> None:
    """matplotlib 한글 폰트(Malgun Gothic)·차분한 기본 스타일. 한 번만 적용."""
    global _MPL_READY
    if _MPL_READY:
        return
    from matplotlib import rcParams

    rcParams["font.family"] = mpl_font_families()
    rcParams["axes.unicode_minus"] = False
    rcParams["mathtext.fontset"] = "dejavusans"
    rcParams["mathtext.default"] = "rm"          # 수식(로그 눈금 10^-1 등)은 DejaVu Sans: U+2212 글리프 있음
    rcParams["font.size"] = 8.5
    rcParams["axes.titlesize"] = 9.5
    rcParams["axes.titleweight"] = "bold"
    rcParams["axes.titlelocation"] = "left"
    rcParams["axes.labelcolor"] = "#374151"
    rcParams["axes.edgecolor"] = BORDER_STRONG
    rcParams["legend.frameon"] = False
    rcParams["legend.fontsize"] = 8
    rcParams["figure.facecolor"] = SURFACE
    rcParams["savefig.facecolor"] = SURFACE
    _MPL_READY = True
