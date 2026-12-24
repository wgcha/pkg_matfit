"""듀폰 지그 시험이 함께 쓰는 메쉬 조각과 메쉬 검사(계약 stage28-tape-impact §6, stage30-tape-shear §4). 순수 계산, 결정적.

창판 → 테이프 → 지그 판은 늘 **눕힌 좌표**(지그 판을 받침 위에 눕힌 노멀 시험의 정준 좌표: 첫째 축 = 테이프 두께)에서 쌓는다.
지그 판을 놓는 방향마다 다른 것은 `JigPose` 하나로 받는다. 받침과 팁은 정준 좌표 (n, a, b)에서 따로 만들고 접촉으로 잇는다.
"""
from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np

from .chit_spec import IdPlan
from .dupont_spec import Box, DupontAssembly, DupontSpec
from .mesh import (
    _AR_REL_TOL,
    _EDGES,
    CheckResult,
    MeshQuality,
    MeshResult,
    NodeSet,
    PartInfo,
    SegmentSet,
    _res,
    aspect_ratios,
    scaled_jacobians,
)
from .opening import circle_gap
from .opening_mesh import RingBox, ring_block, ring_box
from .rig import IdUse, RigPart, to_global
from .rig_blocks import ID_KINDS, ID_LIMIT, _axis, _box_block, _hex_volumes, _overlaps, _tip_block, resolve_ids
from .tape_stack import StackLayer, build_stack

# (파트 이름, 역할). 파트 ID = ids.part + 순번, 시험 조건 재료(층이 아닌 파트) = ids.mid + MID_FIXTURE_OFFSET + 그 안의 순번
PARTS: tuple[tuple[str, str], ...] = (
    ("support_left", "fixture"), ("support_right", "fixture"), ("jig_plate", "fixture"), ("panel", "layer"),
    ("tape", "layer"), ("tip", "impactor"))
MID_FIXTURE_OFFSET = 100
N_FIXTURE_MATERIALS = 4                 # 받침 둘, 지그 판, 팁
N_CONTACTS = 4                          # k0 받침 밑면, k1 지그 판 자리, k2 팁, k3 창판 윗면 ↔ 지그 판 밑면
# 세트 ID = ids.set + 아래 값. 뒤의 둘은 덱이 쓰는 파트 세트의 자리다
SET_SUPPORT_BOTTOM, SET_SUPPORT_TOP, SET_PLATE_SEAT, SET_PLATE_BOTTOM, SET_PANEL_TOP, SET_TIP_FRONT = range(6)
SET_TIP_HISTORY, SET_TAPE_PAIRS, SET_RIG_MOUNT, SET_SENSOR_PARTS = range(6, 10)
N_SETS = 10

SUPPORT_LINE_GAP_MM = 0.5               # 받침 안쪽 모서리는 다른 격자선과 이보다 멀 때만 격자선으로 넣는다
GAP_TOL_MM = 1e-4                       # 맞닿음·겹침 허용차(= 소형충격의 처음 값)
_TOL = 1e-9
# 요소의 아래(첫째 축 −)·위(첫째 축 +)·셋째 축 + 쪽 면, 바깥 법선. 정준 좌표와 눕힌 좌표에서 같다
_LOW, _HIGH, _FAR = (0, 3, 2, 1), (4, 5, 6, 7), (3, 7, 6, 2)


@dataclass(frozen=True, slots=True)
class JigPose:
    """지그 판을 놓는 방향마다 다른 것. `lay`는 정준 좌표를 눕힌 좌표로, `place`는 그 반대로 옮긴다(점 (…, 3))."""
    lay: Callable[[np.ndarray], np.ndarray]
    place: Callable[[np.ndarray], np.ndarray]
    seat: Literal["bottom", "top"]                 # 지그 판이 받침에 닿는 면(눕힌 좌표): 눕힌 판은 bottom, 세운 판은 top
    sets: tuple[tuple[str, str, int], ...]         # 면 세트: (이름, `stack_mesh`가 만든 면, 번호 = ids.set + 이 값)


# ---------------------------------------------------------------- 격자

def _merged(points: Sequence[float]) -> list[float]:
    """반올림 차이만 있는 점을 하나로 합친 오름차순 목록."""
    out: list[float] = []
    for p in sorted(float(v) for v in points):
        if not out or p - out[-1] > _TOL:
            out.append(p)
    return out


def _span(box: Box, k: int) -> tuple[float, float]:
    """상자의 한 방향 범위(k = 0 n, 1 a, 2 b)."""
    return float(box[0][k]), float(box[1][k])


def _stack_axes(asm: DupontAssembly) -> tuple[np.ndarray, np.ndarray, RingBox]:
    """창판·테이프·지그 판이 함께 쓰는 a·b 격자와, 지그 판에서 비울 상자(원형 = 고리의 상자, 사각 = 구멍)."""
    mesh, hole = asm.spec.mesh, asm.spec.jig_plate.opening
    marks: list[list[float]] = []
    for k in (1, 2):
        outer, inner = _span(asm.tape_outer, k), _span(asm.tape_inner, k)
        marks.append([*_span(asm.plate, k), *_span(asm.panel, k), *outer, *inner])
    if hole.shape == "circle":
        limits = (*_span(asm.tape_inner, 1), *_span(asm.tape_inner, 2))
        window = ring_box(hole, asm.hole_center, limits, mesh.metal_size_mm, *marks)
    else:
        (ca, cb), ha, hb = asm.hole_center, hole.size_a_mm / 2.0, hole.size_b_mm / 2.0  # type: ignore[operator]
        window = RingBox(ca - ha, ca + ha, cb - hb, cb + hb)
    marks[0] += [window.a0, window.a1]
    marks[1] += [window.b0, window.b1]
    for edge in (_span(asm.supports[0], 1)[1], _span(asm.supports[1], 1)[0]):
        if min(abs(edge - v) for v in marks[0]) > SUPPORT_LINE_GAP_MM:
            marks[0].append(edge)
    axes = []
    for k, lines in zip((1, 2), marks):
        for lo, hi in zip(_span(asm.tape_outer, k), _span(asm.tape_inner, k)):       # 띠의 바깥 변 → 안쪽 변
            lines += np.linspace(lo, hi, mesh.tape_width_elements + 1).tolist()
        pts = _merged(lines)
        axes.append(_axis(pts[0], pts[-1], mesh.metal_size_mm, pts))
    return axes[0], axes[1], window


def _inside(xs: np.ndarray, ys: np.ndarray, a: tuple[float, float], b: tuple[float, float]) -> np.ndarray:
    """가운데가 이 범위 안에 있는 격자 칸."""
    x, y = (xs[:-1] + xs[1:]) / 2.0, (ys[:-1] + ys[1:]) / 2.0
    return np.outer((x > a[0]) & (x < a[1]), (y > b[0]) & (y < b[1]))


def _touching(xs: np.ndarray, ys: np.ndarray, box: Box) -> np.ndarray:
    """위에서 볼 때 상자와 겹치는 격자 칸."""
    (a0, a1), (b0, b1) = _span(box, 1), _span(box, 2)
    return np.outer((xs[:-1] < a1 - _TOL) & (xs[1:] > a0 + _TOL), (ys[:-1] < b1 - _TOL) & (ys[1:] > b0 + _TOL))


def _over(quads: np.ndarray, boxes: Sequence[Box]) -> np.ndarray:
    """위에서 볼 때 상자 가운데 하나와 겹치는 4절점면(면, 절점, (a, b)). 고리의 면에 쓴다."""
    lo, hi = quads.min(axis=1), quads.max(axis=1)
    return np.any([((lo < np.array(box[1][1:]) - _TOL) & (hi > np.array(box[0][1:]) + _TOL)).all(axis=1) for box in boxes],
                  axis=0)


def support_first_row(spec: DupontSpec) -> float:
    """받침 첫 요소 줄의 윗변 높이. 이 아래의 받침 면에는 스테이지에 묶인 밑면의 절점이 끼어 있다."""
    return float(_axis(0.0, float(spec.supports.thickness_mm), spec.mesh.support_size_mm)[1])


def _tape_pairs(asm: DupontAssembly, xs: np.ndarray, ys: np.ndarray, lower: np.ndarray, upper: np.ndarray) -> list[int]:
    """테이프 네 띠의 가운데(−a, +a, −b, +b 순)마다 (창판 절점, 지그 판 절점)."""
    (a0, a1), (b0, b1) = _span(asm.tape_outer, 1), _span(asm.tape_outer, 2)
    half, ca, cb = float(asm.frame.tape_width_mm) / 2.0, (a0 + a1) / 2.0, (b0 + b1) / 2.0
    out = []
    for a, b in ((a0 + half, cb), (a1 - half, cb), (ca, b0 + half), (ca, b1 - half)):
        i, j = int(np.argmin(np.abs(xs - a))), int(np.argmin(np.abs(ys - b)))
        out += [int(lower[i, j]), int(upper[i, j])]
    return out


# ---------------------------------------------------------------- 메쉬

def id_counts(n_nodes: int, n_elements: int, n_sets: int = N_SETS) -> dict[str, int]:
    """생성 모델이 쓰는 번호의 개수. 단면은 솔리드와 cohesive 둘이다."""
    return {"node": n_nodes, "element": n_elements, "part": len(PARTS), "mid": MID_FIXTURE_OFFSET + N_FIXTURE_MATERIALS,
            "secid": 2, "set": n_sets, "contact": N_CONTACTS}


def _laid(asm: DupontAssembly, pose: JigPose) -> DupontAssembly:
    """상자를 눕힌 좌표로 옮긴 배치(`hole_center`는 처음부터 지그 판 면의 두 축으로 잰 값이다)."""
    def box(b: Box) -> Box:
        ends = pose.lay(np.array(b))
        return tuple(ends.min(axis=0).tolist()), tuple(ends.max(axis=0).tolist())  # type: ignore[return-value]

    left, right = asm.supports
    return dataclasses.replace(asm, supports=(box(left), box(right)), **{
        name: box(getattr(asm, name)) for name in ("plate", "tape_outer", "tape_inner", "panel")})


def _face(points: np.ndarray, elements: np.ndarray, quad: tuple[int, ...], axis: int, at: float) -> np.ndarray:
    """요소의 `quad` 면 가운데 `axis` 좌표가 `at`인 것."""
    faces = elements[:, quad]
    return faces[(np.abs(points[faces, axis] - at) <= _TOL).all(axis=1)]


def _specimen(asm: DupontAssembly, seat_side: str
              ) -> tuple[np.ndarray, dict[str, np.ndarray], dict[str, np.ndarray], np.ndarray]:
    """창판·테이프·지그 판: (절점, 파트별 요소, 면, 테이프 옆 절점 쌍). `asm`도 절점도 눕힌 좌표이고, 절점은 지그 판의 것이
    먼저다."""
    mesh = asm.spec.mesh
    xs, ys, window = _stack_axes(asm)
    panel = _inside(xs, ys, _span(asm.panel, 1), _span(asm.panel, 2))
    tape = (_inside(xs, ys, _span(asm.tape_outer, 1), _span(asm.tape_outer, 2))
            & ~_inside(xs, ys, _span(asm.tape_inner, 1), _span(asm.tape_inner, 2)))
    plate = (_inside(xs, ys, _span(asm.plate, 1), _span(asm.plate, 2))
             & ~_inside(xs, ys, (window.a0, window.a1), (window.b0, window.b1)))
    panel_n = np.linspace(*_span(asm.panel, 0), mesh.panel_layers + 1).tolist()
    plate_n = np.linspace(*_span(asm.plate, 0), mesh.plate_layers + 1).tolist()
    stack = build_stack(xs, ys, [StackLayer("panel", tuple(panel_n), panel),
                                 StackLayer("tape", _span(asm.tape_outer, 0), tape, ("panel",)),
                                 StackLayer("jig_plate", tuple(plate_n), plate, ("tape",))])
    elements = {name: stack.elements[stack.layer_of == k] for k, name in enumerate(stack.grids)}
    seat = _touching(xs, ys, asm.supports[0]) | _touching(xs, ys, asm.supports[1])
    # 세운 판에서 받침의 첫 요소 줄에 걸친 면은 뺀다: 스테이지에 묶인 절점이 낀 면에 또 붙이면 붙임이 두 번 이어진다
    lowest = support_first_row(asm.spec) - _TOL if seat_side == "top" else -math.inf
    seat &= ys[:-1] >= lowest
    faces = {"plate_seat": stack.face("jig_plate", seat_side, seat), "plate_bottom": stack.face("jig_plate", "bottom"),
             "panel_top": stack.face("panel", "top")}
    nodes = stack.nodes
    hole = asm.spec.jig_plate.opening
    if hole.shape == "circle":
        ring = ring_block(hole, asm.hole_center, window, stack, "jig_plate", mesh.metal_size_mm)
        nodes = np.concatenate([nodes, ring.nodes])
        elements["jig_plate"] = np.concatenate([elements["jig_plate"], ring.elements])
        faces["plate_bottom"] = np.concatenate([faces["plate_bottom"], ring.bottom])
        back = ring.bottom if seat_side == "bottom" else ring.top
        held = _over(nodes[back, :2], asm.supports) & (nodes[back, 1].min(axis=1) >= lowest)
        faces["plate_seat"] = np.concatenate([faces["plate_seat"], back[held]])
    pairs = _tape_pairs(asm, xs, ys, stack.grids["panel"][-1], stack.grids["jig_plate"][0])
    canon = nodes[:, [2, 0, 1]]
    faces["panel_edge"] = _face(canon, elements["panel"], _FAR, 2, _span(asm.panel, 2)[1])

    own = np.zeros(len(nodes), dtype=bool)
    own[elements["jig_plate"]] = True
    order = np.concatenate([np.flatnonzero(own), np.flatnonzero(~own)])
    new = np.empty(len(nodes), dtype=np.int64)
    new[order] = np.arange(len(nodes))
    return (canon[order], {k: new[v] for k, v in elements.items()}, {k: new[v] for k, v in faces.items()},
            new[pairs])


def stack_mesh(asm: DupontAssembly, pose: JigPose, ids: IdPlan, rig_use: Sequence[IdUse], rig_parts: Sequence[RigPart]
               ) -> tuple[MeshResult, IdPlan]:
    """조립 형상 → (검사를 담은 메쉬, 확정 ID 계획). `rig_parts`는 시험기 고정 파트다(겹침 검사). 만드는 면: 받침의
    support_bottom(스테이지 쪽)·support_seat(지그 판 쪽), 지그 판의 plate_seat(받침 쪽)·plate_bottom(테이프 쪽), 창판의
    panel_top(테이프 쪽)·panel_edge(눕힌 좌표의 b + 쪽 옆면), tip_front. `tape_pairs`는 테이프 네 띠의 가운데마다 (창판 절점,
    지그 판 절점)을 차례로 담는다."""
    spec, laid = asm.spec.mesh, _laid(asm, pose)
    nodes: list[np.ndarray] = []
    elements: dict[str, np.ndarray] = {}
    faces: dict[str, np.ndarray] = {}

    def add(points: np.ndarray, blocks: dict[str, np.ndarray], sides: dict[str, np.ndarray]) -> int:
        """부품 하나를 더하고 그 첫 절점의 자리를 돌려준다."""
        at = sum(map(len, nodes))
        nodes.append(points)
        elements.update({name: el + at for name, el in blocks.items()})
        for name, quads in sides.items():
            faces[name] = np.concatenate([faces[name], quads + at]) if name in faces else quads + at
        return at

    for name, box in zip(("support_left", "support_right"), asm.supports):
        pts, hexa = _box_block(*(_axis(*_span(box, k), spec.support_size_mm) for k in range(3)), None)
        seat = (_HIGH, 0) if pose.seat == "bottom" else (_FAR, 2)
        add(pts, {name: hexa}, {"support_bottom": _face(pts, hexa, _LOW, 0, box[0][0]),
                                "support_seat": _face(pts, hexa, *seat, box[1][seat[1]])})
    pts, blocks, sides, pairs = _specimen(laid, pose.seat)
    pairs = pairs + add(pose.place(pts), blocks, sides)
    pts, hexa, back, front = _tip_block(asm.tip, spec.tip_spec())
    back += add(pts, {"tip": hexa}, {"tip_front": front})

    canon = np.concatenate(nodes)
    conn = np.concatenate([elements[name] for name, _role in PARTS])
    index = np.repeat(np.arange(len(PARTS)), [len(elements[name]) for name, _role in PARTS])
    counts = id_counts(len(canon), len(conn), max(N_SETS, *(k + 1 for _name, _face, k in pose.sets)))
    plan = resolve_ids(ids, counts, rig_use)
    material = {"panel": asm.frame.panel_material, "tape": asm.frame.tape_material, "tip": "impactor:tip"}
    xyz = to_global(asm.axis, asm.origin, canon)
    sj, ar = scaled_jacobians(xyz, conn), aspect_ratios(xyz, conn)
    solid = index != [name for name, _role in PARTS].index("tape")
    draft = MeshResult(
        nodes=xyz,
        node_ids=np.arange(len(canon), dtype=np.int64) + plan.node,
        elements=conn + plan.node,
        element_ids=np.arange(len(conn), dtype=np.int64) + plan.element,
        element_part_ids=index + plan.part,
        parts=tuple(
            PartInfo(plan.part + k, name, role, material.get(name, f"fixture:{name}"), None)  # type: ignore[arg-type]
            for k, (name, role) in enumerate(PARTS)),
        segment_sets=tuple(SegmentSet(plan.set + k, name, faces[made] + plan.node) for name, made, k in pose.sets),
        node_sets=(NodeSet(plan.set + SET_TIP_HISTORY, "tip_history", np.array([back + plan.node])),
                   NodeSet(plan.set + SET_TAPE_PAIRS, "tape_pairs", pairs + plan.node)),
        quality=MeshQuality(len(canon), len(conn), float(sj.min()), float(ar[solid].max())),
        checks=())
    checks = (*_shape_checks(laid, pose, pose.lay(canon), conn, index, sj, ar), _id_check(plan, counts, rig_use),
              *_place_checks(asm, pose, canon, elements), _rig_check(draft, rig_parts))
    return dataclasses.replace(draft, checks=checks), plan


# ---------------------------------------------------------------- 검사

_LABELS = {"support_left": "받침", "support_right": "받침", "jig_plate": "지그 판", "panel": "창판", "tip": "팁"}


def _thin_advice(part: str, corners: np.ndarray, pose: JigPose) -> str:
    """종횡비 한도를 넘은 요소(눕힌 좌표의 꼭짓점 8개)가 어디에 있고 무엇을 고치면 되는지."""
    edge = np.linalg.norm(corners[_EDGES[:, 0]] - corners[_EDGES[:, 1]], axis=1)
    k, (_n, a, b) = int(np.argmin(edge)), corners.mean(axis=0)
    fix = "요소 크기를 고치세요"
    if part in ("jig_plate", "panel"):                          # 변 0~7은 면 안, 8~11은 두께 방향
        fix = ("두께 방향 요소 수나 지그 판·창판 요소 크기를 줄이세요" if k >= 8 else
               "그 자리의 가까운 두 변(구멍·테이프·창판·지그 판)을 더 떼거나 같은 선에 맞추세요")
    across = "b" if pose.seat == "bottom" else "높이"
    return (f"{_LABELS[part]}에 가늘고 긴 요소가 있습니다(스테이지 가운데에서 a {a:.4g}, {across} {b:.4g} mm, 가장 짧은 변 "
            f"{edge[k]:.3g} mm) — {fix}")


def _shape_checks(asm: DupontAssembly, pose: JigPose, points: np.ndarray, conn: np.ndarray, index: np.ndarray,
                  sj: np.ndarray, ar: np.ndarray) -> list[CheckResult]:
    """요소 모양(뒤집힘·자코비안·종횡비)과 부피. `asm`과 `points`는 눕힌 좌표다. 테이프는 얇을 수밖에 없어 종횡비에서 뺀다."""
    spec, names = asm.spec.mesh, [name for name, _role in PARTS]
    n_bad = int(np.count_nonzero(~(sj >= spec.min_scaled_jacobian)))
    out = [_res("scaled_jacobian", n_bad == 0 and bool(np.all(sj > 0)), float(sj.min()),
                f">= {spec.min_scaled_jacobian:g}", f"불량 요소 {n_bad}개")]
    solid = index != names.index("tape")
    metal = np.where(solid, ar, 0.0)
    worst = int(np.argmax(metal))
    ok = bool(metal[worst] <= spec.max_aspect_ratio * (1.0 + _AR_REL_TOL))
    detail = f"테이프 최대 {ar[~solid].max():.4g}(한도 없음)" if ok else _thin_advice(names[index[worst]], points[conn[worst]], pose)
    out.append(_res("aspect_ratio", ok, float(metal[worst]), f"<= {spec.max_aspect_ratio:g}", detail))

    volume = _hex_volumes(points, conn)
    frame, hole = asm.frame, _hole_area(asm, points, conn[index == names.index("jig_plate")])
    design = {name: math.prod(hi - lo for lo, hi in zip(*box)) for name, box in
              (*zip(names, asm.supports), ("panel", asm.panel), ("jig_plate", asm.plate))}
    design["jig_plate"] -= hole * float(asm.spec.jig_plate.thickness_mm)
    design["tape"] = frame.area_mm2 * float(frame.tape_thickness_mm)
    off = {name: abs(float(volume[index == names.index(name)].sum()) / v - 1.0) for name, v in design.items()}
    name = max(off, key=off.__getitem__)
    out.append(_res("volume", off[name] <= 1e-6, off[name], "<= 1e-06", f"치수로 계산한 부피와 가장 다른 파트: {name}"))
    return out


def _hole_area(asm: DupontAssembly, points: np.ndarray, plate: np.ndarray) -> float:
    """메쉬의 구멍 넓이: 사각은 치수 그대로, 원형은 지그 판 밑면에서 원 위에 놓인 절점이 만드는 다각형."""
    hole = asm.spec.jig_plate.opening
    if hole.shape != "circle":
        return float(hole.size_a_mm) * float(hole.size_b_mm)  # type: ignore[arg-type]
    pts = points[np.unique(plate)]
    a, b = (pts[np.abs(pts[:, 0] - asm.plate[0][0]) <= _TOL, 1:] - np.asarray(asm.hole_center)).T
    on = np.abs(np.hypot(a, b) - float(hole.diameter_mm) / 2.0) <= 1e-7  # type: ignore[arg-type]
    order = np.argsort(np.arctan2(b[on], a[on]))
    a, b = a[on][order], b[on][order]
    return float(np.sum(a * np.roll(b, -1) - np.roll(a, -1) * b)) / 2.0


def _id_check(plan: IdPlan, counts: dict[str, int], rig_use: Sequence[IdUse]) -> CheckResult:
    bad = []
    for kind in ID_KINDS:
        base, n = int(getattr(plan, kind)), counts[kind]
        if base + n - 1 > ID_LIMIT[kind]:
            bad.append(f"{kind}: {base + n - 1} > {ID_LIMIT[kind]}")
        if _overlaps(kind, base, n, [u for u in rig_use if u.kind == kind]):
            bad.append(f"{kind}: [{base}, {base + n - 1}] 시험기와 겹침")
    return _res("id_range", not bad, float(len(bad)), "한도 안, 시험기 번호와 겹침 0", "; ".join(bad))


def _depth(p: tuple[np.ndarray, np.ndarray], q: tuple[np.ndarray, np.ndarray]) -> float:
    """두 상자 (lo, hi)가 겹친 깊이(음수 = 떨어진 거리)."""
    return float(np.min(np.minimum(p[1], q[1]) - np.maximum(p[0], q[0])))


def _place_checks(asm: DupontAssembly, pose: JigPose, canon: np.ndarray, elements: dict[str, np.ndarray]
                  ) -> list[CheckResult]:
    """맞닿을 면, 팁의 처음 틈, 파트끼리의 처음 겹침, 테이프의 절점 공유를 절점으로 다시 본다."""
    used = {name: np.unique(el) for name, el in elements.items()}
    span = {name: (canon[i].min(axis=0), canon[i].max(axis=0)) for name, i in used.items()}
    upright = pose.seat == "top"
    k = 2 if upright else 0                                     # 받침과 지그 판이 맞닿는 면에 수직인 축
    gaps = {f"{name}–{other}": float(d) for side in ("support_left", "support_right") for name, other, d in
            ((side, "스테이지", span[side][0][0]), ("jig_plate", side, span["jig_plate"][0][k] - span[side][1][k]))}
    worst = max(gaps, key=lambda k: abs(gaps[k]))
    out = [_res("tie_gap", abs(gaps[worst]) <= GAP_TOL_MM, abs(gaps[worst]), f"<= {GAP_TOL_MM:g} mm", worst)]

    gap, want = float(span["tip"][0][0] - span["panel"][1][0]), float(asm.spec.tip.initial_gap_mm)
    out.append(_res("tip_gap", abs(gap - want) <= GAP_TOL_MM and gap >= -GAP_TOL_MM, gap,
                    f"{want:g} ± {GAP_TOL_MM:g} mm", f"팁 앞면에서 창판 {'윗변' if upright else '윗면'}까지"))

    names = [name for name, _role in PARTS if name != "tip"]
    depth = {f"{p}/{q}": _depth(span[p], span[q]) for i, p in enumerate(names) for q in names[i + 1:]}
    depth |= {f"{p}/tip": _depth(span[p], span["tip"]) for p in ("support_left", "support_right", "panel")}
    if upright:
        depth["jig_plate/tip"] = _depth(span["jig_plate"], span["tip"])
    else:                                                       # 구멍을 지난다
        da, db = asm.tip.center_a - asm.hole_center[0], asm.tip.center_b - asm.hole_center[1]
        depth["jig_plate/tip"] = -circle_gap(asm.spec.jig_plate.opening, da, db, asm.tip.diameter / 2.0)
    pair = max(depth, key=depth.__getitem__)
    out.append(_res("penetration", depth[pair] <= GAP_TOL_MM, max(depth[pair], 0.0), f"겹침 <= {GAP_TOL_MM:g} mm", pair))

    tape = elements["tape"]
    loose = {other: int(np.count_nonzero(~np.isin(np.unique(tape[:, half]), used[other])))
             for other, half in (("panel", slice(0, 4)), ("jig_plate", slice(4, 8)))}
    out.append(_res("shared_interface_nodes", not any(loose.values()), float(sum(loose.values())),
                    "테이프 절점을 모두 두 판과 나눠 씀", ", ".join(f"tape/{k}: {v}개" for k, v in loose.items() if v)))
    return out


def _rig_check(mesh: MeshResult, rig_parts: Sequence[RigPart]) -> CheckResult:
    """생성 파트와 시험기 고정 파트의 외곽 상자 겹침(전역 좌표)."""
    base = int(mesh.node_ids[0])
    depth: dict[str, float] = {}
    for p in mesh.parts:
        pts = mesh.nodes[np.unique(mesh.elements[mesh.element_part_ids == p.part_id]) - base]
        own = pts.min(axis=0), pts.max(axis=0)
        depth |= {f"{p.name}/{r.pid}": _depth(own, (np.array(r.bbox.lo), np.array(r.bbox.hi)))
                  for r in rig_parts if r.bbox is not None}
    bad = [f"{k}: {v:.6g}" for k, v in depth.items() if v > GAP_TOL_MM]
    skipped = [str(r.pid) for r in rig_parts if r.bbox is None]
    detail = "; ".join(bad + ([f"외곽 상자 없음: {', '.join(skipped)}"] if skipped else []))
    return _res("rig_clearance", not bad, max(0.0, *depth.values()) if depth else None,
                f"겹침 <= {GAP_TOL_MM:g} mm(맞닿음 허용)", detail)


__all__ = ["MID_FIXTURE_OFFSET", "N_CONTACTS", "N_SETS", "PARTS", "SET_PANEL_TOP", "SET_PLATE_BOTTOM",
           "SET_PLATE_SEAT", "SET_RIG_MOUNT", "SET_SENSOR_PARTS", "SET_SUPPORT_BOTTOM", "SET_SUPPORT_TOP",
           "SET_TAPE_PAIRS", "SET_TIP_FRONT", "SET_TIP_HISTORY", "JigPose", "id_counts", "stack_mesh", "support_first_row"]
