"""단계 16 다단 블록(복합재) PKG — 데이터·검사·해시·3점/4점굽힘 형상·메쉬·TIED·덱·Mock·CHIT 거절(계약 §7)."""
from __future__ import annotations

import dataclasses
import json
import math

import numpy as np
import pytest

from ap_pkg_matfit.application._codec import decode
from ap_pkg_matfit.domain.chit_spec import package_geometry_hash
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import (
    Block, Layer, PackageSpec, build_geometry, package_height, setup_warnings, validate_package, validate_setup,
)
from ap_pkg_matfit.domain.hashing import canonical_json
from ap_pkg_matfit.domain.mesh import MeshSpec, mesh_hexa
from ap_pkg_matfit.plugins.test_types.compact_impact import CompactImpact
from ap_pkg_matfit.plugins.test_types.four_point import FourPointBending
from ap_pkg_matfit.plugins.test_types.three_point import ThreePointBending

from conftest import make_case

SPEC = MeshSpec(target_size_x_mm=0.5, target_size_y_mm=1.0, max_size_z_mm=0.1)


def pkg2(dx: float = 0.5, dy: float = 1.0, top=(6.0, 4.0)) -> PackageSpec:
    """바닥 14×12(sub 0.2) 위에 top 블록(top_die 0.1 + top_emc 0.2)."""
    return PackageSpec("pkg_b", 14.0, 12.0,
                       (Layer("sub", 0.2, "die"), Layer("top_die", 0.1, "die", block=1),
                        Layer("top_emc", 0.2, "emc", block=1)),
                       blocks=(Block("base", 14.0, 12.0), Block("top", top[0], top[1], 0, dx, dy)))


def pkg3() -> PackageSpec:
    """바닥 위에 나란히 3블록: a·b는 x=0에서 맞닿고(높이 0.25·0.2), c는 뒤쪽(높이 0.3)."""
    return PackageSpec("pkg_c", 14.0, 12.0, (
        Layer("sub", 0.2, "die"),
        Layer("a_die", 0.1, "die", block=1), Layer("a_emc", 0.15, "emc", block=1),
        Layer("b_emc", 0.2, "emc", block=2),
        Layer("c_die", 0.1, "die", block=3), Layer("c_emc", 0.2, "emc", block=3)),
        blocks=(Block("base", 14.0, 12.0), Block("a", 3.0, 4.0, 0, -1.5, -3.0), Block("b", 3.0, 4.0, 0, 1.5, -3.0),
                Block("c", 6.0, 4.0, 0, 0.0, 3.0)))


def setup(test: str = "bending.3point@1", **kw):
    c = dataclasses.replace(make_case(test), **kw)
    plugin = {"bending.3point@1": ThreePointBending, "bending.4point@1": FourPointBending,
              "impact.compact@1": CompactImpact}[test]
    return plugin().setup(c)


def paths(issues) -> list[str]:
    return [i.path for i in issues]


# ---------------------------------------------------------------- §1 데이터·JSON·해시

def test_defaults_are_omitted_from_json_and_hash():
    legacy = PackageSpec("p", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
    raw = canonical_json(legacy)
    assert b"blocks" not in raw and b'"block"' not in raw
    assert b'"block":1' in canonical_json(pkg2()) and b'"blocks"' in canonical_json(pkg2())


def test_json_round_trip_and_absent_fields_default():
    p = pkg2()
    assert decode(PackageSpec, json.loads(canonical_json(p))) == p
    data = json.loads(canonical_json(PackageSpec("p", 1.0, 1.0, (Layer("a", 0.1, "die"),))))
    back = decode(PackageSpec, data)
    assert back.blocks == () and back.layers[0].block == 0


def test_package_geometry_hash_blocks():
    p = pkg2()
    flat = dataclasses.replace(p, blocks=(), layers=tuple(dataclasses.replace(la, block=0) for la in p.layers))
    assert package_geometry_hash(p) != package_geometry_hash(flat)
    assert package_geometry_hash(pkg2(dx=0.6)) != package_geometry_hash(p)
    moded = dataclasses.replace(p, layers=tuple(dataclasses.replace(la, material_model="elastic")
                                                for la in p.layers))
    assert package_geometry_hash(moded) == package_geometry_hash(p)      # 재료 모드는 계속 넣지 않는다


def test_package_height_is_max_block_top():
    assert package_height(pkg2()) == pytest.approx(0.5)
    assert package_height(pkg3()) == pytest.approx(0.5)


# ---------------------------------------------------------------- §2 검사 표

def test_valid_block_packages_pass():
    assert validate_package(pkg2()) == ()
    assert validate_package(pkg3()) == ()


@pytest.mark.parametrize("dx,ok", [(4.0, True), (-4.0, True), (4.0 + 5e-10, True), (4.01, False), (-6.5, False)])
def test_offset_boundary(dx, ok):
    issues = validate_package(pkg2(dx=dx))
    assert (issues == ()) is ok, issues
    if not ok:
        assert paths(issues) == ["package.blocks[1].offset_x_mm"]


def test_overflow_message_has_excess_and_range():
    p = pkg2(dx=6.5, dy=0.0, top=(4.0, 4.0))
    (i,) = validate_package(p)
    assert i.code == ErrorCode.INVALID_INPUT and i.path == "package.blocks[1].offset_x_mm"
    assert i.message == "블록 top dx 6.5 mm: 놓이는 블록 base 엣지를 1.5 mm 넘는다 — 허용 −5.0 ~ 5.0 mm"
    (j,) = validate_package(pkg2(dx=0.0, dy=-4.5, top=(4.0, 4.0)))
    assert j.path == "package.blocks[1].offset_y_mm" and "0.5 mm 넘는다" in j.message and "−4.0 ~ 4.0" in j.message


def test_tiny_overflow_is_visible_in_message():
    # 한도 + 1e-6 mm: 소수 셋째 자리 반올림으로 "0.0 mm 넘는다"가 되지 않는다
    (i,) = validate_package(pkg2(dx=4.0 + 1e-6, dy=0.0))
    assert i.path == "package.blocks[1].offset_x_mm"
    assert i.message == "블록 top dx 4.0 mm: 놓이는 블록 base 엣지를 <0.001 mm 넘는다 — 허용 −4.0 ~ 4.0 mm"
    (j,) = validate_package(pkg2(dx=0.0, dy=-(4.0 + 1e-6)))
    assert j.path == "package.blocks[1].offset_y_mm" and "<0.001 mm 넘는다" in j.message
    (k,) = validate_package(pkg2(dx=4.0015, dy=0.0))
    assert "엣지를 0.002 mm 넘는다" in k.message                       # 보이는 넘침은 그대로 소수 셋째 자리


def test_size_larger_than_support_block():
    issues = validate_package(pkg2(top=(15.0, 4.0), dx=0.0))
    assert paths(issues) == ["package.blocks[1].length_mm"]
    issues = validate_package(pkg2(top=(6.0, 12.5), dy=0.0))
    assert paths(issues) == ["package.blocks[1].width_mm"]


def test_sibling_overlap_rejected_touching_allowed():
    p = pkg3()
    assert validate_package(p) == ()                                    # a·b는 x=0에서 맞닿음
    over = dataclasses.replace(p, blocks=p.blocks[:2] + (dataclasses.replace(p.blocks[2], offset_x_mm=1.4),)
                               + p.blocks[3:])
    issues = validate_package(over)
    assert paths(issues) == ["package.blocks[2]"] and "겹친다" in issues[0].message
    # 다른 블록 위의 블록은 형제가 아니다(겹침 검사 대상 아님)
    stacked = PackageSpec("s", 14.0, 12.0, (Layer("l0", 0.1, "die"), Layer("l1", 0.1, "die", block=1),
                                            Layer("l2", 0.1, "die", block=2)),
                          blocks=(Block("b0", 14.0, 12.0), Block("b1", 6.0, 6.0, 0), Block("b2", 2.0, 2.0, 1)))
    assert validate_package(stacked) == ()


def test_first_block_rules_and_on_block_range():
    p = pkg2()
    bad0 = dataclasses.replace(p, blocks=(Block("base", 13.0, 12.0, 0, 1.0, 0.0), p.blocks[1]))
    got = paths(validate_package(bad0))
    assert {"package.blocks[0].on_block", "package.blocks[0].offset_x_mm", "package.blocks[0].length_mm"} <= set(got)
    only_y = dataclasses.replace(p, blocks=(Block("base", 14.0, 12.0, -1, 0.0, 1.0), p.blocks[1]))
    assert paths(validate_package(only_y)) == ["package.blocks[0].offset_y_mm"]   # 넘친 필드 경로 그대로
    both = dataclasses.replace(p, blocks=(Block("base", 14.0, 12.0, -1, 0.5, 1.0), p.blocks[1]))
    assert paths(validate_package(both)) == ["package.blocks[0].offset_x_mm", "package.blocks[0].offset_y_mm"]
    self_ref = dataclasses.replace(p, blocks=(p.blocks[0], dataclasses.replace(p.blocks[1], on_block=1)))
    assert paths(validate_package(self_ref)) == ["package.blocks[1].on_block"]


def test_block_count_names_and_imported():
    p = pkg2()
    five = PackageSpec("f", 14.0, 12.0, tuple(Layer(f"l{k}", 0.1, "die", block=k) for k in range(5)),
                       blocks=(Block("b0", 14.0, 12.0),) + tuple(Block(f"b{k}", 1.0, 1.0, 0, 2.0 * k - 5.0, 0.0)
                                                                 for k in range(1, 5)))
    assert "package.blocks" in paths(validate_package(five))
    dup = dataclasses.replace(p, blocks=(p.blocks[0], dataclasses.replace(p.blocks[1], name="base")))
    assert "package.blocks" in paths(validate_package(dup))
    bad_name = dataclasses.replace(p, blocks=(p.blocks[0], dataclasses.replace(p.blocks[1], name="Top-1")))
    assert paths(validate_package(bad_name)) == ["package.blocks[1].name"]
    assert "package.blocks" in paths(validate_package(dataclasses.replace(p, kind="imported")))


def test_layer_counts_order_and_membership():
    p = pkg2()
    many = PackageSpec("m", 14.0, 12.0, tuple(Layer(f"a{i}", 0.1, "die") for i in range(10))
                       + tuple(Layer(f"b{i}", 0.1, "die", block=1) for i in range(10)),
                       blocks=(Block("lo", 14.0, 12.0), Block("hi", 6.0, 4.0, 0)))
    assert validate_package(many) == ()                                 # 블록마다 10개, 전체 20개(단일 한도 10 아님)
    eleven = dataclasses.replace(many, layers=many.layers + (Layer("b10", 0.1, "die", block=1),))
    assert paths(validate_package(eleven)) == ["package.blocks[1]"]
    empty = dataclasses.replace(p, layers=p.layers[:1])
    assert paths(validate_package(empty)) == ["package.blocks[1]"]
    unordered = dataclasses.replace(p, layers=(p.layers[1], p.layers[0], p.layers[2]))
    assert "package.layers" in paths(validate_package(unordered))
    out_of_range = dataclasses.replace(p, layers=p.layers[:2] + (dataclasses.replace(p.layers[2], block=2),))
    assert "package.layers[2].block" in paths(validate_package(out_of_range))
    same_name = dataclasses.replace(p, layers=p.layers[:2] + (dataclasses.replace(p.layers[2], name="sub"),))
    assert "package.layers" in paths(validate_package(same_name))
    total = PackageSpec("t", 14.0, 12.0, tuple(Layer(f"l{k}_{i}", 0.01, "die", block=k)
                                               for k in range(4) for i in range(11)),
                        blocks=(Block("b0", 14.0, 12.0),) + tuple(Block(f"b{k}", 2.0, 2.0, 0, 3.0 * k - 6.0, 0.0)
                                                                  for k in range(1, 4)))
    assert "package.layers" in paths(validate_package(total))           # 44 > 40


def test_layer_block_must_be_zero_without_blocks():
    p = PackageSpec("p", 14.0, 2.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc", block=1)))
    assert paths(validate_package(p)) == ["package.layers[1].block"]


# ---------------------------------------------------------------- §3 형상

@pytest.mark.parametrize("line", ["along_width", "along_length"])
@pytest.mark.parametrize("ori", ["front", "rear"])
def test_two_block_coordinates_and_jig_heights(ori, line):
    g = build_geometry(pkg2(), setup(orientation=ori, bend_line=line))
    base, top = g.blocks
    rear = ori == "rear"
    L, W = (12.0, 14.0) if line == "along_length" else (14.0, 12.0)
    assert (g.length_mm, g.width_mm) == (L, W) and g.flexure.width_mm == W
    assert g.flexure.thickness_mm == pytest.approx(0.5)
    assert (base.x0, base.x1, base.y0, base.y1) == (-L / 2, L / 2, 0.0, W)
    if line == "along_width":       # 중심 (dx, W/2 + dy), 크기 6×4
        x, y = (-2.5, 3.5), (5.0, 9.0)
    else:                           # (x, y) = (PKG y, PKG x): 중심 (dy, W/2 + dx), 크기 4×6
        x, y = (-1.0, 3.0), (4.5, 10.5)
    if rear:
        y = (W - y[1], W - y[0])
    assert (top.x0, top.x1) == pytest.approx(x) and (top.y0, top.y1) == pytest.approx(y)
    if rear:   # 180° 회전: 바닥 블록이 맨 위, 위 블록은 매달린다(층 순서 뒤집힘)
        assert base.layer_z == pytest.approx((0.3, 0.5)) and top.layer_z == pytest.approx((0.0, 0.2, 0.3))
        assert [la.name for la in top.layers] == ["top_emc", "top_die"] and top.part_ids == (3, 2)
    else:
        assert base.layer_z == pytest.approx((0.0, 0.2)) and top.layer_z == pytest.approx((0.2, 0.3, 0.5))
        assert [la.name for la in top.layers] == ["top_die", "top_emc"] and top.part_ids == (2, 3)
    assert g.layers == base.layers and g.layer_z == base.layer_z
    z = {j.name: j.center_z for j in g.jigs}
    assert z["punch"] == pytest.approx(0.5 + 0.01 + 1.0)
    assert z["support_left"] == z["support_right"] == pytest.approx((0.3 if rear else 0.0) - 1.0)


def test_punch_height_uses_blocks_within_radius():
    # 중심 z = max_b(top_b + √(R² − d_b²)) + gap(보완 12-14). R = 1, gap = 0.01, 가압선 x = 0, 바닥 윗면 0.2, top 0.5
    def pz(p: PackageSpec) -> float:
        return next(j for j in build_geometry(p, setup()).jigs if j.role == "punch").center_z
    assert pz(pkg2(dx=-3.0, top=(4.0, 4.0))) == pytest.approx(0.2 + 1.01)   # top x ∈ [−5, −1]: d = R → 0.5 < 1.2
    assert pz(pkg2(dx=-3.5, top=(4.0, 4.0))) == pytest.approx(0.2 + 1.01)   # [−5.5, −1.5]: 창 밖
    assert pz(pkg2(dx=-2.5, top=(4.0, 4.0))) == pytest.approx(0.5 + math.sqrt(0.75) + 0.01)   # [−4.5, −0.5]
    assert pz(pkg2(dx=-2.0, top=(4.0, 4.0))) == pytest.approx(0.5 + 1.01)   # [−4, 0]: x를 덮는다


def test_rear_support_line_step_rejected():
    with pytest.raises(MatfitError) as e:
        build_geometry(pkg2(dx=3.0), setup(orientation="rear"))        # top x ∈ [0, 6] ∩ [4, 6]
    (i,) = e.value.issues
    assert e.value.code == ErrorCode.INVALID_INPUT and i.path == "package.blocks[1]"
    assert i.message == "블록 top이 지지선 x=5에 걸린다 — dx 또는 span 조정"
    assert build_geometry(pkg2(dx=3.0), setup(orientation="front"))     # 전면은 지지가 바닥 블록 밑
    assert paths(validate_setup(pkg2(dx=3.0), setup(orientation="rear"))) == ["package.blocks[1]"]


def test_four_point_unequal_heights_rejected():
    g = build_geometry(pkg2(), setup("bending.4point@1"))
    zs = [j.center_z for j in g.jigs if j.role == "punch"]
    assert zs == pytest.approx([1.51, 1.51])
    with pytest.raises(MatfitError) as e:
        build_geometry(pkg2(dx=4.0), setup("bending.4point@1"))        # top x ∈ [1, 7]: 오른쪽 가압선만 위
    assert any("4점 가압선 아래 높이가 다르다" in i.message for i in e.value.issues)


def test_front_punch_over_block_edge_is_warning_only():
    p = pkg2(dx=2.0, top=(3.0, 4.0))                                    # top x ∈ [0.5, 3.5]: 엣지 0.5 ∈ (−1, 1)
    (w,) = setup_warnings(p, setup())
    assert w.severity == "warning" and w.message.startswith("가압선이 블록 모서리에 걸린다")
    assert w.path == "package.blocks[1]"
    assert validate_setup(p, setup()) == []
    assert build_geometry(p, setup())                                   # 검사 실패 아님
    assert setup_warnings(pkg2(), setup()) == []
    assert setup_warnings(pkg2(dx=-3.0, top=(4.0, 4.0)), setup()) == []      # 엣지 = x − R: 열린 구간 밖
    assert validate_setup(p, setup(orientation="rear")) == []
    assert setup_warnings(p, setup(orientation="rear")) == []           # 후면은 경고 없음


def test_block_package_only_for_bending():
    with pytest.raises(MatfitError) as e:
        build_geometry(pkg2(), setup("impact.compact@1"))
    assert any("3점·4점굽힘" in i.message for i in e.value.issues)


# ---------------------------------------------------------------- §4 메쉬

def _layer_nodes(m, part_ids) -> set[int]:
    return set(np.unique(m.elements[np.isin(m.element_part_ids, list(part_ids))]).tolist())


def _lines(m, part_id: int, axis: int) -> np.ndarray:
    """파트 절점의 격자선 좌표(반올림, 정렬)."""
    return np.unique(np.round(m.nodes[np.array(sorted(_layer_nodes(m, (part_id,)))) - 1][:, axis], 9))


def _check(m, name):
    return next(c for c in m.checks if c.name == name)


def _area(m, seg_name, nz_sign=None) -> float:
    s = next(x for x in m.segment_sets if x.name == seg_name)
    p = m.nodes[s.segments - 1]
    n = np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 1]) / 2.0
    if nz_sign is not None:
        n = n[np.sign(n[:, 2]) == nz_sign]
    return float(np.linalg.norm(n, axis=1).sum())


@pytest.mark.parametrize("ori", ["front", "rear"])
@pytest.mark.parametrize("make", [pkg2, pkg3], ids=["two", "three_side_by_side"])
def test_block_mesh_quality_tied_and_exposed_area(make, ori):
    p = make()
    g = build_geometry(p, setup(orientation=ori))
    m = mesh_hexa(g, SPEC)
    assert m.ok, [c for c in m.checks if not c.passed]
    names = [c.name for c in m.checks]
    assert names[-2:] == ["tied_interface", "min_inplane_size"]
    assert _check(m, "jacobian_positive").value > 0 and _check(m, "aspect_ratio").passed
    assert _check(m, "tied_interface").passed
    # 블록 사이 공유 절점 0
    owners = [_layer_nodes(m, b.part_ids) for b in g.blocks]
    for i in range(len(owners)):
        for j in range(i + 1, len(owners)):
            assert not owners[i] & owners[j]
    # TIED 세트: 301부터 2개씩
    tied = [(s.set_id, s.name) for s in m.segment_sets if s.name.startswith("tied_")]
    assert tied == [(301 + k, f"tied_{b.name}_{r}") for k, (b, r) in
                    enumerate((b, r) for b in g.blocks[1:] for r in ("slave", "master"))]
    # 드러난 윗면(후면은 밑면) 면적 = 바닥 블록 평면 면적, 옆면 = 위 블록 둘레 × 높이
    exposed, flat = ("specimen_bottom", "specimen_top") if ori == "rear" else ("specimen_top", "specimen_bottom")
    sign = -1 if ori == "rear" else 1
    assert _area(m, exposed, sign) == pytest.approx(14.0 * 12.0)
    side = sum(2 * ((b.x1 - b.x0) + (b.y1 - b.y0)) * (b.layer_z[-1] - b.layer_z[0]) for b in g.blocks[1:])
    assert _area(m, exposed, 0) == pytest.approx(side)
    assert _area(m, flat) == pytest.approx(14.0 * 12.0)
    # 층 파트 = 평탄 층 순서 1..N, 이름 = 층 이름
    assert [(q.part_id, q.name) for q in m.parts if q.role == "layer"] == [
        (i + 1, la.name) for i, la in enumerate(p.layers)]


@pytest.mark.parametrize("line", ["along_width", "along_length"])
def test_block_mesh_along_length_and_four_point(line):
    m = mesh_hexa(build_geometry(pkg2(), setup(bend_line=line)), SPEC)
    assert m.ok, [c for c in m.checks if not c.passed]
    m4 = mesh_hexa(build_geometry(pkg2(), setup("bending.4point@1")), SPEC)
    assert m4.ok, [c for c in m4.checks if not c.passed]


def _bend_block(line: str, name: str, x0: float, x1: float, y_off: float, y_size: float, on: int = 0) -> Block:
    """굽힘 좌표 x 범위 [x0, x1], y 중심 오프셋으로 블록을 만든다(along_length는 PKG x·y가 굽힘 y·x)."""
    sx, xc = x1 - x0, (x0 + x1) / 2.0
    if line == "along_width":
        return Block(name, sx, y_size, on, xc, y_off)
    return Block(name, y_size, sx, on, y_off, xc)


def _tower(line: str, x0: float, x1: float) -> PackageSpec:
    """2블록 탑: 바닥(윗면 0.2) 위 top(die 0.1 + emc 0.2, 윗면 0.5)이 굽힘 x ∈ [x0, x1]."""
    return PackageSpec("pkg_t", 14.0, 12.0,
                       (Layer("sub", 0.2, "die"), Layer("top_die", 0.1, "die", block=1),
                        Layer("top_emc", 0.2, "emc", block=1)),
                       blocks=(Block("base", 14.0, 12.0), _bend_block(line, "top", x0, x1, 1.0, 4.0)))


def _side_by_side(line: str, a: tuple[float, float], b: tuple[float, float]) -> PackageSpec:
    """바닥 위 나란히 3블록: a(윗면 0.5)·b(0.45)는 같은 띠, c(0.3)는 다른 띠에서 가압선을 덮는다."""
    return PackageSpec("pkg_s", 14.0, 12.0, (
        Layer("sub", 0.2, "die"), Layer("a_die", 0.1, "die", block=1), Layer("a_emc", 0.2, "emc", block=1),
        Layer("b_emc", 0.25, "emc", block=2), Layer("c_die", 0.1, "die", block=3)),
        blocks=(Block("base", 14.0, 12.0), _bend_block(line, "a", *a, -3.0, 4.0),
                _bend_block(line, "b", *b, -3.0, 4.0), _bend_block(line, "c", -3.0, 3.0, 3.0, 4.0)))


def _arc_clearances(m, g) -> list[tuple[float, float]]:
    """가압 원통마다 (메쉬 시편 절점 기준, 해석 윤곽 기준) 원호와 시편의 실제 최소 연직 간격.
    해석 윤곽: 굽힘 x에서 그 x를 덮는(닫힌 구간) 블록 윗면의 최댓값. 블록 윗면 조각마다 최솟값은 x 또는 엣지에서 나온다."""
    sn = m.nodes[np.unique(m.elements[m.element_part_ids < 100]) - 1]
    out = []
    for cyl in (j for j in g.jigs if j.role == "punch"):
        x, zc, r = cyl.center_x, cyl.center_z, cyl.radius
        near = sn[np.abs(sn[:, 0] - x) <= r + 1e-9]
        mesh_gap = float((zc - np.sqrt(np.maximum(0.0, r * r - (near[:, 0] - x) ** 2)) - near[:, 2]).min())
        xs = np.concatenate([np.linspace(x - r, x + r, 2001), [x],
                             [e for b in g.blocks for e in (b.x0, b.x1) if x - r <= e <= x + r]])
        h = np.array([max(b.layer_z[-1] for b in g.blocks if b.x0 <= v <= b.x1) for v in xs])
        true_gap = float((zc - np.sqrt(np.maximum(0.0, r * r - (xs - x) ** 2)) - h).min())
        out.append((mesh_gap, true_gap))
    return out


_EDGE_CASES = {
    # 이름: (PKG, 전면 경고 블록 이름) — 가압선 x = 0, R = 1
    "tower_edge_inside": (lambda ln: _tower(ln, 0.5, 3.5), ["top"]),        # 엣지 0.5 ∈ (−1, 1), x를 안 덮음
    "tower_edge_at_plus_r": (lambda ln: _tower(ln, 1.0, 3.5), []),          # 엣지 = x + R
    "tower_edge_at_minus_r": (lambda ln: _tower(ln, -3.5, -1.0), []),       # 엣지 = x − R
    "side_edges_inside": (lambda ln: _side_by_side(ln, (-3.5, -0.6), (0.5, 3.5)), ["a", "b"]),
    "side_edges_at_r": (lambda ln: _side_by_side(ln, (-3.5, -1.0), (1.0, 3.5)), []),
}


@pytest.mark.parametrize("ori", ["front", "rear"])
@pytest.mark.parametrize("line", ["along_width", "along_length"])
@pytest.mark.parametrize("case", list(_EDGE_CASES))
def test_punch_over_block_edge_mesh_passes_with_true_gap(case, line, ori):
    """가압선이 블록 모서리에 걸려도(엣지가 (x − R, x + R) 안, 엣지 = x ± R) 메쉬 검사가 모두 통과하고
    원호와 시편의 실제 최소 간격 = initial_gap이다(보완 12-14)."""
    make, warn = _EDGE_CASES[case]
    p, s = make(line), setup(orientation=ori, bend_line=line)
    g = build_geometry(p, s)
    m = mesh_hexa(g, SPEC)
    assert m.ok, [c for c in m.checks if not c.passed]
    gap = g.initial_gap_mm
    assert _check(m, "mid_span_gap").value <= 1e-9
    for mesh_gap, true_gap in _arc_clearances(m, g):
        assert abs(mesh_gap - gap) <= 1e-9 and abs(true_gap - gap) <= 1e-9
    got = [w.path for w in setup_warnings(p, s)]
    names = [b.name for b in p.blocks]
    assert got == ([f"package.blocks[{names.index(n)}]" for n in warn] if ori == "front" else [])


def test_block_dominating_at_exactly_x_plus_r_counts_in_gap():
    # R = 0.25: top 엣지 = x + R이고 top 윗면(0.5)이 바닥 + R(0.45)보다 높다 → 중심 z = 0.5 + gap,
    # 최소 간격은 원호 끝(x + R)의 top 모서리에서 난다(형상의 닫힌 구간 규칙과 같은 경계)
    s = setup(jig_overrides=(("punch_radius_mm", 0.25),))
    p = _tower("along_width", 0.25, 3.5)
    g = build_geometry(p, s)
    assert next(j for j in g.jigs if j.role == "punch").center_z == pytest.approx(0.5 + 0.01)
    assert setup_warnings(p, s) == []
    m = mesh_hexa(g, SPEC)
    assert m.ok, [c for c in m.checks if not c.passed]
    ((mesh_gap, true_gap),) = _arc_clearances(m, g)
    assert mesh_gap == pytest.approx(0.01, abs=1e-9) and true_gap == pytest.approx(0.01, abs=1e-9)


@pytest.mark.parametrize("ori", ["front", "rear"])
def test_four_point_punches_over_block_edges(ori):
    line = "along_width"                                                # 4점굽힘은 굽힘선 기본값만 쓴다
    s = setup("bending.4point@1", orientation=ori)                     # 가압선 x = ±2.5, R = 1
    p = _tower(line, -1.9, 1.9)                                         # 두 엣지가 각 창 안, d = 0.6으로 같다
    g = build_geometry(p, s)
    zl, zr = [j.center_z for j in g.jigs if j.role == "punch"]
    assert zl == pytest.approx(0.5 + (1.0 if ori == "rear" else 0.8) + 0.01) and zr == pytest.approx(zl)
    m = mesh_hexa(g, SPEC)
    assert m.ok, [c for c in m.checks if not c.passed]
    for mesh_gap, true_gap in _arc_clearances(m, g):
        assert abs(mesh_gap - 0.01) <= 1e-9 and abs(true_gap - 0.01) <= 1e-9
    uneven = _tower(line, -1.9, 2.0)                                    # d = 0.6 / 0.5: 중심 z 차이 ≈ 0.066 mm
    if ori == "rear":                                                   # 후면은 바닥 블록이 가압선을 향해 높이가 같다
        assert build_geometry(uneven, s)
        return
    with pytest.raises(MatfitError) as e:
        build_geometry(uneven, s)
    assert e.value.code == ErrorCode.INVALID_INPUT
    assert any(i.message.startswith("4점 가압선 아래 높이가 다르다") for i in e.value.issues)


def test_four_point_height_tolerance_is_1e6():
    s = setup("bending.4point@1")
    g = build_geometry(_tower("along_width", -1.9, 1.9 + 4e-7), s)     # 중심 z 차이 ≈ 3e-7 mm: 허용
    zl, zr = [j.center_z for j in g.jigs if j.role == "punch"]
    assert 1e-7 < abs(zl - zr) < 1e-6
    with pytest.raises(MatfitError) as e:                               # ≈ 3e-6 mm: INVALID
        build_geometry(_tower("along_width", -1.9, 1.9 + 4e-6), s)
    assert any(i.message.startswith("4점 가압선 아래 높이가 다르다") for i in e.value.issues)


def test_sliver_edge_line_not_inserted():
    near = PackageSpec("s", 14.0, 4.0, (Layer("lo", 0.2, "die"), Layer("hi", 0.2, "emc", block=1)),
                       blocks=(Block("base", 14.0, 4.0), Block("top", 13.94, 3.0, 0)))   # 엣지 ±6.97: 바닥 엣지와 0.03
    g = build_geometry(near, setup())
    m = mesh_hexa(g, SPEC)
    assert m.ok, [c for c in m.checks if not c.passed]
    base_x, top_x = _lines(m, 1, 0), _lines(m, 2, 0)
    assert 6.97 in top_x and -6.97 in top_x
    assert 6.97 not in base_x and -6.97 not in base_x                   # 0.03 mm 조각을 만들지 않는다
    assert np.diff(base_x).min() >= 0.5 * SPEC.target_size_x_mm - 1e-9
    base_y = _lines(m, 1, 1)
    assert 0.5 in base_y and 3.5 in base_y                               # 0.5 mm(= 0.5 × target_y)는 넣는다
    # 선을 뺀 경우 일부만 덮인 바닥 윗면 요소면은 specimen_top에 남는다(보완 12-14):
    # 해석값 ≤ 드러난 윗면 면적 ≤ 해석값 + 부분 덮임 요소면 면적
    top = g.blocks[1]
    q = m.nodes[next(x for x in m.segment_sets if x.name == "specimen_top").segments - 1]
    up = np.cross(q[:, 2] - q[:, 0], q[:, 3] - q[:, 1])[:, 2] > 0
    on_base = up & np.all(np.abs(q[:, :, 2] - g.blocks[0].layer_z[-1]) <= 1e-9, axis=1)
    fx0, fx1, fy0, fy1 = q[:, :, 0].min(1), q[:, :, 0].max(1), q[:, :, 1].min(1), q[:, :, 1].max(1)
    overlap = ((np.minimum(fx1, top.x1) - np.maximum(fx0, top.x0) > 1e-9)
               & (np.minimum(fy1, top.y1) - np.maximum(fy0, top.y0) > 1e-9))
    partial = on_base & overlap
    assert partial.any()                                                # 완전히 덮인 면은 빠지고 부분 덮임만 남음
    assert not (partial & (fx0 >= top.x0 - 1e-9) & (fx1 <= top.x1 + 1e-9)
                & (fy0 >= top.y0 - 1e-9) & (fy1 <= top.y1 + 1e-9)).any()
    partial_area = float(((fx1 - fx0) * (fy1 - fy0))[partial].sum())
    analytic = 14.0 * 4.0
    area = _area(m, "specimen_top", 1)
    assert analytic < area <= analytic + partial_area + 1e-9
    far = dataclasses.replace(near, blocks=(near.blocks[0], Block("top", 13.0, 3.0, 0)))
    mf = mesh_hexa(build_geometry(far, setup()), SPEC)
    fx = _lines(mf, 1, 0)
    assert 6.5 in fx and -6.5 in fx                                     # 조각이 아니면 공유 격자선


def test_min_inplane_size_flags_thin_elements():
    # 위 블록 엣지가 지지선 x=5에서 0.03 mm: 블록 안 필수 선(지그 x)과 엣지 사이 얇은 요소
    p = PackageSpec("t", 14.0, 4.0, (Layer("lo", 0.2, "die"), Layer("hi", 0.2, "emc", block=1)),
                    blocks=(Block("base", 14.0, 4.0), Block("top", 10.06, 3.0, 0)))
    m = mesh_hexa(build_geometry(p, setup()), SPEC)
    c = _check(m, "min_inplane_size")
    assert not c.passed and "블록 엣지와 지그 선이 가까워 얇은 요소" in c.detail and not m.ok


def test_small_radius_steel_block_mesh_passes():
    s = setup(support_material="steel", punch_material="steel",
              jig_overrides=(("punch_radius_mm", 0.05), ("support_radius_mm", 0.05)))
    for ori in ("front", "rear"):
        m = mesh_hexa(build_geometry(pkg2(), dataclasses.replace(s, orientation=ori)), SPEC)
        assert m.ok, [c for c in m.checks if not c.passed]
        assert m.quality.max_aspect_ratio <= SPEC.max_aspect_ratio * (1 + 1e-9)


def test_no_block_check_list_unchanged(geo3, small_spec):
    names = [c.name for c in mesh_hexa(geo3, small_spec).checks]
    assert "tied_interface" not in names and "min_inplane_size" not in names


# ---------------------------------------------------------------- §5 퇴화 비교

def test_degenerate_same_size_block_matches_single_stack():
    five = (Layer("l1", 0.1, "die"), Layer("l2", 0.15, "emc"), Layer("l3", 0.1, "die"), Layer("l4", 0.2, "emc"),
            Layer("l5", 0.12, "die"))
    one = PackageSpec("p", 14.0, 4.0, five)
    two = PackageSpec("p", 14.0, 4.0, five[:2] + tuple(dataclasses.replace(la, block=1) for la in five[2:]),
                      blocks=(Block("lo", 14.0, 4.0), Block("hi", 14.0, 4.0, 0)))
    s = setup()
    g1, g2 = build_geometry(one, s), build_geometry(two, s)
    assert [j.center_z for j in g1.jigs] == [j.center_z for j in g2.jigs]
    m1, m2 = mesh_hexa(g1, SPEC), mesh_hexa(g2, SPEC)
    assert m1.ok and m2.ok

    def centers(m):
        sel = m.element_part_ids < 100
        return m.nodes[m.elements[sel] - 1].mean(axis=1)
    c1, c2 = centers(m1), centers(m2)
    assert len(c1) == len(c2)
    assert {tuple(v) for v in np.round(c1, 9).tolist()} == {tuple(v) for v in np.round(c2, 9).tolist()}
    n1 = m1.nodes[np.unique(m1.elements[m1.element_part_ids < 100]) - 1]
    n2 = m2.nodes[np.unique(m2.elements[m2.element_part_ids < 100]) - 1]
    u, cnt = np.unique(np.round(n2, 9), axis=0, return_counts=True)
    assert {tuple(v) for v in np.unique(np.round(n1, 9), axis=0).tolist()} == {tuple(v) for v in u.tolist()}
    dup = u[cnt > 1]
    assert len(dup) and set(dup[:, 2].tolist()) == {round(g2.blocks[1].layer_z[0], 9)}   # TIED 면에서만 중복
    assert len(n2) - len(n1) == len(dup) == len(np.unique(next(
        s.segments for s in m2.segment_sets if s.name == "tied_hi_slave")))


# ---------------------------------------------------------------- §6 덱·Mock

def _sim_case(pkg, s):
    from ap_pkg_matfit.application.ports import SimulationCase
    from ap_pkg_matfit.domain.materials import ParameterSet
    from ap_pkg_matfit.plugins.materials.plastic_erosion import PlasticErosion
    from tests.fixtures.lsdyna_cases import BASE, card_ctx
    geo = build_geometry(pkg, s)
    mesh = mesh_hexa(geo, SPEC)
    assert mesh.ok, [c for c in mesh.checks if not c.passed]
    case = make_case(s.test_id)
    return SimulationCase("job.c1", case, s, geo, mesh, PlasticErosion().resolve(ParameterSet.of(BASE)), card_ctx())


def _deck(tmp_path, sc, target):
    from ap_pkg_matfit.domain.refs import WorkspaceRef
    from ap_pkg_matfit.infrastructure.files.project_files import LocalProjectFiles
    from ap_pkg_matfit.infrastructure.solvers.lsdyna.deck import LsDynaDeckBuilder
    from ap_pkg_matfit.infrastructure.solvers.lsdyna.material_cards import Mat024ErosionEncoder
    deck = LsDynaDeckBuilder(LocalProjectFiles(tmp_path), Mat024ErosionEncoder()).build(
        sc, sc.setup.output_request, WorkspaceRef(target))
    return deck, (tmp_path / deck.includes[0].path).read_text(encoding="utf-8")


@pytest.mark.parametrize("test", ["bending.3point@1", "bending.4point@1"])
def test_deck_tied_after_jig_contacts_and_mapping_unchanged(tmp_path, test):
    flat = PackageSpec("p", 14.0, 12.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
    s = setup(test)
    d0, t0 = _deck(tmp_path, _sim_case(flat, s), "flat")
    d1, t1 = _deck(tmp_path, _sim_case(pkg3(), s), "blocks")
    lines = t1.splitlines()
    auto = [i for i, ln in enumerate(lines) if ln == "*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE"]
    tied = [i for i, ln in enumerate(lines) if ln == "*CONTACT_TIED_SURFACE_TO_SURFACE"]
    assert len(auto) == t0.count("*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE") and len(tied) == 3
    assert max(auto) < min(tied)
    # 지그 접촉 순번(주석)·카드가 같은 순서
    assert [lines[i + 1] for i in auto] == [ln for ln in t0.splitlines() if ln.startswith("$# contact ")]
    cards = [lines[i + 3] for i in tied]
    assert [(int(c[:10]), int(c[10:20]), int(c[20:30]), int(c[30:40])) for c in cards] == [
        (301, 302, 0, 0), (303, 304, 0, 0), (305, 306, 0, 0)]
    assert [lines[i + 1] for i in tied] == ["$# tied a", "$# tied b", "$# tied c"]

    def forces(d):
        return [(c.channel, c.source, c.entity_id, c.sign) for c in d.output_mapping.channels
                if c.channel == "punch_force"]
    assert forces(d1) == forces(d0)
    assert d1.output_mapping.curves == d0.output_mapping.curves
    assert all(len(ln) <= 80 for ln in lines)


def test_mock_block_ei_at_punch_section():
    from ap_pkg_matfit.infrastructure.solvers.mock import _bending_ei, _deck_payload
    # 블록 1개(= 바닥 블록만)인 블록 경로는 단일 적층 식과 같은 EI
    flat = PackageSpec("p", 14.0, 12.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc")))
    single = dataclasses.replace(flat, blocks=(Block("only", 14.0, 12.0),))
    s = setup()
    e_flat = _bending_ei(_deck_payload(_sim_case(flat, s)))
    d_single = _deck_payload(_sim_case(single, s))
    assert "blocks" in d_single["geometry"] and d_single["geometry"]["section_x"] == 0.0
    assert _bending_ei(d_single) == pytest.approx(e_flat, rel=1e-12)
    # 2블록: 가압선 단면 = 바닥(폭 12, die 0.2) + top(폭 4, die 0.1 + emc 0.2) 변환단면
    from tests.fixtures.lsdyna_cases import BASE
    e_die, e_emc = BASE["die.static_e"], BASE["emc.static_e"]
    rects = [(e_die, 12.0, 0.0, 0.2), (e_die, 4.0, 0.2, 0.3), (e_emc, 4.0, 0.3, 0.5)]
    ea = sum(e * w * (z1 - z0) for e, w, z0, z1 in rects)
    zn = sum(e * w * (z1 - z0) * (z0 + z1) / 2 for e, w, z0, z1 in rects) / ea
    want = sum(e * (w * (z1 - z0) ** 3 / 12 + w * (z1 - z0) * ((z0 + z1) / 2 - zn) ** 2) for e, w, z0, z1 in rects)
    assert _bending_ei(_deck_payload(_sim_case(pkg2(), s))) == pytest.approx(want, rel=1e-12)
    # 가압선이 top을 지나지 않으면 바닥 블록만
    off = _deck_payload(_sim_case(pkg2(dx=-3.5, top=(4.0, 4.0)), s))
    assert _bending_ei(off) == pytest.approx(e_die * 12.0 * 0.2 ** 3 / 12, rel=1e-12)
    # 4점은 중앙 단면
    d4 = _deck_payload(_sim_case(pkg2(), setup("bending.4point@1")))
    assert d4["geometry"]["section_x"] == 0.0


def _section_ei(rects) -> float:
    ea = sum(e * w * (z1 - z0) for e, w, z0, z1 in rects)
    zn = sum(e * w * (z1 - z0) * (z0 + z1) / 2 for e, w, z0, z1 in rects) / ea
    return sum(e * (w * (z1 - z0) ** 3 / 12 + w * (z1 - z0) * ((z0 + z1) / 2 - zn) ** 2) for e, w, z0, z1 in rects)


def test_mock_block_ei_siblings_touching_at_punch_line_not_doubled():
    from ap_pkg_matfit.infrastructure.solvers.mock import _bending_ei, _deck_payload
    from tests.fixtures.lsdyna_cases import BASE
    e_die, e_emc = BASE["die.static_e"], BASE["emc.static_e"]
    s = setup()
    # pkg3: a x ∈ [−3, 0], b x ∈ [0, 3]가 가압선 x = 0에서 맞닿음, c x ∈ [−3, 3]
    d = _deck_payload(_sim_case(pkg3(), s))
    assert d["geometry"]["section_x"] == 0.0
    base = [(e_die, 12.0, 0.0, 0.2)]
    a = [(e_die, 4.0, 0.2, 0.3), (e_emc, 4.0, 0.3, 0.45)]
    b = [(e_emc, 4.0, 0.2, 0.4)]
    c = [(e_die, 4.0, 0.2, 0.3), (e_emc, 4.0, 0.3, 0.5)]
    want = (_section_ei(base + a + c) + _section_ei(base + b + c)) / 2.0      # EI(x − ε)·EI(x + ε) 평균
    got = _bending_ei(d)
    assert got == pytest.approx(want, rel=1e-12)
    assert got != pytest.approx(_section_ei(base + a + b + c), rel=1e-3)      # a·b 폭을 같은 띠에 두 번 세지 않음
    # 가압선이 블록 하나 안을 지나면 x ± ε 두 단면이 같아 값이 그대로다
    assert _bending_ei(_deck_payload(_sim_case(pkg2(), s))) == pytest.approx(
        _section_ei([(e_die, 12.0, 0.0, 0.2), (e_die, 4.0, 0.2, 0.3), (e_emc, 4.0, 0.3, 0.5)]), rel=1e-12)


def test_no_block_payload_has_no_block_keys():
    from ap_pkg_matfit.infrastructure.solvers.mock import _deck_payload
    from tests.fixtures.lsdyna_cases import small_case
    d = _deck_payload(small_case())
    assert set(d["geometry"]) == {"layers", "layer_z", "length_mm", "width_mm", "flexure"}


# ---------------------------------------------------------------- §6 소형충격 거절

def test_chit_rejects_block_packages():
    from chit_q2_helpers import fixed_parts, rig

    from ap_pkg_matfit.domain.chit_geometry import (
        BLOCK_CHIT_UNSUPPORTED_MSG, build_assembly, default_spec, validate_chit,
    )
    parts, cfg = rig()
    spec = default_spec(parts, cfg, "compression", "rear")
    p = PackageSpec("pk", 14.0, 14.0, (Layer("die", 0.2, "die"), Layer("emc", 0.3, "emc", block=1)),
                    blocks=(Block("base", 14.0, 14.0), Block("top", 6.0, 6.0, 0)))
    issues = validate_chit(spec, p)
    assert any(i.path == "package.blocks" and i.message == BLOCK_CHIT_UNSUPPORTED_MSG for i in issues)
    with pytest.raises(MatfitError) as e:
        build_assembly(cfg, fixed_parts(parts, cfg), spec, p)
    assert e.value.code == ErrorCode.INVALID_INPUT and e.value.message == BLOCK_CHIT_UNSUPPORTED_MSG
