"""메쉬 검사 실패 진단: 실패 항목마다 위치(전역 bbox)·관련 파트·고칠 칸·가이드."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.application.recipe_combos import combo_id
from ap_pkg_matfit.domain.chit_diagnose import diagnose
from ap_pkg_matfit.domain.chit_spec import RigRecipeDraft
from tests.fixtures.chit_project import import_full_rig, make_chit_project


@pytest.fixture
def app(tmp_path):
    return make_chit_project(tmp_path, datasets=False).app()


def _draft(app, method_id, rig_id, side):
    """새 방법(저장 안 함)의 pkg_pop 조합 초안 — 미리보기(`generate`)용."""
    m = app.rig_recipes.new_method(method_id, rig_id, "compression", side, applies_to=("pkg_pop",))
    return RigRecipeDraft(combo_id(method_id, "pkg_pop"), m.rig, "pkg_pop", m.chit, m.ids)


def _rig(app):
    rig_id = next(r.model.rig_id for r in app.rigs.list())
    return rig_id, app.rigs.get(rig_id)


def test_passing_preview_has_no_issues(app):
    rig_id, _ = _rig(app)
    d = _draft(app, "ok_front", rig_id, "front")
    pv = app.rig_recipes.generate(d)
    assert pv.ok
    assert diagnose(pv.checks, pv.assembly, pv.mesh, pv.rig_parts, pv.rig_scene, "compression") == []


def test_rig_clearance_issue_has_location_parts_and_guide(app):
    rig_id = import_full_rig(app)                    # 시험기 안에 PCB·지그·팁이 있는 덱
    rec = app.rigs.get(rig_id)
    roles = {p.pid: ("replace" if p.name.strip().upper().startswith("TIP") else "fixed") for p in rec.model.parts}
    app.rigs.set_roles(rig_id, roles)
    d = _draft(app, "rear_rig", rig_id, "rear")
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
    d = _draft(app, "pen", rig_id, "front")
    d = replace(d, chit=replace(d.chit, tip=replace(d.chit.tip, initial_gap_mm=0.0, length_mm=d.chit.tip.length_mm)))
    pv = app.rig_recipes.generate(d)
    bad = {c.name for c in pv.checks if not c.passed}
    issues = diagnose(pv.checks, pv.assembly, pv.mesh, pv.rig_parts, pv.rig_scene, "compression")
    assert {i.check for i in issues} == bad
    for i in issues:
        assert i.guide


def test_leftover_specimen_in_tip_path_is_suggested_for_drop(app):
    """시험기 파일에 고정으로 남은 원래 시험품(얇은 층)을 생성 팁이 두께 전체로 관통 → '제외' 권고(이슈 23)."""
    from dataclasses import replace as rp

    from ap_pkg_matfit.domain.rig import Bbox, RigPart

    rig_id, _ = _rig(app)
    d = _draft(app, "dut", rig_id, "front")
    pv = app.rig_recipes.generate(d)
    tip = next(p.part_id for p in pv.mesh.parts if p.role == "impactor")
    ids = np.asarray(pv.mesh.node_ids)
    order = np.argsort(ids)
    eidx = order[np.searchsorted(ids, np.asarray(pv.mesh.elements), sorter=order)]
    pts = np.asarray(pv.mesh.nodes)[np.unique(eidx[np.asarray(pv.mesh.element_part_ids) == tip])]
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    c = (lo + hi) / 2
    # 충격 축 -x: n = 전역 x. 팁 n 범위 안의 얇은 층(두께 0.3), a·b는 팁 중심 근처
    dut_lo = (c[0] - 0.15, c[1] - 2.0, c[2] - 2.0)
    dut_hi = (c[0] + 0.15, c[1] + 2.0, c[2] + 2.0)
    dut = RigPart(990001, "ROOT_SPECIMEN_EMC", 1, 1, 1, 8, ("solid",), Bbox(dut_lo, dut_hi), "mesh")
    checks = tuple(rp(c, passed=False) if c.name == "rig_clearance" else c for c in pv.checks)
    issues = diagnose(checks, pv.assembly, pv.mesh, (*pv.rig_parts, dut), None, "compression")
    mine = [i for i in issues if i.rig_pids == (990001,)]
    assert mine and mine[0].suggest_drop and "제외" in mine[0].guide
    assert not any(i.suggest_drop for i in issues if i.rig_pids != (990001,))
