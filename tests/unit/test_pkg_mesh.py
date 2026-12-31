"""패키지 메쉬 크기(계약 pkg-mesh-size): 값 검사, 메쉬 설정에 얹기, 고치지 않으면 저장·해시 불변, 요소 수 어림 = 실제 메쉬,
굽힘강성 손실 어림, 화면 글. 치수는 모두 예시 값이다."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest
from test_overmold import om, two_dies
from test_pkg_blocks import pkg2, pkg3, setup

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.application.bend_recipes import BendMethod, BendMethodCondition, case_from_condition
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec, build_geometry
from ap_pkg_matfit.domain.hashing import canonical_json, content_hash
from ap_pkg_matfit.domain.mesh import MeshSpec, mesh_hexa
from ap_pkg_matfit.domain.pkg_mesh import DEFAULT_PKG_MESH, PkgMesh, own_values, pkg_mesh_issues, resolve_mesh
from ap_pkg_matfit.domain.pkg_mesh_estimate import check_bend_size, estimate_package
from ap_pkg_matfit.domain.specimens import CaseSpec
from ap_pkg_matfit.domain.test_kinds import TEST_KINDS
from ap_pkg_matfit.domain.tests import validate_case
from ap_pkg_matfit.plugins.test_types.three_point import JIG_PROFILES
from ap_pkg_matfit.ui.pkg_mesh_note import mesh_note

BEND = "bending.3point@1"
CASE = CaseSpec("c1", "s1", BEND, "jig.3pt.std@1", "front", None, "fit", (("end_time", 0.015), ("velocity", 100.0)))
COARSE = PkgMesh(target_size_x_mm=0.5, target_size_y_mm=1.0, max_size_z_mm=0.2, min_elements_per_layer=1)
THIN = PackageSpec("thin", 15.0, 15.0, tuple(
    Layer(f"l{i}", t, "die") for i, t in enumerate((0.1, 0.03, 0.05, 0.03, 0.05, 0.03, 0.05, 0.45))))
FLAT = PackageSpec("flat", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))


def _estimate(pkg: PackageSpec, spec: MeshSpec):
    return estimate_package(pkg, spec.target_size_x_mm, spec.target_size_y_mm, spec.max_size_z_mm,
                            spec.min_elements_per_layer)


# ---------------------------------------------------------------- 값

def test_resolve_overlays_only_given_values():
    spec = MeshSpec()
    assert resolve_mesh(spec, DEFAULT_PKG_MESH) is spec
    got = resolve_mesh(spec, PkgMesh(target_size_x_mm=0.5, min_elements_per_layer=1))
    assert got == replace(spec, target_size_x_mm=0.5, min_elements_per_layer=1)


def test_own_values_drop_what_equals_the_mesh_profile():
    spec = MeshSpec()
    same = PkgMesh(spec.target_size_x_mm, spec.target_size_y_mm, spec.max_size_z_mm, spec.min_elements_per_layer,
                   spec.max_aspect_ratio)
    assert own_values(spec, same) == DEFAULT_PKG_MESH
    got = own_values(spec, PkgMesh(target_size_x_mm=1, min_elements_per_layer=spec.min_elements_per_layer))
    assert got == PkgMesh(target_size_x_mm=1.0) and isinstance(got.target_size_x_mm, float)


@pytest.mark.parametrize("name, bad", [
    ("target_size_x_mm", 0.0), ("target_size_y_mm", -1.0), ("max_size_z_mm", float("nan")), ("max_size_z_mm", 11.0),
    ("min_elements_per_layer", 0), ("min_elements_per_layer", 1.5), ("min_elements_per_layer", True),
    ("max_aspect_ratio", 0.5), ("target_size_x_mm", "0.5")])
def test_wrong_values_name_the_field(name, bad):
    size = PkgMesh(**{name: bad})
    assert [i.path for i in pkg_mesh_issues(size)] == [f"pkg_mesh.{name}"]
    kw = dict(test_ref=BEND, profiles=JIG_PROFILES, kind=TEST_KINDS.get(BEND), load_keys=("velocity", "end_time"))
    assert f"pkg_mesh.{name}" in [i.path for i in validate_case(replace(CASE, pkg_mesh=size), **kw)]


def test_defaults_are_left_out_of_files_and_hashes():
    m = BendMethod("bend_m", BEND, "jig.3pt.std@1", (), "aligned_hexa_v1", (BendMethodCondition("front", "front"),), ("p",))
    assert b"pkg_mesh" not in canonical_json(m) and b"pkg_mesh" not in canonical_json(CASE)
    changed = replace(m, pkg_mesh=PkgMesh(min_elements_per_layer=1))
    data = json.loads(canonical_json(changed))
    assert data["pkg_mesh"] == {"min_elements_per_layer": 1}                # 바꾼 칸만
    assert decode(BendMethod, data) == changed
    assert content_hash(changed) != content_hash(m)
    assert case_from_condition(changed, "front", CASE).pkg_mesh == PkgMesh(min_elements_per_layer=1)


def test_only_bending_cases_take_a_mesh_size():
    kw = dict(test_ref="impact.chit@1", profiles={}, kind=TEST_KINDS.get("impact.chit@1"), load_keys=())
    case = replace(CASE, test_id="impact.chit@1", pkg_mesh=PkgMesh(min_elements_per_layer=1))
    assert "pkg_mesh" in [i.path for i in validate_case(case, **kw)]


# ---------------------------------------------------------------- 어림 = 실제 메쉬

@pytest.mark.parametrize("pkg, exact", [
    (FLAT, True), (THIN, True), (pkg2(), True), (pkg3(), True), (om(), False), (two_dies(), False)],
    ids=["flat", "thin", "2block", "3block", "overmold", "two_dies"])
@pytest.mark.parametrize("size", [DEFAULT_PKG_MESH, COARSE], ids=["first", "coarse"])
def test_estimate_matches_the_mesh(pkg, exact, size):
    spec = resolve_mesh(MeshSpec(), size)
    m = mesh_hexa(build_geometry(pkg, setup()), spec)
    layers = {p.part_id for p in m.parts if p.role == "layer"}
    n = sum(int(p in layers) for p in m.element_part_ids.tolist())
    est = _estimate(pkg, spec)
    assert est is not None
    if exact:
        assert est.elements == n
    else:                                           # 다이 엣지에서 격자를 끊어 몇 줄이 더 생긴다
        assert 0.85 * n <= est.elements <= n
    assert est.aspect == pytest.approx(m.quality.max_aspect_ratio, rel=1e-6)


def test_coarse_size_cuts_the_element_count():
    first, coarse = _estimate(THIN, MeshSpec()), _estimate(THIN, resolve_mesh(MeshSpec(), COARSE))
    assert (first.rows, coarse.rows) == (19, 10)
    assert first.elements / coarse.elements > 7


def test_bending_loss_of_a_section():
    """1점 적분 요소 n줄(같은 두께)이면 1/n², TIED로 붙은 블록은 한 덩어리, 붙지 않은 층은 따로."""
    one = PackageSpec("one", 4.0, 2.0, (Layer("a", 0.4, "die"),))
    for n in (1, 2, 4):
        assert estimate_package(one, 1.0, 1.0, 10.0, n).bending_loss == pytest.approx(1.0 / n ** 2)
    assert _estimate(pkg2(), MeshSpec()).bending_loss < 0.05
    split = replace(FLAT, layers=(FLAT.layers[0], replace(FLAT.layers[1], bonded_to_below=False)))
    assert _estimate(split, MeshSpec()).bending_loss == pytest.approx(0.25)     # 0.2 mm 층 혼자 2줄


def test_nothing_to_estimate():
    assert estimate_package(FLAT, 0.0, 1.0, 0.1, 2) is None
    assert estimate_package(replace(FLAT, layers=()), 1.0, 1.0, 0.1, 2) is None


def test_too_many_elements_are_refused_with_the_field():
    check_bend_size(THIN, MeshSpec())
    with pytest.raises(MatfitError) as e:
        check_bend_size(THIN, MeshSpec(target_size_x_mm=0.02, target_size_y_mm=0.05))
    assert e.value.code == ErrorCode.INVALID_INPUT
    assert [i.path for i in e.value.issues] == ["pkg_mesh.target_size_x_mm"]


# ---------------------------------------------------------------- 화면 글

FIRST = (0.25, 0.5, 0.1, 2)


def test_note_shows_counts_and_what_the_first_size_gave():
    text, warned = mesh_note([THIN], FIRST, FIRST, 40.0)
    assert text == "thin: 요소 약 34,200개 · 두께 19줄 · 종횡비 33.3" and not warned
    text, warned = mesh_note([THIN], (0.5, 1.0, 0.2, 1), FIRST, 40.0)
    assert "요소 약 4,500개(처음 크기면 34,200개)" in text and not warned     # 8층이라 층당 1줄이어도 강성 손실이 작다


def test_note_warns_for_aspect_and_lost_stiffness():
    text, warned = mesh_note([THIN], FIRST, FIRST, 20.0)
    assert warned and "종횡비가 한도 20을 넘어" in text
    text, warned = mesh_note([FLAT], (0.25, 0.5, 0.3, 1), FIRST, 20.0)       # 5줄 → 2줄
    assert warned and "굽힘강성이 처음 크기보다 약 25% 낮게" in text
    assert "굽힘강성" not in mesh_note([FLAT], (0.25, 0.5, 0.3, 1), FIRST, 20.0, bending=False)[0]


def test_note_uses_the_worse_direction_and_limits_lines():
    sizes = (0.25, 3.0, 0.1, 2)
    along, across, both = (mesh_note([FLAT], sizes, sizes, 60.0, swaps=s)[0] for s in ((False,), (True,), (False, True)))
    assert "요소 약 280개" in along and "요소 약 200개" in across and both == along
    many = [replace(FLAT, package_id=f"p{i}") for i in range(5)]
    assert mesh_note(many, FIRST, FIRST, 20.0)[0].splitlines()[-1] == "외 2개"
    assert mesh_note([], FIRST, FIRST, 20.0) == ("", False)
