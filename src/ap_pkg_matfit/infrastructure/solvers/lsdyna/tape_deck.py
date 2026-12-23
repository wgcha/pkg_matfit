"""DCB·ENF 테이프 시편의 LS-DYNA 덱(계약 stage27-tape-static §4): 하중과 무관한 `model.k` 글, 제어·출력·하중을 담은 `main.k` 글.

- 반폭 모델이라 하중 채널에 2를 곱한다. DCB는 위아래 핀을 ±v/2로 벌리므로 벌어짐도 위 핀 변위의 2배다.
- 고정 자유도는 절점마다 합쳐 `*BOUNDARY_SPC_NODE` 한 줄로 쓴다(세트가 겹쳐도 두 번 고정하지 않고, 처방 운동 방향은 비운다).
- 재료 층의 카드는 `MaterialEncoder` 출력을 `*INCLUDE` 하고, 지그·필름 재료만 여기서 쓴다.

실제 LS-DYNA로 돌려 보지 않았다(계약 §9). 특히 단면력(secforc) 부호는 인장이 +라고 가정했다 — 반대면 `SECTION_SIGN`만 고친다.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ap_pkg_matfit.application.ports import ChannelMap, OutputMapping
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.mesh import MeshResult, NodeSet
from ap_pkg_matfit.domain.tape_plan import FILM, JIG_DENSITY, TSSFAC, TapeLoad, velocity_curve
from ap_pkg_matfit.domain.tape_static import TapeAssembly
from ap_pkg_matfit.domain.tests import IMPACTOR_PRESETS

from .chit_deck import STEEL, _check_ids, _check_lines, _contact, _f, _hdr, _part_list, _row

SECID_SOLID, SECID_COHESIVE = 1, 2
ELFORM_SOLID, ELFORM_COHESIVE = 1, 19
HOURGLASS = (1, 6, 1.0)                # hgid, ihq, qm: 요소 하나로도 탄성 굽힘 강성을 맞추는 설정(기존 덱의 0.1과 다르다)
JIG_MID_BASE = 1001                    # 지그·블록 재료 ID = 1001 + 순번(층 재료는 1 ~ 999)
FILM_MID = 1101
CONTACT_IDS = {"support_left": 1, "support_right": 2, "punch": 3}     # rcforc 접촉 ID
CID_CRACK = 4                          # 균열면
PSET_LOAD_BLOCK = 1                    # 단면이 자를 위 블록만 담은 파트 세트
SECTION_CSID = 1
SECTION_SIGN = 1.0                     # secforc z: 위 블록을 당기면 +라고 가정
LCID_VELOCITY = 1
WIDTH_FACTOR = 2.0                     # 반폭 모델의 하중 → 전체 폭
HISTORY_ROWS = 1000                    # 하중·변위·에너지 기록 수
D3PLOT_STATES = 40
_MAX_LAYER_MID = 999


@dataclass(frozen=True, eq=False, slots=True)
class TapeDeckInput:
    assembly: TapeAssembly
    mesh: MeshResult
    mid_map: tuple[tuple[str, int], ...]             # 재료 이름 → MID(팔·테이프)
    load: TapeLoad
    dt2ms: float | None = None                       # None = 쓰지 않음
    end_time_s: float | None = None                  # None = 하중 시간. 더 길면 같은 속도로 계속 간다


def _bad(code: ErrorCode, msg: str) -> MatfitError:
    return MatfitError(code, msg)


def _check(inp: TapeDeckInput) -> None:
    if not inp.mesh.ok:
        failed = ", ".join(c.name for c in inp.mesh.checks if not c.passed)
        raise _bad(ErrorCode.INVALID_INPUT, f"메쉬 검사를 통과하지 못해 덱을 쓰지 않습니다({failed}) — 요소 크기나 치수를 고치세요")
    mids = dict(inp.mid_map)
    c = inp.assembly.coupon
    missing = [m for m in (c.arm_material, c.tape_material) if m not in mids]
    if missing:
        raise _bad(ErrorCode.CARD_INVALID, f"재료 번호(MID)가 없는 재료가 있습니다: {', '.join(missing)}")
    if len(set(mids.values())) != len(inp.mid_map) or not all(1 <= v <= _MAX_LAYER_MID for v in mids.values()):
        raise _bad(ErrorCode.CARD_INVALID, f"재료 번호(MID)는 서로 다른 1 ~ {_MAX_LAYER_MID} 정수여야 합니다: {mids}")


def _end_time(inp: TapeDeckInput) -> float:
    end = inp.load.time_s if inp.end_time_s is None else inp.end_time_s
    for what, v in (("끝 변위", inp.load.end_mm), ("하중 시간", inp.load.time_s), ("종료 시간", end)):
        if not (math.isfinite(v) and v > 0):
            raise _bad(ErrorCode.INVALID_INPUT, f"{what} 값은 0보다 커야 합니다(넣은 값 {v:g})")
    return float(end)


def _node_set(inp: TapeDeckInput, name: str) -> NodeSet:
    return next(s for s in inp.mesh.node_sets if s.name == name)


def _part_id(inp: TapeDeckInput, name: str) -> int:
    return next(p.part_id for p in inp.mesh.parts if p.name == name)


def _jig_material(asm: TapeAssembly) -> str:
    return asm.jig.dcb.material if asm.coupon.kind == "dcb" else asm.jig.enf.material


# ---------------------------------------------------------------- 고정과 처방 운동

def _fixed_sets(asm: TapeAssembly) -> list[tuple[str, tuple[int, int, int]]]:
    """(절점 세트, 고정할 x·y·z)."""
    out = [("sym_y", (0, 1, 0))]
    if asm.coupon.kind == "dcb":
        return [*out, ("pin_upper", (1, 0, 0)), ("pin_lower", (1, 0, 0))]
    out.append(("mid_x", (1, 0, 0)))
    if _jig_material(asm) != "rigid":            # 탄성 롤러는 안쪽 면을 잡는다(강체는 *MAT_RIGID가 고정)
        out += [(f"{r.name}_inner", (1, 1, int(r.role == "support"))) for r in asm.rollers]
    return out


def _moving(inp: TapeDeckInput) -> list[tuple[str, int, float]]:
    """처방 속도: (`*BOUNDARY_PRESCRIBED_MOTION_` 뒤 이름, 세트·파트 ID, z 속도 mm/s)."""
    v = inp.load.velocity_mm_s
    if inp.assembly.coupon.kind == "dcb":
        return [("SET", _node_set(inp, "pin_upper").set_id, v / 2.0), ("SET", _node_set(inp, "pin_lower").set_id, -v / 2.0)]
    if _jig_material(inp.assembly) == "rigid":
        return [("RIGID", _part_id(inp, "punch"), -v)]
    return [("SET", _node_set(inp, "punch_inner").set_id, -v)]


def _spc_lines(inp: TapeDeckInput) -> list[str]:
    fixed = np.zeros((int(inp.mesh.node_ids.max()) + 1, 3), dtype=bool)
    for name, dofs in _fixed_sets(inp.assembly):
        fixed[_node_set(inp, name).node_ids] |= np.array(dofs, dtype=bool)
    nodes = np.flatnonzero(fixed.any(axis=1))
    return ["*BOUNDARY_SPC_NODE", _hdr(("nid", "cid", "dofx", "dofy", "dofz", "dofrx", "dofry", "dofrz")),
            *(_row((n, 0, *(int(d) for d in fixed[n]), 0, 0, 0)) for n in nodes.tolist())]


# ---------------------------------------------------------------- model.k

def _mesh_lines(mesh: MeshResult) -> list[str]:
    out = ["*NODE", "$#" + "nid".rjust(6) + "".join(n.rjust(16) for n in ("x", "y", "z")) + "tc".rjust(8) + "rc".rjust(8)]
    out += [_f(n, 8) + _f(x, 16) + _f(y, 16) + _f(z, 16) + _f(0, 8) + _f(0, 8)
            for n, (x, y, z) in zip(mesh.node_ids.tolist(), mesh.nodes.tolist())]
    out += ["*ELEMENT_SOLID", _hdr(("eid", "pid", "n1", "n2", "n3", "n4", "n5", "n6", "n7", "n8"), 8)]
    out += [_row((eid, pid, *conn), 8) for eid, pid, conn in zip(
        mesh.element_ids.tolist(), mesh.element_part_ids.tolist(), mesh.elements.tolist())]
    return out


def _part_lines(inp: TapeDeckInput) -> list[str]:
    """단면·아워글라스·파트와 지그·필름 재료. 롤러는 굽힘 덱과 같이 아워글라스 카드를 쓰지 않는다."""
    asm, mids = inp.assembly, dict(inp.mid_map)
    hgid, ihq, qm = HOURGLASS
    out = ["*SECTION_SOLID", _hdr(("secid", "elform", "aet")), _row((SECID_SOLID, ELFORM_SOLID, 0)),
           _row((SECID_COHESIVE, ELFORM_COHESIVE, 0)),
           "*HOURGLASS", _hdr(("hgid", "ihq", "qm", "ibq", "q1", "q2", "qb/vdc", "qw")),
           _row((hgid, ihq, qm, 0, 1.5, 0.06, 0.1, 0.1)), "*PART"]
    materials: list[str] = []
    jig, k = _jig_material(asm), 0
    for p in inp.mesh.parts:
        secid, hg = SECID_SOLID, hgid
        if p.role == "layer":
            mid = mids[p.material]
            if p.name == "tape":
                secid, hg = SECID_COHESIVE, 0
        elif p.role == "fixture":
            mid = FILM_MID
            materials += _elastic(mid, "insert film", *FILM)
        else:
            mid, hg = JIG_MID_BASE + k, hgid if asm.coupon.kind == "dcb" else 0
            k += 1
            materials += _rigid(mid, p.name) if jig == "rigid" else _elastic(
                mid, f"{p.name} {jig}", JIG_DENSITY[jig], *IMPACTOR_PRESETS[jig])
        out += ["$# title", p.name, _hdr(("pid", "secid", "mid", "eosid", "hgid", "grav", "adpopt", "tmid")),
                _row((p.part_id, secid, mid, 0, hg, 0, 0, 0))]
    return out + materials


def _elastic(mid: int, title: str, rho: float, e: float, nu: float) -> list[str]:
    return ["*MAT_ELASTIC", f"$# {title}", _hdr(("mid", "ro", "e", "pr", "da", "db", "k")),
            _row((mid, rho, e, nu, 0.0, 0.0, 0.0))]


def _rigid(mid: int, name: str) -> list[str]:
    """강체 롤러: 받침은 모두 고정, 누름 롤러는 z 이동만 자유."""
    return ["*MAT_RIGID", f"$# {name}", _hdr(("mid", "ro", "e", "pr", "n", "couple", "m", "alias")),
            _row((mid, *STEEL, 0.0, 0.0, 0.0)), _hdr(("cmo", "con1", "con2")),
            _row((1.0, 4.0 if name == "punch" else 7.0, 7.0)),
            _hdr(("lco_a1", "a2", "a3", "v1", "v2", "v3")), _row((0.0, 0.0, 0.0, 0.0, 0.0, 0.0))]


def _contact_lines(inp: TapeDeckInput) -> list[str]:
    """ENF의 접촉 네 개와 거기에 쓰는 세그먼트 세트: 롤러 ↔ 시편 겉면, 위 팔 밑면 ↔ 필름·아래 팔 윗면."""
    asm, jig = inp.assembly, inp.assembly.jig
    pairs = [(CONTACT_IDS[r.name], r.name, f"{r.name}_surface", "specimen_bottom" if r.role == "support" else "specimen_top",
              (jig.friction_static, jig.friction_dynamic, jig.friction_decay)) for r in asm.rollers]
    pairs.append((CID_CRACK, "crack_faces", "crack_upper", "crack_lower", (jig.crack_friction, None, 0.0)))
    sets = {s.name: s for s in inp.mesh.segment_sets}
    used = [s for s in inp.mesh.segment_sets if any(s.name in p[2:4] for p in pairs)]
    out: list[str] = []
    for s in used:
        out += ["*SET_SEGMENT", f"$# {s.name}", _hdr(("sid", "da1", "da2", "da3", "da4", "solver")),
                _row((s.set_id, 0.0, 0.0, 0.0, 0.0)), _hdr(("n1", "n2", "n3", "n4"))]
        out += [_row(seg) for seg in np.asarray(s.segments).tolist()]
    for cid, title, first, second, friction in pairs:
        out += _contact("*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID", cid, title, sets[first].set_id, sets[second].set_id,
                        0, 0, *friction)
    return out


def model_text(inp: TapeDeckInput) -> str:
    """형상·파트·지그 재료·세트·접촉·고정. 하중에 따라 달라지지 않아 같은 형상끼리 나눠 쓸 수 있다."""
    _check(inp)
    _check_ids(inp.mesh)
    asm = inp.assembly
    dcb = asm.coupon.kind == "dcb"
    out = ["*KEYWORD", f"$ matfit tape {asm.coupon.kind} model (half width, symmetry plane y = 0)", *_mesh_lines(inp.mesh),
           *_part_lines(inp)]
    for s in inp.mesh.node_sets:
        if any(kind == "SET" and s.set_id == sid for kind, sid, _v in _moving(inp)):
            ids = s.node_ids.tolist()
            out += ["*SET_NODE_LIST", f"$# {s.name}", _hdr(("sid", "da1", "da2", "da3", "da4", "solver")),
                    _row((s.set_id, 0.0, 0.0, 0.0, 0.0)), _hdr(tuple(f"nid{i}" for i in range(1, 9)))]
            out += [_row(ids[i:i + 8]) for i in range(0, len(ids), 8)]
    out += _part_list(PSET_LOAD_BLOCK, "load block", [_part_id(inp, "block_upper")]) if dcb else _contact_lines(inp)
    out += [*_spc_lines(inp), "*END"]
    _check_lines(out, "model.k")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- main.k

def _section_lines(inp: TapeDeckInput) -> list[str]:
    """위 블록을 팔에서 첫 요소의 가운데 높이로 자르는 단면(법선 +z, 넓이 제한 없음)."""
    asm, mesh = inp.assembly, inp.mesh
    used = np.unique(mesh.elements[mesh.element_part_ids == _part_id(inp, "block_upper")])
    z = np.unique(mesh.nodes[np.isin(mesh.node_ids, used), 2])
    x, z0 = float(asm.jig.dcb.block_length_mm) / 2.0, float(z[0] + z[1]) / 2.0
    return ["*DATABASE_CROSS_SECTION_PLANE_ID", "$#    csid  title", _f(SECTION_CSID) + "load_block",
            _hdr(("psid", "xct", "yct", "zct", "xch", "ych", "zch", "radius")),
            _row((PSET_LOAD_BLOCK, x, 0.0, z0, x, 0.0, z0 + 1.0, 0.0)),
            _hdr(("xhev", "yhev", "zhev", "lenl", "lenm", "id", "itype")), _row((x + 1.0, 0.0, z0, 0.0, 0.0, 0, 0))]


def _track_node(inp: TapeDeckInput) -> int:
    """변위를 기록할 절점: DCB는 위 핀, ENF는 누름 롤러 안쪽 면(처방 속도가 그대로 걸린다)."""
    return int(_node_set(inp, "pin_upper" if inp.assembly.coupon.kind == "dcb" else "punch_inner").node_ids.min())


def main_text(inp: TapeDeckInput, includes: Sequence[str]) -> str:
    """제어·출력·하중 곡선·처방 운동과 `*INCLUDE`(형상·재료 파일의 상대 경로)."""
    _check(inp)
    end, load = _end_time(inp), inp.load
    dcb = inp.assembly.coupon.kind == "dcb"
    every, output = end / HISTORY_ROWS, _hdr(("dt", "binary", "lcur", "ioopt"))
    out = ["*KEYWORD", "*TITLE", f"matfit tape {inp.assembly.coupon.kind}", f"$# units: {U.REQUIRED_UNIT_SYSTEM}",
           "*CONTROL_TERMINATION", _hdr(("endtim", "endcyc", "dtmin", "endeng", "endmas")), _row((end, 0, 0.0, 0.0, 0.0)),
           "*CONTROL_TIMESTEP", _hdr(("dtinit", "tssfac", "isdo", "tslimt", "dt2ms", "lctm", "erode", "ms1st")),
           _row((0.0, TSSFAC, 0, 0.0, float(inp.dt2ms or 0.0), 0, 0, 0)),
           "*CONTROL_ENERGY", _hdr(("hgen", "rwen", "slnten", "rylen")), _row((2, 2, 2, 2))]
    for name in ("GLSTAT", "SECFORC" if dcb else "RCFORC", "NODOUT"):
        out += [f"*DATABASE_{name}", output, _row((every, 3, 0, 1))]          # 3 = ASCII와 binout 둘 다
    out += ["*DATABASE_HISTORY_NODE", _hdr(tuple(f"id{i}" for i in range(1, 9))), _row((_track_node(inp),)),
            "*DATABASE_BINARY_D3PLOT", _hdr(("dt", "lcdt", "beam", "npltc", "psetid")),
            _row((end / D3PLOT_STATES, 0, 0, 0, 0))]
    if dcb:
        out += _section_lines(inp)
    curve = list(velocity_curve(load))
    if end > load.time_s:
        curve.append((end, 1.0))
    out += ["*DEFINE_CURVE", _hdr(("lcid", "sidr", "sfa", "sfo", "offa", "offo", "dattyp")),
            _row((LCID_VELOCITY, 0, 1.0, 1.0, 0.0, 0.0, 0)), "$#" + "a1".rjust(18) + "o1".rjust(20),
            *(_row(point, 20) for point in curve)]
    for kind, sid, v in _moving(inp):
        out += [f"*BOUNDARY_PRESCRIBED_MOTION_{kind}", _hdr(("pid" if kind == "RIGID" else "nsid", "dof", "vad", "lcid", "sf")),
                _row((sid, 3, 0, LCID_VELOCITY, v))]
    for path in includes:
        out += ["*INCLUDE", path]
    out.append("*END")
    _check_lines(out, "main.k")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- 결과 채널

def output_mapping(inp: TapeDeckInput) -> OutputMapping:
    """하중 `punch_force`(전체 폭 N), 변위 `punch_displacement`(DCB = 벌어짐 전체, ENF = 누름) — 이름은 굽힘 시험과 같다."""
    node = _track_node(inp)
    if inp.assembly.coupon.kind == "dcb":
        force = ChannelMap("punch_force", "secforc", SECTION_CSID, "z", SECTION_SIGN, WIDTH_FACTOR)
        moved = ChannelMap("punch_displacement", "nodout", node, "z", 1.0, 2.0)
    else:
        force = ChannelMap("punch_force", "rcforc", CONTACT_IDS["punch"], "z", -1.0, WIDTH_FACTOR)
        rigid = _part_id(inp, "punch") if _jig_material(inp.assembly) == "rigid" else 0
        moved = ChannelMap("punch_displacement", "nodout", node, "z", -1.0, rigid_pid=rigid)
    return OutputMapping((force, moved), (("force_displacement", "punch_displacement", "punch_force"),))


__all__ = ["TapeDeckInput", "main_text", "model_text", "output_mapping"]
