"""단계 38: 시험이 해석보다 먼저 파손하는 3점굽힘 — '파손까지'는 기울기가 치우치고, 이미 푼 후보에서 새 해석 없이 다시 고른다.
값은 모두 지어낸 값(가상 솔버)."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
import yaml

from ap_pkg_matfit.application import goal_advisor as GA
from ap_pkg_matfit.application import pipeline
from ap_pkg_matfit.application.events import MessageCode, RunStatus
from ap_pkg_matfit.application.recipe_compiler import FAILURE_MARGIN, REPLAY_REF
from ap_pkg_matfit.application.rig_library import LIBRARY_ENV
from ap_pkg_matfit.application.run_service import REPICK_NEEDS_REVIEW, RunRequest
from ap_pkg_matfit.bootstrap import App
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.fit_goals import FULL, SLOPE, STRENGTH
from ap_pkg_matfit.domain.hashing import to_jsonable
from tests.fixtures.approval_helpers import make_preauthorized
from tests.fixtures.broken_bend import (
    KINEMATIC_BREAKING, MODEL_BREAK_MM, broken_project, register_broken, set_baseline, write_recipe,
)
from tests.fixtures.make_project import (
    RECIPE_PATH, TRUE_PARAMS, ProjectFixture, submissions, submit_and_run, write_config_profile,
)

STAGE = "static_fit"


def result(fx: ProjectFixture, run_id: str, name: str = "stage_result.json", stage: int = 1) -> dict:
    return json.loads((fx.root / "runs" / run_id / f"results/stage{stage}" / name).read_bytes())


def status(app: App, run_id: str) -> RunStatus:
    return RunStatus(str(app.run_service.status(run_id).status))


def solved(fx: ProjectFixture, run_id: str, stage: str = STAGE) -> list[str]:
    return [j for j in submissions(fx.root, run_id) if f".{stage}." in j]


def repick(app: App, parent: str, goal: str = "slope_strength") -> str:
    run_id = app.run_service.repick_run(parent, STAGE, goal)
    assert app.worker.run_once() == run_id
    return run_id


def test_full_goal_misses_and_repick_finds_the_slope_without_solving(tmp_path: Path) -> None:
    fx = broken_project(tmp_path, stages=2)
    app = fx.app()
    parent = submit_and_run(app, RECIPE_PATH)
    assert status(app, parent) == RunStatus.GATE_BLOCKED and len(solved(fx, parent)) == 24
    advice = app.goal_advisor.after(parent, STAGE)
    assert advice is not None and (advice.code, advice.goal) == (GA.REPICK, STRENGTH.key)
    assert advice.current is not None and advice.better is not None
    assert advice.current.candidate_id == result(fx, parent)["best_candidate_id"]
    assert advice.current.error_pct > advice.limit_pct == 10.0 >= advice.better.error_pct
    assert (advice.used, advice.skipped) == (24, 0) and advice.better.candidate_id in advice.message
    assert app.goal_advisor.after(parent, STAGE) is advice                       # 두 번 계산하지 않는다

    plan_text = (fx.root / RECIPE_PATH).read_bytes()
    pv = app.run_service.preview_repick(parent, STAGE)
    assert (pv.goal, pv.used, pv.skipped, pv.before, pv.after) == \
        (STRENGTH.key, 24, 0, advice.current, advice.better)
    assert (pv.next_stages, pv.lsdyna_check) == (("impact_fit", "validation"), False)

    child = repick(app, parent)
    assert solved(fx, child) == []                                               # 이 단계의 새 해석은 0회
    assert solved(fx, child, "impact_fit") != []                                 # 뒤 단계는 새 확정값으로 이어서 푼다
    new, old = result(fx, child), result(fx, parent)
    assert [(c["candidate_id"], c["parameters"]) for c in new["candidates"]] == \
        [(c["candidate_id"], c["parameters"]) for c in old["candidates"]]
    assert new["best_candidate_id"] == advice.better.candidate_id
    metric = new["best_evaluations"][0]["metrics"][0]
    assert metric["name"] == "stiffness" and metric["rel_error_pct"] <= 10.0
    assert abs(dict(new["best_parameters"]["values"])["emc.static_e"] / TRUE_PARAMS["emc.static_e"] - 1) < 0.1
    assert result(fx, child, "gate.json")["outcome"] == "passed"
    lock = result(fx, child, "locked_material.json")
    assert lock["values"] == new["best_parameters"]
    assert status(app, child) in (RunStatus.SUCCEEDED, RunStatus.COMPLETED_WITH_WARNINGS, RunStatus.GATE_BLOCKED)
    assert result(fx, child, stage=2)["budget_used"] == 6
    assert (fx.root / RECIPE_PATH).read_bytes() == plan_text                     # 프로젝트의 계획 파일은 그대로
    assert app.goal_advisor.after(child, STAGE) is None                          # 이제 '기울기와 강도' 단계다
    notes = [e.detail for e in app.run_service.events(child, 0) if e.message_code == MessageCode.SEARCH_SHIFTED]
    assert notes[0].startswith("다시 고르기:") and "새 해석 없음" in notes[0]


def test_repick_plan_is_the_frozen_plan_with_another_goal(tmp_path: Path) -> None:
    """동결 계획에서 그 단계의 목표·탐색 방법·후보 수만 바뀐다. 그 사이 프로젝트를 고쳐도 이전 실행의 값으로 이어진다."""
    fx = broken_project(tmp_path, stages=2)
    app = fx.app()
    parent = submit_and_run(app, RECIPE_PATH)
    old = app.run_service._frozen_plan(parent)
    set_baseline(app, die_static_e=9.9e4)
    child = app.run_service.repick_run(parent, STAGE, "slope")
    new = app.run_service._frozen_plan(child)
    st, was = new.stages[0], old.stages[0]
    assert (st.objective.objective_id, st.gate.profile_id, st.gate.policy) == (SLOPE.objective, SLOPE.gate, was.gate.policy)
    assert (st.optimizer_ref, st.max_evaluations, st.no_failure) == (REPLAY_REF, 24, False)
    assert (st.cases, st.search, st.observations, st.seed) == (was.cases, was.search, was.observations, was.seed)
    assert to_jsonable(new.stages[1:]) == to_jsonable(old.stages[1:]) and new.baseline == old.baseline
    cont = new.continuation
    assert cont.repick and cont.parent_run_id == parent and cont.parent_candidate_id == result(fx, parent)["best_candidate_id"]
    snap = json.loads((fx.root / "runs" / child / "snapshot/inputs.json").read_text(encoding="utf-8"))
    assert dict(snap["project"]["baseline"]["values"])["die.static_e"] == 1.3e5
    flags = json.loads((fx.root / "runs" / child / "snapshot/nondefault.json").read_text(encoding="utf-8"))
    assert not any(f in ("NONDEFAULT_GATE", "NONDEFAULT_OBJECTIVE") for f in flags["stages"][STAGE])


class Boom(RuntimeError):
    pass


@pytest.mark.parametrize("after", [1, 7])
def test_repick_resumes_after_a_stop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, after: int) -> None:
    fx = broken_project(tmp_path, stages=2)
    app = fx.app()
    parent = submit_and_run(app, RECIPE_PATH)
    whole = repick(app, parent)
    calls, real = [0], pipeline._Ledger.replay

    def broken(self, *a):
        calls[0] += 1
        if calls[0] > after:
            raise Boom
        return real(self, *a)
    child = app.run_service.repick_run(parent, STAGE)
    with monkeypatch.context() as mp:
        mp.setattr(pipeline._Ledger, "replay", broken)
        with pytest.raises(Boom):
            app.worker.run_once()
    assert status(app, child) == RunStatus.INTERRUPTED
    app = fx.app()                                                               # 프로그램을 다시 켠 뒤
    app.run_service.resume(child)
    assert app.worker.run_once() == child
    assert solved(fx, child) == []
    for name in ("stage_result.json", "locked_material.json", "gate.json"):
        assert (fx.root / "runs" / child / "results/stage1" / name).read_bytes() == \
            (fx.root / "runs" / whole / "results/stage1" / name).read_bytes(), name


def test_repick_resumes_from_a_checkpoint_between_rounds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """탐색 상태(후보 목록·다음 번호·이전 탐색 상자)가 중간 저장에 남아 라운드 사이에서도 이어진다."""
    fx = broken_project(tmp_path, optimizer="adaptive_lhs@3")
    recipe = yaml.safe_load((fx.root / RECIPE_PATH).read_text(encoding="utf-8"))
    recipe["stages"][0]["optimizer"]["batch_size"] = 5
    (fx.root / RECIPE_PATH).write_text(yaml.safe_dump(recipe, sort_keys=False, allow_unicode=True), encoding="utf-8")
    app = fx.app()
    parent = submit_and_run(app, RECIPE_PATH)
    whole = repick(app, parent)
    rounds, real = [0], pipeline._ReplayRunner.run

    def stop_third(self, reqs):
        rounds[0] += 1
        if rounds[0] == 3:
            raise Boom
        return real(self, reqs)
    child = app.run_service.repick_run(parent, STAGE)
    with monkeypatch.context() as mp:
        mp.setattr(pipeline._ReplayRunner, "run", stop_third)
        with pytest.raises(Boom):
            app.worker.run_once()
    app.run_service.resume(child)
    assert app.worker.run_once() == child and solved(fx, child) == []
    assert result(fx, child) == result(fx, whole)
    box = pipeline.carried_box(app.project_files, app.run_service._store, child, STAGE)
    assert box and box == pipeline.carried_box(app.project_files, app.run_service._store, parent, STAGE)


def test_run_without_a_best_candidate_can_be_repicked(tmp_path: Path) -> None:
    """재료 표에 파손값이 없어 모든 후보가 점수를 못 낸 실행."""
    fx = broken_project(tmp_path)
    set_baseline(fx.app(), drop=("emc.tens_strain",))
    app = fx.app()
    parent = submit_and_run(app, RECIPE_PATH)
    assert result(fx, parent)["best_candidate_id"] is None and status(app, parent) == RunStatus.GATE_BLOCKED
    advice = app.goal_advisor.after(parent, STAGE)
    assert advice is not None and advice.code == GA.REPICK and advice.current is None and "점수를 낸 후보가 없습니다" in advice.message
    assert app.run_service.preview_repick(parent, STAGE).before is None
    child = repick(app, parent)
    assert solved(fx, child) == [] and status(app, child) == RunStatus.SUCCEEDED
    assert app.run_service._frozen_plan(child).continuation.parent_candidate_id == ""


def test_repicked_run_waits_for_a_person_even_with_automatic_approval(tmp_path: Path) -> None:
    """자동 승인 계획을 다시 고르면 목표를 낮춘 결과다: 자동으로 승인하지 않고, 그 실행에서 이어 간 추가 탐색도 사람이 승인한다."""
    fx = broken_project(tmp_path)
    app = fx.app()
    by_hand = submit_and_run(app, RECIPE_PATH)
    assert REPICK_NEEDS_REVIEW not in app.run_service.preview_repick(by_hand, STAGE).notes      # 원래 사람이 승인하던 계획
    make_preauthorized(fx, allow_warnings=True)
    app = fx.app()
    parent = submit_and_run(app, RECIPE_PATH)
    assert app.run_service._frozen_plan(parent).publish.approval_mode == "preauthorized"
    assert app.run_service.preview_repick(parent, STAGE).notes[-1] == REPICK_NEEDS_REVIEW
    child = repick(app, parent)
    assert status(app, child) == RunStatus.SUCCEEDED and result(fx, child, "gate.json")["outcome"] == "passed"
    assert app.run_service.status(child).approval_state not in ("approved", "held")
    assert not list((fx.root / "runs" / child / "publish").rglob("*.k"))
    more = app.run_service.continue_run(child, STAGE, 2)
    for run in (child, more):
        got, was = app.run_service._frozen_plan(run).publish, app.run_service._frozen_plan(parent).publish
        assert (got.approval_mode, got.preauthorization_policy, got.outputs) == ("manual", None, was.outputs)


def test_earlier_stages_are_carried_over(tmp_path: Path) -> None:
    fx = broken_project(tmp_path, stages=2, cases=2)
    recipe = yaml.safe_load((fx.root / RECIPE_PATH).read_text(encoding="utf-8"))
    bend, impact = recipe["stages"]
    first = {**bend, "id": "first_fit", "cases": ["bend_a_rear"], "material_keys": ["die.static_e"], "objective": SLOPE.objective,
             "gate": {"policy": "stop", "profile": SLOPE.gate}, "optimizer": {"id": "lhs_search@1", "max_evaluations": 12}}
    first["outputs"] = {"lock": "first"}
    recipe["stages"] = [first, {**bend, "cases": ["bend_a_front"]}, impact]
    (fx.root / RECIPE_PATH).write_text(yaml.safe_dump(recipe, sort_keys=False, allow_unicode=True), encoding="utf-8")
    app = fx.app()
    parent = submit_and_run(app, RECIPE_PATH)
    assert result(fx, parent, "gate.json")["outcome"] == "passed" and status(app, parent) == RunStatus.GATE_BLOCKED
    pv = app.run_service.preview_repick(parent, STAGE)
    assert any("first_fit" in n for n in pv.notes) and pv.next_stages == ("impact_fit", "validation")
    child = repick(app, parent)
    assert {j.split(".")[1] for j in submissions(fx.root, child)} <= {"impact_fit", "validation"}
    for name in ("stage_result.json", "locked_material.json"):
        assert result(fx, child, name) == result(fx, parent, name)
    assert result(fx, child, "gate.json", 2)["outcome"] == "passed"
    # 가져온 앞 단계만 있는 실행에서도 그 단계를 푼 실행을 찾아 다시 고른다
    again = app.run_service.repick_run(child, "first_fit", STRENGTH.key)
    assert app.worker.run_once() == again and solved(fx, again, "first_fit") == []
    assert result(fx, again)["best_candidate_id"] == result(fx, parent)["best_candidate_id"]


def test_candidates_with_a_damaged_result_file_are_left_out(tmp_path: Path) -> None:
    fx = broken_project(tmp_path)
    app = fx.app()
    parent = submit_and_run(app, RECIPE_PATH)
    first = app.run_service.preview_repick(parent, STAGE)
    assert first.notes[0] == "목표를 '기울기와 강도'로 바꿈"
    assert app.run_service.preview_repick(parent, STAGE, "slope").notes[0] == "목표를 '기울기만'으로 바꿈"
    better = first.after.candidate_id
    other = next(c["candidate_id"] for c in result(fx, parent)["candidates"] if c["candidate_id"] != better)

    def file_of(candidate: str) -> Path:
        return next((fx.root / "runs" / parent / "jobs" / f"{STAGE}.{candidate}.bend_a_front").rglob("simulation_result.json"))
    file_of(better).write_text(file_of(better).read_text(encoding="utf-8").replace("normal", "norma1"), encoding="utf-8")
    file_of(other).write_bytes(b"")
    app = fx.app()
    pv, advice = app.run_service.preview_repick(parent, STAGE), app.goal_advisor.after(parent, STAGE)
    assert (pv.used, pv.skipped) == (22, 2) == (advice.used, advice.skipped) and "뺀 후보 2개" in pv.notes[1]
    child = repick(app, parent)
    assert solved(fx, child) == [] and result(fx, child)["best_candidate_id"] == pv.after.candidate_id
    assert not {better, other} & {c["candidate_id"] for c in result(fx, child)["candidates"]}


def test_candidates_without_a_result_file_are_left_out(tmp_path: Path) -> None:
    fx = broken_project(tmp_path)
    app = fx.app()
    parent = submit_and_run(app, RECIPE_PATH)
    better = app.run_service.preview_repick(parent, STAGE).after.candidate_id
    for f in (fx.root / "runs" / parent / "jobs" / f"{STAGE}.{better}.bend_a_front").rglob("simulation_result.json"):
        f.unlink()
    pv = app.run_service.preview_repick(parent, STAGE)
    assert (pv.used, pv.skipped) == (23, 1) and pv.after.candidate_id != better and "뺀 후보 1개" in " ".join(pv.notes)
    child = app.run_service.repick_run(parent, STAGE)
    gone = pv.after.candidate_id                                                 # 제출한 뒤 지워진 결과: 그 후보만 뺀다
    for f in (fx.root / "runs" / parent / "jobs" / f"{STAGE}.{gone}.bend_a_front").rglob("simulation_result.json"):
        f.unlink()
    assert app.worker.run_once() == child and solved(fx, child) == []
    ids = [c["candidate_id"] for c in result(fx, child)["candidates"]]
    assert len(ids) == 22 and not {better, gone} & set(ids)


def test_result_damaged_during_the_run_fails_that_candidate_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """후보를 고른 뒤에 깨진 결과: 해석을 새로 내지 않고 그 후보만 실패로 남긴다."""
    fx = broken_project(tmp_path)
    app = fx.app()
    parent = submit_and_run(app, RECIPE_PATH)
    child = app.run_service.repick_run(parent, STAGE)
    real = pipeline.repick.past_stage

    def then_damage(*a):
        past = real(*a)
        for f in (fx.root / "runs" / parent / "jobs" / f"{STAGE}.c0003.bend_a_front").rglob("simulation_result.json"):
            f.write_text("{}", encoding="utf-8")
        return past
    monkeypatch.setattr(pipeline.repick, "past_stage", then_damage)
    assert app.worker.run_once() == child and solved(fx, child) == []
    by_id = {c["candidate_id"]: c for c in result(fx, child)["candidates"]}
    assert len(by_id) == 24 and by_id["c0003"]["status"] == "not_evaluated"
    assert by_id["c0003"]["error_codes"] == [str(ErrorCode.OUTPUT_MISSING)]


def one_layer_breaks(monkeypatch: pytest.MonkeyPatch, share: float, left: float, only: frozenset[str] | None = None) -> None:
    """이전 실행의 해석 곡선을 '시험 파손 변위의 `share`에서 한 층만 깨져 하중이 `left`배가 된 뒤 다시 오르는' 곡선으로 바꿔 읽는다.
    `only` = 바꿀 후보(None이면 모두)."""
    real, at = pipeline.repick.past_result, share * 0.6 * MODEL_BREAK_MM

    def read(files, record):
        res = real(files, record)
        if only is not None and record.job_id.split(".")[2] not in only:
            return res
        return replace(res, curves=tuple(
            (n, replace(c, y=np.where(c.x <= at, c.y, left * c.y)) if n == "force_displacement" else c) for n, c in res.curves))
    monkeypatch.setattr(pipeline.repick, "past_result", read)


@pytest.mark.parametrize("share,left", [(0.45, 0.6), (0.35, 0.7)])
def test_candidates_whose_layer_broke_first_are_not_repicked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, share: float,
                                                             left: float) -> None:
    """파손을 켠 채 푼 해석에서 한 층만 깨졌다가 하중을 되찾은 후보는 탄성계수가 틀려도 기울기가 맞아 보인다: 고르지 않는다."""
    fx = broken_project(tmp_path)
    app = fx.app()
    true = TRUE_PARAMS["emc.static_e"]
    app.project_service.set_search_bounds([("emc.static_e", 0.6 * true, 2.2 * true)])
    parent = submit_and_run(app, RECIPE_PATH)
    scale = {c["candidate_id"]: dict(c["parameters"]["values"])["emc.static_e"] / true for c in result(fx, parent)["candidates"]}
    with monkeypatch.context() as mp:                                            # 탄성계수가 큰 후보만 먼저 깨짐: 맞는 후보를 고른다
        one_layer_breaks(mp, share, left, frozenset(c for c, v in scale.items() if v > 1.2))
        pv = app.run_service.preview_repick(parent, STAGE)
        assert abs(scale[pv.after.candidate_id] - 1) < 0.1
        child = repick(app, parent)
        best = result(fx, child)
        assert best["best_candidate_id"] == pv.after.candidate_id
        assert best["best_evaluations"][0]["metrics"][0]["rel_error_pct"] == pv.after.error_pct
    app = fx.app()
    one_layer_breaks(monkeypatch, share, left)                                   # 모두 먼저 깨짐: 고를 것이 없다
    advice = app.goal_advisor.after(parent, STAGE)
    assert advice is not None and (advice.code, advice.better) == (GA.RERUN_SLOPE, None)
    with pytest.raises(MatfitError, match="기울기를 계산하지 못했다"):
        app.run_service.repick_run(parent, STAGE)


def marks(fx: ProjectFixture, run_id: str) -> set[object]:
    """실행 폴더의 해석 결과에 적힌 '파손을 끄고 풂' 표시. 칸이 없는 파일은 "없음"."""
    files = (fx.root / "runs" / run_id / "jobs").glob(f"{STAGE}.*/*/simulation_result.json")
    return {json.loads(f.read_bytes()).get("failure_off", "없음") for f in files}


def test_results_remember_how_they_were_solved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """떨림으로 볼지 파손으로 볼지는 처음 푼 실행의 조건을 따른다: 다시 고른 실행, 그 실행에서 이어 간 추가 탐색, 거기서 또 다시 고른
    실행까지. 목표가 '기울기만'인 계획으로 다시 컴파일돼도 바뀌지 않는다."""
    fx = broken_project(tmp_path, stages=2)
    app = fx.app()
    parent = submit_and_run(app, RECIPE_PATH)
    child = repick(app, parent)
    assert marks(fx, parent) == marks(fx, child) == {"없음"}
    more = app.run_service.continue_run(child, "impact_fit", 2)                 # 굽힘 단계는 가져오고 새 목표로 컴파일된다
    assert app.worker.run_once() == more and app.run_service._frozen_plan(more).stages[0].no_failure is True
    want = app.run_service.preview_repick(child, STAGE, "slope").after
    assert app.run_service.preview_repick(more, STAGE, "slope").after == want
    last = repick(app, more, "slope")
    assert marks(fx, last) == {"없음"} and result(fx, last)["best_candidate_id"] == want.candidate_id
    write_recipe(fx, "slope")
    assert marks(fx, submit_and_run(app, RECIPE_PATH)) == {True}                # 파손을 끄고 새로 푼 단계
    one_layer_breaks(monkeypatch, 0.45, 0.6)
    for run, goal in ((parent, STRENGTH), (child, SLOPE), (more, SLOPE), (last, STRENGTH)):
        with pytest.raises(MatfitError, match="기울기를 계산하지 못했다"):
            app.run_service.preview_repick(run, STAGE, goal.key)


def test_stage_with_a_raw_card_keeps_the_strict_rule(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """원본 카드에 든 파손 조건은 끌 수 없다."""
    monkeypatch.setenv(LIBRARY_ENV, str(tmp_path / "lib"))
    fx = broken_project(tmp_path / "p", "slope", budgets=(3, 2))
    (tmp_path / "die.k").write_text(KINEMATIC_BREAKING, encoding="utf-8")
    app = fx.app()
    (card,) = app.material_cards.commit(tmp_path / "die.k")
    app.project_service.apply_material_card("die", card.card_id)
    run = submit_and_run(app, RECIPE_PATH)
    assert app.run_service._frozen_plan(run).stages[0].no_failure is True and marks(fx, run) == {"없음"}


def test_repick_is_refused_when_it_cannot_help(tmp_path: Path) -> None:
    fx = broken_project(tmp_path, stages=2)
    app = fx.app()
    pending = app.run_service.submit(RunRequest("recipe", RECIPE_PATH))
    with pytest.raises(MatfitError) as e:                                        # 끝나지 않은 실행
        app.run_service.preview_repick(pending, STAGE)
    assert e.value.code == ErrorCode.INVALID_STATE and app.goal_advisor.after(pending, STAGE) is None
    assert app.worker.run_once() == pending
    for stage, goal in ((STAGE, "full"), (STAGE, "nope"), ("impact_fit", "slope"), ("none", "slope")):
        with pytest.raises(MatfitError) as e:
            app.run_service.preview_repick(pending, stage, goal)
        assert e.value.code == ErrorCode.INVALID_INPUT
    child = repick(app, pending)
    with pytest.raises(MatfitError, match="이미"):
        app.run_service.preview_repick(child, STAGE)


def test_continue_after_repick_keeps_the_new_goal(tmp_path: Path) -> None:
    fx = broken_project(tmp_path)
    app = fx.app()
    child = repick(app, submit_and_run(app, RECIPE_PATH))
    more = app.run_service.continue_run(child, STAGE, 4)
    st = app.run_service._frozen_plan(more).stages[0]
    assert (st.objective.objective_id, st.optimizer_ref, st.no_failure) == (STRENGTH.objective, "lhs_search@1", True)
    assert app.worker.run_once() == more and status(app, more) == RunStatus.SUCCEEDED
    assert len(solved(fx, more)) == 4


@pytest.mark.parametrize("goal", ["slope", "slope_strength"])
def test_slope_goal_passes_from_the_start(tmp_path: Path, goal: str) -> None:
    fx = broken_project(tmp_path, goal)
    app = fx.app()
    rid = submit_and_run(app, RECIPE_PATH)
    assert status(app, rid) == RunStatus.SUCCEEDED and app.goal_advisor.after(rid, STAGE) is None
    res = result(fx, rid)
    assert res["best_evaluations"][0]["metrics"][0]["rel_error_pct"] <= 10.0
    at = 0.6 * MODEL_BREAK_MM
    assert res["best_evaluations"][0]["compare_until"] == pytest.approx(at, rel=0.02)
    # 파손 없이, 시험의 파손 변위 바로 뒤까지만 풀었다
    curve = [r.split(",") for r in (fx.root / "runs" / rid / "results/stage1/best_curves.csv").read_text().splitlines()[1:]]
    sim = [(float(x), float(y)) for _, src, x, y in curve if src == "simulated"]
    assert at < sim[-1][0] <= at * FAILURE_MARGIN * 1.02 and sim[-1][1] == max(y for _, y in sim)
    lock = result(fx, rid, "locked_material.json")                               # 확정값에는 찾은 값만 들어간다
    assert [k for k, _ in lock["values"]["values"]] == ["emc.static_e"]


def test_gpu_run_only_checks_the_picked_values_with_lsdyna(tmp_path: Path) -> None:
    """GPU로 푼 실행도 후보는 다시 풀지 않는다. 고른 값을 LS-DYNA로 확인하는 해석만 새로 든다(미리보기가 알린다)."""
    fx = broken_project(tmp_path)
    base = json.loads((Path(pipeline.__file__).parents[1] / "resources/profiles/execution/mock_test.json").read_text("utf-8"))
    write_config_profile(fx.root, "execution", "mock_gpu", {**base, "solver_mode": "gpu", "verify_profile": "mock_test"})
    app = fx.app()
    parent = app.run_service.submit(RunRequest("recipe", RECIPE_PATH, profile_id="mock_gpu"))
    assert app.worker.run_once() == parent
    assert app.run_service.preview_repick(parent, STAGE).lsdyna_check is True
    child = repick(app, parent)
    best = result(fx, child)["best_candidate_id"]
    assert [j.split(".", 1)[1] for j in submissions(fx.root, child)] == [f"{STAGE}.{best}_lsdyna.bend_a_front"]


def test_picked_run_can_be_published(tmp_path: Path) -> None:
    fx = broken_project(tmp_path, "full")
    app = fx.app()
    child = repick(app, submit_and_run(app, RECIPE_PATH))
    app.publish_service.publish(child)
    html = next((fx.root / "runs" / child / "publish").glob("*.html")).read_text(encoding="utf-8")
    assert result(fx, child)["best_candidate_id"] in html


def test_digest_judges_only_the_compared_part(tmp_path: Path) -> None:
    """해석을 시험의 파손 변위까지만 푼다: 요약이 '곡선이 짧다'거나 '파손 뒤가 다르다'고 하지 않는다."""
    fx = broken_project(tmp_path)
    app = fx.app()
    full = submit_and_run(app, RECIPE_PATH)
    before = app.run_reader.stage_digest(full, STAGE)
    assert "POST_PEAK_MISMATCH:bend_a_front" in before["flags"] and "compare_until" not in before["cases"][0]
    picked = repick(app, full)
    write_recipe(fx, "slope")
    solved_anew = submit_and_run(app, RECIPE_PATH)
    for rid in (picked, solved_anew):
        d = app.run_reader.stage_digest(rid, STAGE)
        assert not any(f.startswith(("CURVE_TRUNCATED", "POST_PEAK_MISMATCH", "FAILURE_MISMATCH")) for f in d["flags"])
        assert d["cases"][0]["compare_until"] == pytest.approx(0.6 * MODEL_BREAK_MM, rel=0.02)
        assert d["cases"][0]["segments"]["pre_peak_nrmse"] < 0.1
        curve = app.run_reader.case_digest(rid, STAGE, "bend_a_front", 16)
        assert "CURVE_TRUNCATED:bend_a_front" not in curve["flags"]


@pytest.mark.parametrize("residual,full_scores", [(None, False), (0.7, False)])
def test_data_without_a_full_drop_is_scored_by_the_slope_goal(tmp_path: Path, residual: float | None, full_scores: bool) -> None:
    fx = broken_project(tmp_path, residual=residual)
    app = fx.app()
    parent = submit_and_run(app, RECIPE_PATH)
    assert (result(fx, parent)["best_candidate_id"] is not None) is full_scores
    assert app.goal_advisor.after(parent, STAGE).code == GA.REPICK
    write_recipe(fx, "slope")
    rid = submit_and_run(app, RECIPE_PATH)
    assert status(app, rid) == RunStatus.SUCCEEDED


def test_rerun_is_advised_when_no_solved_candidate_fits(tmp_path: Path) -> None:
    """찾는 범위에 맞는 기울기가 없던 실행: 다시 고르기로는 안 된다."""
    fx = broken_project(tmp_path)
    app = fx.app()
    set_baseline(app, emc_static_e=1.2e4)
    app.project_service.set_search_bounds([("emc.static_e", 1.0e4, 1.5e4)])
    parent = submit_and_run(app, RECIPE_PATH)
    advice = app.goal_advisor.after(parent, STAGE)
    assert advice is not None and (advice.code, advice.goal) == (GA.RERUN_SLOPE, SLOPE.key)
    assert advice.better is not None and advice.better.error_pct > advice.limit_pct and "새로 실행하세요" in advice.message
    pv = app.run_service.preview_repick(parent, STAGE)
    assert any("합격 기준" in n for n in pv.notes)


def test_no_advice_for_a_passing_full_stage(tmp_path: Path) -> None:
    fx = broken_project(tmp_path, scale=1.0)                                     # 시험과 해석이 같은 변위에서 깨진다
    app = fx.app()
    rid = submit_and_run(app, RECIPE_PATH)
    assert status(app, rid) == RunStatus.SUCCEEDED
    assert app.goal_advisor.after(rid, STAGE) is None and app.goal_advisor.after(rid, "none") is None


def test_advisor_before_reads_the_project(tmp_path: Path) -> None:
    fx = broken_project(tmp_path, bend=0.4)
    app = fx.app()

    def codes(goal, **kw) -> list[str]:
        return [a.code for a in app.goal_advisor.before("bending.3point@1", goal.objective, goal.gate, ("emc.static_e",),
                                                        ("bend_a_front",), **kw)]
    assert codes(FULL) == ["FAILURE_NOT_SEARCHED", "CURVE_BENDS"] == codes(FULL, package_id="pkg_a")
    assert codes(SLOPE) == ["CURVE_BENDS"] and codes(SLOPE, received_keys=("emc.sigma_y",)) == []
    set_baseline(app, emc_sigma_y=90.0)
    assert codes(SLOPE) == []
    register_broken(app, "bend_a_front", residual=None)
    assert codes(FULL) == ["NO_FAILURE_IN_DATA"]
    assert app.goal_advisor.before("impact.compact@1", "x", "y", ("emc.dynamic_e",), ("impact_a_30",)) == ()
