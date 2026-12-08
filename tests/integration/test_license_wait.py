from __future__ import annotations

from ap_pkg_matfit.application.events import MessageCode, RunStatus
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.solvers.mock import MockOptions
from tests.fixtures.make_project import submit_and_run


def test_license_wait_then_retry_succeeds(project):
    wait = FileProfileCatalog(project.root).execution("mock_test").license_wait_s
    app = project.app(MockOptions(license_busy_polls=2))
    run_id = submit_and_run(app, project.recipe_path)
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    assert project.sleeper.calls.count(wait) == 2
    events = list(app.run_service.events(run_id, 0))
    waits = [e for e in events if e.message_code == MessageCode.LICENSE_WAIT]
    assert len(waits) == 2 and all(e.state == "waiting_license" for e in waits)
    i = events.index(waits[-1])
    assert any(e.message_code == MessageCode.JOB_STARTED for e in events[i + 1:])


def test_license_retries_exhausted_fails_run(project):
    app = project.app(MockOptions(license_busy_polls=100))
    run_id = submit_and_run(app, project.recipe_path)
    st = app.run_service.status(run_id)
    assert st.status == RunStatus.FAILED and st.error_code == "LICENSE_UNAVAILABLE"
    app.run_service.resume(run_id)  # 재시도 가능 오류 → 재개 가능
    assert app.run_service.status(run_id).status == RunStatus.QUEUED
