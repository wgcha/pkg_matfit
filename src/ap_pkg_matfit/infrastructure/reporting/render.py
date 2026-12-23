"""자체 포함 HTML 리포트(인라인 SVG 오버레이)와 parameters.csv·metrics.csv."""
from __future__ import annotations

import html
from typing import Mapping, Sequence

import numpy as np

from ap_pkg_matfit.application.ports import ProjectFiles
from ap_pkg_matfit.application.publish_service import CurveOverlay, ReportData, StageReport
from ap_pkg_matfit.application.verify_service import CellCurve, VerifyRunResult
from ap_pkg_matfit.application.virtual_test_service import DesignStudyResult
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.curves import AxisKind, CurveBand, CurveSeries, MetricSummary
from ap_pkg_matfit.domain.optimization import SearchSpace
from ap_pkg_matfit.domain.refs import ArtifactRef, WorkspaceRef
from ap_pkg_matfit.domain.knowledge.catalog import LAYER_KO
from ap_pkg_matfit.domain.knowledge.plausibility import GRADE_KO, Grade, causes_for, limit_mark
from ap_pkg_matfit.domain.search_bounds import SOURCE_KO

FIVE_METRICS = ("stiffness", "max_load", "failure_energy", "failure_stress", "failure_displacement")
_FIVE_UNITS = {"stiffness": U.STIFFNESS, "max_load": U.FORCE, "failure_energy": U.ENERGY,
               "failure_stress": U.STRESS, "failure_displacement": U.LENGTH}
PARAM_HEADER = "stage_id,candidate_id,is_best,key,value,unit,role"
METRIC_HEADER = ("stage_id,candidate_id,case_id,metric,unit,observed,simulated,rel_error_pct,verdict,r2,"
                 "failure_match")
_W, _H, _ML, _MR, _MT, _MB = 540, 340, 64, 18, 52, 46
_ACCENT = "#2563EB"

_CSS = """*{box-sizing:border-box}
body{font-family:"Malgun Gothic","Segoe UI","Apple SD Gothic Neo",sans-serif;margin:0;background:#F3F4F6;color:#111827;
font-size:14px;line-height:1.5}
.wrap{max-width:1180px;margin:0 auto;padding:24px}
h1{font-size:22px;margin:0 0 6px}h2{font-size:16px;margin:0 0 12px}h3{font-size:14px;margin:16px 0 8px;color:#374151}
code{font-family:Consolas,"Malgun Gothic",monospace;font-size:12px;background:#F3F4F6;padding:1px 6px;border-radius:4px}
.card{background:#fff;border:1px solid #E5E7EB;border-radius:8px;padding:18px 20px;margin:0 0 16px}
.hero{display:flex;flex-wrap:wrap;gap:16px;align-items:flex-start;justify-content:space-between}
.meta{color:#6B7280;font-size:13px}.meta b{color:#111827;font-weight:600}
.badge{display:inline-block;padding:2px 10px;border-radius:999px;font-size:12px;font-weight:700;border:1px solid}
.status{display:inline-block;padding:4px 14px;border-radius:999px;font-weight:700;font-size:13px;border:1px solid}
.approved,.ok,.passed{background:#DCFCE7;color:#166534;border-color:#BBF7D0}
.review,.warn{background:#FEF3C7;color:#92400E;border-color:#FDE68A}
.partial,.failed,.stop,.bad{background:#FEE2E2;color:#991B1B;border-color:#FECACA}
.neutral{background:#F3F4F6;color:#374151;border-color:#E5E7EB}
.banner{background:#FFF7ED;color:#9A3412;border:1px solid #FDBA74;border-radius:8px;padding:10px 16px;font-weight:700;
margin:0 0 16px}
.kv{display:grid;grid-template-columns:auto 1fr;gap:4px 16px;font-size:13px}.kv dt{color:#6B7280}.kv dd{margin:0}
.kpis{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin:8px 0 4px}
.kpi{border:1px solid #E5E7EB;border-radius:8px;padding:10px 12px}.kpi .n{color:#6B7280;font-size:12px;font-weight:600}
.kpi .v{font-size:18px;font-weight:700}.kpi .o{color:#6B7280;font-size:12px}
table{border-collapse:separate;border-spacing:0;margin:8px 0;border:1px solid #E5E7EB;border-radius:6px;overflow:hidden}
td,th{padding:5px 12px;font-size:13px;text-align:right;border-bottom:1px solid #F1F2F4}
th{background:#F3F4F6;color:#374151;font-weight:700;border-bottom:1px solid #E5E7EB}
tr:nth-child(odd) td{background:#FAFAFB}tr:last-child td{border-bottom:none}
td.l,th.l{text-align:left}ul{margin:6px 0;padding-left:20px}
.figs{display:grid;grid-template-columns:repeat(auto-fill,minmax(480px,1fr));gap:12px}
figure{margin:0;border:1px solid #E5E7EB;border-radius:8px;padding:8px;background:#fff}
figcaption{font-size:12px;color:#6B7280;padding:2px 8px}
svg text{font-family:"Malgun Gothic","Segoe UI",sans-serif;fill:#374151}
.obs{stroke:#4B5563;fill:none;stroke-width:2;stroke-dasharray:6 4}.sim{stroke:#2563EB;fill:none;stroke-width:2}
.band{fill:#9CA3AF;fill-opacity:.28;stroke:none}.axis{stroke:#9CA3AF;stroke-width:1}.grid{stroke:#EEF0F3;stroke-width:1}
.tick{font-size:10px}.ttl{font-size:13px;font-weight:700}.lg{font-size:11px}.lab{font-size:11px}"""


def _num(v: float | None) -> str:
    return "" if v is None else repr(float(v))


def _pct(v: float | None) -> str:
    return "-" if v is None else f"{float(v):+.2f}%"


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
    """보기 좋은 눈금(1·2·2.5·5×10^k 간격), 범위 안의 값만."""
    span = hi - lo
    if span <= 0:
        return [lo]
    raw = span / max(n - 1, 1)
    mag = 10.0 ** np.floor(np.log10(raw))
    step = next(m * mag for m in (1.0, 2.0, 2.5, 5.0, 10.0) if m * mag >= raw)
    first = np.ceil(lo / step - 1e-9) * step
    out = []
    k = 0
    while True:
        t = first + k * step
        if t > hi + step * 1e-9:
            break
        out.append(float(round(t / step) * step))
        k += 1
    return out


def _tick_label(t: float) -> str:
    return "0" if abs(t) < 1e-15 else f"{t:.4g}"


_LINE_NAMES = {"obs": "시험(관측 평균)", "sim": "해석(최적 후보)"}


def _overlay_svg(ov: CurveOverlay) -> str:
    return _plot_svg(ov.case_id, [("obs", ov.observed), ("sim", ov.simulated)], ov.band, title=ov.case_id)


def _plot_svg(label: str, lines: Sequence[tuple[str, CurveSeries | None]], band: CurveBand | None,
              title: str | None = None, names: Mapping[str, str] | None = None) -> str:
    """공용 오버레이 SVG: 제목·범례·옅은 그리드 + 밴드 polygon + 곡선 polyline(클래스별) + 축 눈금·단위.

    리포트·설계안 비교가 같이 쓴다. 관측은 회색 점선·밴드, 해석은 강조색 실선.
    """
    xs: list[np.ndarray] = []
    ys: list[np.ndarray] = []
    for _, c in lines:
        if c is not None:
            xs.append(c.x)
            ys.append(c.y)
    if band is not None and band.x.size:
        xs.append(band.x)
        ys += [band.min, band.max]
    ref = next((c for _, c in lines if c is not None), None)
    x_unit = ref.x_unit if ref is not None else (band.x_unit if band is not None else "")
    x_kind = ref.x_kind.value if ref is not None else ""
    if xs:
        x0, x1 = float(min(a.min() for a in xs)), float(max(a.max() for a in xs))
        y0, y1 = min(0.0, float(min(a.min() for a in ys))), float(max(a.max() for a in ys))
    else:
        x0, x1, y0, y1 = 0.0, 1.0, 0.0, 1.0
    x1 = x1 if x1 > x0 else x0 + 1.0
    y1 = y1 if y1 > y0 else y0 + 1.0
    y1 = y1 + (y1 - y0) * 0.05
    pw, ph = _W - _ML - _MR, _H - _MT - _MB

    def px(x: float) -> float:
        return _ML + (x - x0) / (x1 - x0) * pw

    def py(y: float) -> float:
        return _MT + ph - (y - y0) / (y1 - y0) * ph

    def pts(x: np.ndarray, y: np.ndarray) -> str:
        return " ".join(f"{px(a):.2f},{py(b):.2f}" for a, b in zip(x.tolist(), y.tolist()))

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{_W}" height="{_H}" viewBox="0 0 {_W} {_H}" '
           f'role="img" aria-label="{_esc(label)}">']
    bx, by = _ML, _MT + ph
    xt, yt = _ticks(x0, x1), _ticks(y0, y1)
    for t in xt:
        out.append(f'<line class="grid" x1="{px(t):.2f}" y1="{_MT}" x2="{px(t):.2f}" y2="{by}"/>')
    for t in yt:
        out.append(f'<line class="grid" x1="{bx}" y1="{py(t):.2f}" x2="{bx + pw}" y2="{py(t):.2f}"/>')
    if band is not None and band.x.size:
        poly = pts(np.concatenate([band.x, band.x[::-1]]), np.concatenate([band.max, band.min[::-1]]))
        out.append(f'<polygon class="band" points="{poly}"/>')
    for cls, c in lines:
        if c is not None:
            out.append(f'<polyline class="{cls}" points="{pts(c.x, c.y)}"/>')
    out.append(f'<line class="axis" x1="{bx}" y1="{by}" x2="{bx + pw}" y2="{by}"/>')
    out.append(f'<line class="axis" x1="{bx}" y1="{_MT}" x2="{bx}" y2="{by}"/>')
    for t in xt:
        out.append(f'<text class="tick" x="{px(t):.2f}" y="{by + 15}" text-anchor="middle">{_tick_label(t)}</text>')
    for t in yt:
        out.append(f'<text class="tick" x="{bx - 6}" y="{py(t) + 3:.2f}" text-anchor="end">{_tick_label(t)}</text>')
    out.append(f'<text class="lab" x="{bx + pw / 2:.1f}" y="{_H - 8}" text-anchor="middle">{_esc(x_kind)} '
               f'[{_esc(x_unit)}]</text>')
    out.append(f'<text class="lab" x="14" y="{_MT + ph / 2:.1f}" text-anchor="middle" transform="rotate(-90 14 '
               f'{_MT + ph / 2:.1f})">force [{U.FORCE}]</text>')
    if title:
        out.append(f'<text class="ttl" x="{bx}" y="18">{_esc(title)}</text>')
    # 범례(선 견본 + 이름): 관측 밴드·관측·해석 또는 설계안별
    items: list[tuple[str, str]] = []
    if band is not None and band.x.size:
        items.append(("band", "시험 밴드(min–max)"))
    items += [(cls, (names or _LINE_NAMES).get(cls, cls)) for cls, c in lines if c is not None]
    lx = float(bx)
    for cls, name in items:
        if cls == "band":
            out.append(f'<rect class="band" x="{lx:.1f}" y="30" width="18" height="10" rx="2"/>')
        else:
            out.append(f'<line class="{cls}" x1="{lx:.1f}" y1="35" x2="{lx + 18:.1f}" y2="35"/>')
        out.append(f'<text class="lg" x="{lx + 23:.1f}" y="39">{_esc(name)}</text>')
        lx += 23 + sum(11.0 if ord(ch) > 0x2000 else 6.2 for ch in name) + 16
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


_STATUS_KO = {"approved": "승인됨", "review": "검토 대기", "partial": "부분 결과"}
_RUN_KIND = {"succeeded": "ok", "completed_with_warnings": "warn", "gate_blocked": "bad", "failed": "bad",
             "cancelled": "neutral", "interrupted": "warn"}
DEMO_TEXT = "데모 데이터(Mock/합성) — 실제 물성 아님"
_METRIC_KO = {"stiffness": "강성", "max_load": "최대 하중", "failure_energy": "파괴 에너지",
              "failure_stress": "파괴 응력", "failure_displacement": "파괴 변위"}


def _head(title: str) -> list[str]:
    return ["<!DOCTYPE html>", '<html lang="ko"><head><meta charset="utf-8">',
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{_esc(title)}</title>'
            f"<style>{_CSS}</style></head><body><div class=\"wrap\">"]


def _kpis(st: StageReport) -> str:
    """첫 케이스의 5대 지표: 해석 값, 시험 값, 상대 오차 배지(5%/10% 기준)."""
    cases = sorted({k.partition(":")[0] for k, _ in st.summaries})
    for cid in cases:
        o, s = _summary(st, cid, "observed"), _summary(st, cid, "simulated")
        if o is None or s is None:
            continue
        cards = []
        for name in FIVE_METRICS:
            ov, sv = getattr(o, name), getattr(s, name)
            e = _rel(ov, sv)
            kind = "neutral" if e is None else ("ok" if e <= 5.0 else ("warn" if e <= 10.0 else "bad"))
            et = "-" if e is None else f"{e:.1f}%"
            cards.append(f'<div class="kpi"><div class="n">{_esc(_METRIC_KO[name])} '
                         f'<span class="badge {kind}">{et}</span></div><div class="v">{_cell(sv)} '
                         f'<small>{_esc(_FIVE_UNITS[name])}</small></div><div class="o">시험 {_cell(ov)}</div></div>')
        return f'<h3>5대 지표 · {_esc(cid)}</h3><div class="kpis">' + "".join(cards) + "</div>"
    return ""


def _search_table(sp: SearchSpace) -> str:
    """키별 초기값·하한·상한·출처·눈금(동결 계획의 탐색 공간). 예전 계획은 초기값·출처가 없다(-)."""
    n = len(sp.keys)
    init = sp.initial if len(sp.initial) == n else (None,) * n
    src = sp.sources if len(sp.sources) == n else ("",) * n
    log = sp.log_mask()
    rows = [(k, u, _cell(x0), _cell(lo), _cell(hi), SOURCE_KO.get(s, s or "-"), "log" if lg else "선형")
            for k, u, x0, lo, hi, s, lg in zip(sp.keys, sp.units, init, sp.lower, sp.upper, src, log)]
    lim_lo, lim_hi = sp.limit_sides()
    if not (any(lim_lo) or any(lim_hi)):
        return _table(("key", "unit", "초기값", "하한", "상한", "출처", "눈금"), rows, left=2)
    # 사용자 절대 한계(stage17): 최적화기가 범위를 옮겨도 넘지 않은 선
    hl = sp.hard_lower or sp.lower
    hh = sp.hard_upper or sp.upper
    lims = [f"{_cell(a) if la else '-'} ~ {_cell(b) if lb else '-'}" if la or lb else "-"
            for a, b, la, lb in zip(hl, hh, lim_lo, lim_hi)]
    if len(sp.limit_origins) == n:   # 카탈로그 한계(단계 22 K1): 출처를 붙인다(예전 계획은 그대로)
        lims = [f"{t} ({_origin_text(o)})" if t != "-" and any(o) else t for t, o in zip(lims, sp.limit_origins)]
    rows = [(*r, lt) for r, lt in zip(rows, lims)]
    return _table(("key", "unit", "초기값", "하한", "상한", "출처", "눈금", "절대 한계"), rows, left=2)


def _origin_text(origin: tuple[str, str]) -> str:
    ko = {"user": "사용자", "catalog": "카탈로그"}
    lo, hi = origin
    if lo == hi:
        return ko.get(lo, lo or "모델")
    return f"하한 {ko.get(lo, lo or '모델')} · 상한 {ko.get(hi, hi or '모델')}"


_GRADE_BADGE = {Grade.OK: "ok", Grade.UNCLASSIFIED: "neutral", Grade.CAUTION: "warn", Grade.AT_LIMIT: "warn",
                Grade.UNPHYSICAL: "bad"}


def _plausibility_section(data: ReportData) -> str:
    """"물리 타당성" 절(단계 22 K1 §5.7): 요약, 상온 줄, 바뀐 판정, Stage마다 키 | 값 | 단위 | 범위 | 한계(층·출처) | 등급 | 원인."""
    pr = data.plausibility
    assert pr is not None
    v = pr.verdict
    h = ['<section class="card"><h2>물리 타당성</h2>',
         f'<p>판정 <span class="badge {_GRADE_BADGE.get(v.worst, "neutral")}"><b>{_esc(GRADE_KO[v.worst])}</b></span> '
         f'· {_esc(pr.summary)}</p>', f'<p class="meta">{_esc(pr.temperature_note)}</p>']
    if v.unclassified:
        h.append(f'<p class="meta">미판정(분류 안 된 재료): {_esc(", ".join(v.unclassified))}</p>')
    if pr.changes:
        h.append("<ul>" + "".join(f"<li>{_esc(c)}</li>" for c in pr.changes) + "</ul>")
    for sid, sv in pr.stages:
        rows = []
        for key, g in sorted(sv.key_grades().items()):
            fs = [f for f in sv.findings if f.key == key]
            f0 = next((f for f in fs if f.range is not None), fs[0])
            rng = f"{_cell(f0.range[0])} ~ {_cell(f0.range[1])}" if f0.range else "-"
            lim = (f"{_cell(f0.limit[0])} ~ {_cell(f0.limit[1])} ({LAYER_KO.get(f0.limit_layer, f0.limit_layer)}: "
                   f"{', '.join(f0.limit_src)}){limit_mark(f0)}") if f0.limit else "-"
            if f0.ratio_to:
                rng, lim = f"{rng} (÷ {f0.ratio_to})", f"{lim} (÷ {f0.ratio_to})"
            causes = " · ".join(c.short or c.text for c in causes_for(sv, key))
            rows.append((key, _cell(f0.value), f0.unit or "-", rng, lim, GRADE_KO[g], causes or "-"))
        h.append(f"<h3>단계 {_esc(sid)}</h3>")
        if rows:
            h.append(_table(("키", "값", "단위", "범위", "한계(층·출처)", "등급", "원인"), rows, left=1))
        if sv.unclassified:
            h.append(f'<p class="meta">미판정: {_esc(", ".join(sv.unclassified))}</p>')
    h.append("</section>")
    return "".join(h)


def _report_html(data: ReportData) -> str:
    h = _head(f"MatFit 리포트 {data.run_id}")
    if data.demo:
        h.append(f'<div class="banner">⚠ {_esc(DEMO_TEXT)}</div>')
    a = data.approval
    appr = (f'<dl class="kv"><dt>판정</dt><dd><b>{_esc(a.verdict)}</b></dd><dt>검토자</dt><dd>{_esc(a.reviewer)}</dd>'
            f'<dt>시각(UTC)</dt><dd>{_esc(a.time_utc)}</dd></dl>') if a is not None else \
        '<p class="meta">승인 기록 없음(검토 대기)</p>'
    h.append(f'<section class="card hero"><div><h1>재료계수 피팅 리포트</h1><p class="meta">실행 '
             f'<code>{_esc(data.run_id)}</code> · 실행 상태 <span class="badge {_RUN_KIND.get(data.run_status, "neutral")}">'
             f'<code>{_esc(data.run_status)}</code></span></p>'
             f'<p class="status {data.status_label}">{_esc(data.status_label)}</p> '
             f'<span class="meta">{_esc(_STATUS_KO.get(data.status_label, ""))}</span></div>'
             f"<div>{appr}</div></section>")
    if a is not None:
        h.append('<section class="card"><h2>승인 기록</h2>' + _table(
            ("항목", "값"), [("decision_id", a.decision_id), ("mode", a.mode), ("verdict", a.verdict),
                            ("reviewer", a.reviewer), ("time_utc", a.time_utc), ("reason", a.reason),
                            ("result_hash", a.result_hash), ("policy_id", a.policy_id or "-")], left=2) + "</section>")
    if data.warnings:
        h.append('<section class="card"><h2>경고</h2><ul>' + "".join(f"<li>{_esc(w)}</li>" for w in data.warnings)
                 + "</ul></section>")
    if getattr(data, "plausibility", None) is not None:
        h.append(_plausibility_section(data))
    for st in data.stages:
        h.append(f'<section class="card"><h2>단계 {_esc(st.stage_id)}</h2>')
        if st.gate is not None:
            kind = "passed" if st.gate.outcome == "passed" else "stop"
            h.append(f'<p>게이트 <span class="badge {kind}"><b>{_esc(st.gate.outcome)}</b></span> '
                     f'<span class="meta">(프로필 {_esc(st.gate.profile_id)}, 정책 {_esc(st.gate.policy)})</span></p>')
            if st.gate.reasons:
                h.append("<ul>" + "".join(f"<li>{_esc(r.code)} {_esc(r.case_id)} {_esc(r.detail)}</li>"
                                          for r in st.gate.reasons) + "</ul>")
        else:
            h.append('<p class="meta">게이트 결정 없음(미완료 단계)</p>')
        if st.search is not None:
            h.append("<h3>탐색 범위</h3>" + _search_table(st.search))
        if st.search_notes:
            h.append("<h3>탐색 범위 이동</h3><ul>" + "".join(f"<li>{_esc(n)}</li>" for n in st.search_notes)
                     + "</ul>")
        if st.best is not None:
            h.append(f"<p>최적 후보 <code>{_esc(st.best.candidate_id)}</code> loss <b>{_cell(st.best.loss)}</b></p>")
            h.append(_table(("key", "value"), [(k, _cell(v)) for k, v in sorted(st.best.parameters.values)]))
        h.append(_kpis(st))
        rows = []
        for key, m in st.summaries:
            for name in FIVE_METRICS:
                rows.append((key, name, _FIVE_UNITS[name], _cell(getattr(m, name))))
        if rows:
            h.append("<h3>5대 지표</h3>" + _table(("case:source", "metric", "unit", "value"), rows, left=3))
        if st.overlays:
            h.append('<h3>시험 vs 해석 곡선</h3><div class="figs">' + "".join(
                f"<figure>{_overlay_svg(ov)}<figcaption>{_esc(ov.case_id)}</figcaption></figure>"
                for ov in st.overlays) + "</div>")
        h.append("</section>")
    if data.ranks:
        h.append('<section class="card"><h2>독립 검증 순위</h2>' + _table(
            ("set_id", "status", "comparable_pairs", "inversions", "ties", "undetermined"),
            [(r.set_id, r.status, r.comparable_pairs, r.inversions, r.ties, r.undetermined) for r in data.ranks],
            left=2))
        for r in data.ranks:
            h.append(_table(("a", "b", "outcome"), [(p.a, p.b, p.outcome) for p in r.pairs], left=3))
        h.append("</section>")
    if data.lsdyna_checks:
        rows = []
        for chk in data.lsdyna_checks:
            for c in chk.cases:
                d = c.diff
                verdicts = ", ".join(f"{_METRIC_KO.get(m.name, m.name)} {m.gpu_verdict}→{m.lsdyna_verdict}"
                                     for m in c.metrics)
                rows.append((chk.stage_id, chk.candidate_id, c.case_id, c.status,
                             _pct(d.nrmse_pct if d else None), _pct(d.peak_diff_pct if d else None),
                             _pct(d.area_diff_pct if d else None), _cell(c.gpu_loss), _cell(c.lsdyna_loss),
                             verdicts or c.detail or "-"))
        first = data.lsdyna_checks[0]
        h.append('<section class="card"><h2>LS-DYNA 검증 (GPU 대비)</h2>'
                 f'<p class="meta">GPU 프로필 {_esc(first.gpu_profile)}로 정한 재료카드를 LS-DYNA 프로필 '
                 f'{_esc(first.lsdyna_profile)}로 같은 덱에서 다시 풀어 비교했습니다. {_esc(first.note)} '
                 '차이는 GPU 곡선 기준(NRMSE = RMS 차이 / GPU 최대값).</p>' + _table(
                     ("단계", "후보", "케이스", "상태", "NRMSE", "최대값 차", "면적 차", "손실 GPU", "손실 LS-DYNA",
                      "지표 판정 GPU→LS-DYNA"), rows, left=4) + "</section>")
    h.append('<section class="card"><h2>입력</h2>' + _table(("path", "sha256"), [(r.path, r.sha256) for r in data.inputs],
                                                            left=2) + "</section>")
    h.append("</div></body></html>")
    return "\n".join(h) + "\n"


# ---------------------------------------------------------------- S9 설계안 비교

METRIC_UNITS = {**_FIVE_UNITS, "peak_force": U.FORCE, "peak_time": U.TIME, "impulse": U.IMPULSE,
                "rise_time": U.TIME, "contact_time": U.TIME, "loading_slope": U.FORCE_RATE}
STUDY_METRICS_HEADER = "variant_id,case_id,metric,value,unit,status,error_code"
STUDY_CURVES_HEADER = "variant_id,case_id,curve,x,y,x_unit,y_unit"
_VARIANT_COLORS = ("#2563EB", "#F59E0B", "#10B981", "#8B5CF6", "#EF4444", "#0EA5E9", "#64748B", "#EC4899")
_STUDY_CSS = _CSS + "\n" + "".join(
    f".v{i}{{stroke:{c};fill:none;stroke-width:2}}.sw{i}{{background:{c}}}" for i, c in enumerate(_VARIANT_COLORS)
) + "\n.sw{display:inline-block;width:12px;height:12px;margin:0 4px 0 10px;border-radius:3px;vertical-align:-1px}"


def _curve_name(c: CurveSeries) -> str:
    return "force_displacement" if c.x_kind == AxisKind.DISPLACEMENT else "force_time"


def _study_metrics_csv(result: DesignStudyResult) -> str:
    lines = [STUDY_METRICS_HEADER]
    for v in result.variants:
        for c in v.cases:
            for name, val in c.values:
                lines.append(",".join((v.variant_id, c.case_id, name, _num(val), METRIC_UNITS.get(name, ""),
                                       c.status, c.error_code or "")))
    return "\n".join(lines) + "\n"


def _study_curves_csv(curves: Mapping[tuple[str, str], CurveSeries]) -> str:
    lines = [STUDY_CURVES_HEADER]
    for (vid, cid) in sorted(curves):
        c = curves[(vid, cid)]
        name = _curve_name(c)
        lines += [f"{vid},{cid},{name},{_num(x)},{_num(y)},{c.x_unit},{c.y_unit}"
                  for x, y in zip(c.x.tolist(), c.y.tolist())]
    return "\n".join(lines) + "\n"


def _study_html(result: DesignStudyResult, curves: Mapping[tuple[str, str], CurveSeries]) -> str:
    color = {v.variant_id: i % len(_VARIANT_COLORS) for i, v in enumerate(result.variants)}
    h = _head(f"설계안 비교 {result.study_id}")
    h[-1] = h[-1].replace(_CSS, _STUDY_CSS)
    if result.demo:
        h.append(f'<div class="banner">⚠ {_esc(DEMO_TEXT)}</div>')
    n_ok = sum(1 for v in result.variants if v.status == "ok")
    h.append(f'<section class="card hero"><div><h1>설계안 가상 비교 리포트</h1><p class="meta">스터디 '
             f'<code>{_esc(result.study_id)}</code> · spec_hash <code>{_esc(result.spec_hash)}</code></p></div>'
             f'<div><dl class="kv"><dt>설계안</dt><dd><b>{len(result.variants)}</b>개</dd><dt>성공</dt>'
             f'<dd><span class="badge {"ok" if n_ok == len(result.variants) else "warn"}">{n_ok}</span></dd></dl>'
             f"</div></section>")
    h.append('<section class="card"><h2>설계안</h2>' + _table(
        ("variant_id", "status", "error_codes", "card_ids"),
        [(v.variant_id, v.status, " ".join(v.error_codes) or "-", " ".join(v.card_ids)) for v in result.variants],
        left=4) + "</section>")
    case_ids = sorted({c.case_id for v in result.variants for c in v.cases})
    for cid in case_ids:
        h.append(f'<section class="card"><h2>케이스 {_esc(cid)}</h2>')
        rows = []
        for v in result.variants:
            c = next((x for x in v.cases if x.case_id == cid), None)
            if c is None:
                continue
            if c.status != "ok":   # 실패 설계안: 오류 코드 행
                rows.append((v.variant_id, c.status, "error", "", c.error_code or "-"))
                continue
            for name, val in c.values:
                rows.append((v.variant_id, c.status, name, METRIC_UNITS.get(name, ""), _cell(val)))
        lines = [(f"v{color[v.variant_id]}", curves.get((v.variant_id, cid))) for v in result.variants]
        fig = ""
        if any(c is not None for _, c in lines):
            legend = "".join(f'<span class="sw sw{color[v.variant_id]}"></span>{_esc(v.variant_id)}'
                             for v in result.variants if (v.variant_id, cid) in curves)
            names = {f"v{color[v.variant_id]}": v.variant_id for v in result.variants}
            fig = (f"<figure>{_plot_svg(cid, lines, None, title=f'설계안별 곡선 · {cid}', names=names)}"
                   f"<figcaption>{legend}</figcaption></figure>")
        h.append('<div class="figs"><div>' + _table(("variant_id", "status", "metric", "unit", "value"), rows, left=4)
                 + f"</div>{fig}</div>")
        evs = [(v.variant_id, c.evaluation) for v in result.variants for c in v.cases
               if c.case_id == cid and c.evaluation is not None]
        if evs:
            h.append("<h3>기준 관측 대비 평가</h3>" + _table(
                ("variant_id", "status", "loss", "r2"),
                [(vid, e.status, _cell(e.loss), _cell(e.r2)) for vid, e in evs], left=2))
        h.append("</section>")
    h.append("</div></body></html>")
    return "\n".join(h) + "\n"


# ---------------------------------------------------------------- 가상검증 리포트(19b §8.2)

VERIFY_REPORT = "report.html"
_VERIFY_METRIC_KO = {"max_load": "최대 하중", "stiffness": "초기 강성", "failure_displacement": "파손 변위",
                     "peak_force": "최대 힘", "impulse": "충격량"}
_CELL_STATUS_KO = {"ok": "완료", "failed": "실패", "cancelled": "취소", "not_run": "미실행"}
_SOURCE_KO = {"input": "직접 입력", "default": "PKG 기본", "override": "이 설계안"}
_KIND_KO = {"value": "값 카드", "raw": "원본 카드"}
# 케이스 절: 표는 글이 줄바꿈되지 않는 제 폭, 곡선은 옆(자리가 없으면 아래)
_VERIFY_CSS = (_STUDY_CSS + "\n.vcase{display:flex;flex-wrap:wrap;gap:12px;align-items:flex-start}"
               ".nw td,.nw th{white-space:nowrap}")
_EXCL_KO = {"card": "카드", "material": "재료", "no_link": "연결 없음", "no_condition": "조건 없음", "combo": "조합 미확정",
            "compile": "컴파일 오류"}


class _Line:
    """`_plot_svg`가 읽는 곡선 칸(x·y·x_kind·x_unit)만 가진 표시용 곡선(CurveSeries의 x 증가 검사 없이)."""
    __slots__ = ("x", "y", "x_kind", "x_unit")

    def __init__(self, c: CellCurve) -> None:
        ms = c.x_kind == AxisKind.TIME and c.x_unit == "s"
        self.x = np.asarray(c.x, dtype=np.float64) * (1000.0 if ms else 1.0)
        self.y = np.asarray(c.y, dtype=np.float64)
        self.x_kind = c.x_kind
        self.x_unit = "ms" if ms else c.x_unit


def _short(v: float | None) -> str:
    """지표 값(유효 숫자 4자리, 화면 표와 같은 정도)."""
    return "-" if v is None else f"{float(v):.4g}"


def _diff_text(v: float | None) -> str:
    return "-" if v is None else f"{float(v):+.1f}%"


def _verify_materials(result: VerifyRunResult) -> list[tuple[object, ...]]:
    rows: list[tuple[object, ...]] = []
    for v in result.variants:
        first = True
        if v.error:
            rows.append((v.label, v.package_id, "-", f"설계안 제외: {v.error}", "-", "-", "-"))
            first = False
        for m in v.materials:
            card = "직접 입력" if m.source == "input" else (m.name or m.card_id) + (" (수정됨)" if m.edited else "")
            rows.append((v.label if first else "", v.package_id if first else "", m.material, card,
                         _SOURCE_KO.get(m.source, m.source), _KIND_KO.get(m.kind, m.kind or "-"),
                         m.sha256[:8] if m.sha256 else "-"))
            first = False
        if first:
            rows.append((v.label, v.package_id, "-", "-", "-", "-", "-"))
    return rows


def _verify_html(result: VerifyRunResult, curves: Mapping[str, Sequence[CellCurve]]) -> str:
    """가상검증 리포트(결정적: 시각·run_id 없음 — 같은 result·곡선이면 같은 바이트). S9 `_study_html` 틀 재사용."""
    color = {v.variant_id: i % len(_VARIANT_COLORS) for i, v in enumerate(result.variants)}
    labels = {v.variant_id: v.label for v in result.variants}
    h = _head("가상검증 리포트")
    h[-1] = h[-1].replace(_CSS, _VERIFY_CSS)
    if result.demo:
        h.append(f'<div class="banner">⚠ {_esc(DEMO_TEXT)}</div>')
    n = result.counts
    kind = "ok" if n.ok == n.planned and n.planned else ("warn" if n.ok else "bad")
    h.append('<section class="card hero"><div><h1>가상검증 리포트</h1><p class="meta">최적화 없이 고른 재료로 바로 해석한 '
             f'설계안 × 케이스 결과 · 프로필 <code>{_esc(result.profile_id)}</code> · 솔버 '
             f'<code>{_esc(result.solver_ref)}</code></p><p class="meta">계획 <code>{_esc(result.plan_hash[:8])}</code> · '
             f'설정 <code>{_esc(result.study_hash[:8])}</code> (실행할 때 고정 — 라이브러리·PKG를 나중에 바꿔도 이 결과는 '
             f'그대로)</p></div><div><dl class="kv"><dt>설계안 × 케이스</dt><dd><b>{len(result.variants)} × '
             f'{len(result.cases)}</b></dd><dt>해석</dt><dd>{n.planned}회</dd><dt>완료</dt><dd><span class="badge {kind}">'
             f'{n.ok}/{n.planned}</span></dd><dt>실패 · 취소 · 미실행</dt><dd>{n.failed} · {n.cancelled} · {n.not_run}</dd>'
             f'<dt>제외</dt><dd>{n.excluded}칸</dd></dl></div></section>')
    h.append('<section class="card nw"><h2>설계안</h2>' + _table(
        ("설계안", "PKG", "재료 키", "카드", "출처", "종류", "sha256"), _verify_materials(result), left=7) + "</section>")
    cells = {(c.variant_id, c.case_id): c for c in result.cells}
    excl = {(x.variant_id, x.case_id): x for x in result.excluded}
    for case in result.cases:
        units = dict(zip(case.metrics, case.units))
        head = f"케이스 {case.case_id} · {case.test_id}" + (f" · 조건 {case.condition_id}" if case.condition_id else "")
        h.append(f'<section class="card"><h2>{_esc(head)}</h2>')
        rows: list[tuple[object, ...]] = []
        for v in result.variants:
            key = (v.variant_id, case.case_id)
            x = excl.get(key)
            if x is not None:
                rows.append((v.label, f"제외({_EXCL_KO.get(x.code, x.code)})", "-", "-", "-", "-", "-"))
                continue
            c = cells.get(key)
            if c is None:
                continue
            status = _CELL_STATUS_KO.get(c.status, c.status) + (f" {c.error_code}" if c.error_code else "")
            if c.status != "ok":
                rows.append((v.label, status, "-", "-", "-", "-", "-"))
                continue
            obs, diff = dict(c.observed), dict(c.diff_pct)
            for i, (name, val) in enumerate(c.metrics):
                rows.append((v.label if i == 0 else "", status if i == 0 else "", _VERIFY_METRIC_KO.get(name, name),
                             units.get(name, METRIC_UNITS.get(name, "")), _short(val), _short(obs.get(name)),
                             _diff_text(diff.get(name))))
        table = _table(("설계안", "상태", "지표", "단위", "해석", "시험", "차이"), rows, left=4)
        lines: list[tuple[str, object]] = []
        names: dict[str, str] = {}
        for c in curves.get(case.case_id, ()):
            cls = "obs" if c.source == "observed" else f"v{color.get(c.variant_id, 0)}"
            names[cls] = "시험" if c.source == "observed" else (c.label or labels.get(c.variant_id, c.variant_id))
            lines.append((cls, _Line(c)))
        fig = ""
        if lines:
            what = "하중–시간" if any(ln.x_kind == AxisKind.TIME for _, ln in lines) else "하중–변위"  # type: ignore[attr-defined]
            cap = "설계안 = 실선, 시험 = 회색 점선" if any(cls == "obs" for cls, _ in lines) else "설계안 = 실선"
            fig = (f"<figure>{_plot_svg(case.case_id, lines, None, title=f'{case.case_id} · {what}', names=names)}"  # type: ignore[arg-type]
                   f"<figcaption>{cap}</figcaption></figure>")
        h.append(f'<div class="vcase nw"><div>{table}</div>{fig}</div>')
        notes = sorted({c.note for (vid, cid), c in cells.items() if cid == case.case_id and c.note})
        notes += [f"{labels.get(c.variant_id, c.variant_id)}: {c.detail}" for c in result.cells
                  if c.case_id == case.case_id and c.status != "ok" and c.detail]
        if notes:
            h.append("<ul>" + "".join(f"<li>{_esc(t)}</li>" for t in notes) + "</ul>")
        h.append("</section>")
    if result.excluded:
        h.append('<section class="card"><h2>제외한 칸</h2><p class="meta">제외 칸은 실행하지 않았습니다(실행을 막지 않음).'
                 '</p><div class="nw">' + _table(("설계안", "케이스", "사유", "내용"),
                                 [(labels.get(x.variant_id, x.variant_id), x.case_id, _EXCL_KO.get(x.code, x.code),
                                   x.reason) for x in result.excluded], left=4) + "</div></section>")
    h.append('<p class="meta">지표는 시험 종류별 자동: 굽힘 = 최대 하중·초기 강성·파손 변위, 충격 = 최대 힘·충격량. '
             "시험 데이터가 있는 케이스만 '시험'·'차이'를 채웁니다.</p>")
    h.append("</div></body></html>")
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

    def render_study(self, result: DesignStudyResult, curves: Mapping[tuple[str, str], CurveSeries],
                     target: WorkspaceRef) -> Sequence[ArtifactRef]:
        base = target.path
        return [
            self._files.write_bytes_atomic(f"{base}/comparison_report.html",
                                           _study_html(result, curves).encode("utf-8"), kind="study_report"),
            self._files.write_bytes_atomic(f"{base}/metrics_summary.csv",
                                           _study_metrics_csv(result).encode("utf-8"), kind="study_metrics_csv"),
            self._files.write_bytes_atomic(f"{base}/curves_overlay.csv",
                                           _study_curves_csv(curves).encode("utf-8"), kind="study_curves_csv"),
        ]

    def render_verify(self, result: VerifyRunResult, curves: Mapping[str, Sequence[CellCurve]],
                      target: WorkspaceRef) -> Sequence[ArtifactRef]:
        """가상검증 리포트 `<target>/report.html`(19b §8.2, 결정적)."""
        return [self._files.write_bytes_atomic(f"{target.path}/{VERIFY_REPORT}",
                                               _verify_html(result, curves).encode("utf-8"), kind="verify_report")]
