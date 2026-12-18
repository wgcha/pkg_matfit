"""단계 22 K1 해시 불변(§5.8): 분류 없는 프로젝트는 `KnowledgeService`를 연결해도 project.json 바이트·manifest_hash·
plan_hash가 연결 안 한 것과 같다. 분류 지정 후 해제 → 바이트 원래대로. 기본값(`by: "user"`, 빈 `bound_origins`,
빈 `limit_origins`)은 JSON에 없다. (예전 프로젝트 골든은 test_legacy_goldens·test_legacy_chit_goldens가 지금
build_app — 지식 서비스 연결 — 으로 그대로 확인한다.)"""
from __future__ import annotations

import json

from ap_pkg_matfit.application.recipe_compiler import RecipeCompiler
from ap_pkg_matfit.application.run_service import RunRequest
from ap_pkg_matfit.domain.hashing import content_hash
from ap_pkg_matfit.infrastructure.files.profiles import FileProfileCatalog
from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
from ap_pkg_matfit.infrastructure.files.recipe_io import load_recipe_text
from tests.fixtures.make_project import make_project, recipe_text


def _bytes(fx) -> bytes:
    return (fx.root / "project.json").read_bytes()


def test_unclassified_plan_hash_same_with_or_without_knowledge(tmp_path):
    fx = make_project(tmp_path)
    app = fx.app()
    assert app.knowledge is not None
    rid = app.run_service.submit(RunRequest("recipe", fx.recipe_path))
    frozen = json.loads((fx.root / "runs" / rid / "snapshot/plan.json").read_bytes())
    catalog = FileProfileCatalog(fx.root)
    bare = RecipeCompiler(app.registry, app.project_service.load(), catalog, LocalProjectFiles(fx.root)).compile(
        load_recipe_text(recipe_text(), "yaml"), catalog.execution("mock_test"),
        recipe_sha256=frozen["plan"]["recipe_sha256"])
    assert bare.plan_hash() == frozen["plan_hash"]
    text = json.dumps(frozen["plan"])
    for name in ("knowledge", "limit_origins", "\"origins\""):
        assert name not in text


def test_classify_then_clear_restores_bytes(tmp_path):
    fx = make_project(tmp_path)
    ps = fx.app().project_service
    b0, h0 = _bytes(fx), ps.manifest_hash()
    raw0 = json.loads(b0)
    assert "material_families" not in raw0 and "bound_origins" not in raw0
    ps.set_material_families({"emc": "polymer.emc", "die": ("semiconductor.si_die", "agent")})
    raw = json.loads(_bytes(fx))
    assert raw["material_families"] == [{"material": "die", "family_id": "semiconductor.si_die", "by": "agent"},
                                        {"material": "emc", "family_id": "polymer.emc"}]     # by: user는 빠진다
    assert ps.manifest_hash() != h0
    ps.set_material_families({})
    assert _bytes(fx) == b0 and ps.manifest_hash() == h0 == content_hash(raw0)


def test_bound_origins_omitted_when_empty_and_dropped_on_edit(tmp_path):
    fx = make_project(tmp_path)
    ps = fx.app().project_service
    b0 = _bytes(fx)
    bounds = ps.load().search_bounds
    ps.set_search_bounds(bounds, origins={"emc.static_e": "catalog"})
    assert json.loads(_bytes(fx))["bound_origins"] == [{"key": "emc.static_e", "origin": "catalog"}]
    ps.set_search_bounds(bounds)                                       # 값 그대로 → 출처 유지
    assert ps.load().origins() == {"emc.static_e": "catalog"}
    edited = tuple((k, lo, hi * 1.1) if k == "emc.static_e" else (k, lo, hi) for k, lo, hi in bounds)
    ps.set_search_bounds(edited)                                       # 사람이 고침 → 사용자 지정
    assert ps.load().origins() == {}
    ps.set_search_bounds(bounds)
    assert _bytes(fx) == b0


def test_classified_plan_differs_only_by_new_fields(tmp_path):
    """분류가 있으면 계획에 근거·카탈로그 한계가 들어간다(그 밖 칸은 같은 규칙)."""
    fx = make_project(tmp_path)
    app = fx.app()
    app.project_service.set_material_families({"emc": "polymer.emc"})
    rid = app.run_service.submit(RunRequest("recipe", fx.recipe_path))
    plan = json.loads((fx.root / "runs" / rid / "snapshot/plan.json").read_bytes())["plan"]
    assert plan["knowledge"]["families"] == [{"material": "emc", "family_id": "polymer.emc"}]
    assert {e["key"].partition(".")[0] for e in plan["knowledge"]["entries"]} == {"emc"}
    sp = next(s["search"] for s in plan["stages"] if s["stage_id"] == "static_fit")
    assert sp["limit_origins"] == [["", ""], ["catalog", "catalog"]]
