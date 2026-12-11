"""3점굽힘 받침·압자 탄성 재질(steel·aluminum)과 작은 R."""
import dataclasses

import pytest

from ap_pkg_matfit.domain.geometry import build_geometry
from ap_pkg_matfit.domain.hashing import canonical_json
from ap_pkg_matfit.domain.mesh import MeshSpec, mesh_hexa
from ap_pkg_matfit.plugins.test_types.four_point import FourPointBending
from ap_pkg_matfit.plugins.test_types.three_point import ThreePointBending

from conftest import make_case, make_pkg

SPEC = MeshSpec(target_size_x_mm=0.5, target_size_y_mm=1.0, max_size_z_mm=0.1)


def _geo(r=None, **kw):
    c = dataclasses.replace(make_case("bending.3point@1"), **kw)
    if r is not None:
        c = dataclasses.replace(c, jig_overrides=(("punch_radius_mm", r), ("support_radius_mm", r)))
    return build_geometry(make_pkg(), ThreePointBending().setup(c))


def test_rigid_default_is_omitted_from_json():
    raw = canonical_json(ThreePointBending().setup(make_case("bending.3point@1")))
    assert b"support_material" not in raw and b"punch_material" not in raw
    assert all(b"material" not in canonical_json(j) for j in _geo().jigs)


@pytest.mark.parametrize("r", [1.0, 0.1, 0.05])
@pytest.mark.parametrize("mat", ["steel", "aluminum"])
def test_elastic_small_radius_mesh_passes(r, mat):
    g = _geo(r, support_material=mat, punch_material=mat)
    assert {j.material for j in g.jigs} == {mat}
    m = mesh_hexa(g, SPEC)
    assert m.ok, [c for c in m.checks if not c.passed]
    assert m.quality.max_aspect_ratio <= SPEC.max_aspect_ratio


def test_four_point_rejects_elastic_jig():
    c = dataclasses.replace(make_case("bending.4point@1"), support_material="steel")
    assert any(i.path == "support_material" for i in FourPointBending().validate(c))


def test_deck_elastic_support_fixed_punch_velocity_and_nodout(tmp_path):
    from ap_pkg_matfit.application.ports import SimulationCase
    from ap_pkg_matfit.domain.materials import ParameterSet
    from ap_pkg_matfit.domain.refs import WorkspaceRef
    from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
    from ap_pkg_matfit.infrastructure.solvers.lsdyna import deck as D
    from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
    from tests.fixtures.lsdyna_cases import BASE, SMALL_SPEC, card_ctx, small_pkg
    spec = dataclasses.replace(make_case("bending.3point@1"), support_material="steel", punch_material="aluminum",
                               jig_overrides=(("punch_radius_mm", 0.1), ("support_radius_mm", 0.1)))
    setup = ThreePointBending().setup(spec)
    geo = build_geometry(small_pkg(), setup)
    mesh = mesh_hexa(geo, SMALL_SPEC)
    assert mesh.ok, [c for c in mesh.checks if not c.passed]
    case = SimulationCase("job.c1", spec, setup, geo, mesh, PlasticErosion().resolve(ParameterSet.of(BASE)), card_ctx())
    from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
    deck = D.LsDynaDeckBuilder(LocalProjectFiles(tmp_path), Mat024ErosionEncoder()).build(
        case, setup.output_request, WorkspaceRef("d"))
    text = (tmp_path / deck.includes[0].path).read_text(encoding="utf-8")
    assert text.count("*MAT_ELASTIC") == 3 and "*MAT_RIGID" in text      # 받침 2 + 압자 1 (MAT_RIGID 머리는 남음)
    assert "aluminum" in text and "steel" in text
    assert text.count("*BOUNDARY_SPC_SET") == 3 and "*BOUNDARY_PRESCRIBED_MOTION_SET" in text
    assert "*BOUNDARY_PRESCRIBED_MOTION_RIGID" not in text and "*DATABASE_HISTORY_NODE" in text
    disp = next(c for c in deck.output_mapping.channels if c.channel == "punch_displacement")
    assert disp.source == "nodout" and disp.entity_id == D.punch_track_node(case)
    inner = D.jig_inner_nodes(case, "punch")
    assert len(inner) > 0
