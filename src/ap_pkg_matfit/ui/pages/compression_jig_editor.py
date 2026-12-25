"""압축 시험 레시피의 '지그·치수' 폼(`CompressionJigEditor`, 계약 stage29-compression §9.2): 평판↔시편 마찰 · 요소 크기.

평판은 강체이고 크기·두께는 시편에서 자동으로 정하므로(시편 외곽 큰 쪽의 2배인 정사각형, 두께 max(1 mm, 요소 크기 × 2)) 칸이
없다. 위 평판이 누르는 속도·질량은 케이스마다 다른 하중이라 '케이스별 하중' 탭에 있다. 칸 이름 = `CompressionJig`의 자리
(`friction_static`, `mesh.size_mm`)이고 변수 도식(`CompressionJigDiagram`)과 고칠 칸 찾기가 같은 이름을 쓴다. 범위는
`METHOD_RULES`(에이전트 도구와 같은 표). 시편 없이 알 수 있는 값 오류(`jig_issues`)는 칸 아래에 바로 보인다. 저장은 패널이 한다.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QAbstractSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ap_pkg_matfit.application.compression_recipes import COMPRESSION_LINK, CompressionMethod
from ap_pkg_matfit.application.method_fields import METHOD_RULES
from ap_pkg_matfit.domain.compression_spec import CompressionJig, CompressionMeshSpec, jig_issues
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.pages.friction_box import FrictionBox, align_form_labels
from ap_pkg_matfit.ui.pages.model_editors import _dspin
from ap_pkg_matfit.ui.pages.test_panel import FIELD_WIDTH, say

SIZE_KEY = "mesh.size_mm"
FRICTION_TITLE = "평판↔시편 마찰"
FRICTION_TIP = ("위·아래 평판과 시편 사이의 마찰입니다(두 평판에 같은 값). 마찰이 크면 시편 옆면이 술통처럼 불룩해지고 하중이 "
                "커집니다(납작한 시편일수록 큼).")
SIZE_TIP = ("시편 요소 한 변의 크기 [mm]. 평판 면의 요소도 같은 크기입니다. 줄이면 정확하지만 해석이 오래 걸립니다. 확정할 때 "
            "시편마다 요소 수와 모양을 검사합니다.")
USE_HINT = ("평판은 움직이지 않는 아래 평판과 내려오는 위 평판, 두 장의 강체입니다. 크기는 시편에 맞춰 자동으로 정합니다(시편 "
            "바닥 큰 쪽의 2배). 위 평판의 속도·질량과 방식(준정적·충격)은 '케이스별 하중' 탭에서 케이스마다 정합니다.")


class CompressionJigEditor(QWidget):
    """`load(방법 | None)`로 채우고 `method()`로 화면 값을 쓴 방법을 읽는다. 손대지 않은 칸은 읽은 값을 그대로 돌려준다."""
    edited = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._method: CompressionMethod | None = None
        self._loading = False
        self._dirty = False
        self._shown_size = CompressionMeshSpec().size_mm         # 채운 뒤 칸에 보인 값(손대지 않음 판정)
        self.friction = FrictionBox(title=FRICTION_TITLE)
        for w in (self.friction, self.friction.hint):
            w.setToolTip(FRICTION_TIP)
        self.mesh_box = QGroupBox("메쉬")
        form = QFormLayout(self.mesh_box)
        form.setVerticalSpacing(4)
        form.setHorizontalSpacing(8)
        lo, hi = METHOD_RULES[COMPRESSION_LINK.kind].limits[f"jig.{SIZE_KEY}"]
        self.size_spin = _dspin(lo, hi, 3)
        self.size_spin.setSingleStep(0.05)
        self.size_spin.setFixedWidth(FIELD_WIDTH)
        self.size_spin.setToolTip(SIZE_TIP)
        form.addRow("요소 크기 [mm]", self.size_spin)
        self.mesh_message = QLabel("")
        self.mesh_message.setWordWrap(True)
        self.mesh_message.setVisible(False)
        form.addRow(self.mesh_message)
        self.fields: dict[str, QWidget] = {"friction_static": self.friction.fs_spin,
                                           "friction_dynamic": self.friction.fd_spin,
                                           "friction_decay": self.friction.dc_spin, SIZE_KEY: self.size_spin}
        names = [*self.friction.labels(), form.labelForField(self.size_spin)]
        align_form_labels([lab for lab in names if isinstance(lab, QLabel)])
        self.hint = QLabel(USE_HINT)
        self.hint.setWordWrap(True)
        theme.muted(self.hint)
        cols = QHBoxLayout()
        cols.setSpacing(10)
        cols.addWidget(self.friction, 1)
        right = QVBoxLayout()
        right.addWidget(self.mesh_box)
        right.addStretch(1)
        cols.addLayout(right, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addLayout(cols)
        lay.addWidget(self.hint)
        lay.addStretch(1)
        self.friction.edited.connect(self._changed)
        self.size_spin.valueChanged.connect(lambda _v: self._changed())
        self.load(None)

    # ---------------------------------------------------------------- 값
    @property
    def dirty(self) -> bool:
        """load 뒤 칸을 고쳤다(아직 저장 안 함)."""
        return self._dirty

    def load(self, method: CompressionMethod | None) -> None:
        """방법 값을 칸에 채운다(`edited` 없음). None이면 처음 값을 흐리게 보이고 칸을 끈다."""
        self.mark_saved(method)
        jig = method.jig if method is not None else CompressionJig()
        self._loading = True
        try:
            v = float(jig.mesh.size_mm)
            sp = self.size_spin
            sp.setRange(min(sp.minimum(), v), max(sp.maximum(), v))     # 밖에서 넣은 값도 줄이지 않고 보인다
            sp.setValue(v)
            self._shown_size = sp.value()
            self.friction.set_values(jig.friction_static, jig.friction_dynamic, jig.friction_decay)
        finally:
            self._loading = False
        self.setEnabled(method is not None)
        self._refresh()

    def method(self) -> CompressionMethod | None:
        """화면 값을 쓴 방법(손대지 않았으면 읽은 방법 그대로). 읽은 방법이 없으면 None."""
        m = self._method
        return m if m is None or not self._dirty else replace(m, jig=self.jig())

    def mark_saved(self, method: CompressionMethod | None) -> None:
        """저장한 방법을 기준으로(칸은 그대로) 미저장 표시를 지운다."""
        self._method, self._dirty = method, False

    def jig(self) -> CompressionJig:
        """화면의 마찰·요소 크기."""
        out = self._method.jig if self._method is not None else CompressionJig()
        size = self.size_spin.value()
        if size != self._shown_size:
            out = replace(out, mesh=replace(out.mesh, size_mm=float(size)))
        fs, fd, dc = self.friction.values()
        return replace(out, friction_static=fs, friction_dynamic=fd, friction_decay=dc)

    def values(self) -> dict[str, Any]:
        """칸 이름 → 값(변수 도식)."""
        jig = self.jig()
        return {"friction_static": jig.friction_static, "friction_dynamic": jig.friction_dynamic,
                "friction_decay": jig.friction_decay, SIZE_KEY: jig.mesh.size_mm}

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
        """요소 크기 값 오류(마찰은 `FrictionBox`가 자기 칸 아래에 보인다)."""
        texts = [i.message for i in jig_issues(self.jig()) if i.path.startswith("jig.mesh.")]
        say(self.mesh_message, "\n".join(f"오류: {t}" for t in texts), "danger")
        self.mesh_message.setVisible(bool(texts))


__all__ = ["CompressionJigEditor", "FRICTION_TITLE", "SIZE_KEY", "SIZE_TIP", "USE_HINT"]
