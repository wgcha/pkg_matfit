"""테이프 정적 템플릿 `tape_static`(계약 stage27c-tape-tab §8): 만들자마자 실행할 수 있는가, 예시 값이면 네 변수가 모두 정해지는가,
씨앗을 바꿔도 합격하는가, CLI와 에이전트 도구로 각각 승인·발행까지 가는가. 치수·재료 값은 일반 예시값, 솔버는 Mock이다."""
from __future__ import annotations

import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.approval_service import ApprovalDecision, make_decision_id
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.bootstrap import App, AppOverrides, build_app
from ap_pkg_matfit.cli import main
from ap_pkg_matfit.domain.cohesive import ModeLaw
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.domain.tape_case import GPU_MSG
from ap_pkg_matfit.domain.tape_identify import identify
from ap_pkg_matfit.domain.tape_plan import ArmElastic, beam_case
from ap_pkg_matfit.domain.tape_static import TapeStaticJig, build_assembly
from tests.fixtures.agent_project import agent_world
from tests.fixtures.make_project import FakeClock, Sleeper

RECIPE = "recipes/tape_static.yaml"
STAGE = "tape_fit"
COMBOS = {"dcb_1": "tape_std--dcb_demo", "enf_1": "tape_std--enf_demo"}
FITTED = ("tape.coh_g1c", "tape.coh_g2c", "tape.coh_s0", "tape.coh_t0")


def _open(root: Path, clock: FakeClock | None = None) -> App:
    return build_app(root, "mock_test", AppOverrides(clock=clock or FakeClock(), sleep=Sleeper(), launch_worker=False))


@pytest.fixture(scope="module")
def made(tmp_path_factory) -> Path:  # noqa: ANN001
    """실제 솔버 프로필을 고른 채 만든 템플릿 프로젝트(GUI의 기본 상태)."""
    base = tmp_path_factory.mktemp("tape_static_tpl")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))
        app = _open(base / "p")
        pt.create_project(app.project_service, "tape_static", "demo", "Demo", "local_dyna", links=app.recipe_links)
    return base / "p"


@pytest.fixture()
def root(made, tmp_path) -> Path:  # noqa: ANN001
    return Path(shutil.copytree(made, tmp_path / "p", ignore=shutil.ignore_patterns(".runtime")))


# ---------------------------------------------------------------- 만든 상태

def test_everything_is_in_place(root):
    app = _open(root)
    m = app.project_service.load()
    assert [(p.package_id, p.tape.kind) for p in m.packages] == [("dcb_demo", "dcb"), ("enf_demo", "enf")]
    assert m.default_profile == "mock_test" and m.bounds_auto and m.search_bounds == ()
    assert [(s.combo_id, s.state, s.cases) for s in app.recipe_links.combo_table("tape")] == [
        (rid, "확정", (cid,)) for cid, rid in COMBOS.items()]
    for case in m.cases:
        assert case.test_recipe_id == COMBOS[case.case_id]
        obs = app.project_service.observation(case.case_id)
        assert obs.target.synthetic and len(obs.replicates) == 2 and not case.end_time_manual
        assert obs.target.x[-1] == pytest.approx(dict(pt._TAPE_CURVES)[case.case_id])               # noqa: SLF001
        assert 0.95 * dict(case.load)["velocity"] * dict(case.load)["end_time"] == pytest.approx(obs.target.x[-1])
    assert app.project_service.refresh_auto_end_times([c.case_id for c in m.cases]) == ()           # 하중이 이미 맞다
    assert (root / "tape_recipes" / "tape_std" / "method.json").is_file() and not (root / "bend_recipes").exists()


def test_only_the_yield_reminder_is_left_as_a_warning(root):
    """판이 탄성 재료라 항복 응력을 모른다는 안내 말고는 경고가 없다(특히 '파괴 에너지를 정할 수 없습니다')."""
    app = _open(root)
    issues = app.run_service.validate_recipe(RECIPE, None)
    assert [(i.severity, i.path) for i in issues] == [
        ("warning", f"cases.{c}.deck.arm.yield") for c in ("dcb_1", "enf_1")], issues
    plan, profile, _w = app.run_service.compile_plan(RECIPE)
    assert profile.profile_id == "mock_test" and len(plan.stages) == 1
    assert plan.stages[0].max_evaluations == 40 and app.recipe_links.plan_package(COMBOS).message == ""


@pytest.mark.parametrize("values", [pt.TAPE_EXAMPLE_VALUES, {k.partition(".")[2]: v for k, v in pt._TAPE_BASELINE.items()}],  # noqa: SLF001
                         ids=["answer", "start"])
def test_the_four_values_can_all_be_decided(values):
    b = pt._TAPE_BASELINE                                                                           # noqa: SLF001
    arm = ArmElastic(b["arm.static_e"], b["arm.nu"], b["arm.rho"])
    laws = {"dcb": ModeLaw(b["tape.coh_e"], values["coh_t0"], values["coh_g1c"]),
            "enf": ModeLaw(b["tape.coh_g"], values["coh_s0"], values["coh_g2c"])}
    for (_cid, end_mm), (_pid, coupon) in zip(pt._TAPE_CURVES, pt._TAPE_COUPONS):                   # noqa: SLF001
        found = {x.name: x.status for x in identify(beam_case(build_assembly(coupon, TapeStaticJig()), arm),
                                                    laws[coupon.kind], end_mm)}
        assert (found["strength"], found["energy"]) == ("fit", "fit"), (coupon.kind, found)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_other_seeds_pass_too(root, seed):
    path = root / RECIPE
    path.write_text(path.read_text(encoding="utf-8").replace("seed: 7\n", f"seed: {seed}\n"), encoding="utf-8", newline="\n")
    app = _open(root)
    rid = app.run_service.submit(RunRequest("recipe", RECIPE))
    assert app.worker.run_once() == rid and app.run_service.status(rid).status == RunStatus.SUCCEEDED
    assert app.run_reader.stage_digest(rid, STAGE)["gate"]["outcome"] == "passed"


def test_the_example_runs_on_a_real_solver_but_not_on_gpu(root, monkeypatch):
    """예시 데이터(가상)는 실제 솔버 프로필에서 경고만 하고, 테이프 요소는 GPU 프로필이 거절한다."""
    machine = root.parent / "machine.json"
    real = {"solver_ref": "lsdyna@1", "executor": "local_process", "solver_command": ["dyna", "i={input}"]}
    machine.write_text(json.dumps({"execution": {"real": real, "gpu": {**real, "solver_mode": "gpu"}}}), encoding="utf-8")
    monkeypatch.setenv("AP_PKG_MATFIT_MACHINE_PROFILE", str(machine))
    app = _open(root)
    issues = app.run_service.validate_recipe(RECIPE, profile_id="real")
    assert [i.severity for i in issues if "가상 시험 데이터" in i.message] == ["warning"]
    assert not [i for i in issues if i.severity == "error"]
    with pytest.raises(MatfitError) as e:
        app.run_service.compile_plan(RECIPE, "gpu")
    assert any(GPU_MSG in i.message for i in e.value.issues), [i.message for i in e.value.issues]


def test_example_curves_need_the_made_up_mark(root):
    app = _open(root)
    curves = [replace(c, synthetic=False) for c in pt._tape_curves(pt._TAPE_COUPONS[0][1], 5.0, pt._TAPE_BASELINE)]    # noqa: SLF001
    with pytest.raises(MatfitError) as e:
        app.project_service.add_example_curves("dcb_1", curves)
    assert e.value.code == ErrorCode.INVALID_INPUT


# ---------------------------------------------------------------- CLI로 끝까지

def test_cli_runs_the_template_to_publish(root, capsys):
    def cli(*argv: str) -> str:
        capsys.readouterr()
        code = main(["--project", str(root), *argv])
        out = capsys.readouterr()
        assert code == 0, (argv, out)
        return out.out.strip()

    before = (root / "project.json").read_bytes()
    assert "모두 확정되어 있습니다" in cli("recipe-combo", "confirm", "--kind", "tape", "tape_std")
    assert "대상 시편이" in cli("recipe-combo", "confirm", "--kind", "tape", "tape_std")
    assert "검사 통과" in cli("recipe", "validate", RECIPE)
    rid = cli("run", "submit", RECIPE).splitlines()[-1]
    assert (root / "project.json").read_bytes() == before                      # 하중이 이미 맞으면 아무것도 쓰지 않는다
    cli("worker", "--once")
    assert "succeeded" in cli("run", "status", rid)
    cli("approve", rid, "--verdict", "approved", "--reviewer", "eng.kim", "--reason", "검토 완료")
    cli("publish", rid)
    out = root / "runs" / rid / "publish"
    card = (out / "material.k").read_text(encoding="utf-8")
    assert "*MAT_COHESIVE_MIXED_MODE_ELASTOPLASTIC_RATE" in card and (out / "report.html").is_file()


def test_cli_submit_matches_the_load_to_the_new_arm(root, capsys):
    """판의 재료 값을 고치면 진동 주기가 바뀐다: 실행 요청이 하중을 끝 변위는 그대로 다시 맞춘다."""
    app = _open(root)
    ps = app.project_service
    old = {c.case_id: dict(c.load) for c in ps.load().cases}
    m = ps.load()
    stiff = {**m.baseline.as_dict(), "arm.static_e": 2.0 * m.baseline.as_dict()["arm.static_e"]}
    ps.save(replace(m, baseline=ParameterSet.of(stiff)))
    assert {c.case_id: dict(c.load) for c in ps.load().cases} == old
    assert main(["--project", str(root), "run", "submit", RECIPE]) == 0
    new = {c.case_id: dict(c.load) for c in ps.load().cases}
    for c in COMBOS:
        assert new[c]["end_time"] == pytest.approx(old[c]["end_time"] / 2 ** 0.5, rel=1e-3)
        assert new[c]["velocity"] * new[c]["end_time"] == pytest.approx(old[c]["velocity"] * old[c]["end_time"])
    run = next((root / "runs").iterdir())
    assert str(new["dcb_1"]["velocity"]) in (run / "snapshot" / "plan.json").read_text(encoding="utf-8")


# ---------------------------------------------------------------- 에이전트 도구로 끝까지

def test_agent_runs_the_template_and_a_person_publishes(tmp_path, monkeypatch):
    parent = tmp_path / "projects"
    parent.mkdir()
    w = agent_world(tmp_path, monkeypatch, project=False, policy={"v": 1, "project_dirs": [str(parent)], "input_dirs": []})
    made = w.ok("project_create", {"parent_dir": str(parent), "project_id": "tape_demo", "template_id": "tape_static",
                                   "profile_id": "local_dyna"})
    assert (made["profile_id"], made["recipe_path"], made["cases_n"]) == ("mock_test", RECIPE, 2)
    root = Path(made["project_root"])
    h = made["manifest_hash"]

    def write(name: str, **args) -> dict:  # noqa: ANN003
        nonlocal h
        out = w.ok(name, {**args, "expected_manifest_hash": h})
        h = out["manifest_hash"]
        return out

    assert {p["package_id"] for p in w.ok("package_get")["packages"]} == {"dcb_demo", "enf_demo"}
    st = w.ok("combo_status", {"kind": "tape"})
    assert [(c["combo_id"], c["state"]) for c in st["combos"]] == [(rid, "confirmed") for rid in COMBOS.values()]
    pv = w.ok("model_preview", {"kind": "tape", "method_id": "tape_std", "package_id": "enf_demo"})
    assert pv["ok"] and [m["model_id"] for m in pv["models"]] == ["tape_std--enf_demo"] and pv["models"][0]["nodes_n"] > 0

    # 지그 값 하나를 고치면 그 값을 쓰는 시편만 다시 확정한다
    values = {v["path"]: v["value"] for v in w.ok("method_get", {"kind": "tape", "method_id": "tape_std"})["values"]}
    assert values["jig.dcb.block_length_mm"] == 20.0
    got = w.ok("method_get", {"kind": "tape", "method_id": "tape_std", "prefix": "jig.dcb"})
    done = write("method_patch", kind="tape", method_id="tape_std", base_hash=got["base_hash"], reconfirm=True,
                 changes=[{"path": "jig.dcb.block_length_mm", "value": "18"}])
    assert done["reconfirm_packages"] == ["dcb_demo"]
    conf = write("combo_confirm", kind="tape", method_id="tape_std", package_ids=["dcb_demo"])
    assert conf["results"][0]["ok"] and conf["results"][0]["linked_case_ids"] == ["dcb_1"]
    new = write("case_add", kind="tape", condition_id="tape_std", package_id="enf_demo", role="validation")
    assert new["linked"] and new["combo_state"] == "confirmed"

    bounds = write("bounds_set", bounds=[{"key": "tape.coh_g2c", "lower": 0.6, "upper": 1.6}])
    assert "NONDEFAULT_BOUNDS:tape.coh_g2c" in bounds["flags"]
    val = w.ok("plan_validate", {"recipe_path": RECIPE})
    assert val["valid"] and val["estimate"]["jobs"] == 80 and val["policy"]["verdict"] == "allowed"
    rid = w.ok("run_submit", {"recipe_path": RECIPE, "expected_manifest_hash": h})["run_id"]
    assert w.run_once() == rid
    wait = w.ok("run_wait", {"run_id": rid, "timeout_s": 0})
    assert (wait["finished"], wait["status"]) == (True, "succeeded")
    dig = w.ok("result_stage_digest", {"run_id": rid, "stage_id": STAGE})
    assert dig["gate"]["outcome"] == "passed" and tuple(sorted(p["key"] for p in dig["best"]["params"])) == FITTED
    assert {m["name"] for c in dig["cases"] for m in c["metrics"]} == {"stiffness", "max_load", "absorbed_energy"}
    ex = w.ok("result_export", {"run_id": rid})
    assert {f["path"] for f in ex["files"]} >= {"report.html", "curves/dcb_1.csv", "curves/enf_1.csv"}

    # 승인·발행은 사람만 한다: 도구가 없고, 사람이 화면에서 하는 서비스로 끝난다
    app, now = w.app, "2026-12-31T00:00:00.000000Z"
    frozen = app.approval_service.frozen_result_hash(rid)
    did = make_decision_id(now, {"run_id": rid, "verdict": "approved", "reviewer": "eng.kim"})
    app.approval_service.record(rid, ApprovalDecision(did, rid, "manual", "approved", "eng.kim", now, "검토 완료", frozen))
    assert app.publish_service.publish(rid, archive=False).status_label == "approved"
    assert "*MAT_COHESIVE" in (root / "runs" / rid / "publish" / "material.k").read_text(encoding="utf-8")


def test_agent_registers_a_curve_and_proposes_start_values(tmp_path, monkeypatch):
    """새 케이스 → 측정 CSV 등록(하중은 끝 변위에 맞춘다) → 시작값 추정 → 재료 값 제안. 적용은 사람이 한다."""
    parent = tmp_path / "projects"
    parent.mkdir()
    w = agent_world(tmp_path, monkeypatch, project=False, policy={"v": 1, "project_dirs": [str(parent)], "input_dirs": []})
    made = w.ok("project_create", {"parent_dir": str(parent), "project_id": "tape_demo", "template_id": "tape_static",
                                   "profile_id": "mock_test"})
    new = w.ok("case_add", {"kind": "tape", "condition_id": "tape_std", "package_id": "dcb_demo", "case_id": "dcb_2",
                            "expected_manifest_hash": made["manifest_hash"]})
    curve = w.app.project_service.dataset_curves("dcb_1")[0]
    src = Path(made["project_root"]) / "incoming" / "dcb_2.csv"
    src.parent.mkdir()
    src.write_text("displacement (mm),force (N)\n" + "\n".join(f"{x:.6g},{-y:.6g}" for x, y in zip(curve.x, curve.y)),
                   encoding="utf-8")                                                  # 압축을 음수로 적은 파일
    seen = w.ok("data_preview_table", {"path": str(src), "case_id": "dcb_2"})
    assert seen["mapping"]["x_kind"] == "displacement"
    columns = {k: seen["mapping"][k] for k in ("x_column", "y_column", "x_kind", "x_unit", "y_unit")}
    got = w.ok("data_import", {"case_id": "dcb_2", "paths": [str(src)], **columns, "sign_y": -1,
                               "expected_manifest_hash": new["manifest_hash"]})
    load = dict(w.app.project_service.load().case("dcb_2").load)
    assert got["end_time_s"] and 0.95 * load["velocity"] * load["end_time"] == pytest.approx(curve.x[-1], rel=1e-3)

    advice = w.ok("fit_advise", {"stage_id": STAGE, "test": "tape.static@1", "keys": ", ".join(FITTED), "case_ids": "dcb_2"})
    starts = {r["key"]: r for r in advice["start_values"] if r["can_fit"]}
    assert set(starts) == {"tape.coh_t0", "tape.coh_g1c"} and starts["tape.coh_g1c"]["value"] == pytest.approx(0.4, rel=0.05)
    before = w.app.project_service.load().baseline
    # 예시 강도는 구조용 접착제 수준이라 점접착제 참고값표의 한계를 넘는다 → 한계 안인 파괴 에너지만 제안한다
    asked = w.ok("material_propose", {"package_id": "dcb_demo", "items": [{
        "material": "tape", "family_id": "polymer.psa", "values": f"coh_g1c={starts['tape.coh_g1c']['value']:.4g}"}]})
    assert asked["state"] == "pending" and w.app.project_service.load().baseline == before
