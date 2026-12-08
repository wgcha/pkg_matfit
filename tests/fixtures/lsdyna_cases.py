"""LS-DYNA 덱·카드 시험용 작은 SimulationCase (단계 2 small_pkg + 작은 MeshSpec)."""
from __future__ import annotations

from ap_pkg_matfit.application.ports import CardContext, SimulationCase
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec, build_geometry
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.mesh import MeshSpec, mesh_hexa
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from ap_pkg_matfit.plugins.test_types.compact_impact import CompactImpact
from ap_pkg_matfit.plugins.test_types.four_point import FourPointBending
from ap_pkg_matfit.plugins.test_types.three_point import ThreePointBending

SMALL_SPEC = MeshSpec(target_size_x_mm=0.5, target_size_y_mm=1.0, max_size_z_mm=0.1)
BASE = {"die.rho": 2.33e-9, "die.nu": 0.28, "die.static_e": 1.3e5,
        "emc.rho": 2.0e-9, "emc.nu": 0.3, "emc.static_e": 2.0e4}
_PLUGINS = {
    "bending.3point@1": (ThreePointBending, "jig.3pt.std@1", (("end_time", 0.01), ("velocity", 100.0))),
    "bending.4point@1": (FourPointBending, "jig.4pt.std@1", (("end_time", 0.01), ("velocity", 100.0))),
    "impact.compact@1": (CompactImpact, "jig.impact.std@1",
                         (("end_time", 0.001), ("mass", 1e-4), ("velocity", 1000.0))),
}


def small_pkg() -> PackageSpec:
    return PackageSpec("pkg1", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))


def card_ctx(**kw) -> CardContext:
    args = dict(solver_ref="lsdyna@1", unit_system=U.REQUIRED_UNIT_SYSTEM, mid_map=(("die", 1), ("emc", 2)))
    args.update(kw)
    return CardContext(**args)


def small_case(test_id: str = "bending.3point@1", params: dict | None = None, ctx: CardContext | None = None,
               job_id: str = "job.c1") -> SimulationCase:
    cls, prof, load = _PLUGINS[test_id]
    case = CaseSpec("c1", "s1", test_id, prof, "front", None, "fit", load)
    setup = cls().setup(case)
    geo = build_geometry(small_pkg(), setup)
    mesh = mesh_hexa(geo, SMALL_SPEC)
    state = PlasticErosion().resolve(ParameterSet.of(params or BASE))
    return SimulationCase(job_id, case, setup, geo, mesh, state, ctx or card_ctx())
