"""테이프 정적 시험의 규칙(계약 stage27c-tape-tab §2·§3.1): 시험과 시편의 짝, 시험 종류 설명서, 시험 플러그인의 케이스 검사, 시편 없이
보는 지그 검사, 확정 해시에 드는 값. 치수는 모두 일반 예시값이다."""
from __future__ import annotations

from dataclasses import replace

import pytest

from ap_pkg_matfit.application.recipe_links import RECIPE_LINKS, RecipeLink, link_for
from ap_pkg_matfit.application.tape_recipes import TAPE_LINK, tape_recipe_hash, used_jig
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import (
    IMPORTED_UNSUPPORTED_MSG, TAPE_TESTS, TAPE_UNSUPPORTED_MSG, Layer, PackageSpec, package_test_issue, tape_package,
)
from ap_pkg_matfit.domain.specimens import CaseSpec, ImpactorSpec
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from ap_pkg_matfit.domain.tape_static import (
    DcbJig, EnfJig, TapeMeshSpec, TapeStaticJig, jig_issues, validate_assembly,
)
from ap_pkg_matfit.domain.test_kinds import (
    BUILTIN_TEST_KINDS, COMPRESSION_IMPACT, COMPRESSION_STATIC, TAPE_IMPACT, TAPE_SHEAR, TAPE_STATIC, TEST_KINDS,
)
from ap_pkg_matfit.plugins.test_types.tape_static import TapeStatic

PKG = PackageSpec("pkg_a", 14.0, 2.0, (Layer("die", 0.2, "die"),))
IMPORTED = PackageSpec("pkg_i", 14.0, 14.0, (Layer("die", 0.2, "die"),), "imported")
DCB, ENF = tape_package("dcb", default_coupon("dcb")), tape_package("enf", default_coupon("enf"))
JIG = TapeStaticJig()
OTHERS = BUILTIN_TEST_KINDS[:-5]            # 굽힘·충격 시험(뒤 다섯은 테이프 셋·압축 둘)
LINKED = CaseSpec("dcb_1", "spec_dcb", TAPE_STATIC.test_id, TAPE_STATIC.default_jig, "front", None, "fit",
                  TAPE_STATIC.load_defaults, test_recipe_id="tape_std--dcb", test_recipe_hash="a" * 64)


# ---------------------------------------------------------------- 시험과 시편의 짝

def test_coupons_and_tape_tests_only_go_together():
    assert TAPE_TESTS == (TAPE_STATIC.test_id, TAPE_IMPACT.test_id, TAPE_SHEAR.test_id)
    for coupon in (DCB, ENF):
        assert package_test_issue(coupon, TAPE_STATIC.test_id) is None
        for k in OTHERS:
            issue = package_test_issue(coupon, k.test_id)
            assert (issue.path, issue.message) == ("package.kind", TAPE_UNSUPPORTED_MSG)
    for pkg in (PKG, IMPORTED):
        issue = package_test_issue(pkg, TAPE_STATIC.test_id)
        assert (issue.code, issue.path) == (ErrorCode.INVALID_INPUT, "package.kind")
        assert issue.message == "PKG는 이 시험에 쓸 수 없습니다 — 테이프 시편(DCB·ENF)을 고르세요"


def test_packages_keep_their_rules_on_the_other_tests():
    assert [package_test_issue(PKG, k.test_id) for k in OTHERS] == [None] * 4
    assert {k.test_id: getattr(package_test_issue(IMPORTED, k.test_id), "message", None) for k in OTHERS} == {
        "bending.3point@1": IMPORTED_UNSUPPORTED_MSG, "bending.4point@1": IMPORTED_UNSUPPORTED_MSG,
        "impact.compact@1": IMPORTED_UNSUPPORTED_MSG, "impact.chit@1": None}


# ---------------------------------------------------------------- 등록

def test_the_tape_test_is_registered_after_the_others():
    """목록과 메뉴의 순서가 그대로이게 맨 끝에 온다. 단계에서 고르는 기본 시험(첫 시험)도 그대로다."""
    assert BUILTIN_TEST_KINDS == (*OTHERS, TAPE_STATIC, TAPE_IMPACT, TAPE_SHEAR, COMPRESSION_STATIC, COMPRESSION_IMPACT)
    assert RECIPE_LINKS.kinds() == ("bend", "rig", "tape", "tape_impact", "tape_shear", "compression")
    assert link_for(LINKED) is TAPE_LINK
    assert TEST_KINDS.resolve("tape.other@1") is TAPE_STATIC and TEST_KINDS.resolve("zzz@1") is OTHERS[0]


def test_the_new_hooks_change_nothing_for_the_other_links():
    for link in RECIPE_LINKS.all()[:-4]:            # 굽힘·CHIT(뒤 넷은 테이프 셋·압축)
        assert (link.noun, link.by_materials, link.rank_group(object())) == ("PKG", False, "")
        assert link.auto_load(None, None, LINKED, 1.0) is None and type(link).auto_load is RecipeLink.auto_load
    assert {k.data_note for k in OTHERS} == {""}


def test_links_say_how_a_new_case_is_named():
    """방법 화면 [하중 추가]의 새 케이스 ID 짓는 법은 연결 속성(`new_case_id`)이 정한다(화면은 연결 종류 이름을 나열하지 않는다)."""
    assert {k: RECIPE_LINKS.require(k).new_case_id for k in RECIPE_LINKS.kinds()} == {
        "bend": "", "rig": "", "tape": "condition_target", "tape_impact": "target", "tape_shear": "target",
        "compression": "target_tag"}
    # 짧은 새 ID(QA 6): 압축만 처음 레시피 ID와 방식 기호를 정한다. 다른 시험은 지금 규칙("<kind>_std", 기호 없음)
    assert {k: RECIPE_LINKS.require(k).new_method_id for k in RECIPE_LINKS.kinds()} == {
        "bend": "", "rig": "", "tape": "", "tape_impact": "", "tape_shear": "", "compression": "comp_std"}
    assert {k.test_id: k.case_tag for k in TEST_KINDS.all() if k.case_tag} == {
        "compression.static@1": "s", "compression.impact@1": "i"}


def test_the_kind_describes_a_static_displacement_test():
    k = TAPE_STATIC
    assert (k.family, k.x_axis, k.rate, k.model_tab, k.input_panel, k.recipe_link) == (
        "tape", "displacement", "static", "tape", "tape", "tape")
    assert k.fit_keys == (("coh_t0", "coh_g1c", "coh_s0", "coh_g2c"), ()) and k.mass_scaling
    assert "시편 전체 폭 값" in k.data_note and "벌어진 거리(DCB)" in k.data_note and "누른 거리(ENF)" in k.data_note


# ---------------------------------------------------------------- 시험 플러그인

def test_a_linked_case_sets_up_a_pushed_test():
    test = TapeStatic()
    assert test.kind is TAPE_STATIC and test.test_ref == TAPE_STATIC.test_id and test.validate(LINKED) == ()
    s = test.setup(LINKED)
    assert (s.load.velocity_mm_s, s.load.end_time_s, s.jig.initial_gap_mm, s.flexure) == (100.0, 0.03, 0.0, None)
    assert [c.name for c in s.output_request.channels] == ["punch_force", "punch_displacement"]
    p = test.profile(LINKED)
    assert (p.curve, p.metrics) == ("force_displacement", ("stiffness", "max_load", "absorbed_energy"))


@pytest.mark.parametrize(("change", "path", "text"), [
    ({"test_recipe_id": None, "test_recipe_hash": None}, "test_recipe_id", "[시험 레시피 확정]"),
    ({"test_recipe_hash": None}, "test_recipe_id", "[시험 레시피 확정]"),
    ({"jig_overrides": (("support_span_mm", 80.0),)}, "jig_overrides", "시험 레시피에서 고치세요"),
    ({"impactor": ImpactorSpec("rigid")}, "impactor", "충격체를 쓸 수 없습니다"),
    ({"friction_static": 0.2}, "friction", "케이스에서만"),
    ({"load": (("end_time", 0.03),)}, "load.velocity", "누락"),
])
def test_values_that_belong_to_the_recipe_are_refused_on_a_case(change, path, text):
    issues = TapeStatic().validate(replace(LINKED, **change))
    assert any(i.path == path and text in i.message for i in issues), issues
    with pytest.raises(MatfitError):
        TapeStatic().setup(replace(LINKED, **change))


# ---------------------------------------------------------------- 지그 검사와 해시

@pytest.mark.parametrize(("jig", "paths"), [
    (JIG, []),
    (replace(JIG, mesh=TapeMeshSpec(0.0, 2.0, 9)), ["jig.mesh.size_x_mm", "jig.mesh.arm_elements"]),
    (replace(JIG, dcb=DcbJig("glue", 20.0, 12.0, 13.0)), ["jig.dcb.load_mode", "jig.dcb.pin_height_mm"]),
    (replace(JIG, enf=EnfJig(span_mm=10.0)), ["jig.enf.support_radius_mm"]),
    (replace(JIG, enf=EnfJig(specimen_offset_mm=float("nan"))), ["jig.enf.specimen_offset_mm"]),
    (replace(JIG, crack_friction=-0.1), ["jig.crack_friction"]),
])
def test_jig_values_are_checked_without_a_coupon(jig, paths):
    issues = jig_issues(jig)
    assert [i.path for i in issues] == paths
    seen = {i for c in ("dcb", "enf") for i in validate_assembly(default_coupon(c), jig)}
    assert set(issues) <= seen                           # 같은 글을 시편과 함께 볼 때도 낸다


def test_the_hash_only_holds_what_the_coupon_uses():
    span, block = replace(JIG, enf=EnfJig(span_mm=90.0)), replace(JIG, dcb=DcbJig(block_height_mm=14.0))
    rub, fine = replace(JIG, crack_friction=0.2), replace(JIG, mesh=TapeMeshSpec(size_x_mm=0.5))

    def changed(kind: str) -> list[bool]:
        base = tape_recipe_hash("p" * 64, kind, JIG)
        return [tape_recipe_hash("p" * 64, kind, j) != base for j in (span, block, rub, fine)]

    assert changed("dcb") == [False, True, False, True] and changed("enf") == [True, False, True, True]
    assert used_jig("dcb", span) == JIG and used_jig("enf", span) == span and used_jig("enf", block) == JIG
    as_int = replace(JIG, enf=EnfJig(span_mm=100), friction_static=0.1, friction_dynamic=0.1)
    as_float = replace(JIG, friction_static=0.1)
    assert tape_recipe_hash("p" * 64, "enf", as_int) == tape_recipe_hash("p" * 64, "enf", as_float)
    assert tape_recipe_hash("q" * 64, "dcb", JIG) != tape_recipe_hash("p" * 64, "dcb", JIG)
