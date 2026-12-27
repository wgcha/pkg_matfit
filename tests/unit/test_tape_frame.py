"""듀폰 프레임 시편: 치수·재료 이름, 저장하는 모양, 시편만 보는 검사(계약 stage28-tape-impact §2·§3·§5). 치수는 모두 일반 예시값이다."""
from __future__ import annotations

import dataclasses
import json
import math

import pytest

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
from ap_pkg_matfit.domain.errors import ErrorCode
from ap_pkg_matfit.domain.geometry import (
    COMPRESSION_TESTS, FRAME_ONLY_MSG, FRAME_UNSUPPORTED_MSG, IMPORTED_UNSUPPORTED_MSG, MIXED_PLAN_MSG, TAPE_ONLY_MSG,
    TAPE_UNSUPPORTED_MSG, Layer, PackageSpec, frame_package, is_tape, material_modes, mixed_plan_text, package_height,
    package_test_issue, tape_material_of, tape_package, validate_package,
)
from ap_pkg_matfit.domain.hashing import canonical_json
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from ap_pkg_matfit.domain.tape_frame import FRAME_SIZES, TapeFrame, new_frame, validate_frame
from ap_pkg_matfit.domain.test_kinds import TAPE_STATIC, TEST_KINDS

FRAME = new_frame()
PKG = PackageSpec("pkg_a", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
IMPORTED = PackageSpec("pkg_i", 10.0, 10.0, (Layer("emc", 0.5, "emc"),), "imported")
IMPACT = "tape.impact@1"


def frame(**kw) -> TapeFrame:
    return dataclasses.replace(FRAME, **kw)


# ---------------------------------------------------------------- 치수·재료 이름

def test_default_size_and_bonded_area():
    assert FRAME == TapeFrame(33.0, 33.0, 2.0, 0.1, 35.0, 35.0, 3.0, "tape", "panel")
    assert FRAME.area_mm2 == 248.0 and frame(tape_a_mm=23.0).area_mm2 == 208.0


def test_material_names_are_inherited_or_avoid_used_ones():
    assert (new_frame("psa_x", "plate").tape_material, new_frame("psa_x", "plate").panel_material) == ("psa_x", "plate")
    assert new_frame("psa_x", "plate", taken=("psa_x", "plate")) == new_frame("psa_x", "plate")
    assert new_frame(taken=("tape", "tape_2", "panel")) == frame(tape_material="tape_3", panel_material="panel_2")
    assert new_frame("panel").panel_material == "panel_2" and new_frame(None, "tape").tape_material == "tape_2"


# ---------------------------------------------------------------- 저장하는 모양

def test_stored_specimen_round_trip_and_derived_layers():
    pkg = frame_package("frame_a", frame(panel_b_mm=40.0))
    assert is_tape(pkg) and (pkg.length_mm, pkg.width_mm, package_height(pkg)) == (35.0, 40.0, 3.1)
    assert [(la.name, la.thickness_mm, la.material, la.material_model) for la in pkg.layers] == [
        ("panel", 3.0, "panel", "elastic"), ("tape", 0.1, "tape", "cohesive")]
    assert material_modes(pkg) == (("panel", "elastic"), ("tape", "cohesive"))
    data = json.loads(canonical_json(pkg))
    assert decode(PackageSpec, data) == pkg
    data["length_mm"], data["layers"] = 1.0, []                         # 파생값은 파일에 뭐라 적혀 있어도 시편을 따른다
    assert decode(PackageSpec, data) == pkg


def test_the_tape_material_of_every_kind():
    assert tape_material_of(frame_package("f", frame(tape_material="psa_x"))) == "psa_x"
    assert tape_material_of(tape_package("d", default_coupon("dcb"))) == "tape"
    assert tape_material_of(PKG) is None


def test_other_specimens_are_stored_without_the_new_field():
    for pkg in (PKG, tape_package("d", default_coupon("dcb"))):
        assert "frame" not in json.loads(canonical_json(pkg))


# ---------------------------------------------------------------- 해시

def test_hash_follows_every_field_of_the_frame():
    base = package_geometry_hash(frame_package("f", FRAME))
    changed = [{name: 34.0} for name, *_ in FRAME_SIZES] + [{"tape_material": "psa_x"}, {"panel_material": "plate"},
                                                            {"panel_shift_b_mm": 0.5}]
    assert {k for c in changed for k in c} == {f.name for f in dataclasses.fields(TapeFrame)}       # 빠진 칸 없음
    hashes = [package_geometry_hash(frame_package("f", frame(**c))) for c in changed]
    assert len({base, *hashes}) == len(changed) + 1
    assert package_geometry_hash(frame_package("other_id", frame(tape_a_mm=33))) == base            # 정수와 실수는 같다


def test_coupon_hashes_did_not_move():
    """값은 듀폰 프레임을 더하기 전 코드로 계산한 것이다(PKG는 `test_tape_coupon`)."""
    assert [package_geometry_hash(tape_package("c", default_coupon(k))) for k in ("dcb", "enf")] == [
        "147fa0749484cf9fe95a35bc521229ec6a81d3ad83135ff844cac5c1d74231ef",
        "53f4ef8a51c0ec9d84ca25e8bc174f2c26a2e930d864b6a654615a73d782fe29"]


# ---------------------------------------------------------------- 시험과 시편의 짝

def test_which_tests_accept_which_specimen():
    """모든 시험(등록 전인 고속 시험 포함) × 다섯 종류. None = 쓸 수 있다."""
    dcb, enf, own = (*(tape_package(k, default_coupon(k)) for k in ("dcb", "enf")), frame_package("frame_a", FRAME))

    def row(test_id: str) -> list[str | None]:
        issues = [package_test_issue(p, test_id) for p in (PKG, IMPORTED, dcb, enf, own)]
        assert {(i.code, i.path) for i in issues if i is not None} <= {(ErrorCode.INVALID_INPUT, "package.kind")}
        return [None if i is None else i.message for i in issues]

    assert row(IMPACT) == [FRAME_ONLY_MSG] * 4 + [None]
    assert row(TAPE_STATIC.test_id) == [TAPE_ONLY_MSG, TAPE_ONLY_MSG, None, None, FRAME_UNSUPPORTED_MSG]
    others = [t for t in TEST_KINDS.ids() if not t.startswith("tape.") and t not in COMPRESSION_TESTS]   # 압축은 C1 짝 표
    assert len(others) >= 4
    for test_id in others:
        imported = None if test_id == "impact.chit@1" else IMPORTED_UNSUPPORTED_MSG
        assert row(test_id) == [None, imported, *[TAPE_UNSUPPORTED_MSG] * 3]


def test_the_two_tape_tests_share_a_plan_but_not_with_packages():
    assert mixed_plan_text([TAPE_STATIC.test_id, IMPACT]) == ""
    assert mixed_plan_text([IMPACT, "bending.3point@1"]) == MIXED_PLAN_MSG


# ---------------------------------------------------------------- 검사

def test_exactly_one_specimen_is_stored():
    pkg = frame_package("frame_a", FRAME)
    without = json.loads(canonical_json(pkg))
    del without["frame"]                                                # 이 칸을 모르는 예전 프로그램이 읽은 모양
    cases = [(pkg, []), (decode(PackageSpec, without), ["package.tape"]),
             (dataclasses.replace(pkg, tape=default_coupon("dcb")), ["package.frame"]),
             (dataclasses.replace(PKG, frame=FRAME), ["package.frame"]),
             (frame_package("Frame 1", FRAME), ["package.package_id"]),
             (frame_package("frame_a", frame(tape_material="PSA", panel_b_mm=32.0)),
              ["package.frame.tape_b_mm", "package.frame.tape_material"])]
    assert [[i.path for i in validate_package(p)] for p, _paths in cases] == [paths for _p, paths in cases]
    assert "치수와 재료가 없습니다" in validate_package(cases[1][0])[0].message


ERRORS = [
    *[(frame(**{name: v}), name, f"{lo:g} ~ {hi:g} mm") for name, _label, lo, hi in FRAME_SIZES
      for v in (0.0, hi + 1.0, math.nan)],
    (frame(tape_width_mm=16.5), "tape_width_mm", "테두리 모양이 되지 않습니다"),
    (frame(tape_a_mm=4.0), "tape_width_mm", "바깥 치수 4 mm"),
    (frame(tape_width_mm=0.15, tape_thickness_mm=0.2), "tape_width_mm", "테이프 두께 0.2 mm보다 좁습니다"),
    (frame(tape_a_mm=35.1), "tape_a_mm", "테이프가 창판 밖으로 나갑니다"),
    (frame(panel_b_mm=32.0), "tape_b_mm", "테이프가 창판 밖으로 나갑니다"),
    (frame(panel_material="tape"), "tape_material", "테이프와 창판의 재료 이름이 같습니다"),
]


@pytest.mark.parametrize(("f", "field", "text"), ERRORS)
def test_each_error_names_the_field(f, field, text):
    (issue,) = validate_frame(f, "package.frame")
    assert (issue.code, issue.path, issue.severity) == (ErrorCode.INVALID_INPUT, f"package.frame.{field}", "error")
    assert text in issue.message


def test_the_limits_themselves_are_allowed():
    for f in (FRAME, frame(tape_width_mm=16.4), frame(tape_width_mm=0.1), frame(tape_a_mm=35.0, tape_b_mm=35.0),
              frame(tape_thickness_mm=0.01)):
        assert validate_frame(f) == ()


def test_a_tape_pushed_off_the_panel_by_the_shift_can_also_be_made_smaller():
    (issue,) = validate_frame(frame(tape_a_mm=23.0, tape_b_mm=30.0, panel_shift_b_mm=5.0), "package.frame")
    assert issue.path == "package.frame.panel_shift_b_mm"
    assert "벗어난 거리를 2.5 mm 이하로, 또는 테이프 세로를 25 mm 이하로 줄이거나 창판 세로를 키우세요" in issue.message
