"""실행 산출물 순수 판독 규칙(domain/run_view, 단계 20 §1): 화면(ui/run_data)과 에이전트 요약이 같은 규칙을 쓴다.
파일 IO 없이 JSON 값만 받는다."""
from __future__ import annotations

import json
import math

import numpy as np
import pytest

from ap_pkg_matfit.domain import run_view as RV
from ap_pkg_matfit.ui import run_data

STAGE = {"stage_id": "S1", "max_evaluations": 10, "search": {"keys": ["m.a", "m.b"], "lower": [0.0, 1.0],
                                                             "upper": [10.0, 2.0], "units": ["MPa", ""]},
         "cases": [{"case_id": "c1"}, {"case_id": "c2"}]}


def _cand(cid, loss, a, b=1.5, stage="S1"):
    return {"stage_id": stage, "candidate_id": cid, "loss": loss, "status": "ok",
            "parameters": {"values": [["m.a", a], ["m.b", b]]}, "job_ids": [f"{stage}.{cid}.c1"],
            "evaluations": [{"case_id": "c1", "loss": loss}, "junk"]}


def _state(lo, hi, keys=("m.a", "m.b")):
    return {"payload_json": json.dumps({"space": {"keys": list(keys)}, "box_lower": lo, "box_upper": hi})}


def test_reexports_from_ui_are_the_same_objects():
    for name in ("Candidate", "StageLive", "ParamRow", "Observation", "AlignedCurve", "plan_stage", "best_of",
                 "best_so_far", "param_rows", "case_of_job", "align_for_display"):
        assert getattr(run_data, name) is getattr(RV, name), name


def test_candidates_keep_evaluations_without_changing_equality():
    (c,) = RV.candidates_of([_cand("k0001", 2.0, 3.0), _cand("k0002", 1.0, 4.0, stage="S2")], "S1")
    assert c.params == {"m.a": 3.0, "m.b": 1.5} and c.job_ids == ("S1.k0001.c1",)
    assert c.evaluations == ({"case_id": "c1", "loss": 2.0},)
    assert c == RV.Candidate("k0001", 2.0, {"m.a": 3.0, "m.b": 1.5}, ("S1.k0001.c1",), "ok")
    assert "evaluations" not in repr(c)
    bad = RV.candidates_of([{"candidate_id": "x", "loss": "?"}], "S1")[0]
    assert math.isnan(bad.loss) and bad.params == {}


def test_stage_live_completed_uses_evaluations_and_reads_nothing_else():
    def boom():
        raise AssertionError("완료 단계는 live 파일을 읽지 않는다")

    def cps():
        raise AssertionError("완료 단계는 체크포인트를 읽지 않는다")
        yield  # pragma: no cover

    sl = RV.stage_live_from(STAGE, [_cand("k0002", 1.0, 2.0), _cand("k0001", 2.0, 3.0)], cps(), boom)
    assert [c.candidate_id for c in sl.cands] == ["k0001", "k0002"] and sl.used == 2 and sl.budget == 10
    assert sl.pending == [] and sl.box == {}


def test_stage_live_running_from_cursor_and_live_file():
    cursor = {"stage_id": "S1", "evaluations": [_cand("k0001", 2.0, 3.0)],
              "batch": [_cand("k0002", None, 4.0), _cand("k0003", None, 5.0)], "budget_used": 1,
              "optimizer_state": _state([1.0, 1.1], [9.0, 1.9])}
    newest = {"cursors": [cursor]}
    live = [_cand("k0002", 0.5, 4.0)]
    sl = RV.stage_live_from(STAGE, None, iter([None, newest]), lambda: live)
    assert [c.candidate_id for c in sl.cands] == ["k0001", "k0002"]
    assert [(p.candidate_id, p.status, p.job_ids) for p in sl.pending] == [
        ("k0003", "running", ("S1.k0003.c1", "S1.k0003.c2"))]
    assert sl.box == {"m.a": (1.0, 9.0), "m.b": (1.1, 1.9)} and sl.used == 2
    other = {"cursors": [{"stage_id": "S0"}]}
    assert RV.stage_live_from(STAGE, None, iter([other, newest]), lambda: live).cands == []   # 아직 시작 전
    old = dict(cursor)                                                  # 커서 없는 예전 체크포인트
    assert [c.candidate_id for c in RV.stage_live_from(STAGE, None, iter([old]), lambda: None).cands] == ["k0001"]


def test_stage_live_splits_queued_when_job_start_is_known():
    """단계 36: 한 라운드를 한 번에 제안하므로, 잡이 하나도 시작 안 한 후보는 `queued`(동시 해석 칸 기다림)로 나눈다.
    잡 시작 여부를 알려 주지 않는 읽기(에이전트 요약)는 예전처럼 제안된 후보 모두 `pending`."""
    cursor = {"stage_id": "S1", "evaluations": [], "budget_used": 0,
              "batch": [_cand("k0001", None, 3.0), _cand("k0002", None, 4.0), _cand("k0003", None, 5.0)]}
    started = {"S1.k0001.c2", "S1.k0002.c1"}
    sl = RV.stage_live_from(STAGE, None, iter([{"cursors": [cursor]}]), lambda: [_cand("k0001", 0.4, 3.0)],
                            started=started.__contains__)
    assert [c.candidate_id for c in sl.cands] == ["k0001"]                  # 끝난 후보는 시작 여부와 무관
    assert [(c.candidate_id, c.status) for c in sl.pending] == [("k0002", "running")]
    assert [(c.candidate_id, c.status) for c in sl.queued] == [("k0003", "queued")]
    old = RV.stage_live_from(STAGE, None, iter([{"cursors": [cursor]}]), lambda: [])
    assert [c.candidate_id for c in old.pending] == ["k0001", "k0002", "k0003"] and old.queued == []


def test_last_box_newest_state_and_stops_at_non_adaptive_state():
    with_box = {"cursors": [{"stage_id": "S1", "optimizer_state": _state([2.0, 1.2], [8.0, 1.8])}]}
    finished = {"cursors": [{"stage_id": "S1", "optimizer_state": None}, {"stage_id": "S2"}]}
    assert RV.last_box("S1", [finished, None, with_box]) == {"m.a": (2.0, 8.0), "m.b": (1.2, 1.8)}
    plain = {"cursors": [{"stage_id": "S1", "optimizer_state": {"payload_json": json.dumps({"x": 1})}}]}

    def rest():
        yield plain
        raise AssertionError("상자 없는 스냅샷에서 멈춰야 한다")

    assert RV.last_box("S1", rest()) == {}
    assert RV.last_box("S9", [with_box]) == {}


@pytest.mark.parametrize("value, frac, at", [(0.0, 0.0, True), (0.1, 0.01, True), (0.11, 0.011, False),
                                             (5.0, 0.5, False), (9.9, 0.99, True), (10.0, 1.0, True),
                                             (12.0, 1.2, True), (-1.0, -0.1, True)])
def test_bound_fraction_and_near_bound(value, frac, at):
    f = RV.bound_fraction(value, 0.0, 10.0)
    assert f == pytest.approx(frac) and RV.near_bound(f) is at
    row = RV.ParamRow("m.a", value, "", 0.0, 10.0)
    assert row.fraction == pytest.approx(frac) and row.at_bound is at


def test_bound_fraction_undefined():
    assert RV.bound_fraction(1.0, None, 2.0) is None and RV.bound_fraction(1.0, 2.0, 2.0) is None
    assert RV.bound_fraction(float("nan"), 0.0, 1.0) is None and RV.near_bound(None) is False


def test_curve_from_result_picks_kind_or_first():
    res = {"curves": [["c1", {"x_kind": "time", "x": [0, 1], "y": [0, 2]}],
                      ["c2", {"x_kind": "displacement", "x": [0, 3], "y": [0, 4]}]]}
    x, y = RV.curve_from_result(res, "displacement")
    assert x.tolist() == [0.0, 3.0] and y.tolist() == [0.0, 4.0]
    x, _ = RV.curve_from_result(res, "strain")
    assert x.tolist() == [0.0, 1.0]
    assert RV.curve_from_result({"curves": []}) is None and RV.curve_from_result(None) is None


def test_best_and_case_helpers():
    cands = RV.candidates_of([_cand("k2", 1.0, 1.0), _cand("k1", 1.0, 2.0), _cand("k3", float("nan"), 3.0)], "S1")
    assert RV.best_of(cands).candidate_id == "k1" and RV.best_of(cands[2:]) is None
    assert RV.best_so_far([3.0, float("nan"), 2.0, 5.0]) == [3.0, 3.0, 2.0, 2.0]
    assert RV.case_of_job("r1.S1.k0001.c_one") == "c_one"
    assert RV.plan_stage({"stages": [STAGE]}, "S1") is STAGE and RV.plan_stage(None, "S1") is None


def test_align_for_display_passthrough_without_time_objective():
    xy = (np.linspace(0, 1, 5), np.linspace(0, 2, 5))
    out = RV.align_for_display({"objective": {"curve": "force_displacement"}}, None, xy)
    assert out.xy is xy and out.shift_s is None and out.incomplete is False


# ---------------------------------------------------------------- 떨림을 거르는 단계의 그림

def _shear_stage(**kw):
    return {"stage_id": "s", "kind": "fit", "test_id": "tape.shear@1",
            "objective": {"time_align": "onset", "onset_fraction": 0.05, "lowpass_hz": 5000.0, **kw}}


def test_filtered_curves_follow_the_objective_and_its_target():
    """거르는 단계만. 여러 벌이면 평균이 아니라 목적함수가 견주는 곡선(`target`)을 거르고, 이미 당긴 해석 곡선을 주어도 같다."""
    t = np.linspace(0.0, 5e-4, 501)
    pulse = np.where(t < 1e-4, 1000.0, 0.0)
    obs = RV.Observation("c", "time", "s", "N", t, pulse, pulse, pulse, target=(t, 1.2 * pulse))
    late = (t + 2e-5, pulse)
    out = RV.filtered_for_display(_shear_stage(), obs, {"a": late})
    assert out.lowpass_hz == 5000.0 and out.raw_test[1].max() == pytest.approx(1200.0)
    assert out.test[1].max() == pytest.approx(1.2 * out.simulated["a"][1].max(), rel=0.02) and out.test[1].max() < 1190.0
    again = RV.filtered_for_display(_shear_stage(), obs, {"a": out.raw_simulated["a"]})
    assert np.allclose(again.simulated["a"][1], out.simulated["a"][1])
    assert RV.filtered_for_display(_shear_stage(lowpass_hz=0), obs, {"a": late}) is None
    assert RV.filtered_for_display(_shear_stage(), None, {"a": late}) is None and RV.filtered_for_display(None, obs, {}) is None


def test_a_validation_case_is_judged_by_the_last_fit_of_its_test():
    fits = [{**_shear_stage(), "stage_id": k} for k in ("first", "last")]
    normal = {"stage_id": "n", "kind": "fit", "test_id": "tape.impact@1", "objective": {}}
    check = {"stage_id": "v", "kind": "validate", "cases": [{"case_id": "c", "test_id": "tape.shear@1"}]}
    plan = {"stages": [*fits, normal, check]}
    assert RV.judging_stage(plan, check, "c")["stage_id"] == "last" and RV.judging_stage(plan, check, "other") is None
    assert RV.judging_stage(plan, normal, "x") is normal and RV.judging_stage(plan, None, "c") is None
