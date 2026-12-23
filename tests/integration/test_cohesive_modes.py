"""점착 요소 파라미터(`coh_*`)는 cohesive 재료에만 보인다(계약 stage26 §6): 예전 프로젝트의 피팅 키 목록·계획 단위 표에는
없고(기준값에 값이 있을 때만 그 키의 단위를 싣는다), 다른 모드 재료에서 탐색 키로 쓰면 이유와 함께 거절한다. PKG 층에는 아직 이 모드가 없어 유효 모드를 바꿔 끼워 본다."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.agent.spec import Mode
from ap_pkg_matfit.application import project_service, recipe_compiler
from ap_pkg_matfit.domain.cohesive import COH_BASE, COH_PARAMS
from tests.fixtures.agent_project import agent_world
from tests.fixtures.make_project import make_project

TAPE = {"emc.coh_t0": 0.5, "emc.coh_s0": 0.6, "emc.coh_g1c": 1.0, "emc.coh_g2c": 2.0}


@pytest.fixture
def fx(tmp_path, monkeypatch):
    monkeypatch.setenv("AP_PKG_MATFIT_SETTINGS", str(tmp_path / "settings" / "settings.json"))
    return make_project(tmp_path, n_cases=1, budgets=(4, 3))


def _names(keys, material: str) -> list[str]:
    return [k.partition(".")[2] for k in keys if k.startswith(f"{material}.")]


def _plan(app, fx):
    return next(x for x in app.run_service.compile_plan(fx.recipe_path) if hasattr(x, "plan_hash"))


def _swap_key(fx, old: str, new: str) -> None:
    p = fx.root / fx.recipe_path
    text = p.read_text(encoding="utf-8")
    assert old in text
    p.write_text(text.replace(old, new), encoding="utf-8")


def _messages(app, fx) -> str:
    return "\n".join(i.message for i in app.run_service.validate_recipe(fx.recipe_path) if i.severity != "warning")


def test_other_modes_do_not_show_cohesive_parameters(fx):
    app = fx.app()
    before = _plan(app, fx)
    assert not [k for k, _u in before.units if ".coh_" in k]
    app.project_service.update_baseline(TAPE)
    for role in ("static", "dynamic"):
        assert not [o.key for o in app.project_service.fit_key_options(role) if ".coh_" in o.key]
    plan = _plan(app, fx)                                       # 기준값에 있는 키만 단위가 붙는다
    assert dict(plan.units) == {**dict(before.units), "emc.coh_t0": "MPa", "emc.coh_s0": "MPa", "emc.coh_g1c": "N/mm",
                                "emc.coh_g2c": "N/mm"}


def test_cohesive_key_of_another_mode_is_rejected(fx):
    app = fx.app()
    app.project_service.update_baseline(TAPE)
    app.project_service.set_search_bounds([])
    _swap_key(fx, "emc.static_e", "emc.coh_t0")
    assert "점착 요소(cohesive) 재료에만 쓰는 값" in _messages(app, fx)


def test_cohesive_material_shows_only_its_own_parameters(fx, monkeypatch):
    app = fx.app()
    app.project_service.update_baseline(TAPE)
    app.project_service.set_search_bounds([])
    for mod in (project_service, recipe_compiler):
        monkeypatch.setattr(mod, "effective_material_modes", lambda *_a: (("emc", "cohesive"),))
    want = {*COH_BASE, *COH_PARAMS}
    opts = app.project_service.fit_key_options("static")
    assert set(_names([o.key for o in opts], "emc")) == want
    assert not set(_names([o.key for o in opts], "die")) & set(COH_PARAMS)
    enabled = {o.key for o in opts if o.enabled and o.key.startswith("emc.")}
    assert enabled == {"emc.static_e", *TAPE}
    _swap_key(fx, "emc.static_e", "emc.coh_t0")
    plan = _plan(app, fx)
    assert set(_names([k for k, _u in plan.units], "emc")) == want | set(_names(plan.baseline.as_dict(), "emc"))
    assert dict(plan.units)["emc.coh_g1c"] == "N/mm"
    _swap_key(fx, "emc.coh_t0", "emc.sigma_y")
    assert "카드에 쓰이지 않는 값" in _messages(app, fx)



# ---------------------------------------------------------------- 재료 지식·에이전트 도구 (§8)

def test_agent_tools_show_judge_and_refuse_cohesive_values(tmp_path, monkeypatch):
    w = agent_world(tmp_path, monkeypatch, n_cases=1, budgets=(4, 3))
    for fid, want in (("polymer.psa", {"coh_t0": "MPa", "coh_s0": "MPa", "coh_g1c": "N/mm"}),
                      ("polymer.edt", {"coh_t0": "MPa"})):
        d = w.ok("material_knowledge", {"family_id": fid, "include_sources": True}, mode=Mode.READ_ONLY)
        assert {p["param"]: p["unit"] for p in d["params"] if p["param"] in COH_PARAMS} == want
        ids = {s["source_id"] for s in d["sources"]}
        assert {x for p in d["params"] for x in p["src"]} <= ids
    ps = w.app.project_service
    ps.set_material_families({"emc": "polymer.psa"})
    for value, grade in ((0.5, "ok"), (5.0, "unphysical")):
        ps.update_baseline({"emc.coh_t0": value})
        found = w.ok("plausibility_check", mode=Mode.READ_ONLY)["findings"]
        assert next(f["grade"] for f in found if f["key"] == "emc.coh_t0") == grade      # 앞줄 = 물리 한계 판정
    # 층 모드가 cohesive가 아니면 제안하지 않고, 값으로 줘도 받지 않는다
    item = {"material": "emc", "family_id": "polymer.psa", "confidence": "high"}
    d = w.ok("material_propose", {"package_id": "pkg_a", "items": [item]}, mode=Mode.ASSIST)
    assert not [v for v in d["items"][0]["values"] if v["param"] in COH_PARAMS]
    e = w.err("material_propose", {"package_id": "pkg_a", "items": [{**item, "values": "coh_t0=0.5"}]},
              mode=Mode.ASSIST)
    assert e["code"] == "INVALID_INPUT" and "이 층 재료 모드" in e["issues"][0]["message"]
