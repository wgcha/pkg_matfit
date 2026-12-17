"""가드(단계 18 E §0): 화면(ui/**)은 D3가 지울 옛 시험 레시피 API를 부르지 않는다.

화면 입구는 두 개뿐이다 — 조합 조회·확정·케이스 = `App.recipe_links`(RecipeLinkService), 방법 만들기·고치기·지우기·
미리보기 = `recipe_links.service(kind)`. 예외는 조합 API가 없는 연결의 공용 지그 시험(`JigTestPanel`, 예: 시험용 인장)이
쓰는 예전 확정 목록 두 파일뿐이다(계약 §9 E3: D3가 옛 API와 함께 정리).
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
}
# 예전 JigTestPanel 경로(조합 API 없는 연결)만: D3가 link_targets·confirmed_rows를 지울 때 함께 정리한다.
EXEMPT = {"pages/recipe_confirm.py", "pages/jig_panel.py"}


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


def test_exempt_files_are_only_the_legacy_jig_path():
    """예외 파일은 실제로 있고, 방법·조합 화면(굽힘·CHIT)과 3·4단계는 예전 확정 목록을 가져오지 않는다."""
    for rel in EXEMPT:
        assert (UI / rel).is_file(), rel
    users = {p.relative_to(UI).as_posix() for p in _sources()
             if re.search(r"\brecipe_confirm\b", p.read_text(encoding="utf-8"))}
    assert users <= EXEMPT, users


def test_guard_patterns_catch_and_spare():
    assert re.search(FORBIDDEN["recipe_confirm"], "from x.pages.recipe_confirm import A")
    assert not re.search(FORBIDDEN["recipe_confirm"], "self.recipe_confirmed.emit(rid, h)")
    assert re.search(FORBIDDEN["recipes.confirm("], "app.rig_recipes.confirm(rid)")
    assert not re.search(FORBIDDEN["recipes.confirm("], "links.confirm_combos('bend', m, pkgs)")
