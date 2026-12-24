"""테이프 고속 시험의 조건·조합 검사와 조립 형상(계약 stage28-tape-impact §2·§5). 치수는 일반 예시값이다."""
from __future__ import annotations

from dataclasses import replace

import pytest
from chit_q2_helpers import fixed_parts, rig

from ap_pkg_matfit.domain.dupont_geometry import build_assembly, check, fall_room, mount_issues, spec_issues
from ap_pkg_matfit.domain.dupont_spec import default_spec
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.opening import Opening
from ap_pkg_matfit.domain.specimens import ImpactorSpec
from ap_pkg_matfit.domain.tape_frame import new_frame

PARTS, CONFIG = rig()
FRAME, SPEC = new_frame(), default_spec()


def changed(obj, path, value):
    """`a.b.c` 자리의 값을 바꾼 사본."""
    head, _, rest = path.partition(".")
    return replace(obj, **{head: changed(getattr(obj, head), rest, value) if rest else value})


def assemble(frame=FRAME, spec=SPEC):
    return build_assembly(CONFIG, fixed_parts(PARTS, CONFIG), frame, spec)


def test_default_layout():
    """§2 표의 n·a 범위와 §5 표의 기본값."""
    asm = assemble()
    boxes = {"left": asm.supports[0], "right": asm.supports[1], "plate": asm.plate, "outer": asm.tape_outer,
             "inner": asm.tape_inner, "panel": asm.panel}
    n_a = {k: pytest.approx((lo[0], hi[0], lo[1], hi[1])) for k, (lo, hi) in boxes.items()}
    assert n_a == {"left": (0, 15, -30, -20), "right": (0, 15, 20, 30), "plate": (15, 20, -30, 30),
                   "outer": (14.9, 15, -16.5, 16.5), "inner": (14.9, 15, -14.5, 14.5),
                   "panel": (11.9, 14.9, -17.5, 17.5)}
    assert asm.hole_center == (0.0, 0.0)
    assert (asm.tip.apex_n, asm.tip.center_a, asm.tip.diameter) == (pytest.approx(14.91), 0.0, 20.0)
    assert asm.axis == "-x" and asm.origin == (-10.01, 40.0, 33.39)          # 원점은 스테이지 윗면
    assert fall_room(FRAME, SPEC) == pytest.approx(11.9)
    assert check(FRAME, SPEC) == ()


RECT = Opening("rect", size_a_mm=25.0, size_b_mm=25.0)
# (문구, 고칠 칸, 통과하는 값, 걸리는 값, 수준). `frame.`으로 시작하면 시편의 칸
EDGES = [
    ("둘레가", "jig_plate.size_a_mm", 33.0, 32.9, "error"),
    ("폭 10 mm)에 1 mm 이상 걸치지", "jig_plate.size_a_mm", 42.0, 41.9, "error"),
    ("폭 10 mm)에 1 mm 이상 걸치지", "jig_plate.offset_a_mm", -9.0, -9.1, "error"),
    ("b 방향으로 1 mm 이상 걸치지", "jig_plate.offset_b_mm", 59.0, 59.1, "error"),
    ("받침 바깥으로", "jig_plate.size_b_mm", 60.0, 60.2, "warning"),
    ("겹칩니다", "supports.span_mm", 10.1, 10.0, "error"),
    ("걸립니다", "tip.diameter_mm", 24.9, 25.0, "error"),
    ("걸립니다", "tip.offset_b_mm", 2.4, 2.6, "error"),
    ("닿을 수 있습니다", "tip.diameter_mm", 24.0, 24.2, "warning"),
    ("다가갑니다", "jig_plate.opening.diameter_mm", 28.0, 28.6, "error"),
    ("다가갑니다", "jig_plate.opening", replace(RECT, size_a_mm=29.0), replace(RECT, size_a_mm=28.5), "error"),
    ("다가갑니다", "jig_plate.opening", replace(RECT, size_a_mm=28.0),       # 한 변은 같은 선, 맞은편 변은 0.2 mm
     replace(RECT, size_a_mm=28.8, offset_a_mm=0.1), "error"),
    ("다 붙지 않습니다", "jig_plate.opening.diameter_mm", 29.0, 29.1, "error"),
    ("다 붙지 않습니다", "jig_plate.opening", replace(RECT, size_b_mm=29.0), replace(RECT, size_b_mm=29.1), "error"),
    ("길어집니다", "jig_plate.opening.diameter_mm", 27.0, 27.2, "warning"),
    ("지그 판 밖으로", "specimen_offset_b_mm", 13.5, 13.6, "error"),
    ("들어가지 않습니다", "frame.panel_a_mm", 39.9, 40.0, "error"),
    ("들어가지 않습니다", "specimen_offset_a_mm", 2.4, -2.5, "error"),
    ("닿은 채", "supports.thickness_mm", 3.2, 3.1, "error"),
    ("팁의 뒤쪽", "tip.length_mm", 8.1, 8.0, "warning"),                     # 판 5 + 테이프 0.1 + 미는 길이 3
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


def test_messages_name_the_numbers_and_the_field_to_change():
    def only(spec, frame=FRAME):
        found = check(frame, spec)
        assert len(found) == 1, found
        return found[0].path, found[0].message

    assert only(changed(SPEC, "jig_plate.opening.diameter_mm", 28.6)) == (
        "spec.jig_plate.opening.diameter_mm", "구멍(지름 28.6 mm)이 테이프 안쪽 변에 0.2 mm까지 다가갑니다 — 0.5 mm 이상 떨어지게 "
                                              "지름이나 위치를 고치세요")
    path, msg = only(SPEC, replace(FRAME, panel_a_mm=41.0))
    assert path == "spec.supports.span_mm" and "창판(41 mm)이 받침 사이(40 mm)에" in msg
    path, msg = only(changed(SPEC, "mesh.metal_size_mm", 0.1))
    assert path == "spec.mesh.metal_size_mm" and "지그 판·창판(0.1 mm)를 키우거나" in msg


@pytest.mark.parametrize(("path", "value", "at"), [
    ("supports.width_mm", 0.05, None), ("supports.material.nu", 0.5, None), ("jig_plate.thickness_mm", 501.0, None),
    ("jig_plate.material.rho", 0.0, None), ("jig_plate.offset_a_mm", float("nan"), None),
    ("jig_plate.opening", Opening("circle", None, 25.0, 25.0), "jig_plate.opening.diameter_mm"),
    ("specimen_offset_a_mm", 101.0, None), ("tip.length_mm", None, None), ("tip.initial_gap_mm", -0.01, None),
    ("tip.initial_gap_mm", 1.1, None), ("mesh.tip_cap_size_mm", 0.01, None), ("mesh.tip_cap_angle_deg", 0.1, None),
    ("mesh.tip_cap_angle_deg", 46.0, None), ("mesh.tip_front_size_mm", 1e-6, None),
    ("tip.cap_radius_mm", 9.0, None), ("tip.material", ImpactorSpec("custom", None, 0.3), "tip.material.e_mpa"),
    ("contacts.friction", 1.5, None), ("contacts.board", "glued", None), ("mesh.metal_size_mm", 0.01, None),
    ("mesh.tape_width_elements", 1, None), ("mesh.plate_layers", 2.5, None), ("mesh.tip_quadrant_divisions", 3, None)])
def test_values_out_of_range(path, value, at):
    """칸 하나가 틀리면 그 칸만 알리고, 치수 사이의 관계는 보지 않는다."""
    spec = changed(SPEC, path, value)
    assert [(i.path, i.severity) for i in spec_issues(spec)] == [(f"spec.{at or path}", "error")]
    assert check(FRAME, spec) == spec_issues(spec)


def test_tip_mesh_values_can_be_left_out():
    mesh = replace(SPEC.mesh, tip_cap_size_mm=0.0, tip_cap_angle_deg=0.0, tip_front_size_mm=0.0)
    assert spec_issues(replace(SPEC, mesh=mesh)) == ()
    (issue,) = spec_issues(changed(SPEC, "mesh.tip_cap_angle_deg", 60.0))
    assert "0.5 ~ 45° 사이로 넣으세요. 쓰지 않으려면 0을 넣으세요" in issue.message


# 스테이지(메쉬가 있는 시험기로 본다): 중심에서 a -39.77 ~ 39.78, b -34.77 ~ 44.78 mm. 받침 바깥 변 = 중심 간격/2 + 5, 앞뒤 ±30
@pytest.mark.parametrize(("path", "fine", "partly", "off"), [
    ("offset_a_mm", 9.7, 9.9, 19.9), ("span_mm", 69.4, 69.7, 89.7), ("offset_b_mm", -4.7, -4.9, -64.9)])
def test_supports_stand_on_the_stage(path, fine, partly, off):
    stage = [replace(p, bbox_source="mesh") for p in fixed_parts(PARTS, CONFIG)]

    def found(value, parts=stage):
        return [(i.path, i.severity) for i in mount_issues(CONFIG, parts, changed(SPEC, f"supports.{path}", value))]

    assert found(fine) == []
    assert found(partly) == [(f"spec.supports.{path}", "warning")]
    assert found(off) == [(f"spec.supports.{path}", "error")]
    assert found(off, fixed_parts(PARTS, CONFIG)) == []                       # 요약본 시험기는 메쉬가 없어 보지 않는다


def test_a_support_off_the_stage_is_not_assembled():
    stage = [replace(p, bbox_source="mesh") for p in fixed_parts(PARTS, CONFIG)]
    with pytest.raises(MatfitError, match="왼쪽·오른쪽 받침이 스테이지 윗면.* 밖에 있습니다"):
        build_assembly(CONFIG, stage, FRAME, changed(SPEC, "supports.offset_a_mm", 99.0))


def test_frame_errors_and_assembly_errors():
    frame, spec = replace(FRAME, tape_width_mm=17.0), changed(SPEC, "tip.diameter_mm", 30.0)
    assert [i.path for i in check(frame, spec)] == ["frame.tape_width_mm"]
    with pytest.raises(MatfitError) as e:
        assemble(spec=spec)
    assert e.value.code is ErrorCode.INVALID_INPUT and [i.path for i in e.value.issues] == ["spec.tip.diameter_mm"]
    assemble(spec=changed(SPEC, "jig_plate.size_b_mm", 62.0))                # 경고는 막지 않는다


def gaps(asm):
    """구멍 중심에서 테이프 안쪽 변, 팁 중심까지."""
    (ca, cb), (lo, hi), tip = asm.hole_center, asm.tape_inner, asm.tip
    return pytest.approx((lo[1] - ca, hi[1] - ca, lo[2] - cb, hi[2] - cb, tip.center_a - ca, tip.center_b - cb))


def test_positions_follow_the_assembly_order():
    """지그 판을 옮기면 구멍·시편·팁이 따라가고, 받침을 옮기면 전부, 구멍과 시편을 함께 옮기면 간격이 그대로다."""
    base = assemble()

    def shift(a, b):
        da, db = a.hole_center[0] - base.hole_center[0], a.hole_center[1] - base.hole_center[1]
        for box in ("plate", "tape_outer", "tape_inner", "panel"):
            for p, q in zip(getattr(a, box), getattr(base, box)):
                assert p == pytest.approx((q[0], q[1] + da, q[2] + db))
        assert (a.tip.center_a, a.tip.center_b) == pytest.approx((da, db)) and gaps(a) == gaps(base).expected
        assert (da, db) == pytest.approx(b)

    plate = assemble(spec=replace(SPEC, jig_plate=replace(SPEC.jig_plate, offset_a_mm=1.0, offset_b_mm=-2.0)))
    shift(plate, (1.0, -2.0))
    assert plate.supports == base.supports
    moved = assemble(spec=replace(SPEC, supports=replace(SPEC.supports, offset_a_mm=3.0, offset_b_mm=4.0)))
    shift(moved, (3.0, 4.0))
    assert moved.supports[0][0] == pytest.approx((0.0, -27.0, -26.0))

    o = replace(SPEC.jig_plate.opening, offset_a_mm=2.0, offset_b_mm=-3.0)
    both = replace(SPEC, jig_plate=replace(SPEC.jig_plate, opening=o), specimen_offset_a_mm=2.0,
                   specimen_offset_b_mm=-3.0)
    together = assemble(spec=both)
    assert gaps(together) == gaps(base).expected and together.plate == base.plate and check(FRAME, both) == ()
    tip = assemble(spec=changed(both, "tip.offset_a_mm", 1.5))
    assert (tip.tip.center_a, tip.tip.center_b) == pytest.approx((3.5, -3.0)) and tip.panel == together.panel
