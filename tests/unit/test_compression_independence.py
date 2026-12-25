"""압축 시험 모듈의 독립성(계약 stage29-compression §2·§12): 다른 시험과 화면을 모르고, T3(테이프 충격) 병합과 C4(가져온 모델)가
필요한 것만 가져다 쓸 수 있게. 덱 작성기는 굽힘 덱(`deck.py`)이 부르므로 반대 방향 import가 없어야 순환이 생기지 않는다."""
from __future__ import annotations

import sys

from test_module_independence import PKG, _hits, _imports, _module, _violations

DOMAIN = "ap_pkg_matfit.domain"
APP = "ap_pkg_matfit.application"
LSDYNA = "ap_pkg_matfit.infrastructure.solvers.lsdyna"
CORE = tuple(f"{DOMAIN}.compression_{m}" for m in ("spec", "mesh", "case"))
INFRA = (f"{LSDYNA}.compression_deck",)
RECIPES = f"{APP}.compression_recipes"
PLUGINS = tuple(f"ap_pkg_matfit.plugins.test_types.compression_{m}" for m in ("static", "impact"))


def _imported(module: str) -> set[str]:
    """이 모듈이 직접 import하는 패키지 안 모듈(`ap_pkg_matfit.<층>.<모듈>`까지)."""
    found = {n for py in PKG.rglob("*.py") if _module(py) == module for n in _imports(py)}
    return {".".join(n.split(".")[:3]) for n in found if n.startswith("ap_pkg_matfit.") and n.count(".") >= 2}


def test_all_compression_modules_are_checked():
    """빈 목록을 검사해 통과하는 일이 없게: 파일이 실제로 있고, 새 `compression_*` 파일도 목록에 들어 있다."""
    have = {_module(p) for p in PKG.rglob("*.py")}
    assert {*CORE, *INFRA, RECIPES, *PLUGINS} <= have
    assert {m for m in have if m.startswith(f"{DOMAIN}.compression_")} == set(CORE)


def test_domain_modules_do_not_know_other_layers_or_tests():
    layers = tuple(f"ap_pkg_matfit.{x}" for x in ("application", "infrastructure", "plugins", "ui", "bootstrap", "agent"))
    others = tuple(f"{DOMAIN}.{x}" for x in ("tape_", "rig", "package_import", "test_kinds", "geometry", "chit_spec",
                                              "bend", "specimens"))
    v = _violations(lambda m: m in CORE, lambda m, n: any(_hits(n, b) for b in layers) or n.startswith(others))
    assert not v, v


def test_specimen_values_need_only_errors_and_friction():
    """시편·지그 값은 저장 형식(geometry)이 import하므로 가벼워야 한다. 조립 형상의 가져온 모델 칸(C4)은 기본값이면 저장·payload에서
    빠진다(OMIT_DEFAULT, 계약 §3 머리 `errors`·`friction`·`hashing`)."""
    assert _imported(f"{DOMAIN}.compression_spec") == {f"{DOMAIN}.errors", f"{DOMAIN}.friction", f"{DOMAIN}.hashing"}
    # 메쉬는 CHIT 팁의 O-그리드를 쓴다(T3가 rig_blocks로 옮겨도 chit_mesh에서 다시 내보낸다, §4.2)
    assert _imported(f"{DOMAIN}.compression_mesh") == {f"{DOMAIN}.{m}" for m in (
        "chit_mesh", "compression_spec", "errors", "mesh")}
    # 하중 계획의 방식 칸(C1b)은 기본값이면 저장·해시에서 빠진다(OMIT_DEFAULT)
    assert _imported(f"{DOMAIN}.compression_case") == {f"{DOMAIN}.{m}" for m in (
        "compression_spec", "errors", "hardening", "hashing")}


def test_deck_writer_does_not_import_the_bending_deck_or_mock():
    mock = "ap_pkg_matfit.infrastructure.solvers.mock"
    v = _violations(lambda m: m in INFRA, lambda m, n: _hits(n, f"{LSDYNA}.deck") or _hits(n, mock)
                    or _hits(n, f"{LSDYNA}.tape_deck"))
    v += _violations(lambda m: _hits(m, mock), lambda m, n: any(_hits(n, b) for b in INFRA))
    assert not v, v


def test_compression_code_does_not_know_the_tape_test():
    tape = (f"{DOMAIN}.tape_", f"{APP}.tape_recipes", f"{LSDYNA}.tape_deck", "ap_pkg_matfit.plugins.test_types.tape_")
    v = _violations(lambda m: m in (*CORE, *INFRA, RECIPES, *PLUGINS), lambda m, n: n.startswith(tape))
    assert not v, v


def test_only_numpy_and_the_standard_library():
    allowed = {*sys.stdlib_module_names, "numpy", "ap_pkg_matfit"}
    v = _violations(lambda m: m in (*CORE, *INFRA, RECIPES, *PLUGINS), lambda m, n: n.split(".")[0] not in allowed)
    assert not v, v


def test_screens_use_only_specimen_values_and_the_recipe_service():
    """화면은 압축 시편 값(모양·치수·검사, `compression_spec`)과 시험 레시피(방법 값·연결, `compression_recipes`, C3 압축 탭)만
    쓴다. 메쉬·하중 계획·덱·플러그인은 서비스 뒤에 있다. 에이전트 도구(C3b)는 시편 값만 쓴다(시험 레시피는 `METHOD_RULES`·
    연결 서비스로)."""
    later = tuple(b for b in (*CORE, *INFRA, *PLUGINS) if b != f"{DOMAIN}.compression_spec")
    v = _violations(lambda m: m.startswith("ap_pkg_matfit.ui"), lambda m, n: any(_hits(n, b) for b in later))
    v += _violations(lambda m: m.startswith("ap_pkg_matfit.agent"),
                     lambda m, n: any(_hits(n, b) for b in (*later, RECIPES)))
    assert not v, v
