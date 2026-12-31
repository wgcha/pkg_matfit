"""반복 시험 산포 분석 패널(3번 시험 데이터 탭 안): 선택 케이스의 반복 곡선으로 분포 맞춤·±kσ 대표 커브 미리보기,
[대표 케이스 만들기]로 저장·`<케이스>_lo3s·_p50·_hi3s` 케이스 생성(계약 stage10-scatter.md).

미리보기는 domain `analyze_scatter`를 직접 불러 디스크에 쓰지 않는다. 저장은 버튼을 누를 때만 `ScatterService`가 한다.
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QSplitter,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ap_pkg_matfit.domain.scatter import (
    FEATURES, SIGMA_DEFAULT, SIGMA_RANGE, ScatterResult, ScatterSpec, analyze_scatter,
)
from ap_pkg_matfit.ui import theme
from ap_pkg_matfit.ui._app import AppLike
from ap_pkg_matfit.ui.view_models import describe_error
from ap_pkg_matfit.ui.widgets import empty_axes, make_canvas

FEATURE_KO = {"peak_load": "최대하중 [N]", "peak_x": "최대하중 위치", "end_x": "끝 위치",
              "stiffness": "초기강성 [N/mm]", "energy": "에너지"}
FAMILY_KO = {None: "자동(가장 잘 맞는 분포)", "normal": "정규", "lognormal": "로그정규", "weibull": "Weibull", "constant": "상수"}
REP_COLORS = ("#2563EB", "#111827", "#DC2626")      # 하한·중앙·상한(3개 넘으면 순환)
CLOUD_COLOR = "#CBD5E1"
MAX_CLOUD = 300                                       # 곡선 무리 표시 상한(200회 시험 전부 그림)


class SigmaSpin(QDoubleSpinBox):
    """하한·상한 대표 커브의 시그마 칸. "±3 σ"처럼 뒤의 0 없이 보인다."""

    def __init__(self) -> None:
        super().__init__()
        self.setRange(*SIGMA_RANGE)
        self.setDecimals(3)
        self.setSingleStep(0.5)
        self.setPrefix("±")
        self.setSuffix(" σ")
        self.setKeyboardTracking(False)
        self.setValue(SIGMA_DEFAULT)
        self.setMinimumWidth(self.fontMetrics().horizontalAdvance("±1.645 σ") + 44)       # 소수 셋째 자리까지 보이게

    def textFromValue(self, v: float) -> str:  # noqa: N802 (Qt 이름)
        return f"{v:g}"


def draw_scatter(fig, curves, result: ScatterResult | None, feature: str = "peak_load", message: str = "") -> None:
    """왼쪽: 곡선 무리 + 대표 커브, 오른쪽: 특징량 히스토그램 + 맞춘 분포 + 대표 값 선."""
    fig.clear()
    ax1 = fig.add_subplot(121)
    ax2 = fig.add_subplot(122)
    if result is None:
        empty_axes(ax1, message or "반복 곡선이 3개 이상인 케이스를 고르세요.")
        empty_axes(ax2, "")
        return
    keep = set(result.replicates)
    shown = [c for c in curves if c.label in keep][:MAX_CLOUD]
    for i, c in enumerate(shown):
        ax1.plot(c.x, c.y, "-", color=CLOUD_COLOR, linewidth=0.6, label=f"시험 {len(keep)}개" if i == 0 else None)
    for i, rep in enumerate(result.representatives):
        ax1.plot(rep.curve.x, rep.curve.y, "-", color=REP_COLORS[i % len(REP_COLORS)], linewidth=2.0,
                 label=rep.label)
    theme.style_axes(ax1, grid_axis="both")
    ax1.set_xlabel("변위 [mm]" if result.x_kind.value == "displacement" else "시간 [s]")
    ax1.set_ylabel("하중 [N]")
    ax1.set_title("곡선 무리와 대표 커브")
    ax1.legend(loc="upper left", fontsize=7, framealpha=0.85, frameon=True)

    ff = result.fit(feature) or result.fit("peak_load")
    v = np.asarray(ff.values)
    ax2.hist(v, bins=max(5, min(40, int(np.sqrt(v.size)) + 1)), density=True, color="#93C5FD", edgecolor="white")
    marks = [ff.at(rep.level) for rep in result.representatives]
    if ff.best.family != "constant":
        lo, hi = min(v.min(), *marks), max(v.max(), *marks)          # ±3σ 선은 시험 범위 밖에 있을 수 있다
        grid = np.linspace(lo - 0.1 * (hi - lo), hi + 0.1 * (hi - lo), 200)
        ax2.plot(grid, ff.best.pdf(grid), "-", color="#1E3A8A", linewidth=1.8,
                 label=f"{FAMILY_KO[ff.best.family]} (KS p={ff.best.ks_p:.2f})")
    for i, (rep, x) in enumerate(zip(result.representatives, marks)):
        ax2.axvline(x, color=REP_COLORS[i % len(REP_COLORS)], linestyle="--", linewidth=1.2, label=rep.label)
    for k, j in enumerate(ff.outliers):
        ax2.axvline(v[j], color="#F59E0B", linewidth=0.8, label="이상치" if k == 0 else None)
    theme.style_axes(ax2, grid_axis="y")
    ax2.set_xlabel(FEATURE_KO.get(ff.name, ff.name))
    ax2.set_ylabel("확률밀도")
    ax2.set_title(f"{FEATURE_KO.get(ff.name, ff.name)} 분포 (n={v.size})")
    ax2.legend(loc="upper right", fontsize=7, framealpha=0.85, frameon=True)


class ScatterPanel(QWidget):
    cases_created = Signal(str)          # 첫 대표 케이스 ID

    def __init__(self, app: AppLike, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._app = app
        self._case: str | None = None
        self._curves: tuple = ()
        self.result: ScatterResult | None = None
        self._spec: ScatterSpec | None = None

        self.sigma = SigmaSpin()
        self.sigma.setToolTip("하한·상한 대표 커브를 만들 시그마 값. 정규 분포면 평균 ± 시그마 × 표준편차, "
                              "로그정규·Weibull이면 같은 확률의 값(±3σ = 0.135 %·99.865 %)")
        self.family = QComboBox()
        for k in (None, "normal", "lognormal", "weibull"):
            self.family.addItem(FAMILY_KO[k], k)
        self.exclude_outliers = QCheckBox("최대하중 이상치 제외")
        self.exclude_outliers.setToolTip("robust z(MAD) > 3.5 인 시편을 분석에서 뺍니다.")
        self.feature = QComboBox()
        for k in FEATURES:
            self.feature.addItem(FEATURE_KO[k], k)
        self.make_btn = QPushButton("대표 케이스 만들기")
        self.make_btn.setToolTip("분석을 저장하고 하한·중앙·상한 케이스(±3σ면 <케이스>_lo3s·_p50·_hi3s)를 만듭니다(있으면 갱신). "
                                 "각 케이스를 피팅하면 물성카드가 한 장씩 나옵니다.")
        theme.set_role("primary", self.make_btn)
        self.make_btn.setEnabled(False)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        theme.muted(self.message)
        self.table = theme.Table(["곡선 지표", "분포", "평균", "CoV [%]", "하한 / 중앙 / 상한", "KS p", "이상치"],
                                 "분석 결과가 없습니다.")
        self.canvas, self.figure = make_canvas(8, 3.6)
        draw_scatter(self.figure, (), None)

        top = QHBoxLayout()
        top.setSpacing(8)
        for lab, w in (("시그마", self.sigma), ("분포", self.family)):
            top.addWidget(QLabel(lab))
            top.addWidget(w)
        top.addWidget(self.exclude_outliers)
        top.addStretch(1)
        top.addWidget(QLabel("히스토그램"))
        top.addWidget(self.feature)
        top.addWidget(self.make_btn)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addLayout(top)
        lay.addWidget(self.summary)
        split = QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(self.canvas)
        split.addWidget(self.table)
        split.setSizes([360, 180])
        lay.addWidget(split, 1)
        lay.addWidget(self.message)

        self.sigma.valueChanged.connect(lambda _v: self.analyze())
        self.family.activated.connect(lambda _i: self.analyze())
        self.exclude_outliers.toggled.connect(lambda _b: self.analyze())
        self.feature.activated.connect(lambda _i: self._redraw())
        self.make_btn.clicked.connect(self.make_cases)

    # ---------------------------------------------------------------- 상태
    @property
    def case_id(self) -> str | None:
        """분석 중인 원본 케이스 ID."""
        return self._case

    def set_case(self, case_id: str | None) -> None:
        self._case = case_id
        self._curves = ()
        if case_id:
            try:
                self._curves = tuple(self._app.project_service.dataset_curves(case_id))
            except Exception:  # noqa: BLE001 - 데이터셋 없음 = 빈 상태
                self._curves = ()
        self.analyze()

    def spec(self) -> ScatterSpec:
        """마지막 분석에 쓴 조건(이상치 제외 반영). 분석 전이면 화면 값."""
        return self._spec or ScatterSpec(sigma=self.sigma.value(), family=self.family.currentData())

    def analyze(self) -> bool:
        self._spec = None
        if len(self._curves) < 3:
            self.result = None
            self.make_btn.setEnabled(False)
            self.summary.setText("")
            msg = ("케이스를 고르세요." if not self._case else
                   f"{self._case}: 반복 곡선 {len(self._curves)}개 — 산포 분석에는 3개 이상 필요합니다. "
                   "왼쪽 [데이터 등록]에서 여러 파일을 한 번에 등록하세요.")
            self.message.setText(msg)
            self._fill_table()
            draw_scatter(self.figure, (), None, message=msg)
            self.canvas.draw_idle()
            return False
        try:
            spec = ScatterSpec(sigma=self.sigma.value(), family=self.family.currentData())
            result = analyze_scatter(self._curves, spec)
            pk = result.fit("peak_load")
            if self.exclude_outliers.isChecked() and pk is not None and pk.outliers:
                spec = replace(spec, exclude=tuple(result.replicates[i] for i in pk.outliers))
                result = analyze_scatter(self._curves, spec)
            self._spec, self.result = spec, result
        except Exception as e:  # noqa: BLE001
            self.result = None
            self._spec = None
            self.make_btn.setEnabled(False)
            self.message.setText(describe_error(e))
            theme.set_tone(self.message, "danger")
            self._fill_table()
            draw_scatter(self.figure, (), None, message="분석 실패")
            self.canvas.draw_idle()
            return False
        r = self.result
        reps = " · ".join(f"{rep.label} {dict(rep.features)['peak_load']:.4g}" for rep in r.representatives)
        coup = dict(r.coupling).get("peak_x", "median")
        coup_ko = {"same": "하중과 같이 변함", "opposite": "하중과 반대로 변함", "median": "중앙값 고정"}[coup]
        self.summary.setText(f"{self._case}: 시편 {len(r.replicates)}개" +
                             (f"(제외 {len(r.excluded)}: {', '.join(r.excluded)})" if r.excluded else "") +
                             f" · 최대하중 [N] {reps} · 최대하중 위치 {coup_ko}")
        self.message.setText("\n".join([*(f"참고: {n}" for n in r.notes),
                                        "대표 커브 = 중앙 곡선 모양을 하한·중앙·상한 지표에 맞춰 늘이고 줄인 곡선. "
                                        "[대표 케이스 만들기]로 저장하고 피팅 케이스를 만듭니다."]))
        theme.set_tone(self.message, "")
        self.make_btn.setEnabled(True)
        self._fill_table()
        self._redraw()
        return True

    def _fill_table(self) -> None:
        t = self.table
        r = self.result
        rows = [] if r is None else list(r.fits)
        t.setRowCount(len(rows))
        for i, f in enumerate(rows):
            qv = " / ".join(f"{f.at(rep.level):.4g}" for rep in r.representatives)
            vals = (FEATURE_KO.get(f.name, f.name), FAMILY_KO.get(f.best.family, f.best.family), f"{f.mean:.4g}",
                    f"{f.cov_pct:.2f}", qv, f"{f.best.ks_p:.2f}",
                    ", ".join(r.replicates[j] for j in f.outliers) or "-")
            for c, v in enumerate(vals):
                t.setItem(i, c, QTableWidgetItem(v))

    def _redraw(self) -> None:
        draw_scatter(self.figure, self._curves, self.result, str(self.feature.currentData()))
        self.canvas.draw_idle()

    def make_cases(self) -> tuple[str, ...]:
        if not self._case or self.result is None:
            return ()
        try:
            report, made = self._app.scatter.make_representative_cases(self._case, self.spec())
        except Exception as e:  # noqa: BLE001
            self.message.setText(describe_error(e))
            theme.set_tone(self.message, "danger")
            return ()
        self.message.setText(f"저장 {report.rel_dir} · 대표 케이스 {', '.join(made)}. "
                             "4. 해석 계획 › 최적화에서 이 케이스들을 피팅하면 하한·중앙·상한 물성카드가 나옵니다.")
        theme.set_tone(self.message, "success")
        if made:
            self.cases_created.emit(made[0])
        return made


__all__ = ["ScatterPanel", "SigmaSpin", "draw_scatter"]
