"""CLI와 UI 경로(App.run_service.submit)가 같은 레시피에서 같은 plan을 만든다."""
from __future__ import annotations

import io
import json
from contextlib import redirect_stdout

from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.cli import main


def _plan_hash(project, run_id: str) -> str:
    plan = json.loads((project.root / "runs" / run_id / "snapshot" / "plan.json").read_bytes())
    return plan.get("plan_hash") or json.dumps(plan, sort_keys=True)


def test_cli_and_ui_path_produce_same_plan(project):
    buf = io.StringIO()
    with redirect_stdout(buf):
        assert main(["--project", str(project.root), "run", "submit", project.recipe_path]) == 0
    cli_id = buf.getvalue().strip().splitlines()[-1]
    app = project.app()
    ui_id = app.run_service.submit(RunRequest("recipe", project.recipe_path))
    assert cli_id != ui_id
    assert _plan_hash(project, cli_id) == _plan_hash(project, str(ui_id))
    assert app.run_service.status(cli_id).status == app.run_service.status(ui_id).status
