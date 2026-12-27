"""시편 설계 탭의 테이프 시편 편집기(계약 stage27b-coupon-tab §5): 시편 종류·시편 고르기·새로 만들기·복사·삭제, 치수와 재료 이름.

- 시편 종류 단추는 보이는 시편을 거를 뿐 저장된 시편의 종류를 바꾸지 않는다. 그 종류의 시편이 없으면 칸을 끈다.
- 치수 칸은 두 벌이다: DCB·ENF(`coupon_fields`)와 듀폰 프레임(`frame_fields`, 계약 stage28-tape-impact §10). 테이프 두께와
  테이프 재료 이름 칸은 함께 쓴다. 듀폰 지그 판과 구멍, ENF 돌출은 시험 조건이라 여기 없고 고치는 곳만 알린다(`JIG_NOTES`).
- [새로 만들기]·[복사]·[삭제]는 바로 저장한다. 칸의 값과 재료 값은 페이지의 [시편 저장]이 저장한다.
- 다른 화면이 여는 새 시편(`open_draft`)은 칸만 채운 미저장 상태다: [시편 저장]을 눌러야 파일이 생기고, 버리면 남는 것이 없다.
- 저장 안 한 편집이 있는지·버리기·저장하기는 재료 표를 가진 페이지가 정한다(`leave`·`unsaved`).
- 재료 이름을 바꾸면 `materials_changed`로 (옛 이름, 새 이름)을 알린다. 이름이 비었거나 둘이 같으면 고치는 중으로 보고 알리지
  않는다.
- 파일에 치수·재료 정보가 없는 시편(손상된 파일)은 어느 종류에서나 목록 끝에 보이고 지울 수만 있다.
- 붙은 길이처럼 저장을 막지 않는 경고(DCB·ENF)는 `coupon_issues`에서, 오류는 저장과 같은 검사(`validate_package`)에서 읽는다.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import astuple, replace
from typing import Any

from PySide6.QtCore import QEvent, QObject, QTimer, Signal
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QToolButton, QVBoxLayout, QWidget)

from ap_pkg_matfit.application.project_service import check_package_slot
from ap_pkg_matfit.domain.errors import Issue, MatfitError
from ap_pkg_matfit.domain.geometry import PackageSpec, frame_package, is_tape, tape_package, validate_package
from ap_pkg_matfit.domain.tape_coupon import TapeCoupon, coupon_issues, default_coupon, new_coupon
from ap_pkg_matfit.domain.tape_frame import TapeFrame, new_frame
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.coupon_diagram import CouponDiagram
from ap_pkg_matfit.ui.pages.model_editors import PKG_ID_TIP, _dspin, check_package_id, free_id, issue_summary
from ap_pkg_matfit.ui.pages.test_panel import FIELD_WIDTH, ask, say
from ap_pkg_matfit.ui.pkg_preview import STATE_TEXT
from ap_pkg_matfit.ui.view_models import describe_error

FRAME = "dupont"                  # 듀폰 프레임의 종류 이름(`TapeFrame`에는 종류 칸이 없다)
KINDS: tuple[tuple[str, str, str], ...] = (          # (종류, 단추 글, 단추 옆 설명)
    ("dcb", "DCB", "두 판을 벌리는 시험의 시편"), ("enf", "ENF", "굽혀서 미끄러뜨리는 시험의 시편"),
    (FRAME, "듀폰 프레임", "충격으로 테이프를 떼는 시험의 시편"))
KIND_TEXT = {k: text for k, text, _note in KINDS}
# 종류 → (그 시편의 시험 탭, 시편이 아니라 시험 조건이라 여기 없는 것을 어디서 고치는가). `{tab}` = 프로젝트에 켠 탭(`_jig_place`)
JIG_NOTES = {
    "enf": (("tape",), "ENF 돌출(받침 밖으로 나온 길이)은 {tab}의 지그·치수에서 스팬과 시편 민 거리로 고칩니다."),
    FRAME: (("tape_shear", "tape_impact"), "듀폰 지그 판과 구멍은 {tab}의 지그·치수에서 고칩니다.")}
DELETE = "삭제"                   # `leave`에 넘기는 말: 다른 것으로 바꾸는 것이 아니라 지운다
CHECK_MS = 150                    # 입력을 멈춘 뒤 검사 글을 바꾸기까지(고치는 도중의 0에 오류가 번쩍이지 않게)
DIAGRAM_HEIGHT = 440              # 1280×720 첫 화면에 그림이 다 보이는 높이
MAX_MM = 10000.0                  # 칸에 넣을 수 있는 가장 큰 값(저장된 값이 더 크면 그 값까지)
SHIFT = "panel_shift_b_mm"        # 음수도 받는 칸(아래로 벗어남)
SHIFT_TIP = "고속 전단에서 창판을 지그 위로 내미는 거리입니다. 노멀 시험은 0입니다."


class Frame(TapeFrame):
    """화면이 다루는 프레임 시편. 재료 표의 기본값과 재료카드 검사는 시편의 금속을 DCB·ENF와 같은 이름(`arm_material`)으로
    읽는다. 저장할 때는 `TapeFrame`으로 바꾼다."""
    __slots__ = ()

    @property
    def arm_material(self) -> str:
        return self.panel_material


def _coupon_of(package: PackageSpec) -> TapeCoupon | Frame | None:
    """저장된 시편의 치수와 재료 이름(파일에 정보가 없으면 None)."""
    return package.tape if package.frame is None else Frame(*astuple(package.frame))


def _package(coupon_id: str, coupon: TapeCoupon | Frame) -> PackageSpec:
    return frame_package(coupon_id, TapeFrame(*astuple(coupon))) if isinstance(coupon, Frame) else tape_package(
        coupon_id, coupon)


def _kind_of(coupon: TapeCoupon | Frame) -> str:
    return FRAME if isinstance(coupon, Frame) else coupon.kind


def _first(kind: str) -> TapeCoupon | Frame:
    """그 종류의 처음 치수."""
    return Frame(*astuple(new_frame())) if kind == FRAME else default_coupon(kind)


class CouponEditor(QWidget):
    """테이프 시편 칸(왼쪽). `reload(manifest)`로 채우고 `package()`로 화면 값을 읽는다."""

    edited = Signal()                 # 사용자가 칸을 고쳤다(미저장)
    checked = Signal()                # 검사 결과(`errors`)를 다시 봤다
    materials_changed = Signal(object)      # 재료 이름을 다 고쳤다: ((옛 이름, 새 이름), …). 재료 표를 다시 채운다
    opened = Signal()                 # 저장본이 바뀌었거나 다른 시편을 열었다(페이지가 다시 읽는다)
    focused = Signal(str)             # 누른 칸(`TapeCoupon`·`TapeFrame` 필드 이름)

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self.kind = "dcb"
        self.errors: tuple[Issue, ...] = ()
        self.warnings: tuple[Issue, ...] = ()
        self.draft = ""                                       # 아직 저장하지 않은 새 시편의 ID(`open_draft`). 끝까지 저장해야 비운다
        self.written: PackageSpec | None = None               # 재료 값 저장이 실패해 프로젝트에 먼저 들어간 그 새 시편
        self._coupons: dict[str, TapeCoupon | Frame | None] = {}      # 저장된 시편(ID → 치수, None = 파일에 정보가 없다)
        self._filled: TapeCoupon | Frame | None = None        # 칸을 채운 저장값과 그때 칸에 보인 숫자
        self._shown: dict[str, float] = {}
        self._users: dict[str, tuple[str, ...]] = {}          # 재료 이름 → 그 재료를 쓰는 PKG
        self._open: dict[str, str] = {}                       # 종류 → 마지막으로 연 시편
        self._last = ""                                       # 마지막으로 연 시편(새 시편이 재료·두께를 이어받는다)
        self._names: tuple[str, str] = ("", "")               # 재료 표에 알린 재료 이름
        self._info = ("", "neutral")                          # 마지막 단추 결과 글
        self._loading = False
        # 페이지가 붙이는 것
        self.leave: Callable[[str], bool] = lambda _to: True  # 지금 편집을 떠나도 되는가(미저장이면 묻는다)
        self.unsaved: Callable[[], bool] = lambda: False
        self.created: Callable[[str], str] = lambda _id: ""   # 새 시편을 저장했다. 반환 = 결과 글에 덧붙일 말
        self.confirm_delete: Callable[[str], bool] = lambda text: ask(self, "시편 삭제", text)

        # ---------------------------------------------------------- 시편 종류
        self.kind_buttons: dict[str, QToolButton] = {}
        group = QButtonGroup(self)
        krow = QHBoxLayout()
        krow.setSpacing(6)
        for key, text in KIND_TEXT.items():
            b = QToolButton()
            b.setText(text)
            b.setCheckable(True)
            b.setProperty("role", "seg")
            b.clicked.connect(lambda _c=False, k=key: self.select_kind(k))
            group.addButton(b)
            krow.addWidget(b)
            self.kind_buttons[key] = b
        self.kind_note = QLabel("")
        theme.muted(self.kind_note)
        krow.addSpacing(6)
        krow.addWidget(self.kind_note, 1)

        # ---------------------------------------------------------- 시편 줄(시험 레시피 줄과 같은 틀)
        self.coupon_combo = QComboBox()
        self.coupon_combo.setMinimumWidth(150)
        self.new_id_edit = QLineEdit()
        self.new_id_edit.setPlaceholderText("새 ID")
        self.new_id_edit.setMinimumWidth(80)
        self.new_id_edit.setMaximumWidth(140)
        self.new_id_edit.setToolTip(PKG_ID_TIP)
        self.new_btn, self.copy_btn, self.delete_btn = (QPushButton(t) for t in ("새로 만들기", "복사", "삭제"))
        self.new_btn.setToolTip("이 종류의 시편을 만들어 저장합니다. 새 ID를 비우면 자동으로 정합니다.")
        self.copy_btn.setToolTip("지금 시편(저장본)을 새 ID로 복사합니다.")
        self.delete_btn.setToolTip("지금 시편을 지웁니다. 케이스가 쓰는 시편은 지울 수 없습니다.")
        srow = QHBoxLayout()
        srow.setSpacing(6)
        srow.addWidget(self.coupon_combo, 1)
        for w in (self.new_id_edit, self.new_btn, self.copy_btn, self.delete_btn):
            srow.addWidget(w)

        # ---------------------------------------------------------- 치수·재료 이름
        self.length_spin, self.width_spin, self.crack_spin, self.arm_thickness_spin, self.tape_thickness_spin = (
            _dspin(0.0, MAX_MM, decimals) for decimals in (3, 3, 3, 3, 4))      # 테이프는 0.0125 mm처럼 얇다
        (self.tape_a_spin, self.tape_b_spin, self.tape_width_spin, self.panel_a_spin, self.panel_b_spin,
         self.panel_thickness_spin) = (_dspin(0.0, MAX_MM, 3) for _ in range(6))
        self.panel_shift_spin = _dspin(-MAX_MM, MAX_MM, 3)
        self.panel_shift_spin.setToolTip(SHIFT_TIP)
        self.arm_material_edit, self.tape_material_edit, self.panel_material_edit = (QLineEdit() for _ in range(3))
        self.coupon_fields: dict[str, QWidget] = {            # TapeCoupon 필드 이름 → 칸
            "length_mm": self.length_spin, "width_mm": self.width_spin, "crack_length_mm": self.crack_spin,
            "arm_thickness_mm": self.arm_thickness_spin, "arm_material": self.arm_material_edit,
            "tape_thickness_mm": self.tape_thickness_spin, "tape_material": self.tape_material_edit}
        self.frame_fields: dict[str, QWidget] = {             # TapeFrame 필드 이름 → 칸
            "tape_a_mm": self.tape_a_spin, "tape_b_mm": self.tape_b_spin, "tape_width_mm": self.tape_width_spin,
            "tape_thickness_mm": self.tape_thickness_spin, "tape_material": self.tape_material_edit,
            "panel_a_mm": self.panel_a_spin, "panel_b_mm": self.panel_b_spin,
            "panel_thickness_mm": self.panel_thickness_spin, "panel_material": self.panel_material_edit,
            SHIFT: self.panel_shift_spin}
        self.shared_labels = {key: QLabel("") for key in ("arm_material", "tape_material", "panel_material")}
        for lab in self.shared_labels.values():
            lab.setWordWrap(True)
            theme.muted(lab)
        self.setStyleSheet(f"QDoubleSpinBox:disabled{{color:{theme.TEXT_FAINT};}}")      # 시편이 없을 때 숫자 칸도 흐리게
        for key, w in {**self.coupon_fields, **self.frame_fields}.items():
            w.installEventFilter(self)
            if isinstance(w, QLineEdit):
                w.textChanged.connect(lambda _t: self._changed())
                w.editingFinished.connect(self.sync_materials)
            else:
                w.setKeyboardTracking(True)                   # 입력하는 동안 그림과 검사가 따라온다
                w.setSingleStep(0.1 if "thickness" in key or key == "tape_width_mm" else 1.0)
                w.setFixedWidth(FIELD_WIDTH)
                w.valueChanged.connect(lambda _v: self._changed())

        self._grid = grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        self._forms: dict[bool, list[QWidget]] = {False: [], True: []}      # 듀폰 프레임인가 → 그때만 보이는 이름표와 칸
        self._arm_label, tape_label = QLabel("판(위·아래 같음)"), QLabel("테이프")
        rows = (                                              # (줄 이름, 칸, 듀폰 프레임의 줄인가: None = 함께 쓴다)
            (QLabel("시편 종류"), krow, None), (QLabel("시편"), srow, None),
            (QLabel("치수"), (("길이 [mm]", "length_mm"), ("폭 [mm]", "width_mm"),
                            ("초기 균열 [mm]", "crack_length_mm")), False),
            (self._arm_label, (("두께 [mm]", "arm_thickness_mm"), ("재료 이름", "arm_material")), False),
            (QLabel("테이프 테두리"), (("바깥 가로 [mm]", "tape_a_mm"), ("세로 [mm]", "tape_b_mm"),
                                 ("폭 [mm]", "tape_width_mm")), True),
            (tape_label, (("두께 [mm]", "tape_thickness_mm"), ("재료 이름", "tape_material")), None),
            (QLabel("창판"), (("가로 [mm]", "panel_a_mm"), ("세로 [mm]", "panel_b_mm"),
                            ("두께 [mm]", "panel_thickness_mm")), True),
            (None, (("재료 이름", "panel_material"),), True),
            (None, (("창판 벗어남(위로) [mm]", SHIFT),), True))
        self._forms[False].append(tape_label)                 # 듀폰 프레임에서는 "테이프 테두리"의 둘째 줄이다
        every = {**self.coupon_fields, **self.frame_fields}
        for r, (title, items, form) in enumerate(rows):
            row = 2 * r                                       # 재료 줄 아래에는 "PKG …도 이 재료를 씁니다" 줄을 둔다
            made = [] if title is None else [title]
            if title is not None:
                grid.addWidget(title, row, 0)
            if isinstance(items, QHBoxLayout):
                grid.addLayout(items, row, 1, 1, 6)
                continue
            for k, (label, key) in enumerate(items):
                wide = key.endswith("material")
                name = QLabel(label)
                made += [name, every[key]]
                if key == SHIFT:                              # 이름이 길다: 창판 세로 칸 아래에 칸을 맞춘다
                    grid.addWidget(name, row, 1, 1, 3)
                    grid.addWidget(every[key], row, 4)
                    continue
                grid.addWidget(name, row, 1 + 2 * k)
                grid.addWidget(every[key], row, 2 + 2 * k, 1, 3 if wide else 1)
                if wide:
                    grid.addWidget(self.shared_labels[key], row + 1, 2 + 2 * k, 1, 3)
            if form is not None:
                self._forms[form] += made
        self.jig_note = QLabel("")
        self.jig_note.setWordWrap(True)
        theme.muted(self.jig_note)
        grid.addWidget(self.jig_note, 2 * len(rows), 1, 1, 6)
        grid.setColumnStretch(6, 1)
        self.note = QLabel("")                                # 단추 결과·입력 오류(빨강)·경고(노랑)
        self.note.setWordWrap(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addLayout(grid)
        lay.addWidget(self.note)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(CHECK_MS)
        self._timer.timeout.connect(self.check_now)
        self.coupon_combo.activated.connect(lambda _i: self.select_coupon(self.coupon_combo.currentData()))
        self.new_btn.clicked.connect(lambda: self.new_coupon())
        self.copy_btn.clicked.connect(lambda: self.copy_coupon())
        self.delete_btn.clicked.connect(lambda: self.delete_coupon())
        self._show()

    # ================================================================ 읽기
    @property
    def app(self) -> AppLike:
        """이 화면이 쓰는 앱(같은 창의 [초기값 추정]이 같은 서비스를 쓴다)."""
        return self._app

    @property
    def is_frame(self) -> bool:
        """듀폰 프레임을 보고 있는가."""
        return self.kind == FRAME

    @property
    def fields(self) -> dict[str, QWidget]:
        """지금 종류의 칸(시편 필드 이름 → 칸)."""
        return self.frame_fields if self.is_frame else self.coupon_fields

    @property
    def coupon_id(self) -> str:
        """연 시편(이 종류의 시편이 없으면 "")."""
        return self._open.get(self.kind, "")

    def saved(self) -> TapeCoupon | Frame | None:
        return self._coupons.get(self.coupon_id)

    def coupon(self) -> TapeCoupon | Frame | None:
        """화면 값의 시편(연 시편이 없거나 정보가 없으면 None). 고치지 않은 숫자 칸은 채울 때의 저장값 그대로(칸의 자릿수나
        최댓값으로 줄이지 않는다)."""
        if self.saved() is None or self._filled is None:
            return None
        new: dict[str, Any] = {}
        for key, w in self.fields.items():
            if isinstance(w, QLineEdit):
                new[key] = w.text().strip()
            elif w.value() != self._shown.get(key):
                new[key] = w.value()
        return replace(self._filled, **new)

    def package(self) -> PackageSpec | None:
        c = self.coupon()
        return None if c is None else _package(self.coupon_id, c)

    def material_rows(self) -> list[tuple[str, str]]:
        """재료 표의 행 (재료 이름, 모델): 판·창판 = 탄성, 테이프 = 점착 요소. 빈 이름과 겹친 이름은 뺀다."""
        pkg = self.package()
        return [(m, mode) for m, mode in ({la.material: la.material_model for la in reversed(pkg.layers)}
                                          if pkg is not None else {}).items() if m]

    def sync_materials(self) -> None:
        """재료 이름이 바뀌었으면 재료 표에 알린다(글자마다가 아니라 칸을 떠날 때와 저장할 때). 저장할 수 없는 이름(빈 이름,
        같은 이름)이면 아직 고치는 중이다: 표를 그대로 둔다."""
        metal = self.panel_material_edit if self.is_frame else self.arm_material_edit
        names = (metal.text().strip(), self.tape_material_edit.text().strip())
        if self.saved() is not None and names != self._names and all(names) and names[0] != names[1]:
            was, self._names = self._names, names
            self.materials_changed.emit(tuple((a, b) for a, b in zip(was, names) if a != b))

    # ================================================================ 채우기
    def reload(self, m: Any, *, keep: bool = False) -> bool:
        """프로젝트를 다시 읽는다. keep = 저장 안 한 화면 값을 그대로 둔다(그 시편이 아직 있을 때). 그대로 뒀으면 True."""
        new, frame = self.draft, self._coupons.get(self.draft)
        self._coupons = {p.package_id: _coupon_of(p) for p in m.packages if is_tape(p)}
        # 그새 다른 곳에서 쓴 ID는 비킨다
        self.draft = free_id(new, {p.package_id for p in m.packages if p != self.written}) if new and keep else ""
        if self.draft != new:
            self.written = None
        if self.draft:
            self._coupons[self.draft] = frame
            self._open[self.kind] = self.draft
        users: dict[str, list[str]] = {}
        for p in m.packages:
            if not is_tape(p):
                links = p.imported.links if p.imported is not None else ()
                for mat in {*(la.material for la in p.layers), *(lk.material for lk in links if lk.mode == "link")}:
                    users.setdefault(mat, []).append(p.package_id)
        self._users = {k: tuple(v) for k, v in users.items()}
        keep = keep and self.saved() is not None and self.coupon_id in self.ids(self.kind)
        for kind in KIND_TEXT:
            ids = self.ids(kind)
            if self._open.get(kind) not in ids:
                self._open.pop(kind, None)
                if ids:
                    self._open[kind] = ids[0]
        self._show(form=not keep)
        return keep

    def ids(self, kind: str) -> list[str]:
        """그 종류의 시편. 정보가 없는 시편은 종류를 알 수 없어 어느 종류에서나 끝에 넣는다(보고 지울 수 있게)."""
        return ([i for i, c in self._coupons.items() if c is not None and _kind_of(c) == kind]
                + [i for i, c in self._coupons.items() if c is None])

    def show_first(self) -> None:
        """처음 열 때: 저장된 첫 시편의 종류를 고른다(시편이 없으면 지금 종류 그대로)."""
        first = next((c for c in self._coupons.values() if c is not None), None)
        if first is not None:
            self.kind = _kind_of(first)
            self._show()

    def showEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt 이름)
        self._show_jig_note()                                 # [+ 시험]은 다른 탭에서 켠다
        super().showEvent(event)

    def _show_jig_note(self) -> None:
        tabs, text = JIG_NOTES.get(self.kind, ((), ""))
        self.jig_note.setText(text.format(tab=self._jig_place(tabs)) if text else "")
        self.jig_note.setVisible(bool(text))

    def _jig_place(self, tabs: tuple[str, ...]) -> str:
        """이 가운데 프로젝트에 켠 시험 탭의 이름. 하나도 켜지 않았으면 켜는 곳도 말한다."""
        try:
            on = self._app.project_service.project_tests()
        except MatfitError:                                   # 읽을 수 없으면 가리지 않는다
            on = tabs
        names, shown = dict(TEST_KINDS.model_tabs(include_legacy=True)), [t for t in tabs if t in on]
        return ("" if shown else "[+ 시험]에서 켠 ") + "이나 ".join(f"{names[t]} 탭" for t in shown or tabs)

    def _show(self, form: bool = True) -> None:
        """지금 종류·시편으로 단추·콤보·칸을 채운다."""
        on = self.saved() is not None
        for key, b in self.kind_buttons.items():
            b.setChecked(key == self.kind)
        for frame, widgets in self._forms.items():
            for w in widgets:
                w.setVisible(frame == self.is_frame)
        self._show_jig_note()
        self._arm_label.ensurePolished()                      # 종류를 바꿔도 칸이 옆으로 움직이지 않게(가장 긴 줄 이름)
        self._grid.setColumnMinimumWidth(0, self._arm_label.sizeHint().width())
        self.kind_note.setText(next(note for k, _t, note in KINDS if k == self.kind))
        cb = self.coupon_combo
        cb.blockSignals(True)
        cb.clear()
        for i in self.ids(self.kind):
            cb.addItem(f"{i} (정보 없음)" if self._coupons[i] is None else f"{i} (저장 전)" if i == self.draft else i, i)
        cb.setCurrentIndex(cb.findData(self.coupon_id))
        cb.blockSignals(False)
        if on:
            self._last = self.coupon_id
        for w in (cb, self.delete_btn):
            w.setEnabled(bool(self.coupon_id))
        for w in (self.copy_btn, *self.fields.values()):
            w.setEnabled(on)
        if form:
            self._filled = self.saved()
            shown = self._filled or _first(self.kind)
            self._loading = True
            try:
                for key, w in self.fields.items():
                    v = getattr(shown, key)
                    if isinstance(w, QLineEdit):
                        w.setText(v)
                        continue
                    v = v if math.isfinite(v) else 0.0        # NaN은 칸에 보일 수 없다(고치기 전에는 저장값대로 오류)
                    w.setMaximum(max(MAX_MM, v))
                    w.setValue(v)
                    self._shown[key] = w.value()
            finally:
                self._loading = False
            self._names = (shown.arm_material, shown.tape_material)
            self._info = ("", "neutral")
        self.check_now()

    def _changed(self) -> None:
        if self._loading:
            return
        self._info = ("", "neutral")
        self.edited.emit()
        self._timer.start()

    # ================================================================ 검사
    def check_now(self) -> bool:
        """화면 값을 검사해 안내 글을 바꾼다. 저장할 수 있으면 True."""
        self._timer.stop()
        pkg = self.package()
        self.errors = tuple(validate_package(pkg)) if pkg is not None else ()
        self.warnings = tuple(i for i in coupon_issues(pkg.tape) if i.severity == "warning") if (
            pkg is not None and pkg.tape is not None) else ()
        for key, lab in self.shared_labels.items():
            users = self._shared_with(self.fields[key].text().strip()) if pkg is not None and key in self.fields else ""
            lab.setText(f"{users}도 이 재료를 씁니다." if users else "")
            lab.setVisible(bool(users))
        self._sync_note()
        self.checked.emit()
        return pkg is not None and not self.errors

    def _shared_with(self, material: str) -> str:
        """그 재료를 함께 쓰는 PKG와 다른 시편("PKG pkg_a, 시편 dcb, enf", 없으면 "")."""
        coupons = [i for i, c in self._coupons.items()
                   if c is not None and i != self.coupon_id and material in (c.tape_material, c.arm_material)]
        return ", ".join(f"{what} {', '.join(ids)}" for what, ids in (
            ("PKG", self._users.get(material, ())), ("시편", coupons)) if ids)

    def _sync_note(self) -> None:
        text, tone = self._info
        if self.errors:
            text, tone = issue_summary(self.errors), "danger"
        elif self.warnings:
            text = " ".join(x for x in (text, *(i.message for i in self.warnings)) if x)
            tone = "warning"
        elif self.coupon_id and self.saved() is None:
            text = " ".join(x for x in (text, f"시편 {self.coupon_id}에 치수와 재료 정보가 없습니다. [삭제]한 뒤 새로 "
                                              "만드세요.") if x)
            tone = "warning"
        elif not text and not self.coupon_id:
            text = f"{KIND_TEXT[self.kind]} 시편이 없습니다. [새로 만들기]를 누르세요."
        say(self.note, text, tone)
        self.note.setVisible(bool(text))

    def tell(self, text: str, tone: str = "neutral") -> None:
        """단추 결과 한 줄. 오류·경고가 있으면 그것이 먼저 보인다."""
        self._info = (text, tone)
        if tone == "danger":                                  # 단추가 거절된 이유는 늘 보인다
            say(self.note, text, tone)
            self.note.setVisible(True)
        else:
            self._sync_note()

    # ================================================================ 시편 고르기
    def select_kind(self, kind: str) -> bool:
        """[DCB][ENF][듀폰 프레임]: 그 종류의 시편만 보인다(저장된 시편의 종류는 바꾸지 않는다)."""
        ok = kind == self.kind or self.leave(KIND_TEXT[kind])
        if ok and kind != self.kind:
            self.kind = kind
            self._show()
            self.opened.emit()
        else:
            self._show(form=False)
        return ok

    def select_coupon(self, coupon_id: str | None) -> bool:
        if not coupon_id or coupon_id == self.coupon_id or not self.leave(f"시편 {coupon_id}"):
            self._show(form=False)
            return False
        self._open[self.kind] = coupon_id
        self._show()
        self.opened.emit()
        return True

    # ================================================================ 만들기·복사·삭제(바로 저장)
    def _new_id(self, m: Any, base: str) -> str | None:
        """[새 ID] 칸(비우면 base, 있으면 base_2 …). 쓸 수 없으면(다른 시편·PKG가 쓰는 ID 포함) 이유를 보이고 None."""
        drafts = {self.draft} - {""}
        new = self.new_id_edit.text().strip() or free_id(base, {p.package_id for p in m.packages} | drafts)
        why = check_package_id(new, {p.package_id for p in m.packages if is_tape(p)} | drafts, "시편")
        if not why:
            try:
                check_package_slot(m.package(new), _package(new, _first(self.kind)))
            except MatfitError as e:
                why = describe_error(e)
        if why:
            self.tell(why, "danger")
            return None
        return new

    def _create(self, coupon_id: str, coupon: TapeCoupon | Frame, done: str) -> str | None:
        try:
            self._app.project_service.update_package(_package(coupon_id, coupon))
        except Exception as e:  # noqa: BLE001 - 거절 이유를 그대로 보인다
            self.tell(describe_error(e), "danger")
            return None
        self.new_id_edit.clear()
        self._open[self.kind] = coupon_id
        note = self.created(coupon_id)
        self.opened.emit()
        self.tell(f"{done}{note}", "success")
        return coupon_id

    def _made(self, taken: set[str]) -> TapeCoupon | Frame:
        """지금 종류의 새 시편. taken = 재료카드가 연결된 재료 이름(새로 짓는 이름이 피한다). 듀폰 창판과 DCB·ENF 판은 서로 다른
        금속이라 이름을 물려받지 않는다: 한쪽의 E를 고치면 다른 쪽도 말없이 바뀐다."""
        seen = [c for c in (self._coupons.get(self._last), *self._coupons.values()) if c is not None]
        tape = seen[0].tape_material if seen else None
        taken = taken | {c.arm_material for c in seen if isinstance(c, Frame) != self.is_frame}
        if self.is_frame:
            return Frame(*astuple(new_frame(tape, None, taken)))
        like = next((c for c in seen if isinstance(c, TapeCoupon)), None)
        if like is not None or tape is None:
            return new_coupon(self.kind, like, taken)
        return replace(new_coupon(self.kind, None, taken | {tape}), tape_material=tape)

    def new_coupon(self) -> str | None:
        """[새로 만들기]: 그 종류의 처음 치수로 만들어 저장한다. 폭·두께·재료 이름은 마지막으로 연 시편을 이어받는다(듀폰 프레임과
        DCB·ENF 사이에서는 테이프 재료 이름만)."""
        try:
            m = self._app.project_service.load()
        except Exception as e:  # noqa: BLE001
            self.tell(describe_error(e), "danger")
            return None
        new = self._new_id(m, self.kind)
        if new is None or not self.leave("새 시편"):
            return None
        return self._create(new, self._made({lk.material for lk in m.material_cards}),
                            f"시편 {new}을(를) 만들었습니다. 치수와 재료 값을 확인하고 [시편 저장]을 누르세요.")

    def open_draft(self, base: str, sizes: Mapping[str, float]) -> bool:
        """다른 화면에서 새 듀폰 프레임을 만들러 왔다: [새로 만들기]와 같은 이름과 재료에 처음 치수만 `sizes`(칸 이름 → 값)로 채워 연다.
        저장은 하지 않는다. 고치던 것은 부르는 쪽이 먼저 정리한다(`leave`)."""
        try:
            m = self._app.project_service.load()
        except Exception as e:  # noqa: BLE001
            self.tell(describe_error(e), "danger")
            return False
        self.kind = FRAME
        new = self._new_id(m, base)
        if new is None:
            self._show()
            return False
        self._coupons[new] = replace(self._made({lk.material for lk in m.material_cards}), **sizes)
        self._open[FRAME] = self.draft = new
        self.new_id_edit.clear()
        self._show()
        self.edited.emit()
        self.opened.emit()
        self.tell(f"새 시편 {new}입니다. 치수와 재료 값을 확인하고 [시편 저장]을 누르면 만들어집니다.")
        return True

    def copy_coupon(self) -> str | None:
        """[복사]: 지금 시편의 저장본을 새 ID로 복사한다. 미저장 편집이 있으면 먼저 저장하라고 알린다."""
        src, coupon = self.coupon_id, self.saved()
        if coupon is None:
            return None
        if self.unsaved():
            self.tell(f"시편 {src} 편집을 먼저 [시편 저장]하세요(복사는 저장본 기준).", "danger")
            return None
        try:
            m = self._app.project_service.load()
        except Exception as e:  # noqa: BLE001
            self.tell(describe_error(e), "danger")
            return None
        new = self._new_id(m, src)
        return None if new is None else self._create(new, coupon, f"시편 복사: {src} → {new}(저장됨).")

    def delete_coupon(self) -> bool:
        """[삭제]: 케이스나 시험 레시피가 쓰는 시편이면 묻기 전에 바로 거절한다(서비스와 같은 검사 `check_delete_package`). 저장 안
        한 편집은 먼저 묻고(재료 값은 시편을 지워도 남으므로 고친 값을 말없이 버리지 않는다) → 확인창 → 삭제."""
        gone = self.coupon_id
        if not gone:
            return False
        if gone != self.draft:                                # 저장 전인 새 시편은 프로젝트에 없으니 버리기만 한다
            try:
                self._app.project_service.check_delete_package(gone)      # 지울 수 없는 시편이면 '삭제할까요?'를 묻지 않는다
            except Exception as e:  # noqa: BLE001 - 거절 이유를 그대로 보인다
                self.tell(describe_error(e), "danger")
                return False
        if not self.leave(DELETE):
            return False
        if gone not in self._coupons:                         # 저장한 적 없는 새 시편을 버렸다
            self.tell(f"저장하지 않은 시편 {gone}을(를) 버렸습니다.")
            return True
        if not self.confirm_delete(f"시편 '{gone}'을(를) 삭제할까요? 재료 값은 남습니다."):
            return False
        try:
            self._app.project_service.delete_package(gone)
        except Exception as e:  # noqa: BLE001 - 거절 이유를 그대로 보인다
            self.tell(describe_error(e), "danger")
            return False
        self._open.pop(self.kind, None)
        self.opened.emit()
        self.tell(f"시편 {gone}을(를) 삭제했습니다.", "success")
        return True

    # ================================================================ 누른 칸 → 그림
    def eventFilter(self, obj: QObject, ev: QEvent) -> bool:  # noqa: N802 (Qt 이름)
        if ev.type() == QEvent.FocusIn:
            self.focused.emit(next((k for k, w in self.fields.items() if w is obj), ""))
        return super().eventFilter(obj, ev)


class CouponPreview(QWidget):
    """오른쪽 카드: 시편 이름·저장 상태와 치수 도식."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = QLabel("시편 미리보기")
        self.title.setObjectName("cardTitle")
        self.status = QLabel("")
        theme.muted(self.status)
        self.diagram = CouponDiagram()
        self.diagram.setFixedHeight(DIAGRAM_HEIGHT)
        card, cl = theme.card(spacing=6)
        head = QHBoxLayout()
        head.addWidget(self.title)
        head.addWidget(self.status, 1)
        cl.addLayout(head)
        cl.addWidget(self.diagram)
        self.setMinimumWidth(440)                             # PKG 미리보기와 같은 폭
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(card)
        lay.addStretch(1)

    def show_coupon(self, editor: CouponEditor, unsaved: bool) -> None:
        """편집 중인 시편을 그린다. 연 시편이 없으면 새로 만들 때의 처음 치수를 보인다."""
        c = editor.coupon()
        state = "error" if editor.errors else ("unsaved" if unsaved else "saved")
        self.status.setText(f"· {editor.coupon_id} · {STATE_TEXT[state]}" if c is not None else
                            f"· {editor.coupon_id} · 정보 없음" if editor.coupon_id else f"· {STATE_TEXT['new']}")
        theme.set_tone(self.status, {"error": "danger", "unsaved": "warning"}.get(state, "") if c is not None else "")
        c = c or _first(editor.kind)
        self.diagram.set_values({key: getattr(c, key) for key in editor.fields})


__all__ = ["CouponEditor", "CouponPreview", "DELETE", "FRAME", "KINDS"]
