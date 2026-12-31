"""README §6.3 독립성(import 금지) 규칙."""
from __future__ import annotations

import ast
from pathlib import Path

PKG = Path(__file__).resolve().parents[2] / "src" / "ap_pkg_matfit"


def _module(path: Path) -> str:
    rel = path.relative_to(PKG).with_suffix("")
    parts = ["ap_pkg_matfit", *rel.parts]
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    pkg_parts = ["ap_pkg_matfit", *path.relative_to(PKG).parent.parts]
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                base = node.module or ""
            else:
                prefix = pkg_parts[: len(pkg_parts) - (node.level - 1)]
                base = ".".join([*prefix, node.module] if node.module else prefix)
            names.append(base)
            names.extend(f"{base}.{a.name}" for a in node.names)
    return names


def _all_py():
    return [p for p in PKG.rglob("*.py")]


def _hits(name: str, banned: str) -> bool:
    return name == banned or name.startswith(banned + ".")


def _violations(src_pred, banned_pred) -> list[str]:
    out = []
    for py in _all_py():
        mod = _module(py)
        if not src_pred(mod):
            continue
        for name in _imports(py):
            if banned_pred(mod, name):
                out.append(f"{mod} -> {name}")
    return out


def test_pipeline_and_virtual_test_service_independent():
    a, b = "ap_pkg_matfit.application.pipeline", "ap_pkg_matfit.application.virtual_test_service"
    v = _violations(lambda m: m == a, lambda m, n: _hits(n, b))
    v += _violations(lambda m: m == b, lambda m, n: _hits(n, a))
    assert not v, v


def test_same_kind_plugins_do_not_import_each_other():
    v = []
    for kind in ("test_types", "materials", "optimizers"):
        pkg = f"ap_pkg_matfit.plugins.{kind}"
        v += _violations(lambda m, pkg=pkg: m.startswith(pkg + "."),
                         lambda m, n, pkg=pkg: _hits(n, pkg) and n != pkg and not _hits(n, m))
    assert not v, v


def test_mock_and_lsdyna_independent():
    mock, dyna = "ap_pkg_matfit.infrastructure.solvers.mock", "ap_pkg_matfit.infrastructure.solvers.lsdyna"
    v = _violations(lambda m: m == mock, lambda m, n: _hits(n, dyna))
    v += _violations(lambda m: _hits(m, dyna), lambda m, n: _hits(n, mock))
    assert not v, v


def test_ui_does_not_import_bootstrap_infrastructure_plugins():
    banned = ("ap_pkg_matfit.bootstrap", "ap_pkg_matfit.infrastructure", "ap_pkg_matfit.plugins")
    v = _violations(lambda m: m.startswith("ap_pkg_matfit.ui") and m != "ap_pkg_matfit.ui.__main__",
                    lambda m, n: any(_hits(n, b) for b in banned))
    assert not v, v


def test_only_entry_points_import_bootstrap():
    allowed = {"ap_pkg_matfit.bootstrap", "ap_pkg_matfit.cli", "ap_pkg_matfit.worker", "ap_pkg_matfit.ui.__main__"}
    v = _violations(lambda m: m not in allowed, lambda m, n: _hits(n, "ap_pkg_matfit.bootstrap"))
    assert not v, v


def test_entry_points_do_not_import_infrastructure_or_plugins():
    banned = ("ap_pkg_matfit.infrastructure", "ap_pkg_matfit.plugins")
    v = _violations(lambda m: m in ("ap_pkg_matfit.cli", "ap_pkg_matfit.worker"),
                    lambda m, n: any(_hits(n, b) for b in banned))
    assert not v, v


def test_objectives_does_not_know_mesh():
    banned = ("ap_pkg_matfit.domain.mesh", "ap_pkg_matfit.domain.geometry")
    v = _violations(lambda m: m == "ap_pkg_matfit.domain.objectives",
                    lambda m, n: any(_hits(n, b) for b in banned))
    assert not v, v


# ---- 단계 6 개정: UI·CLI는 계산·실행 제어를 직접 하지 않고 공개 서비스 API만 쓴다

_UI_EXEC_BANNED = (
    "ap_pkg_matfit.application.pipeline", "ap_pkg_matfit.application.evaluations",
    "ap_pkg_matfit.application.recipe_compiler", "ap_pkg_matfit.application._snapshot",
    "ap_pkg_matfit.application.registry", "ap_pkg_matfit.worker", "ap_pkg_matfit.domain.objectives",
    "ap_pkg_matfit.domain.optimization", "ap_pkg_matfit.domain.mesh", "subprocess", "sqlite3", "threading",
)


def test_ui_does_not_import_execution_or_computation_modules():
    v = _violations(lambda m: m.startswith("ap_pkg_matfit.ui") and m != "ap_pkg_matfit.ui.__main__",
                    lambda m, n: any(_hits(n, b) for b in _UI_EXEC_BANNED))
    assert not v, v


def _private_access(path: Path) -> list[str]:
    """`self`/`cls`가 아닌 객체의 비공개 속성(`x._y`) 접근과 getattr 우회를 찾는다."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Attribute) and node.attr.startswith("_") and not node.attr.startswith("__")
                and not (isinstance(node.value, ast.Name) and node.value.id in ("self", "cls"))):
            out.append(f"{path.name}:{node.lineno} .{node.attr}")
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr"
                and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant)
                and str(node.args[1].value).startswith("_")):
            out.append(f"{path.name}:{node.lineno} getattr {node.args[1].value}")
    return out


def test_ui_and_cli_use_only_public_service_attributes():
    files = [PKG / "cli.py", *sorted((PKG / "ui").rglob("*.py"))]
    v = [hit for f in files for hit in _private_access(f)]
    assert not v, v


def test_ui_does_not_write_project_files():
    """UI는 표시용 읽기만 한다(레시피 저장은 ProjectService.save_recipe)."""
    v = []
    for f in sorted((PKG / "ui").rglob("*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in ("write_text", "write_bytes", "mkdir", "unlink",
                                                                 "replace", "rename", "rmtree"):
                if isinstance(node.value, ast.Name) and node.value.id in ("s", "text", "str"):
                    continue
                v.append(f"{f.name}:{node.lineno} .{node.attr}")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "open":
                v.append(f"{f.name}:{node.lineno} open()")
    assert not v, v


def test_verify_modules_independent():
    """단계 19 V1: verify_plan·verify_run·verify_service ↛ virtual_test_service·pipeline(pipeline → verify_run만 허용),
    virtual_test_service ↛ verify_*."""
    app = "ap_pkg_matfit.application"
    verify = (f"{app}.verify_plan", f"{app}.verify_run", f"{app}.verify_service")
    banned = (f"{app}.virtual_test_service", f"{app}.pipeline")
    v = _violations(lambda m: m in verify, lambda m, n: any(_hits(n, b) for b in banned))
    v += _violations(lambda m: m == f"{app}.virtual_test_service",
                     lambda m, n: any(_hits(n, x) for x in verify))
    v += _violations(lambda m: m == f"{app}.pipeline",
                     lambda m, n: any(_hits(n, x) for x in (f"{app}.verify_plan", f"{app}.verify_service")))
    assert not v, v


def test_knowledge_domain_independent():
    """단계 22 K1: domain/knowledge는 domain 밖(application·infrastructure·ui·plugins)과 yaml을 모른다."""
    banned = ("ap_pkg_matfit.application", "ap_pkg_matfit.infrastructure", "ap_pkg_matfit.ui",
              "ap_pkg_matfit.plugins", "ap_pkg_matfit.bootstrap", "yaml", "PySide6")
    v = _violations(lambda m: m.startswith("ap_pkg_matfit.domain.knowledge"),
                    lambda m, n: any(_hits(n, b) for b in banned))
    assert not v, v


def test_knowledge_service_is_only_way_ui_reads_catalog():
    """화면은 카탈로그 파일·infrastructure를 직접 읽지 않는다(KnowledgeService만)."""
    v = _violations(lambda m: m.startswith("ap_pkg_matfit.ui"),
                    lambda m, n: _hits(n, "ap_pkg_matfit.infrastructure.files.knowledge_files"))
    assert not v, v


# ---- 단계 25: 시험 레시피 라이브러리(§4) — 저장소·서비스는 종류를 모르고, 시험 레시피 모듈은 라이브러리를 모른다

_APP = "ap_pkg_matfit.application"
_RECIPE_LIBRARY = tuple(f"{_APP}.{m}" for m in ("recipe_library", "recipe_library_store", "recipe_library_kinds"))


def test_recipe_library_modules_independent():
    methods = tuple(f"{_APP}.{m}" for m in ("bend_recipes", "rig_recipes", "tape_recipes"))
    v = _violations(lambda m: m in (f"{_APP}.recipe_library", f"{_APP}.recipe_library_store"),
                    lambda m, n: any(_hits(n, b) for b in (*methods, "ap_pkg_matfit.domain.chit_spec")))
    v += _violations(lambda m: m == f"{_APP}.recipe_library_store",         # 저장소는 방법·프로젝트·어댑터를 모른다
                     lambda m, n: any(_hits(n, f"{_APP}.{b}") for b in (
                         "recipe_library", "recipe_library_kinds", "project_service", "recipe_links", "rig_library")))
    v += _violations(lambda m: m == f"{_APP}.recipe_library_kinds",         # 어댑터는 저장소·서비스를 모른다
                     lambda m, n: any(_hits(n, b) for b in _RECIPE_LIBRARY[:2]))
    known = (*methods, *(f"{_APP}.{m}" for m in ("method_store", "recipe_links", "recipe_combos", "rig_library", "rig_service")))
    v += _violations(lambda m: m in known, lambda m, n: any(_hits(n, b) for b in _RECIPE_LIBRARY))
    v += _violations(lambda m: m == f"{_APP}.method_store", lambda m, n: any(_hits(n, b) for b in methods))  # 종류를 모른다
    assert not v, v


def test_recipe_library_service_does_not_name_kinds_or_method_fields():
    """`recipe_library.py`에 종류 이름과 방법 DTO의 칸 이름(공통 칸 제외)이 나오면 새 종류를 더할 때 고쳐야 한다."""
    from dataclasses import fields

    from ap_pkg_matfit.application.recipe_library_kinds import RECIPE_LIBRARY_KINDS

    kinds = RECIPE_LIBRARY_KINDS.all()
    own = {f.name for k in kinds for f in fields(k.method_type)} - {n for k in kinds for n in k.skip}
    own -= {"rig"}                  # 어댑터 메서드 `kind.rig(...)`·계획 DTO의 칸 이름
    tree = ast.parse((PKG / "application" / "recipe_library.py").read_text(encoding="utf-8"))
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and node.value in {k.kind for k in kinds} | own:
            bad.append(f"{node.lineno} {node.value!r}")
        if isinstance(node, ast.Attribute) and node.attr in own:
            bad.append(f"{node.lineno} .{node.attr}")
        if isinstance(node, ast.keyword) and node.arg in own:
            bad.append(f"{node.lineno} {node.arg}=")
    assert {"conditions", "chit", "mesh_id"} <= own and not bad, bad


def test_library_store_and_specimen_format_stay_independent():
    """단계 40: 공용 저장소는 시편도 모르고, 시편의 표준 형식(domain)은 저장소·서비스를 모른다. 프로젝트 서비스와 PKG 가져오기는
    라이브러리 서비스를 import하지 않는다(라이브러리가 그쪽을 부른다)."""
    library = f"{_APP}.specimen_library"
    v = _violations(lambda m: m == f"{_APP}.recipe_library_store",
                    lambda m, n: any(_hits(n, b) for b in (library, "ap_pkg_matfit.domain.specimen_library")))
    v += _violations(lambda m: m in (f"{_APP}.project_service", f"{_APP}.package_import", f"{_APP}.recipe_library"),
                     lambda m, n: _hits(n, library))
    v += _violations(lambda m: m == "ap_pkg_matfit.domain.specimen_library", lambda m, n: _hits(n, _APP))
    assert not v, v


def test_standin_rig_id_is_written_in_one_place():
    """내장 대역 시험기 ID는 `domain/rig.py`의 상수 하나만 쓴다(화면·조립·템플릿·라이브러리가 import한다)."""
    from ap_pkg_matfit.domain.rig import STANDIN_RIG_ID

    where = [str(py.relative_to(PKG)).replace("\\", "/") for py in sorted(PKG.rglob("*.py"))
             for node in ast.walk(ast.parse(py.read_text(encoding="utf-8")))
             if isinstance(node, ast.Constant) and node.value == STANDIN_RIG_ID]
    assert where == ["domain/rig.py"]
