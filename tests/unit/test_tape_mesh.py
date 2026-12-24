"""DCB·ENF 반폭 메쉬: 개수, 절점 공유, 부피, 세트, 검사(계약 stage27-tape-static §3·§8). 치수는 모두 일반 예시값이다."""
from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest

from ap_pkg_matfit.domain.tape_mesh import check_tape_mesh, mesh_assembly
from ap_pkg_matfit.domain.tape_static import (
    DcbJig,
    EnfJig,
    TapeMeshSpec,
    TapeStaticJig,
    build_assembly,
    default_coupon,
)

KINDS = ("dcb", "enf")


def assembly(kind, jig=TapeStaticJig(), **coupon):
    return build_assembly(dataclasses.replace(default_coupon(kind), **coupon), jig)


ASM = {k: assembly(k) for k in KINDS}
MESH = {k: mesh_assembly(a) for k, a in ASM.items()}


def part_elements(mesh, name):
    pid = next(p.part_id for p in mesh.parts if p.name == name)
    return mesh.elements[mesh.element_part_ids == pid]


def part_nodes(mesh, name):
    return set(part_elements(mesh, name).ravel().tolist())


def xyz(mesh, ids):
    return mesh.nodes[np.asarray(ids) - 1]              # 절점 ID는 1부터 빈 번호 없이 이어진다


def seg(mesh, name):
    return next(s for s in mesh.segment_sets if s.name == name)


def nset(mesh, name):
    return next(s for s in mesh.node_sets if s.name == name)


def volume(mesh, name):
    p = xyz(mesh, part_elements(mesh, name))            # 시편·블록은 직육면체 요소
    return float(np.prod(p.max(axis=1) - p.min(axis=1), axis=1).sum())


def area_and_normal(mesh, name):
    p = xyz(mesh, seg(mesh, name).segments)
    n = np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1]) / 2.0
    return p.mean(axis=1), n


# ---------------------------------------------------------------- 개수·번호·지문

def test_default_counts():
    q = MESH["dcb"].quality
    assert (q.n_elements, q.n_nodes) == (6510, 9264)
    m = MESH["enf"]
    specimen = m.element_part_ids < 101
    assert (int(specimen.sum()), len(np.unique(m.elements[specimen]))) == (4200, 6176)
    for m in MESH.values():
        assert m.ok and m.quality.min_scaled_jacobian > 0.99
        assert np.array_equal(m.node_ids, np.arange(1, len(m.nodes) + 1))
        assert np.array_equal(np.unique(m.elements), m.node_ids)            # 떠 있는 절점 없음


@pytest.mark.parametrize("kind", KINDS)
def test_same_input_same_fingerprint(kind):
    again = mesh_assembly(assembly(kind))
    assert again.fingerprint() == MESH[kind].fingerprint() and again.checks == MESH[kind].checks
    finer = mesh_assembly(assembly(kind, TapeStaticJig(mesh=TapeMeshSpec(size_x_mm=0.9))))
    assert finer.fingerprint() != MESH[kind].fingerprint()


def test_part_and_set_ids():
    d, e = MESH["dcb"], MESH["enf"]
    layers = [(1, "arm_lower", "layer", "arm", None), (2, "tape", "layer", "tape", None),
              (3, "arm_upper", "layer", "arm", None)]
    assert [dataclasses.astuple(p) for p in d.parts] == [
        *layers, (101, "block_lower", "jig", None, "block_lower"), (102, "block_upper", "jig", None, "block_upper")]
    assert [dataclasses.astuple(p) for p in e.parts] == [
        *layers, (4, "insert", "fixture", None, None),
        *[(101 + k, n, "jig", None, n) for k, n in enumerate(("support_left", "support_right", "punch"))]]
    faces = [(1, "specimen_top"), (2, "specimen_bottom"), (3, "crack_upper"), (4, "crack_lower")]
    assert [(s.set_id, s.name) for s in d.segment_sets] == faces
    assert [(s.set_id, s.name) for s in e.segment_sets] == [
        *faces, (11, "support_left_surface"), (12, "support_right_surface"), (13, "punch_surface")]
    assert [s.name for s in d.node_sets] == ["sym_y", "pin_upper", "pin_lower"]
    assert [s.name for s in e.node_sets] == ["sym_y", "mid_x", "support_left_inner", "support_right_inner",
                                             "punch_inner"]
    for m in (d, e):
        ids = [s.set_id for s in (*m.segment_sets, *m.node_sets)]
        assert len(set(ids)) == len(ids) and all(len(s.node_ids) == len(set(s.node_ids.tolist())) for s in m.node_sets)


# ---------------------------------------------------------------- 층과 균열부

@pytest.mark.parametrize("kind", KINDS)
def test_tape_joins_the_arms_and_the_crack_separates_them(kind):
    m, c = MESH[kind], ASM[kind].coupon
    lower, tape, upper = (part_nodes(m, n) for n in ("arm_lower", "tape", "arm_upper"))
    assert not lower & upper
    ny1 = 8                                             # 반폭 12.5 mm / 2 mm → 7요소
    line = round(c.length_mm - c.crack_length_mm) + 1
    assert len(tape & lower) == len(tape & upper) == line * ny1 and tape <= lower | upper
    p = xyz(m, part_elements(m, "tape"))
    assert p[:, :, 0].min() == c.crack_length_mm
    assert np.all(p[:, :4, 2] == 3.0) and np.allclose(p[:, 4:, 2], 3.2, rtol=0, atol=1e-12)


def test_insert_film_is_joined_to_the_lower_arm_only():
    m = MESH["enf"]
    film = part_nodes(m, "insert")
    assert len(film) == 2 * 46 * 8 and len(film & part_nodes(m, "arm_lower")) == 46 * 8
    assert not film & part_nodes(m, "arm_upper")
    assert not {i for i in film & part_nodes(m, "tape") if xyz(m, [i])[0, 2] > 3.1}       # 윗면은 균열 끝에서도 따로


@pytest.mark.parametrize("kind", KINDS)
def test_half_width_volumes(kind):
    m, c = MESH[kind], ASM[kind].coupon
    half = c.width_mm / 2.0
    want = {"arm_lower": c.length_mm * half * c.arm_thickness_mm, "arm_upper": c.length_mm * half * c.arm_thickness_mm,
            "tape": (c.length_mm - c.crack_length_mm) * half * c.tape_thickness_mm}
    if kind == "enf":
        want["insert"] = c.crack_length_mm * half * c.tape_thickness_mm
    else:
        want["block_lower"] = want["block_upper"] = 20.0 * half * 12.0
    for name, v in want.items():
        assert volume(m, name) == pytest.approx(v, rel=1e-9), name


@pytest.mark.parametrize("kind", KINDS)
def test_surface_sets_point_outward_and_cover_the_right_area(kind):
    m, c = MESH[kind], ASM[kind].coupon
    plate = c.length_mm * c.width_mm / 2.0
    covered = 20.0 * 12.5 if kind == "dcb" else 0.0     # 블록이 붙은 자리는 바깥 면이 아니다
    for name, sign, area in (("specimen_top", 1, plate - covered), ("specimen_bottom", -1, plate - covered),
                             ("crack_upper", -1, plate), ("crack_lower", 1, plate)):
        _, n = area_and_normal(m, name)
        assert np.all(sign * n[:, 2] > 0) and abs(n[:, 2].sum()) == pytest.approx(area), name
    at, _ = area_and_normal(m, "crack_lower")
    cracked = at[:, 0] < c.crack_length_mm
    assert np.allclose(at[~cracked, 2], 3.0) and np.allclose(at[cracked, 2], 3.2 if kind == "enf" else 3.0)


# ---------------------------------------------------------------- 하중·구속 세트

@pytest.mark.parametrize(("jig", "x", "z"), [
    (DcbJig(), 10.0, 6.0), (DcbJig(pin_height_mm=2.5), 10.0, 2.5),
    (DcbJig(load_mode="hinge", block_height_mm=2.0, pin_height_mm=2.0), 0.0, 2.0),
    (DcbJig(load_mode="hinge", block_height_mm=5.0, pin_height_mm=3.0), 0.0, 3.0)])
def test_pin_lines(jig, x, z):
    asm = assembly("dcb", TapeStaticJig(dcb=jig))
    m = mesh_assembly(asm)
    assert m.ok
    up, lo = xyz(m, nset(m, "pin_upper").node_ids), xyz(m, nset(m, "pin_lower").node_ids)
    assert len(up) == len(lo) == 8 and np.allclose(up[:, 0], x) and np.allclose(lo[:, 0], x)
    assert np.allclose(up[:, 2], asm.pin_z) and np.allclose(up[:, 2], 6.2 + z) and np.allclose(lo[:, 2], -z)
    assert np.allclose(up[:, 1], np.linspace(0.0, 12.5, 8)) and np.array_equal(up[:, 1], lo[:, 1])
    assert set(nset(m, "pin_upper").node_ids.tolist()) <= part_nodes(m, "block_upper")
    assert set(nset(m, "pin_lower").node_ids.tolist()) <= part_nodes(m, "block_lower")


@pytest.mark.parametrize("material", ["rigid", "steel"])
def test_symmetry_set_skips_rigid_rollers(material):
    m = mesh_assembly(assembly("enf", TapeStaticJig(enf=EnfJig(material=material))))
    sym = set(nset(m, "sym_y").node_ids.tolist())
    on_plane = set(m.node_ids[m.nodes[:, 1] == 0.0].tolist())
    rollers = part_nodes(m, "support_left") | part_nodes(m, "support_right") | part_nodes(m, "punch")
    assert sym == (on_plane - rollers if material == "rigid" else on_plane)


def test_roller_sets_and_mid_line_follow_the_offset():
    asm = assembly("enf", TapeStaticJig(enf=EnfJig(specimen_offset_mm=2.25, load_radius_mm=4.0)))
    m = mesh_assembly(asm)
    assert m.ok
    for cyl in asm.rollers:
        inner = xyz(m, nset(m, f"{cyl.name}_inner").node_ids)
        r = np.hypot(inner[:, 0] - cyl.center_x, inner[:, 2] - cyl.center_z)
        assert np.allclose(r, 0.7 * cyl.radius) and len(inner) * 2 == len(part_nodes(m, cyl.name))
        assert set(nset(m, f"{cyl.name}_inner").node_ids.tolist()) <= part_nodes(m, cyl.name)
        at, n = area_and_normal(m, f"{cyl.name}_surface")
        assert np.all(n[:, 0] * (at[:, 0] - cyl.center_x) + n[:, 2] * (at[:, 2] - cyl.center_z) > 0)
        assert set(seg(m, f"{cyl.name}_surface").segments.ravel().tolist()) <= part_nodes(m, cyl.name)
        n_arc = len(np.unique(np.round(at[:, 0], 9)))
        assert n_arc % 2 == 0 and math.pi * cyl.radius / n_arc <= 1.0
    mid = xyz(m, nset(m, "mid_x").node_ids)
    assert len(mid) == 8 and np.allclose(mid[:, 0], 57.75) and np.allclose(mid[:, 2], 6.2)       # 누름 롤러 아래
    assert set(nset(m, "mid_x").node_ids.tolist()) <= part_nodes(m, "arm_upper")


# ---------------------------------------------------------------- 기본값이 아닌 치수

COARSE, FINE = TapeMeshSpec(4.0, 5.0, 3), TapeMeshSpec(0.7, 1.3, 8)
COMBOS = [
    ("dcb", TapeStaticJig(mesh=COARSE), {}),
    ("dcb", TapeStaticJig(mesh=FINE), {}),
    ("dcb", TapeStaticJig(dcb=DcbJig("hinge", 17.3, 3.1, 3.1), mesh=COARSE), {"crack_length_mm": 51.7}),
    ("dcb", TapeStaticJig(dcb=DcbJig("hinge", 25.0, 2.0, 1.1, "aluminum"), mesh=FINE), {"tape_thickness_mm": 0.05}),
    ("dcb", TapeStaticJig(dcb=DcbJig("block", 12.7, 15.9, 9.3)), {"arm_thickness_mm": 1.6, "length_mm": 137.3}),
    ("dcb", TapeStaticJig(), {"tape_thickness_mm": 1.0, "width_mm": 20.0, "arm_thickness_mm": 6.35}),
    ("enf", TapeStaticJig(enf=EnfJig(specimen_offset_mm=3.3), mesh=COARSE), {}),
    ("enf", TapeStaticJig(enf=EnfJig(specimen_offset_mm=-2.7, material="steel"), mesh=FINE), {"crack_length_mm": 50.1}),
    ("enf", TapeStaticJig(enf=EnfJig(80.0, 3.0, 8.0, 40.0, 1.0, "aluminum")), {"arm_thickness_mm": 1.6}),
    ("enf", TapeStaticJig(enf=EnfJig(100.0, 2.5, 12.5, 25.0, -5.0, "steel"), mesh=TapeMeshSpec(1.0, 2.0, 3)),
     {"tape_thickness_mm": 0.05, "width_mm": 19.9, "crack_length_mm": 52.3}),
    ("enf", TapeStaticJig(enf=EnfJig(66.7, 5.0, 5.0)), {"length_mm": 101.1, "crack_length_mm": 41.3}),
]


@pytest.mark.parametrize(("kind", "jig", "size"), COMBOS)
def test_other_sizes_pass_every_check(kind, jig, size):
    asm = assembly(kind, jig, **size)
    m, c, spec = mesh_assembly(asm), asm.coupon, jig.mesh
    assert m.ok, [r for r in m.checks if not r.passed]
    assert not part_nodes(m, "arm_lower") & part_nodes(m, "arm_upper")
    arm = xyz(m, sorted(part_nodes(m, "arm_upper")))
    xs, ys, zs = (np.unique(arm[:, k]) for k in range(3))
    marks = [0.0, c.length_mm, asm.crack_tip_x, *(r.center_x for r in asm.rollers)]
    marks += [asm.pin_x, jig.dcb.block_length_mm] if kind == "dcb" else []
    assert all(np.abs(xs - v).min() <= 1e-9 for v in marks)
    assert np.diff(xs).max() <= spec.size_x_mm + 1e-9 and np.diff(ys).max() <= spec.size_y_mm + 1e-9
    assert ys[-1] == c.width_mm / 2.0 and len(zs) == spec.arm_elements + 1
    half = c.width_mm / 2.0
    assert volume(m, "arm_lower") == pytest.approx(c.length_mm * half * c.arm_thickness_mm, rel=1e-9)
    assert volume(m, "tape") == pytest.approx((c.length_mm - c.crack_length_mm) * half * c.tape_thickness_mm, rel=1e-9)
    if kind == "dcb":
        z = np.unique(xyz(m, sorted(part_nodes(m, "block_upper")))[:, 2])
        assert np.diff(z).max() <= 2.0 + 1e-9 and np.abs(z - asm.pin_z).min() <= 1e-9
        block = jig.dcb.block_length_mm * half * jig.dcb.block_height_mm
        assert volume(m, "block_lower") == pytest.approx(block, rel=1e-9)


# ---------------------------------------------------------------- 검사가 잘못된 메쉬를 잡는가

def failed(mesh, asm):
    return {c.name for c in check_tape_mesh(mesh, asm) if not c.passed}


def with_nodes(mesh, move):
    nodes = mesh.nodes.copy()
    move(nodes)
    return dataclasses.replace(mesh, nodes=nodes)


def with_elements(mesh, change):
    el = mesh.elements.copy()
    change(el)
    return dataclasses.replace(mesh, elements=el)


@pytest.mark.parametrize("kind", KINDS)
def test_check_names(kind):
    names = ["jacobian_positive", "aspect_ratio", "shared_interface_nodes", "crack_faces_separate", "tape_one_element"]
    assert [c.name for c in MESH[kind].checks] == names + (["roller_gap"] if kind == "enf" else [])
    assert not [c.detail for c in MESH[kind].checks if "bad_elements" in c.detail]          # 화면의 '자세히' 칸은 쉬운 말


def test_reversed_element_fails():
    m = MESH["dcb"]

    def flip(el):
        el[0] = np.concatenate([el[0, 4:], el[0, :4]])
    assert failed(with_elements(m, flip), ASM["dcb"]) == {"jacobian_positive"}


@pytest.mark.parametrize("kind", KINDS)
def test_split_interface_fails(kind):
    """위 팔을 테이프와 겹친 자리의 새 절점으로 바꾸면(절점 공유 없음) 잡는다."""
    m = MESH[kind]
    upper = m.element_part_ids == 3
    ids, inv = np.unique(m.elements[upper], return_inverse=True)
    el = m.elements.copy()
    el[upper] = inv.reshape(-1, 8) + len(m.nodes) + 1
    split = dataclasses.replace(m, elements=el, nodes=np.vstack([m.nodes, m.nodes[ids - 1]]),
                                node_ids=np.arange(1, len(m.nodes) + len(ids) + 1))
    assert "shared_interface_nodes" in failed(split, ASM[kind])


@pytest.mark.parametrize("kind", KINDS)
def test_joined_crack_faces_fail(kind):
    """균열부에서 위 팔 밑면 절점 하나를 아래쪽 절점과 합치면 잡는다."""
    m = MESH[kind]

    def corner(name, height):                           # x = y = 0 모서리에서 그 높이의 절점
        (i,) = [i for i in part_nodes(m, name) if np.allclose(xyz(m, [i])[0], (0.0, 0.0, height), rtol=0, atol=1e-9)]
        return i
    low, up = corner("insert", 3.2) if kind == "enf" else corner("arm_lower", 3.0), corner("arm_upper", 3.2)
    bad = with_elements(m, lambda el: np.copyto(el, low, where=el == up))
    assert "crack_faces_separate" in failed(bad, ASM[kind])


def test_wrong_crack_tip_and_tape_thickness_fail():
    asm = ASM["dcb"]
    assert failed(MESH["dcb"], dataclasses.replace(asm, crack_tip_x=65.0)) == {"crack_faces_separate"}
    thick = dataclasses.replace(asm, coupon=dataclasses.replace(asm.coupon, tape_thickness_mm=0.4))
    assert failed(MESH["dcb"], thick) == {"tape_one_element"}


@pytest.mark.parametrize(("name", "dz"), [("support_left", -1e-5), ("support_right", 1e-5), ("punch", 1e-5)])
def test_roller_gap_or_penetration_fails(name, dz):
    m = MESH["enf"]
    rows = np.array(sorted(part_nodes(m, name))) - 1

    def move(nodes):
        nodes[rows, 2] += dz
    bad = {c.name: c for c in check_tape_mesh(with_nodes(m, move), ASM["enf"])}["roller_gap"]
    assert not bad.passed and bad.value == pytest.approx(1e-5, rel=1e-3)


def test_sliver_elements_fail_aspect_ratio_with_advice():
    m = mesh_assembly(assembly("dcb", crack_length_mm=20.01))        # 블록 끝(20 mm)과 균열 끝이 거의 붙음
    bad = [c for c in m.checks if not c.passed]
    assert [c.name for c in bad] == ["aspect_ratio"] and "서로 떼세요" in bad[0].detail and not m.ok
