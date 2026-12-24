"""테이프 정적 → 고속 템플릿 `tape_static_fast`(계약 stage28-tape-impact §11): 만들자마자 실행할 수 있는가, 두 단계가 예시 값을
되찾는가, 화면 서비스·CLI·에이전트 도구로 각각 발행까지 가는가. 치수·재료 값은 일반 예시값, 솔버는 Mock이다."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.approval_service import ApprovalDecision, make_decision_id
from ap_pkg_matfit.application.dupont_fit import dupont_fit_for
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.application.tape_fit import tape_fit_for
from ap_pkg_matfit.bootstrap import App, AppOverrides, build_app
from ap_pkg_matfit.cli import main
from ap_pkg_matfit.domain.cohesive import ModeLaw
from ap_pkg_matfit.domain.dupont_case import case_of
from ap_pkg_matfit.domain.dupont_identify import judge, speed_levels
from ap_pkg_matfit.domain.dupont_spec import default_spec
from ap_pkg_matfit.domain.tape_frame import new_frame
from ap_pkg_matfit.domain.tape_plan import ArmElastic
from tests.fixtures.agent_project import agent_world
from tests.fixtures.make_project import FakeClock, Sleeper

RECIPE = "recipes/tape_static_fast.yaml"
COMBOS = {"dcb_1": "tape_std--dcb_demo", "enf_1": "tape_std--enf_demo",
          **{c: "dupont_std--frame_demo" for c in ("frame_1", "frame_2", "frame_3")}}
ANSWER = {f"tape.{k}": v for k, v in pt.FAST_EXAMPLE_VALUES.items()}
RATE_KEYS = ("tape.coh_g1c_inf", "tape.coh_t1")


def _open(root: Path) -> App:
    return build_app(root, "mock_test", AppOverrides(clock=FakeClock(), sleep=Sleeper(), launch_worker=False))


@pytest.fixture(scope="module")
def made(tmp_path_factory) -> Path:  # noqa: ANN001
    """실제 솔버 프로필을 고른 채 만든 템플릿 프로젝트(GUI의 기본 상태)."""
    base = tmp_path_factory.mktemp("tape_fast_tpl")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))
        app = _open(base / "p")
        pt.create_project(app.project_service, "tape_static_fast", "demo", "Demo", "local_dyna", links=app.recipe_links)
    return base / "p"


@pytest.fixture()
def root(made, tmp_path) -> Path:  # noqa: ANN001
    return Path(shutil.copytree(made, tmp_path / "p", ignore=shutil.ignore_patterns(".runtime")))


def _locked(root: Path, rid: str, stage: int) -> dict[str, float]:
    lock = root / "runs" / rid / "results" / f"stage{stage}" / "locked_material.json"
    return dict(json.loads(lock.read_text(encoding="utf-8"))["values"]["values"])


def _publish(app: App, root: Path, rid: str) -> str:
    """사람의 승인과 발행. 재료 카드를 돌려준다."""
    now = "2026-12-31T00:00:00.000000Z"
    did = make_decision_id(now, {"run_id": rid, "verdict": "approved", "reviewer": "eng.kim"})
    app.approval_service.record(rid, ApprovalDecision(did, rid, "manual", "approved", "eng.kim", now, "검토 완료",
                                                      app.approval_service.frozen_result_hash(rid)))
    app.publish_service.publish(rid, archive=False)
    return (root / "runs" / rid / "publish" / "material.k").read_text(encoding="utf-8")


# ---------------------------------------------------------------- 만든 상태

def test_everything_is_in_place(root):
    app = _open(root)
    m = app.project_service.load()
    assert [p.package_id for p in m.packages] == ["dcb_demo", "enf_demo", "frame_demo"]
    assert m.default_profile == "mock_test" and m.bounds_auto and m.search_bounds == ()
    assert len({p.frame.tape_thickness_mm if p.frame else p.tape.tape_thickness_mm for p in m.packages}) == 1       # 같은 테이프
    assert {c.case_id: (c.test_recipe_id, c.role) for c in m.cases} == {
        c: (rid, "validation" if c == "frame_1" else "fit") for c, rid in COMBOS.items()}
    assert {s.state for k in ("tape", "tape_impact") for s in app.recipe_links.combo_table(k)} == {"확정"}
    for case_id, end in pt._FAST_CURVES:                                                            # noqa: SLF001
        obs = app.project_service.observation(case_id)
        assert obs.target.synthetic and len(obs.replicates) == 2 and obs.target.x[-1] == pytest.approx(end, rel=0.03)
    assert app.project_service.refresh_auto_end_times(list(COMBOS)) == ()                           # 하중이 이미 맞다


def test_the_expected_warnings_are_the_only_ones(root):
    """판의 항복 안내 둘과 떨어지지 않는 1 m/s의 에너지 안내 하나뿐이다."""
    app = _open(root)
    issues = app.run_service.validate_recipe(RECIPE, None)
    assert sorted((i.severity, i.path) for i in issues) == [
        ("warning", "cases.dcb_1.deck.arm.yield"), ("warning", "cases.enf_1.deck.arm.yield"),
        ("warning", "cases.frame_1.load.mass")], issues
    plan, profile, _w = app.run_service.compile_plan(RECIPE)
    assert profile.profile_id == "mock_test" and [s.stage_id for s in plan.stages[:2]] == ["tape_fit", "fast_fit"]


@pytest.mark.parametrize("values", [pt.FAST_EXAMPLE_VALUES, {k.partition(".")[2]: v for k, v in pt._FAST_BASELINE.items()}],  # noqa: SLF001
                         ids=["answer", "start"])
def test_the_fast_cases_can_decide_both_rate_values(values):
    b, frame = pt._FAST_BASELINE, new_frame()                                                       # noqa: SLF001
    panel = ArmElastic(b["panel.static_e"], b["panel.nu"], b["panel.rho"])
    law = ModeLaw(b["tape.coh_e"], values["coh_t0"], values["coh_g1c"], 0.0, values["coh_t1"], b["tape.coh_edot_t"],
                  values["coh_g1c_inf"], b["tape.coh_edot_g1"])
    seen = {c: judge(case_of(frame, default_spec(), panel, v, 5.0e-5, 6.0e-4), law, rated=True)
            for c, (v, _role) in pt._FAST_CASES.items()}                                            # noqa: SLF001
    for c in ("frame_2", "frame_3"):
        assert {s.name: s.status for s in seen[c].senses if s.name in ("strength_rate", "energy_inf")} == {
            "strength_rate": "fit", "energy_inf": "fit"}, c
    assert speed_levels([seen[c].curve.rate for c in ("frame_2", "frame_3")]) == 2
    assert seen["frame_1"].curve.break_time is None and seen["frame_2"].curve.break_time is not None


# ---------------------------------------------------------------- 되찾기

def test_the_two_stages_find_the_example_values_and_publish(root):
    app = _open(root)
    rid = app.run_service.submit(RunRequest("recipe", RECIPE))
    assert app.worker.run_once() == rid and app.run_service.status(rid).status == RunStatus.SUCCEEDED
    found = {**_locked(root, rid, 1), **_locked(root, rid, 2)}
    assert {k: found[k] / v for k, v in ANSWER.items()} == pytest.approx(dict.fromkeys(ANSWER, 1.0), abs=0.2)
    check = app.run_reader.stage_digest(rid, "validation")
    assert "frame_1" in json.dumps(check, ensure_ascii=False)                                       # 검증 역할 케이스로 한 번 더 견준다
    card = _publish(app, root, rid)
    assert "*MAT_COHESIVE_MIXED_MODE_ELASTOPLASTIC_RATE" in card and (root / "runs" / rid / "publish" / "report.html").is_file()


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_other_seeds_pass_too(root, seed):
    path = root / RECIPE
    path.write_text(path.read_text(encoding="utf-8").replace("seed: 7\n", f"seed: {seed}\n"), encoding="utf-8", newline="\n")
    app = _open(root)
    rid = app.run_service.submit(RunRequest("recipe", RECIPE))
    assert app.worker.run_once() == rid and app.run_service.status(rid).status == RunStatus.SUCCEEDED
    assert [app.run_reader.stage_digest(rid, s)["gate"]["outcome"] for s in ("tape_fit", "fast_fit")] == ["passed"] * 2
    found = {**_locked(root, rid, 1), **_locked(root, rid, 2)}                                       # 합격만이 아니라 값도 맞아야 한다
    normal = {k: found[k] / v for k, v in ANSWER.items() if k not in ("tape.coh_s0", "tape.coh_g2c")}
    assert all(0.8 <= r <= 1.25 for r in normal.values()), normal


def test_the_estimate_finds_the_example_values_from_the_curves(root):
    """[초기값 추정]: 정적 케이스로 정적 값을, 그 값으로 고속 케이스에서 속도 값을 어림한다."""
    app = _open(root)
    ps = app.project_service
    m = ps.load()
    static = [v for p in ("dcb_demo", "enf_demo")
              for v in tape_fit_for(app).estimate(tape_fit_for(app).coupon_cases(m.package(p), m.baseline.as_dict())).values]
    ps.update_baseline({v.key: v.value for v in static if v.suggested})
    fast = dupont_fit_for(app)
    m = ps.load()
    out = fast.estimate(fast.coupon_cases(m.package("frame_demo"), m.baseline.as_dict()))
    found = {v.key: v.value for v in out.values if v.suggested}
    assert {k: found[k] / ANSWER[k] for k in RATE_KEYS} == pytest.approx(dict.fromkeys(RATE_KEYS, 1.0), abs=0.15)


# ---------------------------------------------------------------- CLI로 끝까지

def test_cli_runs_the_template_to_publish(root, capsys):
    def cli(*argv: str) -> str:
        capsys.readouterr()
        code = main(["--project", str(root), *argv])
        out = capsys.readouterr()
        assert code == 0, (argv, out)
        return out.out.strip()

    assert "모두 확정되어 있습니다" in cli("recipe-combo", "confirm", "--kind", "tape_impact", "dupont_std")
    assert "검사 통과" in cli("recipe", "validate", RECIPE)
    rid = cli("run", "submit", RECIPE).splitlines()[-1]
    cli("worker", "--once")
    assert "succeeded" in cli("run", "status", rid)
    cli("approve", rid, "--verdict", "approved", "--reviewer", "eng.kim", "--reason", "검토 완료")
    cli("publish", rid)
    assert "*MAT_COHESIVE" in (root / "runs" / rid / "publish" / "material.k").read_text(encoding="utf-8")


# ---------------------------------------------------------------- 에이전트 도구로 끝까지

def test_agent_runs_the_template_and_a_person_publishes(tmp_path, monkeypatch):
    parent = tmp_path / "projects"
    parent.mkdir()
    w = agent_world(tmp_path, monkeypatch, project=False, policy={"v": 1, "project_dirs": [str(parent)], "input_dirs": []})
    made = w.ok("project_create", {"parent_dir": str(parent), "project_id": "fast_demo", "template_id": "tape_static_fast",
                                   "profile_id": "local_dyna"})
    assert (made["profile_id"], made["recipe_path"], made["cases_n"]) == ("mock_test", RECIPE, 5)
    root, h = Path(made["project_root"]), made["manifest_hash"]

    def write(name: str, **args) -> dict:  # noqa: ANN003
        nonlocal h
        out = w.ok(name, {**args, "expected_manifest_hash": h})
        h = out["manifest_hash"]
        return out

    # 시편: 듀폰 프레임의 치수를 읽고 고친다. 맞지 않는 칸은 거절한다
    row = w.ok("package_get", {"package_id": "frame_demo"})
    assert (row["frame"]["tape_a_mm"], row["frame"]["panel_material"], "tape" in row) == (33.0, "panel", False)
    assert w.call("package_patch", {"package_id": "frame_demo", "tape": {"width_mm": 20.0},
                                    "expected_manifest_hash": h})["error"]["code"] == "INVALID_INPUT"
    done = write("package_patch", package_id="frame_demo", frame={"tape_width_mm": 3.0})
    assert done["changed"] and [c["state"] for c in done["stale_combos"]] == ["reconfirm"]
    write("package_patch", package_id="frame_demo", frame={"tape_width_mm": 2.0})

    # 지그: 구멍을 사각으로 바꾸면 그 치수를 함께 준다
    def values() -> dict[str, object]:
        return {v["path"]: v["value"] for v in w.ok("method_get", {"kind": "tape_impact", "method_id": "dupont_std",
                                                                   "prefix": "spec.jig_plate"})["values"]}
    assert values()["spec.jig_plate.opening.diameter_mm"] == 25.0 and "spec.jig_plate.opening.size_a_mm" not in values()
    base = w.ok("method_get", {"kind": "tape_impact", "method_id": "dupont_std"})["base_hash"]
    shape = {"path": "spec.jig_plate.opening.shape", "value": "rect"}
    refused = w.call("method_patch", {"kind": "tape_impact", "method_id": "dupont_std", "base_hash": base, "reconfirm": True,
                                      "changes": [shape], "expected_manifest_hash": h})
    assert refused["error"]["code"] == "INVALID_INPUT"
    done = write("method_patch", kind="tape_impact", method_id="dupont_std", base_hash=base, reconfirm=True, changes=[
        shape, *({"path": f"spec.jig_plate.opening.size_{a}_mm", "value": "25"} for a in "ab")])
    assert done["reconfirm_packages"] == ["frame_demo"] and values()["spec.jig_plate.opening.size_a_mm"] == 25.0
    done = write("method_patch", kind="tape_impact", method_id="dupont_std", base_hash=done["base_hash"], reconfirm=True,
                 changes=[{"path": shape["path"], "value": "circle"},
                          {"path": "spec.jig_plate.opening.diameter_mm", "value": "24.8"}])
    conf = write("combo_confirm", kind="tape_impact", method_id="dupont_std", package_ids=["frame_demo"])
    assert conf["results"][0]["ok"] and set(conf["results"][0]["linked_case_ids"]) == {"frame_1", "frame_2", "frame_3"}
    pv = w.ok("model_preview", {"kind": "tape_impact", "method_id": "dupont_std", "package_id": "frame_demo"})
    assert pv["ok"] and pv["models"][0]["nodes_n"] > 0

    advice = w.ok("fit_advise", {"stage_id": "fast_fit", "test": "tape.impact@1", "keys": ", ".join(RATE_KEYS),
                                 "case_ids": "frame_2, frame_3"})
    assert {r["key"] for r in advice["start_values"] if r["can_fit"]} >= set(RATE_KEYS)
    assert {k["key"]: k["action"] for k in advice["keys"]} == dict.fromkeys(RATE_KEYS, "fit")
    assert w.ok("plan_validate", {"recipe_path": RECIPE})["valid"]
    rid = w.ok("run_submit", {"recipe_path": RECIPE, "expected_manifest_hash": h})["run_id"]
    assert w.run_once() == rid
    wait = w.ok("run_wait", {"run_id": rid, "timeout_s": 0})
    assert (wait["finished"], wait["status"]) == (True, "succeeded")
    dig = w.ok("result_stage_digest", {"run_id": rid, "stage_id": "fast_fit"})
    assert dig["gate"]["outcome"] == "passed" and tuple(sorted(p["key"] for p in dig["best"]["params"])) == RATE_KEYS
    ex = w.ok("result_export", {"run_id": rid})
    assert {f["path"] for f in ex["files"]} >= {"report.html", "curves/dcb_1.csv", "curves/frame_2.csv"}
    assert "*MAT_COHESIVE" in _publish(w.app, root, rid)
