"""테이프 고속 전단의 초기값 추정과 되찾기(단계 30 B2): 추정 → 적용 → 저장 → 가상 솔버 실행, 전단이 채우는 자기 기준 속도, 거른 최대 충격력의
이름, 노멀과 전단을 한 계획에서 맞춘 카드. 재료·치수는 일반 예시값이고 측정 데이터는 빠른 계산기로 만든 가상 데이터다."""
from __future__ import annotations

import csv
import html
import json
import math

import pytest

from ap_pkg_matfit.application.dupont_fit import SHEAR, dupont_fit_for
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.fit_advisor import advisor_for
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TAPE_SHEAR, TAPE_STATIC
from ap_pkg_matfit.ui import run_data
from tests.fixtures import tape_impact as normal
from tests.fixtures.approval_helpers import decision
from tests.fixtures.make_project import submit_and_run
from tests.fixtures.shear_flow import OWN_RATES, TRUTH, apply, estimate, make_flow_project
from tests.fixtures.tape_impact import add_measured_dataset, tape_impact_registered, write_impact_recipe
from tests.fixtures.tape_shear import BASELINE, NORMAL_FRAME, NORMAL_KEYS, SHEAR_KEYS, SHEAR_RATES, stage, tape_shear_registered

S0, G2C, S1, G2C_INF = (*SHEAR_KEYS, *SHEAR_RATES)
LABEL = "최대 충격력(5 kHz로 거른 값)"


@pytest.fixture(scope="module", autouse=True)
def registered():  # noqa: ANN201
    with tape_impact_registered(), tape_shear_registered():
        yield


def run(fx, app, *stages: str):  # noqa: ANN001, ANN201
    """실행하고 (실행 ID, 단계마다의 결과 폴더, 모든 단계가 찾은 값). 모든 단계가 합격해야 한다."""
    rid = submit_and_run(app, write_impact_recipe(fx.root, stages, package="shear_a"))
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    folders = sorted((fx.root / "runs" / rid / "results").glob("stage*"))
    best: dict[str, float] = {}
    for d in folders:
        assert read(d / "gate.json")["outcome"] == "passed"
        best.update(read(d / "stage_result.json")["best_parameters"]["values"])
    return rid, folders, best


def read(path) -> dict:  # noqa: ANN001
    return json.loads(path.read_text(encoding="utf-8"))


def strength(rate: float) -> float:
    return TRUTH[S0] + TRUTH[S1] * math.log(rate / BASELINE["tape.coh_edot_s"])


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_one_speed_card_is_recovered(tmp_path, seed):
    fx, app = make_flow_project(tmp_path, seed=seed)
    found = estimate(app, ["shear_2"])
    assert set(apply(app, found)) == set(SHEAR_KEYS) and not found.failed
    _rid, (folder,), best = run(fx, app, stage(TAPE_SHEAR, "card", ["shear_2"], SHEAR_KEYS, evaluations=8))
    rate = dupont_fit_for(app, TAPE_SHEAR.test_id).judge(["shear_2"], rated=False)[0].rate
    assert best[S0] == pytest.approx(strength(rate), rel=0.05) and best[G2C] == pytest.approx(TRUTH[G2C_INF], rel=0.03)
    assert {v["key"] for v in read(folder / "estimate_check.json")["values"]} == set(SHEAR_KEYS)


def test_rate_terms_on_a_static_enf(tmp_path):
    fx, app = make_flow_project(tmp_path, enf=True)
    app.project_service.update_baseline({k: TRUTH[k] for k in SHEAR_KEYS})
    found = estimate(app, ["shear_2", "shear_3"], rates=True)
    picked = apply(app, found)
    assert {k: picked[k] for k in OWN_RATES} == dict.fromkeys(OWN_RATES, 2.0)
    assert picked[S1] == pytest.approx(TRUTH[S1], rel=0.1) and picked[G2C_INF] == pytest.approx(TRUTH[G2C_INF], rel=0.03)
    _rid, folders, best = run(fx, app, stage(TAPE_STATIC, "static", ["enf_1"], SHEAR_KEYS, evaluations=8, lock="v"),
                              stage(TAPE_SHEAR, "high", ["shear_2", "shear_3"], SHEAR_RATES, evaluations=8, lock_from="static.v"))
    assert best[G2C] == pytest.approx(TRUTH[G2C], rel=0.15) and best[G2C_INF] == pytest.approx(TRUTH[G2C_INF], rel=0.05)
    assert all(read(d / "estimate_check.json")["values"] for d in folders)


def test_a_slow_shear_base_says_what_the_static_values_mean(tmp_path):
    fx, app = make_flow_project(tmp_path, slow=True)
    found = estimate(app, ["shear_1", "shear_2", "shear_3"], rates=True)
    values = {v.key: v for v in found.values}
    rate = values[OWN_RATES[0]].value
    assert values[OWN_RATES[1]].value == rate > 5000 and values[S0].value == pytest.approx(strength(rate), rel=0.03)
    assert not values[S1].can_fit and values[G2C_INF].value == pytest.approx(TRUTH[G2C_INF], rel=0.03)      # 속도가 1.6배만 다르다
    assert any(f"테이프 속도 약 {rate:,.0f} /s 이하에서 같다고 본 값" in n and "ENF" in n for n in found.notes)
    apply(app, found)
    _rid, _folders, best = run(fx, app, stage(TAPE_SHEAR, "low", ["shear_1"], SHEAR_KEYS, evaluations=8, lock="v"),
                               stage(TAPE_SHEAR, "high", ["shear_2", "shear_3"], [G2C_INF], evaluations=8, lock_from="low.v"))
    assert best[S0] == pytest.approx(strength(rate), rel=0.05) and best[G2C_INF] == pytest.approx(TRUTH[G2C_INF], rel=0.05)


def test_the_shear_keeps_its_own_reference_rate(tmp_path):
    """모드 I의 기준 속도를 노멀이 저속 케이스의 속도로 바꿔도, 전단이 추정한 값의 뜻은 그대로다."""
    _fx, app = make_flow_project(tmp_path)
    ps, fit = app.project_service, dupont_fit_for(app, TAPE_SHEAR.test_id)
    ps.update_baseline({k: TRUTH[k] for k in SHEAR_KEYS})
    cases = fit.fit_cases(["shear_2", "shear_3"])
    assert ps.load().baseline.as_dict()["tape.coh_edot_t"] == 2.0 and {c.law.edot_strength for c in cases} == {0.0}     # 대신 쓰지 않는다
    assert set(apply(app, fit.estimate(cases))) == {*SHEAR_RATES, *OWN_RATES}
    before = [(c.rate, c.notes) for c in fit.judge(["shear_2"])]
    ps.update_baseline({"tape.coh_edot_t": 400.0, "tape.coh_edot_g1": 400.0, "tape.coh_t1": 0.0})
    values = ps.load().baseline.as_dict()
    assert [values[k] for k in OWN_RATES] == [2.0, 2.0]
    after = fit.judge(["shear_2"], {**values, "tape.coh_t1": BASELINE["tape.coh_t1"]})
    assert after[0].rate == pytest.approx(before[0][0], rel=0.02) and SHEAR.rates == {k[5:] for k in (*SHEAR_RATES, *OWN_RATES)}


def test_advice_reads_the_shear_curves(tmp_path):
    _fx, app = make_flow_project(tmp_path)
    adv = advisor_for(app).advise_plan("s", TAPE_SHEAR.test_id, ["shear_2"], [S0, G2C])
    assert {k.key: (k.action, k.reasons) for k in adv.keys} == dict.fromkeys((S0, G2C), ("fit", ("IDENTIFIED",)))


def test_both_directions_in_one_plan_and_the_name_of_the_filtered_force(tmp_path):
    fx, app = make_flow_project(tmp_path)
    ps = app.project_service
    apply(app, estimate(app, ["shear_2"]))
    add_measured_dataset(app, "imp_3", normal.measured(NORMAL_FRAME, 3000.0, rated=False))
    fast = dupont_fit_for(app)
    ps.update_baseline({v.key: v.value for v in fast.estimate_speed(fast.fit_cases(["imp_3"])).values})
    rid, _folders, best = run(fx, app, stage(TAPE_IMPACT, "normal", ["imp_3"], NORMAL_KEYS, evaluations=8),
                              stage(TAPE_SHEAR, "shear", ["shear_2"], SHEAR_KEYS, evaluations=8))
    assert set(best) == {*NORMAL_KEYS, *SHEAR_KEYS}
    assert [best[k] for k in NORMAL_KEYS] == pytest.approx([BASELINE[k] for k in NORMAL_KEYS], rel=0.1)
    app.approval_service.record(rid, decision(app, rid, "approved", fx.clock))
    app.publish_service.publish(rid, archive=False)
    report = html.unescape((fx.root / "runs" / rid / "publish/report.html").read_text(encoding="utf-8"))
    assert report.count(LABEL) == 1 and '<td class="l">imp_3</td><td class="l">최대 힘</td>' in report
    assert f'<td class="l">shear_2</td><td class="l">{LABEL}</td>' in report
    rows = [{"stage_id": s, "metric": m} for s in ("normal", "shear") for m in ("peak_force", "impulse")]
    marked = run_data.mark_reference(rows, run_data.load_plan(fx.root, rid))
    assert [r.get("label", "") for r in marked] == ["", "", LABEL, ""]
    # 6번 탭 지표 카드: 단계마다 자기 최적 후보의 값만, 전단은 거른 값이라는 이름으로
    plan = run_data.load_plan(fx.root, rid)
    with (fx.root / "runs" / rid / "publish/metrics.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = run_data.mark_reference(run_data.result_rows(list(csv.DictReader(f)), plan, run_data.best_ids(fx.root, rid, plan)), plan)
    for sid, kind, case, label in (("normal", TAPE_IMPACT, "imp_3", ""), ("shear", TAPE_SHEAR, "shear_2", LABEL)):
        metrics, cards = run_data.stage_kpis(rows, sid, kind.test_id)
        assert metrics == run_data.FAST_METRICS and [(c.case_id, c.label) for c in cards] == [(case, label), (case, ""), (case, "")]
    for sid, want in (("normal", None), ("shear", LABEL)):
        (row,) = app.run_reader.stage_digest(rid, sid)["cases"]
        assert next(m for m in row["metrics"] if m["name"] == "peak_force").get("label") == want
