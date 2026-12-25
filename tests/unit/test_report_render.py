from __future__ import annotations

from html.parser import HTMLParser

import numpy as np

from ap_pkg_matfit.application.publish_service import CurveOverlay, ReportData, StageReport, ValidationCase
from ap_pkg_matfit.domain.curves import AxisKind, CurveBand, CurveSeries, MetricSummary
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.objectives import (
    Evaluation, GateDecision, GateReason, MetricResult, PairOutcome, RankSummary,
)
from ap_pkg_matfit.domain.optimization import CandidateEvaluation
from ap_pkg_matfit.domain.refs import ArtifactRef, WorkspaceRef
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.reporting.render import METRIC_HEADER, PARAM_HEADER, HtmlReportRenderer


def _curve(scale: float, kind=AxisKind.DISPLACEMENT) -> CurveSeries:
    x = np.linspace(0.0, 1.0, 11)
    return CurveSeries(x, scale * 40.0 * x, kind, AxisKind.FORCE, "mm" if kind == AxisKind.DISPLACEMENT else "s",
                       "N", source_sha256=None)


def _band() -> CurveBand:
    x = np.linspace(0.0, 1.0, 11)
    m = 40.0 * x
    return CurveBand(x, m, 0.95 * m, 1.05 * m, 0.02 * m, np.full(11, 2.0), 2, AxisKind.DISPLACEMENT, "mm", "N",
                     "ok", ("a", "b"))


def _cand(cid: str, keys: dict, loss: float) -> CandidateEvaluation:
    evs = tuple(Evaluation(case, (MetricResult("max_load", "N", 40.0, 39.0, 2.5, "challenge_pass"),
                                  MetricResult("stiffness", "N/mm", 40.0, 38.0, 5.0, "challenge_pass")),
                           0.99, True, "evaluated", loss) for case in ("case_b", "case_a"))
    return CandidateEvaluation(cid, "static_fit", ParameterSet.of(keys), ("j1", "j2"), evs, "evaluated", loss)


def _data() -> ReportData:
    c1 = _cand("c0002", {"emc.static_e": 2.0e4, "die.static_e": 1.3e5}, 0.1)
    c2 = _cand("c0001", {"emc.static_e": 2.1e4, "die.static_e": 1.2e5}, 0.2)
    ms = MetricSummary(40.0, 40.0, 20.0, 300.0, 1.0, True)
    gate = GateDecision("static_fit", "bending_qualification_v1", "stop", "passed", (), "h" * 64, True)
    s1 = StageReport("static_fit", gate, c1, (c1, c2),
                     (("case_a:observed", ms), ("case_a:simulated", ms)),
                     (CurveOverlay("case_a", _curve(1.0), _curve(0.98), _band()),
                      CurveOverlay("case_b", _curve(1.0), None, None)))
    g2 = GateDecision("impact_fit", "impact_qualification_v1", "stop", "stop",
                      (GateReason("METRIC_FAIL", "imp_a", "peak_force: 20% > 10%"),), "h" * 64, False)
    s2 = StageReport("impact_fit", g2, None, (), (), (CurveOverlay("imp_a", _curve(1.0, AxisKind.TIME), None,
                                                                    None),))
    rank = RankSummary("drop", 1, 0, 0, 0, "evaluated", (PairOutcome("spec_a", "spec_b", "agree"),))
    return ReportData("run-x", "partial", "gate_blocked", (s1, s2), (rank,), None,
                      (ArtifactRef("ds-1", "inputs/normalized/ds-1/meta.json", "dataset_meta", 1, "s" * 64),),
                      ("gate:impact_fit:stop:METRIC_FAIL:imp_a",),
                      units=(("die.static_e", "MPa"), ("emc.static_e", "MPa")),
                      roles=(("die.static_e", "static"), ("emc.static_e", "static")))


class _Collect(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[str] = []
        self.attrs: list[tuple[str, str | None]] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attrs += attrs


def test_html_self_contained_with_svg_per_overlay(tmp_path):
    data = _data()
    refs = HtmlReportRenderer(LocalProjectFiles(tmp_path)).render(data, WorkspaceRef("runs/run-x/publish"))
    assert [r.path.rsplit("/", 1)[-1] for r in refs] == ["report.html", "parameters.csv", "metrics.csv"]
    text = (tmp_path / "runs/run-x/publish/report.html").read_text(encoding="utf-8")
    p = _Collect()
    p.feed(text)
    p.close()
    assert "script" not in p.tags and "link" not in p.tags and "img" not in p.tags
    assert not [v for k, v in p.attrs if k in ("src", "href")]
    n_overlays = sum(len(s.overlays) for s in data.stages)
    assert p.tags.count("svg") == n_overlays == 3
    assert p.tags.count("polygon") == 1 and p.tags.count("polyline") == 4   # 밴드 1, 관측 3 + 해석 1
    assert "부분 결과" in text and "지표 오차 기준 초과" in text and "변위 [mm]" in text and "힘 [N]" in text
    assert "합격 기준 미달로 멈춤" in text and "합격 판정:" in text and "<b>멈춤</b>" in text and "<b>통과</b>" in text
    for name in ("강성", "최대 하중", "파괴 에너지", "파괴 응력", "파괴 변위"):
        assert name in text


def test_no_english_codes_or_headers_in_html(tmp_path):
    import re

    HtmlReportRenderer(LocalProjectFiles(tmp_path)).render(_data(), WorkspaceRef("o"))
    text = (tmp_path / "o/report.html").read_text(encoding="utf-8")
    visible = re.sub(r"<style>.*?</style>", "", text, flags=re.S)
    cells = re.findall(r"<th[^>]*>(.*?)</th>", visible)
    for bad in ("decision_id", "set_id", "comparable_pairs", "inversions", "ties", "undetermined", "outcome",
                "case:source", "key", "value", "path", "sha256", "status", "metric", "unit", "a", "b"):
        assert bad not in cells, bad
    for code in ("succeeded", "gate_blocked", "partial", "METRIC_FAIL", "agree", "inversion", "continue_with_warning",
                 "Gate", "Lock", "loss", "result_hash", "policy_id", "time_utc"):
        assert code not in re.sub(r"<[^>]+>", " ", visible).replace("ArtifactRef", ""), code


def test_csv_headers_and_rows(tmp_path):
    HtmlReportRenderer(LocalProjectFiles(tmp_path)).render(_data(), WorkspaceRef("out"))
    params = (tmp_path / "out/parameters.csv").read_bytes().decode("utf-8")
    assert "\r" not in params
    lines = params.splitlines()
    assert lines[0] == PARAM_HEADER and len(lines) == 1 + 2 * 2
    assert lines[1] == "static_fit,c0001,false,die.static_e,120000.0,MPa,static"   # 후보·키 정렬
    assert lines[3].startswith("static_fit,c0002,true,die.static_e,")
    metrics = (tmp_path / "out/metrics.csv").read_text(encoding="utf-8").splitlines()
    assert metrics[0] == METRIC_HEADER
    rows = [r.split(",") for r in metrics[1:]]
    assert all(len(r) == 11 for r in rows)
    # 후보 2 × 케이스 2 × 지표 2 + 최적 후보 case_a의 5대 지표 중 목적함수 밖 3개(summary)
    assert len(rows) == 2 * 2 * 2 + 3
    summary = [r for r in rows if r[8] == "summary"]
    assert {r[3] for r in summary} == {"failure_energy", "failure_stress", "failure_displacement"}
    assert all(r[1] == "c0002" and r[2] == "case_a" for r in summary)
    assert [r[2] for r in rows[:4]] == ["case_a", "case_a", "case_b", "case_b"]


def test_demo_banner_and_deterministic_bytes(tmp_path):
    import dataclasses

    r = HtmlReportRenderer(LocalProjectFiles(tmp_path))
    r.render(_data(), WorkspaceRef("a"))
    r.render(_data(), WorkspaceRef("b"))
    a = (tmp_path / "a/report.html").read_bytes()
    assert a == (tmp_path / "b/report.html").read_bytes()          # 같은 입력 같은 바이트
    assert "시험용 데이터" not in a.decode("utf-8")
    r.render(dataclasses.replace(_data(), demo=True), WorkspaceRef("c"))
    c = (tmp_path / "c/report.html").read_text(encoding="utf-8")
    assert "시험용 데이터(가상 솔버·가상 시험 데이터) — 실제 물성 아님" in c and 'class="banner"' in c


def test_force_time_stages_and_validation_cases_show_metric_errors(tmp_path):
    """5대 지표 요약이 없는 하중–시간 단계와 검증 케이스에는 지표마다 시험·해석·오차를 적는다. 하중–변위 단계는 그대로다."""
    import dataclasses

    def ev(case: str) -> Evaluation:
        return Evaluation(case, (MetricResult("peak_force", "N", 100.0, 96.0, 4.0, "challenge_pass"),
                                 MetricResult("contact_time", "s", 4.0e-4, 5.0e-4, 25.0, "fail")), 0.98, None, "evaluated", 0.04)
    data = _data()
    static, impact = data.stages
    best = dataclasses.replace(static.best, candidate_id="c0009", evaluations=(ev("imp_a"),))
    stage = dataclasses.replace(impact, best=best, unscored=("contact_time",))
    check = CurveOverlay("imp_slow", _curve(1.0, AxisKind.TIME), _curve(0.9, AxisKind.TIME), None)
    lost = CurveOverlay("imp_lost", _curve(1.0, AxisKind.TIME), None, None)
    r = HtmlReportRenderer(LocalProjectFiles(tmp_path))
    r.render(dataclasses.replace(data, stages=(static, stage), validation=(
        ValidationCase(check, ev("imp_slow")), ValidationCase(lost, None))), WorkspaceRef("new"))
    r.render(data, WorkspaceRef("old"))
    new, old = ((tmp_path / d / "report.html").read_text(encoding="utf-8") for d in ("new", "old"))

    def between(text: str, a: str, b: str) -> str:
        return text[text.index(a):text.index(b)]
    first = ("<h2>단계 static_fit</h2>", "<h2>단계 impact_fit</h2>")
    assert between(new, *first) == between(old, *first)
    row = "".join(f'<td class="l">{v}</td>' for v in ("imp_a", "최대 힘", "N")) + "".join(
        f"<td>{v}</td>" for v in ("100", "96", "4.0%", "엄격 기준 통과"))
    fast = between(new, "<h2>단계 impact_fit</h2>", "<h2>검증 케이스 순위 비교</h2>")
    assert row in fast and "<td>25.0%</td><td>참고(점수에 안 들어감)</td>" in fast
    checks = between(new, "<h2>검증 케이스 순위 비교</h2>", "<h2>입력</h2>")
    assert row.replace("imp_a", "imp_slow") in checks and "<td>25.0%</td><td>기준 초과</td>" in checks
    assert checks.count("<svg") == 2 and "견주지 못한 케이스: imp_lost" in checks
    assert "<svg" not in between(old, "<h2>검증 케이스 순위 비교</h2>", "<h2>입력</h2>")


def test_a_filtered_stage_draws_the_judged_curves_thick(tmp_path):
    """거르는 단계만 곡선이 넷이다: 거르지 않은 시험·해석은 옅고 가늘게, 판정에 쓴 거른 곡선은 굵게. 다른 단계의 그림은 그대로다."""
    import dataclasses
    import re

    t = np.linspace(0.0, 4.0e-4, 401)
    force = np.where(t < 1.0e-4, 800.0, 0.0) + 2000.0 * np.exp(-t / 1.0e-4) * np.sin(2 * np.pi * 2.8e4 * t)
    test, sim = (CurveSeries(t, k * force, AxisKind.TIME, AxisKind.FORCE, "s", "N", None) for k in (1.0, 0.9))
    data = _data()
    static, impact = data.stages
    stage = dataclasses.replace(impact, overlays=(CurveOverlay("shear_a", test, sim, None),), lowpass_hz=5000.0)
    late = ValidationCase(CurveOverlay("shear_b", test, None, None), None, (), 5000.0)
    r = HtmlReportRenderer(LocalProjectFiles(tmp_path))
    r.render(dataclasses.replace(data, stages=(static, stage), validation=(late,)), WorkspaceRef("new"))
    r.render(data, WorkspaceRef("old"))
    new, old = ((tmp_path / d / "report.html").read_text(encoding="utf-8") for d in ("new", "old"))

    def svg(text: str, case: str) -> str:
        return re.search(rf'<svg [^>]*aria-label="{case}">.*?</svg>', text)[0]
    drawn = svg(new, "shear_a")
    lines = {c: (style, [float(p.split(",")[1]) for p in points.split()]) for c, style, points in
             re.findall(r'<polyline class="([\w-]+)" style="([^"]+)" points="([^"]+)"', drawn)}
    width = {c: float(re.search(r"stroke-width:([\d.]+)", style)[1]) for c, (style, _y) in lines.items()}
    assert set(lines) == {"obs-raw", "sim-raw", "obs", "sim"}
    assert width["obs"] == width["sim"] > 2 * width["obs-raw"] == 2 * width["sim-raw"]
    assert min(lines["obs"][1]) > min(lines["obs-raw"][1]) + 50                     # 거른 꼭대기가 거르지 않은 꼭대기보다 낮다
    for name in ("시험", "해석"):
        assert f"{name} · 5 kHz로 거른 곡선(판정에 씀)" in drawn and f"{name} · 거르지 않은 곡선" in drawn
    checked = svg(new, "shear_b")
    assert checked.count("<polyline") == 2 and "5 kHz로 거른 곡선(지표에 씀)" in checked and "해석" not in checked
    assert [svg(new, c) for c in ("case_a", "case_b")] == [svg(old, c) for c in ("case_a", "case_b")]
    assert new[:new.index("</style>")] == old[:old.index("</style>")]
