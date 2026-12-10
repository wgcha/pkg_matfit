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
# CHIT 생성 파트(역할 fixture·board·impactor)와 고정 시험기(회색 배경). 층은 회색과 겹치지 않는 색 묶음.
CHIT_COLORS = {"support": "#F59E0B", "plate": "#C2410C", "board": "#16A34A", "impactor": "#E11D48"}
CHIT_LAYER_COLORS = ("#3B82F6", "#A855F7", "#06B6D4", "#EC4899", "#6366F1")
RIG_COLOR = "#A3AAB5"
ROLE_COLORS = {"fixed": RIG_COLOR, "replace": "#F59E0B", "drop": "#F87171"}
_CHIT_ROLES = ("fixture", "board", "impactor")


def part_colors(parts: Sequence[tuple[int, str, str, str | None]]) -> dict[int, tuple[str, str]]:
    """part_id → (색, 범례 이름)."""
    out: dict[int, tuple[str, str]] = {}
    li = 0
    chit = any(role in _CHIT_ROLES for _p, _n, role, _m in parts)
    layer_colors = CHIT_LAYER_COLORS if chit else LAYER_COLORS
    for pid, name, role, material in parts:
        if role == "jig":
            kind = "punch" if "punch" in name or "impactor" in name else "support"
            out[pid] = (JIG_COLORS[kind], "가압 지그" if kind == "punch" else "지지 지그")
        elif role == "fixture":
            sup = "support" in name
            out[pid] = (CHIT_COLORS["support" if sup else "plate"], "지그 지지" if sup else "받침판")
        elif role == "board":
            out[pid] = (CHIT_COLORS["board"], "PCB")
        elif role == "impactor":
            out[pid] = (CHIT_COLORS["impactor"], "충격체 팁")
        else:
            out[pid] = (layer_colors[li % len(layer_colors)], f"층 {material or name}")
            li += 1
    return out


class MeshCanvas(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(320, 240)
        self.setMouseTracking(False)
        self.nodes = np.zeros((0, 3))
        self.faces = np.zeros((0, 4), dtype=np.int64)
        self.background = np.zeros(0, dtype=bool)     # 면별: 배경(고정 시험기) 여부
        self._base: list[QColor] = []
        self.legend: list[tuple[str, str]] = []
        self.show_edges = True
        self.show_background = True
        self.focus = False                             # True: 배경이 아닌 면만으로 화면 맞춤(생성 파트 확대)
        self.explode = False                           # True: 절점에 offsets를 더해 그린다(분해 보기)
        self.offsets: np.ndarray | None = None
        self.see_through = np.zeros(0, dtype=bool)     # 분해 보기에서 반투명으로 그릴 면(PCB: 뒤 파트가 보이게)
        self.home = VIEWS["등각"]
        self.impact_dir: np.ndarray | None = None     # 충격 방향(축 표시 옆 화살표)
        self.empty_text = "모델 생성 실행을 선택하면 3D 메쉬가 표시됩니다."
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
                 parts: Sequence[tuple[int, str, str, str | None]],
                 background: tuple[np.ndarray, np.ndarray] | None = None,
                 background_label: str = "고정 시험기") -> None:
        """hexa 요소의 외곽면 + (선택) 배경 면(nodes (K,3), quads (F,4) 행 인덱스, 회색)."""
        nodes = np.asarray(nodes, dtype=float).reshape(-1, 3)
        faces, owner = boundary_quads(elements)       # 한 번만 추출
        colors = part_colors(parts)
        epid = np.asarray(element_part_ids)
        base = [colors.get(int(epid[o]), ("#CBD5E1", ""))[0] for o in owner]
        seen: dict[str, str] = {}
        for c, name in colors.values():
            seen.setdefault(name, c)
        legend = list(seen.items())
        bg = np.zeros(len(faces), dtype=bool)
        if background is not None and len(background[1]):
            bn, bq = np.asarray(background[0], dtype=float).reshape(-1, 3), np.asarray(background[1]).reshape(-1, 4)
            faces = np.concatenate([faces, bq.astype(np.int64) + len(nodes)])
            nodes = np.concatenate([nodes, bn])
            base += [RIG_COLOR] * len(bq)
            bg = np.concatenate([bg, np.ones(len(bq), dtype=bool)])
            legend.append((background_label, RIG_COLOR))
        board = {pid for pid, _n, role, _m in parts if role == "board"}
        see = np.isin(epid[owner], list(board)) if board else np.zeros(len(owner), dtype=bool)
        see = np.concatenate([see, np.zeros(len(faces) - len(see), dtype=bool)])
        self.set_faces(nodes, faces, base, legend, bg)
        self.see_through = see

    def set_faces(self, nodes: np.ndarray, faces: np.ndarray, colors: Sequence[str],
                  legend: Sequence[tuple[str, str]], background: np.ndarray | None = None) -> None:
        """면 단위 입력(경계면을 이미 고른 경우): 면별 색, 범례 (이름, 색), 면별 배경 여부."""
        nodes = np.asarray(nodes, dtype=float).reshape(-1, 3)
        center = (nodes.max(axis=0) + nodes.min(axis=0)) / 2 if len(nodes) else np.zeros(3)
        self.nodes = nodes - center
        self.faces = np.asarray(faces, dtype=np.int64).reshape(-1, 4)
        self._base = [QColor(c) for c in colors]
        self.legend = list(legend)
        self.background = (np.zeros(len(self.faces), dtype=bool) if background is None
                           else np.asarray(background, dtype=bool).reshape(-1))
        self.offsets = None
        self.see_through = np.zeros(len(self.faces), dtype=bool)
        self.reset_view()

    def set_offsets(self, offsets: np.ndarray | None) -> None:
        """분해 보기 절점 이동량(앞쪽 N개 절점, 나머지는 0)."""
        if offsets is None:
            self.offsets = None
        else:
            o = np.zeros_like(self.nodes)
            off = np.asarray(offsets, dtype=float).reshape(-1, 3)[:len(o)]
            o[:len(off)] = off
            self.offsets = o
        self.update()

    def set_explode(self, on: bool) -> None:
        self.explode = bool(on)
        self.update()

    def clear(self) -> None:
        self.nodes = np.zeros((0, 3))
        self.faces = np.zeros((0, 4), dtype=np.int64)
        self.background = np.zeros(0, dtype=bool)
        self.legend = []
        self.update()

    # ---- 보기
    def set_view(self, name: str) -> None:
        self.yaw, self.pitch = self.home if name == "등각" else VIEWS[name]
        self.update()

    def set_angles(self, yaw: float, pitch: float) -> None:
        self.yaw, self.pitch = float(yaw), float(pitch)
        self.update()

    def set_home(self, yaw: float, pitch: float) -> None:
        """기본 시점('등각' 버튼·더블클릭·새 메쉬). 시험기 장면은 충격 축이 보이는 시점을 쓴다."""
        self.home = (float(yaw), float(pitch))

    def set_background_visible(self, on: bool) -> None:
        self.show_background = bool(on)
        self.update()

    def set_focus(self, on: bool) -> None:
        self.focus = bool(on)
        self.zoom = 1.0
        self.update()

    def reset_view(self) -> None:
        self.yaw, self.pitch = self.home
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
        vis = np.ones(len(self.faces), dtype=bool) if self.show_background else ~self.background
        if len(self.faces) == 0 or not vis.any():
            p.setPen(QColor(theme.TEXT_FAINT))
            p.drawText(self.rect(), Qt.AlignCenter, self.empty_text)
            p.end()
            return
        rot = rotation(self.yaw, self.pitch)
        idx = np.flatnonzero(vis)
        faces = self.faces[idx]
        nodes = self.nodes + self.offsets if (self.explode and self.offsets is not None) else self.nodes
        pts, depth, shade = project(nodes, faces, rot, 0.0)
        fit = faces[~self.background[idx]] if self.focus and (~self.background[idx]).any() else faces
        used = pts[np.unique(fit)]
        w, h = self.width(), self.height()
        ext = np.ptp(used, axis=0)
        scale = 0.86 * min(w / max(ext[0], 1e-9), (h - 30) / max(ext[1], 1e-9)) * self.zoom
        mid = (used.max(axis=0) + used.min(axis=0)) / 2
        sx = (pts[:, 0] - mid[0]) * scale + w / 2
        sy = -(pts[:, 1] - mid[1]) * scale + (h - 24) / 2
        order = np.argsort(-depth, kind="stable")
        edges = self.show_edges and not self._dragging
        pen = QPen(QColor(30, 41, 59, 90), 0.6) if edges else Qt.NoPen
        p.setPen(pen)
        fx, fy = sx[faces], sy[faces]
        clear = self.explode and bool(self.see_through.any())
        thin = QPen(QColor(30, 41, 59, 22), 0.5) if edges else Qt.NoPen
        light = QPen(QColor(255, 255, 255, 80), 0.6) if edges else Qt.NoPen   # 어두운 면의 메쉬 선
        cur = pen
        for i in order.tolist():
            k = int(idx[i])
            c = self._base[k]
            s = float(shade[i])
            see = clear and bool(self.see_through[k])      # 분해 보기: PCB 반투명(뒤 파트가 보이게)
            r, g, b = int(c.red() * s), int(c.green() * s), int(c.blue() * s)
            want = thin if see else (light if (0.3 * r + 0.59 * g + 0.11 * b) < 80 else pen)
            if want is not cur:
                p.setPen(want)
                cur = want
            p.setBrush(QColor(r, g, b, 80 if see else 255))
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
        if self.impact_dir is not None:
            v = rot @ self.impact_dir
            d = np.array([v[0], -v[2]])
            n = float(np.hypot(*d))
            if n > 1e-6:
                d = d / n
                a = QPointF(78 - d[0] * 18, self.height() - 30 - d[1] * 18)
                b = QPointF(78 + d[0] * 18, self.height() - 30 + d[1] * 18)
                p.setPen(QPen(QColor("#B45309"), 2.4))
                p.drawLine(a, b)
                left = QPointF(b.x() - d[0] * 7 - d[1] * 5, b.y() - d[1] * 7 + d[0] * 5)
                right = QPointF(b.x() - d[0] * 7 + d[1] * 5, b.y() - d[1] * 7 - d[0] * 5)
                p.drawLine(b, left)
                p.drawLine(b, right)
                p.setPen(QColor("#92400E"))
                p.drawText(QPointF(100, self.height() - 26), "충격 방향")

    def _draw_legend(self, p: QPainter) -> None:
        f = QFont(self.font())
        f.setPointSizeF(8.5)
        p.setFont(f)
        if self.legend:                  # 확대 시 메쉬와 겹쳐도 읽히게 반투명 바탕
            fm = p.fontMetrics()
            total = sum(28 + fm.horizontalAdvance(n) for n, _c in self.legend)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(248, 250, 252, 215))
            p.drawRoundedRect(QRectF(4, 5, total + 2, 22), 4, 4)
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
        self.back_view = (35.0, 20.0)
        b = QToolButton()
        b.setText("장착면 쪽")
        b.setToolTip("충격 반대편(장착면 쪽)에서 보기: 후면 패키지·팁 구면 캡이 보인다")
        b.setCheckable(True)
        b.setProperty("role", "seg")
        b.clicked.connect(lambda _=False: self.canvas.set_angles(*self.back_view))
        b.setVisible(False)
        group.addButton(b)
        bar.addWidget(b)
        self.back_button = b
        self.view_buttons["등각"].setChecked(True)
        bar.addSpacing(8)
        bar.addWidget(self.edges_check)
        self.rig_check = QCheckBox("시험기 표시")
        self.rig_check.setChecked(True)
        self.rig_check.toggled.connect(self.canvas.set_background_visible)
        self.focus_check = QCheckBox("생성 파트만 확대")
        self.focus_check.toggled.connect(self.canvas.set_focus)
        self.explode_check = QCheckBox("분해 보기")
        self.explode_check.setToolTip("생성 파트를 충격 축 방향으로 띄워 층·지그·팁 메쉬를 보이게 한다(표시 전용)")
        self.explode_check.toggled.connect(self.canvas.set_explode)
        bar.addStretch(1)
        bar2 = QHBoxLayout()                # CHIT 보기 선택(배경·확대·분해): 둘째 줄, 해당 없으면 숨김
        bar2.setSpacing(14)
        for c in (self.rig_check, self.focus_check, self.explode_check):
            c.setVisible(False)            # 배경(시험기) 면·CHIT 미리보기일 때만 보인다
            bar2.addWidget(c)
        bar2.addStretch(1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addLayout(bar)
        lay.addLayout(bar2)
        lay.addWidget(self.canvas, 1)
        hint = QLabel("드래그: 회전 · 휠: 확대 · 더블클릭: 초기화")
        theme.muted(hint)
        foot = QHBoxLayout()
        foot.addWidget(hint)
        foot.addStretch(1)
        foot.addWidget(self.info)
        lay.addLayout(foot)

    def set_preview(self, preview) -> None:
        """ModelPreview 표시. `rig_scene`(CHIT 고정 시험기)이 있으면 회색 배경으로 함께 그린다."""
        scene = getattr(preview, "rig_scene", None)
        bg = None
        if scene is not None:
            from ap_pkg_matfit.ui.chit_model import scene_arrays   # 지연 import(일반 모델 경로 가볍게)
            n, q, _pid = scene_arrays(scene)
            bg = (n, q)
        self.canvas.set_home(*VIEWS["등각"])
        self.canvas.impact_dir = None
        self._set_background_controls(bg is not None)
        self.canvas.set_mesh(preview.nodes, preview.elements, preview.element_part_ids, preview.parts, bg)
        self.info.setText(f"{preview.model_id} · 요소 {len(preview.elements):,} · 외곽면 {len(self.canvas.faces):,}")
        self.view_buttons["등각"].setChecked(True)

    def set_chit(self, nodes, elements, element_part_ids, parts, background, *, label: str,  # noqa: ANN001
                 home: tuple[float, float], impact_dir, back: tuple[float, float] | None = None) -> None:  # noqa: ANN001
        """CHIT 미리보기: 생성 파트(파트별 색) + 고정 시험기 면(회색), 충격 축이 보이는 기본 시점."""
        self.canvas.set_home(*home)
        self.canvas.impact_dir = None if impact_dir is None else np.asarray(impact_dir, dtype=float)
        self._set_background_controls(background is not None)
        if back is not None:
            self.back_view = back
        self.back_button.setVisible(back is not None)
        self.canvas.set_mesh(nodes, elements, element_part_ids, parts, background)
        if impact_dir is not None:
            from ap_pkg_matfit.ui.chit_model import explode_offsets
            self.canvas.set_offsets(explode_offsets(nodes, elements, element_part_ids, impact_dir))
        self.explode_check.setVisible(impact_dir is not None)
        self.canvas.explode = impact_dir is not None and self.explode_check.isChecked()
        self.info.setText(label)
        self.view_buttons["등각"].setChecked(True)

    def set_faces(self, nodes, faces, colors, legend, *, label: str, home: tuple[float, float],  # noqa: ANN001
                  impact_dir=None) -> None:  # noqa: ANN001
        """경계면 직접 표시(시험기만 미리보기 등)."""
        self.canvas.set_home(*home)
        self.canvas.impact_dir = None if impact_dir is None else np.asarray(impact_dir, dtype=float)
        self._set_background_controls(False)
        self.canvas.set_faces(nodes, faces, colors, legend)
        self.info.setText(label)
        self.view_buttons["등각"].setChecked(True)

    def _set_background_controls(self, on: bool) -> None:
        self.explode_check.setVisible(False)
        self.back_button.setVisible(False)
        self.canvas.explode = False
        for c in (self.rig_check, self.focus_check):
            c.setVisible(on)
        if not on:
            self.canvas.show_background = True
            self.canvas.focus = False
        else:
            self.canvas.show_background = self.rig_check.isChecked()
            self.canvas.focus = self.focus_check.isChecked()
