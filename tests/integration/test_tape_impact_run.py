"""테이프 고속 시험의 실행 연결(계약 stage28-tape-impact §9): 확정값이 없는 단계(속도 항 끔) → 확정값을 받은 단계(켬) → 검증 →
발행까지, 실제 덱 작성기가 쓰는 모델, 다른 시험의 계획이 그대로인지. 재료·치수는 일반 예시값이고 측정 데이터는 빠른 계산기로 만든
가상 데이터다."""
from __future__ import annotations

import json
import re
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from ap_pkg_matfit.application.events import RunStatus
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.application.tape_impact_recipes import TAPE_IMPACT_LINK
from ap_pkg_matfit.domain.hashing import to_jsonable
from tests.fixtures.approval_helpers import decision
from tests.fixtures.make_project import RECIPE_PATH, make_project, submit_and_run
from tests.fixtures.tape_impact import (
    BASELINE, CASES, FRAME_A, FRAME_B, METHOD, RATE_KEYS, RECIPE, STATIC_KEYS, add_measured_dataset, make_impact_project,
    measured, stage_text, tape_impact_registered, write_impact_recipe,
)

FAKE = str(Path(__file__).resolve().parents[1] / "fixtures" / "fake_lsdyna.py")
CHECK = "imp_check"                                     # 검증 역할 케이스: 피팅에 쓰지 않은 느린 속도(떨어지지 않음)
CHECK_VELOCITY = 1000.0
KEYS = (*STATIC_KEYS, *RATE_KEYS)


@pytest.fixture(scope="module", autouse=True)
def registered():  # noqa: ANN201
    with tape_impact_registered():
        yield


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def done(registered, tmp_path_factory):  # noqa: ANN001, ANN201
    """`imp_a`(속도 항 없이 만든 데이터)로 정적 값, `imp_b`로 속도 계수를 찾고 `imp_check`로 검증한 뒤 발행한 실행 하나.
    컴파일러가 `imp_a`의 테이프 속도를 기준 속도로 쓰므로 나머지 데이터도 그 기준 속도로 만든다. 탐색 범위는 참값의 0.9 ~ 1.1배(적은 평가로 합격 기준을 넘게)."""
    base = tmp_path_factory.mktemp("impact_run")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("APPDATA", str(base / "_appdata"))
        mp.setenv("AP_PKG_MATFIT_SETTINGS", str(base / "_appdata" / "settings.json"))
        fx, app = make_impact_project(base)
        ps, links = app.project_service, app.recipe_links
        add_measured_dataset(app, "imp_a", measured(*CASES["imp_a"], rated=False))
        rates = TAPE_IMPACT_LINK.base_rates(links.env(), [ps.load().case("imp_a")])
        assert set(rates) == {"tape.coh_edot_t", "tape.coh_edot_g1"}
        add_measured_dataset(app, "imp_b", measured(*CASES["imp_b"], values=rates))
        case = links.case_for_condition(TAPE_IMPACT_LINK.kind, METHOD, CHECK, f"spec_{FRAME_A}")
        slow = tuple({**dict(case.load), "velocity": CHECK_VELOCITY}.items())
        ps.add_case(replace(case, role="validation", load=slow), join_stages=False)
        links.autolink_new_case(CHECK)
        add_measured_dataset(app, CHECK, measured(FRAME_A, CHECK_VELOCITY, values=rates))
        ps.apply_auto_end_time(CHECK)
        ps.update_baseline({k: 1.05 * BASELINE[k] for k in KEYS})
        ps.set_search_bounds([(k, 0.9 * BASELINE[k], 1.1 * BASELINE[k]) for k in KEYS])
        write_impact_recipe(fx.root, [stage_text("low", ["imp_a"], STATIC_KEYS, evaluations=8, lock="static"),
                                      stage_text("high", ["imp_b"], RATE_KEYS, evaluations=8, lock="rated",
                                                 lock_from="low.static")])
        rid = submit_and_run(app, RECIPE)
        status = app.run_service.status(rid)
        app.approval_service.record(rid, decision(app, rid, "approved", fx.clock))
        app.publish_service.publish(rid, archive=False)
        yield SimpleNamespace(root=fx.root, app=app, status=status, run=fx.root / "runs" / rid)


def tape_fields(run: Path) -> dict[str, list[dict[str, float]]]:
    """케이스 → 작업마다 덱에 쓴 테이프 재료 필드."""
    out: dict[str, list[dict[str, float]]] = {}
    for p in sorted((run / "jobs").glob("*/attempt-*/deck.json")):
        payload = read(p)
        (fields,) = [m["fields"] for m in payload["material"]["materials"] if m["material"] == "tape"]
        out.setdefault(payload["case"]["case_id"], []).append(dict(fields))
    return out


def test_two_stages_fit_check_and_publish(done):
    assert done.status.status == RunStatus.SUCCEEDED, done.status
    for stage in ("stage1", "stage2"):
        assert read(done.run / "results" / stage / "gate.json")["outcome"] == "passed"
    card = (done.run / "publish" / "material.k").read_text(encoding="utf-8")
    assert "*MAT_COHESIVE_MIXED_MODE_ELASTOPLASTIC_RATE" in card


def test_the_rate_terms_are_off_until_the_static_values_are_locked(done):
    """LS-DYNA 부호: 속도 항이 있으면 T0·G1C_0이 음수, 없으면 양수이고 속도 칸은 0이다."""
    fields = tape_fields(done.run)
    assert set(fields) == {*CASES, CHECK}
    assert all(f["t0"] > 0 and f["g1c_0"] > 0 and f["t1"] == f["g1c_inf"] == 0 for f in fields["imp_a"])
    for cid in ("imp_b", CHECK):
        assert all(f["t0"] < 0 and f["g1c_0"] < 0 and f["t1"] < 0 < f["g1c_inf"] for f in fields[cid])
    lock = dict(read(done.run / "results" / "stage1" / "locked_material.json")["values"]["values"])
    assert {(-f["t0"], -f["g1c_0"]) for f in fields["imp_b"]} == {(lock["tape.coh_t0"], lock["tape.coh_g1c"])}


def test_each_case_is_solved_with_its_own_specimen(done):
    widths = {}
    for p in (done.run / "jobs").glob("*/attempt-*/deck.json"):
        payload = read(p)
        widths.setdefault(payload["case"]["case_id"], set()).add(payload["dupont"]["frame"]["tape_width_mm"])
    m = done.app.project_service.load()
    assert widths == {cid: {m.package(p).frame.tape_width_mm} for cid, p in
                      (("imp_a", FRAME_A), ("imp_b", FRAME_B), (CHECK, FRAME_A))}


def test_written_decks_use_the_confirmed_model(tmp_path, monkeypatch):
    """실제 덱 작성기: 계획의 시편이 어느 쪽이든 케이스마다 확정한 `model.k`를 그대로 쓰고, 재료 카드의 번호가 그 파트와 맞는다."""
    machine = tmp_path / "machine.json"
    machine.write_text(json.dumps({"execution": {"real": {
        "solver_ref": "lsdyna@1", "executor": "local_process", "solver_command": [sys.executable, FAKE, "i={input}"],
        "synthetic_allowed": True}}}), encoding="utf-8")
    monkeypatch.setenv("AP_PKG_MATFIT_MACHINE_PROFILE", str(machine))
    fx, app = make_impact_project(tmp_path)
    write_impact_recipe(fx.root, [stage_text("low", tuple(CASES), STATIC_KEYS)], package=FRAME_B)
    rid = app.run_service.submit(RunRequest("model_only", RECIPE, profile_id="real", case_ids=tuple(CASES)))
    assert app.worker.run_once() == rid and app.run_service.status(rid).status == RunStatus.SUCCEEDED
    svc, seen = app.recipe_links.service(TAPE_IMPACT_LINK.kind), {}
    for folder in (fx.root / "runs" / rid / "models").iterdir():
        cid = read(folder / "model_summary.json")["case"]["case_id"]
        recipe = svc.confirmed(f"{METHOD}--{CASES[cid][0]}")
        base = fx.root / "tape_impact_recipes" / recipe.recipe_id / recipe.recipe_hash[:12]
        assert (folder / "model.k").read_bytes() == (base / "model.k").read_bytes()
        mids = {int(v) for v in re.findall(r"^\*MAT_\S*\n(?:\$.*\n|[^\d\s].*\n)*\s*(\d+)",
                                           (folder / "material.k").read_text(encoding="utf-8"), re.M)}
        assert mids == {recipe.ids.mid, recipe.ids.mid + 1}, mids
        seen[cid] = recipe.recipe_hash
    assert set(seen) == set(CASES) and len(set(seen.values())) == 2


def test_plans_of_the_other_tests_do_not_change(tmp_path):
    """새 칸은 비어 있으면 계획의 내용에 들지 않는다(해시가 그대로다)."""
    fx = make_project(tmp_path)
    plan, _profile, _w = fx.app().run_service.compile_plan(RECIPE_PATH)
    assert plan.tape_impact_recipes == () and "tape_impact_recipes" not in to_jsonable(plan)
