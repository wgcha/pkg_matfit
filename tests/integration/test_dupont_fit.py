"""테이프 고속(듀폰 지그) 케이스의 변수 판정·초기값 추정과 두 단계 피팅(단계 28 B4, `application/dupont_fit.py`). 데이터는 빠른
계산기로 만들어 잡음 1 %를 더한 가상 곡선이고 재료 값은 모두 일반 예시값이다."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from ap_pkg_matfit.application import dupont_fit
from ap_pkg_matfit.application.dupont_fit import BARELY, EMPTY, dupont_fit_for, speed_note, speed_text
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.fit_advisor import advisor_for
from ap_pkg_matfit.application.tape_fit import tape_fit_for
from ap_pkg_matfit.application.tape_impact_recipes import TAPE_IMPACT_LINK
from ap_pkg_matfit.domain.dupont_case import laws_of
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.approval_helpers import decision
from tests.fixtures.make_project import submit_and_run
from tests.fixtures.tape_impact import tape_impact_registered
from tests.fixtures.tape_two_step import (
    FRAME, GROWS, IMPACT_METHOD, METALS, RATE_KEYS, SHRINKS, SPEEDS, STATIC_KEYS, coupons, impact_curve, make_two_step_project,
    register, write_two_step,
)

SPEED_KEYS = ("tape.coh_edot_t", "tape.coh_edot_g1")
FAST = tuple(SPEEDS)


def without(values, *keys):
    return {k: v for k, v in values.items() if k not in keys}


@pytest.fixture(scope="module", autouse=True)
def _registered():
    with tape_impact_registered():
        yield


@pytest.fixture(scope="module")
def grows(tmp_path_factory):
    """파괴 에너지가 커지는 테이프. 재료 표에는 고속 값이 없다. 읽기만 한다."""
    return make_two_step_project(tmp_path_factory.mktemp("grows"), GROWS, baseline=without(GROWS, *RATE_KEYS))


def _values(app):
    return app.project_service.load().baseline.as_dict()


def _estimate(app, values=None):
    fit = dupont_fit_for(app)
    frame = app.project_service.load().package(FRAME)
    return fit.estimate(fit.coupon_cases(frame, _values(app) if values is None else values))


def _by_key(estimate):
    return {v.key: v for v in estimate.values}


# ---------------------------------------------------------------- 재료 값 → 계산기 입력

@pytest.mark.parametrize("drop", [(), ("tape.coh_e",), RATE_KEYS, ("tape.coh_g1c_inf",)])
def test_the_law_is_the_one_the_solver_deck_uses(drop):
    frame = coupons()[1].frame
    values = {**METALS, **without({**GROWS, "tape.coh_fg1": 0.2, "panel.dynamic_e": 7.1e4}, *drop)}
    state = PlasticErosion().resolve(ParameterSet.of(values), (("panel", "elastic"), ("tape", "cohesive")), "dynamic")
    _panel, want = laws_of(frame, {m.material: dict(m.fields) for m in state.materials})
    got = dupont_fit._law(values, frame)                      # noqa: SLF001
    assert (got.modulus, got.strength, got.energy, got.fg) == (
        want.mode1.modulus, want.mode1.strength, want.mode1.energy, want.mode1.fg)
    if not drop:
        assert got == want.mode1


# ---------------------------------------------------------------- 변수 판정

def test_a_stage_with_a_lock_judges_the_rate_values(grows):
    _fx, app = grows
    found = dupont_fit_for(app).judge(FAST, {**METALS, **GROWS})
    assert [{n.key: n.can_fit for n in c.notes} for c in found] == [dict.fromkeys(RATE_KEYS, True)] * 2
    assert found[1].rate > 2 * found[0].rate and speed_note(found) == ""
    assert not any(c.error or c.remark or n.caution for c in found for n in c.notes)


def test_a_slow_case_cannot_tell_the_energy(grows):
    """1 m/s: 테이프가 떨어지지 않고 거의 벌어지지 않는다(계약 §8.5의 표)."""
    _fx, app = grows
    app.project_service.add_case(replace(app.project_service.load().case("imp_2"), case_id="imp_1", dataset_id=None, load=(
        ("velocity", 1000.0), ("mass", 5.0e-5), ("end_time", 1.0e-3))), join_stages=False)
    (found,) = dupont_fit_for(app).judge(["imp_1"], {**METALS, **GROWS})
    app.project_service.delete_case("imp_1")
    t1, g_inf = found.notes
    assert t1.can_fit and not g_inf.can_fit
    assert "떨어지지 않았고" in g_inf.reason and "팁의 속도나 질량을 올리세요" in g_inf.reason


def test_a_stage_without_a_lock_judges_the_static_values(grows):
    _fx, app = grows
    (found,) = dupont_fit_for(app).judge(["imp_2"], {**METALS, **GROWS}, rated=False)
    assert {n.key for n in found.notes} == set(STATIC_KEYS) and all(n.can_fit for n in found.notes)


def test_empty_values_are_told_not_guessed(grows):
    _fx, app = grows
    fit = dupont_fit_for(app)
    (found,) = fit.judge(["imp_2"])                           # 고속 값이 비어 있다
    assert [(n.key, n.can_fit, n.caution, n.status) for n in found.notes] == [(k, True, EMPTY, "empty") for k in RATE_KEYS]
    assert found.rate is None
    (found,) = fit.judge(["imp_2"], without({**METALS, **GROWS}, "tape.coh_t0"))
    assert found.error == "테이프 재료의 수직 강도가 비어 있습니다 — 시편 설계 탭에서 넣으세요" and not found.notes
    assert fit.judge(["dcb_1", "없음"]) == () and fit.coupon_kinds() == dict.fromkeys(FAST, "frame")


# ---------------------------------------------------------------- 추정

@pytest.mark.parametrize("base,t1,g_inf", [
    (GROWS, 0.1, 1.7), (GROWS, 0.2, 0.3), (GROWS, 0.2, 5.0),        # 0.7배는 2·3 m/s로 수직 강도에 닿지 않는다(아래 시험)
    (SHRINKS, 0.4, 0.5), (SHRINKS, 0.2, 0.3), (SHRINKS, 0.2, 5.0), (SHRINKS, 0.7, 0.3), (SHRINKS, 0.7, 5.0)])
def test_the_estimate_finds_a_wide_range_of_tapes(tmp_path, base, t1, g_inf):
    """고속 강도 기울기가 정적 강도의 0.2 ~ 0.7배, 고속 파괴 에너지가 정적의 0.3 ~ 5배여도 참값이 자동 탐색 범위 안에 든다.
    강한 테이프의 고속 파괴 에너지가 아주 작으면(0.3배) 어림값은 맞아도 강도 기울기와 섞여 정하기 어렵다고 알린다."""
    truth = {**base, "tape.coh_t1": t1 * base["tape.coh_t0"], "tape.coh_g1c_inf": g_inf * base["tape.coh_g1c"]}
    _fx, app = make_two_step_project(tmp_path, truth, baseline=without(truth, *RATE_KEYS))
    est = _estimate(app)
    assert not est.failed
    app.project_service.update_baseline({v.key: v.value for v in est.values})
    m, specs = app.project_service.load(), {s.name: s for s in PlasticErosion().parameters()}
    for key, value in _by_key(est).items():
        assert value.value == pytest.approx(truth[key], rel=0.25), key
        assert value.can_fit or (base is GROWS and g_inf == 0.3 and "따로 정하기 어렵습니다" in value.reason), key
        found = m.key_bounds(key, specs[key.partition(".")[2]])
        assert found.lower < truth[key] < found.upper


@pytest.mark.parametrize("slope,told", [(1.75, ("caution", BARELY)), (2.1, ("no", ""))])      # 겨우 닿음, 닿지 않음
def test_a_tape_that_hardly_yields_is_told(tmp_path, slope, told):
    truth = {**GROWS, "tape.coh_t1": slope}
    _fx, app = make_two_step_project(tmp_path, truth, baseline=without(truth, *RATE_KEYS))
    t1, g_inf = _estimate(app).values
    assert (t1.level, t1.caution) == told and "수직 강도에 닿지 않" in t1.caution + t1.reason   # 곡선을 맞춘 값은 하한일 뿐이다
    assert g_inf.level == "no" and not t1.suggested and not g_inf.suggested


def test_what_the_estimate_window_is_told(grows):
    _fx, app = grows
    est = _estimate(app, without(_values(app), *SPEED_KEYS))
    found = _by_key(est)
    assert [found[k].value for k in SPEED_KEYS] == [2.0, 2.0] and all(found[k].suggested for k in SPEED_KEYS)
    assert {k: (found[k].level, found[k].suggested, found[k].remark, len(found[k].by_case)) for k in RATE_KEYS} == dict.fromkeys(
        RATE_KEYS, ("yes", True, "어림값", 2))
    assert est.notes[0].startswith("수직 강도 3 MPa와 파괴에너지 I 0.15 N/mm는") and "두 칸을 비우고 다시 누르세요" in est.notes[0]
    assert "기준 속도는 정적 시험 때" in est.notes[1] and len(est.notes) == 2 and not est.failed


def test_a_shrinking_energy_is_not_called_wrong(tmp_path):
    fx, app = make_two_step_project(tmp_path, SHRINKS, baseline=without(SHRINKS, *RATE_KEYS))
    est = _estimate(app)
    g_inf = _by_key(est)["tape.coh_g1c_inf"]
    assert g_inf.level == "yes" and g_inf.value < 0.6 * SHRINKS["tape.coh_g1c"]
    app.project_service.update_baseline({v.key: v.value for v in est.values})
    told = [i.message for i in app.run_service.validate_recipe(write_two_step(fx.root))]
    assert not any("coh_g1c_inf" in t or "파괴에너지" in t for t in told), told
    assert not dupont_fit_for(app).law_issue((), _values(app), coupons()[1].frame)


def test_a_slow_case_can_replace_the_static_test(tmp_path):
    """정적 값이 비어 있으면 가장 느린 케이스로 속도 항 없이 정적 값 둘을 찾고, 그때의 테이프 속도를 기준 속도로 제안한다."""
    blank = without(GROWS, *STATIC_KEYS, *RATE_KEYS, *SPEED_KEYS)
    _fx, app = make_two_step_project(tmp_path, GROWS, baseline=blank, speeds={"low": 1000.0, "imp_3": 3000.0})
    ps = app.project_service
    ps.update_case(replace(ps.load().case("low"), load=(("velocity", 1000.0), ("mass", 1.2e-4), ("end_time", 4.0e-4))))
    register(app, "low", *impact_curve(GROWS, 1000.0, rated=False, mass=1.2e-4))
    est = _estimate(app)
    found = _by_key(est)
    assert [found[k].value for k in STATIC_KEYS] == pytest.approx([GROWS[k] for k in STATIC_KEYS], rel=0.15)
    assert {c for v in est.values for c, _x in v.by_case} == {"low"} and not set(RATE_KEYS) & set(found)
    assert [found[k].value for k in SPEED_KEYS] == pytest.approx([350.0, 350.0], rel=0.2)
    assert "가장 느린 케이스 low로" in est.notes[0]


def test_an_offset_is_told(tmp_path):
    _fx, app = make_two_step_project(tmp_path, GROWS)
    svc = app.recipe_links.service(TAPE_IMPACT_LINK.kind)
    method = svc.method(IMPACT_METHOD)
    svc.save_method(replace(method, spec=replace(method.spec, tip=replace(method.spec.tip, offset_a_mm=2.0))))
    app.recipe_links.confirm_combos(TAPE_IMPACT_LINK.kind, IMPACT_METHOD, (FRAME,))
    text = "팁이 시편 가운데에서 2 mm 벗어나 있어"
    assert all(text in c.remark for c in dupont_fit_for(app).judge(FAST))
    assert sum(text in n for n in _estimate(app).notes) == 1


def test_reasons_when_there_is_nothing_to_estimate(grows):
    _fx, app = grows
    with pytest.raises(MatfitError, match="창판 재료의 탄성계수가 비어 있습니다"):
        _estimate(app, without(_values(app), "panel.static_e"))
    other = replace(app.project_service.load().package(FRAME), package_id="frame_x")
    with pytest.raises(MatfitError, match="테이프 고속"):
        dupont_fit_for(app).coupon_cases(other, _values(app))


# ---------------------------------------------------------------- 속도 수준

def test_one_speed_level_is_warned():
    text = speed_text([1800.0, 2100.0])
    assert text.startswith("이 값은 이 속도(약 1,900 /s)에서만 맞는 것이 확인됩니다. 다른 속도의 케이스를 하나 더 피팅하거나 검증 역할로")
    assert speed_text([570.0, 1700.0]) == speed_text([None]) == speed_text([]) == ""


def test_a_check_case_of_another_speed_is_counted(tmp_path):
    _fx, app = make_two_step_project(tmp_path, GROWS)
    fit, ps, adv = dupont_fit_for(app), app.project_service, advisor_for(app)

    def told():
        return [n for n in adv.advise_plan("high", TAPE_IMPACT.test_id, ("imp_3",), RATE_KEYS, 60).notes if "에서만 맞는 것이" in n]
    assert speed_note(fit.judge(FAST)) == "" and len(told()) == 1
    ps.update_case(replace(ps.load().case("imp_2"), role="validation"))
    assert fit.checks() == ("imp_2",) and told() == []


def test_a_plan_without_start_values_is_warned(tmp_path):
    fx, app = make_two_step_project(tmp_path, GROWS, baseline=without(GROWS, *RATE_KEYS))
    told = [i.message for i in app.run_service.validate_recipe(write_two_step(fx.root)) if "시작값" in i.message]
    assert len(told) == 2 and told[0].startswith("tape.coh_t1의 시작값이 비어 있어 모델 범위 전체에서 찾습니다")
    app.project_service.set_search_bounds([("tape.coh_t1", 0.1, 1.0)])
    assert len([i for i in app.run_service.validate_recipe(write_two_step(fx.root)) if "시작값" in i.message]) == 1


# ---------------------------------------------------------------- [변수 추천]

def test_the_advice_uses_the_curves(grows):
    fx, app = grows
    adv = advisor_for(app)

    def advise(cases, keys, values):
        ps = app.project_service
        before = ps.load()
        ps.save(replace(before, baseline=ParameterSet.of({**METALS, **values})))
        try:
            return adv.advise_plan("high", TAPE_IMPACT.test_id, cases, keys, 60)
        finally:
            ps.save(before)
    out = advise(FAST, RATE_KEYS, GROWS)
    assert {a.key: a.action for a in out.keys} == dict.fromkeys(RATE_KEYS, "fit") and "TAPE_CURVES" in out.flags
    assert any("에서만 맞는 것이" in n for n in advise(("imp_3",), RATE_KEYS, GROWS).notes)
    empty = advise(("imp_3",), RATE_KEYS, without(GROWS, *RATE_KEYS))
    assert f"tape.coh_t1: {EMPTY}" in empty.notes and "TAPE_CURVES" not in empty.flags


# ---------------------------------------------------------------- 추정 → 적용 → 두 단계 피팅 → 발행

@pytest.mark.parametrize("truth", [GROWS, SHRINKS], ids=["grows", "shrinks"])
def test_two_stages_recover_the_rate_values_and_publish(tmp_path, truth):
    """DCB로 정적 값, 듀폰 2·3 m/s로 고속 값: 정적 값이 틀린 재료 표에서 시작해도 고속 값 둘이 참값의 ±15 % 안에 든다."""
    start = {**without(truth, *RATE_KEYS, *SPEED_KEYS), "tape.coh_t0": 1.6 * truth["tape.coh_t0"],
             "tape.coh_g1c": 0.6 * truth["tape.coh_g1c"]}
    fx, app = make_two_step_project(tmp_path, truth, baseline=start)
    ps, tape = app.project_service, tape_fit_for(app)
    static = tape.estimate(tape.coupon_cases(ps.load().package("dcb"), _values(app)))
    ps.update_baseline({v.key: v.value for v in static.values if v.suggested})
    ps.update_baseline({v.key: v.value for v in _estimate(app).values if v.suggested})
    rid = submit_and_run(app, write_two_step(fx.root, evaluations=40))
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    run = fx.root / "runs" / rid
    lock = json.loads((run / "results" / "stage2" / "locked_material.json").read_text(encoding="utf-8"))
    found = dict(lock["values"]["values"])
    assert [found[k] / truth[k] for k in RATE_KEYS] == pytest.approx([1.0, 1.0], abs=0.15)
    app.approval_service.record(rid, decision(app, rid, "approved", fx.clock))
    app.publish_service.publish(rid, archive=False)
    card = (run / "publish" / "material.k").read_text(encoding="utf-8")
    assert "*MAT_COHESIVE_MIXED_MODE_ELASTOPLASTIC_RATE" in card and card.count("*MAT_ELASTIC") == 2     # 팔과 창판
