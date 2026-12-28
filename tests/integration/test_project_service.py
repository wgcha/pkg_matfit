from __future__ import annotations

import json

import pytest

from ap_pkg_matfit.application.ports import ImportSpec
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.worker import main as worker_main


def test_import_dataset_normalizes_and_links_case(project, tmp_path):
    app = project.app()
    srcs = []
    for i, s in enumerate((1.0, 1.02)):
        p = tmp_path / f"rep{i}.csv"
        rows = "\n".join(f"{d / 1000.0},{s * 40.0 * d / 1000.0}" for d in range(0, 1001, 50))
        p.write_text("disp_m,force_kN\n" + rows + "\n", encoding="utf-8")  # m, kN → mm, N
        srcs.append(p)
    spec = ImportSpec("disp_m", "force_kN", "mm", "kN", "displacement")
    obs = app.project_service.import_dataset(srcs, spec, "bend_a_front", qc_group="cal1",
                                             qc_values=(10.0, 10.05, 9.98))
    assert obs.dataset_id.startswith("ds-") and obs.case_id == "bend_a_front"
    assert obs.target.y_unit == "N" and obs.target.y.max() == pytest.approx(1000.0 * 40.0 * 1.01)
    assert not obs.target.synthetic and obs.band is not None and obs.band.n_curves == 2
    assert obs.qc is not None and obs.qc.verdict == "pass"
    base = project.root / "inputs" / "normalized" / obs.dataset_id
    for name in ("curves.csv", "band.csv", "target.csv", "meta.json"):
        assert (base / name).is_file()
    assert len(list((project.root / "inputs" / "raw").iterdir())) == 2
    assert app.project_service.load().case("bend_a_front").dataset_id == obs.dataset_id
    assert app.project_service.observation("bend_a_front").dataset_id == obs.dataset_id
    # 실측(비합성) 데이터셋: 비합성 프로필 검사 통과 대상
    assert json.loads((base / "meta.json").read_bytes())["synthetic"] is False


def test_unit_system_mismatch_rejected(project):
    p = project.root / "project.json"
    data = json.loads(p.read_bytes())
    data["unit_system"] = "kg-m-s"
    p.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(MatfitError) as e:
        project.app().project_service.load()
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_check_environment_and_validate_recipe(project):
    app = project.app()
    assert list(app.project_service.check_environment("mock_test")) == []
    issues = app.project_service.check_environment("local_dyna")
    assert [i.path for i in issues] == ["solver_command"]  # 단계 4: lsdyna@1 등록, 솔버 경로 미설정
    # 오류 없음. 굽힘 시험 레시피 미연결은 경고만(단계 13)
    assert {i.path for i in app.run_service.validate_recipe(project.recipe_path)} <= {"bend.recipe_unlinked"}
    bad = app.run_service.validate_recipe(project.recipe_path, profile_id="local_dyna")
    assert [i.path for i in bad] == ["execution_profile.solver_command"]      # 실행 명령이 없을 뿐, 합성 데이터라서 막지는 않는다
    with pytest.raises(MatfitError) as e:
        app.run_service.status("run-x")
    assert e.value.code == ErrorCode.NOT_FOUND


def test_worker_entry_point_runs_queued_model(project):
    app = project.app()
    run_id = app.run_service.submit(RunRequest("model_only", project.recipe_path, case_ids=("bend_a_front",)))
    assert worker_main(["--project", str(project.root), "--profile", "mock_test", "--once"]) == 0
    assert app.run_service.status(run_id).status == "succeeded"


def test_save_recipe_only_under_recipes(project):
    ps = project.app().project_service
    ref = ps.save_recipe("recipes/_fit_static_fit.yaml", "id: x\n한글: 1\n")
    p = project.root / "recipes" / "_fit_static_fit.yaml"
    assert p.read_bytes() == "id: x\n한글: 1\n".encode("utf-8") and ref.kind == "recipe"
    for bad in ("project.json", "recipes/../project.json", "recipes/x.txt", "../recipes/a.yaml", "recipes/",
                "C:/recipes/a.yaml"):
        with pytest.raises(MatfitError) as ei:
            ps.save_recipe(bad, "x")
        assert ei.value.code == ErrorCode.INVALID_INPUT
