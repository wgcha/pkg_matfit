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
