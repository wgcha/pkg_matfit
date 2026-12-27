"""테이프 고속 전단 시험의 조건·조합 검사와 조립 형상(계약 stage30-tape-shear §2·§5). 치수는 일반 예시값이다."""
from __future__ import annotations

import re
from dataclasses import replace

import pytest
from chit_q2_helpers import fixed_parts, rig

from ap_pkg_matfit.domain import dupont_geometry
from ap_pkg_matfit.domain.dupont_shear_geometry import (
    MAKE_FRAME, build_assembly, check, fall_room, mount_issues, rise_limit, spec_issues, standout, suits, travel_room,
)
from ap_pkg_matfit.domain.dupont_shear_spec import ShearAssembly, default_shear_spec
from ap_pkg_matfit.domain.dupont_spec import default_spec
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.opening import Opening
from ap_pkg_matfit.domain.specimens import ImpactorSpec
from ap_pkg_matfit.domain.tape_frame import new_frame

PARTS, CONFIG = rig()
FIXED = fixed_parts(PARTS, CONFIG)
STAGE = [replace(p, bbox_source="mesh") for p in FIXED]         # 스테이지의 범위를 아는 시험기
FRAME = replace(new_frame(), tape_a_mm=23.0, tape_b_mm=23.0, panel_shift_b_mm=5.0)
SPEC = default_shear_spec()


def changed(obj, path, value):
    """`a.b.c` 자리의 값을 바꾼 사본."""
    head, _, rest = path.partition(".")
    return replace(obj, **{head: changed(getattr(obj, head), rest, value) if rest else value})


def test_default_layout():
    """§2 표의 범위: (n, a, b) 낮은 쪽과 높은 쪽."""
    asm = build_assembly(CONFIG, FIXED, FRAME, SPEC)
    boxes = {"left": asm.supports[0], "right": asm.supports[1], "plate": asm.plate, "outer": asm.tape_outer,
             "inner": asm.tape_inner, "panel": asm.panel}
    assert {k: tuple(zip(*box)) for k, box in boxes.items()} == {
        "left": ((0, 37), (-32.5, -17.5), (-36.6, -6.6)), "right": ((0, 37), (17.5, 32.5), (-36.6, -6.6)),
        "plate": ((2.5, 39.5), (-30, 30), (-6.6, -1.6)), "outer": ((16, 39), (-11.5, 11.5), (-1.6, -1.5)),
        "inner": ((18, 37), (-9.5, 9.5), (-1.6, -1.5)), "panel": ((15, 50), (-17.5, 17.5), (-1.5, 1.5))}
    assert asm.hole_center == (0.0, 27.5)
    assert (asm.tip.apex_n, asm.tip.center_a, asm.tip.center_b, asm.tip.cap_radius) == (pytest.approx(50.01), 0.0, 0.0, None)
    assert isinstance(asm, ShearAssembly) and FRAME.area_mm2 == 168.0
    assert (standout(FRAME, SPEC), fall_room(FRAME, SPEC)) == (10.5, 15.0)
    assert check(FRAME, SPEC) == ()


def test_positions_follow_the_order_of_assembly():
    """a: 받침 → 지그 판 → 구멍·시편 → 팁. b: 창판 두께의 가운데가 0이고 테이프 → 판 → 받침 앞면이 뒤로 이어진다."""
    spec = replace(changed(changed(changed(SPEC, "supports.offset_a_mm", 1.0), "jig_plate.offset_a_mm", 0.5),
                           "tip.offset_a_mm", 2.0), specimen_offset_a_mm=0.25)
    frame = replace(FRAME, panel_thickness_mm=2.0, tape_thickness_mm=0.2)
    asm = build_assembly(CONFIG, FIXED, frame, spec)
    boxes = {"plate": asm.plate, "tape": asm.tape_outer, "panel": asm.panel}
    middle = {k: (lo[1] + hi[1]) / 2.0 for k, (lo, hi) in boxes.items()}
    assert middle == {"plate": 1.5, "tape": 1.75, "panel": 1.75} and asm.hole_center[0] == 1.5
    assert (asm.tip.center_a, asm.tip.center_b) == (3.75, 0.0)
    assert [asm.panel[1][2], asm.panel[0][2], asm.tape_outer[0][2], asm.plate[0][2], asm.supports[0][1][2]] == pytest.approx(
        [1.0, -1.0, -1.2, -6.2, -6.2])


# (문구, 고칠 칸, 통과하는 값, 걸리는 값, 수준). `frame.`으로 시작하면 시편의 칸
EDGES = [
    ("mm 낮아 팁이 지그를", "specimen_offset_b_mm", 6.5, -4.1, "error"),
    ("높이가 같아 팁이 지그를", "frame.panel_shift_b_mm", -5.4, -5.5, "error"),
    ("보다 작아 윗변을", "tip.diameter_mm", 3.0, 2.9, "error"),
    ("밖에 있습니다", "tip.offset_a_mm", 17.4, -17.5, "error"),
    ("옆으로", "tip.offset_a_mm", 7.5, -7.6, "warning"),
    ("닿은 채", "supports.thickness_mm", 8.0, 7.0, "error"),
    ("아랫변이 스테이지보다", "jig_plate.offset_b_mm", 0.0, -0.1, "error"),
    ("이상 걸치지", "jig_plate.size_a_mm", 37.0, 36.9, "error"),
    ("이상 닿지 않습니다", "jig_plate.offset_b_mm", 36.0, 36.1, "error"),
    ("받침 바깥으로", "jig_plate.size_a_mm", 65.0, 65.2, "warning"),
    ("둘레가", "jig_plate.opening.offset_b_mm", 7.0, 7.1, "error"),
    ("다가갑니다", "jig_plate.opening.diameter_mm", 18.0, 18.1, "error"),
    ("길어집니다", "jig_plate.opening.diameter_mm", 17.0, 17.1, "warning"),
    ("지그 판 밖으로", "specimen_offset_b_mm", 7.0, 7.1, "error"),
    ("겹칩니다", "supports.span_mm", 15.1, 15.0, "error"),
    ("폭 방향 요소", "mesh.tape_width_elements", 4, 3, "warning"),
    ("만 개를 넘습니다", "mesh.metal_size_mm", 0.2, 0.1, "error"),
    ("너무 가파릅니다", "tip.cap_radius_mm", 10.2, 10.0, "error"),
    ("mm만 붙습니다", "mesh.support_size_mm", 7.0, 9.3, "warning"),
]


@pytest.mark.parametrize(("text", "path", "good", "bad", "level"), EDGES)
def test_each_check_on_both_sides(text, path, good, bad, level):
    def levels(value):
        frame, spec = (changed(FRAME, path[6:], value), SPEC) if path.startswith("frame.") else (
            FRAME, changed(SPEC, path, value))
        return [i.severity for i in check(frame, spec) if text in i.message]

    assert levels(good) == [] and levels(bad) == [level]


def test_advice_does_not_send_back_and_forth():
    """팁이 높은 받침을 때리는 배치: 벌리면 좁은 지그 판이 받침에 걸치지 않게 되면 벌리라고 하지 않는다."""
    def told(width):
        spec = SPEC
        for path, value in (("supports.thickness_mm", 70.0), ("supports.span_mm", 30.0), ("tip.diameter_mm", 30.0),
                            ("jig_plate.size_a_mm", width)):
            spec = changed(spec, path, value)
        return next(i for i in check(FRAME, spec) if "팁이 받침을 때립니다" in i.message), spec
    wide, spec = told(33.0)
    assert wide.path == "spec.supports.span_mm" and wide.message.endswith("간격을 45 mm 이상으로 벌리거나 받침을 낮추세요")
    assert [i.message for i in check(FRAME, changed(spec, "supports.span_mm", 45.1)) if "간격을 줄이" in i.message] == []
    narrow, spec = told(25.0)
    assert narrow.path == "spec.supports.thickness_mm" and narrow.message.endswith("때립니다. 받침 높이를 57 mm 이하로 낮추세요")
    assert any("간격을 줄이" in i.message for i in check(FRAME, changed(spec, "supports.span_mm", 45.0)))


def _told_to_lower(issues):
    return [i for i in issues if i.path.startswith("spec.supports.") and i.message.endswith("낮추세요")]


@pytest.mark.parametrize(("height", "level"), [(70.0, "error"), (60.0, "warning")])
def test_the_told_support_height_is_enough_at_once(height, level):
    """받침을 낮추면 판과 창판도 절반만큼 내려간다: 적은 높이로 한 번에 풀리고, 그보다 조금 높으면 아직 남는다."""
    spec = SPEC
    for path, value in (("supports.span_mm", 30.0), ("tip.diameter_mm", 30.0), ("jig_plate.size_a_mm", 25.0),
                        ("jig_plate.opening.diameter_mm", 11.0), ("supports.thickness_mm", height)):
        spec = changed(spec, path, value)
    (issue,) = _told_to_lower(check(FRAME, spec))
    assert (issue.path, issue.severity) == ("spec.supports.thickness_mm", level)
    assert issue.message.endswith("받침 높이를 57 mm 이하로 낮추세요")
    assert _told_to_lower(check(FRAME, changed(spec, "supports.thickness_mm", 57.0))) == []
    assert _told_to_lower(check(FRAME, changed(spec, "supports.thickness_mm", 57.1)))


@pytest.mark.parametrize(("height", "plate", "panel"), [
    (-8.0, 2.5, 35.0),                                       # 받침을 낮춰도 창판이 지그 위로 2.5 mm만 나온다
    (4.0, -10.0, 35.0),                                      # 지그 판의 아랫변이 스테이지보다 내려간다
    (-7.0, 2.5, 60.0)])                                      # 창판의 아랫변이 스테이지보다 내려간다
def test_no_height_is_told_when_lowering_is_not_enough(height, plate, panel):
    frame, spec = replace(FRAME, panel_b_mm=panel), replace(SPEC, specimen_offset_b_mm=height)
    for path, value in (("supports.span_mm", 30.0), ("tip.diameter_mm", 30.0), ("jig_plate.size_a_mm", 25.0),
                        ("supports.thickness_mm", 90.0), ("jig_plate.offset_b_mm", plate)):
        spec = changed(spec, path, value)
    (issue,) = _told_to_lower(check(frame, spec))
    assert issue.path == "spec.supports.thickness_mm" and issue.message.endswith("때립니다. 받침을 낮추세요")


def test_messages_do_not_show_negative_lengths():
    """판이나 구멍, 창판이 밖으로 나간 배치는 나간 길이로 말한다."""
    def texts(**values):
        spec = SPEC
        for path, value in values.items():
            spec = changed(spec, path.replace("__", "."), value)
        return [i.message for i in check(FRAME, spec)]
    hole = texts(jig_plate__opening__diameter_mm=30.0)
    assert any(m.startswith("구멍이 지그 판 밖으로 3 mm 나갑니다") for m in hole)
    for found in (hole, texts(jig_plate__offset_b_mm=-60.0), texts(supports__span_mm=5.0),
                  texts(supports__thickness_mm=80.0, specimen_offset_b_mm=-90.0)):
        assert found and not any(re.search(r"(?<![\w.)])-\d", m) for m in found), found


@pytest.mark.parametrize(("path", "value"), [
    ("supports.offset_b_mm", 1.0), ("tip.offset_b_mm", -0.5), ("contacts.board", "automatic"),
    ("tip.material", ImpactorSpec("steel")), ("supports.length_mm", 0.0), ("tip.cap_radius_mm", 9.0),
    ("tip.initial_gap_mm", 1.1)])
def test_values_this_test_does_not_take(path, value):
    """칸 하나가 틀리면 그 칸만 알린다."""
    (issue,) = spec_issues(changed(SPEC, path, value))
    assert issue.severity == "error" and issue.path in (f"spec.{path}", f"spec.{path}.material")
    assert path != "supports.length_mm" or issue.message.startswith("받침 깊이")
    assert check(FRAME, changed(SPEC, path, value)) == (issue,)


@pytest.mark.parametrize("cap", [10.5, 50.0, 200.0])
def test_a_rounded_tip_is_a_normal_input(cap):
    """끝 R은 팁의 다른 치수와 같은 입력값이다: 경고가 없고, 팁의 끝점이 창판 윗변에서 처음 틈만큼 위에 온다."""
    spec = changed(SPEC, "tip.cap_radius_mm", cap)
    assert check(FRAME, spec) == ()
    tip = build_assembly(CONFIG, FIXED, FRAME, spec).tip
    assert (tip.apex_n, tip.center_b, tip.cap_radius) == (pytest.approx(50.01), 0.0, cap)


def test_too_little_of_the_plate_is_tied():
    """받침이 높이 방향으로 요소 하나면 스테이지에 묶인 줄뿐이라 지그 판을 붙일 곳이 없다."""
    found = {size: [i for i in check(FRAME, changed(SPEC, "mesh.support_size_mm", size)) if "mm만 붙습니다" in i.message]
             for size in (18.0, 37.0)}
    assert [i.severity for i in (*found[18.0], *found[37.0])] == ["warning", "error"]
    assert found[37.0][0].message == ("지그 판과 받침이 맞닿는 높이 34.5 mm 가운데 약 0 mm만 붙습니다. 받침의 첫 요소 줄(37 mm)에 걸친 곳은 붙이지 "
                                      "않으니 받침 요소 크기를 줄이거나 판을 올리세요")


def test_a_support_in_the_way_of_the_tip():
    """창판 윗변까지 올라온 받침이 위에서 볼 때 팁과 겹치면 막는다. 말한 간격으로 벌리면 풀린다."""
    tall = changed(changed(SPEC, "supports.thickness_mm", 60.0), "jig_plate.offset_b_mm", -5.0)
    (issue,) = [i for i in check(FRAME, changed(tall, "supports.span_mm", 30.0)) if i.severity == "error"]
    assert issue.path == "spec.supports.span_mm"
    assert issue.message == ("받침 윗변(높이 60 mm)이 창판 윗변(높이 54 mm)보다 낮지 않아 팁이 받침을 때립니다. 받침 중심 간격을 35 mm 이상으로 "
                             "벌리거나 받침을 낮추세요")
    assert not [i for i in check(FRAME, changed(tall, "supports.span_mm", 35.0)) if i.severity == "error"]
    aside = changed(tall, "tip.offset_a_mm", -2.0)
    assert [any("받침을 때립니다" in i.message for i in check(FRAME, changed(aside, "supports.span_mm", span)))
            for span in (38.9, 39.0)] == [True, False]
    thin = changed(changed(tall, "supports.span_mm", 30.0), "tip.diameter_mm", 13.0)        # 받침 앞면 b = −6.6보다 앞에 있다
    assert not [i for i in check(FRAME, thin) if i.severity == "error"]


def test_the_room_below_the_tip_ends_at_the_first_part_in_its_way():
    assert travel_room(FRAME, SPEC) == (10.5, "지그")
    tall = changed(SPEC, "supports.thickness_mm", 52.0)
    assert travel_room(FRAME, tall) == (10.5, "지그") and travel_room(FRAME, changed(tall, "supports.span_mm", 30.0)) == (5.5, "받침")


@pytest.mark.parametrize(("path", "value", "name"), [
    ("jig_plate.offset_b_mm", 101.0, "지그 판 높이 위치"), ("jig_plate.opening.offset_b_mm", 101.0, "구멍 높이 위치"),
    ("specimen_offset_b_mm", 101.0, "시편을 붙이는 높이 위치"), ("specimen_offset_b_mm", 7.1, "시편을 붙이는 높이 위치"),
    ("supports.offset_b_mm", 101.0, "받침 앞뒤 위치"), ("supports.offset_b_mm", 1.0, "받침 앞뒤 위치"),
    ("tip.offset_b_mm", 1.0, "팁 앞뒤 위치")])
def test_upright_directions_have_one_name(path, value, name):
    """세운 판에서는 자료형의 b를 화면의 방향으로 부른다."""
    texts = [i.message for i in check(FRAME, changed(SPEC, path, value))]
    assert any(name in t for t in texts) and not any("위치 b" in t for t in texts)


def test_the_support_stays_on_the_stage():
    """이 시험기의 스테이지 뒤쪽 끝은 b = −34.77이다. 앞뒤 자리는 시편 두께를 알아야 볼 수 있다."""
    good, deep = changed(SPEC, "supports.length_mm", 28.0), SPEC
    (issue,) = mount_issues(CONFIG, STAGE, deep, FRAME)
    assert (issue.path, issue.severity) == ("spec.supports.length_mm", "warning")
    assert issue.message == "받침 뒤쪽이 스테이지 밖으로 1.83 mm 나갑니다. 깊이를 줄이세요"
    assert mount_issues(CONFIG, STAGE, deep) == () == mount_issues(CONFIG, STAGE, good, FRAME)
    assert mount_issues(CONFIG, FIXED, deep, FRAME) == ()                     # 요약본 시험기는 메쉬가 없어 보지 않는다
    build_assembly(CONFIG, STAGE, FRAME, deep)                                # 경고는 막지 않는다
    (side,) = mount_issues(CONFIG, STAGE, changed(good, "supports.span_mm", 70.0), FRAME)
    assert side.path == "spec.supports.span_mm" and "%만 걸칩니다" in side.message
    thick = changed(changed(SPEC, "jig_plate.thickness_mm", 33.5), "supports.length_mm", 1.0)       # 받침 앞면 b = −35.1
    with pytest.raises(MatfitError) as e:
        build_assembly(CONFIG, STAGE, FRAME, thick)
    assert e.value.code is ErrorCode.INVALID_INPUT and "0.33 mm 뒤에 있어" in e.value.message


def test_the_normal_test_takes_only_a_centred_panel():
    normal = default_spec()
    (issue,) = dupont_geometry.check(FRAME, normal)
    assert (issue.path, issue.severity) == ("frame.panel_shift_b_mm", "error")
    assert issue.message == ("창판이 테이프 가운데에서 5 mm 벗어나 있어 이 시험에 쓸 수 없습니다. "
                             "벗어난 거리가 0인 시편을 고르세요")
    small = changed(changed(normal, "jig_plate.opening", Opening("circle", 15.0)), "tip.diameter_mm", 10.0)
    assert dupont_geometry.check(replace(FRAME, panel_shift_b_mm=0.0), small) == ()


# ---------------------------------------------------------------- 전단용이 아닌 시편, 거의 나오지 않은 창판

@pytest.mark.parametrize(("height", "level", "text"), [
    (6.5, "error", "이 시편은 테이프를 지그 판 안에 붙이면 창판이 지그 위로 최대 1 mm만 나옵니다. "),
    (1.0, "error", "이 시편은 테이프를 지그 판 안에 붙이면 창판이 지그 위로 최대 1 mm만 나옵니다. "),
    (1.5, "warning", "창판이 지그 위로 0.5 mm만 나와 팁이 지그 판을 먼저 때릴 수 있습니다. 이 시편으로는 최대 1 mm만 나옵니다. ")])
def test_a_normal_specimen_is_sent_to_the_specimen_design(height, level, text):
    """노멀 시편(벗어남 0): 옮기라는 글을 따라가면 0.5 mm만 나오므로, 옮기라고 하지 않고 시편을 만들라고 한다."""
    normal = new_frame()
    first, *rest = check(normal, changed(SPEC, "specimen_offset_b_mm", height))
    assert not suits(normal) and rise_limit(normal) == 1.0
    assert (first.path, first.severity) == ("frame.panel_shift_b_mm", level) and first.message.startswith(text)
    assert first.message.endswith(MAKE_FRAME) and [i for i in rest if "위치" in i.message] == []


@pytest.mark.parametrize(("shift", "wanted"), [(5.0, True), (0.0, True), (-3.1, False), (-5.0, False)])
def test_which_specimens_suit_the_shear_test(shift, wanted):
    """벗어남이 0이어도 테이프가 창판보다 많이 작으면 쓸 수 있다: 창판이 지그 위로 3 mm 이상 나온다."""
    assert suits(replace(FRAME, panel_shift_b_mm=shift)) is wanted


@pytest.mark.parametrize(("path", "good", "bad", "text"), [
    ("specimen_offset_b_mm", -1.0, -1.1, "창판이 지그 위로 2.9 mm만 나와 팁이 지그 판을 먼저 때릴 수 있습니다. 3 mm 이상 나오게 시편을 올리세요"),
    ("supports.thickness_mm", 57.0, 58.0, "창판 윗변이 받침 윗변보다 2.5 mm만 높아 팁이 받침을 먼저 때릴 수 있습니다. ")])
def test_a_panel_that_hardly_stands_out_is_told_before_confirming(path, good, bad, text):
    spec = SPEC if path.startswith("specimen") else changed(SPEC, "supports.span_mm", 30.0)        # 받침이 팁의 길에 있다
    seen = [[i for i in check(FRAME, changed(spec, path, v)) if "먼저 때릴" in i.message] for v in (good, bad)]
    assert seen[0] == [] and [i.severity for i in seen[1]] == ["warning"] and seen[1][0].message.startswith(text)


# ---------------------------------------------------------------- 고치는 방향: 칸의 값이 음수면 0 쪽으로 옮기라고 한다

@pytest.mark.parametrize(("path", "value", "fix"), [
    ("specimen_offset_b_mm", 10.0, "높이 위치를 줄이세요"), ("specimen_offset_b_mm", -10.0, "높이 위치를 0 쪽으로 올리세요"),
    ("specimen_offset_a_mm", 20.0, "위치 a를 줄이세요"), ("specimen_offset_a_mm", -20.0, "위치 a를 0 쪽으로 키우세요"),
    ("tip.offset_a_mm", 18.0, "팁 위치 a를 줄이세요"), ("tip.offset_a_mm", -18.0, "팁 위치 a를 0 쪽으로 키우세요"),
    ("tip.offset_a_mm", 9.0, "팁 위치 a를 줄이거나"), ("tip.offset_a_mm", -9.0, "팁 위치 a를 0 쪽으로 키우거나"),
    ("jig_plate.offset_b_mm", 45.0, "판을 내리거나"), ("jig_plate.offset_b_mm", -70.0, "판을 올리세요")])
def test_the_fix_points_the_right_way(path, value, fix):
    assert any(fix in i.message for i in check(FRAME, changed(SPEC, path, value)))


@pytest.mark.parametrize(("path", "value", "fix"), [
    ("specimen_offset_b_mm", 20.0, "위치 b를 줄이"), ("specimen_offset_b_mm", -20.0, "위치 b를 0 쪽으로 키우")])
def test_the_normal_tab_points_the_right_way_too(path, value, fix):
    assert any(fix in i.message for i in dupont_geometry.check(new_frame(), changed(default_spec(), path, value)))
