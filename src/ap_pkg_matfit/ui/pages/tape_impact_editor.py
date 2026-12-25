"""테이프 고속 시험 레시피의 '지그·치수' 폼(`TapeImpactEditor`, 계약 stage28-tape-impact §10): 받침 · 듀폰 지그 판 · 구멍 · 시편을 붙이는
위치 · 팁 · 마찰 · 메쉬 크기. 쓰는 방법은 `TapeJigEditor`와 같다.

칸 이름 = `DupontSpec`의 자리(`supports.span_mm`, `jig_plate.opening.diameter_mm`, `contacts.board`). 변수 도식
(`TapeImpactDiagram`)과 고칠 칸 찾기가 같은 이름을 쓴다. 값 검사(`dupont_geometry`)의 글은 고칠 묶음 아래에 바로 보인다:
`set_frame`으로 시편과 시험기를 알려 주면 시편·스테이지와 만나는 곳까지 본다. 검사에 걸려도 다른 칸을 바꾸지 않는다. 저장은 패널이 한다.
전단 시험의 폼(`TapeShearEditor`)은 칸 표와 방향(`dupont`)만 바꾼다.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtGui import QValidator
from PySide6.QtWidgets import (QAbstractSpinBox, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QSpinBox,
                               QVBoxLayout, QWidget)

from ap_pkg_matfit.application.dupont_layout import NORMAL, DupontLayout
from ap_pkg_matfit.domain.chit_geometry import DEFAULT_ELASTIC
from ap_pkg_matfit.domain.dupont_geometry import MESH_COUNT_RANGE, MESH_SIZE_RANGE_MM, TIP_GAP_RANGE_MM
from ap_pkg_matfit.domain.dupont_spec import STEEL, DupontSpec, TapeImpactMethod
from ap_pkg_matfit.domain.opening import OFFSET_RANGE_MM, SIZE_RANGE_MM
from ap_pkg_matfit.domain.rig import RigConfig, RigPart
from ap_pkg_matfit.domain.specimens import ImpactorSpec
from ap_pkg_matfit.domain.tape_frame import TapeFrame
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.opening_fields import OpeningFields
from ap_pkg_matfit.ui.pages.friction_box import FrictionBox, align_form_labels
from ap_pkg_matfit.ui.pages.model_editors import _dspin
from ap_pkg_matfit.ui.pages.test_panel import FIELD_WIDTH, say

Choices = tuple[tuple[str, Any], ...]
METALS: Choices = (("강철", STEEL), ("알루미늄", DEFAULT_ELASTIC))
TIP_MATERIALS: Choices = tuple((label, ImpactorSpec(name)) for label, name in (
    ("강체", "rigid"), ("강철", "steel"), ("알루미늄", "aluminum"), ("우레탄", "urethane")))
BOARDS: Choices = (("붙임", "tied"), ("얹기", "automatic"))
OTHER_TEXT = "그 밖의 값"          # 화면의 고르기에 없는 저장 값(파일이나 도구에서 넣은 재질). 다른 것을 고르기 전에는 그대로 둔다
FLAT_TEXT = "평평"                 # 끝 R 0
_CAP, _OPENING = "tip.cap_radius_mm", "jig_plate.opening"
_SIZE, _AT = SIZE_RANGE_MM, OFFSET_RANGE_MM
# 묶음 → (제목, ((칸 이름, 글, 고를 수 있는 값 또는 (최소, 최대)), …)). 정수 범위는 개수 칸
GROUPS: dict[str, tuple[str, tuple[tuple[str, str, tuple[Any, ...]], ...]]] = {
    "supports": ("받침 [mm]", (
        ("supports.thickness_mm", "높이", _SIZE), ("supports.width_mm", "폭", _SIZE), ("supports.length_mm", "길이", _SIZE),
        ("supports.span_mm", "중심 간격", _SIZE), ("supports.material", "재질", METALS),
        ("supports.offset_a_mm", "위치 a", _AT), ("supports.offset_b_mm", "위치 b", _AT))),
    "specimen": ("시편 [mm]", (("specimen_offset_a_mm", "위치 a", _AT), ("specimen_offset_b_mm", "위치 b", _AT))),
    "jig_plate": ("듀폰 지그 판 [mm]", (
        ("jig_plate.size_a_mm", "가로", _SIZE), ("jig_plate.size_b_mm", "세로", _SIZE), ("jig_plate.thickness_mm", "두께", _SIZE),
        ("jig_plate.material", "재질", METALS), ("jig_plate.offset_a_mm", "위치 a", _AT),
        ("jig_plate.offset_b_mm", "위치 b", _AT), ("contacts.board", "받침에 고정", BOARDS))),
    "tip": ("팁 [mm]", (
        ("tip.diameter_mm", "지름", _SIZE), ("tip.length_mm", "길이", _SIZE), (_CAP, "끝 R", (0.0, 10000.0)),
        ("tip.material", "재질", TIP_MATERIALS), ("tip.initial_gap_mm", "처음 틈", TIP_GAP_RANGE_MM),
        ("tip.offset_a_mm", "위치 a", _AT), ("tip.offset_b_mm", "위치 b", _AT))),
    "mesh": ("메쉬 크기 [mm]", (
        ("mesh.metal_size_mm", "지그 판·창판", MESH_SIZE_RANGE_MM), ("mesh.support_size_mm", "받침", MESH_SIZE_RANGE_MM),
        ("mesh.tape_width_elements", "테이프 폭", MESH_COUNT_RANGE),
        ("mesh.plate_layers", "지그 판 두께", MESH_COUNT_RANGE), ("mesh.panel_layers", "창판 두께", MESH_COUNT_RANGE))),
}
COLUMNS = (("supports", "specimen", "friction"), ("jig_plate", "opening"), ("tip", "mesh"))
FRICTION_FIELDS = {"contacts.friction": "fs_spin", "contacts.friction_dynamic": "fd_spin", "contacts.friction_decay": "dc_spin"}
BASE_HINT = ("위치 a는 가로, b는 세로입니다. 받침은 스테이지 중심, 지그 판은 받침 중심, 구멍과 시편은 지그 판 중심, 팁은 시편 중심에서 "
             "잽니다. 테이프와 창판의 치수는 시편 설계 탭에서 고칩니다.")
FRICTION_TIP = "팁과 창판 사이의 마찰입니다. 지그 판을 받침에 얹으면 그 사이에도 씁니다."
MESH_TIP = "단위가 '개'인 칸은 그 방향을 나누는 요소 수입니다. 팁의 메쉬는 지름과 끝 R에 맞춰 자동으로 나눕니다."
SEAT_TIP = "붙임은 지그 판을 받침에 고정한 것이고, 얹기는 올려만 놓아 들릴 수 있는 것입니다."


class CapSpin(QDoubleSpinBox):
    """끝 R 칸: 글을 지우면 0(평평)으로 받는다. 보통 칸은 지우고 Enter를 누르면 옛 값으로 돌아간다."""

    def __init__(self, limits: tuple[float, float]) -> None:
        super().__init__()
        self.setRange(*limits)
        self.setDecimals(3)
        self.setKeyboardTracking(False)
        self.setSpecialValueText(FLAT_TEXT)

    def validate(self, text: str, pos: int) -> object:  # noqa: D102 (Qt 재정의)
        return super().validate(text, pos) if text.strip() else (QValidator.Acceptable, text, pos)

    def valueFromText(self, text: str) -> float:  # noqa: N802 (Qt 이름)
        return super().valueFromText(text) if text.strip() else 0.0


class TapeImpactEditor(QWidget):
    """`load(방법 | None)`로 채우고 `method()`로 화면 값을 쓴 방법을 읽는다. 손대지 않은 칸은 읽은 값을 그대로 돌려준다."""
    edited = Signal()
    dupont: DupontLayout = NORMAL                       # 지그의 방향: 처음 값과 검사
    groups = GROUPS
    base_hint, friction_tip = BASE_HINT, FRICTION_TIP

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._method: TapeImpactMethod | None = None
        self._frame: tuple[str, TapeFrame] | None = None    # (시편 이름, 시편). 검사에만 쓴다
        self._rig: tuple[RigConfig, Sequence[RigPart]] | None = None     # (시험기 설정, 파트). 검사에만 쓴다
        self._loading = False
        self._dirty = False
        self._shown: dict[str, Any] = {}                    # 채운 뒤 칸에 보인 값(손대지 않음 판정)
        self._choices: dict[str, Choices] = {}              # 고르기 칸 → 지금 항목들
        self.fields: dict[str, QWidget] = {}
        self.messages: dict[str, QLabel] = {}               # 묶음 → 검사 글
        self.friction = FrictionBox(title="마찰")
        self.opening = OpeningFields("지그 판의 구멍 [mm]", FIELD_WIDTH)
        boxes: dict[str, QGroupBox] = {"friction": self.friction, "opening": self.opening}
        forms: dict[str, QFormLayout] = {"friction": self.friction.form, "opening": self.opening.form}
        for part, (title, rows) in self.groups.items():
            boxes[part] = QGroupBox(title)
            form = forms[part] = QFormLayout(boxes[part])
            form.setVerticalSpacing(4)
            form.setHorizontalSpacing(8)
            for key, label, spec in rows:
                form.addRow(label, self._add_field(key, spec))
            self.messages[part] = QLabel("")
            self.messages[part].setWordWrap(True)
            self.messages[part].setVisible(False)
            form.addRow(self.messages[part])
        self.messages["opening"] = self.opening.message
        for key, name in FRICTION_FIELDS.items():
            self.fields[key] = getattr(self.friction, name)
        for w in (self.friction, self.friction.hint):
            w.setToolTip(self.friction_tip)
        boxes["mesh"].setToolTip(MESH_TIP)
        if "contacts.board" in self.fields:
            self.fields["contacts.board"].setToolTip(SEAT_TIP)

        cols = QHBoxLayout()
        cols.setSpacing(6)
        for parts in COLUMNS:
            align_form_labels([lab for p in parts for lab in _names(forms[p])])
            col = QVBoxLayout()
            col.setSpacing(10)
            for p in parts:
                col.addWidget(boxes[p])
            col.addStretch(1)
            cols.addLayout(col, 1)
        self.hint = QLabel(self.base_hint)
        self.hint.setWordWrap(True)
        theme.muted(self.hint)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addLayout(cols)
        lay.addWidget(self.hint)
        lay.addStretch(1)
        self.friction.edited.connect(self._changed)
        self.opening.edited.connect(self._changed)
        self.load(None)

    def _add_field(self, key: str, spec: tuple[Any, ...]) -> QWidget:
        w: QWidget
        if isinstance(spec[0], tuple):
            w = QComboBox()
            self._fill_choices(w, key, spec)
            w.currentIndexChanged.connect(lambda _i: self._changed())
        else:
            if isinstance(spec[0], int):
                w = QSpinBox()
                w.setRange(*spec)
                w.setSuffix("개")
                w.setKeyboardTracking(False)
            else:
                w = CapSpin(spec) if key == _CAP else _dspin(*spec, 3)
                w.setSingleStep(0.01 if spec[1] <= 1.0 else 0.1 if spec[1] <= 50.0 else 1.0)
            w.valueChanged.connect(lambda _v: self._changed())
        w.setFixedWidth(FIELD_WIDTH)
        self.fields[key] = w
        return w

    # ---------------------------------------------------------------- 값
    @property
    def dirty(self) -> bool:
        """load 뒤 칸을 고쳤다(아직 저장 안 함)."""
        return self._dirty

    def load(self, method: TapeImpactMethod | None) -> None:
        """방법 값을 칸에 채운다(`edited` 없음). None이면 처음 값을 흐리게 보이고 칸을 끈다."""
        self.mark_saved(method)
        spec = method.spec if method is not None else self.dupont.default_spec()
        self._loading = True
        try:
            for _title, rows in self.groups.values():
                for key, _label, choices in rows:
                    self._show(key, _read(spec, key), choices)
            self.opening.set_opening(spec.jig_plate.opening)
            c = spec.contacts
            self.friction.set_values(c.friction, c.friction_dynamic, c.friction_decay)
        finally:
            self._loading = False
        self.setEnabled(method is not None)
        self._refresh()

    def set_frame(self, name: str, frame: TapeFrame | None,
                  rig: tuple[RigConfig, Sequence[RigPart]] | None = None) -> None:
        """값 검사에 함께 볼 시편과 시험기(None = 그것 없이 볼 수 있는 것만 검사한다)."""
        self._frame, self._rig = None if frame is None else (name, frame), rig
        self._refresh()

    def method(self) -> TapeImpactMethod | None:
        """화면 값을 쓴 방법(손대지 않았으면 읽은 방법 그대로). 읽은 방법이 없으면 None."""
        m = self._method
        return m if m is None or not self._dirty else replace(m, spec=self.spec())

    def mark_saved(self, method: TapeImpactMethod | None) -> None:
        """저장한 방법을 기준으로(칸은 그대로) 미저장 표시를 지운다."""
        self._method, self._dirty = method, False

    def spec(self) -> DupontSpec:
        """화면의 시험 조건."""
        out = self._method.spec if self._method is not None else self.dupont.default_spec()
        for key, shown in self._shown.items():
            v = self._value(key)
            if v != shown:
                out = _write(out, key, v)
        fs, fd, dc = self.friction.values()
        return replace(out, jig_plate=replace(out.jig_plate, opening=self.opening.opening()),
                       contacts=replace(out.contacts, friction=fs, friction_dynamic=fd, friction_decay=dc))

    def values(self) -> dict[str, Any]:
        """칸 이름 → 값(변수 도식). 고르기 칸은 보이는 글."""
        spec = self.spec()
        out = {key: w.currentText() if isinstance(w, QComboBox) else _read(spec, key) for key, w in self.fields.items()}
        o = spec.jig_plate.opening
        return out | {f"{_OPENING}.{name}": getattr(o, name) for name in ("shape", *self.opening.spins)}

    def key_of(self, widget: QWidget) -> str | None:
        name = self.opening.key_of(widget)
        return f"{_OPENING}.{name}" if name else next((k for k, w in self.fields.items() if w is widget), None)

    def focus_key(self, key: str) -> QWidget | None:
        """그 칸에 초점을 준다. 반환 = 칸(없는 이름이면 None)."""
        if key.startswith(f"{_OPENING}."):
            return self.opening.focus_key(key.removeprefix(f"{_OPENING}."))
        w = self.fields.get(key)
        if w is not None:
            w.setFocus()
            if isinstance(w, QAbstractSpinBox):
                w.selectAll()
        return w

    # ---------------------------------------------------------------- 내부
    def _fill_choices(self, w: QComboBox, key: str, choices: Choices) -> None:
        self._choices[key] = choices
        w.clear()
        w.addItems([label for label, _value in choices])

    def _show(self, key: str, value: Any, choices: tuple[Any, ...]) -> None:
        w = self.fields[key]
        if isinstance(w, QComboBox):
            values = [v for _label, v in choices]
            self._fill_choices(w, key, choices if value in values else (*choices, (OTHER_TEXT, value)))
            w.setCurrentIndex(values.index(value) if value in values else len(values))
        else:
            v = value or 0.0 if key == _CAP else value
            w.setRange(min(w.minimum(), v), max(w.maximum(), v))      # 밖에서 넣은 값도 줄이지 않고 보인다
            w.setValue(v)
        self._shown[key] = self._value(key)

    def _value(self, key: str) -> Any:
        w = self.fields[key]
        if isinstance(w, QComboBox):
            return self._choices[key][w.currentIndex()][1]
        v = w.value()                                                 # type: ignore[attr-defined]
        return None if key == _CAP and v == 0.0 else v

    def _changed(self) -> None:
        if self._loading or self._method is None:
            return
        self._dirty = True
        self._refresh()
        self.edited.emit()

    def _refresh(self) -> None:
        """묶음마다 검사 글(마찰은 `FrictionBox`가 자기 칸 아래에 보인다). 시편의 값이 틀린 것은 '시편' 묶음에 보인다."""
        spec, rules, frame = self.spec(), self.dupont, None if self._frame is None else self._frame[1]
        issues = rules.spec_issues(spec) if frame is None else rules.check(frame, spec)
        if self._rig is not None and not any(i.severity == "error" for i in rules.spec_issues(spec)):
            issues = (*issues, *rules.mount_issues(*self._rig, spec, frame))
        found: dict[str, list[tuple[bool, str]]] = {part: [] for part in self.messages}
        for i in issues:
            part = _part_of(str(i.path))
            if part in found:
                who = f"시편 {self._frame[0]}: " if part == "specimen" and self._frame and str(i.path).startswith("frame.") else ""
                found[part].append((i.severity == "error", who + i.message))
        for part, lab in self.messages.items():
            say(lab, "\n".join(f"{'오류:' if bad else '⚠'} {text}" for bad, text in found[part]),
                "danger" if any(bad for bad, _text in found[part]) else "warning")
            lab.setVisible(bool(found[part]))


def _names(form: QFormLayout) -> list[QLabel]:
    rows = (form.itemAt(r, QFormLayout.LabelRole) for r in range(form.rowCount()))
    return [it.widget() for it in rows if it is not None and isinstance(it.widget(), QLabel)]


def _part_of(path: str) -> str:
    """검사 경로(`spec.…`·`frame.…`) → 글을 보일 묶음."""
    key = path.removeprefix("spec.")
    if path.startswith("frame.") or key.startswith("specimen_offset"):
        return "specimen"
    if key.startswith(_OPENING):
        return "opening"
    return "jig_plate" if key == "contacts.board" else key.partition(".")[0]


def _read(obj: Any, key: str) -> Any:
    for name in key.split("."):
        obj = getattr(obj, name)
    return obj


def _write(spec: DupontSpec, key: str, value: Any) -> DupontSpec:
    part, _, name = key.rpartition(".")
    return replace(spec, **({part: replace(getattr(spec, part), **{name: value})} if part else {name: value}))


__all__ = ["BASE_HINT", "COLUMNS", "FLAT_TEXT", "GROUPS", "OTHER_TEXT", "TapeImpactEditor"]
