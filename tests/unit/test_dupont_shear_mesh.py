"""테이프 고속 전단 시험의 메쉬와 검사(계약 stage30-tape-shear §5). 치수는 일반 예시값이다."""
from __future__ import annotations

import math
from dataclasses import replace
from itertools import product

import numpy as np
import pytest
from chit_q2_helpers import fixed_parts, rig

from ap_pkg_matfit.domain import dupont_geometry, dupont_mesh
from ap_pkg_matfit.domain.chit_spec import IdPlan
from ap_pkg_matfit.domain.dupont_mesh import element_estimate
from ap_pkg_matfit.domain.dupont_shear_geometry import build_assembly
from ap_pkg_matfit.domain.dupont_shear_mesh import SET_PANEL_EDGE, mesh_dupont_shear
from ap_pkg_matfit.domain.dupont_shear_spec import default_shear_spec
from ap_pkg_matfit.domain.dupont_spec import default_spec
from ap_pkg_matfit.domain.opening import Opening
from ap_pkg_matfit.domain.rig import IdUse, to_canonical
from ap_pkg_matfit.domain.rig_blocks import _hex_volumes, tip_mesh_plan
from ap_pkg_matfit.domain.tape_frame import new_frame

FRAME = replace(new_frame(), tape_a_mm=23.0, tape_b_mm=23.0, panel_shift_b_mm=5.0)
SPEC = default_shear_spec()


def canonical(axis, origin, mesh):
    """정준 절점과 0부터 센 파트별 요소, 면, 절점 세트."""
    base = mesh.node_ids[0]
    return (to_canonical(axis, origin, mesh.nodes),
            {p.name: mesh.elements[mesh.element_part_ids == p.part_id] - base for p in mesh.parts},
            {s.name: s.segments - base for s in mesh.segment_sets}, {s.name: s.node_ids - base for s in mesh.node_sets})


class Built:
    def __init__(self, spec=SPEC, frame=FRAME, axis="-x", use=()):
        parts, config = rig(axis)
        fixed = fixed_parts(parts, config)
        self.asm = build_assembly(config, fixed, frame, spec)
        self.mesh, self.ids = mesh_dupont_shear(self.asm, IdPlan(), use, fixed)
        self.xyz, self.part, self.face, self.points = canonical(axis, self.asm.origin, self.mesh)

    def area(self, name):
        """면 세트의 넓이 벡터의 합(정준, 바깥 법선)."""
        p = self.xyz[self.face[name]]
        return 0.5 * np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1]).sum(axis=0)

    def box(self, name):
        p = self.xyz[np.unique(self.part[name])]
        return p.min(axis=0), p.max(axis=0)


DEFAULT = Built()


def layouts():
    """원·사각 구멍 × 지그 판·구멍·시편의 자리 × 창판이 벗어난 거리 × 팁 끝."""
    rect = Opening("rect", size_a_mm=15.0, size_b_mm=12.0, offset_b_mm=6.5)
    for hole, (da, db), shift, cap in product((SPEC.jig_plate.opening, rect), ((0.0, 0.0), (0.7, -1.3)), (5.0, 2.2),
                                              (None, 50.0)):
        plate = replace(SPEC.jig_plate, opening=replace(hole, offset_b_mm=6.5 + db), offset_a_mm=da)
        yield (replace(SPEC, jig_plate=plate, tip=replace(SPEC.tip, cap_radius_mm=cap), specimen_offset_a_mm=da,
                       specimen_offset_b_mm=6.0 + db), replace(FRAME, panel_shift_b_mm=shift))


@pytest.mark.parametrize(("spec", "frame"), [(SPEC, FRAME), *layouts()])
def test_layouts(spec, frame):
    b = Built(spec, frame)
    asm, xyz = b.asm, b.xyz
    assert b.mesh.ok, [c for c in b.mesh.checks if not c.passed]
    if spec is SPEC:
        assert sum(element_estimate(frame, spec).values()) == pytest.approx(b.mesh.quality.n_elements, rel=0.1)
    assert b.mesh.quality.min_scaled_jacobian > 0.5 and b.mesh.quality.max_aspect_ratio <= 20.0

    # 파트마다 배치의 상자를 꽉 채운다(처음 겹침 없음은 상자가 맞닿기만 하는 것으로 정해진다)
    for name, box in zip(("support_left", "support_right", "jig_plate", "panel", "tape"),
                         (*asm.supports, asm.plate, asm.panel, asm.tape_outer)):
        assert np.allclose(b.box(name), box, atol=1e-9), name

    # 테이프는 두께(b) 방향 1요소이고 절점을 모두 두 판과 나눠 쓴다. 1 ~ 4번 = 창판 쪽
    tape = b.part["tape"]
    front, back = np.unique(tape[:, :4]), np.unique(tape[:, 4:])
    assert np.isin(front, b.part["panel"]).all() and np.isin(back, b.part["jig_plate"]).all()
    assert np.allclose(xyz[front, 2], -1.5) and np.allclose(xyz[back, 2], -1.6)

    # 접촉 면은 바깥을 향하고 넓이가 맞다
    hole = asm.spec.jig_plate.opening
    if hole.shape == "circle":
        n = np.unique(b.face["plate_front"])
        d = xyz[n][:, [1, 0]] - asm.hole_center
        count = np.count_nonzero(np.abs(np.hypot(*d.T) - 7.5) < 1e-7)
        assert count >= 24
        open_area = math.pi * 7.5 ** 2
    else:
        open_area = 15.0 * 12.0
    seat = 2.0 * 12.5 * 34.5 if spec.jig_plate.offset_a_mm == 0.0 else None
    for name, axis, sign, area, rel in (
            ("support_bottom", 0, -1, 900.0, 1e-9), ("support_front", 2, 1, 1110.0, 1e-9), ("panel_edge", 0, 1, 105.0, 1e-9),
            ("panel_back", 2, -1, 1225.0, 1e-9), ("plate_front", 2, 1, 60.0 * 37.0 - open_area, 1e-3),
            ("plate_seat", 2, -1, seat, 0.05)):
        got = b.area(name)
        assert sign * got[axis] > 0 and np.abs(np.delete(got, axis)).max() < 1e-9, name
        assert area is None or sign * got[axis] == pytest.approx(area, rel=rel), name
    edge = xyz[b.face["panel_edge"]]
    assert np.allclose(edge[..., 0], asm.panel[1][0]) and np.isin(b.face["panel_edge"], b.part["panel"]).all()

    # 팁은 창판 두께의 가운데 위에서 처음 틈만큼 떨어져 있다. 끝에 R이 있으면 끝점이 먼저 닿는다
    tip = xyz[np.unique(b.face["tip_front"])]
    first = tip[np.argmin(tip[:, 0])]
    assert tip[:, 0].min() - asm.panel[1][0] == pytest.approx(0.01)
    if spec.tip.cap_radius_mm is not None:
        assert first[1:] == pytest.approx([asm.tip.center_a, 0.0], abs=1e-9)
        assert np.count_nonzero(tip[:, 0] < first[0] + 1e-9) == 1


def test_a_rounded_tip_keeps_the_rest_of_the_model():
    """끝 R은 팁의 앞면만 바꾼다: 가장자리는 R이 정하는 만큼 올라가고, 창판 두께의 앞뒤 모서리는 끝점보다 그만큼 늦게 닿는다."""
    flat, spec = DEFAULT, replace(SPEC, tip=replace(SPEC.tip, cap_radius_mm=50.0))
    b = Built(spec)
    others = [n for n in b.part if n != "tip"]
    assert all(np.array_equal(b.part[n], flat.part[n]) for n in others)
    front = b.xyz[np.unique(b.face["tip_front"])]
    rho = np.hypot(front[:, 1], front[:, 2])
    assert front[:, 0] == pytest.approx(50.01 + 50.0 - np.sqrt(2500.0 - rho ** 2))
    assert front[:, 0].max() - 50.01 == pytest.approx(50.0 - math.sqrt(2400.0))
    assert b.box("tip")[1][0] == pytest.approx(70.01) and b.mesh.ok
    sharp = Built(replace(SPEC, tip=replace(SPEC.tip, cap_radius_mm=12.0)))
    assert sharp.mesh.ok and len(sharp.part["tip"]) == tip_mesh_plan(20.0, 20.0, 12.0, SPEC.mesh.tip_spec()).elements


def test_the_specimen_is_the_same_as_in_the_normal_test():
    """같은 시편(벗어난 거리 0)의 테이프 넓이와 부피는 노멀 메쉬와 같다."""
    parts, config = rig()
    fixed, frame = fixed_parts(parts, config), replace(FRAME, panel_shift_b_mm=0.0)
    normal = default_spec()
    normal = replace(normal, jig_plate=replace(normal.jig_plate, opening=Opening("circle", 15.0)),
                     tip=replace(normal.tip, diameter_mm=10.0))
    asm = dupont_geometry.build_assembly(config, fixed, frame, normal)
    mesh, _ids = dupont_mesh.mesh_dupont(asm, IdPlan(), (), fixed)
    xyz, part, _faces, _points = canonical("-x", asm.origin, mesh)
    b = Built(frame=frame)
    for name, want in (("tape", 16.8), ("panel", 3675.0)):
        got, lying = (_hex_volumes(x, el[name]) for x, el in ((b.xyz, b.part), (xyz, part)))
        assert got.min() > 0 and got.sum() == pytest.approx(lying.sum(), rel=1e-9) == pytest.approx(want, rel=1e-9)
    assert _hex_volumes(b.xyz, b.part["jig_plate"]).sum() / 5.0 == pytest.approx(
        60.0 * 37.0 - math.pi * 7.5 ** 2, rel=1e-3)


def test_history_nodes_and_numbers():
    b = DEFAULT
    assert b.xyz[b.points["tip_history"]] == pytest.approx(np.array([[70.01, 0.0, 0.0]]))
    panel, plate = b.points["tape_pairs"].reshape(-1, 2).T
    assert np.isin(panel, b.part["panel"]).all() and np.isin(plate, b.part["jig_plate"]).all()
    assert np.allclose(b.xyz[panel] - b.xyz[plate], [0.0, 0.0, 0.1])
    assert np.allclose(b.xyz[panel][:, [1, 0]], [(-10.5, 27.5), (10.5, 27.5), (0.0, 17.0), (0.0, 38.0)], atol=0.75)
    edge = next(s for s in b.mesh.segment_sets if s.name == "panel_edge")
    sets = [s.set_id - b.ids.set for s in (*b.mesh.segment_sets, *b.mesh.node_sets)]
    assert edge.set_id == b.ids.set + SET_PANEL_EDGE == b.ids.set + max(sets) and len(set(sets)) == len(sets)
    moved = Built(use=[IdUse("set", edge.set_id, edge.set_id, 1, (edge.set_id,))])                  # 새 세트의 번호도 겹침을 본다
    assert moved.ids.set != b.ids.set and moved.mesh.ok


def test_other_axis_gives_the_same_shape():
    other = Built(axis="+z")
    assert other.mesh.ok and np.allclose(other.xyz, DEFAULT.xyz, atol=1e-9)
    assert np.array_equal(other.mesh.elements, DEFAULT.mesh.elements)
    assert Built().mesh.fingerprint() == DEFAULT.mesh.fingerprint()


def test_a_support_behind_the_hole_is_tied_there_too():
    """받침이 구멍 고리 뒤까지 들어오면 고리의 면도 받침에 붙인다."""
    b = Built(replace(SPEC, supports=replace(SPEC.supports, span_mm=33.0, width_mm=20.0)))         # 안쪽 a = 6.5, 구멍 7.5
    assert b.mesh.ok
    p = b.xyz[b.face["plate_seat"]]
    near = np.abs(p[:, :, 1]).min(axis=1) < 9.0
    assert near.any() and np.allclose(p[..., 2], -6.6)
    d = np.hypot(p[near][:, :, 1], p[near][:, :, 0] - 27.5)
    assert d.min() == pytest.approx(7.5, abs=1e-6)


@pytest.mark.parametrize("hole", [SPEC.jig_plate.opening, Opening("rect", size_a_mm=15.0, size_b_mm=12.0, offset_b_mm=6.5)])
@pytest.mark.parametrize(("offset", "support_size", "least"), [(2.5, 2.0, 34.5), (0.0, 2.0, 33.5), (2.5, 7.0, 28.0), (0.0, 18.0, 17.0)])
def test_the_plate_is_not_tied_to_the_row_on_the_stage(hole, offset, support_size, least):
    """받침의 첫 요소 줄은 스테이지에 묶인 절점을 쓴다. 지그 판 뒷면의 절점이 그 줄에 붙으면 붙임이 이어진다."""
    b = Built(replace(SPEC, jig_plate=replace(SPEC.jig_plate, opening=hole, offset_b_mm=offset),
                      mesh=replace(SPEC.mesh, support_size_mm=support_size)))
    front = b.xyz[b.face["support_front"]]
    held_down = np.isin(b.face["support_front"], b.face["support_bottom"]).any(axis=1)
    row = front[held_down][..., 0].max()
    seat = b.xyz[b.face["plate_seat"]]
    assert b.mesh.ok and seat[..., 0].min() >= row - 1e-9
    assert -b.area("plate_seat")[2] >= 2.0 * 12.5 * least and seat[..., 0].max() >= 37.0 - 1e-9
    if offset == 2.5 and support_size == 2.0:
        assert seat[..., 0].min() == pytest.approx(2.5)                                           # 첫 줄 위의 판은 다 붙는다


def test_the_ring_behind_a_low_hole_is_not_tied_to_that_row_either():
    low = replace(SPEC, supports=replace(SPEC.supports, span_mm=33.0, width_mm=20.0), jig_plate=replace(
        SPEC.jig_plate, offset_b_mm=0.0, opening=Opening("circle", 15.0, offset_b_mm=-6.5)), specimen_offset_b_mm=-6.5,
        mesh=replace(SPEC.mesh, support_size_mm=7.0))
    b = Built(low, replace(FRAME, panel_b_mm=60.0, panel_shift_b_mm=18.4))
    assert b.xyz[b.face["plate_seat"]][..., 0].min() >= 37.0 / 6.0 - 1e-9


def test_a_thin_element_says_where_it_is():
    b = Built(frame=replace(FRAME, panel_shift_b_mm=5.97))                                          # 창판과 테이프 아랫변이 0.03 mm
    (bad,) = [c for c in b.mesh.checks if not c.passed]
    assert bad.name == "aspect_ratio" and "높이 15.98" in bad.detail and "더 떼거나 같은 선에" in bad.detail
