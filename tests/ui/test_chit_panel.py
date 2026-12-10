"""CHIT GUI(Q6): 시험기 가져오기·역할, 형상·메쉬 생성, 확정, 절차 탭 연결, 요약본 배지."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.ui.pages.chit_panel import STANDIN_ID, ChitLinkTable, ChitPanel
from tests.fixtures.chit_project import SUMMARY_RIG, make_chit_project


@pytest.fixture
def chit_app(tmp_path):
    return make_chit_project(tmp_path, datasets=False).app()


@pytest.fixture
def panel(qapp, chit_app):
    p = ChitPanel(chit_app)
    p.resize(1400, 820)
    p.show()
    yield p
    p.wait()
    p.close()


def _idle(panel, pump) -> None:
    assert pump(lambda: not panel.busy, 60)
    pump(lambda: False, 0.05)          # 완료 시그널(큐 연결) 처리


def test_standin_import_shows_parts_and_default_roles(panel, chit_app, pump):
    panel.use_standin()
    _idle(panel, pump)
    assert panel.rig_combo.currentData() == STANDIN_ID
    t = panel.part_table
    assert t.rowCount() == 10
    roles = dict(chit_app.rigs.get(STANDIN_ID).config.roles)
    for r in range(t.rowCount()):
        pid = int(t.item(r, 0).text())
        assert panel.role_combo(pid).currentData() == roles[pid]
    assert not panel.standin_badge.isHidden()
    assert panel.mesh_badge.isHidden()


def test_role_combo_change_is_saved(panel, chit_app, pump):
    panel.select_rig(STANDIN_ID)
    roles = dict(chit_app.rigs.get(STANDIN_ID).config.roles)
    pid = next(p for p, r in roles.items() if r == "fixed")
    combo = panel.role_combo(pid)
    combo.setCurrentIndex(combo.findData("drop"))
    assert pump(lambda: dict(chit_app.rigs.get(STANDIN_ID).config.roles)[pid] == "drop")
    assert panel.role_combo(pid).currentData() == "drop"


def test_generate_and_confirm(panel, chit_app, pump):
    panel.tabs.setCurrentIndex(1)
    panel.set_load("bending", "rear")
    assert panel.new_draft("t_bend")
    n_confirmed = panel.confirmed_table.rowCount()
    assert panel.generate()
    _idle(panel, pump)
    canvas = panel.viewer.canvas
    assert canvas.faces is not None and len(canvas.faces)
    assert canvas.background.any() and (~canvas.background).any()     # 회색 시험기 + 생성 파트
    ct = panel.check_table
    assert ct.rowCount() >= 5
    assert all(ct.item(r, 1).text() == "통과" for r in range(ct.rowCount()))
    assert panel.confirm_btn.isEnabled()
    # 값을 바꾸면 다시 생성하기 전까지 확정 버튼이 막힌다
    panel.set_value("supports.span_mm", 30.0)
    assert not panel.confirm_btn.isEnabled()
    panel.generate()
    _idle(panel, pump)
    assert panel.confirm()
    _idle(panel, pump)
    s = next(x for x in chit_app.rig_recipes.list() if x.recipe_id == "t_bend")
    assert len(s.confirmed) == 1
    assert panel.confirmed_table.rowCount() == n_confirmed + 1
    assert "확정됨" in panel.state_badge.text()
    panel.set_value("supports.thickness_mm", 3.0)
    assert panel.state_badge.text() == "미확정 변경"


def test_link_table_sets_case_hash(qapp, chit_app, pump):
    d = chit_app.rig_recipes.new_draft("t_link", STANDIN_ID, "pkg_pop", "compression", "rear")
    chit_app.rig_recipes.save_draft(d)
    r = chit_app.rig_recipes.confirm("t_link")
    w = ChitLinkTable(chit_app)
    w.show()
    w.refresh()
    assert w.table.rowCount() == len(w.chit_cases()) == 2
    for row in range(w.table.rowCount()):
        combo = w.table.cellWidget(row, 2)
        i = combo.findData(f"t_link|{r.recipe_hash}")
        assert i >= 0
        combo.setCurrentIndex(i)
        pump(lambda: False, 0.05)
    assert pump(lambda: all(c.test_recipe_id == "t_link" and c.test_recipe_hash == r.recipe_hash
                            for c in w.chit_cases()))
    assert "연결" in w.message.text()
    w.close()


def test_summary_rig_import_shows_no_mesh_badge(panel, chit_app, pump):
    assert panel.import_rig(str(SUMMARY_RIG), "chit_summary")
    _idle(panel, pump)
    assert panel.rig_combo.currentData() == "chit_summary"
    assert not panel.mesh_badge.isHidden()
    assert not chit_app.rigs.get("chit_summary").model.has_mesh
