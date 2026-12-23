"""점착 요소 파라미터(`coh_*`)는 cohesive 재료에만 보인다(계약 stage26 §6): 예전 프로젝트의 피팅 키 목록·계획 단위 표에는
없고, 다른 모드 재료에서 탐색 키로 쓰면 이유와 함께 거절한다. PKG 층에는 아직 이 모드가 없어 유효 모드를 바꿔 끼워 본다."""
from __future__ import annotations

import pytest

from ap_pkg_matfit.application import project_service, recipe_compiler
from ap_pkg_matfit.domain.cohesive import COH_BASE, COH_PARAMS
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
    app.project_service.update_baseline(TAPE)                   # 기준값에 값이 남아 있어도 같다
    for role in ("static", "dynamic"):
        assert not [o.key for o in app.project_service.fit_key_options(role) if ".coh_" in o.key]
    assert not [k for k, _u in _plan(app, fx).units if ".coh_" in k]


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
    assert set(_names([k for k, _u in plan.units], "emc")) == want
    assert dict(plan.units)["emc.coh_g1c"] == "N/mm"
    _swap_key(fx, "emc.coh_t0", "emc.sigma_y")
    assert "카드에 쓰이지 않는 값" in _messages(app, fx)

