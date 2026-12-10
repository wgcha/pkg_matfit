"""CHIT 화면 보조(Qt 없음): 폼 값 ↔ 초안 왕복과 표시용 배열."""
from __future__ import annotations

import numpy as np
import pytest

from ap_pkg_matfit.ui import chit_model as cm
from tests.fixtures.chit_project import make_chit_project


@pytest.fixture(scope="module")
def drafts(tmp_path_factory):
    app = make_chit_project(tmp_path_factory.mktemp("chit_model"), datasets=False).app()
    comp = app.rig_recipes.new_draft("t_comp", "chit_standin", "pkg_pop", "compression", "rear")
    bend = app.rig_recipes.new_draft("t_bend", "chit_standin", "pkg_pop", "bending", "front")
    return app, comp, bend


def test_round_trip_unchanged(drafts):
    _app, comp, bend = drafts
    for d in (comp, bend):
        vals = cm.to_values(d)
        assert set(cm.FIELDS) <= set(vals)
        back = cm.apply_values(d, vals)
        assert back == d                       # 표시 정밀도 안의 값은 원래 값을 그대로 둔다(해시 보존)
        assert cm.same_values(cm.to_values(back), vals)
        assert cm.check_values(vals) == []


def test_changed_values_reach_draft(drafts):
    _app, _comp, bend = drafts
    vals = cm.to_values(bend)
    vals["supports.span_mm"] = 30.0
    vals["supports.thickness_mm"] = 3.0
    vals["tip.diameter_mm"] = 16.0
    out = cm.apply_values(bend, vals)
    assert out.chit.supports.span_mm == pytest.approx(30.0)
    assert out.chit.supports.thickness_mm == pytest.approx(3.0)
    assert out.chit.tip.diameter_mm == pytest.approx(16.0)
    again = cm.to_values(out)
    assert again["supports.span_mm"] == pytest.approx(30.0)
    assert not cm.same_values(again, cm.to_values(bend))


def test_check_values_flags_bad_input(drafts):
    _app, _comp, bend = drafts
    vals = cm.to_values(bend)
    vals["supports.span_mm"] = vals["supports.width_mm"] / 2
    vals["tip.initial_gap_mm"] = 0.0
    assert len(cm.check_values(vals)) >= 2


def test_preview_arrays(drafts):
    app, comp, _bend = drafts
    pv = app.rig_recipes.generate(comp)
    nodes, els, epids, parts = cm.mesh_arrays(pv.mesh)
    assert els.min() >= 0 and els.max() < len(nodes)
    assert len(els) == len(epids) and parts
    bg_nodes, quads, _face_pids = cm.scene_arrays(pv.rig_scene)
    assert len(quads) and quads.max() < len(bg_nodes)
    off = cm.explode_offsets(nodes, els, epids, cm.impact_direction("-x"))
    assert off.shape == nodes.shape and np.abs(off).max() > 0
    assert cm.recipe_label("abc", "0123456789abcdef") == "abc@01234567"
