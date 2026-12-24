"""PKG 종류는 `domain/geometry.py`의 판정 함수(`is_layered`·`is_imported`·`is_tape`·`is_compression`)로만 묻는다(계약
stage27b-coupon-tab §2, stage29-compression §3.4).

`kind`를 글자로 직접 비교하면 "적층이 아니면 가져온 모델"처럼 읽는 곳이 다시 생겨 테이프 시편이 섞인다. 코드 전체를 AST로
훑어 비교식에 "layered"·"imported"가 있으면 실패한다. "tape"는 재료·파트 이름에도 쓰는 말이라 상대가 `.kind`일 때만 본다.
"compression"도 CHIT 하중 종류(`LoadType`)와 겹치므로 같은 규칙이다.
"""
from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

import pytest

import ap_pkg_matfit

ROOT = Path(ap_pkg_matfit.__file__).parent
# 파일 → 허용하는 비교(글자 그대로): 판정 함수와, PKG가 아니라 화면 콤보의 값을 묻는 곳
ALLOWED = {
    "domain/geometry.py": {'pkg.kind == "layered"', 'pkg.kind == "imported"', 'pkg.kind == "tape"',
                           'pkg.kind == "compression"'},
    "ui/pages/model_page.py": {f'self.kind_combo.currentData() {op} "{kind}"'
                               for op in ("==", "!=") for kind in ("layered", "imported")},
}


def _words(node: ast.AST) -> set[str]:
    return {n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)}


def kind_comparisons(source: str) -> list[tuple[int, str]]:
    """PKG 종류를 글자로 비교하는 식: (줄 번호, 식 글)."""
    out = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Compare):
            sides = [node.left, *node.comparators]
            words = set().union(*(_words(s) for s in sides))
            of_kind = any(isinstance(s, ast.Attribute) and s.attr == "kind" for s in sides)
            if words & {"layered", "imported"} or (words & {"tape", "compression"} and of_kind):
                out.append((node.lineno, " ".join(ast.get_source_segment(source, node).split())))
    return sorted(out)


def _violations(top: str) -> list[str]:
    out = []
    for py in sorted(ROOT.glob("*.py") if top == "." else (ROOT / top).rglob("*.py")):
        rel = py.relative_to(ROOT).as_posix()
        out += [f"{rel}:{line}: {text}" for line, text in kind_comparisons(py.read_text(encoding="utf-8"))
                if text not in ALLOWED.get(rel, set())]
    return out


@pytest.mark.parametrize("top", [".", *sorted(p.name for p in ROOT.iterdir() if p.is_dir() and any(p.rglob("*.py")))])
def test_package_kind_is_asked_with_the_predicates(top):
    found = _violations(top)
    assert not found, "판정 함수(is_layered·is_imported·is_tape·is_compression)를 쓰세요:\n" + "\n".join(found)


def test_predicates_are_written_once():
    source = (ROOT / "domain" / "geometry.py").read_text(encoding="utf-8")
    assert Counter(text for _line, text in kind_comparisons(source)) == dict.fromkeys(ALLOWED["domain/geometry.py"], 1)


@pytest.mark.parametrize(("source", "hit"), [
    ('p.kind != "layered"', True), ('getattr(p, "kind", "layered") == x', True), ('p.kind in ("a", "imported")', True),
    ('p.kind == "tape"', True), ('part.name == "tape"', False), ('d = {"kind": "imported"}', False),
    ('is_tape(p) and p.kind == "dcb"', False), ('p.kind == "compression"', True),
    ('load.type == "compression"', False), ('spec.load_type != "compression"', False),
])
def test_the_scan_itself(source, hit):
    assert bool(kind_comparisons(source)) is hit
