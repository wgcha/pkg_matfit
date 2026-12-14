"""UI 스모크(offscreen): 창·페이지 전환·제출→이벤트→완료·취소·재접속·종료."""
from __future__ import annotations

import threading
import time

from PySide6.QtCore import QObject, QTimer, Slot

from ap_pkg_matfit.application.events import MessageCode
from ap_pkg_matfit.application.run_service import RunRequest
from tests.fixtures.cards import EMC, card_text, write_card_folder

TABS = ("env", "model", "data", "stage", "monitor", "report")


def submit_auto(win, recipe_path: str) -> str:
    """'4. 최적화 계획'에서 레시피를 고르고 [이 계획으로 실행] → 5번 탭으로 옮겨 그 실행을 보여 준다."""
    st = win.pages["stage"]
    st.picker.choose(recipe_path)                       # 고르면 바로 불러와 검증
    assert st.verdict.text() == "검증 통과", st.result_label.text()
    st.run_btn.click()
    page = win.pages["auto"]
    assert page.panel.run_id, st.message.text()
    assert win.tabs.currentWidget() is win.pages["monitor"]
    assert win.pages["monitor"].run_id == page.panel.run_id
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


def test_plan_run_stops_on_validation_error(make_window, project):
    """[이 계획으로 실행]: 검증 오류면 제출하지 않고 4번 탭에 머물며 오류를 보인다."""
    app = project.app()
    win = make_window(app)
    st = win.pages["stage"]
    win.tabs.setCurrentWidget(st)
    st.picker.choose(project.recipe_path)
    # 굽힘 시험 레시피 미연결 경고 2건(단계 13)은 검증 통과
    assert st.table.rowCount() == 2 and st.verdict.text() == "검증 통과" and st.issue_table.rowCount() == 2
    st.table.item(0, 0).setText("static_fit_x")
    assert st.verdict.text() == "저장 안 된 변경"
    bad = (project.root / project.recipe_path).read_text(encoding="utf-8").replace("id: standard_2stage", "id: Bad Id!")
    (project.root / "recipes" / "bad.yaml").write_text(bad, encoding="utf-8")
    st.picker.choose("recipes/bad.yaml")
    assert "오류" in st.verdict.text() and st.issue_table.rowCount() > 0, st.result_label.text()
    assert st.run_plan() is None
    assert win.tabs.currentWidget() is st and "검증 오류" in st.message.text()
    assert list(app.run_service.list_runs()) == [] and win.pages["auto"].panel.run_id is None


def test_run_list_select_and_report_tab_auto_refresh(make_window, project, pump):
    """5번 탭 실행 목록(최신순)에서 고르면 그 실행을 보여 주고 이벤트를 처음부터 이어받는다. 6번 탭은 열면 갱신."""
    app = project.app()
    win = make_window(app)
    first = submit_auto(win, project.recipe_path)
    other = str(app.run_service.submit(RunRequest("recipe", project.recipe_path)))   # 화면 밖(CLI 등)에서 제출
    auto = win.pages["auto"]
    assert other not in auto.run_ids()
    win.tabs.setCurrentWidget(win.pages["data"])
    win.tabs.setCurrentWidget(win.pages["monitor"])            # 탭을 열면 목록을 다시 읽는다
    assert auto.run_ids() == [other, first]
    assert auto.run_table.item(0, 1).text() == "standard_2stage" and auto.run_table.item(0, 2).text() == "최적화"
    assert auto.run_table.item(1, 0).isSelected()               # 지금 보고 있는 실행
    got = []
    win.event_bridge.event_received.connect(got.append)
    auto.select_run(other)
    assert auto.panel.run_id == other and win.pages["monitor"].run_id == other
    assert win.event_bridge.run_id == other and auto.run_table.item(0, 0).isSelected()
    assert pump(lambda: [e.seq for e in got if e.run_id == other][:1] == [1], 10.0)   # 0부터 이어받기
    # 6번 탭: 새로고침 버튼 없이 탭을 열면 실행 목록·상태를 다시 읽는다
    third = str(app.run_service.submit(RunRequest("recipe", project.recipe_path)))
    rep = win.pages["report"]
    assert rep.run_combo.findData(third) < 0
    win.tabs.setCurrentWidget(rep)
    assert rep.run_combo.findData(third) >= 0 and not hasattr(rep, "refresh_btn")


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
    assert rep.publish_btn.text() == "물성 카드 내보내기"
    rep.publish_btn.click()
    assert "내보내기 완료(approved)" in rep.message.text(), rep.message.text()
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


def test_closed_window_is_destroyed_and_leaves_no_live_timer(qapp, make_window, project, pump):
    """닫은 창은 지워진다(WA_DeleteOnClose, UI 스레드의 지연 삭제): 프로젝트를 바꿀 때 옛 창의 그래프·타이머가 숨은 채
    남아 다시 그리면 새 창의 이벤트 루프가 멈칫한다(이벤트 루프 응답 시험이 전체 실행에서만 가끔 실패한 원인).
    상태 조회 스레드의 타이머도 그 스레드 안에서 멈추고 지운다(다른 스레드에서 지울 때 Qt 경고 없음)."""
    import shiboken6
    from PySide6.QtCore import QCoreApplication, QEvent, Qt

    win = make_window(project.app())
    rid = submit_auto(win, project.recipe_path)
    run_worker_thread(app := win.app)
    assert pump(lambda: app.run_service.status(rid).status.value in ("succeeded", "completed_with_warnings"), 20.0)
    poller = win.event_bridge._poller                                   # noqa: SLF001
    assert win.testAttribute(Qt.WA_DeleteOnClose) and shiboken6.isValid(poller)
    chart = win.pages["monitor"].panel.overlay
    win.close()
    assert not shiboken6.isValid(poller)                                # 스레드가 끝나며 함께 지움
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)      # 앱에서는 이벤트 루프가 하는 일
    assert not shiboken6.isValid(win) and not shiboken6.isValid(chart)


def test_closed_window_releases_its_python_objects(qapp, project):
    """지운 창의 파이썬 객체(페이지·그래프·앱 서비스)도 풀린다. 상태 조회 브리지가 창의 자식이 아니면 창을 지운 뒤에도 브리지가
    남고, 거기 연결된 람다(창을 잡음)를 C++ 연결이 쥐고 있어 GC가 순환을 끊지 못한다 — 프로젝트를 바꿀 때마다 닫은 창의 객체가
    수만 개씩 쌓여 전체 GC가 1초를 넘게 길어졌다(이벤트 루프 응답 시험이 전체 실행에서만 실패한 원인)."""
    import gc
    import weakref

    import shiboken6
    from PySide6.QtCore import QCoreApplication, QEvent

    from ap_pkg_matfit.ui.main_window import MainWindow

    win = MainWindow(project.app(), poll_interval_ms=50)
    win.show()
    qapp.processEvents()
    refs = [weakref.ref(o) for o in (win, win.event_bridge, win.pages["monitor"].panel.overlay.figure)]
    win.close()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert not shiboken6.isValid(win)
    del win
    gc.collect()
    assert [r() for r in refs] == [None, None, None]


class _JobOwner(QObject):
    """패널 흉내: 배경 작업(QThread)을 자식으로 갖고, 끝난 작업의 결과 처리(UI 스레드, 큐 연결)가 다음 작업을 이어 시작한다
    (소형충격 [시험 레시피 확정]의 미리보기 → 확정)."""

    def __init__(self, parent, *gates: threading.Event) -> None:
        super().__init__(parent)
        self.gates = list(gates)
        self.tasks: list = []

    def start(self) -> None:
        from ap_pkg_matfit.ui._tasks import BackgroundTask

        gate = self.gates[len(self.tasks)]
        t = BackgroundTask(lambda: gate.wait(30), self)
        self.tasks.append(t)
        if len(self.tasks) < len(self.gates):
            t.finished.connect(self.start_next)
        t.start()

    @Slot()
    def start_next(self) -> None:
        self.start()

    def release_all(self) -> None:
        import shiboken6

        for g in self.gates:
            g.set()
        for t in self.tasks:
            if shiboken6.isValid(t):
                t.wait(10000)


def _deferred_delete_done(win) -> bool:
    import shiboken6
    from PySide6.QtCore import QCoreApplication, QEvent

    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)      # 앱에서는 이벤트 루프가 하는 일
    return not shiboken6.isValid(win)


def test_project_switch_while_background_job_runs_defers_window_delete(qapp, make_window, project, pump):
    """프로젝트를 바꿔 옛 창을 닫을 때 배경 작업(설계안 비교·시험 패널 생성/확정)이 오래 돌고 있으면 창 삭제를 작업이 끝날
    때까지 미룬다: 실행 중인 QThread를 창과 함께 지우면 Qt가 프로세스를 중단한다("Destroyed while thread is still
    running"). 닫기는 기다리지 않고 바로 돌아오고, 끝난 작업의 결과 처리가 새 작업을 이어 시작하면 그것도 기다린 뒤,
    모두 끝나면 창이 지워진다(닫은 창이 남지 않게)."""
    from ap_pkg_matfit.ui import main_window as mw

    old = make_window(project.app())
    owner = _JobOwner(old.pages["report"].study, threading.Event(), threading.Event())
    owner.start()
    try:
        new = make_window(project.app())                               # 프로젝트 전환: 새 창을 열고 옛 창을 닫는다
        t0 = time.monotonic()
        old.close()
        assert time.monotonic() - t0 < 5.0                              # 작업을 기다리느라 UI를 막지 않는다
        assert not _deferred_delete_done(old) and owner.tasks[0].isRunning()
        assert id(old) in mw._DEFERRED and not old.event_bridge.is_running  # noqa: SLF001 - 상태 조회는 멈췄다
        owner.gates[0].set()
        assert pump(lambda: len(owner.tasks) == 2 and owner.tasks[1].isRunning(), 10.0)
        assert not _deferred_delete_done(old)                           # 이어 시작한 작업도 기다린다
        owner.gates[1].set()
        assert pump(lambda: _deferred_delete_done(old), 10.0)
        assert id(old) not in mw._DEFERRED and not _deferred_delete_done(new)  # noqa: SLF001
    finally:
        owner.release_all()


def test_close_handles_finished_job_result_before_deleting(qapp, make_window, project, pump):
    """작업이 막 끝나 결과 처리가 아직 큐에 있을 때 창을 닫아도, 그 처리가 이어 시작하는 작업까지 보고 삭제를 정한다
    (결과 처리가 삭제 뒤에 돌아 새 작업을 시작하면 실행 중인 채 지워진다)."""
    old = make_window(project.app())
    owner = _JobOwner(old.pages["report"].study, threading.Event(), threading.Event())
    owner.start()
    try:
        owner.gates[0].set()
        assert owner.tasks[0].wait(10000) and len(owner.tasks) == 1   # 끝났지만 결과 처리(다음 작업 시작)는 큐에 있다
        old.close()
        assert len(owner.tasks) == 2 and owner.tasks[1].isRunning()
        assert not _deferred_delete_done(old)
        owner.gates[1].set()
        assert pump(lambda: _deferred_delete_done(old), 10.0)
    finally:
        owner.release_all()


def test_app_exit_while_background_job_runs_exits_cleanly(tmp_path):
    """마지막 창을 닫아 앱이 끝날 때 배경 작업이 아직 돌고 있어도 프로세스가 중단되지 않는다(종료 정리 전에 기다린다)."""
    import os
    import subprocess
    import sys
    import textwrap
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    script = tmp_path / "exit_probe.py"
    script.write_text(textwrap.dedent(f"""
        import time
        from pathlib import Path
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        qapp = QApplication([])
        from ap_pkg_matfit.ui.main_window import MainWindow
        from ap_pkg_matfit.ui._tasks import BackgroundTask
        from tests.fixtures.make_project import make_project
        win = MainWindow(make_project(Path({str(tmp_path / "p")!r}), budgets=(6, 4)).app(), poll_interval_ms=50)
        win.show()
        study = win.pages["report"].study
        study._task = BackgroundTask(lambda: time.sleep(1.5), study)
        study._task.start()
        QTimer.singleShot(50, win.close)
        qapp.exec()
        print("loop done", study._task.isRunning(), flush=True)
    """), encoding="utf-8")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen",
               PYTHONPATH=os.pathsep.join([str(root / "src"), str(root), os.environ.get("PYTHONPATH", "")]))
    r = subprocess.run([sys.executable, str(script)], cwd=root, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    assert "loop done True" in r.stdout                                 # 루프가 끝날 때 작업은 아직 돌고 있었다
    assert "Destroyed while thread" not in r.stderr


def test_model_page_mesh_results(make_window, project, pump):
    app = project.app()
    win = make_window(app)
    page = win.pages["model"].bend
    page.picker.set_path(project.recipe_path)
    page.cases.item(0).setCheckState(__import__("PySide6.QtCore", fromlist=["Qt"]).Qt.Checked)
    page.generate_btn.click()                              # [미리보기]: 치수 자동 저장 → model_only 제출
    assert page.panel.run_id, page.message.text()
    run_worker_thread(app)
    assert pump(lambda: page.model_combo.count() == 1, 15.0)
    assert " bend_a_front · " in page.model_combo.itemText(0)
    t = page.check_table                                   # 공통 검사 표: 항목/결과/값/기준/상세
    assert t.rowCount() >= 5 and all(t.item(r, 1).text() == "통과" for r in range(t.rowCount()))
    assert page.check_summary.text().startswith(f"검사 {t.rowCount()}개 전부 통과")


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


def test_bend_recipe_confirm_after_model_generate(make_window, project, pump):
    """단계 13: [미리보기] 성공·검사 통과 → [시험 레시피 확정] 활성 → 확정·연결 → 조건 변경 시 다시 비활성."""
    from PySide6.QtCore import Qt

    app = project.app()
    win = make_window(app)
    page = win.pages["model"].bend
    br = page.recipe
    assert not br.confirm_btn.isEnabled()
    page.picker.set_path(project.recipe_path)
    page.cases.item(0).setCheckState(Qt.Checked)
    page.generate_btn.click()
    run_worker_thread(app)
    assert pump(lambda: br.confirm_btn.isEnabled(), 15.0), br.confirm_btn.toolTip()
    # 확정 전: '이번 확정으로 연결될 케이스' = 미리보기 대상(레시피 조건) 중 미연결 → 기본 체크
    assert [t.case_id for t in br.targets_list()] == ["bend_a_front"] and br.checked_targets() == ["bend_a_front"]
    assert br.confirm(), br.message.text()
    case = app.project_service.load().case("bend_a_front")
    assert case.bend_recipe_id == "bend_std" and case.bend_recipe_hash
    # 확정 목록 열(두 시험 같음): 시험 레시피 / 해시 / 확정 시각 / 조건 / 연결 케이스
    assert [br.table.horizontalHeaderItem(c).text() for c in range(br.table.columnCount())] == \
        ["시험 레시피", "해시", "확정 시각", "조건", "연결 케이스"]
    assert br.table.rowCount() == 1 and br.table.item(0, 4).text() == "bend_a_front"
    assert br.table.item(0, 3).text() == "1개(전면)" and br.table.item(0, 2).text() != "-"
    page._conditions_changed()
    assert not br.confirm_btn.isEnabled()


def test_pkg_save_reenables_bend_confirm(make_window, project, pump):
    """확정 뒤 PKG 형상 변경 [PKG 저장] → 3점굽힘 안내 띠·단계 ②③ ⚠ + [시험 레시피 확정] 활성 →
    누르면 [미리보기]·검사부터 돌리고 통과하면 확정·새 확정본 연결."""
    from dataclasses import replace

    from ap_pkg_matfit.ui.pages.recipe_steps import DONE, REDO

    app = project.app()
    ps = app.project_service
    r = app.bend_recipes.confirm("bend_std", project.recipe_path, ("bend_a_front",))
    ps.link_bend_recipe(("bend_a_front",), "bend_std", r.recipe_hash)
    win = make_window(app)
    mp = win.pages["model"]
    page = mp.bend
    page.picker.set_path(project.recipe_path)
    br, st = page.recipe, page.steps
    assert not br.confirm_btn.isEnabled() and page.notice.isHidden()
    assert st.states == [DONE, DONE, DONE] and "bend_std@" in st.text()
    ed = mp.package_editor
    pkg = ed.package()
    la = pkg.layers[0]
    ed.load(replace(pkg, layers=(replace(la, thickness_mm=la.thickness_mm * 1.5),) + pkg.layers[1:]))
    mp.refresh_steps()
    assert st.states[0] == REDO                                   # 저장 안 된 PKG
    assert mp.save_package(), mp.pkg_message.text()
    assert "다시" in mp.pkg_message.text()
    assert not page.notice.isHidden() and "bend_a_front" in page.notice.text()
    assert br.confirm_btn.isEnabled()
    assert st.states == [DONE, REDO, REDO] and "재확정 필요" in st.text()
    assert page.state_badge.text() == "재확정 필요"
    assert page.confirm()                                         # 미리보기부터
    run_worker_thread(app)
    assert pump(lambda: ps.load().case("bend_a_front").bend_recipe_hash != r.recipe_hash, 20.0), page.message.text()
    assert page.notice.isHidden()
    assert st.states == [DONE, DONE, DONE]


def test_jig_edit_after_confirm_needs_reconfirm(make_window, project, pump):
    """확정 뒤 지그 값을 고치면(저장 전이라도) 안내 띠·③ ⚠ 재확정 필요·확정 버튼 활성."""
    from ap_pkg_matfit.ui.pages.recipe_steps import REDO

    app = project.app()
    r = app.bend_recipes.confirm("bend_std", project.recipe_path, ("bend_a_front",))
    app.project_service.link_bend_recipe(("bend_a_front",), "bend_std", r.recipe_hash)
    win = make_window(app)
    page = win.pages["model"].bend
    br = page.recipe
    assert not br.confirm_btn.isEnabled()
    sp = next(iter(page.jig_editor.spins["bending.3point@1"].values()))
    sp.setValue(sp.value() + 1.0)
    assert br.confirm_btn.isEnabled() and not page.notice.isHidden()
    assert page.steps.states[1:] == [REDO, REDO]
    assert "bend_std@" in page.steps.text()
    assert page.state_badge.text() == "미확정 변경"


def test_bend_reconfirm_takes_stale_cases_of_the_same_recipe_only(make_window, project):
    """PKG를 바꿔 두 굽힘 레시피의 연결 케이스가 모두 재확정 대상일 때, 한 레시피를 다시 확정하면 조건에는 미리보기 대상과
    그 레시피 ID에 연결된 케이스만 넣는다. 다른 레시피에 연결된 케이스를 넣으면 (기본 체크가 아니라) 연결은 그대로여서
    재확정 안내가 계속 뜬다 — 그 케이스는 자기 레시피를 다시 확정할 때 함께 들어가고, 그러면 안내가 사라진다."""
    from dataclasses import replace

    from PySide6.QtCore import Qt

    front, rear = "bend_a_front", "bend_a_rear"
    app = project.app()
    svc, ps = app.bend_recipes, app.project_service
    r = svc.confirm("bend_std", project.recipe_path, (front,))
    ps.link_bend_recipe([front], "bend_std", r.recipe_hash)
    o = svc.confirm("bend_other", project.recipe_path, (rear,))
    ps.link_bend_recipe([rear], "bend_other", o.recipe_hash)
    pkg = ps.load().packages[0]
    la = pkg.layers[0]
    ps.update_package(replace(pkg, layers=(replace(la, thickness_mm=la.thickness_mm * 1.5),) + pkg.layers[1:]))
    win = make_window(app)
    page = win.pages["model"].bend
    br = page.recipe
    page.picker.set_path(project.recipe_path)
    for i in range(page.cases.count()):                 # 미리보기 대상: 없음
        page.cases.item(i).setCheckState(Qt.Unchecked)
    br.refresh_ids(select="bend_std")
    assert set(br.refresh_stale()) == {front, rear}
    assert br.condition_ids() == [front]                # bend_other에 연결된 rear는 넣지 않는다
    assert [(t.case_id, t.default) for t in br.targets_list()] == [(front, True)]
    assert br.confirm(), br.message.text()
    assert [c.case_id for c in svc.confirmed("bend_std").conditions] == [front]
    assert set(br.refresh_stale()) == {rear} and not br.notice.isHidden()      # rear는 bend_other의 몫
    br.refresh_ids(select="bend_other")
    assert br.condition_ids() == [rear]
    assert br.confirm(), br.message.text()
    assert br.refresh_stale() == () and br.notice.isHidden()
    assert ps.load().case(rear).bend_recipe_id == "bend_other"


def test_bend_confirm_links_only_checked_cases(make_window, project, pump):
    """3점굽힘 확정 목록 "이번 확정으로 연결될 케이스"(소형충격과 같은 규칙): 체크를 푼 조건 케이스는 레시피 조건에는
    들어가도 연결하지 않는다."""
    from PySide6.QtCore import Qt

    app = project.app()
    win = make_window(app)
    page = win.pages["model"].bend
    br = page.recipe
    page.picker.set_path(project.recipe_path)
    for i in range(page.cases.count()):
        page.cases.item(i).setCheckState(Qt.Checked)
    page.generate_btn.click()
    run_worker_thread(app)
    assert pump(lambda: br.confirm_btn.isEnabled(), 20.0), br.confirm_btn.toolTip()
    assert [t.case_id for t in br.targets_list()] == ["bend_a_front", "bend_a_rear"]
    assert br.set_target("bend_a_rear", False) and br.checked_targets() == ["bend_a_front"]
    assert br.confirm(), br.message.text()
    ps = app.project_service
    r = app.bend_recipes.confirmed("bend_std")
    assert {c.case_id for c in r.conditions} == {"bend_a_front", "bend_a_rear"}
    assert ps.load().case("bend_a_front").bend_recipe_hash == r.recipe_hash
    assert ps.load().case("bend_a_rear").bend_recipe_id is None
    assert "체크하지 않은 bend_a_rear" in br.message.text()
    assert br.table.item(0, 3).text() == "2개(전면·후면)" and br.table.item(0, 4).text() == "bend_a_front"
