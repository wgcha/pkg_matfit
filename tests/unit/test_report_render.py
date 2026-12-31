from __future__ import annotations

import dataclasses
import re
from html.parser import HTMLParser

import numpy as np

from ap_pkg_matfit.application.publish_service import CurveOverlay, ReportData, StageReport, ValidationCase
from ap_pkg_matfit.domain.bend_strength import SURFACE_NOTE, UNBONDED, BeamStress, BreakLoad, LayerFactor, StageStrength, case_strength
from ap_pkg_matfit.domain.curves import AxisKind, CurveBand, CurveSeries, MetricSummary
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.objectives import (
    Evaluation, GateDecision, GateReason, MetricResult, PairOutcome, RankSummary,
)
from ap_pkg_matfit.domain.optimization import CandidateEvaluation
from ap_pkg_matfit.domain.refs import ArtifactRef, WorkspaceRef
from ap_pkg_matfit.domain.specimen_load import BACKING, SENSOR, SPECIMEN, LoadLine, SpecimenLoad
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
    assert "예제 결과" not in a.decode("utf-8")
    r.render(dataclasses.replace(_data(), demo=True), WorkspaceRef("c"))
    c = (tmp_path / "c/report.html").read_text(encoding="utf-8")
    assert "예제 결과(가상 시험 데이터·가상 솔버) — 실제 물성 아님" in c and 'class="banner"' in c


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


# ---------------------------------------------------------------- 소재에 가해진 하중(단계 33)

def _loads() -> tuple[SpecimenLoad, ...]:
    def line(key: str, label: str, peak: float, kind: AxisKind = AxisKind.TIME) -> LoadLine:
        x = np.linspace(0.0, 2.0e-4 if kind == AxisKind.TIME else 0.5, 5001)
        return LoadLine(key, label, CurveSeries(x, peak * np.sin(np.pi * x / x[-1]), kind, AxisKind.FORCE,
                                                "s" if kind == AxisKind.TIME else "mm", "N", None))
    return (SpecimenLoad("static_fit", "c0002", "case_a", (line(SPECIMEN, "소재 하중(시험이 재는 하중)", 40.0, AxisKind.DISPLACEMENT),), "직접 누름"),
            SpecimenLoad("impact_fit", "c0003", "imp_a", (line(SPECIMEN, "소재 하중(팁이 보드에 준 힘)", 80.0),
                                                          line(BACKING, "받침판이 패키지를 받친 힘", 60.0),
                                                          line(SENSOR, "센서 하중(시험과 견준 값)", 48.0)), "팁과 보드 <면>"),
            SpecimenLoad("impact_fit", "c0003", "imp_b", (), "결과 파일을 읽지 못함"),
            SpecimenLoad("holdout", "c0001", "check_a", (line(SPECIMEN, "소재 하중", 30.0),), "검증 해석"))


def test_specimen_load_section_and_csv(tmp_path):
    files = LocalProjectFiles(tmp_path)
    data = dataclasses.replace(_data(), loads=_loads(), validation=(ValidationCase(CurveOverlay("check_a", _curve(1.0, AxisKind.TIME), None, None), None),))
    refs = HtmlReportRenderer(files).render(data, WorkspaceRef("runs/run-x/publish"))
    assert [r.path.rpartition("/")[2] for r in refs] == ["report.html", "parameters.csv", "metrics.csv", "specimen_load.csv"]
    page = files.read_bytes(refs[0].path).decode("utf-8")
    cards = page.split('<section class="card">')
    static, impact, check = (next(c for c in cards if c.startswith(f"<h2>{t}")) for t in ("단계 static_fit", "단계 impact_fit", "검증 케이스"))
    for part, case in ((static, "case_a"), (impact, "imp_a"), (check, "check_a")):
        assert part.count("<h3>소재에 가해진 하중</h3>") == 1 and f"{case} · 소재에 가해진 하중</text>" in part
    # 최대·충격량·비율: 80 N 반정현 0.2 ms → 2/π · 80 · 2e-4 N·s
    assert "<td>80</td><td>-</td><td>0.0001 s</td><td>0.0101859</td>" in impact
    assert "<td>60</td><td>75%</td>" in impact and "<td>48</td><td>60%</td>" in impact
    assert "imp_b</b>: 결과 파일을 읽지 못함" in impact and "팁과 보드 &lt;면&gt;" in impact and "specimen_load.csv" in impact
    assert "<td>40</td><td>-</td><td>0.25 mm</td><td>-</td>" in static and "시간은 해석을" not in static
    assert "href=" not in page and "src=" not in page
    # 그림은 점을 줄이되 표(CSV)에는 모두 들어간다
    points = [ln.count(",") for ln in re.findall(r'<polyline [^>]*stroke:#EA580C[^>]*points="([^"]*)"', page)]
    assert len(points) == 3 and max(points) <= 2002
    assert len(files.read_bytes(refs[3].path).decode("utf-8").splitlines()) == 1 + 3 * 5001


def test_report_says_why_there_is_no_specimen_load(tmp_path):
    files = LocalProjectFiles(tmp_path)
    data = dataclasses.replace(_data(), loads=(SpecimenLoad("impact_fit", "c0003", "imp_a", (), "GPU 결과라 없음"),))
    refs = HtmlReportRenderer(files).render(data, WorkspaceRef("p"))
    page = files.read_bytes(refs[0].path).decode("utf-8")
    assert len(refs) == 3 and "GPU 결과라 없음" in page and "specimen_load.csv" not in page


def _strengths(chosen: int | None = None) -> tuple[StageStrength, ...]:
    beam = BeamStress((LayerFactor(0, "sub", "sub", 2.0), LayerFactor(1, "die", "die", 1.5), LayerFactor(2, "mold", "emc", None)),
                      "", 12.0, 1.0)
    loads = [BreakLoad("r01", 40.0, 0.4), BreakLoad("r02", 44.0, 0.5), BreakLoad("r03", 42.0, 0.6, dropped=False)]
    return (StageStrength("static_fit", (
        case_strength("case_a", beam, loads, chosen=chosen, references={"die": (50.0, 60.0)}),
        case_strength("case_b", BeamStress(reason=UNBONDED.format(names="die")), []))),)


def test_strength_table_notes_and_csv(tmp_path):
    """그 단계의 곡선 아래에 층별 표와 까닭·알림, 옆에 반복·층마다 한 줄인 CSV(계약 stage38 §7)."""
    files = LocalProjectFiles(tmp_path)
    refs = HtmlReportRenderer(files).render(dataclasses.replace(_data(), strengths=_strengths()), WorkspaceRef("p"))
    assert refs[-1].kind == "bend_strength_csv" and refs[-1].path == "p/bend_strength.csv"
    page = (tmp_path / "p/report.html").read_text(encoding="utf-8")
    stage = page.split("<h2>단계 static_fit")[1].split("<h2>단계 impact_fit")[0]
    assert page.count("<h3>강도(시험 최대 하중에서 계산)</h3>") == stage.count("<h3>강도(시험 최대 하중에서 계산)</h3>") == 1
    assert stage.index("겹쳐 보기") < stage.index("강도(시험 최대 하중에서 계산)")
    for text in ("1 sub", "84.0 ± 4.0", "63.0 ± 3.0", "50 ~ 60", "최대 하중 때의 응력", "압축", "반복 시험 3개의 첫 파손 하중 42.0 ± 2.0 N",
                 "r03: 하중이 급락하지 않았습니다", "아래층과 붙지 않은 층(die)", SURFACE_NOTE, "파손한 층을 6번 탭의"):
        assert text in stage, text
    rows = (tmp_path / "p/bend_strength.csv").read_text(encoding="utf-8").splitlines()
    assert rows[0] == "stage_id,case_id,replicate,force_n,layer,material,stress_mpa,meaning"
    assert len(rows) == 1 + 3 * 2 and rows[1] == "static_fit,case_a,r01,40,1,sub,80,at_peak"

    HtmlReportRenderer(files).render(dataclasses.replace(_data(), strengths=_strengths(chosen=1)), WorkspaceRef("q"))
    page = (tmp_path / "q/report.html").read_text(encoding="utf-8")
    assert "<td>강도</td>" in page and "<td>이 응력까지 견딤</td>" in page and "파손한 층을 6번 탭의" not in page
    assert "고른 층의 값이 참고값표 범위(50 ~ 60 MPa) 밖입니다" in page and "박리" in page
    meanings = [r.split(",")[-1] for r in (tmp_path / "q/bend_strength.csv").read_text(encoding="utf-8").splitlines()[1:]]
    assert meanings == ["at_least", "strength", "at_least", "strength", "at_least", "at_least"]      # r03은 급락이 없어 하한


def test_reasons_alone_make_no_csv(tmp_path):
    files = LocalProjectFiles(tmp_path)
    only = (StageStrength("static_fit", _strengths()[0].cases[1:]),)
    refs = HtmlReportRenderer(files).render(dataclasses.replace(_data(), strengths=only), WorkspaceRef("p"))
    page = (tmp_path / "p/report.html").read_text(encoding="utf-8")
    assert "아래층과 붙지 않은 층(die)" in page and SURFACE_NOTE not in page and "bend_strength.csv" not in page
    assert [r.kind for r in refs] == ["report", "parameters_csv", "metrics_csv"]
    assert not (tmp_path / "p/bend_strength.csv").exists()


def test_a_stage_judged_before_failure_marks_where_it_stopped(tmp_path):
    """견준 마지막 변위에 점선과 글, 견주지 않은 지표는 미달이 아니라 '견주지 않음', 강성은 판정에 쓴 값(계약 stage38 §3 끝)."""
    data = _data()
    stage = data.stages[0]
    far = MetricSummary(55.0, 90.0, 60.0, 700.0, 2.0, True)              # 해석이 파손을 못 맞춘 요약
    best = stage.best
    evs = tuple(dataclasses.replace(e, metrics=(MetricResult("stiffness", "N/mm", 41.5, 40.5, 2.4, "pass"),), compare_until=0.6)
                for e in best.evaluations)
    stage = dataclasses.replace(
        stage, best=dataclasses.replace(best, evaluations=evs), compared=("stiffness",), unchecked=("emc.tens_strain",),
        summaries=(stage.summaries[0], ("case_a:simulated", far)),
        overlays=tuple(dataclasses.replace(ov, compare_until=0.6) for ov in stage.overlays))
    files = LocalProjectFiles(tmp_path)
    HtmlReportRenderer(files).render(dataclasses.replace(data, stages=(stage, data.stages[1])), WorkspaceRef("p"))
    page = (tmp_path / "p/report.html").read_text(encoding="utf-8")
    assert page.count("여기까지 맞춤</text>") == 2 and page.count("stroke-dasharray:4 3") == 2       # 케이스마다 하나, 충격 단계는 없음
    kpis = page.split('<div class="kpis">')[1].split("<h3>")[0]
    assert kpis.count("견주지 않음") == 4 and 'badge bad' not in kpis and 'badge ok">2.4%' in kpis
    assert "40.5" in kpis and "시험 41.5" in kpis
    assert "물성 카드의 파손값(emc.tens_strain)은 재료 표의 값이고 이 단계에서 확인하지 않았습니다" in page


def test_other_reports_do_not_mention_strength(tmp_path):
    files = LocalProjectFiles(tmp_path)
    HtmlReportRenderer(files).render(_data(), WorkspaceRef("p"))
    page = (tmp_path / "p/report.html").read_text(encoding="utf-8")
    for text in ("강도(시험", "여기까지 맞춤", "견주지 않음", "확인하지 않았습니다", "bend_strength"):
        assert text not in page
    assert sorted(f.name for f in (tmp_path / "p").iterdir()) == ["metrics.csv", "parameters.csv", "report.html"]
