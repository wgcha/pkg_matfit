"""CHIT 화면 보조(Qt 없음): 폼 값 ↔ 초안 왕복과 표시용 배열."""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from ap_pkg_matfit.application.recipe_combos import combo_id
from ap_pkg_matfit.domain.chit_spec import RigRecipeDraft
from ap_pkg_matfit.ui import chit_model as cm
from tests.fixtures.chit_project import make_chit_project


def _draft(app, method_id, load_type, side):
    """새 방법(저장 안 함)의 pkg_pop 조합 초안(화면의 내부 조합 초안과 같은 모양)."""
    m = app.rig_recipes.new_method(method_id, "chit_standin", load_type, side, applies_to=("pkg_pop",))
    return RigRecipeDraft(combo_id(method_id, "pkg_pop"), m.rig, "pkg_pop", m.chit, m.ids)


@pytest.fixture(scope="module")
def drafts(tmp_path_factory):
    app = make_chit_project(tmp_path_factory.mktemp("chit_model"), datasets=False).app()
    comp = _draft(app, "t_comp", "compression", "rear")
    bend = _draft(app, "t_bend", "bending", "front")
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


@pytest.mark.parametrize("group", ["supports", "plate", "pcb"])
def test_fixture_material_fields(drafts, group):
    """지그 지지·받침판도 PCB처럼 E·ν·ρ를 칸으로 고친다: 그 부품의 재료만 바뀌고 안 고친 값은 원래 값 그대로."""
    _app, comp, bend = drafts
    d = bend if group == "supports" else comp
    old = getattr(d.chit, group).material
    vals = cm.to_values(d)
    assert (vals[f"{group}.e_mpa"], vals[f"{group}.nu"], vals[f"{group}.rho"]) == (old.e_mpa, old.nu, old.rho * 1e9)
    out = cm.apply_values(d, {**vals, f"{group}.e_mpa": 2.0e5, f"{group}.rho": 7.85})
    new = getattr(out.chit, group).material
    assert new == type(old)(2.0e5, old.nu, pytest.approx(7.85e-9))
    assert replace(out.chit, **{group: replace(getattr(out.chit, group), material=old)}) == d.chit
    assert cm.apply_values(d, {**vals, f"{group}.nu": 0.3}).chit != d.chit
    title = cm.field_label(f"{group}.e_mpa")
    assert cm.check_values({**vals, f"{group}.e_mpa": 0.0}) == [(f"{group}.e_mpa", f"{title}은(는) 0보다 커야 합니다")]


def test_groove_offset_field(drafts):
    """음각 오프셋 칸: 0에서 시작하고(음수 없음), 넣은 값이 받침판에만 들어간다."""
    _app, comp, _bend = drafts
    vals = cm.to_values(comp)
    assert vals["plate.groove_offset_mm"] == 0.0 and cm.FIELDS["plate.groove_offset_mm"].lo == 0.0
    out = cm.apply_values(comp, {**vals, "plate.groove_offset_mm": 0.05})
    assert out.chit == replace(comp.chit, plate=replace(comp.chit.plate, groove_offset_mm=0.05))
    assert cm.to_values(out)["plate.groove_offset_mm"] == 0.05
    assert cm.apply_values(out, vals).chit == comp.chit


def test_hidden_fixture_is_not_checked(drafts):
    """하중 조건이 쓰지 않아 칸이 숨은 지그의 재료는 입력 검사에서 막지 않는다."""
    _app, comp, bend = drafts
    assert cm.check_values({**cm.to_values(comp), "supports.e_mpa": 0.0}) == []
    assert cm.check_values({**cm.to_values(bend), "plate.rho": 0.0}) == []


def test_direct_mount_values(drafts):
    """직접 부착: 충격면 연결이 초안까지 왕복하고, 쓰지 않는 지그·PCB 칸은 입력 검사에서 막지 않는다."""
    app, comp, _bend = drafts
    d = _draft(app, "t_direct", "direct", "rear")
    vals = cm.to_values(d)
    assert (vals["load_type"], vals["direct_contact"]) == ("direct", "tied") and cm.apply_values(d, vals) == d
    loose = cm.apply_values(d, {**vals, "direct_contact": "automatic"})
    assert loose.chit == replace(d.chit, direct_contact="automatic")
    unused = {"pcb.thickness_mm": 0.0, "plate.thickness_mm": 0.0, "supports.span_mm": 0.0, "mesh.fixture_size_mm": 0.0,
              "mesh.pcb_size_mm": 0.0}
    assert cm.check_values({**vals, **unused}) == [] and cm.check_values({**vals, "mesh.pkg_size_mm": 0.0})
    assert "pcb.thickness_mm" in dict(cm.check_values({**cm.to_values(comp), **unused}))
    assert "PCB" not in cm.side_label("direct", "rear") and cm.side_label("compression", "rear") == cm.SIDE_LABELS["rear"]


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


# ---------------------------------------------------------------- 팁 계산 질량

def test_tip_volume_flat_and_cap():
    import math
    assert cm.tip_volume_mm3(10.0, 20.0, 0.0) == pytest.approx(math.pi * 25.0 * 20.0)
    # 반구(R = r): 원기둥 − (원기둥 r·r − 반구) = πr²L − (πr³ − 2πr³/3)
    r = 5.0
    assert cm.tip_volume_mm3(10.0, 20.0, r) == pytest.approx(math.pi * r * r * 20.0 - math.pi * r ** 3 / 3.0)
    # R이 아주 크면 평팁에 가깝다
    assert cm.tip_volume_mm3(10.0, 20.0, 1e7) == pytest.approx(cm.tip_volume_mm3(10.0, 20.0, 0.0), rel=1e-6)
    assert cm.tip_volume_mm3(0.0, 20.0, 0.0) == 0.0


def test_tip_mass_uses_material_density():
    v = {"tip.material": "aluminum", "tip.diameter_mm": 10.0, "tip.length_mm": 20.0, "tip.cap_radius_mm": 0.0}
    al = cm.tip_mass_g(v)
    assert al == pytest.approx(cm.tip_volume_mm3(10.0, 20.0, 0.0) * 2.70e-9 * 1e6)
    assert cm.tip_mass_g({**v, "tip.material": "steel"}) == pytest.approx(al * 7.85 / 2.70)
    assert cm.tip_mass_g({**v, "tip.material": "rigid"}) == cm.tip_mass_g({**v, "tip.material": "steel"})
    assert cm.tip_mass_g({**v, "tip.material": "unknown"}) is None
