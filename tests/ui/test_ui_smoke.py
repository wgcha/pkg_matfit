"""UI 스모크(offscreen): 창·페이지 전환·제출→이벤트→완료·취소·재접속·종료."""
from __future__ import annotations

import threading
import time

from PySide6.QtCore import QTimer

from ap_pkg_matfit.application.events import MessageCode
from ap_pkg_matfit.application.run_service import RunRequest
from tests.fixtures.cards import EMC, card_text, write_card_folder

TABS = ("env", "model", "data", "stage", "monitor", "report")


def submit_auto(win, recipe_path: str) -> str:
    page = win.pages["auto"]
    page.picker.set_path(recipe_path)
    page.load_btn.click()
    page.validate_btn.click()
    page.submit_btn.click()
    assert page.panel.run_id, page.message.text()
    return page.panel.run_id


def run_worker_thread(app) -> threading.Thread:
    t = threading.Thread(target=app.worker.run_once, daemon=True)
    t.start()
    return t


def test_window_pages_and_switching(make_window):
    win = make_window()
    assert win.tabs.count() == 6 and win.tab_keys == TABS
    assert set(win.pages) == set(TABS) | {"fit", "auto"}
    for i, key in enumerate(win.tab_keys):
        win.tabs.setCurrentIndex(i)
        assert win.tabs.currentWidget() is win.pages[key] and win.pages[key].isVisible()
    assert win.event_bridge is not None


def test_env_page_checks_environment(make_window):
    win = make_window()
    env = win.pages["env"]
    assert "demo" in env.project_label.text()
    env.profile_combo.setCurrentText("mock_test")
    env.check_btn.click()
    assert "통과" in env.result_label.text() and env.table.rowCount() == 0
    env.profile_combo.setCurrentText("no_such_profile")
    env.check_btn.click()
    assert env.table.rowCount() >= 1


def test_auto_page_load_and_validate(make_window, project):
    win = make_window()
    page = win.pages["auto"]
    page.picker.set_path(project.recipe_path)
    page.load_btn.click()
    assert "standard_2stage" in page.recipe_view.toPlainText()
    page.validate_btn.click()
    assert page.validation_label.text() == "검증 통과" and page.issue_table.rowCount() == 0
    (project.root / "recipes" / "bad.yaml").write_text("schema_version: 1\nid: Bad Id!\n", encoding="utf-8")
    page.picker.set_path("recipes/bad.yaml")
    page.validate_btn.click()
    assert "검증 실패" in page.validation_label.text() and page.issue_table.rowCount() > 0
    page.submit_btn.click()
    assert page.panel.run_id is None and "검증" in page.message.text()


def test_submit_events_and_completion(make_window, project, pump):
    app = project.app()
    win = make_window(app)
    got = []
    win.event_bridge.event_received.connect(got.append)
    rid = submit_auto(win, project.recipe_path)
    run_worker_thread(app)
    assert pump(lambda: any(e.message_code == MessageCode.RUN_FINISHED for e in got), 15.0)
    page = win.pages["auto"]
    assert pump(lambda: "성공" in page.panel.status_label.text() or "경고" in page.panel.status_label.text())
    assert page.panel.log.toPlainText().count("\n") >= 5 and "실행 종료" in page.panel.log.toPlainText()
    seqs = [e.seq for e in got]
    assert seqs == sorted(set(seqs)) and seqs[0] == 1
    assert win.event_bridge.last_seq == max(seqs)
    assert not page.panel.cancel_btn.isEnabled()
    # 리포트 페이지: 리포트 경로 표시, 승인 전 발행 불가 표시, 승인·발행
    win.tabs.setCurrentWidget(win.pages["report"])
    rep = win.pages["report"]
    assert pump(lambda: rep.run_id == rid and "report.html" in rep.path_label.text())
    assert "승인 전" in rep.gate_label.text() and rep.approve_btn.isEnabled()
    assert not rep.publish_btn.isEnabled()                 # 승인 대기 중에는 발행 불가
    rep.reviewer_edit.setText("eng.kim")
    rep.reason_edit.setPlainText("검토 완료")
    rep.approve_btn.click()
    assert "결정 기록" in rep.message.text(), rep.message.text()
    assert rep.publish_btn.isEnabled()
    rep.publish_btn.click()
    assert "발행 완료(approved)" in rep.message.text(), rep.message.text()
    assert (project.root / "runs" / rid / "publish" / "material.k").is_file()
    assert rep.gate_label.text() == ""
    assert rep.library.register_btn.isEnabled()
    rep.library.register_btn.click()
    assert "승인 물성 등록" in rep.library.message.text() and rep.library.table.rowCount() == 1


def test_cancel_button_cancels_run(make_window, project, pump):
    app = project.app()
    win = make_window(app)
    rid = submit_auto(win, project.recipe_path)
    panel = win.pages["auto"].panel
    assert panel.cancel_btn.isEnabled()
    panel.cancel_btn.click()
    run_worker_thread(app).join(20)
    assert pump(lambda: app.run_service.status(rid).status.value == "cancelled")
    assert pump(lambda: "취소됨" in panel.status_label.text())
    assert not panel.cancel_btn.isEnabled()


def test_reconnect_receives_events_after_last_seq(make_window, project, pump):
    app = project.app()
    win = make_window(app)
    got = []
    win.event_bridge.event_received.connect(got.append)
    rid = submit_auto(win, project.recipe_path)
    worker = run_worker_thread(app)
    assert pump(lambda: not worker.is_alive(), 30.0)       # 실행·리포트 발행까지 끝남
    total = [e.seq for e in app.run_service.events(rid, 0)]
    pump(lambda: len(got) >= len(total), 5.0)
    win.close()
    # 새 창으로 재접속: 마지막으로 본 seq 3 이후 이벤트만, 누락·중복 없이
    win2 = make_window(app)
    got2 = []
    win2.event_bridge.event_received.connect(got2.append)
    win2.attach_run(rid, after_seq=3)
    expect = [s for s in total if s > 3]
    assert pump(lambda: [e.seq for e in got2] == expect, 10.0), ([e.seq for e in got2], expect)
    assert "실행 종료" in win2.pages["auto"].panel.log.toPlainText()


def test_event_loop_stays_responsive_while_polling(make_window, project, pump):
    app = project.app()
    win = make_window(app)
    rid = submit_auto(win, project.recipe_path)
    run_worker_thread(app)
    gaps, last = [], [time.monotonic()]

    def tick():
        now = time.monotonic()
        gaps.append(now - last[0])
        last[0] = now

    t = QTimer()
    t.setInterval(20)
    t.timeout.connect(tick)
    t.start()
    done = pump(lambda: app.run_service.status(rid).status.value in ("succeeded", "completed_with_warnings"), 20.0)
    t.stop()
    assert done and gaps and max(gaps) < 1.0


def test_close_stops_threads(make_window):
    win = make_window()
    assert win.event_bridge.is_running
    win.close()
    assert not win.event_bridge.is_running


def test_model_page_mesh_results(make_window, project, pump):
    app = project.app()
    win = make_window(app)
    page = win.pages["model"]
    page.picker.set_path(project.recipe_path)
    page.cases.item(0).setCheckState(__import__("PySide6.QtCore", fromlist=["Qt"]).Qt.Checked)
    page.submit_btn.click()
    assert page.panel.run_id, page.message.text()
    run_worker_thread(app)
    assert pump(lambda: page.table.rowCount() == 1, 15.0)
    assert page.table.item(0, 1).text() == "bend_a_front" and page.table.item(0, 6).text() == "통과"


def test_fit_page_saves_single_stage_recipe(make_window, project, pump):
    app = project.app()
    win = make_window(app)
    page = win.pages["fit"]
    page.picker.set_path(project.recipe_path)
    page.load_btn.click()
    assert [page.stage_combo.itemText(i) for i in range(page.stage_combo.count())] == ["static_fit", "impact_fit"]
    page.stage_combo.setCurrentText("static_fit")
    page.evals_spin.setValue(5)
    page.submit_btn.click()
    assert page.panel.run_id, page.message.text()
    saved = (project.root / "recipes" / "_fit_static_fit.yaml").read_text(encoding="utf-8")
    assert "impact_fit" not in saved and "max_evaluations: 5" in saved and "validation" not in saved
    run_worker_thread(app)
    assert pump(lambda: app.run_service.status(page.panel.run_id).status.value in
                ("succeeded", "completed_with_warnings", "gate_blocked"), 20.0)


def test_library_import_and_study_panel(make_window, project, tmp_path, pump):
    import json

    app = project.app()
    win = make_window(app)
    rep = win.pages["report"]
    folder = write_card_folder(tmp_path / "dl" / "emc1", card_text({**EMC, "emc.static_e": 2.2e4}),
                               name="emc1", materials={"emc": 1})
    rep.library.import_folder(str(folder))
    assert rep.library.table.rowCount() == 1
    cid = rep.library.table.item(0, 0).text()
    study = {"study_id": "ui1", "test_id": "bending.3point@1", "case_ids": ["bend_a_front"], "package_id": "pkg_a",
             "mesh_id": "aligned_hexa_v1", "metrics": ["stiffness"], "profile_id": "mock_test",
             "variants": [{"variant_id": "v1", "card_ids": [cid]}]}
    sp = tmp_path / "study.json"
    sp.write_text(json.dumps(study), encoding="utf-8")
    rep.study.path_edit.setText(str(sp))
    rep.study.run_btn.click()
    assert pump(lambda: rep.study.table.rowCount() == 1, 20.0)
    assert rep.study.table.item(0, 1).text() == "ok" and rep.study.open_btn.isEnabled()


def test_ui_and_service_submit_same_plan(make_window, project):
    app = project.app()
    win = make_window(app)
    rid = submit_auto(win, project.recipe_path)
    other = app.run_service.submit(RunRequest("recipe", project.recipe_path))
    a = (project.root / "runs" / rid / "snapshot" / "plan.json").read_bytes()
    b = (project.root / "runs" / str(other) / "snapshot" / "plan.json").read_bytes()
    assert a == b


class _FakeLauncher:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def launch(self, project_root: str) -> None:
        self.calls.append(project_root)


def test_pages_request_worker_through_run_service(make_window, project):
    from ap_pkg_matfit.bootstrap import AppOverrides, build_app

    fake = _FakeLauncher()
    app = build_app(project.root, "mock_test", AppOverrides(clock=project.clock, sleep=project.sleeper,
                                                            worker_launcher=fake))
    assert app.run_service.has_worker_launcher
    win = make_window(app)
    submit_auto(win, project.recipe_path)
    assert fake.calls == [str(project.root)]
    fit = win.pages["fit"]
    fit.picker.set_path(project.recipe_path)
    fit.load_btn.click()
    fit.submit_btn.click()
    assert fit.panel.run_id and len(fake.calls) == 2
    assert (project.root / "recipes" / "_fit_static_fit.yaml").is_file()   # ProjectService.save_recipe 경유


def test_real_worker_process_survives_window_and_reconnects(make_window, project, pump):
    """§7: UI는 요청만 남기고 분리된 worker 프로세스가 처리. 창을 닫아도 실행은 끝나고, 새 창이 이어받는다."""
    from ap_pkg_matfit.bootstrap import AppOverrides, build_app
    from ap_pkg_matfit.infrastructure.execution.local_worker import LocalWorkerLauncher, WorkerRegistry, pid_alive

    launcher = LocalWorkerLauncher(project.root, "mock_test", poll_interval_s=0.2, max_idle_s=60.0)
    app = build_app(project.root, "mock_test", AppOverrides(worker_launcher=launcher))
    try:
        win = make_window(app)
        got = []
        win.event_bridge.event_received.connect(got.append)
        rid = submit_auto(win, project.recipe_path)
        rec = launcher.wait_until_registered(60.0)
        assert rec is not None and pid_alive(rec.pid)
        assert pump(lambda: len(got) >= 1, 60.0)
        seen = max(e.seq for e in got)
        win.close()                                        # UI 종료: worker는 계속
        assert not win.event_bridge.is_running and pid_alive(rec.pid)
        ok = ("succeeded", "completed_with_warnings")
        assert pump(lambda: str(app.run_service.status(rid).status) in ok, 180.0)
        win2 = make_window(app)
        got2 = []
        win2.event_bridge.event_received.connect(got2.append)
        win2.attach_run(rid, after_seq=seen)
        # 실행 종료 뒤 worker가 리포트·발행 이벤트를 이어 쓸 수 있으므로 기대 목록은 매번 다시 읽는다.
        assert pump(lambda: [e.seq for e in got2] == [e.seq for e in app.run_service.events(rid, seen)], 20.0)
        assert WorkerRegistry(project.root).current().generation == 1
    finally:
        import os
        import signal

        rec = WorkerRegistry(project.root).current()
        if rec is not None and rec.pid and pid_alive(rec.pid):
            os.kill(rec.pid, signal.SIGTERM)
