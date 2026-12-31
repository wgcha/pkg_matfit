"""에이전트와 굽힘의 '맞출 목표'(계약 stage38-bend-goals §9): 계획 초안의 `goal`(허용·거절), 계획 검사·초안·단계 요약의 `goal`·
`goal_advice`·`strength`, 끝난 실행의 제안 바꾸기. 시험이 해석보다 먼저 파손하는 가상 프로젝트로 본다(값은 모두 지어낸 값)."""
from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from ap_pkg_matfit.agent.spec import AgentSession, Mode, ToolContext
from ap_pkg_matfit.agent.tools.common import size_of
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.application.curve_table import TableMapping
from ap_pkg_matfit.application.plan_builder import StageModel
from ap_pkg_matfit.application.run_reader import _strength_json
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.bend_strength import SURFACE_NOTE, CaseStrength
from ap_pkg_matfit.domain.fit_goals import BEND_GOALS, FULL, SLOPE, STRENGTH, goal_by_key
from ap_pkg_matfit.ui.view_models import dump_recipe
from tests.fixtures.agent_host import make_host
from tests.fixtures.agent_project import AgentWorld
from tests.fixtures.broken_bend import broken_project, set_baseline, write_recipe
from tests.fixtures.make_project import RECIPE_PATH, ProjectFixture, submit_and_run, write_config_profile
from tests.fixtures.strength_project import strength_project

REG = build_toolset()
STAGE, FRONT, REAR = "static_fit", "bend_a_front", "bend_a_rear"
AGENT_REL = "recipes/agent_t1.yaml"
BEND = {"stage_id": "s1", "test": "bending.3point@1", "cases": FRONT, "material_keys": "emc.static_e"}
YIELD = {**BEND, "material_keys": "emc.static_e, emc.sigma_y"}
IMPACT = {"stage_id": "s2", "test": "impact.compact@1", "material_keys": "emc.dynamic_e"}


def _call(app, name: str, args: dict, mode: Mode = Mode.ASSIST) -> dict:  # noqa: ANN001
    return REG.call(ToolContext(app, AgentSession("ses-20261231T090000-abcdef", mode, "pytest")), name, args)


def _ok(app, name: str, args: dict) -> dict:  # noqa: ANN001
    env = _call(app, name, args)
    assert env["ok"], env.get("error")
    return env["data"]


def _draft(app, *stages: dict, **extra) -> dict:  # noqa: ANN001
    return _call(app, "plan_draft", {"expected_manifest_hash": app.project_service.manifest_hash(), "recipe_id": "t1",
                                     "stages": list(stages), **extra})


def _goal_of_file(fx: ProjectFixture) -> tuple[str, str]:
    st = yaml.safe_load((fx.root / AGENT_REL).read_text(encoding="utf-8"))["stages"][0]
    return st["objective"], st["gate"]["profile"]


def _refused(env: dict, why: str, goal: str, fx: ProjectFixture) -> dict:
    """POLICY_DENIED HUMAN_ONLY이고, 아무 파일도 쓰지 않았다."""
    assert not env["ok"], env.get("data")
    err = env["error"]
    detail = err["detail"]
    assert (err["code"], detail["reason"], detail["why"], detail["goal"]) == ("POLICY_DENIED", "HUMAN_ONLY", why, goal)
    assert err["hint"] == ["request_human_action"] and err["issues"][0]["path"] == "stages.0.goal"
    assert '"full"' in err["message"] and "request_human_action" in err["message"]
    assert not (fx.root / AGENT_REL).exists()
    return err


@pytest.fixture(scope="module")
def solved(tmp_path_factory):
    """'파손까지'로 풀어 끝낸 실행이 하나 있는 프로젝트(굽힘 → 충격, 굽힘에서 멈춤)."""
    fx = broken_project(tmp_path_factory.mktemp("solved"), stages=2)
    return fx, submit_and_run(fx.app(), RECIPE_PATH)


@pytest.fixture
def copy(solved, tmp_path):
    fx, run = solved
    shutil.copytree(fx.root, tmp_path / "proj")
    return replace(fx, root=tmp_path / "proj"), run


# ---------------------------------------------------------------- 계획 초안의 goal

@pytest.mark.parametrize("goal", [None, "slope", "slope_strength", "full"])
def test_every_goal_is_open_when_only_the_modulus_is_searched(tmp_path: Path, goal: str | None) -> None:
    fx = broken_project(tmp_path)
    env = _draft(fx.app(), BEND if goal is None else {**BEND, "goal": goal})
    assert env["ok"], env["error"]
    want = goal_by_key(BEND_GOALS, goal or "slope")
    data = env["data"]
    assert data["valid"] and _goal_of_file(fx) == (want.objective, want.gate)
    (st,) = data["stages"]
    assert st["goal"] == {"key": want.key, "label": want.label}
    assert [f for f in data["flags"] if f.startswith(("NONDEFAULT_OBJECTIVE", "NONDEFAULT_GATE"))] == []
    if want != FULL:
        assert st["goal_advice"] == []
        return
    (a,) = st["goal_advice"]                       # 시험이 먼저 파손하니 '기울기만'을 권한다
    assert set(a) == {"code", "message", "recommend", "others"} and a["recommend"] == "slope" and a["message"] and a["others"]


def test_a_recommended_goal_may_be_taken_but_not_an_unadvised_one(tmp_path: Path) -> None:
    fx = broken_project(tmp_path)
    app = fx.app()
    set_baseline(app, emc_sigma_y=80.0)
    env = _draft(app, YIELD)                       # 기본은 '파손까지', 파손값을 찾지 않으니 '기울기만'을 권한다
    assert env["ok"], env["error"]
    assert env["data"]["stages"][0]["goal"]["key"] == "full"
    assert [a["recommend"] for a in env["data"]["stages"][0]["goal_advice"]] == ["slope"]
    for goal in ("slope", "slope_strength"):
        (fx.root / AGENT_REL).unlink()
        env = _draft(app, {**YIELD, "goal": goal})
        assert env["ok"], env["error"]
        assert env["data"]["stages"][0]["goal"]["key"] == goal
        assert {"NONDEFAULT_OBJECTIVE", "NONDEFAULT_GATE"} <= set(env["data"]["flags"])       # 기본보다 낮춘 것은 알린다
    (fx.root / AGENT_REL).unlink()
    searching = {**BEND, "material_keys": "emc.static_e, emc.tens_strain"}     # 파손값도 찾으면 권하지 않는다
    for goal in ("slope", "slope_strength"):
        _refused(_draft(app, {**searching, "goal": goal}), "LOWER_GOAL", goal, fx)
    env = _draft(app, {**searching, "goal": "full"})
    assert env["ok"] and env["data"]["stages"][0]["goal"]["key"] == "full", env.get("error")


def test_lowering_after_seeing_a_full_result_is_for_people(copy) -> None:
    fx, run = copy
    app = fx.app()
    for goal, stage in (("slope", {**BEND, "goal": "slope"}), ("slope_strength", {**BEND, "goal": "slope_strength"}),
                        ("slope", BEND)):                               # 비워 둔 기본 목표도 이전보다 낮으면 안 된다
        err = _refused(_draft(app, stage), "RESULT_SEEN", goal, fx)
        assert err["detail"]["run_id"] == run and run in err["message"]
    env = _draft(app, {**BEND, "goal": "full"})
    assert env["ok"], env["error"]
    assert _goal_of_file(fx) == (FULL.objective, FULL.gate)
    (fx.root / AGENT_REL).unlink()
    assert _draft(app, {**BEND, "cases": REAR})["ok"]                  # 풀어 본 적 없는 케이스
    (fx.root / AGENT_REL).unlink()
    _refused(_draft(app, {**BEND, "cases": f"{REAR}, {FRONT}"}), "RESULT_SEEN", "slope", fx)        # 하나라도 겹치면


def test_the_goal_a_person_lowered_can_be_kept(copy) -> None:
    """사람이 [기울기로 다시 고르기]로 낮춘 뒤에는 그 목표를 이어 쓴다. 그 뒤 '파손까지'를 또 풀면 다시 사람만 낮춘다."""
    fx, run = copy
    app = fx.app()
    app.run_service.repick_run(run, STAGE, "slope_strength")
    _refused(_draft(app, BEND), "RESULT_SEEN", "slope", fx)              # 아직 끝나지 않았다
    app.worker.run_once()
    for goal in ("slope", "slope_strength", None):
        env = _draft(app, BEND if goal is None else {**BEND, "goal": goal})
        assert env["ok"], env["error"]
        assert not [f for f in env["data"]["flags"] if f.startswith("GOAL_LOWERED")]
        (fx.root / AGENT_REL).unlink()
    again = submit_and_run(app, RECIPE_PATH)
    err = _refused(_draft(app, BEND), "RESULT_SEEN", "slope", fx)
    assert err["detail"]["run_id"] == again != run


# ---------------------------------------------------------------- 실행 요청

@pytest.fixture
def world(tmp_path, monkeypatch) -> AgentWorld:
    hf = make_host(tmp_path, monkeypatch)
    fx = broken_project(tmp_path / "a")
    return AgentWorld(hf, hf.workspace(hf.host.open_project(fx.root)), fx)


def _submit(w: AgentWorld, **extra) -> dict:
    return w.ok("run_submit", {"expected_manifest_hash": w.hash(), "recipe_path": AGENT_REL, **extra})


def _lowered(flags: list[str]) -> list[str]:
    return [f for f in flags if f.startswith("GOAL_LOWERED")]


def test_a_draft_made_before_the_result_is_marked_when_submitted(world) -> None:
    """초안을 먼저 만들고 '파손까지'의 결과를 본 뒤 제출: 막지 않고 제출 응답·계획 검사·실행 요약에 알린다."""
    w = world
    draft = w.ok("plan_draft", {"expected_manifest_hash": w.hash(), "recipe_id": "t1", "stages": [BEND]})
    assert _lowered(draft["flags"]) == [] == _lowered(w.ok("plan_validate", {"recipe_path": AGENT_REL})["flags"])
    full = submit_and_run(w.app, RECIPE_PATH)
    mark = ["GOAL_LOWERED:s1"]
    assert _lowered(w.ok("plan_validate", {"recipe_path": AGENT_REL})["flags"]) == mark
    out = _submit(w)
    assert _lowered(out["flags"]) == mark
    run = out["run_id"]
    assert w.run_once() == run and _lowered(w.agent_json(run)["flags"]) == mark
    digest = w.ok("result_run_digest", {"run_id": run})
    assert _lowered(digest["flags"]) == mark == _lowered(digest["stages"][0]["flags"])
    assert _lowered(w.ok("result_stage_digest", {"run_id": run, "stage_id": "s1"})["flags"]) == mark
    more = w.ok("run_continue", {"expected_manifest_hash": w.hash(), "run_id": run, "stage_id": "s1", "budget": 6})
    assert _lowered(more["flags"]) == mark                               # 같은 목표로 이어지는 탐색
    assert w.run_once() == more["run_id"]
    again = {"expected_manifest_hash": w.hash(), "recipe_id": "t2", "stages": [BEND]}
    assert w.err("plan_draft", again)["detail"]["run_id"] == full         # 에이전트가 낮춘 실행은 다음 허용의 근거가 아니다
    assert _lowered(_submit(w)["flags"]) == mark
    w.run_once()
    w.app.run_service.repick_run(full, STAGE, "slope")                   # 사람이 화면에서 낮추면 그 목표를 이어 쓴다
    w.run_once()
    assert w.ok("plan_draft", {**again, "expected_manifest_hash": w.hash()})["valid"]
    assert _lowered(w.ok("plan_validate", {"recipe_path": AGENT_REL})["flags"]) == []


def test_a_plan_saved_by_a_person_can_be_submitted(world) -> None:
    """거절이 권하는 길: 사람이 4번 탭에서 목표를 낮춰 저장한 계획은 제출할 수 있다. 그대로 저장한 초안과는 가릴 수 없어 알리기만 한다."""
    w = world
    submit_and_run(w.app, RECIPE_PATH)
    args = {"expected_manifest_hash": w.hash(), "recipe_id": "t1", "stages": [BEND]}
    assert w.err("plan_draft", args)["detail"]["why"] == "RESULT_SEEN"
    w.ok("plan_draft", {**args, "stages": [{**BEND, "goal": "full"}]})
    path = w.root / AGENT_REL
    model = StageModel.from_recipe(yaml.safe_load(path.read_text(encoding="utf-8")))
    assert dump_recipe(model.to_recipe()).encode("utf-8") == path.read_bytes()        # 그대로 저장: 바이트까지 같다
    model.rows[0].set_goal("slope")
    w.app.project_service.save_recipe(AGENT_REL, dump_recipe(model.to_recipe()))
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["created_by"].startswith("agent:")       # 만든 이도 그대로 남는다
    assert _lowered(_submit(w, mode="model_only")["flags"]) == []                     # 해석하지 않는다
    w.run_once()
    out = _submit(w)
    assert _lowered(out["flags"]) == ["GOAL_LOWERED:s1"] and out["policy"]["verdict"] == "allowed"
    assert w.run_once() == out["run_id"]
    assert _lowered(w.ok("result_run_digest", {"run_id": out["run_id"]})["flags"]) == ["GOAL_LOWERED:s1"]


def test_continuing_an_older_slope_run_after_a_full_result_is_marked(world) -> None:
    w = world
    write_recipe(w.fx, "slope", path="recipes/sl.yaml")
    first = submit_and_run(w.app, "recipes/sl.yaml")
    args = {"run_id": first, "stage_id": STAGE, "budget": 6}
    assert _lowered(w.ok("run_continue", {**args, "expected_manifest_hash": w.hash()})["flags"]) == []       # 아직 '파손까지'를 풀지 않았다
    w.run_once()
    full = submit_and_run(w.app, RECIPE_PATH)
    more = w.ok("run_continue", {**args, "expected_manifest_hash": w.hash()})
    assert _lowered(more["flags"]) == [f"GOAL_LOWERED:{STAGE}"] and w.run_once() == more["run_id"]
    assert _lowered(w.ok("result_run_digest", {"run_id": more["run_id"]})["flags"]) == [f"GOAL_LOWERED:{STAGE}"]
    err = w.err("plan_draft", {"expected_manifest_hash": w.hash(), "recipe_id": "t1", "stages": [BEND]})
    assert err["detail"]["run_id"] == full


def test_a_result_waiting_for_confirmation_counts(tmp_path, monkeypatch) -> None:
    """확정 대기 실행도 결과를 볼 수 있으니 센다. 사람이 다시 고른 실행이 확정 대기여도 그 목표를 이어 쓴다."""
    hf = make_host(tmp_path, monkeypatch)
    fx = broken_project(tmp_path / "a", stages=2, policy="continue_with_warning")
    path = fx.root / RECIPE_PATH
    recipe = yaml.safe_load(path.read_text(encoding="utf-8"))
    recipe["stages"][0]["lock_confirmation"] = "manual"
    path.write_text(yaml.safe_dump(recipe, sort_keys=False, allow_unicode=True), encoding="utf-8", newline="\n")
    write_config_profile(fx.root, "gates", FULL.gate, {"required_metrics": ["stiffness"], "max_rel_error_pct": 10.0,
                                                       "preapproved_warnings": ["METRIC_FAIL"]})
    w = AgentWorld(hf, hf.workspace(hf.host.open_project(fx.root)), fx)
    run = submit_and_run(w.app, RECIPE_PATH)
    assert w.app.run_service.status(run).status == "awaiting_lock"
    err = _refused(w.call("plan_draft", {"expected_manifest_hash": w.hash(), "recipe_id": "t1", "stages": [BEND]}),
                   "RESULT_SEEN", "slope", fx)
    assert err["detail"]["run_id"] == run
    w.app.run_service.confirm_lock(run, STAGE, "검토자", "확인")
    w.run_once()
    child = w.app.run_service.repick_run(run, STAGE)
    w.run_once()
    assert w.app.run_service.status(child).status == "awaiting_lock"
    assert w.ok("plan_draft", {"expected_manifest_hash": w.hash(), "recipe_id": "t1", "stages": [BEND]})["valid"]


def test_the_same_data_in_another_case_counts(world, tmp_path) -> None:
    """산포에서 만든 대표 케이스와 같은 파일을 다시 넣은 케이스는 같은 데이터다. 같은 파일의 다른 열과 바꾼 데이터는 새 데이터다."""
    w, ps = world, world.app.project_service
    tables = [tmp_path / f"bend{i}.csv" for i in range(3)]
    for table, c in zip(tables, ps.dataset_curves(FRONT), strict=True):
        table.write_text("d,f1,f2\n" + "".join(f"{x},{y},{0.9 * y}\n" for x, y in zip(c.x, c.y)), encoding="utf-8")

    def load(case: str, column: str, n: int = 3) -> None:
        ps.import_table(tables[:n], TableMapping("d", column, "displacement", "mm", "N"), case, update_end_time=False)
    load(FRONT, "f1")
    full = submit_and_run(w.app, RECIPE_PATH)
    for case, column in (("again", "f1"), ("other", "f2")):
        ps.copy_case(REAR, case)
        load(case, column, 1)                                            # 파일 하나만 다시 넣어도 같은 데이터다

    def drafted(cases: str) -> dict:
        return w.call("plan_draft", {"expected_manifest_hash": w.hash(), "recipe_id": "t1", "stages": [{**BEND, "cases": cases}]})
    (made,) = w.ok("scatter_make_cases", {"expected_manifest_hash": w.hash(), "case_id": FRONT, "quantiles": [0.5]})["created_cases"]
    for case in (made, "again", f"other, {made}"):
        assert _refused(drafted(case), "RESULT_SEEN", "slope", w.fx)["detail"]["run_id"] == full
    assert drafted("other")["ok"]
    (w.root / AGENT_REL).unlink()
    w.app.run_service.repick_run(full, STAGE, "slope")                   # 사람이 낮추면 같은 데이터를 쓰는 케이스도 이어 쓴다
    w.run_once()
    assert drafted(made)["ok"]


def test_unfinished_or_unreadable_runs_do_not_block(tmp_path: Path, copy) -> None:
    fx, run = copy
    (fx.root / "runs" / run / "snapshot/plan.json").write_text("{", encoding="utf-8")
    assert _draft(fx.app(), BEND)["ok"]
    waiting = broken_project(tmp_path / "w")
    app = waiting.app()
    queued = app.run_service.submit(RunRequest("recipe", RECIPE_PATH))
    d = _ok(app, "result_stage_digest", {"run_id": queued, "stage_id": STAGE})
    assert d["goal"]["key"] == "full" and "goal_advice" not in d         # 실행 뒤 제안은 끝난 실행에만
    assert _draft(app, BEND)["ok"]                                       # 아직 결과를 보지 않았다


def test_a_slope_run_does_not_block_the_slope_goal(tmp_path: Path) -> None:
    fx = broken_project(tmp_path, goal="slope")
    app = fx.app()
    submit_and_run(app, RECIPE_PATH)
    for goal in ("slope", "slope_strength"):
        assert _draft(app, {**BEND, "goal": goal})["ok"]
        (fx.root / AGENT_REL).unlink()


def test_goal_is_only_for_bending_and_known_names(tmp_path: Path) -> None:
    fx = broken_project(tmp_path)
    app = fx.app()
    err = _draft(app, BEND, {**IMPACT, "goal": "slope"})["error"]
    assert err["code"] == "INVALID_INPUT" and err["issues"][0]["path"] == "stages.1.goal" and "굽힘" in err["message"]
    err = _draft(app, {**BEND, "goal": "slopes"})["error"]
    assert err["code"] == "INVALID_INPUT" and not (fx.root / AGENT_REL).exists()
    env = _draft(app, BEND, IMPACT)
    assert env["ok"] and not {"goal", "goal_advice"} & set(env["data"]["stages"][1])


def test_replay_is_not_offered_and_not_accepted(tmp_path: Path) -> None:
    app = broken_project(tmp_path).app()
    ids = _ok(app, "registry_list", {"kind": "optimizer"})["ids"]
    assert "replay@1" in app.registry.refs("optimizer") and "replay@1" not in ids and "adaptive_lhs@3" in ids
    err = _draft(app, {**BEND, "optimizer": "replay@1"})["error"]
    assert err["code"] == "INVALID_INPUT" and err["issues"][0]["path"] == "stages.0.optimizer"


# ---------------------------------------------------------------- 계획 검사

def test_plan_validate_shows_the_goal_and_the_advice(tmp_path: Path) -> None:
    fx = broken_project(tmp_path, stages=2)
    app = fx.app()
    bend, impact = _ok(app, "plan_validate", {"recipe_path": RECIPE_PATH})["stages"][:2]
    assert bend["goal"] == {"key": "full", "label": "파손까지"} and [a["recommend"] for a in bend["goal_advice"]] == ["slope"]
    assert not {"goal", "goal_advice"} & set(impact)
    write_recipe(fx, "slope")
    assert _ok(app, "plan_validate", {"recipe_path": RECIPE_PATH})["stages"][0]["goal_advice"] == []
    path = fx.root / RECIPE_PATH                   # 사람이 직접 고친 계획: 목적함수와 합격 기준의 짝이 어긋남
    recipe = yaml.safe_load(path.read_text(encoding="utf-8"))
    recipe["stages"][0]["gate"]["profile"] = FULL.gate
    path.write_text(yaml.safe_dump(recipe, sort_keys=False, allow_unicode=True), encoding="utf-8", newline="\n")
    data = _ok(app, "plan_validate", {"recipe_path": RECIPE_PATH})
    assert data["valid"] and data["stages"][0]["goal"] is None


# ---------------------------------------------------------------- 끝난 실행

def test_finished_full_stage_suggests_repicking(solved) -> None:
    fx, run = solved
    app = fx.app()
    d = _ok(app, "result_stage_digest", {"run_id": run, "stage_id": STAGE})
    assert d["goal"] == {"key": "full", "label": "파손까지"} and "strength" not in d
    a = d["goal_advice"]
    assert set(a) == {"code", "message", "recommend", "limit_pct", "current", "better"} and a["code"] == "REPICK"
    assert a["recommend"] == "slope_strength" and a["better"]["candidate"] in a["message"]
    assert a["current"]["stiffness_err_pct"] > a["limit_pct"] >= a["better"]["stiffness_err_pct"]
    diag = _ok(app, "result_diagnose", {"run_id": run})
    assert "METRIC_FAIL" in {r["code"] for r in diag["gate_reasons"]}                 # 까닭은 그대로 보인다
    assert "repick_by_slope" in diag["suggestions"]
    assert not {"increase_budget", "review_bounds_or_budget", "rerun_slope_goal"} & set(diag["suggestions"])


def test_no_fitting_candidate_suggests_a_new_run(tmp_path: Path) -> None:
    """탐색 범위에 맞는 탄성계수가 없었다: 다시 골라도 안 되니 '기울기만'으로 새로 실행한다."""
    fx = broken_project(tmp_path)
    app = fx.app()
    set_baseline(app, emc_static_e=1.2e4)
    app.project_service.set_search_bounds([("emc.static_e", 1.0e4, 1.5e4)])
    run = submit_and_run(app, RECIPE_PATH)
    a = _ok(app, "result_stage_digest", {"run_id": run, "stage_id": STAGE})["goal_advice"]
    assert (a["code"], a["recommend"]) == ("RERUN_SLOPE", "slope")
    names = _ok(app, "result_diagnose", {"run_id": run})["suggestions"]
    assert "rerun_slope_goal" in names and not {"repick_by_slope", "increase_budget", "review_bounds_or_budget"} & set(names)


def test_other_stages_keep_their_suggestions(tmp_path: Path) -> None:
    """굽힘 단계의 까닭만 바뀐다: 뒤의 충격 단계가 합격 기준에 못 미친 까닭의 제안은 남는다."""
    fx = broken_project(tmp_path, stages=2, policy="continue_with_warning")
    app = fx.app()
    run = submit_and_run(app, RECIPE_PATH)
    diag = _ok(app, "result_diagnose", {"run_id": run})
    by_stage = {s: {r["code"] for r in diag["gate_reasons"] if r["stage_id"] == s} for s in (STAGE, "impact_fit")}
    assert "METRIC_FAIL" in by_stage[STAGE] and "repick_by_slope" in diag["suggestions"]
    impact = _ok(app, "result_stage_digest", {"run_id": run, "stage_id": "impact_fit"})
    assert not {"goal", "goal_advice", "strength"} & set(impact)
    causes = by_stage["impact_fit"] | {f.partition(":")[0] for f in impact["flags"]}
    assert causes & {"METRIC_FAIL", "NOT_CONVERGED"}, causes
    assert {"review_bounds_or_budget", "increase_budget"} & set(diag["suggestions"])


def test_a_slope_goal_run_has_no_advice(tmp_path: Path) -> None:
    fx = broken_project(tmp_path, goal="slope")
    app = fx.app()
    run = submit_and_run(app, RECIPE_PATH)
    d = _ok(app, "result_stage_digest", {"run_id": run, "stage_id": STAGE})
    assert d["goal"] == {"key": SLOPE.key, "label": SLOPE.label} and d["goal_advice"] is None and "strength" not in d
    assert "repick_by_slope" not in _ok(app, "result_diagnose", {"run_id": run})["suggestions"]


# ---------------------------------------------------------------- 층별 강도

def test_strength_goal_reports_each_layer(tmp_path: Path) -> None:
    fx = strength_project(tmp_path)
    app = fx.app()
    run = submit_and_run(app, fx.recipe_path)
    d = _ok(app, "result_stage_digest", {"run_id": run, "stage_id": STAGE})
    assert d["goal"] == {"key": STRENGTH.key, "label": STRENGTH.label} and d["goal_advice"] is None
    assert [c["case"] for c in d["strength"]] == [FRONT, REAR] and SURFACE_NOTE in d["notes"]
    front = d["strength"][0]
    read = {c.case_id: c for c in app.bend_strength.read(run)[0].cases}[FRONT]
    assert front["load_n"]["n"] == len(read.loads) == 3 and front["load_n"]["std"] > 0 and front["failed_layer"] is None
    assert [(la["layer"], la["material"]) for la in front["layers"]] == [(la.title, la.material) for la in read.layers]
    tension = [la for la in front["layers"] if la["stress_mpa"] is not None]
    assert tension and all(la["meaning"] for la in front["layers"])
    assert any("reference_mpa" in la for la in front["layers"]) and size_of(d) <= 8192


def test_strength_notes_the_chosen_layer_and_the_reason(tmp_path: Path) -> None:
    """급락이 없으면 알림을, 사람이 고른 층은 그 뜻을, 계산하지 못한 케이스는 까닭만 적는다."""
    fx = strength_project(tmp_path, drop=False)
    app = fx.app()
    run = submit_and_run(app, fx.recipe_path)
    front = {c.case_id: c for c in app.bend_strength.read(run)[0].cases}[FRONT]
    app.bend_strength.choose(run, STAGE, FRONT, front.choices()[0].layer)
    digest = _ok(app, "result_stage_digest", {"run_id": run, "stage_id": STAGE})["strength"]
    assert "급락하지 않았습니다" in digest[0]["notes"][0] and digest[0]["failed_layer"] == front.choices()[0].title
    assert digest[0]["layers"][0]["meaning"] != digest[1]["layers"][0]["meaning"] and digest[1]["failed_layer"] is None
    empty = _strength_json(CaseStrength(FRONT, reason="까닭"))
    assert empty == {"case": FRONT, "reason": "까닭"}


def test_strength_cases_shrink_before_the_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """결과가 상한을 넘으면 뒤 케이스의 강도부터 빼고 뺀 수를 적는다."""
    fx = strength_project(tmp_path)
    app = fx.app()
    run = submit_and_run(app, fx.recipe_path)
    real = app.run_reader.stage_digest

    def long(run_id: str, stage_id: str) -> dict:
        d = real(run_id, stage_id)
        for c in d["strength"]:
            c["notes"] = ["가" * 60] * 6
        d["strength"] = [dict(d["strength"][0], case=f"c{i}") for i in range(6)]
        return d
    monkeypatch.setattr(app.run_reader, "stage_digest", long)
    d = _ok(app, "result_stage_digest", {"run_id": run, "stage_id": STAGE})
    assert 1 <= len(d["strength"]) < 6 and d["strength_more"] == 6 - len(d["strength"])
    assert d["strength"][0]["case"] == "c0" and len(d["cases"]) == 2 and size_of(d) <= 8192


# ---------------------------------------------------------------- 설명

def test_descriptions_name_the_human_only_steps() -> None:
    diag = REG.get("result_diagnose").description
    assert all(w in diag for w in ("repick_by_slope", "rerun_slope_goal", "request_human_action", "기울기로 다시 고르기"))
    assert "bend_strength.csv" in REG.get("result_export").description
    goal = REG.get("plan_draft").input_schema["properties"]["stages"]["items"]["properties"]["goal"]
    assert goal["enum"] == [g.key for g in BEND_GOALS] and "HUMAN_ONLY" in goal["description"]
    assert not [s.name for s in REG.specs() if "repick" in s.name]                    # 다시 고르기는 사람 전용
