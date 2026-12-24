"""테이프 고속 전단 시험의 설명서·플러그인과 한 속도 판정(계약 stage30-tape-shear §7). 값은 모두 일반 예시값이다."""
from __future__ import annotations

from dataclasses import fields, replace

import pytest

from ap_pkg_matfit.application.speed_scope import one_speed_kinds, unused_rates
from ap_pkg_matfit.application.tape_shear_recipes import TAPE_SHEAR_LINK
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import COMPRESSION_IMPACT, TAPE_IMPACT, TAPE_SHEAR, TEST_KINDS
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.plugins.test_types.tape_shear import TapeShear
from tests.fixtures.tape_impact import tape_impact_registered
from tests.fixtures.tape_shear import (
    BASELINE, NORMAL_KEYS, NORMAL_RATES, SHEAR_KEYS, SHEAR_RATES, tape_shear_registered,
)

LINKED = CaseSpec("shear_1", "spec_a", TAPE_SHEAR.test_id, TAPE_SHEAR.default_jig, "front", None, "fit",
                  TAPE_SHEAR.load_defaults, test_recipe_id="shear_std--shear_a", test_recipe_hash="a" * 64)
N, S = TAPE_IMPACT.test_id, TAPE_SHEAR.test_id


def test_the_kind_differs_from_the_normal_test_only_where_the_direction_matters(tmp_path):
    k = TAPE_SHEAR
    assert {f.name for f in fields(k) if getattr(k, f.name) != getattr(TAPE_IMPACT, f.name)} == {
        "test_id", "label", "model_tab", "model_tab_label", "jig_kind", "default_jig", "input_panel", "recipe_link", "load_defaults",
        "fit_keys", "objective", "gate_profile", "unseen_keys", "unseen_reason", "speed_values"}
    assert set(k.fit_keys[0]) == set(TAPE_IMPACT.unseen_keys) and set(k.unseen_keys) == set(TAPE_IMPACT.fit_keys[0])
    catalog = FileProfileCatalog(tmp_path)
    assert catalog.objective(k.objective).lowpass_hz == 5000 and k.role_metric in catalog.gate(k.gate_profile, "stop").required_metrics
    assert k.recipe_link == TAPE_SHEAR_LINK.kind


def test_a_case_is_checked_with_the_shear_names():
    test = TapeShear()
    assert test.validate(LINKED) == ()
    with tape_shear_registered():
        s = test.setup(LINKED)
    assert (s.test_id, s.jig.kind, s.load.impactor_mass_t) == (S, "tape_shear", 2.0e-4)
    (issue,) = test.validate(replace(LINKED, test_recipe_id=None, test_recipe_hash=None))
    assert "테이프 고속 전단 탭에서 [시험 레시피 확정]" in issue.message
    with pytest.raises(MatfitError):
        test.setup(replace(LINKED, jig_profile_id=TAPE_IMPACT.default_jig))


# ---------------------------------------------------------------- 한 속도 판정

def test_each_test_is_judged_on_its_own():
    one, low, high = (S, None, SHEAR_KEYS), (S, None, SHEAR_KEYS), (S, "low.low", SHEAR_RATES)
    with tape_impact_registered(), tape_shear_registered():
        assert one_speed_kinds([(N, None, NORMAL_KEYS), one]) == (TAPE_IMPACT, TAPE_SHEAR)
        assert one_speed_kinds([(N, None, NORMAL_KEYS), low, high]) == (TAPE_IMPACT,)
        assert one_speed_kinds([(N, "project:x#sha256=0", NORMAL_RATES), one]) == (TAPE_SHEAR,)
        assert one_speed_kinds([("bending.3point@1", None, ("die.static_e",))]) == ()


@pytest.mark.parametrize(("kind", "keys", "rate"), [
    (TAPE_IMPACT, NORMAL_KEYS, "tape.coh_t1"),
    (replace(COMPRESSION_IMPACT, test_id="probe.rate@1", rate_by_stage=True, rate_params=("cs_c", "cs_p"),
             rate_labels=("기준 변형률 속도 C", "지수 P")), ("al.sigma_y", "al.etan"), "al.cs_c")])
def test_a_stage_that_searches_a_rate_value_is_not_one_speed(kind, keys, rate):
    """확정값을 받지 않아도, 시험 이름과 무관하게: 한 단계에서 정적 값과 속도 값을 함께 맞추는 계획의 속도 값을 지우지 않는다."""
    new = TEST_KINDS.get(kind.test_id) is None
    TEST_KINDS.register(kind)
    try:
        assert one_speed_kinds([(kind.test_id, None, keys)]) == (kind,)
        assert set(unused_rates([(kind.test_id, None, keys)], (rate,), {rate.partition(".")[0]})) == {rate}
        both = [(kind.test_id, None, (*keys, rate))]
        assert one_speed_kinds(both) == () and unused_rates(both, (rate,), {rate.partition(".")[0]}) == {}
    finally:
        if new:
            TEST_KINDS.unregister(kind.test_id)


@pytest.mark.parametrize("without", [(), ("tape.coh_edot_s", "tape.coh_edot_g2")])
def test_only_the_rated_test_keeps_its_values_and_their_reference_rates(without):
    """전단의 기준 속도가 비어 있으면 재료 모델은 수직 쪽 기준 속도를 쓴다: 그때는 그것을 남긴다."""
    table = {k: v for k, v in BASELINE.items() if k not in without}
    rates = {f"tape.{n}" for n in TAPE_SHEAR.rate_params} & set(table)
    own = {"tape.coh_edot_t", "tape.coh_edot_g1"} if without else {"tape.coh_edot_s", "tape.coh_edot_g2"}
    with tape_impact_registered(), tape_shear_registered():
        gone = unused_rates([(N, None, NORMAL_KEYS), (S, "low.low", SHEAR_RATES)], table, ("panel", "tape"))
        assert rates - set(gone) == {*SHEAR_RATES, *own}
        gone = unused_rates([(N, "low.low", NORMAL_RATES), (S, None, SHEAR_KEYS)], table, ("panel", "tape"))
        assert rates - set(gone) == {*NORMAL_RATES, "tape.coh_edot_t", "tape.coh_edot_g1"}
        assert set(unused_rates([(N, None, NORMAL_KEYS), (S, None, SHEAR_KEYS)], table, ("tape",))) == rates
        assert unused_rates([(N, "a.b", NORMAL_RATES), (S, "a.b", SHEAR_RATES)], table, ("tape",)) == {}
