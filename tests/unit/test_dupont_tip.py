"""듀폰 지그 시험의 팁 모양 검사(계약 stage28-tape-impact §5, stage30-tape-shear §5). 메쉬가 되는 팁은 막지 않고, 막은 팁은 고칠 칸과 값을
알린다. 치수는 일반 예시값이다."""
from __future__ import annotations

import re
from dataclasses import replace
from itertools import product

import pytest

from ap_pkg_matfit.domain import dupont_geometry, dupont_shear_geometry
from ap_pkg_matfit.domain.chit_spec import TipPart
from ap_pkg_matfit.domain.dupont_shear_spec import default_shear_spec
from ap_pkg_matfit.domain.dupont_spec import default_spec
from ap_pkg_matfit.domain.dupont_tip import tip_faults, tip_shape
from ap_pkg_matfit.domain.mesh import aspect_ratios, scaled_jacobians
from ap_pkg_matfit.domain.rig_blocks import _tip_block

SPEC = default_shear_spec()
MESH = SPEC.mesh


def tip(diameter: float, length: float, cap: float | None):
    return replace(SPEC.tip, diameter_mm=diameter, length_mm=length, cap_radius_mm=cap)


def quality(diameter: float, length: float, cap: float | None, mesh=MESH) -> tuple[float, float]:
    """메쉬가 쓰는 팁 블록 전체의 (자코비안, 종횡비)."""
    points, hexa, _back, _front = _tip_block(TipPart(50.01, 1.3, 0.0, diameter, length, cap), mesh.tip_spec())
    return float(scaled_jacobians(points, hexa).min()), float(aspect_ratios(points, hexa).max())


def meshes(*values, mesh=MESH) -> bool:
    sj, ratio = quality(*values, mesh=mesh)
    return sj >= 0.2 and ratio <= 20.0


# 지름 × 길이 × (끝 R ÷ 반지름, None = 평평)
SHAPES = [(d, length, None if k is None else k * d / 2.0) for d, length, k in product(
    (0.5, 3.0, 10.0, 20.0, 40.0), (0.5, 3.0, 8.0, 20.0), (None, 1.0, 1.005, 1.01, 1.1, 1.5, 3.0, 20.0))]


def test_the_check_and_the_mesh_agree():
    passed = {shape: meshes(*shape) for shape in SHAPES}
    assert {shape: not tip_faults(tip(*shape), MESH) for shape in SHAPES} == passed
    assert 50 < sum(passed.values()) < len(SHAPES) - 50
    for shape in [(20.0, 20.0, 12.0), (3.0, 20.0, 1.8), (0.5, 5.0, None), (40.0, 3.0, 100.0)]:
        sj, flat, thin = tip_shape(*shape, MESH)
        assert (sj, max(flat, thin)) == pytest.approx(quality(*shape), rel=1e-9)


@pytest.mark.parametrize(("name", "shape"), [("cap", (20.0, 20.0, 10.0)), ("length", (20.0, 4.0, 12.0)), ("cap", (4.0, 20.0, 2.5))])
def test_the_boundary_is_that_of_the_mesh(name, shape):
    """막히는 값과 되는 값 사이를 좁혀 가도 검사와 메쉬의 답이 같다."""
    k = 2 if name == "cap" else 1
    bad, good = shape[k], shape[k] * 5.0
    for _ in range(12):
        middle = (bad + good) / 2.0
        values = (*shape[:k], middle, *shape[k + 1:])
        assert (not tip_faults(tip(*values), MESH)) == meshes(*values)
        bad, good = (bad, middle) if meshes(*values) else (middle, good)


NUMBER = r"(R|지름|길이|팁 축 방향 요소 크기)[을를] ([0-9.e+-]+) mm 이(?:상|하)"


@pytest.mark.parametrize("shape", [s for s in SHAPES if s[0] < 40.0])
def test_the_told_values_make_a_mesh(shape):
    diameter, length, cap = shape
    size = MESH.tip_axial_size_mm
    faults = tip_faults(tip(*shape), MESH)
    for _path, text in faults:
        fix = text.split(" — ")[1]
        found = re.findall(NUMBER, fix)
        if not found:
            assert "평평하게(비움)" in fix or "함께 키우세요" in fix
            return
        name, value = found[0][0], float(found[0][1])
        diameter, length = value if name == "지름" else diameter, value if name == "길이" else length
        cap, size = value if name == "R" else cap, value if name.startswith("팁 축") else size
    assert not faults or meshes(diameter, length, cap, mesh=replace(MESH, tip_axial_size_mm=size))


@pytest.mark.parametrize(("shape", "path", "text"), [
    ((20.0, 20.0, 10.0), "tip.cap_radius_mm", "팁 끝 R 10 mm가 팁 반지름 10 mm와 거의 같아 둥근 끝의 가장자리가 너무 가파릅니다 — R을 10.1 mm "
                                              "이상으로 키우거나 평평하게(비움) 하세요"),
    ((20.0, 5.0, 12.0), "tip.length_mm", "팁 길이 5 mm가 둥근 끝의 높이 5.367 mm보다 짧습니다 — 길이를 6.72 mm 이상으로 늘리거나 R을 14.5 mm "
                                         "이상으로 키우세요"),
    ((20.0, 7.35, 10.5), "tip.length_mm", "와 비슷해 팁 가장자리가 너무 얇습니다"),
    ((3.0, 20.0, 3.0), "tip.cap_radius_mm", "팁의 요소가 가늘고 길어집니다(종횡비 30.2, 한도 20) — R을 4.51 mm 이상으로 키우거나 팁 축 방향 "
                                            "요소 크기를 1.2 mm 이하로 줄이세요")])
def test_both_directions_tell_the_same_reason(shape, path, text):
    for spec, module in ((SPEC, dupont_shear_geometry), (default_spec(), dupont_geometry)):
        (issue,) = module.spec_issues(replace(spec, tip=tip(*shape)))
        assert (issue.path, issue.severity) == (f"spec.{path}", "error") and text in issue.message


def test_a_mesh_setting_is_left_to_the_mesh_check():
    """자코비안 하한을 높여 어떤 팁도 되지 않으면 모양을 탓하지 않는다."""
    assert tip_faults(tip(20.0, 20.0, 10.0), replace(MESH, min_scaled_jacobian=0.9)) == []
