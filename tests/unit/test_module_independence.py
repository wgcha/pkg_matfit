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
