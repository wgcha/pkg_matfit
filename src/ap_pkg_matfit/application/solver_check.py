"""GPU 최적화 확정 카드의 LS-DYNA 검증: 같은 카드·같은 덱의 GPU 곡선과 LS-DYNA 곡선 차이를 잰다.

검증 결과는 고지만 한다(재최적화·카드 수정 없음). 결과 파일: `<stage result_dir>/lsdyna_check.json`,
`lsdyna_check_curves.csv`. 차이 지표(GPU 곡선 기준):
- nrmse_pct: 두 곡선이 겹치는 x 구간에서 LS-DYNA를 GPU x에 선형 보간한 차이의 RMS / GPU |y| 최대 × 100
- peak_diff_pct: (LS-DYNA 최대 y − GPU 최대 y) / GPU 최대 y × 100
- area_diff_pct: 겹치는 구간 사다리꼴 면적(하중-변위면 에너지) 차이 / GPU 면적 × 100
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

import numpy as np

from ap_pkg_matfit.domain.curves import CurveSeries
from ap_pkg_matfit.domain.objectives import Evaluation

NOTICE_NRMSE_PCT = 5.0      # 이 값을 넘으면 고지 문구에 '차이 큼'을 붙인다(판정·재최적화에는 쓰지 않음)


@dataclass(frozen=True, slots=True)
class CurveDiff:
    nrmse_pct: float | None
    peak_gpu: float | None
    peak_lsdyna: float | None
    peak_diff_pct: float | None
    area_diff_pct: float | None
    overlap: tuple[float, float] | None


@dataclass(frozen=True, slots=True)
class MetricPair:
    name: str
    unit: str
    observed: float | None
    gpu: float | None
    lsdyna: float | None
    gpu_rel_pct: float | None
    lsdyna_rel_pct: float | None
    gpu_verdict: str
    lsdyna_verdict: str


@dataclass(frozen=True, slots=True)
class CaseCheck:
    case_id: str
    status: Literal["compared", "lsdyna_failed", "gpu_missing"]
    detail: str = ""
    gpu_loss: float | None = None
    lsdyna_loss: float | None = None
    diff: CurveDiff | None = None
    metrics: tuple[MetricPair, ...] = ()


@dataclass(frozen=True, slots=True)
class StageCheck:
    stage_id: str
    test_id: str
    candidate_id: str
    gpu_profile: str
    lsdyna_profile: str
    curve: str
    cases: tuple[CaseCheck, ...] = field(default=())
    note: str = "검증 결과로 재료카드를 다시 최적화하지 않는다(고지 전용)."

    def worst_nrmse(self) -> float | None:
        vals = [c.diff.nrmse_pct for c in self.cases if c.diff is not None and c.diff.nrmse_pct is not None]
        return max(vals) if vals else None

    def summary(self) -> str:
        """이벤트·화면 한 줄 고지."""
        failed = [c.case_id for c in self.cases if c.status != "compared"]
        parts = []
        worst = self.worst_nrmse()
        if worst is not None:
            peaks = [abs(c.diff.peak_diff_pct) for c in self.cases
                     if c.diff is not None and c.diff.peak_diff_pct is not None]
            parts.append(f"NRMSE 최대 {worst:.1f}%")
            if peaks:
                parts.append(f"최대하중 차 최대 {max(peaks):.1f}%")
            losses = [(c.gpu_loss, c.lsdyna_loss) for c in self.cases
                      if c.gpu_loss is not None and c.lsdyna_loss is not None]
            if losses:
                g = sum(a for a, _ in losses) / len(losses)
                d = sum(b for _, b in losses) / len(losses)
                parts.append(f"목적함수 GPU {g:.4g} → LS-DYNA {d:.4g}")
            if worst > NOTICE_NRMSE_PCT:
                parts.append("차이 큼")
        if failed:
            parts.append(f"비교 못함 {','.join(failed)}")
        return f"{self.stage_id} {self.candidate_id}: " + ("; ".join(parts) or "비교 없음")


def compare_curves(gpu: CurveSeries, lsdyna: CurveSeries) -> CurveDiff:
    gx, gy = np.asarray(gpu.x, float), np.asarray(gpu.y, float)
    dx, dy = np.asarray(lsdyna.x, float), np.asarray(lsdyna.y, float)
    peak_g = float(np.max(gy)) if gy.size else None
    peak_d = float(np.max(dy)) if dy.size else None
    peak_diff = (100.0 * (peak_d - peak_g) / abs(peak_g)
                 if peak_g is not None and peak_d is not None and abs(peak_g) > 0 else None)
    if gx.size < 2 or dx.size < 2:
        return CurveDiff(None, peak_g, peak_d, peak_diff, None, None)
    lo, hi = max(gx.min(), dx.min()), min(gx.max(), dx.max())
    mask = (gx >= lo) & (gx <= hi)
    if hi <= lo or mask.sum() < 2:
        return CurveDiff(None, peak_g, peak_d, peak_diff, None, None)
    order = np.argsort(dx, kind="stable")
    x = gx[mask]
    yg = gy[mask]
    yd = np.interp(x, dx[order], dy[order])
    scale = float(np.max(np.abs(yg)))
    nrmse = 100.0 * float(np.sqrt(np.mean((yd - yg) ** 2))) / scale if scale > 0 else None
    ag = float(np.trapezoid(yg, x)) if hasattr(np, "trapezoid") else float(np.trapz(yg, x))
    ad = float(np.trapezoid(yd, x)) if hasattr(np, "trapezoid") else float(np.trapz(yd, x))
    area = 100.0 * (ad - ag) / abs(ag) if abs(ag) > 0 else None
    return CurveDiff(nrmse, peak_g, peak_d, peak_diff, area, (float(lo), float(hi)))


def metric_pairs(gpu: Evaluation | None, lsdyna: Evaluation | None) -> tuple[MetricPair, ...]:
    """목적 지표(관측 대비 상대 오차·판정)를 GPU·LS-DYNA 나란히."""
    if gpu is None and lsdyna is None:
        return ()
    g = {m.name: m for m in (gpu.metrics if gpu else ())}
    d = {m.name: m for m in (lsdyna.metrics if lsdyna else ())}
    out = []
    for name in list(g) + [n for n in d if n not in g]:
        mg, md = g.get(name), d.get(name)
        ref = mg or md
        assert ref is not None
        out.append(MetricPair(name, ref.unit, ref.observed,
                              mg.simulated if mg else None, md.simulated if md else None,
                              mg.rel_error_pct if mg else None, md.rel_error_pct if md else None,
                              str(mg.verdict) if mg else "-", str(md.verdict) if md else "-"))
    return tuple(out)
