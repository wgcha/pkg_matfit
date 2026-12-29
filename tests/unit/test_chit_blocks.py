"""단계 16 PR B: 다단 블록 PKG 소형충격(CHIT) 조립 형상·팁 꼭짓점·검사·메쉬(계약 stage16b §2·§3·§5·§8-2·3)."""
from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest
from chit_block_helpers import COMBOS, assemble, deep, mesh_for, side3, spec_for, tie, tower
from chit_q2_helpers import fixed_parts, package

from ap_pkg_matfit.domain.chit_geometry import (
    BLOCK_TIP_OUTSIDE_MSG,
    build_assembly,
    chit_geometry,
    chit_warnings,
    contact_block,
    local_to_canonical,
    validate_chit,
)
from ap_pkg_matfit.domain.chit_mesh import CHIT_INPLANE_HINT, mesh_chit
from ap_pkg_matfit.domain.chit_spec import ChitBlock, IdPlan, RigRecipe
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.geometry import Block, Layer, PackageSpec
from ap_pkg_matfit.domain.rig import to_canonical
from ap_pkg_matfit.domain.tests import JigProfile, LoadSpec, OutputRequest, TestSetup

R_CAP = 100.0        # 요약본 rig 기본 팁 캡 반경
TOL = 1e-9

# 블록별 (국소 중심 dx, dy, 길이, 폭)과 층별 (블록, z0, z1): 계약 좌표 규칙과 따로 손으로 적은 값
LAYOUTS = {
    "tower": (tower, [(0.0, 0.0, 14.0, 14.0), (1.0, -0.5, 6.0, 5.0)],
              {"die": (0, 0.0, 0.2), "emc": (0, 0.2, 0.5), "top_die": (1, 0.5, 0.65), "top_emc": (1, 0.65, 0.85)}),
    "side3": (side3, [(0.0, 0.0, 14.0, 14.0), (-3.0, 0.0, 5.0, 6.0), (3.0, 0.0, 5.0, 6.0)],
              {"sub": (0, 0.0, 0.2), "left_emc": (1, 0.2, 0.5), "right_die": (2, 0.2, 0.6)}),
}


def _box(asm, name):
    return next(b for b in asm.boxes if b.name == name)


def _sag(rho: float, R: float = R_CAP) -> float:
    return R - math.sqrt(R * R - rho * rho)


def _pcb_face(asm, side):
    pcb = _box(asm, "pcb")
    return pcb.hi[0] if side == "front" else pcb.lo[0]


# ---------------------------------------------------------------- 형상: 상자·layer_n·블록

@pytest.mark.parametrize("rot", [0, 90])
@pytest.mark.parametrize("load, side", COMBOS)
@pytest.mark.parametrize("name", sorted(LAYOUTS))
def test_block_boxes_follow_local_to_canonical(name, load, side, rot):
    make, centers, zr = LAYOUTS[name]
    pkg = make()
    asm, spec = assemble(pkg, load, side, placement={"rotation_deg": rot})
    n_face = _pcb_face(asm, side)
    for la in pkg.layers:
        k, z0, z1 = zr[la.name]
        cx, cy, L, W = centers[k]
        xs, ys = (7.0 + cx - L / 2, 7.0 + cx + L / 2), (7.0 + cy - W / 2, 7.0 + cy + W / 2)
        c = local_to_canonical(spec, pkg, n_face, np.array([[x, y, z] for x in xs for y in ys for z in (z0, z1)]))
        b = _box(asm, la.name)
        assert b.role == "layer" and b.material == la.material
        assert b.lo == pytest.approx(tuple(c.min(axis=0)), abs=TOL)
        assert b.hi == pytest.approx(tuple(c.max(axis=0)), abs=TOL)
    # 층 상자는 평탄 층 순서, layer_n = 블록 0 경계
    assert [b.name for b in asm.boxes if b.role == "layer"] == [la.name for la in pkg.layers]
    s = 1.0 if side == "front" else -1.0
    z_base = [0.0] + [zr[la.name][2] for la in pkg.layers if zr[la.name][0] == 0]
    assert asm.layer_n == pytest.approx(tuple(n_face + s * z for z in z_base), abs=TOL)
    assert [b.name for b in asm.blocks] == [bl.name for bl in pkg.blocks]
    for blk, cb in zip(pkg.blocks, asm.blocks):
        first = next(i for i, la in enumerate(pkg.layers) if la.block == cb.index)
        assert cb.first_layer == first and cb.on_block == blk.on_block
        assert asm.blocks[0].layer_n == asm.layer_n
        box = _box(asm, pkg.layers[first].name)
        assert (cb.a0, cb.a1, cb.b0, cb.b1) == pytest.approx((box.lo[1], box.hi[1], box.lo[2], box.hi[2]), abs=TOL)


def test_block_rect_formula_rotation_90_rear():
    """계약 식 그대로: rotation 90 → (u, v) = (−cy, cx), 길이·폭 교환, 후면 b = cb − v."""
    asm, spec = assemble(tower(dx=1.0, dy=-0.5), "compression", "rear", placement={"rotation_deg": 90})
    ca, cb = spec.placement.offset_a_mm, spec.placement.offset_b_mm
    top = asm.blocks[1]
    u, v = 0.5, 1.0                                      # (−cy, cx)
    assert (top.a0, top.a1) == pytest.approx((ca + u - 2.5, ca + u + 2.5))      # 폭 5가 a
    assert (top.b0, top.b1) == pytest.approx((cb - v - 3.0, cb - v + 3.0))      # 길이 6이 b, 후면 부호 −
    pcb_bot = _box(asm, "pcb").lo[0]
    assert top.layer_n == pytest.approx((pcb_bot - 0.5, pcb_bot - 0.65, pcb_bot - 0.85))
    assert asm.target == "pcb" and asm.tip.apex_n == pytest.approx(_box(asm, "pcb").hi[0] + spec.tip.initial_gap_mm)


# ---------------------------------------------------------------- 팁 꼭짓점

def test_apex_on_highest_block_over_axis():
    asm, spec = assemble(tower(), "compression", "front")
    pcb_top = _pcb_face(asm, "front")
    assert asm.target == "package"
    assert asm.tip.apex_n == pytest.approx(pcb_top + 0.85 + spec.tip.initial_gap_mm, abs=TOL)


def test_apex_curved_tip_block_beside_axis():
    """축은 낮은 바닥 블록 위, 더 높은 형제 블록이 축에서 0.5 mm: top − sag(0.5) + gap."""
    asm, spec = assemble(side3(), "compression", "front")
    pcb_top = _pcb_face(asm, "front")
    assert asm.tip.apex_n == pytest.approx(pcb_top + 0.6 - _sag(0.5) + spec.tip.initial_gap_mm, abs=TOL)


def test_apex_flat_tip_uses_max_top_in_disk():
    asm, spec = assemble(side3(), "bending", "front", tip={"cap_radius_mm": None})
    assert asm.tip.cap_radius is None
    assert asm.tip.apex_n == pytest.approx(_pcb_face(asm, "front") + 0.6 + spec.tip.initial_gap_mm, abs=TOL)


def test_apex_disk_is_closed_at_r():
    """d_b = r인 블록은 넣고(닫힌 범위) 조금 더 멀면 뺀다. 팁 지름 4(r = 2)."""
    asm, spec = assemble(side3(), "compression", "front", tip={"diameter_mm": 4.0, "offset_a_mm": -1.5})
    pcb_top = _pcb_face(asm, "front")
    gap = spec.tip.initial_gap_mm
    assert asm.blocks[2].a0 - asm.tip.center_a == pytest.approx(2.0, abs=1e-12)
    assert asm.tip.apex_n == pytest.approx(pcb_top + 0.6 - _sag(2.0) + gap, abs=TOL)
    far, _ = assemble(side3(), "compression", "front", tip={"diameter_mm": 4.0, "offset_a_mm": -1.5 - 1e-6})
    assert far.tip.apex_n == pytest.approx(pcb_top + 0.5 + gap, abs=TOL)       # 축을 덮는 왼쪽 블록 윗면


def test_apex_rear_is_pcb_top_plus_gap():
    for make in (tower, side3):
        asm, spec = assemble(make(), "bending", "rear")
        assert asm.tip.apex_n == pytest.approx(_box(asm, "pcb").hi[0] + spec.tip.initial_gap_mm)


# ---------------------------------------------------------------- 타점 한도·경고·후면 높이

@pytest.mark.parametrize("field, value", [("offset_a_mm", 7.0 + 1e-6), ("offset_b_mm", -7.01)])
def test_front_tip_outside_block0_rejected(field, value):
    parts, cfg, spec = spec_for("compression", "front", tip={field: value})
    issues = validate_chit(spec, tower())
    bad = [i for i in issues if i.path == f"chit.tip.{field}"]
    assert bad and bad[0].code == ErrorCode.INVALID_INPUT and BLOCK_TIP_OUTSIDE_MSG in bad[0].message
    with pytest.raises(MatfitError) as e:
        build_assembly(cfg, fixed_parts(parts, cfg), spec, tower())
    assert e.value.code == ErrorCode.INVALID_INPUT and any(i.path == f"chit.tip.{field}" for i in e.value.issues)


def test_tip_limit_closed_and_only_front_blocks():
    _p, _c, edge = spec_for("compression", "front", tip={"offset_a_mm": 7.0, "offset_b_mm": -7.0})
    assert validate_chit(edge, tower()) == ()                        # 외곽 경계(닫힌 범위)는 허용
    _p, _c, rear = spec_for("compression", "rear", tip={"offset_a_mm": 9.0})
    assert not [i for i in validate_chit(rear, tower()) if i.path.startswith("chit.tip")]
    _p, _c, flat = spec_for("compression", "front", tip={"offset_a_mm": 9.0})
    assert not [i for i in validate_chit(flat, package()) if i.path.startswith("chit.tip")]   # 블록 없는 경로 한도 없음


def test_edge_warning_when_contact_block_misses_axis():
    _p, _c, spec = spec_for("compression", "front")
    w = chit_warnings(spec, side3())
    assert len(w) == 1 and w[0].severity == "warning" and w[0].path == "package.blocks[2]"
    assert "팁이 블록 right 모서리에 먼저 닿는다" in w[0].message
    assert chit_warnings(spec, tower()) == ()                        # 축을 덮는 블록이 가장 높음
    assert chit_warnings(spec, package()) == ()                      # 블록 없음
    _p, _c, rear = spec_for("compression", "rear")
    assert chit_warnings(rear, side3()) == ()                        # 후면
    _p, _c, bad = spec_for("compression", "front", tip={"offset_a_mm": 9.0})
    assert chit_warnings(bad, side3()) == ()                         # 사양 오류가 있으면 경고 없음


def test_contact_block_tie_tolerance_prefers_covering_block():
    """최대 항에서 1e-9 안이면 동률: 축을 덮는 블록(d_b = 0)이 먼저, 그다음 작은 인덱스. 1e-9를 넘게 높으면 그 블록."""
    def blk(i: int, a0: float, a1: float, top: float) -> ChitBlock:
        return ChitBlock(f"b{i}", i, -1 if i == 0 else 0, a0, a1, -3.0, 3.0, i, (7.8, top) if i == 0 else (7.9, top))

    def pick(right_top: float, ta: float = -3.0) -> tuple[int, float, float] | None:
        blocks = (blk(0, -7.0, 7.0, 7.9), blk(1, -5.0, -1.0, 7.8 + (0.1 + 0.35)), blk(2, 1.0, 5.0, right_top))
        return contact_block(blocks, ta, 0.0, 20.0, None)

    left_top = 7.8 + (0.1 + 0.35)
    tie_right = 7.8 + (0.1 + 0.1 + 0.25)
    best = pick(tie_right)
    assert best == (1, max(left_top, tie_right), 0.0)                 # 덮는 왼쪽, 값은 최대 항(꼭짓점 식 그대로)
    assert pick(left_top + 0.9e-9)[0] == 1                              # 허용차 안: 덮는 블록
    hi = pick(left_top + 2e-9)
    assert hi[0] == 2 and hi[1] == left_top + 2e-9 and hi[2] == pytest.approx(4.0)   # 허용차 밖: 더 높은 모서리 블록
    assert pick(left_top, ta=0.0)[0] == 1                               # 둘 다 축 밖(d = 1) 동률 → 작은 인덱스
    assert contact_block((blk(0, -7.0, 7.0, 7.9),), 30.0, 0.0, 20.0, None) is None      # 원판에 드는 블록 없음


def test_apex_tie_no_false_edge_warning():
    """0.1 + 0.35(축을 덮는 left) vs 0.1 + 0.1 + 0.25(모서리 right), 평팁: 경고 없음, 꼭짓점 = 최대 항 + gap."""
    assert 0.1 + 0.35 < 0.1 + 0.1 + 0.25                # n_face = 0에서 right가 끝자리만 높다(예전 거짓 경고)
    tip = {"cap_radius_mm": None, "offset_a_mm": -3.0}
    _p, _c, spec = spec_for("compression", "front", tip=tip)
    assert chit_warnings(spec, tie()) == ()
    asm, spec = assemble(tie(), "compression", "front", tip=tip)
    tp = asm.tip
    best = contact_block(asm.blocks, tp.center_a, tp.center_b, tp.diameter, tp.cap_radius)
    assert best is not None and best[0] == 1 and best[2] == 0.0
    assert tp.apex_n == pytest.approx(_pcb_face(asm, "front") + 0.45 + spec.tip.initial_gap_mm, abs=TOL)
    assert tp.apex_n == max(b.layer_n[-1] for b in asm.blocks) + spec.tip.initial_gap_mm


def test_rear_sip_groove_depth_and_checks_use_max_top():
    """측면 SiP(층 합 0.9 > 최대 윗면 0.6): 홈 깊이·두께 검사는 최대 윗면 기준."""
    pkg = side3()
    _p, _c, spec = spec_for("compression", "rear")
    thin = dataclasses.replace(spec, plate=dataclasses.replace(spec.plate, thickness_mm=0.7))
    assert validate_chit(thin, pkg) == ()
    asm, _ = assemble(pkg, "compression", "rear", plate=thin.plate)
    plate = _box(asm, "bending_jig")
    assert plate.window_n0 == pytest.approx(0.7 - 0.6)
    assert min(b.lo[0] for b in asm.boxes if b.role == "layer") == pytest.approx(plate.window_n0)   # 가장 높은 블록만 닿음
    assert _box(asm, "left_emc").lo[0] > plate.window_n0 + 0.05                                     # 나머지는 떠 있다
    deep, _ = assemble(pkg, "compression", "rear", plate=dataclasses.replace(thin.plate, groove_offset_mm=0.05))
    assert _box(deep, "bending_jig").window_n0 == pytest.approx(0.7 - 0.6 - 0.05)                   # 음각 오프셋도 같은 기준
    w = spec.plate.groove_width_mm / 2
    assert (plate.window[0], plate.window[1]) == pytest.approx((spec.placement.offset_a_mm - w,
                                                                spec.placement.offset_a_mm + w))
    too_thin = dataclasses.replace(spec, plate=dataclasses.replace(spec.plate, thickness_mm=0.55))
    msg = [i.message for i in validate_chit(too_thin, pkg) if i.path == "chit.plate.thickness_mm"]
    assert msg and "0.6" in msg[0]
    _p, _c, bend = spec_for("bending", "rear")
    ok = dataclasses.replace(bend, supports=dataclasses.replace(bend.supports, thickness_mm=0.7))
    assert validate_chit(ok, pkg) == ()
    low = dataclasses.replace(bend, supports=dataclasses.replace(bend.supports, thickness_mm=0.55))
    assert any(i.path == "chit.supports.thickness_mm" for i in validate_chit(low, pkg))


def test_chit_geometry_block_package():
    parts, cfg, spec = spec_for("bending", "front")
    pkg = tower()
    recipe = RigRecipe("r1", "0" * 64, cfg, "0" * 64, False, True, tuple(fixed_parts(parts, cfg)), (),
                       pkg, "0" * 64, spec, IdPlan(), "", (), "")
    jig = JigProfile("jig.chit@1", "chit_impact", 1.0, 1.0, 1.0, initial_gap_mm=0.0)
    setup = TestSetup("impact.chit@1", "c1", jig, LoadSpec("initial_velocity", 2500.0, 2.6e-4, 5.6e-6),
                      OutputRequest(()), "front", None)
    geo = chit_geometry(recipe, setup)
    assert geo.layers == pkg.layers[:2] and geo.layer_z == pytest.approx((0.0, 0.2, 0.5))
    assert geo.flexure.thickness_mm == pytest.approx(0.85) and geo.blocks == ()
    assert geo.chit is not None and [b.name for b in geo.chit.blocks] == ["base", "top"]


# ---------------------------------------------------------------- 메쉬

def _layer_part_ids(mesh):
    return {p.name: p.part_id for p in mesh.parts if p.role == "layer"}


def _canon(mesh, asm):
    return to_canonical(asm.axis, asm.origin, mesh.nodes)


def _nodes_of(mesh, pids):
    return set(np.unique(mesh.elements[np.isin(mesh.element_part_ids, list(pids))]).tolist())


@pytest.mark.parametrize("load, side", COMBOS)
@pytest.mark.parametrize("make", [tower, side3, deep])
def test_block_mesh_passes_checks(make, load, side):
    pkg = make()
    mesh, plan, asm, _ = mesh_for(pkg, load, side)
    assert mesh.ok, [c for c in mesh.checks if not c.passed]
    ref, *_ = mesh_for(package(), load, side)
    names = [c.name for c in mesh.checks]
    assert names == [c.name for c in ref.checks] + ["tied_interface", "min_inplane_size"]
    # 블록 사이 공유 절점 0
    pid = _layer_part_ids(mesh)
    owners = [_nodes_of(mesh, [pid[la.name] for la in pkg.layers if la.block == k]) for k in range(len(pkg.blocks))]
    for i in range(len(owners)):
        for j in range(i + 1, len(owners)):
            assert not owners[i] & owners[j]
    # TIED 세트: set + 10 + 2(k − 1), master + 1, 기존 세트 뒤. slave 절점은 모두 자식 첫 경계 평면 위
    sets = {s.name: s for s in mesh.segment_sets}
    names = [s.name for s in mesh.segment_sets]
    canon = _canon(mesh, asm)
    idx = {int(v): k for k, v in enumerate(mesh.node_ids)}
    for k, blk in enumerate(pkg.blocks[1:], start=1):
        s, m = sets[f"tied_{blk.name}_slave"], sets[f"tied_{blk.name}_master"]
        assert (s.set_id, m.set_id) == (plan.set + 10 + 2 * (k - 1), plan.set + 11 + 2 * (k - 1))
        assert names.index(s.name) > names.index("tip_front")
        n_if = asm.blocks[k].layer_n[0]
        for seg in (s, m):
            pts = canon[[idx[int(v)] for v in np.unique(seg.segments)]]
            assert np.abs(pts[:, 0] - n_if).max() <= TOL
        # master 면은 자식 평면과 양의 면적으로 겹치고, 겹친 면적 합 = 자식 평면 면적
        c = asm.blocks[k]
        P = canon[np.vectorize(idx.get)(m.segments)]
        ov_a = np.minimum(P[:, :, 1].max(1), c.a1) - np.maximum(P[:, :, 1].min(1), c.a0)
        ov_b = np.minimum(P[:, :, 2].max(1), c.b1) - np.maximum(P[:, :, 2].min(1), c.b0)
        assert (ov_a > 0).all() and (ov_b > 0).all()
        assert float((ov_a * ov_b).sum()) == pytest.approx((c.a1 - c.a0) * (c.b1 - c.b0), rel=1e-12)


def test_curved_tip_over_lower_block_gap_exact_no_penetration():
    """곡면 팁 축이 낮은 바닥 블록 위, 더 높은 형제가 원판 안: 모든 층 절점에서 직접 잰 최소 간격 = gap, 관통 없음."""
    mesh, _plan, asm, spec = mesh_for(side3(), "compression", "front")
    gap = spec.tip.initial_gap_mm
    canon = _canon(mesh, asm)
    base = int(mesh.node_ids[0])                         # 생성 절점 ID = 기저 + 행 번호
    nodes = canon[[i - base for i in sorted(_nodes_of(mesh, _layer_part_ids(mesh).values()))]]
    tp = asm.tip
    rho = np.hypot(nodes[:, 1] - tp.center_a, nodes[:, 2] - tp.center_b)
    near = rho <= tp.diameter / 2 + 1e-9
    clear = tp.apex_n + (R_CAP - np.sqrt(R_CAP**2 - rho[near] ** 2)) - nodes[near, 0]
    assert clear.min() == pytest.approx(gap, abs=1e-9)
    assert (clear >= gap - 1e-9).all()
    # 최근접 절점은 오른쪽(높은) 블록 엣지 위: 바닥 블록 윗면 간격은 더 크다
    k = int(np.argmin(clear))
    assert nodes[near][k, 1] == pytest.approx(asm.blocks[2].a0)
    checks = {c.name: c for c in mesh.checks}
    assert checks["tip_gap"].passed and checks["tip_gap"].value == pytest.approx(gap, abs=1e-9)
    assert checks["penetration"].passed and checks["penetration"].value <= spec.mesh.gap_tolerance_mm
    # 메쉬 팁 꼭짓점 = 설계 꼭짓점
    tip_pid = next(p.part_id for p in mesh.parts if p.role == "impactor")
    tip_nodes = canon[[i - base for i in sorted(_nodes_of(mesh, [tip_pid]))]]
    assert tip_nodes[:, 0].min() == pytest.approx(tp.apex_n, abs=1e-12)


def test_flat_tip_over_lower_block_gap():
    mesh, _plan, asm, spec = mesh_for(side3(), "bending", "front", tip={"cap_radius_mm": None})
    c = {x.name: x for x in mesh.checks}
    assert mesh.ok and c["tip_gap"].value == pytest.approx(spec.tip.initial_gap_mm, abs=1e-9)
    top = max(n for b in asm.blocks for n in b.layer_n)
    assert asm.tip.apex_n - top == pytest.approx(spec.tip.initial_gap_mm, abs=TOL)


def test_unbonded_only_within_block():
    """블록 첫 층의 bonded=False는 무시(TIED로 묶임), 블록 안 비접합 경계(mid_die/mid_emc)만 절점이 갈라진다."""
    pkg = deep()
    mesh, _plan, asm, _ = mesh_for(pkg, "compression", "front")
    pid = _layer_part_ids(mesh)
    canon = _canon(mesh, asm)
    base = int(mesh.node_ids[0])

    def plane(name, n):
        ids = _nodes_of(mesh, [pid[name]])
        return {i for i in ids if abs(canon[i - base, 0] - n) <= TOL}

    mid = asm.blocks[1]
    assert not plane("mid_die", mid.layer_n[1]) & plane("mid_emc", mid.layer_n[1])      # 비접합: 따로
    assert plane("die", asm.layer_n[1]) == plane("emc", asm.layer_n[1])                  # 접합: 공유
    assert {c.name: c.passed for c in mesh.checks}["shared_interface_nodes"]


def test_tip_axis_near_block_edge_fails_min_inplane_size():
    """타점이 위 블록 엣지에서 0.02 mm 안쪽이면 팁 축 선이 얇은 요소를 만든다."""
    mesh, *_ = mesh_for(tower(), "compression", "front", tip={"offset_a_mm": -2.0 + 0.02})
    c = {x.name: x for x in mesh.checks}["min_inplane_size"]
    assert not c.passed and c.value == pytest.approx(0.02 / 0.25, rel=1e-6)
    assert CHIT_INPLANE_HINT in c.detail
    ok, *_ = mesh_for(tower(), "compression", "front", tip={"offset_a_mm": -1.0})
    assert {x.name: x for x in ok.checks}["min_inplane_size"].passed


def test_diagnose_hints_for_block_checks():
    """진단: min_inplane_size는 가장 얇은 요소 위치와 팁 오프셋 칸, tied_interface는 블록 안내(일반 문구가 아님)."""
    from ap_pkg_matfit.domain.chit_diagnose import diagnose

    mesh, _plan, asm, _spec = mesh_for(tower(), "compression", "front", tip={"offset_a_mm": -2.0 + 0.02})
    checks = tuple(dataclasses.replace(c, passed=False) if c.name == "tied_interface" else c for c in mesh.checks)
    issues = {i.check: i for i in diagnose(checks, asm, mesh, (), None, "compression")}
    thin = issues["min_inplane_size"]
    assert thin.fields[:2] == ("tip.offset_a_mm", "tip.offset_b_mm") and "팁 축" in thin.guide and thin.parts
    lo, hi = (to_canonical(asm.axis, asm.origin, np.array([p]))[0] for p in (thin.lo, thin.hi))
    a0, a1 = sorted((lo[1], hi[1]))
    assert a0 <= asm.tip.center_a <= a1 and a1 - a0 < 0.1          # 팁 축 선 옆 얇은 요소만
    tied = issues["tied_interface"]
    assert "놓이는 블록" in tied.guide and tied.lo is not None and not tied.guide.startswith("기준")


def test_axes_mx_pz_same_canonical():
    a_mesh, _p, a_asm, _ = mesh_for(tower(), "compression", "front", axis="-x")
    b_mesh, _p, b_asm, _ = mesh_for(tower(), "compression", "front", axis="+z")
    assert b_mesh.ok
    assert np.allclose(_canon(a_mesh, a_asm), _canon(b_mesh, b_asm), atol=1e-9)
    assert np.array_equal(a_mesh.elements, b_mesh.elements)


def _twin_and_flat():
    th = (0.2, 0.3, 0.1, 0.15, 0.2)
    names = ("l1", "l2", "l3", "l4", "l5")
    mats = ("die", "emc", "die", "emc", "emc")
    twin = PackageSpec("pkg_pop", 14.0, 14.0, tuple(Layer(n, t, m, block=0 if i < 2 else 1)
                                                    for i, (n, t, m) in enumerate(zip(names, th, mats))),
                       blocks=(Block("base", 14.0, 14.0), Block("twin", 14.0, 14.0, 0)))
    flat = PackageSpec("pkg_pop", 14.0, 14.0, tuple(Layer(n, t, m) for n, t, m in zip(names, th, mats)))
    return twin, flat


@pytest.mark.parametrize("side", ["front", "rear"])
def test_degenerate_twin_blocks_match_single_block(side):
    """같은 크기 2블록(2+3층) vs 1블록 5층: 요소 중심 집합·요소 수 같음, 절점은 TIED 면에서만 중복."""
    twin, flat = _twin_and_flat()
    mt, _p, at, _ = mesh_for(twin, "compression", side)
    mf, _p, af, _ = mesh_for(flat, "compression", side)
    assert mt.ok and mf.ok

    def layer_data(mesh, asm):
        canon = _canon(mesh, asm)
        base = int(mesh.node_ids[0])
        mask = np.isin(mesh.element_part_ids, list(_layer_part_ids(mesh).values()))
        centers = canon[mesh.elements[mask] - base].mean(axis=1)
        nodes = canon[sorted(i - base for i in np.unique(mesh.elements[mask]).tolist())]
        return np.round(centers, 9) + 0.0, np.round(nodes, 9) + 0.0

    ct, nt = layer_data(mt, at)
    cf, nf = layer_data(mf, af)
    assert len(ct) == len(cf)
    assert np.array_equal(np.unique(ct, axis=0), np.unique(cf, axis=0)) and len(np.unique(ct, axis=0)) == len(ct)
    uniq, counts = np.unique(nt, axis=0, return_counts=True)
    assert np.array_equal(uniq, np.unique(nf, axis=0)) and len(nf) == len(uniq)
    dup = uniq[counts > 1]
    assert counts.max() == 2 and len(dup) > 0
    assert np.abs(dup[:, 0] - at.blocks[1].layer_n[0]).max() <= 1e-9                    # TIED 면에서만


def test_mesh_rejects_package_mismatch_and_keeps_ids():
    """IdPlan 데이터 클래스는 그대로이고 contact 예약만 블록 TIED 수만큼 는다."""
    from ap_pkg_matfit.domain.chit_mesh import id_counts
    asm, _ = assemble(deep(), "compression", "rear")
    flat_asm, _ = assemble(package(), "compression", "rear")
    assert id_counts(asm, 10, 10, 1)["contact"] == 4 + 1 + 1 + 2
    assert id_counts(flat_asm, 10, 10, 1)["contact"] == 4 + 1 + 1
    assert asm.blocks and not flat_asm.blocks
    parts, cfg, spec = spec_for("compression", "rear")
    with pytest.raises(MatfitError):
        mesh_chit(asm, spec.mesh, IdPlan(), (), fixed_parts(parts, cfg), package=tower())
