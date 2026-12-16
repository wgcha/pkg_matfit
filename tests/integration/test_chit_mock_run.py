"""단계 8 Q5: 템플릿 chit_impact 프로젝트 → 컴파일·Mock 실행·model_only (계약 stage8-chit.md §Q5)."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.evaluations import ModelBuilder
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from tests.fixtures.chit_project import import_full_rig, link_summary_rig, make_chit_project
from tests.fixtures.make_project import submit_and_run

OK = (RunStatus.SUCCEEDED, RunStatus.COMPLETED_WITH_WARNINGS, RunStatus.GATE_BLOCKED)


@pytest.fixture()
def chit(tmp_path):
    return make_chit_project(tmp_path, v1=True)   # 옛 레시피 API 시험(D3b에서 조합 API로)


def _issues(app, path, profile=None):
    return app.run_service.validate_recipe(path, profile)


def _job_decks(root, run_id):
    return [json.loads(p.read_bytes()) for p in sorted((root / "runs" / run_id / "jobs").rglob("deck.json"))]


def test_template_mock_run(chit):
    app = chit.app()
    m = app.project_service.load()
    hashes = {c.test_recipe_hash for c in m.cases}
    assert len(hashes) == 1 and None not in hashes
    issues = _issues(app, chit.recipe_path)
    assert not [i for i in issues if i.severity == "error"]
    assert not any(i.path == "chit.rig_mesh_missing" for i in issues)      # 대역 rig은 메쉬 있음
    run_id = submit_and_run(app, chit.recipe_path)
    st = app.run_service.status(run_id)
    assert st.status in (RunStatus.SUCCEEDED, RunStatus.COMPLETED_WITH_WARNINGS), st
    plan = json.loads((chit.root / "runs" / run_id / "snapshot/plan.json").read_bytes())["plan"]
    assert [r["recipe_hash"] for r in plan["rig_recipes"]] == sorted(hashes)
    decks = _job_decks(chit.root, run_id)
    assert len(decks) >= 2
    assert len({d["mesh_fingerprint"] for d in decks}) == 1               # 모든 잡이 같은 모델
    assert {d["chit"]["recipe_hash"] for d in decks} == hashes
    assert {d["card_context"]["mid_range"][0] for d in decks} == {plan["rig_recipes"][0]["ids"]["mid"]}
    # 같은 레시피의 두 케이스(v0 다름)는 같은 model_id
    recipe = app.rig_recipes.confirmed("chit_rear_comp")
    mesh_spec = FileProfileCatalog(app.project_root).mesh("aligned_hexa_v1")
    b = ModelBuilder(app.registry, m.package("pkg_pop"), mesh_spec, {recipe.recipe_hash: recipe})
    ids = {b.build(c).model_id for c in m.cases}
    assert len(ids) == 1
    assert (chit.root / "runs" / run_id / "results/stage1/stage_result.json").is_file()


def test_model_only_and_preview(chit):
    app = chit.app()
    run_id = submit_and_run(app, chit.recipe_path, mode="model_only")
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    models = [p for p in (chit.root / "runs" / run_id / "models").iterdir() if p.is_dir()]
    assert len(models) == 1                                                 # 두 케이스 → 모델 1개
    summ = json.loads((models[0] / "model_summary.json").read_bytes())
    assert all(c["passed"] for c in summ["checks"]) and summ["model_id"] == models[0].name
    pv = app.run_service.model_preview(run_id, models[0].name)
    assert pv.rig_scene is not None and pv.rig_scene.boxes
    assert {p[2] for p in pv.parts} >= {"fixture", "board", "layer", "impactor"}
    assert pv.elements.shape[1] == 8 and pv.elements.max() < len(pv.nodes)


def test_compile_errors(chit):
    app = chit.app()
    ps = app.project_service
    m = ps.load()
    case = m.case("chit_25")
    # 미확정(없는 해시)
    ps.update_case(replace(case, test_recipe_hash="0" * 64))
    errs = [i for i in _issues(app, chit.recipe_path) if i.severity == "error"]
    assert any(i.path == "cases.chit_25.test_recipe" and i.code == ErrorCode.NOT_FOUND for i in errs)
    ps.update_case(case)
    # orientation 불일치
    ps.update_case(replace(case, orientation="front"))
    errs = [i for i in _issues(app, chit.recipe_path) if i.severity == "error"]
    assert any(i.path == "cases.chit_25.test_recipe" and "orientation" in i.message for i in errs)
    ps.update_case(case)
    assert not [i for i in _issues(app, chit.recipe_path) if i.severity == "error"]
    # 확정 뒤 패키지 형상 변경 → 재확정 필요
    pkg = m.package("pkg_pop")
    ps.update_package(replace(pkg, layers=(Layer("die", 0.25, "die"),) + pkg.layers[1:]))
    errs = [i for i in _issues(app, chit.recipe_path) if i.severity == "error"]
    assert {i.path for i in errs} >= {"cases.chit_25.test_recipe", "cases.chit_32.test_recipe"}
    with pytest.raises(MatfitError) as e:
        app.run_service.submit(RunRequest("recipe", chit.recipe_path))
    assert e.value.code == ErrorCode.INVALID_INPUT
    # 재료 모드(material_model)만 바꾸면 형상 해시 불변 → 통과
    ps.update_package(pkg)
    assert not [i for i in _issues(app, chit.recipe_path) if i.severity == "error"]


def test_link_errors(chit):
    app = chit.app()
    with pytest.raises(MatfitError) as e:
        app.project_service.link_rig_recipe(["chit_25"], "nope")
    assert e.value.code == ErrorCode.NOT_FOUND
    from ap_pkg_matfit.domain.specimens import CaseSpec
    app.project_service.add_case(CaseSpec("imp", "spec_pop", "impact.compact@1", "jig.impact.std@1", "front", None,
                                          "fit", (("end_time", 1e-3), ("mass", 1e-5), ("velocity", 1000.0))))
    with pytest.raises(MatfitError) as e:
        app.project_service.link_rig_recipe(["imp"], "chit_rear_comp")
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_summary_rig_mock_warns_lsdyna_errors(chit):
    app = chit.app()
    r = link_summary_rig(app)
    assert not r.rig_has_mesh
    issues = _issues(app, chit.recipe_path)
    assert not [i for i in issues if i.severity == "error"]
    assert any(i.path == "chit.rig_mesh_missing" and i.severity == "warning" for i in issues)
    run_id = submit_and_run(app, chit.recipe_path)
    assert app.run_service.status(run_id).status in OK
    errs = [i for i in _issues(app, chit.recipe_path, "local_dyna") if i.severity == "error"]
    assert errs


def test_frozen_plan_survives_draft_edit(chit):
    app = chit.app()
    run_id = app.run_service.submit(RunRequest("recipe", chit.recipe_path))
    old = app.project_service.load().case("chit_25").test_recipe_hash
    svc = app.rig_recipes
    d = svc.draft("chit_rear_comp")
    svc.save_draft(replace(d, chit=replace(d.chit, tip=replace(d.chit.tip, initial_gap_mm=0.02))))
    new = svc.confirm("chit_rear_comp")
    assert new.recipe_hash != old
    app.project_service.link_rig_recipe(["chit_25", "chit_32"], "chit_rear_comp")
    assert app.project_service.load().case("chit_25").test_recipe_hash == new.recipe_hash
    assert app.worker.run_once() == run_id
    assert app.run_service.status(run_id).status in OK
    assert {d["chit"]["recipe_hash"] for d in _job_decks(chit.root, run_id)} == {old}


def test_virtual_test_accepts_chit(chit):
    """단계 9부터 S9가 CHIT 케이스를 받는다(레시피 서비스 연결). 없는 카드는 그 설계안만 실패."""
    from ap_pkg_matfit.application.virtual_test_service import DesignStudySpec, DesignVariant

    app = chit.app()
    spec = DesignStudySpec("s1", "impact.chit@1", ("chit_25",), "pkg_pop", "aligned_hexa_v1",
                           (DesignVariant("v1", ("mc-x",), ""),), ("peak_force",))
    res = app.virtual_test_service.run_comparison(spec, app.profile_catalog.execution("mock_test"))
    assert [v.status for v in res.variants] == ["failed"]
    assert res.variants[0].error_codes == (str(ErrorCode.NOT_FOUND),)


def test_rig_board_recipe_confirms_and_runs(chit):
    """지그·PCB를 fixed로 두고 팁만 replace: 시험기 PCB 사용 레시피가 확정되고 Mock 실행이 끝난다(front).
    rear는 대역 시험기 받침판에 창이 없어 패키지가 시험기 지그와 겹친다(rig_clearance 실패)."""
    app = chit.app()
    rig_id = import_full_rig(app)                    # 시험기 안에 PCB·지그·팁이 있는 덱
    rec = app.rigs.get(rig_id)
    roles = {p.pid: ("replace" if p.name.strip().upper().startswith("TIP") else "fixed") for p in rec.model.parts}
    app.rigs.set_roles(rig_id, roles)
    rear = app.rig_recipes.new_draft("rig_pcb_rear", rig_id, "pkg_pop", "compression", "rear")
    prev = app.rig_recipes.generate(rear)
    assert not prev.ok and [c.name for c in prev.checks if not c.passed] == ["rig_clearance"]
    d = app.rig_recipes.new_draft("rig_pcb", rig_id, "pkg_pop", "compression", "front")
    assert d.chit.rig_board_pid > 0
    app.rig_recipes.save_draft(d)
    prev = app.rig_recipes.generate(d)
    assert prev.ok, [c for c in prev.checks if not c.passed]
    r = app.rig_recipes.confirm("rig_pcb")
    assert r.chit.rig_board_pid == d.chit.rig_board_pid
    assert app.rig_recipes.confirmed("rig_pcb").recipe_hash == r.recipe_hash
    for c in app.project_service.load().cases:      # 템플릿 케이스는 rear: front 레시피에 맞춘다
        if c.case_id in pt.CHIT_CASE_IDS:
            app.project_service.update_case(replace(c, orientation="front"))
    app.project_service.link_rig_recipe(pt.CHIT_CASE_IDS, r.recipe_id, r.recipe_hash)
    assert not [i for i in _issues(app, chit.recipe_path) if i.severity == "error"]
    run_id = submit_and_run(app, chit.recipe_path)
    assert app.run_service.status(run_id).status in OK


def test_standard_2stage_template_mock_run(tmp_path):
    """12-14: 표준 2단계 = 정적 굽힘(pkg_pop) Lock → CHIT. 두 단계 모두 Mock으로 끝까지 돈다."""
    from ap_pkg_matfit.domain.curves import BandSpec, CurveSeries
    from ap_pkg_matfit.domain.materials import ParameterSet
    from tests.fixtures.chit_project import ChitProject, register_truth
    from tests.fixtures.make_project import FakeClock, Sleeper, truth_curve

    root = tmp_path / "s"
    fx = ChitProject(root, "recipes/standard_2stage.yaml", FakeClock(), Sleeper())
    app = fx.app()
    pt.create_project(app.project_service, "standard_2stage", "d", "D", profile="mock_test", links=app.recipe_links)
    pt.add_chit_examples(app.project_service, app.recipe_links)
    p = root / fx.recipe_path
    p.write_text(p.read_text("utf-8").replace("max_evaluations: 30", "max_evaluations: 4")
                 .replace("max_evaluations: 24", "max_evaluations: 4"), "utf-8", newline="\n")
    register_truth(app)
    m = app.project_service.load()
    params = m.baseline.merged(ParameterSet.of({"die.static_e": 1.35e5, "emc.static_e": 2.1e4}))
    for c in m.cases:
        if c.test_id.startswith("bending"):
            t = truth_curve(app, m.package("pkg_pop"), c, params)
            reps = [CurveSeries(t.x, t.y * s, t.x_kind, t.y_kind, t.x_unit, t.y_unit, source_sha256=None,
                                synthetic=True, label=f"r{i + 1:02d}") for i, s in enumerate((0.99, 1.01))]
            app.project_service._register_dataset(c.case_id, reps, BandSpec())  # noqa: SLF001 - 시험 보조
    assert not [i for i in _issues(app, fx.recipe_path) if i.severity == "error"]
    run_id = submit_and_run(app, fx.recipe_path)
    assert app.run_service.status(run_id).status in OK
    for k in (1, 2):
        assert (root / "runs" / run_id / f"results/stage{k}/stage_result.json").is_file()
