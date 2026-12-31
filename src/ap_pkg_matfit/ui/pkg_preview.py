"""PKG 탭 다단 블록(복합재) 미리보기(단계 16 PR C): 평면·단면 A–A 그림, 층 상자 3D, 배치 검사 칩.

순수 함수(Qt 없음, 시험 대상)
  `block_rects(pkg)`   블록별 평면 사각형·z 범위·층(domain `block_centers`·`block_z_ranges`)
  `chip_states(pkg, issues)`   배치 검사 칩(글·통과·툴팁). 검사 경로(Issue.path)와 PKG 값으로만 판정(메시지 글자 X)
  `box_faces(rects, z_scale)`  층마다 상자(절점·면·색·범례) — 3D 탭이 기존 메쉬 뷰어 면 그리기로 그린다
그리기 `draw_plan_section(fig, pkg, sel, issues)`, 위젯 `PkgPreview`(미리보기 카드 + 배치 검사 카드).
파라미터 적층이면 블록 수와 상관없이 보인다(2026-12-15 사용자 요청: 1블록도 같은 미리보기). 1블록 PKG는 블록 1개
(외곽 = PKG)로 그리고, 블록 사이 검사(엣지·크기·겹침)는 '해당 없음' 칩으로 둔다.
"""
from __future__ import annotations

import functools
import math
import re
from dataclasses import dataclass, replace
from typing import Any, Sequence

import numpy as np
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QTabWidget, QVBoxLayout, QWidget

from ap_pkg_matfit.domain.ball_array import BallPlan, array_errors, ball_plan
from ap_pkg_matfit.domain.errors import Issue
from ap_pkg_matfit.domain.geometry import (
    Block,
    PackageSpec,
    block_centers,
    block_layer_indices,
    block_z_ranges,
    mold_indices,
)
from ap_pkg_matfit.ui import theme

# 재료 키 순서 색(평면·단면·3D 같게). 처음 나온 재료 키 순서로 돌려 쓴다.
MATERIAL_COLORS = ("#93B4EA", "#B8C2D0", "#C9B8F0", "#86E0B5", "#F9C98B", "#F4A6C8", "#9ED8F0", "#D6D3D1")
TIED_COLOR = "#DC2626"
SEL_FACE, SEL_EDGE = "#CCFBF1", "#0F766E"
BASE_FACE, BASE_EDGE = "#EEF2F7", "#64748B"
BAD_FACE, BAD_EDGE = "#FEE2E2", "#DC2626"
RANGE_COLOR = "#7C3AED"
MARGIN_COLOR = "#6B7280"
BALL_EDGE = "#475569"
MASK_COLOR = "#B45309"
MAX_3D_BALLS = 2500      # 3D에서 볼을 하나씩 그리는 한도(넘으면 층 상자로 그린다)
Z_TARGET = 0.15          # 3D 높이 ≈ max(L, W)의 15%
_TOL = 1e-9
_BLOCK_PATH = re.compile(r"^package\.blocks\[(\d+)\](?:\.(\w+))?$")
_LAYER_PATH = re.compile(r"^package\.layers\[(\d+)\]\.(\w+)$")
# 3D 상자 6면(아래 0-3, 위 4-7), 바깥 법선(mesh_geom.HEX_FACES와 같은 순서)
_HEX_FACES = ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7))


def fmt_mm(v: float) -> str:
    """표시용 mm: 소수 셋째 자리까지, 끝 0 제거(최소 한 자리), 음수는 '−'."""
    if not math.isfinite(v):
        return "?"
    s = f"{float(v) + 0.0:.3f}".rstrip("0")
    s = s + "0" if s.endswith(".") else s
    return s.replace("-", "−")


def fmt_signed(v: float) -> str:
    t = fmt_mm(v)
    return t if t.startswith("−") or t == "?" else "+" + t


# ================================================================ 순수 함수

@dataclass(frozen=True)
class BlockRect:
    """블록 한 개의 평면 사각형(PKG 좌표, PKG 중심 기준)과 z 범위·층(아래→위)."""
    index: int
    name: str
    on_block: int                                        # 놓이는 블록(-1 = 바닥 기준)
    cx: float
    cy: float
    length: float
    width: float
    z0: float
    z1: float
    layers: tuple[tuple[str, str, float, float], ...]    # (층 이름, 재료 키, z0, z1)
    allow: tuple[float, float] | None = None             # 놓이는 블록 중심 기준 허용 중심 반폭 (x, y)
    parent_center: tuple[float, float] | None = None
    ok: bool = True                                      # 값이 모두 유한·양수(그릴 수 있음)
    overmold: bool = False                               # 오버몰드(다이를 감싸는 몰딩) 블록인가
    mold: int = -1                                       # 이 블록을 감싸는 몰딩 블록(-1 = 없음)
    balls: BallPlan | None = None                        # 이 블록의 첫 층이 볼 배열이면 볼 자리(블록 1만)

    @property
    def x0(self) -> float:
        return self.cx - self.length / 2

    @property
    def x1(self) -> float:
        return self.cx + self.length / 2

    @property
    def y0(self) -> float:
        return self.cy - self.width / 2

    @property
    def y1(self) -> float:
        return self.cy + self.width / 2

    @property
    def label(self) -> str:
        return f"블록 {self.index + 1}"


def _finite(*vals: float) -> bool:
    try:
        return all(math.isfinite(float(v)) for v in vals)
    except (TypeError, ValueError):
        return False


SINGLE_NAME = "PKG 외곽"     # 1블록 PKG(blocks 없음)를 그릴 때 블록 1 이름


def _with_blocks(pkg: PackageSpec) -> PackageSpec:
    """블록이 없는 PKG(1블록)는 외곽 블록 1개로 본다(그림만)."""
    if pkg.blocks:
        return pkg
    return replace(pkg, blocks=(Block(SINGLE_NAME, pkg.length_mm, pkg.width_mm),))


def _ball_plan(pkg: PackageSpec) -> BallPlan | None:
    """그릴 볼 자리. 볼 배열이 아니거나 값이 틀리면 None(층 상자로 그린다)."""
    if pkg.balls is None or not pkg.layers:
        return None
    h, bad = float(pkg.layers[0].thickness_mm), []
    array_errors(pkg.balls, h, pkg.length_mm, pkg.width_mm, lambda *e: bad.append(e))
    return None if bad or not _finite(h) or h <= 0 else ball_plan(pkg.balls, h, pkg.length_mm, pkg.width_mm)


def block_rects(pkg: PackageSpec) -> tuple[BlockRect, ...]:
    """블록별 평면 사각형·z 범위·층. 중심 = domain `block_centers`(누적 dx·dy), z = `block_z_ranges`.
    숫자가 아닌 값(NaN)이 든 블록은 ok=False(그리지 않음)."""
    p = _with_blocks(pkg)
    centers = block_centers(p)
    zr = block_z_ranges(p)
    groups = block_layer_indices(p)
    inside = mold_indices(p)
    out: list[BlockRect] = []
    for k, b in enumerate(p.blocks):
        cx, cy = centers[k]
        z0, z1 = zr[k]
        z = z0
        layers = []
        for i in groups[k]:
            la = p.layers[i]
            t = float(la.thickness_mm)
            layers.append((la.name, la.material, z, z + t))
            z = z + t
        par = b.on_block if k > 0 and isinstance(b.on_block, int) and 0 <= b.on_block < k else -1
        allow = pc = None
        if par >= 0:
            pb = p.blocks[par]
            allow = ((float(pb.length_mm) - float(b.length_mm)) / 2, (float(pb.width_mm) - float(b.width_mm)) / 2)
            pc = centers[par]
        L, W = float(b.length_mm), float(b.width_mm)
        ok = (_finite(cx, cy, L, W, z0, z1) and L > 0 and W > 0 and bool(layers)
              and all(_finite(a, c) and c > a for _n, _m, a, c in layers))
        if par >= 0:
            ok = ok and out[par].ok
        out.append(BlockRect(k, b.name, par, float(cx), float(cy), L, W, float(z0), float(z1), tuple(layers),
                             allow, pc, ok, k > 0 and bool(b.overmold), inside[k],
                             _ball_plan(pkg) if k == 0 and ok else None))
    return tuple(out)


def material_colors(pkg: PackageSpec) -> dict[str, str]:
    """재료 키 → 색(평탄 층 순서로 처음 나온 순서)."""
    out: dict[str, str] = {}
    for la in pkg.layers:
        if la.material not in out:
            out[la.material] = MATERIAL_COLORS[len(out) % len(MATERIAL_COLORS)]
    return out


@dataclass(frozen=True)
class Chip:
    label: str
    ok: bool
    tip: str = ""
    na: bool = False          # 해당 없음(1블록의 블록 사이 검사): 통과로 보고 회색 배지

    @property
    def text(self) -> str:
        return ("✓ " if self.ok else "✕ ") + self.label + (" · 해당 없음" if self.na else "")


# 1블록(블록 수 1)에서 '해당 없음'으로 두는 블록 사이 검사(블록 모드 칩과 같은 자리·글)
SINGLE_NA = ("블록 엣지 ⊂ 놓이는 블록 윗면", "블록 크기 ≤ 놓이는 블록", "같은 윗면 겹침 없음")
SINGLE_NA_TIP = "복합재(블록) 수가 1이라 위에 놓이는 블록이 없습니다. 2 이상으로 하면 검사합니다."


def _block_path(path: str) -> tuple[int, str] | None:
    m = _BLOCK_PATH.match(path)
    return (int(m.group(1)), m.group(2) or "") if m else None


def overlap_targets(pkg: PackageSpec, j: int) -> bool:
    """필드 없는 `blocks[j]` 오류가 형제 겹침인가: j ≥ 1이고 같은 놓이는 곳의 앞 형제가 있으면 겹침(아니면 층 수)."""
    if j < 1 or j >= len(pkg.blocks):
        return False
    return any(_rivals(pkg.blocks[i], pkg.blocks[j]) for i in range(1, j))


def _rivals(a: Block, b: Block) -> bool:
    """겹치면 안 되는 형제인가: 같은 블록 위에 놓이고, 몰딩(오버몰드)과 다이 사이가 아니다."""
    return a.on_block == b.on_block and bool(a.overmold) == bool(b.overmold)


def chip_states(pkg: PackageSpec, issues: Sequence[Issue]) -> tuple[Chip, ...]:
    """배치 검사 칩: 블록마다 "블록 k 엣지 ⊂ 블록 p 윗면", "블록 크기 ≤ 놓이는 블록", "같은 윗면 겹침 없음"
    (형제가 있을 때만), "층 이름 유일", "같은 재료 키 = 같은 재료 모델". 판정은 검사 경로와 PKG 값으로만 한다.
    1블록(블록 2개 미만)은 블록 사이 검사 3개를 '해당 없음'(통과)으로 두고 층 검사 2개는 같게 본다."""
    errs = [i for i in issues if getattr(i, "severity", "error") == "error"]
    if len(pkg.blocks) < 2:
        return tuple(Chip(label, True, SINGLE_NA_TIP, na=True) for label in SINGLE_NA) + _layer_chips(pkg, errs)
    by_block: dict[tuple[int, str], list[str]] = {}
    for i in errs:
        bp = _block_path(i.path)
        if bp is not None:
            by_block.setdefault(bp, []).append(i.message)
    blocks = pkg.blocks
    chips: list[Chip] = []
    for k in range(1, len(blocks)):
        b = blocks[k]
        p = b.on_block if isinstance(b.on_block, int) and 0 <= b.on_block < k else -1
        where = f"블록 {p + 1}" if p >= 0 else "놓이는 블록"
        msgs = by_block.get((k, "offset_x_mm"), []) + by_block.get((k, "offset_y_mm"), [])
        detail = []
        if p >= 0:
            par = blocks[p]
            for axis, off, size, psize in (("x", b.offset_x_mm, b.length_mm, par.length_mm),
                                           ("y", b.offset_y_mm, b.width_mm, par.width_mm)):
                if not by_block.get((k, f"offset_{axis}_mm")):
                    continue
                d, lim = float(off), (float(psize) - float(size)) / 2
                if _finite(d, lim) and abs(d) > lim:
                    detail.append(f"{axis} {'+' if d > 0 else '−'}{fmt_mm(abs(d) - lim)} mm 넘침")
        label = f"블록 {k + 1} 엣지 ⊂ {where} 윗면" + (f" ({', '.join(detail)})" if detail else "")
        chips.append(Chip(label, not msgs, "\n".join(msgs)))
    size_msgs = [m for (k, f), ms in by_block.items() if f in ("length_mm", "width_mm") for m in ms]
    size_msgs += [i.message for i in errs if i.path in ("package.length_mm", "package.width_mm")]
    chips.append(Chip("블록 크기 ≤ 놓이는 블록", not size_msgs, "\n".join(size_msgs)))
    chips += [_mold_chip(pkg, m, errs) for m in range(1, len(blocks)) if blocks[m].overmold]
    if any(_rivals(blocks[i], blocks[j]) for j in range(2, len(blocks)) for i in range(1, j)):   # 형제가 있을 때만
        ov = [m for (k, f), ms in by_block.items() if not f and overlap_targets(pkg, k) for m in ms]
        chips.append(Chip("같은 윗면 겹침 없음", not ov, "\n".join(ov)))
    return tuple(chips) + _layer_chips(pkg, errs)


def _mold_chip(pkg: PackageSpec, m: int, errs: Sequence[Issue]) -> Chip:
    """오버몰드 칩: 몰딩이 안쪽 블록을 평면·높이로 모두 감싸는가(블록 `overmold` 경로와 그 묶음의 층 두께·접합 경로)."""
    inside = mold_indices(pkg)
    group = {m, *(k for k, v in enumerate(inside) if v == m)}
    msgs = []
    for i in errs:
        bp, lp = _block_path(i.path), _LAYER_PATH.match(i.path)
        if bp == (m, "overmold"):
            msgs.append(i.message)
        elif lp and int(lp.group(1)) < len(pkg.layers):
            block = pkg.layers[int(lp.group(1))].block
            if (lp.group(2) == "thickness_mm" and block == m) or (lp.group(2) == "bonded_to_below" and block in group):
                msgs.append(i.message)
    inner = " · ".join(f"블록 {k + 1}" for k in sorted(group - {m}))
    return Chip(f"블록 {m + 1} 몰딩 안에 {inner or '다이 없음'}", not msgs, "\n".join(msgs))


def _layer_chips(pkg: PackageSpec, errs: Sequence[Issue]) -> tuple[Chip, ...]:
    """블록 수와 상관없는 층 검사 칩: "층 이름 유일", "같은 재료 키 = 같은 재료 모델"."""
    names = [la.name for la in pkg.layers]
    dup = sorted({n for n in names if names.count(n) > 1})
    modes = [i.message for i in errs if (m := _LAYER_PATH.match(i.path)) and m.group(2) == "material_model"]
    balls = [i.message for i in errs if i.path.startswith("package.balls")]
    return ((Chip("볼 배열", not balls, "\n".join(balls)),) if pkg.balls is not None else ()) + (Chip("층 이름 유일", not dup, ("중복: " + ", ".join(dup)) if dup else ""),
            Chip("같은 재료 이름 = 같은 재료 모델", not modes, "\n".join(modes)))


def z_exaggeration(rects: Sequence[BlockRect]) -> float:
    """3D 두께 과장 배율: 높이 ≈ max(L, W)의 15%. 실제 높이가 그보다 크면 1."""
    good = [r for r in rects if r.ok]
    if not good:
        return 1.0
    span = max(max(r.length, r.width) for r in good)
    h = max(r.z1 for r in good) - min(r.z0 for r in good)
    if not (h > 0 and span > 0):
        return 1.0
    return max(1.0, Z_TARGET * span / h)


def box_faces(rects: Sequence[BlockRect], z_scale: float,
              colors: dict[str, str] | None = None) -> tuple[np.ndarray, np.ndarray, list[str], list[tuple[str, str]]]:
    """층마다 상자(절점 (N,3), 면 (F,4), 면별 색, 범례 (이름, 색)). z는 `z_scale`배. ok가 아닌 블록은 건너뛴다.
    오버몰드가 있으면 `_cut_faces`로 몰딩 앞쪽을 잘라 안쪽 다이가 보이게 한다."""
    colors = dict(colors or {})
    if any(r.ok and (r.mold >= 0 and rects[r.mold].ok or _drawn_balls(r)) for r in rects):
        return _cut_faces([r for r in rects if r.ok], z_scale, colors)
    nodes: list[tuple[float, float, float]] = []
    faces: list[tuple[int, ...]] = []
    face_colors: list[str] = []
    legend: dict[str, str] = {}
    for r in rects:
        if not r.ok:
            continue
        for _name, mat, z0, z1 in r.layers:
            col = colors.setdefault(mat, MATERIAL_COLORS[len(colors) % len(MATERIAL_COLORS)])
            legend.setdefault(mat, col)
            base = len(nodes)
            a, c = z0 * z_scale, z1 * z_scale
            for z in (a, c):
                nodes += [(r.x0, r.y0, z), (r.x1, r.y0, z), (r.x1, r.y1, z), (r.x0, r.y1, z)]
            faces += [tuple(base + i for i in f) for f in _HEX_FACES]
            face_colors += [col] * 6
    n = np.asarray(nodes, dtype=float).reshape(-1, 3)
    f = np.asarray(faces, dtype=np.int64).reshape(-1, 4)
    return n, f, face_colors, list(legend.items())


def _drawn_balls(r: BlockRect) -> bool:
    """3D에서 볼을 하나씩 그릴 블록인가."""
    return r.balls is not None and r.balls.count <= MAX_3D_BALLS


def _cut_faces(rects: Sequence[BlockRect], z_scale: float,
               colors: dict[str, str]) -> tuple[np.ndarray, np.ndarray, list[str], list[tuple[str, str]]]:
    """오버몰드나 볼 배열이 있는 PKG의 `box_faces`: 볼은 하나씩, 몰딩에서 앞쪽(y < 가장 뒤 다이의 중심)을 뺀 모양의 겉면만 낸다(다이가 모두 보인다).
    블록이 서로 붙고 감싸므로 전체를 한 격자의 칸으로 나누고 빈 칸과 맞닿은 면만 남긴다(칸 크기를 고르게 해 뒤 면이 앞에
    그려지지 않는다)."""
    legend: dict[str, str] = {}
    for r in rects:
        for _name, mat, _z0, _z1 in r.layers:
            legend.setdefault(mat, colors.setdefault(mat, MATERIAL_COLORS[len(colors) % len(MATERIAL_COLORS)]))
    cuts: dict[int, float] = {}                                            # 몰딩 → 가장 뒤 다이의 중심 y
    for r in rects:
        if r.mold >= 0:
            cuts[r.mold] = max(r.cy, cuts.get(r.mold, r.cy))
    step = max(max(r.length, r.width) for r in rects) / 16.0

    def lines(vals: Sequence[float], size: float) -> np.ndarray:
        marks: list[float] = []
        for v in sorted(vals):
            if not marks or v > marks[-1] + _TOL:
                marks.append(v)
        out = [marks[0]]
        for a, b in zip(marks[:-1], marks[1:]):
            out += list(np.linspace(a, b, max(1, math.ceil((b - a) / size - 1e-9)) + 1)[1:])
        return np.array(out)

    us: list[float] = []                                                    # 볼 옆면 자리
    vs: list[float] = []
    for r in rects:
        if _drawn_balls(r):
            c, h = r.balls.centers(), r.balls.side_mm / 2.0
            for out, col in ((us, 0), (vs, 1)):
                mid = np.unique(c[:, col])
                out += [*(mid - h).tolist(), *(mid + h).tolist()]
    xs = lines([v for r in rects for v in (r.x0, r.x1)] + us, step)
    ys = lines([v for r in rects for v in (r.y0, r.y1)] + list(cuts.values()) + vs, step)
    zs = lines([v for r in rects for _n, _m, a, b in r.layers for v in (a, b)], math.inf)
    xc, yc, zc = (0.5 * (v[:-1] + v[1:]) for v in (xs, ys, zs))
    names = list(legend)
    cell = np.full((len(xc) + 2, len(yc) + 2, len(zc) + 2), -1)            # 둘레 한 겹은 빈 칸
    for r in sorted(rects, key=lambda r: r.mold >= 0):                      # 몰딩 안 블록이 몰딩 칸을 차지한다
        ix, iy = np.flatnonzero((xc > r.x0) & (xc < r.x1)) + 1, np.flatnonzero((yc > r.y0) & (yc < r.y1)) + 1
        if r.index in cuts:
            iy = iy[yc[iy - 1] > cuts[r.index]]
        for _name, mat, z0, z1 in r.layers:
            iz = np.flatnonzero((zc > z0) & (zc < z1)) + 1
            value: Any = names.index(mat)
            if _drawn_balls(r) and z0 == r.z0:                              # 볼 사이는 빈 칸
                gx, gy = np.meshgrid(xc[ix - 1], yc[iy - 1], indexing="ij")
                hit = r.balls.inside(np.column_stack([gx.ravel(), gy.ravel()])).reshape(gx.shape)
                value = np.where(hit, value, -1)[:, :, None]
            cell[np.ix_(ix, iy, iz)] = value
    corner = np.array([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)])
    sides = ((0, 0, -1), (0, 0, 1), (0, -1, 0), (1, 0, 0), (0, 1, 0), (-1, 0, 0))      # _HEX_FACES 순서
    full = np.argwhere(cell >= 0)
    quads, mats = [], []
    for f, d in zip(_HEX_FACES, sides):
        at = full[cell[tuple((full + d).T)] < 0]
        quads.append(at[:, None, :] - 1 + corner[list(f)][None, :, :])
        mats.append(cell[tuple(at.T)])
    grid = np.concatenate(quads).reshape(-1, 3)
    nodes = np.column_stack([xs[grid[:, 0]], ys[grid[:, 1]], zs[grid[:, 2]] * z_scale])
    face_colors = [legend[names[m]] for m in np.concatenate(mats).tolist()]
    return nodes, np.arange(len(nodes), dtype=np.int64).reshape(-1, 4), face_colors, list(legend.items())


def bad_blocks(pkg: PackageSpec, issues: Sequence[Issue]) -> set[int]:
    """오류가 걸린 블록 인덱스(평면에서 빨간 테두리)."""
    out: set[int] = set()
    for i in issues:
        bp = _block_path(i.path)
        if bp is not None and bp[1] != "name":
            out.add(bp[0])
    return out


# ================================================================ 그리기

def _overflow(c: BlockRect, p: BlockRect) -> list[tuple[float, float, float, float]]:
    """자식 사각형에서 부모 밖으로 나간 부분(x0, y0, w, h) 목록."""
    out = []
    if c.x0 < p.x0 - _TOL:
        out.append((c.x0, c.y0, min(c.x1, p.x0) - c.x0, c.width))
    if c.x1 > p.x1 + _TOL:
        x = max(c.x0, p.x1)
        out.append((x, c.y0, c.x1 - x, c.width))
    xa, xb = max(c.x0, p.x0), min(c.x1, p.x1)
    if xb > xa:
        if c.y0 < p.y0 - _TOL:
            out.append((xa, c.y0, xb - xa, min(c.y1, p.y0) - c.y0))
        if c.y1 > p.y1 + _TOL:
            y = max(c.y0, p.y1)
            out.append((xa, y, xb - xa, c.y1 - y))
    return out


def _sibling_overlaps(rects: Sequence[BlockRect]) -> list[tuple[float, float, float, float]]:
    out = []
    for j in range(1, len(rects)):
        for i in range(1, j):
            a, b = rects[i], rects[j]
            if a.on_block != b.on_block or not (a.ok and b.ok) or a.overmold != b.overmold:
                continue
            x0, x1 = max(a.x0, b.x0), min(a.x1, b.x1)
            y0, y1 = max(a.y0, b.y0), min(a.y1, b.y1)
            if x1 - x0 > _TOL and y1 - y0 > _TOL:
                out.append((x0, y0, x1 - x0, y1 - y0))
    return out


def _hatch(ax, box: tuple[float, float, float, float], **kw: Any) -> None:  # noqa: ANN001
    from matplotlib.patches import Rectangle

    x, y, w, h = box
    ax.add_patch(Rectangle((x, y), w, h, facecolor=(0.86, 0.15, 0.15, 0.10), edgecolor=TIED_COLOR,
                           hatch="////", linewidth=0.9, zorder=6, **kw))


def _draw_balls(ax, r: BlockRect, color: str, top: bool) -> None:  # noqa: ANN001
    """평면의 볼(해석에 쓰는 사각 기둥 크기 그대로)과 마스킹 사각형. `top` = 블록 1을 골랐을 때 위 블록보다 앞에 그린다."""
    from matplotlib.collections import PolyCollection
    from matplotlib.patches import Rectangle

    c, h = r.balls.centers(), r.balls.side_mm / 2.0
    corner = np.array([(-h, -h), (h, -h), (h, h), (-h, h)])
    z = 2.75 if top else 2.005
    edge = 0.3 if len(c) <= 2500 else 0.0
    ax.add_collection(PolyCollection(c[:, None, :] + corner[None], facecolors=color, edgecolors=BALL_EDGE, linewidths=edge,
                                     zorder=z), autolim=False)
    clip = Rectangle((r.x0, r.y0), r.length, r.width, transform=ax.transData)
    for a0, a1, b0, b1 in r.balls.masks:
        box = Rectangle((a0, b0), a1 - a0, b1 - b0, facecolor="none", edgecolor=MASK_COLOR, hatch="....", linewidth=1.0,
                        linestyle=(0, (3, 2)), zorder=z + 0.01)
        ax.add_patch(box)
        box.set_clip_path(clip)


_LABEL_BOX = dict(boxstyle="square,pad=0.12", facecolor="white", edgecolor="none", alpha=0.85)


def _overlap(a: Any, b: Any, tol: float = 1.0) -> float:
    """두 화면 상자(Bbox)가 겹치는 넓이(`tol` px 여유)."""
    w = min(a.x1, b.x1) - max(a.x0, b.x0) - tol
    h = min(a.y1, b.y1) - max(a.y0, b.y0) - tol
    return w * h if w > 0 and h > 0 else 0.0


@functools.cache
def _placer_class():  # noqa: ANN202 - matplotlib은 그릴 때만 읽는다(모듈 읽기를 가볍게)
    from matplotlib.artist import Artist

    class LabelPlacer(Artist):
        """그릴 때(축 크기가 정해진 뒤, 다른 것보다 먼저) 글을 겹치지 않게 놓는다.
        `fit(글, 후보 글들, 상자)`: 상자(블록 사각형·빈 칸) 폭에 맞고 화살표·표식과 겹치지 않는 가장 긴 글(마지막 ""이면
        안 그림), 상자 밖은 자른다.
        `free(글, 후보 자리들)`: 앞서 놓인 글·화살표·표식과 겹치지 않고 축 안인 첫 자리(없으면 가장 덜 겹치는 자리).
        자리 = (기준점 xy, 글 위치 pt, ha, va)."""

        def __init__(self) -> None:
            super().__init__()
            self.set_zorder(-100)
            self.fits: list[tuple[Any, tuple[str, ...], Any]] = []
            self.frees: list[tuple[Any, list[tuple[tuple[float, float], tuple[float, float], str, str]]]] = []
            self.obstacles: list[Any] = []

        def fit(self, text: Any, variants: Sequence[str], box: Any) -> None:
            text.set_clip_path(box)
            self.fits.append((text, tuple(variants), box))

        def free(self, text: Any, cands: list[tuple[tuple[float, float], tuple[float, float], str, str]]) -> None:
            self.frees.append((text, cands))

        def draw(self, renderer: Any) -> None:
            if renderer is None:
                return
            room_pad = renderer.points_to_pixels(4.0)
            hard = [a.get_window_extent(renderer) for a in self.obstacles]
            taken = list(hard)
            for t, variants, box in self.fits:
                room = box.get_window_extent(renderer).width - room_pad
                for v in variants:
                    if t.get_text() != v:
                        t.set_text(v)
                    if not v:
                        break
                    bb = t.get_window_extent(renderer)
                    if bb.width <= room and not any(_overlap(bb, o) for o in hard):
                        break
                if t.get_text():
                    taken.append(t.get_window_extent(renderer))
            frame = self.axes.bbox if self.axes is not None else None
            for t, cands in self.frees:
                best: tuple[float, int] | None = None
                for i, (xy, off, ha, va) in enumerate(cands):
                    t.xy, t.xyann = xy, off
                    t.set_ha(ha)
                    t.set_va(va)
                    bb = t.get_window_extent(renderer)
                    hit = sum(_overlap(bb, o) for o in taken)
                    if frame is not None:                       # 축 밖으로 나간 넓이
                        hit += max(0.0, bb.width * bb.height - _overlap(bb, frame, 0.0))
                    if best is None or hit < best[0]:
                        best = (hit, i)
                    if hit <= 0:
                        break
                xy, off, ha, va = cands[best[1] if best else 0]
                t.xy, t.xyann = xy, off
                t.set_ha(ha)
                t.set_va(va)
                taken.append(t.get_window_extent(renderer))

    return LabelPlacer


def _placer(ax):  # noqa: ANN001, ANN202
    pl = _placer_class()()
    pl.set_in_layout(False)
    ax.add_artist(pl)
    return pl


def _quads(xy: tuple[float, float], d: tuple[float, float],
           order: Sequence[tuple[int, int]]) -> list[tuple[tuple[float, float], tuple[float, float], str, str]]:
    """기준점 `xy`의 사분면 자리들((가로 부호, 세로 부호) 순서, 글 위치 `d` pt)."""
    return [(xy, (sx * d[0], sy * d[1]), "left" if sx > 0 else "right", "bottom" if sy > 0 else "top")
            for sx, sy in order]


def _spread(vals: list[float], gap: float) -> list[float]:
    """글 위치를 아래→위로 최소 간격 `gap`이 되게 민다(겹치지 않는 옆 표기)."""
    out: list[float] = []
    for v in vals:
        out.append(max(v, out[-1] + gap) if out else v)
    return out


def draw_plan_section(fig, pkg: PackageSpec | None, sel: int, issues: Sequence[Issue] = ()):  # noqa: ANN001
    """평면(위)·단면 A–A(아래, y = 선택 블록 중심. 몰딩을 골랐는데 그 자리에 다이가 없으면 첫 다이 중심).
    반환: 평면 축(블록 클릭 판정용), 그릴 것이 없으면 None."""
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch, Rectangle

    fig.clear()
    if pkg is None:
        ax = fig.add_subplot(111)
        ax.text(0.5, 0.5, "PKG가 없습니다.", ha="center", va="center", color=theme.TEXT_FAINT,
                transform=ax.transAxes)
        ax.set_axis_off()
        return None
    rects = block_rects(pkg)
    colors = material_colors(pkg)
    bad = bad_blocks(pkg, issues)
    sel = sel if 0 <= sel < len(rects) else 0
    gs = fig.add_gridspec(2, 1, height_ratios=(1.7, 1.0))
    ax = fig.add_subplot(gs[0])
    sx = fig.add_subplot(gs[1])
    base = rects[0]
    if not base.ok:
        for a in (ax, sx):
            a.set_axis_off()
        ax.text(0.5, 0.5, f"{'블록 1' if pkg.blocks else 'PKG'} 값이 숫자가 아니어서 그릴 수 없습니다.",
                ha="center", va="center", color=theme.DANGER, transform=ax.transAxes)
        return ax
    # ---------------------------------------------------------- 평면
    pl = _placer(ax)                     # 글 자리는 그릴 때 정한다(겹치지 않게)
    for r in rects:
        if not r.ok:
            continue
        is_sel = r.index == sel
        face, edge = (SEL_FACE, SEL_EDGE) if is_sel else (BASE_FACE, BASE_EDGE)
        if r.index in bad:
            face, edge = (BAD_FACE, BAD_EDGE)
        box = Rectangle((r.x0, r.y0), r.length, r.width, facecolor=face, edgecolor=edge,
                        linewidth=1.8 if is_sel else 1.0, zorder=2 + r.index * 0.01 + (0.5 if is_sel else 0))
        if r.mold >= 0 and rects[r.mold].ok:     # 몰딩 안 다이: 몰딩보다 위에 그리고, 몰딩에 덮이면 점선(숨은선)
            box.set_zorder(2.7 + r.index * 0.01)
            if r.z1 < rects[r.mold].z1 - _TOL:
                box.set_linestyle((0, (4, 2)))
        ax.add_patch(box)
        color = edge if r.index in bad else ("#134E4A" if is_sel else "#334155")
        if r.index == 0:     # 블록 1(외곽): 사각형 바로 위 바깥(위 블록·화살표·점선과 겹치지 않는 자리)
            pl.obstacles.append(ax.annotate(f"{r.label} · {r.name} {r.length:g}×{r.width:g}", xy=(r.x0, r.y1),
                                            xytext=(1, 2), textcoords="offset points", ha="left", va="bottom",
                                            fontsize=7.0, color=color, zorder=8))
            continue
        # 위 블록: 자기 사각형 안 왼쪽, 놓이는 블록 중심에서 먼 쪽 모서리(dx·dy 화살표·글은 중심 쪽에 있다).
        # 폭에 맞게 줄이고(이름 → 번호) 사각형 밖은 잘라 옆 블록 위로 넘치지 않는다
        pc = r.parent_center or (0.0, 0.0)
        up = r.overmold or (r.cy > pc[1] + _TOL and r.mold < 0)     # 몰딩 이름은 위쪽, 안쪽 다이 이름은 아래쪽
        t = ax.annotate("", xy=(r.x0, r.y1 if up else r.y0), xytext=(2, -2 if up else 2), textcoords="offset points",
                        ha="left", va="top" if up else "bottom", fontsize=6.6, color=color, zorder=8,
                        bbox=dict(_LABEL_BOX, facecolor=face))
        pl.fit(t, (f"{r.label} · {r.name} {r.length:g}×{r.width:g}" + (" (몰딩)" if r.overmold else ""),
                   f"{r.label} · {r.name}", r.label,
                   str(r.index + 1), ""), box)
    if base.balls is not None:
        _draw_balls(ax, base, colors.get(base.layers[0][1], "#CBD5E1"), top=sel == 0)
    for r in rects[1:]:
        if r.ok and r.on_block >= 0 and rects[r.on_block].ok:
            for box in _overflow(r, rects[r.on_block]):
                _hatch(ax, box)
        if r.ok and r.mold >= 0 and rects[r.mold].ok:           # 다이가 몰딩 밖으로 나간 부분
            for box in _overflow(r, rects[r.mold]):
                _hatch(ax, box)
    for box in _sibling_overlaps(rects):
        _hatch(ax, box)
    s = rects[sel]
    range_handle = None
    if s.ok and s.allow is not None and s.parent_center is not None:
        px, py = s.parent_center
        axr, ayr = s.allow
        if axr >= 0 and ayr >= 0:       # 허용 중심 범위(선택 블록만): 점선, 글은 범례로(그림 안 글과 겹치지 않게)
            ax.add_patch(Rectangle((px - axr, py - ayr), 2 * axr, 2 * ayr, fill=False, edgecolor=RANGE_COLOR,
                                   linestyle=(0, (3, 2)), linewidth=1.0, zorder=7))
            rng = f"±{fmt_mm(axr)}" if abs(axr - ayr) < 1e-9 else f"±{fmt_mm(axr)} · ±{fmt_mm(ayr)}"
            range_handle = Line2D([], [], color=RANGE_COLOR, linestyle=(0, (3, 2)), label=f"{s.label} 중심 허용 {rng}")
        dx, dy = s.cx - px, s.cy - py
        hx = 1 if dx >= 0 else -1                   # 화살표가 가는 쪽(가로·세로)
        hy = 1 if dy >= 0 else -1
        pl.obstacles += ax.plot([px], [py], marker="+", color="#111827", markersize=7, zorder=9)
        arrow = dict(arrowstyle="->", color="#92400E", linewidth=1.2, shrinkA=0, shrinkB=0)
        if abs(dx) > 1e-12:              # 부모 중심 → 블록 중심: dx(가로) 다음 dy(세로)
            pl.obstacles.append(ax.annotate("", xy=(s.cx, py), xytext=(px, py), zorder=9, arrowprops=arrow))
        if abs(dy) > 1e-12:
            pl.obstacles.append(ax.annotate("", xy=(s.cx, s.cy), xytext=(s.cx, py), zorder=9, arrowprops=arrow))
        pl.obstacles += ax.plot([s.cx], [s.cy], marker="o", color="#92400E", markersize=3, zorder=9)
        # 글 자리 후보(그릴 때 겹치지 않는 첫 자리): 놓이는 블록 중심 글은 화살표 반대 사분면부터,
        # dx 글은 화살표 쪽 가로·반대 세로부터, dy 글은 세로 화살표 옆
        ctr = ax.annotate("PKG 중심" if s.on_block == 0 else f"블록 {s.on_block + 1} 중심", xy=(px, py), xytext=(0, 0),
                          textcoords="offset points", fontsize=6.8, color="#374151", zorder=9, bbox=_LABEL_BOX)
        pl.free(ctr, _quads((px, py), (4, 4), ((-hx, -hy), (-hx, hy), (hx, -hy), (hx, hy))))
        mark = dict(xytext=(0, 0), textcoords="offset points", fontsize=7, color="#92400E", fontweight="bold",
                    zorder=9, bbox=_LABEL_BOX)
        tdx = ax.annotate(f"dx {fmt_signed(dx)}", xy=(px, py), **mark)
        pl.free(tdx, _quads((px, py), (6, 3), ((hx, -hy), (hx, hy), (-hx, -hy), (-hx, hy)))
                + _quads((s.cx, py), (6, 3), ((hx, -hy), (hx, hy))))
        my = (py + s.cy) / 2
        tdy = ax.annotate(f"dy {fmt_signed(dy)}", xy=(s.cx, my), **mark)
        pl.free(tdy, [((s.cx, my), (4, 0), "left", "center"), ((s.cx, my), (-4, 0), "right", "center")]
                + _quads((s.cx, s.cy), (4, 4), ((1, -hy), (-1, -hy), (1, hy), (-1, hy))))
        p = rects[s.on_block]
        gx = min(s.x0 - p.x0, p.x1 - s.x1)          # 엣지 여유(회색 화살표): 가까운 쪽, 이름 글 반대 끝
        gy = min(s.y0 - p.y0, p.y1 - s.y1)
        gap = dict(xytext=(0, 0), textcoords="offset points", fontsize=6.5, color=MARGIN_COLOR, zorder=9,
                   bbox=_LABEL_BOX)
        if gx > 1e-9:
            right = (p.x1 - s.x1) <= (s.x0 - p.x0)
            xa, xb = (s.x1, p.x1) if right else (p.x0, s.x0)
            y = s.y0 + 0.12 * s.width if dy > _TOL else s.y1 - 0.12 * s.width
            pl.obstacles.append(ax.annotate("", xy=(xa, y), xytext=(xb, y), zorder=9,
                                            arrowprops=dict(arrowstyle="<->", color=MARGIN_COLOR, linewidth=0.8)))
            tg = ax.annotate(fmt_mm(gx), xy=((xa + xb) / 2, y), **gap)
            pl.free(tg, [(((xa + xb) / 2, y), (0, 2), "center", "bottom"), (((xa + xb) / 2, y), (0, -2), "center", "top")])
        if gy > 1e-9:
            low = (s.y0 - p.y0) <= (p.y1 - s.y1)
            ya, yb = (p.y0, s.y0) if low else (s.y1, p.y1)
            x = s.x1 - 0.12 * s.length
            pl.obstacles.append(ax.annotate("", xy=(x, ya), xytext=(x, yb), zorder=9,
                                            arrowprops=dict(arrowstyle="<->", color=MARGIN_COLOR, linewidth=0.8)))
            tg = ax.annotate(fmt_mm(gy), xy=(x, (ya + yb) / 2), **gap)
            pl.free(tg, [((x, (ya + yb) / 2), (3, 0), "left", "center"), ((x, (ya + yb) / 2), (-3, 0), "right", "center")])
    at = s                                          # 단면이 지나는 블록
    if s.ok and s.overmold:
        dies = [r for r in rects if r.ok and r.mold == s.index]
        if dies and not any(r.y0 < s.cy < r.y1 for r in dies):
            at = dies[0]
    yA = at.cy if at.ok else 0.0
    pad = 0.06 * max(base.length, base.width)
    good = [r for r in rects if r.ok]               # 넘친 블록까지 다 보이게(A 표기도 그 바깥)
    xa0, xa1 = min(r.x0 for r in good), max(r.x1 for r in good)
    ya0, ya1 = min(r.y0 for r in good), max(r.y1 for r in good)
    ax.plot([xa0 - pad * 0.6, xa1 + pad * 0.6], [yA, yA], color="#475569", linestyle=(0, (6, 2, 1, 2)),
            linewidth=0.8, zorder=7)
    ax.text(xa0 - pad * 0.7, yA, "A", ha="right", va="center", fontsize=7.5, fontweight="bold", zorder=9)
    ax.text(xa1 + pad * 0.7, yA, "A", ha="left", va="center", fontsize=7.5, fontweight="bold", zorder=9)
    ax.set_aspect("equal", adjustable="box")
    ax.set_xlim(xa0 - pad * 1.6, xa1 + pad * 1.6)
    ax.set_ylim(ya0 - pad, max(ya1, base.y1 + pad * 2.0) + pad * 0.3)     # 위 여백 = 블록 1 이름 자리
    theme.style_axes(ax, grid_axis="both")
    ax.grid(False)
    ax.set_xlabel("x 길이 [mm]", fontsize=7)
    ax.set_ylabel("y 폭 [mm]", fontsize=7)
    handles = [Patch(facecolor=c, edgecolor="#475569", linewidth=0.5, label=m) for m, c in colors.items()]
    if len(rects) > 1:                   # 1블록은 블록 사이 TIED가 없다
        handles.append(Line2D([], [], color=TIED_COLOR, linestyle=(0, (3, 2)), label="TIED(블록 사이)"))
    if base.balls is not None and base.balls.masks:
        handles.append(Patch(facecolor="none", edgecolor=MASK_COLOR, hatch="....", label="마스킹(볼 없음)"))
    if range_handle is not None:
        handles.append(range_handle)
    ax.legend(handles=handles, loc="lower left", bbox_to_anchor=(0.0, 1.0),
              ncol=min(len(handles), 6 if range_handle is None or len(handles) <= 4 else 4),
              fontsize=6.8, handlelength=1.2, columnspacing=0.9, borderaxespad=0.2)
    # ---------------------------------------------------------- 단면 A–A
    cut = [r for r in rects if r.ok and r.y0 - _TOL <= yA <= r.y1 + _TOL]
    zmax = max((r.z1 for r in cut), default=1.0)
    labels: list[tuple[float, float, str]] = []
    for r in cut:
        for name, mat, z0, z1 in r.layers:                      # 몰딩 안 다이는 몰딩 위에 그린다(몰딩이 n자로 남는다)
            spans = [(r.x0, r.length)]
            if r.balls is not None and z0 == r.z0:              # 단면에서 가장 가까운 줄의 볼
                half = r.balls.pitch_mm / 2.0
                spans = [(x - r.balls.side_mm / 2.0, r.balls.side_mm) for x in r.balls.columns(yA - half, yA + half).tolist()]
            for x0, w in spans:
                sx.add_patch(Rectangle((x0, z0), w, z1 - z0, facecolor=colors.get(mat, "#CBD5E1"),
                                       edgecolor="#334155", linewidth=0.6 if len(spans) <= 60 else 0.2,
                                       zorder=3 if r.mold < 0 else 3.5))
            labels.append(((z0 + z1) / 2, r.x1, f"{name} · {mat} {fmt_mm(z1 - z0)}"))
        if r.index > 0 and r.mold < 0:                          # 몰딩 안 다이의 밑면은 몰딩 밑면 TIED에 들어 있다
            sx.plot([r.x0, r.x1], [r.z0, r.z0], color=TIED_COLOR, linestyle=(0, (3, 2)), linewidth=1.4, zorder=5)
            if r.on_block >= 0 and rects[r.on_block].ok:
                p = rects[r.on_block]
                for x0, w in ((r.x0, min(r.x1, p.x0) - r.x0), (max(r.x0, p.x1), r.x1 - max(r.x0, p.x1))):
                    if w > _TOL:
                        _hatch(sx, (x0, r.z0, w, r.z1 - r.z0))
    if s.ok and s.index > 0 and s.mold < 0 and any(r.index == s.index for r in cut):
        # TIED 글: 선 바로 위, 놓이는 블록 윗면에서 선택 블록 옆 빈 칸(넓은 쪽). 같은 높이의 다른 블록(나란한 형제 등)이
        # 있으면 그 블록까지만 빈 칸이다. 칸 폭에 맞게 줄이고(긴 글 → 짧은 글 → 없음) 칸 밖은 잘라 다른 블록에 겹치지 않는다
        p = rects[s.on_block] if 0 <= s.on_block < len(rects) else base
        band = [r for r in cut if r.index != s.index and r.z1 > s.z0 + _TOL and r.z0 < s.z0 + 0.12 * zmax]
        lo = max([p.x0] + [r.x1 for r in band if r.x1 <= s.x0 + _TOL])
        hi = min([p.x1] + [r.x0 for r in band if r.x0 >= s.x1 - _TOL])
        on_left = s.x0 - lo >= hi - s.x1
        x0, x1 = (lo, s.x0) if on_left else (s.x1, hi)
        if x1 - x0 > _TOL:
            free = Rectangle((x0, s.z0), x1 - x0, 0.6 * zmax, transform=sx.transData)
            t = sx.annotate("", xy=(s.x0 if on_left else s.x1, s.z0), xytext=(-2 if on_left else 2, 1.5),
                            textcoords="offset points", ha="right" if on_left else "left", va="bottom", fontsize=6.5,
                            color=TIED_COLOR, fontweight="bold", zorder=9)
            _placer(sx).fit(t, (f"TIED: {s.label} 밑면 ↔ 블록 {s.on_block + 1} 윗면",
                                f"TIED {s.label}↔{s.on_block + 1}", "TIED", ""), free)
    right = max((r.x1 for r in cut), default=base.x1)
    if labels and len(labels) <= 12:
        labels.sort()
        ys = _spread([z for z, _x, _t in labels], zmax * 0.085)
        tx = right + 0.05 * base.length
        for (z, x1, text), y in zip(labels, ys):
            sx.plot([x1, tx - 0.01 * base.length], [z, y], color="#94A3B8", linewidth=0.5, zorder=4, clip_on=False)
            sx.text(tx, y, text, ha="left", va="center", fontsize=6.3, color="#374151", clip_on=False)
    sx.set_xlim(base.x0 - pad, base.x1 + pad)
    top = max(zmax, max((y for y in _spread([z for z, _x, _t in sorted(labels)], zmax * 0.085)), default=zmax))
    sx.set_ylim(-0.08 * zmax, top * 1.12)
    theme.style_axes(sx, grid_axis="y")
    sx.set_ylabel("z [mm]", fontsize=7)
    sx.set_xlabel(f"x [mm] (단면 A–A, y = {at.label} 중심) · 두께 과장", fontsize=7)
    eng = fig.get_layout_engine()
    if eng is not None and hasattr(eng, "set"):
        eng.set(h_pad=0.02, w_pad=0.02)
    return ax


def pick_block(rects: Sequence[BlockRect], x: float, y: float) -> int:
    """평면 클릭 위치 (x, y)의 블록: 덮는 블록 중 가장 위(인덱스 큰 것). 몰딩 안 다이는 몰딩보다 먼저. 없으면 -1."""
    hit = [r.index for r in rects if r.ok and r.x0 <= x <= r.x1 and r.y0 <= y <= r.y1]
    covered = {r.mold for r in rects if r.index in hit and r.mold >= 0}
    return max((k for k in hit if k not in covered), default=-1)


# ================================================================ 위젯

STATE_TEXT = {"saved": "저장됨", "unsaved": "저장 안 됨", "error": "오류 — 저장 불가", "new": "처음 치수"}
HINT_BLOCKS = ("회색 화살표 = 엣지 여유(mm). 평면도 블록을 누르면 왼쪽 표의 그 블록이 선택됩니다. 값은 왼쪽 표에서 "
               "고칩니다.")
HINT_SINGLE = ("1블록 = PKG 외곽 한 덩어리 적층. 값은 왼쪽 길이·폭·층 표에서 고칩니다. 복합재(블록) 수를 2 이상으로 하면 "
               "블록을 올려 쌓습니다.")


class PkgPreview(QWidget):
    """PKG 미리보기 카드('평면·단면' / '3D' 탭) + 배치 검사 카드(배지 칩 2열). 다시 그리기는 150 ms 단발 타이머로 모은다.
    1블록(blocks 없음)과 블록 모드가 같은 카드·같은 자리를 쓴다(안내 글과 '해당 없음' 칩만 다름)."""

    block_clicked = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        from ap_pkg_matfit.ui.mesh_view import MeshViewer
        from ap_pkg_matfit.ui.widgets import make_canvas

        self.pkg: PackageSpec | None = None
        self.sel = 0
        self.issues: tuple[Issue, ...] = ()
        self.state = "saved"
        self.draw_count = 0
        self.draw3d_count = 0
        self._3d_dirty = True
        self._plan_ax = None
        self.title = QLabel("PKG 미리보기")
        self.title.setObjectName("cardTitle")
        self.status = QLabel("")
        theme.muted(self.status)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.canvas, self.fig = make_canvas(5.4, 4.6)
        self.canvas.setMinimumHeight(260)
        self.viewer = MeshViewer()
        self.viewer.canvas.empty_text = "블록 값을 넣으면 층 상자가 표시됩니다."
        self.tabs = QTabWidget()
        self.tabs.addTab(self.canvas, "평면·단면")
        self.tabs.addTab(self.viewer, "3D")
        # 왼쪽 칸(블록 표·층 표·재료 표)이 길어도 그림은 위에 모아 둔다: 1280×720 첫 화면에 평면·단면이 다 보이는 높이
        self.tabs.setFixedHeight(470)
        self.nan_label = QLabel("")
        self.nan_label.setWordWrap(True)
        theme.set_tone(self.nan_label, "danger")
        self.nan_label.setVisible(False)
        self.hint = hint = QLabel(HINT_BLOCKS)
        hint.setWordWrap(True)
        theme.muted(hint)
        card, cl = theme.card(spacing=6)
        head = QHBoxLayout()
        head.addWidget(self.title)
        head.addWidget(self.status, 1)
        cl.addLayout(head)
        cl.addWidget(self.tabs, 1)
        cl.addWidget(self.nan_label)
        cl.addWidget(hint)
        chips_card, kl = theme.card("배치 검사", spacing=6)
        self.check_card = chips_card
        self.chip_grid = QGridLayout()
        self.chip_grid.setHorizontalSpacing(6)
        self.chip_grid.setVerticalSpacing(4)
        kl.addLayout(self.chip_grid)
        self.chip_labels: list[QLabel] = []
        self.setMinimumWidth(440)          # 3D 보기 도구 줄이 오른쪽 칸 최소 폭을 넓히지 않게(1280 폭에서 왼쪽 표가 보이게)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        lay.addWidget(card)
        lay.addWidget(chips_card)
        lay.addStretch(1)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self.redraw)
        self.tabs.currentChanged.connect(lambda _i: self._maybe_draw_3d())
        self.canvas.mpl_connect("button_press_event", self._clicked)

    # ---------------------------------------------------------- 입력
    def set_package(self, pkg: PackageSpec | None, sel: int, issues: Sequence[Issue] = (),
                    state: str = "saved") -> None:
        """그릴 PKG·선택 블록·검사 결과·저장 상태. 그림은 150 ms 뒤 한 번만 다시 그린다(칩·제목은 바로)."""
        self.pkg, self.sel, self.issues, self.state = pkg, int(sel), tuple(issues), state
        self.hint.setText(HINT_SINGLE if pkg is not None and len(pkg.blocks) < 2 else HINT_BLOCKS)
        self._update_text()
        self._update_chips()
        self._3d_dirty = True
        self._timer.start()

    def set_state(self, state: str) -> None:
        self.state = state
        self._update_text()

    def _update_text(self) -> None:
        pid = self.pkg.package_id if self.pkg is not None else "-"
        st = "error" if self.issues else self.state
        self.status.setText("".join(f"· {x} " for x in (pid, STATE_TEXT.get(st, st)) if x).strip())
        theme.set_tone(self.status, "danger" if st == "error" else ("warning" if st == "unsaved" else ""))

    def _update_chips(self) -> None:
        for lab in self.chip_labels:
            self.chip_grid.removeWidget(lab)
            lab.hide()                       # deleteLater는 이벤트 루프가 돌 때 지운다: 그 전에 겹쳐 보이지 않게
            lab.deleteLater()
        self.chip_labels = []
        chips = chip_states(self.pkg, self.issues) if self.pkg is not None else ()
        half = (max(self.width(), self.minimumWidth()) - 48) // 2      # 2열 한 칸 폭(카드 여백 제외)
        row, col = 0, 0
        for c in chips:
            lab = QLabel(c.text)
            lab.setToolTip(c.tip)
            theme.set_badge(lab, "neutral" if c.na else ("success" if c.ok else "danger"))
            lab.setProperty("chipOk", c.ok)
            lab.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            wide = lab.sizeHint().width() > half          # 긴 칩(넘침 mm 등)은 한 줄을 다 쓴다: 잘리지 않게
            if wide and col:
                row, col = row + 1, 0
            self.chip_grid.addWidget(lab, row, col, 1, 2 if wide else 1, Qt.AlignLeft)
            row, col = (row + 1, 0) if wide or col else (row, 1)
            self.chip_labels.append(lab)
        rects = block_rects(self.pkg) if self.pkg is not None else ()
        nan = [(r.label if self.pkg.blocks else "PKG") for r in rects if not r.ok]
        self.nan_label.setText(f"{', '.join(nan)}: 숫자가 아닌 값(또는 0 이하)이 있어 그리지 않았습니다." if nan else "")
        self.nan_label.setVisible(bool(nan))

    def chips(self) -> list[tuple[str, bool]]:
        """(칩 글, 통과) — '해당 없음' 칩도 통과(True)."""
        return [(lab.text(), bool(lab.property("chipOk"))) for lab in self.chip_labels]

    # ---------------------------------------------------------- 그리기
    def redraw(self) -> None:
        self._timer.stop()
        self.draw_count += 1
        self._plan_ax = draw_plan_section(self.fig, self.pkg, self.sel, self.issues)
        self.canvas.draw_idle()
        self._maybe_draw_3d()

    def _maybe_draw_3d(self) -> None:
        if self.tabs.currentWidget() is not self.viewer or not self._3d_dirty:
            return
        self._3d_dirty = False
        self.draw3d_count += 1
        if self.pkg is None:
            self.viewer.canvas.clear()
            return
        from ap_pkg_matfit.ui.mesh_geom import VIEWS

        rects = block_rects(self.pkg)
        k = z_exaggeration(rects)
        nodes, faces, colors, legend = box_faces(rects, k, material_colors(self.pkg))
        cut = " · 몰딩 앞쪽을 잘라 표시" if any(r.mold >= 0 for r in rects) else ""
        self.viewer.set_faces(nodes, faces, colors, legend,
                              label=(f"두께 ×{k:.0f} 과장" if k > 1.5 else "실제 비율") + cut, home=VIEWS["등각"])

    def _clicked(self, event) -> None:  # noqa: ANN001
        if self._plan_ax is None or event.inaxes is not self._plan_ax or self.pkg is None:
            return
        if event.xdata is None or event.ydata is None:
            return
        k = pick_block(block_rects(self.pkg), float(event.xdata), float(event.ydata))
        if k >= 0:
            self.block_clicked.emit(k)


__all__ = ["BlockRect", "Chip", "PkgPreview", "STATE_TEXT", "bad_blocks", "block_rects", "box_faces", "chip_states",
           "draw_plan_section", "fmt_mm", "material_colors", "overlap_targets", "pick_block", "z_exaggeration"]
