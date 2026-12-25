"""압축 시편·지그 값과 저장(계약 stage29-compression §3·§4.1): 치수 검사, 정리(`cleaned`) 왕복, 저장·형상 해시(모양이 쓰는 칸만),
시험과 시편의 짝 표(§3.4) 전 칸, 계획에 섞기(D13). 치수·재료는 교과서 예시값이다."""
from __future__ import annotations

import math
from dataclasses import replace

import pytest

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
from ap_pkg_matfit.domain.compression_spec import (
    MAX_ELEMENTS, PLATEN_SCALE, SHAPE_SIZES, SHAPES, CompressionJig, CompressionMeshSpec, CompressionSpecimen,
    assembly_warnings, build_assembly, cleaned, default_specimen, elastic_length, estimate_elements, footprint, jig_errors,
    jig_issues, specimen_errors, specimen_warnings, volume,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import (
    COMPRESSION_ONLY_MSG, COMPRESSION_TESTS, COMPRESSION_UNSUPPORTED_MSG, IMPORTED_UNSUPPORTED_MSG, MIXED_SPECIMEN_MSG,
    TAPE_ONLY_MSG, TAPE_UNSUPPORTED_MSG, Layer, PackageSpec, build_geometry, compression_package, is_compression,
    is_specimen, mixed_package_text, package_test_issue, tape_package, validate_package,
)
from ap_pkg_matfit.domain.hashing import content_hash, to_jsonable
from ap_pkg_matfit.domain.package_import import PACKAGE_KINDS
from ap_pkg_matfit.domain.tape_coupon import default_coupon

CYL = CompressionSpecimen("cylinder", 10.0, 10.0, material="al")
BOX = CompressionSpecimen("box", 12.0, length_mm=10.0, width_mm=8.0, material="al")
FRU = CompressionSpecimen("frustum", 10.0, 10.0, 8.0, material="al")
WIDE_TOP = CompressionSpecimen("frustum", 10.0, 6.0, 10.0, material="al")
PKG = PackageSpec("pkg_a", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))


def messages(issues) -> list[str]:  # noqa: ANN001
    return [i.message for i in issues]


# ---------------------------------------------------------------- 시편 치수

def test_shapes_and_default_specimens():
    assert SHAPES == ("cylinder", "box", "frustum")
    assert {s: default_specimen(s).shape for s in SHAPES} == {s: s for s in SHAPES}
    with pytest.raises(MatfitError) as e:
        default_specimen("sphere")                                              # type: ignore[arg-type]
    assert e.value.code is ErrorCode.INVALID_INPUT and "원뿔대(frustum)" in e.value.message


@pytest.mark.parametrize(("spec", "v", "k_len", "fp"), [
    (CYL, math.pi * 25.0 * 10.0, 10.0 / (math.pi * 25.0), (10.0, 10.0)),
    (BOX, 960.0, 12.0 / 80.0, (10.0, 8.0)),
    (FRU, math.pi * 10.0 * (100.0 + 80.0 + 64.0) / 12.0, 40.0 / (math.pi * 80.0), (10.0, 10.0)),
    (WIDE_TOP, math.pi * 10.0 * (36.0 + 60.0 + 100.0) / 12.0, 40.0 / (math.pi * 60.0), (10.0, 10.0)),
])
def test_volume_stiffness_length_and_footprint(spec, v, k_len, fp):
    assert volume(spec) == pytest.approx(v, rel=1e-12)
    assert elastic_length(spec) == pytest.approx(k_len, rel=1e-12)
    assert footprint(spec) == fp


@pytest.mark.parametrize(("spec", "path", "text"), [
    (replace(CYL, shape="sphere"), "package.compression.shape", "모양은 원기둥(cylinder)"),
    (replace(CYL, height_mm=0.0), "package.compression.height_mm", "높이 값은 0보다 큰 수여야 합니다"),
    (replace(CYL, diameter_mm=float("nan")), "package.compression.diameter_mm", "지름 값은 0보다 큰 수"),
    (replace(BOX, width_mm=1200.0), "package.compression.width_mm", "폭 1200 mm는 1000 mm 이하"),
    (replace(FRU, top_diameter_mm=-1.0), "package.compression.top_diameter_mm", "윗면 지름 값은 0보다"),
    (replace(FRU, diameter_mm=0.5), "package.compression.diameter_mm", "작은 지름은 큰 지름의 0.1배 이상"),
    (replace(CYL, material="Al-6061"), "package.compression.material", "영문 소문자·숫자·_만"),
])
def test_specimen_errors(spec, path, text):
    found = specimen_errors(spec)
    assert [i.path for i in found] == [path] and text in found[0].message and found[0].severity == "error"
    assert specimen_warnings(spec) == ()                                        # 오류가 있으면 경고는 보지 않는다


def test_unused_sizes_are_not_checked():
    assert specimen_errors(replace(CYL, length_mm=-1.0, top_diameter_mm=0.0)) == ()
    assert specimen_errors(replace(BOX, diameter_mm=-5.0)) == ()


@pytest.mark.parametrize(("spec", "text"), [
    (replace(CYL, height_mm=25.0), "휘어 꺾일(좌굴)"),
    (replace(BOX, height_mm=3.0), "납작한 시편은 마찰 영향이 커서"),
    (replace(FRU, top_diameter_mm=10.0), "위·아래 지름이 같으면 원기둥을 고르세요"),
    (replace(FRU, height_mm=4.0, top_diameter_mm=3.0), "옆면이 많이 기울어"),
])
def test_specimen_warnings(spec, text):
    found = specimen_warnings(spec)
    assert any(text in m for m in messages(found)) and {i.severity for i in found} == {"warning"}
    assert specimen_errors(spec) == ()


def test_ordinary_specimens_have_no_warnings():
    for spec in (CYL, BOX, FRU, WIDE_TOP):
        assert specimen_errors(spec) == () and specimen_warnings(spec) == ()


def test_cleaned_round_trip():
    raw = CompressionSpecimen("cylinder", 10, 8, top_diameter_mm=3.0, length_mm=99.0, width_mm=7, material="al")
    once = cleaned(raw)
    assert once == CompressionSpecimen("cylinder", 10.0, 8.0, material="al")       # 안 쓰는 칸은 처음 값
    assert isinstance(once.height_mm, float) and cleaned(once) == once
    assert decode(CompressionSpecimen, to_jsonable(once)) == once
    box = cleaned(CompressionSpecimen("box", 5, diameter_mm=3.0, top_diameter_mm=2.0, length_mm=4, width_mm=3, material="al"))
    assert (box.diameter_mm, box.top_diameter_mm, box.length_mm) == (10.0, 8.0, 4.0)
    odd = cleaned(CompressionSpecimen("sphere", 10, material="al"))                # type: ignore[arg-type]
    assert odd.height_mm == 10.0 and odd.shape == "sphere"                       # 모양이 틀리면 정수만 바꾼다


# ---------------------------------------------------------------- 지그·조립

def test_jig_errors_and_warnings():
    assert jig_issues(CompressionJig()) == ()
    bad = jig_errors(CompressionJig(friction_static=-0.1, mesh=CompressionMeshSpec(0.01)))
    assert [i.path.split(".")[1] for i in bad] == ["friction", "mesh"]
    assert "요소 크기는 0.05 ~ 5 mm" in bad[-1].message
    assert all(i.severity == "error" for i in bad)


def test_assembly_sizes_platens_from_the_specimen():
    asm = build_assembly(BOX, CompressionJig())
    assert asm.specimen == BOX and asm.height_mm == 12.0 and asm.footprint_mm == (10.0, 8.0)
    assert asm.platen_mm == PLATEN_SCALE * 10.0 and asm.platen_thickness_mm == 1.0
    assert asm.platen_volume_mm3 == 400.0
    thick = build_assembly(CYL, CompressionJig(mesh=CompressionMeshSpec(1.0)))
    assert thick.platen_thickness_mm == 2.0                                     # max(1, 2 × 요소 크기)
    assert build_assembly(CompressionSpecimen("cylinder", 10, 10, material="al"), CompressionJig()).specimen == CYL


def test_assembly_refuses_bad_values_and_too_many_elements():
    with pytest.raises(MatfitError) as e:
        build_assembly(replace(CYL, height_mm=-1.0), CompressionJig(friction_static=-1.0))
    assert e.value.code is ErrorCode.INVALID_INPUT and len(e.value.issues) == 2
    assert e.value.message.startswith("압축 시편·지그 값을 고쳐야 합니다:")
    big = CompressionSpecimen("cylinder", 200.0, 200.0, material="al")
    with pytest.raises(MatfitError) as e:
        build_assembly(big, CompressionJig(mesh=CompressionMeshSpec(0.5)))
    assert f"{MAX_ELEMENTS // 10_000}만 개를 넘습니다" in e.value.message and e.value.issues[0].path == "jig.mesh.size_mm"


def test_assembly_warnings():
    assert assembly_warnings(build_assembly(CYL, CompressionJig())) == ()
    slow = build_assembly(CompressionSpecimen("cylinder", 40.0, 30.0, material="al"), CompressionJig())
    assert estimate_elements(slow) > 300_000 and any("해석이 오래 걸립니다" in m for m in messages(assembly_warnings(slow)))
    coarse = build_assembly(CompressionSpecimen("box", 2.0, length_mm=10.0, width_mm=10.0, material="al"),
                            CompressionJig(mesh=CompressionMeshSpec(1.0)))
    assert any("요소가 너무 큽니다" in m for m in messages(assembly_warnings(coarse)))


# ---------------------------------------------------------------- 저장·해시

def test_package_is_derived_from_the_specimen():
    pkg = compression_package("cyl_al", CompressionSpecimen("frustum", 10, 6, 10, material="al"))
    assert pkg.kind == "compression" and is_compression(pkg) and is_specimen(pkg)
    assert (pkg.length_mm, pkg.width_mm) == (10.0, 10.0)                         # 큰 쪽(윗면) 지름
    assert pkg.layers == (Layer("specimen", 10.0, "al", material_model="plastic"),)
    assert validate_package(pkg) == ()
    assert decode(PackageSpec, to_jsonable(pkg)) == pkg
    assert "compression" in PACKAGE_KINDS


def test_package_errors():
    bad = compression_package("Bad ID", replace(CYL, height_mm=0.0))
    paths = [i.path for i in validate_package(bad)]
    assert paths == ["package.package_id", "package.compression.height_mm"]
    missing = PackageSpec("c1", 1.0, 1.0, (), "compression")
    assert [i.path for i in validate_package(missing)] == ["package.compression"]
    mixed = replace(PKG, compression=CYL)
    assert "PKG에는 압축 시편 정보를 함께 둘 수 없습니다" in messages(validate_package(mixed))


def test_geometry_hash_uses_only_the_sizes_of_the_shape():
    pkg = compression_package("c1", CYL)
    want = content_hash({"kind": "compression", "compression": {
        "shape": "cylinder", "material": "al", "height_mm": 10.0, "diameter_mm": 10.0}})
    assert package_geometry_hash(pkg) == want
    other = PackageSpec("c1", 0.0, 0.0, (), "compression", compression=replace(CYL, length_mm=55.0))
    assert package_geometry_hash(other) == want                                 # 안 쓰는 칸은 해시에 없다
    for spec in (BOX, FRU):
        h = package_geometry_hash(compression_package("c1", spec))
        assert h != want and set(SHAPE_SIZES[spec.shape]) <= set(dir(spec))
    assert package_geometry_hash(compression_package("c1", replace(CYL, material="steel"))) != want
    assert package_geometry_hash(compression_package("c1", replace(CYL, diameter_mm=9.0))) != want


def test_other_kinds_keep_their_saved_form():
    """PKG·테이프 시편의 저장 글에는 새 칸이 생기지 않는다(OMIT_DEFAULT) — 형상 해시는 기존 golden 시험이 고정한다."""
    for pkg in (PKG, tape_package("dcb", default_coupon("dcb"))):
        assert "compression" not in to_jsonable(pkg)
        assert not is_compression(pkg)
    assert is_specimen(tape_package("dcb", default_coupon("dcb"))) and not is_specimen(PKG)


# ---------------------------------------------------------------- 시험과 시편의 짝(§3.4)

IMPORTED = PackageSpec("imp", 10.0, 10.0, (Layer("a", 1.0, "m1"),), "imported")
TESTS = {"compression": COMPRESSION_TESTS[0], "bending": "bending.3point@1", "chit": "impact.chit@1",
         "tape": "tape.static@1"}


@pytest.mark.parametrize(("pkg", "test", "msg"), [
    (compression_package("c1", CYL), "compression", None),
    (compression_package("c1", CYL), "bending", COMPRESSION_UNSUPPORTED_MSG),
    (compression_package("c1", CYL), "chit", COMPRESSION_UNSUPPORTED_MSG),
    (compression_package("c1", CYL), "tape", TAPE_ONLY_MSG),                     # T3가 고친 줄이라 지금 글 그대로(§14.3)
    (PKG, "compression", COMPRESSION_ONLY_MSG),
    (PKG, "bending", None),
    (PKG, "chit", None),
    (PKG, "tape", TAPE_ONLY_MSG),
    (IMPORTED, "compression", None),                                             # C4: 가져온 상세 모델도 받는다
    (IMPORTED, "bending", IMPORTED_UNSUPPORTED_MSG),
    (IMPORTED, "chit", None),
    (IMPORTED, "tape", TAPE_ONLY_MSG),
    (tape_package("dcb", default_coupon("dcb")), "compression", TAPE_UNSUPPORTED_MSG),
    (tape_package("dcb", default_coupon("dcb")), "bending", TAPE_UNSUPPORTED_MSG),
    (tape_package("dcb", default_coupon("dcb")), "tape", None),
])
def test_pairing_table(pkg, test, msg):
    issue = package_test_issue(pkg, TESTS[test])
    assert (issue.message if issue is not None else None) == msg
    if issue is not None:
        assert (issue.code, issue.path) == (ErrorCode.INVALID_INPUT, "package.kind")


def test_bending_geometry_refuses_a_compression_specimen():
    from ap_pkg_matfit.domain.tests import JigProfile, LoadSpec, OutputRequest, TestSetup

    setup = TestSetup("bending.3point@1", "c", JigProfile("j", "three_point", 5.0, 50.0, 5.0),
                      LoadSpec("prescribed_velocity", 1.0, 1.0), OutputRequest(()), "front", None)
    with pytest.raises(MatfitError) as e:
        build_geometry(compression_package("c1", CYL), setup)
    assert e.value.message == COMPRESSION_UNSUPPORTED_MSG


def test_compression_specimens_and_packages_do_not_share_a_plan():
    c1, c2 = compression_package("c1", CYL), compression_package("c2", BOX)
    assert mixed_package_text([c1, c2]) == "" and mixed_package_text([PKG, IMPORTED]) == ""
    assert mixed_package_text([c1, PKG]) == MIXED_SPECIMEN_MSG == mixed_package_text([IMPORTED, c2])
    assert mixed_package_text([c1, tape_package("dcb", default_coupon("dcb"))]) == ""   # 테이프는 시험 ID 규칙이 따로 막는다
