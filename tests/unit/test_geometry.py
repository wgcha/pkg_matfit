import dataclasses

import pytest

from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, build_geometry

from conftest import make_pkg, make_setup


def test_three_point_jig_coordinates(small_pkg, setup3):
    g = build_geometry(small_pkg, setup3)
    jigs = {j.name: j for j in g.jigs}
    assert [j.name for j in g.jigs] == ["support_left", "support_right", "punch"]
    assert jigs["support_left"].center_x == pytest.approx(-5.0)
    assert jigs["support_right"].center_x == pytest.approx(5.0)
    assert jigs["support_left"].center_z == pytest.approx(-1.0)
    assert jigs["punch"].center_x == 0.0
    assert jigs["punch"].center_z == pytest.approx(0.5 + 0.01 + 1.0)
    assert jigs["punch"].role == "punch" and jigs["support_left"].role == "support"
    assert jigs["punch"].y_min == pytest.approx(-1.0) and jigs["punch"].y_max == pytest.approx(3.0)
    assert g.layer_z == pytest.approx((0.0, 0.2, 0.5))
    assert g.initial_gap_mm == 0.01
    assert g.flexure.span_mm == 10.0 and g.flexure.width_mm == 2.0
    assert g.flexure.thickness_mm == pytest.approx(0.5) and g.flexure.load_span_mm is None


def test_rear_reverses_layers():
    pkg = make_pkg(layers=(Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc", bonded_to_below=False)))
    g = build_geometry(pkg, make_setup("bending.3point@1", orientation="rear"))
    assert [la.name for la in g.layers] == ["emc", "die"]
    assert g.layer_z == pytest.approx((0.0, 0.3, 0.5))
    # 경계(emc|die)의 비접합 정보가 새 순서의 위층(die)으로 옮겨진다
    assert g.layers[1].bonded_to_below is False


def test_four_point_two_punches(small_pkg):
    g = build_geometry(small_pkg, make_setup("bending.4point@1"))
    punches = [j for j in g.jigs if j.role == "punch"]
    assert [p.name for p in punches] == ["punch_left", "punch_right"]
    assert [p.center_x for p in punches] == pytest.approx([-2.5, 2.5])
    assert all(p.center_z == pytest.approx(1.51) for p in punches)
    assert g.flexure.load_span_mm == 5.0


def test_impact_impactor(small_pkg):
    g = build_geometry(small_pkg, make_setup("impact.compact@1"))
    assert [j.name for j in g.jigs][-1] == "impactor"


@pytest.mark.parametrize("pkg_kw", [
    {"length_mm": 0.0},
    {"width_mm": -1.0},
    {"length_mm": 10.0},                       # span == length
    {"layers": ()},
    {"layers": (Layer("die", 0.0, "die"),)},
    {"layers": (Layer("die", 0.2, "Die.X"),)},
])
def test_invalid_dimensions(setup3, pkg_kw):
    with pytest.raises(MatfitError) as e:
        build_geometry(make_pkg(**pkg_kw), setup3)
    assert e.value.code == ErrorCode.INVALID_INPUT and e.value.issues


def test_invalid_four_point_load_span(small_pkg):
    s = make_setup("bending.4point@1")
    bad = dataclasses.replace(s, jig=dataclasses.replace(s.jig, load_span_mm=10.0))
    with pytest.raises(MatfitError) as e:
        build_geometry(small_pkg, bad)
    assert e.value.code == ErrorCode.INVALID_INPUT


def test_span_messages_are_korean(small_pkg, setup3):
    """화면에 그대로 나가는 형상 검사 문구에 영문 'span'이 없다(스팬)."""
    s4 = make_setup("bending.4point@1")
    for bad in (dataclasses.replace(setup3, jig=dataclasses.replace(setup3.jig, support_span_mm=1000.0)),
                dataclasses.replace(s4, jig=dataclasses.replace(s4.jig, load_span_mm=10.0))):
        with pytest.raises(MatfitError) as e:
            build_geometry(small_pkg, bad)
        msgs = [i.message for i in e.value.issues]
        assert any("스팬" in m for m in msgs) and not any("span" in m for m in msgs), msgs


def test_geometry_carries_jig_profile(small_pkg, setup3):
    g = build_geometry(small_pkg, setup3)
    assert g.jig is setup3.jig


@pytest.mark.parametrize("field", ["gap_tolerance_mm", "penetration_tolerance_mm", "symmetry_tolerance_mm"])
def test_negative_tolerance_invalid(small_pkg, setup3, field):
    bad = dataclasses.replace(setup3, jig=dataclasses.replace(setup3.jig, **{field: -1e-6}))
    with pytest.raises(MatfitError) as e:
        build_geometry(small_pkg, bad)
    assert e.value.code == ErrorCode.INVALID_INPUT
