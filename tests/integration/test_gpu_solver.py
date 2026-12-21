"""GPU Dyna 프로필(이슈 #34): 실행 명령·CSV 결과 판독·확정 카드 LS-DYNA 검증."""
from __future__ import annotations

import dataclasses
import json
import sys
import time
from pathlib import Path

import numpy as np
import pytest

from ap_pkg_matfit.application.evaluations import EvalRequest, EvaluationRunner, ModelBuilder
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.refs import WorkspaceRef
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from tests.fixtures.lsdyna_cases import card_ctx
from tests.fixtures.make_project import BASELINE, write_config_profile

FIX = Path(__file__).resolve().parents[1] / "fixtures"
FAKE_GPU = str(FIX / "fake_gpu_dyna.py")
FAKE_DYNA = str(FIX / "fake_lsdyna.py")
COMMON = {"solver_ref": "lsdyna@1", "executor": "local_process", "poll_interval_s": 0.05, "job_timeout_s": 60.0,
          "license_wait_s": 10.0, "backoff_s": 1.0, "lease_s": 60.0, "max_parallel_jobs": 2,
          "synthetic_allowed": True}
GPU = {**COMMON, "solver_mode": "gpu", "solver_command": [sys.executable, FAKE_GPU, "{input}", "--out", "{out}"],
       "license_patterns": [], "gpu_device": "cuda:1", "gpu_precision": "fp64", "verify_profile": "fake_dyna"}
DYNA = {**COMMON, "solver_command": [sys.executable, FAKE_DYNA, "i={input}"]}


def _machine(root, monkeypatch, profiles: dict) -> Path:
    path = root.parent / "machine_profile.json"
    path.write_text(json.dumps({"execution": profiles}), encoding="utf-8")
    monkeypatch.setenv("AP_PKG_MATFIT_MACHINE_PROFILE", str(path))
    return path


def _run_one(project, machine, pid: str, case: str = "bend_a_front", **spec_kw):
    app = project.app()
    catalog = FileProfileCatalog(project.root, machine_file=machine)
    profile = catalog.execution(pid)
    manifest = app.project_service.load()
    comps = app.registry.get("solver", "lsdyna@1").components(profile)
    builder = ModelBuilder(app.registry, manifest.packages[0], catalog.mesh("aligned_hexa_v1"))
    material = app.registry.get("material", "plastic_erosion@1").resolve(ParameterSet.of(BASELINE))
    spec = dataclasses.replace(manifest.case(case), **spec_kw) if spec_kw else manifest.case(case)
    req = EvalRequest(f"r1.static_fit.c0001.{case}", builder.build(spec), material, card_ctx(),
                      WorkspaceRef(f"runs/r1/jobs/static_fit.c0001.{case}"))
    (out,) = EvaluationRunner(comps, profile, LocalProjectFiles(project.root), project.clock, time.sleep).run([req])
    return out, project.root / f"runs/r1/jobs/static_fit.c0001.{case}/attempt-0001"


def test_gpu_profile_runs_and_reads_csv(project, monkeypatch):
    machine = _machine(project.root, monkeypatch, {"fake_gpu": {**GPU, "solver_command":
                                                               GPU["solver_command"] + ["--scale", "1.1"]}})
    out, wd = _run_one(project, machine, "fake_gpu")
    assert out.status == "finished", out
    fd = out.result.curve("force_displacement")
    assert np.allclose(fd.y, 50.0 * 1.1 * fd.x)          # 슬레이브(+z) → master(−z) → 부호 −1 매핑 → 양의 하중
    args = json.loads((wd / "gpu_args.json").read_text(encoding="utf-8"))
    assert args[0] == "main.k" and args[args.index("--out") + 1] == str(wd / "gpu")
    assert args[-3:] == ["--device", "cuda:1", "--fp64"]  # 프로필 장치·정밀도 인자
    for name in ("gpu_hist.csv", "gpu_fd.csv", "gpu_meta.json", "done.json"):
        assert (wd / name).is_file(), name
    assert not (wd / "rcforc").exists()


def test_gpu_elastic_punch_displacement_from_prescribed_node_set(project, monkeypatch):
    """탄성(Steel) 받침·압자: 압자 변위 채널은 nodout(안쪽 면 절점) → GPU `pm<k>_set<sid>_dof3_disp` 열."""
    machine = _machine(project.root, monkeypatch, {"fake_gpu": GPU})
    out, wd = _run_one(project, machine, "fake_gpu", support_material="steel", punch_material="steel")
    assert out.status == "finished", out
    head = (wd / "gpu_hist.csv").read_text(encoding="utf-8").splitlines()[0].split(",")
    assert any(h.startswith("pm1_set") and h.endswith("_dof3_disp") for h in head)
    assert not any(h.startswith("rb") for h in head)                # 강체 없음
    fd = out.result.curve("force_displacement")
    assert fd.x[-1] > 0 and np.allclose(fd.y, 50.0 * fd.x)          # −z 처방 변위 → 부호 −1 → 양의 변위


def test_gpu_elastic_punch_without_prescribed_columns_reports_reason(project, monkeypatch):
    machine = _machine(project.root, monkeypatch, {"fake_gpu": {**GPU, "solver_command":
                                                               GPU["solver_command"] + ["--no-pm"]}})
    out, _ = _run_one(project, machine, "fake_gpu", support_material="steel", punch_material="steel")
    assert out.status == "not_evaluated" and out.error_code == ErrorCode.OUTPUT_MISSING
    assert "punch_displacement" in out.detail and "pm<k>_set<sid>_dof<d>_disp" in out.detail


def test_gpu_impact_and_overflow_flag(project, monkeypatch):
    machine = _machine(project.root, monkeypatch, {"fake_gpu": {**GPU, "solver_command":
                                                               GPU["solver_command"] + ["--overflow"]}})
    out, _ = _run_one(project, machine, "fake_gpu", "impact_a_30")
    assert out.status == "finished"
    assert out.result.curve("force_time").x_unit == "s"
    assert "gpu_candidate_overflow" in out.result.quality_flags


def test_gpu_unsupported_keyword_message_in_failure(project, monkeypatch):
    machine = _machine(project.root, monkeypatch, {"fake_gpu": {**GPU, "max_attempts": 1, "solver_command":
                                                               GPU["solver_command"] + ["--unsupported",
                                                                                        "*MAT_FOO"]}})
    out, wd = _run_one(project, machine, "fake_gpu")
    assert out.status == "failed" and out.error_code == ErrorCode.NUMERICAL_FAILURE
    done = json.loads((wd / "done.json").read_text(encoding="utf-8"))
    assert "unsupported keyword *MAT_FOO" in done["detail"]


def _mock_gpu(project, verify: str = "mock_test") -> None:
    base = json.loads((Path(__file__).resolve().parents[2] / "src/ap_pkg_matfit/resources/profiles/execution/"
                       "mock_test.json").read_text(encoding="utf-8"))
    write_config_profile(project.root, "execution", "mock_gpu",
                         {**base, "solver_mode": "gpu", "verify_profile": verify})


def test_run_with_gpu_profile_verifies_final_cards_with_lsdyna(project):
    _mock_gpu(project)
    app = project.app()
    run_id = app.run_service.submit(RunRequest("recipe", project.recipe_path, profile_id="mock_gpu"))
    assert app.worker.run_once() == run_id
    assert app.run_service.status(run_id).status in ("succeeded", "completed_with_warnings")
    rd = project.root / "runs" / run_id
    plan = json.loads((rd / "snapshot/plan.json").read_text(encoding="utf-8"))["plan"]
    assert plan["verify_profile"]["profile_id"] == "mock_test"
    paths = list(rd.glob("results/**/lsdyna_check.json"))
    checks = [json.loads(p.read_text(encoding="utf-8")) for p in paths]
    assert {c["stage_id"] for c in checks} == {"static_fit", "impact_fit"}
    for path, c in zip(paths, checks):
        assert c["gpu_profile"] == "mock_gpu" and c["lsdyna_profile"] == "mock_test"
        assert c["cases"] and all(x["status"] == "compared" for x in c["cases"])
        assert all(abs(x["diff"]["nrmse_pct"]) < 1e-6 for x in c["cases"])   # 같은 Mock 솔버 → 차이 0
        assert c["candidate_id"] and "다시 최적화하지 않는다" in c["note"]
        curves = path.parent / "lsdyna_check_curves.csv"
        assert {"gpu", "lsdyna"} <= {ln.split(",")[1] for ln in curves.read_text(encoding="utf-8").splitlines()[1:]}
    frozen = json.loads((rd / "results/frozen_result.json").read_text(encoding="utf-8"))
    assert {x["stage_id"] for x in frozen["lsdyna_checks"]} == {"static_fit", "impact_fit"}
    codes = [e.message_code for e in app.run_service.events(run_id, 0)]
    assert "LSDYNA_CHECK_STARTED" in codes and codes.count("LSDYNA_CHECK_FINISHED") == 2
    jobs = sorted(p.name for p in (rd / "jobs").iterdir() if p.name.split(".")[1].endswith("_lsdyna"))
    assert len(jobs) == 4                                  # Stage 2개 × 케이스 2개
    app.publish_service.publish(run_id)
    html = next((rd / "publish").glob("*.html")).read_text(encoding="utf-8")
    assert "LS-DYNA 검증 (GPU 대비)" in html and "mock_gpu" in html and "+0.00%" in html


def test_gpu_run_without_lsdyna_verify(project):
    _mock_gpu(project)
    app = project.app()
    run_id = app.run_service.submit(RunRequest("recipe", project.recipe_path, profile_id="mock_gpu",
                                               lsdyna_verify=False))
    assert app.worker.run_once() == run_id
    rd = project.root / "runs" / run_id
    assert not list(rd.glob("results/**/lsdyna_check.json"))
    plan = json.loads((rd / "snapshot/plan.json").read_text(encoding="utf-8"))["plan"]
    assert "verify_profile" not in plan
    assert "lsdyna_checks" not in json.loads((rd / "results/frozen_result.json").read_text(encoding="utf-8"))


def test_cpu_profile_plan_unchanged(project):
    app = project.app()
    run_id = app.run_service.submit(RunRequest("recipe", project.recipe_path))
    plan = json.loads((project.root / "runs" / run_id / "snapshot/plan.json").read_text(encoding="utf-8"))["plan"]
    assert "verify_profile" not in plan and "gpu_device" not in plan["profile"]


@pytest.mark.parametrize("verify, msg", [("", "LS-DYNA 검증용 솔버 실행 설정이 없다"), ("mock_gpu", "CPU")])
def test_gpu_verify_profile_required_and_cpu(project, verify, msg):
    _mock_gpu(project, verify)
    app = project.app()
    with pytest.raises(MatfitError) as e:
        app.run_service.submit(RunRequest("recipe", project.recipe_path, profile_id="mock_gpu"))
    assert msg in e.value.message
    issues = app.run_service.validate_recipe(project.recipe_path, "mock_gpu")
    assert any(msg in i.message for i in issues)
    assert not [i for i in app.run_service.validate_recipe(project.recipe_path, "mock_gpu", lsdyna_verify=False)
                if i.severity == "error"]
    assert app.run_service.profile_for(project.recipe_path, "mock_gpu").solver_mode == "gpu"
