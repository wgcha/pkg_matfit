"""가드(단계 18 D3 §5.4): 옛 시험 레시피 API와 v1 읽기 경로가 src에 남지 않는다.

v1(schema 1) 프로젝트를 읽는 곳은 변환(`application/migrate_v1.py`)과 변환 기록(`application/legacy_record.py`)뿐이다.
그 밖 src에는 §5.1에서 지운 이름·초안 파일(`draft.json`)·v1 분기(`schema_version == 1`)·`legacy_v1` 경로가 없고,
runs/ 아래 제자리 쓰기는 `append_line`(하드링크면 먼저 분리) 한 곳뿐이다. 서비스에도 지운 메서드가 없다.
"""
from __future__ import annotations

import ast
import importlib
import re
from pathlib import Path

import pytest

from ap_pkg_matfit.application import bend_recipes, recipe_combos, recipe_links, rig_recipes, verify_plan
from ap_pkg_matfit.application.bend_recipes import BendRecipeLink, BendRecipeService
from ap_pkg_matfit.application.project_service import ProjectService
from ap_pkg_matfit.application.recipe_links import RecipeLink, RecipeLinkService
from ap_pkg_matfit.application.rig_recipes import RigRecipeLink, RigRecipeService

SRC = Path(__file__).resolve().parents[2] / "src" / "ap_pkg_matfit"
V1_READERS = {"application/migrate_v1.py", "application/legacy_record.py"}

# §5.1에서 지운 이름 중 글자로 찾아도 다른 뜻과 겹치지 않는 것(일반 이름 list·draft·confirm·stale 등은 아래 hasattr로 본다)
DELETED_NAMES = (
    "legacy_setup_hash", "_setup_matches", "BendRecipeSummary", "RecipeSummary", "_combo_records", "_combo_conflict",
    "_check_combo_folder", "check_id", "linked_cases", "new_draft", "save_draft", "confirmed_sides", "link_candidates",
    "link_targets", "link_confirmed", "derive_for_package", "last_unmatched", "rig_change", "_check_legacy_target",
    "_legacy_exists", "draft_path", "new_case_orientation", "LOAD_NAMES", "LinkTarget", "ConfirmedRow",
    "confirmed_rows", "snapshot_file", "link_rig_recipe", "link_bend_recipe", "LEGACY_STATE", "legacy_package",
    "RecipeConfirmPanel", "RecipeConfirmList", "combo_folder_error", "method_folder_error", "snapshot_method_ids",
    "recipe_confirm",
)
# 클래스·모듈 → 지운 속성(§5.1 표 전부)
DELETED_ATTRS: dict[object, tuple[str, ...]] = {
    BendRecipeService: ("list", "confirm", "stale", "stale_cases", "_combo_records", "_combo_conflict",
                        "_check_combo_folder", "_setup_matches"),
    BendRecipeLink: ("summary", "snapshot_file"),
    bend_recipes: ("legacy_setup_hash", "_setup_matches", "BendRecipeSummary", "check_id"),
    RigRecipeService: ("list", "draft", "linked_cases", "delete", "new_draft", "save_draft", "confirm", "stale",
                       "stale_cases", "confirmed_sides", "link_candidates", "link_targets", "link_confirmed",
                       "autolink", "derive_for_package", "last_unmatched", "rig_change", "_check_legacy_target",
                       "_legacy_exists", "_combo_records", "_combo_conflict", "_check_combo_folder"),
    RigRecipeLink: ("summary", "autolink_new_case", "new_case_orientation", "snapshot_file"),
    rig_recipes: ("RecipeSummary", "draft_path", "LOAD_NAMES"),
    RecipeLink: ("summary", "snapshot_file", "autolink_new_case", "new_case_orientation"),
    RecipeLinkService: ("confirmed_rows", "link_targets", "new_case_orientation"),
    recipe_links: ("LinkTarget", "link_targets", "ConfirmedRow", "confirmed_rows"),
    recipe_combos: ("combo_folder_error", "method_folder_error", "snapshot_method_ids"),
    ProjectService: ("link_rig_recipe", "link_bend_recipe"),
    verify_plan: ("LEGACY_STATE", "legacy_package"),
}
# §5.2 남기는 것
KEPT_ATTRS: dict[object, tuple[str, ...]] = {
    ProjectService: ("link_recipe",),
    RecipeLink: ("fields", "linked", "with_link", "link_case", "status", "latest_hash", "load", "stale",
                 "check_compile", "build_model", "card_context", "preview_scene", "package_of", "initial_gap"),
    RigRecipeService: ("_confirm", "generate", "confirm_combo", "combo_status", "new_method", "save_method"),
    BendRecipeService: ("_conditions", "_write", "confirm_combo", "combo_status", "save_method"),
    rig_recipes: ("RigRecipeDraft",),
    RecipeLinkService: ("combo_table", "combo_status", "confirm_combos", "case_for_condition", "assign_case",
                        "autolink_new_case", "save_method", "set_applies_to", "stale", "stale_cases"),
}
# runs/ 밖 덧붙이기 로그(하드링크 사본 밖이라 원본에 번지지 않는다): (파일, 함수) → 이유
APPEND_OK = {
    ("infrastructure/files/project_files.py", "append_line"): "runs/ 덧붙이기 — 하드링크면 먼저 분리",
    ("infrastructure/files/gui_log.py", "redirect_missing_stdio"): "사용자 설정 폴더의 gui.log(프로젝트 밖)",
    ("infrastructure/execution/local_worker.py", "_spawn"): ".runtime/worker.log(변환 때 복사하지 않음)",
}
_MODE = re.compile(r"^[rwxabt+]+$")


def _sources() -> list[tuple[str, str]]:
    out = []
    for p in sorted(SRC.rglob("*.py")):
        if "__pycache__" in p.parts:
            continue
        out.append((p.relative_to(SRC).as_posix(), p.read_text(encoding="utf-8")))
    assert out, SRC
    return out


def _hits(pattern: str, *, skip_v1_readers: bool = True) -> list[str]:
    rx = re.compile(pattern)
    hits = []
    for rel, text in _sources():
        if skip_v1_readers and rel in V1_READERS:
            continue
        for m in rx.finditer(text):
            hits.append(f"{rel}:{text.count(chr(10), 0, m.start()) + 1}: {m.group(0)}")
    return hits


def test_v1_readers_exist():
    for rel in V1_READERS:
        assert (SRC / rel).is_file(), rel


def test_deleted_names_are_gone_from_src():
    pat = r"\b(?:" + "|".join(re.escape(n) for n in DELETED_NAMES) + r")\b"
    assert not _hits(pat), "§5.1에서 지운 이름이 남았다:\n" + "\n".join(_hits(pat))


def test_no_draft_files_or_v1_schema_branches():
    assert not _hits(r"draft\.json"), _hits(r"draft\.json")
    assert not _hits(r"schema_version\s*[!=]=\s*1\b"), _hits(r"schema_version\s*[!=]=\s*1\b")


def test_legacy_v1_text_only_in_v1_readers():
    users = {h.split(":")[0] for h in _hits(r"legacy_v1", skip_v1_readers=False)}
    assert users <= V1_READERS, users


def _append_opens() -> set[tuple[str, str]]:
    """`open(…, "a"/"r+"/…)`·`Path.open("a")`를 부르는 (파일, 감싼 함수)."""
    found: set[tuple[str, str]] = set()
    for rel, text in _sources():
        tree = ast.parse(text)
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(fn):
                if not isinstance(node, ast.Call):
                    continue
                f = node.func
                name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
                if name not in ("open", "fdopen"):
                    continue
                consts = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
                consts += [k.value.value for k in node.keywords
                           if k.arg == "mode" and isinstance(k.value, ast.Constant) and isinstance(k.value.value, str)]
                if any(_MODE.match(c) and ("a" in c or "+" in c) for c in consts):
                    found.add((rel, fn.name))
    return found


def test_in_place_writes_only_append_line():
    assert _append_opens() == set(APPEND_OK), _append_opens() ^ set(APPEND_OK)


@pytest.mark.parametrize("owner", list(DELETED_ATTRS), ids=lambda o: getattr(o, "__name__", str(o)))
def test_services_have_no_deleted_methods(owner):
    left = [a for a in DELETED_ATTRS[owner] if hasattr(owner, a)]
    assert not left, (owner, left)


@pytest.mark.parametrize("owner", list(KEPT_ATTRS), ids=lambda o: getattr(o, "__name__", str(o)))
def test_kept_api_is_still_there(owner):
    missing = [a for a in KEPT_ATTRS[owner] if not hasattr(owner, a)]
    assert not missing, (owner, missing)


def test_legacy_confirm_module_and_cli_are_gone():
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("ap_pkg_matfit.ui.pages.recipe_confirm")
    from ap_pkg_matfit import cli

    text = Path(cli.__file__).read_text(encoding="utf-8")
    assert "recipe-chit" not in text and '"recipe-combo"' in text


def test_guard_patterns_catch_and_spare():
    pat = r"\b(?:" + "|".join(re.escape(n) for n in DELETED_NAMES) + r")\b"
    assert re.search(pat, "svc.new_draft(rid)") and re.search(pat, "ps.link_rig_recipe(ids, r, h)")
    assert not re.search(pat, "ps.link_recipe('rig', ids, r, h)")
    assert not re.search(pat, "_check_recipe_id(rid)") and not re.search(pat, "check_method_id(m)")
    assert not re.search(pat, "rig_config_change(cfg)") and not re.search(pat, "self.recipe_confirmed.emit()")
    assert re.search(r"schema_version\s*[!=]=\s*1\b", "if m.schema_version == 1:")
    assert not re.search(r"schema_version\s*[!=]=\s*1\b", "if m.schema_version == 12:")
