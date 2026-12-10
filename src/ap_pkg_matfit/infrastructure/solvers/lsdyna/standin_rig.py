"""대역 시험기(stand-in rig) 생성 (단계 8 Q1).

요약본(docs/reference/chit_rig_skeleton.k)의 10파트(PID·이름·SECID·MID·bbox)를 축 정렬 구조 격자 Hexa로 채우되
bbox가 겹치는 쌍은 한쪽에서 겹침 영역을 빼(홈·포켓, `_cuts`) 어떤 두 파트도 체적이 겹치지 않게 하고,
요약본의 `*CONTROL_*`·`*DATABASE_*`·`*CONTACT_*`·`*SET_*`·`*CONSTRAINED_NODAL_RIGID_BODY`·`*PART`·`*SECTION_*`·
`*MAT_*` 블록(요약본 32~677줄)을 바이트 그대로 붙인다. 절점·요소 ID는 1부터(원본 rig과 다름).
`tools/make_standin_rig.py`가 `resources/rigs/chit_standin/rig.k`를 쓴다.
"""
from __future__ import annotations

import math

STANDIN_VERSION = 2

# (pid, 이름, secid, mid, x 범위, y 범위, z 범위) — 요약본 머리 표 순서
SKELETON_PARTS: tuple[tuple[int, str, int, int, tuple[float, float], tuple[float, float], tuple[float, float]], ...] = (
    (22, "PCB_BLR", 8096, 4, (-3.01, -2.21), (15.00, 65.00), (3.39, 63.39)),
    (10007, "STAGE", 1, 3, (-57.51, -22.51), (5.00, 75.00), (-38.00, 66.00)),
    (10011, "POP_BODY", 2, 5, (-22.51, -10.01), (0.23, 79.78), (-1.38, 78.17)),
    (6534840, "SENSOR", 2, 2, (-42.37, -34.51), (32.75, 47.24), (33.02, 47.51)),
    (6534842, "SUPPORT", 1, 1, (-142.37, -42.37), (4.99, 74.99), (-59.73, 55.27)),
    (6534843, "JIG_SUPPORT_L", 2, 5, (-10.01, -5.01), (15.00, 25.00), (8.39, 68.39)),
    (6534844, "JIG_SUPPORT_R", 2, 5, (-10.01, -5.01), (55.00, 65.00), (8.39, 68.39)),
    (6534845, "SENSOR_STEEL", 2, 6534843, (-42.37, -34.51), (37.02, 42.98), (37.33, 43.20)),
    (6534847, "BENDING_JIG", 1, 5, (-10.01, -3.01), (15.00, 65.00), (13.39, 63.40)),
    (6534850, "Tip_200R", 8098, 6534839, (-2.12, 58.12), (30.00, 50.00), (28.41, 48.39)),
)

_TABLE_HEAD = ("$ PID      Part Name       SecID   MatID   Elements   Nodes   Dx(mm)  Dy(mm)  Dz(mm)"
               "   X_Range           Y_Range           Z_Range")


Box = tuple[tuple[float, float], tuple[float, float], tuple[float, float]]
_SNAP_MM = 0.05          # 이보다 가까운 격자 경계는 합친다(요약본 bbox의 0.01 mm 어긋남으로 생기는 얇은 조각 방지)


def _box(name: str) -> Box:
    for _pid, n, _s, _m, xr, yr, zr in SKELETON_PARTS:
        if n == name:
            return (xr, yr, zr)
    raise KeyError(name)


def _cuts() -> dict[str, tuple[tuple[Box, tuple[Box, ...]], ...]]:
    """겹침 제거 규칙: 파트 이름 → ((빼는 상자, 빼지 않는 예외 상자들), ...). 요소 중심으로 판정.

    요약본 bbox끼리 겹치는 쌍마다 한쪽에서 겹침 영역을 뺀다.
    - STAGE: SENSOR 자리를 충격 반대쪽(−x, STAGE 뒷면)까지 관통하는 포켓으로 뺀다.
    - SUPPORT: STAGE 자리를 빼서 스테이지가 앉는 턱(홈)을 만든다. 단 STAGE 포켓 통로는 남겨
      SUPPORT 혀가 센서 뒷면(x = −42.37)까지 받친다(TIE_SENSOR가 SENSOR를 STAGE·SUPPORT에 묶는 것과 맞음).
    - SENSOR: SENSOR_STEEL 자리를 뺀다(고리 모양). BENDING_JIG: JIG_SUPPORT_L/R 자리를 뺀다(양 끝 턱).
    """
    stage, sensor = _box("STAGE"), _box("SENSOR")
    channel: Box = ((stage[0][0], sensor[0][1]), sensor[1], sensor[2])
    return {
        "SUPPORT": ((stage, (channel,)),),
        "STAGE": ((channel, ()),),
        "SENSOR": ((_box("SENSOR_STEEL"), ()),),
        "BENDING_JIG": ((_box("JIG_SUPPORT_L"), ()), (_box("JIG_SUPPORT_R"), ())),
    }


def _inside(c: tuple[float, float, float], b: Box) -> bool:
    return all(r[0] < v < r[1] for v, r in zip(c, b))


def _axis_lines(lo: float, hi: float, extra: list[float], size: float, min_cells: int) -> list[float]:
    """[lo, hi]의 균등 격자(size 이하)에 절단 경계(extra)를 끼워 넣는다. 경계에 너무 가까운 균등 선은 뺀다."""
    brk = [lo, hi]
    for v in sorted(extra):
        if lo + _SNAP_MM < v < hi - _SNAP_MM and all(abs(v - b) > _SNAP_MM for b in brk):
            brk.append(v)
    n = max(min_cells, math.ceil((hi - lo) / size - 1e-9))
    step = (hi - lo) / n
    uni = [lo + (hi - lo) * i / n for i in range(1, n)]
    return sorted(brk + [u for u in uni if all(abs(u - b) > 0.4 * step for b in brk)])


def _part_mesh(name: str, box: Box, cuts: tuple[tuple[Box, tuple[Box, ...]], ...], size: float):
    spans = [r[1] - r[0] for r in box]
    thin = min(range(3), key=lambda i: spans[i]) if name.upper().startswith("PCB") else -1   # 얇은 PCB 2층 이상
    axes = []
    for a in range(3):
        extra = [v for cb, ex in cuts for b in (cb, *ex) for v in b[a]]
        axes.append(_axis_lines(box[a][0], box[a][1], extra, size, 2 if a == thin else 1))
    xs, ys, zs = axes
    cells = []
    for k in range(len(zs) - 1):
        for j in range(len(ys) - 1):
            for i in range(len(xs) - 1):
                c = ((xs[i] + xs[i + 1]) / 2, (ys[j] + ys[j + 1]) / 2, (zs[k] + zs[k + 1]) / 2)
                if any(_inside(c, cb) and not any(_inside(c, e) for e in ex) for cb, ex in cuts):
                    continue
                cells.append((i, j, k))
    return xs, ys, zs, cells


def standin_rig_text(element_size_mm: float = 10.0) -> str:
    if not (element_size_mm > 0 and math.isfinite(element_size_mm)):
        raise ValueError("element_size_mm > 0")
    node_lines: list[str] = []
    elem_lines: list[str] = []
    rows: list[str] = []
    nid = 0
    eid = 0
    cuts = _cuts()
    for pid, name, secid, mid, xr, yr, zr in SKELETON_PARTS:
        spans = (xr[1] - xr[0], yr[1] - yr[0], zr[1] - zr[0])
        xs, ys, zs, cells = _part_mesh(name, (xr, yr, zr), cuts.get(name, ()), element_size_mm)
        used = sorted({(i + di, j + dj, k + dk) for i, j, k in cells
                       for di in (0, 1) for dj in (0, 1) for dk in (0, 1)}, key=lambda t: (t[2], t[1], t[0]))
        ids: dict[tuple[int, int, int], int] = {}
        for i, j, k in used:                            # 쓰이는 절점만(고아 절점 없음), z·y·x 순
            nid += 1
            ids[(i, j, k)] = nid
            node_lines.append(f"{nid:8d}{xs[i]:16.6f}{ys[j]:16.6f}{zs[k]:16.6f}")
        for i, j, k in cells:
            eid += 1
            ns = (ids[i, j, k], ids[i + 1, j, k], ids[i + 1, j + 1, k], ids[i, j + 1, k],
                  ids[i, j, k + 1], ids[i + 1, j, k + 1], ids[i + 1, j + 1, k + 1], ids[i, j + 1, k + 1])
            elem_lines.append(f"{eid:8d}{pid:8d}" + "".join(f"{v:8d}" for v in ns))
        n_el, n_nd = len(cells), len(used)
        rows.append(f"$ {pid:<8} {name:<15} {secid:>5} {mid:>7} {n_el:>10} {n_nd:>7} "
                    f"{spans[0]:7.2f} {spans[1]:7.2f} {spans[2]:7.2f}   "
                    f"[{xr[0]:7.2f}, {xr[1]:7.2f}] [{yr[0]:7.2f}, {yr[1]:7.2f}] [{zr[0]:7.2f}, {zr[1]:7.2f}]")
    head = [
        "*KEYWORD",
        f"$ MATFIT STANDIN RIG v{STANDIN_VERSION}",
        "$ Stand-in CHIT rig generated by ap_pkg_matfit (standin_rig.py) from the issue #9 skeleton",
        "$ (docs/reference/chit_rig_skeleton.k): each of the 10 parts fills its skeleton bbox with hexa,",
        "$ minus the regions of overlapping parts (SUPPORT seat for STAGE, STAGE pocket for SENSOR,",
        "$ SENSOR hole for SENSOR_STEEL, BENDING_JIG notches for JIG_SUPPORT_L/R): no two parts overlap.",
        f"$ (element size <= {element_size_mm:g} mm, PCB >= 2 layers). Units: ton, mm, s, N, MPa, mJ.",
        "$ NOTE: node and element IDs start at 1 and DIFFER from the original rig (200R_ROOT_R_2.k).",
        "$ *SET_NODE_LIST/*SET_SEGMENT/*CONSTRAINED_NODAL_RIGID_BODY are copied from the skeleton as-is",
        "$ and still reference original node IDs that do not exist in this mesh.",
        "$------------------------------------------------------------------------------",
        _TABLE_HEAD,
        "$------------------------------------------------------------------------------",
        *rows,
        "$------------------------------------------------------------------------------",
    ]
    parts = ["\n".join(head), "\n", _SKELETON_BODY,
             "*NODE\n", "$#   nid               x               y               z\n",
             "\n".join(node_lines), "\n",
             "*ELEMENT_SOLID\n", "$#   eid     pid      n1      n2      n3      n4      n5      n6      n7      n8\n",
             "\n".join(elem_lines), "\n", "*END\n"]
    return "".join(parts)


# 요약본 32~677줄(그대로). 끝 줄바꿈 포함. 원본 줄 끝 공백은 편집기가 지우지 않도록 마지막 한 칸을 \x20으로 적는다.
_SKELETON_BODY = """*CONTROL_BULK_VISCOSITY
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
         1         0       1.0         0         0         0                   \x20
$     DTDT    RESPLT     NEIPB   QUADSLD    CUBSLD   DELERES
$#    dtdt    resplt     neipb   quadsld    cubsld   deleres
         1         0         0         0         0         0
*CONTACT_TIED_SURFACE_TO_SURFACE_ID
$#     cid                                                                 title
       101TIE_STAGE_POP_BODY
$     SSID      MSID     SSTYP     MSTYP    SBOXID    MBOXID       SPR       MPR
$#   surfa     surfb  surfatyp  surfbtyp   saboxid   sbboxid      sapr      sbpr
         9        11         2         2         0         0         0         0
$       FS        FD        DC        VC       VDC    PENCHK        BT        DT
$#      fs        fd        dc        vc       vdc    penchk        bt        dt
       0.0       0.0       0.0       0.0       0.0         0       0.01.00000E20
$      SFS       SFM       SST       MST      SFST      SFMT       FSF       VSF
$#    sfsa      sfsb      sast      sbst     sfsat     sfsbt       fsf       vsf
       1.0       1.0       0.0       0.0       1.0       1.0       1.0       1.0
*SET_PART_LIST
$HMSET
$HMNAME SETS       9SET-POP_BODY
$      SID       DA1       DA2       DA3       DA4SOLVER
$#     sid       da1       da2       da3       da4    solver
         9       0.0       0.0       0.0       0.0MECH
$#    pid1      pid2      pid3      pid4      pid5      pid6      pid7      pid8
     10011         0         0         0         0         0         0         0
*SET_PART_LIST
$HMSET
$HMNAME SETS      11SET-STAGE
$      SID       DA1       DA2       DA3       DA4SOLVER
$#     sid       da1       da2       da3       da4    solver
        11       0.0       0.0       0.0       0.0MECH
$#    pid1      pid2      pid3      pid4      pid5      pid6      pid7      pid8
     10007         0         0         0         0         0         0         0
*CONTACT_TIED_SURFACE_TO_SURFACE_ID
$#     cid                                                                 title
       109TIE_SENSOR
$     SSID      MSID     SSTYP     MSTYP    SBOXID    MBOXID       SPR       MPR
$#   surfa     surfb  surfatyp  surfbtyp   saboxid   sbboxid      sapr      sbpr
        15        21         2         2         0         0         0         0
$       FS        FD        DC        VC       VDC    PENCHK        BT        DT
$#      fs        fd        dc        vc       vdc    penchk        bt        dt
       0.0       0.0       0.0       0.0       0.0         0       0.01.00000E20
$      SFS       SFM       SST       MST      SFST      SFMT       FSF       VSF
$#    sfsa      sfsb      sast      sbst     sfsat     sfsbt       fsf       vsf
       1.0       1.0       0.0       0.0       1.0       1.0       1.0       1.0
*SET_PART_LIST
$HMSET
$HMNAME SETS      15SET-CON-SENSOR
$      SID       DA1       DA2       DA3       DA4SOLVER
$#     sid       da1       da2       da3       da4    solver
        15       0.0       0.0       0.0       0.0MECH
$#    pid1      pid2      pid3      pid4      pid5      pid6      pid7      pid8
     10007   6534842         0         0         0         0         0         0
*SET_PART_LIST
$HMSET
$HMNAME SETS      21SET-SENSOR_PART
$      SID       DA1       DA2       DA3       DA4SOLVER
$#     sid       da1       da2       da3       da4    solver
        21       0.0       0.0       0.0       0.0MECH
$#    pid1      pid2      pid3      pid4      pid5      pid6      pid7      pid8
   6534840   6534845         0         0         0         0         0         0
*CONTACT_TIED_SURFACE_TO_SURFACE_ID
$#     cid                                                                 title
       110TIE_STAGE_JIG_SUPPORT
$     SSID      MSID     SSTYP     MSTYP    SBOXID    MBOXID       SPR       MPR
$#   surfa     surfb  surfatyp  surfbtyp   saboxid   sbboxid      sapr      sbpr
         9        16         2         2         0         0         0         0
$       FS        FD        DC        VC       VDC    PENCHK        BT        DT
$#      fs        fd        dc        vc       vdc    penchk        bt        dt
       0.0       0.0       0.0       0.0       0.0         0       0.01.00000E20
$      SFS       SFM       SST       MST      SFST      SFMT       FSF       VSF
$#    sfsa      sfsb      sast      sbst     sfsat     sfsbt       fsf       vsf
       1.0       1.0       0.0       0.0       1.0       1.0       1.0       1.0
*SET_PART_LIST
$HMSET
$HMNAME SETS      16SET-JIG_SUPPORT
$      SID       DA1       DA2       DA3       DA4SOLVER
$#     sid       da1       da2       da3       da4    solver
        16       0.0       0.0       0.0       0.0MECH
$#    pid1      pid2      pid3      pid4      pid5      pid6      pid7      pid8
   6534843   6534844         0         0         0         0         0         0
*CONTACT_TIED_SURFACE_TO_SURFACE_ID
$#     cid                                                                 title
       111TIE_COMP_JIG
$     SSID      MSID     SSTYP     MSTYP    SBOXID    MBOXID       SPR       MPR
$#   surfa     surfb  surfatyp  surfbtyp   saboxid   sbboxid      sapr      sbpr
        23   6534847         2         3         0         0         0         0
$       FS        FD        DC        VC       VDC    PENCHK        BT        DT
$#      fs        fd        dc        vc       vdc    penchk        bt        dt
       0.0       0.0       0.0       0.0       0.0         0       0.01.00000E20
$      SFS       SFM       SST       MST      SFST      SFMT       FSF       VSF
$#    sfsa      sfsb      sast      sbst     sfsat     sfsbt       fsf       vsf
       1.0       1.0       0.0       0.0       1.0       1.0       1.0       1.0
*SET_PART_LIST
$HMSET
$HMNAME SETS      23SET-JIG-SUPPORT
$      SID       DA1       DA2       DA3       DA4SOLVER
$#     sid       da1       da2       da3       da4    solver
        23       0.0       0.0       0.0       0.0MECH
$#    pid1      pid2      pid3      pid4      pid5      pid6      pid7      pid8
   6534843   6534844         0         0         0         0         0         0
*CONTACT_TIED_SURFACE_TO_SURFACE_OFFSET_ID
$#     cid                                                                 title
       391BGA_BLR
$     SSID      MSID     SSTYP     MSTYP    SBOXID    MBOXID       SPR       MPR
$#   surfa     surfb  surfatyp  surfbtyp   saboxid   sbboxid      sapr      sbpr
1000000028        22         2         3         0         0         0         0
$       FS        FD        DC        VC       VDC    PENCHK        BT        DT
$#      fs        fd        dc        vc       vdc    penchk        bt        dt
       0.0       0.0       0.0       0.0       0.0         0       0.01.00000E20
$      SFS       SFM       SST       MST      SFST      SFMT       FSF       VSF
$#    sfsa      sfsb      sast      sbst     sfsat     sfsbt       fsf       vsf
       1.0       1.0     -0.01     -0.01       1.0       1.0       1.0       1.0
*SET_PART_LIST
$HMSET
$HMNAME SETS********AP_BOTTOM
$      SID       DA1       DA2       DA3       DA4SOLVER
$#     sid       da1       da2       da3       da4    solver
1000000028       0.0       0.0       0.0       0.0MECH
$#    pid1      pid2      pid3      pid4      pid5      pid6      pid7      pid8
   6534826   6534827         0         0         0         0         0         0
*CONSTRAINED_NODAL_RIGID_BODY
$HMNAME COMPS 1000141auto2
$HWCOLOR COMPS 1000141      11
$      PID       CID       SID     PNODE      IPRT    DRFLAG    RRFLAG
$#     pid       cid      nsid     pnode      iprt    drflag    rrflag
   5700957         0        30         0         0         0         0
*SET_NODE_LIST
$HMSET
$HMNAME SETS      30rigid5700957nodeset
$      SID       DA1       DA2       DA3       DA4SOLVER
$#     sid       da1       da2       da3       da4    solver       its         -
        30       0.0       0.0       0.0       0.0MECH               1         \x20
$#    nid1      nid2      nid3      nid4      nid5      nid6      nid7      nid8
   2024056   1989035   1989036   1989037   1989038   1989039   1989040   1989041
   1989042   1989043   1989044   1989045   1989046   1989047   1989048   1989049
   1989050   1989605   1989606   1989607   1989608   1992895   1992896   1992897
   1992898   1994898   1994899   1996859   1996860   1996861   1996862   1996863
   1996864   1996865   1996866   1996867   1996868   2004692   2004693   2004694
   2004695   2004696   2004697   2004698   2004699   2004700   2004701   2004702
   2004703   2004704   2012994   2012995   2012996   2012997   2012998   2012999
   2013000   2013001   2013002   2468215   2469223   2469396   2469397   2469428
   2469989   2469990   2470025   2470477   2471272         0         0         0
*CONSTRAINED_NODAL_RIGID_BODY
$HMNAME COMPS 1000141auto2
$HWCOLOR COMPS 1000141      11
$      PID       CID       SID     PNODE      IPRT    DRFLAG    RRFLAG
$#     pid       cid      nsid     pnode      iprt    drflag    rrflag
   5700958         0        31         0         0         0         0
*SET_NODE_LIST
$HMSET
$HMNAME SETS      31rigid5700958nodeset
$      SID       DA1       DA2       DA3       DA4SOLVER
$#     sid       da1       da2       da3       da4    solver       its         -
        31       0.0       0.0       0.0       0.0MECH               1         \x20
$#    nid1      nid2      nid3      nid4      nid5      nid6      nid7      nid8
   1995850   1989172   1989173   1989174   1989175   1989176   1989177   1989178
   1989179   1989180   1989181   1989182   1989183   1989184   1989185   1989186
   1989187   1989188   1989601   1989602   1989603   1989604   1995830   1995831
   1995832   1995833   1995834   1995835   1996220   1996221   1996226   1996227
   1996869   1996870   1996871   1996872   2013450   2013451   2013452   2013453
   2013454   2468911   2469745   2470049   2470067   2470068   2470508   2470536
   2471160   2471250   2471264         0         0         0         0         0
*CONSTRAINED_NODAL_RIGID_BODY
$HMNAME COMPS 1000141auto2
$HWCOLOR COMPS 1000141      11
$      PID       CID       SID     PNODE      IPRT    DRFLAG    RRFLAG
$#     pid       cid      nsid     pnode      iprt    drflag    rrflag
   5700959         0         4         0         0         0         0
*SET_NODE_LIST
$HMSET
$HMNAME SETS       4rigid5700959nodeset
$      SID       DA1       DA2       DA3       DA4SOLVER
$#     sid       da1       da2       da3       da4    solver       its         -
         4       0.0       0.0       0.0       0.0MECH               1         \x20
$#    nid1      nid2      nid3      nid4      nid5      nid6      nid7      nid8
   2009792   1989345   1989346   1989347   1989348   1989349   1989350   1989351
   1989352   1989353   1989354   1989355   1989356   1989357   1989358   1989609
   1989610   1989611   1989612   1992881   1992882   1992883   1992884   1994745
   1994746   1995852   1995853   1995854   1995855   1995856   1995857   1995858
   1995859   1995860   1995861   1995862   1995863   1995864   1995865   1995866
   1995867   1995868   1995869   1995870   1995871   1995872   1995873   1995874
   1995875   1996883   1996884   1996885   1996886   2009778   2009779   2009780
   2009781   2013658   2013659   2013660   2013661   2013662   2468414   2468708
   2469090   2469167   2469574   2469814   2469815   2470342   2471023   2471196
*CONSTRAINED_NODAL_RIGID_BODY
$HMNAME COMPS 1000141auto2
$HWCOLOR COMPS 1000141      11
$      PID       CID       SID     PNODE      IPRT    DRFLAG    RRFLAG
$#     pid       cid      nsid     pnode      iprt    drflag    rrflag
   5700960         0        32         0         0         0         0
*SET_NODE_LIST
$HMSET
$HMNAME SETS      32rigid5700960nodeset
$      SID       DA1       DA2       DA3       DA4SOLVER
$#     sid       da1       da2       da3       da4    solver       its         -
        32       0.0       0.0       0.0       0.0MECH               1         \x20
$#    nid1      nid2      nid3      nid4      nid5      nid6      nid7      nid8
   2003510   1989613   1989614   1989615   1989616   1989617   1989618   1989619
   1989620   1989621   1989622   1992885   1992890   1992891   1992892   1992893
   1992894   1994747   1994748   1996897   1996898   1996899   1996900   1996901
   1996902   1996903   1996904   1996905   1996906   2003490   2003491   2003492
   2003493   2003494   2003495   2003496   2003497   2003498   2003499   2013455
   2013456   2013457   2013458   2013459   2013460   2013461   2015026   2015027
   2015028   2015029   2015030   2468459   2468767   2468768   2468807   2469266
   2469267   2470022   2470334   2470335   2470410         0         0         0
*CONSTRAINED_NODAL_RIGID_BODY
$HMNAME COMPS 1000141auto2
$HWCOLOR COMPS 1000141      11
$      PID       CID       SID     PNODE      IPRT    DRFLAG    RRFLAG
$#     pid       cid      nsid     pnode      iprt    drflag    rrflag
   5700961         0        33         0         0         0         0
*SET_NODE_LIST
$HMSET
$HMNAME SETS      33rigid5700961nodeset
$      SID       DA1       DA2       DA3       DA4SOLVER
$#     sid       da1       da2       da3       da4    solver       its         -
        33       0.0       0.0       0.0       0.0MECH               1         \x20
$#    nid1      nid2      nid3      nid4      nid5      nid6      nid7      nid8
   2003020   1989591   1989592   1989593   1989594   1989595   1989596   1989597
   1989598   1989599   1989600   1992542   1992543   1992544   1992545   1992546
   1992547   1992548   1992549   1992550   1992903   1992904   1992905   1992906
   1994891   1994892   1996839   1996840   1996841   1996842   1996843   1996844
   1996845   1996846   1996847   1996848   2003000   2003001   2003002   2003003
   2003004   2003005   2003006   2003007   2003008   2003009   2004448   2004449
   2004450   2004451   2004452   2004453   2004454   2009756   2009757   2009758
   2009759   2009760   2469220   2469221   2469401   2469402   2469520   2470653
   2470655   2470915   2470916   2471112         0         0         0         0
*CONSTRAINED_NODAL_RIGID_BODY
$HMNAME COMPS 1000141auto2
$HWCOLOR COMPS 1000141      11
$      PID       CID       SID     PNODE      IPRT    DRFLAG    RRFLAG
$#     pid       cid      nsid     pnode      iprt    drflag    rrflag
   5700962         0         7         0         0         0         0
*SET_NODE_LIST
$HMSET
$HMNAME SETS       7rigid5700962nodeset
$      SID       DA1       DA2       DA3       DA4SOLVER
$#     sid       da1       da2       da3       da4    solver       its         -
         7       0.0       0.0       0.0       0.0MECH               1         \x20
$#    nid1      nid2      nid3      nid4      nid5      nid6      nid7      nid8
   2004725   1987905   1987906   1987907   1987908   1987909   1987910   1987911
   1987912   1987913   1987914   1987915   1987916   1987917   1987918   1987919
   1987920   1989332   1989333   1989334   1989335   1996873   1996874   1996875
   1996876   1996877   1996878   1996879   1996880   1996881   1996882   2004705
   2004706   2004707   2004708   2004709   2004710   2004711   2004712   2004713
   2004714   2013439   2013440   2013441   2013442   2013443   2013444   2013445
   2013663   2013664   2013665   2013666   2013667   2468584   2468747   2468916
   2468917   2469034   2469749   2469750   2469804   2470629   2470858         0
*CONSTRAINED_NODAL_RIGID_BODY
$HMNAME COMPS 1000141auto2
$HWCOLOR COMPS 1000141      11
$      PID       CID       SID     PNODE      IPRT    DRFLAG    RRFLAG
$#     pid       cid      nsid     pnode      iprt    drflag    rrflag
   5700963         0         8         0         0         0         0
*SET_NODE_LIST
$HMSET
$HMNAME SETS       8rigid5700963nodeset
$      SID       DA1       DA2       DA3       DA4SOLVER
$#     sid       da1       da2       da3       da4    solver       its         -
         8       0.0       0.0       0.0       0.0MECH               1         \x20
$#    nid1      nid2      nid3      nid4      nid5      nid6      nid7      nid8
   1996423   1989220   1989221   1989222   1989223   1989224   1989225   1989226
   1989227   1989228   1989229   1989230   1989231   1989232   1989233   1989234
   1989235   1989236   1989587   1989588   1989589   1989590   1992907   1992908
   1992909   1992910   1994980   1994981   1996402   1996403   1996404   1996405
   1996406   1996407   1996408   1996409   1996410   1996411   1996849   1996850
   1996851   1996852   1996853   1996854   1996855   1996856   1996857   1996858
   1999456   1999457   1999458   1999459   1999460   1999461   1999462   2004272
   2004273   2004274   2004275   2004276   2468218   2468219   2468420   2469060
   2469108   2469321   2469855   2470228   2470229   2470524         0         0
*PART
$HWCOLOR COMPS      22       5
$NAME
$#                                                                         title
PCB_BLR
$      PID     SECID       MID     EOSID      HGID      GRAV    ADPOPT      TMID
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
        22      8096         4         0         0         0         0         0
*SECTION_SOLID
$HMNAME PROPERTIES      8096Solid
$    SECID    ELFORM
$#   secid    elform       aet         -         -         -    cohoff   gaskett
      8096         1         0                                     0.0       0.0
*MAT_ELASTIC
$HMNAME MATERIAL         4MATL1_1
$HWCOLOR MATERIAL         4      11
$      MID       RHO         E        PR        DA        DB         K
$#     mid        ro         e        pr        da        db  not used  not used
         44.00000E-9   40000.0       0.3       0.0       0.0         0         0
*PART
$HWCOLOR COMPS   10007      10
$NAME
$#                                                                         title
STAGE
$      PID     SECID       MID     EOSID      HGID      GRAV    ADPOPT      TMID
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
     10007         1         3         0         0         0         0         0
*SECTION_SOLID_TITLE
TETRA
$    SECID    ELFORM
$#   secid    elform       aet         -         -         -    cohoff   gaskett
         1         4         0                                     0.0       0.0
*MAT_ELASTIC_TITLE
Stage_elastic
$      MID       RHO         E        PR        DA        DB         K
$#     mid        ro         e        pr        da        db  not used  not used
         38.00000E-9  180000.0      0.33       0.0       0.0         0         0
*PART
$HWCOLOR COMPS   10011      30
$NAME
$#                                                                         title
POP_BODY
$      PID     SECID       MID     EOSID      HGID      GRAV    ADPOPT      TMID
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
     10011         2         5         0         0         0         0         0
*SECTION_SOLID_TITLE
HEXA
$    SECID    ELFORM
$#   secid    elform       aet         -         -         -    cohoff   gaskett
         2        -1         0                                     0.0       0.0
*MAT_ELASTIC
$HMNAME MATERIAL         5MAT-STAGE_AL
$HWCOLOR MATERIAL         5      59
$      MID       RHO         E        PR        DA        DB         K
$#     mid        ro         e        pr        da        db  not used  not used
         52.70000E-9   60000.0      0.33       0.0       0.0         0         0
*PART
$HWCOLOR COMPS 6534840      43
$NAME
$#                                                                         title
SENSOR
$      PID     SECID       MID     EOSID      HGID      GRAV    ADPOPT      TMID
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
   6534840         2         2         0         0         0         0         0
*MAT_ELASTIC_TITLE
Sensor_elastic
$      MID       RHO         E        PR        DA        DB         K
$#     mid        ro         e        pr        da        db  not used  not used
         22.70000E-9   60000.0       0.3       0.0       0.0         0         0
*PART
$HWCOLOR COMPS 6534842      41
$NAME
$#                                                                         title
SUPPORT
$      PID     SECID       MID     EOSID      HGID      GRAV    ADPOPT      TMID
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
   6534842         1         1         0         0         0         0         0
*MAT_ELASTIC_TITLE
Support_elastic
$      MID       RHO         E        PR        DA        DB         K
$#     mid        ro         e        pr        da        db  not used  not used
         18.00000E-9  150000.0       0.3       0.0       0.0         0         0
*PART
$HWCOLOR COMPS 6534843       9
$NAME
$#                                                                         title
JIG_SUPPORT_L
$      PID     SECID       MID     EOSID      HGID      GRAV    ADPOPT      TMID
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
   6534843         2         5         0         0         0         0         0
*PART
$HWCOLOR COMPS 6534844       9
$NAME
$#                                                                         title
JIG_SUPPORT_R
$      PID     SECID       MID     EOSID      HGID      GRAV    ADPOPT      TMID
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
   6534844         2         5         0         0         0         0         0
*PART
$HWCOLOR COMPS 6534845       9
$NAME
$#                                                                         title
SENSOR_STEEL
$      PID     SECID       MID     EOSID      HGID      GRAV    ADPOPT      TMID
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
   6534845         2   6534843         0         0         0         0         0
*MAT_ELASTIC
$HMNAME MATERIAL   6534843MAT_STEEL
$HWCOLOR MATERIAL   6534843      59
$      MID       RHO         E        PR        DA        DB         K
$#     mid        ro         e        pr        da        db  not used  not used
   65348437.80000E-9  250000.0      0.33       0.0       0.0         0         0
*PART
$HWCOLOR COMPS 6534847      11
$NAME
$#                                                                         title
BENDING_JIG
$      PID     SECID       MID     EOSID      HGID      GRAV    ADPOPT      TMID
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
   6534847         1         5         0         0         0         0         0
*PART
$HWCOLOR COMPS 6534850      55
$NAME
$#                                                                         title
Tip_200R
$      PID     SECID       MID     EOSID      HGID      GRAV    ADPOPT      TMID
$#     pid     secid       mid     eosid      hgid      grav    adpopt      tmid
   6534850      8098   6534839         0         0         0         0         0
*SECTION_SOLID
$HMNAME PROPERTIES      8098Solid.1
$    SECID    ELFORM
$#   secid    elform       aet         -         -         -    cohoff   gaskett
      8098         1         0                                     0.0       0.0
*MAT_ELASTIC
$HMNAME MATERIAL   6534839MAT-TIP_AL.1
$HWCOLOR MATERIAL   6534839      10
$      MID       RHO         E        PR        DA        DB         K
$#     mid        ro         e        pr        da        db  not used  not used
   65348392.70000E-9   60000.0      0.33       0.0       0.0         0         0
$$
$$ Sets Defined In HyperMesh
$$
*SET_PART_LIST
$HMSET
$HMNAME SETS       7SET-SENSOR
$      SID       DA1       DA2       DA3       DA4SOLVER
$#     sid       da1       da2       da3       da4    solver
         7       0.0       0.0       0.0       0.0MECH
$#    pid1      pid2      pid3      pid4      pid5      pid6      pid7      pid8
   6534840         0         0         0         0         0         0         0
*SET_PART_LIST
$HMSET
$HMNAME SETS      20SET-PART-POP
$      SID       DA1       DA2       DA3       DA4SOLVER
$#     sid       da1       da2       da3       da4    solver
        20       0.0       0.0       0.0       0.0MECH
$#    pid1      pid2      pid3      pid4      pid5      pid6      pid7      pid8
     10011         0         0         0         0         0         0         0
*SET_PART_LIST
$HMSET
$HMNAME SETS      24SET_PCB
$      SID       DA1       DA2       DA3       DA4SOLVER
$#     sid       da1       da2       da3       da4    solver
        24       0.0       0.0       0.0       0.0MECH
$#    pid1      pid2      pid3      pid4      pid5      pid6      pid7      pid8
        22         0         0         0         0         0         0         0
*SET_SEGMENT
$HMNAME SETSEGMENT      18SET-POP_ELEM
$HWCOLOR SETSEGMENT      18      48
$      SID       DA1       DA2       DA3       DA4SOLVER
$#     sid       da1       da2       da3       da4    solver       its         -
        18       0.0       0.0       0.0       0.0MECH               0         \x20
$#      n1        n2        n3        n4        a1        a2        a3        a4
   9160133   9160132   9160141   9160145       0.0       0.0       0.0       0.0
   9160275   9160236   9160273   9160274       0.0       0.0       0.0       0.0
   9160134   9160136   9160131   9160132       0.0       0.0       0.0       0.0
   9160289   9160287   9160275   9160288       0.0       0.0       0.0       0.0
   9160170   9160049   9160048   9160169       0.0       0.0       0.0       0.0
   9160305   9160302   9160303   9160304       0.0       0.0       0.0       0.0
   9160041   9160064   9160061   9160040       0.0       0.0       0.0       0.0
   9160258   9160328   9160329   9160259       0.0       0.0       0.0       0.0
   9160164   9160047   9160046   9160178       0.0       0.0       0.0       0.0
   9160345   9160342   9160343   9160344       0.0       0.0       0.0       0.0
   9160181   9160175   9160174   9160179       0.0       0.0       0.0       0.0
   9160353   9160350   9160351   9160352       0.0       0.0       0.0       0.0
   9160136   9160041   9160040   9160131       0.0       0.0       0.0       0.0
   9160328   9160289   9160288   9160329       0.0       0.0       0.0       0.0
   9160046   9160080   9160087   9160045       0.0       0.0       0.0       0.0
   9160405   9160344   9160242   9160245       0.0       0.0       0.0       0.0
   9160141   9160143   9160142   9160140       0.0       0.0       0.0       0.0
   9160429   9160274   9160427   9160428       0.0       0.0       0.0       0.0
   9160175   9160178   9160176   9160174       0.0       0.0       0.0       0.0
   9160343   9160353   9160352   9160455       0.0       0.0       0.0       0.0
   9160145   9160141   9160140   9160144       0.0       0.0       0.0       0.0
   9160274   9160273   9160481   9160427       0.0       0.0       0.0       0.0
   9160132   9160131   9160143   9160141       0.0       0.0       0.0       0.0
   9160288   9160275   9160274   9160429       0.0       0.0       0.0       0.0
   9160168   9160170   9160169   9160167       0.0       0.0       0.0       0.0
   9160302   9160528   9160531   9160303       0.0       0.0       0.0       0.0
   9160178   9160046   9160045   9160176       0.0       0.0       0.0       0.0
   9160344   9160343   9160455   9160242       0.0       0.0       0.0       0.0
   9160139   9160135   9160134   9160138       0.0       0.0       0.0       0.0
   9160267   9160537   9160237   9160287       0.0       0.0       0.0       0.0
   9160080   9160046   9160047   9160103       0.0       0.0       0.0       0.0
   9160344   9160405   9160471   9160345       0.0       0.0       0.0       0.0
   9160131   9160040   9160039   9160143       0.0       0.0       0.0       0.0
   9160329   9160288   9160429   9160539       0.0       0.0       0.0       0.0
   9160099   9160048   9160049   9160101       0.0       0.0       0.0       0.0
   9160304   9160545   9160395   9160305       0.0       0.0       0.0       0.0
   9160103   9160047   9160048   9160099       0.0       0.0       0.0       0.0
   9160345   9160471   9160545   9160304       0.0       0.0       0.0       0.0
   9160169   9160048   9160047   9160164       0.0       0.0       0.0       0.0
   9160304   9160303   9160342   9160345       0.0       0.0       0.0       0.0
   9160138   9160134   9160132   9160133       0.0       0.0       0.0       0.0
   9160287   9160237   9160236   9160275       0.0       0.0       0.0       0.0
   9160137   9160042   9160041   9160136       0.0       0.0       0.0       0.0
   9160499   9160268   9160289   9160328       0.0       0.0       0.0       0.0
   9160143   9160039   9160038   9160142       0.0       0.0       0.0       0.0
   9160539   9160429   9160428   9160553       0.0       0.0       0.0       0.0
   9160042   9160065   9160064   9160041       0.0       0.0       0.0       0.0
   9160211   9160499   9160328   9160258       0.0       0.0       0.0       0.0
   9160039   9160069   9160068   9160038       0.0       0.0       0.0       0.0
   9160403   9160539   9160553   9160218       0.0       0.0       0.0       0.0
   9160167   9160169   9160164   9160165       0.0       0.0       0.0       0.0
   9160303   9160531   9160565   9160342       0.0       0.0       0.0       0.0
   9160166   9160165   9160175   9160181       0.0       0.0       0.0       0.0
   9160565   9160505   9160350   9160353       0.0       0.0       0.0       0.0
   9160172   9160168   9160167   9160171       0.0       0.0       0.0       0.0
   9160528   9160204   9160569   9160531       0.0       0.0       0.0       0.0
   9160171   9160167   9160165   9160166       0.0       0.0       0.0       0.0
   9160531   9160569   9160505   9160565       0.0       0.0       0.0       0.0
   9160040   9160061   9160069   9160039       0.0       0.0       0.0       0.0
   9160259   9160329   9160539   9160403       0.0       0.0       0.0       0.0
   9160135   9160137   9160136   9160134       0.0       0.0       0.0       0.0
   9160268   9160267   9160287   9160289       0.0       0.0       0.0       0.0
   9160165   9160164   9160178   9160175       0.0       0.0       0.0       0.0
   9160342   9160565   9160353   9160343       0.0       0.0       0.0       0.0
*SET_SEGMENT
$HMNAME SETSEGMENT      19SET-STAGE_ELEM
$HWCOLOR SETSEGMENT      19      31
$      SID       DA1       DA2       DA3       DA4SOLVER
$#     sid       da1       da2       da3       da4    solver       its         -
        19       0.0       0.0       0.0       0.0MECH               0         \x20
$#      n1        n2        n3        n4        a1        a2        a3        a4
   9161594   9161553   9161636   9161636       0.0       0.0       0.0       0.0
   9161779   9161873   9161767   9161767       0.0       0.0       0.0       0.0
   9161610   9161611   9161635   9161635       0.0       0.0       0.0       0.0
   9161833   9161828   9161872   9161872       0.0       0.0       0.0       0.0
   9161872   9161832   9161833   9161833       0.0       0.0       0.0       0.0
   9161873   9161799   9161798   9161798       0.0       0.0       0.0       0.0
   9161636   9161599   9161600   9161600       0.0       0.0       0.0       0.0
   9161779   9161799   9161873   9161873       0.0       0.0       0.0       0.0
   9161636   9161600   9161594   9161594       0.0       0.0       0.0       0.0
   9161827   9161832   9161872   9161872       0.0       0.0       0.0       0.0
   9161560   9161635   9161559   9161559       0.0       0.0       0.0       0.0
   9161559   9161635   9161581   9161581       0.0       0.0       0.0       0.0
   9161872   9161749   9161827   9161827       0.0       0.0       0.0       0.0
   9161635   9161611   9161581   9161581       0.0       0.0       0.0       0.0
   9161750   9161749   9161872   9161872       0.0       0.0       0.0       0.0
   9161828   9161750   9161872   9161872       0.0       0.0       0.0       0.0
   9161560   9161582   9161635   9161635       0.0       0.0       0.0       0.0
   9161582   9161610   9161635   9161635       0.0       0.0       0.0       0.0
   9161766   9161873   9161780   9161780       0.0       0.0       0.0       0.0
   9161636   9161553   9161552   9161552       0.0       0.0       0.0       0.0
   9161873   9161798   9161780   9161780       0.0       0.0       0.0       0.0
   9161767   9161873   9161766   9161766       0.0       0.0       0.0       0.0
   9161636   9161552   9161593   9161593       0.0       0.0       0.0       0.0
   9161593   9161599   9161636   9161636       0.0       0.0       0.0       0.0
"""
