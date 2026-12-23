"""점접착제·전기박리 테이프 계열이 기준값 → 계획 → 재료 카드까지 이어지는지: 추천 적용 뒤 탐색 한계가 100 MPa 아래로
열리고(테이프만), 카드에 E가 MPa 그대로 나가며, 변수 추천은 층 사이 테이프를 완전 접합 몫으로 "둔감"이라 하지 않는다."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from ap_pkg_matfit.application.fit_advisor import FitAdvisor
from ap_pkg_matfit.application.material_advisor import MaterialAdvisor
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.geometry import Layer
from ap_pkg_matfit.domain.materials import ParameterSet
from tests.fixtures.make_project import make_project, submit_and_run

BEND, CASES = "bending.3point@1", ("bend_a_front", "bend_a_rear")


@pytest.fixture(autouse=True)
def _settings(tmp_path, monkeypatch):
    monkeypatch.setenv("AP_PKG_MATFIT_SETTINGS", str(tmp_path / "settings" / "settings.json"))


def _taped(tmp_path):
    """fixture PKG의 emc 층을 테이프로 바꿔 쓴다(재료 키는 그대로 emc — 레시피가 그 키를 탐색한다)."""
    fx = make_project(tmp_path, n_cases=1, budgets=(4, 3))
    app = fx.app()
    ps = app.project_service
    fam = app.knowledge.family("polymer.psa")
    ps.update_baseline({f"emc.{p}": fam.param(p).typical for p in ("rho", "nu", "static_e")})
    ps.set_search_bounds([("die.static_e", 1.0e5, 1.6e5), ("emc.static_e", *fam.param("static_e").range)])
    ps.set_material_families({"emc": "polymer.psa"})
    return fx, app


def test_plan_opens_soft_range_only_for_the_tape(tmp_path):
    fx, app = _taped(tmp_path)
    assert [i for i in app.run_service.validate_recipe(fx.recipe_path) if i.severity != "warning"] == []
    rid = app.run_service.submit(RunRequest("recipe", fx.recipe_path))
    plan = json.loads((fx.root / "runs" / rid / "snapshot/plan.json").read_bytes())
    sp = next(s["search"] for s in plan["plan"]["stages"] if s["stage_id"] == "static_fit")
    at = {k: i for i, k in enumerate(sp["keys"])}
    tape, die = at["emc.static_e"], at["die.static_e"]
    assert (sp["lower"][tape], sp["upper"][tape]) == (0.06, 1.8)
    assert (sp["hard_lower"][tape], sp["hard_upper"][tape]) == (0.003, 30.0)
    assert (sp["hard_lower"][die], sp["hard_upper"][die]) == (1e2, 5e5)


def test_unit_mistake_is_still_an_error(tmp_path):
    """단단한 재료를 GPa로 잘못 넣으면(E 22, ν 0.3) 모델이 거절한다."""
    fx, app = _taped(tmp_path)
    ps = app.project_service
    ps.update_baseline({"emc.nu": 0.3, "emc.static_e": 22.0})
    ps.set_material_families({})
    ps.set_search_bounds([("die.static_e", 1.0e5, 1.6e5)])                  # emc는 자동 범위(초기값의 0.5~2배)
    errs = [i.message for i in app.run_service.validate_recipe(fx.recipe_path) if i.severity != "warning"]
    assert any("22은 100 MPa보다 작습니다" in e for e in errs), errs


def test_soft_material_reaches_the_model_files(tmp_path):
    fx, app = _taped(tmp_path)
    rid = submit_and_run(app, fx.recipe_path, mode="model_only", case_ids=CASES[:1])
    st = app.run_service.status(rid)
    assert st.status == "succeeded", st
    (model,) = (fx.root / "runs" / rid / "models").iterdir()
    text = (model / "material.json").read_text(encoding="utf-8")
    assert "0.45" in text and "0.49" in text


class _Projects:
    def __init__(self, real, manifest) -> None:
        self._real, self._m = real, manifest

    def load(self):
        return self._m

    def dataset_curves(self, case_id):
        return self._real.dataset_curves(case_id)


def test_fit_advice_does_not_call_a_sandwiched_tape_insensitive(tmp_path):
    fx, app = _taped(tmp_path)
    m = app.project_service.load()
    pkg = replace(m.packages[0], layers=(Layer("bottom", 0.3, "die"), Layer("tape", 0.05, "emc"),
                                         Layer("top", 0.3, "die")))
    fa = FitAdvisor(app.knowledge, _Projects(app.project_service, replace(m, packages=(pkg,))), app.run_reader)
    adv = fa.advise_plan("static_fit", BEND, CASES, ("die.static_e", "emc.static_e"))
    assert adv.basis == "rule" and "SOFT_LAYER" in adv.flags and any("emc" in n for n in adv.notes)
    assert adv.key("emc.static_e").action == "fit"
    # 다이 접착 필름급(1 GPa)이면 예전처럼 몫을 쓴다
    hard = replace(m, packages=(pkg,), baseline=m.baseline.merged(ParameterSet.of({"emc.static_e": 1.0e3})))
    fa = FitAdvisor(app.knowledge, _Projects(app.project_service, hard), app.run_reader)
    adv = fa.advise_plan("static_fit", BEND, CASES, ("die.static_e", "emc.static_e"))
    assert adv.basis == "prior" and "SOFT_LAYER" not in adv.flags


def test_agent_value_below_100_mpa_is_accepted_for_tape(tmp_path):
    _fx, app = _taped(tmp_path)
    adv = MaterialAdvisor(app.knowledge, app.project_service)
    p = adv.agent_proposal("pkg_a", "emc", "polymer.psa", values={"static_e": 0.6}, confidence="high")
    assert {v.param: v.value for v in p.values}["static_e"] == 0.6
    with pytest.raises(MatfitError):
        adv.agent_proposal("pkg_a", "emc", "polymer.psa", values={"static_e": 600.0}, confidence="high")
