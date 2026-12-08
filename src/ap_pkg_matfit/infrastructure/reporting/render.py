"""자체 포함 HTML 리포트(인라인 SVG 오버레이)와 parameters.csv·metrics.csv."""
from __future__ import annotations

import html
from typing import Sequence

import numpy as np

from ap_pkg_matfit.application.ports import ProjectFiles
from ap_pkg_matfit.application.publish_service import CurveOverlay, ReportData, StageReport
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.curves import MetricSummary
from ap_pkg_matfit.domain.refs import ArtifactRef, WorkspaceRef

FIVE_METRICS = ("stiffness", "max_load", "failure_energy", "failure_stress", "failure_displacement")
_FIVE_UNITS = {"stiffness": U.STIFFNESS, "max_load": U.FORCE, "failure_energy": U.ENERGY,
               "failure_stress": U.STRESS, "failure_displacement": U.LENGTH}
PARAM_HEADER = "stage_id,candidate_id,is_best,key,value,unit,role"
METRIC_HEADER = ("stage_id,candidate_id,case_id,metric,unit,observed,simulated,rel_error_pct,verdict,r2,"
                 "failure_match")
_W, _H, _ML, _MR, _MT, _MB = 520, 320, 70, 20, 20, 50

_CSS = """body{font-family:sans-serif;margin:24px;color:#222}table{border-collapse:collapse;margin:8px 0}
td,th{border:1px solid #bbb;padding:2px 8px;font-size:13px;text-align:right}th{background:#eee}
td.l,th.l{text-align:left}.status{display:inline-block;padding:4px 12px;font-weight:bold;border-radius:4px}
.approved{background:#cfc}.review{background:#ffd}.partial{background:#fcc}figure{display:inline-block;margin:8px}
.obs{stroke:#1f77b4;fill:none;stroke-width:1.5}.sim{stroke:#d62728;fill:none;stroke-width:1.5}
.band{fill:#1f77b4;fill-opacity:.15;stroke:none}.axis{stroke:#444}.tick{font-size:10px}"""


def _num(v: float | None) -> str:
    return "" if v is None else repr(float(v))


def _cell(v: float | None) -> str:
    return "-" if v is None else f"{float(v):.6g}"


def _esc(s: object) -> str:
    return html.escape(str(s), quote=True)


def _rel(o: float | None, s: float | None) -> float | None:
    if o is None or s is None or abs(o) < 1e-12:
        return None
    return 100.0 * abs(s - o) / abs(o)


def _summary(stage: StageReport, case_id: str, side: str) -> MetricSummary | None:
    return next((m for k, m in stage.summaries if k == f"{case_id}:{side}"), None)


# ---------------------------------------------------------------- SVG

def _ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    return [lo + (hi - lo) * i / (n - 1) for i in range(n)]


def _overlay_svg(ov: CurveOverlay) -> str:
    xs: list[np.ndarray] = []
    ys: list[np.ndarray] = []
    for c in (ov.observed, ov.simulated):
        if c is not None:
            xs.append(c.x)
            ys.append(c.y)
    if ov.band is not None and ov.band.x.size:
        xs.append(ov.band.x)
        ys += [ov.band.min, ov.band.max]
    ref = ov.observed or ov.simulated
    x_unit = ref.x_unit if ref is not None else (ov.band.x_unit if ov.band is not None else "")
    x_kind = ref.x_kind.value if ref is not None else ""
    if xs:
        x0, x1 = float(min(a.min() for a in xs)), float(max(a.max() for a in xs))
        y0, y1 = min(0.0, float(min(a.min() for a in ys))), float(max(a.max() for a in ys))
    else:
        x0, x1, y0, y1 = 0.0, 1.0, 0.0, 1.0
    x1 = x1 if x1 > x0 else x0 + 1.0
    y1 = y1 if y1 > y0 else y0 + 1.0
    pw, ph = _W - _ML - _MR, _H - _MT - _MB

    def px(x: float) -> float:
        return _ML + (x - x0) / (x1 - x0) * pw

    def py(y: float) -> float:
        return _MT + ph - (y - y0) / (y1 - y0) * ph

    def pts(x: np.ndarray, y: np.ndarray) -> str:
        return " ".join(f"{px(a):.2f},{py(b):.2f}" for a, b in zip(x.tolist(), y.tolist()))

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{_W}" height="{_H}" viewBox="0 0 {_W} {_H}" '
           f'role="img" aria-label="{_esc(ov.case_id)}">']
    if ov.band is not None and ov.band.x.size:
        poly = pts(np.concatenate([ov.band.x, ov.band.x[::-1]]), np.concatenate([ov.band.max, ov.band.min[::-1]]))
        out.append(f'<polygon class="band" points="{poly}"/>')
    if ov.observed is not None:
        out.append(f'<polyline class="obs" points="{pts(ov.observed.x, ov.observed.y)}"/>')
    if ov.simulated is not None:
        out.append(f'<polyline class="sim" points="{pts(ov.simulated.x, ov.simulated.y)}"/>')
    bx, by = _ML, _MT + ph
    out.append(f'<line class="axis" x1="{bx}" y1="{by}" x2="{bx + pw}" y2="{by}"/>')
    out.append(f'<line class="axis" x1="{bx}" y1="{_MT}" x2="{bx}" y2="{by}"/>')
    for t in _ticks(x0, x1):
        out.append(f'<text class="tick" x="{px(t):.2f}" y="{by + 14}" text-anchor="middle">{t:.4g}</text>')
    for t in _ticks(y0, y1):
        out.append(f'<text class="tick" x="{bx - 4}" y="{py(t) + 3:.2f}" text-anchor="end">{t:.4g}</text>')
    out.append(f'<text x="{bx + pw / 2:.1f}" y="{_H - 8}" text-anchor="middle">{_esc(x_kind)} [{_esc(x_unit)}]'
               f'</text>')
    out.append(f'<text x="14" y="{_MT + ph / 2:.1f}" text-anchor="middle" transform="rotate(-90 14 '
               f'{_MT + ph / 2:.1f})">force [{U.FORCE}]</text>')
    out.append("</svg>")
    return "".join(out)


# ---------------------------------------------------------------- CSV

def _parameters_csv(data: ReportData) -> str:
    units, roles = dict(data.units), dict(data.roles)
    lines = [PARAM_HEADER]
    for st in data.stages:
        best = st.best.candidate_id if st.best else None
        for c in sorted(st.candidates, key=lambda c: c.candidate_id):
            for k, v in sorted(c.parameters.values):
                lines.append(",".join((st.stage_id, c.candidate_id, "true" if c.candidate_id == best else "false",
                                       k, _num(v), units.get(k, ""), roles.get(k, ""))))
    return "\n".join(lines) + "\n"


def _metric_rows(st: StageReport) -> list[tuple[str, ...]]:
    rows: list[tuple[str, ...]] = []
    best = st.best.candidate_id if st.best else None
    for c in sorted(st.candidates, key=lambda c: c.candidate_id):
        for ev in sorted(c.evaluations, key=lambda e: e.case_id):
            r2 = _num(ev.r2)
            fm = "" if ev.failure_match is None else ("true" if ev.failure_match else "false")
            present = set()
            for m in sorted(ev.metrics, key=lambda m: m.name):
                present.add(m.name)
                rows.append((st.stage_id, c.candidate_id, ev.case_id, m.name, m.unit, _num(m.observed),
                             _num(m.simulated), _num(m.rel_error_pct), m.verdict, r2, fm))
            if c.candidate_id != best:
                continue
            obs, sim = _summary(st, ev.case_id, "observed"), _summary(st, ev.case_id, "simulated")
            if obs is None and sim is None:
                continue
            for name in FIVE_METRICS:   # 5대 지표 중 목적함수에 없는 것은 요약 행(verdict=summary)
                if name in present:
                    continue
                o = getattr(obs, name) if obs else None
                s = getattr(sim, name) if sim else None
                rows.append((st.stage_id, c.candidate_id, ev.case_id, name, _FIVE_UNITS[name], _num(o), _num(s),
                             _num(_rel(o, s)), "summary", r2, fm))
    return rows


def _metrics_csv(data: ReportData) -> str:
    lines = [METRIC_HEADER]
    for st in data.stages:
        lines += [",".join(r) for r in _metric_rows(st)]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- HTML

def _table(header: Sequence[str], rows: Sequence[Sequence[object]], left: int = 1) -> str:
    th = "".join(f'<th class="l">{_esc(h)}</th>' if i < left else f"<th>{_esc(h)}</th>"
                 for i, h in enumerate(header))
    body = "".join("<tr>" + "".join(f'<td class="l">{_esc(v)}</td>' if i < left else f"<td>{_esc(v)}</td>"
                                    for i, v in enumerate(r)) + "</tr>" for r in rows)
    return f"<table><tr>{th}</tr>{body}</table>"


def _report_html(data: ReportData) -> str:
    h: list[str] = ["<!DOCTYPE html>", '<html lang="ko"><head><meta charset="utf-8">',
                    f"<title>MatFit 리포트 {_esc(data.run_id)}</title><style>{_CSS}</style></head><body>",
                    f"<h1>재료계수 피팅 리포트</h1><p>실행 <code>{_esc(data.run_id)}</code> · 실행 상태 "
                    f"<code>{_esc(data.run_status)}</code></p>",
                    f'<p class="status {data.status_label}">{_esc(data.status_label)}</p>']
    a = data.approval
    if a is not None:
        h.append("<h2>승인 기록</h2>" + _table(
            ("항목", "값"), [("decision_id", a.decision_id), ("mode", a.mode), ("verdict", a.verdict),
                            ("reviewer", a.reviewer), ("time_utc", a.time_utc), ("reason", a.reason),
                            ("result_hash", a.result_hash), ("policy_id", a.policy_id or "-")], left=2))
    if data.warnings:
        h.append("<h2>경고</h2><ul>" + "".join(f"<li>{_esc(w)}</li>" for w in data.warnings) + "</ul>")
    for st in data.stages:
        h.append(f"<h2>단계 {_esc(st.stage_id)}</h2>")
        if st.gate is not None:
            h.append(f"<p>게이트 <b>{_esc(st.gate.outcome)}</b> (프로필 {_esc(st.gate.profile_id)}, "
                     f"정책 {_esc(st.gate.policy)})</p>")
            if st.gate.reasons:
                h.append("<ul>" + "".join(f"<li>{_esc(r.code)} {_esc(r.case_id)} {_esc(r.detail)}</li>"
                                          for r in st.gate.reasons) + "</ul>")
        else:
            h.append("<p>게이트 결정 없음(미완료 단계)</p>")
        if st.best is not None:
            h.append(f"<p>최적 후보 <code>{_esc(st.best.candidate_id)}</code> loss {_cell(st.best.loss)}</p>")
            h.append(_table(("key", "value"), [(k, _cell(v)) for k, v in sorted(st.best.parameters.values)]))
        rows = []
        for key, m in st.summaries:
            for name in FIVE_METRICS:
                rows.append((key, name, _FIVE_UNITS[name], _cell(getattr(m, name))))
        if rows:
            h.append("<h3>5대 지표</h3>" + _table(("case:source", "metric", "unit", "value"), rows, left=3))
        h.append("".join(f"<figure>{_overlay_svg(ov)}<figcaption>{_esc(ov.case_id)}</figcaption></figure>"
                         for ov in st.overlays))
    if data.ranks:
        h.append("<h2>독립 검증 순위</h2>" + _table(
            ("set_id", "status", "comparable_pairs", "inversions", "ties", "undetermined"),
            [(r.set_id, r.status, r.comparable_pairs, r.inversions, r.ties, r.undetermined) for r in data.ranks],
            left=2))
        for r in data.ranks:
            h.append(_table(("a", "b", "outcome"), [(p.a, p.b, p.outcome) for p in r.pairs], left=3))
    h.append("<h2>입력</h2>" + _table(("path", "sha256"), [(r.path, r.sha256) for r in data.inputs], left=2))
    h.append("</body></html>")
    return "\n".join(h) + "\n"


class HtmlReportRenderer:  # ReportRenderer
    def __init__(self, files: ProjectFiles) -> None:
        self._files = files

    def render(self, data: ReportData, target: WorkspaceRef) -> Sequence[ArtifactRef]:
        base = target.path
        return [
            self._files.write_bytes_atomic(f"{base}/report.html", _report_html(data).encode("utf-8"), kind="report"),
            self._files.write_bytes_atomic(f"{base}/parameters.csv", _parameters_csv(data).encode("utf-8"),
                                           kind="parameters_csv"),
            self._files.write_bytes_atomic(f"{base}/metrics.csv", _metrics_csv(data).encode("utf-8"),
                                           kind="metrics_csv"),
        ]
