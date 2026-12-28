"""[+ 시험]이 함께 만드는 처음 시편(application/first_specimens): 시험마다 무엇을, 언제 만들고, 무엇을 건드리지 않는가."""
from __future__ import annotations

from dataclasses import replace

import pytest

from ap_pkg_matfit.application.first_specimens import FIRST, add_test, first_specimens
from ap_pkg_matfit.domain.dupont_shear_geometry import suits
from ap_pkg_matfit.domain.geometry import PackageSpec, frame_package, package_test_issue, tape_package, validate_package
from ap_pkg_matfit.domain.material_cards import MaterialCardLink
from ap_pkg_matfit.domain.package_import import ImportedPackage
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from ap_pkg_matfit.domain.tape_frame import new_frame
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from tests.fixtures.make_project import make_project

MADE = {"bending": ("pkg_a",), "impact": ("pkg_a",), "tape": ("dcb", "enf"), "tape_impact": ("dupont",),
        "tape_shear": ("dupont_shear",), "compression": ("cyl",)}
TABS = [key for key, _label in TEST_KINDS.model_tabs()]


@pytest.fixture
def ps(tmp_path):
    return make_project(tmp_path).app().project_service


def _with(ps, *packages):
    """PKG·시편을 바꾼 매니페스트(저장하지 않는다)."""
    return replace(ps.load(), packages=packages, specimens=(), cases=(), material_cards=())


def _ids(packages) -> tuple[str, ...]:
    return tuple(p.package_id for p in packages)


def test_every_test_kind_names_a_known_specimen():
    assert set(MADE) == set(TABS)
    for kind in TEST_KINDS.all():
        assert kind.first_specimens and set(kind.first_specimens) <= set(FIRST), kind.test_id


@pytest.mark.parametrize("tab", TABS)
def test_an_empty_project_gets_a_specimen_the_test_can_use(ps, tab):
    m = _with(ps)
    made = first_specimens(m, tab)
    assert _ids(made) == MADE[tab]
    for p in made:
        assert not validate_package(p)
        assert any(package_test_issue(p, k.test_id) is None for k in TEST_KINDS.all(False) if k.model_tab == tab)
    if tab == "tape_shear":
        assert suits(made[0].frame)                                       # 창판이 지그 위로 나와 바로 쓸 수 있다
    assert first_specimens(replace(m, packages=made), tab) == ()          # 이미 있으면 만들지 않는다


@pytest.mark.parametrize("tab", TABS)
def test_adding_a_test_keeps_what_is_there(ps, tab):
    """PKG가 있는 프로젝트: 있는 PKG는 그대로, 시편을 쓰는 시험만 시편이 생긴다. 다시 불러도 늘지 않는다."""
    before = ps.load()
    made = add_test(ps, tab)
    after = ps.load()
    assert made == (() if tab in ("bending", "impact") else MADE[tab])
    assert after.packages[:len(before.packages)] == before.packages and _ids(after.packages[len(before.packages):]) == made
    assert tab in after.enabled_tests and (after.cases, after.specimens, after.baseline) == (
        before.cases, before.specimens, before.baseline)
    assert add_test(ps, tab) == () and ps.load() == after


def test_only_a_specimen_this_test_can_use_counts(ps):
    """다른 방향의 듀폰 시편이나 가져온 모델이 있어도 그 시험에 쓸 시편이 없으면 만든다."""
    normal, shear = frame_package("n", new_frame()), frame_package("s", replace(
        new_frame(), tape_a_mm=23.0, tape_b_mm=23.0, panel_shift_b_mm=5.0))
    assert _ids(first_specimens(_with(ps, normal), "tape_shear")) == ("dupont_shear",)
    assert _ids(first_specimens(_with(ps, shear), "tape_impact")) == ("dupont",)
    model = PackageSpec("real", 10.0, 10.0, (), "imported", imported=ImportedPackage("real.k", "0" * 64, (), ()))
    assert _ids(first_specimens(_with(ps, model), "bending")) == ("pkg_a",)            # 굽힘은 적층 PKG만 받는다
    assert first_specimens(_with(ps, model), "impact") == ()
    assert _ids(first_specimens(_with(ps, model), "compression")) == ("cyl",)
    enf = tape_package("mine", default_coupon("enf"))
    assert first_specimens(_with(ps, enf), "tape") == ()                                # 한 종류만 시험하는 프로젝트


def test_ids_and_material_names_stay_out_of_the_way(ps):
    """이미 쓰는 ID는 비키고, PKG나 재료카드가 쓰는 재료 이름과 겹치지 않는다. 같은 테이프로 만든 시편끼리는 이름이 같다."""
    pkg = ps.load().packages[0]
    pkg = replace(pkg, package_id="cyl", layers=(replace(pkg.layers[0], material="metal"),
                                                 replace(pkg.layers[1], material="tape")))
    m = replace(_with(ps, pkg), material_cards=(MaterialCardLink("arm", "c1", "0" * 64, "value", "elastic"),))
    (cyl,) = first_specimens(m, "compression")
    assert (cyl.package_id, cyl.compression.material) == ("cyl_2", "metal_2")
    dcb, enf = first_specimens(m, "tape")
    assert (dcb.tape.arm_material, dcb.tape.tape_material) == ("arm_2", "tape_2")
    assert (enf.tape.arm_material, enf.tape.tape_material) == ("arm_2", "tape_2")
    (frame,) = first_specimens(replace(m, packages=(pkg, dcb, enf)), "tape_impact")
    assert (frame.frame.tape_material, frame.frame.panel_material) == ("tape_2", "panel")


def test_a_broken_specimen_does_not_count(ps):
    """치수 정보가 없는 시편(손상된 파일)은 쓸 수 없으니 새로 만든다. 손상된 것은 그대로 둔다."""
    broken = replace(tape_package("dcb", default_coupon("dcb")), tape=None)
    assert _ids(first_specimens(_with(ps, broken), "tape")) == ("dcb_2", "enf")
