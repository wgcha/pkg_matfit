"""P4(H3): 워커는 제출 때 동결한 plan.json을 재컴파일 없이 해시 확인 후 그대로 실행한다."""
from __future__ import annotations

import dataclasses
import json

import pytest

from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.errors import ErrorCode
from ap_pkg_matfit.infrastructure.solvers.mock import InjectedCrash, MockOptions
from tests.fixtures.make_project import make_project, submit_and_run, write_config_profile

BUDGETS = (4, 3)
FILES = ("results/stage1/stage_result.json", "results/stage2/stage_result.json", "results/frozen_result.json")


def test_worker_runs_submitted_plan_after_project_changes(tmp_path):
    fx = make_project(tmp_path, n_cases=1, budgets=BUDGETS)
    ref = submit_and_run(fx.app(), fx.recipe_path)
    app = fx.app()
    run_id = app.run_service.submit(RunRequest("recipe", fx.recipe_path))
    frozen_plan = (fx.root / "runs" / run_id / "snapshot/plan.json").read_bytes()
    # 제출 뒤: 목적함수 프로필 덮어쓰기 + 패키지 치수 변경
    write_config_profile(fx.root, "objectives", "bending_stiffness_v1", {
        "curve": "force_displacement",
        "metrics": [{"name": "max_load", "weight": 3.0, "required_pct": 1.0, "challenge_pct": 0.5}],
        "r2_weight": 0.0, "failure_weight": 0.0, "failure_required": False,
        "min_overlap_fraction": 0.9, "stiffness_fraction": 0.5})
    pkg = app.project_service.load().packages[0]
    app.project_service.update_package(dataclasses.replace(pkg, length_mm=20.0, width_mm=3.0))
    assert app.project_service.load().packages[0].length_mm == 20.0
    assert app.worker.run_once() == run_id
    st = app.run_service.status(run_id)
    assert st.status == RunStatus.SUCCEEDED, st.error_code
    assert (fx.root / "runs" / run_id / "snapshot/plan.json").read_bytes() == frozen_plan
    for rel in FILES:  # 제출 당시 계획 그대로 → 변경 전 실행과 결과 동일
        assert (fx.root / "runs" / run_id / rel).read_bytes() == (fx.root / "runs" / ref / rel).read_bytes(), rel
    # 동결 플랜 조회(UI)도 제출 당시 값
    assert [r.stage_id for r in app.run_service.stage_table(run_id)] == ["static_fit", "impact_fit", "validation"]


def test_tampered_plan_is_hash_mismatch(tmp_path):
    fx = make_project(tmp_path, n_cases=1, budgets=BUDGETS)
    app = fx.app()
    run_id = app.run_service.submit(RunRequest("recipe", fx.recipe_path))
    p = fx.root / "runs" / run_id / "snapshot/plan.json"
    data = json.loads(p.read_bytes())
    data["plan"]["stages"][0]["max_evaluations"] = 99
    p.write_text(json.dumps(data), encoding="utf-8")
    # 실행기 판정만 본다(종료 뒤 발행 단계도 같은 동결 플랜을 읽어 HASH_MISMATCH로 멈춘다)
    claim = app.worker.store.claim_next("w")
    assert app.worker.executor.execute(claim) == RunStatus.FAILED
    st = app.run_service.status(run_id)
    assert st.status == RunStatus.FAILED and st.error_code == ErrorCode.HASH_MISMATCH


def test_old_snapshot_without_new_fields_still_loads(tmp_path):
    """새 필드가 없는 옛 plan.json(원본 dict 해시)도 decode돼 실행된다."""
    from ap_pkg_matfit.domain.hashing import content_hash

    fx = make_project(tmp_path, n_cases=1, budgets=BUDGETS, validation=False)
    app = fx.app()
    run_id = app.run_service.submit(RunRequest("recipe", fx.recipe_path))
    p = fx.root / "runs" / run_id / "snapshot/plan.json"
    data = json.loads(p.read_bytes())
    plan = data["plan"]
    plan.pop("material_modes")
    for st in plan["stages"]:
        st.pop("wave")
        st.pop("lock_confirmation")
        if st["search"] is not None:          # 검증 단계(역할 기반)는 탐색 공간이 없다
            st["search"].pop("hard_lower")
            st["search"].pop("hard_upper")
    data["plan_hash"] = content_hash(plan)
    p.write_text(json.dumps(data), encoding="utf-8")
    store = app.worker.store
    con = store._connect()  # noqa: SLF001 - 옛 실행 재현: 저장된 plan_hash를 옛 해시로 바꾼다
    con.execute("UPDATE runs SET plan_hash=? WHERE run_id=?", (data["plan_hash"], run_id))
    # 중간 장애 → 재개(체크포인트의 계획 해시도 옛 해시 그대로)
    crashing = fx.app(MockOptions(crash_after_jobs=3))
    with pytest.raises(InjectedCrash):
        crashing.worker.run_once()
    app.run_service.resume(run_id)
    assert app.worker.run_once() == run_id
    assert app.run_service.status(run_id).status == RunStatus.SUCCEEDED
    ref = submit_and_run(fx.app(), fx.recipe_path)
    for rel in ("results/stage1/stage_result.json", "results/stage2/stage_result.json"):
        assert (fx.root / "runs" / run_id / rel).read_bytes() == (fx.root / "runs" / ref / rel).read_bytes()


def test_material_modes_frozen_and_reach_jobs(tmp_path):
    """층별 재료 모드: 패키지 → RunPlan.material_modes(동결) → 잡 재료 resolve 한 경로."""
    fx = make_project(tmp_path, n_cases=1, budgets=(2, 2), validation=False)
    app = fx.app()
    app.project_service.set_baseline({"emc.sigma_y": 500.0})
    pkg = app.project_service.load().packages[0]
    layers = tuple(dataclasses.replace(la, material_model="plastic") if la.material == "emc" else la
                   for la in pkg.layers)
    app.project_service.update_package(dataclasses.replace(pkg, layers=layers))
    run_id = submit_and_run(app, fx.recipe_path)
    run = fx.root / "runs" / run_id
    assert json.loads((run / "snapshot/plan.json").read_bytes())["plan"]["material_modes"] == [["emc", "plastic"]]
    mat = json.loads((run / "jobs/static_fit.c0001.bend_a_front/attempt-0001/material.json").read_bytes())
    fields = {m["title"]: m["fields"] for m in json.loads(mat["text"])["materials"]}
    assert fields["emc"]["sigy"] == 500.0 and "mxeps" not in fields["emc"]   # plastic: 침식 필드 제거
