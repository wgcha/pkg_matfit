"""레이어 의존 규칙 (ARCHITECTURE.md §3)을 소스 import로 검사한다."""
from __future__ import annotations

import ast
from pathlib import Path

PKG = Path(__file__).resolve().parents[2] / "src" / "ap_pkg_matfit"

# 레이어 -> 금지된 import 접두어
FORBIDDEN = {
    "domain": (
        "ap_pkg_matfit.application",
        "ap_pkg_matfit.infrastructure",
        "ap_pkg_matfit.plugins",
        "ap_pkg_matfit.ui",
        "ap_pkg_matfit.bootstrap",
        "PySide6",
        "sqlite3",
        "subprocess",
    ),
    "application": (
        "ap_pkg_matfit.infrastructure",
        "ap_pkg_matfit.plugins",
        "ap_pkg_matfit.ui",
        "ap_pkg_matfit.bootstrap",
        "PySide6",
        "sqlite3",
        "subprocess",
    ),
    "plugins": (
        "ap_pkg_matfit.application",
        "ap_pkg_matfit.infrastructure",
        "ap_pkg_matfit.ui",
        "PySide6",
    ),
    "infrastructure": ("ap_pkg_matfit.ui", "ap_pkg_matfit.plugins", "PySide6"),
    # 단계 20 에이전트 도구: application·domain만(App은 진입점이 조립해 넘긴다)
    "agent": (
        "ap_pkg_matfit.infrastructure",
        "ap_pkg_matfit.plugins",
        "ap_pkg_matfit.ui",
        "PySide6",
        "sqlite3",
        "subprocess",
    ),
}


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    # 상대 import 해석용 현재 패키지 경로 (ap_pkg_matfit.domain ...)
    pkg_parts = ["ap_pkg_matfit", *path.relative_to(PKG).parent.parts]
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                if node.module:
                    names.append(node.module)
                continue
            base = pkg_parts[: len(pkg_parts) - (node.level - 1)]
            if node.module:
                names.append(".".join([*base, node.module]))
            else:
                names.extend(".".join([*base, a.name]) for a in node.names)
    return names


def test_layer_imports_respect_dependency_rules():
    violations = []
    for layer, banned in FORBIDDEN.items():
        for py in (PKG / layer).rglob("*.py"):
            for name in _imports(py):
                if any(name == b or name.startswith(b + ".") for b in banned):
                    violations.append(f"{py.relative_to(PKG)} -> {name}")
    assert not violations, "\n".join(violations)


def test_agent_layer_rule_is_checked():
    """agent 패키지가 실제로 검사 대상이다(빈 폴더를 검사해 통과하는 일이 없게)."""
    files = sorted((PKG / "agent").rglob("*.py"))
    assert any(f.name == "registry.py" for f in files) and any(f.parent.name == "tools" for f in files)
    assert "ap_pkg_matfit.infrastructure" in FORBIDDEN["agent"] and "PySide6" in FORBIDDEN["agent"]


def test_knowledge_domain_has_no_io_or_yaml():
    """단계 22 K1: domain/knowledge는 순수 계산(파일 IO·yaml 없음 — yaml은 infrastructure가 dict로 넘긴다)."""
    banned = ("yaml", "pathlib", "os", "io", "shutil", "json", "tempfile", "glob")
    violations = []
    for py in (PKG / "domain" / "knowledge").rglob("*.py"):
        for name in _imports(py):
            if any(name == b or name.startswith(b + ".") for b in banned):
                violations.append(f"{py.relative_to(PKG)} -> {name}")
        text = py.read_text(encoding="utf-8")
        for call in ("open(", "eval(", "exec("):
            if call in text.replace("_open(", ""):
                violations.append(f"{py.relative_to(PKG)}: {call}")
    assert not violations, "\n".join(violations)


# 단계 20 A2 §9.15: 헤드리스 계획 조립·NONDEFAULT 규칙과 run_service 사이 import 순환 금지.
# 모듈 -> 직접·간접(ap_pkg_matfit 안 import를 따라간 닫힘)으로 닿으면 안 되는 모듈
NO_REACH = {
    "ap_pkg_matfit.application.plan_builder": ("ap_pkg_matfit.application.run_service", "ap_pkg_matfit.ui"),
    "ap_pkg_matfit.application.run_service": ("ap_pkg_matfit.application.plan_builder",),
    "ap_pkg_matfit.application.nondefault": ("ap_pkg_matfit.application.run_service",
                                             "ap_pkg_matfit.application.plan_builder"),
    "ap_pkg_matfit.domain.nondefault": ("ap_pkg_matfit.application",),
}


def _module_file(name: str) -> Path | None:
    parts = name.split(".")[1:]
    if not parts:
        return PKG / "__init__.py"
    f = PKG.joinpath(*parts)
    if f.with_suffix(".py").is_file():
        return f.with_suffix(".py")
    if (f / "__init__.py").is_file():
        return f / "__init__.py"
    return None


def _reach(start: str) -> set[str]:
    seen: set[str] = set()
    todo = [start]
    while todo:
        mod = todo.pop()
        if mod in seen:
            continue
        seen.add(mod)
        f = _module_file(mod)
        if f is None:
            continue
        for name in _imports(f):
            if name == "ap_pkg_matfit" or name.startswith("ap_pkg_matfit."):
                todo.append(name if _module_file(name) is not None else name.rpartition(".")[0])
    return seen - {start}


def test_plan_builder_run_service_no_cycle():
    """plan_builder는 recipe_compiler를 직접 쓰고 run_service를 거치지 않는다; run_service는 plan_builder를 쓰지 않는다."""
    violations = []
    for mod, banned in NO_REACH.items():
        assert _module_file(mod) is not None, mod
        for name in _reach(mod):
            if any(name == b or name.startswith(b + ".") for b in banned):
                violations.append(f"{mod} -> {name}")
    assert not violations, "\n".join(violations)
    assert "ap_pkg_matfit.application.recipe_compiler" in _imports(_module_file(
        "ap_pkg_matfit.application.plan_builder"))
