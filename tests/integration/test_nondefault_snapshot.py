"""제출 때 동결하는 `runs/<id>/snapshot/nondefault.json`(단계 20 A2 §9.7.3 P1).

- GUI·CLI 경로(`RunService.submit`)도 쓴다: 내용 = 같은 계획의 `RunService.plan_flags`, `plan_hash`는 그대로
  (플래그는 계획 밖 — 동결 계획 `load_plan`이 컴파일한 해시로 열린다), 실행은 평소처럼 끝난다.
- 에이전트 경로(프로그램 호스트로 연 App, `plan_draft` 레시피)도 같다: 기본 합격 기준이라 게이트·목적함수 플래그 없음.
- 계산 실패 → 제출 성공 + `error`(플래그 없음). 파일 쓰기 실패 → 제출 성공 + 파일 없음.
- 추가 탐색(`continue_run`)도 새 실행에 쓴다(그때 프로젝트 기준). 파일 없는 예전 실행·깨진 파일 → `read_nondefault`
  None. (`result_stage_digest`에 합치는 일은 `run_reader`·`digest` 소유 P4.)"""
from __future__ import annotations

import dataclasses
import json

from ap_pkg_matfit.agent.spec import Mode
from ap_pkg_matfit.agent.toolset import build_toolset
from ap_pkg_matfit.agent.tools.plan import PLAN_TOOLS
from ap_pkg_matfit.application._snapshot import load_plan
from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.nondefault import NONDEFAULT_SNAPSHOT, read_nondefault
from ap_pkg_matfit.application.run_service import RunRequest
from tests.fixtures.agent_host import make_host
from tests.fixtures.make_project import BASELINE, RECIPE_PATH, make_project

BOUNDS = ["NONDEFAULT_BOUNDS:die.static_e", "NONDEFAULT_BOUNDS:emc.dynamic_e", "NONDEFAULT_BOUNDS:emc.static_e"]


def _fx(tmp_path, **kw):
    return make_project(tmp_path, n_cases=1, budgets=(4, 4), validation=False, **kw)


def _file(fx, rid):
    return fx.root / "runs" / rid / NONDEFAULT_SNAPSHOT


def test_gui_submit_freezes_flags_and_keeps_plan_hash(tmp_path):
    fx = _fx(tmp_path)
    app = fx.app()
    plan, _profile, _w = app.run_service.compile_plan(RECIPE_PATH)
    rid = app.run_service.submit(RunRequest("recipe", RECIPE_PATH))
    raw = json.loads(_file(fx, rid).read_text(encoding="utf-8"))
    assert raw == app.run_service.plan_flags(plan).as_dict()
    assert raw["v"] == 1 and raw["error"] is None and raw["flags"] == BOUNDS + ["NONDEFAULT_OBJECTIVE"]
    assert raw["stages"] == {"static_fit": BOUNDS[0:1] + BOUNDS[2:],
                             "impact_fit": [BOUNDS[1], "NONDEFAULT_OBJECTIVE"], "validation": []}
    assert {d["flag"] for d in raw["details"]} == set(raw["flags"])
    assert read_nondefault(app.project_files, rid) == raw
    frozen = load_plan(app.project_files, app.registry, None, rid, plan.plan_hash())   # 해시가 다르면 HASH_MISMATCH
    assert frozen.plan_hash() == plan.plan_hash()
    assert app.worker.run_once() == rid
    assert app.run_service.status(rid).status in (RunStatus.SUCCEEDED, RunStatus.GATE_BLOCKED)
    assert json.loads(_file(fx, rid).read_text(encoding="utf-8")) == raw              # 실행 뒤에도 그대로


def test_compute_failure_still_submits(tmp_path, monkeypatch):
    fx = _fx(tmp_path)
    app = fx.app()

    def boom(*_a, **_k):
        raise RuntimeError("계산 실패(시험)")

    monkeypatch.setattr("ap_pkg_matfit.application.nondefault.plan_details", boom)
    rid = app.run_service.submit(RunRequest("recipe", RECIPE_PATH))
    data = read_nondefault(app.project_files, rid)
    assert data["flags"] == [] and data["stages"] == {} and data["error"].startswith("RuntimeError")
    assert app.worker.run_once() == rid


def test_write_failure_still_submits(tmp_path, monkeypatch):
    fx = _fx(tmp_path)
    app = fx.app()

    def fail(*_a, **_k):
        raise OSError("디스크 가득(시험)")

    monkeypatch.setattr("ap_pkg_matfit.application.nondefault.write_nondefault", fail)
    rid = app.run_service.submit(RunRequest("recipe", RECIPE_PATH))
    assert not _file(fx, rid).exists() and read_nondefault(app.project_files, rid) is None
    assert app.worker.run_once() == rid


def test_old_or_broken_file_reads_as_none(tmp_path):
    fx = _fx(tmp_path)
    app = fx.app()
    rid = app.run_service.submit(RunRequest("recipe", RECIPE_PATH))
    _file(fx, rid).write_text("{broken", encoding="utf-8")
    assert read_nondefault(app.project_files, rid) is None
    _file(fx, rid).write_text("[1, 2]", encoding="utf-8")
    assert read_nondefault(app.project_files, rid) is None
    _file(fx, rid).unlink()                                                     # 예전 실행(파일 없음)
    assert read_nondefault(app.project_files, rid) is None
    assert read_nondefault(app.project_files, "20990101T000000Z-none") is None


def test_continue_run_freezes_flags_of_its_time(tmp_path):
    truth = {"die.static_e": BASELINE["die.static_e"] * 2.5, "emc.static_e": BASELINE["emc.static_e"] * 2.5,
             "emc.dynamic_e": BASELINE["emc.static_e"] * 2.5}
    fx = _fx(tmp_path, true_params=truth)
    app = fx.app()
    ps = app.project_service
    ps.save(dataclasses.replace(ps.load(), search_bounds=()))                  # 자동 범위 → 범위 플래그 없음
    parent = app.run_service.submit(RunRequest("recipe", RECIPE_PATH))
    assert read_nondefault(app.project_files, parent)["flags"] == ["NONDEFAULT_OBJECTIVE"]
    assert app.worker.run_once() == parent
    assert app.run_service.status(parent).status == RunStatus.GATE_BLOCKED
    # 그사이 사람이 범위를 바꿈: 이어 갈 Stage 키(continued 범위)는 건너뛰고 뒤 Stage 키는 표시
    ps.set_search_bounds([("die.static_e", 1.0e5, 1.6e5), ("emc.dynamic_e", 2.0e4, 4.0e4)])
    child = app.run_service.continue_run(parent, "static_fit", budget=4)
    data = read_nondefault(app.project_files, child)
    assert data is not None and data["error"] is None
    assert data["flags"] == ["NONDEFAULT_BOUNDS:emc.dynamic_e", "NONDEFAULT_OBJECTIVE"]
    assert read_nondefault(app.project_files, parent)["flags"] == ["NONDEFAULT_OBJECTIVE"]   # 부모는 그대로


def test_agent_app_and_agent_recipe(tmp_path, monkeypatch):
    hf = make_host(tmp_path, monkeypatch)
    fx = _fx(tmp_path / "a")
    app = hf.host.open_project(fx.root)
    reg = build_toolset()
    for spec in PLAN_TOOLS:
        reg.register(spec)
    ctx = hf.ctx(app, Mode.OPERATE)
    env = reg.call(ctx, "plan_draft", {
        "expected_manifest_hash": app.project_service.manifest_hash(), "recipe_id": "snap",
        "stages": [{"stage_id": "s1", "test": "bending.3point@1", "material_keys": "die.static_e, emc.static_e",
                    "max_evaluations": 4, "lock_output": "static_properties"},
                   {"stage_id": "s2", "test": "impact.compact@1", "material_keys": "emc.dynamic_e",
                    "max_evaluations": 4, "lock_from": "s1.static_properties"}]})
    assert env["ok"], env.get("error")
    rel = env["data"]["recipe_path"]
    rid = app.run_service.submit(RunRequest("recipe", rel))
    data = read_nondefault(app.project_files, rid)
    assert data["flags"] == BOUNDS and data["error"] is None            # 기본 합격 기준: 게이트·목적함수 플래그 없음
    assert data["flags"] == env["data"]["flags"]                         # plan_draft 검증 결과와 같다
    gui = make_project(tmp_path / "b", n_cases=1, budgets=(4, 4), validation=False).app()
    rid_gui = gui.run_service.submit(RunRequest("recipe", RECIPE_PATH))
    assert read_nondefault(gui.project_files, rid_gui)["flags"] == BOUNDS + ["NONDEFAULT_OBJECTIVE"]
