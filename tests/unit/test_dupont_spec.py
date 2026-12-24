"""테이프 고속 시험의 시험 조건 DTO와 확정 해시(계약 stage28-tape-impact §3). 치수는 모두 일반 예시값이다."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.domain.chit_geometry import NEW_DRAFT_MESH
from ap_pkg_matfit.domain.chit_spec import ContactOptions, IdPlan, SupportSpec
from ap_pkg_matfit.domain.dupont_spec import (
    STEEL, DupontMeshSpec, TapeImpactMethod, TapeImpactRecipe, cleaned_spec, default_spec, tape_impact_hash,
)
from ap_pkg_matfit.domain.geometry import frame_package
from ap_pkg_matfit.domain.hashing import canonical_json
from ap_pkg_matfit.domain.mesh import CheckResult
from ap_pkg_matfit.domain.opening import Opening
from ap_pkg_matfit.domain.rig import ForceChannelSpec, RigConfig, RigInterface
from ap_pkg_matfit.domain.rig_blocks import tip_mesh_plan
from ap_pkg_matfit.domain.tape_frame import new_frame

SPEC = default_spec()
RIG = RigConfig("rig_a", "0" * 64, ((101, "fixed"), (102, "replace")),
                RigInterface("-x", 101, (0.0, 0.0, 0.0), ForceChannelSpec("section", 101)))
IDS = IdPlan(*(9_000_001,) * 7)


def plate(**kw):
    return replace(SPEC, jig_plate=replace(SPEC.jig_plate, **kw))


def opening(o: Opening):
    return plate(opening=o)


def hash_of(spec, *, rig=RIG, fixed="f" * 64, package="p" * 64, ids=IDS) -> str:
    return tape_impact_hash(rig, fixed, package, spec, ids)


# ---------------------------------------------------------------- 처음 값

def test_default_layout():
    s, p, t = SPEC.supports, SPEC.jig_plate, SPEC.tip
    assert (s.thickness_mm, s.width_mm, s.length_mm, s.span_mm) == (15.0, 10.0, 60.0, 50.0)
    assert (p.size_a_mm, p.size_b_mm, p.thickness_mm, p.opening) == (60.0, 60.0, 5.0, Opening("circle", 25.0))
    assert s.material == p.material == STEEL
    assert (t.diameter_mm, t.length_mm, t.cap_radius_mm, t.initial_gap_mm, t.material.material) == (
        20.0, 20.0, None, 0.01, "rigid")
    assert SPEC.contacts == ContactOptions("tied")


def test_the_tip_mesh_is_the_one_of_a_new_impact_method():
    got = DupontMeshSpec().tip_spec()
    names = [n for n in type(got).__dataclass_fields__ if n.startswith("tip_")]
    assert names and {n: getattr(got, n) for n in names} == {n: getattr(NEW_DRAFT_MESH, n) for n in names}
    assert replace(DupontMeshSpec(), tip_axial_size_mm=1.5).tip_spec().tip_axial_size_mm == 1.5
    assert tip_mesh_plan(20.0, 20.0, None, got).elements == 11_264                      # 계약 §6의 기본 요소 수


# ---------------------------------------------------------------- 저장

def test_method_and_recipe_round_trip():
    spec = replace(opening(Opening("rect", size_a_mm=25.0, size_b_mm=20.0, offset_a_mm=1.0)), specimen_offset_b_mm=-0.5,
                   contacts=ContactOptions("automatic", 0.2, 0.1, 0.5))
    method = TapeImpactMethod("impact_a", RIG, spec, applies_to=("frame_a",), note="메모")
    recipe = TapeImpactRecipe(
        "impact_a--frame_a", "a" * 64, RIG, "f" * 64, True, False, (), (), frame_package("frame_a", new_frame()),
        "p" * 64, spec, IDS, "m" * 64, (CheckResult("volume", True, 0.0, "≤ 1e-9", ""),), "d" * 64, "impact_a")
    for tp, obj in ((TapeImpactMethod, method), (TapeImpactRecipe, recipe)):
        assert decode(tp, json.loads(canonical_json(obj))) == obj
    assert "library_ref" not in json.loads(canonical_json(method))


# ---------------------------------------------------------------- 확정 해시

def test_values_that_are_not_used_do_not_change_the_hash():
    leftover = opening(Opening("circle", 25.0, size_a_mm=20.0, size_b_mm=30.0))
    same_friction = replace(SPEC, contacts=ContactOptions("tied", 0.2, 0.2))
    assert hash_of(leftover) == hash_of(SPEC) and cleaned_spec(leftover) == SPEC
    assert hash_of(same_friction) == hash_of(replace(SPEC, contacts=ContactOptions("tied", 0.2)))


@pytest.mark.parametrize("spec", [
    plate(thickness_mm=6.0), plate(offset_a_mm=1.0), plate(material=replace(STEEL, e_mpa=7.0e4)),
    opening(Opening("circle", 24.0)), opening(Opening("circle", 25.0, offset_b_mm=1.0)),
    opening(Opening("rect", size_a_mm=25.0, size_b_mm=25.0)),
    replace(SPEC, specimen_offset_a_mm=1.0), replace(SPEC, specimen_offset_b_mm=1.0),
    replace(SPEC, supports=SupportSpec(15.0, 10.0, 60.0, 55.0, STEEL)),
    replace(SPEC, contacts=ContactOptions("automatic")),
    replace(SPEC, tip=replace(SPEC.tip, length_mm=30.0)), replace(SPEC, mesh=DupontMeshSpec(plate_layers=4)),
])
def test_every_condition_changes_the_hash(spec):
    assert hash_of(spec) != hash_of(SPEC)


def test_the_rig_the_specimen_and_the_ids_change_the_hash():
    others = [hash_of(SPEC, rig=replace(RIG, rig_id="rig_b")), hash_of(SPEC, fixed="e" * 64),
              hash_of(SPEC, package="q" * 64), hash_of(SPEC, ids=replace(IDS, node=1))]
    assert len({hash_of(SPEC), *others}) == 5
