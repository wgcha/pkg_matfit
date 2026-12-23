"""DCB·ENF 테이프 시편과 지그의 반폭 육면체 메쉬와 검사(계약 stage27-tape-static §3). 순수 계산, 결정적(같은 입력 → 같은 지문).

- 반폭: y = 0 대칭면에서 폭의 절반만 만든다(하중 채널에 2를 곱한다). 두께 대칭은 쓰지 않는다.
- 파트: 1 `arm_lower`, 2 `tape`, 3 `arm_upper`, ENF 4 `insert`(균열부 삽입 필름), 지그 101부터(DCB `block_lower`·
  `block_upper`, ENF `support_left`·`support_right`·`punch`).
- 균열부: DCB는 비워 둔다. ENF는 필름을 아래 팔과만 절점을 나눠 써서 놓고 위 팔과는 떼어 둔다(접촉).
"""
from __future__ import annotations

import dataclasses
import math
from collections.abc import Sequence

import numpy as np

from .geometry import RigidCylinder
from .mesh import (
    _AR_REL_TOL,
    CheckResult,
    MeshQuality,
    MeshResult,
    NodeSet,
    PartInfo,
    SegmentSet,
    _axis,
    _fix_orientation,
    _fix_segments,
    _index_elements,
    _jig_block,
    _res,
    aspect_ratios,
    scaled_jacobians,
)
from .tape_stack import StackLayer, build_stack
from .tape_static import TapeAssembly

PART_IDS = {"arm_lower": 1, "tape": 2, "arm_upper": 3, "insert": 4}
JIG_PART_BASE = 101                     # 지그·블록 파트 ID = 101 + 순번
BLOCK_NAMES = ("block_lower", "block_upper")
SEG_SPECIMEN_TOP, SEG_SPECIMEN_BOTTOM, SEG_CRACK_UPPER, SEG_CRACK_LOWER = 1, 2, 3, 4
SEG_ROLLER_BASE = 11                    # `<롤러>_surface` = 11 + 순번
SET_SYM_Y, SET_PIN_UPPER, SET_PIN_LOWER, SET_MID_X = 201, 202, 203, 204
SET_ROLLER_INNER_BASE = 301             # `<롤러>_inner`(껍질 안쪽 면 절점) = 301 + 순번

MAX_BLOCK_SIZE_Z_MM = 2.0               # 블록 높이 방향 요소 크기 상한
ROLLER_SHELL_FRACTION = 0.3             # 롤러 껍질 두께 / 반지름
MAX_ASPECT_RATIO = 20.0                 # 팔·블록 종횡비 한도
ROLLER_GAP_TOL_MM = 1e-6
_TOL = 1e-9


def _axis_through(points: Sequence[float], size: float) -> np.ndarray:
    """주어진 점을 모두 지나고 그 사이를 `size` 이하로 고르게 나눈 눈금."""
    marks: list[float] = []
    for p in sorted(float(v) for v in points):
        if not marks or p - marks[-1] > _TOL:
            marks.append(p)
    return _axis(np.array(marks), size)


def _nearest(axis: np.ndarray, v: float) -> int:
    return int(np.argmin(np.abs(axis - v)))


def _roller(cyl: RigidCylinder, asm: TapeAssembly, offset: int) -> tuple[np.ndarray, ...]:
    """반원 껍질 롤러: (절점, 요소, 바깥 면, 안쪽 면 절점). 번호는 `offset`부터."""
    m = asm.jig.mesh
    n_arc = 2 * max(1, math.ceil(math.pi * cyl.radius / m.size_x_mm / 2.0 - 1e-9))
    ny = max(1, math.ceil((cyl.y_max - cyl.y_min) / m.size_y_mm - 1e-9))
    nodes, elements, surface = _jig_block(cyl, ny, offset, n_arc, ROLLER_SHELL_FRACTION)
    inner = offset + np.arange(len(nodes)).reshape(ny + 1, 2, n_arc + 1)[:, 0, :].ravel()
    return nodes, elements, surface, inner


def mesh_assembly(asm: TapeAssembly) -> MeshResult:
    """조립 형상의 메쉬. `sym_y` 세트에는 시편·블록과 탄성 롤러의 y = 0 절점이 들고 강체 롤러는 빠진다(강체 절점은 고정 카드를
    쓰지 않는다). `mid_x`는 누름 롤러 바로 아래의 위 팔 윗면 줄이다. 균열면 세트 3·4는 DCB에도 있다(덱은 ENF만 쓴다)."""
    c, jig, spec = asm.coupon, asm.jig, asm.jig.mesh
    dcb = c.kind == "dcb"
    arm, tip = float(c.arm_thickness_mm), asm.crack_tip_x
    z_tape, z_upper, top = arm, arm + float(c.tape_thickness_mm), c.total_thickness_mm
    block_len = float(jig.dcb.block_length_mm) if dcb else 0.0
    xs = _axis_through([0.0, float(c.length_mm), tip, asm.pin_x, block_len, *(r.center_x for r in asm.rollers)],
                       spec.size_x_mm)
    ys = _axis_through([0.0, float(c.width_mm) / 2.0], spec.size_y_mm)
    mid = (xs[:-1] + xs[1:]) / 2.0

    def upto(x: float) -> np.ndarray:
        return np.repeat((mid < x)[:, None], len(ys) - 1, axis=1)

    cracked, blocked = upto(tip), upto(block_len)
    full = np.ones_like(cracked)
    n_arm = spec.arm_elements
    layers = [StackLayer("arm_lower", tuple(np.linspace(0.0, arm, n_arm + 1).tolist()), full,
                         ("block_lower",) if dcb else ()),
              StackLayer("tape", (z_tape, z_upper), ~cracked, ("arm_lower",)),
              StackLayer("arm_upper", tuple(np.linspace(z_upper, top, n_arm + 1).tolist()), full, ("tape",))]
    if dcb:
        rise = _axis_through([0.0, float(jig.dcb.pin_height_mm), float(jig.dcb.block_height_mm)], MAX_BLOCK_SIZE_Z_MM)
        layers = [StackLayer("block_lower", tuple((0.0 - rise[::-1]).tolist()), blocked), *layers,
                  StackLayer("block_upper", tuple((top + rise).tolist()), blocked, ("arm_upper",))]
    else:
        layers.insert(2, StackLayer("insert", (z_tape, z_upper), cracked, ("arm_lower",)))
    stack = build_stack(xs, ys, layers)

    jig_names = BLOCK_NAMES if dcb else tuple(r.name for r in asm.rollers)
    part_of = PART_IDS | {name: JIG_PART_BASE + k for k, name in enumerate(jig_names)}
    nodes, elements = [stack.nodes], [stack.elements]
    part_ids = [np.array([part_of[la.name] for la in layers])[stack.layer_of]]
    crack_lower = stack.face("arm_lower", "top") if dcb else np.concatenate(
        [stack.face("insert", "top"), stack.face("arm_lower", "top", ~cracked)])
    segments = [SegmentSet(SEG_SPECIMEN_TOP, "specimen_top", stack.face("arm_upper", "top", ~blocked) + 1),
                SegmentSet(SEG_SPECIMEN_BOTTOM, "specimen_bottom", stack.face("arm_lower", "bottom", ~blocked) + 1),
                SegmentSet(SEG_CRACK_UPPER, "crack_upper", stack.face("arm_upper", "bottom") + 1),
                SegmentSet(SEG_CRACK_LOWER, "crack_lower", crack_lower + 1)]
    sym = [np.flatnonzero(stack.nodes[:, 1] == 0.0)]
    inner_sets: list[NodeSet] = []
    offset = len(stack.nodes)
    for k, cyl in enumerate(asm.rollers):
        rn, re, rs, inner = _roller(cyl, asm, offset)
        nodes.append(rn)
        elements.append(re)
        part_ids.append(np.full(len(re), JIG_PART_BASE + k))
        outward = rn[rs - offset].mean(axis=1) - np.array([cyl.center_x, 0.0, cyl.center_z])
        outward[:, 1] = 0.0
        segments.append(SegmentSet(SEG_ROLLER_BASE + k, f"{cyl.name}_surface",
                                   _fix_segments(rn, rs - offset, outward) + offset + 1))
        inner_sets.append(NodeSet(SET_ROLLER_INNER_BASE + k, f"{cyl.name}_inner", inner + 1))
        if cyl.material != "rigid":
            sym.append(offset + np.flatnonzero(rn[:, 1] == 0.0))
        offset += len(rn)

    node_sets = [NodeSet(SET_SYM_Y, "sym_y", np.concatenate(sym) + 1)]
    if dcb:
        ix, kz = _nearest(xs, asm.pin_x), _nearest(rise, float(jig.dcb.pin_height_mm))      # 아래 블록은 위아래가 뒤집혀 있다
        node_sets += [NodeSet(SET_PIN_UPPER, "pin_upper", stack.grids["block_upper"][kz, ix] + 1),
                      NodeSet(SET_PIN_LOWER, "pin_lower", stack.grids["block_lower"][-1 - kz, ix] + 1)]
    else:
        punch = asm.rollers[-1]
        node_sets.append(NodeSet(SET_MID_X, "mid_x", stack.grids["arm_upper"][-1, _nearest(xs, punch.center_x)] + 1))
        node_sets += inner_sets

    xyz = np.concatenate(nodes)
    conn = _fix_orientation(xyz, np.concatenate(elements))
    pid = np.concatenate(part_ids)
    material = {"arm_lower": c.arm_material, "tape": c.tape_material, "arm_upper": c.arm_material}
    parts = [PartInfo(part_of[n], n, "layer", material[n], None) for n in ("arm_lower", "tape", "arm_upper")]
    if not dcb:
        parts.append(PartInfo(part_of["insert"], "insert", "fixture", None, None))
    parts += [PartInfo(part_of[n], n, "jig", None, n) for n in jig_names]
    mesh = MeshResult(
        nodes=xyz,
        node_ids=np.arange(1, len(xyz) + 1),
        elements=conn + 1,
        element_ids=np.arange(1, len(conn) + 1),
        element_part_ids=pid,
        parts=tuple(parts),
        segment_sets=tuple(segments),
        node_sets=tuple(node_sets),
        quality=MeshQuality(len(xyz), len(conn), float(scaled_jacobians(xyz, conn).min()),
                            float(aspect_ratios(xyz, conn[_solid_mask(pid, asm)]).max())),
        checks=(),
    )
    return dataclasses.replace(mesh, checks=check_tape_mesh(mesh, asm))


# ---------------------------------------------------------------- 검사

def _solid_mask(part_ids: np.ndarray, asm: TapeAssembly) -> np.ndarray:
    """종횡비 한도를 볼 요소: 팔과 블록(테이프·필름은 얇을 수밖에 없고 롤러는 굽힘을 나르지 않는다)."""
    keep = [PART_IDS["arm_lower"], PART_IDS["arm_upper"]]
    if asm.coupon.kind == "dcb":
        keep += [JIG_PART_BASE, JIG_PART_BASE + 1]
    return np.isin(part_ids, keep)


def check_tape_mesh(mesh: MeshResult, asm: TapeAssembly) -> tuple[CheckResult, ...]:
    """메쉬 결과만 보고 형상과 맞는지 다시 검사한다(만든 과정은 믿지 않는다)."""
    dcb = asm.coupon.kind == "dcb"
    xyz, conn = mesh.nodes, _index_elements(mesh.nodes, mesh.elements, mesh.node_ids)
    elements = {p.name: conn[mesh.element_part_ids == p.part_id] for p in mesh.parts}
    used = {name: np.unique(e) for name, e in elements.items()}

    sj = scaled_jacobians(xyz, conn)
    out = [_res("jacobian_positive", bool(np.all(sj > 0)), float(sj.min()), "> 0",
                f"bad_elements={int(np.count_nonzero(~(sj > 0)))}")]

    solid = _solid_mask(mesh.element_part_ids, asm)
    ar = float(aspect_ratios(xyz, conn[solid]).max())
    ar_ok = ar <= MAX_ASPECT_RATIO * (1.0 + _AR_REL_TOL)
    thin = float(aspect_ratios(xyz, np.concatenate([elements[n] for n in ("tape", "insert") if n in elements])).max())
    detail = f"테이프·필름 최대 {thin:.4g}(한도 없음)"
    if not ar_ok:
        detail = f"팔·블록에 가늘고 긴 요소가 있습니다 — 요소 크기를 줄이거나 균열 끝·블록 끝·핀·롤러 자리를 서로 떼세요({detail})"
    out.append(_res("aspect_ratio", ar_ok, ar, f"<= {MAX_ASPECT_RATIO:g}", detail))

    # (층, 면, 그 면의 절점을 모두 나눠 써야 하는 이웃)
    bonds = [("tape", "bottom", "arm_lower"), ("tape", "top", "arm_upper")]
    bonds += [("block_lower", "top", "arm_lower"), ("block_upper", "bottom", "arm_upper")] if dcb else [
        ("insert", "bottom", "arm_lower")]
    loose = []
    for name, side, other in bonds:
        z = xyz[used[name], 2]
        plane = used[name][np.abs(z - (z.max() if side == "top" else z.min())) <= _TOL]
        n = int(np.count_nonzero(~np.isin(plane, used[other])))
        loose += [f"{name}/{other}: {n}개"] if n else []
    out.append(_res("shared_interface_nodes", not loose, float(len(loose)), "맞닿은 절점을 모두 나눠 씀", ", ".join(loose)))

    below = np.union1d(used["arm_lower"], used["insert"]) if "insert" in used else used["arm_lower"]
    joined = int(np.isin(used["arm_upper"], below).sum())
    early = int(np.count_nonzero(xyz[elements["tape"], 0].mean(axis=1) < asm.crack_tip_x))
    out.append(_res("crack_faces_separate", joined + early == 0, float(joined + early), "위아래 팔이 나눠 쓰는 절점 0",
                    f"나눠 쓴 절점 {joined}개, 균열부 테이프 요소 {early}개"))

    z0 = float(asm.coupon.arm_thickness_mm)
    tz = xyz[elements["tape"], 2] - z0
    tz[:, 4:] -= float(asm.coupon.tape_thickness_mm)
    n_bad = int(np.count_nonzero(np.abs(tz).max(axis=1) > _TOL))
    out.append(_res("tape_one_element", n_bad == 0, float(n_bad), "테이프 두께 방향 1요소(절점 1~4 아래, 5~8 위)",
                    f"bad_elements={n_bad}"))
    if asm.rollers:
        out.append(_check_roller_gap(xyz, used, asm))
    return tuple(out)


def _check_roller_gap(xyz: np.ndarray, used: dict[str, np.ndarray], asm: TapeAssembly) -> CheckResult:
    """롤러의 접촉 줄과 바로 앞 시편 표면 절점의 z 차이."""
    gaps: list[float] = []
    missing: list[str] = []
    for cyl in asm.rollers:
        support = cyl.role == "support"
        roller, arm = xyz[used[cyl.name]], xyz[used["arm_lower" if support else "arm_upper"]]
        line = arm[np.abs(arm[:, 0] - cyl.center_x) <= _TOL, 2]
        if not len(line):
            missing.append(f"{cyl.name}: x={cyl.center_x:.6g}에 시편 절점 없음")
            continue
        gaps.append(line.min() - roller[:, 2].max() if support else roller[:, 2].min() - line.max())
    worst = max((abs(g) for g in gaps), default=math.inf)
    return _res("roller_gap", not missing and worst <= ROLLER_GAP_TOL_MM, worst if math.isfinite(worst) else None,
                f"<= {ROLLER_GAP_TOL_MM:g} mm", ", ".join(missing))


__all__ = ["BLOCK_NAMES", "JIG_PART_BASE", "MAX_ASPECT_RATIO", "PART_IDS", "SEG_CRACK_LOWER", "SEG_CRACK_UPPER",
           "SEG_ROLLER_BASE", "SEG_SPECIMEN_BOTTOM", "SEG_SPECIMEN_TOP", "SET_MID_X", "SET_PIN_LOWER", "SET_PIN_UPPER",
           "SET_ROLLER_INNER_BASE", "SET_SYM_Y", "check_tape_mesh", "mesh_assembly"]
