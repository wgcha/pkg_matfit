"""테이프 고속 전단 시험의 조건·조합 검사와 조립 형상(계약 stage30-tape-shear §2·§5). 치수는 일반 예시값이다."""
from __future__ import annotations

from dataclasses import replace

import pytest
from chit_q2_helpers import fixed_parts, rig

from ap_pkg_matfit.domain import dupont_geometry
from ap_pkg_matfit.domain.dupont_shear_geometry import (
    build_assembly, check, fall_room, mount_issues, spec_issues, standout,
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
]


@pytest.mark.parametrize(("text", "path", "good", "bad", "level"), EDGES)
def test_each_check_on_both_sides(text, path, good, bad, level):
    def levels(value):
        frame, spec = (changed(FRAME, path[6:], value), SPEC) if path.startswith("frame.") else (
            FRAME, changed(SPEC, path, value))
        return [i.severity for i in check(frame, spec) if text in i.message]

    assert levels(good) == [] and levels(bad) == [level]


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


@pytest.mark.parametrize("cap", [10.0, 50.0, 200.0])
def test_a_rounded_tip_is_a_normal_input(cap):
    """끝 R은 팁의 다른 치수와 같은 입력값이다: 경고가 없고, 팁의 끝점이 창판 윗변에서 처음 틈만큼 위에 온다."""
    spec = changed(SPEC, "tip.cap_radius_mm", cap)
    assert check(FRAME, spec) == ()
    tip = build_assembly(CONFIG, FIXED, FRAME, spec).tip
    assert (tip.apex_n, tip.center_b, tip.cap_radius) == (pytest.approx(50.01), 0.0, cap)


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
