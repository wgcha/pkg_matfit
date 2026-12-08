from __future__ import annotations

import json

from ap_pkg_matfit.application.events import MessageCode, RunStatus
from ap_pkg_matfit.domain.materials import LockedMaterialSet, ParameterSet, static_field_hash

from tests.fixtures.make_project import submit_and_run


def test_two_stage_run_locks_static_fields(project):
    app = project.app()
    run_id = submit_and_run(app, project.recipe_path)
    st = app.run_service.status(run_id)
    assert st.status == RunStatus.SUCCEEDED, st
    assert st.approval_state == "pending"
    run = project.root / "runs" / run_id
    lock = LockedMaterialSet.from_json(json.loads((run / "results/stage1/locked_material.json").read_bytes()))
    assert lock.keys == ("die.static_e", "emc.static_e")
    assert lock.static_hash == static_field_hash(lock.values, lock.keys, lock.model_id, lock.schema_version,
                                                 dict(lock.units))
    decks = sorted((run / "jobs").glob("impact_fit.*/attempt-*/deck.json"))
    assert len(decks) == 6 * 2
    for p in decks:
        deck = json.loads(p.read_bytes())
        params = ParameterSet.from_json(deck["material"]["parameters"]["values"])
        for k in lock.keys:
            assert params.get(k) == lock.values.get(k), (p, k)
        assert deck["locked_keys"] == list(lock.keys)
        assert deck["lock_static_hash"] == lock.static_hash == deck["static_hash"]
    # Stage 1 잡에는 Lock이 없다
    s1 = json.loads(next((run / "jobs").glob("static_fit.*/attempt-*/deck.json")).read_bytes())
    assert s1["lock_static_hash"] is None
    events = list(app.run_service.events(run_id, 0))
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    codes = [e.message_code for e in events
             if e.message_code not in (MessageCode.REPORT_WRITTEN, MessageCode.PUBLISHED)]  # 단계 4 발행 이벤트 제외
    assert codes[0] == MessageCode.RUN_QUEUED and codes[-1] == MessageCode.RUN_FINISHED
    assert MessageCode.LOCK_WRITTEN in codes and MessageCode.VALIDATION_FINISHED in codes
    for rel in ("results/stage1/stage_result.json", "results/stage1/evaluations.json", "results/stage1/gate.json",
                "results/stage1/best_curves.csv", "results/stage2/stage_result.json",
                "results/validation/rank_summary.json", "results/frozen_result.json",
                "snapshot/plan.json", "snapshot/recipe_resolved.json", "snapshot/inputs.json",
                "snapshot/execution_profile.json", "manifest.json"):
        assert (run / rel).is_file(), rel
    assert run_id not in (run / "results/stage1/stage_result.json").read_text(encoding="utf-8")
    ranks = json.loads((run / "results/validation/rank_summary.json").read_bytes())["rank_summaries"]
    assert ranks[0]["status"] == "evaluated"
    plan = json.loads((run / "snapshot/plan.json").read_bytes())
    assert plan["plan_hash"] and plan["plan"]["mode"] == "recipe"
