import dataclasses

import numpy as np
import pytest

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import build_geometry
from ap_pkg_matfit.domain.mesh import MeshSpec, check_mesh, mesh_hexa

from conftest import make_case, make_setup


def status(checks):
    return {c.name: c.passed for c in checks}


def failed(checks):
    return {c.name for c in checks if not c.passed}


def test_mid_span_gap_passes(geo3, small_spec):
    m = mesh_hexa(geo3, small_spec)
    gap = {c.name: c for c in m.checks}["mid_span_gap"]
    assert gap.passed and gap.value <= 1e-4
    assert m.ok
    assert set(status(m.checks)) == {"unit_system", "unique_ids", "jacobian_positive", "aspect_ratio",
                                     "shared_interface_nodes", "span_symmetry", "mid_span_gap",
                                     "initial_penetration", "contact_sets"}


def test_gap_profile_mismatch_fails(small_pkg, setup3, geo3, small_spec):
    s = dataclasses.replace(setup3, jig=dataclasses.replace(setup3.jig, initial_gap_mm=0.012))
    m = mesh_hexa(build_geometry(small_pkg, s), small_spec)
    assert failed(check_mesh(m, geo3, small_spec)) == {"mid_span_gap"}


def _move_jig(geo, name, **kw):
    jigs = tuple(dataclasses.replace(j, **kw) if j.name == name else j for j in geo.jigs)
    return dataclasses.replace(geo, jigs=jigs)


def test_punch_lowered_penetrates(geo3, small_spec):
    punch = next(j for j in geo3.jigs if j.name == "punch")
    g = _move_jig(geo3, "punch", center_z=punch.center_z - 0.02)
    m = mesh_hexa(g, small_spec)
    assert "initial_penetration" in failed(m.checks)
    assert not m.ok


def test_support_asymmetry_fails(geo3, small_spec):
    g = _move_jig(geo3, "support_right", center_x=5.1)
    m = mesh_hexa(g, small_spec)
    assert "span_symmetry" in failed(m.checks)


def test_reversed_element_order_fails_jacobian(geo3, small_spec):
    m = mesh_hexa(geo3, small_spec)
    el = m.elements.copy()
    el[0] = np.concatenate([el[0, 4:], el[0, :4]])
    bad = dataclasses.replace(m, elements=el)
    assert failed(check_mesh(bad, geo3, small_spec)) == {"jacobian_positive"}


def test_duplicate_node_ids_fail(geo3, small_spec):
    m = mesh_hexa(geo3, small_spec)
    ids = m.node_ids.copy()
    ids[-1] = ids[-2]
    bad = dataclasses.replace(m, node_ids=ids)
    assert "unique_ids" in failed(check_mesh(bad, geo3, small_spec))


def test_missing_node_reference_fails(geo3, small_spec):
    m = mesh_hexa(geo3, small_spec)
    el = m.elements.copy()
    el[0, 0] = 10**9
    assert "unique_ids" in failed(check_mesh(dataclasses.replace(m, elements=el), geo3, small_spec))


def test_unit_system_mismatch_fails(geo3):
    spec = MeshSpec(unit_system="kg-m-s", target_size_x_mm=0.5, target_size_y_mm=1.0)
    m = mesh_hexa(geo3, spec)
    assert failed(m.checks) == {"unit_system"}


def test_aspect_ratio_limit(geo3):
    m = mesh_hexa(geo3, MeshSpec(target_size_x_mm=0.5, target_size_y_mm=1.0, max_aspect_ratio=2.0))
    assert "aspect_ratio" in failed(m.checks)


@pytest.mark.parametrize("tid", ["bending.4point@1", "impact.compact@1"])
@pytest.mark.parametrize("orientation", ["front", "rear"])
def test_other_tests_gap_and_penetration(small_pkg, small_spec, tid, orientation):
    g = build_geometry(small_pkg, make_setup(tid, orientation=orientation))
    m = mesh_hexa(g, small_spec)
    st = status(m.checks)
    assert st["mid_span_gap"] and st["initial_penetration"] and st["span_symmetry"]
    assert m.ok, failed(m.checks)
    gap = {c.name: c for c in m.checks}["mid_span_gap"]
    n_punch = 2 if tid == "bending.4point@1" else 1
    assert gap.detail.count("gap=") == n_punch


def test_four_point_punch_asymmetry_fails(small_pkg, small_spec):
    g = build_geometry(small_pkg, make_setup("bending.4point@1"))
    g = _move_jig(g, "punch_right", center_x=2.6)
    assert "span_symmetry" in failed(mesh_hexa(g, small_spec).checks)


# ---- 허용차·분할은 Geometry.jig(사용한 JigProfile)에서 읽는다 (stage2 개정 1)

def _with_jig(geo, **kw):
    return dataclasses.replace(geo, jig=dataclasses.replace(geo.jig, **kw))


def test_gap_tolerance_from_profile(geo3, small_spec):
    m = mesh_hexa(geo3, small_spec)                    # 실측 gap 0.01
    strict = _with_jig(geo3, initial_gap_mm=0.0105)   # 기본 허용차 1e-4 → 실패
    assert failed(check_mesh(m, strict, small_spec)) == {"mid_span_gap"}
    loose = _with_jig(geo3, initial_gap_mm=0.0105, gap_tolerance_mm=1e-3)
    assert failed(check_mesh(m, loose, small_spec)) == set()
    gap = {c.name: c for c in check_mesh(m, loose, small_spec)}["mid_span_gap"]
    assert "0.001" in gap.limit


def test_penetration_tolerance_from_profile(geo3, small_spec):
    punch = next(j for j in geo3.jigs if j.name == "punch")
    g = _move_jig(geo3, "punch", center_z=punch.center_z - 0.0105)   # 5e-4 mm 관통
    assert "initial_penetration" in failed(mesh_hexa(g, small_spec).checks)
    g2 = _with_jig(g, penetration_tolerance_mm=1e-3, initial_gap_mm=-0.0005)
    assert failed(mesh_hexa(g2, small_spec).checks) == set()


def test_symmetry_tolerance_from_profile(geo3, small_spec):
    g = _move_jig(geo3, "support_right", center_x=5.0005)
    assert "span_symmetry" in failed(mesh_hexa(g, small_spec).checks)
    assert "span_symmetry" not in failed(mesh_hexa(_with_jig(g, symmetry_tolerance_mm=1e-3),
                                                   small_spec).checks)


def test_arc_divisions_and_shell_fraction_from_profile(geo3, small_spec):
    g = _with_jig(geo3, arc_divisions=8, radial_thickness_fraction=0.5)
    m = mesh_hexa(g, small_spec)
    assert m.ok, failed(m.checks)
    punch = np.unique(m.elements[m.element_part_ids == 103]) - 1
    assert len(punch) == 9 * 2 * 3
    pc = next(j for j in g.jigs if j.name == "punch")
    r = np.hypot(m.nodes[punch, 0] - pc.center_x, m.nodes[punch, 2] - pc.center_z)
    assert np.allclose(np.unique(np.round(r, 12)), [0.5, 1.0])
    with pytest.raises(MatfitError) as e:
        mesh_hexa(_with_jig(geo3, arc_divisions=7), small_spec)
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_aspect_ratio_equal_to_limit_passes(setup3):
    # z 분할 0.05, y 분할 1.0 → 종횡비가 정확히 20(부동소수 20.000000000000004)
    from ap_pkg_matfit.domain.geometry import Layer
    from conftest import make_pkg
    pkg = make_pkg(layers=(Layer("die", 0.1, "die"), Layer("emc", 0.3, "emc")))
    m = mesh_hexa(build_geometry(pkg, setup3), MeshSpec(target_size_x_mm=0.5, target_size_y_mm=1.0))
    assert m.quality.max_aspect_ratio == pytest.approx(20.0)
    assert m.ok, failed(m.checks)


@pytest.mark.parametrize("r", [0.5, 0.1, 0.05])
def test_small_jig_radius_passes(small_pkg, small_spec, r):
    """작은 지그 R(강체): 지그 요소 종횡비는 검사에서 빼고 시편만 본다."""
    case = dataclasses.replace(make_case("bending.3point@1"),
                               jig_overrides=(("punch_radius_mm", r), ("support_radius_mm", r)))
    from ap_pkg_matfit.plugins.test_types.three_point import ThreePointBending
    m = mesh_hexa(build_geometry(small_pkg, ThreePointBending().setup(case)), small_spec)
    assert m.ok, failed(m.checks)
    assert m.quality.max_aspect_ratio < small_spec.max_aspect_ratio
