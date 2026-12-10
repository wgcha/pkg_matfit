"""단계 8 Q3: 시험 정의 `impact.chit@1`."""
from __future__ import annotations

import dataclasses

import pytest

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.specimens import CaseSpec, ImpactorSpec
from ap_pkg_matfit.plugins.test_types import chit_impact

HASH = "ab" * 32
CASE = CaseSpec("chit_25", "s", "impact.chit@1", "jig.chit@1", "rear", None, "fit",
                (("end_time", 2.6e-4), ("mass", 5.6e-6), ("velocity", 2500.0)),
                test_recipe_id="chit_rear_comp", test_recipe_hash=HASH)
P = chit_impact.ChitImpact()


def test_valid_case_setup():
    assert P.validate(CASE) == ()
    s = P.setup(CASE)
    assert s.test_id == "impact.chit@1" and s.jig.kind == "chit_impact" and s.jig.initial_gap_mm == 0.0
    assert s.load.kind == "initial_velocity" and s.load.velocity_mm_s == 2500.0
    assert s.load.end_time_s == 2.6e-4 and s.load.impactor_mass_t == 5.6e-6
    assert [c.name for c in s.output_request.channels] == ["contact_force", "impactor_displacement"]
    assert all(c.sampling_dt_s == pytest.approx(2.6e-7) for c in s.output_request.channels)
    assert s.flexure is None and s.impactor is None and s.orientation == "rear"
    p = P.profile(CASE)
    assert p.curve == "force_time" and p.curves == ("force_time", "force_displacement")
    assert {"peak_force", "impulse", "contact_time"} <= set(p.metrics)


@pytest.mark.parametrize("over,path", [
    ({"test_recipe_id": None}, "test_recipe_id"),
    ({"test_recipe_id": "Bad ID"}, "test_recipe_id"),
    ({"test_recipe_hash": None}, "test_recipe_hash"),
    ({"test_recipe_hash": "ab" * 31}, "test_recipe_hash"),
    ({"test_recipe_hash": "AB" * 32}, "test_recipe_hash"),
    ({"impactor": ImpactorSpec("steel")}, "impactor"),
    ({"jig_overrides": (("support_span_mm", 30.0),)}, "jig_overrides"),
    ({"load": (("end_time", 2.6e-4), ("velocity", 2500.0))}, "load.mass"),
    ({"jig_profile_id": "jig.impact.std@1"}, "jig_profile_id"),
])
def test_invalid_inputs(over, path):
    case = dataclasses.replace(CASE, **over)
    issues = P.validate(case)
    assert [i.path for i in issues] == [path]
    assert all(i.code == ErrorCode.INVALID_INPUT for i in issues)
    with pytest.raises(MatfitError) as e:
        P.setup(case)
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_no_import_of_other_test_types():
    src = open(chit_impact.__file__, encoding="utf-8").read()
    assert "validate_case(" in src
    for other in ("compact_impact", "three_point", "four_point"):
        assert f"import {other}" not in src and f".{other}" not in src
