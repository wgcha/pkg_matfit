"""테이프 시편을 프로젝트에 저장하는 모양(계약 stage27b-coupon-tab §1·§3·§4). 치수는 모두 일반 예시값이다."""
from __future__ import annotations

import dataclasses
import json
import math

import pytest

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.domain.chit_geometry import DEFAULT_ELASTIC
from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import (
    COMPRESSION_TESTS, IMPORTED_TESTS, IMPORTED_UNSUPPORTED_MSG, TAPE_TESTS, TAPE_UNSUPPORTED_MSG, Block, Layer, PackageSpec, build_geometry,
    is_imported, is_layered, is_tape, material_modes, package_height, package_test_issue, setup_warnings, tape_package,
    validate_package, validate_setup,
)
from ap_pkg_matfit.domain.hashing import canonical_json
from ap_pkg_matfit.domain.knowledge.stack import center_stack, stack_roles
from ap_pkg_matfit.domain.tape_coupon import (
    ARM_DEFAULTS, COUPON_SIZES, TapeCoupon, coupon_issues, default_coupon, new_coupon,
)
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS

DCB, ENF = default_coupon("dcb"), default_coupon("enf")
LAYERED = PackageSpec("pkg_a", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
BLOCKED = PackageSpec("pkg_b", 14.0, 2.0, (Layer("sub", 0.2, "sub"), Layer("emc", 0.3, "emc", block=1)),
                      blocks=(Block("base", 14.0, 2.0), Block("top", 5.0, 2.0, 0)))
IMPORTED = PackageSpec("pkg_i", 10.0, 10.0, (Layer("emc", 0.5, "emc"),), "imported")


def coupon(**kw) -> TapeCoupon:
    return dataclasses.replace(DCB, **kw)


# ---------------------------------------------------------------- 저장·복원

@pytest.mark.parametrize("c", [DCB, ENF, coupon(arm_material="plate", tape_material="tape_2", width_mm=20.0)])
def test_round_trip(c):
    pkg = tape_package("dcb", c)
    data = json.loads(canonical_json(pkg))
    assert decode(PackageSpec, data) == pkg and pkg.tape == c
    assert canonical_json(decode(PackageSpec, data)) == canonical_json(pkg)


def test_layers_and_size_always_come_from_the_coupon():
    pkg = tape_package("dcb", DCB)
    assert (pkg.kind, pkg.length_mm, pkg.width_mm, package_height(pkg)) == ("tape", 150.0, 25.0, 6.2)
    assert [(la.name, la.thickness_mm, la.material, la.material_model) for la in pkg.layers] == [
        ("arm_lower", 3.0, "arm", "elastic"), ("tape", 0.2, "tape", "cohesive"), ("arm_upper", 3.0, "arm", "elastic")]
    data = json.loads(canonical_json(pkg))
    data["length_mm"], data["width_mm"] = 1.0, 2.0
    data["layers"] = [{**data["layers"][0], "thickness_mm": 9.0, "material": "other"}]
    assert decode(PackageSpec, data) == pkg
    assert dataclasses.replace(pkg, tape=ENF).length_mm == 120.0


def test_packages_are_stored_without_the_new_field():
    """기존 PKG의 저장 바이트가 그대로인지: 새 칸이 없고 예전 칸 이름 그대로다."""
    for pkg, extra in ((LAYERED, set()), (BLOCKED, {"blocks"}), (IMPORTED, set())):
        assert set(json.loads(canonical_json(pkg))) == {
            "package_id", "length_mm", "width_mm", "layers", "kind", "imported"} | extra


# ---------------------------------------------------------------- 해시

def test_hash_follows_every_field_of_the_coupon():
    base = package_geometry_hash(tape_package("dcb", DCB))
    changed = [{f: 21.0} for f, _label in COUPON_SIZES] + [{"kind": "enf"}, {"arm_material": "plate"},
                                                           {"tape_material": "tape_2"}]
    assert {k for c in changed for k in c} == {f.name for f in dataclasses.fields(TapeCoupon)}      # 빠진 칸 없음
    hashes = [package_geometry_hash(tape_package("dcb", coupon(**c))) for c in changed]
    assert len({base, *hashes}) == len(changed) + 1
    assert package_geometry_hash(tape_package("dcb", coupon(length_mm=150))) == base                # 정수와 실수는 같다
    assert package_geometry_hash(tape_package("other_id", DCB)) == base


def test_existing_package_hashes_did_not_move():
    """값은 이 기능을 더하기 전 코드로 계산한 것이다."""
    assert package_geometry_hash(LAYERED) == "669f24b3260df113acb932a48bf51ead0433178a8381b0a61f37bb6c2f5558f7"
    assert package_geometry_hash(BLOCKED) == "cc1ec60ceec945c164335912ddd29cb0c1a6cfba98f3c8ccb194530c8339d6b9"


# ---------------------------------------------------------------- 검사

ERRORS = [
    *[(coupon(**{f: v}), f, s) for f, _label in COUPON_SIZES for v, s in ((0.0, "0 mm"), (math.nan, "nan"), (-1.0, "-1 mm"))],
    (coupon(crack_length_mm=150.0), "crack_length_mm", "150 mm"),
    (coupon(crack_length_mm=151.0), "crack_length_mm", "151 mm"),
    (coupon(tape_material="arm"), "tape_material", "'arm'"),
    (coupon(kind="frame"), "kind", "dcb, enf"),
    (coupon(arm_material="Al 5"), "arm_material", "'Al 5'"),
    (coupon(tape_material=""), "tape_material", "''"),
]


@pytest.mark.parametrize(("c", "field", "text"), ERRORS)
def test_each_error_names_the_field(c, field, text):
    issues = validate_package(tape_package("dcb", c))
    assert [(i.code, i.path, i.severity) for i in issues] == [(ErrorCode.INVALID_INPUT, f"package.tape.{field}", "error")]
    assert text in issues[0].message


def test_short_bonded_length_is_only_a_warning():
    c = coupon(crack_length_mm=135.0)
    assert validate_package(tape_package("dcb", c)) == ()
    (warning,) = coupon_issues(c)
    assert (warning.severity, warning.path) == ("warning", "coupon.crack_length_mm") and "15 mm" in warning.message
    assert coupon_issues(coupon(crack_length_mm=130.0)) == ()


def test_structure_errors():
    pkg = tape_package("dcb", DCB)
    bad = [(dataclasses.replace(pkg, tape=None), "package.tape"),
           (dataclasses.replace(pkg, package_id="DCB 1"), "package.package_id"),
           (dataclasses.replace(pkg, blocks=BLOCKED.blocks), "package.blocks"),
           (dataclasses.replace(LAYERED, tape=DCB), "package.tape")]
    for p, path in bad:
        assert [i.path for i in validate_package(p)] == [path]


def test_package_layers_still_refuse_the_cohesive_model():
    pkg = dataclasses.replace(LAYERED, layers=(LAYERED.layers[0], Layer("tape", 0.1, "tape", material_model="cohesive")))
    assert [i.path for i in validate_package(pkg)] == ["package.layers[1].material_model"]
    with pytest.raises(MatfitError):
        material_modes(pkg)
    assert material_modes(tape_package("dcb", DCB)) == (("arm", "elastic"), ("tape", "cohesive"))


# ---------------------------------------------------------------- 새 시편

def test_new_coupon_names_and_copies():
    assert new_coupon("dcb") == DCB and new_coupon("enf") == ENF
    assert new_coupon("dcb", taken=("tape", "tape_2")) == coupon(tape_material="tape_3")
    assert new_coupon("dcb", taken=("arm",)).arm_material == "arm_2"
    like = coupon(width_mm=20.0, arm_thickness_mm=2.0, tape_thickness_mm=0.1, arm_material="plate", tape_material="psa_x")
    enf = new_coupon("enf", like, taken=("plate", "psa_x"))              # 같은 테이프로 이어 만들 때는 이름을 바꾸지 않는다
    assert enf == dataclasses.replace(like, kind="enf", length_mm=120.0, crack_length_mm=45.0)


def test_arm_defaults_are_the_aluminum_used_by_the_impact_fixture():
    assert ARM_DEFAULTS == {"rho": DEFAULT_ELASTIC.rho, "nu": DEFAULT_ELASTIC.nu, "static_e": DEFAULT_ELASTIC.e_mpa}


# ---------------------------------------------------------------- 시험과 시편의 짝

def test_which_tests_accept_which_package():
    """PKG를 쓰는 모든 시험 × 네 종류. 가져온 모델의 문구는 글자까지 그대로다(테이프 시험은 `test_tape_static_kind`).
    가져온 모델은 CHIT와 압축 두 방식이 받는다(단계 29 C4, 계약 stage29-compression §8)."""
    assert IMPORTED_UNSUPPORTED_MSG == (
        "가져온 상세 모델은 CHIT 충격과 압축 시험(준정적·충격)에서 씁니다 — 굽힘·소형 충격에는 파라미터 적층 PKG를 "
        "쓰세요(지지·압자가 닿는 면과 스팬을 정할 수 없습니다)")
    assert IMPORTED_TESTS == ("impact.chit@1", *COMPRESSION_TESTS)
    assert [package_test_issue(IMPORTED, t) for t in COMPRESSION_TESTS] == [None, None]
    tests = [t for t in TEST_KINDS.ids() if t not in TAPE_TESTS and t not in COMPRESSION_TESTS]   # 압축은 적층 PKG를 받지 않는다(C1 짝 표)
    assert len(tests) >= 4
    tape = tape_package("dcb", DCB)
    for test_id in tests:
        got = {p.package_id: package_test_issue(p, test_id) for p in (LAYERED, BLOCKED, IMPORTED, tape)}
        assert got["pkg_a"] is None and got["pkg_b"] is None
        assert (got["pkg_i"].message if got["pkg_i"] else None) == (
            None if test_id == "impact.chit@1" else IMPORTED_UNSUPPORTED_MSG)
        for issue in (got["pkg_i"], got["dcb"]):
            assert issue is None or (issue.code, issue.path) == (ErrorCode.INVALID_INPUT, "package.kind")
        assert got["dcb"].message == TAPE_UNSUPPORTED_MSG


def test_kind_predicates():
    tape = tape_package("enf", ENF)
    assert [(is_layered(p), is_imported(p), is_tape(p)) for p in (LAYERED, BLOCKED, IMPORTED, tape)] == [
        (True, False, False), (True, False, False), (False, True, False), (False, False, True)]


def test_bending_geometry_refuses_a_coupon(setup3):
    tape = tape_package("dcb", DCB)
    for pkg, msg in ((tape, TAPE_UNSUPPORTED_MSG), (IMPORTED, IMPORTED_UNSUPPORTED_MSG)):
        with pytest.raises(MatfitError) as e:
            build_geometry(pkg, setup3)
        assert e.value.message == msg and e.value.issues[0].path == "package.kind"
        assert validate_setup(pkg, setup3) == [] and setup_warnings(pkg, setup3) == []


def test_a_coupon_has_no_package_stack_roles():
    """판을 기판·몰드로 추측하지 않게 층 위치를 모르는 것으로 둔다."""
    tape = tape_package("dcb", DCB)
    assert center_stack(tape) is None and stack_roles(tape) == {}
    assert center_stack(LAYERED) is not None
