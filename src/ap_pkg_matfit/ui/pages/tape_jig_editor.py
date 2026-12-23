"""테이프 정적 시험 레시피의 '지그·치수' 폼(`TapeJigEditor`, 계약 stage27c-tape-tab.md §7): DCB 지그 · ENF 지그 · 마찰(ENF) ·
메쉬 크기. 두 지그를 늘 함께 보인다(시편 종류에 맞는 쪽만 쓰인다).

칸 이름 = `TapeStaticJig`의 자리(`dcb.block_length_mm`, `mesh.arm_elements`, `friction_static`). 변수 도식(`TapeJigDiagram`)과
고칠 칸 찾기가 같은 이름을 쓴다. 시편 없이 알 수 있는 값 오류(`jig_issues`)는 그 묶음 아래에 바로 보인다. 저장은 패널이 한다.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QAbstractSpinBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QSpinBox, QVBoxLayout, QWidget

from ap_pkg_matfit.application.method_fields import METHOD_RULES
from ap_pkg_matfit.application.tape_recipes import TAPE_LINK, TapeMethod
from ap_pkg_matfit.domain.specimens import JIG_MATERIALS
from ap_pkg_matfit.domain.tape_static import BLOCK_MATERIALS, LOAD_MODES, TapeStaticJig, jig_issues
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.pages.friction_box import FrictionBox, align_form_labels
from ap_pkg_matfit.ui.pages.model_editors import _dspin
from ap_pkg_matfit.ui.pages.test_panel import FIELD_WIDTH, say
from ap_pkg_matfit.ui.recipe_library_model import TAPE_CHOICES

_LIMITS = METHOD_RULES[TAPE_LINK.kind].limits


def _num(key: str, label: str) -> tuple[str, str, tuple[Any, ...]]:
    """숫자 칸. 범위는 도구와 같은 `METHOD_RULES`의 값."""
    return key, label, _LIMITS[f"jig.{key}"]


# 묶음(자리 앞부분) → (제목, ((칸 이름, 글, 고를 수 있는 값 또는 (최소, 최대)), …))
GROUPS: dict[str, tuple[str, tuple[tuple[str, str, tuple[Any, ...]], ...]]] = {
    "dcb": ("DCB 지그 [mm]", (
        ("dcb.load_mode", "하중 전달", LOAD_MODES), _num("dcb.block_length_mm", "블록 길이"),
        _num("dcb.block_height_mm", "블록 높이"), _num("dcb.pin_height_mm", "핀 높이"),
        ("dcb.material", "재질", BLOCK_MATERIALS))),
    "enf": ("ENF 지그 [mm]", (
        _num("enf.span_mm", "스팬"), _num("enf.support_radius_mm", "받침 R"), _num("enf.load_radius_mm", "누름 R"),
        _num("enf.roller_length_mm", "롤러 길이"), _num("enf.specimen_offset_mm", "시편 민 거리"),
        ("enf.material", "재질", tuple(JIG_MATERIALS)))),
    "mesh": ("메쉬 크기 [mm]", (
        _num("mesh.size_x_mm", "길이 방향"), _num("mesh.size_y_mm", "폭 방향"), _num("mesh.arm_elements", "판 두께 요소 수"))),
}
USE_HINT = "DCB 시편에는 DCB 지그와 메쉬를, ENF 시편에는 ENF 지그와 마찰·메쉬를 씁니다."
HINGE_NOTE = "힌지에서는 블록 길이·높이가 힌지 판의 길이·두께이고, 핀은 시편 끝 모서리 위에 있습니다."
FRICTION_TIP = "받침·누름 롤러와 시편 사이의 마찰입니다. 두 판이 갈라진 면의 마찰은 '균열면' 칸에 넣습니다."


class TapeJigEditor(QWidget):
    """`load(방법 | None)`로 채우고 `method()`로 화면 값을 쓴 방법을 읽는다. 손대지 않은 칸은 읽은 값을 그대로 돌려준다."""
    edited = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._method: TapeMethod | None = None
        self._loading = False
        self._dirty = False
        self._shown: dict[str, Any] = {}                    # 채운 뒤 칸에 보인 값(손대지 않음 판정)
        self.fields: dict[str, QWidget] = {}
        self.messages: dict[str, QLabel] = {}               # 묶음 → 값 오류 글
        forms: dict[str, QFormLayout] = {}
        boxes: dict[str, QGroupBox] = {}
        for part, (title, rows) in GROUPS.items():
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
        self.hinge_note = QLabel(HINGE_NOTE)
        self.hinge_note.setWordWrap(True)
        theme.muted(self.hinge_note)
        forms["dcb"].addRow(self.hinge_note)
        self.friction = FrictionBox(title="마찰(ENF)")
        for w in (self.friction, self.friction.hint):
            w.setToolTip(FRICTION_TIP)
        self.friction.form.insertRow(3, "균열면", self._add_field("crack_friction", _LIMITS["jig.crack_friction"]))
        self.fields |= {"friction_static": self.friction.fs_spin, "friction_dynamic": self.friction.fd_spin,
                        "friction_decay": self.friction.dc_spin}
        self.hint = QLabel(USE_HINT)
        self.hint.setWordWrap(True)
        theme.muted(self.hint)

        def names(form: QFormLayout) -> list[QLabel]:
            rows = (form.itemAt(r, QFormLayout.LabelRole) for r in range(form.rowCount()))
            return [it.widget() for it in rows if it is not None and isinstance(it.widget(), QLabel)]
        cols = QHBoxLayout()
        cols.setSpacing(10)
        for top, bottom, labels in ((boxes["dcb"], self.friction, [*names(forms["dcb"]), *names(self.friction.form)]),
                                    (boxes["enf"], boxes["mesh"], [*names(forms["enf"]), *names(forms["mesh"])])):
            align_form_labels(labels)
            col = QVBoxLayout()
            col.setSpacing(10)
            col.addWidget(top)
            col.addWidget(bottom)
            col.addStretch(1)
            cols.addLayout(col, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addLayout(cols)
        lay.addWidget(self.hint)
        lay.addStretch(1)
        self.friction.edited.connect(self._changed)
        self.load(None)

    def _add_field(self, key: str, spec: tuple[Any, ...]) -> QWidget:
        w: QWidget
        if isinstance(spec[0], str):
            w = QComboBox()
            for v in spec:
                w.addItem(TAPE_CHOICES[v], v)
            w.currentIndexChanged.connect(lambda _i: self._changed())
        else:
            if isinstance(spec[0], int):
                w = QSpinBox()
                w.setRange(*spec)
                w.setKeyboardTracking(False)
            else:
                w = _dspin(*spec, 3)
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

    def load(self, method: TapeMethod | None) -> None:
        """방법 값을 칸에 채운다(`edited` 없음). None이면 처음 값을 흐리게 보이고 칸을 끈다."""
        self.mark_saved(method)
        jig = method.jig if method is not None else TapeStaticJig()
        self._loading = True
        try:
            for key, w in self.fields.items():
                if key.startswith("friction"):
                    continue
                v = _read(jig, key)
                if isinstance(w, QComboBox):
                    w.setCurrentIndex(w.findData(v))
                    self._shown[key] = w.currentData()
                    continue
                w.setRange(min(w.minimum(), v), max(w.maximum(), v))      # 밖에서 넣은 값도 줄이지 않고 보인다
                w.setValue(v)
                self._shown[key] = w.value()
            self.friction.set_values(jig.friction_static, jig.friction_dynamic, jig.friction_decay)
        finally:
            self._loading = False
        self.setEnabled(method is not None)
        self._refresh()

    def method(self) -> TapeMethod | None:
        """화면 값을 쓴 방법(손대지 않았으면 읽은 방법 그대로). 읽은 방법이 없으면 None."""
        m = self._method
        return m if m is None or not self._dirty else replace(m, jig=self.jig())

    def mark_saved(self, method: TapeMethod | None) -> None:
        """저장한 방법을 기준으로(칸은 그대로) 미저장 표시를 지운다."""
        self._method, self._dirty = method, False

    def jig(self) -> TapeStaticJig:
        """화면의 지그·마찰·메쉬 값."""
        out = self._method.jig if self._method is not None else TapeStaticJig()
        for key, w in self.fields.items():
            if not key.startswith("friction"):
                v = w.currentData() if isinstance(w, QComboBox) else w.value()
                if v != self._shown.get(key):
                    out = _write(out, key, v)
        fs, fd, dc = self.friction.values()
        return replace(out, friction_static=fs, friction_dynamic=fd, friction_decay=dc)

    def values(self) -> dict[str, Any]:
        """칸 이름 → 값(변수 도식)."""
        jig = self.jig()
        return {key: _read(jig, key) for key in self.fields}

    def key_of(self, widget: QWidget) -> str | None:
        return next((k for k, w in self.fields.items() if w is widget), None)

    def focus_key(self, key: str) -> QWidget | None:
        """그 칸에 초점을 준다. 반환 = 칸(없는 이름이면 None)."""
        w = self.fields.get(key)
        if w is not None:
            w.setFocus()
            if isinstance(w, QAbstractSpinBox):
                w.selectAll()
        return w

    # ---------------------------------------------------------------- 내부
    def _changed(self) -> None:
        if self._loading or self._method is None:
            return
        self._dirty = True
        self._refresh()
        self.edited.emit()

    def _refresh(self) -> None:
        """묶음마다 값 오류 글(마찰은 `FrictionBox`가 자기 칸 아래에 보인다), 힌지 안내."""
        issues = jig_issues(self.jig())
        for part, lab in self.messages.items():
            texts = [i.message for i in issues if i.path.startswith(f"jig.{part}.")]
            say(lab, "\n".join(f"오류: {t}" for t in texts), "danger")
            lab.setVisible(bool(texts))
        self.hinge_note.setVisible(self.fields["dcb.load_mode"].currentData() == "hinge")      # type: ignore[attr-defined]


def _read(jig: TapeStaticJig, key: str) -> Any:
    part, _, name = key.rpartition(".")
    return getattr(getattr(jig, part) if part else jig, name)


def _write(jig: TapeStaticJig, key: str, value: Any) -> TapeStaticJig:
    part, _, name = key.rpartition(".")
    return replace(jig, **({part: replace(getattr(jig, part), **{name: value})} if part else {name: value}))


__all__ = ["GROUPS", "TapeJigEditor"]
