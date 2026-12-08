from __future__ import annotations

import json

import pytest

from ap_pkg_matfit.application.events import MessageCode, RunStatus
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.materials import LockedMaterialSet
from ap_pkg_matfit.infrastructure.solvers.mock import MockOptions
from tests.fixtures.approval_helpers import decision, make_preauthorized
from tests.fixtures.make_project import BASELINE, make_project, submit_and_run, write_config_profile

BUDGETS = (8, 6)


@pytest.fixture
def fx(tmp_path):
    return make_project(tmp_path, budgets=BUDGETS)


def _run(fx, options=None):
    app = fx.app(options)
    return app, submit_and_run(app, fx.recipe_path)


def test_manual_approved_held_rejected_recorded(fx):
    app, rid = _run(fx)
    run = fx.root / "runs" / rid
    assert app.run_service.status(rid).approval_state == "pending"
    assert not (run / "publish/approved_material.json").exists()   # manual 기본: 무인 승인 없음
    held = app.approval_service.record(rid, decision(app, rid, "held", fx.clock))
    assert app.run_service.status(rid).approval_state == "held"
    assert (run / f"publish/reviews/{held.decision_id}.json").is_file()
    assert not (run / "publish/approved_material.json").exists()
    ok = app.approval_service.record(rid, decision(app, rid, "approved", fx.clock))
    assert app.run_service.status(rid).approval_state == "approved"
    approved = json.loads((run / "publish/approved_material.json").read_bytes())
    assert approved["decision_id"] == ok.decision_id and approved["unit_system"] == "ton-mm-s-N-MPa"
    lock = LockedMaterialSet.from_json(json.loads((run / "results/stage1/locked_material.json").read_bytes()))
    s2 = json.loads((run / "results/stage2/stage_result.json").read_bytes())["best_parameters"]
    params = dict(approved["parameters"]["values"])
    for k, v in BASELINE.items():
        if k not in lock.keys:
            assert params[k] == v
    for k, v in lock.values.values:
        assert params[k] == v                               # baseline ← Lock
    for k, v in s2["values"]:
        assert params[k] == v                               # ← Stage 2 최적
    assert approved["lock_ids"] == [lock.lock_id]
    rej = app.approval_service.record(rid, decision(app, rid, "rejected", fx.clock))
    assert app.run_service.status(rid).approval_state == "rejected" and rej.verdict == "rejected"
    codes = [e.message_code for e in app.run_service.events(rid, 0)]
    assert codes.count(MessageCode.APPROVAL_RECORDED) == 3


def test_hash_mismatch_rejected(fx):
    app, rid = _run(fx)
    with pytest.raises(MatfitError) as e:
        app.approval_service.record(rid, decision(app, rid, "approved", fx.clock, result_hash="0" * 64))
    assert e.value.code == ErrorCode.HASH_MISMATCH


def test_gate_blocked_cannot_be_approved(fx):
    write_config_profile(fx.root, "gates", "impact_qualification_v1",
                         {"required_metrics": ["peak_force"], "max_rel_error_pct": -1.0})
    app, rid = _run(fx)
    assert app.run_service.status(rid).status == RunStatus.GATE_BLOCKED
    with pytest.raises(MatfitError) as e:
        app.approval_service.record(rid, decision(app, rid, "approved", fx.clock))
    assert e.value.code == ErrorCode.APPROVAL_DENIED
    assert not (fx.root / "runs" / rid / "publish/reviews").exists()          # 기록하지 않음
    app.approval_service.record(rid, decision(app, rid, "rejected", fx.clock))  # 반려는 언제든
    assert app.run_service.status(rid).approval_state == "rejected"


def test_required_validation_not_evaluated_denied(fx):
    app, rid = _run(fx, MockOptions(fail_jobs=((".validation.", ErrorCode.OUTPUT_MISSING),)))
    assert app.run_service.status(rid).status == RunStatus.SUCCEEDED
    frozen = json.loads((fx.root / "runs" / rid / "results/frozen_result.json").read_bytes())
    assert frozen["validation_required"] and frozen["rank_summaries"][0]["status"] == "not_evaluated"
    with pytest.raises(MatfitError) as e:
        app.approval_service.record(rid, decision(app, rid, "approved", fx.clock))
    assert e.value.code == ErrorCode.APPROVAL_DENIED


def test_manual_mode_has_no_preauthorization(fx):
    app, rid = _run(fx)
    with pytest.raises(MatfitError) as e:
        app.approval_service.evaluate_preauthorization(rid)
    assert e.value.code == ErrorCode.INVALID_STATE


def test_preauthorized_satisfied(fx):
    make_preauthorized(fx)
    app, rid = _run(fx)   # worker가 실행 끝에 evaluate_preauthorization 호출
    st = app.run_service.status(rid)
    assert st.status == RunStatus.SUCCEEDED and st.approval_state == "approved"
    run = fx.root / "runs" / rid
    approved = json.loads((run / "publish/approved_material.json").read_bytes())
    rec = json.loads((run / f"publish/reviews/{approved['decision_id']}.json").read_bytes())
    assert rec["mode"] == "preauthorized" and rec["reviewer"] == "policy:auto_release_v1"
    assert rec["policy_id"] == "auto_release_v1"


def test_preauthorized_unsatisfied_is_held(fx):
    make_preauthorized(fx, with_policy=False)
    app, rid = _run(fx)
    assert app.run_service.status(rid).approval_state == "held"
    assert not (fx.root / "runs" / rid / "publish/approved_material.json").exists()


def test_preauthorized_gate_blocked_is_held(fx):
    make_preauthorized(fx)
    write_config_profile(fx.root, "gates", "impact_qualification_v1",
                         {"required_metrics": ["peak_force"], "max_rel_error_pct": -1.0})
    app, rid = _run(fx)
    st = app.run_service.status(rid)
    assert st.status == RunStatus.GATE_BLOCKED and st.approval_state == "held"
    assert not (fx.root / "runs" / rid / "publish/material.k").exists()


def test_manual_recipe_rejects_forged_preauthorized_decision(fx):
    """수동 레시피에서 record로 mode=preauthorized 승인을 직접 넣어 정책을 우회할 수 없다."""
    import dataclasses
    app, rid = _run(fx)
    forged = dataclasses.replace(decision(app, rid, "approved", fx.clock), mode="preauthorized",
                                 reviewer="policy:auto_release_v1", policy_id="auto_release_v1")
    with pytest.raises(MatfitError) as e:
        app.approval_service.record(rid, forged)
    assert e.value.code == ErrorCode.APPROVAL_DENIED
    assert not (fx.root / "runs" / rid / "publish/approved_material.json").exists()
    assert app.run_service.status(rid).approval_state == "pending"
