"""대역 시험기(stand-in rig) 생성 — CHIT 표준 시험기(이슈 #24 재구성 설명서)를 8절점 육면체로 짠다.

형상은 설명서 §4 좌표 그대로다(반올림 없음). 메쉬는 설명서 §6 권고 크기(약 8 mm)에 맞춘 구조 격자다.
- SUPPORT(6534842): 본체 80×70×115 + 보스 20×40×30(합집합). 보스 격자선은 본체 격자선의 부분집합이라 절점 공유.
- STAGE(10007): L단면(수직판 12 t + 아래 받침 23×16)을 y로 70 압출, 판 위 두 모서리 15×15 45° 챔퍼.
  챔퍼 쪽 y 기둥(5~20, 60~75)은 z ≥ `_CHAMFER_BASE` 구간을 비스듬한 윗변에 맞춰 늘인 매핑 격자다.
- SENSOR(6534840): 축 x 관통 튜브. 외경 = 정20각형(외접원 7.24676, 첫 꼭짓점 1.28°), 내경 r 3.145 원(20등분).
- SENSOR_STEEL(6534845): 정10각 기둥(외접원 3.0, 첫 꼭짓점 6.14°). 둘레 20점(꼭짓점+변 중점)에 나비(O-grid) 코어.
- POP_BODY(10011): 정사각 평판, 13×13×2.
파트끼리 절점을 공유하지 않고 TIED 접촉 2개(101 TIE_STAGE_POP_BODY, 109 TIE_SENSOR)로 잇는다.
하중 경로 POP_BODY → STAGE → SENSOR·SENSOR_STEEL → SUPPORT 보스.
하중 센서 단면(설명서 이슈 #24 코멘트): `*DATABASE_CROSS_SECTION_PLANE_ID` 1, 파트 세트 7(SENSOR만), 법선 +x.
원본의 접촉 110(이 덱에 없는 파트 6534843/6534844 세트 16 참조)과 어떤 접촉도 쓰지 않는 세그먼트 세트 18/19는
없는 대상을 가리키므로 넣지 않는다. 섹션 1은 원본 tet(ELFORM 4) 대신 육면체용 ELFORM −1로 둔다.
`tools/make_standin_rig.py`가 `resources/rigs/chit_standin/rig.k`를 쓴다.
"""
from __future__ import annotations

import math

STANDIN_VERSION = 4

# ---- 설명서 §4 좌표(mm) -------------------------------------------------------------------------
SUP_X = (-142.37030, -62.37030, -42.37033)          # 본체 뒤, 본체 앞=보스 뒤, 보스 앞
SUP_Y = (4.994485, 74.994490)
SUP_Z = (-59.73304, 55.26696)
BOSS_Y = (19.99903, 59.99903)
BOSS_Z = (25.26696, 55.26696)

STG_X = (-57.51, -34.51, -22.51)                    # 받침 뒤, 판 뒤, 판 앞
STG_Y = (5.0, 75.0)
STG_Z = (-38.0, -22.0, 66.0)                        # 바닥, 받침 위, 판 위
CHAMFER = 15.0

SEN_AXIS = (39.99870, 40.26720)
SEN_X = (-42.37, -34.51)
SEN_R_OUT, SEN_N_OUT, SEN_A0 = 7.24676, 20, 1.28
SEN_R_IN = 3.145

STL_AXIS = (39.99903, 40.26445)
STL_X = (-42.37016, -34.51016)
STL_R, STL_N, STL_A0 = 3.0, 10, 6.14

POP_X = (-22.51, -10.01)
POP_Y = (0.23, 79.77546)
POP_Z = (-1.37546, 78.17)

# ---- 메쉬 ---------------------------------------------------------------------------------------
_CHAMFER_BASE = 36.0        # 이 z부터 챔퍼 기둥을 비스듬히 늘인다(= 챔퍼 아래 끝 51 − 15)
_SENSOR_LAYERS = 3          # 설명서 §6: 2.62 mm × 3층 유지
_SENSOR_RADIAL = 2
_STEEL_CORE = 0.45          # 나비 코어 정사각 반폭 / 외접원

# (pid, 이름, secid, mid)
STANDARD_PARTS: tuple[tuple[int, str, int, int], ...] = (
    (6534842, "SUPPORT", 1, 1),
    (10011, "POP_BODY", 2, 5),
    (6534840, "SENSOR", 2, 2),
    (10007, "STAGE", 1, 3),
    (6534845, "SENSOR_STEEL", 2, 6534843),
)

_TABLE_HEAD = ("$ PID      Part Name       SecID   MatID   Elements   Nodes   Dx(mm)  Dy(mm)  Dz(mm)"
               "   X_Range           Y_Range           Z_Range")

Pt = tuple[float, float]


def _split(brk: tuple[float, ...] | list[float], size: float, min_cells: int = 1) -> list[float]:
    """구간 경계 brk를 지나고 각 구간을 size 이하로 균등 분할한 격자선."""
    out = [brk[0]]
    for a, b in zip(brk, brk[1:]):
        n = max(min_cells, math.ceil((b - a) / size - 1e-9))
        out += [a + (b - a) * i / n for i in range(1, n + 1)]
    return out


class _Mesh:
    def __init__(self) -> None:
        self.nodes: list[tuple[float, float, float]] = []
        self.elems: list[tuple[int, ...]] = []
        self.stats: dict[int, tuple[int, int, list[float], list[float]]] = {}

    def node(self, cache: dict, key: object, xyz: tuple[float, float, float]) -> int:
        nid = cache.get(key)
        if nid is None:
            self.nodes.append(xyz)
            nid = cache[key] = len(self.nodes)
        return nid

    def extrude(self, pid: int, quads: list[tuple[Pt, Pt, Pt, Pt]], xs: list[float], cache: dict) -> None:
        """단면(y, z) 사각형들을 x 격자 xs로 쌓는다. 단면 절점은 좌표(1e-6 반올림)로 묶는다."""
        for q in quads:
            area = sum(q[i][0] * q[(i + 1) % 4][1] - q[(i + 1) % 4][0] * q[i][1] for i in range(4))
            if area < 0:
                q = (q[0], q[3], q[2], q[1])
            for k in range(len(xs) - 1):
                ids = [self.node(cache, (round(x, 6), round(p[0], 6), round(p[1], 6)), (x, p[0], p[1]))
                       for x in (xs[k], xs[k + 1]) for p in q]
                self.elems.append((len(self.elems) + 1, pid, *ids))

    def close(self, pid: int, first_elem: int) -> None:
        conn = [e[2:] for e in self.elems[first_elem:]]
        used = {n for c in conn for n in c}
        pts = [self.nodes[n - 1] for n in used]
        lo = [min(p[a] for p in pts) for a in range(3)]
        hi = [max(p[a] for p in pts) for a in range(3)]
        self.stats[pid] = (len(conn), len(used), lo, hi)


def _grid(ys: list[float], zs: list[float], warp=None) -> list[tuple[Pt, Pt, Pt, Pt]]:
    def p(y: float, z: float) -> Pt:
        return warp(y, z) if warp else (y, z)
    return [(p(ys[i], zs[j]), p(ys[i + 1], zs[j]), p(ys[i + 1], zs[j + 1]), p(ys[i], zs[j + 1]))
            for j in range(len(zs) - 1) for i in range(len(ys) - 1)]


def _polygon_points(c: Pt, r: float, n_vertices: int, a0_deg: float, per_edge: int) -> list[Pt]:
    """정다각형(외접원 r) 둘레를 변마다 per_edge 등분한 점, 각도 순."""
    v = [(c[0] + r * math.cos(math.radians(a0_deg + 360.0 * k / n_vertices)),
          c[1] + r * math.sin(math.radians(a0_deg + 360.0 * k / n_vertices))) for k in range(n_vertices)]
    out = []
    for k in range(n_vertices):
        a, b = v[k], v[(k + 1) % n_vertices]
        out += [(a[0] + (b[0] - a[0]) * s / per_edge, a[1] + (b[1] - a[1]) * s / per_edge) for s in range(per_edge)]
    return out


def _ring(inner: list[Pt], outer: list[Pt], layers: int) -> list[tuple[Pt, Pt, Pt, Pt]]:
    n = len(inner)
    loops = [[((1 - t) * a[0] + t * b[0], (1 - t) * a[1] + t * b[1]) for a, b in zip(inner, outer)]
             for t in (i / layers for i in range(layers + 1))]
    return [(loops[l][j], loops[l][(j + 1) % n], loops[l + 1][(j + 1) % n], loops[l + 1][j])
            for l in range(layers) for j in range(n)]


def _support(m: _Mesh, size: float) -> None:
    ys = _split([SUP_Y[0], BOSS_Y[0], BOSS_Y[1], SUP_Y[1]], size)
    zs = _split([SUP_Z[0], BOSS_Z[0], SUP_Z[1]], size)
    cache: dict = {}
    m.extrude(6534842, _grid(ys, zs), _split(SUP_X[:2], size), cache)
    bys = [y for y in ys if BOSS_Y[0] - 1e-9 <= y <= BOSS_Y[1] + 1e-9]
    bzs = [z for z in zs if BOSS_Z[0] - 1e-9 <= z <= BOSS_Z[1] + 1e-9]
    m.extrude(6534842, _grid(bys, bzs), _split(SUP_X[1:], size, 2), cache)


def _stage(m: _Mesh, size: float) -> None:
    y0, y1 = STG_Y
    ya, yb = y0 + CHAMFER, y1 - CHAMFER
    ys = _split([y0, ya, yb, y1], size)
    z_top = STG_Z[2]

    def warp(y: float, z: float) -> Pt:
        """챔퍼 기둥: z_base 위를 비스듬한 윗변(z_top − 챔퍼 깊이)에 맞춰 늘인다."""
        cut = max(0.0, ya - y, y - yb)                      # 이 y에서 위가 깎인 깊이(45°)
        if cut <= 0 or z <= _CHAMFER_BASE:
            return (y, z)
        return (y, _CHAMFER_BASE + (z - _CHAMFER_BASE) * (z_top - cut - _CHAMFER_BASE) / (z_top - _CHAMFER_BASE))

    zs = _split([STG_Z[0], STG_Z[1], _CHAMFER_BASE, z_top], size)
    cache: dict = {}
    m.extrude(10007, _grid(ys, zs, warp), _split(STG_X[1:], size, 2), cache)            # 수직판
    fzs = [z for z in zs if z <= STG_Z[1] + 1e-9]
    m.extrude(10007, _grid(ys, fzs), _split(STG_X[:2], size, 2), cache)                 # 아래 받침


def _sensor(m: _Mesh) -> None:
    outer = _polygon_points(SEN_AXIS, SEN_R_OUT, SEN_N_OUT, SEN_A0, 1)
    inner = [(SEN_AXIS[0] + SEN_R_IN * math.cos(math.radians(SEN_A0 + 360.0 * k / SEN_N_OUT)),
              SEN_AXIS[1] + SEN_R_IN * math.sin(math.radians(SEN_A0 + 360.0 * k / SEN_N_OUT))) for k in range(SEN_N_OUT)]
    m.extrude(6534840, _ring(inner, outer, _SENSOR_RADIAL), _split(SEN_X, 99.0, _SENSOR_LAYERS), {})


def _steel(m: _Mesh) -> None:
    per_side = STL_N // 2                                    # 둘레 2·STL_N 점 = 4 · per_side
    outer = _polygon_points(STL_AXIS, STL_R, STL_N, STL_A0, 2)
    cy, cz = STL_AXIS
    a = _STEEL_CORE * STL_R
    t = [math.tan(math.radians(-45.0 + 90.0 * i / per_side)) for i in range(per_side + 1)]
    sq: list[Pt] = []
    for side in range(4):                                    # 반시계, −45°부터
        for i in range(per_side):
            u = a * t[i]
            dy, dz = ((a, u), (-u, a), (-a, -u), (u, -a))[side]
            sq.append((cy + dy, cz + dz))
    ang = [math.degrees(math.atan2(p[1] - cz, p[0] - cy)) for p in outer]
    shift = min(range(len(outer)), key=lambda j: abs(((ang[j] + 45.0 + 180.0) % 360.0) - 180.0))
    outer = outer[shift:] + outer[:shift]                    # 정사각 첫 점(−45°)에 가장 가까운 점부터
    core = _grid([cy + a * v for v in t], [cz + a * v for v in t])
    m.extrude(6534845, core + _ring(sq, outer, 2), _split(STL_X, 99.0, _SENSOR_LAYERS), {})


def _pop(m: _Mesh) -> None:
    m.extrude(10011, _grid(_split(POP_Y, 99.0, 13), _split(POP_Z, 99.0, 13)), _split(POP_X, 99.0, 2), {})


def standin_mesh(element_size_mm: float = 8.0) -> _Mesh:
    """설명서 §3.2 파트 순서(SUPPORT → POP_BODY → SENSOR → STAGE → SENSOR_STEEL)로 짠 메쉬."""
    if not (element_size_mm > 0 and math.isfinite(element_size_mm)):
        raise ValueError("element_size_mm > 0")
    m = _Mesh()
    for pid, build in ((6534842, lambda: _support(m, element_size_mm)), (10011, lambda: _pop(m)),
                       (6534840, lambda: _sensor(m)), (10007, lambda: _stage(m, element_size_mm)),
                       (6534845, lambda: _steel(m))):
        first = len(m.elems)
        build()
        m.close(pid, first)
    return m


# ---- 카드(설명서 §5·§7, 원본 ID 그대로) -----------------------------------------------------------
_SECTIONS = ((1, "HEXA_BLOCK", -1), (2, "HEXA", -1))       # (secid, 제목, elform) — 원본 1은 TETRA(4)
_MATERIALS = ((3, "Stage_elastic", "8.00000E-9", "180000.0", "0.33"),
              (5, "MAT-STAGE_AL", "2.70000E-9", "60000.0", "0.33"),
              (2, "Sensor_elastic", "2.70000E-9", "60000.0", "0.3"),
              (1, "Support_elastic", "8.00000E-9", "150000.0", "0.3"),
              (6534843, "MAT_STEEL", "7.80000E-9", "250000.0", "0.33"))
_SETS = ((9, "SET-POP_BODY", (10011,)), (11, "SET-STAGE", (10007,)), (15, "SET-CON-SENSOR", (10007, 6534842)),
         (21, "SET-SENSOR_PART", (6534840, 6534845)), (7, "SET-SENSOR", (6534840,)), (20, "SET-PART-POP", (10011,)))
_CONTACTS = ((101, "TIE_STAGE_POP_BODY", 9, 11), (109, "TIE_SENSOR", 15, 21))   # (cid, 제목, SSID, MSID)
_PART_ORDER = (10007, 10011, 6534840, 6534842, 6534845)


def _cards() -> str:
    out: list[str] = []
    for cid, title, sa, sb in _CONTACTS:
        out += ["*CONTACT_TIED_SURFACE_TO_SURFACE_ID",
                "$#     cid                                                                 title",
                f"{cid:>10}{title}",
                "$#   surfa     surfb  surfatyp  surfbtyp   saboxid   sbboxid      sapr      sbpr",
                f"{sa:>10}{sb:>10}         2         2         0         0         0         0",
                "$#      fs        fd        dc        vc       vdc    penchk        bt        dt",
                "       0.0       0.0       0.0       0.0       0.0         0       0.01.00000E20",
                "$#    sfsa      sfsb      sast      sbst     sfsat     sfsbt       fsf       vsf",
                "       1.0       1.0       0.0       0.0       1.0       1.0       1.0       1.0"]
    for sid, name, pids in _SETS:
        row = "".join(f"{p:>10}" for p in (*pids, *([0] * (8 - len(pids)))))
        out += ["*SET_PART_LIST_TITLE", name,
                "$#     sid       da1       da2       da3       da4    solver",
                f"{sid:>10}       0.0       0.0       0.0       0.0MECH",
                "$#    pid1      pid2      pid3      pid4      pid5      pid6      pid7      pid8", row]
    parts = {p[0]: p for p in STANDARD_PARTS}
    for pid in _PART_ORDER:
        _, name, secid, mid = parts[pid]
        out += ["*PART", "$#                                                                         title", name,
                "$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid",
                f"{pid:>10}{secid:>10}{mid:>10}         0         0         0         0         0"]
    for secid, title, elform in _SECTIONS:
        out += ["*SECTION_SOLID_TITLE", title,
                "$#   secid    elform       aet",
                f"{secid:>10}{elform:>10}         0"]
    for mid, title, ro, e, pr in _MATERIALS:
        out += ["*MAT_ELASTIC_TITLE", title,
                "$#     mid        ro         e        pr        da        db  not used",
                f"{mid:>10}{ro:>10}{e:>10}{pr:>10}       0.0       0.0         0"]
    return "\n".join(out) + "\n"


def standin_rig_text(element_size_mm: float = 8.0) -> str:
    m = standin_mesh(element_size_mm)
    rows = []
    for pid, name, secid, mid in STANDARD_PARTS:
        n_el, n_nd, lo, hi = m.stats[pid]
        rows.append(f"$ {pid:<8} {name:<15} {secid:>5} {mid:>7} {n_el:>10} {n_nd:>7} "
                    f"{hi[0] - lo[0]:7.2f} {hi[1] - lo[1]:7.2f} {hi[2] - lo[2]:7.2f}   "
                    f"[{lo[0]:7.2f}, {hi[0]:7.2f}] [{lo[1]:7.2f}, {hi[1]:7.2f}] [{lo[2]:7.2f}, {hi[2]:7.2f}]")
    head = [
        "*KEYWORD",
        f"$ MATFIT STANDIN RIG v{STANDIN_VERSION}",
        "$ Stand-in CHIT tester generated by ap_pkg_matfit (standin_rig.py) from the CHIT standard",
        "$ reconstruction spec (issue #24): SUPPORT (block + boss), STAGE (L-section, 15x15 chamfers),",
        "$ SENSOR (20-gon tube), SENSOR_STEEL (10-gon prism), POP_BODY (13x13x2), all 8-node hexa.",
        f"$ Geometry follows the spec coordinates; mesh size about {element_size_mm:g} mm. Units: ton, mm, s, N, MPa, mJ.",
        "$ Load path POP_BODY -> STAGE -> SENSOR/SENSOR_STEEL -> SUPPORT boss (TIED 101, 109).",
        "$ Omitted: contact 110 / set 16 (parts 6534843/6534844 are not in this deck), segment sets 18/19 (unused).",
        "$ Section 1 uses ELFORM -1 (hexa) instead of the original tetra ELFORM 4.",
        "$ Load cell: cross section 1 cuts SENSOR only (part set 7, plane normal +x, issue #24).",
        "$ Jigs, PCB, package and tip are generated by the CHIT recipe on the POP_BODY mount face (x = -10.01).",
        "$------------------------------------------------------------------------------",
        _TABLE_HEAD,
        "$------------------------------------------------------------------------------",
        *rows,
        "$------------------------------------------------------------------------------",
    ]
    node_lines = [f"{i + 1:8d}{x:16.6f}{y:16.6f}{z:16.6f}" for i, (x, y, z) in enumerate(m.nodes)]
    elem_lines = ["".join(f"{v:8d}" for v in e) for e in m.elems]
    return "".join(["\n".join(head), "\n", _CONTROL, _SECTION, _cards(),
                    "*NODE\n", "$#   nid               x               y               z\n",
                    "\n".join(node_lines), "\n",
                    "*ELEMENT_SOLID\n", "$#   eid     pid      n1      n2      n3      n4      n5      n6      n7      n8\n",
                    "\n".join(elem_lines), "\n", "*END\n"])


# 하중 센서 단면(이슈 #24 코멘트 그대로): 세트 7 = SENSOR만, 법선 +x. CHIT 덱은 이 평면을 쓰고 세트는 새로 만든다.
_SECTION = """*DATABASE_CROSS_SECTION_PLANE_ID
$HWCOLOR CROSSSECTIONS       1      12
$     CSIDNAME
         1crosssection1
$     PSID       XCT       YCT       ZCT       XCH       YCH       ZCH
         7    -37.13   39.9987   40.2672    -36.13   39.9987   40.2672
$     XHEV      YHEV      ZHEV      LENL      LENM        ID     ITYPE
    -37.13   41.9987   43.2672       0.0       0.0         0         0
"""

# 제어·출력 카드(설명서 부록 A = 이슈 #9 요약본 *CONTROL_*·*DATABASE_* 그대로, 줄 끝 공백만 제거)
_CONTROL = """*CONTROL_BULK_VISCOSITY
$       Q1        Q2      TYPE     BTYPE
$#      q1        q2      type     btype    tstype
       1.5      0.06         1         0         0
*CONTROL_CONTACT
$   SLSFAC    RWPNAL    ISLCHK    SHLTHK    PENOPT    THKCHG     ORIEN    ENMASS
$#  slsfac    rwpnal    islchk    shlthk    penopt    thkchg     orien    enmass
       0.1       0.1         1         0         1         0         1         0
$   USRSTR    USRFRC     NSBCS    INTERM     XPENE     SSTHK      ECDT   TIEDPRJ
$#  usrstr    usrfrc     nsbcs    interm     xpene     ssthk      ecdt   tiedprj
         0         0         0         0       4.0         0         0         0
$    SFRIC     DFRIC       EDC       VFC        TH     TH_SF    PEN_SF     PTSCL
$#   sfric     dfric       edc       vfc        th     th_sf    pen_sf     ptscl
       0.0       0.0       0.0       0.0       0.0       0.0       0.0       1.0
$   IGNORE    FRCENG   SKIPRWG    OUTSEG   SPOTSTP   SPOTDEL   SPOTHIN   DIR_TIE
$#  ignore    frceng   skiprwg    outseg   spotstp   spotdel   spothin   dir_tie
         1         0         0         0         0         0       0.0         0
$     ISYM    NSEROD    RWGAPS    RWGDTH     RWKSF      ICOV    SWRADF    ITHOFF
$#    isym    nserod    rwgaps    rwgdth     rwksf      icov    swradf    ithoff
         0         0         1       0.0       1.0         0       0.0         0
$   SHLEDG    PSTIFF    ITHCNT    TDCNOF     FTALL              SHLTRW    IGACTC
$#  shledg    pstiff    ithcnt    tdcnof     ftall         -    shltrw    igactc
         0         0         0         0         0                 0.0         0
*CONTROL_ENERGY
$     HGEN      RWEN    SLNTEN     RYLEN     IRGEN     MATEN
$#    hgen      rwen    slnten     rylen     irgen     maten     drlen     disen
         1         2         2         1         2         1         1         1
*CONTROL_HOURGLASS
$      IHQ        QH
$#     ihq        qh
         5       0.1
*CONTROL_OUTPUT
$    NPOPT    NEECHO    NREFUP    IACCOP     OPIFS    IPNINT    IKEDIT    IFLUSH
$#   npopt    neecho    nrefup    iaccop     opifs    ipnint    ikedit    iflush
         0         0         0         0       0.0         0       100      5000
$    IPRTF    IERODE   TET10S8    MSGMAX    IPCURV      GMDT   IP1DBLT      EOCS
$#   iprtf    ierode   tet10s8    msgmax    ipcurv      gmdt   ip1dblt      eocs
         0         0         1        50         0       0.0         0         0
$    TOLEV    NEWLEG    FRFREQ     MINFO    SOLSIG    MSGFLG    CDETOL
$#   tolev    newleg    frfreq     minfo    solsig    msgflg    cdetol     igeom
         2         0         1         0         0         0      10.0         1
$  PHSCHNG    DEMDEN   ICRFILE   SPC2BND    PENOUT    SHLSIG   HISNOUT    ENGOUT
$# phschng    demden   icrfile   spc2bnd    penout    shlsig   hisnout    engout
         0         0         0         0         0         0         0         0
*CONTROL_SOLID
$    ESORT    FMATRX   NIPTETS    SWLOCL    PSFAIL   T10JTOL      ICOH    TET13K
$#   esort    fmatrx   niptets    swlocl    psfail   t10jtol      icoh    tet13k
         1         0         4         1         0       0.0         0         0
*CONTROL_TERMINATION
$   ENDTIM    ENDCYC     DTMIN    ENDENG    ENDMAS     NOSOL
$#  endtim    endcyc     dtmin    endeng    endmas     nosol
2.60000E-4         0       0.0       0.0       0.0         0
*CONTROL_TIMESTEP
$   DTINIT    TSSFAC      ISDO    TSLIMT     DT2MS      LCTM     ERODE     MS1ST
$#  dtinit    tssfac      isdo    tslimt     dt2ms      lctm     erode     ms1st
       0.0       0.9         0       0.0       0.0         0         0         0
$   DT2MSF   DT2MSLC     IMSCL                         RMSCL     EMSCL      IHDO
$#  dt2msf   dt2mslc     imscl         -         -     rmscl     emscl      ihdo
       0.0         0         0                           0.0       0.0         0
$$DATABASE_OPTION -- Control Cards for ASCII output
*DATABASE_BNDOUT
$       DT    BINARY      LCUR     IOOPT   OPTION1   OPTION2   OPTION3   OPTION4
$#      dt    binary      lcur     ioopt   option1   option2   option3   option4
5.00000E-5         3         0         3         0         0         0         0
*DATABASE_GLSTAT
$       DT    BINARY      LCUR     IOOPT
$#      dt    binary      lcur     ioopt
5.00000E-5         1         0         3
*DATABASE_MATSUM
$       DT    BINARY      LCUR     IOOPT
$#      dt    binary      lcur     ioopt
5.00000E-5         1         0         3
*DATABASE_NCFORC
$       DT    BINARY      LCUR     IOOPT
$#      dt    binary      lcur     ioopt
5.00000E-5         3         0         3
*DATABASE_NODFOR
$       DT    BINARY      LCUR     IOOPT
$#      dt    binary      lcur     ioopt
5.00000E-5         3         0         3
*DATABASE_NODOUT
$       DT    BINARY      LCUR     IOOPT      DTHF     BINHF
$#      dt    binary      lcur     ioopt   option1   option2
5.00000E-5         3         0         3       0.0         0
*DATABASE_RCFORC
$       DT    BINARY      LCUR     IOOPT
$#      dt    binary      lcur     ioopt
1.00000E-8         3         0         3
*DATABASE_SECFORC
$       DT    BINARY      LCUR     IOOPT
$#      dt    binary      lcur     ioopt
1.00000E-8         3         0         3
*DATABASE_BINARY_D3PLOT
$       DT      LCDT      BEAM     NPLTC    PSETID
$#      dt      lcdt      beam     npltc    psetid
       0.0         0         0         0         0
$    IOOPT      RATE    CUTOFF    WINDOW      TYPE      PSET
$#   ioopt      rate    cutoff    window      type      pset
         0       0.0       0.0       0.0         0         0
*DATABASE_EXTENT_BINARY
$    NEIPH     NEIPS    MAXINT    STRFLG    SIGFLG    EPSFLG    RLTFLG    ENGFLG
$#   neiph     neips    maxint    strflg    sigflg    epsflg    rltflg    engflg
         0         0         1         1         1         1         1         1
$   CMPFLG    IEVERP    BEAMIP     DCOMP      SHGE     STSSZ    N3THDT   IALEMAT
$#  cmpflg    ieverp    beamip     dcomp      shge     stssz    n3thdt   ialemat
         0         0         1         1         2         1         2         1
$  NINTSLD   PKP_SEN      SCLP     HYDRO     MSSCL     THERM    INTOUT    NODOUT
$# nintsld   pkp_sen      sclp     hydro     msscl     therm    intout    nodout
         1         0       1.0         0         0         0
$     DTDT    RESPLT     NEIPB   QUADSLD    CUBSLD   DELERES
$#    dtdt    resplt     neipb   quadsld    cubsld   deleres
         1         0         0         0         0         0
"""
