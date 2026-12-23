"""테이프 정적 시험(DCB·ENF)의 시편·지그 정의와 검사(계약 stage27-tape-static §2). 치수는 모두 일반 예시값이다."""
from __future__ import annotations

import dataclasses
import math

import pytest

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.tape_mesh import MAX_BLOCK_SIZE_Z_MM, mesh_assembly
from ap_pkg_matfit.domain.tape_static import (
    _BLOCK_SIZE_Z_MM,
    MAX_ELEMENTS,
    DcbJig,
    EnfJig,
    TapeCoupon,
    TapeMeshSpec,
    TapeStaticJig,
    _element_estimate,
    build_assembly,
    default_coupon,
    validate_assembly,
)

DCB, ENF, JIG = default_coupon("dcb"), default_coupon("enf"), TapeStaticJig()


def coupon(kind, **kw):
    return dataclasses.replace(DCB if kind == "dcb" else ENF, **kw)


def dcb(**kw):
    return TapeStaticJig(dcb=DcbJig(**kw))


def enf(**kw):
    return TapeStaticJig(enf=EnfJig(**kw))


def mesh(**kw):
    return TapeStaticJig(mesh=TapeMeshSpec(**kw))


# ---------------------------------------------------------------- 기본값과 배치

def test_default_coupons_and_jig():
    assert DCB == TapeCoupon("dcb", 150.0, 25.0, 3.0, 0.2, 60.0, "arm", "tape")
    assert ENF == TapeCoupon("enf", 120.0, 25.0, 3.0, 0.2, 45.0, "arm", "tape")
    assert validate_assembly(DCB, JIG) == () and validate_assembly(ENF, JIG) == ()       # 기본값은 경고도 없다
    with pytest.raises(MatfitError) as e:
        default_coupon("frame")
    assert e.value.code is ErrorCode.INVALID_INPUT and "'frame'" in e.value.message


def test_dcb_block_and_hinge_pin():
    a = build_assembly(DCB, JIG)
    assert (a.crack_tip_x, a.free_arm_mm, a.pin_x, a.rollers) == (60.0, 50.0, 10.0, ())
    assert a.pin_z == pytest.approx(6.2 + 6.0)
    h = build_assembly(DCB, dcb(load_mode="hinge", block_height_mm=3.0, pin_height_mm=3.0))
    assert (h.free_arm_mm, h.pin_x) == (60.0, 0.0) and h.pin_z == pytest.approx(9.2)


@pytest.mark.parametrize(("offset", "left", "a"), [(0.0, 10.0, 35.0), (4.0, 6.0, 39.0), (-3.0, 13.0, 32.0)])
def test_enf_rollers_and_offset_sign(offset, left, a):
    """+ = 시편을 붙은 쪽(+x)으로 민 거리: 시편 기준으로 받침은 −x로 가고 a가 길어진다."""
    asm = build_assembly(ENF, enf(specimen_offset_mm=offset, support_radius_mm=4.0, load_radius_mm=6.0))
    assert asm.free_arm_mm == pytest.approx(a) and (asm.pin_x, asm.pin_z, asm.crack_tip_x) == (0.0, 0.0, 45.0)
    sl, sr, p = asm.rollers
    assert [(r.name, r.role, r.material) for r in asm.rollers] == [
        ("support_left", "support", "rigid"), ("support_right", "support", "rigid"), ("punch", "punch", "rigid")]
    assert [r.center_x for r in asm.rollers] == pytest.approx([left, left + 100.0, left + 50.0])
    assert sl.center_z + sl.radius == sr.center_z + sr.radius == 0.0                      # 시편 밑면에 접함
    assert p.center_z - p.radius == pytest.approx(6.2)                                   # 시편 윗면에 접함
    assert {(r.y_min, r.y_max) for r in asm.rollers} == {(0.0, 15.0)}


# ---------------------------------------------------------------- 오류

ERRORS = [
    *[(coupon("dcb", **{f: v}), JIG, f"coupon.{f}", s)
      for f in ("length_mm", "width_mm", "arm_thickness_mm", "tape_thickness_mm", "crack_length_mm")
      for v, s in ((0.0, "0 mm"), (math.nan, "nan"), (math.inf, "inf"), ("3", "'3'"), (True, "True"))],
    *[(DCB, dcb(**{f: -1.0}), f"jig.dcb.{f}", "-1") for f in ("block_length_mm", "block_height_mm", "pin_height_mm")],
    *[(ENF, enf(**{f: -1.0}), f"jig.enf.{f}", "-1")
      for f in ("span_mm", "support_radius_mm", "load_radius_mm", "roller_length_mm")],
    (ENF, enf(specimen_offset_mm=math.nan), "jig.enf.specimen_offset_mm", "nan"),
    *[(c, mesh(**{f: 0.0}), f"jig.mesh.{f}", "0 mm") for c in (DCB, ENF) for f in ("size_x_mm", "size_y_mm")],
    *[(c, mesh(arm_elements=n), "jig.mesh.arm_elements", "2 ~ 8") for c in (DCB, ENF) for n in (1, 9, 2.0, True)],
    (TapeCoupon("frame", 150.0), JIG, "coupon.kind", "dcb, enf"),
    (coupon("dcb", crack_length_mm=150.0), JIG, "coupon.crack_length_mm", "150 mm"),
    (coupon("dcb", tape_material="arm"), JIG, "coupon.tape_material", "'arm'"),
    (DCB, dcb(block_length_mm=60.0), "jig.dcb.block_length_mm", "60 mm"),
    (DCB, dcb(pin_height_mm=12.0), "jig.dcb.pin_height_mm", "12 mm"),
    (DCB, dcb(load_mode="hinge", pin_height_mm=12.5), "jig.dcb.pin_height_mm", "12 mm 이하"),
    (DCB, dcb(load_mode="clamp"), "jig.dcb.load_mode", "block, hinge"),
    (DCB, dcb(material="rigid"), "jig.dcb.material", "steel, aluminum"),
    (ENF, enf(material="wood"), "jig.enf.material", "rigid, steel, aluminum"),
    (ENF, enf(span_mm=120.0), "jig.enf.span_mm", "120 mm"),
    (ENF, enf(specimen_offset_mm=10.0), "jig.enf.specimen_offset_mm", "-10 mm보다 크고 10 mm보다 작"),
    (ENF, enf(specimen_offset_mm=-10.0), "jig.enf.specimen_offset_mm", "-10 mm 밀면"),
    (coupon("enf", crack_length_mm=60.0), JIG, "coupon.crack_length_mm", "10 mm보다 크고 60 mm보다 작"),   # a = 스팬/2
    (coupon("enf", crack_length_mm=10.0), JIG, "coupon.crack_length_mm", "10 mm보다 크고 60 mm보다 작"),   # a = 0
    (ENF, enf(support_radius_mm=50.0), "jig.enf.support_radius_mm", "50 mm"),
    (ENF, TapeStaticJig(friction_static=1.5), "jig.friction", "1.5"),
    (ENF, TapeStaticJig(friction_static=0.1, friction_dynamic=-0.1), "jig.friction", "-0.1"),
    (ENF, TapeStaticJig(crack_friction=2.0), "jig.crack_friction", "2"),
]


@pytest.mark.parametrize(("c", "j", "path", "text"), ERRORS)
def test_each_error_names_the_field_and_value(c, j, path, text):
    issues = validate_assembly(c, j)
    assert [(i.code, i.path, i.severity) for i in issues] == [(ErrorCode.INVALID_INPUT, path, "error")]
    assert text in issues[0].message
    with pytest.raises(MatfitError) as e:
        build_assembly(c, j)
    assert e.value.code is ErrorCode.INVALID_INPUT and e.value.issues == issues


@pytest.mark.parametrize(("c", "j"), [
    (coupon("dcb", crack_length_mm=129.0), JIG),
    (DCB, dcb(block_length_mm=59.9)),
    (DCB, dcb(pin_height_mm=11.9)),
    (DCB, dcb(load_mode="hinge", pin_height_mm=12.0)),
    (ENF, enf(specimen_offset_mm=9.9)),
    (coupon("enf", crack_length_mm=59.9), JIG),
    (ENF, enf(support_radius_mm=49.9)),
    (DCB, mesh(arm_elements=8)),
])
def test_values_just_inside_the_limits_pass(c, j):
    assert validate_assembly(c, j) == () and build_assembly(c, j).coupon == c


def test_several_errors_are_reported_together():
    c = coupon("enf", width_mm=-1.0, tape_material="arm")
    j = dataclasses.replace(enf(material="wood"), mesh=TapeMeshSpec(arm_elements=0), crack_friction=9.0)
    assert [i.path for i in validate_assembly(c, j)] == [
        "coupon.width_mm", "coupon.tape_material", "jig.mesh.arm_elements", "jig.enf.material", "jig.crack_friction"]


def test_only_the_jig_side_in_use_is_checked():
    """한 레시피가 DCB·ENF 지그를 함께 가지므로 다른 쪽 값은 이 시편을 막지 않는다."""
    assert validate_assembly(DCB, dataclasses.replace(enf(span_mm=-1.0), friction_static=5.0, crack_friction=5.0)) == ()
    assert validate_assembly(ENF, dcb(material="rigid", block_length_mm=-1.0)) == ()


# ---------------------------------------------------------------- 경고

@pytest.mark.parametrize(("c", "j", "path", "text"), [
    (coupon("enf", crack_length_mm=44.0), JIG, "coupon.crack_length_mm", "45 mm 이상"),
    (ENF, enf(specimen_offset_mm=-1.0), "coupon.crack_length_mm", "46 mm 이상"),
    (ENF, enf(roller_length_mm=24.0), "jig.enf.roller_length_mm", "24 mm"),
    (coupon("dcb", crack_length_mm=131.0), JIG, "coupon.crack_length_mm", "19 mm"),
    (coupon("enf", length_mm=36.0, crack_length_mm=17.0), enf(span_mm=30.0), "coupon.crack_length_mm", "19 mm"),
    (ENF, TapeStaticJig(friction_static=0.1, friction_dynamic=0.05), "jig.friction", "DC"),
])
def test_each_warning_does_not_block(c, j, path, text):
    issues = validate_assembly(c, j)
    assert [(i.code, i.path, i.severity) for i in issues] == [(ErrorCode.INVALID_INPUT, path, "warning")]
    assert text in issues[0].message
    assert build_assembly(c, j).coupon == c


# ---------------------------------------------------------------- 요소 수 한도

@pytest.mark.parametrize(("c", "j", "text"), [
    (DCB, mesh(size_x_mm=0.001), "만 개"),
    (ENF, mesh(size_x_mm=0.05, size_y_mm=0.05), "0.05 mm"),
    (DCB, mesh(size_x_mm=1e-300), "만 개"),                                        # 넘침 없이 오류로 끝난다
    (coupon("dcb", length_mm=1e9), JIG, "시편·지그 치수를 확인"),
    (ENF, enf(roller_length_mm=1e8), "시편·지그 치수를 확인"),
    (DCB, dcb(block_height_mm=1e6), "시편·지그 치수를 확인"),
])
def test_too_many_elements_is_an_error(c, j, text):
    (issue,) = validate_assembly(c, j)
    assert (issue.code, issue.path, issue.severity) == (ErrorCode.INVALID_INPUT, "jig.mesh.size_x_mm", "error")
    assert "200만 개" in issue.message and text in issue.message


def test_element_count_on_both_sides_of_the_limit():
    """기본 ENF에서 길이 방향 52,000개면 롤러까지 198만 개, 53,000개면 202만 개."""
    assert _element_estimate(ENF, mesh(size_x_mm=120.0 / 52_000)) < MAX_ELEMENTS
    assert validate_assembly(ENF, mesh(size_x_mm=120.0 / 52_000)) == ()
    (issue,) = validate_assembly(ENF, mesh(size_x_mm=120.0 / 53_000))
    assert issue.path == "jig.mesh.size_x_mm" and "약 202만 개" in issue.message


@pytest.mark.parametrize("c", [DCB, ENF])
def test_element_estimate_matches_the_mesh(c):
    real = mesh_assembly(build_assembly(c, JIG)).quality.n_elements
    assert _element_estimate(c, JIG) == pytest.approx(real, rel=0.02)
    assert _BLOCK_SIZE_Z_MM == MAX_BLOCK_SIZE_Z_MM
