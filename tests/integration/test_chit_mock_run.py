"""단계 8 Q5: 템플릿 chit_impact 프로젝트 → 컴파일·Mock 실행·model_only (계약 stage8-chit.md §Q5, 단계 18 조합 API)."""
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
from tests.fixtures.chit_project import import_full_rig, link_summary_method, make_chit_project
from tests.fixtures.make_project import submit_and_run

OK = (RunStatus.SUCCEEDED, RunStatus.COMPLETED_WITH_WARNINGS, RunStatus.GATE_BLOCKED)


@pytest.fixture()
def chit(tmp_path):
    return make_chit_project(tmp_path)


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
    recipe = app.rig_recipes.confirmed(pt.CHIT_COMBO_ID)
    mesh_spec = FileProfileCatalog(app.project_root).mesh("aligned_hexa_v1")
    b = ModelBuilder(app.registry, m.package("pkg_pop"), mesh_spec, {recipe.recipe_hash: recipe})
    ids = {b.build(c).model_id for c in m.cases}
    assert len(ids) == 1
    assert (chit.root / "runs" / run_id / "results/stage1/stage_result.json").is_file()


def test_pin_tip_is_confirmed_and_run(chit):
    """돌출 핀형 팁(계약 stage8-chit §7): 저장 → 재확정 → 실행까지 이어지고, 확정본을 다시 읽어도 핀이 남는다."""
    app = chit.app()
    old = app.rig_recipes.confirmed(pt.CHIT_COMBO_ID)
    m = app.rig_recipes.method(pt.CHIT_METHOD_ID)
    tip = replace(m.chit.tip, pin_diameter_mm=4.0, pin_length_mm=8.0, cap_radius_mm=2.5)
    mesh = replace(m.chit.mesh, tip_cap_size_mm=0.4, tip_cap_angle_deg=6.0)
    app.recipe_links.save_method("rig", replace(m, chit=replace(m.chit, tip=tip, mesh=mesh)))
    [res] = app.recipe_links.confirm_combos("rig", pt.CHIT_METHOD_ID, ["pkg_pop"])
    assert res.error is None
    again = chit.app()                                                    # 파일에서 다시 읽는다
    new = again.rig_recipes.confirmed(pt.CHIT_COMBO_ID)
    assert new.recipe_hash != old.recipe_hash and new.chit.tip == tip
    assert again.rig_recipes.method(pt.CHIT_METHOD_ID).chit.tip == tip
    assert not [i for i in _issues(again, chit.recipe_path) if i.severity == "error"]
    run_id = submit_and_run(again, chit.recipe_path)
    assert again.run_service.status(run_id).status in OK
    decks = _job_decks(chit.root, run_id)
    assert decks and {d["chit"]["recipe_hash"] for d in decks} == {new.recipe_hash}
    assert {d["chit"]["asm"]["tip"]["pin_diameter"] for d in decks} == {4.0}


def test_copied_method_on_the_same_package_runs_side_by_side(chit):
    """복사한 방법과 원래 방법으로 같은 PKG를 확정하면 해시가 같다. 두 확정본이 한 계획에 실리고 각 케이스가 풀린다."""
    from ap_pkg_matfit.application.virtual_test_service import DesignStudySpec

    app = chit.app()
    before = [r.recipe_id for r in app.run_service.compile_plan(chit.recipe_path)[0].rig_recipes]
    copy = app.rig_recipes.copy_method(pt.CHIT_METHOD_ID)
    app.rig_recipes.set_applies_to(copy.method_id, ("pkg_pop",))
    assert app.recipe_links.confirm_combos("rig", copy.method_id, ["pkg_pop"])[0].error is None
    app.recipe_links.assign_case("chit_32", copy.method_id, "pkg_pop")
    cases = {c.case_id: (c.test_recipe_id, c.test_recipe_hash) for c in app.project_service.load().cases}
    ids = [pt.CHIT_COMBO_ID, f"{copy.method_id}--pkg_pop"]
    assert [cases["chit_25"][0], cases["chit_32"][0]] == ids and cases["chit_25"][1] == cases["chit_32"][1]
    plan = app.run_service.compile_plan(chit.recipe_path)[0]
    assert before == ids[:1] and [r.recipe_id for r in plan.rig_recipes] == sorted(ids)
    run_id = submit_and_run(app, chit.recipe_path)
    assert app.run_service.status(run_id).status in OK, app.run_service.status(run_id)
    assert {d["case"]["test_recipe_id"] for d in _job_decks(chit.root, run_id)} == set(ids)
    assert app.publish_service.publish(run_id).files
    m = app.project_service.load()                                          # 설계안 비교도 두 케이스를 함께 조립한다
    models = app.virtual_test_service._package_models(                      # noqa: SLF001
        DesignStudySpec("s1", "impact.chit@1", ("chit_25", "chit_32"), "pkg_pop", "aligned_hexa_v1", (), ("peak_force",)),
        m, m.package("pkg_pop"), app.profile_catalog.execution("mock_test")).models
    assert [b.case.test_recipe_id for b in models] == ids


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
        app.project_service.link_recipe("rig", ["chit_25"], "nope")
    assert e.value.code == ErrorCode.NOT_FOUND
    from ap_pkg_matfit.domain.specimens import CaseSpec
    app.project_service.add_case(CaseSpec("imp", "spec_pop", "impact.compact@1", "jig.impact.std@1", "front", None,
                                          "fit", (("end_time", 1e-3), ("mass", 1e-5), ("velocity", 1000.0))))
    with pytest.raises(MatfitError) as e:
        app.project_service.link_recipe("rig", ["imp"], pt.CHIT_COMBO_ID)
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_summary_rig_mock_warns_lsdyna_errors(chit):
    app = chit.app()
    r = link_summary_method(app)
    assert not r.rig_has_mesh
    issues = _issues(app, chit.recipe_path)
    assert not [i for i in issues if i.severity == "error"]
    assert any(i.path == "chit.rig_mesh_missing" and i.severity == "warning" for i in issues)
    run_id = submit_and_run(app, chit.recipe_path)
    assert app.run_service.status(run_id).status in OK
    errs = [i for i in _issues(app, chit.recipe_path, "local_dyna") if i.severity == "error"]
    assert errs


def test_frozen_plan_survives_method_edit(chit):
    app = chit.app()
    run_id = app.run_service.submit(RunRequest("recipe", chit.recipe_path))
    old = app.project_service.load().case("chit_25").test_recipe_hash
    svc, links = app.rig_recipes, app.recipe_links
    m = svc.method(pt.CHIT_METHOD_ID)
    links.save_method("rig", replace(m, chit=replace(m.chit, tip=replace(m.chit.tip, initial_gap_mm=0.02))))
    (res,) = links.confirm_combos("rig", pt.CHIT_METHOD_ID, ["pkg_pop"])
    assert res.error is None and res.snapshot.recipe_hash != old
    assert set(res.linked) == set(pt.CHIT_CASE_IDS)                 # 확정이 조건 케이스를 새 확정본으로 옮긴다
    assert app.project_service.load().case("chit_25").test_recipe_hash == res.snapshot.recipe_hash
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
    rr, links = app.rig_recipes, app.recipe_links
    links.save_method("rig", rr.new_method("rig_pcb_rear", rig_id, "compression", "rear", applies_to=("pkg_pop",)))
    prev = rr.generate_combo("rig_pcb_rear", "pkg_pop")
    assert not prev.ok and [c.name for c in prev.checks if not c.passed] == ["rig_clearance"]
    m = rr.new_method("rig_pcb", rig_id, "compression", "front", applies_to=("pkg_pop",))
    assert m.chit.rig_board_pid > 0
    links.save_method("rig", m)
    prev = rr.generate_combo("rig_pcb", "pkg_pop")
    assert prev.ok, [c for c in prev.checks if not c.passed]
    (res,) = links.confirm_combos("rig", "rig_pcb", ["pkg_pop"])
    assert res.error is None
    r = res.snapshot
    assert r.chit.rig_board_pid == m.chit.rig_board_pid and r.recipe_id == "rig_pcb--pkg_pop"
    assert rr.confirmed("rig_pcb--pkg_pop").recipe_hash == r.recipe_hash
    for cid in pt.CHIT_CASE_IDS:        # 템플릿 케이스(rear 방법)를 front 방법 조건으로 옮긴다(방향 맞춤 + 연결)
        links.assign_case(cid, "rig_pcb", "pkg_pop")
    for c in app.project_service.load().cases:
        if c.case_id in pt.CHIT_CASE_IDS:
            assert (c.orientation, c.test_recipe_id, c.test_recipe_hash) == ("front", r.recipe_id, r.recipe_hash)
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
