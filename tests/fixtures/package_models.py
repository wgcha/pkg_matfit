"""합성 패키지 상세 `.k` 생성기 (단계 9 시험·데모·캡처 공용).

**가상 치수 — 실제 제품 치수가 아니다.** 사내 PoP/SiP 패키지의 구조(하부 솔더볼, 하부 수동소자, 하부 기판,
몰드 속 AP 다이, 상부 재배선층, 상부 DRAM, 방열 블록)를 단순화한 축 정렬 Hexa 블록 모음이다. 치수·물성 값은 모두
시험용 예시이며 어떤 제품과도 무관하다. 단위 ton-mm-s-N-MPa.

- 변형 "a": 10×10 mm 발자국, 솔더볼 3×3, 수동소자 2개(MAT_RIGID → 기본 keep), 기판+몰드+다이+RDL은 절점 공유 한
  블록, DRAM·방열 블록은 별도 절점 + 내부 TIED 접촉.
- 변형 "b"(구조가 다른 두 번째 모델): 12×12 mm, 솔더볼 4×4, 큰 다이, DRAM 없이 방열 뚜껑(lid) TIED.
- `extra_keywords=True`면 판독 경고 시험용 키워드(`*DEFINE_CURVE`, `*CONSTRAINED_EXTRA_NODES_SET`)를 더한다.

절점·요소 ID는 1부터(대역 시험기 rig와 일부러 겹침 → 재번호 확인).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class _Model:
    nodes: list[tuple[int, float, float, float]] = field(default_factory=list)
    elems: list[tuple[int, int, tuple[int, ...]]] = field(default_factory=list)

    def box(self, xs, ys, zs, pid_of) -> None:
        """구조 격자 상자(자기 절점). pid_of(cx, cy, cz) → PID(셀 중심)."""
        xs, ys, zs = (np.asarray(v, dtype=float) for v in (xs, ys, zs))
        nx, ny, nz = len(xs), len(ys), len(zs)
        base = len(self.nodes) + 1

        def nid(i: int, j: int, k: int) -> int:
            return base + (k * ny + j) * nx + i

        for k in range(nz):
            for j in range(ny):
                for i in range(nx):
                    self.nodes.append((nid(i, j, k), float(xs[i]), float(ys[j]), float(zs[k])))
        for k in range(nz - 1):
            for j in range(ny - 1):
                for i in range(nx - 1):
                    c = ((xs[i] + xs[i + 1]) / 2, (ys[j] + ys[j + 1]) / 2, (zs[k] + zs[k + 1]) / 2)
                    pid = pid_of(*c)
                    conn = (nid(i, j, k), nid(i + 1, j, k), nid(i + 1, j + 1, k), nid(i, j + 1, k),
                            nid(i, j, k + 1), nid(i + 1, j, k + 1), nid(i + 1, j + 1, k + 1), nid(i, j + 1, k + 1))
                    self.elems.append((len(self.elems) + 1, pid, conn))


def _lin(a: float, b: float, n: int) -> np.ndarray:
    return np.linspace(a, b, n + 1)


def _grid(a: float, b: float, step: float, breaks=()) -> np.ndarray:
    pts = sorted({float(a), float(b), *(float(v) for v in breaks if a < v < b)})
    out: list[float] = []
    for p, q in zip(pts[:-1], pts[1:]):
        n = max(1, int(round((q - p) / step)))
        seg = np.linspace(p, q, n + 1).tolist()
        out += seg if not out else seg[1:]
    return np.array(out)


# (pid, 이름, secid, mid, hgid), (mid, 키워드, 제목, ro, e, pr)
_PARTS_A = [(11, "SOLDER_BALL_BOT", 2, 1, 0), (12, "PASSIVE_BOT", 1, 2, 0), (21, "SUBSTRATE_BOT", 1, 3, 0),
            (31, "AP_DIE", 1, 4, 0), (32, "EMC_MOLD", 1, 5, 5), (41, "RDL_TOP", 1, 6, 0), (51, "DRAM", 1, 7, 0),
            (61, "HEAT_BLOCK", 1, 8, 0)]
_PARTS_B = [(11, "SOLDER_BALL_BOT", 2, 1, 0), (21, "SUBSTRATE_BOT", 1, 3, 0), (31, "AP_DIE", 1, 4, 0),
            (32, "EMC_MOLD", 1, 5, 5), (71, "LID", 1, 8, 0)]
_MATS = {1: ("*MAT_ELASTIC_TITLE", "solder", 7.4e-9, 4.0e4, 0.35),
         2: ("*MAT_RIGID_TITLE", "passive_rigid", 3.9e-9, 2.0e5, 0.25),
         3: ("*MAT_ELASTIC_TITLE", "substrate", 2.0e-9, 2.5e4, 0.30),
         4: ("*MAT_ELASTIC_TITLE", "die", 2.33e-9, 1.3e5, 0.28),
         5: ("*MAT_ELASTIC_TITLE", "emc", 2.0e-9, 2.0e4, 0.30),
         6: ("*MAT_ELASTIC_TITLE", "rdl", 2.2e-9, 3.0e4, 0.30),
         7: ("*MAT_ELASTIC_TITLE", "dram", 2.33e-9, 1.2e5, 0.28),
         8: ("*MAT_ELASTIC_TITLE", "copper", 8.9e-9, 1.1e5, 0.34)}


def _build_a(m: _Model) -> list[tuple[int, list[int], str]]:
    for cx in (2.0, 5.0, 8.0):                                       # 솔더볼(장착면 z = 0)
        for cy in (2.0, 5.0, 8.0):
            m.box(_lin(cx - 0.2, cx + 0.2, 1), _lin(cy - 0.2, cy + 0.2, 1), _lin(0.0, 0.1, 1), lambda *c: 11)
    for x0, y0 in ((3.0, 3.25), (6.0, 6.25)):                        # 수동소자(볼보다 짧다 → 장착면 아님)
        m.box(_lin(x0, x0 + 1.0, 2), _lin(y0, y0 + 0.5, 1), _lin(0.04, 0.10, 1), lambda *c: 12)

    def core(cx: float, cy: float, cz: float) -> int:
        if cz < 0.25:
            return 21
        if cz > 0.65:
            return 41
        if 3.0 < cx < 7.0 and 3.0 < cy < 7.0 and cz < 0.45:
            return 31
        return 32

    m.box(_grid(0, 10, 1.0), _grid(0, 10, 1.0), [0.10, 0.25, 0.45, 0.65, 0.75], core)
    m.box(_grid(1, 9, 1.0), _grid(1, 9, 1.0), _lin(0.75, 1.05, 2), lambda *c: 51)
    m.box(_grid(2, 8, 1.0), _grid(2, 8, 1.0), _lin(1.05, 1.35, 2), lambda *c: 61)
    return [(101, [11, 12], "balls_passives"), (102, [21], "substrate"), (103, [41], "rdl_top"),
            (104, [51], "dram"), (105, [61], "heat_block")]


def _build_b(m: _Model) -> list[tuple[int, list[int], str]]:
    for cx in (1.5, 4.5, 7.5, 10.5):
        for cy in (1.5, 4.5, 7.5, 10.5):
            m.box(_lin(cx - 0.25, cx + 0.25, 1), _lin(cy - 0.25, cy + 0.25, 1), _lin(0.0, 0.12, 1), lambda *c: 11)

    def core(cx: float, cy: float, cz: float) -> int:
        if cz < 0.30:
            return 21
        if 3.0 < cx < 9.0 and 3.0 < cy < 9.0 and cz < 0.60:
            return 31
        return 32

    m.box(_grid(0, 12, 1.0), _grid(0, 12, 1.0), [0.12, 0.30, 0.60, 0.90], core)
    m.box(_grid(0, 12, 1.0), _grid(0, 12, 1.0), _lin(0.90, 1.10, 1), lambda *c: 71)
    return [(101, [11], "balls"), (102, [21], "substrate"), (103, [32], "mold"), (104, [71], "lid")]


def _f10(v: object) -> str:
    if isinstance(v, int):
        return f"{v:10d}"
    return f"{float(v):10.4g}".rjust(10)


# 원래 바닥(솔더볼, z = 0)이 보는 방향 → 적절 회전(행렬식 +1, 반사 없음). 충격 축이 x인 시험기 모델에서 잘라 온 패키지처럼
# 두께 방향이 z가 아닌 모델을 만든다.
BOTTOM_FACE_ROTATIONS: dict[str, tuple[tuple[int, int, int], ...]] = {
    "+z": ((1, 0, 0), (0, -1, 0), (0, 0, -1)),
    "-x": ((0, 0, 1), (0, 1, 0), (-1, 0, 0)),
    "+x": ((0, 0, -1), (0, 1, 0), (1, 0, 0)),
    "-y": ((1, 0, 0), (0, 0, 1), (0, -1, 0)),
    "+y": ((1, 0, 0), (0, 0, -1), (0, 1, 0)),
}


def synthetic_package_k(variant: str = "a", *, extra_keywords: bool = False, bottom_face: str = "-z") -> str:
    """합성 패키지 `.k` 텍스트(결정적). 가상 치수 — 실제 제품 치수 아님. bottom_face = 원래 바닥이 보는 방향
    (기본 −z = 지금 모델 그대로, 바이트 불변)."""
    m = _Model()
    if variant == "a":
        sets = _build_a(m)
        parts = _PARTS_A
        ties = [(1, 101, 102, "balls_to_substrate"), (2, 104, 103, "dram_to_rdl"), (3, 105, 104, "heat_to_dram")]
    elif variant == "b":
        sets = _build_b(m)
        parts = _PARTS_B
        ties = [(1, 101, 102, "balls_to_substrate"), (2, 104, 103, "lid_to_mold")]
    else:
        raise ValueError(f"알 수 없는 변형: {variant!r}")
    used_mids = sorted({p[3] for p in parts})
    L: list[str] = ["*KEYWORD", "*TITLE", f"matfit synthetic package {variant} (virtual dimensions)",
                    "$ MATFIT SYNTHETIC PACKAGE - virtual dimensions and properties (NOT a real product)",
                    "$ units ton-mm-s-N-MPa",
                    "*CONTROL_TERMINATION", "$#  endtim", _f10(1.0e-3),
                    "*DATABASE_BINARY_D3PLOT", "$#      dt", _f10(1.0e-5)]
    L += ["*SECTION_SOLID_TITLE", "pkg_solid_elform1", "$#   secid    elform       aet", _f10(1) + _f10(1) + _f10(0),
          "*SECTION_SOLID_TITLE", "pkg_solid_elform2", "$#   secid    elform       aet", _f10(2) + _f10(2) + _f10(0)]
    L += ["*HOURGLASS", "$#    hgid       ihq        qm", _f10(5) + _f10(6) + _f10(0.1)]
    for mid in used_mids:
        kw, title, ro, e, pr = _MATS[mid]
        L += [kw, title, "$#     mid        ro         e        pr"]
        if kw.startswith("*MAT_RIGID"):
            L += [_f10(mid) + _f10(ro) + _f10(e) + _f10(pr), _f10(0.0) + _f10(0.0) + _f10(0.0),
                  _f10(0.0) * 6]
        else:
            L += [_f10(mid) + _f10(ro) + _f10(e) + _f10(pr)]
    L.append("*PART")
    for pid, name, secid, mid, hg in parts:
        L += ["$# title", name, "$#     pid     secid       mid     eosid      hgid",
              _f10(pid) + _f10(secid) + _f10(mid) + _f10(0) + _f10(hg)]
    for sid, pids, title in sets:
        L += ["*SET_PART_LIST_TITLE", title, "$#     sid", _f10(sid), "".join(_f10(p) for p in pids)]
    # 절점 세트(상부 방열/뚜껑 윗면 중심 근처 절점 몇 개) — 재번호 확인용
    top_z = max(z for _, _, _, z in m.nodes)
    top = [nid for nid, _, _, z in m.nodes if abs(z - top_z) < 1e-9][:4]
    L += ["*SET_NODE_LIST", "$#     sid", _f10(201), "".join(_f10(n) for n in top)]
    for cid, s1, s2, title in ties:
        L += ["*CONTACT_TIED_SURFACE_TO_SURFACE_ID", "$#     cid title", _f10(cid) + title,
              "$#    ssid      msid     sstyp     mstyp", _f10(s1) + _f10(s2) + _f10(2) + _f10(2),
              "$#      fs        fd", _f10(0.0) + _f10(0.0), "$#     sfs       sfm", _f10(1.0) + _f10(1.0)]
    if extra_keywords:
        L += ["*DEFINE_CURVE", "$#    lcid", _f10(7), f"{0.0:20.6g}{0.0:20.6g}", f"{1.0:20.6g}{1.0:20.6g}",
              "*CONSTRAINED_EXTRA_NODES_SET", _f10(61) + _f10(201)]
    L += ["*NODE", "$#   nid               x               y               z"]
    rot = BOTTOM_FACE_ROTATIONS.get(bottom_face) if bottom_face != "-z" else None
    if bottom_face != "-z" and rot is None:
        raise ValueError(f"알 수 없는 바닥 방향: {bottom_face!r}")
    for nid, x, y, z in m.nodes:
        if rot is not None:
            x, y, z = (r[0] * x + r[1] * y + r[2] * z + 0.0 for r in rot)
        L.append(f"{nid:8d}{x:16.6f}{y:16.6f}{z:16.6f}")
    L += ["*ELEMENT_SOLID", "$#   eid     pid      n1      n2      n3      n4      n5      n6      n7      n8"]
    for eid, pid, conn in m.elems:
        L.append(f"{eid:8d}{pid:8d}" + "".join(f"{n:8d}" for n in conn))
    L.append("*END")
    return "\n".join(L) + "\n"


def synthetic_package_bytes(variant: str = "a", **kw) -> bytes:
    return synthetic_package_k(variant, **kw).encode("utf-8")
