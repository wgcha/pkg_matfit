"""시험기 지그·PCB를 그대로 쓰는 CHIT 레시피(`ChitSpec.rig_board_pid`).

대역 시험기에서 PCB·지그를 fixed로, 팁만 replace로 두면 default_spec이 시험기 PCB를 고르고, 지그·PCB를 만들지
않으며, 덱에는 패키지↔시험기 PCB TIED와 팁 접촉만 생기고 고정구 접촉은 없다(원본 접촉이 rig_fixed.k에 남는다).
"""
from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest

from ap_pkg_matfit.application.rig_service import default_interface
from ap_pkg_matfit.domain.chit_geometry import build_assembly, default_spec
from ap_pkg_matfit.domain.chit_mesh import mesh_chit
from ap_pkg_matfit.domain.chit_spec import (
    ChitMeshSpec, IdPlan, RigRecipe, package_geometry_hash, recipe_hash,
)
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.hashing import sha256_bytes
from ap_pkg_matfit.domain.rig import RigConfig
from ap_pkg_matfit.infrastructure.solvers.lsdyna import chit_deck
from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import LsDynaRigIO, read_rig

STANDIN = Path(__file__).resolve().parents[1] / "fixtures" / "lsdyna" / "chit_rig_skeleton10.k"   # 시험기 안에 PCB가 있는 10파트 덱
COARSE = ChitMeshSpec(fixture_size_mm=10.0, pcb_size_mm=5.0, pcb_min_layers=2, pkg_size_mm=1.0,
                      pkg_max_size_n_mm=0.15, min_elements_per_layer=1, tip_quadrant_divisions=2,
                      tip_radial_divisions=1, tip_axial_size_mm=20.0)
PCB_PID = 22


def _pkg() -> PackageSpec:
    return PackageSpec("pkg_pop", 6.0, 6.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))


def _setup(side="front"):
    data = STANDIN.read_bytes()
    src = read_rig(data, "rig.k").model
    roles = tuple((p.pid, "replace" if p.name.upper().startswith("TIP") else "fixed")
                  for p in sorted(src.parts, key=lambda q: q.pid))
    cfg = RigConfig("chit_standin", src.sha256, roles, default_interface(src, roles))
    spec = dataclasses.replace(default_spec(src.parts, cfg, "compression", side, src.materials), mesh=COARSE)
    fixed = tuple(p for p in src.parts if dict(roles)[p.pid] == "fixed")
    return data, src, cfg, spec, fixed


def test_default_spec_picks_fixed_rig_pcb():
    _data, _src, _cfg, spec, _fixed = _setup()
    assert spec.rig_board_pid == PCB_PID
    assert spec.pcb.thickness_mm == pytest.approx(0.8)


def test_hash_unchanged_for_generated_mode():
    """기본값(0)은 해시에 들어가지 않는다: 이전에 확정한 레시피 해시가 그대로다."""
    data, src, cfg, spec, _ = _setup()
    gen = dataclasses.replace(spec, rig_board_pid=0)
    h0 = recipe_hash(cfg, "a" * 64, "b" * 64, gen, IdPlan())
    from ap_pkg_matfit.domain.hashing import content_hash, to_jsonable
    d = to_jsonable(gen)
    del d["rig_board_pid"]
    assert h0 == content_hash({"rig": cfg, "rig_fixed_sha256": "a" * 64, "package_geometry_hash": "b" * 64,
                               "chit": d, "ids": IdPlan()})
    assert recipe_hash(cfg, "a" * 64, "b" * 64, spec, IdPlan()) != h0


@pytest.mark.parametrize("side", ["front", "rear"])
def test_assembly_and_mesh_without_generated_fixture(side):
    data, src, cfg, spec, fixed = _setup(side)
    asm = build_assembly(cfg, fixed, spec, _pkg())
    assert {b.role for b in asm.boxes} == {"layer"}
    assert asm.rig_board is not None and asm.rig_board.name == f"rig_pcb_{PCB_PID}"
    face = asm.rig_board.hi[0] if side == "front" else asm.rig_board.lo[0]
    assert asm.layer_n[0] == pytest.approx(face)
    mesh, ids = mesh_chit(asm, spec.mesh, IdPlan(), src.id_use, fixed, package=_pkg())
    roles = {p.role for p in mesh.parts}
    assert roles == {"layer", "impactor"}
    checks = {c.name: c for c in mesh.checks}
    assert checks["tie_gap"].passed and checks["tip_gap"].passed, checks
    if side == "front":
        assert mesh.ok, [c for c in mesh.checks if not c.passed]


def test_deck_ties_package_to_rig_pcb_only():
    data, src, cfg, spec, fixed = _setup()
    pkg = _pkg()
    asm = build_assembly(cfg, fixed, spec, pkg)
    mesh, ids = mesh_chit(asm, spec.mesh, IdPlan(), src.id_use, fixed, package=pkg)
    fixed_bytes, _ = LsDynaRigIO().write_fixed(data, {}, cfg)
    pgh = package_geometry_hash(pkg)
    rh = recipe_hash(cfg, sha256_bytes(fixed_bytes), pgh, spec, ids)
    recipe = RigRecipe("rig_pcb", rh, cfg, sha256_bytes(fixed_bytes), True, src.standin, fixed, src.id_use, pkg,
                       pgh, spec, ids, mesh.fingerprint(), mesh.checks, "")
    mid_map = tuple((k, ids.mid + j) for j, k in enumerate(sorted({"die", "emc"})))
    text = chit_deck.model_text(recipe, mesh, mid_map)
    titles = re.findall(r"^\s*\d+(matfit_\w+)", text, re.M)
    assert titles == ["matfit_sensor_section", "matfit_package_pcb", "matfit_tip_target"]
    assert "*MAT_ELASTIC_TITLE" not in text and "pcb_bottom" not in text
    lines = text.splitlines()
    sets = {}
    for i, ln in enumerate(lines):
        if ln == "*SET_PART_LIST":
            sets[lines[i + 1]] = [int(lines[i + 5][k:k + 10]) for k in range(0, len(lines[i + 5]), 10)]
    assert sets["$# pcb"] == [PCB_PID]
    assert sets["$# tip_target"][-1] == PCB_PID
    assert "$# fixtures" not in sets and "$# rig_mount" not in sets
    # 시험기 쪽 원본 접촉(지그 TIED 등)은 rig_fixed.k에 남는다
    assert b"TIE_COMP_JIG" in fixed_bytes


def test_package_outside_rig_pcb_rejected():
    data, src, cfg, spec, fixed = _setup()
    far = dataclasses.replace(spec, placement=dataclasses.replace(spec.placement, offset_a_mm=500.0))
    with pytest.raises(MatfitError) as e:
        build_assembly(cfg, fixed, far, _pkg())
    assert "시험기 PCB 밖" in e.value.message
