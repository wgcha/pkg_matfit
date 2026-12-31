"""에이전트의 '맞출 목표' 규칙(계약 stage38-bend-goals §9): 고를 수 있는 목표, 거절하는 까닭과 글, 이미 풀어 끝낸 실행 찾기, 실행 뒤
제안으로 바꾸는 제안 키. 값은 모두 지어낸 값."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from ap_pkg_matfit.application import goal_policy as GP
from ap_pkg_matfit.application.events import MessageCode, RunEvent, RunStatus
from ap_pkg_matfit.application.plan_builder import StageDraft, StageRow, draft_recipe, plan_optimizers, stage_defaults
from ap_pkg_matfit.application.ports import RunSummary
from ap_pkg_matfit.application.run_reader import RunReader
from ap_pkg_matfit.domain import digest as D
from ap_pkg_matfit.domain.fit_goals import BEND_GOALS, FULL, SLOPE, STRENGTH, goal_by_key
from ap_pkg_matfit.domain.goal_advice import GoalAdvice

BEND, IMPACT = "bending.3point@1", "impact.compact@1"
ELASTIC, YIELD, BREAK = ("emc.static_e",), ("emc.static_e", "emc.sigma_y"), ("emc.static_e", "emc.tens_strain")
NOT_SOLVED = lambda test, cases: ""                                              # noqa: E731


def stage(goal: str | None, keys=YIELD, cases=("c1",), test=BEND, sid="s1") -> GP.GoalStage:
    objective, gate = stage_defaults(test, keys)
    if goal is not None:
        g = goal_by_key(BEND_GOALS, goal)
        objective, gate = g.objective, g.gate
    return GP.GoalStage(sid, test, objective, gate, tuple(keys), tuple(cases))


def advice(recommend: str | None):
    return lambda i: (GoalAdvice("X", "글", recommend, ()),)


# ---------------------------------------------------------------- 고를 수 있는 목표

@pytest.mark.parametrize("default,recommended,want", [
    (SLOPE, (), (SLOPE, STRENGTH, FULL)),                  # 탄성계수만 찾는 단계: 기본이 '기울기만'
    (FULL, (), (FULL,)),
    (FULL, ("slope",), (SLOPE, STRENGTH, FULL)),           # 계획 검사가 권했으면 된다
    (None, (), (FULL,))])
def test_allowed_goals(default, recommended, want) -> None:
    assert GP.allowed_goals(default, recommended) == want


@pytest.mark.parametrize("goal,keys,recommend,refused", [
    (None, ELASTIC, None, False), ("slope", ELASTIC, None, False), ("slope_strength", ELASTIC, None, False),
    ("full", ELASTIC, "slope", False),                     # 제안을 따르지 않고 더 엄한 목표로 두는 것은 언제나 된다
    (None, YIELD, None, False), ("full", YIELD, None, False),
    ("slope", YIELD, "slope", False), ("slope_strength", YIELD, "slope", False),
    ("slope", YIELD, None, True), ("slope_strength", YIELD, None, True),
    ("slope", BREAK, None, True), ("slope_strength", BREAK, None, True)])
def test_lowering_needs_the_default_or_the_advice(goal, keys, recommend, refused) -> None:
    found = GP.refusals([stage(goal, keys)], advice(recommend), NOT_SOLVED)
    assert bool(found) is refused
    if refused:
        (r,) = found
        assert (r.index, r.stage_id, r.goal, r.code, r.run_id) == (0, "s1", goal, "LOWER_GOAL", "")
        assert '"full"' in r.message and "request_human_action" in r.message and "'맞출 목표'" in r.message


@pytest.mark.parametrize("goal,keys", [(None, ELASTIC), ("slope", ELASTIC), ("slope_strength", ELASTIC), ("slope", YIELD)])
def test_a_finished_stricter_run_blocks_even_the_default(goal, keys) -> None:
    asked = []

    def solved(test, cases):
        asked.append((test, cases))
        return "run-7"
    (r,) = GP.refusals([stage(goal, keys)], advice("slope"), solved)             # 권한 목표여도 결과를 본 뒤에는 안 된다
    assert (r.code, r.run_id) == ("RESULT_SEEN", "run-7") and asked == [(BEND, ("c1",))]
    assert "run-7" in r.message and '"full"' in r.message and "request_human_action" in r.message
    assert GP.refusals([stage("full", keys)], advice("slope"), solved) == ()     # 이전 목표를 그대로 두면 된다


def test_other_tests_and_hand_edited_goals_are_left_alone() -> None:
    odd = GP.GoalStage("s2", BEND, SLOPE.objective, FULL.gate, YIELD, ("c1",))
    impact = GP.GoalStage("s3", IMPACT, *stage_defaults(IMPACT), ("emc.dynamic_e",), ("c9",))
    assert odd.has_goals and odd.goal is None and not impact.has_goals and impact.goal is None
    assert GP.refusals([odd, impact], advice(None), lambda *a: "run-7") == ()
    (r,) = GP.refusals([impact, stage("slope", sid="s4")], advice(None), NOT_SOLVED)
    assert (r.index, r.stage_id) == (1, "s4")


# ---------------------------------------------------------------- 이미 풀어 끝낸 실행

def frozen(*, test=BEND, cases=("c1",), kind="fit", compare_range="full", result_dir="results/stage1") -> dict:
    return {"stages": [{"stage_id": "s1", "test_id": test, "kind": kind, "result_dir": result_dir,
                        "cases": [{"case_id": c} for c in cases], "objective": {"compare_range": compare_range}}]}


def reader(plans: dict[str, dict], unfinished_results: tuple[str, ...] = (), lowered: dict[str, tuple[str, ...]] | None = None) -> SimpleNamespace:
    return SimpleNamespace(finished_runs=lambda: iter(plans), plan=lambda r: plans[r], lowered_stages=lambda r: (lowered or {}).get(r, ()),
                           read_json=lambda rel: None if any(f"/{r}/" in f"/{rel}" for r in unfinished_results) else {})


@pytest.mark.parametrize("plan,want", [
    (frozen(), "r1"), (frozen(cases=("c1", "c2")), "r1"),                        # 하나라도 겹치면
    (frozen(cases=("c2",)), ""), (frozen(test="bending.4point@1"), ""), (frozen(kind="validate"), ""),
    (frozen(compare_range="before_failure"), ""),                                # '기울기만'·'기울기와 강도'로 푼 실행
    ({}, ""), ({"stages": [None, {"kind": "fit"}]}, "")])                        # 읽지 못한 계획
def test_solved_past_failure(plan, want) -> None:
    assert GP.solved_past_failure(reader({"r1": plan}), BEND, ("c1", "c3")) == want


def test_solved_past_failure_needs_a_result_and_reads_on() -> None:
    plans = {"r3": {}, "r2": frozen(), "r1": frozen()}
    assert GP.solved_past_failure(reader(plans), BEND, ("c1",)) == "r2"
    assert GP.solved_past_failure(reader(plans, ("r2",)), BEND, ("c1",)) == "r1"      # 결과 없이 멈춘 실행은 건너뛴다
    assert GP.solved_past_failure(reader(plans, ("r1", "r2")), BEND, ("c1",)) == ""


def test_the_latest_result_of_each_case_decides() -> None:
    """사람이 낮은 목표로 다시 푼 케이스는 그 목표를 이어 쓴다. 하나라도 최신이 '파손까지'면 막는다."""
    low = frozen(compare_range="before_failure")
    assert GP.solved_past_failure(reader({"r2": low, "r1": frozen()}), BEND, ("c1",)) == ""            # 낮춰 푼 것이 최신
    assert GP.solved_past_failure(reader({"r3": frozen(), "r2": low}), BEND, ("c1",)) == "r3"          # 그 뒤 '파손까지'를 또 풀었다
    plans = {"r2": low, "r1": frozen(cases=("c1", "c2"))}
    assert GP.solved_past_failure(reader(plans), BEND, ("c1",)) == ""
    assert GP.solved_past_failure(reader(plans), BEND, ("c1", "c2")) == "r1"                           # c2의 최신은 '파손까지'
    assert GP.solved_past_failure(reader(plans, ("r2",)), BEND, ("c1",)) == "r1"                       # 결과가 없으면 최신이 아니다
    both = {"stages": [*low["stages"], *frozen()["stages"]]}
    assert GP.solved_past_failure(reader({"r1": both}), BEND, ("c1",)) == "r1"                         # 한 실행에 둘 다면 엄한 쪽


def test_a_goal_the_agent_lowered_does_not_open_the_next_one() -> None:
    """`GOAL_LOWERED`를 달고 제출한 단계는 건너뛰고 그 앞의 결과로 판정한다. 사람이 낮춰 푼 실행은 그대로 센다."""
    low = frozen(compare_range="before_failure")
    plans = {"r3": low, "r2": low, "r1": frozen()}
    assert GP.solved_past_failure(reader(plans, lowered={"r3": ("s1",), "r2": ("s1",)}), BEND, ("c1",)) == "r1"
    assert GP.solved_past_failure(reader(plans, lowered={"r3": ("s1",)}), BEND, ("c1",)) == ""         # r2는 사람이 낮췄다
    assert GP.solved_past_failure(reader(plans, lowered={"r3": ("s2",)}), BEND, ("c1",)) == ""         # 다른 단계의 알림
    assert GP.solved_past_failure(reader({"r2": low}, lowered={"r2": ("s1",)}), BEND, ("c1",)) == ""


def test_lowered_flags_name_each_stage() -> None:
    stages = [stage("slope", cases=("c1",), sid="a"), stage("slope_strength", cases=("c2",), sid="b"),
              stage("full", cases=("c1",), sid="c"), stage(None, ("emc.dynamic_e",), ("c1",), IMPACT, "d")]
    assert GP.lowered_flags(stages, lambda test, cases: "r1" if "c1" in cases else "") == ("GOAL_LOWERED:a",)
    assert GP.lowered_flags(stages, NOT_SOLVED) == ()


def test_finished_runs_are_ordered_by_the_finish() -> None:
    """함께 돈 실행은 먼저 만든 것이 나중에 끝날 수 있다. 끝난 뒤의 승인 기록은 순서를 바꾸지 않는다."""
    def ev(code, at, seq):
        return RunEvent("r", seq, at, None, None, "x", 0, None, code, "")
    events = {"r1": [ev(MessageCode.RUN_FINISHED, "2026-01-01T09", 1)],
              "r2": [ev(MessageCode.RUN_FINISHED, "2026-01-01T05", 1), ev(MessageCode.APPROVAL_RECORDED, "2026-01-02T00", 2)],
              "r3": [ev(MessageCode.RUN_STARTED, "2026-01-01T06", 1)], "r4": [], "r5": [ev(MessageCode.RUN_CANCELLED, "2026-01-01T09", 1)]}
    status = {"r3": "running", "r5": "cancelled"}
    runs = [RunSummary(r, RunStatus(status.get(r, "succeeded")), "none", None, 0, None, len(e), None, "2026-01-01T01" if r == "r4" else "2026-01-03")
            for r, e in events.items()]
    store = SimpleNamespace(list_runs=lambda: runs, events=lambda r, after, limit: [e for e in events[r] if e.seq > after][:limit])
    assert RunReader(SimpleNamespace(), store).finished_runs() == ["r5", "r1", "r2", "r4"]


def test_received_keys_come_from_the_earlier_stage() -> None:
    a = GP.GoalStage("s1", BEND, "", "", YIELD, (), lock_output="out")
    b = GP.GoalStage("s2", BEND, "", "", ELASTIC, (), lock_from="s1.out")
    lost = GP.GoalStage("s3", BEND, "", "", ELASTIC, (), lock_from="project:locks/none.json#sha256=00")
    files = SimpleNamespace(exists=lambda rel: False)
    assert GP.received_keys(files, (a, b, lost), 1) == YIELD
    assert GP.received_keys(files, (a, b, lost), 0) == GP.received_keys(files, (a, b, lost), 2) == ()


# ---------------------------------------------------------------- 초안과 탐색 방법

def test_draft_takes_a_goal_by_name() -> None:
    manifest = SimpleNamespace(cases=(), execution_profiles={}, default_profile="p")

    def drafted(**kw):
        recipe, issues = draft_recipe(manifest, [StageDraft("s1", kw.pop("test", BEND), ("c1",), ELASTIC, **kw)], recipe_id="t",
                                      revision=1, created_by="x", package_id="pkg", base=None, execution_profile="p", adaptive=True)
        st = recipe["stages"][0]
        return (st["objective"], st["gate"]["profile"]), [m for _, m in issues]
    assert drafted()[0] == (SLOPE.objective, SLOPE.gate)
    for g in BEND_GOALS:
        assert drafted(goal=g.key) == ((g.objective, g.gate), [])
    assert any("맞출 목표" in m for m in drafted(goal="none")[1])
    assert any("맞출 목표" in m for m in drafted(goal="slope", test=IMPACT)[1])


def test_stages_of_rows_keep_the_order_and_the_lock() -> None:
    rows = [StageRow(stage_id="a", material_keys=YIELD, cases=("c1",), lock_output="o"),
            StageRow(stage_id="b", test=IMPACT, lock_from="a.o")]
    a, b = GP.stages_of_rows(rows)
    assert (a.stage_id, a.goal, a.default, a.case_ids) == ("a", FULL, FULL, ("c1",)) and (b.lock_from, b.goal) == ("a.o", None)


def test_replay_cannot_be_planned() -> None:
    assert plan_optimizers(("adaptive_lhs@3", "replay@1", "lhs_search@1")) == ("adaptive_lhs@3", "lhs_search@1")


# ---------------------------------------------------------------- 제안 키

def test_goal_codes_become_suggestions() -> None:
    assert D.suggestions(status="gate_blocked", error_code=None, goal_codes=("REPICK",)) == ("repick_by_slope",)
    assert D.suggestions(status="gate_blocked", error_code=None, goal_codes=("RERUN_SLOPE", "OTHER")) == ("rerun_slope_goal",)
    replaced = {c for c in D.SUGGESTION_RULES if D.goal_replaces(c)}
    assert {D.SUGGESTION_RULES[c] for c in replaced} == {"increase_budget", "review_bounds_or_budget"}
    assert D.goal_replaces("NOT_CONVERGED") and not D.goal_replaces("AT_BOUND:emc.static_e") and not D.goal_replaces("NONE")
