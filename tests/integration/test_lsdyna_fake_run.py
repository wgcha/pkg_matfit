from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np

from ap_pkg_matfit.application.evaluations import EvalRequest, EvaluationRunner, ModelBuilder
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from tests.fixtures.lsdyna_cases import card_ctx
from tests.fixtures.make_project import BASELINE, write_config_profile

FAKE = str(Path(__file__).resolve().parents[1] / "fixtures" / "fake_lsdyna.py")
FAKE_PROFILE = {"solver_ref": "lsdyna@1", "executor": "local_process",
                "solver_command": [sys.executable, FAKE, "i={input}"], "poll_interval_s": 0.05,
                "job_timeout_s": 60.0, "license_wait_s": 10.0, "backoff_s": 1.0, "lease_s": 60.0,
                "max_parallel_jobs": 2, "synthetic_allowed": True}


def _machine(root, monkeypatch, pid: str, prof: dict):
    """머신 경로(solver_command)는 머신 프로필에서만 받는다(단계 4 후속 4)."""
    import json
    path = root.parent / "machine_profile.json"
    path.write_text(json.dumps({"execution": {pid: prof}}), encoding="utf-8")
    monkeypatch.setenv("AP_PKG_MATFIT_MACHINE_PROFILE", str(path))
    return path


def test_model_only_with_lsdyna_profile(project, monkeypatch):
    _machine(project.root, monkeypatch, "fake_dyna", FAKE_PROFILE)
    app = project.app()
    assert list(app.project_service.check_environment("fake_dyna")) == []
    run_id = app.run_service.submit(RunRequest("model_only", project.recipe_path, profile_id="fake_dyna",
                                               case_ids=("bend_a_front", "impact_a_30")))
    assert app.worker.run_once() == run_id
    assert app.run_service.status(run_id).status == "succeeded"
    models = sorted((project.root / "runs" / run_id / "models").iterdir())
    assert len(models) == 2
    for m in models:
        main = (m / "main.k").read_text(encoding="utf-8").splitlines()
        assert main[2] == "model.k"
        assert (m / "model.k").read_text(encoding="utf-8").startswith("*KEYWORD\n*TITLE\n")
        assert "*MAT_ELASTIC_TITLE" in (m / "material.k").read_text(encoding="utf-8")


def test_stage1_one_candidate_with_fake_solver(project, monkeypatch):
    machine = _machine(project.root, monkeypatch, "fake_dyna", FAKE_PROFILE)
    app = project.app()
    catalog = FileProfileCatalog(project.root, machine_file=machine)
    profile = catalog.execution("fake_dyna")
    files = LocalProjectFiles(project.root)
    manifest = app.project_service.load()
    comps = app.registry.get("solver", "lsdyna@1").components(profile)
    builder = ModelBuilder(app.registry, manifest.packages[0], catalog.mesh("aligned_hexa_v1"))
    model = app.registry.get("material", "plastic_erosion@1")
    material = model.resolve(ParameterSet.of(BASELINE).merged(ParameterSet.of({"die.static_e": 1.2e5})))
    reqs = [EvalRequest(f"r1.static_fit.c0001.{cid}", builder.build(manifest.case(cid)), material, card_ctx(),
                        WorkspaceRef(f"runs/r1/jobs/static_fit.c0001.{cid}"))
            for cid in ("bend_a_front", "impact_a_30")]
    outcomes = EvaluationRunner(comps, profile, files, project.clock, time.sleep).run(reqs)
    assert [o.status for o in outcomes] == ["finished", "finished"]
    fd = outcomes[0].result.curve("force_displacement")
    assert fd.x[-1] == np.float64(1.0) and np.allclose(fd.y, 50.0 * fd.x)
    ft = outcomes[1].result.curve("force_time")
    assert ft.x_unit == "s" and ft.x[-1] == np.float64(0.001)
    assert outcomes[0].result.termination == "normal"
    wd = project.root / "runs/r1/jobs/static_fit.c0001.bend_a_front/attempt-0001"
    for name in ("main.k", "material.k", "rcforc", "rbdout", "done.json", "solver.stdout.log"):
        assert (wd / name).is_file(), name
    assert (project.root / "runs/r1/models").is_dir()   # model.k 공유 폴더


def test_early_termination_is_not_evaluated(project, monkeypatch):
    """조기 종료(종료 시각 90% 전) 결과는 평가에 쓰지 않고 판정 불가(not_evaluated, OUTPUT_MISSING)."""
    from ap_pkg_matfit.domain.errors import ErrorCode
    prof = {**FAKE_PROFILE, "solver_command": [sys.executable, FAKE, "i={input}", "--early"]}
    machine = _machine(project.root, monkeypatch, "fake_early", prof)
    app = project.app()
    catalog = FileProfileCatalog(project.root, machine_file=machine)
    profile = catalog.execution("fake_early")
    manifest = app.project_service.load()
    comps = app.registry.get("solver", "lsdyna@1").components(profile)
    builder = ModelBuilder(app.registry, manifest.packages[0], catalog.mesh("aligned_hexa_v1"))
    material = app.registry.get("material", "plastic_erosion@1").resolve(ParameterSet.of(BASELINE))
    req = EvalRequest("r1.static_fit.c0001.bend_a_front", builder.build(manifest.case("bend_a_front")), material,
                      card_ctx(), WorkspaceRef("runs/r1/jobs/static_fit.c0001.bend_a_front"))
    (out,) = EvaluationRunner(comps, profile, LocalProjectFiles(project.root), project.clock, time.sleep).run([req])
    assert out.status == "not_evaluated" and out.error_code == ErrorCode.OUTPUT_MISSING and out.result is None


def test_solver_command_in_project_profile_is_issue(project):
    """(단계 4 후속 4) 프로젝트 실행 프로필에 solver_command → Issue(머신 프로필에서만)."""
    import pytest
    from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
    write_config_profile(project.root, "execution", "fake_dyna", FAKE_PROFILE)
    app = project.app()
    issues = list(app.project_service.check_environment("fake_dyna"))
    assert [i.path for i in issues] == ["solver_command"] and issues[0].code == ErrorCode.INVALID_INPUT
    with pytest.raises(MatfitError) as e:
        app.run_service.submit(RunRequest("model_only", project.recipe_path, profile_id="fake_dyna"))
    assert e.value.code == ErrorCode.INVALID_INPUT and e.value.issues[0].path == "solver_command"
    # 나머지 필드만 있는 프로젝트 프로필은 허용(머신 경로 없음 → 환경 점검이 미설정 Issue)
    write_config_profile(project.root, "execution", "fake_dyna",
                         {k: v for k, v in FAKE_PROFILE.items() if k != "solver_command"})
    assert [i.message for i in app.project_service.check_environment("fake_dyna")][0].startswith("솔버 경로 미설정")


def test_solver_command_in_project_defaults_or_recipe_is_issue(project):
    import json

    import pytest
    from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
    from ap_pkg_matfit.infrastructure.files.recipe_io import load_recipe_text
    (project.root / "config" / "project_defaults.json").write_text(
        json.dumps({"execution": {"solver_command": ["C:/LSDYNA/lsdyna.exe"]}}), encoding="utf-8")
    app = project.app()
    paths = [i.path for i in app.project_service.check_environment("mock_test")]
    assert "project_defaults.solver_command" in paths
    text = (project.root / project.recipe_path).read_text(encoding="utf-8")
    with pytest.raises(MatfitError) as e:
        load_recipe_text(text + "solver_command: [C:/LSDYNA/lsdyna.exe]\n", "yaml")
    assert e.value.code == ErrorCode.INVALID_INPUT and e.value.issues[0].path == "solver_command"