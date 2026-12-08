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
}


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.append(node.module)
    return names


def test_layer_imports_respect_dependency_rules():
    violations = []
    for layer, banned in FORBIDDEN.items():
        for py in (PKG / layer).rglob("*.py"):
            for name in _imports(py):
                if any(name == b or name.startswith(b + ".") for b in banned):
                    violations.append(f"{py.relative_to(PKG)} -> {name}")
    assert not violations, "\n".join(violations)
