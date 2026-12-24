"""테이프 고속 시험의 메쉬와 검사(계약 stage28-tape-impact §6). 치수는 일반 예시값이다."""
from __future__ import annotations

import math
from dataclasses import replace
from itertools import product

import numpy as np
import pytest
from chit_q2_helpers import fixed_parts, rig

from ap_pkg_matfit.domain.chit_spec import IdPlan
from ap_pkg_matfit.domain.dupont_geometry import build_assembly
from ap_pkg_matfit.domain.dupont_mesh import N_SETS, PARTS, element_estimate, mesh_dupont
from ap_pkg_matfit.domain.dupont_spec import default_spec
from ap_pkg_matfit.domain.mesh import _EDGES, aspect_ratios
from ap_pkg_matfit.domain.opening import Opening
from ap_pkg_matfit.domain.rig import Bbox, IdUse, RigPart, to_canonical
from ap_pkg_matfit.domain.rig_blocks import _hex_volumes, part_volume
from ap_pkg_matfit.domain.tape_frame import new_frame

FRAME, SPEC = new_frame(), default_spec()
CIRCLE, RECT = Opening("circle", 25.0), Opening("rect", size_a_mm=25.0, size_b_mm=25.0)


def with_opening(opening, spec=SPEC, **plate):
    return replace(spec, jig_plate=replace(spec.jig_plate, opening=opening, **plate))


class Built:
    """메쉬와 정준 좌표(n, a, b), 0부터 센 요소·면."""

    def __init__(self, spec=SPEC, frame=FRAME, ids=IdPlan(), use=(), axis="-x", extra=()):
        parts, config = rig(axis)
        fixed = (*fixed_parts(parts, config), *extra)
        self.asm = build_assembly(config, fixed, frame, spec)
        self.mesh, self.ids = mesh_dupont(self.asm, ids, use, fixed)
        self.xyz = to_canonical(axis, self.asm.origin, self.mesh.nodes)
        base = self.mesh.node_ids[0]
        self.part = {p.name: self.mesh.elements[self.mesh.element_part_ids == p.part_id] - base
                     for p in self.mesh.parts}
        self.face = {s.name: s.segments - base for s in self.mesh.segment_sets}
        self.points = {s.name: s.node_ids - base for s in self.mesh.node_sets}

    def check(self, name):
        return next(c for c in self.mesh.checks if c.name == name)

    def areas(self, name):
        """면마다의 넓이 벡터(바깥 법선의 n 성분)."""
        p = self.xyz[self.face[name]]
        return 0.5 * np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1])[:, 0]


DEFAULT = Built()


@pytest.mark.parametrize(("spec", "want"), [
    (SPEC, {"support_left": 1200, "support_right": 1200, "jig_plate": 6672, "panel": 2700, "tape": 384, "tip": 11264}),
    (with_opening(RECT), {"support_left": 1200, "support_right": 1200, "jig_plate": 6336, "panel": 2883, "tape": 400,
                          "tip": 11264})])
def test_default_element_counts(spec, want):
    b = DEFAULT if spec is SPEC else Built(spec)
    assert {k: len(v) for k, v in b.part.items()} == want and list(want) == [name for name, _role in PARTS]
    assert b.mesh.quality.n_elements == sum(want.values()) and b.mesh.ok
    assert sum(element_estimate(FRAME, spec).values()) == pytest.approx(sum(want.values()), rel=0.1)
    if spec is SPEC:
        assert b.mesh.quality.n_nodes == 29161


def layouts():
    """원·사각 × 구멍 위치 × 시편 위치 × 지그 판 위치 24가지. 시편을 멀리 옮기면 구멍도 함께 옮기고 받침을 벌린다."""
    for hole, (ha, hb), (sa, sb), pa in product((CIRCLE, RECT), ((0.0, 0.0), (1.0, -0.5)),
                                                ((0.0, 0.0), (1.0, 1.0), (4.0, -3.0)), (0.0, 0.5)):
        far = sa > 1.0
        opening = replace(hole, offset_a_mm=ha + far * sa, offset_b_mm=hb + far * sb)
        spec = with_opening(opening, offset_a_mm=pa)
        yield replace(spec, specimen_offset_a_mm=sa, specimen_offset_b_mm=sb,
                      supports=replace(spec.supports, span_mm=58.0 if far else 50.0))


@pytest.mark.parametrize("spec", list(layouts()))
def test_layouts(spec):
    b = Built(spec)
    asm, xyz, q = b.asm, b.xyz, b.mesh.quality
    assert b.mesh.ok, [c for c in b.mesh.checks if not c.passed]
    assert q.min_scaled_jacobian > 0.5 and q.max_aspect_ratio <= 20.0
    metal = xyz[np.concatenate([b.part["jig_plate"], b.part["panel"]])]
    assert np.linalg.norm(metal[:, _EDGES[:, 0]] - metal[:, _EDGES[:, 1]], axis=2).min() >= 0.5 - 1e-9

    # 테이프는 두께 방향 1요소이고 위아래 절점을 모두 지그 판·창판과 나눠 쓴다
    tape = b.part["tape"]
    low, high = np.unique(tape[:, :4]), np.unique(tape[:, 4:])
    assert np.isin(low, b.part["panel"]).all() and np.isin(high, b.part["jig_plate"]).all()
    assert len(low) == len(high) == len(np.intersect1d(low, b.part["panel"])) and len(np.intersect1d(low, high)) == 0
    assert np.allclose(xyz[low, 0], 14.9) and np.allclose(xyz[high, 0], 15.0)
    assert not np.isin(b.part["panel"], b.part["jig_plate"]).any()

    # 부피와 테이프 넓이. 원형 구멍은 원 위의 절점이 만드는 다각형이다
    opening = spec.jig_plate.opening
    hole = 625.0
    if opening.shape == "circle":
        d = xyz[np.unique(b.face["plate_bottom"]), 1:] - asm.hole_center
        d = d[np.abs(np.hypot(*d.T) - 12.5) < 1e-7]
        d = d[np.argsort(np.arctan2(d[:, 1], d[:, 0]))]
        hole = 0.5 * np.sum(d[:, 0] * np.roll(d[:, 1], -1) - np.roll(d[:, 0], -1) * d[:, 1])
        assert hole == pytest.approx(math.pi * 12.5 ** 2, rel=2e-3)
    volume = {k: _hex_volumes(xyz, v).sum() for k, v in b.part.items()}
    assert volume["tape"] / 0.1 == pytest.approx(248.0, rel=1e-9) and volume["panel"] == pytest.approx(3675.0, rel=1e-9)
    assert volume["jig_plate"] == pytest.approx((3600.0 - hole) * 5.0, rel=1e-9)

    # 접촉 면: 바깥을 향하고 넓이가 맞다. 자리(seat)는 받침 윗면을 빠짐없이 덮는다
    for name, sign, area in (("support_bottom", -1, 1200.0), ("support_top", 1, 1200.0), ("panel_top", 1, 1225.0),
                             ("plate_bottom", -1, 3600.0 - hole), ("plate_seat", -1, None)):
        got = sign * b.areas(name)
        assert (got > 0).all(), name
        assert area is None or got.sum() == pytest.approx(area, rel=1e-9), name
    front = xyz[b.face["tip_front"]]
    assert np.allclose(front[..., 0], 14.91) and (b.areas("tip_front") < 0).all()
    seat = xyz[b.face["plate_seat"]][:, :, 1]
    for lo, hi in asm.supports:
        side = seat[(seat.mean(axis=1) > lo[1] - 1.5) & (seat.mean(axis=1) < hi[1] + 1.5)]
        assert side.min() <= max(lo[1], asm.plate[0][1]) + 1e-9 and side.max() >= min(hi[1], asm.plate[1][1]) - 1e-9
        assert (side.min(axis=1) < hi[1]).all() and (side.max(axis=1) > lo[1]).all()


def test_history_nodes():
    """팁은 뒷면 가운데 절점 하나, 테이프는 네 띠의 가운데에서 위아래로 마주 보는 네 쌍."""
    b = DEFAULT
    assert b.xyz[b.points["tip_history"]] == pytest.approx(np.array([[34.91, 0.0, 0.0]]))
    panel, plate = b.points["tape_pairs"].reshape(-1, 2).T
    assert np.isin(panel, b.part["panel"]).all() and np.isin(plate, b.part["jig_plate"]).all()
    assert np.allclose(b.xyz[plate] - b.xyz[panel], [0.1, 0.0, 0.0])
    assert np.allclose(b.xyz[panel, 1:], [(-15.5, 0.0), (15.5, 0.0), (0.0, -15.5), (0.0, 15.5)], atol=0.75)


def test_ids_order_and_repeat():
    """파트·절점·요소는 PARTS 순서의 연속 번호이고, 시험기 번호와 겹치면 옮긴다. 같은 입력은 같은 지문이다."""
    b = DEFAULT
    assert [p.part_id - b.ids.part for p in b.mesh.parts] == list(range(6))
    assert (np.diff(b.mesh.element_part_ids) >= 0).all()
    own = [v.min() for k, v in b.part.items() if k != "tape"]                # 테이프의 절점은 두 판의 것이다
    assert own == sorted(own)
    sets = [s.set_id - b.ids.set for s in (*b.mesh.segment_sets, *b.mesh.node_sets)]
    assert sets == sorted(set(sets)) and sets[-1] < N_SETS
    assert Built().mesh.fingerprint() == b.mesh.fingerprint()
    moved = Built(use=[IdUse("part", b.ids.part + 5, b.ids.part + 5, 1, (b.ids.part + 5,))])
    assert moved.ids == replace(b.ids, part=10_000_001) and moved.mesh.ok
    assert moved.mesh.parts[0].part_id == 10_000_001
    assert part_volume(b.mesh, b.mesh.parts[2].part_id) == pytest.approx(5.0 * -b.areas("plate_bottom").sum())


def test_other_axis_gives_the_same_shape():
    other = Built(axis="+z")
    assert other.mesh.ok and np.allclose(other.xyz, DEFAULT.xyz, atol=1e-9)
    assert np.array_equal(other.mesh.elements, DEFAULT.mesh.elements)


def test_support_edge_close_to_another_line_is_skipped():
    """받침 안쪽 모서리가 창판 변에서 0.3 mm면 격자선으로 넣지 않는다(얇은 요소 방지). 1 mm면 넣는다."""
    for span, line in ((45.6, False), (47.0, True)):
        b = Built(replace(SPEC, supports=replace(SPEC.supports, span_mm=span)))
        lines = b.xyz[np.unique(b.part["jig_plate"]), 1]
        assert b.mesh.ok and bool((np.abs(lines - (span - 10.0) / 2.0) < 1e-9).any()) == line


def test_finer_tape_and_layers():
    spec = replace(SPEC, mesh=replace(SPEC.mesh, tape_width_elements=8, plate_layers=4, panel_layers=2))
    b = Built(spec)
    assert b.mesh.ok and len(np.unique(b.xyz[np.unique(b.part["jig_plate"]), 0].round(9))) == 5
    across = b.xyz[b.part["tape"]][:, :4, 1]
    assert np.ptp(across, axis=1).min() == pytest.approx(0.25)


def test_failed_checks_say_what_to_change():
    flat = Built(with_opening(CIRCLE, thickness_mm=0.15)).check("aspect_ratio")
    assert not flat.passed and flat.detail.startswith("지그 판에") and "두께 방향 요소 수" in flat.detail
    close = Built(frame=replace(FRAME, panel_a_mm=33.08)).check("aspect_ratio")       # 창판과 테이프의 변이 0.04 mm 떨어짐
    assert not close.passed and "a -16.52" in close.detail and "더 떼거나 같은 선에" in close.detail
    assert aspect_ratios(DEFAULT.xyz, DEFAULT.part["tape"]).max() > DEFAULT.check("aspect_ratio").value     # 테이프는 뺀다
    wall = RigPart(77, "WALL", 1, 77, 0, 0, (), Bbox((-10.0, 40.0, 30.0), (0.0, 80.0, 60.0)), "header")
    hit = Built(extra=(wall,)).check("rig_clearance")
    assert not hit.passed and "support_right/77" in hit.detail
