"""시편 설계 탭의 압축 시편 편집기(계약 stage29-compression §9.1): 시편 고르기·새로 만들기·복사·삭제, 모양, 치수와 재료 이름.

테이프 시편 편집기(`CouponEditor`)와 같은 신호·메서드를 가져 페이지가 두 편집기를 같은 길로 다룬다.
- 모양(원기둥·직육면체·원뿔대)은 시편의 값이다: 바꾸면 미저장 편집이고, 그 모양의 치수 칸만 보인다. 화면이 열린 동안에는 다른
  모양의 칸 값도 기억한다(저장할 때는 그 모양이 쓰는 칸만 남는다, `compression_spec.cleaned`). 시편이 없을 때 고른 모양은
  [새로 만들기]가 만들 모양이다.
- [새로 만들기]·[복사]·[삭제]는 바로 저장한다. 칸의 값과 재료 값은 페이지의 [시편 저장]이 저장한다.
- 저장 안 한 편집이 있는지·버리기·저장하기는 재료 표를 가진 페이지가 정한다(`leave`·`unsaved`).
- 오류는 저장과 같은 검사(`validate_package`), 저장을 막지 않는 경고는 `specimen_warnings`에서 읽는다.
- 실물 모델(.k)은 이 편집기가 아니라 PKG 쪽 '상세 모델 가져오기'로 가져온다(계약 §8 A안). 그 안내 한 줄만 둔다.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from PySide6.QtCore import QEvent, QObject, QTimer, Signal
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from ap_pkg_matfit.application.first_specimens import free_id
from ap_pkg_matfit.application.project_service import check_package_slot
from ap_pkg_matfit.domain.compression_spec import (SHAPE_LABELS, SHAPE_SIZES, SHAPES, CompressionSpecimen,
                                                   default_specimen, specimen_warnings)
from ap_pkg_matfit.domain.errors import Issue, MatfitError
from ap_pkg_matfit.domain.geometry import PackageSpec, compression_package, is_compression, is_specimen, validate_package
from ap_pkg_matfit.domain.tape_coupon import ARM_DEFAULTS
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.compression_diagram import CompressionDiagram
from ap_pkg_matfit.ui.pages.coupon_editor import CHECK_MS, DELETE, DIAGRAM_HEIGHT, MAX_MM
from ap_pkg_matfit.ui.pages.model_editors import PKG_ID_TIP, _dspin, check_package_id, issue_summary
from ap_pkg_matfit.ui.pages.test_panel import FIELD_WIDTH, ask, say
from ap_pkg_matfit.ui.pkg_preview import STATE_TEXT
from ap_pkg_matfit.ui.view_models import describe_error

SIZES = ("height_mm", "diameter_mm", "top_diameter_mm", "length_mm", "width_mm")      # 치수 칸(필드 이름)
SHAPE_NOTES = {"cylinder": "높이가 지름의 1~2배인 시편이 흔합니다.", "box": "높이가 바닥 짧은 변의 1~2배인 시편이 흔합니다.",
               "frustum": "윗면이 아랫면보다 넓어도 됩니다."}
ID_BASE = {"cylinder": "cyl", "box": "box", "frustum": "frustum"}     # 새 시편 ID의 앞부분
# 재료 표에서 기준값이 없는 칸에 보이는 처음 값: 교과서 알루미늄(밀도·푸아송비·탄성계수는 테이프 시편 판과 같다)
METAL_DEFAULTS = {**ARM_DEFAULTS, "sigma_y": 250.0, "etan": 700.0}
KFILE_NOTE = "실물 모델(.k)은 PKG 쪽의 '상세 모델 가져오기'로 가져오면 압축 탭에서 고를 수 있습니다."   # 계약 §8(C4)


class CompressionEditor(QWidget):
    """압축 시편 칸(왼쪽). `reload(manifest)`로 채우고 `package()`로 화면 값을 읽는다."""

    edited = Signal()                 # 사용자가 칸을 고쳤다(미저장)
    checked = Signal()                # 검사 결과(`errors`)를 다시 봤다
    materials_changed = Signal(object)      # 재료 이름을 다 고쳤다: ((옛 이름, 새 이름),). 재료 표를 다시 채운다
    opened = Signal()                 # 저장본이 바뀌었거나 다른 시편을 열었다(페이지가 다시 읽는다)
    focused = Signal(str)             # 누른 칸(`CompressionSpecimen` 필드 이름)

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self.errors: tuple[Issue, ...] = ()
        self.warnings: tuple[Issue, ...] = ()
        self._specimens: dict[str, CompressionSpecimen | None] = {}   # 저장된 시편(ID → 치수, None = 파일에 정보가 없다)
        self._open = ""                                                # 연 시편
        self._filled: CompressionSpecimen | None = None               # 칸을 채운 저장값과 그때 칸에 보인 숫자
        self._shown: dict[str, float] = {}
        self._users: dict[str, tuple[str, ...]] = {}                  # 재료 이름 → 그 재료를 쓰는 PKG
        self._coupons: dict[str, tuple[str, ...]] = {}               # 재료 이름 → 그 재료를 쓰는 테이프 시편
        self._last = ""                                                # 마지막으로 연 시편(새 시편이 재료 이름을 이어받는다)
        self._name = ""                                                # 재료 표에 알린 재료 이름
        self._info = ("", "neutral")                                   # 마지막 단추 결과 글
        self._loading = False
        # 페이지가 붙이는 것
        self.leave: Callable[[str], bool] = lambda _to: True
        self.unsaved: Callable[[], bool] = lambda: False
        self.created: Callable[[str], str] = lambda _id: ""
        self.confirm_delete: Callable[[str], bool] = lambda text: ask(self, "시편 삭제", text)

        # ---------------------------------------------------------- 시편 줄(테이프 시편과 같은 틀)
        self.coupon_combo = QComboBox()
        self.coupon_combo.setMinimumWidth(150)
        self.new_id_edit = QLineEdit()
        self.new_id_edit.setPlaceholderText("새 ID")
        self.new_id_edit.setMinimumWidth(80)
        self.new_id_edit.setMaximumWidth(140)
        self.new_id_edit.setToolTip(PKG_ID_TIP)
        self.new_btn, self.copy_btn, self.delete_btn = (QPushButton(t) for t in ("새로 만들기", "복사", "삭제"))
        self.new_btn.setToolTip("고른 모양의 시편을 만들어 저장합니다. 새 ID를 비우면 자동으로 정합니다.")
        self.copy_btn.setToolTip("지금 시편(저장본)을 새 ID로 복사합니다.")
        self.delete_btn.setToolTip("지금 시편을 지웁니다. 케이스가 쓰는 시편은 지울 수 없습니다.")
        srow = QHBoxLayout()
        srow.setSpacing(6)
        srow.addWidget(self.coupon_combo, 1)
        for w in (self.new_id_edit, self.new_btn, self.copy_btn, self.delete_btn):
            srow.addWidget(w)

        # ---------------------------------------------------------- 모양
        self.shape_combo = QComboBox()
        for shape in SHAPES:
            self.shape_combo.addItem(SHAPE_LABELS[shape], shape)
        self.shape_note = QLabel("")
        theme.muted(self.shape_note)
        mrow = QHBoxLayout()
        mrow.setSpacing(6)
        mrow.addWidget(self.shape_combo)
        mrow.addSpacing(6)
        mrow.addWidget(self.shape_note, 1)

        # ---------------------------------------------------------- 치수·재료 이름
        self.height_spin, self.diameter_spin, self.top_diameter_spin, self.length_spin, self.width_spin = (
            _dspin(0.0, MAX_MM, 3) for _ in SIZES)
        self.material_edit = QLineEdit()
        self.size_fields: dict[str, Any] = dict(zip(SIZES, (self.height_spin, self.diameter_spin, self.top_diameter_spin,
                                                            self.length_spin, self.width_spin)))
        self.fields: dict[str, QWidget] = {"shape": self.shape_combo, **self.size_fields, "material": self.material_edit}
        self.setStyleSheet(f"QDoubleSpinBox:disabled{{color:{theme.TEXT_FAINT};}}")      # 시편이 없을 때 숫자 칸도 흐리게
        for key, w in self.fields.items():
            w.installEventFilter(self)
            if w is self.material_edit:
                w.textChanged.connect(lambda _t: self._changed())
                w.editingFinished.connect(self.sync_materials)
            elif w is self.shape_combo:
                w.currentIndexChanged.connect(lambda _i: self._shape_changed())
            else:
                w.setKeyboardTracking(True)                   # 입력하는 동안 그림과 검사가 따라온다
                w.setSingleStep(1.0)
                w.setFixedWidth(FIELD_WIDTH)
                w.valueChanged.connect(lambda _v: self._changed())
        self.size_labels = {key: QLabel("") for key in SIZES}
        self.shared_label = QLabel("")
        self.shared_label.setWordWrap(True)
        theme.muted(self.shared_label)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        grid.addWidget(QLabel("시편"), 0, 0)
        grid.addLayout(srow, 0, 1, 1, 6)
        grid.addWidget(QLabel("모양"), 1, 0)
        grid.addLayout(mrow, 1, 1, 1, 6)
        grid.addWidget(QLabel("치수"), 2, 0)
        # 높이는 늘 첫 칸, 지름·길이는 둘째, 윗면 지름·폭은 셋째 칸(모양을 바꿔도 칸이 옆으로 움직이지 않게 같은 자리)
        for key, col in (("height_mm", 1), ("diameter_mm", 3), ("length_mm", 3), ("top_diameter_mm", 5), ("width_mm", 5)):
            grid.addWidget(self.size_labels[key], 2, col)
            grid.addWidget(self.size_fields[key], 2, col + 1)
        grid.addWidget(QLabel("재료"), 3, 0)
        grid.addWidget(QLabel("재료 이름"), 3, 1)
        grid.addWidget(self.material_edit, 3, 2, 1, 3)
        grid.addWidget(self.shared_label, 4, 2, 1, 5)
        self.kfile_note = QLabel(KFILE_NOTE)
        self.kfile_note.setWordWrap(True)
        theme.muted(self.kfile_note)
        grid.addWidget(self.kfile_note, 5, 1, 1, 6)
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
        return self._app

    @property
    def shape(self) -> str:
        """칸에 보이는 모양."""
        return str(self.shape_combo.currentData() or "cylinder")

    @property
    def coupon_id(self) -> str:
        """연 시편(시편이 없으면 "")."""
        return self._open

    @property
    def shown_keys(self) -> tuple[str, ...]:
        """지금 모양에서 보이는 칸(필드 이름)."""
        return ("shape", *SHAPE_SIZES.get(self.shape, ()), "material")

    def saved(self) -> CompressionSpecimen | None:
        return self._specimens.get(self._open)

    def coupon(self) -> CompressionSpecimen | None:
        """화면 값의 시편(연 시편이 없거나 정보가 없으면 None). 고치지 않은 숫자 칸은 채울 때의 저장값 그대로."""
        if self.saved() is None or self._filled is None:
            return None
        new: dict[str, Any] = {"shape": self.shape, "material": self.material_edit.text().strip()}
        for key, w in self.size_fields.items():
            if w.value() != self._shown.get(key):
                new[key] = w.value()
        return replace(self._filled, **new)

    def package(self) -> PackageSpec | None:
        c = self.coupon()
        return None if c is None else compression_package(self._open, c)

    def material_rows(self) -> list[tuple[str, str]]:
        """재료 표의 행 (재료 이름, 모델): 시편 재료 하나, 탄소성. 이름이 비면 없다."""
        pkg = self.package()
        return [(la.material, la.material_model) for la in pkg.layers if la.material] if pkg is not None else []

    def material_defaults(self) -> dict[str, dict[str, float]]:
        """재료 표의 처음 값(기준값이 없는 칸): 교과서 알루미늄."""
        return {m: dict(METAL_DEFAULTS) for m, _mode in self.material_rows()}

    def sync_materials(self) -> None:
        """재료 이름이 바뀌었으면 재료 표에 알린다(칸을 떠날 때와 저장할 때). 빈 이름이면 아직 고치는 중이다."""
        name = self.material_edit.text().strip()
        if self.saved() is not None and name and name != self._name:
            was, self._name = self._name, name
            self.materials_changed.emit(((was, name),))

    # ================================================================ 채우기
    def reload(self, m: Any, *, keep: bool = False) -> bool:
        """프로젝트를 다시 읽는다. keep = 저장 안 한 화면 값을 그대로 둔다(그 시편이 아직 있을 때). 그대로 뒀으면 True."""
        self._specimens = {p.package_id: p.compression for p in m.packages if is_compression(p)}
        users: dict[str, list[str]] = {}
        coupons: dict[str, list[str]] = {}
        for p in m.packages:
            if is_compression(p):
                continue
            links = p.imported.links if p.imported is not None else ()
            for mat in {*(la.material for la in p.layers), *(lk.material for lk in links if lk.mode == "link")}:
                (coupons if is_specimen(p) else users).setdefault(mat, []).append(p.package_id)
        self._users = {k: tuple(v) for k, v in users.items()}
        self._coupons = {k: tuple(v) for k, v in coupons.items()}
        keep = keep and self.saved() is not None and self._open in self._specimens
        if self._open not in self._specimens:
            self._open = next(iter(self._specimens), "")
        self._show(form=not keep)
        return keep

    def ids(self, _kind: str = "") -> list[str]:
        """저장된 압축 시편(정보가 없는 시편은 끝에, 보고 지울 수 있게)."""
        return ([i for i, c in self._specimens.items() if c is not None]
                + [i for i, c in self._specimens.items() if c is None])

    def show_first(self) -> None:
        """처음 열 때: 연 시편이 없으면 첫 시편을 연다."""
        if not self._open and self._specimens:
            self._open = self.ids()[0]
            self._show()

    def _show(self, form: bool = True) -> None:
        """지금 시편으로 콤보·칸을 채운다(form = 칸 값까지 저장본으로)."""
        on = self.saved() is not None
        cb = self.coupon_combo
        cb.blockSignals(True)
        cb.clear()
        for i in self.ids():
            cb.addItem(i if self._specimens[i] is not None else f"{i} (정보 없음)", i)
        cb.setCurrentIndex(cb.findData(self._open))
        cb.blockSignals(False)
        if on:
            self._last = self._open
        for w in (cb, self.delete_btn):
            w.setEnabled(bool(self._open))
        for w in (self.copy_btn, *self.size_fields.values(), self.material_edit):
            w.setEnabled(on)
        self.shape_combo.setEnabled(on or not self._open)     # 시편이 없으면 만들 모양을 고른다
        if form:
            self._filled = self.saved()
            shown = self._filled or default_specimen(self.shape if not self._open else "cylinder")
            self._loading = True
            try:
                self.shape_combo.setCurrentIndex(self.shape_combo.findData(shown.shape))
                for key, w in self.size_fields.items():
                    v = getattr(shown, key)
                    v = float(v) if isinstance(v, (int, float)) and math.isfinite(v) else 0.0
                    w.setMaximum(max(MAX_MM, v))
                    w.setValue(v)
                    self._shown[key] = w.value()
                self.material_edit.setText(str(shown.material))
            finally:
                self._loading = False
            self._name = str(shown.material)
            self._info = ("", "neutral")
        self._sync_shape()
        self.check_now()

    def _sync_shape(self) -> None:
        """그 모양의 치수 칸만 보이고 이름표를 맞춘다."""
        shape = self.shape
        used = SHAPE_SIZES.get(shape, ())
        for key in SIZES:
            on = key in used
            self.size_fields[key].setVisible(on)
            self.size_labels[key].setVisible(on)
        names = {"height_mm": "높이 H [mm]", "diameter_mm": "아랫면 지름 [mm]" if shape == "frustum" else "지름 D [mm]",
                 "top_diameter_mm": "윗면 지름 [mm]", "length_mm": "길이 L [mm]", "width_mm": "폭 W [mm]"}
        for key, lab in self.size_labels.items():
            lab.setText(names[key])
        self.shape_note.setText(SHAPE_NOTES.get(shape, ""))

    def _shape_changed(self) -> None:
        self._sync_shape()
        if not self._loading and self.saved() is None:        # 시편이 없다: 만들 모양을 골랐을 뿐(그림만 바뀐다)
            self._show(form=False)
            self.checked.emit()
            return
        self._changed()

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
        self.warnings = specimen_warnings(pkg.compression) if pkg is not None and pkg.compression is not None else ()
        users = self._shared_with(self.material_edit.text().strip()) if pkg is not None else ""
        self.shared_label.setText(f"{users}도 이 재료를 씁니다." if users else "")
        self.shared_label.setVisible(bool(users))
        self._sync_note()
        self.checked.emit()
        return pkg is not None and not self.errors

    def _shared_with(self, material: str) -> str:
        """그 재료를 함께 쓰는 PKG와 다른 시편("PKG pkg_a, 시편 dcb, cyl_2", 없으면 "")."""
        others = [*self._coupons.get(material, ()),
                  *(i for i, c in self._specimens.items() if c is not None and i != self._open and c.material == material)]
        return ", ".join(f"{what} {', '.join(ids)}" for what, ids in (("PKG", self._users.get(material, ())),
                                                                       ("시편", others)) if ids)

    def _sync_note(self) -> None:
        text, tone = self._info
        if self.errors:
            text, tone = issue_summary(self.errors), "danger"
        elif self.warnings:
            text = " ".join(x for x in (text, *(i.message for i in self.warnings)) if x)
            tone = "warning"
        elif self._open and self.saved() is None:
            text = " ".join(x for x in (text, f"시편 {self._open}에 치수와 재료 정보가 없습니다. [삭제]한 뒤 새로 "
                                              "만드세요.") if x)
            tone = "warning"
        elif not text and not self._open:
            text = "압축 시편이 없습니다. 모양을 고르고 [새로 만들기]를 누르세요."
        say(self.note, text, tone)
        self.note.setVisible(bool(text))

    def tell(self, text: str, tone: str = "neutral") -> None:
        """단추 결과 한 줄. 오류·경고가 있으면 그것이 먼저 보인다."""
        self._info = (text, tone)
        if tone == "danger":
            say(self.note, text, tone)
            self.note.setVisible(True)
        else:
            self._sync_note()

    # ================================================================ 시편 고르기
    def select_coupon(self, coupon_id: str | None) -> bool:
        if not coupon_id or coupon_id == self._open or not self.leave(f"시편 {coupon_id}"):
            self._show(form=False)
            return False
        self._open = coupon_id
        self._show()
        self.opened.emit()
        return True

    # ================================================================ 만들기·복사·삭제(바로 저장)
    def _new_id(self, m: Any, base: str, like: CompressionSpecimen) -> str | None:
        """[새 ID] 칸(비우면 base, 있으면 base_2 …). 쓸 수 없으면(다른 시편·PKG가 쓰는 ID 포함) 이유를 보이고 None."""
        new = self.new_id_edit.text().strip() or free_id(base, {p.package_id for p in m.packages})
        why = check_package_id(new, {p.package_id for p in m.packages if is_compression(p)}, "시편")
        if not why:
            try:
                check_package_slot(m.package(new), compression_package(new, like))
            except MatfitError as e:
                why = describe_error(e)
        if why:
            self.tell(why, "danger")
            return None
        return new

    def _create(self, coupon_id: str, spec: CompressionSpecimen, done: str) -> str | None:
        try:
            self._app.project_service.update_package(compression_package(coupon_id, spec))
        except Exception as e:  # noqa: BLE001 - 거절 이유를 그대로 보인다
            self.tell(describe_error(e), "danger")
            return None
        self.new_id_edit.clear()
        self._open = coupon_id
        note = self.created(coupon_id)
        self.opened.emit()
        self.tell(f"{done}{note}", "success")
        return coupon_id

    def new_coupon(self) -> str | None:
        """[새로 만들기]: 칸에 보이는 모양의 처음 치수로 만들어 저장한다. 재료 이름은 마지막으로 연 시편을 이어받는다(같은 재료를
        모양·치수가 다른 시편으로 함께 맞추는 일이 많다)."""
        try:
            m = self._app.project_service.load()
        except Exception as e:  # noqa: BLE001
            self.tell(describe_error(e), "danger")
            return None
        shape = self.shape
        like = next((c for c in (self._specimens.get(self._last), *self._specimens.values()) if c is not None), None)
        spec = default_specimen(shape) if like is None else replace(default_specimen(shape), material=like.material)
        new = self._new_id(m, ID_BASE[shape], spec)
        if new is None or not self.leave("새 시편"):
            return None
        return self._create(new, spec, f"시편 {new}을(를) 만들었습니다. 치수와 재료 값을 확인하고 [시편 저장]을 누르세요.")

    def copy_coupon(self) -> str | None:
        """[복사]: 지금 시편의 저장본을 새 ID로 복사한다. 미저장 편집이 있으면 먼저 저장하라고 알린다."""
        src, spec = self._open, self.saved()
        if spec is None:
            return None
        if self.unsaved():
            self.tell(f"시편 {src} 편집을 먼저 [시편 저장]하세요(복사는 저장본 기준).", "danger")
            return None
        try:
            m = self._app.project_service.load()
        except Exception as e:  # noqa: BLE001
            self.tell(describe_error(e), "danger")
            return None
        new = self._new_id(m, src, spec)
        return None if new is None else self._create(new, spec, f"시편 복사: {src} → {new}(저장됨).")

    def delete_coupon(self) -> bool:
        """[삭제]: 케이스나 시험 레시피가 쓰는 시편이면 묻기 전에 바로 거절한다(서비스와 같은 검사 `check_delete_package`). 저장 안
        한 편집은 먼저 묻고 → 확인창 → 삭제."""
        gone = self._open
        if not gone:
            return False
        try:
            self._app.project_service.check_delete_package(gone)      # 지울 수 없는 시편이면 '삭제할까요?'를 묻지 않는다
        except Exception as e:  # noqa: BLE001 - 거절 이유를 그대로 보인다
            self.tell(describe_error(e), "danger")
            return False
        if not self.leave(DELETE) or not self.confirm_delete(f"시편 '{gone}'을(를) 삭제할까요? 재료 값은 남습니다."):
            return False
        try:
            self._app.project_service.delete_package(gone)
        except Exception as e:  # noqa: BLE001 - 거절 이유를 그대로 보인다
            self.tell(describe_error(e), "danger")
            return False
        self._open = ""
        self.opened.emit()
        self.tell(f"시편 {gone}을(를) 삭제했습니다.", "success")
        return True

    # ================================================================ 누른 칸 → 그림
    def eventFilter(self, obj: QObject, ev: QEvent) -> bool:  # noqa: N802 (Qt 이름)
        if ev.type() == QEvent.FocusIn:
            self.focused.emit(next((k for k, w in self.fields.items() if w is obj), ""))
        return super().eventFilter(obj, ev)


class CompressionPreview(QWidget):
    """오른쪽 카드: 시편 이름·저장 상태와 치수 도식(테이프 시편 미리보기와 같은 틀)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = QLabel("시편 미리보기")
        self.title.setObjectName("cardTitle")
        self.status = QLabel("")
        theme.muted(self.status)
        self.diagram = CompressionDiagram()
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

    def show_coupon(self, editor: CompressionEditor, unsaved: bool) -> None:
        """편집 중인 시편을 그린다. 연 시편이 없으면 새로 만들 때의 처음 치수를 보인다."""
        c = editor.coupon()
        state = "error" if editor.errors else ("unsaved" if unsaved else "saved")
        self.status.setText(f"· {editor.coupon_id} · {STATE_TEXT[state]}" if c is not None else
                            f"· {editor.coupon_id} · 정보 없음" if editor.coupon_id else f"· {STATE_TEXT['new']}")
        theme.set_tone(self.status, {"error": "danger", "unsaved": "warning"}.get(state, "") if c is not None else "")
        c = c or default_specimen(editor.shape)
        self.diagram.set_values({key: getattr(c, key) for key in editor.shown_keys})


__all__ = ["KFILE_NOTE", "METAL_DEFAULTS", "CompressionEditor", "CompressionPreview"]
