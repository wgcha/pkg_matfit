"""가져온 상세 모델(.k)을 압축 시편으로 쓸 때의 배치·평판·접촉 면·Mock 등가(단계 29 C4, 계약 stage29-compression §8·§7 끝·§14).

장착면이 아래 평판 윗면(z = 0)에 닿고, 위 평판은 모델 맨 위(z = 높이)에 간극 0으로 놓인다. 평판 한 변은 국소 바깥 상자 큰 쪽의
PLATEN_SCALE배, 시편 쪽 접촉 면은 원본 바깥 면 전체다. 원본 요소의 절점 순서·파트 연결은 바꾸지 않는다. Mock은 같은 부피·높이의
원기둥으로 보고 탄성계수는 부피 가중 평균, 항복 응력·접선계수는 소성 값이 있는 연결 재료 중 부피가 가장 큰 재료의 값을 쓴다.

모델은 합성 예시(tests/fixtures/package_models.py "a", 가상 치수), 재료 값은 교과서 예시값이다."""
from __future__ import annotations

import dataclasses
import hashlib
import math

import numpy as np
import pytest

from ap_pkg_matfit.application.compression_recipes import assembly_of, imported_model, imported_solid, mesh_of_assembly
from ap_pkg_matfit.application.package_import import derive_spec
from ap_pkg_matfit.domain import package_import as pi
from ap_pkg_matfit.domain.compression_case import (
    NO_LINK_MSG, NO_PLASTIC_MSG, check_laws, curve_of, imported_law, law_of, load_issues, load_of,
)
from ap_pkg_matfit.domain.compression_mesh import (
    IMPORTED_CHECK_NAMES, IMPORTED_PART_BASE, PART_IDS, SEG_PLATEN_BOTTOM, SEG_PLATEN_TOP, SEG_SPECIMEN_SKIN,
    check_imported_mesh, min_edge,
)
from ap_pkg_matfit.domain.compression_spec import (
    MAX_ELEMENTS, PLATEN_SCALE, CompressionAssembly, CompressionJig, CompressionMeshSpec, build_assembly,
    equivalent_specimen, estimate_elements, imported_assembly, platen_divisions,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.hashing import to_jsonable
from ap_pkg_matfit.domain.rig import RigMesh
from ap_pkg_matfit.infrastructure.solvers.lsdyna.package_reader import read_package
from tests.fixtures.package_models import synthetic_package_bytes

LINKS = {31: "die", 32: "emc"}                    # 나머지 파트는 원본 재료 카드 그대로(keep)
# 교과서 예시값(규소·에폭시 몰드). 필드 이름은 재료 카드 필드(`plastic_erosion.resolve`)
MATERIALS = {"die": {"ro": 2.33e-9, "pr": 0.28, "e": 1.3e5},
             "emc": {"ro": 2.0e-9, "pr": 0.3, "e": 2.0e4, "sigy": 120.0, "etan": 500.0}}
JIG = CompressionJig()


def _spec(data: bytes, mesh: RigMesh, model, mount: str = "-z"):  # noqa: ANN001, ANN202
    parts = pi.imported_parts(model, mesh)
    links = tuple(pi.PartLink(p.pid, "link", LINKS[p.pid]) if p.pid in LINKS else pi.PartLink(p.pid, "keep", "")
                  for p in parts)
    imp = pi.ImportedPackage("synthetic_a.k", hashlib.sha256(data).hexdigest(), parts, links, mount, mount)
    return derive_spec("pkg_imp", imp, mesh)


@pytest.fixture(scope="module")
def src():  # noqa: ANN201
    data = synthetic_package_bytes("a")
    read = read_package(data, "synthetic_a.k")
    return data, read.mesh, read.model


@pytest.fixture(scope="module")
def built(src):  # noqa: ANN001, ANN201
    data, mesh0, model = src
    pkg = _spec(data, mesh0, model)
    asm, solid = assembly_of(pkg, JIG, lambda _p: mesh0)
    return pkg, mesh0, asm, solid, mesh_of_assembly(asm, solid)


def _seg(mesh, set_id: int) -> np.ndarray:  # noqa: ANN001
    return next(s.segments for s in mesh.segment_sets if s.set_id == set_id)


# ---------------------------------------------------------------- 배치

def test_mount_face_sits_on_the_bottom_platen_and_the_top_platen_on_the_model_top(built):
    pkg, _mesh0, asm, solid, mesh = built
    n = len(solid.nodes)
    model_z = mesh.nodes[:n, 2]
    assert asm.specimen is None and asm.imported is not None
    assert asm.height_mm == pkg.imported.height_mm
    assert float(model_z.min()) == 0.0 and float(model_z.max()) == pytest.approx(asm.height_mm, rel=1e-12)
    mount_z = mesh.nodes[np.asarray(solid.mount).ravel(), 2]
    assert len(solid.mount) == 9 and np.all(np.abs(mount_z) <= solid.mount_tol_mm)    # 솔더볼 9개의 아랫면
    assert np.all(mesh.nodes[_seg(mesh, SEG_PLATEN_BOTTOM) - 1, 2] == 0.0)
    assert np.allclose(mesh.nodes[_seg(mesh, SEG_PLATEN_TOP) - 1, 2], asm.height_mm, rtol=0, atol=1e-12)
    xy = mesh.nodes[:n, :2]
    assert np.allclose((xy.min(axis=0) + xy.max(axis=0)) / 2.0, 0.0, atol=1e-12)        # 바깥 상자 가운데 = 평판 가운데
    assert [c.name for c in mesh.checks] == list(IMPORTED_CHECK_NAMES) and all(c.passed for c in mesh.checks)
    gap = next(c for c in mesh.checks if c.name == "platen_gap")
    assert gap.value == pytest.approx(0.0, abs=1e-12)


def test_platen_size_comes_from_the_model_outline(built):
    pkg, _mesh0, asm, solid, mesh = built
    assert asm.footprint_mm == (pkg.length_mm, pkg.width_mm)
    assert asm.platen_mm == pytest.approx(PLATEN_SCALE * max(pkg.length_mm, pkg.width_mm), rel=1e-12)
    assert asm.platen_thickness_mm == max(1.0, 2.0 * JIG.mesh.size_mm)
    for name in ("platen_bottom", "platen_top"):
        nodes = np.unique(mesh.elements[mesh.element_part_ids == PART_IDS[name]] - 1)
        xy = mesh.nodes[nodes, :2]
        assert np.allclose(xy.min(axis=0), -asm.platen_mm / 2.0) and np.allclose(xy.max(axis=0), asm.platen_mm / 2.0)
    assert mesh.quality.n_elements == len(solid.elements) + 2 * platen_divisions(asm) ** 2 == estimate_elements(asm)


def test_contact_face_is_the_whole_outer_skin_of_the_original(built):
    _pkg, mesh0, _asm, solid, mesh = built
    faces, _fpid = pi.boundary_faces(mesh0)
    ranks = pi.imported_ranks(mesh0)
    skin = _seg(mesh, SEG_SPECIMEN_SKIN)
    assert len(skin) == len(faces) > 0
    assert np.array_equal(ranks.node_ids[skin - 1], faces)                  # 같은 면, 같은 절점 순서(바깥 법선)
    assert int(skin.max()) <= len(solid.nodes)                              # 평판 절점은 들지 않는다


def test_original_elements_and_parts_are_kept_as_they_are(built):
    _pkg, mesh0, _asm, solid, mesh = built
    ranks = pi.imported_ranks(mesh0)
    m = len(solid.elements)
    sel = np.flatnonzero(pi.solid_mask(mesh0))
    sel = sel[np.argsort(mesh0.element_ids[sel], kind="stable")]
    assert np.array_equal(ranks.node_ids[mesh.elements[:m] - 1], mesh0.conn[sel][:, :8])    # 절점 순서 그대로
    assert np.array_equal(mesh.element_part_ids[:m], IMPORTED_PART_BASE + np.searchsorted(ranks.pids, mesh0.element_part_ids[sel]))
    parts = {p.part_id: (p.name, p.material) for p in mesh.parts if p.role == "layer"}
    by_pid = dict(zip(ranks.pids.tolist(), range(len(ranks.pids))))
    assert parts[IMPORTED_PART_BASE + by_pid[31]] == ("AP_DIE", "die")
    assert parts[IMPORTED_PART_BASE + by_pid[32]][1] == "emc"
    assert parts[IMPORTED_PART_BASE + by_pid[61]][1].startswith("keep:")    # 원본 재료 카드


def test_min_edge_is_the_shortest_edge_measured_on_the_original_mesh(built):
    """가장 짧은 요소 변(계산 단계 수 어림)은 원본 메쉬(원본 좌표·원본 절점 ID)에서 따로 잰 값과 같다. 육면체 12변을 원본 ID 쌍으로
    모아 겹친 쌍·같은 절점 쌍(퇴화 요소)을 뺀 뒤 numpy로 길이를 잰다(국소 좌표로 옮겨도 길이는 그대로)."""
    _pkg, mesh0, asm, solid, _mesh = built
    conn = mesh0.conn[pi.solid_mask(mesh0)][:, :8]
    first, second = [0, 1, 2, 3, 4, 5, 6, 7, 0, 1, 2, 3], [1, 2, 3, 0, 5, 6, 7, 4, 4, 5, 6, 7]
    pairs = np.unique(np.sort(np.stack([conn[:, first], conn[:, second]], axis=-1).reshape(-1, 2), axis=1), axis=0)
    pairs = pairs[pairs[:, 0] != pairs[:, 1]]
    order = np.argsort(mesh0.node_ids)
    ends = mesh0.nodes[order[np.searchsorted(mesh0.node_ids[order], pairs)]]                  # (E, 2, 3) 원본 좌표
    want = float(np.linalg.norm(ends[:, 1] - ends[:, 0], axis=1).min())
    assert asm.imported.min_edge_mm == pytest.approx(want, rel=1e-9)
    assert min_edge(solid.nodes, solid.elements) == asm.imported.min_edge_mm
    assert want == pytest.approx(0.06, rel=1e-6)            # 합성 모델 a의 수동소자 두께(가상 치수, 가장 얇은 층)


def test_missing_mount_face_keeps_the_import_message(src):
    """장착면 쪽 가장 낮은 점이 기울어진 면에만 있으면(평평한 아랫면 없음) 가져오기와 같은 글로 막는다."""
    data, mesh0, model = src
    nodes = np.array(mesh0.nodes)
    low = int(np.argmin(nodes[:, 2]))
    nodes[low, 2] -= 0.05
    bent = RigMesh(mesh0.node_ids, nodes, mesh0.element_ids, mesh0.element_part_ids, mesh0.conn, mesh0.kinds)
    pkg = _spec(data, bent, model)
    with pytest.raises(MatfitError) as e:
        imported_solid(bent, pkg)
    assert e.value.code == ErrorCode.INVALID_INPUT and "장착면 -z에 외부 면 세그먼트가 없다" in e.value.message
    assert [i.path for i in e.value.issues] == ["package.imported.mount"]


def test_shortcuts_give_the_same_bytes(built):
    """지문 계산을 줄인 두 길이 예전 길과 바이트까지 같다: 바깥 면을 한 번 구해 장착면 찾기에 넘김(`boundary=`), 절점 ID가 1부터
    차례면 ID 표 대신 ID − 1(차례가 아닌 같은 메쉬와 검사 결과가 같다)."""
    pkg, mesh0, asm, solid, mesh = built
    imp = pkg.imported
    alone, area = pi.mount_segments(mesh0, imp.mount, imp.mount_tol_mm)
    shared, area2 = pi.mount_segments(mesh0, imp.mount, imp.mount_tol_mm, boundary=pi.boundary_faces(mesh0))
    assert np.array_equal(alone, shared) and area == area2
    ranks = pi.imported_ranks(mesh0)
    assert np.array_equal(solid.mount, np.searchsorted(ranks.node_ids, alone))
    mount = np.asarray(solid.mount, dtype=np.int64) + 1
    shifted = dataclasses.replace(mesh, node_ids=mesh.node_ids * 3 + 7, elements=mesh.elements * 3 + 7)
    want = check_imported_mesh(shifted, asm, mount * 3 + 7, solid.mount_tol_mm)          # ID 표로 찾는 길
    assert check_imported_mesh(mesh, asm, mount, solid.mount_tol_mm) == want == mesh.checks
    with pytest.raises(KeyError):
        check_imported_mesh(mesh, asm, np.full((1, 4), len(mesh.nodes) + 1), solid.mount_tol_mm)


# ---------------------------------------------------------------- 요소 수 한도(메쉬를 읽기 전에)

def test_too_many_elements_is_refused_before_reading_the_mesh(built):
    pkg = built[0]
    model = imported_model(pkg)
    big = dataclasses.replace(model, parts=(dataclasses.replace(model.parts[0], n_elements=MAX_ELEMENTS + 1),
                                            *model.parts[1:]))
    with pytest.raises(MatfitError) as e:
        imported_assembly(big, (pkg.length_mm, pkg.width_mm), pkg.imported.height_mm, JIG)
    assert [i.path for i in e.value.issues] == ["package.imported"]
    assert "가져온 모델의 요소가 약" in e.value.message and "요소가 더 적은 모델을 가져오세요" in e.value.message
    rest = model.n_elements - model.parts[0].n_elements
    near = dataclasses.replace(model, parts=(dataclasses.replace(model.parts[0], n_elements=MAX_ELEMENTS - 100 - rest),
                                             *model.parts[1:]))
    with pytest.raises(MatfitError) as e:                                   # 원본은 한도 안, 평판까지 더하면 넘음
        imported_assembly(near, (pkg.length_mm, pkg.width_mm), pkg.imported.height_mm, JIG)
    assert [i.path for i in e.value.issues] == ["jig.mesh.size_mm"] and "요소 크기(0.5 mm)를 키우세요" in e.value.message
    ok = imported_assembly(near, (pkg.length_mm, pkg.width_mm), pkg.imported.height_mm,
                           CompressionJig(mesh=CompressionMeshSpec(5.0)))
    assert estimate_elements(ok) <= MAX_ELEMENTS

    def never(_p):  # noqa: ANN001, ANN202
        raise AssertionError("요소 수 한도를 넘으면 원본 메쉬를 읽지 않는다")

    over = dataclasses.replace(pkg, imported=dataclasses.replace(pkg.imported, parts=(
        dataclasses.replace(pkg.imported.parts[0], n_elements=MAX_ELEMENTS + 1), *pkg.imported.parts[1:])))
    with pytest.raises(MatfitError) as e:
        assembly_of(over, JIG, never)
    assert [i.path for i in e.value.issues] == ["package.imported"]


# ---------------------------------------------------------------- Mock 등가(계약 §7 끝)

def test_mock_sees_a_cylinder_of_the_same_volume_and_height(built):
    _pkg, _mesh0, asm, _solid, _mesh = built
    model = asm.imported
    eq = equivalent_specimen(asm)
    assert (eq.shape, eq.height_mm, eq.material) == ("cylinder", asm.height_mm, "emc")
    assert math.pi * eq.diameter_mm ** 2 / 4.0 * eq.height_mm == pytest.approx(model.volume_mm3, rel=1e-12)
    vols = {}
    for p in model.parts:
        vols[p.material] = vols.get(p.material, 0.0) + p.volume_mm3
    assert model.dominant_material() == "emc" and vols["emc"] > vols["die"]


def test_mock_material_is_volume_weighted_e_and_the_largest_link_material(built):
    _pkg, _mesh0, asm, _solid, _mesh = built
    model = asm.imported
    law = imported_law(model, MATERIALS)
    e = sum(p.volume_mm3 * (MATERIALS[p.material]["e"] if p.material else p.keep_e) for p in model.parts)
    assert law.e_mpa == pytest.approx(e / model.volume_mm3, rel=1e-12)
    main = law_of(MATERIALS["emc"])
    assert dataclasses.replace(law, e_mpa=main.e_mpa) == main               # σy·Et·ρ·ν = 부피가 가장 큰 연결 재료
    load = load_of(100.0, 0.05 / 100.0)
    cyl = build_assembly(equivalent_specimen(asm), asm.jig)
    for got, want in zip(curve_of(asm, law, load), curve_of(cyl, law, load)):
        assert np.array_equal(got, want)                                    # 같은 부피·높이 원기둥의 곡선 그대로


def test_plastic_material_is_the_representative_even_when_an_elastic_one_is_larger(built):
    """부피가 가장 큰 연결 재료가 탄성뿐이고(emc 자리에 탄성 값) 맞출 재료가 작아도(die 자리에 소성 값), σy·Et·ρ·ν는 소성 값이 있는
    연결 재료에서 고르고 E는 그대로 부피 가중 평균이다. Mock 곡선·하중 검사가 그 재료로 돈다(이전에는 "항복 응력 값이 없습니다")."""
    asm = built[2]
    model = asm.imported
    swapped = {"die": {"ro": 7.4e-9, "pr": 0.35, "e": 4.0e4, "sigy": 30.0, "etan": 300.0},     # 작은 파트 = 소성
               "emc": {"ro": 2.0e-9, "pr": 0.3, "e": 2.5e4}}                                   # 큰 파트 = 탄성
    assert model.dominant_material() == "emc" and model.dominant_material(["die"]) == "die"
    law = imported_law(model, swapped)
    e = sum(p.volume_mm3 * (swapped[p.material]["e"] if p.material else p.keep_e) for p in model.parts)
    assert law.e_mpa == pytest.approx(e / model.volume_mm3, rel=1e-12)
    main = law_of(swapped["die"])
    assert dataclasses.replace(law, e_mpa=main.e_mpa) == main
    load = load_of(100.0, 0.05 / 100.0)
    delta, force = curve_of(asm, law, load)
    assert force[-1] > 0 and np.all(np.isfinite(force))
    assert not [i for i in load_issues(asm, law, load) if i.severity == "error"]
    check_laws(asm, swapped)                                                # 덱 재료 검사: 소성 재료(die)만 본다


def test_mock_material_errors_name_the_material(built):
    model = built[2].imported
    with pytest.raises(MatfitError) as e:
        imported_law(model, {"die": MATERIALS["die"], "emc": {k: v for k, v in MATERIALS["emc"].items() if k != "ro"}})
    assert "가져온 모델의 재료 emc" in e.value.message and "밀도" in e.value.message
    with pytest.raises(MatfitError) as e:
        imported_law(model, {"die": {"ro": 2.33e-9, "pr": 0.28}, "emc": MATERIALS["emc"]})
    assert "가져온 모델의 재료 die에 탄성계수 값이 없습니다" in e.value.message
    check_laws(built[2], MATERIALS)                                         # 소성 값이 있는 연결 재료만 본다(die는 탄성)


def test_no_plastic_link_material_blocks_the_mock_only(built):
    """소성 값이 있는 연결 재료가 하나도 없으면 Mock 등가 재료를 만들 수 없어 쉬운 말로 막는다. LS-DYNA 하중 검사(`elastic_ok`)는
    탄성만의 등가 재료(항복 응력 무한대, ρ·ν = 부피가 가장 큰 연결 재료)로 어림한다 — 덱은 연결 재료마다 카드를 쓴다."""
    asm = built[2]
    model = asm.imported
    elastic = {"die": MATERIALS["die"], "emc": {k: v for k, v in MATERIALS["emc"].items() if k not in ("sigy", "etan")}}
    with pytest.raises(MatfitError) as e:
        imported_law(model, elastic)
    assert (e.value.code, e.value.message) == (ErrorCode.INVALID_INPUT, NO_PLASTIC_MSG)
    law = imported_law(model, elastic, elastic_ok=True)
    assert math.isinf(law.sigma_y) and (law.rho, law.nu) == (elastic["emc"]["ro"], elastic["emc"]["pr"])
    assert law.e_mpa == imported_law(model, MATERIALS).e_mpa                # E는 소성 값과 무관하게 부피 가중 평균
    for load in (load_of(100.0, 0.05 / 100.0), load_of(1000.0, 1e-3, mass=2.0e-3, kind="initial_velocity")):
        assert not [i for i in load_issues(asm, law, load) if i.severity == "error"]
    check_laws(asm, elastic)                                                # 덱 재료 검사는 탄성 재료를 보지 않는다


def test_all_parts_kept_says_link_a_material(built):
    """모든 파트를 원본 카드 그대로(keep) 두면 "재료 :"처럼 빈 이름을 적지 않고 재료를 연결하라고 쉬운 말로 알린다."""
    model = built[2].imported
    kept = dataclasses.replace(model, parts=tuple(dataclasses.replace(p, material="", keep_e=p.keep_e or 1.0e4)
                                                  for p in model.parts))
    for elastic_ok in (False, True):
        with pytest.raises(MatfitError) as e:
            imported_law(kept, MATERIALS, elastic_ok=elastic_ok)
        assert (e.value.code, e.value.message) == (ErrorCode.INVALID_INPUT, NO_LINK_MSG)
        assert "재료 :" not in e.value.message


def test_shape_specimen_payload_has_no_imported_key(built):
    """원기둥·직육면체·원뿔대 조립의 저장·payload 바이트는 C4 전과 같다(새 칸은 기본값이면 빠진다)."""
    from tests.fixtures.compression import SPECIMENS
    for spec in SPECIMENS.values():
        assert "imported" not in to_jsonable(build_assembly(spec, JIG))
    assert "imported" in to_jsonable(built[2])
    assert isinstance(built[2], CompressionAssembly)
