"""시험 레시피 값의 펼치기·고치기(계약 stage27c §9): 경로·글 → 값 변환·거절 글·못 고치는 칸. 값은 모두 예시 값이다."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Literal

import pytest

from ap_pkg_matfit.application import method_fields as mf
from ap_pkg_matfit.application.bend_recipes import BendMethod, BendMethodCondition
from ap_pkg_matfit.application.tape_impact_recipes import TapeImpactMethod
from ap_pkg_matfit.application.tape_recipes import TapeMethod
from ap_pkg_matfit.domain.chit_spec import (
    ChitSpec, ElasticSpec, IdPlan, PcbSpec, PlacementSpec, PlateSpec, RigMethod, SupportSpec, TipSpec,
)
from ap_pkg_matfit.domain.dupont_spec import default_spec
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.recipe_library import flatten
from ap_pkg_matfit.domain.rig import ForceChannelSpec, RigConfig, RigInterface
from ap_pkg_matfit.domain.specimens import ImpactorSpec
from ap_pkg_matfit.ui.recipe_library_model import VALUE_LABELS

EL = ElasticSpec(7.0e4, 0.33, 2.7e-9)
CHIT = ChitSpec("compression", "front", SupportSpec(5.0, 10.0, 60.0, 40.0, EL), PlateSpec(7.0, 50.0, 50.0, EL),
                PcbSpec(0.8, 50.0, 60.0, EL), PlacementSpec(), TipSpec(20.0, 60.0, 100.0, ImpactorSpec("aluminum")))
BEND = BendMethod("bend_std", "bending.3point@1", "jig.3pt.std@1", (("support_span_mm", 9.0),), "aligned_hexa_v1",
                  (BendMethodCondition("front", "front"),
                   BendMethodCondition("rear", "rear", span_offset_mm=0.5, friction_static=0.1)), ("pkg_a",))


RIG = RigMethod("chit_a", RigConfig("rig_a", "0" * 64, ((101, "fixed"), (102, "replace")),
                                   RigInterface("-x", 101, (1.0, 2.0, 3.0), ForceChannelSpec("section", 101))),
                CHIT, IdPlan(), "", ("pkg_a",))
TAPE = TapeMethod("tape_std", applies_to=("dcb",))
FAST = TapeImpactMethod("dupont_std", RIG.rig, default_spec(), applies_to=("frame",))
ALL = (("bend", BEND), ("rig", RIG), ("tape", TAPE), ("tape_impact", FAST))
HOLE = "spec.jig_plate.opening"


def _refuse(kind, method, *changes) -> list[tuple[str, str]]:
    with pytest.raises(MatfitError) as e:
        mf.apply_changes(kind, method, changes)
    assert str(e.value.code) == "INVALID_INPUT"
    return [(i.path, i.message) for i in e.value.issues]


def _values(kind, method) -> dict[str, object]:
    return {f.path: f.value for f in mf.method_fields(kind, method)}


def test_bend_paths_units_labels_and_choices():
    rows = {f.path: f for f in mf.method_fields("bend", BEND)}
    span = rows["jig_overrides.support_span_mm"]
    assert (span.value, span.unit, span.label) == (9.0, "mm", "지지 스팬(비우면 기본 지그 값)")
    assert rows["jig_overrides.punch_radius_mm"].value is None              # 덮어쓰지 않은 지그 항목도 고칠 수 있게 보인다
    assert "jig_overrides.load_span_mm" not in rows                         # 4점굽힘 항목
    offset = rows["conditions.rear.span_offset_mm"]
    assert (offset.value, offset.unit, offset.label) == (0.5, "mm", "조건 rear 스팬 이동")
    assert rows["conditions.front.orientation"].choices == ("front", "rear")
    # 조건마다 따로 정한 값은 있을 때만 보인다
    assert rows["conditions.rear.friction_static"].value == 0.1 and "conditions.front.friction_static" not in rows
    assert not {p for p in rows if p.split(".")[0] in ("method_id", "test_id", "applies_to", "library_ref")}
    assert mf.condition_ids(BEND) == ("bend_std:front", "bend_std:rear")


def test_paths_are_the_same_as_the_library_comparison():
    """라이브러리 비교(`flatten`)와 경로·값이 같다: 차이는 못 고치는 칸과, 비어 있어 여기서만 보이거나 빠지는 칸뿐."""
    flat = flatten(BEND)
    mine = _values("bend", BEND)
    assert {p: v for p, v in mine.items() if v is not None} == {
        p: v for p, v in flat.items() if v is not None and p not in ("method_id", "test_id", "applies_to", "library_ref")}
    chit = {f"chit.{p}": v for p, v in flatten(CHIT).items()}
    hidden = {"chit.rig_board_pid", "chit.plate.pocket_clearance_mm", "chit.direct_contact"}     # 직접 부착에서만 보인다
    assert {p: v for p, v in _values("rig", RIG).items() if p != "note"} == {
        p: v for p, v in chit.items() if p not in hidden}


def test_every_listed_value_reads_back_to_itself():
    for kind, method in ALL:
        rows = mf.method_fields(kind, method)
        texts = [(f.path, "" if f.value is None else str(f.value)) for f in rows if not f.read_only]
        assert mf.apply_changes(kind, method, texts) == method
        assert mf.changed_values(kind, method, method) == ()


def test_changes_land_where_they_point():
    new = mf.apply_changes("bend", BEND, [("jig_overrides.punch_radius_mm", "1.5"), ("jig_overrides.support_span_mm", ""),
                                          ("conditions.front.span_offset_mm", "-0.25"), ("support_material", "steel"),
                                          ("conditions.rear.friction_static", ""), ("note", " 두 번째 지그 ")])
    assert new.jig_overrides == (("punch_radius_mm", 1.5),) and new.support_material == "steel"
    assert [c.span_offset_mm for c in new.conditions] == [-0.25, 0.5] and new.conditions[1].friction_static is None
    assert new.note == " 두 번째 지그 " and new.applies_to == BEND.applies_to
    chit = mf.apply_changes("rig", RIG, [("chit.tip.cap_radius_mm", "없음"), ("chit.placement.rotation_deg", "90"),
                                            ("chit.mesh.pcb_min_layers", "3.0"), ("chit.tip.material.hourglass", "true"),
                                            ("chit.plate.pocket", "아니요"), ("chit.pcb.material.rho", "1.95e-9")]).chit
    assert chit.tip.cap_radius_mm is None and chit.placement.rotation_deg == 90 and chit.mesh.pcb_min_layers == 3
    assert isinstance(chit.mesh.pcb_min_layers, int) and chit.tip.material.hourglass is True
    assert chit.plate.pocket is False and chit.pcb.material.rho == 1.95e-9
    assert replace(chit, tip=CHIT.tip, placement=CHIT.placement, mesh=CHIT.mesh, plate=CHIT.plate, pcb=CHIT.pcb) == CHIT


def test_labels_match_the_screen():
    """값 이름은 화면 이름표(`ui/recipe_library_model.VALUE_LABELS`)와 같다. 단위와 '비우면 …' 안내만 다르다."""
    def bare(text: str) -> str:
        return re.sub(r" \[[^]]*\]|\((비우면|0 =) [^)]*\)", "", text)

    for kind, rules in mf.METHOD_RULES.items():
        screen = VALUE_LABELS[kind]
        shown = {p: t for p, t in rules.labels.items() if p != "note"}
        assert {p: bare(t) for p, t in shown.items()} == {p: bare(screen[p].label) for p in shown}
    for kind, method in ALL:         # 이름 없는 칸이 없다
        assert not [f.path for f in mf.method_fields(kind, method) if f.label == f.path.rpartition(".")[2]]


def test_tape_values_and_what_an_empty_one_means():
    rows = {f.path: f for f in mf.method_fields("tape", TAPE)}
    assert {p: f.value for p, f in rows.items() if p != "note"} == {
        p: v for p, v in flatten(TAPE).items() if p not in ("method_id", "applies_to", "library_ref", "note")}
    assert rows["jig.dcb.load_mode"].choices == ("block", "hinge") and rows["jig.enf.span_mm"].unit == "mm"
    new = mf.apply_changes("tape", TAPE, [("jig.dcb.load_mode", "hinge"), ("jig.friction_static", "0.2"),
                                          ("jig.friction_dynamic", ""), ("jig.mesh.arm_elements", "4")]).jig
    assert (new.dcb.load_mode, new.friction_static, new.friction_dynamic, new.mesh.arm_elements) == ("hinge", 0.2, None, 4)
    assert mf.condition_ids(TAPE) == ("tape_std",)
    screen = VALUE_LABELS["tape"]
    assert screen["jig.dcb.load_mode"].choices["hinge"] == "힌지" and screen["jig.enf.material"].choices["rigid"] == "강체"
    assert screen["jig.friction_dynamic"].none == "정지와 같음" and not screen["jig.enf.span_mm"].choices


def test_changed_values_name_old_and_new():
    new = mf.apply_changes("bend", BEND, [("jig_overrides.support_span_mm", "10"), ("jig_overrides.punch_radius_mm", "2")])
    assert [(c.path, c.old, c.new) for c in mf.changed_values("bend", BEND, new)] == [
        ("jig_overrides.support_span_mm", 9.0, 10.0), ("jig_overrides.punch_radius_mm", None, 2.0)]


@pytest.mark.parametrize("path,text,why", [
    ("chit.tip.diameter_mm", "20 mm", "숫자만"), ("chit.tip.diameter_mm", "", "숫자만"), ("chit.tip.diameter_mm", "nan", "숫자만"),
    ("chit.tip.diameter_mm", "1_000", "숫자만"), ("chit.tip.diameter_mm", "1e999", "숫자만"),
    ("chit.tip.cap_radius_mm", "평평하게", "비우려면"), ("chit.mesh.pcb_min_layers", "2.5", "정수"),
    ("chit.plate.pocket", "있음", "true 또는 false"), ("chit.side", "left", "front, rear 중 하나"),
    ("chit.placement.rotation_deg", "45", "0, 90 중 하나")])
def test_unreadable_text_says_what_to_write(path, text, why):
    [(where, message)] = _refuse("rig", RIG, (path, text))
    assert where == "changes[0].value" and why in message and path in message


def test_all_problems_are_reported_together_and_nothing_is_applied():
    issues = _refuse("bend", BEND, ("friction_static", "0.1"), ("friction_static", "0.2"), ("support_material", "wood"),
                     ("jig_overrides.support_span", "9"))
    assert [p for p, _m in issues] == ["changes[1].path", "changes[2].value", "changes[3].path"]
    assert "두 번" in issues[0][1] and "rigid, steel, aluminum" in issues[1][1]
    assert "jig_overrides.support_span_mm" in issues[2][1]


def test_unknown_path_suggests_similar_names():
    def hint(kind, method, path):
        return _refuse(kind, method, (path, "1"))[0][1]

    assert "chit.tip.diameter_mm" in hint("rig", RIG, "diameter_mm")             # 끝 이름만 쓴 경우
    assert "chit.tip.diameter_mm" in hint("rig", RIG, "chit.tip.diametr_mm")
    assert "chit.tip.diameter_mm" in hint("rig", RIG, "chit.tip")                # 묶음 이름만 쓴 경우
    assert "conditions.front.span_offset_mm" in hint("bend", BEND, "conditions.side.span_offset_mm")
    assert "화면에서" in hint("bend", BEND, "conditions.side.span_offset_mm")          # 조건을 더하는 일은 사람이
    no_support = replace(RIG, chit=replace(CHIT, supports=None))
    assert "chit.supports.span_mm" not in _values("rig", no_support)
    assert "화면에서" in hint("rig", no_support, "chit.supports.span_mm")


@pytest.mark.parametrize("kind,path,why", [
    ("bend", "method_id", "이름은"), ("bend", "test_id", "시험 종류"), ("bend", "applies_to", "combo_confirm"),
    ("bend", "library_ref", "라이브러리"), ("bend", "conditions.front.friction_static", "friction_static"),
    ("rig", "rig.rig_id", "시험기"), ("rig", "rig.interface.mount_center", "시험기"), ("rig", "ids.node", "번호"),
    ("rig", "chit.rig_board_pid", "시험기"), ("rig", "chit.plate.pocket_clearance_mm", "groove_width_mm")])
def test_locked_values_say_why(kind, path, why):
    [(where, message)] = _refuse(kind, BEND if kind == "bend" else RIG, (path, "1"))
    assert where == "changes[0].path" and why in message and "비슷한 이름" not in message


def test_rig_values_are_checked_without_a_target():
    """저장 검사는 마찰만 보므로 지그·재료·메쉬 값은 여기서 본다. 전부터 있던 오류는 다른 값을 고치는 것을 막지 않는다."""
    old = RIG

    def issues(method, *changes):
        return [i.path for i in mf.new_value_issues("rig", method, mf.apply_changes("rig", method, changes))]

    assert issues(old, ("chit.tip.diameter_mm", "10")) == []
    assert issues(old, ("chit.tip.diameter_mm", "0")) == ["chit.tip.diameter_mm"]
    assert issues(old, ("chit.supports.span_mm", "8")) == ["chit.supports.span_mm"]
    assert issues(old, ("chit.supports.span_mm", "8"), ("chit.supports.width_mm", "4")) == []      # 마지막 상태로 본다
    assert issues(old, ("chit.tip.material.material", "custom")) == ["chit.tip.material.e_mpa", "chit.tip.material.nu"]
    assert issues(old, ("chit.tip.material.nu", "0.6")) == ["chit.tip.material.nu"]
    broken = replace(old, chit=replace(CHIT, tip=replace(CHIT.tip, diameter_mm=-1.0)))
    assert issues(broken, ("chit.pcb.thickness_mm", "1")) == []
    assert issues(broken, ("chit.tip.diameter_mm", "0")) == ["chit.tip.diameter_mm"]
    assert issues(broken, ("chit.tip.diameter_mm", "20")) == []


@pytest.mark.parametrize("kind,path,text,want", [
    ("rig", "chit.mesh.pkg_size_mm", "100.5", "0 ~ 100 mm"), ("rig", "chit.mesh.pkg_max_size_n_mm", "11", "0 ~ 10 mm"),
    ("rig", "chit.tip.offset_a_mm", "-501", "-500 ~ 1,000 mm"), ("rig", "chit.mesh.tip_radial_divisions", "65", "1 ~ 64"),
    ("rig", "chit.pcb.material.rho", "1.95", "0 ~ 1e-07"), ("rig", "chit.contacts.friction", "1.5", "0 ~ 1"),
    ("bend", "jig_overrides.jig_length_mm", "1500", "0 ~ 1,000 mm"), ("bend", "friction_decay", "2000", "0 ~ 1,000 s/mm"),
    ("bend", "conditions.rear.span_offset_mm", "-1001", "-1,000 ~ 1,000 mm"),
    ("bend", "conditions.rear.friction_static", "1.1", "0 ~ 1"), ("tape", "jig.enf.span_mm", "1000.5", "0.1 ~ 1,000 mm"),
    ("tape", "jig.enf.specimen_offset_mm", "-501", "-500 ~ 500 mm"), ("tape", "jig.mesh.arm_elements", "9", "2 ~ 8"),
    ("tape", "jig.crack_friction", "2", "0 ~ 1"), ("tape_impact", "spec.jig_plate.thickness_mm", "600", "0.1 ~ 500 mm"),
    ("tape_impact", "spec.jig_plate.opening.offset_a_mm", "-101", "-100 ~ 100 mm"),
    ("tape_impact", "spec.mesh.plate_layers", "17", "2 ~ 16"), ("tape_impact", "spec.tip.initial_gap_mm", "2", "0 ~ 1 mm")])
def test_values_out_of_range_say_the_range(kind, path, text, want):
    [(where, message)] = _refuse(kind, dict(ALL)[kind], (path, text))
    assert where == "changes[0].value" and f": {want} " in message and "사이의 값을 넣으세요" in message


def test_every_limit_points_at_a_real_value():
    """범위 표의 경로가 모두 실제 칸이고(오타 없음), 처음 값은 모두 범위 안이다."""
    both = replace(BEND, conditions=tuple(replace(c, friction_static=0.1, friction_dynamic=0.1, friction_decay=1.0,
                                                  jig_overrides=(("support_span_mm", 9.0),)) for c in BEND.conditions))
    for kind, method in (("bend", both), ("rig", RIG), ("tape", TAPE), ("tape_impact", FAST)):
        limits, rows = mf.METHOD_RULES[kind].limits, _values(kind, method)
        if kind == "tape_impact":                           # 원형이면 사각의 치수 칸은 보이지 않는다
            limits = {p: v for p, v in limits.items() if p not in (f"{HOLE}.size_a_mm", f"{HOLE}.size_b_mm")}
        used = {p for p in limits for f in rows if mf._match(p, f) is not None}
        assert used == set(limits)
        assert mf.apply_changes(kind, method, [(p, str(v)) for p, v in rows.items() if v is not None
                                               and mf._under(limits, p) is not None]) == method


def test_mesh_checks_can_be_read_but_not_changed():
    rows = {f.path: f for f in mf.method_fields("rig", RIG)}
    for name, value in (("max_aspect_ratio", "100"), ("min_scaled_jacobian", "0"), ("gap_tolerance_mm", "1")):
        assert rows[f"chit.mesh.{name}"].value is not None and rows[f"chit.mesh.{name}"].read_only
        [(where, message)] = _refuse("rig", RIG, (f"chit.mesh.{name}", value))
        assert where == "changes[0].path" and "검사 기준은 사람이 화면이나 파일에서 정합니다" in message
    assert not rows["chit.mesh.pkg_size_mm"].read_only


def test_the_hole_shows_the_sizes_of_its_shape():
    """구멍은 고른 모양의 치수 칸만 보인다. 모양을 바꾸면 그 치수를 함께 주어야 하고 순서는 상관없다."""
    sizes = {f"{HOLE}.{k}" for k in ("diameter_mm", "size_a_mm", "size_b_mm")}
    assert sizes & _values("tape_impact", FAST).keys() == {f"{HOLE}.diameter_mm"}
    square = [(f"{HOLE}.size_a_mm", "24"), (f"{HOLE}.shape", "rect"), (f"{HOLE}.size_b_mm", "22")]
    new = mf.apply_changes("tape_impact", FAST, square)
    assert sizes & _values("tape_impact", new).keys() == {f"{HOLE}.size_a_mm", f"{HOLE}.size_b_mm"}
    assert (new.spec.jig_plate.opening.size_a_mm, new.spec.jig_plate.opening.size_b_mm) == (24.0, 22.0)
    [(where, message)] = _refuse("tape_impact", FAST, square[0])
    assert where == "changes[0].path" and f"{HOLE}.shape" in message
    for path in ("rig.rig_id", "ids.node"):
        assert _refuse("tape_impact", FAST, (path, "1"))[0][0] == "changes[0].path"


def test_note_refuses_a_null_character():
    [(where, message)] = _refuse("bend", BEND, ("note", "a\x00b"))
    assert where == "changes[0].value" and "널 문자" in message
    assert mf.apply_changes("bend", BEND, [("note", "두 줄\n글")]).note == "두 줄\n글"


def test_defaults_only_for_the_default_jig():
    rules = mf.rules_for("bend")
    base = {"support_span_mm": 10.0}
    assert rules.defaults(BEND, lambda _test: base) == {"jig_overrides.support_span_mm": 10.0}
    assert rules.defaults(replace(BEND, jig_profile_id="jig.other@1"), lambda _test: base) == {}
    assert mf.rules_for("rig").defaults(RIG, lambda _test: base) == {}


def test_unused_groups_follow_the_load_and_the_rig_board():
    unused = mf.rules_for("rig").unused
    assert unused(RIG) == ("chit.supports",)
    assert unused(replace(RIG, chit=replace(CHIT, load_type="bending"))) == ("chit.plate",)
    assert unused(replace(RIG, chit=replace(CHIT, rig_board_pid=7))) == ("chit.supports", "chit.plate", "chit.pcb")
    assert mf.rules_for("bend").unused(BEND) == ()


# ---------------------------------------------------------------- 합치기(고친 칸만 저장)

def _bend(method: BendMethod = BEND, note: str | None = None, *, conditions=(), **jig) -> BendMethod:
    """`method`에서 지그 값·조건의 스팬 이동·메모를 바꾼 것."""
    offsets = dict(conditions)
    return replace(method, note=method.note if note is None else note,
                   jig_overrides=tuple({**dict(method.jig_overrides), **jig}.items()),
                   conditions=tuple(replace(c, span_offset_mm=offsets.get(c.key, c.span_offset_mm))
                                    for c in method.conditions))


def test_only_the_edited_values_go_onto_the_file():
    """사람은 지그 값 하나와 front를, 밖에서는 다른 지그 값·rear·메모·마찰을 바꿨다: 둘 다 남는다."""
    mine = _bend(punch_radius_mm=1.5, conditions={"front": 0.1}.items())
    theirs = replace(_bend(note="밖에서", support_span_mm=10.0, conditions={"rear": 0.7}.items()), friction_static=0.3)
    merged, clashes = mf.merge_edits(BEND, mine, theirs)
    assert clashes == ()
    assert dict(merged.jig_overrides) == {"support_span_mm": 10.0, "punch_radius_mm": 1.5}
    assert [c.span_offset_mm for c in merged.conditions] == [0.1, 0.7]
    assert (merged.note, merged.friction_static) == ("밖에서", 0.3)
    assert mf.merge_edits(BEND, BEND, theirs) == (theirs, ()) and mf.merge_edits(BEND, mine, BEND) == (mine, ())


def test_nested_values_and_targets_merge():
    """소형충격: 치수 묶음 안의 칸마다. 대상 목록은 넣고 뺀 이름마다."""
    mine = replace(RIG, chit=replace(CHIT, tip=replace(CHIT.tip, initial_gap_mm=0.05)), applies_to=("pkg_a", "pkg_b"))
    theirs = replace(RIG, chit=replace(CHIT, tip=replace(CHIT.tip, diameter_mm=18.0),
                                       mesh=replace(CHIT.mesh, pcb_min_layers=4)), applies_to=("pkg_a", "pkg_c"))
    merged, clashes = mf.merge_edits(RIG, mine, theirs)
    assert clashes == () and merged.applies_to == ("pkg_a", "pkg_c", "pkg_b")
    assert (merged.chit.tip.initial_gap_mm, merged.chit.tip.diameter_mm, merged.chit.mesh.pcb_min_layers) == (0.05, 18.0, 4)
    assert mf.merge_edits(RIG, replace(RIG, applies_to=()), theirs)[0].applies_to == ("pkg_c",)


def test_both_sides_changed_the_same_value():
    """같은 칸을 양쪽에서 다르게 바꿨으면 사람이 고친 값을 쓰고 경로를 돌려준다. 같은 값으로 바꿨으면 알릴 것이 없다."""
    mine = replace(_bend(support_span_mm=11.0, conditions={"rear": 0.1}.items()), support_material="steel")
    theirs = replace(_bend(support_span_mm=10.0, conditions={"rear": 0.7}.items()), support_material="steel")
    merged, clashes = mf.merge_edits(BEND, mine, theirs)
    assert merged == mine and clashes == ("jig_overrides.support_span_mm", "conditions.rear.span_offset_mm")
    note = mf.clash_note("bend", clashes)
    assert note == "다른 곳에서도 바꾼 값은 화면 값으로 저장했습니다: 지지 스팬, 조건 rear 스팬 이동"
    assert mf.clash_note("bend", ()) == "" and "외 2개" in mf.clash_note("rig", [
        f"chit.{p}" for p in ("tip.diameter_mm", "tip.length_mm", "pcb.thickness_mm", "pcb.size_a_mm", "pcb.size_b_mm")])


def test_removed_and_added_items_merge():
    """지그 값을 비우거나 조건을 빼고 더한 것도 그 항목만: 밖에서 고친 항목을 뺐으면 알린다."""
    third = BendMethodCondition("front_2", "front")
    added = replace(BEND, conditions=(*BEND.conditions, third))
    outside = replace(BEND, conditions=(BEND.conditions[0], replace(BEND.conditions[1], span_offset_mm=0.7)))
    merged, clashes = mf.merge_edits(BEND, added, outside)
    assert [c.key for c in merged.conditions] == ["front", "rear", "front_2"] and clashes == ()
    assert merged.conditions[1].span_offset_mm == 0.7
    dropped = replace(BEND, conditions=BEND.conditions[:1], jig_overrides=())
    merged, clashes = mf.merge_edits(BEND, dropped, added)
    assert [c.key for c in merged.conditions] == ["front", "front_2"] and merged.jig_overrides == () and clashes == ()
    merged, clashes = mf.merge_edits(BEND, dropped, outside)
    assert [c.key for c in merged.conditions] == ["front"] and clashes == ("conditions.rear",)


# ---------------------------------------------------------------- 표에 없는 종류(새 시험)

@dataclass(frozen=True, slots=True)
class _Jig:
    span_mm: float = 100.0
    points_mm: tuple[float, ...] = (1.0, 2.0)
    pair_mm: tuple[float, float] = (0.0, 1.0)
    mode: Literal["block", "hinge"] = "block"


@dataclass(frozen=True, slots=True)
class _Method:
    method_id: str
    jig: _Jig = _Jig()
    applies_to: tuple[str, ...] = ()
    note: str = ""
    library_ref: str = ""


def test_a_kind_without_rules_works_from_the_dataclass_alone():
    m = _Method("new_a", applies_to=("c1",))
    rows = {f.path: f for f in mf.method_fields("new_kind", m)}
    assert list(rows) == ["jig.span_mm", "jig.points_mm", "jig.pair_mm", "jig.mode", "note"]
    assert (rows["jig.span_mm"].unit, rows["jig.span_mm"].label, rows["jig.mode"].choices) == (
        "mm", "span_mm", ("block", "hinge"))
    new = mf.apply_changes("new_kind", m, [("jig.points_mm", "[3, 4.5, 6]"), ("jig.pair_mm", "2, 3"), ("jig.mode", "hinge")])
    assert new.jig == _Jig(100.0, (3.0, 4.5, 6.0), (2.0, 3.0), "hinge")
    assert mf.apply_changes("new_kind", m, [("jig.points_mm", "")]).jig.points_mm == ()
    assert mf.condition_ids(m) == ("new_a",) and mf.new_value_issues("new_kind", m, new) == ()
    assert "2개" in _refuse("new_kind", m, ("jig.pair_mm", "1, 2, 3"))[0][1]
    assert "쉼표" in _refuse("new_kind", m, ("jig.points_mm", "1, 둘"))[0][1]
    assert "combo_confirm" in _refuse("new_kind", m, ("applies_to", "c2"))[0][1]


def test_base_hash_follows_the_content():
    assert mf.method_hash(BEND) == mf.method_hash(replace(BEND)) != mf.method_hash(replace(BEND, note="x"))
