import numpy as np
import pytest

from ap_pkg_matfit.domain.geometry import Layer, build_geometry
from ap_pkg_matfit.domain.mesh import MeshSpec, aspect_ratios, mesh_hexa, scaled_jacobians

from conftest import make_pkg, make_setup


@pytest.fixture
def mesh3(geo3, small_spec):
    return mesh_hexa(geo3, small_spec)


def _spec_nodes(m):
    layer_ids = [p.part_id for p in m.parts if p.role == "layer"]
    ids = np.unique(m.elements[np.isin(m.element_part_ids, layer_ids)])
    return m.nodes[ids - 1]


def test_ids_unique_and_contiguous(mesh3):
    m = mesh3
    assert np.array_equal(m.node_ids, np.arange(1, len(m.nodes) + 1))
    assert np.array_equal(m.element_ids, np.arange(1, len(m.elements) + 1))
    assert m.elements.min() >= 1 and m.elements.max() <= len(m.nodes)
    assert m.ok, [c for c in m.checks if not c.passed]
    # 시편 먼저, 지그 다음
    assert m.element_part_ids[0] == 1 and m.element_part_ids[-1] >= 101
    assert m.quality.n_nodes == 29 * 3 * 6 + 3 * 17 * 2 * 3
    assert m.quality.n_elements == 28 * 2 * 5 + 3 * 16 * 2


def test_jacobian_and_aspect(mesh3, small_spec):
    idx = mesh3.elements - 1
    sj = scaled_jacobians(mesh3.nodes, idx)
    assert (sj > 0).all()
    assert aspect_ratios(mesh3.nodes, idx).max() <= small_spec.max_aspect_ratio
    assert mesh3.quality.min_scaled_jacobian > 0


def test_z_levels(mesh3):
    zs = np.unique(np.round(_spec_nodes(mesh3)[:, 2], 12))
    assert len(zs) == 2 + 3 + 1
    assert zs[0] == 0.0 and zs[-1] == pytest.approx(0.5)


def test_bonded_interface_shares_nodes(mesh3):
    m = mesh3
    lo = np.unique(m.elements[m.element_part_ids == 1][:, 4:])
    lo_top = {i for i in lo.tolist() if abs(m.nodes[i - 1, 2] - 0.2) < 1e-12}
    up = np.unique(m.elements[m.element_part_ids == 2][:, :4])
    up_bot = {i for i in up.tolist() if abs(m.nodes[i - 1, 2] - 0.2) < 1e-12}
    assert lo_top and lo_top == up_bot
    assert not any(s.name.startswith("interface_") for s in m.segment_sets)
    assert {c.name: c.passed for c in m.checks}["shared_interface_nodes"]


def test_unbonded_duplicates_nodes(small_spec, setup3):
    pkg = make_pkg(layers=(Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc", bonded_to_below=False)))
    m = mesh_hexa(build_geometry(pkg, setup3), small_spec)
    assert m.ok
    sets = {s.name: s for s in m.segment_sets}
    lo, up = sets["interface_die_emc_lower"], sets["interface_die_emc_upper"]
    assert lo.set_id == 51 and up.set_id == 52
    assert len(lo.segments) == len(up.segments) == 28 * 2
    assert not set(lo.segments.ravel()) & set(up.segments.ravel())
    assert np.allclose(m.nodes[lo.segments.ravel() - 1, 2], 0.2)
    assert np.allclose(m.nodes[up.segments.ravel() - 1, 2], 0.2)
    # 같은 좌표에 절점 2개
    sp = _spec_nodes(m)
    assert np.count_nonzero(np.isclose(sp[:, 2], 0.2)) == 2 * 29 * 3


def test_breakpoint_node_lines(mesh3, small_pkg, small_spec):
    xs = np.unique(_spec_nodes(mesh3)[:, 0])
    for x in (-7.0, -5.0, 0.0, 5.0, 7.0):
        assert np.any(xs == x), x
    m4 = mesh_hexa(build_geometry(small_pkg, make_setup("bending.4point@1")), small_spec)
    xs4 = np.unique(_spec_nodes(m4)[:, 0])
    for x in (-5.0, -2.5, 0.0, 2.5, 5.0):
        assert np.any(xs4 == x), x


def test_part_ids(mesh3):
    parts = {p.part_id: p for p in mesh3.parts}
    assert parts[1].name == "die" and parts[1].role == "layer" and parts[1].material == "die"
    assert parts[2].name == "emc" and parts[2].material == "emc"
    assert [parts[i].jig_name for i in (101, 102, 103)] == ["support_left", "support_right", "punch"]
    assert all(parts[i].role == "jig" and parts[i].material is None for i in (101, 102, 103))
    assert set(np.unique(mesh3.element_part_ids)) == {1, 2, 101, 102, 103}


def test_same_material_layers_get_separate_parts(small_spec, setup3):
    pkg = make_pkg(layers=(Layer("emc_a", 0.2, "emc"), Layer("emc_b", 0.3, "emc")))
    m = mesh_hexa(build_geometry(pkg, setup3), small_spec)
    assert [p.part_id for p in m.parts if p.role == "layer"] == [1, 2]


def test_sets_non_empty(mesh3):
    segs = {s.name: s for s in mesh3.segment_sets}
    assert segs["specimen_top"].set_id == 1 and segs["specimen_bottom"].set_id == 2
    assert [segs[f"{n}_surface"].set_id for n in ("support_left", "support_right", "punch")] == [11, 12, 13]
    assert all(len(s.segments) > 0 for s in segs.values())
    assert len(segs["specimen_top"].segments) == 28 * 2
    nsets = {s.name: s for s in mesh3.node_sets}
    assert [nsets[f"{n}_nodes"].set_id for n in ("support_left", "support_right", "punch")] == [101, 102, 103]
    assert all(len(s.node_ids) == 17 * 2 * 3 for s in nsets.values())


def test_segment_normals_outward(mesh3, geo3):
    segs = {s.name: s for s in mesh3.segment_sets}

    def normals(s):
        p = mesh3.nodes[s.segments - 1]
        return np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1]), p.mean(axis=1)

    n, _ = normals(segs["specimen_top"])
    assert (n[:, 2] > 0).all()
    n, _ = normals(segs["specimen_bottom"])
    assert (n[:, 2] < 0).all()
    for cyl in geo3.jigs:
        n, c = normals(segs[f"{cyl.name}_surface"])
        radial = c - np.array([cyl.center_x, 0, cyl.center_z])
        radial[:, 1] = 0
        assert (np.einsum("ij,ij->i", n, radial) > 0).all()
        assert np.allclose(np.hypot(*(mesh3.nodes[segs[f"{cyl.name}_surface"].segments.ravel() - 1][:, [0, 2]]
                                      - [cyl.center_x, cyl.center_z]).T), cyl.radius)


def test_fingerprint_deterministic(geo3, small_spec):
    a, b = mesh_hexa(geo3, small_spec), mesh_hexa(geo3, small_spec)
    assert a.fingerprint() == b.fingerprint()
    assert len(a.fingerprint()) == 64
    c = mesh_hexa(geo3, MeshSpec(target_size_x_mm=0.25, target_size_y_mm=1.0, max_size_z_mm=0.1))
    assert c.fingerprint() != a.fingerprint()


def test_arrays_read_only(mesh3):
    with pytest.raises(ValueError):
        mesh3.nodes[0, 0] = 1.0


def test_default_spec_rear_mesh_ok(small_pkg):
    g = build_geometry(small_pkg, make_setup("bending.3point@1", orientation="rear"))
    m = mesh_hexa(g, MeshSpec())
    assert m.ok and [p.name for p in m.parts if p.role == "layer"] == ["emc", "die"]
