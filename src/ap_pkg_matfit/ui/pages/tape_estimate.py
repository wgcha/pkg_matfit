"""시편 설계 탭 테이프 쪽의 [초기값 추정](계약 stage27c-tape-tab §6.3): 등록한 시험 데이터로 테이프 재료의 시작값을 찾아 재료 표에
저장 전 값으로 넣는다. DCB·ENF는 하중–변위 곡선(`tape_fit`), 듀폰 프레임은 하중–시간 곡선(`dupont_fit`)이고 창은 글만 다르다. 듀폰
프레임의 노멀과 전단은 같은 창이고 찾는 값의 이름만 다르다(`dupont_fit.frame_side`).

- 단추는 재료 표(`MaterialTable`)가 갖는다. 추정할 수 없으면 꺼 두고 이유를 말풍선에 보인다.
- 창은 바로 열리고 계산은 배경에서 한다(케이스마다 2~8초). 도중에 닫으면 결과를 버린다. 다시 열면 끝난 케이스는 바로 나온다.
- 정하기 어려운 계수와, 정할 수 있어도 변위 오차에 약한 강성은 체크를 꺼 둔다(`StartValue.suggested`).
- [적용]은 체크한 줄만 넣고, 그 전에 시편·데이터가 바뀌었으면 넣지 않고 알린다.
- 듀폰 프레임은 창 위에서 한 속도 카드와 속도 항까지를 고른다(계약 stage28-tape-impact §9.1). 처음은 저장된 계획을 따르고, 바꾸면 다시
  계산한다.
- 사람이 정한 탐색 범위는 바꾸지 않는다. 추정값이 그 밖이면 알린다.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QPaintEvent
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                               QScrollArea, QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.dupont_fit import ROUGH, SHEAR, DupontFit, FrameCase, dupont_fit_for, frame_side
from ap_pkg_matfit.application.speed_plan import SpeedChoice
from ap_pkg_matfit.application.tape_fit import FitCase, StartValue, TapeEstimate, TapeFit, mode_law, tape_fit_for
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.tape_coupon import TapeCoupon
from ap_pkg_matfit.domain.test_kinds import TAPE_SHEAR
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._tasks import start_task
from ap_pkg_matfit.ui.pages.coupon_editor import CouponEditor
from ap_pkg_matfit.ui.pages.material_table import MaterialTable, column_head
from ap_pkg_matfit.ui.view_models import describe_error

COLUMNS = ("", "계수", "지금 값", "추정값", "케이스별 추정값", "정할 수 있음")
C_CHECK, C_NAME, C_NOW, C_NEW, C_CASES, C_FIT = range(len(COLUMNS))
ROW_HEIGHT = 30
CELL_PADDING = 28                  # 표 칸의 좌우 여백과 글자 사이 여유 px
HEAD_TEXT = ("시험 데이터의 {} 곡선에 맞는 테이프 재료의 시작값입니다. 체크한 줄만 [적용]하면 재료 표에 들어가고 [시편 저장] 때 "
             "저장됩니다.")
MEASURE_TEXT = ("변위는 하중점에서 잰 값이어야 합니다. 시험 장비가 휜 양이나 영점 오차가 섞이면 곡선은 잘 맞아도 강성과 강도가 실제보다 "
                "작게 나옵니다.")
CAUTION_TEXT = "이 시험 곡선으로 값을 정할 수 있는가.\n주의 = 정할 수 있지만 {}\n어려움 = 다른 자료의 값을 쓰는 편이 낫습니다."


@dataclass(frozen=True, slots=True)
class Texts:
    """시편 종류마다 다른 창의 글."""
    curve: str                         # 쓰는 곡선의 이름
    seconds: str                       # 케이스 하나를 계산하는 시간
    caution: str                       # "주의"의 뜻
    measure: str                       # 계산 결과와 상관없이 늘 보이는 줄
    wrap: bool = False                 # 판정의 까닭이 문장으로 길어 표의 줄을 바꿔 다 보인다


COUPON_TEXTS = Texts(
    "하중–변위", "2~8초", "변위가 조금만 틀려도 크게 달라지는 값입니다. 변위를 하중점에서 쟀는지 확인하고 쓰세요. 강성은 최적화에서 "
    "고쳐지지 않으므로 처음에는 체크를 꺼 둡니다.", MEASURE_TEXT)
FRAME_TEXTS = Texts("하중–시간", "1~3초", "충격 에너지가 모자라거나 계산 곡선이 잘 맞지 않아 부정확할 수 있는 값입니다. 해석으로 "
                    "확인하세요.", f"{ROUGH}. 속도가 오를 때 파괴에너지는 커질 수도 줄 수도 있습니다.", True)
DEFAULTS_TEXT = "{} 칸이 아직 기본값입니다. 테이프 정적 시험의 {}로 먼저 정하거나, 칸을 비우고 느린 케이스로 찾으세요."
FIT_TEXT = {"yes": "예", "caution": "주의", "no": "어려움"}
WAITING = "계산이 끝나면 추정값이 나옵니다."
CHANGED = "그사이 시편이나 데이터가 바뀌어 이 추정값을 넣지 않았습니다. 창을 닫고 [초기값 추정]을 다시 누르세요."
RANGE_HINT = " — 적용하면 탐색 범위 표에서 범위를 고쳐야 저장할 수 있습니다"


def _plain(e: Exception) -> str:
    """값·데이터의 문제는 이유만, 그 밖의 오류는 종류까지."""
    return e.message if isinstance(e, MatfitError) else describe_error(e)


def _digits(v: float) -> float:
    """유효 숫자 네 자리(추정 오차보다 충분히 촘촘하다). 표에 보이는 값과 저장되는 값이 같다."""
    return float(f"{v:.4g}")


class TapeEstimateDialog(QDialog):
    """추정값 표와 메모. `show_result`가 오기 전에는 계산 중 표시만 보인다. `selected()` = 체크한 줄."""
    # 창이 처음 그려진 뒤 한 번. 배경 계산은 이때 시작한다: 먼저 시작하면 계산 스레드와 GIL을 다퉈 창이 0.6초쯤 늦게 떴다
    first_painted = Signal()
    speed_picked = Signal(object)          # 고르기 칸에서 고른 `SpeedChoice`

    def __init__(self, cases: Sequence[str], now: Mapping[str, float], problem: Callable[[str, float], str],
                 law_issue: Callable[[Mapping[str, float]], str], still_valid: Callable[[], bool],
                 parent: QWidget | None = None, texts: Texts = COUPON_TEXTS) -> None:
        """now = 재료 표의 지금 값, problem(키, 값) = 저장을 막을 범위 문제, law_issue(바꿀 값) = 함께 쓸 수 없는 값이면 이유,
        still_valid() = 계산을 시작한 뒤 시편·데이터가 그대로인가, texts = 시편 종류의 글."""
        super().__init__(parent)
        self.setWindowTitle("초기값 추정")
        self.resize(900, 480)                  # 1280×720 창 안에 들어가는 크기
        self.applied = False
        self._now, self._problem, self._law_issue, self._still_valid = dict(now), problem, law_issue, still_valid
        self._rows: tuple[StartValue, ...] = ()
        self._notes: list[str] = []
        head = QLabel(HEAD_TEXT.format(texts.curve))
        head.setWordWrap(True)
        self.speed_combo = QComboBox()         # 듀폰 프레임만(`set_speeds`)
        self.speed_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.speed_combo.currentIndexChanged.connect(lambda i: self.speed_picked.emit(self.speed_combo.itemData(i)))
        self.speed_row = QWidget()
        self.speed_row.setVisible(False)
        speed = QHBoxLayout(self.speed_row)
        speed.setContentsMargins(0, 0, 0, 0)
        speed.addWidget(QLabel("속도"))
        speed.addWidget(self.speed_combo)
        speed.addStretch(1)
        self.busy = QProgressBar()
        self.busy.setRange(0, 0)
        self.busy.setTextVisible(False)
        self._seconds = texts.seconds
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        self.table = theme.Table(list(COLUMNS), WAITING, max_widths={C_CASES: 260})
        self.table.horizontalHeaderItem(C_CHECK).setToolTip("체크한 줄만 재료 표에 넣습니다.")
        self.table.horizontalHeaderItem(C_NEW).setToolTip("케이스가 여럿이면 케이스별 추정값의 기하 평균입니다.")
        self.table.horizontalHeaderItem(C_FIT).setToolTip(CAUTION_TEXT.format(texts.caution))
        self.table.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
        self.table.setWordWrap(texts.wrap)
        self._fit_height(3)                    # 시편 하나의 값은 셋이다. 나머지 자리는 메모가 쓴다
        self.measure = QLabel(texts.measure)   # 계산 결과와 상관없이 늘 보인다: 곡선만으로는 변위 오차를 알아낼 수 없다
        self.measure.setWordWrap(True)
        self.notes = QLabel("")
        self.notes.setWordWrap(True)
        self.notes.setTextFormat(Qt.PlainText)
        self.notes.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.notes_area = QScrollArea()
        self.notes_area.setWidgetResizable(True)
        self.notes_area.setFrameShape(QFrame.NoFrame)
        self.notes_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.notes_area.setWidget(self.notes)
        self.warn = QLabel("")                 # 체크한 줄에 따라 바뀌는 경고(탐색 범위 밖, 함께 쓸 수 없는 값)와 적용 거절
        self.warn.setWordWrap(True)
        self.warn.setTextFormat(Qt.PlainText)
        theme.set_tone(self.warn, "warning")
        self.warn.setVisible(False)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.apply_btn: QPushButton = self.buttons.button(QDialogButtonBox.Ok)
        self.apply_btn.setText("적용")
        self.apply_btn.setEnabled(False)
        theme.set_role("primary", self.apply_btn)
        self.buttons.button(QDialogButtonBox.Cancel).setText("닫기")
        self.buttons.accepted.connect(self.apply)
        self.buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        lay.addWidget(head)
        lay.addWidget(self.speed_row)
        lay.addWidget(self.busy)
        lay.addWidget(self.status)
        lay.addWidget(self.table)
        lay.addWidget(self.measure)
        lay.addWidget(self.notes_area, 1)
        lay.addWidget(self.warn)
        lay.addWidget(self.buttons)
        self.table.itemChanged.connect(lambda _it: self._sync())
        self._painted = False
        self.begin(cases)

    def set_speeds(self, choices: Sequence[SpeedChoice], first: SpeedChoice) -> None:
        """속도 고르기 칸을 보인다. 고를 수 없는 것은 까닭을 말풍선에 두고 꺼 둔다."""
        self.speed_combo.blockSignals(True)
        for i, c in enumerate(choices):
            self.speed_combo.addItem(c.text, c)
            self.speed_combo.setItemData(i, c.reason, Qt.ToolTipRole)
            self.speed_combo.model().item(i).setEnabled(c.enabled)
        self.speed_combo.setCurrentIndex(choices.index(first))
        self.speed_combo.blockSignals(False)
        self.speed_row.setVisible(True)

    def begin(self, cases: Sequence[str]) -> None:
        """이 케이스들의 계산이 시작됐다: 표를 비우고 계산 중 표시를 보인다."""
        self._rows = ()
        self.busy.setVisible(True)
        theme.set_tone(self.status, "")
        self.status.setText(f"케이스 {', '.join(cases)}의 데이터를 계산하고 있습니다. 케이스마다 보통 {self._seconds} 걸립니다.")
        self.status.setVisible(True)
        self.table.placeholder = WAITING
        self.table.setRowCount(0)
        self.table.setColumnHidden(C_CASES, len(cases) < 2)
        self.notes.setText("")
        self._sync()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802 (Qt 이름)
        super().paintEvent(event)
        if not self._painted:              # 첫 그림(자식 포함)이 끝난 뒤 한 번
            self._painted = True
            QTimer.singleShot(0, self, self.first_painted.emit)

    def _fit_height(self, rows: int) -> None:
        self.table.setFixedHeight(self.table.horizontalHeader().sizeHint().height() + max(rows, 3) * ROW_HEIGHT + 6)

    def show_result(self, result: TapeEstimate) -> None:
        self.busy.setVisible(False)
        self._rows = result.values
        self.status.setText("추정하지 못한 케이스 — " + " / ".join(result.failed) if result.failed else "")
        theme.set_tone(self.status, "danger")
        self.status.setVisible(bool(result.failed))
        self.table.placeholder = "추정값이 없습니다."
        self.table.blockSignals(True)
        try:
            self.table.setRowCount(len(self._rows))
            self._fit_height(len(self._rows))
            for r, v in enumerate(self._rows):
                now, why = self._now.get(v.key), v.reason or v.caution or v.remark
                cells = ("", column_head(v.key.partition(".")[2]), "비어 있음" if now is None else f"{now:g}",
                         f"{_digits(v.value):g}", " · ".join(f"{cid} {_digits(x):g}" for cid, x in v.by_case),
                         f"{FIT_TEXT[v.level]} — {why}" if why else FIT_TEXT[v.level])
                for c, text in enumerate(cells):
                    it = QTableWidgetItem(text)
                    it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                    it.setToolTip(text if c in (C_CASES, C_FIT) else "")
                    if c in (C_NOW, C_NEW):
                        it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    if c == C_CHECK:
                        it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                        it.setCheckState(Qt.Checked if v.suggested else Qt.Unchecked)
                    if c == C_FIT and v.level != "yes":
                        it.setForeground(QBrush(QColor(theme.WARNING)))
                    self.table.setItem(r, c, it)
        finally:
            self.table.blockSignals(False)
        if self.table.wordWrap():
            QTimer.singleShot(0, self, self._wrap_rows)       # 표가 열 너비를 맞춘 뒤에
        self.notes.setText("\n".join(f"· {n}" for n in result.notes))
        self._sync()

    def _wrap_rows(self) -> None:
        """줄마다 글이 다 보이는 높이로 맞춘다(Qt가 재는 높이는 칸의 안쪽 여백을 빼지 않아 마지막 줄이 잘린다)."""
        t, total = self.table, 0
        for r in range(t.rowCount()):
            text = max(t.fontMetrics().boundingRect(0, 0, t.columnWidth(c) - CELL_PADDING, 10_000, Qt.TextWordWrap,
                                                    t.item(r, c).text()).height() for c in (C_CASES, C_FIT) if not t.isColumnHidden(c))
            t.setRowHeight(r, max(text + 12, ROW_HEIGHT))
            total += t.rowHeight(r)
        t.setFixedHeight(t.horizontalHeader().height() + max(total, 3 * ROW_HEIGHT) + 6)

    def show_failure(self, text: str) -> None:
        self.busy.setVisible(False)
        self.table.placeholder = "추정값이 없습니다."
        self.table.viewport().update()
        theme.set_tone(self.status, "danger")
        self.status.setText(f"추정하지 못했습니다: {text}")

    def selected(self) -> dict[str, float]:
        """체크한 줄의 {재료 값 키: 추정값}."""
        return {v.key: _digits(v.value) for r, v in enumerate(self._rows)
                if self.table.item(r, C_CHECK).checkState() == Qt.Checked}

    def set_checked(self, key: str, on: bool) -> None:
        """시험·자동화용: 줄의 체크."""
        r = next(i for i, v in enumerate(self._rows) if v.key == key)
        self.table.item(r, C_CHECK).setCheckState(Qt.Checked if on else Qt.Unchecked)

    def _sync(self) -> None:
        picked = self.selected()
        lines = [why + RANGE_HINT for key, v in picked.items() if (why := self._problem(key, v))]
        why = self._law_issue(picked) if picked else ""
        if why:
            lines.append(f"체크한 값과 표의 나머지 값을 함께 쓸 수 없습니다: {why}")
        self.warn.setText("\n".join(f"⚠ {t}" for t in lines))
        self.warn.setVisible(bool(lines))
        self.apply_btn.setEnabled(bool(picked))

    def apply(self) -> None:
        if not self._still_valid():
            self.warn.setText(f"⚠ {CHANGED}")
            self.warn.setVisible(True)
            self.apply_btn.setEnabled(False)
            return
        self.applied = True
        self.accept()


class TapeEstimator(QObject):
    """재료 표의 [초기값 추정] 단추를 테이프 시편 편집기의 화면 값과 `TapeFit`(듀폰 프레임은 `DupontFit`)에 잇는다."""

    def __init__(self, fit: TapeFit, dupont: DupontFit, shear: DupontFit, editor: CouponEditor, table: MaterialTable) -> None:
        super().__init__(table)
        self._tape, self._dupont, self._shear, self._editor, self._table = fit, dupont, shear, editor, table
        self._dialog: TapeEstimateDialog | None = None
        self._token = 0                        # 연 창의 번호: 닫은 창의 늦은 결과를 가려낸다
        self.run_dialog: Callable[[TapeEstimateDialog], Any] = lambda dlg: dlg.exec()      # 시험에서 바꿔 끼운다
        editor.checked.connect(table.refresh_estimate)      # 치수·시편을 바꾸면 단추 상태도 다시 본다

    @staticmethod
    def attach(table: MaterialTable) -> "TapeEstimator | None":
        """같은 창의 테이프 시편 편집기를 찾아 잇는다. 편집기나 서비스가 없으면 None(단추를 보이지 않는다)."""
        editor, at = None, table.parentWidget()
        while editor is None and at is not None:
            editor, at = at.findChild(CouponEditor), at.parentWidget()
        if editor is None:
            return None
        fit, dupont, shear = tape_fit_for(editor.app), dupont_fit_for(editor.app), dupont_fit_for(editor.app, TAPE_SHEAR.test_id)
        return None if fit is None or dupont is None or shear is None else TapeEstimator(fit, dupont, shear, editor, table)

    @property
    def _fit(self) -> TapeFit | DupontFit:
        """지금 보는 시편 종류의 서비스."""
        package = self._editor.package() if self._editor.is_frame else None
        if package is None:
            return self._dupont if self._editor.is_frame else self._tape
        return self._shear if frame_side(self._editor.app.project_service.load(), package) is SHEAR else self._dupont

    def _cases(self) -> tuple[FitCase, ...] | tuple[FrameCase, ...]:
        package = self._editor.package()
        if package is None or self._editor.errors:
            raise MatfitError(ErrorCode.INVALID_INPUT, "시편의 치수와 재료 이름을 먼저 고치세요")
        return self._fit.coupon_cases(package, self._table.values()[0])

    def reason(self) -> str:
        """지금 추정할 수 없는 이유("" = 할 수 있음)."""
        try:
            self._cases()
        except Exception as e:  # noqa: BLE001 - 어떤 오류든 단추를 끄고 이유를 보인다
            return _plain(e)
        return ""

    def open(self) -> TapeEstimateDialog | None:
        """창을 열고 배경에서 계산한다. [적용]했으면 체크한 값을 재료 표에 넣는다."""
        try:
            cases = self._cases()
        except Exception:  # noqa: BLE001 - 그사이 바뀌었다: 단추를 끄고 이유를 보인다
            self._table.refresh_estimate()
            return None
        values, coupon, frame = self._table.values()[0], self._editor.coupon(), self._editor.is_frame
        fit = self._fit
        choices, chosen = fit.speed_choices(cases) if frame else ((), None)

        def issue(new: Mapping[str, float]) -> str:
            if not frame:
                return _law_issue({**values, **new}, coupon)
            unused = fit.side.test.rate_params if chosen.group is not None else ()    # 한 속도 카드는 재료 표의 속도 값을 쓰지 않는다
            known = {k: v for k, v in {**values, **new}.items() if k.partition(".")[2] not in unused}
            return fit.law_issue(self._used(cases, chosen), known, coupon)
        dlg = TapeEstimateDialog([c.case_id for c in self._used(cases, chosen)], values, self._table.start_value_problem, issue,
                                 lambda: self._same(cases), self._table, FRAME_TEXTS if frame else COUPON_TEXTS)
        self._dialog = dlg

        def compute() -> None:
            self._token += 1
            token, choice = self._token, chosen

            def work() -> object:
                def left() -> bool:
                    return self._left(token)
                try:
                    return token, fit.estimate_for(choice, cases, left) if frame else fit.estimate(cases, left), ""
                except Exception as e:  # noqa: BLE001 - 이유를 창에 보인다
                    return token, None, _plain(e)
            start_task(work, self._table, self._finished, self._crashed)

        def pick(choice: SpeedChoice) -> None:
            nonlocal chosen
            chosen = choice
            dlg.begin([c.case_id for c in self._used(cases, choice)])
            dlg.measure.setText(self._frame_measure(fit, choice, coupon.tape_material))
            compute()
        if frame:
            dlg.set_speeds(choices, chosen)
            dlg.measure.setText(self._frame_measure(fit, chosen, coupon.tape_material))
            dlg.speed_picked.connect(pick)
        dlg.first_painted.connect(compute)
        try:
            self.run_dialog(dlg)
        finally:
            self._dialog = None                # 배경 계산은 남은 케이스를 건너뛴다(`_left`)
            dlg.deleteLater()
        if dlg.applied:
            n = self._table.apply_estimate(dlg.selected())
            self._editor.tell(f"추정한 시작값 {n}개를 재료 표에 넣었습니다. [시편 저장]을 누르면 저장됩니다.", "warning")
        return dlg

    @staticmethod
    def _used(cases: Sequence[Any], choice: SpeedChoice | None) -> list[Any]:
        """고른 것이 쓰는 케이스."""
        return [c for c in cases if choice is None or choice.group is None or c.case_id in choice.group.case_ids]

    def _frame_measure(self, fit: DupontFit, choice: SpeedChoice, tape: str) -> str:
        """듀폰 프레임 창에 늘 보이는 줄. 재료 표의 정적 값에 고정하는데 그 값이 아직 기본값이면 알린다."""
        names = [fit.side.label(n) for n in ("strength", "energy") if self._table.is_default(tape, fit.side.params[n])]
        if not names or choice.group is not None or not fit.has_static():
            return FRAME_TEXTS.measure
        return f"⚠ {DEFAULTS_TEXT.format('·'.join(names), 'ENF' if fit.side is SHEAR else 'DCB')}\n{FRAME_TEXTS.measure}"

    def _left(self, token: int) -> bool:
        """그 번호의 창을 닫았는가. 배경 스레드도 이것을 보고 멈춘다: 값은 화면 스레드만 바꾸고 여기서는 읽기만 한다."""
        return self._dialog is None or token != self._token

    def _same(self, cases: tuple[Any, ...]) -> bool:
        try:
            return self._cases() == cases
        except Exception:  # noqa: BLE001 - 시편이나 데이터가 없어졌다
            return False

    def _finished(self, payload: Any) -> None:
        token, result, error = payload
        if self._left(token):                                 # 닫은 창의 결과
            return
        if result is None:
            self._dialog.show_failure(error)
        else:
            self._dialog.show_result(result)

    def _crashed(self, exc: object) -> None:
        if self._dialog is not None:
            self._dialog.show_failure(str(exc))


def _law_issue(values: Mapping[str, float], coupon: TapeCoupon) -> str:
    """이 시편의 테이프 두께에서 법칙이 성립하지 않으면 이유. 아직 비어 있는 값이 있으면 ""(4번 검사가 알린다)."""
    try:
        return mode_law(values, coupon).issue(float(coupon.tape_thickness_mm))
    except MatfitError:
        return ""


__all__ = ["CHANGED", "COLUMNS", "TapeEstimateDialog", "TapeEstimator"]
