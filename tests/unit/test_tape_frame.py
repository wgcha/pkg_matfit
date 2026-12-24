"""듀폰 프레임 시편: 치수·재료 이름, 저장하는 모양, 시편만 보는 검사(계약 stage28-tape-impact §2·§3·§5). 치수는 모두 일반 예시값이다."""
from __future__ import annotations

import dataclasses
import json
import math

import pytest

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.domain.errors import ErrorCode
from ap_pkg_matfit.domain.geometry import (
    Layer, PackageSpec, frame_package, is_tape, material_modes, package_height, tape_material_of, tape_package,
)
from ap_pkg_matfit.domain.hashing import canonical_json
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from ap_pkg_matfit.domain.tape_frame import FRAME_SIZES, TapeFrame, new_frame, validate_frame

FRAME = new_frame()
PKG = PackageSpec("pkg_a", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))


def frame(**kw) -> TapeFrame:
    return dataclasses.replace(FRAME, **kw)


# ---------------------------------------------------------------- 치수·재료 이름

def test_default_size_and_bonded_area():
    assert FRAME == TapeFrame(33.0, 33.0, 2.0, 0.2, 35.0, 35.0, 3.0, "tape", "panel")
    assert FRAME.area_mm2 == 248.0 and frame(tape_a_mm=23.0).area_mm2 == 208.0


def test_material_names_are_inherited_or_avoid_used_ones():
    assert (new_frame("psa_x", "plate").tape_material, new_frame("psa_x", "plate").panel_material) == ("psa_x", "plate")
    assert new_frame("psa_x", "plate", taken=("psa_x", "plate")) == new_frame("psa_x", "plate")
    assert new_frame(taken=("tape", "tape_2", "panel")) == frame(tape_material="tape_3", panel_material="panel_2")
    assert new_frame("panel").panel_material == "panel_2" and new_frame(None, "tape").tape_material == "tape_2"


# ---------------------------------------------------------------- 저장하는 모양

def test_stored_specimen_round_trip_and_derived_layers():
    pkg = frame_package("frame_a", frame(panel_b_mm=40.0))
    assert is_tape(pkg) and (pkg.length_mm, pkg.width_mm, package_height(pkg)) == (35.0, 40.0, 3.2)
    assert [(la.name, la.thickness_mm, la.material, la.material_model) for la in pkg.layers] == [
        ("panel", 3.0, "panel", "elastic"), ("tape", 0.2, "tape", "cohesive")]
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


# ---------------------------------------------------------------- 검사

ERRORS = [
    *[(frame(**{name: v}), name, f"{lo:g} ~ {hi:g} mm") for name, _label, lo, hi in FRAME_SIZES
      for v in (0.0, hi + 1.0, math.nan)],
    (frame(tape_width_mm=16.5), "tape_width_mm", "테두리 모양이 되지 않습니다"),
    (frame(tape_a_mm=4.0), "tape_width_mm", "바깥 치수 4 mm"),
    (frame(tape_width_mm=0.15), "tape_width_mm", "테이프 두께 0.2 mm보다 좁습니다"),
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
    for f in (FRAME, frame(tape_width_mm=16.4), frame(tape_width_mm=0.2), frame(tape_a_mm=35.0, tape_b_mm=35.0),
              frame(tape_thickness_mm=0.01)):
        assert validate_frame(f) == ()
