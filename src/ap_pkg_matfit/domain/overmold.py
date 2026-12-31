"""오버몰드 격자(단계 34 §3): 몰딩 블록과 그 안의 블록(다이)을 격자 하나로 만들어 맞닿은 면의 절점을 공유한다.

굽힘(x, y, z)과 소형충격(a, b, n)이 같은 함수를 쓴다. 여기서는 평면 두 축을 (u, v), 두께 축을 w(커지는 순)라 부른다.
칸(cell)마다 안쪽 블록의 층이 있으면 그 층, 없으면 몰딩 층의 요소가 된다. 그래서 빈틈·겹침·다이와 몰딩 사이 접촉이 없다.
"""
from __future__ import annotations

import bisect
import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

CLOSE_EDGES = "만 달라 얇은 요소가 생김"        # `close_edges` 안내에 늘 들어가는 글
_LINE_TOL = 1e-9          # 이보다 가까운 두께 방향 경계는 같은 선이다(층 두께를 다른 순서로 더한 끝자리 차이)


@dataclass(frozen=True, slots=True)
class Solid:
    """블록 하나: 평면 사각형, 층 경계 w(커지는 순, 층 수 + 1), 층마다의 번호(파트 ID나 평탄 층 인덱스)."""
    u0: float
    u1: float
    v0: float
    v1: float
    w: tuple[float, ...]
    keys: tuple[int, ...]


@dataclass(frozen=True, eq=False, slots=True)
class MoldedMesh:
    """절점 (N, 3) = (u, v, w)와 요소(0부터, 1–4 = 낮은 w 면을 +w에서 보아 반시계, 5–8 = 높은 w 면).
    `faces_low`·`faces_high`는 몰딩 밑면·윗면 전체(다이가 드러난 자리 포함), `sides`는 바깥 옆면과 법선 (u, v)."""
    points: np.ndarray
    elements: np.ndarray
    keys: np.ndarray                                                  # 요소별 층 번호
    faces_low: np.ndarray                                             # 법선 −w
    faces_high: np.ndarray                                            # 법선 +w
    sides: tuple[tuple[np.ndarray, tuple[float, float]], ...]


def thickness_lines(mold: Solid, inner: Sequence[Solid], max_size: float, min_elements: int) -> np.ndarray:
    """두께 방향 격자선: 몰딩과 안쪽 블록의 층 경계를 모두 지난다. 한 칸은 max_size 이하이고, 몰딩의 각 층·안쪽 블록의
    각 층·안쪽 블록 위에 남은 몰딩은 두께 방향 요소가 min_elements개 이상이다(모자라면 가장 두꺼운 칸부터 나눈다)."""
    marks: list[float] = []
    for w in sorted(w for s in (mold, *inner) for w in s.w):
        if not marks or w - marks[-1] > _LINE_TOL:
            marks.append(float(w))
    size = [b - a for a, b in zip(marks[:-1], marks[1:])]
    count = [max(1, math.ceil(d / max_size - 1e-9)) for d in size]

    def at(w: float) -> int:
        i = bisect.bisect_left(marks, w - _LINE_TOL)
        return min(i, len(marks) - 1)

    runs = [(at(a), at(b)) for s in (mold, *inner) for a, b in zip(s.w[:-1], s.w[1:])]
    for s in inner:                                                   # 안쪽 블록 위·아래로 이어지는 몰딩 층의 나머지
        for a, b in zip(mold.w[:-1], mold.w[1:]):
            if a < s.w[-1] - _LINE_TOL and s.w[-1] + _LINE_TOL < b:
                runs.append((at(s.w[-1]), at(b)))
            if a + _LINE_TOL < s.w[0] and s.w[0] < b - _LINE_TOL:
                runs.append((at(a), at(s.w[0])))
    for i0, i1 in sorted(set(runs), key=lambda r: (r[1] - r[0], r)):
        while i0 < i1 and sum(count[i0:i1]) < min_elements:
            k = max(range(i0, i1), key=lambda i: (size[i] / count[i], -i))
            count[k] += 1
    lines = [marks[0]]
    for a, b, c in zip(marks[:-1], marks[1:], count):
        lines += [float(v) for v in np.linspace(a, b, c + 1)[1:-1]] + [b]
    return np.array(lines)


def molded_mesh(us: np.ndarray, vs: np.ndarray, mold: Solid, inner: Sequence[Solid], max_size: float,
                min_elements: int) -> MoldedMesh:
    """몰딩과 안쪽 블록의 격자. us·vs(몰딩 평면의 절점선)는 안쪽 블록의 엣지를 모두 지나야 한다."""
    ws = thickness_lines(mold, inner, max_size, min_elements)
    nu, nv, nw = len(us), len(vs), len(ws)
    W, V, U = np.meshgrid(ws, vs, us, indexing="ij")
    points = np.column_stack([U.ravel(), V.ravel(), W.ravel()])
    k, j, i = (a.ravel() for a in np.meshgrid(np.arange(nw - 1), np.arange(nv - 1), np.arange(nu - 1), indexing="ij"))

    def nid(di: int, dj: int, dk: int) -> np.ndarray:
        return (k + dk) * nv * nu + (j + dj) * nu + (i + di)

    elements = np.stack([nid(0, 0, 0), nid(1, 0, 0), nid(1, 1, 0), nid(0, 1, 0),
                         nid(0, 0, 1), nid(1, 0, 1), nid(1, 1, 1), nid(0, 1, 1)], axis=1).astype(np.int64)
    uc, vc, wc = (0.5 * (a[:-1] + a[1:]) for a in (us, vs, ws))
    keys = _layer_keys(mold, wc)[k]
    for s in inner:
        hit = ((uc[i] > s.u0) & (uc[i] < s.u1) & (vc[j] > s.v0) & (vc[j] < s.v1) & (wc[k] > s.w[0]) & (wc[k] < s.w[-1]))
        keys[hit] = _layer_keys(s, wc)[k[hit]]
    sides = ((elements[i == 0][:, [0, 4, 7, 3]], (-1.0, 0.0)), (elements[i == nu - 2][:, [1, 2, 6, 5]], (1.0, 0.0)),
             (elements[j == 0][:, [0, 1, 5, 4]], (0.0, -1.0)), (elements[j == nv - 2][:, [3, 7, 6, 2]], (0.0, 1.0)))
    return MoldedMesh(points, elements, keys, elements[k == 0][:, [0, 3, 2, 1]], elements[k == nw - 2][:, [4, 5, 6, 7]],
                      sides)


def _layer_keys(s: Solid, wc: np.ndarray) -> np.ndarray:
    row = np.clip(np.searchsorted(np.array(s.w), wc) - 1, 0, len(s.keys) - 1)
    return np.array(s.keys, dtype=np.int64)[row]


def close_edges(solids: Sequence[tuple[str, Solid]], limits: tuple[float, float, float],
                axes: tuple[str, str], coarse: float) -> str:
    """검사 실패 안내: 몰딩 격자의 블록 (이름, Solid) 가운데 엣지(u·v)나 층 경계(w)가 `limits`보다 가깝지만 같지는 않은
    두 블록 중 가장 가까운 쌍. 격자선이 두 자리를 모두 지나 얇은 요소가 된다. `axes` = u·v 이름, `coarse` = 종횡비 한도
    (평면 크기 안내용). 없으면 ""."""
    best: tuple[float, str] | None = None
    names = (f"{axes[0]} 방향 엣지", f"{axes[1]} 방향 엣지", "두께 방향 층 경계")
    for axis, (what, limit) in enumerate(zip(names, limits)):
        marks: list[tuple[float, list[str]]] = []                     # 자리마다 그 자리를 쓰는 블록
        for w, name in sorted((w, name) for name, s in solids for w in ((s.u0, s.u1), (s.v0, s.v1), s.w)[axis]):
            if not marks or w - marks[-1][0] > _LINE_TOL:
                marks.append((w, []))
            marks[-1][1].append(name)
        for (a, lower), (b, upper) in zip(marks[:-1], marks[1:]):
            gap = b - a
            if gap >= limit * (1.0 - 1e-9) or set(lower) & set(upper) or (best is not None and gap >= best[0]):
                continue                                              # 두 자리를 모두 쓰는 블록이 있으면 그 블록의 얇은 층이다
            fix = f", 또는 패키지 메쉬 평면 크기를 {math.floor(gap * coarse * 1e3 + 1e-6) / 1e3:g} mm 이하로" if axis == 2 else ""
            best = (gap, f"블록 {lower[0]} · {upper[0]}의 {what}가 {gap:.3g} mm{CLOSE_EDGES} — "
                         f"두 자리를 같게 맞추기{fix}")
    return best[1] if best else ""


def coincident_nodes(points: np.ndarray) -> int:
    """같은 자리에 겹친 절점 수(0 = 맞닿은 면이 모두 절점을 공유한다)."""
    if not len(points):
        return 0
    return len(points) - len(np.unique(np.round(points / _LINE_TOL).astype(np.int64), axis=0))


__all__ = ["CLOSE_EDGES", "MoldedMesh", "Solid", "close_edges", "coincident_nodes", "molded_mesh", "thickness_lines"]
