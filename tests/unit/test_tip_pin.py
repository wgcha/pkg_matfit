"""돌출 핀형 충격체 팁(계약 stage8-chit §7): 몸통 원통의 충격면 가운데에 가는 원기둥이 튀어나온 형상. 치수는 예시값이다."""
from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest
from chit_block_helpers import COMBOS, mesh_for, sim_case, spec_for, standin_bundle, tower
from chit_q2_helpers import fixed_parts, package

from ap_pkg_matfit.application import method_fields as mf
from ap_pkg_matfit.application.tape_impact_recipes import TapeImpactMethod
from ap_pkg_matfit.domain import dupont_geometry, dupont_spec
from ap_pkg_matfit.domain.chit_diagnose import diagnose
from ap_pkg_matfit.domain.chit_geometry import (
    NEW_DRAFT_MESH, apex_terms, build_assembly, contact_block, pin_faults, tip_rise, tip_sag, validate_chit,
)
from ap_pkg_matfit.domain.chit_mesh import _cyl_depth, element_estimate, mesh_chit
from ap_pkg_matfit.domain.chit_spec import ChitMeshSpec, IdPlan, RigMethod, TipPart, TipSpec
from ap_pkg_matfit.domain.geometry import Block, Layer, PackageSpec
from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.mesh import aspect_ratios, scaled_jacobians
from ap_pkg_matfit.domain.rig import to_canonical
from ap_pkg_matfit.domain.specimens import ImpactorSpec
from ap_pkg_matfit.domain.tape_frame import new_frame
from ap_pkg_matfit.domain.tip_pin import pin_block, pin_mesh_plan
from ap_pkg_matfit.infrastructure.solvers.lsdyna import chit_deck
from ap_pkg_matfit.infrastructure.solvers.mock import _deck_payload, _respond
from ap_pkg_matfit.ui.chit_model import tip_volume_mm3

AL = ImpactorSpec("aluminum")
PIN = {"pin_diameter_mm": 4.0, "pin_length_mm": 8.0, "cap_radius_mm": 2.5}
FINE = dataclasses.replace(NEW_DRAFT_MESH, tip_cap_size_mm=0.4, tip_cap_angle_deg=6.0)     # 화면이 채우는 값과 같은 방식
_FACES = np.array([[0, 3, 2, 1], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]])


def _tip(d=16.0, length=40.0, cap: float | None = 2.5, pin_d=4.0, pin_l=8.0) -> TipPart:
    return TipPart(1.0, 0.5, -0.25, d, length, cap, pin_d, pin_l)


def _volume(pts: np.ndarray, quads: np.ndarray) -> float:
    """닫힌 바깥면(바깥 법선)의 부피(발산 정리)."""
    a, b, c, d = (pts[quads[:, k]] for k in range(4))
    return float((np.einsum("ij,ij->i", a, np.cross(b, c)) + np.einsum("ij,ij->i", a, np.cross(c, d))).sum() / 6.0)


# ---------------------------------------------------------------- 저장 값

def test_a_cylinder_is_saved_as_before():
    """핀이 없으면 저장 글에 새 칸이 없다: 예전 시험 레시피의 해시와 확정이 그대로다."""
    names = {"pin_diameter_mm", "pin_length_mm", "pin_diameter", "pin_length"}
    old = TipSpec(20.0, 60.0, 100.0, AL)
    assert not names & set(to_jsonable(old)) and not names & set(to_jsonable(TipPart(0.0, 0.0, 0.0, 20.0, 60.0, 100.0)))
    new = to_jsonable(dataclasses.replace(old, **PIN))
    assert (new["pin_diameter_mm"], new["pin_length_mm"]) == (4.0, 8.0)


# ---------------------------------------------------------------- 치수 검사

@pytest.mark.parametrize(("change", "field", "text"), [
    ({"pin_diameter_mm": 0.0}, "pin_diameter_mm", "모두 넣고"), ({"pin_length_mm": 0.0}, "pin_length_mm", "모두 넣고"),
    ({"pin_diameter_mm": -1.0}, "pin_diameter_mm", "0(돌출 없음) 이상"),
    ({"pin_length_mm": float("nan")}, "pin_length_mm", "0(돌출 없음) 이상"),
    ({"pin_diameter_mm": 16.0, "cap_radius_mm": 9.0}, "pin_diameter_mm", "몸통 지름 16 mm보다 작아야"),
    ({"pin_length_mm": 40.0}, "pin_length_mm", "전체 길이 40 mm보다 짧아야"),
    ({"cap_radius_mm": 1.9}, "cap_radius_mm", "핀 반지름 2 mm 이상"),
    ({"cap_radius_mm": 2.0, "pin_length_mm": 2.0}, "pin_length_mm", "곡면의 높이 2 mm보다 길어야")])
def test_wrong_pin_sizes_name_the_field(change, field, text):
    tip = dataclasses.replace(TipSpec(16.0, 40.0, None, AL), **{**PIN, **change})
    [(at, message)] = pin_faults(tip)
    assert at == field and text in message
    _parts, _cfg, spec = spec_for("compression", "front")
    found = validate_chit(dataclasses.replace(spec, tip=tip), package())
    assert [(i.path, i.message) for i in found if i.severity == "error"] == [(f"chit.tip.{field}", message)]


def test_the_end_radius_belongs_to_the_pin():
    """원통형은 R ≥ 몸통 반지름, 핀형은 R ≥ 핀 반지름(같으면 반구)."""
    _parts, _cfg, spec = spec_for("compression", "front", tip=PIN)
    assert not [i for i in validate_chit(spec, package()) if i.severity == "error"]
    ball = dataclasses.replace(spec, tip=dataclasses.replace(spec.tip, cap_radius_mm=2.0))
    assert not [i for i in validate_chit(ball, package()) if i.severity == "error"]
    plain = dataclasses.replace(spec, tip=dataclasses.replace(spec.tip, pin_diameter_mm=0.0, pin_length_mm=0.0))
    assert [i.path for i in validate_chit(plain, package())] == ["chit.tip.cap_radius_mm"]


# ---------------------------------------------------------------- 메쉬

SHAPES = [
    pytest.param(_tip(), FINE, id="round"), pytest.param(_tip(cap=2.0), FINE, id="ball"),
    pytest.param(_tip(cap=None), FINE, id="flat"),
    pytest.param(_tip(cap=0.5, pin_d=1.0, pin_l=3.0), dataclasses.replace(FINE, tip_cap_size_mm=0.1), id="needle"),
    pytest.param(_tip(cap=10.0, pin_d=14.0), dataclasses.replace(FINE, tip_cap_size_mm=1.4), id="wide"),
    pytest.param(_tip(length=9.0), FINE, id="thin-body"), pytest.param(_tip(pin_l=2.2, cap=2.0), FINE, id="short-pin"),
    pytest.param(_tip(), ChitMeshSpec(), id="old-mesh"),
]


@pytest.mark.parametrize(("tip", "spec"), SHAPES)
def test_pin_mesh_is_one_sound_body(tip, spec):
    pts, hexa, back, contact = pin_block(tip, spec)
    plan = pin_mesh_plan(tip, spec)
    assert len(hexa) == plan.elements and np.array_equal(np.unique(hexa), np.arange(len(pts)))
    assert scaled_jacobians(pts, hexa).min() >= spec.min_scaled_jacobian
    assert aspect_ratios(pts, hexa).max() <= spec.max_aspect_ratio
    # 핀과 몸통이 절점을 공유하는 한 덩어리: 겹친 절점이 없고, 면은 한 요소(바깥면)나 두 요소(안쪽)의 것이다
    assert len(np.unique(np.round(pts, 9), axis=0)) == len(pts)
    faces = hexa[:, _FACES].reshape(-1, 4)
    _u, first, count = np.unique(np.sort(faces, axis=1), axis=0, return_index=True, return_counts=True)
    assert set(count.tolist()) == {1, 2}
    outer = faces[first[count == 1]]
    r, body = tip.pin_diameter / 2.0, tip.diameter / 2.0
    want = tip_volume_mm3(tip.diameter, tip.length, tip.cap_radius or 0.0, tip.pin_diameter, tip.pin_length)
    assert _volume(pts, outer) == pytest.approx(want, rel=0.03)                 # 둘레를 각지게 나눈 만큼만 작다
    # 접촉면 = 핀 끝 + 핀 옆면 + 몸통 앞면, 모두 바깥을 본다(바깥면과 같은 방향)
    key = {tuple(sorted(q)): q for q in outer.tolist()}
    for q in contact.tolist():
        o = key[tuple(sorted(q))]
        assert q in [o[k:] + o[:k] for k in range(4)]
    n, rho = pts[:, 0] - tip.apex_n, np.hypot(pts[:, 1] - tip.center_a, pts[:, 2] - tip.center_b)
    fn, frho = n[contact], rho[contact]
    off = fn if tip.cap_radius is None else np.hypot(frho, tip.cap_radius - fn) - tip.cap_radius      # 끝 구면에서 벗어난 거리
    end = (np.abs(off) < 1e-9).all(axis=1) & (frho <= r + 1e-9).all(axis=1) & (fn < tip.pin_length - 1e-9).all(axis=1)
    side = (np.abs(frho - r) < 1e-9).all(axis=1) & ~end
    shoulder = (np.abs(fn - tip.pin_length) < 1e-9).all(axis=1)
    assert (end.astype(int) + side + shoulder == 1).all() and end.any() and side.any() and shoulder.any()
    area = np.linalg.norm(np.cross(pts[contact[:, 2]] - pts[contact[:, 0]], pts[contact[:, 3]] - pts[contact[:, 1]]), axis=1) / 2.0
    assert area[shoulder].sum() == pytest.approx(math.pi * (body ** 2 - r ** 2), rel=0.05)
    assert n.min() == pytest.approx(0.0, abs=1e-12) and n.max() == pytest.approx(tip.length)
    assert pts[back] == pytest.approx((tip.apex_n + tip.length, tip.center_a, tip.center_b))


def test_a_thin_pin_does_not_blow_up_the_mesh():
    """가는 핀의 잔 분할이 몸통 전체로 이어지지 않고 깊이에 따라 퍼진다."""
    tip = _tip(cap=2.5)
    plan = pin_mesh_plan(tip, FINE)
    body = np.array(plan.body_radii)
    assert (np.diff(body, axis=1) > 0).all() and np.allclose(body[:, -1], 8.0)
    assert body[0, 0] == 2.0 and body[-1, 0] > 2.0                             # 핀 고리가 몸통 안에서 벌어진다
    assert np.diff(plan.body_planes).max() <= FINE.tip_axial_size_mm + 1e-9 and plan.elements < 30_000


@pytest.mark.parametrize(("load", "side"), COMBOS)
def test_the_assembled_model_passes_every_check(load, side):
    parts, cfg, spec = spec_for(load, side, tip=PIN, mesh=FINE)
    fixed = fixed_parts(parts, cfg)
    asm = build_assembly(cfg, fixed, spec, package())
    tip = asm.tip
    assert (tip.pin_diameter, tip.pin_length, tip.cap_radius) == (4.0, 8.0, 2.5)
    mesh, _ids = mesh_chit(asm, spec.mesh, IdPlan(), (), fixed, package=package())
    assert mesh.ok, [c for c in mesh.checks if not c.passed]
    part = next(p for p in mesh.parts if p.name == "tip")
    elements = mesh.elements[mesh.element_part_ids == part.part_id]
    plan = pin_mesh_plan(tip, spec.mesh)
    assert len(elements) == plan.elements == element_estimate(asm, spec.mesh)["tip_axial_size_mm"]
    canon = to_canonical(asm.axis, asm.origin, mesh.nodes)
    at = {int(k): i for i, k in enumerate(mesh.node_ids)}
    front = np.array([[at[int(x)] for x in seg] for s in mesh.segment_sets if s.name == "tip_front" for seg in s.segments])
    assert canon[front][..., 0].min() == pytest.approx(tip.apex_n) and canon[front][..., 0].max() == pytest.approx(tip.apex_n + 8.0)


# ---------------------------------------------------------------- 놓이는 높이·겹침

def test_height_along_the_radius():
    pin = (4.0, 8.0)
    assert tip_rise(1.0, 2.5, pin) == tip_sag(1.0, 2.5) and tip_rise(2.0, 2.5, pin) == tip_sag(2.0, 2.5)
    assert tip_rise(2.1, 2.5, pin) == 8.0 and tip_rise(3.0, 100.0) == tip_sag(3.0, 100.0)


def test_the_body_can_meet_a_neighbour_block_first():
    """핀이 낮은 블록을 때릴 때 돌출 길이가 옆 블록의 단차보다 짧으면 몸통 앞면이 옆 블록에 먼저 닿는다."""
    pkg = tower(4.0, 0.0)                                                      # 윗블록 a 1 ~ 7, 단차 0.35
    def assembled(length):
        parts, cfg, spec = spec_for("compression", "front",
                                    tip={**PIN, "cap_radius_mm": None, "pin_length_mm": length, "offset_a_mm": -4.0})
        return build_assembly(cfg, fixed_parts(parts, cfg), spec, pkg), spec
    asm, spec = assembled(8.0)
    low, high = max(asm.blocks[0].layer_n), max(asm.blocks[1].layer_n)
    assert high - low == pytest.approx(0.35)
    assert asm.tip.apex_n == pytest.approx(low + spec.tip.initial_gap_mm)       # 핀이 아랫블록에
    assert len(apex_terms(asm.blocks, asm.tip.center_a, asm.tip.center_b, asm.tip.diameter, None, (4.0, 8.0))) == 2
    asm, spec = assembled(0.2)
    assert asm.tip.apex_n == pytest.approx(high - 0.2 + spec.tip.initial_gap_mm)   # 몸통이 윗블록에


@pytest.mark.parametrize(("load", "side"), COMBOS)
def test_a_pin_on_an_overmolded_package(load, side):
    """오버몰드(단계 34)와 함께 쓴다: 다이 윗면이 드러난 PKG도 메쉬 검사를 통과하고, 전면에서는 핀이 덮는 다이가 접촉 블록이다."""
    pkg = PackageSpec("pkg_pop", 14.0, 14.0, (
        Layer("sub", 0.2, "die"), Layer("die", 0.2, "die", block=1), Layer("mold", 0.2, "emc", block=2)),
        blocks=(Block("sub", 14.0, 14.0), Block("die", 6.0, 5.0, 0), Block("mold", 10.0, 9.0, 0, overmold=True)))
    mesh, _ids, asm, _spec = mesh_for(pkg, load, side, tip=PIN, mesh=FINE)
    assert mesh.ok, [c for c in mesh.checks if not c.passed]
    t = asm.tip
    best = contact_block(asm.blocks, t.center_a, t.center_b, t.diameter, t.cap_radius, (t.pin_diameter, t.pin_length))
    assert best is not None and (side == "rear" or best[0] == 1)


def test_overlap_uses_both_cylinders():
    parts, cfg, spec = spec_for("compression", "front", tip=PIN)
    asm = build_assembly(cfg, fixed_parts(parts, cfg), spec, package())
    t = asm.tip

    def depth(n0, n1, a0, a1):
        return _cyl_depth(asm, np.array([t.apex_n + n0, t.center_a + a0, t.center_b - 1.0]),
                          np.array([t.apex_n + n1, t.center_a + a1, t.center_b + 1.0]))
    assert depth(1.0, 7.0, 3.0, 5.0) < 0.0                                     # 핀 옆 빈 자리: 안 겹친다
    assert depth(1.0, 7.0, 1.0, 5.0) > 0.0 and depth(7.0, 9.0, 3.0, 5.0) == pytest.approx(1.0)


# ---------------------------------------------------------------- 솔버 입력·가상 솔버

def test_deck_carries_the_pin():
    from ap_pkg_matfit.infrastructure.solvers.lsdyna.keyword_reader import read_rig
    b = standin_bundle(package(length=6.0, width=6.0), "compression", "front", tip={**PIN, "cap_radius_mm": None})
    assert b.mesh.ok
    text = chit_deck.model_text(b.recipe, b.mesh, ((("die", b.recipe.ids.mid), ("emc", b.recipe.ids.mid + 1))))
    part = next(p for p in b.mesh.parts if p.name == "tip")
    seen = next(p for p in read_rig(text.encode("utf-8"), "model.k").model.parts if p.pid == part.part_id)
    size = np.subtract(seen.bbox.hi, seen.bbox.lo)
    assert size == pytest.approx((60.0, 20.0, 20.0), abs=0.01)                  # 전체 길이에 핀이 들어 있다


def test_mock_contact_is_softer_with_a_sharper_end():
    def peak(**tip):
        b = standin_bundle(package(length=6.0, width=6.0), "compression", "front", tip=tip)
        d = to_jsonable(_deck_payload(sim_case(b), b.recipe))
        return max(next(y for name, _u, _x, y in _respond(d).curves if name == "force_time"))
    assert peak(**{**PIN, "cap_radius_mm": None}) < peak(cap_radius_mm=None)


# ---------------------------------------------------------------- 안내·다른 시험

def test_poor_pin_elements_point_at_the_pin_fields():
    parts, cfg, spec = spec_for("compression", "front", tip=PIN,
                                mesh=dataclasses.replace(FINE, min_scaled_jacobian=0.95, max_aspect_ratio=3.0))
    fixed = fixed_parts(parts, cfg)
    asm = build_assembly(cfg, fixed, spec, package())
    mesh, _ids = mesh_chit(asm, spec.mesh, IdPlan(), (), fixed, package=package())
    issue = next(i for i in diagnose(mesh.checks, asm, mesh, (), None, "compression", 1e-4, 0.95, 3.0) if i.check in ("scaled_jacobian", "aspect_ratio"))
    assert "돌출 핀은" in issue.guide and "tip.pin_length_mm" in issue.fields


def test_tape_tests_take_a_cylinder_only():
    base = dupont_spec.default_spec()
    pinned = dataclasses.replace(base, tip=dataclasses.replace(base.tip, pin_diameter_mm=3.0, pin_length_mm=2.0, cap_radius_mm=2.0))
    assert ("tip.pin_diameter_mm", "error") in [(i.path.removeprefix("spec."), i.severity)
                                                for i in dupont_geometry.check(new_frame(), pinned)]
    _parts, cfg, spec = spec_for("compression", "front")
    tape = TapeImpactMethod("tape", cfg, base, applies_to=("frame",))
    assert not [f.path for f in mf.method_fields("tape_impact", tape) if "pin_" in f.path]
    rig = RigMethod("rig", cfg, spec, IdPlan(), "", ("pkg",))
    changed = mf.apply_changes("rig", rig, (("chit.tip.pin_diameter_mm", "4"), ("chit.tip.pin_length_mm", "8"),
                                            ("chit.tip.cap_radius_mm", "2.5")))
    assert (changed.chit.tip.pin_diameter_mm, changed.chit.tip.pin_length_mm) == (4.0, 8.0)
    assert [i.path for i in mf.new_value_issues("rig", rig, mf.apply_changes("rig", rig, (("chit.tip.pin_diameter_mm", "4"),)))
            ] == ["chit.tip.pin_length_mm"]
