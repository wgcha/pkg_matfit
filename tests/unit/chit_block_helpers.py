"""단계 16 PR B 테스트 공용: 다단 블록 PKG 예시와 CHIT 조립·메쉬·덱 묶음 생성."""
from __future__ import annotations

import dataclasses

from chit_q2_helpers import fixed_parts, rig

from ap_pkg_matfit.domain.chit_geometry import build_assembly, default_spec
from ap_pkg_matfit.domain.chit_mesh import mesh_chit
from ap_pkg_matfit.domain.chit_spec import IdPlan
from ap_pkg_matfit.domain.geometry import Block, Layer, PackageSpec

COMBOS = (("compression", "front"), ("compression", "rear"), ("bending", "front"), ("bending", "rear"))


def tower(dx: float = 1.0, dy: float = -0.5) -> PackageSpec:
    """2블록 탑: 바닥 14×14(die 0.2 + emc 0.3) 위에 6×5 블록(0.15 + 0.2), 오프셋 (dx, dy)."""
    return PackageSpec("pkg_pop", 14.0, 14.0, (
        Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc"),
        Layer("top_die", 0.15, "die", block=1), Layer("top_emc", 0.2, "emc", block=1)),
        blocks=(Block("base", 14.0, 14.0), Block("top", 6.0, 5.0, 0, dx, dy)))


def side3(gap: float = 1.0) -> PackageSpec:
    """3블록 나란히(SiP): 바닥 14×14(0.2) 위에 5×6 블록 둘(왼쪽 0.3, 오른쪽 0.4). 형제 사이 a 간격 = gap.
    층 두께 합 0.9 > 최대 윗면 0.6."""
    c = 2.5 + gap / 2
    return PackageSpec("pkg_pop", 14.0, 14.0, (
        Layer("sub", 0.2, "die"), Layer("left_emc", 0.3, "emc", block=1), Layer("right_die", 0.4, "die", block=2)),
        blocks=(Block("base", 14.0, 14.0), Block("left", 5.0, 6.0, 0, -c, 0.0), Block("right", 5.0, 6.0, 0, c, 0.0)))


def tie() -> PackageSpec:
    """꼭짓점 동률: 바닥 14×14(0.1) 위에 5×6 블록 둘. 왼쪽 0.35(윗면 0.1 + 0.35 = 0.44999999999999996),
    오른쪽 0.1 + 0.25(윗면 0.1 + 0.1 + 0.25 = 0.45). 수학적으로 같은 높이가 부동소수 끝자리만 다르다."""
    return PackageSpec("pkg_pop", 14.0, 14.0, (
        Layer("sub", 0.1, "die"), Layer("left_emc", 0.35, "emc", block=1),
        Layer("right_die", 0.1, "die", block=2), Layer("right_emc", 0.25, "emc", block=2)),
        blocks=(Block("base", 14.0, 14.0), Block("left", 5.0, 6.0, 0, -3.0, 0.0), Block("right", 5.0, 6.0, 0, 3.0, 0.0)))


def deep() -> PackageSpec:
    """3단 탑(블록 0 → 1 → 2), 블록 안 비접합 경계 1개(블록 1)와 블록 첫 층의 bonded=False(무시되어야 함)."""
    return PackageSpec("pkg_pop", 14.0, 14.0, (
        Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc"),
        Layer("mid_die", 0.15, "die", False, block=1), Layer("mid_emc", 0.2, "emc", False, block=1),
        Layer("cap", 0.1, "emc", False, block=2)),
        blocks=(Block("base", 14.0, 14.0), Block("mid", 8.0, 8.0, 0, 0.5, 0.0), Block("cap", 4.0, 4.0, 1, -0.5, 0.5)))


def spec_for(load: str, side: str, axis: str = "-x", **changes):
    parts, cfg = rig(axis)
    spec = default_spec(parts, cfg, load, side)
    tip = changes.pop("tip", None)
    if tip:
        spec = dataclasses.replace(spec, tip=dataclasses.replace(spec.tip, **tip))
    placement = changes.pop("placement", None)
    if placement:
        spec = dataclasses.replace(spec, placement=dataclasses.replace(spec.placement, **placement))
    if changes:
        spec = dataclasses.replace(spec, **changes)
    return parts, cfg, spec


def assemble(pkg: PackageSpec, load: str = "compression", side: str = "front", axis: str = "-x", **changes):
    parts, cfg, spec = spec_for(load, side, axis, **changes)
    return build_assembly(cfg, fixed_parts(parts, cfg), spec, pkg), spec


def mesh_for(pkg: PackageSpec, load: str = "compression", side: str = "front", axis: str = "-x", **changes):
    parts, cfg, spec = spec_for(load, side, axis, **changes)
    fixed = fixed_parts(parts, cfg)
    asm = build_assembly(cfg, fixed, spec, pkg)
    mesh, plan = mesh_chit(asm, spec.mesh, IdPlan(), (), fixed, package=pkg)
    return mesh, plan, asm, spec


# ---------------------------------------------------------------- 대역 시험기 덱 묶음(확정 레시피와 같은 절차)

COARSE_STANDIN = dict(fixture_size_mm=10.0, pcb_size_mm=5.0, pcb_min_layers=2, pkg_size_mm=1.0,
                      pkg_max_size_n_mm=0.15, min_elements_per_layer=1, tip_quadrant_divisions=2,
                      tip_radial_divisions=1, tip_axial_size_mm=20.0)
BASE_PARAMS = {"die.rho": 2.33e-9, "die.nu": 0.28, "die.static_e": 1.3e5,
               "emc.rho": 2.0e-9, "emc.nu": 0.3, "emc.static_e": 2.0e4}


def mid_map(mid: int) -> tuple[tuple[str, int], ...]:
    return tuple((k, mid + j) for j, k in enumerate(sorted({"die", "emc"})))


@dataclasses.dataclass
class StandinBundle:
    recipe: object
    mesh: object
    asm: object


def standin_bundle(pkg: PackageSpec, load: str = "compression", side: str = "rear", *, legacy_force: bool = True,
                   **spec_changes) -> StandinBundle:
    """대역 시험기(`resources/rigs/chit_standin`) + 성긴 메쉬로 확정 레시피와 같은 RigRecipe(model_sha256 포함)."""
    from pathlib import Path

    import ap_pkg_matfit
    from ap_pkg_matfit.application.rig_service import default_interface
    from ap_pkg_matfit.domain.chit_spec import ChitMeshSpec, RigRecipe, package_geometry_hash, recipe_hash
    from ap_pkg_matfit.domain.hashing import sha256_bytes
    from ap_pkg_matfit.domain.rig import ForceChannelSpec, RigConfig, suggest_roles
    from ap_pkg_matfit.infrastructure.solvers.lsdyna import chit_deck
    from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import LsDynaRigIO, read_rig

    data = (Path(ap_pkg_matfit.__file__).parent / "resources" / "rigs" / "chit_standin" / "rig.k").read_bytes()
    src = read_rig(data, "rig.k").model
    roles = suggest_roles(src.parts)
    cfg = RigConfig("chit_standin", src.sha256, roles, default_interface(src, roles))
    if legacy_force:
        cfg = dataclasses.replace(cfg, interface=dataclasses.replace(cfg.interface,
                                                                     force=ForceChannelSpec("rig", 109, "x", 1.0)))
    fixed_bytes, _ = LsDynaRigIO().write_fixed(data, {}, cfg)
    fixed = tuple(p for p in src.parts if dict(roles)[p.pid] == "fixed")
    spec = default_spec(src.parts, cfg, load, side, src.materials)
    for key in ("tip", "placement"):                # {필드: 값}: 대역 시험기 기본값에서 일부만 바꾼다
        if isinstance(spec_changes.get(key), dict):
            spec_changes[key] = dataclasses.replace(getattr(spec, key), **spec_changes[key])
    spec = dataclasses.replace(spec, mesh=ChitMeshSpec(**COARSE_STANDIN), **spec_changes)
    asm = build_assembly(cfg, fixed, spec, pkg)
    mesh, ids = mesh_chit(asm, spec.mesh, IdPlan(), src.id_use, fixed, package=pkg)
    fsha = sha256_bytes(fixed_bytes)
    pgh = package_geometry_hash(pkg)
    rh = recipe_hash(cfg, fsha, pgh, spec, ids)
    recipe = RigRecipe("chit_blk", rh, cfg, fsha, True, src.standin, fixed, src.id_use, pkg, pgh, spec, ids,
                       mesh.fingerprint(), mesh.checks, "")
    text = chit_deck.model_text(recipe, mesh, mid_map(ids.mid))
    recipe = dataclasses.replace(recipe, model_sha256=sha256_bytes(text.encode("utf-8")))
    return StandinBundle(recipe, mesh, asm)


def sim_case(b: StandinBundle):
    from ap_pkg_matfit.application.ports import CardContext, SimulationCase
    from ap_pkg_matfit.domain import units as U
    from ap_pkg_matfit.domain.chit_geometry import chit_geometry
    from ap_pkg_matfit.domain.materials import ParameterSet
    from ap_pkg_matfit.domain.specimens import CaseSpec
    from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
    from ap_pkg_matfit.plugins.test_types.chit_impact import ChitImpact

    r = b.recipe
    side = r.chit.side  # type: ignore[attr-defined]
    spec = CaseSpec("chit_25", "s1", "impact.chit@1", "jig.chit@1", side, None, "fit",
                    (("end_time", 2.6e-4), ("mass", 5.6e-6), ("velocity", 2500.0)),
                    test_recipe_id=r.recipe_id, test_recipe_hash=r.recipe_hash)  # type: ignore[attr-defined]
    setup = ChitImpact().setup(spec)
    geo = chit_geometry(r, setup)  # type: ignore[arg-type]
    mid = r.ids.mid  # type: ignore[attr-defined]
    ctx = CardContext("lsdyna@1", U.REQUIRED_UNIT_SYSTEM, mid_map(mid), (mid, mid + 99))
    return SimulationCase("job.chit_25", spec, setup, geo, b.mesh,  # type: ignore[arg-type]
                          PlasticErosion().resolve(ParameterSet.of(BASE_PARAMS)), ctx)
