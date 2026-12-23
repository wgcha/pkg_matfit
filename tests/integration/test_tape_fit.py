"""테이프 정적 케이스의 변수 판정과 초기값 추정(단계 27 T2-2, `application/tape_fit.py`). 데이터는 계산기로 만든 합성 곡선이다."""
from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.application import tape_fit
from ap_pkg_matfit.application.tape_fit import combine_senses, missing_coupon, mode_law, suggested_params, tape_fit_for
from ap_pkg_matfit.domain.curves import AxisKind, BandSpec, CurveSeries
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.tape_case import mode_of, tape_law
from ap_pkg_matfit.domain.tape_static import build_assembly
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.tape_static import BASELINE, CASES, DCB, ENF, TRUTH, add_measured_dataset, make_tape_project, measured

SOFT = {"tape.static_e": 1.0, "tape.coh_e": 1.0, "tape.coh_g": 0.35, "tape.coh_t0": 0.5, "tape.coh_s0": 0.4,
        "tape.coh_g1c": 0.5, "tape.coh_g2c": 0.8}         # 연한 점착제 수준의 예시 값


def register(app, case_id, x, y, kind=AxisKind.DISPLACEMENT):
    unit = "mm" if kind == AxisKind.DISPLACEMENT else "s"
    curve = CurveSeries(x, y, kind, AxisKind.FORCE, unit, "N", source_sha256=None, synthetic=True, label="r01")
    app.project_service._register_dataset(case_id, [curve], BandSpec())  # noqa: SLF001 - 시험 보조


@pytest.fixture
def tape(tmp_path):
    _fx, app = make_tape_project(tmp_path, datasets=False)
    for cid, (kind, end) in CASES.items():
        add_measured_dataset(app, cid, end, kind)
    return app


def _values(app):
    return app.project_service.load().baseline.as_dict()


def _estimate(app, coupon, values=None):
    fit, m = tape_fit_for(app), app.project_service.load()
    return fit.estimate(fit.coupon_cases(m.package(coupon), _values(app) if values is None else values))


# ---------------------------------------------------------------- 재료 값 → 법칙

@pytest.mark.parametrize("kind", [DCB, ENF])
@pytest.mark.parametrize("drop", [(), ("coh_g",), ("coh_e", "coh_g")])
def test_the_law_is_the_one_the_solver_deck_uses(tape, kind, drop):
    """빈 강성을 채우는 규칙이 재료 모델(`plastic_erosion@1`)과 같다."""
    recipe = tape.recipe_links.service("tape").confirm_combo("tape_std", kind)
    values = {k: v for k, v in {**BASELINE, "tape.coh_fg1": 0.2, "tape.coh_fg2": 0.1}.items()
              if k.partition(".")[2] not in drop}
    model = PlasticErosion().resolve(ParameterSet.of(values), (("arm", "elastic"), ("tape", "cohesive")), "static")
    fields = {m.material: dict(m.fields) for m in model.materials}["tape"]
    want = mode_of(build_assembly(recipe.package.tape, recipe.jig), tape_law(fields))
    got = mode_law(values, recipe.package.tape)
    assert (got.modulus, got.strength, got.energy, got.fg) == pytest.approx((want.modulus, want.strength, want.energy, want.fg))


# ---------------------------------------------------------------- 변수 판정

def test_every_strength_and_energy_can_be_fitted_for_a_structural_adhesive(tape):
    notes = tape_fit_for(tape).key_notes(list(CASES))
    assert set(notes) == set(TRUTH) and all(n.can_fit for n in notes.values())


def test_enf_cannot_fit_a_soft_adhesive(tape):
    """연한 점착제의 ENF 곡선은 테이프의 강도와 파괴 에너지에 거의 영향을 받지 않는다."""
    notes = combine_senses(tape_fit_for(tape).judge(list(CASES), {**BASELINE, **SOFT}))
    assert notes["tape.coh_s0"].reason == "ENF로 정하기 어려움: 곡선이 거의 바뀌지 않음"
    assert not notes["tape.coh_g2c"].can_fit
    assert notes["tape.coh_g1c"].can_fit


def test_a_case_that_cannot_be_judged_says_why_and_leaves_the_others(tmp_path):
    _fx, app = make_tape_project(tmp_path, datasets=False)
    add_measured_dataset(app, "dcb_1", 10.0, "dcb")
    dcb, enf = tape_fit_for(app).judge(list(CASES))
    assert dcb.senses and not dcb.error and enf.error == "시험 데이터가 없습니다"
    assert set(tape_fit_for(app).key_notes(list(CASES))) == {"tape.coh_t0", "tape.coh_g1c"}


def test_an_empty_tape_value_is_the_reason_in_plain_words(tape):
    values = {k: v for k, v in _values(tape).items() if k != "tape.coh_t0"}
    assert tape_fit_for(tape).judge(["dcb_1"], values)[0].error == "테이프 재료의 수직 강도가 비어 있습니다 — 시편 설계 탭에서 넣으세요"


def test_one_case_that_can_fit_is_enough():
    weak = tape_fit.ParamSense("strength", 0.001, "weak")
    same = tape_fit.ParamSense("strength", 0.05, "correlated", "energy", 0.95)
    good = tape_fit.ParamSense("strength", 0.05, "fit")
    cases = [tape_fit.CaseSenses(f"c{i}", "enf", "tape", (s,)) for i, s in enumerate((weak, same, good))]
    assert combine_senses(cases[1:2])["tape.coh_s0"].reason.endswith("파괴에너지 II 값을 바꿀 때와 곡선이 같은 모양으로 바뀜")
    assert combine_senses(cases)["tape.coh_s0"].can_fit
    assert not combine_senses(cases[:2])["tape.coh_s0"].can_fit


def test_the_coupon_kinds_decide_the_suggested_params(tape):
    assert tape_fit_for(tape).coupon_kinds() == {"dcb_1": "dcb", "enf_1": "enf"}
    assert tape_fit_for(tape).coupon_kinds(["enf_1"]) == {"enf_1": "enf"}
    assert suggested_params(["dcb"]) == {"coh_t0", "coh_g1c"} and suggested_params(["enf"]) == {"coh_s0", "coh_g2c"}
    assert missing_coupon("tape.coh_t0", ["enf"]) == "DCB 시편 케이스가 있어야 정할 수 있음"
    assert missing_coupon("tape.coh_t0", ["dcb"]) == missing_coupon("arm.sigma_y", []) == ""


# ---------------------------------------------------------------- 초기값 추정

@pytest.mark.parametrize("coupon", [DCB, ENF])
def test_the_estimate_finds_the_values_that_made_the_curve(tape, coupon):
    got = {v.key: v for v in _estimate(tape, coupon).values}
    for key in set(got) & set(TRUTH):
        assert got[key].can_fit and got[key].value == pytest.approx(TRUTH[key], rel=0.02)


def bent(kind, end, part):
    """장비가 처음 기울기에서 part배만큼 더 휜 채로 잰 곡선."""
    x, y = measured(kind, end)
    return x + part * y * x[1] / y[1], y


def test_clean_data_says_yes_to_the_energies(tape):
    """템플릿 수준의 깨끗한 데이터: 파괴 에너지는 "예", 강도는 조심하며 기본으로 넣고, 강성은 사람이 켠다."""
    got = {v.key: v for c in (DCB, ENF) for v in _estimate(tape, c).values}
    assert {k: v.level for k, v in got.items()} == {
        "tape.coh_e": "no", "tape.coh_t0": "caution", "tape.coh_g1c": "yes",
        "tape.coh_g": "caution", "tape.coh_s0": "caution", "tape.coh_g2c": "yes"}
    assert {k for k, v in got.items() if v.suggested} == set(TRUTH)
    assert got["tape.coh_t0"].caution.startswith("변위가 5 % 어긋나면 약 ")
    assert not any("지금 재료 값" in n for c in (DCB, ENF) for n in _estimate(tape, c).notes)


@pytest.mark.parametrize("coupon,case,end", [(DCB, "dcb_1", 10.0), (ENF, "enf_1", 2.5)])
def test_a_displacement_with_machine_bending_is_not_called_sure(tape, coupon, case, end):
    """장비가 휜 양이 30 % 섞이면 곡선은 맞아도 강성·강도가 크게 작다: "예"가 아니고, 지금 강성과 다르다고 알린다."""
    register(tape, case, *bent(coupon, end, 0.3))
    out = _estimate(tape, coupon)
    truth = {**BASELINE, **TRUTH}
    for v in out.values:
        assert v.level != "yes" or 0.7 < v.value / truth[v.key] < 1.4, v
    stiffness = out.values[0]
    assert stiffness.value < 0.3 * truth[stiffness.key] and stiffness.level == "caution" and not stiffness.suggested
    label = tape_fit.LABELS[stiffness.key.partition(".")[2]]
    [note] = [n for n in out.notes if "지금 재료 값" in n]
    assert note.startswith(f"{label}: 추정값이 지금 재료 값 {truth[stiffness.key]:g}의 0.") and "다른 휨이 섞이지 않았는지" in note


def _judged(name, bend, zero, doubt="", status="fit"):
    """흔들림 하나로 만든 추정 결과 → 화면의 값."""
    drifts = tuple(tape_fit.ParamDrift(n, bend if n == name else 0.0, zero if n == name else 0.0)
                   for n in ("modulus", "strength", "energy"))
    senses = tuple(tape_fit.ParamSense(n, 0.1, status if n == name else "fit") for n in ("modulus", "strength", "energy", "fg"))
    found = tape_fit.BeamEstimate(200.0, 5.0, 0.4, 0.0, 0.01, senses, (), 0.8, drifts, doubt)
    key = f"tape.{tape_fit.PARAM_OF['dcb'][name]}"
    case = tape_fit.FitCase("c1", "dcb", "tape", None, 0.0, (b"", b""))
    return next(v for v in tape_fit._merged([(case, found)]) if v.key == key)


@pytest.mark.parametrize("name,bend,zero,doubt,level,caution,suggested", [
    ("energy", 0.05, 0.02, "", "yes", "", True),
    ("modulus", 0.05, 0.02, "", "yes", "", True),
    ("strength", 0.17, 0.02, "", "caution", "변위가 5 % 어긋나면 약 16 % 달라짐", True),
    ("strength", 0.10, 0.20, "", "caution", "변위 영점이 0.05 mm 어긋나면 약 18 % 달라짐", True),
    ("strength", 0.80, 0.20, "", "caution", "변위가 5 % 어긋나면 절반 넘게 달라짐", False),
    ("modulus", 0.17, 0.02, "", "caution", "변위가 5 % 어긋나면 약 16 % 달라짐", False),
    ("energy", 0.01, 0.01, "misfit", "caution", "계산 곡선과 측정 곡선이 잘 맞지 않음", False),
    ("energy", 0.01, 0.01, "stiffness", "caution", "처음 기울기가 있을 수 없는 값", False)])
def test_what_the_window_says_and_checks(name, bend, zero, doubt, level, caution, suggested):
    v = _judged(name, bend, zero, doubt)
    assert (v.level, v.caution, v.suggested) == (level, caution, suggested)
    hard = _judged(name, bend, zero, doubt, "weak")
    assert (hard.level, hard.caution, hard.suggested) == ("no", "", False)


def test_a_noisy_dense_curve_stays_within_the_promise(tape):
    """점 3000개, 잡음 1 %, 원점에서 조금 떨어진 시작: 파괴 에너지 5 %, 최대 응력 10 % 안."""
    x, y = measured("dcb", 10.0)
    d = np.linspace(0.004, 10.0, 3000)
    p = np.interp(d, x, y) + 0.01 * y.max() * np.random.default_rng(3).normal(size=d.size)
    register(tape, "dcb_1", d, p)
    got = {v.key: v.value for v in _estimate(tape, DCB).values}
    assert got["tape.coh_g1c"] == pytest.approx(TRUTH["tape.coh_g1c"], rel=0.05)
    assert got["tape.coh_t0"] == pytest.approx(TRUTH["tape.coh_t0"], rel=0.10)


def test_a_half_width_force_is_told(tape):
    x, y = measured("dcb", 10.0)
    register(tape, "dcb_1", x, y / 2)
    assert any("반폭" in n for n in _estimate(tape, DCB).notes)


def test_the_flat_ratio_of_the_material_is_used(tape):
    out = _estimate(tape, DCB, {**_values(tape), "tape.coh_fg1": 0.3})
    assert "평탄 비율 I는 맞추지 않고 0.3에 고정했습니다" in out.notes
    assert out.values[1].value != pytest.approx(TRUTH["tape.coh_t0"], rel=0.05)


def _second_case(app, factor):
    """같은 시편의 두 번째 케이스: 하중이 factor배인 곡선."""
    ps = app.project_service
    ps.add_case(replace(ps.load().case("dcb_1"), case_id="dcb_2", dataset_id=None), join_stages=False)
    x, y = measured("dcb", 10.0)
    register(app, "dcb_2", x, y * factor)


def test_several_cases_give_each_value_and_the_geometric_mean(tape):
    _second_case(tape, 1.1)
    out = _estimate(tape, DCB)
    energy = next(v for v in out.values if v.key == "tape.coh_g1c")
    (a, first), (b, second) = energy.by_case
    assert (a, b) == ("dcb_1", "dcb_2") and first < second
    assert energy.value == pytest.approx(math.sqrt(first * second))
    assert any(n.startswith("dcb_1: 수직 강성") for n in out.notes)
    assert sum(n.startswith("평탄 비율") for n in out.notes) == 1


def test_cases_far_apart_are_told(tape):
    _second_case(tape, 2.0)
    found = _estimate(tape, DCB)
    assert any(n.startswith("파괴에너지 I: 케이스마다 추정값이") for n in found.notes)
    for v in found.values:                                        # 너무 다르면 평균을 기본으로 넣지 않는다
        ratio = max(x for _c, x in v.by_case) / min(x for _c, x in v.by_case)
        assert (ratio > tape_fit.TOO_FAR) == ("케이스마다" in v.reason), v
    assert any("케이스마다" in v.reason for v in found.values)


def test_a_case_that_fails_does_not_stop_the_others(tape):
    _second_case(tape, 1.0)
    x, y = measured("dcb", 10.0)
    register(tape, "dcb_2", x, -y)
    out = _estimate(tape, DCB)
    assert [len(v.by_case) for v in out.values] == [1, 1, 1]
    assert out.failed == ("dcb_2: 하중의 최댓값이 0보다 커야 합니다(부호가 반대인지 확인하세요)",)


def test_the_same_question_is_not_computed_twice(tape, monkeypatch):
    first = _estimate(tape, DCB)
    monkeypatch.setattr(tape_fit, "estimate", None)
    assert _estimate(tape, DCB) == first


def test_a_dropped_estimate_stops_between_cases(tape):
    _second_case(tape, 1.3)
    fit, m = tape_fit_for(tape), tape.project_service.load()
    assert fit.estimate(fit.coupon_cases(m.package(DCB), _values(tape)), lambda: True).values == ()


# ---------------------------------------------------------------- 추정할 수 없는 이유

def _why(app, coupon=DCB, package=None, values=None):
    m = app.project_service.load()
    with pytest.raises(MatfitError) as e:
        tape_fit_for(app).coupon_cases(package or m.package(coupon), _values(app) if values is None else values)
    return e.value.message


def test_reasons_when_there_is_nothing_to_estimate(tmp_path):
    _fx, app = make_tape_project(tmp_path, confirm=False, datasets=False)
    assert "[시험 레시피 확정]을 누르세요" in _why(app)
    for cid in CASES:
        app.project_service.delete_case(cid)
    assert _why(app).startswith("이 시편을 쓰는 케이스가 없습니다")


def test_reasons_without_data_or_with_a_changed_coupon(tape, tmp_path):
    _fx, bare = make_tape_project(tmp_path / "bare", datasets=False)
    assert "시험 데이터가 없습니다" in _why(bare)
    pkg = tape.project_service.load().package(DCB)
    wide = replace(pkg, tape=replace(pkg.tape, width_mm=30.0), width_mm=30.0)
    assert "확정 때와 다릅니다" in _why(tape, package=wide)
    assert "판 재료의 탄성계수가 비어 있습니다" in _why(tape, values={k: v for k, v in BASELINE.items() if k != "arm.static_e"})


def test_validation_cases_are_not_used(tape):
    ps = tape.project_service
    ps.update_case(replace(ps.load().case("dcb_1"), role="validation"))
    assert "검증용뿐입니다" in _why(tape)


def test_a_time_curve_is_refused_in_plain_words(tape):
    x, y = measured("dcb", 10.0)
    register(tape, "dcb_1", x / 100, y, AxisKind.TIME)
    assert "하중–변위 곡선이 아닙니다" in _why(tape)
    assert "하중–변위 곡선이 아닙니다" in tape_fit_for(tape).judge(["dcb_1"])[0].error


# ---------------------------------------------------------------- 변수 추천(fit_advisor)

KEYS = tuple(TRUTH)


def _advice(app, cases, keys=KEYS):
    from ap_pkg_matfit.application.fit_advisor import advisor_for
    adv = advisor_for(app).advise_plan("fit", "tape.static@1", list(cases), keys, 40)
    return adv, {a.key: a for a in adv.keys}


def test_the_advice_uses_the_curves_not_the_bending_rules(tape):
    adv, by = _advice(tape, CASES)
    assert "TAPE_CURVES" in adv.flags and adv.notes[0].startswith("시편의 하중 곡선을 계산한 기준")
    assert {k for k in TRUTH if by[k].action == "fit" and by[k].reasons == ("IDENTIFIED",)} == set(TRUTH)


def test_the_advice_lowers_what_the_coupons_cannot_tell(tape):
    _adv, by = _advice(tape, ["dcb_1"])
    assert by["tape.coh_t0"].action == by["tape.coh_g1c"].action == "fit"
    for key in ("tape.coh_s0", "tape.coh_g2c"):
        assert by[key].action == "either" and by[key].reasons == ("TAPE_NO_COUPON",), key
        assert by[key].fixed_value == pytest.approx(BASELINE[key]) and by[key].fixed_source == "baseline"


def test_the_advice_for_a_soft_adhesive(tape):
    tape.project_service.update_baseline(SOFT)
    _adv, by = _advice(tape, CASES)
    assert by["tape.coh_s0"].action == "either" and by["tape.coh_s0"].reasons[0] in ("TAPE_WEAK", "TAPE_SAME_SHAPE")
    assert by["tape.coh_g1c"].action == "fit"


def test_a_case_that_cannot_be_judged_is_in_the_notes(tmp_path):
    _fx, app = make_tape_project(tmp_path, datasets=False)
    add_measured_dataset(app, "dcb_1", 10.0, "dcb")
    adv, by = _advice(app, CASES)
    assert any(n.startswith("enf_1: 정할 수 있는 변수를 계산하지 못함") for n in adv.notes)
    assert by["tape.coh_t0"].action == by["tape.coh_s0"].action == "fit"


def test_the_budget_goes_to_what_can_be_told(tape):
    """시도 횟수 한도로 자리가 둘뿐이면 정하기 어려운 변수가 앞에 있어도 정할 수 있는 변수를 고른다."""
    from ap_pkg_matfit.application.fit_advisor import advisor_for
    adv = advisor_for(tape).advise_plan("fit", "tape.static@1", ["dcb_1"],
                                        ("tape.coh_s0", "tape.static_e", "tape.coh_t0", "tape.coh_g1c"), 20)
    assert adv.keys_with("fit") == ("tape.coh_t0", "tape.coh_g1c")
    assert {a.key: a.reasons for a in adv.keys}["tape.static_e"] == ("TAPE_OTHER_VALUE",)


def test_no_cases_no_judgement(tape):
    adv, by = _advice(tape, [])
    assert "TAPE_CURVES" not in adv.flags and all(a.action == "fit" for k, a in by.items() if k in TRUTH)
