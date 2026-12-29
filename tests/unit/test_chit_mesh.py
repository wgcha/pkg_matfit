"""단계 8 Q2: CHIT Hexa 메쉬·ID 배정·검사."""
from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest
from chit_q2_helpers import fixed_parts, package, rig

from ap_pkg_matfit.domain import chit_mesh
from ap_pkg_matfit.domain.chit_geometry import build_assembly, default_spec
from ap_pkg_matfit.domain.chit_mesh import (
    DEFAULT_ID_BASE,
    element_estimate,
    mesh_chit,
    part_volume,
    resolve_ids,
)
from ap_pkg_matfit.domain.chit_spec import IdPlan
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.rig import IdUse, to_canonical

CHECKS = ("scaled_jacobian", "aspect_ratio", "id_range", "tie_gap", "tip_gap", "penetration",
          "rig_clearance", "rear_clearance")


def _build(load_type="compression", side="front", axis="-x", pkg=None, ids=IdPlan(), use=(),
           spec_fn=None, asm_fn=None):
    parts, cfg = rig(axis)
    spec = default_spec(parts, cfg, load_type, side)
    if spec_fn is not None:
        spec = spec_fn(spec)
    pkg = pkg or package()
    fixed = fixed_parts(parts, cfg)
    asm = build_assembly(cfg, fixed, spec, pkg)
    if asm_fn is not None:
        asm = asm_fn(asm)
    mesh, plan = mesh_chit(asm, spec.mesh, ids, use, fixed, package=pkg)
    return mesh, plan, asm, spec


def _check(mesh, name):
    return next(c for c in mesh.checks if c.name == name)


def _part(mesh, name):
    return next(p for p in mesh.parts if p.name == name)


@pytest.mark.parametrize("axis", ["-x", "+z"])
@pytest.mark.parametrize("load_type, side", [("compression", "front"), ("compression", "rear"),
                                             ("bending", "front"), ("bending", "rear")])
def test_four_conditions_two_axes_ok(load_type, side, axis):
    mesh, plan, asm, _ = _build(load_type, side, axis)
    names = [c.name for c in mesh.checks]
    assert all(n in names for n in CHECKS)
    assert mesh.ok, [c for c in mesh.checks if not c.passed]
    assert mesh.quality.min_scaled_jacobian > 0.2
    assert all(v > 0 for v in (plan.node, plan.element, plan.part, plan.mid, plan.secid, plan.set,
                               plan.contact))
    # 축이 달라도 정준 좌표는 같다(적절 회전만 사용)
    if axis != "-x":
        ref, _, ref_asm, _ = _build(load_type, side, "-x")
        a = to_canonical(axis, asm.origin, mesh.nodes)
        b = to_canonical("-x", ref_asm.origin, ref.nodes)
        assert np.allclose(a, b, atol=1e-9)
        assert np.array_equal(mesh.elements, ref.elements)


def test_counts_and_sets_default():
    mesh, plan, asm, _ = _build("compression", "front")
    assert plan == IdPlan(**DEFAULT_ID_BASE)
    assert [p.name for p in mesh.parts] == ["bending_jig", "pcb", "die", "emc", "tip"]
    assert [p.role for p in mesh.parts] == ["fixture", "board", "layer", "layer", "impactor"]
    assert [p.part_id for p in mesh.parts] == [plan.part + k for k in range(5)]
    assert mesh.node_ids[0] == plan.node and mesh.element_ids[0] == plan.element
    sets = {s.name: s for s in mesh.segment_sets}
    assert sets["package_bottom"].set_id == plan.set and len(sets["package_bottom"].segments) == 56 * 56
    assert sets["tip_front"].set_id == plan.set + 1 and len(sets["tip_front"].segments) == 16 + 4 * 4 * 3
    hist = mesh.node_sets[0]
    assert (hist.name, hist.set_id, len(hist.node_ids)) == ("tip_history", plan.set + 2, 1)
    i = int(np.searchsorted(mesh.node_ids, hist.node_ids[0]))
    n, a, b = to_canonical("-x", asm.origin, mesh.nodes[i])
    assert (n, a, b) == pytest.approx((asm.tip.apex_n + asm.tip.length, asm.tip.center_a, asm.tip.center_b))
    # 세그먼트 바깥 법선: package_bottom −n(PCB 쪽), tip_front −n
    for name in ("package_bottom", "tip_front"):
        seg = sets[name].segments[0]
        p = to_canonical("-x", asm.origin, mesh.nodes[np.searchsorted(mesh.node_ids, seg)])
        nrm = np.cross(p[2] - p[0], p[3] - p[1])
        assert nrm[0] < 0


def test_rear_package_bottom_faces_pcb():
    mesh, _, asm, _ = _build("bending", "rear")
    seg = next(s for s in mesh.segment_sets if s.name == "package_bottom").segments
    p = to_canonical("-x", asm.origin, mesh.nodes[np.searchsorted(mesh.node_ids, seg[0])])
    assert np.allclose(p[:, 0], asm.layer_n[0])
    assert np.cross(p[2] - p[0], p[3] - p[1])[0] > 0       # PCB(+n) 쪽


def test_deterministic_fingerprint():
    m1, *_ = _build("compression", "rear")
    m2, *_ = _build("compression", "rear")
    assert m1.fingerprint() == m2.fingerprint()
    assert m1.nodes.tobytes() == m2.nodes.tobytes()


def _tip_exact(r, L, R):
    if R is None:
        return math.pi * r * r * L
    h = R - math.sqrt(R * R - r * r)
    cap = math.pi * h * h * (3 * R - h) / 3
    return math.pi * r * r * L - (math.pi * r * r * h - cap)


@pytest.mark.parametrize("cap", [100.0, 200.0, None])
def test_tip_volume_matches_analytic(cap):
    def spec_fn(s):
        return dataclasses.replace(s, tip=dataclasses.replace(s.tip, cap_radius_mm=cap),
                                   mesh=dataclasses.replace(s.mesh, tip_quadrant_divisions=8))
    mesh, *_ = _build("compression", "front", spec_fn=spec_fn)
    vol = part_volume(mesh, _part(mesh, "tip").part_id)
    exact = _tip_exact(10.0, 60.24, cap)
    assert abs(vol / exact - 1) < 0.01


def test_box_volume_and_window_cells_removed():
    mesh, _, asm, spec = _build("compression", "rear")
    plate = next(b for b in asm.boxes if b.name == "bending_jig")
    a0, a1, b0, b1 = plate.window
    pid = _part(mesh, "bending_jig").part_id
    el = mesh.elements[mesh.element_part_ids == pid]
    cen = to_canonical("-x", asm.origin, mesh.nodes[np.searchsorted(mesh.node_ids, el)].mean(axis=1))
    n0 = plate.window_n0
    inside = (cen[:, 0] > n0) & (cen[:, 1] > a0) & (cen[:, 1] < a1) & (cen[:, 2] > b0) & (cen[:, 2] < b1)
    assert not inside.any()
    floor = (cen[:, 0] < n0) & (cen[:, 1] > a0) & (cen[:, 1] < a1)
    assert floor.any()                                  # 홈 바닥은 남는다(관통 아님)
    p = spec.plate
    expect = p.thickness_mm * p.size_a_mm * p.size_b_mm - (p.thickness_mm - n0) * (a1 - a0) * (b1 - b0)
    assert part_volume(mesh, pid) == pytest.approx(expect, rel=1e-9)
    # 창 안에 고아 절점 없음
    used = np.unique(mesh.elements)
    assert len(used) == len(mesh.node_ids)


def test_unbonded_layer_duplicates_interface_nodes():
    m_b, *_ = _build("compression", "front", pkg=package(bonded_emc=True))
    m_u, *_ = _build("compression", "front", pkg=package(bonded_emc=False))
    assert len(m_u.node_ids) - len(m_b.node_ids) == 57 * 57
    assert _check(m_b, "shared_interface_nodes").passed and _check(m_u, "shared_interface_nodes").passed


@pytest.mark.parametrize("load_type, side", [("compression", "front"), ("bending", "rear")])
@pytest.mark.parametrize("size", [0.25, 0.1])
def test_element_estimate_is_close_to_the_mesh(load_type, side, size):
    mesh, _plan, asm, spec = _build(load_type, side, spec_fn=lambda s: dataclasses.replace(
        s, mesh=dataclasses.replace(s.mesh, pkg_size_mm=size)))
    assert 0.7 < sum(element_estimate(asm, spec.mesh).values()) / len(mesh.elements) < 1.3


@pytest.mark.parametrize("key, value, label", [
    ("pkg_size_mm", 1e-4, "패키지"), ("pcb_size_mm", 1e-3, "PCB"), ("fixture_size_mm", 1e-300, "지그"),
    ("tip_axial_size_mm", 1e-6, "팁 축 방향")])
def test_too_many_elements_are_refused_before_meshing(key, value, label, monkeypatch):
    monkeypatch.setattr(chit_mesh, "_box_block", lambda *a, **k: pytest.fail("메쉬를 만들기 전에 막아야 한다"))
    with pytest.raises(MatfitError) as e:
        _build(spec_fn=lambda s: dataclasses.replace(s, mesh=dataclasses.replace(s.mesh, **{key: value})))
    assert e.value.code == ErrorCode.INVALID_INPUT and [i.path for i in e.value.issues] == [f"chit.mesh.{key}"]
    assert f"메쉬 크기 {label}({value:g} mm)를 키우거나" in e.value.message and "100만 개를 넘습니다" in e.value.message


def test_a_confirmed_model_is_rebuilt_without_the_size_check(monkeypatch):
    """확정본은 확정할 때 이미 만들어 본 모델이다: 한도를 낮춰도 실행이 막히지 않는다."""
    _mesh, plan, _asm, _spec = _build()
    monkeypatch.setattr(chit_mesh, "MAX_ELEMENTS", 10)
    assert len(_build(ids=plan)[0].elements) == len(_mesh.elements)
    with pytest.raises(MatfitError):
        _build()


def test_id_base_moves_on_overlap():
    use = (IdUse("node", 1, 95_000_000, 10), IdUse("part", 22, 9_000_003, 3, (22, 9_000_003, 10011)),
           IdUse("contact", 101, 9_500, 2, (101, 9_003)), IdUse("mid", 1, 9_500_000, 1, (8_000_000,)))
    mesh, plan, *_ = _build("compression", "front", use=use)
    assert plan.node == 96_000_001 and plan.element == DEFAULT_ID_BASE["element"]
    assert plan.part == 10_000_001 and plan.contact == 10_001
    assert plan.mid == DEFAULT_ID_BASE["mid"]          # 실제 ID 집합(8,000,000)과는 안 겹침
    assert _check(mesh, "id_range").passed
    assert mesh.node_ids.min() == 96_000_001


def test_id_overflow_mesh_invalid():
    with pytest.raises(MatfitError) as ei:
        _build("compression", "front", use=(IdUse("node", 1, 99_990_000, 10),))
    assert ei.value.code == ErrorCode.MESH_INVALID
    with pytest.raises(MatfitError) as ei:
        resolve_ids(IdPlan(element=99_999_990), {"element": 100}, ())
    assert ei.value.code == ErrorCode.MESH_INVALID


def test_resolve_ids_keeps_explicit_and_confirmed():
    plan = resolve_ids(IdPlan(node=5_000_001), {"node": 10}, (IdUse("node", 1, 100, 100),))
    assert plan.node == 5_000_001 and plan.part == DEFAULT_ID_BASE["part"]
    again = resolve_ids(plan, {"node": 10}, (IdUse("node", 1, 100, 100),))
    assert again == plan


def test_package_pushed_into_pcb_fails_penetration():
    def push(asm):
        d = -0.05
        boxes = tuple(dataclasses.replace(b, lo=(b.lo[0] + d, *b.lo[1:]), hi=(b.hi[0] + d, *b.hi[1:]))
                      if b.role == "layer" else b for b in asm.boxes)
        return dataclasses.replace(asm, boxes=boxes, layer_n=tuple(v + d for v in asm.layer_n))
    mesh, *_ = _build("compression", "front", asm_fn=push)
    pen = _check(mesh, "penetration")
    assert not pen.passed and pen.value == pytest.approx(0.05)
    assert not _check(mesh, "tie_gap").passed
    assert not mesh.ok


def test_gap_change_reflected_in_tip_gap():
    vals = []
    for gap in (0.01, 0.2):
        mesh, *_ = _build("bending", "front",
                          spec_fn=lambda s, g=gap: dataclasses.replace(s, tip=dataclasses.replace(
                              s.tip, initial_gap_mm=g)))
        c = _check(mesh, "tip_gap")
        assert c.passed
        vals.append(c.value)
    assert vals == pytest.approx([0.01, 0.2])


def test_tip_moved_into_package_fails():
    def sink(asm):
        return dataclasses.replace(asm, tip=dataclasses.replace(asm.tip, apex_n=asm.tip.apex_n - 0.2))
    mesh, *_ = _build("compression", "front", asm_fn=sink)
    assert not _check(mesh, "penetration").passed


def test_rig_clearance_detects_overlap():
    parts, cfg = rig()
    spec = default_spec(parts, cfg, "compression", "front")
    asm = build_assembly(cfg, fixed_parts(parts, cfg), spec, package())
    # replace 파트(원본 BENDING_JIG)까지 넘기면 겹침
    mesh, _ = mesh_chit(asm, spec.mesh, IdPlan(), (), parts, package=package())
    c = _check(mesh, "rig_clearance")
    assert not c.passed and "6534847" in c.detail


def test_rear_clearance_values():
    mesh, _, asm, spec = _build("compression", "rear")
    c = _check(mesh, "rear_clearance")
    # 장착면 = 패키지 바닥 n(6.5), 홈 옆벽 = 홈 반폭 15 − 패키지 반폭 7
    assert c.passed and c.value == pytest.approx(6.5) and "bending_jig 홈=8" in c.detail
    assert "홈 바닥" not in c.detail                    # 패키지가 홈 바닥에 면 접촉(겹침 아님)
    assert _check(mesh, "penetration").passed
    assert _check(_build("bending", "front")[0], "rear_clearance").value is None


@pytest.mark.parametrize("axis", ["-x", "+z"])
def test_groove_offset_is_meshed_as_a_gap(axis):
    """음각 오프셋 0.05: 홈 바닥 절점이 패키지 윗면보다 0.05 mm 아래에 있고, 검사는 모두 통과하며 틈을 적는다."""
    def spec_fn(s):
        return dataclasses.replace(s, plate=dataclasses.replace(s.plate, groove_offset_mm=0.05))
    mesh, _, asm, _ = _build("compression", "rear", axis, spec_fn=spec_fn)
    assert all(c.passed for c in mesh.checks), [c for c in mesh.checks if not c.passed]
    nodes = to_canonical(axis, asm.origin, mesh.nodes)

    def of(name):
        return nodes[np.searchsorted(mesh.node_ids, np.unique(
            mesh.elements[mesh.element_part_ids == _part(mesh, name).part_id]))]
    plate, pkg = of("bending_jig"), np.vstack([of("die"), of("emc")])
    lo, hi = pkg.min(axis=0), pkg.max(axis=0)
    under = np.all((plate[:, 1:] >= lo[1:]) & (plate[:, 1:] <= hi[1:]), axis=1)
    assert lo[0] - plate[under, 0].max() == pytest.approx(0.05)
    assert "패키지 윗면과 홈 바닥 틈=0.05" in _check(mesh, "rear_clearance").detail
    assert "틈" not in _check(_build("compression", "rear", axis)[0], "rear_clearance").detail
