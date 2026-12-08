"""내장 3D 메쉬 뷰어(QPainter): 외곽면만 그리고 깊이 정렬(painter's algorithm)·면 법선 음영·파트별 색.

마우스 드래그 회전, 휠 확대, 더블클릭 초기화, 등각/정면/측면/평면 보기, 메쉬 선 토글, 범례.
회전 중에는 메쉬 선을 생략해 가볍게 그린다.
"""
from __future__ import annotations

from typing import Sequence

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QButtonGroup, QCheckBox, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.mesh_geom import VIEWS, boundary_quads, project, rotation

# 파트 색: 층(재료별), 지지 지그, 가압 지그
LAYER_COLORS = ("#60A5FA", "#94A3B8", "#A78BFA", "#34D399", "#F472B6")
JIG_COLORS = {"support": "#9CA3AF", "punch": "#F59E0B"}


def part_colors(parts: Sequence[tuple[int, str, str, str | None]]) -> dict[int, tuple[str, str]]:
    """part_id → (색, 범례 이름)."""
    out: dict[int, tuple[str, str]] = {}
    li = 0
    for pid, name, role, material in parts:
        if role == "jig":
            kind = "punch" if "punch" in name or "impactor" in name else "support"
            out[pid] = (JIG_COLORS[kind], "가압 지그" if kind == "punch" else "지지 지그")
        else:
            out[pid] = (LAYER_COLORS[li % len(LAYER_COLORS)], f"층 {material or name}")
            li += 1
    return out


class MeshCanvas(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(320, 240)
        self.setMouseTracking(False)
        self.nodes = np.zeros((0, 3))
        self.faces = np.zeros((0, 4), dtype=np.int64)
        self._base: list[QColor] = []
        self.legend: list[tuple[str, str]] = []
        self.show_edges = True
        self.yaw, self.pitch = VIEWS["등각"]
        self.zoom = 1.0
        self.paint_count = 0
        self._drag: QPointF | None = None
        self._dragging = False
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(150)
        self._settle.timeout.connect(self._end_drag)

    # ---- 데이터
    def set_mesh(self, nodes: np.ndarray, elements: np.ndarray, element_part_ids: np.ndarray,
                 parts: Sequence[tuple[int, str, str, str | None]]) -> None:
        nodes = np.asarray(nodes, dtype=float)
        center = (nodes.max(axis=0) + nodes.min(axis=0)) / 2 if len(nodes) else np.zeros(3)
        self.nodes = nodes - center
        self.faces, owner = boundary_quads(elements)       # 한 번만 추출
        colors = part_colors(parts)
        epid = np.asarray(element_part_ids)
        self._base = [QColor(colors.get(int(epid[o]), ("#CBD5E1", ""))[0]) for o in owner]
        seen: dict[str, str] = {}
        for c, name in colors.values():
            seen.setdefault(name, c)
        self.legend = list(seen.items())
        self.reset_view()

    def clear(self) -> None:
        self.nodes = np.zeros((0, 3))
        self.faces = np.zeros((0, 4), dtype=np.int64)
        self.legend = []
        self.update()

    # ---- 보기
    def set_view(self, name: str) -> None:
        self.yaw, self.pitch = VIEWS[name]
        self.update()

    def reset_view(self) -> None:
        self.yaw, self.pitch = VIEWS["등각"]
        self.zoom = 1.0
        self.update()

    def rotate(self, dyaw: float, dpitch: float) -> None:
        self.yaw += dyaw
        self.pitch = max(-89.9, min(89.9, self.pitch + dpitch))
        self.update()

    def set_edges(self, on: bool) -> None:
        self.show_edges = on
        self.update()

    # ---- 마우스
    def mousePressEvent(self, e) -> None:  # noqa: N802
        self._drag = e.position()

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if self._drag is None:
            return
        d = e.position() - self._drag
        self._drag = e.position()
        self._dragging = True
        self._settle.start()
        self.rotate(d.x() * 0.5, d.y() * 0.5)

    def mouseReleaseEvent(self, _e) -> None:  # noqa: N802
        self._drag = None
        self._end_drag()

    def _end_drag(self) -> None:
        if self._dragging and self._drag is None:
            self._dragging = False
            self.update()

    def wheelEvent(self, e) -> None:  # noqa: N802
        self.zoom = max(0.2, min(20.0, self.zoom * (1.15 if e.angleDelta().y() > 0 else 1 / 1.15)))
        self.update()

    def mouseDoubleClickEvent(self, _e) -> None:  # noqa: N802
        self.reset_view()

    # ---- 그리기
    def paintEvent(self, _ev) -> None:  # noqa: N802
        self.paint_count += 1
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, not self._dragging)
        p.fillRect(self.rect(), QColor("#F8FAFC"))
        if len(self.faces) == 0:
            p.setPen(QColor(theme.TEXT_FAINT))
            p.drawText(self.rect(), Qt.AlignCenter, "모델 생성 실행을 선택하면 3D 메쉬가 표시됩니다.")
            p.end()
            return
        rot = rotation(self.yaw, self.pitch)
        pts, depth, shade = project(self.nodes, self.faces, rot, 0.0)
        w, h = self.width(), self.height()
        ext = np.ptp(pts, axis=0)
        scale = 0.86 * min(w / max(ext[0], 1e-9), (h - 30) / max(ext[1], 1e-9)) * self.zoom
        mid = (pts.max(axis=0) + pts.min(axis=0)) / 2
        sx = (pts[:, 0] - mid[0]) * scale + w / 2
        sy = -(pts[:, 1] - mid[1]) * scale + (h - 24) / 2
        order = np.argsort(-depth, kind="stable")
        edges = self.show_edges and not self._dragging
        pen = QPen(QColor(30, 41, 59, 90), 0.6) if edges else Qt.NoPen
        p.setPen(pen)
        fx, fy = sx[self.faces], sy[self.faces]
        for i in order.tolist():
            c = self._base[i]
            s = float(shade[i])
            p.setBrush(QColor(int(c.red() * s), int(c.green() * s), int(c.blue() * s)))
            xs, ys = fx[i], fy[i]
            p.drawPolygon(QPolygonF([QPointF(xs[0], ys[0]), QPointF(xs[1], ys[1]),
                                     QPointF(xs[2], ys[2]), QPointF(xs[3], ys[3])]))
        self._draw_axes(p, rot)
        self._draw_legend(p)
        p.end()

    def _draw_axes(self, p: QPainter, rot: np.ndarray) -> None:
        o = QPointF(30, self.height() - 30)
        for vec, name, col in (((1, 0, 0), "x", "#DC2626"), ((0, 1, 0), "y", "#16A34A"), ((0, 0, 1), "z", "#2563EB")):
            v = rot @ np.array(vec, dtype=float)
            end = QPointF(o.x() + v[0] * 20, o.y() - v[2] * 20)
            p.setPen(QPen(QColor(col), 2))
            p.drawLine(o, end)
            p.drawText(QPointF(end.x() + 2, end.y() - 2), name)

    def _draw_legend(self, p: QPainter) -> None:
        f = QFont(self.font())
        f.setPointSizeF(8.5)
        p.setFont(f)
        x = 10.0
        for name, color in self.legend:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(x, 10, 12, 12), 3, 3)
            p.setPen(QColor("#374151"))
            tw = p.fontMetrics().horizontalAdvance(name)
            p.drawText(QPointF(x + 16, 20), name)
            x += 28 + tw


class MeshViewer(QWidget):
    """3D 메쉬 뷰어 + 보기 버튼·메쉬 선 토글."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.canvas = MeshCanvas()
        self.edges_check = QCheckBox("메쉬 선")
        self.edges_check.setChecked(True)
        self.edges_check.toggled.connect(self.canvas.set_edges)
        self.info = QLabel("")
        theme.muted(self.info)
        bar = QHBoxLayout()
        self.view_buttons: dict[str, QToolButton] = {}
        group = QButtonGroup(self)
        for name in VIEWS:
            b = QToolButton()
            b.setText(name)
            b.setCheckable(True)
            b.setProperty("role", "seg")
            b.clicked.connect(lambda _=False, n=name: self.canvas.set_view(n))
            group.addButton(b)
            bar.addWidget(b)
            self.view_buttons[name] = b
        self.view_buttons["등각"].setChecked(True)
        bar.addSpacing(8)
        bar.addWidget(self.edges_check)
        bar.addStretch(1)
        bar.addWidget(self.info)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addLayout(bar)
        lay.addWidget(self.canvas, 1)
        hint = QLabel("드래그: 회전 · 휠: 확대 · 더블클릭: 초기화")
        theme.muted(hint)
        lay.addWidget(hint)

    def set_preview(self, preview) -> None:
        self.canvas.set_mesh(preview.nodes, preview.elements, preview.element_part_ids, preview.parts)
        self.info.setText(f"{preview.model_id} · 요소 {len(preview.elements):,} · 외곽면 {len(self.canvas.faces):,}")
        self.view_buttons["등각"].setChecked(True)
