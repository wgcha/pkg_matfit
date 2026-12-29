"""단계 8 Q2: CHIT 초기 사양·사양 검사·조립 형상."""
from __future__ import annotations

import dataclasses

import pytest
import yaml
from chit_q2_helpers import fixed_parts, package, rig

from ap_pkg_matfit.domain.chit_geometry import (
    DEFAULT_ELASTIC,
    DEFAULT_PCB_ELASTIC,
    build_assembly,
    chit_geometry,
    default_spec,
    validate_chit,
)
from ap_pkg_matfit.domain.chit_spec import ElasticSpec, IdPlan, RigRecipe, recipe_hash
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec
from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.rig import RigMaterial
from ap_pkg_matfit.domain.tests import JigProfile, LoadSpec, OutputRequest, TestSetup
from ap_pkg_matfit.infrastructure.files.knowledge_files import BUILTIN_CATALOG, builtin_knowledge_dir

H = 0.5


def _asm(load_type, side, pkg=None, **spec_changes):
    parts, cfg = rig()
    spec = default_spec(parts, cfg, load_type, side)
    if spec_changes:
        spec = dataclasses.replace(spec, **spec_changes)
    return build_assembly(cfg, fixed_parts(parts, cfg), spec, pkg or package()), spec


def _box(asm, name):
    return next(b for b in asm.boxes if b.name == name)


def test_default_spec_from_skeleton():
    parts, cfg = rig()
    pcb_mat = RigMaterial(22, "*MAT_ELASTIC", "PCB", 1.9e-9, 4.0e4, 0.28)
    spec = default_spec(parts, cfg, "compression", "rear", materials=(pcb_mat,))
    s, p, b, t = spec.supports, spec.plate, spec.pcb, spec.tip
    assert (s.thickness_mm, s.width_mm, s.length_mm, s.span_mm) == (5.0, 10.0, 60.0, 40.0)
    assert (s.offset_a_mm, s.offset_b_mm) == (0.0, 5.0)
    assert (p.thickness_mm, p.size_a_mm) == (7.0, 50.0)
    assert (b.thickness_mm, b.size_a_mm, b.size_b_mm) == (0.8, 50.0, 60.0)
    assert (b.offset_a_mm, b.offset_b_mm) == (0.0, 0.0)
    assert b.material == ElasticSpec(4.0e4, 0.28, 1.9e-9)       # *MAT_ELASTIC 사용
    assert s.material == DEFAULT_ELASTIC                         # 지그 카드 없음 → Al
    assert (t.diameter_mm, t.length_mm, t.cap_radius_mm) == (20.0, 60.24, 100.0)
    assert t.material.material == "aluminum"
    assert t.initial_gap_mm == pytest.approx(0.09)               # 팁 n 최솟값 − PCB 앞면
    assert (spec.placement.offset_a_mm, spec.placement.offset_b_mm) == (0.0, 5.01)   # 팁 축 아래
    assert (spec.load_type, spec.side) == ("compression", "rear")
    assert validate_chit(spec, package()) == ()


def test_pcb_without_elastic_card_defaults_to_pcb_not_aluminum():
    """PCB 재료 카드가 없으면(또는 *MAT_ELASTIC이 아니면) PCB 대표값, 지그 지지·받침판은 그대로 Al."""
    parts, cfg = rig()
    pcb_mid = next(p.mid for p in parts if p.name.upper().startswith("PCB"))
    for mats in ((), (RigMaterial(pcb_mid, "*MAT_PIECEWISE_LINEAR_PLASTICITY", "PCB", 1.9e-9, 4.0e4, 0.28),)):
        spec = default_spec(parts, cfg, "compression", "rear", materials=mats)
        assert spec.pcb.material == DEFAULT_PCB_ELASTIC
        assert spec.supports.material == DEFAULT_ELASTIC and spec.plate.material == DEFAULT_ELASTIC


def test_no_pcb_part_uses_pcb_default_material():
    parts, cfg = rig()
    parts = [p for p in parts if not p.name.upper().startswith("PCB")]
    spec = default_spec(parts, cfg, "compression", "front")
    assert spec.pcb.material == DEFAULT_PCB_ELASTIC
    assert validate_chit(spec, package()) == ()


def test_pcb_default_matches_knowledge_catalog_typical():
    """PCB 기본 물성 = 내장 재료 지식 카탈로그 적층 기판(laminate.substrate) 대표값."""
    cat = yaml.safe_load((builtin_knowledge_dir() / BUILTIN_CATALOG).read_text(encoding="utf-8"))
    sub = next(v for k, v in _walk(cat) if k == "laminate.substrate")["params"]
    assert DEFAULT_PCB_ELASTIC == ElasticSpec(float(sub["static_e"]["typical"]), float(sub["nu"]["typical"]),
                                              float(sub["rho"]["typical"]))


def _walk(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield k, v
            yield from _walk(v)


def test_origin_is_mount_center_on_mount_face():
    asm, _ = _asm("compression", "front")
    assert asm.origin == (-10.01, 40.0, 33.39)
    assert asm.mount_pid == 10011 and asm.axis == "-x"


def test_stack_compression_front():
    asm, spec = _asm("compression", "front")
    plate, pcb = _box(asm, "bending_jig"), _box(asm, "pcb")
    assert (plate.lo[0], plate.hi[0]) == (0.0, 7.0) and plate.window is None
    assert (pcb.lo[0], pcb.hi[0]) == pytest.approx((7.0, 7.8))
    assert asm.layer_n == pytest.approx((7.8, 8.0, 8.3))
    die, emc = _box(asm, "die"), _box(asm, "emc")
    assert (die.lo[0], die.hi[0], emc.lo[0], emc.hi[0]) == pytest.approx((7.8, 8.0, 8.0, 8.3))
    assert asm.target == "package"
    assert asm.tip.apex_n == pytest.approx(8.3 + spec.tip.initial_gap_mm)
    assert (asm.tip.center_a, asm.tip.center_b) == (0.0, 5.01)
    assert not any(b.name.startswith("jig_support") for b in asm.boxes)


def test_stack_compression_rear_has_window():
    asm, spec = _asm("compression", "rear")
    plate = _box(asm, "bending_jig")
    assert asm.layer_n == pytest.approx((7.0, 6.8, 6.5))          # layers[0]이 PCB 쪽, −n으로 쌓임
    die = _box(asm, "die")
    assert (die.lo[0], die.hi[0]) == pytest.approx((6.8, 7.0))
    # 홈: a = 패키지 중심 ± 폭/2(기본 30 mm), b = 받침판 전체, 바닥 n = 받침판 두께 − 패키지 높이
    w = spec.plate.groove_width_mm / 2
    assert spec.plate.groove_width_mm == 30.0
    assert plate.window == pytest.approx((-w, w, plate.lo[2], plate.hi[2]))
    assert plate.window_n0 == pytest.approx(6.5)
    assert asm.target == "pcb"
    assert asm.tip.apex_n == pytest.approx(7.8 + spec.tip.initial_gap_mm)


def test_rear_groove_offset_leaves_a_gap_under_the_package():
    """음각 오프셋: 홈 바닥만 그만큼 내려가고(패키지 윗면과 틈), 받침판 윗면·PCB·패키지·팁 자리는 그대로다."""
    base, spec = _asm("compression", "rear")
    assert spec.plate.groove_offset_mm == 0.0
    asm, _ = _asm("compression", "rear", plate=dataclasses.replace(spec.plate, groove_offset_mm=0.05))
    plate, old = _box(asm, "bending_jig"), _box(base, "bending_jig")
    assert plate.window_n0 == pytest.approx(6.45) and old.window_n0 == pytest.approx(6.5)
    assert min(b.lo[0] for b in asm.boxes if b.role == "layer") - plate.window_n0 == pytest.approx(0.05)
    assert dataclasses.replace(plate, window_n0=old.window_n0) == old
    assert [b for b in asm.boxes if b.name != "bending_jig"] == [b for b in base.boxes if b.name != "bending_jig"]
    assert (asm.tip, asm.layer_n) == (base.tip, base.layer_n)
    # 홈을 파지 않는 전면 압축에는 영향이 없다
    front, _ = _asm("compression", "front", plate=dataclasses.replace(spec.plate, groove_offset_mm=0.05))
    assert front == _asm("compression", "front")[0]


@pytest.mark.parametrize("offset", [-0.05, float("nan"), None])
def test_groove_offset_must_not_be_negative(offset):
    parts, cfg = rig()
    spec = default_spec(parts, cfg, "compression", "rear")
    bad = dataclasses.replace(spec, plate=dataclasses.replace(spec.plate, groove_offset_mm=offset))
    issues = [i for i in validate_chit(bad, package()) if i.path == "chit.plate.groove_offset_mm"]
    assert len(issues) == 1 and "0 이상" in issues[0].message


def test_default_groove_offset_keeps_the_recipe_hash():
    """0(기본값)은 저장·해시에서 빠져 예전에 확정한 레시피가 그대로이고, 값을 넣으면 해시가 바뀐다."""
    parts, cfg = rig()
    spec = default_spec(parts, cfg, "compression", "rear")
    moved = dataclasses.replace(spec, plate=dataclasses.replace(spec.plate, groove_offset_mm=0.05))
    assert "groove_offset_mm" not in to_jsonable(spec)["plate"]
    assert to_jsonable(moved)["plate"]["groove_offset_mm"] == 0.05
    a, b = (recipe_hash(cfg, "0" * 64, "0" * 64, s, IdPlan()) for s in (spec, moved))
    assert a != b


def test_stack_bending_front_and_rear():
    asm, spec = _asm("bending", "front")
    l, r = _box(asm, "jig_support_l"), _box(asm, "jig_support_r")
    assert (l.lo[0], l.hi[0]) == (0.0, 5.0)
    assert ((l.lo[1] + l.hi[1]) / 2, (r.lo[1] + r.hi[1]) / 2) == (-20.0, 20.0)
    assert (_box(asm, "pcb").lo[0], _box(asm, "pcb").hi[0]) == pytest.approx((5.0, 5.8))
    assert asm.layer_n == pytest.approx((5.8, 6.0, 6.3))
    assert not any(b.name == "bending_jig" for b in asm.boxes)
    asm, spec = _asm("bending", "rear")
    assert asm.layer_n == pytest.approx((5.0, 4.8, 4.5))
    assert asm.target == "pcb"
    assert asm.tip.apex_n == pytest.approx(5.8 + spec.tip.initial_gap_mm)


def test_rear_bending_package_too_high():
    tall = PackageSpec("tall", 14.0, 14.0, (Layer("die", 3.0, "die"), Layer("emc", 2.0, "emc")))
    with pytest.raises(MatfitError) as ei:
        _asm("bending", "rear", pkg=tall)
    assert ei.value.code == ErrorCode.INVALID_INPUT
    assert any(i.path == "chit.supports.thickness_mm" for i in ei.value.issues)
    _asm("bending", "front", pkg=tall)                             # front는 제약 없음


def test_rear_compression_groove_deeper_than_plate_says_how_to_fix():
    """홈 깊이(패키지 높이) ≥ 받침판 두께: 두 값과 필요한 최소 두께를 알려 준다(적층 PKG는 장착면 안내 없음)."""
    parts, cfg = rig()
    spec = default_spec(parts, cfg, "compression", "rear")
    thin = dataclasses.replace(spec, plate=dataclasses.replace(spec.plate, thickness_mm=0.4))
    msgs = [i.message for i in validate_chit(thin, package()) if i.path == "chit.plate.thickness_mm"]
    assert len(msgs) == 1
    assert "0.5 mm" in msgs[0] and "받침판 두께 0.4 mm" in msgs[0] and "0.5001 mm보다 크게" in msgs[0]
    assert "장착면" not in msgs[0] and "음각 오프셋" not in msgs[0]
    assert validate_chit(spec, package()) == ()                    # 기본 두께는 통과(바이트 동일 경로)
    deep = dataclasses.replace(spec, plate=dataclasses.replace(spec.plate, thickness_mm=0.6, groove_offset_mm=0.2))
    msgs = [i.message for i in validate_chit(deep, package()) if i.path == "chit.plate.thickness_mm"]
    assert len(msgs) == 1 and "패키지 높이 0.5 + 음각 오프셋 0.2" in msgs[0]
    assert "0.7001 mm보다 크게 하거나 음각 오프셋을 줄이라" in msgs[0]


def test_rear_compression_without_pocket_fails():
    parts, cfg = rig()
    spec = default_spec(parts, cfg, "compression", "rear")
    spec = dataclasses.replace(spec, plate=dataclasses.replace(spec.plate, pocket=False))
    assert any(i.path == "chit.plate.pocket" for i in validate_chit(spec, package()))


def test_rotation_90_swaps_a_b():
    pkg = package(length=14.0, width=10.0)
    asm0, spec = _asm("compression", "front", pkg=pkg)
    d0 = _box(asm0, "die")
    assert (d0.hi[1] - d0.lo[1], d0.hi[2] - d0.lo[2]) == pytest.approx((14.0, 10.0))
    asm90, _ = _asm("compression", "front", pkg=pkg,
                    placement=dataclasses.replace(spec.placement, rotation_deg=90))
    d9 = _box(asm90, "die")
    assert (d9.hi[1] - d9.lo[1], d9.hi[2] - d9.lo[2]) == pytest.approx((10.0, 14.0))


@pytest.mark.parametrize("change, path", [
    (lambda s: dataclasses.replace(s, pcb=dataclasses.replace(s.pcb, thickness_mm=-0.8)), "chit.pcb.thickness_mm"),
    (lambda s: dataclasses.replace(s, tip=dataclasses.replace(s.tip, diameter_mm=0.0)), "chit.tip.diameter_mm"),
    (lambda s: dataclasses.replace(s, supports=dataclasses.replace(s.supports, width_mm=0)), "chit.supports.width_mm"),
    (lambda s: dataclasses.replace(s, mesh=dataclasses.replace(s.mesh, tip_quadrant_divisions=3)),
     "chit.mesh.tip_quadrant_divisions"),
    (lambda s: dataclasses.replace(s, mesh=dataclasses.replace(s.mesh, tip_quadrant_divisions=1)),
     "chit.mesh.tip_quadrant_divisions"),
    (lambda s: dataclasses.replace(s, tip=dataclasses.replace(s.tip, cap_radius_mm=5.0)), "chit.tip.cap_radius_mm"),
    (lambda s: dataclasses.replace(s, tip=dataclasses.replace(s.tip, initial_gap_mm=-0.1)),
     "chit.tip.initial_gap_mm"),
    (lambda s: dataclasses.replace(s, plate=None), "chit.plate"),
])
def test_validate_chit_errors(change, path):
    parts, cfg = rig()
    spec = change(default_spec(parts, cfg, "compression", "front"))
    issues = validate_chit(spec, package())
    assert any(i.path == path and i.code == ErrorCode.INVALID_INPUT for i in issues), issues
    with pytest.raises(MatfitError) as ei:
        build_assembly(cfg, fixed_parts(parts, cfg), spec, package())
    assert ei.value.code == ErrorCode.INVALID_INPUT


def test_unknown_mount_part():
    parts, cfg = rig()
    spec = default_spec(parts, cfg, "compression", "front")
    cfg2 = dataclasses.replace(cfg, interface=dataclasses.replace(cfg.interface, mount_pid=123))
    with pytest.raises(MatfitError) as ei:
        build_assembly(cfg2, parts, spec, package())
    assert ei.value.code == ErrorCode.INVALID_INPUT


def test_chit_geometry():
    parts, cfg = rig()
    spec = default_spec(parts, cfg, "bending", "front")
    pkg = package()
    recipe = RigRecipe("r1", "0" * 64, cfg, "0" * 64, False, True, tuple(fixed_parts(parts, cfg)), (),
                       pkg, "0" * 64, spec, IdPlan(), "", (), "")
    jig = JigProfile("jig.chit@1", "chit_impact", 1.0, 1.0, 1.0, initial_gap_mm=0.0)
    setup = TestSetup("impact.chit@1", "c1", jig, LoadSpec("initial_velocity", 2500.0, 2.6e-4, 5.6e-6),
                      OutputRequest(()), "front", None)
    geo = chit_geometry(recipe, setup)
    assert geo.chit is not None and geo.chit.target == "package"
    assert geo.layers == pkg.layers and geo.layer_z == pytest.approx((0.0, 0.2, 0.5))
    assert geo.flexure.span_mm == 30.0 and geo.flexure.width_mm == 14.0
    assert geo.flexure.thickness_mm == pytest.approx(0.5)
    assert geo.initial_gap_mm == pytest.approx(0.09) and geo.jigs == () and geo.jig is jig
