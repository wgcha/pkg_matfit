"""[추가 탐색…](stage17 B): 끝난 실행에서 버튼이 켜지고, 대화상자가 미수렴 단계·새 범위·가져올 단계를 보여 주며,
[실행]이 새 실행을 내고 5번 탭이 그 실행을 보여 준다."""
from __future__ import annotations

import dataclasses

import pytest

from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.ui.pages.continue_dialog import ContinueDialog
from tests.fixtures.make_project import BASELINE, make_project

TRUTH = {"die.static_e": BASELINE["die.static_e"], "emc.static_e": BASELINE["emc.static_e"],
         "emc.dynamic_e": BASELINE["emc.static_e"] * 4.0}


@pytest.fixture
def blocked(tmp_path):
    """굽힘은 통과, 충격은 정답이 자동 범위 밖이라 미수렴(gate_blocked)으로 끝난 실행."""
    fx = make_project(tmp_path / "b", true_params=TRUTH, n_cases=1, budgets=(6, 10), validation=False)
    app = fx.app()
    ps = app.project_service
    ps.save(dataclasses.replace(ps.load(), search_bounds=()))
    rid = app.run_service.submit(RunRequest("recipe", fx.recipe_path))
    assert app.worker.run_once() == rid
    assert str(app.run_service.status(rid).status) == "gate_blocked"
    return fx, app, rid


def test_dialog_defaults_to_failed_stage_and_submits(qapp, blocked):
    fx, app, rid = blocked
    dlg = ContinueDialog(app.run_service, rid)
    assert dlg.stage_combo.count() == 2
    assert dlg.stage_combo.currentData()[0] == "impact_fit"              # 미통과 단계가 기본
    assert dlg.budget_spin.value() == 10 and dlg.run_btn.isEnabled()
    assert dlg.table.rowCount() == 1 and dlg.table.item(0, 0).text().startswith("emc.dynamic_e")
    assert "이동" in dlg.table.item(0, 5).text()
    assert "static_fit" in dlg.notes.text()
    dlg.stage_combo.setCurrentIndex(0)                                     # 굽힘을 고르면 가져올 단계 없음
    assert dlg.table.rowCount() == 2 and "가져오는" not in dlg.notes.text()
    dlg.stage_combo.setCurrentIndex(1)
    dlg.budget_spin.setValue(4)
    dlg.submit()
    assert dlg.run_id is not None and dlg.result() == ContinueDialog.Accepted
    assert app.worker.run_once() == dlg.run_id
    import json
    plan = json.loads((fx.root / "runs" / dlg.run_id / "snapshot" / "plan.json").read_bytes())["plan"]
    assert plan["continuation"]["parent_run_id"] == rid
    assert next(s for s in plan["stages"] if s["stage_id"] == "impact_fit")["max_evaluations"] == 4


def test_monitor_button_opens_new_run(make_window, blocked, pump, monkeypatch):
    fx, app, rid = blocked
    win = make_window(app)
    win.attach_run(rid, 0)
    panel = win.pages["auto"].panel
    assert pump(lambda: panel.more_btn.isEnabled(), 10.0)
    assert panel.more_btn.text() == "추가 탐색…" and panel.resume_btn.text() == "이어서 실행"
    monkeypatch.setattr(ContinueDialog, "exec", lambda self: (self.submit(), int(self.result()))[1])
    panel.more_btn.click()
    runs = [s.run_id for s in app.run_service.list_runs()]
    assert len(runs) == 2 and runs[-1] != rid
    assert pump(lambda: panel.run_id == runs[-1], 10.0)
    assert win.tabs.currentWidget() is win.pages["monitor"]
    assert runs[-1] in win.pages["auto"].run_ids()
