"""직접 부착(`load_type="direct"`, 계약 docs/contracts/stage35-direct-mount.md): 지그·PCB 없이 패키지를 시험기 충격면에 바로 놓는다.

형상(전면·후면, 적층·블록), 충격면 연결(TIED / 접촉만) 덱, 가상 솔버, 검사 글, 예전 레시피 해시. 값은 모두 예시 값이다.
"""
from __future__ import annotations

import dataclasses
import re

import numpy as np
import pytest
from chit_block_helpers import assemble, deep, mesh_for, mid_map, side3, sim_case, spec_for, standin_bundle, tower
from chit_q2_helpers import MOUNT_PID, fixed_parts, package
from test_overmold import ALL as OVERMOLDS
from test_overmold import CAP, DIE, _part_volumes, _want_volumes, full, om
from test_tip_pin import FINE, PIN

from ap_pkg_matfit.application import method_fields as mf
from ap_pkg_matfit.application.rig_recipes import RigMethod
from ap_pkg_matfit.domain.chit_diagnose import diagnose
from ap_pkg_matfit.domain.chit_geometry import (
    FRICTION_PATH, RIG_BOARD_DIRECT_MSG, SLIP_MSG, build_assembly, friction_issues_of,
    validate_chit,
)
from ap_pkg_matfit.domain.chit_mesh import part_volume
from ap_pkg_matfit.domain.chit_spec import ContactOptions, IdPlan, recipe_hash
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec, package_height
from ap_pkg_matfit.domain.hashing import content_hash, to_jsonable
from ap_pkg_matfit.infrastructure.solvers.lsdyna import chit_deck
from ap_pkg_matfit.infrastructure.solvers.mock import mock_response

SIDES = ("front", "rear")


def _deck(b) -> str:  # noqa: ANN001
    return chit_deck.model_text(b.recipe, b.mesh, mid_map(b.recipe.ids.mid))


def _contacts(text: str) -> dict[str, tuple[str, tuple[int, ...], float]]:
    """제목 → (키워드, (ssid, msid, sstyp, mstyp), FS)."""
    ls = text.splitlines()
    return {ls[i + 2][10:].strip(): (ln, tuple(int(ls[i + 4][k:k + 10]) for k in range(0, 40, 10)), float(ls[i + 6][:10]))
            for i, ln in enumerate(ls) if ln.startswith("*CONTACT_")}


def _part_sets(text: str) -> dict[str, tuple[int, list[int]]]:
    """이름 → (sid, PID들)."""
    ls = text.splitlines()
    return {ls[i + 1][3:]: (int(ls[i + 3][:10]), [int(x) for x in ls[i + 5].split()])
            for i, ln in enumerate(ls) if ln == "*SET_PART_LIST"}


# ---------------------------------------------------------------- 형상·메쉬

@pytest.mark.parametrize("axis", ["-x", "+z"])
@pytest.mark.parametrize("side", SIDES)
def test_package_sits_on_the_impact_face_without_jig_or_pcb(side, axis):
    pkg = package()
    asm, spec = assemble(pkg, "direct", side, axis)
    assert {b.role for b in asm.boxes} == {"layer"} and asm.direct and asm.target == "package"
    assert asm.mount_pid == MOUNT_PID and asm.rig_board.hi[0] == pytest.approx(0.0)      # 충격면 = 장착면 n = 0
    lo = {b.name: b.lo[0] for b in asm.boxes}
    assert min(lo.values()) == pytest.approx(0.0)
    assert min(lo, key=lo.get) == ("die" if side == "front" else "emc")                 # 후면은 뒤집혀 윗면이 닿는다
    assert asm.tip.apex_n == pytest.approx(package_height(pkg) + spec.tip.initial_gap_mm)


@pytest.mark.parametrize("pkg", [package(), package(bonded_emc=False), tower(), side3(), deep()],
                         ids=["layers", "unbonded", "tower", "side", "deep"])
@pytest.mark.parametrize("side", SIDES)
def test_mesh_passes_every_check_and_keeps_volume(pkg, side):
    mesh, _ids, asm, _spec = mesh_for(pkg, "direct", side)
    assert mesh.ok, [c for c in mesh.checks if not c.passed]
    assert {p.role for p in mesh.parts} == {"layer", "impactor"}
    checks = {c.name: c for c in mesh.checks}
    assert checks["tie_gap"].value == pytest.approx(0.0, abs=1e-9)
    assert "직접 부착" in checks["rear_clearance"].detail
    for b, p in zip(asm.boxes, [p for p in mesh.parts if p.role == "layer"]):
        assert part_volume(mesh, p.part_id) == pytest.approx(np.prod(np.subtract(b.hi, b.lo)), rel=1e-6)


@pytest.mark.parametrize("side", SIDES)
def test_touching_face_is_the_whole_package_face(side):
    """TIED 세그먼트 = 충격면에 닿는 면 전부. 뒤집은 블록 PKG는 가장 높은 블록의 윗면만 닿는다."""
    def area(pkg):
        mesh, *_ = mesh_for(pkg, "direct", side)
        seg = next(s for s in mesh.segment_sets if s.name == "package_bottom").segments
        xyz = mesh.nodes[np.searchsorted(mesh.node_ids, seg)]
        assert np.ptp(xyz[..., 0]) == pytest.approx(0.0, abs=1e-9)                       # 충격 축 -x: 한 평면
        out = np.cross(xyz[:, 2] - xyz[:, 0], xyz[:, 3] - xyz[:, 1]) / 2
        assert np.all(out[:, 0] < 0)                                                     # 바깥 법선이 충격면 쪽(-x)
        return float(np.linalg.norm(out, axis=1).sum())
    assert area(package()) == pytest.approx(14.0 * 14.0)
    assert area(tower()) == pytest.approx(14.0 * 14.0 if side == "front" else 6.0 * 5.0)
    for cap in (CAP, DIE):                      # 오버몰드: 다이가 덮였든 드러났든 묶음 윗면(10×9) 전체가 닿는다
        assert area(om(cap)) == pytest.approx(14.0 * 14.0 if side == "front" else 10.0 * 9.0)


@pytest.mark.parametrize("name", sorted(OVERMOLDS))
@pytest.mark.parametrize("side", SIDES)
def test_overmolded_package_mesh(name, side):
    """오버몰드(단계 34)와 함께: 몰딩과 다이가 절점을 공유한 채 바로 놓이고, 기판과의 TIED는 하나다."""
    pkg = OVERMOLDS[name]()
    mesh, _ids, _asm, _spec = mesh_for(pkg, "direct", side)
    assert mesh.ok, [c for c in mesh.checks if not c.passed]
    assert _part_volumes(mesh) == pytest.approx(_want_volumes(pkg), rel=1e-6)
    mold = next(b.name for b in pkg.blocks if b.overmold)
    assert [s.name for s in mesh.segment_sets if s.name.startswith("tied_")] == [f"tied_{mold}_slave", f"tied_{mold}_master"]


@pytest.mark.parametrize("pkg", [package(), tower(), om(DIE)], ids=["layers", "tower", "exposed"])
@pytest.mark.parametrize("side", SIDES)
def test_pin_tip_starts_from_the_package(pkg, side):
    """돌출 핀형 팁과 함께: 뒤집어 놓아도 핀 끝이 패키지 맨 위 면에서 초기 간격만큼 떨어져 시작한다."""
    mesh, _ids, asm, spec = mesh_for(pkg, "direct", side, tip=PIN, mesh=FINE)
    assert mesh.ok, [c for c in mesh.checks if not c.passed]
    assert asm.tip.pin_length == PIN["pin_length_mm"]
    assert asm.tip.apex_n == pytest.approx(package_height(pkg) + spec.tip.initial_gap_mm)


def test_package_outside_the_impact_face_is_refused():
    with pytest.raises(MatfitError) as e:
        assemble(package(), "direct", "front", placement={"offset_a_mm": 200.0})
    assert "시험기 충격면 밖" in e.value.message


def test_rig_pcb_left_as_is_is_refused_with_the_way_out():
    parts, cfg, spec = spec_for("direct", "front")
    spec = dataclasses.replace(spec, rig_board_pid=22)
    with pytest.raises(MatfitError) as e:
        build_assembly(cfg, fixed_parts(parts, cfg), spec, package())
    assert [i.message for i in e.value.issues] == [RIG_BOARD_DIRECT_MSG.format(22)]


def test_jig_and_pcb_values_are_not_checked():
    """쓰지 않는 지그·PCB 값은 조립에도 검사에도 들어가지 않는다."""
    parts, cfg, spec = spec_for("direct", "front")
    junk = dataclasses.replace(spec, pcb=dataclasses.replace(spec.pcb, thickness_mm=0.0, size_a_mm=1.0), plate=None,
                               supports=None)
    fixed = fixed_parts(parts, cfg)
    assert build_assembly(cfg, fixed, junk, package()) == build_assembly(cfg, fixed, spec, package())
    bad = dataclasses.replace(spec, direct_contact="glue")
    assert ["direct_contact" in i.path for i in validate_chit(bad, package())] == [True]


# ---------------------------------------------------------------- 덱: 충격면 연결

@pytest.mark.parametrize("side", SIDES)
def test_tied_deck(side):
    b = standin_bundle(package(), "direct", side, contacts=ContactOptions(friction=0.2))
    text = _deck(b)
    got, sets = _contacts(text), _part_sets(text)
    assert set(got) == {"matfit_package_mount", "matfit_tip_target"}
    face = next(s.set_id for s in b.mesh.segment_sets if s.name == "package_bottom")
    kw, ids, fs = got["matfit_package_mount"]
    assert kw == "*CONTACT_TIED_SURFACE_TO_SURFACE_OFFSET_ID" and fs == 0.0
    assert ids == (face, sets["rig_mount"][0], 0, 2) and sets["rig_mount"][1] == [b.asm.mount_pid]
    assert got["matfit_tip_target"][2] == 0.2
    assert "fixture" not in text and "pcb" not in text.lower() and "package_layers" not in sets


@pytest.mark.parametrize("pkg", [package(), tower()], ids=["layers", "tower"])
@pytest.mark.parametrize("side", SIDES)
def test_contact_only_deck_has_no_tie_to_the_rig(pkg, side):
    b = standin_bundle(pkg, "direct", side, direct_contact="automatic", contacts=ContactOptions(friction=0.2))
    text = _deck(b)
    got, sets = _contacts(text), _part_sets(text)
    kw, ids, fs = got["matfit_package_mount"]
    assert kw == "*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID" and fs == 0.2
    assert ids == (sets["package_layers"][0], sets["rig_mount"][0], 2, 2)
    assert sets["package_layers"][1] == [p.part_id for p in b.mesh.parts if p.role == "layer"]
    assert not [t for t, (k, *_r) in got.items() if "TIED" in k and "block" not in t]


def test_flipped_block_package_keeps_the_low_block_from_passing_through():
    """붙임 + 뒤집은 블록 PKG: 닿는 블록만 묶고, 떠 있는 층은 충격면과 자동 접촉을 둔다."""
    b = standin_bundle(side3(), "direct", "rear")
    got, sets = _contacts(_deck(b)), _part_sets(_deck(b))
    pid = {p.name: p.part_id for p in b.mesh.parts}
    assert sets["package_untied"][1] == [pid["sub"], pid["left_emc"]]
    assert got["matfit_package_mount_gap"][0] == "*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID"
    assert got["matfit_package_mount_gap"][1] == (sets["package_untied"][0], sets["rig_mount"][0], 2, 2)
    assert "matfit_package_mount_gap" not in _contacts(_deck(standin_bundle(side3(), "direct", "front")))


def test_flipped_overmold_ties_the_mold_and_an_exposed_die():
    def untied(pkg):
        b = standin_bundle(pkg, "direct", "rear")
        name = {p.part_id: p.name for p in b.mesh.parts}
        return [name[i] for i in _part_sets(_deck(b))["package_untied"][1]]
    assert untied(om()) == ["sub", "die"] and untied(om(DIE)) == ["sub"]


@pytest.mark.parametrize("pkg", [deep(), om()], ids=["deep", "overmold"])
@pytest.mark.parametrize("contact", ["tied", "automatic"])
def test_deck_ids_do_not_repeat(contact, pkg):
    text = _deck(standin_bundle(pkg, "direct", "rear", direct_contact=contact))
    ls = text.splitlines()
    cids = [int(ls[i + 2][:10]) for i, ln in enumerate(ls) if ln.startswith("*CONTACT_")]
    psets = [sid for sid, _p in _part_sets(text).values()]
    assert len(cids) == len(set(cids)) and len(psets) == len(set(psets)) == text.count("*SET_PART_LIST")
    assert all(len(ln) <= 80 for ln in ls)


# ---------------------------------------------------------------- 검사 글·해시·칸

def test_slipping_without_friction_is_a_warning():
    def warned(**kw):
        *_x, spec = spec_for("direct", "front", **kw)
        assert [i for i in validate_chit(spec, package()) if i.path == FRICTION_PATH] == list(friction_issues_of(spec))
        return [(i.severity, i.message) for i in friction_issues_of(spec)]
    assert warned(direct_contact="automatic") == [("warning", SLIP_MSG)]
    assert warned() == [] and warned(direct_contact="automatic", contacts=ContactOptions(friction=0.1)) == []
    assert friction_issues_of(spec_for("compression", "front", direct_contact="automatic")[2]) == ()


def test_old_recipe_hash_is_unchanged_and_the_choice_counts():
    parts, cfg, spec = spec_for("compression", "rear")
    old = to_jsonable(spec)
    assert "direct_contact" not in old and "direct" not in to_jsonable(assemble(package(), "compression", "rear")[0])
    del old["rig_board_pid"]                # 0이면 전부터 해시에서 뺀다
    now = recipe_hash(cfg, "a" * 64, "b" * 64, spec, IdPlan())
    assert now == content_hash({"rig": cfg, "rig_fixed_sha256": "a" * 64, "package_geometry_hash": "b" * 64,
                                "chit": old, "ids": IdPlan()})
    *_x, direct = spec_for("direct", "front")
    loose = dataclasses.replace(direct, direct_contact="automatic")
    assert len({recipe_hash(cfg, "a" * 64, "b" * 64, s, IdPlan()) for s in (spec, direct, loose)}) == 3


def test_tools_see_the_choice_only_for_direct():
    parts, cfg, spec = spec_for("compression", "front")
    m = RigMethod("chit_a", cfg, spec, IdPlan(), "", ("pkg_a",))
    assert "chit.direct_contact" not in {f.path for f in mf.method_fields("rig", m)}
    new = mf.apply_changes("rig", m, [("chit.direct_contact", "automatic"), ("chit.load_type", "direct")])
    assert (new.chit.load_type, new.chit.direct_contact) == ("direct", "automatic")
    row = next(f for f in mf.method_fields("rig", new) if f.path == "chit.direct_contact")
    assert row.choices == ("tied", "automatic")
    with pytest.raises(MatfitError) as e:
        mf.apply_changes("rig", m, [("chit.direct_contact", "automatic")])
    assert "chit.load_type" in e.value.issues[0].message


def test_failed_touch_is_explained_without_jig_words():
    mesh, _ids, asm, spec = mesh_for(package(), "direct", "front")
    bad = tuple(dataclasses.replace(c, passed=c.name != "tie_gap") for c in mesh.checks)
    issue = next(i for i in diagnose(bad, asm, mesh, (), None, "direct", 1e-4, 0.2, 20.0) if i.check == "tie_gap")
    assert "충격면" in issue.title and "PCB" not in issue.title + issue.guide and issue.rig_pids == (MOUNT_PID,)


# ---------------------------------------------------------------- 가상 솔버

def _peak(b) -> float:  # noqa: ANN001
    c = {name: y for name, _p, _x, y in mock_response(sim_case(b), b.recipe).curves}
    return float(np.max(c["force_time"]))


@pytest.mark.parametrize("pkg", [package(), tower(), side3(), om(), om(DIE)],
                         ids=["layers", "tower", "side", "overmold", "exposed"])
@pytest.mark.parametrize("side", SIDES)
def test_mock_solver_runs_and_is_stiffer_than_on_a_jig(pkg, side):
    """PCB·받침판이 빠져 받침이 더 단단하다: 같은 충격의 최대 하중이 전면 압축보다 작지 않다."""
    direct = _peak(standin_bundle(pkg, "direct", side))
    assert np.isfinite(direct) and direct > 0
    if side == "front":
        assert direct >= _peak(standin_bundle(pkg, "compression", "front"))


@pytest.mark.parametrize("side", SIDES)
def test_mock_overmold_is_one_solid(side):
    """다이와 몰딩이 같은 재료면 다이 없는 한 덩어리 적층과 같고, 단단한 다이가 들어가면 더 단단하다."""
    p = full()
    same = dataclasses.replace(p, layers=(p.layers[0], dataclasses.replace(p.layers[1], material="emc"), p.layers[2]))
    flat = PackageSpec("pkg_pop", 14.0, 14.0, (Layer("sub", p.layers[0].thickness_mm, "die"), Layer("mold", CAP, "emc")))
    solid = _peak(standin_bundle(flat, "direct", side))
    assert _peak(standin_bundle(same, "direct", side)) == pytest.approx(solid, rel=1e-9)
    assert _peak(standin_bundle(p, "direct", side)) > solid
