"""소형충격 팁 곡면(타격면) 메쉬 변수: 곡면 요소 크기·각도 허용치·앞면 첫 층(기본 끔 = 예전 메쉬 그대로)."""
from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest

from ap_pkg_matfit.domain.chit_geometry import NEW_DRAFT_MESH
from ap_pkg_matfit.domain.chit_mesh import tip_mesh_plan
from ap_pkg_matfit.domain.chit_spec import ChitMeshSpec
from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.rig import to_canonical
from chit_q2_helpers import fixed_parts, package, rig

from ap_pkg_matfit.domain.chit_geometry import build_assembly, default_spec, validate_chit
from ap_pkg_matfit.domain.chit_mesh import mesh_chit
from ap_pkg_matfit.domain.chit_spec import IdPlan


def _spec():
    parts, cfg = rig("-x")
    return parts, cfg, default_spec(parts, cfg, "compression", "front")


def _build(mesh_spec):
    parts, cfg, spec = _spec()
    spec = dataclasses.replace(spec, mesh=mesh_spec)
    fixed = fixed_parts(parts, cfg)
    asm = build_assembly(cfg, fixed, spec, package())
    mesh, _ = mesh_chit(asm, spec.mesh, IdPlan(), (), fixed, package=package())
    return mesh, asm


def _check(mesh, name):
    return next(c for c in mesh.checks if c.name == name)


def _part(mesh, name):
    return next(q for q in mesh.parts if q.name == name)


def _tip_canon(mesh, asm):
    pid = _part(mesh, "tip").part_id
    el = mesh.elements[mesh.element_part_ids == pid]
    used = np.unique(el)
    pts = to_canonical(asm.axis, asm.origin, mesh.nodes[np.searchsorted(mesh.node_ids, used)])
    return pts, el


def test_defaults_off_keep_old_mesh_and_json():
    spec = ChitMeshSpec()
    p = tip_mesh_plan(20.0, 60.0, 100.0, spec)
    assert (p.quadrant_divisions, p.radial_divisions, len(p.tau) - 1) == (4, 3, 60)
    assert p.tau == tuple(k / 60 for k in range(61))
    d = to_jsonable(spec)
    assert not {"tip_cap_size_mm", "tip_cap_angle_deg", "tip_front_size_mm"} & set(d)


def test_targets_refine_divisions_and_grade_layers():
    p = tip_mesh_plan(20.0, 60.0, 100.0, NEW_DRAFT_MESH)
    assert p.quadrant_divisions % 2 == 0 and p.quadrant_divisions >= 16      # 원주 2πr/(4q) ≤ 1 mm
    assert math.pi * 10.0 / (2 * p.quadrant_divisions) <= 1.0 + 1e-9
    assert p.cap_facet_deg <= 3.0
    z = np.diff(np.array(p.tau) * 60.0)
    assert z[0] == pytest.approx(0.25) and z.max() <= 2.0 + 1e-9
    assert np.all(z[1:8] / z[:7] <= 1.25 + 1e-9)                              # 1.25배씩 증가
    # 작은 R: 각도 허용치가 더 촘촘한 분할을 요구
    small = tip_mesh_plan(20.0, 60.0, 10.0, NEW_DRAFT_MESH)
    assert small.quadrant_divisions > p.quadrant_divisions and small.cap_facet_deg <= 3.0 + 1e-9
    # 사용자가 넣은 분할보다 작아지지 않는다
    big = tip_mesh_plan(20.0, 60.0, 100.0, dataclasses.replace(NEW_DRAFT_MESH, tip_quadrant_divisions=40))
    assert big.quadrant_divisions == 40


def test_smooth_tip_mesh_on_sphere_and_checks_pass():
    mesh, asm = _build(NEW_DRAFT_MESH)
    assert mesh.ok, [c for c in mesh.checks if not c.passed]
    tp = asm.tip
    pts, _el = _tip_canon(mesh, asm)
    rho = np.hypot(pts[:, 1] - tp.center_a, pts[:, 2] - tp.center_b)
    front = pts[:, 0] < tp.apex_n + 0.2                  # 앞면 절점(첫 층 0.25 mm보다 앞)
    R = tp.cap_radius
    sag = R - np.sqrt(R * R - rho[front] ** 2)
    assert np.allclose(pts[front, 0], tp.apex_n + sag, atol=1e-9)          # 곡면 위
    plan = tip_mesh_plan(tp.diameter, tp.length, tp.cap_radius, NEW_DRAFT_MESH)
    sets = {s.name: s for s in mesh.segment_sets}
    assert len(sets["tip_front"].segments) == plan.quads_per_layer
    assert _check(mesh, "tip_gap").passed
    n_tip = int((mesh.element_part_ids == _part(mesh, "tip").part_id).sum())
    assert n_tip == plan.elements


@pytest.mark.parametrize("field,value", [("tip_cap_size_mm", -1.0), ("tip_cap_angle_deg", 50.0),
                                         ("tip_front_size_mm", float("nan"))])
def test_invalid_values_rejected(field, value):
    _parts, _cfg, spec = _spec()
    spec = dataclasses.replace(spec, mesh=dataclasses.replace(NEW_DRAFT_MESH, **{field: value}))
    assert any(i.path == f"chit.mesh.{field}" for i in validate_chit(spec, package()))
