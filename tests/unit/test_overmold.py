"""단계 34 오버몰드 — 데이터·해시·검사·격자·굽힘/소형충격 메쉬·TIED·덱·가상 솔버·중심 단면(계약 stage34-overmold.md)."""
from __future__ import annotations

import dataclasses
import json
import math

import numpy as np
import pytest
from chit_block_helpers import COMBOS, assemble, mesh_for, mid_map, sim_case, standin_bundle
from test_chit_blocks_deck import _contacts, _set_ids
from test_pkg_blocks import SPEC, _deck, _section_ei, _sim_case, setup

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.domain.chit_geometry import contact_block
from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import (
    Block,
    Layer,
    PackageSpec,
    build_geometry,
    mold_indices,
    package_height,
    setup_warnings,
    validate_package,
)
from ap_pkg_matfit.domain.hashing import canonical_json
from ap_pkg_matfit.domain.knowledge.stack import center_stack, stack_roles
from ap_pkg_matfit.domain.mesh import MeshSpec, mesh_hexa
from ap_pkg_matfit.domain.overmold import Solid, coincident_nodes, molded_mesh, thickness_lines
from ap_pkg_matfit.infrastructure.solvers.lsdyna import chit_deck

FINE = MeshSpec(target_size_x_mm=0.5, target_size_y_mm=0.5, max_size_z_mm=0.1)     # 얇은 접착층의 종횡비 한도 안
SUB, DIE, CAP = 0.2, 0.2, 0.45          # 기판, 다이, 몰딩(기판 윗면부터) 두께


def om(cap: float = CAP, size=(10.0, 9.0), die=(6.0, 5.0), at=(0.5, -0.3)) -> PackageSpec:
    """기판 14×14 위에 다이와, 그 다이를 감싸는 몰딩."""
    return PackageSpec("pkg_pop", 14.0, 14.0, (
        Layer("sub", SUB, "die"), Layer("die", DIE, "die", block=1), Layer("mold", cap, "emc", block=2)),
        blocks=(Block("sub", 14.0, 14.0), Block("die", *die, 0, *at), Block("mold", *size, 0, overmold=True)))


def full(cap: float = CAP) -> PackageSpec:
    """몰딩이 기판을 모두 덮는 PKG."""
    return om(cap, size=(14.0, 14.0))


def multi() -> PackageSpec:
    """몰딩 하나에 2단 다이(다이 접착층 포함), 몰딩 2층(다이 중간 높이에서 나뉨)."""
    return PackageSpec("pkg_pop", 14.0, 14.0, (
        Layer("sub", 0.2, "die"), Layer("daf", 0.06, "emc", block=1), Layer("die1", 0.14, "die", block=1),
        Layer("die2", 0.1, "die", block=2), Layer("mold_lo", 0.25, "emc", block=3), Layer("mold_hi", 0.2, "emc", block=3)),
        blocks=(Block("sub", 14.0, 14.0), Block("die1", 6.0, 6.0, 0, 1.0), Block("die2", 3.0, 3.0, 1, 0.5, 0.5),
                Block("mold", 12.0, 12.0, 0, overmold=True)))


def two_dies() -> PackageSpec:
    """몰딩 하나에 나란한 다이 둘(높이 다름)."""
    return PackageSpec("pkg_pop", 14.0, 14.0, (
        Layer("sub", 0.2, "die"), Layer("mold", 0.4, "emc", block=1), Layer("left", 0.1, "die", block=2),
        Layer("right", 0.25, "die", block=3)),
        blocks=(Block("sub", 14.0, 14.0), Block("mold", 13.0, 12.0, 0, overmold=True), Block("left", 4.0, 5.0, 0, -3.0),
                Block("right", 4.0, 5.0, 0, 3.0)))


ALL = {"om": om, "full": full, "exposed": lambda: om(DIE), "multi": multi, "two_dies": two_dies}


def swap(pkg: PackageSpec, k: int, **changes) -> PackageSpec:
    blocks = list(pkg.blocks)
    blocks[k] = dataclasses.replace(blocks[k], **changes)
    return dataclasses.replace(pkg, blocks=tuple(blocks))


def thick(pkg: PackageSpec, i: int, t: float) -> PackageSpec:
    layers = list(pkg.layers)
    layers[i] = dataclasses.replace(layers[i], thickness_mm=t)
    return dataclasses.replace(pkg, layers=tuple(layers))


def paths(issues) -> list[str]:
    return [i.path for i in issues]


# ---------------------------------------------------------------- §1 데이터·해시

def test_off_leaves_json_and_hash_unchanged():
    plain = PackageSpec("p", 14.0, 14.0, (Layer("a", 0.2, "die"), Layer("b", 0.2, "die", block=1)),
                        blocks=(Block("a", 14.0, 14.0), Block("b", 6.0, 5.0, 0)))
    assert b"overmold" not in canonical_json(plain)
    assert mold_indices(plain) == (-1, -1)
    # 켜지 않은 블록 PKG의 해시 = 새 필드를 넣기 전 main(e490527)에서 잰 값
    assert package_geometry_hash(plain) == PLAIN_HASH


PLAIN_HASH = "9db32a9ae8ee6388ade3d935b3883a56f149e8a4c27fb9bbbd38824eea78f714"


def test_json_round_trip_and_geometry_hash():
    p = om()
    data = json.loads(canonical_json(p))
    assert [b.get("overmold") for b in data["blocks"]] == [None, None, True]
    assert decode(PackageSpec, data) == p
    side_by_side = swap(p, 2, overmold=False)
    assert package_geometry_hash(p) != package_geometry_hash(side_by_side)


def test_mold_indices_follow_plane_and_stack():
    assert mold_indices(om()) == (-1, 2, -1)
    assert mold_indices(multi()) == (-1, 3, 3, -1)              # 다이 위에 쌓은 다이도 몰딩 안
    assert mold_indices(two_dies()) == (-1, -1, 1, 1)
    beside = PackageSpec("p", 14.0, 14.0, (*om().layers, Layer("chip", 0.1, "die", block=3)),
                         blocks=(*swap(om(), 2, length_mm=8.0).blocks, Block("chip", 1.0, 1.0, 0, 6.0)))
    assert validate_package(beside) == ()
    assert mold_indices(beside) == (-1, 2, -1, -1)              # 몰딩 옆의 부품은 밖
    on_top = PackageSpec("p", 14.0, 14.0, (*om().layers, Layer("pop", 0.1, "die", block=3)),
                         blocks=(*om().blocks, Block("pop", 4.0, 4.0, 2)))
    assert validate_package(on_top) == ()
    assert mold_indices(on_top) == (-1, 2, -1, -1)              # 몰딩 위에 놓은 부품도 밖


# ---------------------------------------------------------------- §2 검사

@pytest.mark.parametrize("name", sorted(ALL))
def test_valid_overmolds_pass(name):
    assert validate_package(ALL[name]()) == ()


def test_height_is_measured_from_substrate():
    assert package_height(om()) == pytest.approx(SUB + CAP)
    assert package_height(multi()) == pytest.approx(0.2 + 0.45)


def test_mold_lower_than_die_is_rejected_at_its_top_layer():
    (i,) = validate_package(om(0.15))
    assert i.path == "package.layers[2].thickness_mm" and i.code == ErrorCode.INVALID_INPUT
    assert "0.05 mm 이상" in i.message
    assert validate_package(om(DIE)) == ()                      # 같은 높이 = 드러난 다이
    (j,) = validate_package(thick(multi(), 5, 0.02))
    assert j.path == "package.layers[5].thickness_mm"           # 몰딩 맨 위 층


@pytest.mark.parametrize("change, word", [
    (dict(offset_x_mm=2.5), "밖으로"), (dict(length_mm=11.0), "밖으로"), (dict(offset_y_mm=-2.4), "밖으로")])
def test_die_leaving_the_mold_is_rejected(change, word):
    issues = validate_package(swap(om(), 1, **change))
    assert paths(issues) == ["package.blocks[2].overmold"] and word in issues[0].message


def test_mold_needs_a_die_and_cannot_be_the_base_or_nested():
    alone = PackageSpec("p", 14.0, 14.0, (Layer("a", 0.2, "die"), Layer("b", 0.4, "emc", block=1)),
                        blocks=(Block("a", 14.0, 14.0), Block("b", 6.0, 5.0, overmold=True, on_block=0)))
    assert paths(validate_package(alone)) == ["package.blocks[1].overmold"]
    assert "package.blocks[0].overmold" in paths(validate_package(swap(om(), 0, overmold=True)))
    on_die = swap(swap(multi(), 2, overmold=True), 2, length_mm=3.0)      # 몰딩 안 다이 위의 블록이 또 몰딩
    assert "package.blocks[2].overmold" in paths(validate_package(on_die))


def test_mold_layer_fully_taken_by_die_is_rejected():
    same = om(die=(10.0, 9.0), at=(0.0, 0.0))
    assert validate_package(same) == ()                         # 다이 위에 몰딩이 남는다
    assert paths(validate_package(om(DIE, die=(10.0, 9.0), at=(0.0, 0.0)))) == ["package.blocks[2].overmold"]


def test_unbonded_layer_inside_overmold_is_rejected():
    p = multi()
    layers = list(p.layers)
    layers[2] = dataclasses.replace(layers[2], bonded_to_below=False)
    assert paths(validate_package(dataclasses.replace(p, layers=tuple(layers)))) == ["package.layers[2].bonded_to_below"]


def test_dies_still_may_not_overlap_each_other():
    p = swap(two_dies(), 3, offset_x_mm=0.5)
    assert paths(validate_package(p)) == ["package.blocks[3]"]


# ---------------------------------------------------------------- §3 격자

def _volumes(points: np.ndarray, elements: np.ndarray) -> np.ndarray:
    p = points[elements]
    return np.prod(p[:, 6] - p[:, 0], axis=1)


def _free_area(points: np.ndarray, elements: np.ndarray) -> float:
    """한 요소에만 속한 면의 넓이 합(축에 맞춘 육면체). 절점을 공유하지 않는 자리가 있으면 겉넓이보다 커진다."""
    faces = np.concatenate([elements[:, f] for f in ([0, 1, 2, 3], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6],
                                                      [3, 0, 4, 7])])
    _, first, count = np.unique(np.sort(faces, axis=1), axis=0, return_index=True, return_counts=True)
    p = points[faces[first[count == 1]]]
    ext = np.sort(np.ptp(p, axis=1), axis=1)
    return float((ext[:, 1] * ext[:, 2]).sum())


def test_molded_mesh_volumes_keys_and_conformity():
    mold = Solid(0.0, 10.0, 0.0, 8.0, (0.0, 0.3, 0.6), (7, 8))
    die = Solid(2.0, 5.0, 1.0, 4.0, (0.0, 0.1, 0.4), (1, 2))
    m = molded_mesh(np.linspace(0, 10, 11), np.linspace(0, 8, 9), mold, [die], 0.15, 2)
    vol = _volumes(m.points, m.elements)
    got = {k: vol[m.keys == k].sum() for k in (1, 2, 7, 8)}
    assert got == pytest.approx({1: 9 * 0.1, 2: 9 * 0.3, 7: 80 * 0.3 - 9 * 0.3, 8: 80 * 0.3 - 9 * 0.1})
    assert (vol > 0).all() and coincident_nodes(m.points) == 0
    assert _free_area(m.points, m.elements) == pytest.approx(2 * 80 + 2 * (10 + 8) * 0.6)     # 겉면만 = 안쪽은 모두 공유
    # 면 법선: 밑면 −w, 윗면 +w, 옆면 바깥
    for faces, want in ((m.faces_low, (0, 0, -1)), (m.faces_high, (0, 0, 1)), *((f, (*n, 0)) for f, n in m.sides)):
        p = m.points[faces]
        n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 1])
        assert np.allclose(n / np.linalg.norm(n, axis=1)[:, None], want)


def test_thickness_lines_pass_boundaries_and_keep_minimum_elements():
    mold = Solid(0, 1, 0, 1, (0.0, 0.5), (1,))
    die = Solid(0.2, 0.8, 0.2, 0.8, (0.0, 0.05, 0.45), (2, 3))
    z = thickness_lines(mold, [die], 0.1, 2)
    for v in (0.0, 0.05, 0.45, 0.5):
        assert np.isclose(z, v).any()
    assert np.diff(z).max() <= 0.1 + 1e-9
    count = lambda a, b: int(((z > a + 1e-9) & (z < b - 1e-9)).sum()) + 1   # noqa: E731
    assert count(0.0, 0.05) >= 2 and count(0.45, 0.5) >= 2                   # 얇은 접착층과 다이 위 얇은 몰딩
    # 부동소수 끝자리만 다른 경계는 한 선으로 본다
    z = thickness_lines(Solid(0, 1, 0, 1, (0.0, 0.1 + 0.2), (1,)), [Solid(0, 0.5, 0, 0.5, (0.0, 0.3), (2,))], 1.0, 1)
    assert len(z) == 2


# ---------------------------------------------------------------- §3·§4 굽힘

def _part_volumes(mesh) -> dict[str, float]:
    row = {int(n): i for i, n in enumerate(mesh.node_ids.tolist())}
    el = np.vectorize(row.get)(mesh.elements)
    out = {}
    for p in mesh.parts:
        if p.role == "layer":
            e = el[mesh.element_part_ids == p.part_id]
            q = mesh.nodes[e]
            out[p.name] = float(np.prod(np.ptp(q, axis=1), axis=1).sum())
    return out


def _want_volumes(pkg: PackageSpec) -> dict[str, float]:
    """층 부피(손계산): 몰딩 층은 같은 높이에 있는 다이만큼 뺀다."""
    inside, rows, z = mold_indices(pkg), [], {}
    for la in pkg.layers:
        b = pkg.blocks[la.block]
        z0 = z.get(la.block, z.get(b.on_block, 0.0) if la.block else 0.0)
        z[la.block] = z0 + la.thickness_mm
        rows.append((la, z0, z[la.block], b.length_mm * b.width_mm))
    # 몰딩이 다이보다 앞 인덱스여도 놓이는 블록(기판)은 늘 먼저 나온다
    return {la.name: area * (z1 - z0) - sum(a * max(0.0, min(z1, c1) - max(z0, c0)) for lb, c0, c1, a in rows
                                            if inside[lb.block] == la.block)
            for la, z0, z1, area in rows}


@pytest.mark.parametrize("ori", ["front", "rear"])
@pytest.mark.parametrize("name", sorted(ALL))
def test_bending_mesh_volumes_checks_and_tied(name, ori):
    pkg = ALL[name]()
    if ori == "rear":                                            # 받침 접촉 폭에 몰딩 모서리가 걸리지 않게
        k = next(i for i, b in enumerate(pkg.blocks) if b.overmold)
        pkg = swap(pkg, k, length_mm=14.0)
    m = mesh_hexa(build_geometry(pkg, setup(orientation=ori)), FINE)
    assert m.ok, [c for c in m.checks if not c.passed]
    assert _part_volumes(m) == pytest.approx(_want_volumes(pkg), rel=1e-9)
    mold = next(b for b in pkg.blocks if b.overmold)
    tied = [s for s in m.segment_sets if s.name.startswith("tied_")]
    assert [s.name for s in tied] == [f"tied_{mold.name}_slave", f"tied_{mold.name}_master"]      # 다이 TIED는 없다
    row = {int(n): i for i, n in enumerate(m.node_ids.tolist())}
    p = m.nodes[np.vectorize(row.get)(tied[0].segments)]
    area = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 3] - p[:, 0]), axis=1).sum()
    assert area == pytest.approx(mold.length_mm * mold.width_mm)      # 묶음 밑면 전체(다이 자리 포함)


def test_bending_group_shares_all_inner_nodes():
    m = mesh_hexa(build_geometry(om(), setup()), SPEC)
    row = {int(n): i for i, n in enumerate(m.node_ids.tolist())}
    el = np.vectorize(row.get)(m.elements[np.isin(m.element_part_ids, [2, 3])])     # die + mold
    assert _free_area(m.nodes, el) == pytest.approx(2 * 90 + 2 * (10 + 9) * CAP)
    # 검사도 갈라진 절점을 잡는다: 다이–몰딩 계면 절점 하나를 복제
    from ap_pkg_matfit.domain.mesh import check_mesh
    geo = build_geometry(om(), setup())
    die, mold = (np.unique(m.elements[m.element_part_ids == k]) for k in (2, 3))
    shared = int(np.intersect1d(die, mold)[0])
    new = int(m.node_ids.max()) + 1
    elements = m.elements.copy()
    pick = m.element_part_ids == 2
    elements[pick] = np.where(elements[pick] == shared, new, elements[pick])
    broken = dataclasses.replace(m, nodes=np.vstack([m.nodes, m.nodes[row[shared]]]),
                                 node_ids=np.append(m.node_ids, new), elements=elements)
    bad = {c.name: c for c in check_mesh(broken, geo, SPEC) if not c.passed}
    assert "shared_interface_nodes" in bad and "mold/die" in bad["shared_interface_nodes"].detail


def test_rear_supports_touch_mold_when_it_covers_both_lines():
    g = build_geometry(full(), setup(orientation="rear"))
    r = g.jig.support_radius_mm
    assert [j.center_z for j in g.jigs if j.role == "support"] == pytest.approx([-r, -r])       # 몰딩 면 z = 0
    small = build_geometry(om(size=(7.0, 7.0)), setup(orientation="rear"))
    assert [j.center_z for j in small.jigs if j.role == "support"] == pytest.approx([CAP - r] * 2)   # 두 받침 사이: 기판 면
    for size in ((10.0, 9.0), (11.9, 9.0)):                      # 몰딩 모서리가 받침 접촉 폭(4~6) 안
        with pytest.raises(MatfitError) as e:
            build_geometry(om(size=size), setup(orientation="rear"))
        assert {i.path for i in e.value.issues} == {"package.blocks[2]"}
    assert build_geometry(om(size=(12.0, 9.0)), setup(orientation="rear"))


def test_no_edge_warning_for_die_inside_mold():
    # 다이 엣지 x = 0.5가 가압선 열린 구간 안이지만 몰딩 속이라 지그가 닿지 않는다
    p = om(die=(3.0, 5.0), at=(-1.0, 0.0))
    assert setup_warnings(p, setup()) == []
    bare = PackageSpec("p", 14.0, 14.0, p.layers[:2], blocks=p.blocks[:2])
    assert [i.path for i in setup_warnings(bare, setup())] == ["package.blocks[1]"]


def test_bending_deck_has_one_tied_card(tmp_path):
    d, text = _deck(tmp_path, _sim_case(full(), setup()), "om")
    assert text.count("*CONTACT_TIED_SURFACE_TO_SURFACE") == 1 and "$# tied mold" in text
    assert "tied_die" not in text
    assert all(len(ln) <= 80 for ln in text.splitlines())


# ---------------------------------------------------------------- §3·§4 소형충격

@pytest.mark.parametrize("load, side", COMBOS)
@pytest.mark.parametrize("name", sorted(ALL))
def test_chit_mesh_checks_and_volumes(name, load, side):
    pkg = ALL[name]()
    mesh, plan, asm, _spec = mesh_for(pkg, load, side)
    assert mesh.ok, [c for c in mesh.checks if not c.passed]
    assert _part_volumes(mesh) == pytest.approx(_want_volumes(pkg), rel=1e-6)
    assert tuple(b.mold for b in asm.blocks) == mold_indices(pkg)
    mold = next(b.name for b in pkg.blocks if b.overmold)
    assert [s.name for s in mesh.segment_sets if s.name.startswith("tied_")] == \
        [f"tied_{mold}_slave", f"tied_{mold}_master"]


def test_chit_contact_block_is_exposed_die():
    asm, _ = assemble(om(DIE), "compression", "front")
    t = asm.tip
    assert contact_block(asm.blocks, t.center_a, t.center_b, t.diameter, t.cap_radius)[0] == 1
    covered, _ = assemble(om(), "compression", "front")
    assert contact_block(covered.blocks, t.center_a, t.center_b, t.diameter, t.cap_radius)[0] == 2


@pytest.mark.parametrize("load, side", COMBOS)
def test_chit_deck_contacts_and_ids(load, side):
    b = standin_bundle(om(), load, side)
    assert b.mesh.ok, [c for c in b.mesh.checks if not c.passed]
    text = chit_deck.model_text(b.recipe, b.mesh, mid_map(b.recipe.ids.mid))
    got = _contacts(text)
    assert [t for _, _, t in got if t.startswith("matfit_block_")] == ["matfit_block_mold"]
    assert [c for _, c, _ in got] == [b.recipe.ids.contact + k for k in range(len(got))]       # 번호가 비지 않는다
    sets = {s.name: s.set_id for s in b.mesh.segment_sets}
    lines = text.splitlines()
    i = next(k for k, ln in enumerate(lines) if ln.endswith("matfit_block_mold"))
    assert [int(lines[i + 2][k:k + 10]) for k in (0, 10)] == [sets["tied_mold_slave"], sets["tied_mold_master"]]
    sids = _set_ids(text, "*SET_SEGMENT")
    assert len(sids) == len(set(sids)) and all(len(ln) <= 80 for ln in lines)


# ---------------------------------------------------------------- §5 가상 솔버·중심 단면

def test_mock_bending_ei_counts_die_volume_once():
    from ap_pkg_matfit.infrastructure.solvers.mock import _bending_ei, _deck_payload
    from tests.fixtures.lsdyna_cases import BASE
    e_die, e_emc = BASE["die.static_e"], BASE["emc.static_e"]
    got = _bending_ei(_deck_payload(_sim_case(full(), setup())))
    # 가압선 단면: 기판 14 폭, 다이 5 폭, 몰딩은 다이 옆 9 폭 + 다이 위 14 폭
    want = _section_ei([(e_die, 14.0, 0.0, 0.2), (e_die, 5.0, 0.2, 0.4), (e_emc, 9.0, 0.2, 0.4), (e_emc, 14.0, 0.4, 0.65)])
    assert got == pytest.approx(want, rel=1e-9)
    # 다이와 몰딩이 같은 재료면 한 덩어리 적층과 같다
    same = dataclasses.replace(full(), layers=(full().layers[0], dataclasses.replace(full().layers[1], material="emc"),
                                               full().layers[2]))
    flat = PackageSpec("p", 14.0, 14.0, (Layer("sub", 0.2, "die"), Layer("mold", CAP, "emc")))
    assert _bending_ei(_deck_payload(_sim_case(same, setup()))) == \
        pytest.approx(_bending_ei(_deck_payload(_sim_case(flat, setup()))), rel=1e-9)


@pytest.mark.parametrize("load, side", COMBOS)
def test_mock_chit_same_material_equals_solid_mold(load, side):
    from ap_pkg_matfit.infrastructure.solvers.mock import _deck_payload, _respond

    def curve(pkg):
        b = standin_bundle(pkg, load, side)
        out = _respond(_deck_payload(sim_case(b), b.recipe))
        return next(np.array(y) for n, _, _, y in out.curves if n == "force_time")

    p = om()
    same = dataclasses.replace(p, layers=(p.layers[0], dataclasses.replace(p.layers[1], material="emc"), p.layers[2]))
    solid = PackageSpec("pkg_pop", 14.0, 14.0, (p.layers[0], dataclasses.replace(p.layers[2], block=1)),
                        blocks=(p.blocks[0], dataclasses.replace(p.blocks[2], overmold=False)))
    assert curve(same) == pytest.approx(curve(solid), rel=1e-9)
    real = curve(p)
    assert np.isfinite(real).all() and real.max() > 0
    if (load, side) == ("compression", "front"):                 # 단단한 다이가 들어가면 더 단단하다
        assert real.max() > curve(solid).max()


def test_center_stack_cuts_mold_above_die():
    got = [(s.material, round(s.z_bottom, 9), round(s.thickness, 9), s.width) for s in center_stack(om())]
    assert got == [("die", 0.0, 0.2, 14.0), ("die", 0.2, 0.2, 5.0), ("emc", 0.4, 0.25, 9.0)]
    assert math.isclose(sum(s.thickness for s in center_stack(multi())), package_height(multi()))
    assert "top_cover" in stack_roles(om())["emc"]
    exposed = center_stack(om(DIE))
    assert [s.material for s in exposed] == ["die", "die"]
