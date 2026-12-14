"""단계 연결 끊김 수정(PR 1) 통합 시험: 화면·계획·실행 사이에서 값이 사라지거나 무시되던 경로."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.materials import ParameterSet
from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
from tests.fixtures.make_project import BASELINE, make_project, submit_and_run


def _model_e(root, run_id) -> dict[str, dict[str, float]]:
    """model_only 실행의 케이스별 재료 e(재료 키 → e)."""
    out: dict[str, dict[str, float]] = {}
    for d in (root / "runs" / run_id / "models").iterdir():
        case = json.loads((d / "model_summary.json").read_text(encoding="utf-8"))["case"]["case_id"]
        text = json.loads(json.loads((d / "material.json").read_text(encoding="utf-8"))["text"])
        out[case] = {m["title"]: m["fields"]["e"] for m in text["materials"]}
    return out


# ---------------------------------------------------------------- 5. 정적 Stage는 static_e

def test_resolve_rate_picks_static_or_dynamic_e():
    vals = ParameterSet.of({**BASELINE, "emc.dynamic_e": 3.5e4})
    e = lambda st: dict(next(m for m in st.materials if m.material == "emc").fields)["e"]  # noqa: E731
    assert e(PlasticErosion().resolve(vals, (), "static")) == BASELINE["emc.static_e"]
    assert e(PlasticErosion().resolve(vals, (), "dynamic")) == 3.5e4
    assert e(PlasticErosion().resolve(vals)) == 3.5e4          # 기본은 예전 동작(동적 우선)


def test_static_stage_deck_uses_static_e_even_with_dynamic_e(tmp_path):
    fx = make_project(tmp_path, budgets=(2, 2))
    app = fx.app()
    app.project_service.update_baseline({"emc.dynamic_e": 3.5e4})
    rid = submit_and_run(app, fx.recipe_path, "model_only", ("bend_a_front", "impact_a_30"))
    es = _model_e(fx.root, rid)
    assert es["bend_a_front"]["emc"] == BASELINE["emc.static_e"]
    assert es["impact_a_30"]["emc"] == 3.5e4


# ---------------------------------------------------------------- 7. 굽힘 하중 변경은 재확정 불필요

BENDS = ("bend_a_front", "bend_a_rear")


def _bend_confirmed(tmp_path):
    fx = make_project(tmp_path, budgets=(4, 3))
    app = fx.app()
    r = app.bend_recipes.confirm("bend_std", fx.recipe_path, BENDS)
    app.project_service.link_bend_recipe(BENDS, "bend_std", r.recipe_hash)
    return fx, app


def _set_load(app, case_id, **kv):
    ps = app.project_service
    c = ps.load().case(case_id)
    ld = dict(c.load)
    ld.update(kv)
    ps.update_case(replace(c, load=tuple(sorted(ld.items()))))


def _bend_errors(app, fx):
    return [i for i in app.run_service.validate_recipe(fx.recipe_path)
            if i.severity == "error" and "bend_recipe" in i.path]


def test_bend_load_change_keeps_recipe_valid(tmp_path):
    fx, app = _bend_confirmed(tmp_path)
    _set_load(app, "bend_a_front", velocity=50.0, end_time=0.03)
    assert app.bend_recipes.stale() == {}
    assert _bend_errors(app, fx) == []
    # 지그 변경은 여전히 재확정 필요
    app.project_service.set_jig_overrides(["bend_a_front"], {"support_span_mm": 9.0})
    assert "bend_a_front" in app.bend_recipes.stale()
    assert _bend_errors(app, fx)


def test_bend_recipe_confirmed_with_legacy_hash_stays_valid(tmp_path, monkeypatch):
    """예전(하중 포함) 설정 해시로 확정한 레시피도 조건이 같거나 하중만 바뀌면 유효하다."""
    from ap_pkg_matfit.application import bend_recipes as br

    fx = make_project(tmp_path, budgets=(4, 3))
    app = fx.app()
    with monkeypatch.context() as mp:
        mp.setattr(br, "setup_hash", br.legacy_setup_hash)
        r = app.bend_recipes.confirm("bend_std", fx.recipe_path, BENDS)
    app.project_service.link_bend_recipe(BENDS, "bend_std", r.recipe_hash)
    assert br.load_bend_recipe(app.project_service._files, "bend_std", r.recipe_hash).recipe_hash == r.recipe_hash
    assert app.bend_recipes.stale() == {}
    _set_load(app, "bend_a_rear", velocity=40.0)
    assert app.bend_recipes.stale() == {}
    assert _bend_errors(app, fx) == []
    app.project_service.set_jig_overrides(["bend_a_rear"], {"support_span_mm": 9.0})
    assert "bend_a_rear" in app.bend_recipes.stale()
