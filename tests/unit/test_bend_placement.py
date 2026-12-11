"""3점굽힘 안착 조건: 굽힘선 방향(along_width/along_length)·스팬 좌우 이동."""
import dataclasses

import pytest

from ap_pkg_matfit.domain.errors import MatfitError
from ap_pkg_matfit.domain.geometry import build_geometry
from ap_pkg_matfit.domain.hashing import canonical_json
from ap_pkg_matfit.domain.mesh import mesh_hexa
from ap_pkg_matfit.plugins.test_types.four_point import FourPointBending
from ap_pkg_matfit.plugins.test_types.three_point import ThreePointBending

from conftest import make_case, make_pkg


def _setup(**kw):
    return ThreePointBending().setup(dataclasses.replace(make_case("bending.3point@1"), **kw))


def test_defaults_do_not_change_saved_json_or_hash():
    c = make_case("bending.3point@1")
    raw = canonical_json(c)
    assert b"bend_line" not in raw and b"span_offset_mm" not in raw
    s = canonical_json(ThreePointBending().setup(c))
    assert b"bend_line" not in s and b"span_offset_mm" not in s
    moved = canonical_json(dataclasses.replace(c, span_offset_mm=1.0))
    assert b"span_offset_mm" in moved


def test_span_offset_moves_all_jigs_and_mesh_checks_pass(small_spec):
    g = build_geometry(make_pkg(), _setup(span_offset_mm=1.5))
    x = {j.name: j.center_x for j in g.jigs}
    assert x == pytest.approx({"support_left": -3.5, "support_right": 6.5, "punch": 1.5})
    m = mesh_hexa(g, small_spec)
    assert m.ok, [c for c in m.checks if not c.passed]


def test_bend_line_along_length_swaps_span_direction():
    pkg = make_pkg(length_mm=14.0, width_mm=12.0)
    g = build_geometry(pkg, _setup(bend_line="along_length"))
    assert (g.length_mm, g.width_mm) == (12.0, 14.0)
    assert g.flexure.width_mm == 14.0 and g.bend_line == "along_length"


def test_offset_too_large_or_bad_values_rejected():
    with pytest.raises(MatfitError) as e:
        build_geometry(make_pkg(), _setup(span_offset_mm=2.0))          # (14 - 10)/2 = 2 → 지그가 끝에 닿는다
    assert any(i.path == "setup.span_offset_mm" for i in e.value.issues)
    with pytest.raises(MatfitError):
        _setup(bend_line="diagonal")
    with pytest.raises(MatfitError):
        _setup(span_offset_mm=float("nan"))
    with pytest.raises(MatfitError):                                    # 폭 2 mm 방향으로는 span 10을 못 놓는다
        build_geometry(make_pkg(), _setup(bend_line="along_length"))


def test_other_tests_reject_placement():
    c = dataclasses.replace(make_case("bending.4point@1"), span_offset_mm=1.0)
    assert any(i.path == "bend_line" for i in FourPointBending().validate(c))
