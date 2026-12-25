"""테이프 고속 전단 시험의 자료형: 시편의 창판이 벗어난 거리, 저장, 확정 해시(계약 stage30-tape-shear §3). 치수는 일반 예시값이다."""
from __future__ import annotations

import json
import math
from dataclasses import replace

import pytest

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.domain.chit_spec import IdPlan, package_geometry_hash
from ap_pkg_matfit.domain.dupont_shear_spec import (
    TapeShearMethod, TapeShearRecipe, default_shear_spec, tape_shear_hash,
)
from ap_pkg_matfit.domain.dupont_spec import TapeImpactMethod, default_spec, tape_impact_hash
from ap_pkg_matfit.domain.geometry import (
    FRAME_ONLY_MSG, PackageSpec, frame_package, mixed_plan_text, package_test_issue, tape_package,
)
from ap_pkg_matfit.domain.hashing import canonical_json, content_hash
from ap_pkg_matfit.domain.mesh import CheckResult
from ap_pkg_matfit.domain.rig import ForceChannelSpec, RigConfig, RigInterface
from ap_pkg_matfit.domain.tape_coupon import default_coupon
from ap_pkg_matfit.domain.tape_frame import new_frame, validate_frame

FRAME, SPEC = new_frame(), default_shear_spec()
SHEAR_FRAME = replace(FRAME, tape_a_mm=23.0, tape_b_mm=23.0, panel_shift_b_mm=5.0)
RIG = RigConfig("rig_a", "0" * 64, ((101, "fixed"), (102, "replace")),
                RigInterface("-x", 101, (0.0, 0.0, 0.0), ForceChannelSpec("section", 101)))
IDS = IdPlan(*(9_000_001,) * 7)


# ---------------------------------------------------------------- 시편: 창판이 벗어난 거리

def test_a_specimen_without_the_shift_is_stored_and_hashed_as_before():
    """값은 이 칸을 더하기 전 코드로 계산한 것이다."""
    pkg = frame_package("f", FRAME)
    assert package_geometry_hash(pkg) == "aaff6495691d3e6360e797208a7465f6ceefb359d9c1f5192292ce163f746e5e"
    assert content_hash(pkg) == "fd2b522c21da99d90883643d5cdfe02e3438ec849586bf8c447b9a6bafd1615f"
    assert canonical_json(frame_package("f", replace(FRAME, panel_shift_b_mm=0))) == canonical_json(pkg)


def test_the_shift_is_stored_and_changes_the_hash():
    pkg = frame_package("f", SHEAR_FRAME)
    data = json.loads(canonical_json(pkg))
    assert data["frame"]["panel_shift_b_mm"] == 5.0 and decode(PackageSpec, data) == pkg
    hashes = [package_geometry_hash(frame_package("f", replace(SHEAR_FRAME, panel_shift_b_mm=v))) for v in (0.0, 5.0, -5.0)]
    assert len(set(hashes)) == 3
    assert package_geometry_hash(frame_package("f", replace(SHEAR_FRAME, panel_shift_b_mm=5))) == hashes[1]


@pytest.mark.parametrize(("shift", "text"), [
    (6.0, None), (-6.0, None), (6.1, "밖으로 0.1 mm 나갑니다"), (-8.0, "8 mm 벗어나"), (math.nan, "수로 넣으세요"),
    ("5", "수로 넣으세요")])
def test_the_tape_stays_on_the_panel(shift, text):
    issues = validate_frame(replace(SHEAR_FRAME, panel_shift_b_mm=shift))
    assert [i.path for i in issues] == ([] if text is None else ["frame.panel_shift_b_mm"])
    assert text is None or text in issues[0].message


def test_the_shear_test_takes_dupont_frames_only():
    assert package_test_issue(frame_package("f", SHEAR_FRAME), "tape.shear@1") is None
    issue = package_test_issue(tape_package("d", default_coupon("dcb")), "tape.shear@1")
    assert issue is not None and issue.message == FRAME_ONLY_MSG
    assert mixed_plan_text(["tape.impact@1", "tape.shear@1", "tape.static@1"]) == ""


# ---------------------------------------------------------------- 시험 조건·확정본

def test_method_and_recipe_round_trip():
    capped = replace(SPEC, tip=replace(SPEC.tip, cap_radius_mm=50.0))
    method = TapeShearMethod("shear_a", RIG, capped, applies_to=("frame_a",))
    recipe = TapeShearRecipe(
        "shear_a--frame_a", "a" * 64, RIG, "f" * 64, True, False, (), (), frame_package("frame_a", SHEAR_FRAME), "p" * 64,
        capped, IDS, "m" * 64, (CheckResult("volume", True, 0.0, "≤ 1e-9", ""),), "d" * 64, "shear_a")
    for tp, obj in ((TapeShearMethod, method), (TapeShearRecipe, recipe)):
        assert decode(tp, json.loads(canonical_json(obj))) == obj
    assert method != TapeImpactMethod("shear_a", RIG, capped, applies_to=("frame_a",))          # 형으로 방향을 가른다


def test_the_hash_tells_the_two_directions_apart():
    args = (RIG, "f" * 64, "p" * 64)
    one = tape_shear_hash(*args, SPEC, IDS)
    others = [tape_impact_hash(*args, SPEC, IDS), tape_shear_hash(*args, default_spec(), IDS),
              tape_shear_hash(*args, replace(SPEC, tip=replace(SPEC.tip, cap_radius_mm=50.0)), IDS),
              tape_shear_hash(*args, SPEC, replace(IDS, node=1))]
    assert len({one, *others}) == 5
