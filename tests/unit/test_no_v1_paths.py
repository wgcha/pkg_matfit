"""가드(단계 18 D3 §5.4): 옛 시험 레시피 API와 v1 읽기 경로가 src에 남지 않는다.

v1(schema 1) 프로젝트를 읽는 곳은 변환(`application/migrate_v1.py`)과 변환 기록(`application/legacy_record.py`)뿐이다.
그 밖 src에는 §5.1에서 지운 이름·초안 파일(`draft.json`)·v1 분기(`schema_version == 1`)·`legacy_v1` 경로가 없고,
runs/ 아래 제자리 쓰기는 `append_line`(하드링크면 먼저 분리) 한 곳뿐이다. 덮어쓰기(`open(…, "w")`·`write_text`·
`write_bytes`)는 같은 함수에서 임시 파일 → `os.replace`로 바꾸거나(하드링크 사본의 inode를 자르지 않음) 아래 목록의 이유가
있어야 한다. 서비스에도 지운 메서드가 없다.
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
    ("infrastructure/execution/local_worker.py", "_popen"): ".runtime/worker.log·worker-helper.log(변환 때 복사하지 않음)",
    ("infrastructure/files/line_append.py", "append_line"): "agent/audit.jsonl 덧붙이기(단계 20) — runs/ 밖이라 하드링크 없음",
}
# runs/ 하드링크 사본을 자를 수 없는 덮어쓰기(임시 파일 + replace가 아님): (파일, 함수) → 이유. 새 쓰기는 tmp + os.replace로
TRUNCATE_OK = {
    ("infrastructure/execution/local_process.py", "submit"): "작업 폴더 solver.*.log — .log는 하드링크하지 않는다(§3.2)",
    ("infrastructure/files/tree_copier.py", "make_tmp"): "방금 만든 변환 tmp 폴더의 표지 파일",
    ("infrastructure/files/tree_copier.py", "copy_file"): "변환 tmp 안 새 파일(하드링크가 안 될 때의 복사본)",
    ("infrastructure/files/tree_copier.py", "copy_sqlite"): "변환 tmp 안 .runtime 실행 기록 사본(하드링크하지 않음)",
    ("infrastructure/files/tree_copier.py", "copy"): "probe_runtime의 시스템 임시 폴더(프로젝트 밖)",
    ("infrastructure/execution/remote_gateway.py", "_from_zip"): "방금 만든 결과 zip 임시 파일(.result-<uuid>.zip, 쓰고 지운다)",
}
_MODE = re.compile(r"^[rwxabt+]+$")
_REPLACERS = ("replace", "rename")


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


def _name(node: ast.AST) -> str:
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""


def _target(node: ast.AST | None) -> str | None:
    """쓰는 경로 식의 글(같은 함수의 replace 첫 인자와 비교용)."""
    return ast.unparse(node) if node is not None else None


def _writes(text: str) -> set[tuple[str, str]]:
    """소스 한 파일의 제자리 쓰기 (감싼 가장 안쪽 함수, 종류). 종류: "append" = `open(…, "a"/"r+"/…)`,
    "truncate" = `open(…, "w"/"wb")`·`Path.open("w")`·`write_text`·`write_bytes` 중 같은 함수에서 그 경로를
    `os.replace`·`.replace`·`os.rename`으로 옮기지 않는 것(임시 파일 + replace는 원자적 교체라 하드링크 사본을 자르지 않는다)."""
    found: set[tuple[str, str]] = set()
    defs = (ast.FunctionDef, ast.AsyncFunctionDef)
    for fn in ast.walk(ast.parse(text)):
        if not isinstance(fn, defs):
            continue
        own: list[ast.Call] = []                   # 이 함수의 호출(안쪽 함수의 것은 그 함수 몫, 람다는 이 함수 몫)
        stack = list(ast.iter_child_nodes(fn))
        while stack:
            node = stack.pop()
            if isinstance(node, defs):
                continue
            if isinstance(node, ast.Call):
                own.append(node)
            stack.extend(ast.iter_child_nodes(node))
        moved = set()
        for c in own:
            if _name(c.func) not in _REPLACERS:
                continue
            if isinstance(c.func, ast.Attribute) and _name(c.func.value) == "os" and len(c.args) == 2:
                moved.add(_target(c.args[0]))              # os.replace(tmp, p)·os.rename(tmp, p)
            elif isinstance(c.func, ast.Attribute) and len(c.args) == 1:
                moved.add(_target(c.func.value))           # tmp.replace(p)(str.replace(a, b)는 인자가 둘)
        for c in own:
            name = _name(c.func)
            consts = [a.value for a in c.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            consts += [k.value.value for k in c.keywords
                       if k.arg == "mode" and isinstance(k.value, ast.Constant) and isinstance(k.value.value, str)]
            modes = [m for m in consts if _MODE.match(m)]
            if name in ("open", "fdopen"):
                if any("a" in m or "+" in m for m in modes):
                    found.add((fn.name, "append"))
                    continue
                if not any("w" in m for m in modes):
                    continue
                path_mode_first = isinstance(c.func, ast.Attribute) and c.args and isinstance(c.args[0], ast.Constant)
                target = _target(c.func.value) if path_mode_first else _target(c.args[0] if c.args else None)
            elif name in ("write_text", "write_bytes") and isinstance(c.func, ast.Attribute):
                target = _target(c.func.value)
            else:
                continue
            if target is None or target not in moved:
                found.add((fn.name, "truncate"))
    return found


def _in_place_writes(kind: str) -> set[tuple[str, str]]:
    return {(rel, fn) for rel, text in _sources() for fn, k in _writes(text) if k == kind}


def test_in_place_writes_only_append_line():
    assert _in_place_writes("append") == set(APPEND_OK), _in_place_writes("append") ^ set(APPEND_OK)


def test_truncating_writes_go_through_tmp_and_replace():
    """runs/ 파일을 `open(…, "w")`로 다시 쓰면 하드링크 사본(원본과 같은 inode)이 잘린다 — 새 쓰기는 tmp + os.replace."""
    got = _in_place_writes("truncate")
    assert got == set(TRUNCATE_OK), got ^ set(TRUNCATE_OK)


def test_in_place_write_guard_catches_and_spares():
    """가드 자체 시험(변이): 잡아야 할 것은 잡고, 임시 파일 + replace는 넘긴다."""
    bad = {
        "open_wb": "def f(p):\n    with open(p, 'wb') as fh:\n        fh.write(b'x')\n",
        "open_w_kw": "def f(p):\n    open(p, mode='w').write('x')\n",
        "path_open": "def f(p):\n    with p.open('w', encoding='utf-8') as fh:\n        fh.write('x')\n",
        "write_bytes": "def f(p):\n    p.write_bytes(b'x')\n",
        "write_text": "def f(p):\n    (p / 'a.json').write_text('x')\n",
        "replace_other": "import os\ndef f(p, q):\n    tmp = p\n    open(tmp, 'wb')\n    os.replace(q, p)\n",
        "nested": "def outer(p):\n    import os\n    def f(x):\n        x.write_bytes(b'')\n    os.replace(p, p)\n",
        "method": "class A:\n    def f(self, p):\n        open(p, 'w')\n",
        "str_replace": "def f(p):\n    open(p, 'w')\n    q = p.replace('/', '-')\n",
    }
    for case, src in bad.items():
        assert ("f", "truncate") in _writes(src), case
    spare = {
        "os_replace": "import os\ndef f(p):\n    tmp = p.with_name('t')\n    with open(tmp, 'wb') as fh:\n"
                      "        fh.write(b'x')\n    os.replace(tmp, p)\n",
        "path_replace": "def f(p):\n    tmp = p.with_name('t')\n    tmp.write_text('x')\n    tmp.replace(p)\n",
        "os_rename": "import os\ndef f(p):\n    tmp = p + '.t'\n    open(tmp, 'w').close()\n    os.rename(tmp, p)\n",
        "read": "def f(p):\n    return open(p, 'rb').read() + p.read_bytes()\n",
        "exclusive": "def f(p):\n    open(p, 'x').close()\n",
    }
    for case, src in spare.items():
        assert not _writes(src), (case, _writes(src))
    assert _writes("def f(p):\n    open(p, 'a')\n") == {("f", "append")}
    assert _writes("def f(p):\n    open(p, 'r+b')\n") == {("f", "append")}
    # 실제 소스 변이: 원자적 쓰기에서 os.replace를 빼거나 append_line을 "w"로 바꾸면 잡힌다
    pf = (SRC / "infrastructure/files/project_files.py").read_text(encoding="utf-8")
    assert ("write_bytes_atomic", "truncate") not in _writes(pf)
    assert "os.replace(tmp, target)" in pf
    assert ("write_bytes_atomic", "truncate") in _writes(pf.replace("os.replace(tmp, target)", "pass"))
    assert ("append_line", "truncate") in _writes(pf.replace('open(p, "a", ', 'open(p, "w", '))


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
