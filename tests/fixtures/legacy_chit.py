"""단계 16 PR B '변경 전 골든'(계약 stage16b-chit-blocks §1): 블록 없는 PKG의 CHIT 덱·메쉬·검사·IdPlan·해시·Mock 지문.

블록 CHIT 기능을 넣기 전 코드(main 0e3afe5)로 만든 값을 `legacy_chit_goldens.json`에 두고, 그 뒤 코드가 같은 값을
내는지 `tests/unit/test_legacy_chit_goldens.py`가 본다. 지문·검사 요약·환경 함수는 `legacy_bend.py` 것을 쓴다.
덱 행렬은 대역 시험기(`resources/rigs/chit_standin/rig.k`)로 기존 테스트(`test_lsdyna_chit_deck._recipe·_case`)
절차를 그대로 옮겼다(테스트 보조 함수가 바뀌어도 골든 절차는 그대로이게 복사해 둔다). 다시 만들려면(의도한 변경일 때만):

    python -m tests.fixtures.legacy_chit      # 저장소 루트에서
"""
from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path

import numpy as np

from tests.fixtures.legacy_bend import checks_digest, environment, rounded_mesh_digest

GOLDEN_PATH = Path(__file__).resolve().parent / "legacy_chit_goldens.json"
FIX = Path(__file__).resolve().parent / "lsdyna"
RIG_BOARD_DECK = FIX / "chit_rig_skeleton10.k"          # 시험기 안에 PCB가 있는 10파트 덱(rig_board 모드)
RIG_BOARD_PID = 22
BASE = {"die.rho": 2.33e-9, "die.nu": 0.28, "die.static_e": 1.3e5,
        "emc.rho": 2.0e-9, "emc.nu": 0.3, "emc.static_e": 2.0e4}
LOADS = ("compression", "bending")
SIDES = ("front", "rear")
TIPS = ("alu_cap", "rigid_flat")


def _standin() -> Path:
    import ap_pkg_matfit
    return Path(ap_pkg_matfit.__file__).parent / "resources" / "rigs" / "chit_standin" / "rig.k"


def _coarse():
    from ap_pkg_matfit.domain.chit_spec import ChitMeshSpec
    return ChitMeshSpec(fixture_size_mm=10.0, pcb_size_mm=5.0, pcb_min_layers=2, pkg_size_mm=1.0,
                        pkg_max_size_n_mm=0.15, min_elements_per_layer=1, tip_quadrant_divisions=2,
                        tip_radial_divisions=1, tip_axial_size_mm=20.0)


def _pkgs():
    from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
    return {
        "pop": PackageSpec("pkg_pop", 6.0, 6.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc"))),
        # 비접합 경계(층 접촉) 3층
        "unbonded3": PackageSpec("pkg_pop", 6.0, 6.0, (Layer("die", 0.2, "die"), Layer("daf", 0.12, "emc", False),
                                                        Layer("emc", 0.3, "emc"))),
        # rotation 90이 의미 있도록 직사각형
        "rect": PackageSpec("pkg_pop", 8.0, 5.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc"))),
    }


def deck_configs() -> dict[str, dict]:
    """설정 이름 → 덱 인자. 이름은 골든 JSON 키다(계약 §1 덱 행렬)."""
    out: dict[str, dict] = {}
    for load in LOADS:
        for side in SIDES:
            for tip in TIPS:
                out[f"{load}_{side}_{tip}"] = dict(load=load, side=side, tip=tip)
    out["compression_rear_unbonded3"] = dict(load="compression", side="rear", tip="alu_cap", pkg="unbonded3")
    out["bending_front_automatic_f01"] = dict(load="bending", side="front", tip="alu_cap", board="automatic",
                                             friction=0.1)
    out["compression_front_rot90_offsets"] = dict(load="compression", side="front", tip="alu_cap", pkg="rect",
                                                  rotation=90, place=(1.5, -2.0), tip_off=(0.7, -0.4))
    out["bending_rear_section"] = dict(load="bending", side="rear", tip="alu_cap", force="section")
    out["compression_front_urethane"] = dict(load="compression", side="front", tip="urethane")
    out["compression_front_new_draft_mesh"] = dict(load="compression", side="front", tip="alu_cap", mesh="new_draft")
    out["rig_board_front"] = dict(load="compression", side="front", tip="alu_cap", rig="rig_board")
    out["rig_board_rear"] = dict(load="compression", side="rear", tip="alu_cap", rig="rig_board")
    return out


@dataclasses.dataclass
class Bundle:
    recipe: object          # RigRecipe
    mesh: object            # MeshResult
    asm: object             # ChitAssembly
    rig_fixed: bytes
    issues: tuple           # validate_chit 결과


def _mid_map(mid: int) -> tuple[tuple[str, int], ...]:
    return tuple((k, mid + j) for j, k in enumerate(sorted({"die", "emc"})))


def legacy_pcb_material(spec):  # noqa: ANN001, ANN201
    """골든을 만든 옛 코드의 PCB 기본 물성: 카드가 없으면 지그와 같은 Al(2026-12-21 전). 지금 기본은 PCB 대표값."""
    from ap_pkg_matfit.domain.chit_geometry import DEFAULT_ELASTIC, DEFAULT_PCB_ELASTIC

    if spec.pcb.material == DEFAULT_PCB_ELASTIC:
        return dataclasses.replace(spec, pcb=dataclasses.replace(spec.pcb, material=DEFAULT_ELASTIC))
    return spec


def bundle(cfg: dict) -> Bundle:
    """설정 → 확정 레시피와 같은 절차(형상 → 메쉬 → 레시피 해시 → model.k sha)."""
    from ap_pkg_matfit.application.rig_service import default_interface
    from ap_pkg_matfit.domain.chit_geometry import NEW_DRAFT_MESH, build_assembly, default_spec, validate_chit
    from ap_pkg_matfit.domain.chit_mesh import mesh_chit
    from ap_pkg_matfit.domain.chit_spec import ContactOptions, IdPlan, RigRecipe, package_geometry_hash, recipe_hash
    from ap_pkg_matfit.domain.hashing import sha256_bytes
    from ap_pkg_matfit.domain.rig import ForceChannelSpec, RigConfig, suggest_roles
    from ap_pkg_matfit.domain.specimens import ImpactorSpec
    from ap_pkg_matfit.infrastructure.solvers.lsdyna import chit_deck
    from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import LsDynaRigIO, read_rig

    rig_board = cfg.get("rig") == "rig_board"
    data = (RIG_BOARD_DECK if rig_board else _standin()).read_bytes()
    src = read_rig(data, "rig.k").model
    if rig_board:       # 팁만 replace, 나머지(지그·PCB)는 fixed
        roles = tuple((p.pid, "replace" if p.name.upper().startswith("TIP") else "fixed")
                      for p in sorted(src.parts, key=lambda q: q.pid))
    else:
        roles = suggest_roles(src.parts)
    cfg_rig = RigConfig("chit_standin", src.sha256, roles, default_interface(src, roles))
    if not rig_board and cfg.get("force", "legacy") == "legacy":     # 센서 단면 전환(이슈 #24) 이전 하중 채널
        cfg_rig = dataclasses.replace(cfg_rig, interface=dataclasses.replace(
            cfg_rig.interface, force=ForceChannelSpec("rig", 109, "x", 1.0)))
    fixed_bytes, _rep = LsDynaRigIO().write_fixed(data, {}, cfg_rig)
    role = dict(roles)
    fixed = tuple(p for p in src.parts if role[p.pid] == "fixed")
    spec = legacy_pcb_material(default_spec(src.parts, cfg_rig, cfg["load"], cfg["side"], src.materials))
    tip = spec.tip
    if cfg["tip"] == "rigid_flat":
        tip = dataclasses.replace(tip, material=ImpactorSpec("rigid"), cap_radius_mm=None)
    elif cfg["tip"] == "urethane":
        tip = dataclasses.replace(tip, material=ImpactorSpec("urethane"))
    else:
        tip = dataclasses.replace(tip, material=ImpactorSpec("aluminum"))
    if "tip_off" in cfg:
        tip = dataclasses.replace(tip, offset_a_mm=cfg["tip_off"][0], offset_b_mm=cfg["tip_off"][1])
    placement = spec.placement
    if "place" in cfg or "rotation" in cfg:
        da, db = cfg.get("place", (0.0, 0.0))
        placement = dataclasses.replace(placement, offset_a_mm=placement.offset_a_mm + da,
                                        offset_b_mm=placement.offset_b_mm + db,
                                        rotation_deg=cfg.get("rotation", 0))
    mesh_spec = NEW_DRAFT_MESH if cfg.get("mesh") == "new_draft" else _coarse()
    spec = dataclasses.replace(spec, mesh=mesh_spec, tip=tip, placement=placement,
                               contacts=ContactOptions(board=cfg.get("board", "tied"),
                                                       friction=cfg.get("friction", 0.0)))
    pkg = _pkgs()[cfg.get("pkg", "pop")]
    issues = validate_chit(spec, pkg)
    asm = build_assembly(cfg_rig, fixed, spec, pkg)
    mesh, ids = mesh_chit(asm, spec.mesh, IdPlan(), src.id_use, fixed, package=pkg)
    fsha = sha256_bytes(fixed_bytes)
    pgh = package_geometry_hash(pkg)
    rh = recipe_hash(cfg_rig, fsha, pgh, spec, ids)
    recipe = RigRecipe("chit_legacy", rh, cfg_rig, fsha, True, src.standin, fixed, src.id_use, pkg, pgh,
                       spec, ids, mesh.fingerprint(), mesh.checks, "")
    text = chit_deck.model_text(recipe, mesh, _mid_map(ids.mid))
    recipe = dataclasses.replace(recipe, model_sha256=sha256_bytes(text.encode("utf-8")))
    return Bundle(recipe, mesh, asm, fixed_bytes, tuple(issues))


def sim_case(b: Bundle, v: float = 2500.0, m: float = 5.6e-6, end: float = 2.6e-4):
    from ap_pkg_matfit.application.ports import CardContext, SimulationCase
    from ap_pkg_matfit.domain import units as U
    from ap_pkg_matfit.domain.chit_geometry import chit_geometry
    from ap_pkg_matfit.domain.materials import ParameterSet
    from ap_pkg_matfit.domain.specimens import CaseSpec
    from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
    from ap_pkg_matfit.plugins.test_types.chit_impact import ChitImpact

    r = b.recipe
    spec = CaseSpec("chit_25", "s1", "impact.chit@1", "jig.chit@1", r.chit.side, None, "fit",  # type: ignore[attr-defined]
                    (("end_time", end), ("mass", m), ("velocity", v)),
                    test_recipe_id=r.recipe_id, test_recipe_hash=r.recipe_hash)  # type: ignore[attr-defined]
    setup = ChitImpact().setup(spec)
    geo = chit_geometry(r, setup)  # type: ignore[arg-type]
    state = PlasticErosion().resolve(ParameterSet.of(BASE))
    mid = r.ids.mid  # type: ignore[attr-defined]
    ctx = CardContext("lsdyna@1", U.REQUIRED_UNIT_SYSTEM, _mid_map(mid), (mid, mid + 99))
    return SimulationCase("job.chit_25", spec, setup, geo, b.mesh, state, ctx)  # type: ignore[arg-type]


def _issues(issues) -> list[str]:  # noqa: ANN001
    return [f"{i.code}|{i.path}|{i.message}|{i.severity}" for i in issues]


def _mock_digest(case, recipe) -> str:  # noqa: ANN001
    from ap_pkg_matfit.domain.hashing import content_hash
    from ap_pkg_matfit.infrastructure.solvers.mock import mock_response
    curves = [(n, xk, [float(f"{v:.12g}") for v in x], [float(f"{v:.12g}") for v in y])
              for n, xk, x, y in mock_response(case, recipe).curves]
    return content_hash(curves)


def deck_digest(cfg: dict) -> dict:
    from ap_pkg_matfit.domain.hashing import content_hash, sha256_bytes, to_jsonable
    from ap_pkg_matfit.infrastructure.solvers.lsdyna import chit_deck

    b = bundle(cfg)
    r = b.recipe
    case = sim_case(b)
    model = chit_deck.model_text(r, b.mesh, _mid_map(r.ids.mid))  # type: ignore[arg-type, attr-defined]
    case_k = chit_deck.case_text(case, r, case.setup.output_request)  # type: ignore[arg-type]
    mapping = chit_deck.output_mapping(case, r)  # type: ignore[arg-type]
    return {
        "model_k_sha256": sha256_bytes(model.encode("utf-8")),
        "case_k_sha256": sha256_bytes(case_k.encode("utf-8")),
        "output_mapping": to_jsonable(mapping),
        "mesh_fingerprint": b.mesh.fingerprint(),  # type: ignore[attr-defined]
        "mesh_rounded": rounded_mesh_digest(b.mesh),
        "checks": checks_digest(b.mesh),
        "ids": to_jsonable(r.ids),  # type: ignore[attr-defined]
        "recipe_hash": r.recipe_hash,  # type: ignore[attr-defined]
        "package_geometry_hash": r.package_geometry_hash,  # type: ignore[attr-defined]
        "assembly_hash": content_hash(to_jsonable(b.asm)),
        "mock_curves": _mock_digest(case, r),
        "validate_chit": _issues(b.issues),
    }


# ---------------------------------------------------------------- 메쉬 행렬(도메인만, 요약본 시험기 rig)

SKELETON = (  # pid, 이름, mid, lo, hi (전역, 충격 −x) — tests/unit/chit_q2_helpers.py와 같은 값
    (6534842, "SUPPORT", 6534842, (-142.37, 4.99, -59.73), (-42.37, 74.99, 55.27)),
    (6534840, "SENSOR", 6534840, (-42.37, 32.75, 33.02), (-34.51, 47.24, 47.51)),
    (6534845, "SENSOR_STEEL", 6534845, (-42.37, 37.02, 37.33), (-34.51, 42.98, 43.20)),
    (10007, "STAGE", 10007, (-57.51, 5.0, -38.0), (-22.51, 75.0, 66.0)),
    (10011, "POP_BODY", 10011, (-22.51, 0.23, -1.38), (-10.01, 79.78, 78.17)),
    (6534843, "JIG_SUPPORT_L", 6534843, (-10.01, 15.0, 8.39), (-5.01, 25.0, 68.39)),
    (6534844, "JIG_SUPPORT_R", 6534843, (-10.01, 55.0, 8.39), (-5.01, 65.0, 68.39)),
    (6534847, "BENDING_JIG", 6534847, (-10.01, 15.0, 13.39), (-3.01, 65.0, 63.40)),
    (22, "PCB_BLR", 22, (-3.01, 15.0, 3.39), (-2.21, 65.0, 63.39)),
    (6534850, "Tip_200R", 6534850, (-2.12, 30.0, 28.41), (58.12, 50.0, 48.39)),
)
MOUNT_PID = 10011
MOUNT_CENTER = (0.0, 40.0, 33.39)


def skeleton_rig(axis: str = "-x"):
    """요약본 파트(전역 −x)를 같은 정준 배치의 다른 충격 축으로 옮긴 rig: (파트, 설정)."""
    from ap_pkg_matfit.domain.rig import Bbox, RigConfig, RigInterface, RigPart, suggest_roles, to_canonical, to_global
    parts, center = [], np.array(MOUNT_CENTER)
    for pid, name, mid, lo, hi in SKELETON:
        corners = np.array([lo, hi], dtype=float)
        if axis != "-x":
            corners = to_global(axis, (0.0, 0.0, 0.0), to_canonical("-x", (0.0, 0.0, 0.0), corners))
        parts.append(RigPart(pid, name, 1, mid, 0, 0, (), Bbox(tuple(corners.min(axis=0)), tuple(corners.max(axis=0))),
                             "header"))
    if axis != "-x":
        center = to_global(axis, (0.0, 0.0, 0.0), to_canonical("-x", (0.0, 0.0, 0.0), center))
    cfg = RigConfig("skeleton", "0" * 64, suggest_roles(parts),
                    RigInterface(axis, MOUNT_PID, tuple(float(v) for v in center)))  # type: ignore[arg-type]
    return parts, cfg


def mesh_configs() -> dict[str, dict]:
    out: dict[str, dict] = {}
    for load in LOADS:
        for side in SIDES:
            for axis in ("-x", "+z"):
                out[f"{load}_{side}_{axis[0]}{axis[1]}".replace("-", "m").replace("+", "p")] = dict(
                    load=load, side=side, axis=axis)
    out["compression_front_mx_id_overlap"] = dict(load="compression", side="front", axis="-x", use="overlap")
    return out


def mesh_bundle(cfg: dict):
    """(메쉬, IdPlan, 조립) — 요약본 rig, ChitMeshSpec 기본값, 14×14 2층 패키지."""
    from ap_pkg_matfit.domain.chit_geometry import build_assembly, default_spec
    from ap_pkg_matfit.domain.chit_mesh import mesh_chit
    from ap_pkg_matfit.domain.chit_spec import IdPlan
    from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
    from ap_pkg_matfit.domain.rig import IdUse

    parts, rcfg = skeleton_rig(cfg["axis"])
    spec = legacy_pcb_material(default_spec(parts, rcfg, cfg["load"], cfg["side"]))
    pkg = PackageSpec("pkg_pop", 14.0, 14.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
    roles = dict(rcfg.roles)
    fixed = [p for p in parts if roles[p.pid] == "fixed"]
    use = ()
    if cfg.get("use") == "overlap":     # rig ID 사용이 기본 기저와 겹쳐 IdPlan이 재배치되는 경우
        use = (IdUse("node", 1, 95_000_000, 10), IdUse("part", 22, 9_000_003, 3, (22, 9_000_003, 10011)),
               IdUse("contact", 101, 9_500, 2, (101, 9_003)), IdUse("mid", 1, 9_500_000, 1, (8_000_000,)))
    asm = build_assembly(rcfg, fixed, spec, pkg)
    mesh, plan = mesh_chit(asm, spec.mesh, IdPlan(), use, fixed, package=pkg)
    return mesh, plan, asm


def mesh_digest(cfg: dict) -> dict:
    from ap_pkg_matfit.domain.hashing import content_hash, to_jsonable
    mesh, plan, asm = mesh_bundle(cfg)
    return {
        "mesh_fingerprint": mesh.fingerprint(),
        "mesh_rounded": rounded_mesh_digest(mesh),
        "checks": checks_digest(mesh),
        "ids": to_jsonable(plan),
        "assembly_hash": content_hash(to_jsonable(asm)),
    }


def generate() -> dict:
    out: dict = {"_comment": "stage16b §1 변경 전 골든(main 0e3afe5). tests/fixtures/legacy_chit.py로 만든다.",
                 "_environment": environment(), "decks": {}, "meshes": {}}
    for name, cfg in deck_configs().items():
        out["decks"][name] = deck_digest(cfg)
    for name, cfg in mesh_configs().items():
        out["meshes"][name] = mesh_digest(cfg)
    return out


if __name__ == "__main__":
    data = generate()
    GOLDEN_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{len(data['decks'])} decks, {len(data['meshes'])} meshes → {GOLDEN_PATH}", file=sys.stderr)
