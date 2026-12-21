"""단계 22 K1 카탈로그 한계 → 탐색 절대 한계(§5.9): 분류 지정 → SearchSpace.hard_* = 모델 ∩ 카탈로그 한계,
사용자 한계 한쪽만 → 그쪽만 user, 초기값·범위가 카탈로그 한계 밖 → 컴파일 오류 + 카탈로그 문구, 탐색 안 하는 키 →
경고 Issue, 분류 없으면 전과 같은 SearchSpace. 값은 합성."""
from __future__ import annotations

import json

from ap_pkg_matfit.application.knowledge_service import BASELINE_OUT_OF_LIMIT
from ap_pkg_matfit.application.recipe_compiler import RecipeCompiler
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.files.recipe_io import load_recipe_text
from tests.fixtures.make_project import make_project, recipe_text


def _fx(tmp_path):
    return make_project(tmp_path, n_cases=1, budgets=(4, 3))


def _plan_json(fx, app) -> dict:
    rid = app.run_service.submit(RunRequest("recipe", fx.recipe_path))
    return json.loads((fx.root / "runs" / rid / "snapshot/plan.json").read_bytes())


def _space(plan: dict, stage: str = "static_fit") -> dict:
    return next(s["search"] for s in plan["plan"]["stages"] if s["stage_id"] == stage)


def _at(space: dict, key: str, field: str):
    return space[field][space["keys"].index(key)]


def test_catalog_limit_becomes_hard_limit(tmp_path):
    fx = _fx(tmp_path)
    app = fx.app()
    app.project_service.set_material_families({"emc": "polymer.emc"})
    sp = _space(_plan_json(fx, app))
    assert (_at(sp, "emc.static_e", "hard_lower"), _at(sp, "emc.static_e", "hard_upper")) == (5500.0, 60000.0)
    assert _at(sp, "emc.static_e", "limit_origins") == ["catalog", "catalog"]
    assert _at(sp, "die.static_e", "limit_origins") == ["", ""]          # 분류 안 된 재료
    assert _at(sp, "emc.static_e", "limited") == "both"
    lim = app.knowledge.default_limits({"emc": "polymer.emc"})["emc.static_e"]
    assert lim.pair == (5500.0, 60000.0) and lim.layer == "builtin"
    assert app.project_service.default_limits()["emc.static_e"] == (5500.0, 60000.0)


def test_user_limit_wins_per_side(tmp_path):
    fx = _fx(tmp_path)
    app = fx.app()
    app.project_service.set_material_families({"emc": "polymer.emc"})
    app.project_service.set_search_limits([("emc.static_e", None, 1.0e5)])
    sp = _space(_plan_json(fx, app))
    assert (_at(sp, "emc.static_e", "hard_lower"), _at(sp, "emc.static_e", "hard_upper")) == (5500.0, 1.0e5)
    assert _at(sp, "emc.static_e", "limit_origins") == ["catalog", "user"]


def test_search_range_outside_catalog_limit_is_compile_error_with_note(tmp_path):
    fx = _fx(tmp_path)
    app = fx.app()
    app.project_service.set_material_families({"die": "semiconductor.si_die"})
    label = app.knowledge.family("semiconductor.si_die").label_ko
    issues = app.run_service.validate_recipe(fx.recipe_path)
    errs = [i for i in issues if i.severity != "warning"]
    assert errs and all("die.static_e" in i.message for i in errs)
    assert any(i.message.endswith(f"(참고값표 한계: {label}, 기본 참고값표 — 바꾸려면 절대 하한·상한 칸에 직접 입력)")
               for i in errs)
    # 사람이 절대 한계를 직접 넣으면(두 쪽 다 사용자) 탐색은 된다
    app.project_service.set_search_limits([("die.static_e", 9.0e4, 2.0e5)])
    assert [i for i in app.run_service.validate_recipe(fx.recipe_path) if i.severity != "warning"] == []


def test_unsearched_baseline_outside_limit_is_warning(tmp_path):
    fx = _fx(tmp_path)
    app = fx.app()
    app.project_service.set_material_families({"emc": "polymer.emc"})
    app.project_service.update_baseline({"emc.nu": 0.1})              # 한계 [0.15, 0.49] 밖, 탐색 안 함
    issues = app.run_service.validate_recipe(fx.recipe_path)
    assert [(i.path, i.message, i.severity) for i in issues if i.path.startswith("knowledge.")] == [
        ("knowledge.emc.nu", BASELINE_OUT_OF_LIMIT, "warning")]


def test_unclassified_search_space_is_unchanged(tmp_path):
    fx = _fx(tmp_path)
    app = fx.app()
    plan = _plan_json(fx, app)
    for st in plan["plan"]["stages"]:
        sp = st.get("search") or {}
        assert "limit_origins" not in sp and "origins" not in sp
    assert "knowledge" not in plan["plan"]
    catalog = FileProfileCatalog(fx.root)
    bare = RecipeCompiler(app.registry, app.project_service.load(), catalog, LocalProjectFiles(fx.root)).compile(
        load_recipe_text(recipe_text(1, (4, 3)), "yaml"), catalog.execution("mock_test"),
        recipe_sha256=plan["plan"]["recipe_sha256"])
    assert bare.plan_hash() == plan["plan_hash"]
