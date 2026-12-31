"""그래픽 위젯: 파이프라인 플로차트, 시험 대 해석 오버레이, 수렴 이력, 파라미터 카드, 스테퍼, KPI 카드 등.

모두 표시 전용이다. 데이터는 `run_data`가 읽어 정리한 값을 받는다.
"""
from __future__ import annotations

import math
import warnings
from typing import Mapping, Sequence

import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QSizePolicy, QToolButton, QToolTip,
                               QVBoxLayout, QWidget)

from ap_pkg_matfit.domain.labels import RAW_CURVE, filtered_curve
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui.run_data import (AWAITING, BLOCKED, CANCELLED, DEMO_TEXT, DONE, FAILED, METRIC_KO, PENDING, RUNNING,
                                       Candidate, FilteredCurves, Kpi, Node, Observation, ParamRow, best_so_far)

# 노드 상태 → (테두리, 배경, 글자, 아이콘)
_NODE_STYLE = {
    PENDING: ("#D1D5DB", "#FFFFFF", "#6B7280", "○"),
    RUNNING: (theme.ACCENT, "#EFF6FF", "#1E40AF", "◐"),
    DONE: ("#16A34A", "#F0FDF4", "#166534", "✓"),
    FAILED: (theme.DANGER, "#FEF2F2", "#991B1B", "✕"),
    BLOCKED: ("#D97706", "#FFFBEB", "#92400E", "!"),
    CANCELLED: ("#9CA3AF", "#F3F4F6", "#4B5563", "■"),
    AWAITING: ("#7C3AED", "#F5F3FF", "#5B21B6", "?"),
}


DEMO_BANNER_TEXT = DEMO_TEXT


def demo_banner() -> QLabel:
    lab = QLabel(f"⚠  {DEMO_BANNER_TEXT}")
    lab.setObjectName("demoBanner")
    lab.setToolTip("시험용 가상 솔버 또는 가상 시험 데이터로 만든 결과입니다. 실제 재료 물성으로 쓰지 마세요.")
    lab.setVisible(False)
    return lab


class ElideBadge(QLabel):
    """상태 배지: 폭이 모자라면 줄마다 끝을 '…'로 줄인다(긴 글이 화면을 옆으로 밀지 않게). `text()` = 전체 글 한 줄, 줄인 글을
    읽을 툴팁은 쓰는 쪽이 정한다."""

    def __init__(self, text: str = "") -> None:
        super().__init__()
        self._set_lines(text, (text,))

    def setText(self, text: str) -> None:  # noqa: N802 (Qt 이름)
        self._set_lines(text, (text,))

    def _set_lines(self, full: str, lines: tuple[str, ...]) -> None:
        self._full, self._lines = full, lines
        QLabel.setText(self, "\n".join(lines))
        self.updateGeometry()
        self._fit()

    def text(self) -> str:
        return self._full

    def displayed(self) -> str:
        """지금 배지에 보이는 글(두 줄이면 줄바꿈, 줄인 줄은 '…')."""
        return QLabel.text(self)

    def _widest(self, text: str) -> int:
        fm = self.fontMetrics()
        return max(fm.horizontalAdvance(line) for line in text.split("\n"))

    def _pad(self) -> int:
        return super().sizeHint().width() - self._widest(QLabel.text(self))

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt 이름)
        s = super().sizeHint()
        return QSize(self._pad() + max(self.fontMetrics().horizontalAdvance(t) for t in self._lines), s.height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt 이름)
        return QSize(self._pad() + self.fontMetrics().horizontalAdvance("✓ ①…"), super().minimumSizeHint().height())

    def _fit(self) -> None:
        fm = self.fontMetrics()
        room = self.width() - self._pad()
        shown = "\n".join(t if fm.horizontalAdvance(t) <= room else fm.elidedText(t, Qt.ElideRight, room)
                          for t in self._lines)
        if shown != QLabel.text(self):
            QLabel.setText(self, shown)

    def resizeEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt 이름)
        super().resizeEvent(event)
        self._fit()


# ---------------------------------------------------------------- 플로차트

class FlowChart(QWidget):
    """LS-OPT 작업 흐름도처럼 상자-화살표로 단계와 상태(색·아이콘·진행 수)를 그린다.

    `Node.column`이 같은 노드(같은 Wave의 병렬 Stage)는 한 열에 세로로 나란히 그리고 점선 틀로 묶는다.
    """

    ROW_H = 58.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.nodes: list[Node] = []
        self.setMinimumHeight(70)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def columns(self) -> list[list[Node]]:
        cols: list[list[Node]] = []
        keys: list[int] = []
        for i, nd in enumerate(self.nodes):
            c = nd.column if nd.column >= 0 else 10_000 + i
            if keys and keys[-1] == c:
                cols[-1].append(nd)
            else:
                keys.append(c)
                cols.append([nd])
        return cols

    def _rows(self) -> int:
        return max((len(c) for c in self.columns()), default=1)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(900, self._height())

    def _height(self) -> int:
        rows = self._rows()
        return 70 if rows <= 1 else int(12 + rows * self.ROW_H + (rows - 1) * 8 + 14)

    def set_nodes(self, nodes: Sequence[Node]) -> None:
        self.nodes = list(nodes)
        h = self._height()
        self.setMinimumHeight(h)
        self.setMaximumHeight(h)
        self.updateGeometry()
        self.update()

    def _box(self, p: QPainter, nd: Node, r: QRectF, base: QFont) -> None:
        border, bg, fg, icon = _NODE_STYLE.get(nd.state, _NODE_STYLE[PENDING])
        x, y, bw, bh = r.x(), r.y(), r.width(), r.height()
        p.setPen(QPen(QColor(border), 2.0 if nd.state in (RUNNING, AWAITING) else 1.2))
        p.setBrush(QColor(bg))
        p.drawRoundedRect(r, 8, 8)
        if nd.planned and nd.state in (RUNNING, DONE, BLOCKED, FAILED):
            frac = max(0.0, min(1.0, nd.done / nd.planned))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#E5E7EB"))
            p.drawRoundedRect(QRectF(x + 10, y + bh - 7, bw - 20, 3), 1.5, 1.5)
            p.setBrush(QColor(border))
            p.drawRoundedRect(QRectF(x + 10, y + bh - 7, (bw - 20) * frac, 3), 1.5, 1.5)
        cx, cy = x + 17, y + 17
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(border))
        p.drawEllipse(QPointF(cx, cy), 9, 9)
        f = QFont(base)
        f.setPointSizeF(8.5)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("white"))
        p.drawText(QRectF(cx - 9, cy - 9, 18, 18), Qt.AlignCenter, icon)
        f.setPointSizeF(9.5)
        p.setFont(f)
        p.setPen(QColor(fg))
        p.drawText(QRectF(x + 31, y + 6, bw - 36, 22), Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(nd.title, Qt.ElideRight, int(bw - 36)))
        f2 = QFont(base)
        f2.setPointSizeF(8)
        p.setFont(f2)
        p.setPen(QColor("#6B7280"))
        sub = nd.subtitle
        if nd.planned:
            sub = f"{nd.done}/{nd.planned} · {sub}" if sub else f"{nd.done}/{nd.planned}"
        p.drawText(QRectF(x + 10, y + 29, bw - 14, 16), Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(sub, Qt.ElideRight, int(bw - 16)))

    def _arrow(self, p: QPainter, x0: float, y0: float, x1: float, y1: float, done: bool) -> None:
        col = QColor("#16A34A" if done else "#9CA3AF")
        p.setPen(QPen(col, 1.6))
        p.setBrush(Qt.NoBrush)
        if abs(y1 - y0) < 0.5:
            p.drawLine(QPointF(x0, y0), QPointF(x1 - 5, y1))
        else:                            # 갈래·합류: 가운데에서 꺾는 선
            xm = (x0 + x1) / 2
            p.drawPolyline(QPolygonF([QPointF(x0, y0), QPointF(xm, y0), QPointF(xm, y1), QPointF(x1 - 5, y1)]))
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawPolygon(QPolygonF([QPointF(x1, y1), QPointF(x1 - 6, y1 - 4), QPointF(x1 - 6, y1 + 4)]))

    def paintEvent(self, _ev) -> None:  # noqa: N802
        cols = self.columns()
        n = len(cols)
        if not n:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        gap = 22.0
        bw = max(70.0, (w - 8 - gap * (n - 1)) / n)
        rows = max(len(c) for c in cols)
        bh = (h - 12.0) if rows <= 1 else self.ROW_H
        base = QFont(self.font())
        rects: list[list[QRectF]] = []
        for i, col in enumerate(cols):
            x = 4 + i * (bw + gap)
            total = len(col) * bh + (len(col) - 1) * 8
            y0 = (h - total) / 2
            rs = [QRectF(x, y0 + k * (bh + 8), bw, bh) for k in range(len(col))]
            rects.append(rs)
            if len(col) > 1:             # 병렬 Wave 틀
                frame = QRectF(x - 3, y0 - 5, bw + 6, total + 10)
                p.setPen(QPen(QColor("#93C5FD"), 1.2, Qt.DashLine))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(frame, 10, 10)
            for nd, r in zip(col, rs):
                self._box(p, nd, r, base)
        for i in range(n - 1):
            done = all(nd.state == DONE for nd in cols[i])
            src, dst = rects[i], rects[i + 1]
            ax0 = src[0].right() + 3
            ax1 = dst[0].left() - 3
            if len(src) == 1:
                for r in dst:
                    self._arrow(p, ax0, src[0].center().y(), ax1, r.center().y(), done)
            else:
                for k, r in enumerate(src):
                    self._arrow(p, ax0, r.center().y(), ax1, dst[min(k, len(dst) - 1)].center().y(), done)
        p.end()


# ---------------------------------------------------------------- matplotlib 공용

# 숨은 탭의 캔버스는 크기가 0이라 constrained layout 경고가 난다(표시되면 다시 그린다).
warnings.filterwarnings("ignore", message="constrained_layout not applied")


def make_canvas(w: float = 5.0, h: float = 3.0):
    theme.configure_matplotlib()
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
    from matplotlib.figure import Figure

    fig = Figure(figsize=(w, h), layout="constrained")
    canvas = FigureCanvasQTAgg(fig)
    canvas.setMinimumHeight(140)
    canvas.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
    return canvas, fig


def empty_axes(ax, text: str) -> None:
    ax.text(0.5, 0.5, text, ha="center", va="center", color=theme.TEXT_FAINT, fontsize=9, transform=ax.transAxes)
    ax.set_axis_off()


_X_LABEL = {"displacement": "변위", "time": "시간"}


UNTIL_TEXT, UNTIL_COLOR = "여기까지 맞춤", "#7C3AED"          # 견준 마지막 변위의 점선(리포트와 같은 말·색)


class OverlayChart(QWidget):
    """시험 vs 해석 오버레이: 관측 밴드(회색 음영)+평균(점선), 후보 곡선(옅은 선), 최적(굵은 강조색), 선택 후보."""

    def __init__(self, title: str = "시험·해석 곡선 겹쳐 보기", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = title
        self.case_combo = QComboBox()
        self.case_combo.setMinimumWidth(120)
        self.canvas, self.figure = make_canvas()
        self._above: list[tuple] = []                             # 그림 위에 둔 범례의 (선, 이름)
        self.canvas.mpl_connect("resize_event", lambda _e: self._fit_legend())
        head = QHBoxLayout()
        self.head = head
        t = QLabel(title)
        t.setObjectName("cardTitle")
        head.addWidget(t)
        head.addStretch(1)
        lab = QLabel("케이스")
        theme.picker(lab, self.case_combo)              # 단계 고르기와 같은 모양(큰 굵은 글자·강조색)
        head.addWidget(lab)
        head.addWidget(self.case_combo)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addLayout(head)
        lay.addWidget(self.canvas, 1)
        self.draw(None, {}, None, None)

    def set_cases(self, cases: Sequence[str]) -> None:
        cur = self.case_combo.currentText()
        names = ", ".join(list(cases)[:6]) + (" …" if len(cases) > 6 else "")
        self.case_combo.setToolTip(f"이 단계의 케이스 {len(cases)}개: {names}" if len(cases) > 1 else "")
        if [self.case_combo.itemText(i) for i in range(self.case_combo.count())] == list(cases):
            return
        self.case_combo.blockSignals(True)
        self.case_combo.clear()
        self.case_combo.addItems(list(cases))
        if cur in cases:
            self.case_combo.setCurrentText(cur)
        self.case_combo.blockSignals(False)

    def case(self) -> str:
        return self.case_combo.currentText()

    def draw(self, obs: Observation | None, curves: Mapping[str, tuple[np.ndarray, np.ndarray]],
             best_id: str | None, selected_id: str | None, empty: str = "곡선 데이터가 아직 없습니다.",
             running: Sequence[str] = (), note: str = "", filtered: FilteredCurves | None = None, scored: bool = True,
             until: float | None = None) -> None:
        """`running`: 아직 loss가 없는(다른 케이스 해석 중인) 후보 id. 끝난 케이스 곡선을 보라 점선으로 먼저 그린다.
        `note`: 그림 왼쪽 위 안내 글(예: F–t 시작점 정렬 이동량·종료 시간 부족 경고).
        `filtered`: 떨림을 거른 뒤 견주는 단계의 곡선. 있으면 이것을 굵게 그리고 거르지 않은 시험·최적·선택 곡선은 옅고 가늘게 깐다. 곡선이
        많고 꼭대기가 시작에 몰려 있으므로 범례와 안내 글은 그림 위에 둔다.
        `scored`: 합격 판정에 쓰는 케이스인가(범례의 말).
        `until`: 견준 마지막 x(파손 전까지만 맞추는 단계, `run_data.compare_until`). 그 자리에 점선과 '여기까지 맞춤'을 그린다."""
        fig = self.figure
        fig.clear()
        self._above = []
        self.canvas.setToolTip("")
        ax = fig.add_subplot(111)
        if obs is None and not curves:
            empty_axes(ax, empty)
            self.canvas.draw_idle()
            return
        theme.style_axes(ax, grid_axis="both")
        used, thin = "", []                                       # 거른 곡선의 범례에 덧붙이는 말, 거르지 않은 곡선의 선
        if filtered is not None and obs is not None:
            used = "(판정)" if scored else "(지표)"
            curves = filtered.simulated
            self.canvas.setToolTip(f"굵은 선은 {filtered_curve(filtered.lowpass_hz, scored)}, 옅은 선은 {RAW_CURVE}입니다.")
            if np.any(obs.hi > obs.lo):
                ax.fill_between(obs.x, obs.lo, obs.hi, color="#9CA3AF", alpha=0.2, linewidth=0, label="시험 범위")
            faint = {"linewidth": 0.8, "alpha": 0.75}
            thin += ax.plot(*filtered.raw_test, color="#9CA3AF", **faint)
            for cid, color in ((selected_id, "#FCD34D"), (best_id, "#93C5FD")):
                if cid in filtered.raw_simulated and not (color == "#FCD34D" and cid == best_id):
                    thin += ax.plot(*filtered.raw_simulated[cid], color=color, **faint)
            ax.plot(*filtered.test, color="#4B5563", linestyle=(0, (4, 3)), linewidth=2.2, label=f"시험{used}", zorder=4)
        elif obs is not None:
            ax.fill_between(obs.x, obs.lo, obs.hi, color="#9CA3AF", alpha=0.28, linewidth=0, label="시험 범위(최소–최대)")
            ax.plot(obs.x, obs.mean, color="#4B5563", linestyle=(0, (4, 3)), linewidth=1.6, label="시험 평균")
        first = first_run = True
        for cid, (x, y) in sorted(curves.items()):
            if cid in (best_id, selected_id):
                continue
            if cid in running:
                ax.plot(x, y, color="#7C3AED", linewidth=1.3, linestyle=(0, (5, 2)),
                        label="해석 중 후보(끝난 케이스)" if first_run else None)
                first_run = False
                continue
            ax.plot(x, y, color="#93C5FD", linewidth=0.9, alpha=0.75, label="후보 해석" if first else None)
            first = False
        if selected_id and selected_id in curves and selected_id != best_id:
            x, y = curves[selected_id]
            ax.plot(x, y, color="#F59E0B", linewidth=2.2, label=f"선택 {selected_id}{used}")
        if best_id and best_id in curves:
            x, y = curves[best_id]
            ax.plot(x, y, color=theme.ACCENT, linewidth=2.4, label=f"최적 {best_id}{used}")
        if obs is not None:
            ax.set_xlabel(f"{_X_LABEL.get(obs.x_kind, obs.x_kind)} [{obs.x_unit}]")
            ax.set_ylabel(f"하중 [{obs.y_unit}]")
        if until is not None:
            self._mark_until(ax, until)
        if thin:
            self._legend_above(ax, tuple(thin), used, note)
            self.canvas.draw_idle()
            return
        ax.legend(loc="best")
        if note:              # 왼쪽 위: 충격 펄스는 초반 하중이 낮아 비어 있는 자리
            ax.text(0.01, 0.98, note, transform=ax.transAxes, ha="left", va="top", fontsize=8,
                    color=theme.DANGER if "⚠" in note else "#4B5563",
                    bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.8, "pad": 2})
        self.canvas.draw_idle()

    @staticmethod
    def _mark_until(ax, until: float) -> None:
        """견준 마지막 x에 점선과 글. 글은 곡선 아래의 빈 자리(점선 왼쪽)에 두고, 점선이 왼쪽 끝에 가까우면 오른쪽에 둔다."""
        lo, hi = ax.get_xlim()
        left = until - lo > 0.3 * (hi - lo)
        ax.axvline(until, color=UNTIL_COLOR, linewidth=1.3, linestyle=(0, (4, 3)), zorder=1.5)
        ax.annotate(UNTIL_TEXT, (until, 0.02), xycoords=ax.get_xaxis_transform(), xytext=(-5 if left else 5, 0),
                    textcoords="offset points", ha="right" if left else "left", va="bottom", fontsize=8, color=UNTIL_COLOR)

    def _legend_above(self, ax, thin: tuple, used: str, note: str) -> None:
        """그림 위에 범례와 그 아래 안내 글. 굵은 선부터 적고 거르지 않은 곡선은 하나로 묶는다."""
        items = sorted(zip(*ax.get_legend_handles_labels()), key=lambda it: (not it[1].startswith("시험("), used not in it[1]))
        self._above = [*items, (thin, "거르지 않음")]
        self._fit_legend()
        if note:
            ax.set_title(note, fontsize=8, fontweight="normal", color=theme.DANGER if "⚠" in note else "#4B5563", wrap=True)

    def _fit_legend(self) -> None:
        """그림 위의 범례를 폭에 드는 만큼 한 줄에 놓는다(창의 크기가 바뀌어도 다시)."""
        from matplotlib.legend_handler import HandlerTuple
        fig = self.figure
        for columns in range(len(self._above), 0, -1):
            for old in list(fig.legends):
                old.remove()
            legend = fig.legend(*zip(*self._above), loc="outside upper left", ncols=columns, handlelength=2.0, handletextpad=0.5,
                                columnspacing=1.0, borderaxespad=0.2, borderpad=0.2,
                                handler_map={tuple: HandlerTuple(ndivide=None, pad=0.2)})
            if legend.get_window_extent().width <= fig.bbox.width:
                break


class ConvergenceChart(QWidget):
    """수렴 이력: 평가 번호 대 loss 점 + best-so-far 계단선. 점을 클릭하면 `candidate_picked`."""

    candidate_picked = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.canvas, self.figure = make_canvas()
        self._ids: list[str] = []
        t = QLabel("수렴 이력")
        t.setObjectName("cardTitle")
        hint = QLabel("점을 누르면 시험·해석 곡선 겹쳐 보기에서 그 후보가 강조됩니다")
        theme.muted(hint)
        hint.setWordWrap(True)                  # 1280 폭 가로 스크롤 방지: 좁으면 두 줄
        hint.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        head = QHBoxLayout()
        head.addWidget(t)
        head.addWidget(hint, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addLayout(head)
        lay.addWidget(self.canvas, 1)
        self.canvas.mpl_connect("pick_event", self._on_pick)
        self.draw([], None, None)

    def _on_pick(self, event) -> None:
        idx = getattr(event, "ind", None)
        if idx is not None and len(idx) and int(idx[0]) < len(self._ids):
            self.candidate_picked.emit(self._ids[int(idx[0])])

    def draw(self, cands: Sequence[Candidate], best_id: str | None, selected_id: str | None) -> None:
        fig = self.figure
        fig.clear()
        ax = fig.add_subplot(111)
        self._ids = [c.candidate_id for c in cands]
        if not cands:
            empty_axes(ax, "후보 시도가 끝나면\n목적함수 값 이력이 표시됩니다.")
            self.canvas.draw_idle()
            return
        theme.style_axes(ax, grid_axis="both")
        xs = np.arange(1, len(cands) + 1)
        ys = np.array([c.loss for c in cands])
        colors = ["#2563EB" if c.candidate_id == best_id else ("#F59E0B" if c.candidate_id == selected_id
                                                                 else "#93C5FD") for c in cands]
        sizes = [70 if c.candidate_id in (best_id, selected_id) else 34 for c in cands]
        ax.step(xs, best_so_far(ys.tolist()), where="post", color=theme.ACCENT, linewidth=2.0, label="현재 최적값")
        ax.scatter(xs, ys, c=colors, s=sizes, edgecolors="white", linewidths=0.8, zorder=3, picker=6,
                   label="목적함수 값")
        ax.set_xlabel("시도 번호")
        ax.set_ylabel("목적함수 값")
        finite = ys[np.isfinite(ys)]
        if finite.size and finite.min() > 0 and finite.max() / finite.min() > 30:
            ax.set_yscale("log")
        ax.set_xticks(xs if len(xs) <= 16 else xs[:: max(1, len(xs) // 8)])
        ax.legend(loc="best")
        self.canvas.draw_idle()


# ---------------------------------------------------------------- 파라미터 카드

def _fmt(v: float) -> str:
    if not math.isfinite(v):
        return "-"
    return f"{v:,.0f}" if abs(v) >= 1000 else f"{v:.4g}"


# 물리 타당성 등급 표시(단계 22 K1 §5.7): 등급 → (글, 색). 주의 호박, 한계에 붙음 주황, 비물리 빨강.
GRADE_MARKS: dict[str, tuple[str, str]] = {"caution": ("주의", "#D97706"), "at_limit": ("한계에 닿음", "#EA580C"),
                                           "unphysical": ("물리적으로 불가능", "#DC2626")}


class ParamCard(QWidget):
    """현재 최적 파라미터: 값·단위·탐색 범위 내 위치 미니 바. 경계(1% 이내)에 붙으면 '범위 경계' 배지.
    물리 타당성 등급(`ParamRow.grade`)이 있으면 그 줄을 등급 색 테두리로 감싸고 키 옆에 "주의"·"한계에 닿음"·"물리적으로 불가능",
    줄 툴팁에 범위·한계·출처(`grade_tip`). 범위 경계 배지는 그대로(분류 안 된 재료에도).

    실행 중이면 최적화기의 현재 탐색 상자를 바 위 옅은 띠로, 지금 해석 중인 후보 값을 보라 눈금으로 함께 그린다.
    반영된 후보가 아직 없으면(첫 해석 중) 해석 중 후보 값을 보여 준다."""

    ROW_H = 40

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.rows: list[ParamRow] = []
        self.candidate_id: str | None = None
        self.title = QLabel("현재 최적 파라미터")
        self.title.setObjectName("cardTitle")
        self.cand_label = QLabel("-")
        theme.muted(self.cand_label)
        self.boundary_badge = QLabel("범위 경계")
        theme.set_badge(self.boundary_badge, "warning")
        self.boundary_badge.setVisible(False)
        self.boundary_badge.setToolTip("최적값이 탐색한 범위(계획 범위 + 현재 탐색 범위 + 실제로 해석한 점) 경계의 1% 이내입니다. "
                                       "범위를 넓혀 다시 확인하세요.")
        self.progress_label = QLabel("")
        theme.muted(self.progress_label)
        self.progress_label.setVisible(False)
        head = QHBoxLayout()
        head.addWidget(self.title)
        head.addWidget(self.boundary_badge)
        head.addStretch(1)
        head.addWidget(self.cand_label)
        self._body = _ParamRows(self)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addLayout(head)
        lay.addWidget(self.progress_label)
        lay.addWidget(self._body)

    def set_rows(self, rows: Sequence[ParamRow], candidate_id: str | None) -> None:
        self.rows = list(rows)
        self.candidate_id = candidate_id
        self.cand_label.setText(f"후보 {candidate_id}" if candidate_id else "-")
        self.boundary_badge.setVisible(any(r.at_bound for r in self.rows))
        self._body.setFixedHeight(max(1, len(self.rows)) * self.ROW_H + 4)
        self._body.update()

    def grade_marks(self) -> list[tuple[str, str]]:
        """(키, 등급 글) — 등급이 있는 줄만(시험·자동화용)."""
        return [(r.key, GRADE_MARKS[r.grade][0]) for r in self.rows if r.grade in GRADE_MARKS]

    def set_progress(self, used: int, budget: int, running: Sequence[str], queued: int = 0) -> None:
        """진행 줄: 평가 n/N회 · 해석 중 후보 · 대기 후보 수(동시 해석 칸을 기다림). 실행이 없으면 숨긴다."""
        parts = []
        if budget:
            parts.append(f"시도 {used}/{budget}회")
        if running:
            ids = list(running)
            parts.append("해석 중 " + (", ".join(ids) if len(ids) <= 3 else f"{ids[0]}–{ids[-1]} ({len(ids)}개)"))
        if queued:
            parts.append(f"대기 {queued}개")
        self.progress_label.setText(" · ".join(parts))
        self.progress_label.setVisible(bool(parts))


class _ParamRows(QWidget):
    def __init__(self, owner: ParamCard) -> None:
        super().__init__(owner)
        self.owner = owner
        self.setFixedHeight(48)

    def event(self, ev) -> bool:  # noqa: ANN001
        if ev.type() == QEvent.ToolTip:                     # 줄 툴팁: 물리 타당성 범위·한계·출처
            i = int(ev.pos().y() // ParamCard.ROW_H)
            rows = self.owner.rows
            tip = rows[i].grade_tip if 0 <= i < len(rows) else ""
            if tip:
                QToolTip.showText(ev.globalPos(), tip, self)
            else:
                QToolTip.hideText()
                ev.ignore()
            return True
        return super().event(ev)

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rows = self.owner.rows
        w = self.width()
        if not rows:
            p.setPen(QColor(theme.TEXT_FAINT))
            p.drawText(self.rect(), Qt.AlignCenter, "아직 시도한 후보가 없습니다.")
            p.end()
            return
        base = QFont(self.font())
        run_col = QColor("#7C3AED")
        for i, r in enumerate(rows):
            y = i * ParamCard.ROW_H + 2
            mark = GRADE_MARKS.get(r.grade)
            if mark is not None:                             # 물리 타당성 등급: 줄 테두리 + 키 옆 글
                p.setPen(QPen(QColor(mark[1]), 1.5))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(QRectF(0.75, y - 1.25, w - 1.5, ParamCard.ROW_H - 3), 4, 4)
            f = QFont(base)
            f.setPointSizeF(9)
            p.setFont(f)
            p.setPen(QColor("#374151"))
            p.drawText(QRectF(0, y, w * 0.5, 18), Qt.AlignLeft | Qt.AlignVCenter, r.key)
            if mark is not None:
                fm = QFontMetricsF(f)
                kx = min(fm.horizontalAdvance(r.key) + 8, w * 0.45)
                f3 = QFont(f)
                f3.setBold(True)
                p.setFont(f3)
                p.setPen(QColor(mark[1]))
                p.drawText(QRectF(kx, y, w * 0.4, 18), Qt.AlignLeft | Qt.AlignVCenter, mark[0])
            f.setBold(True)
            f.setPointSizeF(10)
            p.setFont(f)
            p.setPen(run_col if r.evaluating else QColor(theme.TEXT))
            text = f"{_fmt(r.value)} {r.unit}".strip()
            p.drawText(QRectF(w * 0.4, y, w * 0.6, 18), Qt.AlignRight | Qt.AlignVCenter,
                       f"해석 중 {text}" if r.evaluating else text)
            frac = r.fraction
            by = y + 25
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#E5E7EB"))
            p.drawRoundedRect(QRectF(0, by, w, 5), 2.5, 2.5)
            if frac is not None:
                if r.box is not None:                       # 현재 탐색 상자(옅은 띠)
                    fa, fb = r.frac(r.box[0]), r.frac(r.box[1])
                    a = min(max(fa if fa is not None else 0.0, 0.0), 1.0)
                    b = min(max(fb if fb is not None else 1.0, 0.0), 1.0)
                    p.setBrush(QColor("#BFDBFE"))
                    p.drawRoundedRect(QRectF(w * a, by - 1, max(3.0, w * (b - a)), 7), 3, 3)
                col = run_col if r.evaluating else QColor("#D97706" if r.at_bound else theme.ACCENT)
                if not r.evaluating:
                    p.setBrush(col)
                    p.drawRoundedRect(QRectF(0, by, max(5.0, w * min(max(frac, 0.0), 1.0)), 5), 2.5, 2.5)
                p.setPen(QPen(run_col, 2))
                for v in r.pending:                          # 해석 중 후보 값(보라 눈금)
                    pf = r.frac(v)
                    if pf is not None:
                        px = min(max(w * min(max(pf, 0.0), 1.0), 2), w - 2)
                        p.drawLine(QPointF(px, by - 4), QPointF(px, by + 9))
                mx = w * min(max(frac, 0.0), 1.0)
                p.setBrush(QColor("white"))
                p.setPen(QPen(col, 2))
                p.drawEllipse(QPointF(min(max(mx, 6), w - 6), by + 2.5), 5, 5)
                f2 = QFont(base)
                f2.setPointSizeF(7.5)
                p.setFont(f2)
                p.setPen(QColor(theme.TEXT_FAINT))
                p.drawText(QRectF(0, by + 6, w / 2, 12), Qt.AlignLeft, _fmt(r.lower or 0.0))
                p.drawText(QRectF(w / 2, by + 6, w / 2, 12), Qt.AlignRight, _fmt(r.upper or 0.0))
            else:
                f2 = QFont(base)
                f2.setPointSizeF(7.5)
                p.setFont(f2)
                p.setPen(QColor(theme.TEXT_FAINT))
                p.drawText(QRectF(0, by + 6, w, 12), Qt.AlignLeft, "고정값(탐색 범위 없음)")
        p.end()


# ---------------------------------------------------------------- 접이식 패널

class Collapsible(QWidget):
    def __init__(self, title: str, body: QWidget, expanded: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.body = body
        self._title = title
        self.toggle_btn = QToolButton()
        self.toggle_btn.setObjectName("collapseToggle")
        self.toggle_btn.setCheckable(True)
        self.toggle_btn.setChecked(expanded)
        self.toggle_btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.toggle_btn.toggled.connect(self.set_expanded)
        self.extra = QHBoxLayout()
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.addWidget(self.toggle_btn)
        head.addStretch(1)
        head.addLayout(self.extra)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addLayout(head)
        lay.addWidget(body, 1)
        self.set_expanded(expanded)

    def set_title(self, title: str) -> None:
        self._title = title
        self.set_expanded(self.toggle_btn.isChecked())

    def set_expanded(self, on: bool) -> None:
        self.body.setVisible(on)
        self.toggle_btn.setText(f"{'▾' if on else '▸'}  {self._title}")
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding if on else QSizePolicy.Fixed)


# ---------------------------------------------------------------- 스테퍼·KPI

class Stepper(QWidget):
    """승인 상태 스테퍼: 검토 → 승인 → 발행. state: 각 단계 'done'·'current'·'todo'·'failed'."""

    def __init__(self, steps: Sequence[str] = ("검토", "승인", "내보내기"), parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.steps = list(steps)
        self.states = ["todo"] * len(self.steps)
        self.setFixedHeight(54)

    def set_states(self, states: Sequence[str]) -> None:
        self.states = list(states)
        self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        n = len(self.steps)
        w = self.width()
        seg = w / n
        cy = 16
        cols = {"done": "#16A34A", "current": theme.ACCENT, "todo": "#D1D5DB", "failed": theme.DANGER,
                "held": "#D97706"}
        for i in range(n - 1):
            x0, x1 = seg * i + seg / 2 + 13, seg * (i + 1) + seg / 2 - 13
            p.setPen(QPen(QColor("#16A34A" if self.states[i] == "done" else "#E5E7EB"), 2))
            p.drawLine(QPointF(x0, cy), QPointF(x1, cy))
        f = QFont(self.font())
        for i, (name, st) in enumerate(zip(self.steps, self.states)):
            cx = seg * i + seg / 2
            col = QColor(cols.get(st, "#D1D5DB"))
            p.setPen(QPen(col, 2))
            p.setBrush(col if st in ("done", "current", "failed", "held") else QColor("white"))
            p.drawEllipse(QPointF(cx, cy), 11, 11)
            f.setBold(True)
            f.setPointSizeF(8.5)
            p.setFont(f)
            p.setPen(QColor("white") if st != "todo" else QColor("#9CA3AF"))
            icon = {"done": "✓", "failed": "✕", "held": "‖"}.get(st, str(i + 1))
            p.drawText(QRectF(cx - 11, cy - 11, 22, 22), Qt.AlignCenter, icon)
            f.setBold(st == "current")
            f.setPointSizeF(9)
            p.setFont(f)
            p.setPen(QColor(theme.TEXT if st != "todo" else theme.TEXT_MUTED))
            p.drawText(QRectF(cx - seg / 2, cy + 14, seg, 18), Qt.AlignHCenter | Qt.AlignTop, name)
        p.end()


class KpiCard(QFrame):
    """지표 카드: 이름, 시험 → 해석 값, 오차 % 배지(5% 이하 녹색·10% 이하 주황·초과 빨강, 점수에 안 들어간 지표는 회색 "참고",
    견주지 않은 지표는 오차 없이 "참고")."""

    def __init__(self, metric: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("kpiCard")
        self.metric_key = metric
        self.name = QLabel(METRIC_KO.get(metric, metric))
        self.name.setObjectName("kpiName")
        self.value = QLabel("-")
        self.value.setObjectName("kpiValue")
        self.sub = QLabel("")
        theme.muted(self.sub)
        self._sub_text, self._case = "", ""
        self.badge = QLabel("-")
        theme.set_badge(self.badge, "neutral")
        top = QHBoxLayout()
        top.addWidget(self.name)
        top.addStretch(1)
        top.addWidget(self.badge)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(2)
        lay.addLayout(top)
        lay.addWidget(self.value)
        lay.addWidget(self.sub)

    def _set_sub(self, text: str, case_id: str = "") -> None:
        """시험값 줄. 케이스 이름이 길면 가운데를 줄인다: 카드의 최소 폭이 이름을 따라 늘어 화면이 옆으로 넘치지 않게."""
        self._sub_text, self._case = text, case_id
        self.sub.setMinimumWidth(1 if case_id else 0)
        self._fit_sub()

    def _fit_sub(self) -> None:
        full = self._sub_text + (f" · {self._case}" if self._case else "")
        room = self.contentsRect().width() - self.layout().contentsMargins().left() - self.layout().contentsMargins().right()
        fm = self.sub.fontMetrics()
        if self._case and fm.horizontalAdvance(full) > room:
            head = f"{self._sub_text} · "
            self.sub.setText(head + fm.elidedText(self._case, Qt.ElideMiddle, max(room - fm.horizontalAdvance(head), 0)))
            self.sub.setToolTip(self._case)
        else:
            self.sub.setText(full)
            self.sub.setToolTip("")

    def resizeEvent(self, event) -> None:  # noqa: N802, ANN001 (Qt 이름)
        super().resizeEvent(event)
        self._fit_sub()

    def set_kpi(self, k: Kpi | None) -> None:
        self.setToolTip(k.detail if k is not None else "")
        self.name.setText(k.label if k is not None and k.label else METRIC_KO.get(self.metric_key, self.metric_key))
        if k is None or not math.isfinite(k.simulated):
            self.value.setText("-")
            self._set_sub("데이터 없음" if k is None or k.compared else "견주지 않음")
            self.badge.setText("-")
            theme.set_badge(self.badge, "neutral")
            return
        self.value.setText(f"{k.simulated:.4g} {k.unit}")
        self._set_sub(f"시험 {k.observed:.4g} {k.unit}", k.case_id)
        if not k.compared:
            self.badge.setText("참고")               # 카드 폭이 늘지 않게 짧게. 까닭은 툴팁에
            self.badge.setToolTip("견주지 않은 지표입니다. 이 단계는 첫 파손 전까지의 곡선만 맞추므로, 점수와 합격 판정에 쓰지 않습니다.")
            theme.set_badge(self.badge, "neutral")
            return
        err = f"{k.error_pct:.1f}%" if math.isfinite(k.error_pct) else "-"
        self.badge.setText(f"참고 {err}" if k.reference else err)
        self.badge.setToolTip("최적화 점수에는 넣지 않고 참고로만 보는 지표입니다." if k.reference else "")
        theme.set_badge(self.badge, k.level)


def legend_swatches(items: Sequence[tuple[str, str]]) -> QWidget:
    """작은 색 견본 + 이름 범례."""
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(10)
    for name, color in items:
        sw = QLabel()
        sw.setFixedSize(12, 12)
        sw.setStyleSheet(f"background:{color};border-radius:3px;")
        lab = QLabel(name)
        theme.muted(lab)
        lay.addWidget(sw)
        lay.addWidget(lab)
    lay.addStretch(1)
    return w


def check_icon(ok: bool | None) -> QLabel:
    lab = QLabel("✓" if ok else ("✕" if ok is False else "–"))
    lab.setAlignment(Qt.AlignCenter)
    lab.setFixedSize(26, 26)
    kind = "success" if ok else ("danger" if ok is False else "neutral")
    bg, fg, _ = theme.BADGES[kind]
    lab.setStyleSheet(f"background:{bg};color:{fg};border-radius:13px;font-weight:700;")
    return lab


__all__ = ["FlowChart", "OverlayChart", "ConvergenceChart", "ParamCard", "Collapsible", "Stepper", "KpiCard",
           "ElideBadge", "demo_banner", "make_canvas", "empty_axes", "legend_swatches", "check_icon"]
