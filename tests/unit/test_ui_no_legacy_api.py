"""가드(단계 18 E §0, D3 §5.4): 화면(ui/**)은 지운 옛 시험 레시피 API를 부르지 않는다.

화면 입구는 두 개뿐이다 — 조합 조회·확정·케이스 = `App.recipe_links`(RecipeLinkService), 방법 만들기·고치기·지우기·
미리보기 = `recipe_links.service(kind)`. 예외는 없다: 조합 API가 없는 공용 지그 시험(`JigTestPanel`)은 확정 없이
지그·하중 편집과 [미리보기]만 한다(계약 stage18d3 §5.3), 예전 확정 목록(`recipe_confirm.py`)은 지웠다.
"""
from __future__ import annotations

import re
from pathlib import Path

UI = Path(__file__).resolve().parents[2] / "src" / "ap_pkg_matfit" / "ui"
FORBIDDEN = {
    "new_draft": r"\bnew_draft\b",
    "save_draft": r"\bsave_draft\b",
    "derive_for_package": r"\bderive_for_package\b",
    "link_confirmed": r"\blink_confirmed\b",
    "link_targets": r"\blink_targets\b",
    "confirmed_rows": r"\bconfirmed_rows\b",
    "recipes.confirm(": r"recipes\.confirm\(",
    "recipes.draft(": r"recipes\.draft\(",
    "recipe_confirm": r"\brecipe_confirm\b",          # 모듈 이름(신호 `recipe_confirmed`는 아님)
    "RecipeConfirmPanel": r"\bRecipeConfirmPanel\b",
    "RecipeConfirmList": r"\bRecipeConfirmList\b",
    "link_rig_recipe": r"\blink_rig_recipe\b",
    "link_bend_recipe": r"\blink_bend_recipe\b",
    "confirmed_sides": r"\bconfirmed_sides\b",
    "last_unmatched": r"\blast_unmatched\b",
    ".autolink(": r"\.autolink\(",
}
EXEMPT: set[str] = set()          # D3b: 예외 없음


def _sources() -> list[Path]:
    return sorted(p for p in UI.rglob("*.py") if "__pycache__" not in p.parts)


def test_ui_sources_do_not_use_legacy_recipe_api():
    assert _sources(), UI
    hits = []
    for p in _sources():
        rel = p.relative_to(UI).as_posix()
        if rel in EXEMPT:
            continue
        text = p.read_text(encoding="utf-8")
        for name, pat in FORBIDDEN.items():
            for m in re.finditer(pat, text):
                line = text.count("\n", 0, m.start()) + 1
                hits.append(f"ui/{rel}:{line}: {name}")
    assert not hits, "옛 시험 레시피 API(D3에서 삭제)를 화면이 쓴다:\n" + "\n".join(hits)


def test_legacy_confirm_list_module_is_gone():
    """예전 확정 목록 파일(recipe_confirm.py)이 없고, 예외 목록도 비었다."""
    assert not EXEMPT
    assert not (UI / "pages" / "recipe_confirm.py").exists()
    users = {p.relative_to(UI).as_posix() for p in _sources()
             if re.search(r"\brecipe_confirm\b", p.read_text(encoding="utf-8"))}
    assert not users, users


def test_guard_patterns_catch_and_spare():
    assert re.search(FORBIDDEN["recipe_confirm"], "from x.pages.recipe_confirm import A")
    assert not re.search(FORBIDDEN["recipe_confirm"], "self.recipe_confirmed.emit(rid, h)")
    assert re.search(FORBIDDEN["recipes.confirm("], "app.rig_recipes.confirm(rid)")
    assert not re.search(FORBIDDEN["recipes.confirm("], "links.confirm_combos('bend', m, pkgs)")
    assert re.search(FORBIDDEN[".autolink("], "app.rig_recipes.autolink(r)")
    assert not re.search(FORBIDDEN[".autolink("], "links.autolink_new_case(cid)")
    assert not re.search(FORBIDDEN[".autolink("], "svc.autolink_combo(snapshot)")
    assert re.search(FORBIDDEN["link_rig_recipe"], "ps.link_rig_recipe(ids, rid, h)")
    assert not re.search(FORBIDDEN["link_rig_recipe"], "ps.link_recipe('rig', ids, rid, h)")
