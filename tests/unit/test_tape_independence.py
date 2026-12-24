"""테이프 시험 모듈의 독립성(계약 stage27-tape-static §1, 고속 시험은 stage28-tape-impact §4, 전단 방향은 stage30-tape-shear §4):
필요한 것만 가져다 쓸 수 있게."""
from __future__ import annotations

import sys

import pytest
from test_module_independence import PKG, _hits, _imports, _module, _violations

DOMAIN = "ap_pkg_matfit.domain"
LSDYNA = "ap_pkg_matfit.infrastructure.solvers.lsdyna"
TAPE = ("tape_coupon", "tape_static", "tape_stack", "tape_mesh", "tape_beam", "tape_identify", "tape_plan",
        "tape_case", "tape_frame")
CORE = tuple(f"{DOMAIN}.{m}" for m in (*TAPE, "energy_check"))
INFRA = (f"{LSDYNA}.tape_deck", f"{LSDYNA}.energies")
# 고속 시험(듀폰 지그) 모듈 → 이 모듈이 import해도 되는 domain 모듈
IMPACT = {
    "opening": ("errors",), "tape_frame": ("errors", "hashing"), "opening_mesh": ("opening", "tape_stack", "mesh", "errors"),
    "dupont_plate": ("dupont_spec", "tape_frame", "opening", "errors"), "dupont_calc": ("cohesive", "errors"),
    "dupont_identify": ("dupont_calc", "cohesive", "tape_identify", "lowpass", "errors"), "lowpass": (),
    "dupont_shear_calc": ("cohesive", "dupont_calc", "errors")}


def _is_impact(module: str) -> bool:
    return module.startswith((f"{DOMAIN}.dupont_", f"{DOMAIN}.opening", f"{DOMAIN}.lowpass"))


def _imported(module: str) -> set[str]:
    """이 모듈이 직접 import하는 패키지 안 모듈(`ap_pkg_matfit.<층>.<모듈>`까지)."""
    found = {n for py in PKG.rglob("*.py") if _module(py) == module for n in _imports(py)}
    return {".".join(n.split(".")[:3]) for n in found if n.startswith("ap_pkg_matfit.") and n.count(".") >= 2}


def test_all_tape_modules_are_checked():
    """빈 목록을 검사해 통과하는 일이 없게: 파일이 실제로 있고, 새 `tape_*` 파일도 목록에 들어 있다."""
    have = {_module(p) for p in PKG.rglob("*.py")}
    assert set(CORE) | set(INFRA) <= have
    assert {m for m in have if m.startswith(f"{DOMAIN}.tape_")} == {f"{DOMAIN}.{m}" for m in TAPE}


def test_domain_modules_do_not_know_other_layers_or_tests():
    layers = tuple(f"ap_pkg_matfit.{x}" for x in ("application", "infrastructure", "plugins", "ui", "bootstrap"))
    others = tuple(f"{DOMAIN}.{x}" for x in ("chit_", "rig", "package_import", "test_kinds"))
    v = _violations(lambda m: m in CORE, lambda m, n: any(_hits(n, b) for b in layers) or n.startswith(others))
    assert not v, v


def test_shared_modules_do_not_pull_in_dcb_enf():
    """적층 메쉬와 에너지 점검은 듀폰 시험도 쓴다."""
    for shared in ("tape_stack", "energy_check"):
        v = _violations(lambda m, s=shared: m == f"{DOMAIN}.{s}",
                        lambda m, n: n.startswith(f"{DOMAIN}.tape_"))
        assert not v, v


def test_calculator_does_not_know_the_mesh_or_coupon():
    banned = tuple(f"{DOMAIN}.{x}" for x in ("mesh", "geometry", "tape_static", "tape_mesh", "tape_stack", "tape_plan"))
    v = _violations(lambda m: m == f"{DOMAIN}.tape_beam", lambda m, n: any(_hits(n, b) for b in banned))
    assert not v, v
    assert _imported(f"{DOMAIN}.tape_identify") == {f"{DOMAIN}.{m}" for m in ("tape_beam", "cohesive", "errors")}


def test_deck_writer_does_not_import_the_bending_deck_or_mock():
    """굽힘 덱(`deck.py`)이 B부에서 이 모듈을 부르므로 반대 방향이 있으면 순환이 된다."""
    mock = "ap_pkg_matfit.infrastructure.solvers.mock"
    v = _violations(lambda m: m in INFRA, lambda m, n: _hits(n, f"{LSDYNA}.deck") or _hits(n, mock))
    v += _violations(lambda m: _hits(m, mock), lambda m, n: any(_hits(n, b) for b in INFRA))
    assert not v, v


@pytest.mark.parametrize("module", IMPACT)
def test_impact_modules_import_only_what_they_need(module):
    assert _imported(f"{DOMAIN}.{module}") <= {f"{DOMAIN}.{m}" for m in IMPACT[module]}


def test_the_impact_rig_test_does_not_know_the_dupont_jig():
    """소형충격(`chit_*`)은 어느 층에서도 듀폰 지그를 모른다."""
    v = _violations(lambda m: m.rpartition(".")[2].startswith("chit_"), lambda m, n: ".dupont_" in n)
    assert not v, v


def test_the_other_directions_do_not_know_the_shear_jig():
    """전단(`dupont_shear_*`)은 노멀의 조각을 가져다 쓰고, 노멀·정적·소형충격은 전단을 모른다."""
    shear = f"{DOMAIN}.dupont_shear_"
    others = tuple(f"{DOMAIN}.{x}" for x in ("dupont_", "tape_", "chit_", "opening"))
    v = _violations(lambda m: m.startswith(others) and not m.startswith(shear), lambda m, n: n.startswith(shear))
    assert not v, v


def test_only_numpy_and_the_standard_library():
    allowed = {*sys.stdlib_module_names, "numpy", "ap_pkg_matfit"}
    v = _violations(lambda m: m in (*CORE, *INFRA) or _is_impact(m), lambda m, n: n.split(".")[0] not in allowed)
    assert not v, v
