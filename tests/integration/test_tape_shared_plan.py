"""테이프 정적 시편과 테이프 고속 시편을 한 계획에 쓰기(단계 28 D10): 테이프 이름만 같으면 되고 금속 이름은 달라도 된다. 재료·모드·재료
번호는 두 시편의 합집합이며, 이름이 모두 같으면 지금까지와 같다."""
from __future__ import annotations

import json
import re
import sys

import pytest

from ap_pkg_matfit.application.evaluations import _mid_card_context
from ap_pkg_matfit.application.publish_service import _card_context
from ap_pkg_matfit.application.recipe_compiler import RecipeCompiler
from ap_pkg_matfit.application.recipe_links import case_card_context
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.hashing import content_hash
from tests.fixtures.tape_impact import tape_impact_registered
from tests.fixtures.tape_static import make_tape_project, write_tape_recipe
from tests.fixtures.tape_two_step import (
    DCB, DCB_CASE, FRAME, GROWS, METALS, RECIPE, SPEEDS, make_two_step_project, write_two_step,
)

CASES = (DCB_CASE, *SPEEDS)


@pytest.fixture(scope="module", autouse=True)
def _registered():
    with tape_impact_registered():
        yield


@pytest.fixture(scope="module", params=["arm", "panel"], ids=["same_metal", "other_metal"])
def shared(request, tmp_path_factory):
    """프레임의 금속 이름이 DCB의 팔과 같은 프로젝트와 다른 프로젝트."""
    fx, app = make_two_step_project(tmp_path_factory.mktemp(request.param), GROWS, metal=request.param)
    return request.param, fx, app


def _titled(text):
    """제목 줄 → 그 아래 첫 데이터 줄의 칸들."""
    return [(name, row.split()) for name, row in re.findall(r"^(\w+)\n\$#.*\n(.*)$", text, re.M)]


def _errors(app, rel):
    return [i.message for i in app.run_service.validate_recipe(rel) if i.severity == "error"]


@pytest.mark.parametrize("package", [DCB, FRAME])
def test_static_and_impact_specimens_share_a_plan(shared, package):
    metal, fx, app = shared
    pick = app.recipe_links.plan_package(CASES)
    assert (pick.package_id, pick.conflict, pick.message) == (DCB, False, "")
    rel = write_two_step(fx.root, package=package)
    assert _errors(app, rel) == []
    plan, _profile, _warnings = app.run_service.compile_plan(rel)
    metals = sorted({"arm", metal})
    assert plan.material_modes == (*((m, "elastic") for m in metals), ("tape", "cohesive"))
    assert {k.partition(".")[0] for k, _unit in plan.units} == {*metals, "tape"}
    assert _card_context(plan, "lsdyna").mid_map == tuple((m, i + 1) for i, m in enumerate((*metals, "tape")))
    base = _mid_card_context(plan.profile.solver_ref, plan.package)
    for case in (c for s in plan.stages for c in s.cases):
        own = {"arm" if case.case_id == DCB_CASE else metal, "tape"}
        assert own <= {m for m, _mid in case_card_context(base, case, plan.link_snapshots()).mid_map}


def test_written_cards_match_the_parts_of_each_specimen(shared, tmp_path, monkeypatch):
    """실제 덱 작성기: 케이스마다 재료 카드의 번호가 제 모델의 파트와 맞고, 금속의 값이 그 시편의 것이다."""
    metal, fx, _app = shared
    machine = tmp_path / "machine.json"
    machine.write_text(json.dumps({"execution": {"real": {
        "solver_ref": "lsdyna@1", "executor": "local_process", "solver_command": [sys.executable, "-c", "", "i={input}"],
        "synthetic_allowed": True}}}), encoding="utf-8")
    monkeypatch.setenv("AP_PKG_MATFIT_MACHINE_PROFILE", str(machine))
    app = fx.app()
    write_two_step(fx.root)
    rid = app.run_service.submit(RunRequest("model_only", RECIPE, profile_id="real", case_ids=CASES))
    assert app.worker.run_once() == rid
    seen = set()
    for folder in (fx.root / "runs" / rid / "models").iterdir():
        cid = json.loads((folder / "model_summary.json").read_text(encoding="utf-8"))["case"]["case_id"]
        cards = dict(_titled((folder / "material.k").read_text(encoding="utf-8")))
        mids = {name: row[2] for name, row in _titled((folder / "model.k").read_text(encoding="utf-8").partition("*PART")[2])}
        own, part = ("arm", "arm_lower") if cid == DCB_CASE else (metal, "panel")
        assert (cards[own][0], cards["tape"][0]) == (mids[part], mids["tape"])
        assert [float(v) for v in cards[own][1:4]] == [METALS[f"{own}.{k}"] for k in ("rho", "static_e", "nu")]
        seen.add(cid)
    assert DCB_CASE in seen and len(seen) == 2                     # 프레임의 두 케이스는 모델 하나를 함께 쓴다


def test_another_tape_is_rejected(tmp_path):
    values = {**GROWS, **{k.replace("tape.", "psa."): v for k, v in GROWS.items()}}
    fx, app = make_two_step_project(tmp_path, GROWS, tape="psa", baseline=values)
    pick = app.recipe_links.plan_package(CASES)
    assert pick.conflict and pick.package_id is None and "dcb(arm·tape), frame(panel·psa)" in pick.message
    with pytest.raises(MatfitError) as e:
        app.run_service.compile_plan(write_two_step(fx.root))
    assert [i.message for i in e.value.issues] == [
        f"케이스 {cid}: 시편 frame(panel·psa)와 계획의 시편 dcb(arm·tape)가 서로 다른 테이프 재료를 씁니다 — 시편 설계 탭에서 "
        "테이프 재료 이름을 맞추세요" for cid in SPEEDS]


def test_a_metal_without_any_value_is_reported(tmp_path):
    """계획의 시편이 아닌 쪽의 금속도 값이 있는지 본다."""
    fx, app = make_two_step_project(tmp_path, GROWS)
    app.project_service.update_baseline({}, clear=("panel.rho", "panel.nu", "panel.static_e"))
    assert "창판 재료 panel의 탄성계수·푸아송비·밀도 값이 없습니다 — 시편 설계 탭에서 넣으세요" in _errors(app, write_two_step(fx.root))


def test_a_plan_whose_specimens_use_the_same_names_does_not_change(tmp_path, monkeypatch):
    """DCB와 ENF만 있는 계획: 재료 번호·모드·단위·계획 해시가 계획의 시편 하나만 볼 때와 같다."""
    fx, app = make_tape_project(tmp_path)
    rel = write_tape_recipe(fx.root)
    plan, _profile, _warnings = app.run_service.compile_plan(rel)
    assert plan.material_modes == (("arm", "elastic"), ("tape", "cohesive"))
    assert content_hash(plan.units) == "3d405152a1bfbc9b4541f150f7aaa9005b8a4b346c798c8e6a9ad2e70c692cfb"
    base = _mid_card_context(plan.profile.solver_ref, plan.package)
    mids = {case_card_context(base, c, plan.link_snapshots()).mid_map for s in plan.stages for c in s.cases}
    assert mids == {(("arm", 1), ("tape", 2))} == {_card_context(plan, "lsdyna").mid_map}
    monkeypatch.setattr(RecipeCompiler, "_targets", lambda self, package, recipe, case_ids: (package,))
    assert app.run_service.compile_plan(rel)[0].plan_hash() == plan.plan_hash()
