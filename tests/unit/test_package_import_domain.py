"""단계 9: 가져온 패키지 판독·요약·장착면·국소 좌표·연결 검사 (계약 stage9-package-import.md §2·§5).

합성 모델(tests/fixtures/package_models.py)은 가상 치수·가상 물성이다(실제 제품 치수가 아님).
"""
from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Layer, PackageSpec, build_geometry, validate_package
from ap_pkg_matfit.domain import package_import as pi
from ap_pkg_matfit.infrastructure.solvers.lsdyna.package_reader import keyword_class, read_package
from tests.fixtures.package_models import synthetic_package_bytes, synthetic_package_k


@pytest.fixture(scope="module")
def pkg_a():
    return read_package(synthetic_package_bytes("a", extra_keywords=True), "synthetic_a.k")


def test_read_summary_and_warnings(pkg_a):
    parts = pi.imported_parts(pkg_a.model, pkg_a.mesh)
    assert [p.pid for p in parts] == [11, 12, 21, 31, 32, 41, 51, 61]
    assert {p.name for p in parts} >= {"SOLDER_BALL_BOT", "AP_DIE", "HEAT_BLOCK"}
    assert all(p.element_kinds == ("hex8",) and p.volume_mm3 > 0 for p in parts)
    total = sum(p.volume_mm3 for p in parts)
    vols = pi.part_volumes(pkg_a.mesh)
    assert total == pytest.approx(sum(vols.values()))
    paths = [i.path for i in pkg_a.model.issues]
    assert paths.count("package.import.unknown_keyword") == 2          # *DEFINE_CURVE, *CONSTRAINED_EXTRA_NODES_SET
    assert "package.import.owned_keyword" in paths                    # CONTROL·DATABASE·TITLE은 버림
    assert all(i.severity == "warning" for i in pkg_a.model.issues)


def test_default_links_keep_rigid_and_same_mid_same_key(pkg_a):
    parts = pi.imported_parts(pkg_a.model, pkg_a.mesh)
    links, issues = pi.default_links(pkg_a.model, parts)
    by = {lk.pid: lk for lk in links}
    assert by[12].mode == "keep"                                      # MAT_RIGID 수동소자
    assert by[31].material == "die" and by[32].material == "emc" and by[11].material == "solder"
    assert not issues


@pytest.mark.parametrize("bad, word", [
    ("*ELEMENT_SHELL\n       1       1       1       2       3       4\n", "SHELL"),
    ("*ELEMENT_BEAM\n       1       1       1       2\n", "BEAM"),
    ("*INCLUDE\nother.k\n", "INCLUDE"),
])
def test_reject_non_solid_and_include(bad, word):
    text = synthetic_package_k("b").replace("*END\n", bad + "*END\n")
    with pytest.raises(MatfitError) as e:
        read_package(text.encode(), "bad.k")
    assert e.value.code == ErrorCode.INVALID_INPUT and word in e.value.message + str(e.value.detail)


def test_keyword_classes():
    assert keyword_class("*MAT_ELASTIC_TITLE") == "pass"
    assert keyword_class("*CONTROL_TERMINATION") == "owned"
    assert keyword_class("*ELEMENT_SHELL_THICKNESS") == "reject"
    assert keyword_class("*DEFINE_CURVE") == "unknown"


def test_mount_detection_auto_and_manual(pkg_a):
    det = pi.detect_mount(pkg_a.mesh)
    assert det.auto == "-z"
    c = det.candidate("-z")
    assert c.n_segments == 9 and c.pids == (11,) and c.area_mm2 == pytest.approx(9 * 0.16)
    top = det.candidate("+z")
    assert top.pids == (61,) and top.area_mm2 == pytest.approx(36.0)
    segs, area = pi.mount_segments(pkg_a.mesh, "+z")
    assert len(segs) == 36 and area == pytest.approx(36.0)
    with pytest.raises(MatfitError):
        pi.mount_segments(pkg_a.mesh, "up")


def test_auto_mount_when_minus_z_empty():
    """−z에 외부 면이 없으면(아래가 기울어진 모델) 면적 최대 방향."""
    r = read_package(synthetic_package_bytes("b"), "b.k")
    # 모델을 x축 +90° 돌려 원래 바닥이 +y를 보게 만든다
    rot = np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], dtype=float)
    mesh = dataclasses.replace(r.mesh, nodes=r.mesh.nodes @ rot.T)
    det = pi.detect_mount(mesh)
    assert det.candidate("-z").n_segments > 0                          # 옆면이 −z가 되지만
    assert det.auto == "+y"                                             # 두께 축(y)의 솔더볼 쪽 면이 자동
    tilted = dataclasses.replace(r.mesh, nodes=r.mesh.nodes @ np.array(
        [[1, 0, 0], [0, np.cos(0.3), -np.sin(0.3)], [0, np.sin(0.3), np.cos(0.3)]]).T)
    det2 = pi.detect_mount(tilted)
    assert det2.candidate("-z").n_segments == 0
    assert det2.auto in ("-x", "+x")                                    # 기울지 않은 x 옆면만 남음


@pytest.mark.parametrize("bottom", ["-z", "+z", "-x", "+x", "-y", "+y"])
def test_auto_mount_follows_thickness_axis(bottom):
    """두께 방향이 z가 아닌 모델(충격 축 x 시험기 모델에서 잘라 온 패키지 등): 자동 = 두께 축의 솔더볼 쪽 면.
    예전 규칙(−z 우선)은 옆면을 장착면으로 잡아 높이가 가로 폭(10 mm)이 됐다."""
    r = read_package(synthetic_package_bytes("a", bottom_face=bottom), f"a{bottom}.k")
    det = pi.detect_mount(r.mesh)
    expect = "-z" if bottom == "+z" else bottom           # z 축은 예전 그대로 −z 우선(사내 관례 z 위)
    assert det.auto == expect
    fr = pi.local_frame(r.mesh, det.auto, pi.ImportedPlacement())
    if bottom != "+z":
        assert (fr.length_mm, fr.width_mm, fr.height_mm) == pytest.approx((10.0, 10.0, 1.35))
        assert not pi.side_mount_suspect(fr.length_mm, fr.width_mm, fr.height_mm)
    side = pi.local_frame(r.mesh, "-z" if bottom[1] != "z" else "-x", pi.ImportedPlacement())
    assert pi.side_mount_suspect(side.length_mm, side.width_mm, side.height_mm)


def _flat_box_k(rot) -> bytes:
    """솔더볼 없는 납작한 상자 하나(10 × 8 × 1 mm, 가상 치수): 두께 축 두 면 면적이 같다."""
    corners = [(x, y, z) for z in (0.0, 1.0) for (x, y) in ((0.0, 0.0), (10.0, 0.0), (10.0, 8.0), (0.0, 8.0))]
    nodes = [tuple(sum(rot[i][j] * c[j] for j in range(3)) + 0.0 for i in range(3)) for c in corners]
    lines = ["*KEYWORD", "*SECTION_SOLID", f"{1:10d}{1:10d}", "*MAT_ELASTIC",
             f"{1:10d}{2.0e-9:10.4g}{2.0e4:10.4g}{0.3:10.4g}", "*PART", "box",
             f"{1:10d}{1:10d}{1:10d}", "*NODE"]
    lines += [f"{i + 1:8d}{x:16.6f}{y:16.6f}{z:16.6f}" for i, (x, y, z) in enumerate(nodes)]
    lines += ["*ELEMENT_SOLID", f"{1:8d}{1:8d}" + "".join(f"{n:8d}" for n in range(1, 9)), "*END"]
    return ("\n".join(lines) + "\n").encode()


@pytest.mark.parametrize("rot, face", [
    (((0, 0, 1), (0, 1, 0), (-1, 0, 0)), "-x"), (((0, 0, -1), (0, 1, 0), (1, 0, 0)), "-x"),
    (((1, 0, 0), (0, 0, 1), (0, -1, 0)), "-y"),
])
def test_auto_mount_similar_faces_picks_minus(rot, face):
    """두께 축 두 면 면적이 비슷하면(솔더볼 없음) − 방향."""
    r = read_package(_flat_box_k(rot), "box.k")
    det = pi.detect_mount(r.mesh)
    assert det.auto == face
    assert pi.local_frame(r.mesh, det.auto, pi.ImportedPlacement()).height_mm == pytest.approx(1.0)


@pytest.mark.parametrize("face, rot, L, W, H", [
    ("-z", 0, 10.0, 10.0, 1.35), ("-z", 90, 10.0, 10.0, 1.35),
    ("-x", 0, 1.35, 10.0, 10.0), ("-x", 90, 10.0, 1.35, 10.0), ("+y", 270, 1.35, 10.0, 10.0),
])
def test_local_frame_bbox(pkg_a, face, rot, L, W, H):
    pl = pi.ImportedPlacement(rot, 0.5, -0.25)
    fr = pi.local_frame(pkg_a.mesh, face, pl)
    assert (fr.length_mm, fr.width_mm, fr.height_mm) == pytest.approx((L, W, H))
    used = pi.imported_ranks(pkg_a.mesh).node_ids
    rows = np.searchsorted(pkg_a.mesh.node_ids, used)
    q = fr.apply(pkg_a.mesh.nodes[rows])
    assert q.min(axis=0) == pytest.approx([0.5, -0.25, 0.0], abs=1e-9)
    assert q.max(axis=0) == pytest.approx([0.5 + L, -0.25 + W, H], abs=1e-9)
    assert np.linalg.det(np.asarray(fr.rot)) == pytest.approx(1.0)
    # 적절 회전이라 부피 부호 보존
    conn = pi.element_rows(pkg_a.mesh)
    assert (pi.signed_volumes(fr.apply(pkg_a.mesh.nodes), conn) > 0).all()


def test_ranks_deterministic(pkg_a):
    r1 = pi.imported_ranks(pkg_a.mesh)
    again = read_package(synthetic_package_bytes("a", extra_keywords=True), "x.k")
    r2 = pi.imported_ranks(again.mesh)
    assert np.array_equal(r1.node_ids, r2.node_ids) and np.array_equal(r1.pids, r2.pids)
    assert list(r1.pids) == sorted(r1.pids)


def _imported_spec(pkg_a, **kw) -> PackageSpec:
    parts = pi.imported_parts(pkg_a.model, pkg_a.mesh)
    links, _ = pi.default_links(pkg_a.model, parts)
    imp = pi.ImportedPackage("a.k", "0" * 64, parts, links, "-z", "-z", 0.0, pi.ImportedPlacement(), 1.35)
    imp = dataclasses.replace(imp, **kw)
    from ap_pkg_matfit.domain.geometry import material_slots
    return PackageSpec("pkg_i", 10.0, 10.0, material_slots(imp.link_keys(), imp.height_mm), "imported", imp)


def test_validate_imported_and_hash(pkg_a):
    spec = _imported_spec(pkg_a)
    assert not [i for i in validate_package(spec) if i.severity == "error"]
    assert sum(la.thickness_mm for la in spec.layers) == pytest.approx(1.35)
    h0 = package_geometry_hash(spec)
    links = tuple(dataclasses.replace(lk, mode="keep", material="") if lk.pid == 61 else lk
                  for lk in spec.imported.links)
    assert package_geometry_hash(dataclasses.replace(
        spec, imported=dataclasses.replace(spec.imported, links=links))) != h0
    moved = dataclasses.replace(spec.imported, placement=pi.ImportedPlacement(90, 0.0, 0.0))
    assert package_geometry_hash(dataclasses.replace(spec, imported=moved)) != h0
    other = dataclasses.replace(spec.imported, source_sha256="1" * 64)
    assert package_geometry_hash(dataclasses.replace(spec, imported=other)) != h0
    # 형식 오류: 연결 키·빠진 파트·회전
    bad = dataclasses.replace(spec.imported, links=(pi.PartLink(11, "link", "Bad Key"),))
    paths = {i.path for i in validate_package(dataclasses.replace(spec, imported=bad))}
    assert "package.imported.links" in paths and "package.imported.links.11" in paths
    rot = dataclasses.replace(spec.imported, placement=pi.ImportedPlacement(45))  # type: ignore[arg-type]
    assert "package.imported.placement.rotation_deg" in {
        i.path for i in validate_package(dataclasses.replace(spec, imported=rot))}


def test_layered_hash_and_kind_default_unchanged():
    pkg = PackageSpec("pkg_pop", 14.0, 14.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
    assert pkg.kind == "layered" and pkg.imported is None
    assert not validate_package(pkg)
    # 적층 형상 해시는 kind·imported 필드를 넣지 않는다(기존 확정 레시피 해시 유지)
    assert package_geometry_hash(pkg) == package_geometry_hash(dataclasses.replace(pkg, kind="layered"))


def test_imported_rejected_for_bending(pkg_a):
    from ap_pkg_matfit.domain.tests import TestSetup  # noqa: F401 - 형식 확인용
    with pytest.raises(MatfitError) as e:
        build_geometry(_imported_spec(pkg_a), None)  # type: ignore[arg-type]
    assert e.value.code == ErrorCode.INVALID_INPUT and e.value.issues[0].path == "package.kind"


def test_unit_warnings():
    out = pi.unit_warnings(0.01, 10.0, 1.0, ())
    assert out and out[0].severity == "warning"
    assert not pi.unit_warnings(10.0, 10.0, 1.0, ())
