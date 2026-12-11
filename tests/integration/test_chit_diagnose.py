"""메쉬 검사 실패 진단: 실패 항목마다 위치(전역 bbox)·관련 파트·고칠 칸·가이드."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.domain.chit_diagnose import diagnose
from tests.fixtures.chit_project import make_chit_project


@pytest.fixture
def app(tmp_path):
    return make_chit_project(tmp_path, datasets=False).app()


def _rig(app):
    rig_id = next(r.model.rig_id for r in app.rigs.list())
    return rig_id, app.rigs.get(rig_id)


def test_passing_preview_has_no_issues(app):
    rig_id, _ = _rig(app)
    d = app.rig_recipes.new_draft("ok_front", rig_id, "pkg_pop", "compression", "front")
    pv = app.rig_recipes.generate(d)
    assert pv.ok
    assert diagnose(pv.checks, pv.assembly, pv.mesh, pv.rig_parts, pv.rig_scene, "compression") == []


def test_rig_clearance_issue_has_location_parts_and_guide(app):
    rig_id, rec = _rig(app)
    roles = {p.pid: ("replace" if p.name.strip().upper().startswith("TIP") else "fixed") for p in rec.model.parts}
    app.rigs.set_roles(rig_id, roles)
    d = app.rig_recipes.new_draft("rear_rig", rig_id, "pkg_pop", "compression", "rear")
    pv = app.rig_recipes.generate(d)
    issues = diagnose(pv.checks, pv.assembly, pv.mesh, pv.rig_parts, pv.rig_scene, "compression")
    assert issues and all(i.check == "rig_clearance" for i in issues)
    fixed = {p.pid for p in pv.rig_parts}
    for i in issues:
        assert i.amount and i.amount > 0 and i.rig_pids[0] in fixed and i.parts
        lo, hi = np.array(i.lo), np.array(i.hi)
        assert np.all(hi >= lo)
        assert "mm" in i.guide and i.fields


def test_tip_offset_penetration_points_to_tip_offset(app):
    rig_id, _ = _rig(app)
    d = app.rig_recipes.new_draft("pen", rig_id, "pkg_pop", "compression", "front")
    d = replace(d, chit=replace(d.chit, tip=replace(d.chit.tip, initial_gap_mm=0.0, length_mm=d.chit.tip.length_mm)))
    pv = app.rig_recipes.generate(d)
    bad = {c.name for c in pv.checks if not c.passed}
    issues = diagnose(pv.checks, pv.assembly, pv.mesh, pv.rig_parts, pv.rig_scene, "compression")
    assert {i.check for i in issues} == bad
    for i in issues:
        assert i.guide
