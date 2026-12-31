"""LS-DYNA 덱 빌더: `model.k`(메쉬·지그·접촉·하중·출력) + `material.k`(공용 인코더) + `main.k`.

충격 임팩터가 None·`rigid`면 `*MAT_RIGID` + `*INITIAL_VELOCITY_RIGID_BODY` + rbdout(기존 출력과 바이트 동일).
그 밖(steel/aluminum/urethane/custom)은 변형체: `*MAT_ELASTIC`(ro = 질량 / 임팩터 체적),
`*INITIAL_VELOCITY_GENERATION`(파트 기준, vz = −v0), 상단 중심 절점의 `*DATABASE_HISTORY_NODE` +
`*DATABASE_NODOUT`, Hourglass 제어(`hourglass` 참, None이면 urethane만)는 `*HOURGLASS` hgid 1(ihq 6, qm 0.1).
소형충격(`geometry.chit`)은 `chit_deck`, 테이프 정적 시험(`geometry.tape`)은 `tape_deck`, 테이프 고속 시험(`geometry.dupont`)과 고속
전단 시험(`geometry.dupont_shear`)은 `dupont_deck`이 글을 만든다.
굽힘(3점·4점)의 LS-DYNA 덱은 접촉이 `*CONTACT_AUTOMATIC_ONE_WAY_SURFACE_TO_SURFACE` + 옵션 카드 A·B·C이고, 층은
완전 적분 요소(ELFORM -1)나 1점 적분 + 강성형 아워글래스 제어(IHQ 6)로 푼다. GPU Dyna 덱은 예전 카드 그대로다(계약 bend-deck-elements).
"""
from __future__ import annotations

import dataclasses
import posixpath
import re

import numpy as np

from ap_pkg_matfit.application.ports import (
    ChannelMap, DeckRef, MaterialEncoder, OutputMapping, SimulationCase, _cached_mesh_fingerprint,
)
from ap_pkg_matfit.domain import units as U
from ap_pkg_matfit.domain.errors import ErrorCode, MatfitError
from ap_pkg_matfit.domain.friction import friction_fields
from ap_pkg_matfit.domain.hashing import content_hash, sha256_bytes, to_jsonable
from ap_pkg_matfit.domain.materials import PARAM_UNITS, static_field_hash
from ap_pkg_matfit.domain.mesh import MeshResult, ball_parts, touches_balls
from ap_pkg_matfit.domain.refs import ArtifactRef, WorkspaceRef
from ap_pkg_matfit.domain.tape_case import GPU_MSG, laws_of, load_of, require_valid
from ap_pkg_matfit.domain.tape_plan import carried_mass
from ap_pkg_matfit.domain.tests import IMPACTOR_PRESETS, OutputRequest, TestSetup

from ...files.project_files import LocalProjectFiles
from . import chit_deck, dupont_deck, tape_deck
from .material_cards import format_field
from .raw_cards import check_curve_ids

MAIN_FILE = "main.k"
MODEL_FILE = "model.k"
MATERIAL_FILE = "material.k"
META_FILE = "deck_meta.json"
JIG_MID_BASE = 1001
STEEL = (7.85e-9, 2.1e5, 0.3)      # RO t/mm^3, E MPa, PR
HOURGLASS = (1, 6, 0.1)            # hgid, ihq, qm (우레탄 임팩터; 사내 확정 전 임시값)
BEND_STYLE = "bend-2"              # 굽힘 LS-DYNA 덱의 판. 카드를 바꾸면 올린다(model.k 공유 키에 들어감)
BEND_CONTACT = "*CONTACT_AUTOMATIC_ONE_WAY_SURFACE_TO_SURFACE"
TWO_WAY_CONTACT = "*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE"
BALL_SECTION = 3                   # 볼 배열의 단면: 볼 하나가 요소 하나라 층을 1점 적분으로 풀어도 볼은 완전 적분으로 푼다
FULL_ELFORM = -1                   # 완전 적분(S/R, 납작한 요소용). 2는 납작한 요소에서 굽힘이 뻣뻣하다
_RUN_JOB_RE = re.compile(r"^(runs/[^/]+)/jobs/")


def _f(v, width: int = 10) -> str:
    return format_field(v, width)


def _row(values, width: int = 10) -> str:
    return "".join(_f(v, width) for v in values)


def _hdr(names, width: int = 10) -> str:
    return "$#" + names[0].rjust(width - 2) + "".join(n.rjust(width) for n in names[1:])


def _hexa_volumes(nodes: np.ndarray, elems_idx: np.ndarray) -> np.ndarray:
    p = nodes[elems_idx]  # (M,8,3)
    tets = ((0, 1, 2, 6), (0, 2, 3, 6), (0, 3, 7, 6), (0, 7, 4, 6), (0, 4, 5, 6), (0, 5, 1, 6))
    vol = np.zeros(p.shape[0])
    for a, b, c, d in tets:
        vol += np.einsum("ij,ij->i", np.cross(p[:, b] - p[:, a], p[:, c] - p[:, a]), p[:, d] - p[:, a]) / 6.0
    return np.abs(vol)


def _sampling_dt(request: OutputRequest) -> float:
    for name in ("punch_force", "contact_force"):
        for ch in request.channels:
            if ch.name == name:
                return ch.sampling_dt_s
    if request.channels:
        return request.channels[0].sampling_dt_s
    raise MatfitError(ErrorCode.INVALID_INPUT, "출력 채널 요청이 없다")


def impactor_elastic(setup: TestSetup) -> tuple[float, float, bool] | None:
    """변형체 임팩터의 (E MPa, ν, hourglass). None·rigid면 None(강체)."""
    imp = setup.impactor
    if imp is None or imp.material == "rigid":
        return None
    preset = IMPACTOR_PRESETS.get(imp.material)
    e = imp.e_mpa if imp.e_mpa is not None else (preset[0] if preset else None)
    nu = imp.nu if imp.nu is not None else (preset[1] if preset else None)
    if e is None or nu is None:
        raise MatfitError(ErrorCode.INVALID_INPUT, f"충격체 {imp.material}의 E·ν가 없다")
    hg = imp.hourglass if imp.hourglass is not None else imp.material == "urethane"
    return float(e), float(nu), bool(hg)


def _part_node_index(mesh: MeshResult, pid: int) -> np.ndarray:
    """파트 요소가 쓰는 절점의 0-기반 인덱스 (요소 순서 그대로, 중복 포함)."""
    node_index = {int(n): i for i, n in enumerate(mesh.node_ids.tolist())}
    sel = mesh.element_part_ids == pid
    return np.vectorize(node_index.__getitem__)(mesh.elements[sel])


def impactor_density(case: SimulationCase) -> float:
    """임팩터 ro = 질량 / 임팩터 요소 체적(t/mm^3)."""
    mass = case.setup.load.impactor_mass_t
    if mass is None or mass <= 0:
        raise MatfitError(ErrorCode.INVALID_INPUT, "충격 임팩터 질량이 없다")
    idx = _part_node_index(case.mesh, _Layout(case).jig_pid["impactor"])
    return float(mass) / float(_hexa_volumes(np.asarray(case.mesh.nodes), idx).sum())


def impactor_top_node(case: SimulationCase) -> int:
    """임팩터 상단 중심 절점 ID: 최고 z 절점 중 (중심 x, 폭 중앙 y)에 가장 가까운 것, 동률은 작은 ID."""
    mesh = case.mesh
    lay = _Layout(case)
    cyl = next(j for j in lay.jigs if j.name == "impactor")
    idx = np.unique(_part_node_index(mesh, lay.jig_pid["impactor"]))
    pts = np.asarray(mesh.nodes)[idx]
    ids = mesh.node_ids[idx]
    top = pts[:, 2] >= pts[:, 2].max() - 1e-9
    y_mid = 0.5 * (cyl.y_min + cyl.y_max)
    dist = np.round(np.abs(pts[:, 0] - cyl.center_x) + np.abs(pts[:, 1] - y_mid), 9)
    best = min(zip(dist[top].tolist(), ids[top].tolist()))
    return int(best[1])


JIG_DENSITY = {"steel": 7.85e-9, "aluminum": 2.7e-9}    # t/mm^3
JIG_INNER_SET_BASE = 301                                  # 탄성 지그 안쪽 면 절점 세트 ID(301 + 지그 순번)


def elastic_jigs(case: SimulationCase) -> list:
    """탄성(steel·aluminum) 굽힘 지그. 강체 지그·임팩터는 제외."""
    return [j for j in case.geometry.jigs if j.name != "impactor" and getattr(j, "material", "rigid") != "rigid"]


def jig_inner_nodes(case: SimulationCase, name: str) -> np.ndarray:
    """탄성 지그 셸의 안쪽 면(r = R(1-f)) 절점 ID(정렬). 받침은 이 면을 고정, 압자는 이 면에 속도를 준다."""
    lay = _Layout(case)
    cyl = next(j for j in lay.jigs if j.name == name)
    idx = np.unique(_part_node_index(case.mesh, lay.jig_pid[name]))
    pts = np.asarray(case.mesh.nodes)[idx]
    r = np.hypot(pts[:, 0] - cyl.center_x, pts[:, 2] - cyl.center_z)
    r_in = cyl.radius * (1.0 - case.geometry.jig.radial_thickness_fraction)
    sel = np.abs(r - r_in) <= 1e-6 * max(cyl.radius, 1.0)
    return np.sort(case.mesh.node_ids[idx][sel])


def punch_track_node(case: SimulationCase) -> int:
    """탄성 압자 변위 기록 절점: 안쪽 면 절점 중 가장 작은 ID(속도가 그대로 걸린다)."""
    return int(jig_inner_nodes(case, _Layout(case).punches[0])[0])


class _Layout:
    """메쉬 파트·세트·지그 순서에서 덱 ID(PID·MID·접촉 순번)를 정한다."""

    def __init__(self, case: SimulationCase) -> None:
        mesh = case.mesh
        self.jigs = list(case.geometry.jigs)
        jig_parts = {p.jig_name: p for p in mesh.parts if p.role == "jig"}
        self.layer_parts = [p for p in mesh.parts if p.role == "layer"]
        self.jig_pid = {j.name: jig_parts[j.name].part_id for j in self.jigs}
        self.jig_mid = {j.name: JIG_MID_BASE + i for i, j in enumerate(self.jigs)}
        self.contact_id = {j.name: i + 1 for i, j in enumerate(self.jigs)}   # rcforc 접촉 순번
        self.sets = {s.name: s for s in mesh.segment_sets}
        self.punches = [j.name for j in self.jigs if j.role == "punch"]


def _output_mapping(case: SimulationCase) -> OutputMapping:
    """시험별 채널 매핑(설계서 §11: 채널 ID·부호는 실해석 인수 때 확정, 현재 규칙이 기준)."""
    lay = _Layout(case)
    kind = case.setup.jig.kind
    if kind == "compact_impact":
        imp = "impactor"
        disp = (ChannelMap("impactor_displacement", "rbdout", lay.jig_pid[imp], "z", -1.0)
                if impactor_elastic(case.setup) is None
                else ChannelMap("impactor_displacement", "nodout", impactor_top_node(case), "z", -1.0))
        return OutputMapping(
            (ChannelMap("contact_force", "rcforc", lay.contact_id[imp], "z", -1.0), disp),
            (("force_time", "time", "contact_force"),
             ("force_displacement", "impactor_displacement", "contact_force")))
    forces = tuple(ChannelMap("punch_force", "rcforc", lay.contact_id[p], "z", -1.0) for p in lay.punches)
    p0 = next(j for j in lay.jigs if j.name == lay.punches[0])
    disp = (ChannelMap("punch_displacement", "rbdout", lay.jig_pid[p0.name], "z", -1.0)
            if getattr(p0, "material", "rigid") == "rigid"
            else ChannelMap("punch_displacement", "nodout", punch_track_node(case), "z", -1.0))
    return OutputMapping(forces + (disp,), (("force_displacement", "punch_displacement", "punch_force"),))


def _check_ids(mesh: MeshResult) -> None:
    for name, arr, width in (("node", mesh.node_ids, 8), ("element", mesh.element_ids, 8),
                             ("part", mesh.element_part_ids, 8)):
        if arr.size and (int(arr.min()) < 1 or len(str(int(arr.max()))) > width):
            raise MatfitError(ErrorCode.CARD_INVALID, f"{name} ID가 {width}자 필드에 들어가지 않는다")


def is_bending(case: SimulationCase) -> bool:
    """굽힘 3점·4점(처방 속도로 누르는 지그 시험)인가. 간이 소형충격은 아니다."""
    return case.setup.load.kind == "prescribed_velocity" and case.setup.jig.kind != "compact_impact"


def _hourglass_card() -> list[str]:
    return ["*HOURGLASS", _hdr(("hgid", "ihq", "qm", "ibq", "q1", "q2", "qb", "qw")),
            _row((HOURGLASS[0], HOURGLASS[1], HOURGLASS[2], 0, 1.5, 0.06, 0.1, 0.1))]


def _contact_abc() -> list[str]:
    """접촉 옵션 카드 A·B·C: SOFT 1(강성 차이가 큰 접촉), IGNORE 1(초기 관통을 한꺼번에 밀어내지 않음), 나머지는 기본값."""
    return [_hdr(("soft", "sofscl", "lcidab", "maxpar", "sbopt", "depth", "bsort", "frcfrq")),
            _row((1, 0.1, 0, 1.025, 2.0, 2, 0, 1)),
            _hdr(("penmax", "thkopt", "shlthk", "snlog", "isym", "i2d3d", "sldthk", "sldstf")),
            _row((0.0, 0, 0, 0, 0, 0, 0.0, 0.0)),
            _hdr(("igap", "ignore", "dprfac", "dtstif")), _row((1, 1, 0.0, 0.0))]


def punch_kinetic(case: SimulationCase) -> float:
    """처방 속도로 끌려가는 압자의 운동 에너지 mJ(정적인지와 무관해 에너지 점검에서 뺀다)."""
    lay, nodes = _Layout(case), np.asarray(case.mesh.nodes)
    mass = 0.0
    for j in lay.jigs:
        if j.role == "punch":
            ro = JIG_DENSITY.get(getattr(j, "material", "rigid"), STEEL[0])
            mass += ro * float(_hexa_volumes(nodes, _part_node_index(case.mesh, lay.jig_pid[j.name])).sum())
    return 0.5 * mass * case.setup.load.velocity_mm_s ** 2


def _model_text(case: SimulationCase, request: OutputRequest, gpu: bool = False) -> str:
    """`model.k` 본문(골든 고정 키워드 순서). 재료 MID는 `card_context.mid_map`. `gpu` = GPU Dyna가 푸는 카드만 쓴다."""
    bend = is_bending(case) and not gpu
    full = bend and case.setup.pkg_element == "full"
    mesh, setup, geo = case.mesh, case.setup, case.geometry
    lay = _Layout(case)
    mids = dict(case.card_context.mid_map)
    missing = sorted({p.material for p in lay.layer_parts if p.material not in mids})
    if missing:
        raise MatfitError(ErrorCode.CARD_INVALID, f"층 재료 MID 매핑 없음: {missing}")
    _check_ids(mesh)
    dt = _sampling_dt(request)
    elastic = impactor_elastic(setup) if setup.jig.kind == "compact_impact" else None
    end = setup.load.end_time_s
    v = setup.load.velocity_mm_s
    L: list[str] = ["*KEYWORD", "*TITLE",
                    f"matfit model {setup.test_id} {setup.jig.profile_id} {setup.orientation}"]
    L += ["*CONTROL_TERMINATION", _hdr(("endtim", "endcyc", "dtmin", "endeng", "endmas")),
          _row((end, 0, 0.0, 0.0, 0.0))]
    dt2ms = setup.load.dt2ms_s if setup.load.dt2ms_s is not None else 0.0    # 케이스 Time step(음수 = mass scaling)
    L += ["*CONTROL_TIMESTEP", _hdr(("dtinit", "tssfac", "isdo", "tslimt", "dt2ms", "lctm", "erode", "ms1st")),
          _row((0.0, 0.9, 0, 0.0, dt2ms, 0, 0, 0))]
    for kw in ("*DATABASE_RCFORC", "*DATABASE_RBDOUT"):
        L += [kw, _hdr(("dt", "binary", "lcur", "ioopt")), _row((dt, 1, 0, 1))]
    if bend:                     # 에너지 기록: 정적으로 볼 만한지(운동)·아워글래스가 큰지
        L += ["*DATABASE_GLSTAT", _hdr(("dt", "binary", "lcur", "ioopt")), _row((dt, 1, 0, 1)),
              "*CONTROL_ENERGY", _hdr(("hgen", "rwen", "slnten", "rylen")), _row((2, 2, 2, 2))]
    ejigs = elastic_jigs(case)
    ejig_names = {j.name for j in ejigs}
    track = None
    if elastic is not None:
        track = impactor_top_node(case)
    elif any(j.role == "punch" for j in ejigs):
        track = punch_track_node(case)
    if track is not None:
        L += ["*DATABASE_NODOUT", _hdr(("dt", "binary", "lcur", "ioopt")), _row((dt, 1, 0, 1)),
              "*DATABASE_HISTORY_NODE", _hdr(tuple(f"id{i}" for i in range(1, 9))),
              _row((track,))]
    # 절점: i8, 3×16, i8, i8
    L += ["*NODE", "$#" + "nid".rjust(6) + "".join(n.rjust(16) for n in ("x", "y", "z")) + "tc".rjust(8)
          + "rc".rjust(8)]
    for nid, (x, y, z) in zip(mesh.node_ids.tolist(), mesh.nodes.tolist()):
        L.append(_f(int(nid), 8) + _f(x, 16) + _f(y, 16) + _f(z, 16) + _f(0, 8) + _f(0, 8))
    # 요소: eid pid n1..n8 (10×8 한 줄)
    L += ["*ELEMENT_SOLID", _hdr(("eid", "pid", "n1", "n2", "n3", "n4", "n5", "n6", "n7", "n8"), 8)]
    for eid, pid, conn in zip(mesh.element_ids.tolist(), mesh.element_part_ids.tolist(), mesh.elements.tolist()):
        L.append(_row((int(eid), int(pid), *(int(n) for n in conn)), 8))
    L += ["*SECTION_SOLID", _hdr(("secid", "elform", "aet")), _row((1, FULL_ELFORM if full else 1, 0)), _row((2, 1, 0))]
    balls = ball_parts(geo.blocks) if bend and not full else ()
    if balls:
        L.append(_row((BALL_SECTION, FULL_ELFORM, 0)))
    # 아워글래스 제어를 거는 파트: 우레탄 등 충격체, 굽힘의 층(1점 적분일 때)·탄성 지그
    layer_hg = HOURGLASS[0] if bend and not full else 0
    jig_hg = {j.name: HOURGLASS[0] for j in ejigs if bend}
    if elastic is not None and elastic[2]:
        jig_hg["impactor"] = HOURGLASS[0]
    if layer_hg or jig_hg:
        L += _hourglass_card()
    part_hdr = _hdr(("pid", "secid", "mid", "eosid", "hgid", "grav", "adpopt", "tmid"))
    L.append("*PART")
    for p in lay.layer_parts:
        sec, hg = (BALL_SECTION, 0) if p.part_id in balls else (1, layer_hg)
        L += ["$# title", p.name, part_hdr, _row((p.part_id, sec, mids[p.material], 0, hg, 0, 0, 0))]
    for j in lay.jigs:
        hg = jig_hg.get(j.name, 0)
        L += ["$# title", j.name, part_hdr, _row((lay.jig_pid[j.name], 2, lay.jig_mid[j.name], 0, hg, 0, 0, 0))]
    # 강체 지그(변형체 임팩터·탄성 지그는 아래 *MAT_ELASTIC)
    L.append("*MAT_RIGID")
    for j in lay.jigs:
        if j.name in ejig_names:
            continue
        ro, e, pr = STEEL
        if j.name == "impactor":
            if elastic is not None:
                continue
            ro = impactor_density(case)
        con1 = 7.0 if j.role == "support" else 4.0
        L += [f"$# {j.name}", _hdr(("mid", "ro", "e", "pr", "n", "couple", "m", "alias")),
              _row((lay.jig_mid[j.name], ro, e, pr, 0.0, 0.0, 0.0)),
              _hdr(("cmo", "con1", "con2")), _row((1.0, con1, 7.0)),
              _hdr(("lco_a1", "a2", "a3", "v1", "v2", "v3")), _row((0.0, 0.0, 0.0, 0.0, 0.0, 0.0))]
    if elastic is not None:
        L += ["*MAT_ELASTIC", "$# impactor", _hdr(("mid", "ro", "e", "pr", "da", "db", "k")),
              _row((lay.jig_mid["impactor"], impactor_density(case), elastic[0], elastic[1], 0.0, 0.0, 0.0))]
    for j in ejigs:
        e, pr = IMPACTOR_PRESETS[j.material]
        L += ["*MAT_ELASTIC", f"$# {j.name} {j.material}", _hdr(("mid", "ro", "e", "pr", "da", "db", "k")),
              _row((lay.jig_mid[j.name], JIG_DENSITY[j.material], e, pr, 0.0, 0.0, 0.0))]
    # 탄성 지그 안쪽 면 절점 세트: 받침 = 전 자유도 고정, 압자 = x·y 고정 + z 속도
    for k, j in enumerate(lay.jigs):
        if j.name not in ejig_names:
            continue
        sid = JIG_INNER_SET_BASE + k
        ids = jig_inner_nodes(case, j.name).tolist()
        L += ["*SET_NODE_LIST", f"$# {j.name}_inner", _hdr(("sid", "da1", "da2", "da3", "da4", "solver")),
              _row((sid, 0.0, 0.0, 0.0, 0.0)), _hdr(tuple(f"nid{i}" for i in range(1, 9)))]
        L += [_row(tuple(int(n) for n in ids[i:i + 8])) for i in range(0, len(ids), 8)]
        fixz = 1 if j.role == "support" else 0
        L += ["*BOUNDARY_SPC_SET", f"$# {j.name}_inner",
              _hdr(("nsid", "cid", "dofx", "dofy", "dofz", "dofrx", "dofry", "dofrz")),
              _row((sid, 0, 1, 1, fixz, 0, 0, 0))]
    # 세그먼트 세트(메쉬 ID·이름 그대로)
    for s in mesh.segment_sets:
        L += ["*SET_SEGMENT", f"$# {s.name}", _hdr(("sid", "da1", "da2", "da3", "da4", "solver")),
              _row((s.set_id, 0.0, 0.0, 0.0, 0.0)), _hdr(("n1", "n2", "n3", "n4"))]
        L += [_row(tuple(int(n) for n in seg)) for seg in np.asarray(s.segments).tolist()]
    # 접촉: 지그마다 (순번 = rcforc 접촉 ID). fs fd dc = 지그↔시편 마찰(단계 18 D2, 기본 0)
    # one-way는 slave(지그) 절점이 master(시편)를 뚫는지만 본다. 거꾸로면 시편 절점 사이로 작은 롤러가 빠진다
    # 볼에 닿는 지그는 양방향: 볼이 지그 절점 사이에 놓일 수 있어 볼 절점도 지그를 뚫는지 본다(계약 ball-array §4)
    fric = friction_fields(setup.friction_static, setup.friction_dynamic, setup.friction_decay)
    for j in lay.jigs:
        contact_kw = BEND_CONTACT if bend and not touches_balls(geo, j) else TWO_WAY_CONTACT
        slave = lay.sets.get(f"{j.name}_surface")
        master = lay.sets.get("specimen_bottom" if j.role == "support" else "specimen_top")
        if slave is None or master is None:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"접촉 세트 없음: {j.name}")
        L += [contact_kw, f"$# contact {lay.contact_id[j.name]}: {j.name}",
              _hdr(("ssid", "msid", "sstyp", "mstyp", "sboxid", "mboxid", "spr", "mpr")),
              _row((slave.set_id, master.set_id, 0, 0, 0, 0, 0, 0)),
              _hdr(("fs", "fd", "dc", "vc", "vdc", "penchk", "bt", "dt")),
              _row((*fric, 0.0, 0.0, 0, 0.0, 0.0)),
              _hdr(("sfs", "sfm", "sst", "mst", "sfst", "sfmt", "fsf", "vsf")),
              _row((1.0, 1.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0))]
        if bend:
            L += _contact_abc()
    # 다단 블록 사이 TIED(단계 16): 항상 지그 접촉 뒤 — rcforc 지그 접촉 순번·출력 매핑 불변
    for b in geo.blocks[1:]:
        if b.mold >= 0:              # 몰딩 안 블록은 몰딩과 절점을 공유하고, 밑면은 몰딩의 TIED에 들어 있다
            continue
        slave, master = lay.sets.get(f"tied_{b.name}_slave"), lay.sets.get(f"tied_{b.name}_master")
        if slave is None or master is None:
            raise MatfitError(ErrorCode.INVALID_INPUT, f"TIED 세트 없음: 블록 {b.name}")
        L += ["*CONTACT_TIED_SURFACE_TO_SURFACE", f"$# tied {b.name}",
              _hdr(("ssid", "msid", "sstyp", "mstyp", "sboxid", "mboxid", "spr", "mpr")),
              _row((slave.set_id, master.set_id, 0, 0, 0, 0, 0, 0)),
              _hdr(("fs", "fd", "dc", "vc", "vdc", "penchk", "bt", "dt")),
              _row((0.0, 0.0, 0.0, 0.0, 0.0, 0, 0.0, 0.0)),
              _hdr(("sfs", "sfm", "sst", "mst", "sfst", "sfmt", "fsf", "vsf")),
              _row((1.0, 1.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0))]
    if setup.load.kind == "prescribed_velocity":
        L += ["*DEFINE_CURVE", _hdr(("lcid", "sidr", "sfa", "sfo", "offa", "offo", "dattyp")),
              _row((1, 0, 1.0, 1.0, 0.0, 0.0, 0)),
              "$#" + "a1".rjust(18) + "o1".rjust(20), _row((0.0, 1.0), 20), _row((end, 1.0), 20)]
        rigid_p = [p for p in lay.punches if p not in ejig_names]
        if rigid_p:
            L += ["*BOUNDARY_PRESCRIBED_MOTION_RIGID", _hdr(("pid", "dof", "vad", "lcid", "sf"))]
            L += [_row((lay.jig_pid[p], 3, 0, 1, -v)) for p in rigid_p]
        el_p = [p for p in lay.punches if p in ejig_names]
        if el_p:
            L += ["*BOUNDARY_PRESCRIBED_MOTION_SET", _hdr(("nsid", "dof", "vad", "lcid", "sf"))]
            L += [_row((JIG_INNER_SET_BASE + [j.name for j in lay.jigs].index(p), 3, 0, 1, -v)) for p in el_p]
    elif elastic is not None:
        for p in lay.punches:
            L += ["*INITIAL_VELOCITY_GENERATION",
                  _hdr(("id", "styp", "omega", "vx", "vy", "vz", "ivatn", "icid")),
                  _row((lay.jig_pid[p], 2, 0.0, 0.0, 0.0, -v, 0, 0)),
                  _hdr(("xc", "yc", "zc", "nx", "ny", "nz", "phase", "irigid")),
                  _row((0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0, 0))]
    else:
        L += ["*INITIAL_VELOCITY_RIGID_BODY", _hdr(("pid", "vx", "vy", "vz", "vxr", "vyr", "vzr"))]
        L += [_row((lay.jig_pid[p], 0.0, 0.0, -v, 0.0, 0.0, 0.0)) for p in lay.punches]
    L.append("*END")
    for ln in L:
        if len(ln) > 80 or "\t" in ln:
            raise MatfitError(ErrorCode.CARD_INVALID, f"덱 줄 형식 오류(80자·탭): {ln[:40]!r}…")
    return "\n".join(L) + "\n"


def _model_key(case: SimulationCase, gpu: bool = False) -> str:
    """model.k 공유 키: 셋업(케이스 ID 제외)·형상·메쉬 지문·MID 매핑. 굽힘 LS-DYNA 덱은 판도 넣는다 — 같은 실행에서
    GPU 덱이나 업데이트 전 덱과 같은 파일을 나눠 쓰지 않게."""
    style = {"deck": BEND_STYLE} if is_bending(case) and not gpu else {}
    return content_hash({"setup": dataclasses.replace(case.setup, case_id=""), "geometry": case.geometry,
                         "mesh": _cached_mesh_fingerprint(case.mesh), "mid_map": case.card_context.mid_map,
                         "unit_system": case.card_context.unit_system, **style})


def _main_text(model_rel: str) -> str:
    return f"*KEYWORD\n*INCLUDE\n{model_rel}\n*INCLUDE\n{MATERIAL_FILE}\n*END\n"


def _tape_input(case: SimulationCase) -> tape_deck.TapeDeckInput | None:
    """테이프 정적 케이스의 덱 입력(다른 시험은 None). 성립하지 않는 재료 값이면 NUMERICAL_FAILURE."""
    asm = case.geometry.tape
    if asm is None:
        return None
    arm, law = laws_of(asm, {m.material: dict(m.fields) for m in case.material.materials})
    require_valid(asm, law)
    load = case.setup.load
    return tape_deck.TapeDeckInput(asm, case.mesh, case.card_context.mid_map,
                                   load_of(asm, arm, load.velocity_mm_s, load.end_time_s), load.dt2ms_s)


class LsDynaDeckBuilder:  # DeckBuilder
    """`gpu` = GPU Dyna로 풀 덱(굽힘은 지원하는 카드만 쓰고(ELFORM 1), 테이프 시험은 거절한다)."""

    def __init__(self, files: LocalProjectFiles, encoder: MaterialEncoder, gpu: bool = False) -> None:
        self._files = files
        self._encoder = encoder
        self._gpu = gpu

    def _check_lock(self, case: SimulationCase) -> None:
        if case.lock_static_hash is None:
            return
        units = {k: PARAM_UNITS[k.partition(".")[2]] for k in case.locked_keys
                 if k.partition(".")[2] in PARAM_UNITS}
        sh = static_field_hash(case.material.parameters, case.locked_keys, case.material.model_id,
                               case.material.schema_version, units)
        if sh != case.lock_static_hash:
            raise MatfitError(ErrorCode.LOCK_MISMATCH, "덱의 정적 값이 확정값과 다릅니다")

    def build(self, case: SimulationCase, request: OutputRequest, target: WorkspaceRef) -> DeckRef:
        if case.geometry.chit is not None:   # CHIT(단계 8): rig_fixed + model + case + material 4파일 덱
            return chit_deck.build(self._files, self._encoder, case, request, target)
        dupont = case.geometry.dupont or case.geometry.dupont_shear      # 테이프 고속·고속 전단
        if self._gpu and (case.geometry.tape is not None or dupont is not None):
            raise MatfitError(ErrorCode.INVALID_INPUT, GPU_MSG)
        if case.card_context.unit_system != U.REQUIRED_UNIT_SYSTEM:
            raise MatfitError(ErrorCode.INVALID_INPUT,
                              f"단위계는 {U.REQUIRED_UNIT_SYSTEM}만 허용: {case.card_context.unit_system}")
        if not case.mesh.ok:
            raise MatfitError(ErrorCode.INVALID_INPUT, "메쉬 검사 실패 모델로 덱을 만들 수 없다")
        self._check_lock(case)
        if dupont is not None:      # 소형충격처럼 시험기를 포함한 덱
            return dupont_deck.build(self._files, self._encoder, case, request, target)
        tape = _tape_input(case)
        bundle = self._encoder.encode(case.material, case.card_context)   # MID 범위·단위 검사 포함
        if case.geometry.compression is not None:   # 압축(단계 29): 평판 두 장 + 처방 속도
            from . import compression_deck
            return compression_deck.build(self._files, case, bundle, request, target)
        text = (_model_text(case, request, self._gpu) if tape is None else tape_deck.model_text(tape)).encode("utf-8")
        if case.material.raw_cards:   # 원본 재료카드 곡선·표 ID가 덱 전체에서 유일한지(단계 18)
            check_curve_ids(bundle.text.encode("utf-8"), ((MODEL_FILE, text),))
        key = _model_key(case, self._gpu) if tape is None else sha256_bytes(text)    # 테이프 model.k는 하중과 무관해 글이 같으면 나눠 쓴다
        m = _RUN_JOB_RE.match(target.path)
        if m is not None:  # 잡 시도 폴더: 실행 안 models/<model_id>/model.k 공유
            shared = f"{m.group(1)}/models/m-{key[:12]}/{MODEL_FILE}"
            rel = posixpath.relpath(shared, target.path)
        else:
            shared = f"{target.path}/{MODEL_FILE}"
            rel = MODEL_FILE
        if self._files.exists(shared) and self._files.read_bytes(shared) == text:  # 같은 모델: 다시 쓰지 않음
            sha = sha256_bytes(text)
            model_ref = ArtifactRef(f"lsdyna_model-{sha[:12]}", shared, "lsdyna_model", 1, sha)
        else:
            model_ref = self._files.write_bytes_atomic(shared, text, kind="lsdyna_model")
        if len(rel) > 78:  # include 경로가 길면 잡 폴더에 복사
            rel = MODEL_FILE
            model_ref = self._files.write_bytes_atomic(f"{target.path}/{MODEL_FILE}", text, kind="lsdyna_model")
        mat = self._files.write_bytes_atomic(f"{target.path}/{MATERIAL_FILE}", bundle.text.encode("utf-8"),
                                             kind="lsdyna_material")
        main_text = _main_text(rel) if tape is None else tape_deck.main_text(tape, (rel, MATERIAL_FILE))
        main = self._files.write_bytes_atomic(f"{target.path}/{MAIN_FILE}", main_text.encode("utf-8"),
                                              kind="lsdyna_main")
        meta = {
            "end_time_s": case.setup.load.end_time_s, "model": rel, "model_sha256": model_ref.sha256,
            "material_sha256": mat.sha256, "encoder_version": bundle.encoder_version,
            "test_id": case.setup.test_id, "impactor": to_jsonable(case.setup.impactor)}
        if tape is not None:     # 판독기의 에너지 점검용(있으면 테이프 정적 시험의 결과로 읽는다)
            meta |= {"tape_load": to_jsonable(tape.load), "carried_mass_t": carried_mass(tape.assembly, tape.mesh)}
        elif is_bending(case) and not self._gpu:      # 같은 점검(굽힘): 닿고 나서 10 %가 지난 때부터 본다
            load = case.setup.load
            touch = min(case.setup.jig.initial_gap_mm / load.velocity_mm_s, load.end_time_s)
            meta["static_check"] = {"start_s": touch + 0.1 * (load.end_time_s - touch), "carried_mj": punch_kinetic(case)}
        self._files.write_json_atomic(f"{target.path}/{META_FILE}", meta, kind="lsdyna_deck_meta")
        fp = content_hash({"main": main.sha256, "model": model_ref.sha256, "material": mat.sha256})
        return DeckRef(main, (model_ref, mat), _output_mapping(case) if tape is None else tape_deck.output_mapping(tape), fp)
