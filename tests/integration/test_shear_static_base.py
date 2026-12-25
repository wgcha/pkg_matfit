"""듀폰 지그의 속도 단계가 받는 확정값(계약 stage30-tape-shear §7): 그 시험의 정적 값이 없으면 맞추지 않은 재료 표의 값으로 고정된다고
알리는가. DCB만 맞춘 정적 단계를 전단이, ENF만 맞춘 정적 단계를 노멀이 받는 때다. 재료·치수는 일반 예시값이다."""
from __future__ import annotations

from dataclasses import replace

import pytest

from ap_pkg_matfit.application.tape_recipes import TAPE_LINK
from ap_pkg_matfit.domain.curves import AxisKind
from ap_pkg_matfit.domain.geometry import tape_package
from ap_pkg_matfit.domain.specimens import Specimen
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from ap_pkg_matfit.domain.test_kinds import TAPE_IMPACT, TAPE_SHEAR, TAPE_STATIC
from tests.fixtures import tape_static as static
from tests.fixtures.shear_flow import make_flow_project, register
from tests.fixtures.tape_impact import tape_impact_registered, write_impact_recipe
from tests.fixtures.tape_shear import BASELINE, NORMAL_KEYS, NORMAL_RATES, SHEAR_KEYS, SHEAR_RATES, stage, tape_shear_registered

DCB = stage(TAPE_STATIC, "static", ["dcb_1"], NORMAL_KEYS, lock="v")
ENF = stage(TAPE_STATIC, "static", ["enf_1"], SHEAR_KEYS, lock="v")
BOTH = stage(TAPE_STATIC, "static", ["dcb_1", "enf_1"], (*NORMAL_KEYS, *SHEAR_KEYS), lock="v")


@pytest.fixture(scope="module")
def told(tmp_path_factory):  # noqa: ANN001, ANN201
    """정적 단계 하나와 그 확정값을 받는 고속 단계 하나의 계획 → `lock_from`에 붙은 경고."""
    with tape_impact_registered(), tape_shear_registered():
        fx, app = make_flow_project(tmp_path_factory.mktemp("base"), enf=True)
        ps, svc = app.project_service, app.recipe_links.service(TAPE_LINK.kind)
        m = ps.load()
        ps.save(replace(m, packages=(*m.packages, tape_package("dcb", default_coupon("dcb"))),
                        specimens=(*m.specimens, Specimen("spec_dcb", "dcb"))))
        svc.save_method(replace(svc.method("tape_std"), applies_to=("enf", "dcb")))
        ps.add_case(svc.case_for_condition("tape_std", "dcb_1", "spec_dcb"), join_stages=False)
        assert [r.error for r in app.recipe_links.confirm_combos(TAPE_LINK.kind, "tape_std", ("enf", "dcb"))] == [None, None]
        register(app, "dcb_1", *static.measured("dcb", 6.0, {k: BASELINE[k] for k in NORMAL_KEYS}), 7, AxisKind.DISPLACEMENT)

        def compile_(first: str, kind, cases, keys):  # noqa: ANN001, ANN202
            text = write_impact_recipe(fx.root, [first, stage(kind, "high", cases, keys, lock_from="static.v")], package="shear_a")
            return [w.message for w in app.run_service.compile_plan(text)[2] if w.path == "stages[1].lock_from"]
        yield compile_


@pytest.mark.parametrize(("first", "kind", "cases", "keys", "words"), [
    (DCB, TAPE_SHEAR, ["shear_2"], SHEAR_RATES, ("전단 강도 9", "파괴에너지 II 0.9", "ENF 시편 케이스")),
    (ENF, TAPE_IMPACT, ["imp_3"], NORMAL_RATES, ("수직 강도 3", "파괴에너지 I 0.15", "DCB 시편 케이스")),
], ids=["shear_on_dcb", "normal_on_enf"])
def test_a_static_base_without_the_values_is_told(told, first, kind, cases, keys, words):
    (text,) = told(first, kind, cases, keys)
    assert all(w in text for w in words) and "맞추지 않은 재료 표의 값" in text


@pytest.mark.parametrize(("first", "kind", "cases", "keys"), [
    (ENF, TAPE_SHEAR, ["shear_2"], SHEAR_RATES), (DCB, TAPE_IMPACT, ["imp_3"], NORMAL_RATES),
    (BOTH, TAPE_SHEAR, ["shear_2"], SHEAR_RATES), (BOTH, TAPE_IMPACT, ["imp_3"], NORMAL_RATES)])
def test_a_static_base_with_the_values_is_quiet(told, first, kind, cases, keys):
    assert told(first, kind, cases, keys) == []


def test_only_the_missing_value_is_named(told):
    (text,) = told(stage(TAPE_STATIC, "static", ["enf_1"], SHEAR_KEYS[:1], lock="v"), TAPE_SHEAR, ["shear_2"], SHEAR_RATES)
    assert "파괴에너지 II" in text and "전단 강도" not in text
