"""테이프 고속 시험의 설명서·플러그인·목적함수·속도 구분(계약 stage28-tape-impact §3·§7·§9). 값은 모두 일반 예시값이다."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.application.evaluations import material_rate, stage_rate
from ap_pkg_matfit.application.tape_impact_recipes import TAPE_IMPACT_LINK
from ap_pkg_matfit.domain.curves import AxisKind, CurveSeries
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.impact_record import from_first_load
from ap_pkg_matfit.domain.objectives import evaluate
from ap_pkg_matfit.domain.results import SimulationResult
from ap_pkg_matfit.domain.run_view import Observation, align_for_display
from ap_pkg_matfit.domain.specimens import CaseSpec, ImpactorSpec, ObservationSet
from ap_pkg_matfit.domain.test_kinds import BUILTIN_TEST_KINDS, TAPE_IMPACT, TAPE_SHEAR, TAPE_STATIC, TEST_KINDS
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.plugins.test_types.tape_impact import TapeImpact
from tests.fixtures.tape_impact import FRAME_A, measured, tape_impact_registered

OTHERS = tuple(k for k in BUILTIN_TEST_KINDS if k is not TAPE_IMPACT)
BEFORE = BUILTIN_TEST_KINDS[:BUILTIN_TEST_KINDS.index(TAPE_IMPACT)]       # 테이프 고속 앞의 시험(뒤는 고속 전단과 압축 둘)
LINKED = CaseSpec("imp_1", "spec_a", TAPE_IMPACT.test_id, TAPE_IMPACT.default_jig, "front", None, "fit",
                  TAPE_IMPACT.load_defaults, test_recipe_id="dupont--frame", test_recipe_hash="a" * 64)


def test_the_kind_is_registered_after_the_tape_static_test():
    k = TAPE_IMPACT
    assert BUILTIN_TEST_KINDS[:len(BEFORE) + 1] == (*BEFORE, k) and BEFORE[-1] is TAPE_STATIC and TEST_KINDS.get(k.test_id) is k
    assert BUILTIN_TEST_KINDS[len(BEFORE) + 1] is TAPE_SHEAR
    assert {b.family for b in BUILTIN_TEST_KINDS[len(BEFORE) + 2:]} == {"compression"}
    assert (k.x_axis, k.rate, k.rate_by_stage, k.mass_scaling) == ("time", "dynamic", True, True)
    assert k.recipe_link == TAPE_IMPACT_LINK.kind and TAPE_IMPACT_LINK.builds_model
    assert dict(k.load_defaults) == {"velocity": 2000.0, "mass": 5.0e-5, "end_time": 1.0e-3}
    assert not set(k.unseen_keys) & set(k.fit_keys[0]) and "ENF" in k.unseen_reason
    assert not any(b.unseen_keys for b in OTHERS if b is not TAPE_SHEAR)     # 다른 시험의 계획은 그대로다


def test_only_the_tape_impact_turns_the_rate_off_without_a_lock():
    """테이프 고속(노멀·전단)과 충격 압축(같은 속도 고르기)만 확정값 없는 단계에서 속도 항을 끈다."""
    with tape_impact_registered():
        assert [stage_rate(TAPE_IMPACT.test_id, lock) for lock in (None, "low.low")] == ["static", "dynamic"]
        assert material_rate(TAPE_IMPACT.test_id) == "dynamic"                  # 검증·발행은 단계가 없다
    assert [k.family for k in OTHERS if k.rate_by_stage] == ["tape", "compression"]
    for k in OTHERS:
        if not k.rate_by_stage:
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


@pytest.mark.parametrize("end", [1.0e-4, 1.0e-3, 1.0e-2])
def test_the_output_keeps_up_with_a_rise_of_20_us(end):
    with tape_impact_registered():
        setup = TapeImpact().setup(replace(LINKED, load=tuple({**dict(LINKED.load), "end_time": end}.items())))
    assert {c.sampling_dt_s for c in setup.output_request.channels} == {min(end / 1000, 1.0e-6)}


def series(x, y) -> CurveSeries:
    return CurveSeries(x, y, AxisKind.TIME, AxisKind.FORCE, "s", "N", None)


@pytest.mark.parametrize("cut", [6.0e-5, 8.0e-5, 2.0e-4])
def test_data_that_ends_with_load_left_is_compared_up_to_its_end(cut, tmp_path):
    """해석은 데이터보다 길게 푼다. 참값의 해석이라도 끝까지 적분하면 충격량이 어긋난다: 데이터가 있는 시간까지만 견준다."""
    catalog, hit = FileProfileCatalog(tmp_path), measured(FRAME_A, 2000.0, end_time=9.0e-4)
    spec = catalog.objective(TAPE_IMPACT.objective)
    t = np.arange(0.0, 9.0e-4, 1.0e-6)
    force = np.interp(t, hit.time, hit.force)
    data, _ = from_first_load(series(t[t <= cut], force[t <= cut]))
    late = SimulationResult("c", (("force_time", series(t[t <= 1.5 * cut + 5.0e-6], force[t <= 1.5 * cut + 5.0e-6])),), None, None,
                            "normal")
    seen = ObservationSet("d", "c", "fit", data, None, (), None, None, "mean")
    now, whole = (evaluate(seen, late, q) for q in (spec, replace(spec, compare_range="full")))
    error = [next(m.rel_error_pct for m in e.metrics if m.name == "impulse") for e in (now, whole)]
    assert error[0] < 0.5 and now.loss < 0.01 and now.notes == ()
    assert error[1] > 3.0 and whole.loss > now.loss
    stage, (x, y) = {"objective": to_jsonable(spec)}, (late.curves[0][1].x, late.curves[0][1].y)
    shown = align_for_display(stage, Observation("c", "time", "s", "N", data.x, data.y, data.y, data.y), (x, y))
    assert shown.shift_s == now.time_shift_s and not shown.incomplete


def test_the_other_objectives_still_compare_the_whole_curve(tmp_path):
    catalog = FileProfileCatalog(tmp_path)
    for k in OTHERS:
        if k is TAPE_SHEAR:              # 같은 충격 기록이라 비교 범위도 테이프 고속과 같다
            continue
        assert "compare_range" not in to_jsonable(catalog.objective(k.objective)) and not k.impact_record
