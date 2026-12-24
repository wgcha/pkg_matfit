"""압축 시편·평판 메쉬(계약 stage29-compression §4.2): 세 모양(윗면이 넓은 원뿔대 포함)의 메쉬가 검사를 통과하고, 요소 수가
어림과 같고, 부피·겉넓이가 형상과 맞고, 평판이 시편에 틈 없이 닿는다. 검사는 틀린 메쉬를 알아본다."""
from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest

from ap_pkg_matfit.domain.compression_mesh import (
    CHECK_NAMES, PART_IDS, SEG_PLATEN_BOTTOM, SEG_PLATEN_TOP, SEG_SPECIMEN_SKIN, boundary_faces, check_compression_mesh,
    mesh_assembly,
)
from ap_pkg_matfit.domain.compression_spec import (
    CompressionJig, CompressionMeshSpec, CompressionSpecimen, build_assembly, estimate_elements, min_edge_mm,
    platen_divisions, volume,
)
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError

SPECS = {
    "cylinder": CompressionSpecimen("cylinder", 10.0, 10.0, material="al"),
    "box": CompressionSpecimen("box", 15.0, length_mm=10.0, width_mm=8.0, material="al"),
    "frustum": CompressionSpecimen("frustum", 10.0, 10.0, 8.0, material="al"),
    "wide_top": CompressionSpecimen("frustum", 10.0, 6.0, 10.0, material="al"),
}
MESHES: dict = {}


def built(name: str, size: float = 0.5):  # noqa: ANN201
    key = (name, size)
    if key not in MESHES:
        asm = build_assembly(SPECS[name], CompressionJig(mesh=CompressionMeshSpec(size)))
        MESHES[key] = asm, mesh_assembly(asm)
    return MESHES[key]


def hex_volumes(nodes: np.ndarray, conn: np.ndarray) -> np.ndarray:
    p = nodes[conn]
    vol = np.zeros(len(conn))
    for a, b, c, d in ((0, 1, 2, 6), (0, 2, 3, 6), (0, 3, 7, 6), (0, 7, 4, 6), (0, 4, 5, 6), (0, 5, 1, 6)):
        vol += np.einsum("ij,ij->i", np.cross(p[:, b] - p[:, a], p[:, c] - p[:, a]), p[:, d] - p[:, a]) / 6.0
    return vol


def quad_areas(nodes: np.ndarray, quads: np.ndarray) -> np.ndarray:
    p = nodes[quads]
    return 0.5 * np.linalg.norm(np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1]), axis=1)


def segments(mesh, sid: int) -> np.ndarray:  # noqa: ANN001
    return np.asarray(next(s for s in mesh.segment_sets if s.set_id == sid).segments) - 1


@pytest.mark.parametrize("name", list(SPECS))
def test_mesh_passes_its_checks(name):
    asm, mesh = built(name)
    assert mesh.ok and tuple(c.name for c in mesh.checks) == CHECK_NAMES
    checks = {c.name: c for c in mesh.checks}
    assert checks["jacobian_positive"].value > 0.5
    assert checks["platen_gap"].value == pytest.approx(0.0, abs=1e-12)
    assert checks["platen_margin"].value >= 1.0
    assert mesh.element_ids.size == estimate_elements(asm)                     # 어림이 정확하다(계약은 ±10 %)


def shortest_specimen_edge(mesh) -> float:  # noqa: ANN001
    """실제로 만든 시편 요소(육면체 12변)의 가장 짧은 변 mm."""
    conn = mesh.elements[mesh.element_part_ids == PART_IDS["specimen"]] - 1
    edges = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)]
    return min(float(np.linalg.norm(mesh.nodes[conn[:, a]] - mesh.nodes[conn[:, b]], axis=1).min()) for a, b in edges)


@pytest.mark.parametrize("name", ["cylinder", "frustum", "wide_top"])
@pytest.mark.parametrize("size", [0.3, 0.5, 1.0])
def test_min_edge_estimate_matches_the_mesh(name, size):
    """계산 단계 수 어림의 가장 짧은 변(분할식)이 실제 시편 요소의 가장 짧은 변과 같다(O-그리드 중심 칸, 약 0.45 × 크기)."""
    asm, mesh = built(name, size)
    shortest = shortest_specimen_edge(mesh)
    assert min_edge_mm(asm.specimen, size) == pytest.approx(shortest, rel=1e-9)
    assert shortest < 0.5 * size


@pytest.mark.parametrize("dims", [(15.0, 10.0, 8.0), (7.0, 9.3, 4.1), (3.0, 2.0, 2.5), (6.2, 6.2, 6.2)])
@pytest.mark.parametrize("size", [0.3, 0.7, 1.0])
def test_box_min_edge_matches_the_mesh(dims, size):
    """직육면체는 각 변 L을 ceil(L/크기)칸으로 고르게 나누므로 가장 짧은 변은 세 변의 L/칸 수 중 최소다(크기보다 짧을 수 있다).
    돌려준 값이 실제로 만든 메쉬의 가장 짧은 변과 같다."""
    h, length, width = dims
    spec = CompressionSpecimen("box", h, length_mm=length, width_mm=width, material="al")
    asm = build_assembly(spec, CompressionJig(mesh=CompressionMeshSpec(size)))
    got = min_edge_mm(spec, size)
    assert got == pytest.approx(shortest_specimen_edge(mesh_assembly(asm)), rel=1e-9)
    assert got <= size + 1e-12
    assert got == pytest.approx(min(v / math.ceil(v / size - 1e-9) for v in dims), rel=1e-12)


def test_box_min_edge_example():
    """9.3×4.1×7 mm, 크기 1 → 폭 4.1을 5칸으로 나눠 0.82 mm(예전처럼 크기 1을 돌리면 시간 간격을 약 22 % 크게 어림한다)."""
    spec = CompressionSpecimen("box", 7.0, length_mm=9.3, width_mm=4.1, material="al")
    assert min_edge_mm(spec, 1.0) == pytest.approx(0.82, rel=1e-12)
    assert min_edge_mm(SPECS["box"], 1.0) == 1.0                                # 나누어떨어지면 크기 그대로


@pytest.mark.parametrize("name", list(SPECS))
def test_volume_and_parts(name):
    asm, mesh = built(name)
    spec = asm.specimen
    conn = mesh.elements - 1
    vol = hex_volumes(mesh.nodes, conn)
    assert (vol > 0).all()                                                      # 모든 요소가 바로 놓였다
    got = vol[mesh.element_part_ids == PART_IDS["specimen"]].sum()
    assert got == pytest.approx(volume(spec), rel=5e-3)                         # 다각형 단면이라 조금 작다
    for pid in (PART_IDS["platen_bottom"], PART_IDS["platen_top"]):
        assert vol[mesh.element_part_ids == pid].sum() == pytest.approx(asm.platen_volume_mm3, rel=1e-12)
    assert [(p.part_id, p.name, p.role, p.material) for p in mesh.parts] == [
        (1, "specimen", "layer", "al"), (2, "platen_bottom", "jig", None), (3, "platen_top", "jig", None)]
    z = mesh.nodes[:, 2]
    spec_nodes = np.unique(conn[mesh.element_part_ids == PART_IDS["specimen"]])
    assert (z[spec_nodes].min(), z[spec_nodes].max()) == pytest.approx((0.0, spec.height_mm), abs=1e-12)


def test_frustum_end_diameters_are_exact():
    for name in ("frustum", "wide_top"):
        asm, mesh = built(name)
        spec, conn = asm.specimen, mesh.elements - 1
        pts = mesh.nodes[np.unique(conn[mesh.element_part_ids == PART_IDS["specimen"]])]
        r = np.hypot(pts[:, 0], pts[:, 1])
        for z, d in ((0.0, spec.diameter_mm), (spec.height_mm, spec.top_diameter_mm)):
            assert r[np.isclose(pts[:, 2], z)].max() == pytest.approx(d / 2.0, rel=1e-12)


@pytest.mark.parametrize("name", list(SPECS))
def test_segment_sets(name):
    asm, mesh = built(name)
    spec = asm.specimen
    assert [(s.set_id, s.name) for s in mesh.segment_sets] == [
        (SEG_SPECIMEN_SKIN, "specimen_skin"), (SEG_PLATEN_BOTTOM, "platen_bottom_face"), (SEG_PLATEN_TOP, "platen_top_face")]
    skin = segments(mesh, SEG_SPECIMEN_SKIN)
    if spec.shape == "box":
        want = 2 * (spec.length_mm * spec.width_mm + spec.height_mm * (spec.length_mm + spec.width_mm))
    else:
        a, b = spec.diameter_mm / 2.0, spec.top_diameter_mm / 2.0 if spec.shape == "frustum" else spec.diameter_mm / 2.0
        want = math.pi * (a * a + b * b) + math.pi * (a + b) * math.hypot(spec.height_mm, a - b)
    assert quad_areas(mesh.nodes, skin).sum() == pytest.approx(want, rel=5e-3)  # 시편 바깥 면 전체(옆면 포함)
    n = platen_divisions(asm)
    for sid, z in ((SEG_PLATEN_BOTTOM, 0.0), (SEG_PLATEN_TOP, spec.height_mm)):
        face = segments(mesh, sid)
        assert len(face) == n * n and np.allclose(mesh.nodes[face, 2], z)
        assert quad_areas(mesh.nodes, face).sum() == pytest.approx(asm.platen_mm ** 2, rel=1e-12)
    specimen_nodes = set(np.unique(skin).tolist())
    for sid in (SEG_PLATEN_BOTTOM, SEG_PLATEN_TOP):                             # 시편과 절점을 나누지 않는다
        assert not specimen_nodes & set(np.unique(segments(mesh, sid)).tolist())


def test_boundary_faces_of_one_and_two_cubes():
    one = np.array([[0, 1, 2, 3, 4, 5, 6, 7]])
    assert boundary_faces(one).shape == (6, 4)
    two = np.array([[0, 1, 2, 3, 4, 5, 6, 7], [4, 5, 6, 7, 8, 9, 10, 11]])
    assert boundary_faces(two).shape == (10, 4)                                 # 맞닿은 면은 빠진다


def test_mesh_is_deterministic_and_size_changes_it():
    _asm, a = built("cylinder")
    asm = build_assembly(SPECS["cylinder"], CompressionJig())
    assert mesh_assembly(asm).fingerprint() == a.fingerprint()
    _asm, coarse = built("cylinder", 1.0)
    assert coarse.fingerprint() != a.fingerprint() and coarse.element_ids.size < a.element_ids.size


def _moved(mesh, pid: int, dz: float):  # noqa: ANN001, ANN202
    idx = np.unique(mesh.elements[mesh.element_part_ids == pid] - 1)
    nodes = mesh.nodes.copy()
    nodes[idx, 2] += dz
    return dataclasses.replace(mesh, nodes=nodes)


def test_checks_catch_bad_meshes():
    asm, mesh = built("cylinder")
    lifted = {c.name: c for c in check_compression_mesh(_moved(mesh, PART_IDS["platen_top"], 0.01), asm)}
    assert not lifted["platen_gap"].passed and "떠 있거나 겹칩니다" in lifted["platen_gap"].detail
    flipped = mesh.elements.copy()
    flipped[0] = flipped[0][[4, 5, 6, 7, 0, 1, 2, 3]]
    bad = {c.name: c for c in check_compression_mesh(dataclasses.replace(mesh, elements=flipped), asm)}
    assert not bad["jacobian_positive"].passed and "뒤집히거나" in bad["jacobian_positive"].detail
    small = dataclasses.replace(asm, platen_mm=asm.platen_mm / 2.0)
    narrow = {c.name: c for c in check_compression_mesh(mesh_assembly(small), small)}
    assert not narrow["platen_margin"].passed and "다 덮지 못합니다" in narrow["platen_margin"].detail


def test_imported_models_are_not_meshed_yet():
    asm = dataclasses.replace(build_assembly(SPECS["cylinder"], CompressionJig()), specimen=None)
    with pytest.raises(MatfitError) as e:
        mesh_assembly(asm)
    assert e.value.code is ErrorCode.INVALID_INPUT and "가져온 모델" in e.value.message
