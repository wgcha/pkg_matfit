"""한 속도 카드(계약 stage28-tape-impact §9.1): 재료 표에 속도 값이 있어도 한 속도 계획의 실행·카드에는 속도 항이 없고 그렇다고
알린다. 속도 항까지로 바꾸면 느린 단계의 테이프 속도가 기준 속도다. 재료·치수는 일반 예시값, 솔버는 Mock이다."""
from __future__ import annotations

import json
import math
from dataclasses import replace
from types import SimpleNamespace

import pytest
import yaml

from ap_pkg_matfit.agent.spec import AgentSession, Mode, ToolContext
from ap_pkg_matfit.agent.tools.common import SOFT_RESULT_BYTES, size_of
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.application import plan_builder as PB
from ap_pkg_matfit.application import project_templates as T
from ap_pkg_matfit.application.dupont_fit import OVERWRITES, DupontFit, dupont_fit_for
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.example_mark import CARD_NOTE, DEMO_TEXT
from ap_pkg_matfit.application.speed_plan import RATES, choose_speed, speed_choices
from ap_pkg_matfit.application.speed_scope import speed_scope
from ap_pkg_matfit.application.tape_impact_recipes import TAPE_IMPACT_LINK
from ap_pkg_matfit.bootstrap import AppOverrides, build_app
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT
from tests.fixtures.approval_helpers import decision
from tests.fixtures.make_project import FakeClock, Sleeper, submit_and_run
from tests.fixtures.tape_impact import (
    BASELINE, FRAME_A, METHOD, RATE_KEYS, RECIPE, STATIC_KEYS, add_measured_dataset, make_impact_project, measured,
    stage_text, tape_impact_registered, write_impact_recipe,
)

CHECK = "imp_check"                                     # 검증 역할 케이스
RATE_FIELDS = ("t1", "s1", "g1c_inf", "g2c_inf", "edot_t", "edot_s", "edot_g1", "edot_g2")
TABLE = {**BASELINE, "tape.coh_t0": 4.8, "tape.coh_g1c": 0.24}         # 3 m/s에서의 값 가까이에서 시작한다
SCOPE = "이 카드는 시험 속도 3 m/s 곡선만으로 맞췄고 속도 항이 없습니다. 다른 속도에서는 맞지 않을 수 있습니다"


@pytest.fixture(scope="module", autouse=True)
def registered():  # noqa: ANN201
    with tape_impact_registered():
        yield


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def compiled(app, recipe=RECIPE):
    plan, _profile, warnings = app.run_service.compile_plan(recipe)
    return plan, [w.message for w in warnings]


# ---------------------------------------------------------------- 한 속도 카드(완료 기준 ①)

@pytest.fixture(scope="module")
def one(registered, tmp_path_factory):  # noqa: ANN001, ANN201
    """재료 표에 T1·G1C_INF가 있는 프로젝트에서 3 m/s 케이스 하나로 맞추고 다른 케이스로 검증한 뒤 발행한 실행."""
    base = tmp_path_factory.mktemp("one_speed")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))
        fx, app = make_impact_project(base)
        ps, links = app.project_service, app.recipe_links
        case = links.case_for_condition(TAPE_IMPACT_LINK.kind, METHOD, CHECK, f"spec_{FRAME_A}")
        ps.add_case(replace(case, role="validation"), join_stages=False)
        links.autolink_new_case(CHECK)
        add_measured_dataset(app, CHECK, measured(FRAME_A, 2000.0))
        ps.apply_auto_end_time(CHECK)
        ps.update_baseline({k: TABLE[k] for k in STATIC_KEYS})
        ps.set_search_bounds([("tape.coh_t0", 4.5, 5.5), ("tape.coh_g1c", 0.23, 0.27)])
        write_impact_recipe(fx.root, [stage_text("card", ["imp_b"], STATIC_KEYS, evaluations=8)])
        plan, warnings = compiled(app)
        rid = submit_and_run(app, RECIPE)
        app.approval_service.record(rid, decision(app, rid, "approved", fx.clock))
        app.publish_service.publish(rid, archive=False)
        yield SimpleNamespace(root=fx.root, app=app, rid=rid, plan=plan, warnings=warnings, run=fx.root / "runs" / rid)


def test_no_rate_term_reaches_the_solver_or_the_card(one):
    assert one.app.run_service.status(one.rid).status == RunStatus.SUCCEEDED
    assert not {k.partition(".")[2] for k in one.plan.baseline.as_dict()} & set(TAPE_IMPACT.rate_params)
    assert one.app.project_service.load().baseline.as_dict() == TABLE                      # 재료 표는 그대로다
    (told,) = [w for w in one.warnings if "한 속도 카드라서" in w]
    assert "고속 강도 기울기, 고속 파괴에너지 I" in told and told.endswith("쓰지 않습니다")
    seen = set()
    for p in (one.run / "jobs").glob("*/attempt-*/deck.json"):
        deck = read(p)
        (tape,) = [dict(m["fields"]) for m in deck["material"]["materials"] if m["material"] == "tape"]
        assert tape["t0"] > 0 and tape["g1c_0"] > 0 and not any(tape[f] for f in RATE_FIELDS), p
        seen.add(deck["case"]["case_id"])
    assert seen == {"imp_b", CHECK}
    approved = (one.run / "publish" / "approved_material.json").read_text(encoding="utf-8")
    assert "tape.coh_t0" in approved and not [n for n in TAPE_IMPACT.rate_params if f"tape.{n}" in approved]


def test_the_card_says_where_it_holds(one):
    """재료카드 주석, 승인 카드, 리포트, 에이전트 요약이 같은 내용을 알리고, 주석이 있어도 물성 카드로 등록된다."""
    assert speed_scope(one.plan) == SCOPE
    card = (one.run / "publish" / "material.k").read_text(encoding="utf-8")
    assert card.splitlines()[1:3] == [f"$ {CARD_NOTE}", "$ SINGLE SPEED 3 m/s - NO RATE TERMS"]
    assert SCOPE in (one.run / "publish" / "approved_material.json").read_text(encoding="utf-8")
    assert SCOPE in (one.run / "publish" / "report.html").read_text(encoding="utf-8")
    digest = one.app.run_reader.stage_digest(one.rid, "card")
    assert "SINGLE_SPEED" in digest["flags"] and digest["notes"][0] == SCOPE
    got = one.app.approval_service.approved_card(one.rid)
    entries = one.app.material_cards.register_approved(got.data, one.rid, dict(got.fit_values), dict(got.notes))
    assert sorted((e.kind, e.notes) for e in entries) == [
        ("raw", f"{DEMO_TEXT} / {SCOPE}"), ("value", DEMO_TEXT)]              # 테이프(점착 요소)와 창판(맞추지 않았다)


# ---------------------------------------------------------------- 컴파일

def test_mixed_speeds_are_told(one):
    write_impact_recipe(one.root, [stage_text("card", ["imp_a", "imp_b"], STATIC_KEYS)])
    plan, warnings = compiled(one.app)
    assert any(w.startswith("속도가 다른 곡선(2, 3 m/s)을 속도 항 없이 함께 맞춥니다") for w in warnings), warnings
    assert "시험 속도 2, 3 m/s 곡선만으로" in speed_scope(plan)


def test_the_slow_stage_sets_the_reference_rate(one):
    """바탕이 느린 케이스면 재료 표의 기준 속도(2 /s) 대신 그 곡선에서 어림한 테이프 속도를 쓴다."""
    write_impact_recipe(one.root, [stage_text("low", ["imp_a"], STATIC_KEYS, lock="static"),
                                   stage_text("high", ["imp_b"], RATE_KEYS, lock_from="low.static")])
    plan, warnings = compiled(one.app)
    base = plan.baseline.as_dict()
    (rate,) = {base["tape.coh_edot_t"], base["tape.coh_edot_g1"]}
    curve = measured(FRAME_A, 2000.0)
    assert rate == pytest.approx(curve.rate, rel=0.1) and rate == float(f"{rate:.2g}")
    assert f"기준 속도를 저속 단계의 테이프 속도 {rate:g} /s로 씁니다(재료 표의 값 2 /s 대신)" in warnings
    assert {k: v for k, v in base.items() if "edot" not in k} == {k: v for k, v in TABLE.items() if "edot" not in k}
    assert speed_scope(plan) == ""


def test_the_base_must_be_slower(one):
    """바탕보다 빠르지 않은 케이스만으로는 속도 항을 찾을 수 없다(오류). 섞여 있으면 어느 속도인지 알린다(경고)."""
    def plan(low, high):
        write_impact_recipe(one.root, [stage_text("low", low, STATIC_KEYS, lock="static"),
                                       stage_text("high", high, RATE_KEYS, lock_from="low.static")])
    for low, high, have, under in ((["imp_b"], ["imp_a"], 2, 3), (["imp_b"], ["imp_b"], 3, 3)):
        plan(low, high)
        with pytest.raises(MatfitError) as e:
            compiled(one.app)
        (issue,) = e.value.issues
        assert issue.path == "stages[1].cases" and issue.message.startswith(
            f"단계 high의 속도({have} m/s)가 앞 단계 low의 속도({under} m/s)보다 빠르지 않아 속도에 따른 변화를 찾을 수 없습니다 — ")
    plan(["imp_a"], ["imp_a", "imp_b"])
    (told,) = [w for w in compiled(one.app)[1] if "빠르지 않습니다" in w]
    assert told.startswith("단계 high의 케이스 가운데 2 m/s는 앞 단계 low의 속도(2 m/s)보다 빠르지 않습니다 — ")


def test_the_unused_rate_values_have_names(tmp_path):
    app, _path, rel = template(tmp_path, "tape_fast")
    app.project_service.update_baseline({f"tape.{name}": 1.0 for name in TAPE_IMPACT.rate_params})
    (told,) = [w for w in compiled(app, rel)[1] if "한 속도 카드라서" in w]
    assert "고속 전단 강도 기울기" in told and "파괴에너지 II 기준 속도" in told and "coh_" not in told


def test_repeats_of_the_slowest_speed_are_all_used(one):
    """정적 값이 비어 있으면(확정값과 견주는 `estimate_check`도 그렇다) 가장 느린 속도의 반복 케이스를 모두 쓴다."""
    slow, fast = dupont_fit_for(one.app).fit_cases(("imp_a", "imp_b"))
    empty = [replace(c, law=replace(c.law, strength=0.0, energy=0.0)) for c in (fast, slow, replace(slow, case_id="again"))]
    found = DupontFit.estimate(empty)
    assert {tuple(cid for cid, _v in v.by_case) for v in found.values if v.by_case} == {("imp_a", "again")}


# ---------------------------------------------------------------- 템플릿(완료 기준 ④)

def template(tmp_path, template_id):
    app = build_app(tmp_path / "p", "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))
    T.create_project(app.project_service, template_id, "demo", "Demo", links=app.recipe_links)
    return app, tmp_path / "p" / "recipes" / f"{template_id}.yaml", f"recipes/{template_id}.yaml"


def fitted(app, rid):
    """피팅 단계마다의 최적 값을 합친 것."""
    plan = read(app.project_root / "runs" / rid / "snapshot" / "plan.json")["plan"]
    out = {}
    for st in plan["stages"]:
        if st["kind"] == "fit":
            out.update(read(app.project_root / "runs" / rid / st["result_dir"] / "stage_result.json")["best_parameters"]["values"])
    return dict(plan["baseline"]["values"]), out


def test_a_static_stage_for_the_same_values_is_an_error(tmp_path):
    app, path, rel = template(tmp_path, "tape_static_fast")
    path.write_text(path.read_text(encoding="utf-8").replace("    lock_from: tape_fit.tape_properties\n", "").replace(
        "[tape.coh_t1, tape.coh_g1c_inf]", "[tape.coh_t0, tape.coh_g1c]"), encoding="utf-8")
    with pytest.raises(MatfitError) as e:
        compiled(app, rel)
    assert [i.message for i in e.value.issues] == [
        "정적 단계 tape_fit도 같은 값을 찾습니다 — 한 속도 카드로 하려면 그 단계를 지우고, 속도 항까지 하려면 앞 단계 확정값으로 "
        "tape_fit를 고르세요"]


def start_values(app, keys, cases):
    """에이전트의 `fit_advise`가 주는 시작값 {변수: 값}과 메모."""
    args = {"stage_id": "s", "test": TAPE_IMPACT.test_id, "keys": ", ".join(keys), "case_ids": cases}
    out = build_toolset().call(ToolContext(app, AgentSession("ses-20261218T090000-abcdef", Mode.ASSIST, "pytest")), "fit_advise", args)
    assert out["ok"], out
    assert size_of(out["data"]) <= SOFT_RESULT_BYTES
    return {r["key"]: r["value"] for r in out["data"].get("start_values", ()) if r["suggested"]}, out["data"]["notes"]


def test_the_agent_gets_the_same_start_values_as_the_window(tmp_path):
    """정적 값을 물으면 재료 표에 값이 있어도 창의 한 속도 카드와 같은 값을 준다. 정적 시험 데이터가 있으면 덮어쓴다고 알린다."""
    app, _path, _rel = template(tmp_path, "tape_static_fast")                     # 저장된 계획은 속도 항까지다
    fit = dupont_fit_for(app)
    cases = fit.fit_cases(("frame_2", "frame_3"))
    choices, first = fit.speed_choices(cases)
    assert first.key == RATES
    window = fit.estimate_for(choices[1], cases)                                  # 한 속도 카드 · 3 m/s
    assert window.notes[-1] == OVERWRITES and OVERWRITES not in fit.estimate_for(first, cases).notes
    want = {v.key: pytest.approx(v.value, rel=1e-3) for v in window.values if v.suggested}
    found, notes = start_values(app, STATIC_KEYS, "frame_2, frame_3")
    assert found == want and set(found) == set(STATIC_KEYS) and OVERWRITES in notes
    assert set(start_values(app, RATE_KEYS, "frame_2, frame_3")[0]) >= set(RATE_KEYS)
    for case in ("frame_2", "frame_3"):                                           # 물어본 케이스의 속도를 쓴다
        by_hand = fit.estimate_speed(fit.fit_cases((case,)))
        assert start_values(app, STATIC_KEYS, case)[0] == {v.key: pytest.approx(v.value, rel=1e-3) for v in by_hand.values}


def test_the_template_fits_one_speed_and_then_the_rates(tmp_path):
    """한 속도 카드는 3 m/s에서의 값을 찾고, [초기값 추정]의 네 값에서 시작해 속도 항까지로 바꾸면 예시 곡선을 만든 법칙을 되찾는다."""
    app, path, rel = template(tmp_path, "tape_fast")
    plan, warnings = compiled(app, rel)
    assert warnings == [] and [c.case_id for c in plan.stages[0].cases] == ["frame_3"]
    rid = submit_and_run(app, rel)
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    _base, found = fitted(app, rid)
    # 테이프 속도 약 1700 /s에서 예시 법칙의 강도 3 + 0.3 ln(1700/2)와 파괴에너지
    assert found["tape.coh_t0"] == pytest.approx(3.0 + 0.3 * math.log(1700 / 2.0), rel=0.1)
    assert found["tape.coh_g1c"] == pytest.approx(0.25, rel=0.12)

    fit, ps = dupont_fit_for(app), app.project_service
    guess = fit.estimate_rates(fit.fit_cases(("frame_1", "frame_2", "frame_3")))
    ps.update_baseline({v.key: v.value for v in guess.values if v.suggested})
    m = ps.load()

    def new_row(test, cases, role):
        keys = STATIC_KEYS if role == "static" else RATE_KEYS
        objective, gate = PB.stage_defaults(test)
        return PB.StageRow("slow_fit", test, cases, keys, PB.suggested_evaluations(len(keys)), PB.ADAPTIVE_OPTIMIZER, objective,
                           gate_profile=gate)
    model = PB.StageModel.from_recipe(yaml.safe_load(path.read_text(encoding="utf-8")))
    rates = next(c for c in speed_choices(m, TAPE_IMPACT.test_id) if c.key == RATES)
    model.rows = list(choose_speed(model.rows, rates, m, TAPE_IMPACT.test_id, new_row)[0])
    path.write_text(PB.recipe_yaml(model.to_recipe()), encoding="utf-8")
    rid = submit_and_run(app, rel)
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    base, found = fitted(app, rid)
    assert base["tape.coh_edot_t"] == base["tape.coh_edot_g1"] == pytest.approx(350.0, rel=0.05)
    assert found["tape.coh_t1"] == pytest.approx(0.3, rel=0.15) and found["tape.coh_g1c_inf"] == pytest.approx(0.25, rel=0.1)
    assert found["tape.coh_t0"] == pytest.approx(3.0 + 0.3 * math.log(350 / 2.0), rel=0.05)
