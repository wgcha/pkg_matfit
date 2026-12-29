"""시험 레시피 라이브러리의 버전 참조와 값 비교(`domain/recipe_library.py`, 계약 stage25 §3·§4). 값은 모두 예시 값이다."""
from __future__ import annotations

from dataclasses import dataclass, fields, replace

import pytest

from ap_pkg_matfit.application.bend_recipes import BendMethod, BendMethodCondition
from ap_pkg_matfit.domain.chit_spec import (
    ChitSpec, ElasticSpec, PcbSpec, PlacementSpec, RigMethod, SupportSpec, TipSpec,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.recipe_library import (
    LibraryRef, ValueChange, diff_values, flatten, format_ref, parse_ref,
)
from ap_pkg_matfit.domain.rig import ForceChannelSpec, RigConfig, RigInterface
from ap_pkg_matfit.domain.specimens import ImpactorSpec

SHA = "0123456789ab" + "c" * 52
STEEL = ElasticSpec(200000.0, 0.3, 7.85e-9)
BEND = BendMethod("bend3_std", "bending.3point@1", "jig.3pt.std@1",
                  (("punch_radius_mm", 2.0), ("support_span_mm", 9.0)), "aligned_hexa_v1",
                  (BendMethodCondition("front", "front"), BendMethodCondition("rear", "rear")),
                  ("pkg_a",))
CONFIG = RigConfig("rig_a", SHA, ((101, "fixed"), (102, "replace")),
                   RigInterface("-x", 101, (1.0, 2.0, 3.0), ForceChannelSpec("section", 101)))
CHIT = ChitSpec("compression", "rear", None, None, PcbSpec(1.0, 60.0, 60.0, STEEL), PlacementSpec(),
                TipSpec(10.0, 20.0, None, ImpactorSpec()))
RIG = RigMethod("comp_rear", CONFIG, CHIT)
SKIP = ("method_id", "applies_to", "library_ref", "note")


def _diff(a: object, b: object) -> dict[str, tuple[object, object]]:
    return {c.path: (c.old, c.new) for c in diff_values(flatten(a, SKIP), flatten(b, SKIP))}


# ---------------------------------------------------------------- 버전 참조

def test_ref_round_trip_uses_first_12_of_sha():
    text = format_ref("comp_rear", 12, SHA)
    assert text == "comp_rear@12:0123456789ab"
    assert parse_ref(text) == LibraryRef("comp_rear", 12, "0123456789ab")
    assert format_ref("comp_rear", 12, SHA[:12]) == text


@pytest.mark.parametrize("text", [
    "", None, 3, "comp_rear", "comp_rear@2", "comp_rear@2:", "comp_rear@0:0123456789ab", "comp_rear@02:0123456789ab",
    "comp_rear@-1:0123456789ab", "comp_rear@x:0123456789ab", "comp_rear@2:0123456789a", "comp_rear@2:0123456789abc",
    "comp_rear@2:0123456789AB", "comp_rear@2:0123456789ag", "Comp@2:0123456789ab", "@2:0123456789ab",
    "comp_rear@2:0123456789ab\n", " comp_rear@2:0123456789ab", "comp_rear@２:0123456789ab"])
def test_parse_ref_returns_none_for_bad_text(text):
    assert parse_ref(text) is None


@pytest.mark.parametrize("args", [("Comp", 1, SHA), ("comp", 0, SHA), ("comp", 1, "0123"), ("a@1", 1, SHA)])
def test_format_ref_refuses_what_it_cannot_read_back(args):
    with pytest.raises(MatfitError) as e:
        format_ref(*args)
    assert e.value.code == ErrorCode.INVALID_INPUT and e.value.issues[0].path == "library_ref"


# ---------------------------------------------------------------- 펴기

def test_flatten_shows_default_fields_that_storage_omits():
    flat = flatten(BEND)
    assert "support_material" not in to_jsonable(BEND)                # 저장에서는 빠진다  # type: ignore[operator]
    assert flat["support_material"] == "rigid" and flat["friction_static"] == 0.0
    assert flat["friction_dynamic"] is None and flat["library_ref"] == "" and flat["note"] == ""
    assert flat["conditions.front.span_offset_mm"] == 0.0 and flat["conditions.rear.jig_overrides"] is None
    assert flatten(RIG)["rig.interface.force.section_plane"] == ()
    assert flatten(RIG)["chit.contacts.friction_decay"] == 0.0


def test_flatten_paths_for_pairs_keyed_lists_and_nested_dataclasses():
    flat = flatten(BEND)
    assert flat["jig_overrides.support_span_mm"] == 9.0 and "jig_overrides" not in flat
    assert flat["conditions.front.orientation"] == "front" and "conditions.front.key" not in flat
    assert flat["applies_to"] == ("pkg_a",)                           # 그 밖의 목록은 통째로
    rig = flatten(RIG)
    assert rig["rig.roles.101"] == "fixed" and rig["rig.roles.102"] == "replace"
    assert rig["rig.interface.mount_center"] == (1.0, 2.0, 3.0)       # 숫자 튜플은 통째로
    assert rig["rig.interface.force.contact"] == "section" and rig["rig.interface.force.entity_id"] == 101
    assert rig["chit.pcb.material.e_mpa"] == 200000.0 and rig["chit.supports"] is None and rig["ids.node"] == 0


def test_flatten_every_leaf_of_rig_config_is_covered():
    flat = flatten(CONFIG)
    assert set(flat) == {"rig_id", "rig_sha256", "roles.101", "roles.102", "interface.impact_axis",
                         "interface.mount_pid", "interface.mount_center", "interface.base_fix",
                         "interface.base_sets",
                         *(f"interface.force.{f.name}" for f in fields(ForceChannelSpec))}


def test_flatten_skip_is_a_path_with_everything_below():
    flat = flatten(RIG, (*SKIP, "rig.rig_id", "chit"))
    assert not {"method_id", "note", "applies_to", "library_ref", "rig.rig_id"} & set(flat)
    assert "rig.rig_sha256" in flat and not any(p.startswith("chit") for p in flat)

    @dataclass(frozen=True)
    class Outer:
        note: str
        rig: RigConfig

    assert "rig.rig_id" in flatten(Outer("x", CONFIG), ("rig_id", "note"))   # 이름이 아니라 경로로 뺀다


def test_flatten_keeps_ambiguous_lists_whole():
    dup = replace(BEND, jig_overrides=(("a", 1.0), ("a", 2.0)),
                  conditions=(BendMethodCondition("front", "front"), BendMethodCondition("front", "rear")))
    flat = flatten(dup)
    assert flat["jig_overrides"] == (("a", 1.0), ("a", 2.0)) and flat["conditions"] == dup.conditions   # 이름 겹침

    @dataclass(frozen=True)
    class Points:
        xy: tuple[tuple[float, float], ...] = ((0.0, 1.0), (0.5, 2.0))
        flags: tuple[tuple[bool, int], ...] = ((True, 1),)

    assert flatten(Points()) == {"xy": ((0.0, 1.0), (0.5, 2.0)), "flags": ((True, 1),)}
    with pytest.raises(TypeError):
        flatten({"a": 1})


# ---------------------------------------------------------------- 비교

def test_diff_same_and_order_only_changes_are_empty():
    assert diff_values(flatten(BEND), flatten(replace(BEND))) == ()
    moved = replace(BEND, jig_overrides=BEND.jig_overrides[::-1], conditions=BEND.conditions[::-1])
    assert moved != BEND and _diff(BEND, moved) == {}
    swapped = replace(RIG, rig=replace(CONFIG, roles=CONFIG.roles[::-1]))
    assert _diff(RIG, swapped) == {}


def test_diff_reports_old_new_by_path_including_default_fields():
    new = replace(BEND, friction_static=0.2, punch_material="steel",
                  jig_overrides=(("punch_radius_mm", 2.0), ("support_span_mm", 9.5)),
                  conditions=(BEND.conditions[0], replace(BEND.conditions[1], span_offset_mm=0.5)))
    assert diff_values(flatten(BEND, SKIP), flatten(new, SKIP)) == (            # 순서 = 칸 순서
        ValueChange("jig_overrides.support_span_mm", 9.0, 9.5), ValueChange("conditions.rear.span_offset_mm", 0.0, 0.5),
        ValueChange("punch_material", "rigid", "steel"), ValueChange("friction_static", 0.0, 0.2))
    assert _diff(new, BEND)["friction_static"] == (0.2, 0.0)
    assert _diff(BEND, replace(BEND, note="메모", library_ref="a@1:0123456789ab", applies_to=())) == {}
    assert _diff(BEND, replace(BEND, friction_static=1e-15)) == {"friction_static": (0.0, 1e-15)}   # 정확히 같음


def test_diff_pair_and_nested_changes_in_rig_config():
    ifc = replace(CONFIG.interface, mount_center=(1.0, 2.0, 3.5),
                  force=replace(CONFIG.interface.force, section_plane=(0.0,) * 9))
    new = replace(CONFIG, roles=((101, "fixed"), (102, "drop")), interface=ifc)
    assert {c.path: (c.old, c.new) for c in diff_values(flatten(CONFIG), flatten(new))} == {
        "roles.102": ("replace", "drop"), "interface.mount_center": ((1.0, 2.0, 3.0), (1.0, 2.0, 3.5)),
        "interface.force.section_plane": ((), (0.0,) * 9)}


def test_diff_missing_side_is_none_and_empty_parent_is_not_repeated():
    empty = replace(BEND, jig_overrides=())
    radius, span = "jig_overrides.punch_radius_mm", "jig_overrides.support_span_mm"
    assert _diff(empty, BEND) == {radius: (None, 2.0), span: (None, 9.0)}
    assert _diff(BEND, empty) == {radius: (2.0, None), span: (9.0, None)}
    # 조건 추가: 값이 있는 칸만(방법 값을 따르는 None 칸은 보일 것이 없다)
    one = replace(BEND, conditions=BEND.conditions[:1])
    assert _diff(one, BEND) == {"conditions.rear.orientation": (None, "rear"),
                                "conditions.rear.bend_line": (None, "along_width"),
                                "conditions.rear.span_offset_mm": (None, 0.0)}
    # None ↔ 데이터클래스
    sup = replace(RIG, chit=replace(CHIT, supports=SupportSpec(5.0, 10.0, 60.0, 40.0, STEEL)))
    got = _diff(RIG, sup)
    assert "chit.supports" not in got and got["chit.supports.span_mm"] == (None, 40.0)
    # None(방법 값) ↔ 빈 목록(덮어쓰기 없음)은 뜻이 다르다
    cond = replace(BEND, conditions=(replace(BEND.conditions[0], jig_overrides=()), BEND.conditions[1]))
    assert _diff(BEND, cond) == {"conditions.front.jig_overrides": (None, ())}


def test_diff_is_never_empty_for_different_values():
    assert diff_values({}, {"a": None}) == (ValueChange("a", None, None),)
    assert diff_values({"a": None}, {}) == (ValueChange("a", None, None),)
