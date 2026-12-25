"""실행 전 검사(QA): 이 PC에서 해석을 돌리는 솔버 실행 설정(local_process)에 LS-DYNA 실행 명령이 비어 있으면 계획 검사가 막는다 —
전에는 검사를 통과하고 실행하면 모든 후보가 '솔버 시작 실패'로 끝난 뒤 5번 탭에는 '합격 기준 미달'만 보였다. 4번 탭 검사
(`validate_recipe`)·제출·에이전트 `plan_validate`가 같은 컴파일을 쓴다. 모델 생성만(model_only)과 Mock은 막지 않는다."""
from __future__ import annotations

from pathlib import Path

import pytest

from ap_pkg_matfit.agent.registry import dumps
from ap_pkg_matfit.agent.spec import Mode
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.application.recipe_compiler import NO_SOLVER_MSG
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.errors import MatfitError
from tests.fixtures.agent_host import make_host
from tests.fixtures.make_project import RECIPE_PATH, make_project

DYNA = "recipes/dyna.yaml"
PATH = "execution_profile.solver_command"


@pytest.fixture
def project(tmp_path):  # noqa: ANN001, ANN201
    """Mock 계획(`standard_2stage`)과 솔버 실행 설정만 local_dyna로 바꾼 같은 계획."""
    fx = make_project(tmp_path / "p", budgets=(4, 4), validation=False)
    text = (fx.root / RECIPE_PATH).read_text(encoding="utf-8")
    assert "execution_profile: mock_test" in text
    (fx.root / DYNA).write_text(text.replace("execution_profile: mock_test", "execution_profile: local_dyna"),
                                encoding="utf-8")
    return fx


def _paths(issues) -> dict[str, str]:  # noqa: ANN001
    return {i.path: i.message for i in issues}


def test_an_empty_solver_command_blocks_the_plan_check_and_the_submit(project):
    app = project.app()
    assert _paths(app.run_service.validate_recipe(DYNA)).get(PATH) == NO_SOLVER_MSG.format("local_dyna")
    with pytest.raises(MatfitError) as e:
        app.run_service.submit(RunRequest("recipe", DYNA))
    assert PATH in _paths(e.value.issues)
    assert PATH not in _paths(app.run_service.validate_recipe(RECIPE_PATH))         # Mock은 막지 않는다
    cases = tuple(c.case_id for c in app.project_service.load().cases)
    app.run_service.compile_models(DYNA, cases[:1])                                 # 모델 생성만은 솔버를 돌리지 않는다


def test_a_registered_command_passes(project):
    app = project.app()
    app.profile_catalog.save_machine_execution("local_dyna", {"solver_command": ["lsdyna", "i={input}"]})
    assert PATH not in _paths(app.run_service.validate_recipe(DYNA))


def test_the_agent_plan_check_says_the_same(project, tmp_path, monkeypatch):
    hf = make_host(tmp_path / "host", monkeypatch)
    app = hf.host.open_project(Path(project.root))
    out = build_toolset().call(hf.ctx(app, Mode.READ_ONLY), "plan_validate", {"recipe_path": DYNA, "mode": "recipe"})
    assert out["ok"] and out["data"]["valid"] is False, dumps(out)
    assert NO_SOLVER_MSG.format("local_dyna") in [i["message"] for i in out["data"]["issues"]], dumps(out)
