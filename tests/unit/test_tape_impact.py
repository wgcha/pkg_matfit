"""테이프 고속 시험의 설명서·플러그인·목적함수·속도 구분(계약 stage28-tape-impact §3·§7·§9). 값은 모두 일반 예시값이다."""
from __future__ import annotations

from dataclasses import replace

import pytest

from ap_pkg_matfit.application.evaluations import material_rate, stage_rate
from ap_pkg_matfit.application.tape_impact_recipes import TAPE_IMPACT_LINK
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.specimens import CaseSpec, ImpactorSpec
from ap_pkg_matfit.domain.test_kinds import BUILTIN_TEST_KINDS, TAPE_IMPACT, TAPE_STATIC, TEST_KINDS
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.plugins.test_types.tape_impact import TapeImpact
from tests.fixtures.tape_impact import tape_impact_registered

LINKED = CaseSpec("imp_1", "spec_a", TAPE_IMPACT.test_id, TAPE_IMPACT.default_jig, "front", None, "fit",
                  TAPE_IMPACT.load_defaults, test_recipe_id="dupont--frame", test_recipe_hash="a" * 64)


def test_the_kind_is_defined_but_not_turned_on():
    k = TAPE_IMPACT
    assert k not in BUILTIN_TEST_KINDS and TEST_KINDS.get(k.test_id) is None
    assert (k.x_axis, k.rate, k.rate_by_stage, k.mass_scaling) == ("time", "dynamic", True, True)
    assert k.recipe_link == TAPE_IMPACT_LINK.kind and TAPE_IMPACT_LINK.builds_model
    assert dict(k.load_defaults) == {"velocity": 2000.0, "mass": 5.0e-5, "end_time": 1.0e-3}
    assert not set(k.unseen_keys) & set(k.fit_keys[0]) and "ENF" in k.unseen_reason
    assert not any(b.unseen_keys for b in BUILTIN_TEST_KINDS)                 # 다른 시험의 계획은 그대로다


def test_only_the_tape_impact_turns_the_rate_off_without_a_lock():
    with tape_impact_registered():
        assert [stage_rate(TAPE_IMPACT.test_id, lock) for lock in (None, "low.low")] == ["static", "dynamic"]
        assert material_rate(TAPE_IMPACT.test_id) == "dynamic"                  # 검증·발행은 단계가 없다
    for k in BUILTIN_TEST_KINDS:
        assert {stage_rate(k.test_id, lock) for lock in (None, "low.low")} == {material_rate(k.test_id)}
    assert stage_rate(TAPE_STATIC.test_id, "low.low") == "static"


def test_a_linked_case_sets_up_a_free_impact():
    test = TapeImpact()
    assert test.kind is TAPE_IMPACT and test.validate(LINKED) == ()
    with tape_impact_registered():
        s = test.setup(replace(LINKED, load=(*LINKED.load, ("dt2ms", -1.0e-8))))
    assert (s.load.kind, s.load.velocity_mm_s, s.load.end_time_s, s.load.impactor_mass_t, s.load.dt2ms_s) == (
        "initial_velocity", 2000.0, 1.0e-3, 5.0e-5, -1.0e-8)
    assert [c.name for c in s.output_request.channels] == ["contact_force", "impactor_displacement"]
    assert test.profile(LINKED).curve == "force_time"


@pytest.mark.parametrize(("change", "path", "text"), [
    ({"test_recipe_id": None, "test_recipe_hash": None}, "test_recipe_id", "[시험 레시피 확정]"),
    ({"jig_overrides": (("support_span_mm", 80.0),)}, "jig_overrides", "시험 레시피에서 고치세요"),
    ({"impactor": ImpactorSpec("rigid")}, "impactor", "시험 레시피에서 고치세요"),
    ({"load": (("end_time", 1.0e-3), ("velocity", 2000.0))}, "load.mass", "누락"),
])
def test_values_that_belong_to_the_recipe_are_refused_on_a_case(change, path, text):
    case = replace(LINKED, **change)
    issues = TapeImpact().validate(case)
    assert any(i.path == path and text in i.message for i in issues), issues
    with pytest.raises(MatfitError):
        TapeImpact().setup(case)


def test_the_objective_compares_the_whole_curve_and_two_metrics(tmp_path):
    catalog, case = FileProfileCatalog(tmp_path), LINKED
    spec, gate = catalog.objective(TAPE_IMPACT.objective), catalog.gate(TAPE_IMPACT.gate_profile, "stop")
    assert spec.curve == TapeImpact().profile(case).curve and spec.time_align == "onset"
    assert {m.name for m in spec.metrics} == set(TapeImpact().profile(case).metrics)
    assert {m.name for m in spec.metrics if m.weight > 0} == {"peak_force", "impulse"} == set(gate.required_metrics)
    assert spec.r2_weight > 0 and TAPE_IMPACT.role_metric in gate.required_metrics
