"""단계 18 D3 전(v1) 템플릿 모양을 옛 API로 다시 만든다: 케이스에 조건 없음, CHIT 템플릿은 옛 레시피 `chit_rear_comp`
초안 → 확정, 예시 케이스는 그 레시피에 연결.

템플릿은 D3a에서 v2(방법·조합)가 됐다. D3a 동안 옛 API를 쓰는 시험(동등성 비교·옛 연결 동작)은 이것으로 v1 모양을
만든다 — D3b에서 그 시험들을 조합 API로 다시 쓰면서 이 모듈도 지운다(계약 §7.9).
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from ap_pkg_matfit.application import project_templates as pt
from ap_pkg_matfit.application.project_service import ProjectManifest

V1_CHIT_RECIPE_ID = "chit_rear_comp"      # 공통화 전 템플릿의 CHIT 레시피(v1 확정본)


def create_v1_template(app: Any, template_id: str, project_id: str = "demo", name: str = "Demo",
                       profile: str = "mock_test") -> ProjectManifest:
    ps = app.project_service
    tpl = next(t for t in pt._build(profile) if t.template_id == template_id)   # noqa: SLF001
    m = ps.init_project(project_id, name)
    ps.save(replace(m, packages=(tpl.package,), specimens=tpl.specimens,
                    cases=tuple(replace(c, condition_id=None) for c in tpl.cases), baseline=tpl.baseline,
                    search_bounds=tpl.search_bounds, default_profile=profile, bounds_auto=True))
    ps.save_recipe(f"recipes/{template_id}.yaml", tpl.recipe_yaml)
    if template_id in pt._CHIT_TEMPLATES:   # noqa: SLF001
        app.rigs.import_rig(Path(app.standin_rig), pt.CHIT_RIG_ID)
        rr = app.rig_recipes
        rr.save_draft(rr.new_draft(V1_CHIT_RECIPE_ID, pt.CHIT_RIG_ID, pt.CHIT_PACKAGE.package_id, "compression",
                                   "rear"))
        rr.confirm(V1_CHIT_RECIPE_ID)
    return ps.load()


def add_v1_chit_examples(ps: Any) -> ProjectManifest:
    for case in pt.CHIT_EXAMPLE_CASES:
        ps.add_case(replace(case, condition_id=None))
    return ps.link_rig_recipe(pt.CHIT_CASE_IDS, V1_CHIT_RECIPE_ID)


__all__ = ["V1_CHIT_RECIPE_ID", "create_v1_template", "add_v1_chit_examples"]
