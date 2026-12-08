from __future__ import annotations

from ap_pkg_matfit.application.events import MessageCode, RunStatus
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.infrastructure.solvers.mock import MockOptions
from tests.fixtures.make_project import submissions


def test_cancel_queued_is_immediate(project):
    app = project.app()
    run_id = app.run_service.submit(RunRequest("recipe", project.recipe_path))
    app.run_service.cancel(run_id)
    assert app.run_service.status(run_id).status == RunStatus.CANCELLED
    assert app.worker.run_once() is None
    assert submissions(project.root, run_id) == []


def test_cancel_while_running_stops_new_submissions(project):
    holder: dict[str, str] = {}
    calls: list[str] = []

    def on_submit(job_id: str) -> None:
        calls.append(job_id)
        if len(calls) == 1:
            app.run_service.cancel(holder["run_id"])

    app = project.app(MockOptions(on_submit=on_submit))
    holder["run_id"] = run_id = app.run_service.submit(RunRequest("recipe", project.recipe_path))
    assert app.worker.run_once() == run_id
    st = app.run_service.status(run_id)
    assert st.status == RunStatus.CANCELLED
    assert len(calls) == 1 and len(submissions(project.root, run_id)) == 1
    codes = [e.message_code for e in app.run_service.events(run_id, 0)]
    assert codes[-1] == MessageCode.RUN_CANCELLED
    assert not (project.root / "runs" / run_id / "results" / "stage1" / "stage_result.json").exists()
